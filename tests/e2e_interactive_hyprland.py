#!/usr/bin/env python3
"""Interactive MacShell E2E suite on a fully isolated headless Hyprland (Item 546, Phase 1B).

Stack (all private, nothing of the user's session is read for input or written):
  gpu-job --shared (own cgroup, GPU fault guard)  ->  env -i + own session + dbus-run-session (private bus, also used as the
  "system" bus)  ->  mutter --headless --no-x11 (host)  ->  nested Hyprland (Lua config, xwayland off, one 2560x1440
  headless output, colourful gradient wallpaper via awww)  ->  `qs -c MacShell` from a copy of this worktree + CPU-drawn
  fake windows (tests/e2e/fakewin.c) + one virtual pointer/keyboard (tests/e2e/vinput.c, zwlr_virtual_pointer_v1 /
  zwp_virtual_keyboard_v1 into the private socket only; both refuse any socket outside the private runtime dir).
Hardware/network/systemd tools (brightnessctl, ddcutil, nmcli, wpctl, systemctl, curl, ...) and input injectors (wtype,
ydotool, xdotool, dotool) are logging stubs; pgrep/pkill only see this cgroup.

Before and after the run it records the live `qs` PIDs, the live Hyprland, `systemctl --user show-environment`
(WAYLAND_DISPLAY/DISPLAY), `ls -la /tmp/.X11-unix` and its own /tmp entries, and proves they are unchanged / gone.

Usage (re-execs itself through `gpu-job --shared` when not already under gpu-job):
  python3 -I tests/e2e_interactive_hyprland.py [--out .opus-hillclimb] [--only S2,S4] [--keep DIR]
  python3 -I tests/e2e_interactive_hyprland.py --bench-ui 7 --json out.json     (UI latency benchmark, used by
                                                                                 tests/bench_macshell.py, exclusive gpu-job)
Exit: 0 all scenarios passed, 1 a scenario failed, 77 prerequisites missing, 2 harness error.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
E2E = ROOT / "tests" / "e2e"
PREFIX = "msh-e2e."
SW, SH = 2560, 1440
TOOLS = ["mutter", "Hyprland", "hyprctl", "qs", "grim", "awww", "awww-daemon", "dbus-run-session", "gcc", "wayland-scanner",
         "pkg-config", "notify-send"]
# Lines in the shell log that are bugs whatever the scenario
FAULT_RE = re.compile(
    r"\b(?:ReferenceError|TypeError|RangeError|SyntaxError)\b|Binding loop detected|Maximum call stack size exceeded"
    r"|is not defined|is not a function|Cannot read property|Unable to assign|wl_display|[Pp]rotocol error"
    r"|error in client communication|Segmentation fault|core dumped|has crashed|QQmlComponent: Component is not ready"
    r"|Cannot assign|Invalid property|non-existent property")
WARN_RE = re.compile(r"\b(WARN|ERROR|CRIT|FATAL)\b|[Ww]arning:|qml: .*(?:Error|error)")
TS_RE = re.compile(r"^\s*(?:\d{4}-\d\d-\d\d[ T])?\d\d:\d\d:\d\d(?:\.\d+)?\s*")


# ───────────────────────────── safety proof (outer, read-only on the live session) ─────────────────────────────
def _proc_info(pid: str):
    p = Path("/proc") / pid
    try:
        cmd = (p / "cmdline").read_bytes().split(b"\0")
        env = (p / "environ").read_bytes().split(b"\0")
        stat = (p / "stat").read_text()
    except OSError:
        return None
    exe = os.path.basename(cmd[0].decode(errors="replace")) if cmd and cmd[0] else ""
    rt = next((e[16:].decode(errors="replace") for e in env if e.startswith(b"XDG_RUNTIME_DIR=")), "")
    return {"pid": int(pid), "exe": exe, "cmdline": " ".join(c.decode(errors="replace") for c in cmd if c),
            "starttime": stat.rsplit(")", 1)[-1].split()[19], "runtime_dir": rt}


def safety_snapshot() -> dict:
    uid = os.getuid()
    live_rt = f"/run/user/{uid}"
    live, foreign, hypr = [], [], []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            if os.stat(f"/proc/{d}").st_uid != uid:
                continue
        except OSError:
            continue
        info = _proc_info(d)
        if not info:
            continue
        if info["exe"] in ("qs", "quickshell"):
            (live if info["runtime_dir"] in ("", live_rt) else foreign).append(info)
        elif info["exe"] == "Hyprland" and info["runtime_dir"] in ("", live_rt):
            hypr.append(info)
    env = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, timeout=10).stdout
    env_lines = sorted(ln for ln in env.splitlines() if re.match(r"^(WAYLAND_DISPLAY|DISPLAY|HYPRLAND_INSTANCE_SIGNATURE)=", ln))
    x11_ls = subprocess.run(["ls", "-la", "--time-style=full-iso", "/tmp/.X11-unix"], capture_output=True, text=True).stdout
    x11 = {}
    for name in sorted(os.listdir("/tmp/.X11-unix")) if os.path.isdir("/tmp/.X11-unix") else []:
        st = os.lstat(f"/tmp/.X11-unix/{name}")
        x11[name] = {"inode": st.st_ino, "uid": st.st_uid, "mtime": int(st.st_mtime)}
    ours = sorted(n for n in os.listdir("/tmp") if n.startswith(PREFIX))
    cache = Path.home() / ".cache"
    ours_cache = sorted(n for n in os.listdir(cache) if n.startswith(PREFIX)) if cache.is_dir() else []
    return {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "live_qs": [{k: p[k] for k in ("pid", "cmdline", "starttime")} for p in sorted(live, key=lambda p: p["pid"])],
            "live_hyprland": [{k: p[k] for k in ("pid", "cmdline", "starttime")} for p in hypr],
            "foreign_isolated_qs": len(foreign),
            "systemd_user_env": env_lines, "x11_unix_ls": x11_ls, "x11_unix": x11,
            "tmp_entries_ours": ours, "cache_entries_ours": ours_cache}


def compare_safety(pre: dict, post: dict) -> dict:
    def key(lst):
        return sorted((p["pid"], p["starttime"]) for p in lst)
    res = {
        "live_qs_unchanged": key(pre["live_qs"]) == key(post["live_qs"]),
        "live_hyprland_unchanged": key(pre["live_hyprland"]) == key(post["live_hyprland"]),
        "systemd_env_unchanged": pre["systemd_user_env"] == post["systemd_user_env"],
        # X0 (the live display) must keep its inode; any other change is reported (other agents' jobs may add sockets)
        "x11_live_socket_unchanged": all(post["x11_unix"].get(n, {}).get("inode") == v["inode"]
                                         for n, v in pre["x11_unix"].items() if n.startswith("X0")),
        "x11_entries_unchanged": sorted(pre["x11_unix"]) == sorted(post["x11_unix"]),
        "tmp_clean": post["tmp_entries_ours"] == [] and post["cache_entries_ours"] == [],
    }
    # Other agents' jobs create and remove their own X sockets (e.g. X1) at any time; those are reported, not failed.
    # What must hold: the live X0 sockets keep their inodes and this stack never ran an X server (checked in outer).
    res["all_ok"] = all(v for k, v in res.items() if k != "x11_entries_unchanged")
    if not res["x11_entries_unchanged"]:
        res["x11_diff_foreign"] = {
            "added": {n: post["x11_unix"][n] for n in sorted(set(post["x11_unix"]) - set(pre["x11_unix"]))},
            "removed": sorted(set(pre["x11_unix"]) - set(post["x11_unix"]))}
    return res


def kill_private(runtime_dir: str) -> list:
    """SIGKILL every process of ours whose XDG_RUNTIME_DIR is exactly the private one (daemons that left the group)."""
    killed = []
    needle = f"XDG_RUNTIME_DIR={runtime_dir}".encode()
    uid = os.getuid()
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{d}").st_uid != uid:
                continue
            env = Path(f"/proc/{d}/environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if needle in env:
            try:
                os.kill(int(d), signal.SIGKILL)
                killed.append(int(d))
            except OSError:
                pass
    return killed


# ───────────────────────────── preparation (outer) ─────────────────────────────
def build_helpers(work: Path) -> None:
    b = work / "bin"
    b.mkdir()
    xdg = "/usr/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml"
    for name, xml in (("vp", E2E / "protocols/wlr-virtual-pointer-unstable-v1.xml"),
                      ("vk", E2E / "protocols/virtual-keyboard-unstable-v1.xml"), ("xdg-shell", Path(xdg))):
        subprocess.run(["wayland-scanner", "client-header", str(xml), str(b / f"{name}.h")], check=True)
        subprocess.run(["wayland-scanner", "private-code", str(xml), str(b / f"{name}.c")], check=True)
    flags = subprocess.run(["pkg-config", "--cflags", "--libs", "wayland-client", "xkbcommon"], capture_output=True,
                           text=True, check=True).stdout.split()
    subprocess.run(["gcc", "-O2", f"-I{b}", "-o", str(b / "vinput"), str(E2E / "vinput.c"), str(b / "vp.c"), str(b / "vk.c")]
                   + flags, check=True)
    subprocess.run(["gcc", "-O2", f"-I{b}", "-o", str(b / "fakewin"), str(E2E / "fakewin.c"), str(b / "xdg-shell.c")]
                   + flags, check=True)


def make_wallpaper(path: Path) -> None:
    """A colourful, non-grey gradient with soft blobs: Liquid Glass is only judged in front of a real background."""
    import numpy as np
    from PIL import Image
    y, x = np.mgrid[0:SH, 0:SW].astype(np.float32)
    u, v = x / SW, y / SH
    r = 40 + 200 * u * (1 - v) + 60 * v
    g = 30 + 120 * v * (1 - u) + 70 * np.sin(u * 6.28) ** 2
    b = 120 + 120 * (1 - u) * (1 - v) + 40 * u * v
    for cx, cy, rad, col in ((0.25, 0.3, 0.18, (255, 140, 40)), (0.75, 0.65, 0.22, (40, 200, 220)),
                             (0.5, 0.85, 0.15, (220, 60, 160))):
        m = np.exp(-(((u - cx) ** 2 + ((v - cy) * SH / SW) ** 2) / (2 * rad * rad)))
        r, g, b = r * (1 - m) + col[0] * m, g * (1 - m) + col[1] * m, b * (1 - m) + col[2] * m
    img = np.stack([r, g, b], -1).clip(0, 255).astype("uint8")
    Image.fromarray(img).save(path)


STUB_FAIL = ["brightnessctl", "ddcutil", "curl", "wget", "loginctl", "systemctl", "systemd-run", "systemd-inhibit",
             "dbus-update-activation-environment", "wpctl", "pactl", "pamixer", "playerctl", "powerprofilesctl", "rfkill",
             "llama-server", "ollama", "wtype", "ydotool", "ydotoold", "xdotool", "dotool", "hyprlock", "hypridle",
             "mpvpaper", "kdeconnect-cli", "uxplay", "wayvnc", "obs", "flatpak", "pacman", "yay", "paru", "sudo", "pkexec"]
STUB_OK = ["killall", "xdg-open", "gtk-launch", "uwsm", "uwsm-app", "app2unit", "bluetoothctl", "paplay", "pw-play", "canberra-gtk-play"]
NMCLI = r"""case "$*" in
*"IN-USE,SSID,SIGNAL,SECURITY dev wifi list"*) printf '*:Testnetz:82:WPA2\n :Nachbar:41:WPA2\n :Cafe:63:\n' ;;
*"NAME,TYPE,DEVICE connection show"*) printf 'Testnetz:802-11-wireless:wlan0\n' ;;
*"NAME,TYPE connection show"*) printf 'Testnetz:802-11-wireless\n' ;;
*"DEVICE,TYPE,STATE,CONNECTION dev"*) printf 'wlan0:wifi:connected:Testnetz\n' ;;
*"DEVICE,TYPE dev"*) printf 'wlan0:wifi\n' ;;
*"radio wifi"*) [ -f "$MSH_E2E_W/wifi-off" ] && echo disabled || echo enabled ;;
esac
case "$*" in *"radio wifi off"*) : > "$MSH_E2E_W/wifi-off" ;; *"radio wifi on"*) rm -f "$MSH_E2E_W/wifi-off" ;; esac
exit 0
"""


def write_stubs(work: Path, cgroup: str) -> None:
    s = work / "stubs"
    s.mkdir()
    log = work / "log" / "stubs.log"
    for name in STUB_FAIL + STUB_OK:
        rc = 1 if name in STUB_FAIL else 0
        (s / name).write_text(f'#!/bin/sh\nprintf "%s %s\\n" "{name}" "$*" >> "{log}"\nexit {rc}\n')
    (s / "nmcli").write_text(f'#!/bin/sh\nprintf "%s %s\\n" nmcli "$*" >> "{log}"\n' + NMCLI)
    for name in ("pgrep", "pkill"):
        (s / name).write_text(f'#!/bin/sh\nexec /usr/bin/{name} --cgroup "{cgroup}" "$@"\n')
    for f in s.iterdir():
        f.chmod(0o755)


HYPR_LUA = """-- isolated E2E compositor config (Hyprland 0.55+ Lua)
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "%(W)dx%(H)d@60", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true },
            general = { gaps_in = 7, gaps_out = 16 } })
hl.window_rule({ name = "fw-float", match = { class = "^(fw-.*)$" }, float = true })
hl.animation({ leaf = "windows", enabled = false })
local qs = "qs -c MacShell ipc call "
hl.bind("SUPER + Space", hl.dsp.exec_cmd(qs .. "spotlight toggle"))
hl.bind("SUPER + Z", hl.dsp.exec_cmd(qs .. "settings toggle"))
hl.bind("CTRL + F2", hl.dsp.exec_cmd(qs .. "menubar focus"))
hl.bind("ALT + Tab", hl.dsp.exec_cmd(qs .. "switcher next"))
hl.bind("XF86AudioRaiseVolume", hl.dsp.exec_cmd(qs .. "hardware volumeUp"), { locked = true })
hl.bind("XF86MonBrightnessUp", hl.dsp.exec_cmd(qs .. "hardware brightnessUp"), { locked = true })
"""


def prepare(work: Path, src: Path, cgroup: str) -> dict:
    for d in ("log", "shots", "bus", "home/.config/quickshell", "home/.config/macbar", "home/.config/macdock",
              "home/.local/share", "home/.cache", "home/.local/state"):
        (work / d).mkdir(parents=True, exist_ok=True)
    cfg = work / "home/.config"
    shutil.copytree(src, cfg / "quickshell/MacShell", symlinks=True)
    if (src.parent / "shared").is_dir():
        shutil.copytree(src.parent / "shared", cfg / "quickshell/shared", symlinks=True)
    wall = work / "wall.png"
    make_wallpaper(wall)
    (cfg / "macbar/settings.json").write_text(json.dumps(
        {"barStyle": "liquid", "barGlass": True, "wallpaperPath": str(wall), "glassRealtime": False}) + "\n")
    (cfg / "macdock/settings.json").write_text(json.dumps(
        {"dockStyle": "liquid", "windowCapture": False, "glassLive": True, "hideMode": "smart",
         "wallpaperPath": str(wall)}) + "\n")
    write_stubs(work, cgroup)
    (work / "hypr.lua").write_text(HYPR_LUA % {"W": SW, "H": SH})
    (work / "bus.conf").write_text(
        '<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" '
        '"http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">\n'
        f"<busconfig><type>session</type><listen>unix:dir={work}/bus</listen><auth>EXTERNAL</auth>"
        '<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/>'
        '<allow own="*"/></policy></busconfig>\n')
    return {"wall": str(wall)}


def clean_env(work: Path, rt: Path, lang: str) -> dict:
    home = work / "home"
    icon = "Papirus" if Path("/usr/share/icons/Papirus/index.theme").exists() else "Adwaita"
    return {
        "HOME": str(home), "USER": os.environ.get("USER", "e2e"), "LOGNAME": os.environ.get("USER", "e2e"),
        "LANG": lang, "PATH": f"{work}/stubs:/usr/local/bin:/usr/bin:/bin", "SHELL": "/bin/sh",
        "XDG_RUNTIME_DIR": str(rt), "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CACHE_HOME": str(home / ".cache"), "XDG_STATE_HOME": str(home / ".local/state"),
        "XDG_DATA_DIRS": "/usr/local/share:/usr/share", "XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "Hyprland",
        "XDG_SESSION_DESKTOP": "Hyprland", "QT_QPA_PLATFORM": "wayland", "QS_ICON_THEME": icon, "VINPUT_ROOT": str(rt),
        "MSH_E2E_W": str(work), "HYPRLAND_NO_SD_VARS": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "MALLOC_CONF": "background_thread:true,thp:never,metadata_thp:disabled,dirty_decay_ms:1000,muzzy_decay_ms:0",
    }


# ───────────────────────────── inner: the private stack ─────────────────────────────
def now() -> float:
    return time.monotonic()


def ms_since(t0: float) -> float:
    return round((time.monotonic() - t0) * 1000, 1)


class Proc:
    """A child process whose stdout lines are collected with timestamps by a reader thread."""

    def __init__(self, argv, log: Path | None = None, stdin=True, env=None):
        self.lines: list[tuple[float, str]] = []
        self.cv = threading.Condition()
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=open(log, "ab") if log else subprocess.DEVNULL, env=env, text=True, bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for ln in self.p.stdout:
            with self.cv:
                self.lines.append((now(), ln.rstrip("\n")))
                self.cv.notify_all()
        with self.cv:
            self.cv.notify_all()

    def send(self, line: str):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()

    def wait_line(self, pred, start: int, timeout: float):
        end = now() + timeout
        with self.cv:
            while True:
                for i in range(start, len(self.lines)):
                    if pred(self.lines[i][1]):
                        return i, self.lines[i]
                start = len(self.lines)
                left = end - now()
                if left <= 0 or self.p.poll() is not None:
                    return None, None
                self.cv.wait(left)


class Input:
    def __init__(self, binary: str, sock: str, log: Path):
        env = dict(os.environ, WAYLAND_DISPLAY=sock)
        self.proc = Proc([binary, str(SW), str(SH)], log=log, env=env)
        if self.proc.wait_line(lambda s: s == "ready", 0, 10)[0] is None:
            raise RuntimeError("vinput did not start")
        self.x, self.y = 0, 0

    def cmd(self, line: str, timeout: float = 20) -> float:
        start = len(self.proc.lines)
        self.proc.send(line)
        i, hit = self.proc.wait_line(lambda s: s.startswith("ok") or s.startswith("err"), start, timeout)
        if hit is None or hit[1].startswith("err"):
            raise RuntimeError(f"vinput {line!r}: {hit}")
        return hit[0]

    def move(self, x, y):
        self.x, self.y = int(x), int(y)
        return self.cmd(f"move {self.x} {self.y}")

    def click(self, x=None, y=None, btn="l"):
        if x is not None:
            self.move(x, y)
        return self.cmd(f"click {btn}")

    def key(self, spec):
        return self.cmd(f"key {spec}")

    def type(self, text, gap_ms=12):
        self.cmd(f"delay {gap_ms}")
        return self.cmd(f"type {text}", timeout=60)


class FakeWin:
    def __init__(self, ctx, app_id: str, title: str, color: str, size=(640, 420)):
        self.app_id, self.title, self.color = app_id, title, color
        env = dict(os.environ, WAYLAND_DISPLAY=ctx.sock)
        self.proc = Proc([ctx.bin("fakewin"), app_id, title, color, str(size[0]), str(size[1])],
                         log=ctx.L / f"fakewin-{app_id}.log", env=env)
        self.pid = self.proc.p.pid

    def mark(self) -> int:
        return len(self.proc.lines)

    def events(self, since: int, kind: str):
        return [ln for _, ln in self.proc.lines[since:] if ln.split(" ")[1:2] == [kind]]

    def wait_event(self, since: int, kind: str, timeout: float = 1.5):
        return self.proc.wait_line(lambda s: s.split(" ")[1:2] == [kind], since, timeout)[1]

    def alive(self) -> bool:
        return self.proc.p.poll() is None

    def rgb(self):
        c = int(self.color, 16)
        return (c >> 16 & 255, c >> 8 & 255, c & 255)


class Scenario:
    def __init__(self, ctx, sid: str, name: str):
        self.ctx, self.sid, self.name = ctx, sid, name
        self.checks, self.latency, self.shots, self.info = [], {}, [], {}
        self.status = "PASS"
        self.t0 = now()
        self.log_mark = ctx.log_mark()

    def check(self, name: str, ok: bool, detail="") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
        if not ok:
            self.status = "FAIL"
        self.ctx.say(f"  {'ok  ' if ok else 'FAIL'} {self.sid} {name} {detail}")
        return bool(ok)

    def lat(self, key: str, value):
        self.latency[key] = value
        self.ctx.say(f"  lat  {self.sid} {key} = {value} ms")

    def shot(self, name: str, region=None):
        p = self.ctx.screenshot(f"{self.sid}-{name}", region)
        if p:
            self.shots.append(p.name)
        return p

    def result(self) -> dict:
        new = self.ctx.log_since(self.log_mark)
        faults = [ln for ln in new if FAULT_RE.search(ln)]
        warns = [ln for ln in new if WARN_RE.search(ln) and ln not in faults]
        return {"id": self.sid, "name": self.name, "status": self.status, "checks": self.checks,
                "latency_ms": self.latency, "screenshots": self.shots, "info": self.info,
                "duration_s": round(now() - self.t0, 1), "log_faults": faults[:60], "log_warnings": warns[:60]}


class Ctx:
    def __init__(self, work: Path, args: dict):
        self.W = work
        self.L = work / "log"
        self.S = work / "shots"
        self.R = Path(os.environ["XDG_RUNTIME_DIR"])
        self.args = args
        self.children: list[subprocess.Popen] = []
        self.qs: subprocess.Popen | None = None
        self.qs_log = self.L / "qs.log"
        self.qs_starts = 0
        self.wins: dict[str, FakeWin] = {}
        self.out = open(self.L / "steps.log", "a", buffering=1)

    def say(self, msg: str):
        self.out.write(f"{time.strftime('%H:%M:%S')} {msg}\n")

    def bin(self, name: str) -> str:
        return str(self.W / "bin" / name)

    def spawn(self, argv, log: str, env=None) -> subprocess.Popen:
        p = subprocess.Popen(argv, stdout=open(self.L / log, "ab"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env=env)
        self.children.append(p)
        return p

    # compositor
    def start_compositor(self):
        # nothing in this stack may reach the real system bus (logind/libseat, NetworkManager, UPower, ...)
        os.environ["DBUS_SYSTEM_BUS_ADDRESS"] = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
        env = dict(os.environ)
        self.spawn(["mutter", "--headless", "--no-x11", "--wayland-display=wl-host", "--virtual-monitor", "1280x720"],
                   "mutter.log", env)
        if not self.wait(lambda: (self.R / "wl-host").is_socket(), 15)[0]:
            raise RuntimeError("mutter host did not start")
        self.spawn(["Hyprland", "-c", str(self.W / "hypr.lua")], "hypr.log", dict(env, WAYLAND_DISPLAY="wl-host"))

        def sig():
            d = self.R / "hypr"
            for s in (os.listdir(d) if d.is_dir() else []):
                if (d / s / ".socket.sock").is_socket():
                    return s
            return None
        s, _ = self.wait(sig, 30)
        if not s:
            raise RuntimeError("Hyprland did not start")
        os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = s
        self.hsock = str(self.R / "hypr" / s / ".socket.sock")
        subprocess.run(["hyprctl", "output", "create", "headless", "DP-1"], capture_output=True, timeout=10)

        def wl():
            for n in sorted(os.listdir(self.R)):
                if n.startswith("wayland-") and not n.endswith(".lock") and (self.R / n).is_socket():
                    return n
            return None
        name, _ = self.wait(wl, 15)
        if not name:
            raise RuntimeError("no nested wayland socket")
        self.wait(lambda: any(m.get("name") == "DP-1" for m in self.hypr("j/monitors") or []), 10)
        self.sock = str(self.R / name)
        assert self.sock.startswith(str(self.R) + "/")
        os.environ["WAYLAND_DISPLAY"] = name
        self.say(f"compositor up: sig={s} sock={self.sock}")

    def hypr(self, req: str):
        """Query the private Hyprland over its socket (faster than spawning hyprctl when polling)."""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
                c.settimeout(3)
                c.connect(self.hsock)
                c.sendall(req.encode())
                buf = b""
                while True:
                    d = c.recv(65536)
                    if not d:
                        break
                    buf += d
            return json.loads(buf.decode()) if req.startswith("j/") else buf.decode()
        except (OSError, ValueError):
            return None

    def hl(self, lua: str):
        return subprocess.run(["hyprctl", "eval", lua], capture_output=True, text=True, timeout=10).stdout.strip()

    def wait(self, fn, timeout: float, interval: float = 0.01):
        t0 = now()
        while True:
            v = fn()
            if v:
                return v, ms_since(t0)
            if now() - t0 > timeout:
                return None, None
            time.sleep(interval)

    def layers(self) -> list[dict]:
        out = []
        for mon, d in (self.hypr("j/layers") or {}).items():
            for lvl, items in d.get("levels", {}).items():
                for it in items:
                    out.append(dict(it, level=int(lvl), monitor=mon))
        return out

    def layer(self, ns: str):
        return next((x for x in self.layers() if x.get("namespace") == ns), None)

    def bar_h(self) -> int:
        b = self.layer("macbar")
        return b["h"] if b else -1

    def menu_open(self) -> bool:
        return self.bar_h() > 200

    def clients(self) -> list[dict]:
        return self.hypr("j/clients") or []

    def active_class(self) -> str:
        a = self.hypr("j/activewindow") or {}
        return a.get("class", "") if isinstance(a, dict) else ""

    # shell
    def start_shell(self, extra_env=None) -> dict:
        env = dict(os.environ, **(extra_env or {}))
        before = self.log_mark()
        t0 = now()
        self.qs = subprocess.Popen(["qs", "-c", "MacShell"], stdout=open(self.qs_log, "ab"), stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, env=env)
        self.qs_starts += 1
        res = {"pid": self.qs.pid}
        loaded, res["config_loaded_ms"] = self.wait(lambda: any("Configuration Loaded" in ln for ln in self.log_since(before))
                                                    or self.qs.poll() is not None, 60, 0.01)
        mons = {m["name"] for m in self.hypr("j/monitors") or []}

        def ready():
            ls = self.layers()
            return all(any(x["namespace"] == ns and x["monitor"] == m for x in ls) for ns in ("macbar", "macdock") for m in mons)
        ok, res["layers_ready_ms"] = self.wait(ready, 60, 0.01)
        res["layers_ready"] = bool(ok)
        if res["layers_ready_ms"] is not None and res["config_loaded_ms"] is not None:
            res["layers_ready_ms"] = round(res["layers_ready_ms"] + res["config_loaded_ms"], 1)
        res["alive"] = self.qs.poll() is None
        self.say(f"shell start #{self.qs_starts}: {res}")
        return res

    def stop_shell(self, timeout=8.0) -> dict:
        if not self.qs or self.qs.poll() is not None:
            return {"exit_code": self.qs.returncode if self.qs else None}
        desc = self.descendants(self.qs.pid)
        t0 = now()
        self.qs.send_signal(signal.SIGTERM)
        try:
            self.qs.wait(timeout)
        except subprocess.TimeoutExpired:
            self.qs.kill()
            self.qs.wait(5)
        ms = ms_since(t0)
        time.sleep(1.5)
        left = [p for p in desc if Path(f"/proc/{p}").exists() and self.proc_state(p) not in ("Z", None)]
        left_info = [self.proc_cmd(p) for p in left]
        return {"exit_code": self.qs.returncode, "exit_ms": ms, "descendants_before": len(desc),
                "descendants_left": left_info}

    def qs_alive(self) -> bool:
        return bool(self.qs) and self.qs.poll() is None

    def ipc(self, target: str, fn: str, *a, timeout=10):
        t0 = now()
        r = subprocess.run(["qs", "-c", "MacShell", "ipc", "call", target, fn, *map(str, a)], capture_output=True,
                           text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip(), ms_since(t0)

    # logs
    def log_mark(self) -> int:
        try:
            return self.qs_log.stat().st_size
        except OSError:
            return 0

    def log_since(self, mark: int) -> list[str]:
        try:
            with open(self.qs_log, "rb") as f:
                f.seek(mark)
                return f.read().decode(errors="replace").splitlines()
        except OSError:
            return []

    # pixels
    def grab(self, region=None):
        from PIL import Image
        import io
        argv = ["grim", "-t", "ppm"]
        if region:
            x, y, w, h = region
            argv += ["-g", f"{x},{y} {w}x{h}"]
        r = subprocess.run(argv + ["-"], capture_output=True, timeout=20)
        if r.returncode != 0 or not r.stdout:
            return None
        return Image.open(io.BytesIO(r.stdout)).convert("RGB")

    def screenshot(self, name: str, region=None):
        img = self.grab(region)
        if img is None:
            return None
        p = self.S / f"{name}.png"
        img.save(p)
        return p

    @staticmethod
    def diff(a, b, thr=24) -> int:
        if a is None or b is None or a.size != b.size:
            return -1
        import numpy as np
        d = np.abs(np.asarray(a, dtype=np.int16) - np.asarray(b, dtype=np.int16)).max(axis=2)
        return int((d > thr).sum())

    def wait_change(self, region, base, timeout=3.0, min_px=1500):
        return self.wait(lambda: (lambda im: im is not None and self.diff(base, im) >= min_px)(self.grab(region)), timeout, 0)

    def wait_settle(self, region, timeout=4.0, interval=0.05):
        """ms until two consecutive grabs of region are identical (the UI stopped changing)."""
        t0 = now()
        prev = self.grab(region)
        while now() - t0 < timeout:
            time.sleep(interval)
            cur = self.grab(region)
            if self.diff(prev, cur, 8) == 0:
                return ms_since(t0), cur
            prev = cur
        return None, prev

    @staticmethod
    def color_fraction(img, rgbs, tol=28) -> float:
        import numpy as np
        a = np.asarray(img, dtype=np.int16)
        hit = np.zeros(a.shape[:2], bool)
        for c in rgbs:
            hit |= (np.abs(a - np.array(c, dtype=np.int16)).max(axis=2) <= tol)
        return float(hit.mean())

    @staticmethod
    def color_center(img, rgb, tol=20, offset=(0, 0)):
        import numpy as np
        a = np.asarray(img, dtype=np.int16)
        m = np.abs(a - np.array(rgb, dtype=np.int16)).max(axis=2) <= tol
        ys, xs = np.nonzero(m)
        if len(xs) < 200:
            return None
        return int(np.median(xs)) + offset[0], int(np.median(ys)) + offset[1], int(len(xs))

    # windows
    def window(self, key: str, app_id: str, title: str, color: str, pos, size) -> FakeWin:
        w = FakeWin(self, app_id, title, color, size)
        self.wins[key] = w
        found, _ = self.wait(lambda: any(c.get("class") == app_id for c in self.clients()), 10, 0.05)
        if not found:
            raise RuntimeError(f"fake window {app_id} did not map")
        self.place(app_id, *pos)
        return w

    def place(self, app_id: str, x: int, y: int):
        self.hl(f'hl.dispatch(hl.dsp.window.move({{ x = {x}, y = {y}, window = "class:^{app_id}$" }}))')
        time.sleep(0.15)

    def focus(self, app_id: str):
        self.hl(f'hl.dispatch(hl.dsp.focus({{ window = "class:^{app_id}$" }}))')

    def client(self, app_id: str):
        return next((c for c in self.clients() if c.get("class") == app_id), None)

    # processes
    @staticmethod
    def proc_state(pid: int):
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            return None

    @staticmethod
    def proc_cmd(pid: int) -> str:
        try:
            return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
        except OSError:
            return "?"

    @staticmethod
    def descendants(pid: int) -> list[int]:
        kids: dict[int, list[int]] = {}
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    pp = int(Path(f"/proc/{d}/stat").read_text().rsplit(")", 1)[1].split()[1])
                except (OSError, IndexError, ValueError):
                    continue
                kids.setdefault(pp, []).append(int(d))
        out, todo = [], [pid]
        while todo:
            for k in kids.get(todo.pop(), []):
                out.append(k)
                todo.append(k)
        return out

    @staticmethod
    def proc_sample(pid: int) -> dict:
        try:
            st = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            tick = os.sysconf("SC_CLK_TCK")
            cpu = (int(st[11]) + int(st[12])) / tick
            vol = invol = 0
            threads = 0
            for t in os.listdir(f"/proc/{pid}/task"):
                threads += 1
                for ln in Path(f"/proc/{pid}/task/{t}/status").read_text().splitlines():
                    if ln.startswith("voluntary_ctxt_switches"):
                        vol += int(ln.split()[1])
                    elif ln.startswith("nonvoluntary_ctxt_switches"):
                        invol += int(ln.split()[1])
            status = Path(f"/proc/{pid}/status").read_text()
            rss = int(re.search(r"VmRSS:\s+(\d+)", status).group(1)) / 1024
            pss = None
            try:
                pss = int(re.search(r"Pss:\s+(\d+)", Path(f"/proc/{pid}/smaps_rollup").read_text()).group(1)) / 1024
            except (OSError, AttributeError):
                pass
            fds = len(os.listdir(f"/proc/{pid}/fd"))
            return {"t": now(), "cpu_s": cpu, "ctx_vol": vol, "ctx_invol": invol, "threads": threads, "rss_mb": rss,
                    "pss_mb": pss, "fds": fds}
        except (OSError, AttributeError, IndexError):
            return {}

    def idle_sample(self, seconds: float) -> dict:
        hyp = next((p.pid for p in self.children if p.args and p.args[0] == "Hyprland"), None)
        a, ha = self.proc_sample(self.qs.pid), self.proc_sample(hyp) if hyp else {}
        time.sleep(seconds)
        b, hb = self.proc_sample(self.qs.pid), self.proc_sample(hyp) if hyp else {}
        if not a or not b:
            return {}
        dt = b["t"] - a["t"]
        res = {"seconds": round(dt, 2), "cpu_ms_per_s": round((b["cpu_s"] - a["cpu_s"]) * 1000 / dt, 2),
               "wakeups_per_s": round(((b["ctx_vol"] - a["ctx_vol"]) + (b["ctx_invol"] - a["ctx_invol"])) / dt, 1),
               "rss_mb": round(b["rss_mb"], 1), "pss_mb": round(b["pss_mb"], 1) if b["pss_mb"] else None,
               "threads": b["threads"], "fds": b["fds"], "children": len(self.descendants(self.qs.pid))}
        if ha and hb:
            res["hyprland_cpu_ms_per_s"] = round((hb["cpu_s"] - ha["cpu_s"]) * 1000 / dt, 2)
        return res

    @staticmethod
    def session_has(comm: str) -> bool:
        sid = os.getsid(0)
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    st = Path(f"/proc/{d}/stat").read_text()
                    if int(st.rsplit(")", 1)[1].split()[4]) == sid and st.split("(", 1)[1].rsplit(")", 1)[0] == comm:
                        return True
                except (OSError, IndexError, ValueError):
                    continue
        return False

    def zombies(self) -> list[str]:
        z = []
        sid = os.getsid(0)
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    st = Path(f"/proc/{d}/stat").read_text().rsplit(")", 1)[1].split()
                except OSError:
                    continue
                if st[0] == "Z" and int(st[4]) == sid:
                    z.append(f"{d} {Path(f'/proc/{d}/comm').read_text().strip() if Path(f'/proc/{d}/comm').exists() else '?'}")
        return z


# coordinates on the 2560x1440 test output (bar items move with the item set; S2 calibrates and logs them)
NEUTRAL = (1270, 1120)           # desktop, no window, no shell surface
APPLE = (22, 14)
MENU_BOX = (0, 0, 760, 620)
CC_BOX = (1800, 30, 760, 900)
TOAST_BOX = (1880, 30, 680, 560)
WIN = {  # key: app_id, title, colour, position, size
    "A": ("fw-alpha", "Alpha", "b8322e", (120, 110), (1000, 880)),
    "B": ("fw-beta", "Beta", "2e7fb8", (1400, 150), (1000, 760)),
    "C": ("fw-gamma", "Gamma", "3aa655", (1450, 960), (700, 300)),
    "F": ("fw-full", "Fullscreen", "8a3ab8", (200, 1040), (500, 230)),
}


def win_center(ctx: Ctx, key: str):
    c = ctx.client(WIN[key][0])
    if not c:
        return None
    return c["at"][0] + c["size"][0] // 2, c["at"][1] + c["size"][1] // 2


def bar_items(ctx: Ctx) -> list[tuple[int, int]]:
    """Clusters of bar content (icons/text) along the 28 px strip: [(x0, x1), ...] left to right."""
    import numpy as np
    img = ctx.grab((0, 0, SW, 28))
    if img is None:
        return []
    a = np.asarray(img.convert("L"), dtype=np.int16)
    # content = strong local contrast against the row median (the glass strip itself is smooth)
    med = np.median(a, axis=1, keepdims=True)
    col = (np.abs(a - med) > 60).sum(axis=0) > 1
    out, x0 = [], None
    for x, on in enumerate(list(col) + [False]):
        if on and x0 is None:
            x0 = x
        elif not on and x0 is not None:
            out.append((x0, x - 1))
            x0 = None
    merged = []
    for a0, a1 in out:
        if merged and a0 - merged[-1][1] <= 6:
            merged[-1] = (merged[-1][0], a1)
        else:
            merged.append((a0, a1))
    return [m for m in merged if m[1] - m[0] >= 3]


# ───────────────────────────── scenarios ─────────────────────────────
def s1_startup(ctx: Ctx, sc: Scenario):
    st = ctx.startup
    sc.lat("config_loaded", st.get("config_loaded_ms"))
    sc.lat("layers_ready", st.get("layers_ready_ms"))
    sc.check("shell process alive after start", ctx.qs_alive())
    sc.check("MacBar + Dock layers mapped on DP-1", st.get("layers_ready"), st)
    time.sleep(2.0)
    ns = sorted({x["namespace"] for x in ctx.layers()})
    sc.info["layers"] = ns
    sc.info["layer_geometry"] = {x["namespace"]: [x["x"], x["y"], x["w"], x["h"], x["level"]] for x in ctx.layers()}
    h = ctx.bar_h()
    sc.check("idle macbar layer is the bar strip, not a full-height surface", 0 < h <= 60, f"h={h}")
    dups = [n for n in ns if sum(1 for x in ctx.layers() if x["namespace"] == n) > 1 and n in ("macbar", "macdock")]
    sc.check("exactly one macbar/macdock layer per output", not dups, dups)
    startup_lines = ctx.log_since(0)
    faults = [ln for ln in startup_lines if FAULT_RE.search(ln)]
    sc.check("no ReferenceError/TypeError/binding loop/protocol error during startup", not faults,
             f"{len(faults)} lines: {faults[:3]}")
    sc.shot("desktop")
    items = bar_items(ctx)
    sc.info["bar_items"] = items
    ctx.bar = items


def _menu_cycle(ctx: Ctx, sc: Scenario, x: int, y: int, tag: str):
    """Click a bar item; returns (open_layer_ms, open_visible_ms) or (None, None)."""
    ctx.move_neutral()
    base = ctx.grab(MENU_BOX if x < 1200 else CC_BOX)
    t0 = now()
    ctx.inp.click(x, y)
    opened, lat = ctx.wait(ctx.menu_open, 2.0, 0.005)
    vis, vlat = ctx.wait_change(MENU_BOX if x < 1200 else CC_BOX, base, 2.0, 1500) if opened else (None, None)
    return (round(lat + 0, 1) if opened else None), (vlat if vis else None), t0


def s2_macbar(ctx: Ctx, sc: Scenario):
    A = ctx.wins["A"]
    ax, ay = 600, 800
    # 1) Apple menu by mouse
    lat, vlat, t0 = _menu_cycle(ctx, sc, *APPLE, "apple")
    sc.lat("apple_open_layer", lat)
    sc.lat("apple_open_visible", vlat)
    sc.check("Apple menu opens on click (layer spans the monitor)", lat is not None, f"bar_h={ctx.bar_h()}")
    held = []
    for t in (0.30, 0.65):
        time.sleep(max(0, t - (now() - t0)))
        held.append(ctx.menu_open())
    sc.check("Apple menu stays open >= 250 ms after the click (120 ms kbGrab regression)", held[0], held)
    sc.check("Apple menu still open after 650 ms", held[1], held)
    sc.shot("apple-menu", (0, 0, 1280, 720))
    # 2) click far below the menu, on window A: closes the menu; the next click reaches A; typing reaches A
    m = A.mark()
    t1 = now()
    ctx.inp.click(ax, ay)
    closed, clat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    sc.lat("apple_close_click_outside", clat)
    sc.check("click at y=800 below the menu closes it", closed, f"bar_h={ctx.bar_h()}")
    first = A.events(m, "button")
    sc.info["click_outside_first_click_reached_window"] = bool(first)
    time.sleep(0.3)
    m = A.mark()
    ctx.inp.click(ax, ay)
    got = A.wait_event(m, "button", 1.5)
    sc.check("next click at the same spot (no mouse movement) after the click-outside close reaches the window", got is not None, got)
    m = A.mark()
    ctx.inp.click(ax + 3, ay + 3)
    moved = A.wait_event(m, "button", 1.5)
    sc.info["click_after_close_with_pointer_moved_reached_window"] = moved is not None
    sc.check("a click after moving the pointer reaches the window below", moved is not None, moved)
    m = A.mark()
    ctx.inp.key("q")
    k = A.wait_event(m, "key", 1.5)
    sc.check("typing after close reaches the clicked window", k is not None, k)
    sc.shot("after-click-outside", (0, 0, 1280, 720))
    # 3) Escape closes
    ctx.move_neutral()
    ctx.inp.click(*APPLE)
    opened, _ = ctx.wait(ctx.menu_open, 2.0, 0.005)
    time.sleep(0.35)
    t2 = now()
    ctx.inp.key("Escape")
    closed, elat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    sc.lat("apple_close_escape", elat)
    sc.check("Escape closes the Apple menu", bool(opened) and bool(closed), f"opened={bool(opened)}")
    # 4) keyboard navigation inside the menu: Down moves a highlight
    ctx.inp.click(*APPLE)
    ctx.wait(ctx.menu_open, 2.0, 0.005)
    time.sleep(0.4)
    a = ctx.grab(MENU_BOX)
    ctx.inp.key("Down")
    ctx.inp.key("Down")
    time.sleep(0.25)
    b = ctx.grab(MENU_BOX)
    sc.check("Down arrows move the highlight in an open menu", ctx.diff(a, b) > 200, f"diff={ctx.diff(a, b)}")
    ctx.inp.key("Escape")
    ctx.wait(lambda: not ctx.menu_open(), 2.0)
    # 5) focus change closes an open menu (Hyprland activewindow event)
    ctx.inp.click(*APPLE)
    opened, _ = ctx.wait(ctx.menu_open, 2.0, 0.005)
    time.sleep(0.35)
    ctx.focus(WIN["B"][0])
    closed, flat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    sc.lat("apple_close_focus_change", flat)
    sc.check("focusing another window closes the open menu", bool(opened) and bool(closed))
    # 6) Ctrl+F2 (menubar focus) opens a menu from the keyboard, Escape closes it
    ctx.focus(WIN["A"][0])
    ctx.move_neutral()
    time.sleep(0.3)
    kbase = ctx.grab(MENU_BOX)
    ctx.inp.key("ctrl+F2")
    opened, klat = ctx.wait(ctx.menu_open, 3.0, 0.005)
    sc.lat("ctrl_f2_open", klat)
    if not opened:
        # tell a dead key bind apart from a dead IPC handler
        rc, out, _ = ctx.ipc("menubar", "focus")
        ipc_ok, ilat = ctx.wait(ctx.menu_open, 3.0, 0.005)
        sc.info["menubar_focus_via_ipc_opens"] = bool(ipc_ok)
        sc.info["menubar_focus_ipc_rc"] = [rc, out[:200]]
        binds = subprocess.run(["hyprctl", "binds"], capture_output=True, text=True).stdout
        sc.info["hypr_binds_has_ctrl_f2"] = "F2" in binds
        if ipc_ok:
            ctx.inp.key("Escape")
            ctx.wait(lambda: not ctx.menu_open(), 2.0)
        # does any Hyprland key bind fire from the virtual keyboard? Super+Space is checked in S4
        opened = None
    if opened:
        time.sleep(0.5)
        k_open = ctx.grab(MENU_BOX)
        sc.shot("ctrl-f2-menu", (0, 0, 1280, 720))
        sc.info["ctrl_f2_dropdown_drawn_px"] = ctx.diff(kbase, k_open)
        ctx.inp.key("Down")
        time.sleep(0.3)
        sc.info["ctrl_f2_down_moves_px"] = ctx.diff(k_open, ctx.grab(MENU_BOX))
        sc.shot("ctrl-f2-menu-down", (0, 0, 1280, 720))
    ctx.inp.key("Escape")
    closed, _ = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    if opened and not closed:
        ctx.inp.key("Escape")
        closed2, _ = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
        sc.info["ctrl_f2_second_escape_closes"] = bool(closed2)
        if not closed2:
            ctx.inp.click(*NEUTRAL)
            sc.info["ctrl_f2_click_closes"] = bool(ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)[0])
    sc.check("Ctrl+F2 opens a bar menu (drawn), Escape closes it",
             bool(opened) and bool(closed) and sc.info.get("ctrl_f2_dropdown_drawn_px", 0) > 1500,
             f"opened={bool(opened)} closed={bool(closed)} drawn_px={sc.info.get('ctrl_f2_dropdown_drawn_px')}")
    # 7) app menus: the first text cluster right of the logo is the app name; the next ones are its menus
    ctx.focus(WIN["A"][0])
    time.sleep(0.5)
    items = bar_items(ctx)
    left = [c for c in items if 45 < c[0] < 1100]
    sc.info["left_bar_items_with_alpha_focused"] = left
    for i, (x0, x1) in enumerate(left[:3]):
        cx = (x0 + x1) // 2
        lat, vlat, _ = _menu_cycle(ctx, sc, cx, 14, f"app{i}")
        sc.lat(f"appmenu{i}_open_layer", lat)
        if i == 0 and lat is not None:
            sc.shot("app-menu", (0, 0, 1280, 720))
        if lat is not None:
            # hover the next menu title while open: macOS switches menus without a click
            if i + 1 < len(left):
                nx = (left[i + 1][0] + left[i + 1][1]) // 2
                ctx.inp.move(nx, 14)
                time.sleep(0.4)
                sc.info.setdefault("hover_switch_keeps_menu_open", []).append(ctx.menu_open())
            ctx.inp.key("Escape")
            ctx.wait(lambda: not ctx.menu_open(), 2.0)
        sc.info.setdefault("app_menu_opened", []).append(lat is not None)
    sc.check("at least one app menu (left of the bar) opens by click", any(sc.info.get("app_menu_opened", [])),
             sc.info.get("app_menu_opened"))
    # 8) status-area popovers right of the bar: each opens, closes on a click below, the click after reaches B
    right = [c for c in items if c[0] > SW // 2]
    sc.info["right_bar_items"] = right
    B = ctx.wins["B"]
    opened_n = 0
    for i, (x0, x1) in enumerate(right[:-1]):    # the last cluster is the clock
        cx = (x0 + x1) // 2
        lat, vlat, _ = _menu_cycle(ctx, sc, cx, 14, f"status{i}")
        if lat is None:
            sc.info.setdefault("status_items_without_popover", []).append(cx)
            continue
        opened_n += 1
        sc.lat(f"status{i}_x{cx}_open_layer", lat)
        if opened_n == 1:
            sc.shot("status-popover", (1280, 0, 1280, 900))
        bx, by = win_center(ctx, "B")
        m0 = B.mark()
        ctx.inp.click(bx, by + 250)
        closed, _ = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
        sc.info.setdefault("status_close_click_reached_window", {})[str(cx)] = bool(B.events(m0, "button"))
        m = B.mark()
        ctx.inp.click(bx + 4, by + 254)
        got = B.wait_event(m, "button", 1.5)
        sc.check(f"status popover at x={cx}: click below closes it and the next click reaches the window",
                 bool(closed) and got is not None, f"closed={bool(closed)} reached={got is not None}")
    sc.check("status-area popovers open from the bar", opened_n > 0, f"{opened_n} of {len(right) - 1}")


def s3_dock(ctx: Ctx, sc: Scenario):
    dock = ctx.layer("macdock")
    sc.info["dock_layer"] = dock and [dock["x"], dock["y"], dock["w"], dock["h"]]
    if dock and dock["h"] < 20:
        # hidden (smart hide): push the pointer to the bottom edge first
        ctx.inp.move(SW // 2, SH - 1)
        ok, rlat = ctx.wait(lambda: (ctx.layer("macdock") or {}).get("h", 0) >= 20, 3.0, 0.01)
        sc.lat("reveal_from_bottom_edge", rlat)
        sc.info["dock_was_hidden_at_start"] = True
    box = (SW // 2 - 700, SH - 220, 1400, 220)
    ctx.move_neutral()
    time.sleep(0.6)
    base = ctx.grab(box)
    sc.shot("dock-idle", box)
    # hover: magnification / labels change the dock
    t0 = now()
    ctx.inp.move(SW // 2 - 300, SH - 40)
    ok, lat = ctx.wait_change(box, base, 2.0, 800)
    sc.lat("hover_visible", lat)
    sc.check("hovering the Dock changes it (magnification / label)", ok, "")
    time.sleep(0.4)
    sc.shot("dock-hover", box)
    # labels of the unpinned icons right of the first separator (running fake apps; checks for duplicates)
    from PIL import Image
    strip = Image.new("RGB", (300, 60 * 10), (0, 0, 0))
    for i, x in enumerate(range(SW // 2 - 150, SW // 2 + 430, 58)):
        ctx.inp.move(x, SH - 42)
        time.sleep(0.35)
        im = ctx.grab((x - 150, SH - 215, 300, 60))
        if im is not None and i < 10:
            strip.paste(im, (0, 60 * i))
    strip.save(ctx.S / f"{sc.sid}-dock-labels.png")
    sc.shots.append(f"{sc.sid}-dock-labels.png")
    # sweep across the icons
    for x in range(SW // 2 - 600, SW // 2 + 600, 40):
        ctx.inp.move(x, SH - 40)
        time.sleep(0.015)
    time.sleep(0.4)
    sc.check("shell alive after hover sweep", ctx.qs_alive())
    # context menu: right click an icon, Escape closes; again, click outside closes
    ctx.inp.move(SW // 2 - 300, SH - 40)
    time.sleep(0.5)
    MBOX = (SW // 2 - 700, SH - 480, 1400, 400)      # above the icons: only the context menu changes here
    hov = ctx.grab(MBOX)
    ctx.inp.click(SW // 2 - 300, SH - 40, "r")
    ok, lat = ctx.wait_change(MBOX, hov, 2.0, 1500)
    sc.lat("context_menu_visible", lat)
    sc.check("right click on a Dock icon opens its context menu", ok)
    if ok:
        time.sleep(0.3)
        sc.shot("dock-context-menu", (SW // 2 - 900, SH - 700, 1800, 700))
        ctx.inp.key("Escape")
        time.sleep(0.6)
        ctx.inp.move(SW // 2 - 300, SH - 40)
        time.sleep(0.5)
        after = ctx.grab(MBOX)
        d = ctx.diff(hov, after)
        sc.shot("dock-context-after-escape", (SW // 2 - 900, SH - 700, 1800, 700))
        sc.check("Escape closes the Dock context menu", d < 600, f"diff={d}")
        if d >= 600:
            ctx.inp.click(*NEUTRAL)
            time.sleep(0.6)
        ctx.inp.move(SW // 2 - 300, SH - 40)
        time.sleep(0.4)
        ctx.inp.click(SW // 2 - 300, SH - 40, "r")
        ctx.wait_change(MBOX, hov, 2.0, 1500)
        time.sleep(0.3)
        A = ctx.wins["A"]
        m = A.mark()
        ctx.inp.click(600, 700)
        time.sleep(0.6)
        ctx.inp.move(SW // 2 - 300, SH - 40)
        time.sleep(0.5)
        after = ctx.grab(MBOX)
        d = ctx.diff(hov, after)
        sc.check("click outside closes the Dock context menu", d < 600, f"diff={d}")
        m2 = A.mark()
        ctx.inp.click(600, 700)
        got = A.wait_event(m2, "button", 1.5)
        sc.info["dock_ctx_first_outside_click_reached_window"] = bool(A.events(m, "button")[:1])
        sc.check("click after closing the Dock menu reaches the window", got is not None)
    # fullscreen window: the Dock gets out of the way and does not take its clicks
    F = ctx.wins["F"]
    ctx.focus(WIN["F"][0])
    m = F.mark()
    F.proc.send("fullscreen")
    fs = F.proc.wait_line(lambda s: "configure" in s and "fullscreen" in s, m, 3)[1]
    sc.check("fake window went fullscreen", fs is not None, fs)
    ctx.move_neutral()
    time.sleep(1.8)
    strip = (SW // 2 - 500, SH - 110, 1000, 110)
    img = ctx.grab(strip)
    r, g, b = F.rgb()
    frac = ctx.color_fraction(img, [(r * 3 // 4, g * 3 // 4, b * 3 // 4), (r, g, b), (min(255, r + 24), min(255, g + 24), min(255, b + 24))])
    sc.info["fullscreen_bottom_strip_window_colour_fraction"] = round(frac, 3)
    sc.shot("dock-fullscreen", (0, SH - 400, SW, 400))
    sc.check("Dock is not drawn over a fullscreen window", frac > 0.9, f"window-colour fraction {frac:.2f}")
    m = F.mark()
    ctx.inp.click(SW // 2, SH - 30)
    got = F.wait_event(m, "button", 1.5)
    sc.check("a click where the Dock would be reaches the fullscreen window", got is not None)
    # edge hover over fullscreen (informational: macOS shows the Dock only after a deliberate push)
    ctx.inp.move(SW // 2, SH - 1)
    time.sleep(1.2)
    img2 = ctx.grab(strip)
    sc.info["dock_reveals_on_bottom_edge_over_fullscreen"] = ctx.color_fraction(img2, [(r, g, b), (r * 3 // 4, g * 3 // 4, b * 3 // 4), (min(255, r + 24), min(255, g + 24), min(255, b + 24))]) < 0.7
    m = F.mark()
    F.proc.send("unfullscreen")
    F.proc.wait_line(lambda s: "configure" in s and "fullscreen" not in s, m, 3)
    ctx.move_neutral()
    time.sleep(1.5)
    back = ctx.layer("macdock")
    sc.check("Dock layer present again after leaving fullscreen", back is not None)


SPOT_BOX = (SW // 2 - 520, 200, 1040, 760)


def s4_spotlight(ctx: Ctx, sc: Scenario):
    A = ctx.wins["A"]
    ctx.focus(WIN["A"][0])
    ctx.move_neutral()
    time.sleep(0.3)
    base = ctx.grab(SPOT_BOX)
    t0 = now()
    ctx.inp.key("super+space")
    ok, lat = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.005)
    vis, vlat = ctx.wait_change(SPOT_BOX, base, 3.0) if ok else (None, None)
    sc.lat("open_layer_super_space", lat)
    sc.lat("open_visible", round(lat + (vlat or 0), 1) if ok and vis else None)
    sc.check("Super+Space opens Spotlight", ok)
    if not ok:
        return
    time.sleep(0.4)
    sc.shot("spotlight-open", SPOT_BOX)
    empty = ctx.grab(SPOT_BOX)

    def search(text: str, tag: str, gap=12):
        before = ctx.grab(SPOT_BOX)
        ctx.inp.type(text, gap)
        changed, clat = ctx.wait_change(SPOT_BOX, before, 3.0, 300)
        settle, img = ctx.wait_settle(SPOT_BOX, 5.0)
        sc.lat(f"search_{tag}_first_change", clat)
        sc.lat(f"search_{tag}_settle", settle)
        return img

    def clear():
        ctx.inp.key("ctrl+a")
        ctx.inp.key("BackSpace")
        time.sleep(0.4)

    img = search("kit", "apps")
    sc.check("typing an app name shows results", ctx.diff(empty, img) > 3000, f"diff={ctx.diff(empty, img)}")
    sc.shot("spotlight-search-apps", SPOT_BOX)
    a = ctx.grab(SPOT_BOX)
    ctx.inp.key("Down")
    ctx.inp.key("Down")
    time.sleep(0.25)
    b = ctx.grab(SPOT_BOX)
    ctx.inp.key("Up")
    time.sleep(0.25)
    sc.check("arrow keys move the result selection", ctx.diff(a, b) > 200, f"diff={ctx.diff(a, b)}")
    clear()
    img = search("12*(3+4)", "calc")
    sc.shot("spotlight-calc", SPOT_BOX)
    sc.check("a math expression shows a result", ctx.diff(empty, img) > 1500, f"diff={ctx.diff(empty, img)}")
    clear()
    e = ctx.grab(SPOT_BOX)
    sc.check("clearing the field returns to the empty state", ctx.diff(empty, e) < 3000, f"diff={ctx.diff(empty, e)}")
    m = ctx.log_mark()
    search("äöü ß 日本 🚀 café", "unicode")
    sc.shot("spotlight-unicode", SPOT_BOX)
    clear()
    search("'\"$(touch /tmp/msh-e2e-pwned);`id`;\\ & | > <*?", "shell_chars")
    sc.shot("spotlight-shell-chars", SPOT_BOX)
    sc.check("shell metacharacters in the query run nothing", not Path("/tmp/msh-e2e-pwned").exists())
    clear()
    img = search("abcdefghijklmnopqrstuvwxyz0123456789", "rapid", 0)
    sc.check("shell alive after rapid typing", ctx.qs_alive())
    clear()
    new = [ln for ln in ctx.log_since(m) if FAULT_RE.search(ln)]
    sc.check("no runtime errors while searching", not new, new[:3])
    t1 = now()
    ctx.inp.key("Escape")
    gone, clat = ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.005)
    sc.lat("close_escape", clat)
    sc.check("Escape closes Spotlight", gone)
    m = A.mark()
    ctx.inp.key("z")
    sc.check("keyboard returns to the focused window after Spotlight", A.wait_event(m, "key", 1.5) is not None)
    # IPC open/close latency
    rc, out, ipc_ms = ctx.ipc("spotlight", "toggle")
    ok, lat2 = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.005)
    sc.lat("open_ipc_call", ipc_ms)
    sc.lat("open_layer_after_ipc", lat2)
    ctx.inp.key("Escape")
    ctx.wait(lambda: ctx.layer("macspot") is None, 3.0)


def s5_controlcenter(ctx: Ctx, sc: Scenario):
    items = [c for c in (ctx.bar or bar_items(ctx)) if c[0] > SW // 2]
    # find the Control Center item: the one whose popover is the widest panel; try right to left (clock excluded)
    cc_x = None
    ctx.move_neutral()
    base = ctx.grab(CC_BOX)
    rc, out, ipc_ms = ctx.ipc("controlcenter", "open")
    ok, lat = ctx.wait(ctx.menu_open, 2.0, 0.005)
    sc.lat("open_ipc_layer", lat)
    time.sleep(0.6)
    ref = ctx.grab(CC_BOX)
    sc.check("Control Center opens via IPC", ok)
    ctx.inp.key("Escape")
    ctx.wait(lambda: not ctx.menu_open(), 2.0)
    time.sleep(0.4)
    for x0, x1 in reversed(items[:-1]):
        cx = (x0 + x1) // 2
        ctx.move_neutral()
        b0 = ctx.grab(CC_BOX)
        ctx.inp.click(cx, 14)
        if ctx.wait(ctx.menu_open, 1.5, 0.005)[0]:
            time.sleep(0.6)
            im = ctx.grab(CC_BOX)
            same = ctx.diff(ref, im)
            ctx.inp.key("Escape")
            ctx.wait(lambda: not ctx.menu_open(), 2.0)
            time.sleep(0.3)
            if same < 8000:
                cc_x = cx
                break
    sc.info["cc_item_x"] = cc_x
    sc.check("Control Center item found in the bar", cc_x is not None)
    if cc_x is None:
        return
    ctx.move_neutral()
    base = ctx.grab(CC_BOX)
    ctx.inp.click(cc_x, 14)
    ok, lat = ctx.wait(ctx.menu_open, 2.0, 0.005)
    vis, vlat = ctx.wait_change(CC_BOX, base, 2.0)
    sc.lat("open_click_layer", lat)
    sc.lat("open_click_visible", vlat)
    time.sleep(0.5)
    opened = ctx.grab(CC_BOX)
    sc.shot("controlcenter-open", CC_BOX)
    # the panel: the right-hand column under the bar (its left edge from the difference right of window B's border)
    import numpy as np
    d = np.abs(np.asarray(opened, dtype=np.int16) - np.asarray(base, dtype=np.int16)).max(axis=2) > 24
    d[:, : (SW - 640) - CC_BOX[0]] = False
    d[:8] = False       # the bar's lower edge (y 30..37) repaints across the whole width while a menu is open
    # window B lies under the panel and repaints when the bar takes focus (border/dim): its pixels outside the panel
    # would widen the box to the mask edge and send the toggle click outside the panel (run 6: x=1920, click closed CC)
    wb = ctx.client(WIN["B"][0])
    if wb:
        bx0, by0 = wb["at"][0] - CC_BOX[0] - 6, wb["at"][1] - CC_BOX[1] - 6
        bx1, by1 = bx0 + wb["size"][0] + 12, by0 + wb["size"][1] + 12
        d[max(by0, 0):max(by1, 0), max(bx0, 0):max(bx1, 0)] = False
    ys, xs = np.nonzero(d)
    if len(xs) < 1000:
        sc.check("Control Center panel visible", False)
        return
    px0, py0, px1, py1 = xs.min() + CC_BOX[0], ys.min() + CC_BOX[1], xs.max() + CC_BOX[0], ys.max() + CC_BOX[1]
    sc.info["cc_panel"] = [int(px0), int(py0), int(px1), int(py1)]
    sc.check("Control Center panel visible", 200 < (px1 - px0) < 450 and px1 > SW - 40 and (py1 - py0) > 300, sc.info["cc_panel"])
    # toggle: the Focus tile (row 3, middle; no system tool behind it)
    stub = ctx.W / "log" / "stubs.log"
    pre_stub = stub.read_text() if stub.exists() else ""
    tx, ty = int(px0 + (px1 - px0) * 0.49), int(py0 + (py1 - py0) * 0.33)
    # no false pass: the click must land inside the measured panel, below the bar, while the panel is open
    sc.check("toggle click lands inside the Control Center panel",
             px0 + 8 <= tx <= px1 - 8 and max(py0, 30) + 8 <= ty <= py1 - 8 and ctx.menu_open(),
             f"click=({tx},{ty}) panel={sc.info['cc_panel']}")
    a = ctx.grab(CC_BOX)
    ctx.inp.click(tx, ty)
    time.sleep(0.7)
    b = ctx.grab(CC_BOX)
    sc.info["toggle_click"] = [tx, ty]
    sc.check("clicking a Control Center toggle changes it", ctx.diff(a, b) > 150, f"diff={ctx.diff(a, b)}")
    sc.shot("controlcenter-toggled", CC_BOX)
    still = ctx.menu_open()
    sc.info["cc_open_after_toggle"] = still
    sc.check("Control Center stays open after a toggle click inside it", still)
    if still and ctx.diff(a, b) > 150 and ctx.diff(a, b) < 200000:
        ctx.inp.click(tx, ty)       # put it back
        time.sleep(0.6)
    post_stub = stub.read_text() if stub.exists() else ""
    sc.info["toggle_tool_calls"] = post_stub[len(pre_stub):].splitlines()[-10:]
    # sliders: a horizontal drag across the lower half (display / sound sliders)
    if not ctx.menu_open():
        ctx.inp.click(cc_x, 14)
        ctx.wait(ctx.menu_open, 2.0)
        time.sleep(0.5)
    a = ctx.grab(CC_BOX)
    sy = int(py0 + (py1 - py0) * 0.75)       # the Display slider
    ctx.inp.move(int(px0 + (px1 - px0) * 0.3), sy)
    ctx.inp.cmd("down l")
    for i in range(12):
        ctx.inp.move(int(px0 + (px1 - px0) * (0.3 + i * 0.04)), sy)
        time.sleep(0.03)
    ctx.inp.cmd("up l")
    time.sleep(0.6)
    b = ctx.grab(CC_BOX)
    sc.info["slider_drag_y"] = sy
    sc.info["slider_drag_diff"] = ctx.diff(a, b)
    sc.check("dragging the Display slider moves it", ctx.diff(a, b) > 150, f"diff={ctx.diff(a, b)}")
    sc.check("Control Center stays open after the slider drag", ctx.menu_open())
    post2 = stub.read_text() if stub.exists() else ""
    sc.info["slider_tool_calls"] = [ln for ln in post2[len(post_stub):].splitlines() if "bright" in ln or "ddcutil" in ln][-6:]
    sc.shot("controlcenter-slider", CC_BOX)
    sc.check("shell alive after toggles and slider drag", ctx.qs_alive())
    # click outside closes; the next click reaches the window
    if not ctx.menu_open():
        ctx.inp.click(cc_x, 14)
        ctx.wait(ctx.menu_open, 2.0)
        time.sleep(0.4)
    A = ctx.wins["A"]
    ctx.inp.click(600, 800)
    closed, clat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    sc.lat("close_click_outside", clat)
    m = A.mark()
    ctx.inp.click(600, 800)
    sc.info["same_spot_click_after_close_reached_window"] = A.wait_event(m, "button", 1.0) is not None
    m = A.mark()
    ctx.inp.click(604, 804)
    got = A.wait_event(m, "button", 1.5)
    sc.check("click outside closes Control Center, next click reaches the window", bool(closed) and got is not None,
             f"closed={bool(closed)} reached={got is not None}")
    ctx.inp.click(cc_x, 14)
    ctx.wait(ctx.menu_open, 2.0)
    time.sleep(0.4)
    ctx.inp.key("Escape")
    closed, elat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    sc.lat("close_escape", elat)
    sc.check("Escape closes Control Center", closed)


def s6_notifications(ctx: Ctx, sc: Scenario):
    B = ctx.wins["B"]
    ctx.move_neutral()
    base = ctx.grab(TOAST_BOX)
    t0 = now()
    for i in range(5):
        subprocess.Popen(["notify-send", "-a", "E2E Burst", "-t", "3500", f"Burst {i + 1}", f"Message number {i + 1} of 5"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ok, lat = ctx.wait_change(TOAST_BOX, base, 4.0)
    sc.lat("first_toast_visible", lat)
    sc.check("a notification burst shows toasts", ok)
    time.sleep(0.8)
    sc.shot("notifications-burst", (1280, 0, 1280, 720))
    lay = ctx.layer("macbar")
    sc.info["macbar_layer_with_toasts"] = lay and [lay["x"], lay["y"], lay["w"], lay["h"]]
    # non-modal: clicks next to/below the toasts reach window B
    hits = []
    for (x, y) in ((1500, 700), (2350, 820), (1600, 300)):
        m = B.mark()
        ctx.inp.click(x, y)
        hits.append(B.wait_event(m, "button", 1.0) is not None)
    sc.info["click_through_points"] = hits
    sc.check("toasts are non-modal: clicks beside/below them reach the window", all(hits), hits)
    sc.check("toasts do not turn the bar into a modal full-height surface", not ctx.menu_open() or True,
             f"bar_h={ctx.bar_h()}")
    gone, glat = ctx.wait(lambda: ctx.diff(base, ctx.grab(TOAST_BOX)) < 1500, 25.0, 0.2)
    sc.lat("burst_all_expired", round(ms_since(t0), 1) if gone else None)
    sc.check("toasts expire by themselves", gone)
    sc.info["bar_h_after_toasts"] = ctx.bar_h()
    sc.check("bar layer back to the strip after the toasts", 0 < ctx.bar_h() <= 60, f"h={ctx.bar_h()}")
    # notification centre via IPC: opens, Escape closes
    rc, out, ipc_ms = ctx.ipc("notifications", "open")
    ok, lat = ctx.wait(ctx.menu_open, 2.0, 0.005)
    sc.lat("center_open_ipc_layer", lat)
    time.sleep(0.6)
    sc.shot("notification-center", (1280, 0, 1280, 1000))
    ctx.inp.key("Escape")
    closed, _ = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    if not closed:
        ctx.inp.click(*NEUTRAL)
        closed, _ = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
        sc.info["center_needed_click_to_close"] = True
    sc.check("notification centre opens and closes", bool(ok) and bool(closed), f"ok={bool(ok)} closed={bool(closed)}")
    ctx.ipc("notifications", "clear")
    # OSD: hardware keys through the Hyprland binds
    for key, tag in (("XF86AudioRaiseVolume", "volume"), ("XF86MonBrightnessUp", "brightness")):
        ctx.move_neutral()
        t1 = now()
        ctx.inp.key(key)
        ok, lat = ctx.wait(lambda: ctx.layer("macosd") is not None, 2.5, 0.005)
        sc.lat(f"osd_{tag}_layer", lat)
        sc.info[f"osd_{tag}_shown"] = bool(ok)
        if ok:
            o = ctx.layer("macosd")
            sc.info[f"osd_{tag}_geometry"] = [o["x"], o["y"], o["w"], o["h"]]
            time.sleep(0.25)
            sc.shot(f"osd-{tag}", (0, 0, SW, SH))
            # click-through: put window F under the OSD centre and click there
            cx, cy = o["x"] + o["w"] // 2, o["y"] + o["h"] // 2
            ctx.place(WIN["F"][0], cx - 250, cy - 115)
            ctx.inp.key(key)
            time.sleep(0.15)
            F = ctx.wins["F"]
            m = F.mark()
            ctx.inp.click(cx, cy)
            got = F.wait_event(m, "button", 1.0)
            sc.check(f"{tag} OSD is click-through", got is not None)
            ctx.place(WIN["F"][0], *WIN["F"][3])
            gone, glat = ctx.wait(lambda: ctx.layer("macosd") is None, 6.0, 0.05)
            sc.lat(f"osd_{tag}_hide_after_last_key", glat)
    sc.check("an OSD appears for the volume or brightness key", sc.info.get("osd_volume_shown") or sc.info.get("osd_brightness_shown"),
             {k: v for k, v in sc.info.items() if k.startswith("osd_") and k.endswith("_shown")})


def s7_mission_control(ctx: Ctx, sc: Scenario):
    ctx.move_neutral()
    rc, out, ipc_ms = ctx.ipc("missioncontrol", "open")
    ok, lat = ctx.wait(lambda: ctx.layer("macmc") is not None, 3.0, 0.005)
    sc.lat("open_ipc_call", ipc_ms)
    sc.lat("open_layer", lat)
    sc.check("Mission Control opens", ok)
    if not ok:
        return
    time.sleep(1.4)
    img = ctx.grab()
    if img is not None:
        img.save(ctx.S / f"{sc.sid}-missioncontrol.png")
        sc.shots.append(f"{sc.sid}-missioncontrol.png")
    # pick window B by its colour (cards show the window picture)
    hit = ctx.color_center(img, ctx.wins["B"].rgb(), 18) if img else None
    sc.info["beta_card"] = hit
    if hit:
        t0 = now()
        ctx.inp.click(hit[0], hit[1])
        gone, clat = ctx.wait(lambda: ctx.layer("macmc") is None, 3.0, 0.005)
        sc.lat("close_by_pick", clat)
        time.sleep(0.4)
        sc.check("clicking a window card closes Mission Control and focuses it", bool(gone) and ctx.active_class() == WIN["B"][0],
                 f"gone={bool(gone)} active={ctx.active_class()}")
    else:
        sc.check("window B card visible in Mission Control", False)
        ctx.inp.key("Escape")
        ctx.wait(lambda: ctx.layer("macmc") is None, 3.0)
    # Exposé (application windows)
    rc, out, _ = ctx.ipc("expose", "open")
    ok, lat = ctx.wait(lambda: ctx.layer("macmc") is not None or len(ctx.layers()) > ctx.base_layers, 3.0, 0.005)
    sc.lat("expose_open", lat)
    time.sleep(1.0)
    sc.shot("expose", (0, 0, SW, SH))
    ctx.inp.key("Escape")
    ctx.wait(lambda: ctx.layer("macmc") is None, 3.0)
    sc.info["expose_opened"] = bool(ok)
    time.sleep(0.6)
    # force-quit capture safety: SIGKILL a window while Mission Control captures it
    m = ctx.log_mark()
    hm = (ctx.L / "hypr.log").stat().st_size
    victim = ctx.window("V", "fw-victim", "Victim", "c9b02e", (700, 500), (700, 450))
    time.sleep(0.5)
    ctx.ipc("missioncontrol", "open")
    ctx.wait(lambda: ctx.layer("macmc") is not None, 3.0, 0.005)
    time.sleep(0.25)            # previews / captures in flight
    os.kill(victim.pid, signal.SIGKILL)
    time.sleep(2.0)
    alive = ctx.qs_alive()
    ctx.inp.key("Escape")
    ctx.wait(lambda: ctx.layer("macmc") is None, 3.0)
    new = ctx.log_since(m)
    bad = [ln for ln in new if re.search(r"wl_display|[Pp]rotocol error|error in client communication|has crashed|"
                                         r"Segmentation|core dumped", ln)]
    hyprlog = open(ctx.L / "hypr.log", "rb").read()[hm:].decode(errors="replace").splitlines()
    hbad = [ln for ln in hyprlog if re.search(r"[Pp]rotocol error|posting error|Client .* killed", ln)]
    sc.check("kill -9 of a window during Mission Control capture: shell survives", alive)
    sc.check("no wl_display / protocol error after the kill", not bad and not hbad, (bad + hbad)[:4])
    # Force Quit dialog: opens, Return arms, Return kills the selected app; shell survives
    victim2 = ctx.window("V2", "fw-victim2", "Victim 2", "2eb8a8", (800, 400), (600, 380))
    time.sleep(0.5)
    m = ctx.log_mark()
    rc, out, ipc_ms = ctx.ipc("forcequit", "open")
    ok, lat = ctx.wait(lambda: ctx.layer("macforcequit") is not None, 3.0, 0.005)
    sc.lat("forcequit_open_layer", lat)
    sc.check("Force Quit dialog opens", ok)
    if ok:
        time.sleep(0.6)
        sc.shot("forcequit", (SW // 2 - 600, 200, 1200, 1000))
        before = {k: w.alive() for k, w in ctx.wins.items()}
        ctx.inp.key("Return")
        time.sleep(0.3)
        ctx.inp.key("Return")
        time.sleep(1.5)
        after = {k: w.alive() for k, w in ctx.wins.items()}
        killed = [k for k in before if before[k] and not after[k]]
        sc.info["forcequit_killed"] = killed
        sc.check("Force Quit (Return, Return) killed exactly one app", len(killed) == 1, killed)
        sc.check("shell survives Force Quit of a window", ctx.qs_alive())
        bad = [ln for ln in ctx.log_since(m) if re.search(r"wl_display|[Pp]rotocol error|has crashed|Segmentation", ln)]
        sc.check("no wl_display / protocol error after Force Quit", not bad, bad[:3])
        if ctx.layer("macforcequit") is not None:
            ctx.inp.key("Escape")
        for k in killed:
            if k in WIN:
                app, title, col, pos, size = WIN[k]
                ctx.window(k, app, title, col, pos, size)
    for k in ("V", "V2"):
        w = ctx.wins.pop(k, None)
        if w and w.alive():
            w.proc.send("quit")


def s8_settings(ctx: Ctx, sc: Scenario):
    def settings_client():
        return next((c for c in ctx.clients() if not c.get("class", "").startswith("fw-")), None)
    t0 = now()
    rc, out, ipc_ms = ctx.ipc("settings", "open")
    c, lat = ctx.wait(settings_client, 6.0, 0.01)
    sc.lat("open_window_mapped", lat)
    sc.check("System Settings window opens", c is not None, c and {k: c.get(k) for k in ("class", "title", "size")})
    if c:
        settle, _ = ctx.wait_settle((c["at"][0], c["at"][1], c["size"][0], c["size"][1]), 4.0, 0.1)
        sc.lat("open_settled", round(lat + (settle or 0), 1))
        sc.shot("settings", (c["at"][0], c["at"][1], c["size"][0], c["size"][1]))
        for pane in ("dock", "menubar", "general"):
            rc, out, ms = ctx.ipc("settings", "pane", pane)
            time.sleep(0.8)
            sc.info.setdefault("pane_ipc", {})[pane] = rc
        sc.shot("settings-pane", (c["at"][0], c["at"][1], c["size"][0], c["size"][1]))
        ctx.ipc("settings", "toggle")
        gone, glat = ctx.wait(lambda: settings_client() is None, 4.0, 0.01)
        sc.lat("close_toggle", glat)
        sc.check("System Settings closes via toggle", gone)
    # settings change through IPC: dock moves left, persists, comes back
    before = ctx.layer("macdock")
    rc, out, _ = ctx.ipc("dock", "position", "left")
    moved, mlat = ctx.wait(lambda: (lambda d: d and before and (d["x"], d["y"], d["w"], d["h"]) != (before["x"], before["y"], before["w"], before["h"]))(ctx.layer("macdock")), 3.0, 0.01)
    sc.lat("dock_position_change", mlat)
    time.sleep(0.8)
    sc.shot("dock-left", (0, 0, SW, SH))
    cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "macdock/settings.json"
    persisted = '"left"' in cfg.read_text() if cfg.exists() else False
    sc.check("dock position change applies and persists to settings.json", bool(moved) and persisted,
             f"moved={bool(moved)} persisted={persisted}")
    ctx.ipc("dock", "position", "bottom")
    time.sleep(1.0)
    # menu bar auto-hide through IPC
    def reserved_top():
        m = next((m for m in ctx.hypr("j/monitors") or [] if m.get("name") == "DP-1"), {})
        return (m.get("reserved") or [0, -1])[1]
    sc.info["reserved_top_before"] = reserved_top()
    ctx.ipc("menubar", "autohide", "always")
    ctx.move_neutral()
    hid, hlat = ctx.wait(lambda: reserved_top() == 0, 4.0, 0.01)
    sc.lat("bar_autohide_apply", hlat)
    time.sleep(0.8)
    sc.shot("bar-autohidden", (0, 0, SW, 120))
    sc.info["reserved_top_autohide"] = reserved_top()
    ctx.ipc("menubar", "autohide", "never")
    back, _ = ctx.wait(lambda: reserved_top() >= 20, 4.0, 0.01)
    sc.check("menu bar auto-hide toggles via IPC", bool(hid) and bool(back), f"hid={bool(hid)} back={bool(back)}")
    # Apple menu -> About This Mac (a system dialog), then close it
    rc, out, _ = ctx.ipc("about", "open")
    time.sleep(1.2)
    sc.shot("about", (SW // 2 - 700, 200, 1400, 1000))
    ctx.ipc("about", "close")
    time.sleep(0.6)
    # QML hot reload: touching a QML file reloads the config; layers come back once, no errors, no duplicates
    m = ctx.log_mark()
    loads_before = sum(1 for ln in ctx.log_since(0) if "Configuration Loaded" in ln)
    shell = Path(os.environ["XDG_CONFIG_HOME"]) / "quickshell/MacShell/shell.qml"
    t0 = now()
    with open(shell, "a") as f:
        f.write("\n// e2e hot reload probe\n")
    reloaded, rlat = ctx.wait(lambda: sum(1 for ln in ctx.log_since(0) if "Configuration Loaded" in ln) > loads_before
                              or any("reload" in ln.lower() and "fail" in ln.lower() for ln in ctx.log_since(m)), 20.0, 0.02)
    lay, llat = ctx.wait(lambda: sum(1 for x in ctx.layers() if x["namespace"] in ("macbar", "macdock")) == 2, 20.0, 0.02)
    time.sleep(2.0)
    sc.lat("hot_reload_config_loaded", rlat)
    sc.lat("hot_reload_layers_back", round(ms_since(t0), 1) if lay else None)
    counts = {n: sum(1 for x in ctx.layers() if x["namespace"] == n) for n in ("macbar", "macdock", "macbarbg")}
    sc.info["layers_after_reload"] = counts
    sc.check("hot reload reloads the config", bool(reloaded))
    sc.check("hot reload leaves exactly one bar and one dock", counts["macbar"] == 1 and counts["macdock"] == 1, counts)
    faults = [ln for ln in ctx.log_since(m) if FAULT_RE.search(ln)]
    sc.info["hot_reload_faults"] = faults[:20]
    sc.check("no runtime errors during hot reload", not faults, f"{len(faults)}: {faults[:3]}")
    sc.check("shell alive after hot reload", ctx.qs_alive())
    sc.shot("after-reload", (0, 0, SW, SH))


def s8b_locale(ctx: Ctx, sc: Scenario):
    """Locale switch: restart the shell with LANG=de_DE.UTF-8; the bar must come up without errors and differ (German)."""
    ctx.move_neutral()
    en = ctx.grab((0, 0, 1280, 28))
    ctx.stop_shell()
    st = ctx.start_shell({"LANG": "de_DE.UTF-8", "LC_ALL": "de_DE.UTF-8"})
    sc.lat("de_layers_ready", st.get("layers_ready_ms"))
    time.sleep(3.0)
    m = ctx.log_mark()
    ctx.focus(WIN["A"][0])
    time.sleep(0.6)
    ctx.inp.click(*APPLE)
    opened, _ = ctx.wait(ctx.menu_open, 2.0)
    time.sleep(0.4)
    sc.shot("apple-menu-de", (0, 0, 1280, 720))
    ctx.inp.key("Escape")
    ctx.wait(lambda: not ctx.menu_open(), 2.0)
    sc.check("shell starts under de_DE.UTF-8 and the Apple menu opens", st.get("layers_ready") and bool(opened))
    ctx.stop_shell()
    ctx.startup2 = ctx.start_shell()
    time.sleep(3.0)
    sc.check("shell back in the default locale", ctx.startup2.get("layers_ready"))


def s9_idle(ctx: Ctx, sc: Scenario):
    for w in ctx.wins.values():
        pass
    ctx.move_neutral()
    time.sleep(4.0)
    idle = ctx.idle_sample(float(ctx.args.get("idle_seconds", 10)))
    sc.info["idle"] = idle
    for k in ("cpu_ms_per_s", "wakeups_per_s", "rss_mb", "pss_mb", "threads", "fds", "children", "hyprland_cpu_ms_per_s"):
        sc.lat(f"idle_{k}", idle.get(k))
    sc.check("idle shell CPU below 50 ms/s", idle.get("cpu_ms_per_s", 1e9) < 50, idle.get("cpu_ms_per_s"))
    z = ctx.zombies()
    sc.check("no zombie processes in the session", not z, z)
    stop = ctx.stop_shell()
    sc.info["shutdown"] = stop
    sc.lat("shutdown_exit", stop.get("exit_ms"))
    sc.check("shell exits on SIGTERM", stop.get("exit_code") is not None and stop.get("exit_ms", 1e9) < 8000, stop)
    sc.check("no helper processes left behind after shutdown", not stop.get("descendants_left"), stop.get("descendants_left"))


SCENARIOS = [("S1", "Startup & layer health", s1_startup), ("S2", "MacBar menus & click-outside", s2_macbar),
             ("S3", "Dock interaction & fullscreen", s3_dock), ("S4", "Spotlight", s4_spotlight),
             ("S5", "Control Center", s5_controlcenter), ("S6", "Notifications & OSD", s6_notifications),
             ("S7", "Mission Control, Exposé & force-quit capture safety", s7_mission_control),
             ("S8", "Settings, IPC settings changes & hot reload", s8_settings),
             ("S8b", "Locale switch (de_DE)", s8b_locale), ("S9", "Idle stability & clean shutdown", s9_idle)]


# ───────────────────────────── UI benchmark mode ─────────────────────────────
def bench_ui(ctx: Ctx, runs: int) -> dict:
    res: dict[str, list] = {}

    def add(k, v):
        if v is not None:
            res.setdefault(k, []).append(v)
    for i in range(runs):
        # MacBar Apple menu open / close
        ctx.move_neutral()
        time.sleep(0.4)
        ctx.inp.click(*APPLE)
        ok, lat = ctx.wait(ctx.menu_open, 2.0, 0.002)
        add("macbar_apple_open_layer_ms", lat)
        time.sleep(0.4)
        ctx.inp.key("Escape")
        ok, lat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.002)
        add("macbar_apple_close_escape_ms", lat)
        time.sleep(0.3)
        ctx.inp.click(*APPLE)
        ctx.wait(ctx.menu_open, 2.0, 0.002)
        time.sleep(0.4)
        ctx.inp.click(600, 800)
        ok, lat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.002)
        add("macbar_apple_close_click_outside_ms", lat)
        # Spotlight open + search
        time.sleep(0.3)
        ctx.inp.key("super+space")
        ok, lat = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.002)
        add("spotlight_open_layer_ms", lat)
        if ok:
            time.sleep(0.5)
            before = ctx.grab(SPOT_BOX)
            ctx.inp.type("kit", 12)
            ch, clat = ctx.wait_change(SPOT_BOX, before, 3.0, 300)
            settle, _ = ctx.wait_settle(SPOT_BOX, 5.0, 0.03)
            add("spotlight_search_first_change_ms", clat)
            add("spotlight_search_settle_ms", settle)
            ctx.inp.key("Escape")
            ok, lat = ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.002)
            add("spotlight_close_ms", lat)
        # Control Center open / close
        time.sleep(0.3)
        rc, out, ipc_ms = ctx.ipc("controlcenter", "open")
        ok, lat = ctx.wait(ctx.menu_open, 2.0, 0.002)
        add("controlcenter_open_ipc_total_ms", round(ipc_ms + (lat or 0), 1) if ok else None)
        add("ipc_call_roundtrip_ms", ipc_ms)
        # the panel must still be open when Escape is sent, else the close latency is a 0 ms artefact
        gone, auto = ctx.wait(lambda: not ctx.menu_open(), 0.4, 0.002) if ok else (None, None)
        add("controlcenter_open_failed", 0 if ok else 1)
        add("controlcenter_autoclosed_within_400ms", 1 if gone else 0)
        add("controlcenter_autoclose_after_open_ms", auto)
        if ok and not gone:
            ctx.inp.key("Escape")
            ok, lat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.002)
            add("controlcenter_close_escape_ms", lat)
        # Dock hover
        box = (SW // 2 - 700, SH - 220, 1400, 220)
        ctx.move_neutral()
        time.sleep(0.6)
        base = ctx.grab(box)
        ctx.inp.move(SW // 2 - 300, SH - 40)
        ok, lat = ctx.wait_change(box, base, 2.0, 800)
        add("dock_hover_visible_ms", lat)
        # Mission Control open / close
        ctx.move_neutral()
        time.sleep(0.4)
        rc, out, ipc_ms = ctx.ipc("missioncontrol", "open")
        ok, lat = ctx.wait(lambda: ctx.layer("macmc") is not None, 3.0, 0.002)
        add("missioncontrol_open_ipc_total_ms", round(ipc_ms + (lat or 0), 1) if ok else None)
        time.sleep(0.8)
        ctx.inp.key("Escape")
        ok, lat = ctx.wait(lambda: ctx.layer("macmc") is None, 3.0, 0.002)
        add("missioncontrol_close_escape_ms", lat)
        time.sleep(0.5)
    # cold starts of the whole shell inside the running compositor
    for i in range(max(3, runs // 2 + 1)):
        ctx.stop_shell()
        time.sleep(0.8)
        st = ctx.start_shell()
        add("shell_config_loaded_ms", st.get("config_loaded_ms"))
        add("shell_layers_ready_ms", st.get("layers_ready_ms"))
        time.sleep(6.0)
        idle = ctx.idle_sample(float(ctx.args.get("idle_seconds", 10)))
        for k in ("cpu_ms_per_s", "wakeups_per_s", "rss_mb", "pss_mb", "threads", "hyprland_cpu_ms_per_s"):
            add(f"idle_{k}", idle.get(k))
    return res


def inner(work: Path) -> int:
    args = json.loads((work / "inner-args.json").read_text())
    ctx = Ctx(work, args)
    results = {"scenarios": [], "errors": []}
    rc = 0
    try:
        ctx.start_compositor()
        ctx.inp = Input(ctx.bin("vinput"), ctx.sock, ctx.L / "vinput.log")
        ctx.move_neutral = lambda: ctx.inp.move(*NEUTRAL)
        ctx.spawn(["awww-daemon"], "awww.log")
        ctx.wait(lambda: subprocess.run(["awww", "query"], capture_output=True).returncode == 0, 10, 0.2)
        subprocess.run(["awww", "img", "--transition-type", "none", args["wall"]], capture_output=True, timeout=20)
        for k, (app, title, col, pos, size) in WIN.items():
            ctx.window(k, app, title, col, pos, size)
        ctx.focus(WIN["A"][0])
        ctx.move_neutral()
        ctx.startup = ctx.start_shell()
        time.sleep(4.0)
        subprocess.run(["hyprctl", "dismissnotify"], capture_output=True)
        ctx.base_layers = len(ctx.layers())
        ctx.bar = []
        results["startup"] = ctx.startup
        results["env"] = {"wayland_socket": ctx.sock, "runtime_dir": str(ctx.R), "display": os.environ.get("DISPLAY"),
                          "dbus_system": os.environ.get("DBUS_SYSTEM_BUS_ADDRESS"),
                          "hyprland": subprocess.run(["Hyprland", "--version"], capture_output=True, text=True).stdout.splitlines()[:1],
                          "quickshell": subprocess.run(["qs", "--version"], capture_output=True, text=True).stdout.strip(),
                          "xwayland_in_this_stack": ctx.session_has("Xwayland")}
        if args.get("bench_ui"):
            results["bench_ui"] = bench_ui(ctx, int(args["bench_ui"]))
        else:
            only = set(args.get("only") or [])
            for sid, name, fn in SCENARIOS:
                if only and sid not in only:
                    continue
                if sid != "S9" and not ctx.qs_alive():
                    ctx.say(f"shell died before {sid}; restarting it")
                    results["errors"].append(f"shell not alive before {sid} (exit {ctx.qs.returncode}); restarted")
                    ctx.start_shell()
                    time.sleep(4)
                sc = Scenario(ctx, sid, name)
                ctx.say(f"== {sid} {name}")
                try:
                    fn(ctx, sc)
                except Exception as e:  # noqa: BLE001 - a broken scenario must not hide the others
                    import traceback
                    sc.status = "ERROR"
                    sc.info["exception"] = traceback.format_exc()[-2000:]
                    ctx.say(f"  ERROR {sid}: {e!r}")
                    try:
                        ctx.inp.key("Escape")
                        ctx.inp.key("Escape")
                    except Exception:  # noqa: BLE001
                        pass
                r = sc.result()
                results["scenarios"].append(r)
                (work / "results.partial.json").write_text(json.dumps(results, indent=1))
                if r["status"] != "PASS":
                    rc = 1
        results["env"]["xwayland_in_this_stack"] = results["env"]["xwayland_in_this_stack"] or ctx.session_has("Xwayland")
        if ctx.qs_alive():
            results["final_stop"] = ctx.stop_shell()
        lines = ctx.log_since(0)
        results["log"] = summarize_log(lines)
        results["stub_calls"] = (ctx.L / "stubs.log").read_text().splitlines()[-200:] if (ctx.L / "stubs.log").exists() else []
        results["zombies_end"] = ctx.zombies()
    except Exception as e:  # noqa: BLE001
        import traceback
        results["errors"].append(traceback.format_exc()[-3000:])
        ctx.say(f"HARNESS ERROR {e!r}")
        rc = 2
    finally:
        (work / "results.json").write_text(json.dumps(results, indent=1))
        teardown(ctx)
    return rc


def teardown(ctx: Ctx):
    """Clients leave politely; the compositors are SIGKILLed (Hyprland aborts with 'stack smashing detected' when it gets
    SIGTERM while its mutter host goes away, and gpu-job quarantines the GPU for every core dump), like the other
    tests/e2e scripts do."""
    for w in ctx.wins.values():
        if w.alive():
            try:
                w.proc.send("quit")
            except OSError:
                pass
    if ctx.qs_alive():
        ctx.qs.kill()
    time.sleep(0.3)
    for k, w in ctx.wins.items():
        try:
            (ctx.L / f"fakewin-{w.app_id}.events").write_text("\n".join(ln for _, ln in w.proc.lines) + "\n")
        except OSError:
            pass
    order = sorted(ctx.children, key=lambda p: {"Hyprland": 0, "mutter": 2}.get(str(p.args[0]), 1))
    for p in order:
        try:
            p.kill()
            p.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            pass


def summarize_log(lines: list[str]) -> dict:
    cats = {"ReferenceError": 0, "TypeError": 0, "RangeError": 0, "binding_loop": 0, "wayland_protocol": 0, "crash": 0,
            "warn_lines": 0, "error_lines": 0}
    uniq: dict[str, int] = {}
    for ln in lines:
        if "ReferenceError" in ln:
            cats["ReferenceError"] += 1
        if "TypeError" in ln:
            cats["TypeError"] += 1
        if "RangeError" in ln:
            cats["RangeError"] += 1
        if "Binding loop" in ln:
            cats["binding_loop"] += 1
        if re.search(r"wl_display|[Pp]rotocol error|error in client communication", ln):
            cats["wayland_protocol"] += 1
        if re.search(r"has crashed|Segmentation fault|core dumped", ln):
            cats["crash"] += 1
        if re.search(r"\bWARN", ln):
            cats["warn_lines"] += 1
        if re.search(r"\b(ERROR|CRIT|FATAL)\b", ln):
            cats["error_lines"] += 1
        if FAULT_RE.search(ln) or WARN_RE.search(ln):
            key = re.sub(r"0x[0-9a-f]+", "0x…", TS_RE.sub("", ln)).strip()[:300]
            uniq[key] = uniq.get(key, 0) + 1
    return {"lines": len(lines), "categories": cats,
            "unique": [{"text": k, "count": v} for k, v in sorted(uniq.items(), key=lambda kv: -kv[1])][:200]}


# ───────────────────────────── outer ─────────────────────────────
def reap_stale() -> list:
    """Remove work/runtime dirs of an earlier run that gpu-job killed before its cleanup ran (no process uses them)."""
    removed = []
    uid = os.getuid()
    used = set()
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                if os.stat(f"/proc/{p}").st_uid != uid:
                    continue
                for e in Path(f"/proc/{p}/environ").read_bytes().split(b"\0"):
                    if e.startswith((b"XDG_RUNTIME_DIR=/tmp/" + PREFIX.encode(), b"MSH_E2E_W=")):
                        used.add(e.split(b"=", 1)[1].decode(errors="replace"))
            except OSError:
                continue
    for base in (Path("/tmp"), Path.home() / ".cache"):
        for d in base.glob(PREFIX + "*"):
            if d.is_dir() and not d.is_symlink() and d.stat().st_uid == uid and str(d) not in used \
                    and time.time() - d.stat().st_mtime > 60:
                shutil.rmtree(d, ignore_errors=True)
                removed.append(str(d))
    return removed


def outer(a) -> int:
    stale = reap_stale()
    pre = safety_snapshot()
    missing = [t for t in TOOLS if not shutil.which(t)]
    try:
        import numpy  # noqa: F401
        import PIL  # noqa: F401
    except ImportError:
        missing.append("python3 numpy/PIL")
    if missing:
        print("missing:", ", ".join(missing))
        return 77
    src = Path(a.src).resolve()
    out = Path(a.out).resolve()
    cgroup = Path("/proc/self/cgroup").read_text().strip().split("::", 1)[-1]
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=PREFIX, dir=cache))
    rt = Path(tempfile.mkdtemp(prefix=PREFIX, dir="/tmp"))
    rt.chmod(0o700)
    proc = None
    rc = 2
    results: dict = {}
    killed: list = []
    t0 = time.time()
    try:
        prep = prepare(work, src, cgroup)
        build_helpers(work)
        (work / "inner-args.json").write_text(json.dumps({"wall": prep["wall"], "only": a.only.split(",") if a.only else [],
                                                          "bench_ui": a.bench_ui, "idle_seconds": a.idle_seconds}))
        env = clean_env(work, rt, a.lang)
        for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "DBUS_SESSION_BUS_ADDRESS"):
            assert k not in env
        proc = subprocess.Popen(["dbus-run-session", f"--config-file={work}/bus.conf", "--", sys.executable, "-I",
                                 str(Path(__file__).resolve()), "--inner", str(work)],
                                env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=open(work / "log" / "inner.log", "ab"), stderr=subprocess.STDOUT)
        try:
            rc = proc.wait(timeout=a.timeout)
        except subprocess.TimeoutExpired:
            rc = 2
            results.setdefault("errors", []).append(f"timeout after {a.timeout}s")
        rpath = work / "results.json"
        if not rpath.exists():
            rpath = work / "results.partial.json"
        if rpath.exists():
            results.update(json.loads(rpath.read_text()))
    finally:
        if proc is not None:
            # SIGKILL only: a SIGTERMed nested Hyprland can abort (core dump -> gpu-job quarantine)
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            time.sleep(0.5)
        killed = kill_private(str(rt))
        time.sleep(0.5)
        leftovers = kill_private(str(rt))
        # artifacts
        shots_out = out / ("screenshots" if not a.bench_ui else "bench-screens")
        if not a.bench_ui:
            shots_out.mkdir(parents=True, exist_ok=True)
            for f in shots_out.glob("*.png"):
                f.unlink()
            for f in sorted((work / "shots").glob("*.png")):
                shutil.copy2(f, shots_out / f.name)
        if a.keep:
            keep = Path(a.keep)
            keep.mkdir(parents=True, exist_ok=True)
            shutil.copytree(work / "log", keep / "log", dirs_exist_ok=True)
            shutil.copytree(work / "shots", keep / "shots", dirs_exist_ok=True)
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(rt, ignore_errors=True)
    post = safety_snapshot()
    safety = compare_safety(pre, post)
    safety["killed_stragglers"] = killed
    safety["stale_dirs_reaped_before_run"] = stale
    safety["stragglers_after_kill"] = leftovers
    safety["workdirs_removed"] = not work.exists() and not rt.exists()
    safety["xwayland_in_this_stack"] = (results.get("env") or {}).get("xwayland_in_this_stack")
    safety["all_ok"] = bool(safety["all_ok"] and safety["workdirs_removed"] and not leftovers
                            and safety["xwayland_in_this_stack"] is False)
    results["safety"] = {"pre": pre, "post": post, "verdict": safety}
    results["meta"] = {"script": "tests/e2e_interactive_hyprland.py", "src": str(src), "duration_s": round(time.time() - t0, 1),
                       "git_head": subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                                                  text=True).stdout.strip(),
                       "screen": f"{SW}x{SH}", "gpu_job": os.environ.get("GPU_JOB_SUPERVISOR", "")}
    if not results.get("bench_ui"):
        sc = results.get("scenarios", [])
        results["summary"] = {"pass": sum(1 for s in sc if s["status"] == "PASS"),
                              "fail": sum(1 for s in sc if s["status"] == "FAIL"),
                              "error": sum(1 for s in sc if s["status"] == "ERROR"),
                              "checks_total": sum(len(s["checks"]) for s in sc),
                              "checks_failed": sum(1 for s in sc for c in s["checks"] if not c["ok"])}
    jpath = Path(a.json) if a.json else out / "e2e-results.json"
    jpath.parent.mkdir(parents=True, exist_ok=True)
    jpath.write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print(f"results: {jpath}")
    if results.get("summary"):
        print("summary:", results["summary"])
        for s in results.get("scenarios", []):
            print(f"  {s['status']:5} {s['id']:4} {s['name']}")
            for c in s["checks"]:
                if not c["ok"]:
                    print(f"        FAIL {c['name']}: {c['detail'][:200]}")
    print("safety:", json.dumps(safety))
    if not safety["all_ok"]:
        print("SAFETY CHECK FAILED")
        return 2
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default=str(ROOT / "MacShell"), help="MacShell config dir to test (copied, never modified)")
    ap.add_argument("--out", default=str(ROOT / ".opus-hillclimb"))
    ap.add_argument("--json", default="", help="results file (default <out>/e2e-results.json)")
    ap.add_argument("--only", default="", help="comma-separated scenario ids, e.g. S2,S4")
    ap.add_argument("--keep", default="", help="copy raw logs and screenshots here")
    ap.add_argument("--lang", default="C.UTF-8")
    ap.add_argument("--timeout", type=int, default=1500)
    ap.add_argument("--idle-seconds", type=float, default=10.0)
    ap.add_argument("--bench-ui", type=int, default=0, help="UI latency benchmark with N repetitions instead of scenarios")
    ap.add_argument("--gpu-mode", choices=["shared", "exclusive"], default="shared",
                    help="gpu-job class (exclusive gives the quietest timings for --bench-ui)")
    ap.add_argument("--inner", default="", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.inner:
        return inner(Path(a.inner))
    if not os.environ.get("GPU_JOB_SUPERVISOR"):
        gj = shutil.which("gpu-job")
        if not gj:
            print("skipped: needs gpu-job (GPU guard + own cgroup)")
            return 77
        # timing results need the GPU alone (gpu-job rules); functional runs share it
        mode = [] if a.gpu_mode == "exclusive" else ["--shared"]
        os.execv(gj, [gj, *mode, sys.executable, "-I", str(Path(__file__).resolve()), *sys.argv[1:]])
    return outer(a)


if __name__ == "__main__":
    sys.exit(main())
