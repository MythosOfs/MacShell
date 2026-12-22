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

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = sorted(p.parent.name for p in ROOT.glob("Mac*/shell.qml"))
LOAD_ERROR_RE = re.compile(
    r"Property value set multiple times|Duplicate signal handler|SyntaxError|ReferenceError|TypeError"
    r"|is not defined|is not a function|Cannot read property|Unable to assign|Cannot assign"
    r"|non-existent property|Component is not ready|Failed to load|Error loading|Configuration load failed"
    r"|[Ff]ailed to load component|Unknown component",
)
LOAD_TIMEOUT_S = 20.0
# the greeter config is MacLock's folder + MacGreeter on top (install.sh --login-screen); the repo copy is only the delta
GREETER_FROM_LOCK_REMOVE = ("shell.qml", "lock-via-ipc.sh", "enable-sleep-lock.sh", "build-shaders.sh",
                             "hyprland.lua", "README.md", "spotify-canvas.py", "genius-lyrics.py", ".gitkeep")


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
        stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)
    sock = lab / "rt/msh-load-smoke"
    t0 = time.time()
    while time.time() - t0 < 20.0:
        if sock.exists() and proc.poll() is None:
            return proc
        if proc.poll() is not None:
            raise RuntimeError("compositor exited: " + (lab / "mutter.log").read_text(errors="replace")[-800:])
        time.sleep(0.05)
    raise RuntimeError("compositor did not come up: " + (lab / "mutter.log").read_text(errors="replace")[-800:])


def load_config(name: str, lab: Path) -> tuple[bool, str]:
    """Start the config, wait for "Configuration Loaded", stop it again."""
    lines: list[str] = []
    proc = subprocess.Popen(["qs", "--no-detailed-logs", "-c", name], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=config_env(lab), text=True)

    def pump():
        for line in proc.stdout:
            lines.append(line)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    t0 = time.time()
    loaded = False
    while time.time() - t0 < LOAD_TIMEOUT_S:
        if any("Configuration Loaded" in ln for ln in lines):
            loaded = True
            break
        if proc.poll() is not None:
            break
        time.sleep(0.02)
    time.sleep(0.4)                      # a duplicate property aborts right after the first component is read
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)
    reader.join(2)
    out = "".join(lines)
    errs = [ln.strip() for ln in out.splitlines() if LOAD_ERROR_RE.search(ln)]
    ok = loaded and not errs
    tail = [ln.strip() for ln in out.splitlines() if ln.strip()][-4:]
    return ok, ("; ".join(errs[:3]) or "no Configuration Loaded") + (" | " + " | ".join(tail) if not ok else "")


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
    comp = start_compositor(lab)
    failed = []
    try:
        for name in CONFIGS:
            ok, why = load_config(name, lab)
            print(f"{'ok  ' if ok else 'FAIL'} {name} loads" + ("" if ok else f"  ({why})"), flush=True)
            if not ok:
                failed.append(name)
    finally:
        if comp.poll() is None:
            comp.send_signal(signal.SIGTERM)
            try:
                comp.wait(10)
            except subprocess.TimeoutExpired:
                comp.kill()
                comp.wait(5)
    print(f"load smoke: {len(CONFIGS) - len(failed)}/{len(CONFIGS)} configs load cleanly")
    return 1 if failed else 0


class ShellConfigLoadSmoke(unittest.TestCase):
    def test_every_config_loads_cleanly(self):
        missing = [tool for tool in ("qs", "mutter", "dbus-run-session") if not shutil.which(tool)]
        if missing:
            self.skipTest("missing " + ", ".join(missing))
        with tempfile.TemporaryDirectory(prefix="msh-load-smoke.") as tmp:
            lab = Path(tmp)
            proc = subprocess.run([shutil.which("dbus-run-session"), "--", sys.executable, "-B",
                                   str(Path(__file__).resolve()), "--lab", str(lab)],
                                  capture_output=True, text=True, timeout=600)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn(f"load smoke: {len(CONFIGS)}/{len(CONFIGS)} configs load cleanly", proc.stdout)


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
        proc = subprocess.run([shutil.which("dbus-run-session"), "--", sys.executable, "-B", str(Path(__file__).resolve()),
                               "--lab", str(lab)], capture_output=True, text=True, timeout=600)
    sys.stdout.write(proc.stdout)
    sys.stdout.write(proc.stderr)
    if proc.returncode != 0:
        print("FAIL shell config load smoke")
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
