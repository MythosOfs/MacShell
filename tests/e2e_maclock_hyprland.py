#!/usr/bin/env python3
"""MacLock end to end: a real session lock on three monitors (landscape, landscape, portrait) in a private Hyprland.

Reuses the isolated stack of e2e_interactive_hyprland.py: own runtime dir, HOME and D-Bus, input only through virtual
devices on the private compositor. The copy under test asks a PAM stack in the work dir (real pam_faillock with its own
tally dir, the password is "right"), so no attempt ever reaches the user's account.

  gpu-job --shared --class light --run-timeout 300 python3 -I tests/e2e_maclock_hyprland.py --out DIR [--src MacLock]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("e2e_interactive", ROOT / "tests/e2e_interactive_hyprland.py")
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)

MONITORS = {"DP-1": (0, 0, 2560, 1440), "DP-2": (2560, 0, 1920, 1080), "DP-3": (4480, 0, 1080, 1920)}
LAYOUT = (5560, 1920)
HYPR_LUA = """hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
hl.monitor({ output = "DP-2", mode = "1920x1080@60", position = "2560x0", scale = 1 })
hl.monitor({ output = "DP-3", mode = "1920x1080@60", position = "4480x0", scale = 1, transform = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true,
            session_lock_xray = true, allow_session_lock_restore = true }, cursor = { inactive_timeout = 1 } })
"""
# what the test reads from the running lock screen, added to the copy under test only
PROBE = """function probe(): string { return JSON.stringify({ engaged: lockState.engaged, passLen: lockState.passLen,
            message: lockState.message, busy: lockState.busy, cooldown: lockState.cooldown, fails: lockState.fails, primary: root.primary }); }
        function state(): string {"""


def prepare(work: Path, src: Path, wallpaper: str) -> None:
    for d in ("log", "shots", "bus", "faillock", "home/.config/quickshell", "home/.config/macbar", "home/.config/maclock",
              "home/.cache", "home/.local/state", "home/.local/share", "pam"):
        (work / d).mkdir(parents=True, exist_ok=True)
    (work / "home").chmod(0o700)
    lock = work / "home/.config/quickshell/MacLock"
    shutil.copytree(src, lock, symlinks=True)
    shutil.copytree(src.parent / "shared", work / "home/.config/quickshell/shared", symlinks=True)
    shell = lock / "shell.qml"
    text = shell.read_text()
    for old, new in (('"/etc/pam.d"', json.dumps(str(work / "pam"))), ("function state(): string {", PROBE)):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    shell.write_text(text)
    base.make_wallpaper(work / "wall.png")
    if wallpaper:
        shutil.copyfile(wallpaper, work / "wall.png")
    (work / "home/.config/macbar/settings.json").write_text(json.dumps({"wallpaperPath": str(work / "wall.png"), "language": "en"}))
    base.write_stubs(work, Path("/proc/self/cgroup").read_text().strip().split("::", 1)[-1])
    stubs = {"hyprctl": f'printf "%s\\n" "$*" >> "{work}/log/hyprctl.log"\nexec /usr/bin/hyprctl "$@"\n'}
    for name, body in stubs.items():
        (work / "stubs" / name).write_text("#!/bin/sh\n" + body)
        (work / "stubs" / name).chmod(0o755)
    check = work / "pam/check"
    check.write_text(f'#!/bin/sh\npw=$(tr -d "\\000")\nprintf "attempt\\n" >> "{work}/log/pam.log"\n'
                     f'sleep "$(cat "{work}/pam/delay" 2>/dev/null || echo 0)"\n[ "$pw" = right ]\n')
    check.chmod(0o755)
    faillock = f"dir={work}/faillock deny=3 unlock_time=600"
    (work / "pam/hyprlock").write_text(
        f"auth required pam_faillock.so preauth {faillock}\n"
        f"auth [success=2 default=ignore] pam_exec.so quiet expose_authtok {check}\n"
        f"auth [default=ignore] pam_faillock.so authfail {faillock}\n"
        "auth requisite pam_deny.so\n"   # the auth error pam_unix would report; pam_exec only knows system errors
        "auth optional pam_permit.so\n"
        f"auth required pam_faillock.so authsucc {faillock}\n"
        "account required pam_permit.so\n")
    (work / "hypr.lua").write_text(HYPR_LUA)
    (work / "bus.conf").write_text(
        '<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" '
        '"http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">\n'
        f"<busconfig><type>session</type><listen>unix:dir={work}/bus</listen><auth>EXTERNAL</auth>"
        '<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/>'
        '<allow own="*"/></policy></busconfig>\n')


class Lock:
    """The lock screen under test, driven like a user would: the lock key's helper script, keys, pixels."""

    def __init__(self, ctx, work: Path):
        self.ctx, self.work = ctx, work

    def call(self, fn: str) -> str:
        r = subprocess.run(["qs", "-c", "MacLock", "ipc", "call", "lockscreen", fn], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""

    def probe(self) -> dict:
        try:
            return json.loads(self.call("probe") or "{}")
        except ValueError:
            return {}

    def until(self, pred, timeout: float):
        return self.ctx.wait(lambda: (lambda p: p if p and pred(p) else None)(self.probe()), timeout, 0.05)

    def lines(self, name: str) -> list[str]:
        f = self.work / "log" / name
        return f.read_text().splitlines() if f.exists() else []

    def shots(self, name: str) -> None:
        for mon in MONITORS:
            subprocess.run(["grim", "-o", mon, str(self.ctx.S / f"{name}-{mon}.png")], capture_output=True, timeout=20)

    def lock(self) -> float:
        """Run the lock key's helper; ms until the compositor shows the lock on every monitor."""
        helper = self.work / "home/.config/quickshell/MacLock/lock-via-ipc.sh"
        before = {m: self.ctx.grab(MONITORS[m]) for m in MONITORS}
        t0 = base.now()
        subprocess.run(["sh", str(helper)], timeout=20, check=True)
        self.helper_ms = base.ms_since(t0)
        for m, box in MONITORS.items():
            self.ctx.wait(lambda: self.ctx.diff(before[m], self.ctx.grab(box)) > 20000, 5, 0)
        return base.ms_since(t0)

    def fresh(self) -> None:
        for f in (self.work / "faillock").iterdir():
            f.unlink()

    def unlock(self) -> bool:
        self.fresh()
        self.until(lambda p: not p["cooldown"] and not p["busy"], 35)
        self.ctx.inp.key("Escape")
        self.ctx.inp.type("right")
        self.ctx.inp.key("Return")
        return bool(self.ctx.wait(lambda: self.call("state") == "", 5, 0.05)[0])


def s_lock(ctx, lk, sc):
    ms = lk.lock()
    sc.lat("lock_visible_on_all_monitors", ms)
    sc.lat("helper_returned", lk.helper_ms)
    time.sleep(1.5)
    lk.shots("idle")
    sc.check("the focused monitor carries the login", lk.probe().get("primary") == "DP-1", lk.probe())
    ctx.inp.type("abc")
    time.sleep(1.2)
    lk.shots("typing")
    sc.check("typed keys show as dots", lk.probe().get("passLen") == 3, lk.probe())
    sc.check("the right password unlocks", lk.unlock())


def s_early_enter(ctx, lk, sc):
    lk.lock()
    ctx.inp.type("wrong")
    ctx.inp.key("Return")
    sc.check("a wrong password is reported", bool(lk.until(lambda p: p["fails"] == 1 and p["message"] == "Incorrect password", 5)[0]), lk.probe())
    lk.shots("wrong")
    ctx.inp.type("right")
    ctx.inp.key("Return")
    p = lk.probe()
    gone, ms = ctx.wait(lambda: lk.call("state") == "", 5, 0.05)
    sc.check("Enter during the backoff is kept and unlocks after it", bool(gone), f"{ms} ms, {p}")
    if not gone:
        lk.unlock()
    # the same while PAM still works on the previous attempt
    (lk.work / "pam/delay").write_text("1")
    lk.lock()
    ctx.inp.type("wrong")
    ctx.inp.key("Return")
    lk.until(lambda p: p["busy"], 3)
    ctx.inp.type("right")
    ctx.inp.key("Return")
    gone, ms = ctx.wait(lambda: lk.call("state") == "", 8, 0.05)
    sc.check("Enter during a slow check is kept and unlocks after it", bool(gone), f"{ms} ms")
    (lk.work / "pam/delay").unlink()
    if not gone:
        lk.unlock()


def s_account_locked(ctx, lk, sc):
    lk.lock()
    for i in range(1, 4):
        lk.until(lambda p: not p["cooldown"] and not p["busy"], 10)
        ctx.inp.type("wrong")
        ctx.inp.key("Return")
        lk.until(lambda p: p["fails"] == i, 5)
    lk.until(lambda p: not p["cooldown"] and not p["busy"], 10)
    ctx.inp.type("right")
    ctx.inp.key("Return")
    p, _ = lk.until(lambda p: p["fails"] == 4, 5)
    time.sleep(0.8)
    lk.shots("account-locked")
    sc.check("a locked account says so instead of blaming the password", "locked" in (p or {}).get("message", ""), p)
    sc.check("the right password unlocks once the account is free", lk.unlock())


def s_idle(ctx, lk, sc):
    lk.lock()
    ctx.inp.type("x")
    sc.check("a key engages the field", bool(lk.until(lambda p: p["engaged"] and p["passLen"] == 1, 2)[0]))
    p, ms = lk.until(lambda p: not p["engaged"], 45)
    sc.check("a stray key does not keep the lock screen awake", p is not None and p["passLen"] == 0, f"{ms} ms, {lk.probe()}")
    before = len(lk.lines("hyprctl.log"))
    time.sleep(3)
    spawned = len(lk.lines("hyprctl.log")) - before
    sc.check("an idle lock spawns nothing", spawned == 0, f"{spawned} hyprctl calls in 3 s")
    sc.check("the right password unlocks afterwards", lk.unlock())


def s_unplug(ctx, lk, sc):
    lk.lock()
    ctx.inp.type("ri")
    subprocess.run(["hyprctl", "output", "remove", "DP-1"], capture_output=True, timeout=10)
    p, _ = lk.until(lambda p: p["primary"] in ("DP-2", "DP-3"), 5)
    sc.check("unplugging the login monitor moves the login", p is not None, lk.probe())
    time.sleep(1.2)
    lk.shots("unplugged")
    ctx.inp.type("ght")
    sc.check("the password survives the unplug", lk.probe().get("passLen") == 5, lk.probe())
    ctx.inp.key("Return")
    sc.check("and unlocks", bool(ctx.wait(lambda: lk.call("state") == "", 5, 0.05)[0]))


def s_shortcuts(ctx, lk, sc):
    lk.lock()
    for key in ("Super+l", "Alt+x", "Super+Shift+s"):
        ctx.inp.key(key)
        time.sleep(0.2)
    sc.check("a shortcut leaves the empty password field alone", lk.probe().get("passLen") == 0, lk.probe())
    ctx.inp.type("ri")
    ctx.inp.key("Super+l")
    ctx.inp.type("ght")
    time.sleep(0.2)
    sc.check("a shortcut in between adds nothing to the password", lk.probe().get("passLen") == 5, lk.probe())
    lk.shots("shortcuts")
    ctx.inp.key("Return")
    gone, _ = ctx.wait(lambda: lk.call("state") == "", 5, 0.05)
    sc.check("the right password still unlocks", bool(gone), lk.probe())
    # the same while PAM still works on the previous attempt
    (lk.work / "pam/delay").write_text("1")
    if gone:
        lk.lock()
    ctx.inp.key("Escape")
    ctx.inp.type("wrong")
    ctx.inp.key("Return")
    lk.until(lambda p: p["busy"], 3)
    ctx.inp.key("Super+l")
    ctx.inp.type("R\u20ac")
    time.sleep(0.2)
    sc.check("the same during a running check; Shift and other symbols still type",
             lk.probe().get("passLen") == len("wrong") + 2, lk.probe())
    (lk.work / "pam/delay").unlink()
    sc.check("the right password unlocks afterwards", lk.unlock())


SCENARIOS = [("lock", s_lock), ("early-enter", s_early_enter), ("account-locked", s_account_locked), ("idle", s_idle),
             ("shortcuts", s_shortcuts), ("unplug", s_unplug)]


def inner(work: Path, only: set) -> int:
    ctx = base.Ctx(work, {})
    ctx.qs_log = work / "log/maclock.log"
    results = []
    try:
        # the lock helper discards the output of the lock screen: a `qs` in front of it keeps the log for the warning check
        qs = work / "stubs/qs"
        qs.write_text(f'#!/bin/sh\n[ "$#" -gt 2 ] && exec {os.environ["MACSHELL_QS"]} "$@"\n'
                      f'exec {os.environ["MACSHELL_QS"]} --no-detailed-logs "$@" >> "{ctx.qs_log}" 2>&1\n')
        qs.chmod(0o755)
        ctx.start_compositor()
        for mon in ("DP-2", "DP-3"):
            subprocess.run(["hyprctl", "output", "create", "headless", mon], capture_output=True, timeout=10)
        ctx.wait(lambda: {m["name"] for m in ctx.hypr("j/monitors") or []} >= set(MONITORS), 10)
        base.SW, base.SH = LAYOUT
        ctx.inp = base.Input(ctx.bin("vinput"), ctx.sock, ctx.L / "vinput.log")
        ctx.spawn(["awww-daemon"], "awww.log")
        ctx.wait(lambda: subprocess.run(["awww", "query"], capture_output=True).returncode == 0, 10, 0.2)
        ctx.inp.move(1280, 300)
        ctx.hl('hl.dispatch(hl.dsp.focus({ monitor = "DP-1" }))')
        time.sleep(1.0)
        subprocess.run(["hyprctl", "dismissnotify"], capture_output=True)
        lk = Lock(ctx, work)
        for name, fn in SCENARIOS:
            if only and name not in only:
                continue
            sc = base.Scenario(ctx, name, name)
            lk.fresh()
            try:
                fn(ctx, lk, sc)
            except Exception as e:  # noqa: BLE001 - a broken scenario must not hide the others
                sc.check("scenario ran", False, repr(e))
            r = sc.result()
            bad = [ln for ln in r["log_faults"] + r["log_warnings"] if "built against Qt" not in ln]
            sc.check("no QML warnings", not bad, bad[:5])
            results.append(sc.result())
            if lk.call("state"):
                lk.unlock()
    finally:
        (work / "results.json").write_text(json.dumps(results, indent=1))
        base.teardown(ctx)
    return 0 if results and all(r["status"] == "PASS" for r in results) else 1


def outer(a) -> int:
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=base.PREFIX, dir=Path.home() / ".cache"))
    rt = Path(tempfile.mkdtemp(prefix=base.PREFIX, dir="/tmp"))
    proc, rc = None, 2
    try:
        base.build_helpers(work)
        prepare(work, Path(a.src).resolve(), a.wallpaper)
        proc = subprocess.Popen(["dbus-run-session", f"--config-file={work}/bus.conf", "--", sys.executable, "-I",
                                 str(Path(__file__).resolve()), "--inner", str(work), "--only", a.only],
                                env=base.clean_env(work, rt, "en_US.UTF-8"), start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=open(work / "log/inner.log", "ab"), stderr=subprocess.STDOUT)
        try:
            rc = proc.wait(a.timeout)
        except subprocess.TimeoutExpired:
            print(f"timeout after {a.timeout} s")
    finally:
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            time.sleep(0.5)
        base.kill_private(str(rt))
        for d in ("log", "shots"):
            shutil.copytree(work / d, out / d, dirs_exist_ok=True)
        if (work / "results.json").exists():
            shutil.copy(work / "results.json", out)
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(rt, ignore_errors=True)
    steps = out / "log/steps.log"
    print(steps.read_text() if steps.exists() else "no steps")
    print("PASS" if rc == 0 else f"FAIL (rc {rc}), see {out}/log")
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inner", type=Path)
    ap.add_argument("--src", default=str(ROOT / "MacLock"))
    ap.add_argument("--out", default="/tmp/maclock-e2e")
    ap.add_argument("--only", default="", help="comma list: " + ",".join(n for n, _ in SCENARIOS))
    ap.add_argument("--wallpaper", default="")
    ap.add_argument("--timeout", type=float, default=240)
    a = ap.parse_args()
    if a.inner:
        return inner(a.inner, {s for s in a.only.split(",") if s})
    if not os.environ.get("GPU_JOB_SUPERVISOR"):
        print("skipped: start it through gpu-job --shared (see the usage above)")
        return 77
    return outer(a)


if __name__ == "__main__":
    sys.exit(main())
