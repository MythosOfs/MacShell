#!/usr/bin/env python3
"""Every Mac*/shell.qml has to load in Quickshell without compile or load errors.

`qs -c MacInstaller` once died with "shell.qml[642:9]: Property value set multiple times" while every static check
stayed green, so this starts the real shell of each config on a throw-away headless compositor (private runtime dir,
own HOME and XDG_CONFIG_HOME, session bus from dbus-run-session) and requires "Configuration Loaded" with no load
error in the log. Nothing of the running session is read or written.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = sorted(p.parent.name for p in ROOT.glob("Mac*/shell.qml"))
LOAD_ERROR_RE = re.compile(
    r"Property value set multiple times|Duplicate signal handler|SyntaxError|ReferenceError|TypeError"
    r"|is not defined|is not a function|Cannot read property|Unable to assign|Cannot assign"
    r"|non-existent property|Component is not ready|Failed to load|Error loading|Configuration load failed"
    r"|[Ff]ailed to load component|Unknown component",
)
LOAD_TIMEOUT_S = 20.0 if STRICT_TIMING else 60.0
ODD_NAME = "Mac Shell#1%3F"
# the greeter config is MacLock's folder + MacGreeter on top (install.sh --login-screen); the repo copy is only the delta
GREETER_FROM_LOCK_REMOVE = ("shell.qml", "lock-via-ipc.sh", "enable-sleep-lock.sh", "build-shaders.sh",
                             "hyprland.lua", "README.md", "spotify-canvas.py", "genius-lyrics.py", ".gitkeep")


def _process_tree(root_pid: int) -> list[tuple[int, int]]:
    """(pid, pgid) for root_pid and all of its live descendants from /proc."""
    parents: dict[int, int] = {}
    pgids: dict[int, int] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            stat = Path(f"/proc/{entry}/stat").read_text()
        except OSError:
            continue
        fields = stat[stat.rfind(")") + 2:].split()
        if len(fields) >= 3:
            pid = int(entry)
            parents[pid] = int(fields[1])
            pgids[pid] = int(fields[2])
    children: dict[int, list[int]] = {}
    for pid, ppid in parents.items():
        children.setdefault(ppid, []).append(pid)
    seen: list[int] = []
    todo = [root_pid]
    while todo:
        pid = todo.pop()
        if pid not in seen:
            seen.append(pid)
            todo.extend(children.get(pid, []))
    return [(pid, pgids.get(pid, pid)) for pid in seen if pid in pgids]


def _kill_tree(proc: subprocess.Popen, grace: float = 8.0) -> None:
    """Stop the process group and every descendant group/pgid, so no compositor or inotifywait can outlive the test."""
    targets = _process_tree(proc.pid)
    groups = {proc.pid} | {pgid for _, pgid in targets}
    for pgid in groups:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    for pid, _ in targets:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        proc.wait(grace)
    except subprocess.TimeoutExpired:
        pass
    targets = _process_tree(proc.pid)
    groups |= {pgid for _, pgid in targets}
    for pgid in groups:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    for pid in {proc.pid} | {pid for pid, _ in targets}:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        pass


def run_session(argv: list[str], timeout: float = 600.0) -> tuple[str, str, int, bool]:
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
        return out, err, proc.returncode, False
    except subprocess.TimeoutExpired:
        _kill_tree(proc, grace=2.0)
        out, err = proc.communicate()
        return out, err, proc.returncode, True
    except BaseException:
        _kill_tree(proc, grace=2.0)
        raise


def config_env(lab: Path) -> dict:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(lab / "home"),
        "XDG_RUNTIME_DIR": str(lab / "rt"),
        "XDG_CONFIG_HOME": str(lab / "cfg"),
        "XDG_CACHE_HOME": str(lab / "home/.cache"),
        "XDG_DATA_HOME": str(lab / "home/.local/share"),
        "WAYLAND_DISPLAY": "msh-load-smoke",
        "DBUS_SESSION_BUS_ADDRESS": os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""),
        "LIBGL_ALWAYS_SOFTWARE": "1",
        "QT_LOGGING_RULES": "qt.qpa.*=false",
        "MACGREETER_PREVIEW": "1",
        "MACGREETER_STATE": str(lab / "home/greeter-state"),
    }


def start_compositor(lab: Path):
    env = config_env(lab)
    env.pop("WAYLAND_DISPLAY")
    log = open(lab / "mutter.log", "wb")
    proc = subprocess.Popen(
        ["mutter", "--headless", "--no-x11", "--wayland-display=msh-load-smoke", "--virtual-monitor", "1280x720"],
        stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, start_new_session=True)
    try:
        sock = lab / "rt/msh-load-smoke"
        t0 = time.time()
        while time.time() - t0 < (20.0 if STRICT_TIMING else 60.0):
            if sock.exists() and proc.poll() is None:
                return proc
            if proc.poll() is not None:
                raise RuntimeError("compositor exited: " + (lab / "mutter.log").read_text(errors="replace")[-800:])
            time.sleep(0.05)
        raise RuntimeError("compositor did not come up: " + (lab / "mutter.log").read_text(errors="replace")[-800:])
    except BaseException:
        _kill_tree(proc, grace=3.0)
        raise


def load_config(name: str, lab: Path, until_exit: bool = False) -> tuple[bool, str]:
    """Start the config, wait for "Configuration Loaded" (or for qs to end by itself), stop it again."""
    lines: list[str] = []
    proc = subprocess.Popen(["qs", "--no-detailed-logs", "-c", name], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=config_env(lab), text=True,
                            start_new_session=True)

    def pump():
        for line in proc.stdout:
            lines.append(line)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    try:
        t0 = time.time()
        loaded = False
        while time.time() - t0 < LOAD_TIMEOUT_S:
            if any("Configuration Loaded" in ln for ln in lines):
                loaded = True
                if not until_exit:
                    break
            if proc.poll() is not None:
                break
            time.sleep(0.02)
        ended = proc.poll()
        time.sleep(0.4 if STRICT_TIMING else 1.2)  # a duplicate property aborts right after the first component is read
    finally:
        _kill_tree(proc, grace=8.0)
    reader.join(2)
    out = "".join(lines)
    errs = [ln.strip() for ln in out.splitlines() if LOAD_ERROR_RE.search(ln)]
    if ended is not None:
        errs.append(f"exit code {ended}")
    ok = loaded and not errs
    tail = [ln.strip() for ln in out.splitlines() if ln.strip()][-4:]
    return ok, ("; ".join(errs[:3] + errs[3:][-1:]) or "no Configuration Loaded") + (" | " + " | ".join(tail) if not ok else "")


def reload_config(name: str, lab: Path) -> str:
    """Hot reload with a broken file keeps the running shell, the repaired file loads. "" = ok.

    IPC is no proof in between: Quickshell answers "Not ready" while its own error popup is open.
    """
    target = lab / "cfg/quickshell" / name / "MacDock.qml"
    good = target.read_text(encoding="utf-8")
    log = lab / f"{name}.log"
    ipc = ["qs", "-c", name, "ipc", "show"]

    def wait_for(cond) -> bool:
        t0 = time.time()
        while time.time() - t0 < LOAD_TIMEOUT_S:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def answers() -> bool:
        res = subprocess.run(ipc, env=config_env(lab), capture_output=True, text=True, timeout=10 if STRICT_TIMING else 30)
        return "target " in res.stdout

    with open(log, "wb") as out:
        proc = subprocess.Popen(["qs", "--no-detailed-logs", "-c", name], stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, env=config_env(lab), start_new_session=True)
    try:
        if not wait_for(lambda: "Configuration Loaded" in log.read_text(errors="replace") and answers()):
            return "first load failed"
        target.write_text(good + "\nBroken {\n", encoding="utf-8")
        if not wait_for(lambda: "Failed to load configuration" in log.read_text(errors="replace")):
            return "broken file not reported"
        time.sleep(3.0 if STRICT_TIMING else 6.0)  # longer than the entry stub's own exit timer
        if proc.poll() is not None:
            return f"broken reload ended the shell, exit code {proc.returncode}"
        if log.read_text(errors="replace").count("Configuration Loaded") != 1:
            return "broken reload replaced the running shell"
        target.write_text(good + "\n// repaired\n", encoding="utf-8")
        if not wait_for(lambda: log.read_text(errors="replace").count("Configuration Loaded") == 2 and answers()):
            return "repaired file did not load"
        return ""
    finally:
        _kill_tree(proc, grace=8.0)


def inside(lab: Path) -> int:
    for d in ("rt", "home", "cfg/quickshell"):
        (lab / d).mkdir(parents=True, exist_ok=True)
    os.chmod(lab / "rt", 0o700)
    for name in CONFIGS:
        link = lab / "cfg/quickshell" / name
        if link.exists():
            continue
        if name == "MacGreeter":
            shutil.copytree(ROOT / "MacLock", link)
            for f in GREETER_FROM_LOCK_REMOVE:
                (link / f).unlink(missing_ok=True)
            shutil.copytree(ROOT / "MacGreeter", link, dirs_exist_ok=True)
        else:
            link.symlink_to(ROOT / name)
    # MacShell/shell.qml loads ShellMain.qml by file: URL: a config path with URL characters has to work, and a broken
    # ShellMain.qml must not pass as a started shell (error in the log, qs ends).
    shutil.copytree(ROOT / "MacShell", lab / "cfg/quickshell" / ODD_NAME)
    broken = lab / "cfg/quickshell/MacShellBroken"
    shutil.copytree(ROOT / "MacShell", broken)
    with (broken / "ShellMain.qml").open("a", encoding="utf-8") as f:
        f.write("\nBroken {\n")
    shutil.copytree(ROOT / "MacShell", lab / "cfg/quickshell/MacShellReload")
    comp = start_compositor(lab)
    failed = []
    try:
        ok, why = load_config(ODD_NAME, lab)
        if not ok:
            failed.append(ODD_NAME)
            print(f"FAIL {ODD_NAME} loads  ({why})")
        ok, why = load_config("MacShellBroken", lab, until_exit=True)
        if ok or "Failed to load configuration: ShellMain.qml" not in why or "exit code 1" not in why:
            failed.append("MacShellBroken")
            print(f"FAIL broken ShellMain.qml is reported  ({why})")
        why = reload_config("MacShellReload", lab)
        if why:
            failed.append("MacShellReload")
            print(f"FAIL broken hot reload keeps the running shell  ({why})")
        for name in CONFIGS:
            ok, why = load_config(name, lab)
            print(f"{'ok  ' if ok else 'FAIL'} {name} loads" + ("" if ok else f"  ({why})"), flush=True)
            if not ok:
                failed.append(name)
    finally:
        _kill_tree(comp, grace=10.0)
    print(f"load smoke: {len(CONFIGS) - sum(n in CONFIGS for n in failed)}/{len(CONFIGS)} configs load cleanly")
    return 1 if failed else 0


class ShellConfigLoadSmoke(unittest.TestCase):
    def test_every_config_loads_cleanly(self):
        missing = [tool for tool in ("qs", "mutter", "dbus-run-session") if not shutil.which(tool)]
        if missing:
            self.skipTest("missing " + ", ".join(missing))
        with tempfile.TemporaryDirectory(prefix="msh-load-smoke.") as tmp:
            lab = Path(tmp)
            argv = [shutil.which("dbus-run-session"), "--", sys.executable, "-B",
                    str(Path(__file__).resolve()), "--lab", str(lab)]
            out, err, rc, timed_out = run_session(argv, timeout=600.0)
        self.assertFalse(timed_out, "shell config load smoke timed out")
        self.assertEqual(rc, 0, out + err)
        self.assertIn(f"load smoke: {len(CONFIGS)}/{len(CONFIGS)} configs load cleanly", out)


def main() -> int:
    if "--lab" in sys.argv:
        return inside(Path(sys.argv[sys.argv.index("--lab") + 1]))
    for tool in ("qs", "mutter", "dbus-run-session"):
        if not shutil.which(tool):
            print(f"SKIP shell config load smoke: {tool} not installed")
            return 0
    if not CONFIGS:
        print("FAIL shell config load smoke: no Mac*/shell.qml found")
        return 1
    with tempfile.TemporaryDirectory(prefix="msh-load-smoke.") as tmp:
        lab = Path(tmp)
        argv = [shutil.which("dbus-run-session"), "--", sys.executable, "-B", str(Path(__file__).resolve()),
                "--lab", str(lab)]
        out, err, rc, timed_out = run_session(argv, timeout=600.0)
    sys.stdout.write(out)
    sys.stdout.write(err)
    if timed_out or rc != 0:
        print("FAIL shell config load smoke")
        return 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
