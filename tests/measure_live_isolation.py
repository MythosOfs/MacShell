#!/usr/bin/env python3
"""Counts how often a whole E2E run touches the live desktop session (PROJECT_GOALS.md, "Live-Sitzung"; goal: 0).

Runs tests/e2e_interactive_hyprland.py under strace, follows every process it starts and counts each
  connect     to a socket of the live session: Wayland, Hyprland, qs IPC, D-Bus, PipeWire, X11, or the system bus
  write       to the live runtime dir, the live shell/Hyprland config or the live clipboard history
  input       open of a real input device (/dev/uinput, /dev/input/*) or start of a real input injector
  signal      to a process that the run did not start itself
  env         value of the live session handed to a process inside a private stack
  untraceable io_uring, which would bypass this count
  snapshot    live qs / Hyprland / systemd environment / socket that differs after the run, or a socket added by it
The live session is only read: /proc, socket inodes and `systemctl --user show-environment`, the harness' own safety
proof. That one command is the only live connection a run may make; it is listed as allowed_reads, not counted.

  python3 -I tests/measure_live_isolation.py [--report FILE] [options of e2e_interactive_hyprland.py, e.g. --only S2]
Queues itself in worker-job and gpu-job like the harness. Exit: 0 no disturbance, 1 disturbances, 2 the count is not
valid (run incomplete, trace unreadable, no live session that could have been disturbed), 77 prerequisites missing. Failed UI scenarios are reported, not counted.
"""
from __future__ import annotations

import argparse
import collections
import dataclasses
import functools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
import e2e_interactive_hyprland as e2e  # noqa: E402

HARNESS = Path(e2e.__file__).resolve()
INJECTORS = {"wtype", "ydotool", "ydotoold", "xdotool", "dotool", "dotoold"}
ALLOWED_READ = ["systemctl", "--user", "show-environment"]
SIGNALS = {"kill", "tkill", "tgkill", "pidfd_send_signal"}
FORKS = {"clone", "clone3", "fork", "vfork"}
OPENS = {"open", "openat", "openat2", "creat"}
PATH_WRITES = {"unlink", "unlinkat", "rename", "renameat", "renameat2", "mkdir", "mkdirat", "rmdir", "symlink", "symlinkat",
               "link", "linkat", "truncate", "chmod", "fchmodat", "fchmodat2", "chown", "lchown", "fchownat", "utimensat",
               "mknod", "mknodat", "chdir"}      # chdir: afterwards relative paths would hit the live dir unseen
TRACED = {"connect", "bind", "execve", "execveat", "io_uring_setup"} | SIGNALS | FORKS | OPENS | PATH_WRITES
STR = r'"(?:[^"\\]|\\.)*"(?:\.\.\.)?'
LINE_RE = re.compile(r"^(\d+)\s+(?:<\.\.\. (\w+) resumed>|(\w+)\()(.*)$", re.S)
EXEC_RE = re.compile(rf'^(?:[^"]*, )?({STR}), \[((?:{STR}(?:, )?)*)\], \[((?:{STR}(?:, )?)*)\]')
PATH_RE = re.compile(rf"(?:(?:AT_FDCWD|\d+)<([^>]*)>, )?({STR})")
RET_RE = re.compile(r"\)\s+= (-?\d+)(?:<(.*)>)?(?: .*)?$")
MKDTEMP = "[a-z0-9_]{8}"      # what tempfile.mkdtemp appends to its prefix
SUN_RE = re.compile(rf"sun_path=(@?)({STR})")
SIG_RE = re.compile(r"\b(SIG\w+|0)\b[^,]*(?:, NULL, [^,]*)?(?:\)| <unfinished)")


def text(quoted: str) -> str:
    """The string behind strace's C quoting."""
    body = quoted.removesuffix("...")[1:-1]
    return body.encode().decode("unicode_escape").encode("latin-1", "replace").decode(errors="replace") if "\\" in body else body


def under(path: str, roots) -> bool:
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


@dataclasses.dataclass
class Live:
    """What belongs to the live session."""
    home: str
    runtime: str
    x11: str = "/tmp/.X11-unix"
    system_bus: tuple = ("/run/dbus/system_bus_socket", "/var/run/dbus/system_bus_socket")
    input_devices: tuple = ("/dev/uinput", "/dev/input")
    private_prefix: str = "/tmp/" + e2e.PREFIX

    def __post_init__(self):
        config = Path(self.home) / ".config"
        names = ("hypr", "hypr-macshell", "quickshell", "macbar", "macdock", "maclock", "macshell", "macwidgets")
        roots = [self.runtime, str(Path(self.home) / ".cache/cliphist"), *(str(config / n) for n in names)]
        self.write_roots = sorted({p for r in roots for p in (r, os.path.realpath(r))})
        hypr = Path(self.runtime) / "hypr"
        self.signatures = set(os.listdir(hypr)) if hypr.is_dir() else set()

    def sockets(self) -> dict:
        """Inode of every compositor socket: a replaced one means a restarted or hijacked session."""
        rt = Path(self.runtime)
        found = [*rt.glob("wayland-*"), *rt.glob("hypr/*/.socket*.sock")]
        return {str(p): p.lstat().st_ino for p in sorted(found) if p.is_socket()}

    def private_root(self, env: dict) -> str | None:
        """The private stack's runtime dir (a mkdtemp name) that XDG_RUNTIME_DIR is or lies in."""
        m = re.match(re.escape(self.private_prefix) + MKDTEMP + "(?=/|$)", os.path.normpath(env.get("XDG_RUNTIME_DIR") or "/"))
        return m[0] if m else None

    def is_private(self, env: dict) -> bool:
        return self.private_root(env) is not None

    def is_stub(self, path: str) -> bool:
        """An injector stub the harness wrote: <its work dir in ~/.cache>/stubs/<name>, and nothing that only looks like it."""
        return re.fullmatch(re.escape(f"{self.home}/.cache/{e2e.PREFIX}") + MKDTEMP + "/stubs/[^/]+", path) is not None

    def env_leaks(self, env: dict) -> list[str]:
        rt = env.get("XDG_RUNTIME_DIR", "")
        leaks = []
        if rt and under(rt, [self.runtime]):
            leaks.append("XDG_RUNTIME_DIR")
        if env.get("HYPRLAND_INSTANCE_SIGNATURE") in self.signatures:
            leaks.append("HYPRLAND_INSTANCE_SIGNATURE")
        if under(os.path.join(rt or self.runtime, env.get("WAYLAND_DISPLAY") or "/"), [self.runtime]):
            leaks.append("WAYLAND_DISPLAY")
        if env.get("DISPLAY"):
            leaks.append("DISPLAY")      # a private stack has no X server at all
        leaks += [k for k in ("DBUS_SESSION_BUS_ADDRESS", "DBUS_SYSTEM_BUS_ADDRESS")
                  if self.runtime + "/" in env.get(k, "") or any(b in env.get(k, "") for b in self.system_bus)]
        return leaks


class Audit:
    """Reads strace lines. Process relations are complete only at the end, so events that need them are judged in result()."""

    def __init__(self, live: Live, cwd: str):
        self.live, self.cwd = live, cwd
        self.parent: dict[int, int] = {}
        self.pids: set[int] = set()
        self.argv: dict[int, list[str]] = {}
        self.private: set[int] = set()
        self.private_stacks: set[str] = set()      # runtime dirs in which a Hyprland was started
        self.exec_pending: dict[int, tuple] = {}
        self.open_pending: dict[int, bool] = {}
        self.events: list[tuple] = []              # (kind, pid, argv or None, detail)
        self.lines = 0
        self.unparsed: list[str] = []
        self.realdir = functools.lru_cache(4096)(os.path.realpath)

    def add(self, kind: str, pid: int, detail):
        self.events.append((kind, pid, self.argv.get(pid), detail))

    def feed(self, line: str):
        m = LINE_RE.match(line.rstrip("\n"))
        if not m:
            return
        self.lines += 1
        pid, resumed, call, rest = int(m[1]), m[2], m[3] or m[2], m[4]
        self.pids.add(pid)
        ret = RET_RE.search(rest)
        value = int(ret[1]) if ret else None
        if call in FORKS and value and value > 0:
            self.parent[value] = pid
            self.pids.add(value)
        elif call in OPENS:
            if not resumed:
                self.open_pending[pid] = self.writes(call, rest)
                self.opened(pid, self.paths(rest) + ([ret[2]] if ret and ret[2] else []), self.open_pending[pid])
            elif ret and ret[2]:
                self.opened(pid, [ret[2]], self.open_pending.get(pid, False))
        if call in ("execve", "execveat"):
            self.executed(pid, resumed, rest, value)
        if resumed:
            return
        if call in PATH_WRITES:
            for p in self.paths(rest):
                real = os.path.join(self.realdir(os.path.dirname(p)), os.path.basename(p))
                if under(p, self.live.write_roots) or under(real, self.live.write_roots):
                    self.add("write", pid, f"{call} {p}")
        elif call in ("connect", "bind"):
            self.socket(pid, call, rest)
        elif call in SIGNALS:
            self.signalled(pid, call, rest)
        elif call == "io_uring_setup":
            self.add("untraceable", pid, call)

    @staticmethod
    def writes(call: str, rest: str) -> bool:
        return call == "creat" or re.search(r"\bO_(WRONLY|RDWR|CREAT|TRUNC)\b", rest) is not None

    def paths(self, rest: str) -> list[str]:
        found = []
        for base, quoted in PATH_RE.findall(rest):
            p = text(quoted)
            # without a decoded directory a relative path may start at the run's directory or at the home
            bases = [base] if base else [self.cwd, self.live.home]
            found += [os.path.normpath(os.path.join(b, p)) for b in (bases if not p.startswith("/") else ["/"])]
        return found

    def opened(self, pid: int, paths: list[str], writes: bool):
        for p in dict.fromkeys(paths):
            if under(p, self.live.input_devices):
                self.add("input", pid, f"open {p}")
            elif writes and under(p, self.live.write_roots):
                self.add("write", pid, f"open {p}")

    def socket(self, pid: int, call: str, rest: str):
        m = SUN_RE.search(rest)
        if not m:
            return
        path = text(m[2])
        if not path.startswith("/"):
            path = os.path.normpath(os.path.join(self.cwd, path))
        real = os.path.realpath(path)
        for p in dict.fromkeys((path, real)):
            if under(p, [self.live.runtime, self.live.x11, *self.live.system_bus]):
                self.add("connect" if call == "connect" else "write", pid, f"{call} {m[1]}{p}")
                return

    def signalled(self, pid: int, call: str, rest: str):
        sig = SIG_RE.search(rest)
        target = re.match(r"\d+<pid:(\d+)" if call == "pidfd_send_signal" else r"(-?\d+)", rest)
        if not target or not sig:
            self.unparsed.append(f"{call}({rest[:200]}")
        elif sig[1] != "0" and int(target[1]) != 0:      # 0: own process group, which starts with this run
            self.events.append(("signal", pid, self.argv.get(pid), (int(target[1]), sig[1])))

    def executed(self, pid: int, resumed, rest: str, value):
        if not resumed:
            m = EXEC_RE.match(rest)
            if not m:
                if value is None or value == 0:
                    self.unparsed.append(f"exec {rest[:200]}")
                return
            strings = [[text(s) for s in re.findall(STR, part)] for part in m.groups()]
            self.exec_pending[pid] = (strings[0][0], strings[1], dict(s.partition("=")[::2] for s in strings[2]))
        if value is None or pid not in self.exec_pending:
            return
        path, argv, env = self.exec_pending.pop(pid)
        if value != 0:
            return
        self.argv[pid] = argv
        name = os.path.basename(path)
        if self.live.is_private(env):
            self.private.add(pid)
            if name == "Hyprland":
                self.private_stacks.add(self.live.private_root(env))
        if name in INJECTORS and not self.live.is_stub(path):
            self.add("input", pid, f"exec {path}")
        for leak in self.live.env_leaks(env):
            self.add("env", pid, leak)

    def ancestry(self, pid: int):
        seen = set()
        while pid is not None and pid not in seen:
            seen.add(pid)
            yield pid
            pid = self.parent.get(pid)

    def result(self) -> dict:
        counts: collections.Counter = collections.Counter()
        allowed: collections.Counter = collections.Counter()
        for kind, pid, argv, detail in self.events:
            line = list(self.ancestry(pid))
            inside = any(p in self.private for p in line)
            argv = argv or next((self.argv[p] for p in line if p in self.argv), ["?"])
            if kind == "env" and not inside:
                continue      # the harness itself is started from the live session; it hands nothing on
            if kind == "signal":
                target, sig = detail
                if target != -1 and abs(target) in self.pids:
                    continue
                detail = f"{sig} to {target}"
            key = (kind, detail, " ".join(argv)[:160])
            read = kind == "connect" and not inside and [os.path.basename(argv[0]), *argv[1:]] == ALLOWED_READ
            (allowed if read else counts)[key] += 1

        def rows(c):
            return [{"kind": k, "detail": d, "process": p, "count": n} for (k, d, p), n in c.most_common()]
        return {"disturbances": sum(counts.values()), "findings": rows(counts), "allowed_reads": rows(allowed),
                "traced_processes": len(self.pids), "traced_calls": self.lines, "private_stacks": len(self.private_stacks),
                "unparsed": self.unparsed[:20]}


def run_traced(argv: list[str], live: Live, cwd: str) -> tuple[int, Audit]:
    """Run argv under strace; the trace is read while it runs, nothing of it is stored."""
    audit = Audit(live, cwd)
    with tempfile.TemporaryDirectory(prefix="msh-iso.") as tmp:
        fifo = os.path.join(tmp, "trace")
        os.mkfifo(fifo)

        def read():
            with open(fifo, encoding="utf-8", errors="replace") as f:
                for line in f:
                    audit.feed(line)
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        # an own session: signal 0/own group stays inside the run
        proc = subprocess.Popen(["strace", "-f", "-qq", "--kill-on-exit", "--seccomp-bpf", "-v", "-s", "4096",
                                 "--decode-fds=path,pidfd", "-e", "signal=none", "-e", "trace=" + ",".join(sorted(TRACED)),
                                 "-o", fifo, "--", *argv], cwd=cwd, start_new_session=True)
        try:
            rc = proc.wait()
        except BaseException:
            os.killpg(proc.pid, signal.SIGTERM)      # the harness removes its stacks on SIGTERM
            try:
                proc.wait(60)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise
        try:
            os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))      # strace never opened it: end the reader
        except OSError:
            pass
        reader.join()
    return rc, audit


def snapshot(live: Live) -> dict:
    return {"session": e2e.safety_snapshot(), "sockets": live.sockets()}


def snapshot_diff(pre: dict, post: dict) -> list[dict]:
    same = e2e.compare_safety(pre["session"], post["session"])
    changed = [k.removesuffix("_unchanged") for k in ("live_qs_unchanged", "live_hyprland_unchanged", "systemd_env_unchanged",
                                                       "x11_live_socket_unchanged") if not same[k]]
    changed += [p for p, inode in pre["sockets"].items() if post["sockets"].get(p) != inode]
    details = [f"{c} changed" for c in changed] + [f"{p} appeared" for p in post["sockets"] if p not in pre["sockets"]]
    return [{"kind": "snapshot", "detail": d, "process": "?", "count": 1} for d in details]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", default=str(Path.home() / ".cache/macshell-e2e" / f"{e2e.ROOT.name}-isolation.json"))
    a, passed = ap.parse_known_args()
    run = e2e.build_parser().parse_args(passed)
    if not shutil.which("strace") or not shutil.which("gpu-job"):
        print("skipped: needs strace and gpu-job")
        return 77
    # Queue here: inside the trace the harness must not hand itself to the queue, its processes would leave the trace.
    shards = e2e.plan_shards(e2e.picked(run), run.serial, run.bench_ui)
    supervised = bool(os.environ.get("GPU_JOB_SUPERVISOR"))
    me = [sys.executable, "-I", str(Path(__file__).resolve()), *sys.argv[1:]]
    wj = shutil.which("worker-job")
    if wj and os.environ.get("MACSHELL_NO_WORKER_JOB") != "1" and not e2e.in_worker_job():
        os.execv(wj, [wj, *e2e.worker_job_options(run, shards, supervised), "--", *me])
    if not supervised:
        os.execvp("gpu-job", ["gpu-job", "--shared", "--class", "light", "--vram-gib", f"{e2e.vram_gib(shards):g}", *me])
    signal.signal(signal.SIGTERM, e2e.on_sigterm)

    live = Live(str(Path.home()), f"/run/user/{os.getuid()}")
    results = Path(a.report).with_suffix(".e2e.json")
    results.parent.mkdir(parents=True, exist_ok=True)
    results.unlink(missing_ok=True)
    pre = snapshot(live)
    os.environ["MACSHELL_NO_WORKER_JOB"] = "1"
    rc, audit = run_traced([sys.executable, "-I", str(HARNESS), *passed, "--json", str(results)], live, os.getcwd())
    res = audit.result()
    changed = snapshot_diff(pre, snapshot(live))
    res["findings"] += changed
    res["disturbances"] += len(changed)
    ran = json.loads(results.read_text()) if results.exists() else {}
    want = {sid for sid, _, _ in e2e.SCENARIOS if not e2e.picked(run) or sid in e2e.picked(run)}
    got = {s["id"] for s in ran.get("scenarios", []) if s["status"] != "ERROR"}
    invalid = []
    if not pre["session"]["live_hyprland"]:
        invalid.append("no live session: there was nothing the run could have disturbed")
    # Hyprland alone still counts: every other target is there. But nothing could have hit the shell, so say so.
    warnings = [] if pre["session"]["live_qs"] else [
        "no live qs: this count says nothing about disturbances of the running shell"]
    if want - got:
        invalid.append(f"scenarios without a result: {sorted(want - got)}")
    if res["private_stacks"] != len(shards):
        invalid.append(f"trace saw {res['private_stacks']} of {len(shards)} private stacks")
    if res["unparsed"]:
        invalid.append("trace has calls this script cannot read")
    res |= {"valid": not invalid, "invalid_because": invalid, "warnings": warnings,
            "live_session_present": bool(pre["session"]["live_hyprland"]), "live_qs_present": bool(pre["session"]["live_qs"]),
            "e2e_exit": rc, "e2e_summary": ran.get("summary"), "e2e_results": str(results),
            "git_head": (ran.get("meta") or {}).get("git_head")}
    Path(a.report).write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n")
    for f in res["findings"][:40]:
        print(f"  {f['count']:5}x {f['kind']:11} {f['detail']}  <- {f['process']}")
    print(f"live session disturbances: {res['disturbances']}  ({res['traced_processes']} processes, {res['traced_calls']} calls, "
          f"{res['private_stacks']} private stacks, e2e {ran.get('summary')})")
    print("report:", a.report)
    for w in warnings:
        print("WARNING:", w)
    if invalid:
        print("COUNT NOT VALID:", "; ".join(invalid))
        return 2
    return 1 if res["disturbances"] else 0


if __name__ == "__main__":
    sys.exit(main())
