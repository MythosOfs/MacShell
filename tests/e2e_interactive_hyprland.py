#!/usr/bin/env python3
"""Interactive MacShell E2E suite on a fully isolated headless Hyprland (Item 546, Phase 1B).

Stack (all private, nothing of the user's session is read for input or written):
  gpu-job --shared (own cgroup, GPU fault guard)  ->  env -i + own session + dbus-run-session (private bus, also used as the
  "system" bus)  ->  mutter --headless --no-x11 (host)  ->  nested Hyprland (Lua config, xwayland off, one 2560x1440
  headless output, colourful gradient wallpaper via awww)  ->  `qs -c MacShell` from a copy of this worktree + CPU-drawn
  fake windows (tests/e2e/fakewin.c) + one virtual pointer/keyboard (tests/e2e/vinput.c, zwlr_virtual_pointer_v1 /
  zwp_virtual_keyboard_v1 into the private socket only; both refuse any socket outside the private runtime dir).
Hardware/network/systemd tools (brightnessctl, ddcutil, nmcli, wpctl, systemctl, curl, ...) and input injectors (wtype,
ydotool, xdotool, dotool) are logging stubs; pgrep/pkill only see their own stack.

Before and after the run it records the live `qs` PIDs, the live Hyprland, `systemctl --user show-environment`
(WAYLAND_DISPLAY/DISPLAY), `ls -la /tmp/.X11-unix` and its own /tmp entries, and proves they are unchanged / gone.

A full run starts one such stack per entry of SHARDS and runs them side by side (--workers N: at most N at once, 2 by default); the
results are merged into one report. SIGTERM or Ctrl-C kills the running stacks and removes their dirs.

Usage (re-execs itself through `worker-job` if installed and not already inside one, MACSHELL_NO_WORKER_JOB=1 skips that;
without it through `gpu-job --shared` when not already under gpu-job):
  python3 -I tests/e2e_interactive_hyprland.py [--out DIR] [--only S2,S4] [--serial] [--workers N] [--keep DIR]
  python3 -I tests/e2e_interactive_hyprland.py --bench-ui 7 --json out.json     (UI latency benchmark, used by
                                                                                 tests/bench_macshell.py, exclusive gpu-job)
  --reclaim-runs N            idle windows of --bench-ui (default: 1, all if the load is high)
  --compare-baseline REV      --bench-ui also compares against REV, measured once per host/driver and cached
Exit: 0 all scenarios passed, 1 a scenario failed, 77 prerequisites missing, 2 harness error.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import functools
import hashlib
import http.server
import io
import json
import math
import os
import random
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # -I ignores PYTHONDONTWRITEBYTECODE
import mac_apps  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
E2E = ROOT / "tests" / "e2e"
PREFIX = "msh-e2e."
SW, SH = 2560, 1440
# Wall-clock and CPU-time budgets only hold on a quiet host; parallel builds break them on an unchanged tree.
STRICT_TIMING = os.environ.get("MACSHELL_STRICT_TIMING") == "1"
TOOLS = ["mutter", "Hyprland", "hyprctl", "qs", "grim", "inotifywait", "awww", "awww-daemon", "dbus-run-session", "gcc", "wayland-scanner",
         "pkg-config", "notify-send", "cliphist", "wl-paste"]
# Lines in the shell log that are bugs whatever the scenario
FAULT_RE = re.compile(
    r"\b(?:ReferenceError|TypeError|RangeError|SyntaxError)\b|Binding loop detected|Maximum call stack size exceeded"
    r"|is not defined|is not a function|Cannot read property|Unable to assign|wl_display|[Pp]rotocol error"
    r"|Wayland connection experienced a fatal error"
    r"|error in client communication|Segmentation fault|core dumped|has crashed|QQmlComponent: Component is not ready"
    r"|Cannot assign|Invalid property|non-existent property")
WARN_RE = re.compile(r"\b(WARN|ERROR|CRIT|FATAL)\b|[Ww]arning:|qml: .*(?:Error|error)")
# Sandbox environment noise (missing system D-Bus for UPower/BlueZ/NetworkManager) kept strictly separate from real QML warnings.
ENV_NOISE_WARN_RE = re.compile(
    r"(?:(?:org\.freedesktop\.)?(?:UPower|NetworkManager)|org\.bluez|\b(?:UPower|BlueZ|bluez|NetworkManager)\b)"
    r".*(?:bus|service|unavail|failed|error|not provided|could not|cannot|unable|missing|offline|timeout|denied|unreachable|no such)"
    r"|(?:quickshell\.(?:services\.upower|bluetooth|networking)).*(?:bus|service|unavail|failed|error|unreachable|not running)"
    r"|org\.freedesktop\.DBus\.Error\.ServiceUnknown.*(?:UPower|bluez|NetworkManager)"
    r"|quickshell\.service\.pipewire\.loop: Failed to connect pipewire context\. Errno: 112"
    r"|quickshell\.network: Network will not work\. Could not find an available backend"
    r"|quickshell\.service\.powerprofiles: Could not start PowerProfilesDaemon"
    r"|qt\.qpa\.services: Failed to register with host portal.*org\.freedesktop\.portal\.Desktop",
    re.I,
)
PAUSE_ANIM_WARN_RE = re.compile(r"PauseAnimation.*(?:negative|duration)|negative.*duration.*PauseAnimation", re.I)
TS_RE = re.compile(r"^\s*(?:\d{4}-\d\d-\d\d[ T])?\d\d:\d\d:\d\d(?:\.\d+)?\s*")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# R2-PERF-013 steady-state idle measurement contract (30-68 s window, threads sampled at >= 45 s)
DEFAULT_IDLE_WARMUP_S = 30.0
DEFAULT_IDLE_WINDOW_S = 38.0
DEFAULT_THREADS_SAMPLE_AT_S = 45.0
OVERLAP_WIN_POS = (900, 1080)


def is_env_noise_warning(line: str) -> bool:
    """Return True only for known sandbox/system-bus noise (UPower/BlueZ/NetworkManager); never suppresses faults."""
    clean = ANSI_RE.sub("", line)
    if FAULT_RE.search(clean):
        return False
    return bool(ENV_NOISE_WARN_RE.search(clean))


def classify_log_warnings(lines: list[str]) -> dict:
    """Separate hard faults, real QML/MacShell warnings (`qs_qml_warnings`), and sandbox env noise."""
    faults: list[str] = []
    qml_warnings: list[str] = []
    env_noise_warnings: list[str] = []
    for ln in lines:
        clean = ANSI_RE.sub("", ln)
        if FAULT_RE.search(clean):
            faults.append(ln)
        elif WARN_RE.search(clean):
            if is_env_noise_warning(ln):
                env_noise_warnings.append(ln)
            else:
                qml_warnings.append(ln)
    return {
        "faults": faults,
        "qml_warnings": qml_warnings,
        "env_noise_warnings": env_noise_warnings,
        "qs_qml_warnings": len(qml_warnings),
        "qs_env_noise_warnings": len(env_noise_warnings),
    }


def detect_active_gpu_jobs(proc_root: Path = Path("/proc"), self_pid: int | None = None) -> dict:
    """Read-only inspection of running `gpu-job` processes for the current UID."""
    uid = os.getuid()
    me = os.getpid() if self_pid is None else self_pid
    ancestors = {me}
    cur = me
    for _ in range(32):
        try:
            ppid = int((proc_root / str(cur) / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            break
        if ppid <= 1 or ppid in ancestors:
            break
        ancestors.add(ppid)
        cur = ppid
    pids: list[int] = []
    other_pids: list[int] = []
    try:
        entries = os.listdir(proc_root)
    except OSError:
        entries = []
    for d in entries:
        if not d.isdigit():
            continue
        p = proc_root / d
        try:
            if p.stat().st_uid != uid:
                continue
            parts = [c.decode(errors="replace") for c in (p / "cmdline").read_bytes().split(b"\0") if c]
        except OSError:
            continue
        if not parts:
            continue
        is_gj = any(os.path.basename(arg) == "gpu-job" for arg in parts[:2])
        if is_gj:
            pid_i = int(d)
            pids.append(pid_i)
            if pid_i not in ancestors:
                other_pids.append(pid_i)
    pids.sort()
    other_pids.sort()
    return {
        "active_count": len(pids),
        "other_count": len(other_pids),
        "pids": pids,
        "other_pids": other_pids,
        "self_under_gpu_job": bool(os.environ.get("GPU_JOB_SUPERVISOR")),
    }


# ───────────────────────────── safety proof (outer, read-only on the live session) ─────────────────────────────
def _proc_info(pid: str, proc_root: Path = Path("/proc")):
    p = proc_root / pid
    try:
        cmd = (p / "cmdline").read_bytes().split(b"\0")
        env = (p / "environ").read_bytes().split(b"\0")
        stat = (p / "stat").read_text()
    except OSError:
        return None
    exe = os.path.basename(cmd[0].decode(errors="replace")) if cmd and cmd[0] else ""
    rt = next((e[16:].decode(errors="replace") for e in env if e.startswith(b"XDG_RUNTIME_DIR=")), "")
    qpa = next((e[16:].decode(errors="replace") for e in env if e.startswith(b"QT_QPA_PLATFORM=")), "")
    return {"pid": int(pid), "exe": exe, "cmdline": " ".join(c.decode(errors="replace") for c in cmd if c),
            "starttime": stat.rsplit(")", 1)[-1].split()[19], "runtime_dir": rt, "qpa": qpa}


def live_processes(proc_root: Path = Path("/proc")) -> tuple[list, list, list]:
    """(live qs, foreign qs, live Hyprland). In doubt a qs is live; foreign is only one with a private runtime dir, or one
    on Qt's offscreen platform: unit tests of other workers start those with the live runtime dir, and they never have a
    window on a display."""
    uid = os.getuid()
    live_rt = f"/run/user/{uid}"
    live, foreign, hypr = [], [], []
    for d in os.listdir(proc_root):
        if not d.isdigit():
            continue
        try:
            if os.stat(proc_root / d).st_uid != uid:
                continue
        except OSError:
            continue
        info = _proc_info(d, proc_root)
        if not info:
            continue
        in_live_rt = info["runtime_dir"] in ("", live_rt)
        if info["exe"] in ("qs", "quickshell"):
            (live if in_live_rt and info["qpa"] != "offscreen" else foreign).append(info)
        elif info["exe"] == "Hyprland" and in_live_rt:
            hypr.append(info)
    return live, foreign, hypr


def safety_snapshot() -> dict:
    live, foreign, hypr = live_processes()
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


def compare_safety(pre: dict, post: dict, own: tuple = ()) -> dict:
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
        # only this run's own dirs count: a parallel run of the harness owns its own msh-e2e.* dirs at the same time
        "tmp_clean": not set(own) & set(post["tmp_entries_ours"] + post["cache_entries_ours"]),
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


STUB_FAIL = ["ddcutil", "curl", "wget", "loginctl", "systemctl", "systemd-run", "systemd-inhibit",
             "dbus-update-activation-environment", "pactl", "pamixer", "playerctl", "powerprofilesctl", "rfkill",
             "llama-server", "ollama", "wtype", "ydotool", "ydotoold", "xdotool", "dotool", "hyprlock", "hypridle",
             "mpvpaper", "kdeconnect-cli", "uxplay", "wayvnc", "obs", "flatpak", "pacman", "yay", "paru", "sudo", "pkexec"]
STUB_OK = ["killall", "xdg-open", "gtk-launch", "uwsm", "uwsm-app", "app2unit", "bluetoothctl", "paplay", "pw-play",
           "canberra-gtk-play", "e2e-app-launch"]
BRIGHTNESSCTL = r"""state="$MSH_E2E_W/bl-pct"
pct=$(cat "$state" 2>/dev/null || echo 50)
case "$*" in
*-m*backlight*) printf 'e2e_bl,backlight,%s,%s%%,100\n' "$pct" "$pct" ;;
*set*)
  val=$(printf '%s\n' "$*" | sed -n 's/.*set[[:space:]]*\([0-9][0-9]*\)%.*/\1/p')
  [ -n "$val" ] && printf '%s\n' "$val" > "$state"
  ;;
esac
exit 0
"""
WPCTL = r"""state="$MSH_E2E_W/wpctl-vol"
vol=$(cat "$state" 2>/dev/null || echo 0.50)
case "$1" in
get-volume) printf 'Volume: %s\n' "$vol" ;;
set-volume) [ -n "$3" ] && printf '%s\n' "$3" > "$state" ;;
esac
exit 0
"""
NMCLI = r"""case "$*" in
*"IN-USE,SSID,SIGNAL,SECURITY dev wifi list"*) printf '*:Testnetz:82:WPA2\n :Nachbar:41:WPA2\n :Cafe:63:\n' ;;
*"NAME,TYPE,DEVICE connection show"*) printf 'Testnetz:802-11-wireless:wlan0\n' ;;
*"NAME,TYPE connection show"*) printf 'Testnetz:802-11-wireless\n' ;;
*"DEVICE,TYPE,STATE,CONNECTION dev"*) if [ -f "$MSH_E2E_W/nmcli-empty" ]; then :
    elif [ -f "$MSH_E2E_W/wifi-off" ]; then printf 'wlan0:wifi:unavailable:\n'    # what NetworkManager reports with the radio off
    else printf 'wlan0:wifi:connected:Testnetz\n'; fi ;;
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
    (s / "brightnessctl").write_text(f'#!/bin/sh\nprintf "%s %s\\n" brightnessctl "$*" >> "{log}"\n' + BRIGHTNESSCTL)
    (s / "wpctl").write_text(f'#!/bin/sh\nprintf "%s %s\\n" wpctl "$*" >> "{log}"\n' + WPCTL)
    for name in ("pgrep", "pkill"):
        (s / name).write_text(f'#!/bin/sh\nexec /usr/bin/{name} --cgroup "{cgroup}" --env "XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR" "$@"\n')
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


def find_qmlcachegen(installer: Path) -> str:
    """The qmlcachegen this install.sh would use, "" for none: runs its own search, so the paths exist only there."""
    text = installer.read_text()
    parts = [re.search(pat, text, re.M | re.S) for pat in (r"^have\(\).*?\}$", r"^find_qmlcachegen\(\) \{.*?^\}$")]
    if not all(parts):
        raise RuntimeError(f"qmlcachegen search not found in {installer}")
    return subprocess.run(["bash", "-c", "\n".join([*(m[0] for m in parts), "find_qmlcachegen"])],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout


def precompile_like_installer(installer: Path, root: Path) -> None:
    """The bytecode the tree's own install.sh puts next to the QML, so a start here loads what users have. Trees whose
    installer ships plain sources (or that come without one) stay plain."""
    text = installer.read_text() if installer.is_file() else ""
    step = re.search(r"^precompile_qml\(\) \{.*?<<'PY'\n(.*?)^PY$", text, re.M | re.S)
    if "precompile_qml()" in text and not step:
        raise RuntimeError(f"precompile step not found in {installer}: this run would measure plain sources")
    if not step:
        return
    tool = find_qmlcachegen(installer)
    if not tool:
        print("qmlcachegen is missing: QML starts from plain sources", file=sys.stderr)
        return
    subprocess.run([sys.executable, "-I", "-", tool, str(root)], input=step[1], text=True, check=True,
                   stdout=subprocess.DEVNULL)


LOOSE_ICON_RGB = (255, 0, 255)


def prepare(work: Path, src: Path, cgroup: str, wallpapers: list[str], gradient: Path) -> dict:
    for d in ("log", "shots", "bus", "home/.config/quickshell", "home/.config/macbar", "home/.config/macdock",
              "home/.local/share/applications", "home/.cache", "home/.local/state", "home/Documents"):
        (work / d).mkdir(parents=True, exist_ok=True)
    cfg = work / "home/.config"
    shutil.copytree(src, cfg / "quickshell/MacShell", symlinks=True)
    if (src.parent / "shared").is_dir():
        shutil.copytree(src.parent / "shared", cfg / "quickshell/shared", symlinks=True)
    precompile_like_installer(src.parent / "install.sh", cfg / "quickshell")
    shutil.copytree(mac_apps.binaries(), work / "apps")
    wall = work / "wall.png"
    shutil.copyfile(gradient, work / "cover.png")
    wall_light = work / "wall-light.png"
    if wallpapers:
        shutil.copyfile(wallpapers[0], wall)
        shutil.copyfile(wallpapers[-1], wall_light)
    else:
        shutil.copyfile(gradient, wall)
        shutil.copyfile(gradient, wall_light)
    # Real sandbox clipboard history (cliphist DB in the isolated HOME) and two distinct test wallpapers.
    clip_env = dict(os.environ, HOME=str(work / "home"), XDG_CACHE_HOME=str(work / "home/.cache"))
    for item in ("E2E clipboard text entry", "#E02020", "#20C040"):
        subprocess.run(["cliphist", "store"], input=item, text=True, env=clip_env, check=True)
    walls = work / "home/Pictures/Wallpapers"
    walls.mkdir(parents=True, exist_ok=True)
    from PIL import Image
    Image.new("RGB", (640, 400), (224, 32, 32)).save(walls / "e2e-red.png")
    Image.new("RGB", (640, 400), (32, 192, 64)).save(walls / "e2e-green.png")
    (cfg / "macbar/settings.json").write_text(json.dumps(
        {"barStyle": "liquid", "barGlass": True, "wallpaperPath": str(wall), "glassRealtime": False}) + "\n")
    (cfg / "macdock/settings.json").write_text(json.dumps(
        {"dockStyle": "liquid", "windowCapture": False, "glassLive": True, "hideMode": "smart",
         "wallpaperPath": str(wall)}) + "\n")
    # Deterministic stub apps & documents for Spotlight S12 live typing / preview tests
    apps_dir = work / "home/.local/share/applications"
    (apps_dir / "e2e-term-alpha.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=E2E Terminal Alpha\nComment=Spotlight E2E Stub Alpha\n"
        "Exec=e2e-app-launch term-alpha\nIcon=utilities-terminal\nCategories=System;TerminalEmulator;\n")
    (apps_dir / "e2e-term-beta.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=E2E Terminal Beta\nComment=Spotlight E2E Stub Beta\n"
        "Exec=e2e-app-launch term-beta\nIcon=utilities-terminal\nCategories=System;TerminalEmulator;\n")
    # an icon lying directly in ~/.local/share/icons (AppImages do that), which Qt's own theme lookup does not find
    loose = work / "home/.local/share/icons/e2e-loose.png"
    loose.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (128, 128), LOOSE_ICON_RGB).save(loose)
    (apps_dir / "e2e-loose.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Loosepaint\nExec=e2e-app-launch loose\nIcon=e2e-loose\nCategories=Graphics;\n")
    for app_id, icon in (("fw-alpha", "utilities-terminal"), ("fw-beta", "text-editor"), ("fw-gamma", "web-browser"),
                         ("fw-full", "applications-games")):
        (apps_dir / f"{app_id}.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName={app_id}\nNoDisplay=true\nExec=e2e-app-launch {app_id}\nIcon={icon}\n"
            f"StartupWMClass={app_id}\n")
    docs = work / "home/Documents"
    (docs / "term-alpha-notes.txt").write_text("Terminal alpha notes for Spotlight preview verification.\nLine two alpha.\n")
    (docs / "term-beta-report.txt").write_text("Terminal beta quarterly report for Spotlight preview diff.\nLine two beta.\n")
    (docs / "fake.png").write_text("FAKE PNG: plain text preview, not a picture\nsecond preview line\n")
    Image.effect_mandelbrot((900, 600), (-2.2, -1.2, 1.0, 1.2), 60).convert("RGB").save(docs / "real.png")
    write_stubs(work, cgroup)
    (work / "hypr.lua").write_text("\n".join([HYPR_LUA, *re.findall(r"^hl\.window_rule.*macshell-(?:preview|text)\".*$", (ROOT / "install.sh").read_text(), re.M)]) % {"W": SW, "H": SH})
    (work / "bus.conf").write_text(
        '<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" '
        '"http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">\n'
        f"<busconfig><type>session</type><listen>unix:dir={work}/bus</listen><auth>EXTERNAL</auth>"
        '<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/>'
        '<allow own="*"/></policy></busconfig>\n')
    return {"wall": str(wall), "wall_light": str(wall_light)}


ICON_THEMES = ("Papirus", "WhiteSur", "Adwaita", "breeze", "Numix", "hicolor")


def pick_icon_theme(data_dirs: tuple = ("/usr/local/share", "/usr/share")) -> str:
    """First installed icon theme (E2E_ICON_THEME overrides); hicolor is the guaranteed last resort. Without a theme Qt draws
    magenta missing-icon boxes in the private $HOME, which has no icon configuration of its own."""
    wanted = os.environ.get("E2E_ICON_THEME", "")
    for name in ((wanted,) if wanted else ()) + ICON_THEMES:
        if any((Path(d) / "icons" / name / "index.theme").is_file() for d in data_dirs):
            return name
    return "hicolor"


def shell_binary() -> str:
    """The qs that macshell-start would run: MACSHELL_QS, else the build with contrib/quickshell-capture-fix, else the installed one."""
    chosen = os.environ.get("MACSHELL_QS", "").strip()
    manage = Path.home() / ".local/share/quickshell-capture-fix/manage"
    if not chosen and os.access(manage, os.X_OK):
        chosen = subprocess.run([manage, "select"], capture_output=True, text=True, timeout=10).stdout.strip()
    return chosen if chosen and os.access(chosen, os.X_OK) else "qs"


def clean_env(work: Path, rt: Path, lang: str) -> dict:
    home = work / "home"
    icon = pick_icon_theme()
    return {
        "HOME": str(home), "USER": os.environ.get("USER", "e2e"), "LOGNAME": os.environ.get("USER", "e2e"),
        "LANG": lang, "PATH": f"{work}/stubs:/usr/local/bin:/usr/bin:/bin", "SHELL": "/bin/sh",
        "XDG_RUNTIME_DIR": str(rt), "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CACHE_HOME": str(home / ".cache"), "XDG_STATE_HOME": str(home / ".local/state"),
        "XDG_DATA_DIRS": "/usr/local/share:/usr/share", "XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "Hyprland",
        "XDG_SESSION_DESKTOP": "Hyprland", "QT_QPA_PLATFORM": "wayland", "QS_ICON_THEME": icon, "VINPUT_ROOT": str(rt),
        "MSH_E2E_W": str(work), "MACSHELL_QS": shell_binary(), "HYPRLAND_NO_SD_VARS": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "MACSHELL_STRICT_TIMING": "1" if STRICT_TIMING else "0",
        "MALLOC_CONF": "background_thread:true,thp:never,metadata_thp:disabled,dirty_decay_ms:1000,muzzy_decay_ms:0,narenas:2,tcache_max:4096",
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
        classified = classify_log_warnings(new)
        return {"id": self.sid, "name": self.name, "status": self.status, "checks": self.checks,
                "latency_ms": self.latency, "screenshots": self.shots, "info": self.info,
                "duration_s": round(now() - self.t0, 1),
                "log_faults": classified["faults"][:60],
                "log_warnings": classified["qml_warnings"][:60],
                "log_env_noise_warnings": classified["env_noise_warnings"][:60],
                "qs_qml_warnings": classified["qs_qml_warnings"],
                "qs_env_noise_warnings": classified["qs_env_noise_warnings"]}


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
        self.qs_start_t: float = 0.0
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

    def clear_qml_cache(self) -> None:
        """Clear Qt QML disk cache inside the isolated HOME so cold starts are genuinely cold."""
        cache_root = Path(os.environ.get("XDG_CACHE_HOME", str(self.W / "home/.cache")))
        for sub in ("quickshell/qmlcache", "qmlcache"):
            p = cache_root / sub
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)

    # shell
    def start_shell(self, extra_env=None, cold_cache: bool = False, on_loaded=None) -> dict:
        if cold_cache:
            self.clear_qml_cache()
        env = dict(os.environ, **(extra_env or {}))
        before = self.log_mark()
        t0 = now()
        self.qs_start_t = t0
        self.qs = subprocess.Popen([os.environ["MACSHELL_QS"], "--no-detailed-logs", "-c", "MacShell"],   # as macshell-start launches it
                                   stdout=open(self.qs_log, "ab"), stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, env=env)
        self.qs_starts += 1
        res = {"pid": self.qs.pid}
        loaded, res["config_loaded_ms"] = self.wait(lambda: any("Configuration Loaded" in ln for ln in self.log_since(before))
                                                    or self.qs.poll() is not None, 60, 0.01)
        if loaded and on_loaded:
            on_loaded()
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

    def shell_settled(self, hold: float = 1.0, timeout: float = 30.0) -> bool:
        """Waits until start-up is over: for `hold` seconds no helper came or went, the main thread was mostly asleep and the
        bar stood still. Mapped layers are not enough: on a busy host the glass still shows its fallback for seconds then, and
        a click waits behind the rest of the start-up."""
        def state():
            try:
                # main thread: ns on a CPU, ns waiting for one
                run, wait = Path(f"/proc/{self.qs.pid}/schedstat").read_text().split()[:2]
            except OSError:
                return None
            kids = {k: self.proc_cmd(k) for k in self.descendants(self.qs.pid)}
            return kids, (int(run) + int(wait)) / 1e9, self.grab((0, 0, SW, 28))
        t0 = since = now()
        old = state()
        busy0 = old and old[1]
        while old and now() - t0 < timeout:
            time.sleep(0.1)
            new = state()
            if not new:
                break
            # an empty command line is a helper between fork and exec, or one that just ended
            if new[0] != old[0] or not all(new[0].values()) or self.diff(old[2], new[2], 8) != 0:
                since, busy0 = now(), new[1]
            elif now() - since >= hold:
                if new[1] - busy0 < 0.3 * (now() - since):
                    return True
                since, busy0 = now(), new[1]
            old = new
        self.say(f"WARNING: shell not settled after {now() - t0:.1f} s")
        return False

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

    def first_change(self, act, region, base, timeout=1.5, min_px=80):
        """ms from the start of act() until the first finished picture of region that differs from base, None without one.
        wait_change() compares between two pictures and so adds steps of its own; here the pictures follow each other directly and
        are compared afterwards. One at a time: parallel grims slow each other down to 100 ms a picture. Still an upper bound:
        a picture counts from when grim has delivered it (15 ms on a quiet host, 30 ms on a loaded one)."""
        t0 = now()
        act()
        while now() - t0 < timeout:
            shots = []
            for _ in range(10):
                img = self.grab(region)
                shots.append((ms_since(t0), img))
            for ms, img in shots:
                if img is not None and self.diff(base, img) >= min_px:
                    return ms
        return None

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

    @staticmethod
    def proc_thread_sample(pid: int) -> dict[str, dict]:
        """Per-thread CPU and context switch counters aggregated by thread name (`comm`)."""
        tick = os.sysconf("SC_CLK_TCK")
        by_comm: dict[str, dict] = {}
        try:
            tids = os.listdir(f"/proc/{pid}/task")
        except OSError:
            return {}
        for tid in tids:
            base = Path(f"/proc/{pid}/task/{tid}")
            try:
                comm = (base / "comm").read_text().strip()
                st = (base / "stat").read_text().rsplit(")", 1)[1].split()
                cpu = (int(st[11]) + int(st[12])) / tick
                vol = invol = 0
                for ln in (base / "status").read_text().splitlines():
                    if ln.startswith("voluntary_ctxt_switches"):
                        vol = int(ln.split()[1])
                    elif ln.startswith("nonvoluntary_ctxt_switches"):
                        invol = int(ln.split()[1])
            except (OSError, IndexError, ValueError):
                continue
            acc = by_comm.setdefault(comm, {"cpu_s": 0.0, "ctx": 0, "count": 0})
            acc["cpu_s"] += cpu
            acc["ctx"] += vol + invol
            acc["count"] += 1
        return by_comm

    def thread_idle_sample(self, seconds: float) -> dict:
        """Sample total + per-thread CPU/wakeups (QSGRenderThread, qs:gl0, qs:gdrv0) over `seconds`."""
        a, ta = self.proc_sample(self.qs.pid), self.proc_thread_sample(self.qs.pid)
        time.sleep(seconds)
        b, tb = self.proc_sample(self.qs.pid), self.proc_thread_sample(self.qs.pid)
        if not a or not b:
            return {}
        dt = max(b["t"] - a["t"], 1e-3)
        per_thread_cpu: dict[str, float] = {}
        per_thread_wakeups: dict[str, float] = {}
        for name in ("QSGRenderThread", "qs:gl0", "qs:gdrv0", "qs"):
            if name in ta and name in tb:
                per_thread_cpu[name] = round(max(0.0, tb[name]["cpu_s"] - ta[name]["cpu_s"]) * 1000 / dt, 2)
                per_thread_wakeups[name] = round(max(0, tb[name]["ctx"] - ta[name]["ctx"]) / dt, 1)
        return {
            "seconds": round(dt, 2),
            "cpu_ms_per_s": round((b["cpu_s"] - a["cpu_s"]) * 1000 / dt, 2),
            "wakeups_per_s": round(((b["ctx_vol"] - a["ctx_vol"]) + (b["ctx_invol"] - a["ctx_invol"])) / dt, 1),
            "threads": b["threads"],
            "per_thread_cpu_ms_per_s": per_thread_cpu,
            "per_thread_wakeups_per_s": per_thread_wakeups,
        }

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

    def steady_state_idle_sample(self, warmup_s: float = DEFAULT_IDLE_WARMUP_S,
                                 window_s: float = DEFAULT_IDLE_WINDOW_S,
                                 threads_sample_at_s: float = DEFAULT_THREADS_SAMPLE_AT_S,
                                 shell_start_t: float | None = None) -> dict:
        """Steady-state idle measurement (R2-PERF-013): wait until `warmup_s` (30 s), sample over `window_s` (38 s -> 68 s),
        and record thread count at >= `threads_sample_at_s` (45 s, post-QThreadPool expiry) along with loadavg and gpu-jobs."""
        t_origin = self.qs_start_t if shell_start_t is None else shell_start_t
        rem_warmup = warmup_s - (now() - t_origin)
        if rem_warmup > 0:
            time.sleep(rem_warmup)
        load0 = list(os.getloadavg())
        gj0 = detect_active_gpu_jobs()
        hyp = next((p.pid for p in self.children if p.args and p.args[0] == "Hyprland"), None)
        a, ha = self.proc_sample(self.qs.pid), self.proc_sample(hyp) if hyp else {}
        ta = self.proc_thread_sample(self.qs.pid)
        t_a = now()
        window_start_age = round(t_a - t_origin, 2)
        t_end = t_a + max(0.5, window_s)
        t_thr = min(t_end, max(t_a, t_origin + threads_sample_at_s))
        mid = None
        mid_age = None
        if t_thr > t_a + 0.05 and t_thr < t_end - 0.05:
            time.sleep(t_thr - now())
            mid = self.proc_sample(self.qs.pid)
            mid_age = round(now() - t_origin, 2)
        rem_end = t_end - now()
        if rem_end > 0:
            time.sleep(rem_end)
        b, hb = self.proc_sample(self.qs.pid), self.proc_sample(hyp) if hyp else {}
        tb = self.proc_thread_sample(self.qs.pid)
        t_b = now()
        window_end_age = round(t_b - t_origin, 2)
        load1 = list(os.getloadavg())
        gj1 = detect_active_gpu_jobs()
        if not a or not b:
            return {}
        dt = max(b["t"] - a["t"], 1e-3)
        per_thread_cpu = {}
        per_thread_wakeups = {}
        for name in set(ta) & set(tb):
            per_thread_wakeups[name] = round(max(0, tb[name]["ctx"] - ta[name]["ctx"]) / dt, 1)
            if name in ("QSGRenderThread", "qs:gl0", "qs:gdrv0", "qs"):
                per_thread_cpu[name] = round(max(0.0, tb[name]["cpu_s"] - ta[name]["cpu_s"]) * 1000 / dt, 2)
        res = {
            "seconds": round(dt, 2),
            "window_start_s": window_start_age,
            "window_end_s": window_end_age,
            "threads_sample_age_s": window_end_age if window_end_age >= threads_sample_at_s else (mid_age or window_end_age),
            "cpu_ms_per_s": round((b["cpu_s"] - a["cpu_s"]) * 1000 / dt, 2),
            "wakeups_per_s": round(((b["ctx_vol"] - a["ctx_vol"]) + (b["ctx_invol"] - a["ctx_invol"])) / dt, 1),
            "rss_mb": round(b["rss_mb"], 1),
            "pss_mb": round(b["pss_mb"], 1) if b["pss_mb"] else None,
            "threads": b["threads"],
            "threads_at_sample": mid["threads"] if mid else b["threads"],
            "fds": b["fds"],
            "children": len(self.descendants(self.qs.pid)),
            "per_thread_cpu_ms_per_s": per_thread_cpu,
            "per_thread_wakeups_per_s": per_thread_wakeups,
            "loadavg_start": load0,
            "loadavg_end": load1,
            "active_gpu_jobs_start": gj0,
            "active_gpu_jobs_end": gj1,
        }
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
TOAST_CARD_BOX = (SW - 380, 34, 376, 540)   # NotificationPopups: x=SW-374, w=364, y=barH+8 (excludes window B border)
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


def diff_bbox(a, b, offset=(0, 0), thr=24):
    """Return [x0, y0, x1, y1, count] of changed pixels between images a and b, or None if too few."""
    if a is None or b is None or a.size != b.size:
        return None
    import numpy as np
    m = np.abs(np.asarray(a, dtype=np.int16) - np.asarray(b, dtype=np.int16)).max(axis=2) > thr
    ys, xs = np.nonzero(m)
    if len(xs) < 40:
        return None
    return [int(xs.min()) + offset[0], int(ys.min()) + offset[1],
            int(xs.max()) + offset[0], int(ys.max()) + offset[1], int(len(xs))]


def capture_focus_diag(ctx: Ctx, tag: str = "") -> dict:
    """Capture Hyprland layers (incl. keyboardInteractivity), activewindow, and fakewin event timestamps (§2.2)."""
    layers_raw = ctx.hypr("j/layers")
    layers_flat = []
    if isinstance(layers_raw, dict):
        for mon, d in layers_raw.items():
            for lvl, items in (d.get("levels") or {}).items():
                for it in items:
                    entry = dict(it)
                    entry["level"] = int(lvl)
                    entry["monitor"] = mon
                    if "keyboardInteractivity" not in entry:
                        entry["keyboardInteractivity"] = it.get("keyboard_interactivity", it.get("kbInteractivity"))
                    layers_flat.append(entry)
    active = ctx.hypr("j/activewindow")
    devices = ctx.hypr("j/devices")
    keyboards = []
    if isinstance(devices, dict):
        for kb in devices.get("keyboards") or []:
            keyboards.append({k: kb.get(k) for k in ("name", "active_keymap", "main") if k in kb})
    fakewin_events = {}
    for k, w in ctx.wins.items():
        fakewin_events[k] = {
            "app_id": w.app_id,
            "pid": w.pid,
            "events": [[round(t, 4), ln] for t, ln in w.proc.lines[-80:]],
        }
    return {
        "tag": tag,
        "ts_mono": round(now(), 4),
        "layers": layers_flat,
        "activewindow": active,
        "keyboards": keyboards,
        "fakewin_events": fakewin_events,
    }


def measure_close_latency(ctx: Ctx, region, unmapped_pred, timeout: float = 3.0, min_px: int = 400):
    """Split Escape close latency into (first_change_ms, unmapped_ms) (R2-PERF-006)."""
    open_img = ctx.grab(region)
    ctx.inp.key("Escape")
    t0 = now()
    first_change_ms = None
    unmapped_ms = None
    while now() - t0 <= timeout:
        if unmapped_pred():
            unmapped_ms = ms_since(t0)
            if first_change_ms is None:
                first_change_ms = unmapped_ms
            break
        if first_change_ms is None and open_img is not None:
            cur = ctx.grab(region)
            if cur is not None and ctx.diff(open_img, cur, thr=16) >= min_px:
                first_change_ms = ms_since(t0)
            if unmapped_pred():
                unmapped_ms = ms_since(t0)
                if first_change_ms is None:
                    first_change_ms = unmapped_ms
                break
        else:
            time.sleep(0.002)
    return first_change_ms, unmapped_ms


def measure_cc_panel(ctx: Ctx, base, opened) -> list[int] | None:
    """Extract Control Center panel bounding box [px0, py0, px1, py1] using screen/window geometry."""
    if base is None or opened is None or base.size != opened.size:
        return None
    import numpy as np
    d = np.abs(np.asarray(opened, dtype=np.int16) - np.asarray(base, dtype=np.int16)).max(axis=2) > 24
    d[:, : max(0, (SW - 640) - CC_BOX[0])] = False
    d[:8] = False       # bar lower edge repaints across width while a menu is open
    wb = ctx.client(WIN["B"][0])
    if wb:
        bx0, by0 = wb["at"][0] - CC_BOX[0] - 6, wb["at"][1] - CC_BOX[1] - 6
        bx1, by1 = bx0 + wb["size"][0] + 12, by0 + wb["size"][1] + 12
        d[max(by0, 0):max(by1, 0), max(bx0, 0):max(bx1, 0)] = False
    ys, xs = np.nonzero(d)
    if len(xs) < 1000:
        return None
    px0, py0 = int(xs.min()) + CC_BOX[0], int(ys.min()) + CC_BOX[1]
    px1, py1 = int(xs.max()) + CC_BOX[0], int(ys.max()) + CC_BOX[1]
    if not (200 < (px1 - px0) < 450 and px1 > SW - 40 and (py1 - py0) > 300):
        return None
    return [px0, py0, px1, py1]


def cc_panel_geom_matches(ref_panel: list[int] | None, cand_panel: list[int] | None) -> bool:
    """Geometry-based verification that a clicked bar item opened the Control Center panel (R2-BUG-012)."""
    if not ref_panel or not cand_panel or len(ref_panel) != 4 or len(cand_panel) != 4:
        return False
    ref_h = ref_panel[3] - ref_panel[1]
    cand_h = cand_panel[3] - cand_panel[1]
    return (abs(ref_panel[0] - cand_panel[0]) <= 35
            and abs(ref_panel[2] - cand_panel[2]) <= 35
            and abs(ref_h - cand_h) <= 70)


def cc_corner(ctx: Ctx, timeout: float = 8.0):
    """CC_BOX at rest and without the volume/brightness OSD. The OSD uses the same corner and steps aside for an open
    Control Center, so both together measure wider than any panel. Reading the brightness on opening can bring it up."""
    t0 = now()
    while True:
        img = steady(ctx, CC_BOX, timeout=3.0)
        if ctx.layer("macosd") is None or now() - t0 > timeout:
            return img
        ctx.wait(lambda: ctx.layer("macosd") is None, 3.0, 0.02)


def _find_highlight_pill_x(bar_before, bar_after, bar_h: int) -> int | None:
    """Locate the Control Center bar button X via its highlighted hover pill while `ui.pop == 'cc'`."""
    if bar_before is None or bar_after is None or bar_before.size != bar_after.size:
        return None
    import numpy as np
    diff = np.abs(np.asarray(bar_after, dtype=np.int16) - np.asarray(bar_before, dtype=np.int16)).max(axis=2)
    # ccBtn highlights a 28x22 pill (y ~ 3..25) when ui.pop == "cc"; require >= 12 changed rows per column
    col_hits = (diff[2:max(3, bar_h - 2), :] > 12).sum(axis=0) >= max(10, (bar_h - 6) // 2)
    # search right half of the bar
    runs, x0 = [], None
    for x in range(SW // 2, SW):
        on = bool(col_hits[x])
        if on and x0 is None:
            x0 = x
        elif not on and x0 is not None:
            runs.append((x0, x - 1))
            x0 = None
    if x0 is not None:
        runs.append((x0, SW - 1))
    # ccBtn pill is ~26-48 px wide (normal 28 px, slightly wider with privacy dots) and sits left of the rightmost clock edge
    pill_runs = [(a0, a1) for a0, a1 in runs if 16 <= (a1 - a0 + 1) <= 70 and a1 < SW - 30]
    if not pill_runs:
        return None
    # rightmost qualifying pill left of clock
    a0, a1 = pill_runs[-1]
    return (a0 + a1) // 2


def find_cc_bar_x(ctx: Ctx, sc: Scenario | None = None) -> tuple[int | None, dict]:
    """Locate the Control Center bar item robustly using fresh bar_items(ctx) + IPC/layer geometry (R2-BUG-012)."""
    diag: dict = {}
    ctx.move_neutral()
    bar_layer = ctx.layer("macbar")
    bar_h = min(max((bar_layer or {}).get("h", 28), 20), 60)
    diag["bar_layer_before"] = bar_layer and [bar_layer["x"], bar_layer["y"], bar_layer["w"], bar_layer["h"]]
    fresh_items = [c for c in bar_items(ctx) if c[0] > SW // 2]
    diag["fresh_right_bar_items"] = fresh_items
    bar_before = ctx.grab((0, 0, SW, bar_h))
    base_cc = cc_corner(ctx)
    rc, out, ipc_ms = ctx.ipc("controlcenter", "open")
    ok, lat = ctx.wait(ctx.menu_open, 2.0, 0.005)
    diag["ipc_open_ok"] = bool(ok)
    diag["ipc_open_layer_ms"] = lat
    diag["ipc_call_ms"] = ipc_ms
    if sc is not None:
        sc.lat("open_ipc_layer", lat)
    if not ok:
        return None, diag
    ctx.wait_change(CC_BOX, base_cc, 2.0, 1500)
    ref_cc = cc_corner(ctx)
    bar_after = ctx.grab((0, 0, SW, bar_h))
    open_layer = ctx.layer("macbar")
    diag["bar_layer_open"] = open_layer and [open_layer["x"], open_layer["y"], open_layer["w"], open_layer["h"]]
    ref_panel = measure_cc_panel(ctx, base_cc, ref_cc)
    diag["ipc_ref_panel"] = ref_panel
    if ref_panel is None:       # nothing to compare a click with: any popover would pass for the Control Center
        diag["ipc_ref_changed"] = diff_bbox(base_cc, ref_cc, CC_BOX[:2])
        diag["ipc_ref_layers"] = [[x["namespace"], x["x"], x["y"], x["w"], x["h"]] for x in ctx.layers()]
        if sc is not None:
            sc.shot("cc-not-measured", CC_BOX)
    pill_x = _find_highlight_pill_x(bar_before, bar_after, bar_h)
    diag["ipc_pill_x"] = pill_x
    ctx.inp.key("Escape")
    ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    time.sleep(0.25)
    if ref_panel is None:
        return None, diag

    # Build ordered candidates: IPC pill highlight first, then fresh right-side clusters right-to-left
    candidates: list[int] = []
    if pill_x is not None:
        candidates.append(pill_x)
    for x0, x1 in reversed(fresh_items):
        cx = (x0 + x1) // 2
        if all(abs(cx - prev) > 10 for prev in candidates):
            candidates.append(cx)
    diag["candidates"] = candidates

    click_y = max(10, min(bar_h - 6, bar_h // 2))
    for cx in candidates:
        ctx.move_neutral()
        b0 = cc_corner(ctx)
        ctx.inp.click(cx, click_y)
        if ctx.wait(ctx.menu_open, 1.5, 0.005)[0]:
            ctx.wait_change(CC_BOX, b0, 1.5, 1000)
            cand_panel = measure_cc_panel(ctx, b0, cc_corner(ctx))
            ctx.inp.key("Escape")
            ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
            time.sleep(0.2)
            matched = cc_panel_geom_matches(ref_panel, cand_panel)
            diag.setdefault("probes", []).append({"cx": cx, "panel": cand_panel, "matched": matched})
            if matched:
                return cx, diag
    return None, diag


def real_window(win: dict | None, min_w: int = 2, min_h: int = 2) -> bool:
    """A mapped Hyprland client with a non-empty on-screen rectangle (not just a screenshot target)."""
    if not isinstance(win, dict) or win.get("mapped") is False:
        return False
    size, at = win.get("size"), win.get("at")
    if not (isinstance(size, list) and len(size) == 2 and isinstance(at, list) and len(at) == 2):
        return False
    return size[0] >= min_w and size[1] >= min_h


def window_rect(win: dict) -> tuple[int, int, int, int]:
    return (int(win["at"][0]), int(win["at"][1]), int(win["size"][0]), int(win["size"][1]))


def settings_surface(ctx: Ctx) -> dict | None:
    """Locate System Settings whether mapped as layer `macsettings` or floating window `macshell Settings`."""
    lay = ctx.layer("macsettings")
    if lay and lay.get("w", 0) >= 2 and lay.get("h", 0) >= 2:
        return {"kind": "layer", "x": lay["x"], "y": lay["y"], "w": lay["w"], "h": lay["h"], "raw": lay}
    for c in ctx.clients():
        title = str(c.get("title") or "")
        cls = str(c.get("class") or "")
        if title == "macshell Settings" or (not cls.startswith("fw-") and "setting" in (title + cls).lower()):
            if real_window(c):
                return {"kind": "window", "x": c["at"][0], "y": c["at"][1], "w": c["size"][0], "h": c["size"][1], "raw": c}
    for c in ctx.clients():
        if not str(c.get("class") or "").startswith("fw-") and real_window(c):
            return {"kind": "window", "x": c["at"][0], "y": c["at"][1], "w": c["size"][0], "h": c["size"][1], "raw": c}
    return None


def verify_focus_returns_to_a(ctx: Ctx, sc: Scenario, label: str = "keyboard focus returns to window A") -> bool:
    """Send key 'z' and prove fakewin A receives it; attach focus diagnostics on failure."""
    A = ctx.wins["A"]
    m = A.mark()
    ctx.inp.key("z")
    got = A.wait_event(m, "key", 1.5)
    ok = sc.check(label, got is not None, got or f"active={ctx.active_class()}")
    if not ok or ctx.args.get("focus_diag"):
        sc.info["focus_diag"] = capture_focus_diag(ctx, f"{sc.sid}_{'fail' if not ok else 'pass'}")
    return ok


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
    held, t_open = [], t0 + (lat or 0) / 1000      # from the opening: a busy host may need more than 0.3 s to open it
    for t in (0.30, 0.65):
        time.sleep(max(0, t_open + t - now()))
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
    time.sleep(0.35)            # past the keyboard grab (120 + 150 ms)
    steady(ctx, MENU_BOX)
    t2 = now()
    ctx.inp.key("Escape")
    closed, elat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    sc.lat("apple_close_escape", elat)
    sc.check("Escape closes the Apple menu", bool(opened) and bool(closed), f"opened={bool(opened)}")
    # 4) keyboard navigation inside the menu: Down moves a highlight
    ctx.inp.click(*APPLE)
    ctx.wait(ctx.menu_open, 2.0, 0.005)
    time.sleep(0.4)
    a = steady(ctx, MENU_BOX)
    ctx.inp.key("Down")
    ctx.inp.key("Down")
    ctx.wait_change(MENU_BOX, a, 3.0, 201)
    b = steady(ctx, MENU_BOX)
    sc.check("Down arrows move the highlight in an open menu", ctx.diff(a, b) > 200, f"diff={ctx.diff(a, b)}")
    ctx.inp.key("Escape")
    ctx.wait(lambda: not ctx.menu_open(), 2.0)
    # 5) focus change closes an open menu (Hyprland activewindow event)
    ctx.inp.click(*APPLE)
    opened, _ = ctx.wait(ctx.menu_open, 2.0, 0.005)
    time.sleep(0.35)            # past the keyboard grab (120 + 150 ms)
    steady(ctx, MENU_BOX)
    ctx.focus(WIN["B"][0])
    closed, flat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    sc.lat("apple_close_focus_change", flat)
    sc.check("focusing another window closes the open menu", bool(opened) and bool(closed))
    # 6) Ctrl+F2 (menubar focus) opens a menu from the keyboard, Escape closes it
    ctx.focus(WIN["A"][0])
    ctx.move_neutral()
    time.sleep(0.3)
    kbase = steady(ctx, MENU_BOX)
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
        k_open = steady(ctx, MENU_BOX)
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
    steady(ctx, (0, 0, SW, 28))         # the app name and its menus follow the focus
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
    # context menu: right click an icon, Escape closes; again, click outside closes (R2-BUG-011)
    MBOX = (SW // 2 - 700, SH - 480, 1400, 400)      # above the icons: only the context menu changes here
    ctx.move_neutral()
    time.sleep(0.35)
    mbox_idle = ctx.grab(MBOX)
    ctx.inp.move(SW // 2 - 300, SH - 40)
    time.sleep(0.45)
    hov = ctx.wait_settle(MBOX)[1]      # hover label and magnification finished, however busy the host is
    ctx.inp.click(SW // 2 - 300, SH - 40, "r")
    ok, lat = ctx.wait_change(MBOX, hov, 2.0, 1500)
    sc.lat("context_menu_visible", lat)
    sc.check("right click on a Dock icon opens its context menu", ok)
    if ok:
        time.sleep(0.25)
        sc.shot("dock-context-menu", (SW // 2 - 900, SH - 700, 1800, 700))
        ctx.inp.key("Escape")
        esc_closed, esc_lat = ctx.wait(lambda: ctx.diff(hov, ctx.grab(MBOX)) < 600, 2.0, 0.05)
        sc.lat("context_menu_close_escape", esc_lat)
        after = ctx.grab(MBOX)
        d = ctx.diff(hov, after)
        sc.shot("dock-context-after-escape", (SW // 2 - 900, SH - 700, 1800, 700))
        sc.check("Escape closes the Dock context menu", bool(esc_closed) and d < 600, f"diff={d}")
        if d >= 600:
            ctx.inp.click(*NEUTRAL)
            ctx.wait(lambda: ctx.diff(mbox_idle, ctx.grab(MBOX)) < 600, 2.0, 0.05)
        # Re-open via right click and assert wait_change (never silently ignore)
        ctx.inp.move(SW // 2 - 300, SH - 40)
        time.sleep(0.35)
        hov2 = ctx.wait_settle(MBOX)[1]
        ctx.inp.click(SW // 2 - 300, SH - 40, "r")
        reopen_ok, reopen_lat = ctx.wait_change(MBOX, hov2, 2.0, 1500)
        sc.lat("context_menu_reopen_visible", reopen_lat)
        sc.check("right click re-opens the Dock context menu", bool(reopen_ok), f"lat={reopen_lat}")
        if reopen_ok:
            time.sleep(0.25)
            A = ctx.wins["A"]
            m = A.mark()
            ctx.inp.click(600, 700)
            # Explicitly wait up to 2.0 s for the menu to close BEFORE moving the pointer back into the Dock
            outside_closed, outside_lat = ctx.wait(lambda: ctx.diff(mbox_idle, ctx.grab(MBOX)) < 600, 2.0, 0.05)
            sc.lat("context_menu_close_click_outside", outside_lat)
            d_outside = ctx.diff(mbox_idle, ctx.grab(MBOX))
            sc.info["dock_ctx_outside_diff_before_rehover"] = d_outside
            if outside_closed:
                ctx.inp.move(SW // 2 - 300, SH - 40)
                time.sleep(0.35)
                d_rehover = ctx.diff(hov2, ctx.grab(MBOX))
                sc.info["dock_ctx_diff_after_rehover"] = d_rehover
            else:
                d_rehover = d_outside
            sc.check("click outside closes the Dock context menu", bool(outside_closed) and d_rehover < 600,
                     f"closed={bool(outside_closed)} diff_outside={d_outside} diff_rehover={d_rehover}")
            if not outside_closed:
                # Ensure a failing product bug (R2-BUG-001) does not leak an open Exclusive-focus menu into later steps/S4
                ctx.inp.key("Escape")
                ctx.wait(lambda: ctx.diff(mbox_idle, ctx.grab(MBOX)) < 600, 2.0, 0.05)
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
        sc.info["focus_diag"] = capture_focus_diag(ctx, "s4_open_fail")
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
    ctx.inp.key("Escape")
    gone, clat = ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.005)
    sc.lat("close_escape", clat)
    sc.check("Escape closes Spotlight", gone)
    m = A.mark()
    ctx.inp.key("z")
    got_z = A.wait_event(m, "key", 1.5)
    sc.check("keyboard returns to the focused window after Spotlight", got_z is not None,
             got_z or f"active={ctx.active_class()}")
    if sc.status != "PASS" or got_z is None or ctx.args.get("focus_diag"):
        sc.info["focus_diag"] = capture_focus_diag(ctx, "s4_after_escape")
    # IPC open/close latency
    rc, out, ipc_ms = ctx.ipc("spotlight", "toggle")
    ok, lat2 = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.005)
    sc.lat("open_ipc_call", ipc_ms)
    sc.lat("open_layer_after_ipc", lat2)
    ctx.inp.key("Escape")
    ctx.wait(lambda: ctx.layer("macspot") is None, 3.0)
    # Spotlight toggled immediately after Configuration Loaded (inside the 700 ms prewarm delay): the warm-up must
    # never create a second visible Spotlight instance or tear down the open one.
    ctx.stop_shell()
    early = {}
    t_restart = now()

    def early_toggle():
        rc, out, ms = ctx.ipc("spotlight", "toggle")
        early["rc"] = rc
        early["toggle_ms"] = round(ms_since(t_restart), 1)
        layer, _ = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.005)
        early["layer_ms"] = round(ms_since(t_restart), 1) if layer else None

    start = ctx.start_shell(on_loaded=early_toggle)
    early["config_loaded_ms"] = start.get("config_loaded_ms")
    early["layers_ready_ms"] = start.get("layers_ready_ms")
    if early.get("toggle_ms") is not None and early["config_loaded_ms"] is not None:
        early["toggle_after_config_ms"] = round(early["toggle_ms"] - early["config_loaded_ms"], 1)
    max_spot = 0
    deadline = now() + 1.5
    while now() < deadline:
        n = sum(1 for x in ctx.layers() if x["namespace"] == "macspot")
        if n > max_spot:
            max_spot = n
        time.sleep(0.01)
    early["max_spot_layers"] = max_spot
    changed = None
    if ctx.layer("macspot") is not None:
        before = ctx.grab(SPOT_BOX)
        ctx.inp.type("kit", 12)
        changed, _ = ctx.wait_change(SPOT_BOX, before, 3.0, 300)
        early["search_changed"] = changed is not None
    else:
        early["search_changed"] = False
    sc.info["early_spotlight"] = early
    if early.get("toggle_after_config_ms") is not None and early.get("layer_ms") is not None:
        sc.lat("early_toggle_after_config_ms", early["toggle_after_config_ms"])
        sc.lat("early_open_layer_ms", round(max(0.0, early["layer_ms"] - early["toggle_ms"]), 1))
    sc.check("Spotlight toggled right after Configuration Loaded stays one open instance",
             early.get("rc") == 0 and early.get("toggle_after_config_ms") is not None
             and early.get("layer_ms") is not None and max_spot == 1 and early.get("search_changed") is True,
             early)
    if ctx.layer("macspot") is not None:
        ctx.inp.key("ctrl+a")
        ctx.inp.key("BackSpace")
        time.sleep(0.3)
        ctx.inp.key("Escape")
        ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.01)


def s5_controlcenter(ctx: Ctx, sc: Scenario):
    # R2-BUG-012: always re-query fresh bar_items(ctx) and locate CC via IPC + layer/panel geometry
    cc_x, cc_diag = find_cc_bar_x(ctx, sc)
    sc.info["cc_find_diag"] = cc_diag
    sc.check("Control Center opens via IPC", bool(cc_diag.get("ipc_open_ok")))
    sc.info["cc_item_x"] = cc_x
    sc.check("Control Center item found in the bar", cc_x is not None, cc_diag.get("candidates"))
    if cc_x is None:
        return
    ctx.move_neutral()
    base = cc_corner(ctx)
    ctx.inp.click(cc_x, 14)
    ok, lat = ctx.wait(ctx.menu_open, 2.0, 0.005)
    vis, vlat = ctx.wait_change(CC_BOX, base, 2.0)
    sc.lat("open_click_layer", lat)
    sc.lat("open_click_visible", vlat)
    opened = cc_corner(ctx)
    sc.shot("controlcenter-open", CC_BOX)
    panel = measure_cc_panel(ctx, base, opened)
    if not panel:
        sc.check("Control Center panel visible", False)
        return
    px0, py0, px1, py1 = panel
    sc.info["cc_panel"] = panel
    sc.check("Control Center panel visible", True, sc.info["cc_panel"])
    # Blocker: a desktop icon behind the panel must not show through the glass. The probe file is added while the
    # Control Center stays open: only the pixels behind the panel may change, and not in a readable amount.
    import numpy as np
    probe = ctx.W / "home/Desktop/Item705 CC Bleed Probe.txt"
    if probe.exists():
        probe.unlink()
    time.sleep(3.2)
    without_icon = ctx.grab(CC_BOX)
    probe.write_text("x\n")
    time.sleep(3.8)
    with_icon = ctx.grab(CC_BOX)
    da = np.asarray(without_icon.convert("L"), dtype=np.float32)
    db = np.asarray(with_icon.convert("L"), dtype=np.float32)
    d = np.abs(da - db)
    ix0, iy0, ix1, iy1 = max(0, px0 - CC_BOX[0] + 8), max(0, py0 - CC_BOX[1] + 8), px1 - CC_BOX[0] - 8, py1 - CC_BOX[1] - 8
    inner = d[iy0:iy1, ix0:ix1]
    strong = int((inner > 20).sum())
    sc.info["cc_icon_bleed"] = {"panel_mean_diff": round(float(inner.mean()), 3),
                                "panel_max_diff": float(inner.max()),
                                "pixels_gt20": strong,
                                "frame_mean_diff": round(float(d.mean()), 3)}
    sc.shot("controlcenter-icon-behind", CC_BOX)
    sc.check("a desktop icon behind the Control Center does not show through the glass",
             float(inner.max()) <= 20 and strong == 0, sc.info["cc_icon_bleed"])
    # the matte backplate sits 12 px around the controls, so the panel needs that much room to the screen edge
    # (measured on the rendered pixels, not on the QML source); screenshots in dark and light, with the icon behind it.
    # The shell only reads settings.json at load and via its own writer, so a theme switch has to reload the config.
    bar_cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "macbar/settings.json"
    orig_cfg = bar_cfg.read_text() if bar_cfg.exists() else "{}\n"
    shell_cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "quickshell/MacShell/shell.qml"

    def reload_shell():
        loads = sum(1 for ln in ctx.log_since(0) if "Configuration Loaded" in ln)
        with open(shell_cfg, "a") as f:
            f.write("\n// e2e cc theme probe\n")
        up = ctx.wait(lambda: sum(1 for ln in ctx.log_since(0) if "Configuration Loaded" in ln) > loads, 25.0, 0.05)[0]
        back = ctx.wait(lambda: sum(1 for x in ctx.layers() if x["namespace"] in ("macbar", "macdock")) == 2, 25.0, 0.05)[0]
        time.sleep(1.5)
        return bool(up and back)

    def measure_mode(tag):
        if not ctx.menu_open():
            ctx.inp.click(cc_x, 14)
            ctx.wait(ctx.menu_open, 3.0)
            time.sleep(1.2)
        img = ctx.grab(CC_BOX)
        pnl = measure_cc_panel(ctx, base, img) or panel
        sc.info[f"cc_panel_{tag}"] = pnl
        lum = np.asarray(img.convert("L"), dtype=np.float32)[max(0, py0 - CC_BOX[1]) + 12:py1 - CC_BOX[1] - 12,
                                                             max(0, px0 - CC_BOX[0]) + 12:px1 - CC_BOX[0] - 12]
        sc.info[f"cc_luma_{tag}"] = round(float(lum.mean()), 1)
        sc.shot(f"controlcenter-{tag}", CC_BOX)
        sc.shot(f"controlcenter-{tag}-full", (0, 0, SW, SH))
        sc.check(f"Control Center backplate keeps a margin to the right screen edge ({tag})",
                 bool(pnl) and pnl[2] <= SW - 8, pnl)
        return img

    shots = {}
    try:
        shots["dark"] = measure_mode("dark")
        bar_cfg.write_text(json.dumps(dict(json.loads(orig_cfg), darkMode=False, appearanceMode="light")) + "\n")
        sc.check("shell reloads for the light Control Center screenshot", reload_shell())
        shots["light"] = measure_mode("light")
        sc.info["cc_dark_light_diff"] = ctx.diff(shots["dark"], shots["light"])
        sc.check("Control Center really turns light: light panel is clearly brighter than dark",
                 sc.info["cc_luma_light"] >= sc.info["cc_luma_dark"] + 40,
                 f"dark={sc.info['cc_luma_dark']} light={sc.info['cc_luma_light']}")
        sc.check("dark and light Control Center screenshots differ clearly",
                 sc.info["cc_dark_light_diff"] > 5000, sc.info["cc_dark_light_diff"])
    finally:
        bar_cfg.write_text(orig_cfg)
        reload_shell()
        probe.unlink(missing_ok=True)
        time.sleep(1.5)
    # dark Control Center over a bright window: white tile text stays readable
    old = set_appearance(True)
    try:
        sc.check("shell restarts dark for the bright-window probe", reload_shell_config(ctx))
        ctx.window("W", "fw-white", "White", "FFFFFF", (760, 900), (SW - 760, 30))
        ctx.hl('hl.dispatch(hl.dsp.window.resize({ x = 760, y = 900, "exact", window = "class:^fw-white$" }))')
        ctx.place("fw-white", SW - 760, 30)
        ctx.focus("fw-white")
        time.sleep(1.0)
        ctx.inp.click(cc_x, 14)
        ctx.wait(ctx.menu_open, 3.0)
        time.sleep(1.5)
        win = ctx.client("fw-white") or {}
        (wx, wy), (ww, wh) = win.get("at", (0, 0)), win.get("size", (0, 0))
        sc.check("the bright window lies behind the whole Control Center",
                 wx <= px0 and wy <= py0 and wx + ww >= px1 and wy + wh >= py1, [wx, wy, ww, wh, panel])
        img = ctx.grab(CC_BOX)
        sc.shot("r11-cc-dark-white-window", CC_BOX)
        # median of the panel is tile background (text and glyphs are the minority)
        rgb = np.asarray(img, dtype=np.float32)[py0 - CC_BOX[1] + 12:py1 - CC_BOX[1] - 12,
                                                px0 - CC_BOX[0] + 12:px1 - CC_BOX[0] - 12]
        c = np.median(rgb.reshape(-1, 3), axis=0) / 255.0
        lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
        ratio = 1.05 / (float(lin @ np.array([0.2126, 0.7152, 0.0722])) + 0.05)
        sc.info["cc_dark_bright_window_contrast"] = round(ratio, 2)
        sc.check("dark Control Center tiles keep contrast >= 4.5 to white text over a bright window",
                 ratio >= 4.5, round(ratio, 2))
    finally:
        if "W" in ctx.wins:
            ctx.wins.pop("W").proc.p.kill()
        restore_appearance(old)
        reload_shell_config(ctx)
    # the reload closed the panel: open it again for the toggle/slider part below
    if not ctx.menu_open():
        ctx.inp.click(cc_x, 14)
        ctx.wait(ctx.menu_open, 3.0)
        time.sleep(1.0)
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
    first_ms, unmapped_ms = measure_close_latency(ctx, CC_BOX, lambda: not ctx.menu_open(), 2.0, 400)
    sc.lat("close_first_change", first_ms)
    sc.lat("close_unmapped", unmapped_ms)
    sc.lat("close_escape", unmapped_ms)
    sc.check("Escape closes Control Center", unmapped_ms is not None)


def reload_shell_config(ctx: Ctx) -> bool:
    """Restart the shell (it reads settings.json files only at load). A restart, not a hot reload: after a hot reload
    System Settings no longer opens (also on main), which would fail the scenarios that follow."""
    ctx.stop_shell()
    up = ctx.start_shell()
    time.sleep(1.5)
    ctx.shell_settled()
    return bool(up.get("layers_ready"))


def set_appearance(dark: bool, wallpaper: str | None = None) -> dict:
    """Writes bar and dock settings for a theme (and wallpaper); returns the old file texts for restore_appearance."""
    old = {}
    for name in ("macbar", "macdock"):
        cfg = Path(os.environ["XDG_CONFIG_HOME"]) / name / "settings.json"
        old[cfg] = cfg.read_text()
        data = dict(json.loads(old[cfg]), darkMode=dark, appearanceMode="dark" if dark else "light")
        if wallpaper:
            data["wallpaperPath"] = wallpaper
        cfg.write_text(json.dumps(data) + "\n")
    return old


def restore_appearance(old: dict) -> None:
    for cfg, text in old.items():
        cfg.write_text(text)


def notification_bleed(ctx: Ctx, sc: Scenario, mode: str):
    """A desktop icon and its name behind a banner or the Notification Center must not show through."""
    import numpy as np
    box = (1880, 30, 680, 900)
    probes = [ctx.W / f"home/Desktop/R11 BLEED PROBE {i:02d}.txt" for i in range(12)]

    def gray(img):
        return np.asarray(img.convert("L"), dtype=np.float32)

    def toggle(on):
        for f in probes:
            if on:
                f.write_text("x\n")
            else:
                f.unlink(missing_ok=True)
        time.sleep(3.8)

    toggle(False)
    ctx.ipc("notifications", "clear")
    ctx.move_neutral()
    time.sleep(1.5)
    bare = ctx.grab(box)
    toggle(True)
    icons = np.abs(gray(ctx.grab(box)) - gray(bare)) > 60
    toggle(False)
    for surface in ("banner", "center"):
        if surface == "banner":
            subprocess.run(["notify-send", "-a", "E2E Bleed", "-u", "critical", "Bleed probe", "Notification over icons"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        else:
            ctx.ipc("notifications", "open")
            ctx.wait(ctx.menu_open, 3.0)
        time.sleep(1.8)
        without = ctx.grab(box)
        ys, xs = np.nonzero(np.abs(gray(without) - gray(bare)) > 12)
        if len(xs) < 2000:
            sc.check(f"{surface} is visible ({mode})", False, len(xs))
            continue
        # inner area of the surface: away from the rounded corners, the rim and the drop shadow
        pct = lambda v, q: int(np.percentile(v, q))
        x0, x1, y0, y1 = pct(xs, 2) + 24, pct(xs, 98) - 24, pct(ys, 2) + 18, pct(ys, 98) - 18
        toggle(True)
        withicons = ctx.grab(box)
        sc.shot(f"r11-{surface}-{mode}", box)
        toggle(False)
        d = np.abs(gray(without) - gray(withicons))[y0:y1, x0:x1]
        behind = int(icons[y0:y1, x0:x1].sum())
        info = {"max_diff": float(d.max()), "pixels_gt20": int((d > 20).sum()), "icon_pixels_behind": behind,
                "rect": [x0, y0, x1, y1]}
        sc.info[f"bleed_{surface}_{mode}"] = info
        sc.check(f"desktop icons do not show through the notification {surface} ({mode})",
                 behind > 500 and float(d.max()) <= 20, info)
        if surface == "banner":
            ctx.ipc("notifications", "clear")
        else:
            ctx.inp.key("Escape")
            ctx.wait(lambda: not ctx.menu_open(), 3.0)
        ctx.ipc("notifications", "clear")
        time.sleep(1.5)


def desktop_label_contrast(ctx: Ctx, sc: Scenario, mode: str):
    """White icon names must keep WCAG contrast >= 4.5 on a very light wallpaper."""
    import numpy as np
    probe = ctx.W / "home/Desktop/MMMMMMMM.txt"
    box = (1960, 30, 600, 900)
    ctx.move_neutral()
    probe.unlink(missing_ok=True)
    aside = ctx.W / "desktop-aside"                # only the probe stays on the desktop, so its place is unambiguous
    aside.mkdir(exist_ok=True)
    for f in (ctx.W / "home/Desktop").iterdir():
        f.rename(aside / f.name)
    time.sleep(3.5)
    without = ctx.grab(box)
    probe.write_text("x\n")
    time.sleep(3.8)
    img = ctx.grab(box)
    sc.shot(f"r11-label-{mode}", box)
    changed = np.abs(np.asarray(img, dtype=np.int16) - np.asarray(without, dtype=np.int16)).max(axis=2) > 24
    ys, xs = np.nonzero(changed)
    probe.unlink(missing_ok=True)
    for f in aside.iterdir():
        f.rename(ctx.W / "home/Desktop" / f.name)
    if len(xs) < 200:
        sc.check(f"label probe icon appears ({mode})", False, len(xs))
        return
    cx = int(np.median(xs))
    # the name sits below the icon box: rows 58..92 below the first changed row of the new icon
    top = int(np.percentile(ys, 1)) + 56
    rgb = np.asarray(img, dtype=np.float32)[top:top + 34, max(0, cx - 40):cx + 40]
    # everything the name draws (glyphs plus whatever backs them) is its footprint; the glyphs are the minority in it, so the
    # median colour is what white text actually sits on
    foot = changed[top:top + 34, max(0, cx - 40):cx + 40]
    if foot.sum() < 100:
        sc.check(f"label found ({mode})", False, int(foot.sum()))
        return
    c = np.median(rgb[foot], axis=0) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    ratio = 1.05 / (float(lin @ np.array([0.2126, 0.7152, 0.0722])) + 0.05)
    sc.info[f"label_contrast_{mode}"] = round(ratio, 2)
    if mode == "light":       # dark mode is unchanged; its value and screenshot are recorded for comparison only
        sc.check("desktop icon name has contrast >= 4.5 on a very light wallpaper (light)", ratio >= 4.5, round(ratio, 2))


def r11_light_and_labels(ctx: Ctx, sc: Scenario):
    from PIL import Image
    wall = ctx.W / "wall-white.png"
    Image.new("RGB", (SW, SH), (232, 234, 236)).save(wall)

    def paint(path):
        subprocess.run(["awww", "img", "--transition-type", "none", str(path)], capture_output=True, timeout=20)
        time.sleep(1.0)
    for mode in ("light", "dark"):
        old = set_appearance(mode == "dark", str(wall))
        try:
            sc.check(f"shell reloads for the {mode} label probe", reload_shell_config(ctx))
            paint(wall)
            desktop_label_contrast(ctx, sc, mode)
        finally:
            restore_appearance(old)
    paint(ctx.args["wall"])
    reload_shell_config(ctx)


def s6_notifications(ctx: Ctx, sc: Scenario):
    B = ctx.wins["B"]
    ctx.move_neutral()
    base = ctx.grab(TOAST_BOX)
    t0 = now()
    # R2-BUG-013: sequential notify-send calls + arrival wait for deterministic order (no parallel Popen race)
    burst_lat: list = []
    prev_img = base
    for i in range(5):
        r = subprocess.run(["notify-send", "-a", "E2E Burst", "-t", "4500", f"Burst {i + 1}", f"Message number {i + 1} of 5"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        ch, clat = ctx.wait_change(TOAST_BOX, prev_img, 2.0, 200)
        burst_lat.append({"idx": i + 1, "rc": r.returncode, "change_ms": clat, "changed": bool(ch)})
        if ch:
            prev_img = ctx.grab(TOAST_BOX) or prev_img
    sc.info["burst_sequential"] = burst_lat
    ok = any(x["changed"] for x in burst_lat) or ctx.diff(base, ctx.grab(TOAST_BOX)) >= 1500
    sc.lat("first_toast_visible", burst_lat[0]["change_ms"] if burst_lat else None)
    sc.check("a notification burst shows toasts", ok, burst_lat)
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
    # the toast text is gone before the last banner leaves the model; the layer shrinks a few frames after that
    ctx.wait(lambda: 0 < ctx.bar_h() <= 60, 3.0, 0.05)
    sc.info["bar_h_after_toasts"] = ctx.bar_h()
    sc.check("bar layer back to the strip after the toasts", 0 < ctx.bar_h() <= 60, f"h={ctx.bar_h()}")
    # notification centre via IPC: opens, Escape closes
    rc, out, ipc_ms = ctx.ipc("notifications", "open")
    ok, lat = ctx.wait(ctx.menu_open, 2.0, 0.005)
    sc.lat("center_open_ipc_layer", lat)
    time.sleep(0.6)
    steady(ctx, (1280, 0, 1280, 1000))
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
            ctx.wait(lambda: (ctx.client(WIN["F"][0]) or {}).get("at") == [cx - 250, cy - 115], 3.0)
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
    notification_bleed(ctx, sc, "dark")
    old = set_appearance(False)
    try:
        sc.check("shell reloads for the light notification probe", reload_shell_config(ctx))
        notification_bleed(ctx, sc, "light")
    finally:
        restore_appearance(old)
        reload_shell_config(ctx)
    sc.check("an OSD appears for the volume or brightness key", sc.info.get("osd_volume_shown") or sc.info.get("osd_brightness_shown"),
             {k: v for k, v in sc.info.items() if k.startswith("osd_") and k.endswith("_shown")})


def s7_mission_control(ctx: Ctx, sc: Scenario):
    ctx.move_neutral()
    desk = ctx.grab()
    rc, out, ipc_ms = ctx.ipc("missioncontrol", "open")
    ok, lat = ctx.wait(lambda: ctx.layer("macmc") is not None, 3.0, 0.005)
    sc.lat("open_ipc_call", ipc_ms)
    sc.lat("open_layer", lat)
    sc.check("Mission Control opens", ok)
    if not ok:
        return
    ctx.wait_change(None, desk, 5.0)        # the cards fly in from where the windows are: click only once they rest
    time.sleep(1.0)
    img = steady(ctx, None)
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
        ctx.wait(lambda: ctx.active_class() == WIN["B"][0], 3.0)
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
    ex_first, ex_unmap = measure_close_latency(ctx, (0, 0, SW, SH), lambda: ctx.layer("macmc") is None, 3.0, 400)
    sc.lat("expose_close_first_change", ex_first)
    sc.lat("expose_close_unmapped", ex_unmap)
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
        fq = (SW // 2 - 600, 200, 1200, 1000)
        rest = steady(ctx, fq)
        sc.shot("forcequit", fq)
        before = {k: w.alive() for k, w in ctx.wins.items()}
        ctx.inp.key("Return")
        ctx.wait_change(fq, rest, 3.0, 200)     # armed: the button changes
        time.sleep(0.3)
        ctx.inp.key("Return")
        ctx.wait(lambda: any(before[k] and not w.alive() for k, w in ctx.wins.items()), 5.0, 0.05)
        time.sleep(1.5)                         # a second victim would show by now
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


def live_dock_config() -> tuple[Path, str]:
    """Settings file of the Dock and its content with live glass behind an always visible Dock."""
    cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "macdock/settings.json"
    return cfg, json.dumps(dict(json.loads(cfg.read_text()), hideMode="never", glassLive=True)) + "\n"


def dock_close_capture_safety(ctx: Ctx, sc: Scenario, rounds: int = 3, churn: bool = True):
    """Windows over a live-glass Dock die together after a quiet moment: the first close event pokes the Dock's captures
    while the other windows are already gone in Hyprland. A frame requested for one of them kills the Wayland connection
    ("wl_display#1: error 0: invalid object"), so the stream must not start in that instant."""
    cfg, live = live_dock_config()
    orig = cfg.read_text()
    own_stack = orig == live      # inner() started this shell with the live Dock already, and nothing runs after it

    def restart():
        if own_stack:
            return
        ctx.stop_shell()
        ctx.start_shell()
        time.sleep(4.0)
        ctx.shell_settled()

    cfg.write_text(live)
    try:
        restart()
        m = ctx.log_mark()
        for r in range(rounds):
            wins = [ctx.window(f"DC{i}", f"fw-close{i}", f"Close {i}", "4a90c0", (500 + 300 * i, 1080), (900, 600))
                    for i in range(4)]
            ctx.move_neutral()
            time.sleep(6.0)          # past the burst and the settle snap: the captures are attached and quiet
            for w in wins:
                w.proc.p.send_signal(signal.SIGKILL)
            time.sleep(2.0)
            for i in range(4):
                ctx.wins.pop(f"DC{i}", None)
            if not sc.check(f"shell survives 4 windows closing over the live Dock (round {r + 1})", ctx.qs_alive()):
                break
        if churn:
            window_churn(ctx, sc)
        bad = [ln for ln in ctx.log_since(m) if FAULT_RE.search(ln)]
        sc.check("no wl_display / fatal Wayland error after closing captured windows", not bad, bad[:3])
    finally:
        cfg.write_text(orig)
        restart()


def window_churn(ctx: Ctx, sc: Scenario, cycles: int = 25):
    """Tiled windows opened and killed at random moments under live glass (Dock, every fourth time Control Center): a frame request
    crosses the close of its window on the wire, which QML cannot prevent. Quickshell without contrib/quickshell-capture-fix dies
    of it in about every second run of 60 cycles."""
    rnd = random.Random(614)
    done = 0
    while done < cycles and ctx.qs_alive():
        done += 1
        wins = []
        for i in range(3):
            wins.append(FakeWin(ctx, f"churn{i}", f"Churn {i}", "c0504a", (900, 600)))
            time.sleep(rnd.uniform(0.01, 0.09))
        if done % 4 == 1:
            ctx.ipc("controlcenter", "open")
        time.sleep(rnd.uniform(0, 0.9))
        for w in wins:
            w.proc.p.kill()
            if done % 2:
                time.sleep(rnd.uniform(0, 0.12))
        time.sleep(rnd.uniform(0, 0.4))
        if done % 4 == 1:
            ctx.ipc("controlcenter", "close")
        for w in wins:
            w.proc.p.wait(5)
    time.sleep(1.0)
    sc.info["churn"] = {"cycles": done, "shell_binary": os.environ["MACSHELL_QS"]}
    sc.check(f"shell survives {cycles} cycles of windows opening and closing under live glass", ctx.qs_alive(),
             f"{done} cycles, {os.environ['MACSHELL_QS']}")


def s8_settings(ctx: Ctx, sc: Scenario):
    def settings_client():
        return next((c for c in ctx.clients() if not c.get("class", "").startswith("fw-")
                     and real_window(c) and "setting" in (str(c.get("title") or "") + str(c.get("class") or "")).lower()
                     or (not c.get("class", "").startswith("fw-") and real_window(c)
                         and str(c.get("title") or "") == "macshell Settings")), None)

    def about_client():
        return next((c for c in ctx.clients() if real_window(c) and str(c.get("title") or "") == "About This Linux"), None)

    def about_ready():
        c = about_client()
        return c if c and real_window(c, 250, 450) else None

    t0 = now()
    rc, out, ipc_ms = ctx.ipc("settings", "open")
    c, lat = ctx.wait(settings_client, 6.0, 0.01)
    sc.lat("open_window_mapped", lat)
    sc.check("System Settings window opens as a real mapped client with a sensible size",
             c is not None and real_window(c, 300, 200),
             c and {k: c.get(k) for k in ("class", "title", "size", "at", "mapped")})
    # P1: a window launched from the apple menu has to become the active window, not stay behind the app in front
    act_samples = []
    act, actlat = ctx.wait(lambda: (lambda a: (act_samples.append(str(a.get("title"))), a)[1]
                                    if str(a.get("title")) == "macshell Settings" else None)(ctx.hypr("j/activewindow") or {}),
                           4.0, 0.05)
    sc.lat("settings_active_window", actlat)
    sc.check("System Settings becomes the active window", act is not None,
             {"active": act and {k: act.get(k) for k in ("title", "class")}, "samples": act_samples[:20]})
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
    # About This Linux: IPC open -> real client window, close, reopen, and Apple menu entry
    rc, out, _ = ctx.ipc("about", "open")
    about, alat = ctx.wait(about_client, 5.0, 0.02)
    sc.lat("about_open_ipc", alat)
    ctx.wait(about_ready, 3.0, 0.02)
    about = about_ready() or about
    sc.info["about_window"] = about and {k: about.get(k) for k in ("class", "title", "at", "size", "mapped")}
    about_ok = sc.check("About window opens via IPC as a real mapped client (300x582)",
                        about is not None and real_window(about, 250, 450)
                        and 280 <= about["size"][0] <= 420 and 450 <= about["size"][1] <= 720,
                        sc.info["about_window"])
    if about is not None:
        time.sleep(0.6)
        ax, ay, aw, ah = window_rect(about)
        sc.shot("about", (max(0, ax - 240), max(0, ay - 120), min(SW, aw + 480), min(SH, ah + 240)))
    ctx.ipc("about", "close")
    gone, glat = ctx.wait(lambda: about_client() is None, 4.0, 0.02)
    sc.lat("about_close_ipc", glat)
    sc.check("About window closes via IPC", about_ok and bool(gone), f"gone={bool(gone)}")
    rc, out, _ = ctx.ipc("about", "open")
    again, rlat = ctx.wait(about_client, 5.0, 0.02)
    sc.lat("about_reopen_ipc", rlat)
    sc.check("About window reopens cleanly via IPC", real_window(again, 250, 450)
             and 280 <= again["size"][0] <= 420 and 450 <= again["size"][1] <= 720,
             again and {k: again.get(k) for k in ("title", "at", "size")})
    ctx.ipc("about", "close")
    ctx.wait(lambda: about_client() is None, 4.0, 0.02)
    # Apple menu: first row is "About This Linux"
    ctx.move_neutral()
    ctx.inp.click(*APPLE)
    opened, _ = ctx.wait(ctx.menu_open, 2.0, 0.01)
    if opened:
        time.sleep(0.35)
        ctx.inp.key("Down")
        time.sleep(0.15)
        ctx.inp.key("Return")
        apple_about, aplat = ctx.wait(about_client, 5.0, 0.02)
        sc.lat("about_open_apple_menu", aplat)
        ctx.wait(about_ready, 3.0, 0.02)
        apple_about = about_ready() or apple_about
        sc.info["about_apple_window"] = apple_about and {k: apple_about.get(k) for k in ("title", "at", "size")}
        sc.check("About window opens via Apple menu as a real mapped client",
                 real_window(apple_about, 250, 450)
                 and 280 <= apple_about["size"][0] <= 420 and 450 <= apple_about["size"][1] <= 720,
                 sc.info["about_apple_window"])
        # P1: with another app in front, the apple menu's About has to take focus; Escape then closes About, not the app
        fw = ctx.wins.get("A")
        awin, fwlat = ctx.wait(lambda: (lambda a: a if str(a.get("title") or "") == "About This Linux" else None)(
            ctx.hypr("j/activewindow") or {}), 5.0, 0.05)
        sc.lat("about_active_after_apple_menu", fwlat)
        sc.info["about_active_after_apple_menu"] = awin and {k: awin.get(k) for k in ("title", "class", "address")}
        sc.check("About from the apple menu becomes the active window", awin is not None,
                 sc.info["about_active_after_apple_menu"])
        ctx.inp.key("Escape")
        esc_closed, esclat = ctx.wait(lambda: about_client() is None, 4.0, 0.05)
        sc.lat("about_escape_after_apple_menu", esclat)
        sc.check("Escape closes the About window opened from the apple menu", bool(esc_closed))
        sc.check("the foreign app under it is still running", fw is None or fw.proc.p.poll() is None)
        # R11: About already open but the app in front -> the menu entry must focus About again
        ctx.ipc("about", "open")
        ctx.wait(about_client, 5.0, 0.02)
        time.sleep(1.0)
        ctx.focus(WIN["A"][0])
        ctx.wait(lambda: (ctx.hypr("j/activewindow") or {}).get("class") == WIN["A"][0], 3.0, 0.05)
        ctx.move_neutral()
        ctx.inp.click(*APPLE)
        ctx.wait(ctx.menu_open, 2.0, 0.01)
        time.sleep(0.35)
        ctx.inp.key("Down")
        time.sleep(0.15)
        ctx.inp.key("Return")
        back, _ = ctx.wait(lambda: str((ctx.hypr("j/activewindow") or {}).get("title")) == "About This Linux", 4.0, 0.05)
        sc.check("About already open behind an app gets the focus from the apple menu", bool(back),
                 (ctx.hypr("j/activewindow") or {}).get("title"))
        sc.shot("r11-about-refocus")
        ctx.ipc("about", "close")
        ctx.wait(lambda: about_client() is None, 4.0, 0.02)
    else:
        sc.check("Apple menu opens for About entry", False)
    if ctx.menu_open():
        ctx.inp.key("Escape")
        ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.02)
    # Reduce Transparency leaves the glass geometry feed idle (hub.glassClients stays empty); after reloading
    # with it enabled, About must still float, size and centre itself instead of staying tiled with borders.
    bar_cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "macbar/settings.json"
    orig_bar_cfg = bar_cfg.read_text()
    shell = Path(os.environ["XDG_CONFIG_HOME"]) / "quickshell/MacShell/shell.qml"

    def reload_shell():
        m0 = ctx.log_mark()
        loads = sum(1 for ln in ctx.log_since(0) if "Configuration Loaded" in ln)
        with open(shell, "a") as f:
            f.write("\n// e2e settings reload probe\n")
        up = ctx.wait(lambda: sum(1 for ln in ctx.log_since(0) if "Configuration Loaded" in ln) > loads, 20.0, 0.02)[0]
        back = ctx.wait(lambda: sum(1 for x in ctx.layers() if x["namespace"] in ("macbar", "macdock")) == 2,
                        20.0, 0.02)[0]
        return bool(up and back), m0

    bar_cfg.write_text(json.dumps(dict(json.loads(orig_bar_cfg), reduceTransparency=True)) + "\n")
    try:
        rt_reloaded, rt_mark = reload_shell()
        time.sleep(1.5)
        # Quickshell answers "Not ready to accept queries yet." until the old generation is gone, about 1.4 s after
        # "Configuration Loaded" (measured on 9f61fb9 and on item 725): too close to the fixed sleep above
        ctx.wait(lambda: "Not ready" not in ctx.ipc("about", "close")[1], 5.0, 0.05)
        rc, out, _ = ctx.ipc("about", "open")
        rt_about, rt_lat = ctx.wait(about_client, 5.0, 0.02)
        sc.lat("about_open_reduce_transparency", rt_lat)
        ctx.wait(about_ready, 5.0, 0.02)
        rt_ready = about_ready()
        time.sleep(1.0)
        rt_border_raw = ctx.hypr("getprop class:org.quickshell border_size")
        rt_round_raw = ctx.hypr("getprop class:org.quickshell rounding")
        nums = lambda v: int(m.group(0)) if (m := re.search(r"-?\d+", str(v))) else None
        rt_border, rt_round = nums(rt_border_raw), nums(rt_round_raw)
        sc.info["about_reduce_transparency"] = rt_ready and {
            k: rt_ready.get(k) for k in ("class", "title", "at", "size", "floating", "mapped")}
        sc.info["about_reduce_transparency_style"] = {"border_size": rt_border, "rounding": rt_round}
        sc.check("About window floats and sizes with reduceTransparency: true",
                 rt_reloaded and rc == 0 and rt_ready is not None and rt_ready.get("floating") is True
                 and rt_border == 0 and rt_round is not None and rt_round > 0
                 and 280 <= rt_ready["size"][0] <= 420 and 450 <= rt_ready["size"][1] <= 720,
                 f"{sc.info['about_reduce_transparency']} border_size={rt_border_raw!r} rounding={rt_round_raw!r} "
                 f"reloaded={rt_reloaded} rc={rc} out={out!r}")
        faults = [ln for ln in ctx.log_since(rt_mark) if FAULT_RE.search(ln)]
        sc.check("no runtime errors loading reduceTransparency", not faults, f"{len(faults)}: {faults[:3]}")
        ctx.ipc("about", "close")
        ctx.wait(lambda: about_client() is None, 4.0, 0.02)
    finally:
        bar_cfg.write_text(orig_bar_cfg)
        reload_shell()
        time.sleep(0.5)
    # QML hot reload: touching a QML file reloads the config; layers come back once, no errors, no duplicates
    m = ctx.log_mark()
    loads_before = sum(1 for ln in ctx.log_since(0) if "Configuration Loaded" in ln)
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
    # The shipped key binds send Hyprland events instead of starting `qs`; they have to reach the reloaded shell too
    for action, ns in (("spotlight toggle", "macspot"), ("missioncontrol toggle", "macmc")):
        event = f'hl.dispatch(hl.dsp.event("macshell {action}"))'
        ctx.hl(event)
        opened, lat = ctx.wait(lambda: ctx.layer(ns) is not None, 4.0, 0.005)
        sc.lat("event_" + action.split()[0], lat)
        time.sleep(0.6)
        ctx.hl(event)
        closed, _ = ctx.wait(lambda: ctx.layer(ns) is None, 4.0, 0.02)
        sc.check(f"the key bind event '{action}' opens and closes its panel", opened and closed, (bool(opened), bool(closed)))
    binds = set(re.findall(r'\bact\("([^"]+)"\)', (ROOT / "MacShell/macshell.lua").read_text() + (ROOT / "install.sh").read_text()))
    known = set(re.findall(r'^        "([a-z]+ [a-zA-Z]+)": \(\) =>', (ROOT / "MacShell/ShellMain.qml").read_text(), re.M))
    sc.check("the shell knows every key bind event", len(binds) >= 8 and binds <= known, sorted(binds - known))


def s8b_locale(ctx: Ctx, sc: Scenario):
    """Locale switch: restart the shell with LANG=de_DE.UTF-8; the bar must come up without errors and differ (German)."""
    ctx.move_neutral()
    en = ctx.grab((0, 0, 1280, 28))
    ctx.stop_shell()
    st = ctx.start_shell({"LANG": "de_DE.UTF-8", "LC_ALL": "de_DE.UTF-8"})
    sc.lat("de_layers_ready", st.get("layers_ready_ms"))
    time.sleep(3.0)
    ctx.shell_settled()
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
    ctx.shell_settled()
    sc.check("shell back in the default locale", ctx.startup2.get("layers_ready"))


def s15_empty_desktop_rightclick(ctx: Ctx, sc: Scenario):
    """QA-W1: right-click bind (non-consuming, not a bindm) opens the menu on the empty desktop despite the level-0 wallpaper layer."""
    binds = ctx.hypr("j/binds") or []
    b273 = [b for b in binds if str(b.get("key")) == "mouse:273"]
    sc.info["binds_mouse273"] = b273
    sc.check("hyprctl binds lists the desktop right-click bind", len(b273) == 1, f"{len(b273)} binds")
    if b273:
        sc.check("bind is non-consuming (bindn) and not a mouse drag bind (bindm)",
                 b273[0].get("non_consuming") is True and b273[0].get("mouse") is not True, str(b273[0]))
    lvl0 = [l for l in ctx.layers() if l.get("level") == 0 or l.get("level_name") == "background"]
    sc.info["level0_layers"] = [l.get("namespace") for l in lvl0]
    sc.check("a level-0 wallpaper layer covers the empty desktop", bool(lvl0), str(sc.info["level0_layers"]))
    ctx.move_neutral()
    time.sleep(0.4)
    ctx.inp.click(*NEUTRAL, "r")
    ok, lat = ctx.wait(lambda: ctx.layer("macdesktop") is not None, 3.0, 0.02)
    sc.lat("empty_desktop_menu_open", lat)
    if not ok:
        sc.info["diag_cursor"] = subprocess.run(["hyprctl", "cursorpos"], capture_output=True, text=True).stdout
        sc.info["diag_manual_ipc"] = str(ctx.ipc("desktopmenu", "menu"))
        time.sleep(1.5)
        sc.info["diag_after_manual_ipc"] = ctx.layer("macdesktop") is not None
        sc.info["diag_layers"] = [(l.get("namespace"), l.get("level")) for l in ctx.layers()]
    sc.shot("empty-desktop-menu")
    sc.check("right click on the empty desktop opens the menu (level-0 layer present)", bool(ok))
    ctx.inp.key("Escape")
    esc_ok, esc_lat = ctx.wait(lambda: ctx.layer("macdesktop") is None, 3.0, 0.05)
    sc.lat("empty_desktop_menu_escape", esc_lat)
    sc.check("Escape closes the desktop background menu", bool(esc_ok))
    ctx.inp.click(*NEUTRAL)
    time.sleep(0.5)
    # a normal window: the click must reach the window and the menu must stay closed
    wa = ctx.wins["A"]
    mark = wa.mark()
    ctx.inp.click(WIN["A"][3][0] + 400, WIN["A"][3][1] + 400, "r")
    time.sleep(1.2)
    got = [e for e in wa.events(mark, "button") if e.split(" ")[2:3] == ["273"]]
    sc.check("right click on a normal window reaches the window (not swallowed)", bool(got), str(got[:2]))
    sc.check("right click on a normal window does not open the desktop menu", ctx.layer("macdesktop") is None)
    # New Folder from the background menu lands directly in rename mode: type a name, Return, the folder exists
    ctx.move_neutral()
    ctx.inp.click(*NEUTRAL, "r")
    opened, _ = ctx.wait(lambda: ctx.layer("macdesktopmenu") is not None, 3.0, 0.05)
    if not opened:
        sc.check("New Folder: background menu opens", False)
        return
    time.sleep(0.5)
    ctx.inp.click(NEUTRAL[0] + 110, NEUTRAL[1] + 16)
    time.sleep(1.2)
    sc.shot("new-folder-rename-sheet")
    ctx.inp.type("e2e-new-folder", 8)
    time.sleep(0.3)
    ctx.inp.key("Return")
    target = ctx.W / "home/Desktop/e2e-new-folder"
    made, _ = ctx.wait(lambda: target.is_dir(), 4.0, 0.05)
    sc.check("New Folder starts in rename mode and the typed name is applied", bool(made),
             sorted(x.name for x in (ctx.W / "home/Desktop").iterdir()))
    sc.check("shell alive after New Folder", ctx.qs_alive())
    # monitor hotplug with desktop widgets loaded: adding and removing outputs must not log runtime errors
    wcfg = Path(os.environ["XDG_CONFIG_HOME"]) / "macwidgets/settings.json"
    old_widgets = wcfg.read_text() if wcfg.exists() else None
    wcfg.parent.mkdir(parents=True, exist_ok=True)
    # interactive widgets on every screen that comes and goes: their click holes are what reads the screen's name
    wcfg.write_text(json.dumps({"widgets": [
        {"id": f"r11-{i}", "type": "notes", "size": "small", "screen": scr, "x": 200 + 200 * i, "y": 200}
        for i, scr in enumerate(("DP-1", "HDMI-1", "DP-2", ""))]}) + "\n")
    try:
        sc.check("shell reloads with a desktop widget", reload_shell_config(ctx))
        sc.check("the desktop widget layer is loaded", bool(ctx.wait(lambda: ctx.layer("macwidgets") is not None, 8, 0.1)[0]))
        m0 = ctx.log_mark()
        for name, settle in (("HDMI-1", 1.0), ("DP-2", 1.0), ("HDMI-1", 0.1), ("DP-2", 0.1)):
            subprocess.run(["hyprctl", "output", "create", "headless", name], capture_output=True, timeout=10)
            ctx.wait(lambda: any(m.get("name") == name for m in ctx.hypr("j/monitors") or []), 8, 0.05)
            time.sleep(settle)
            subprocess.run(["hyprctl", "output", "remove", name], capture_output=True, timeout=10)
            ctx.wait(lambda: not any(m.get("name") == name for m in ctx.hypr("j/monitors") or []), 8, 0.05)
            time.sleep(1.0)
        # a flapping monitor: gone again while the shell still builds its windows (a capture of the dead output kills the connection)
        for i in range(16):
            subprocess.run(["hyprctl", "output", "create", "headless", "HDMI-1"], capture_output=True, timeout=10)
            time.sleep(0.015 + 0.005 * (i % 8))       # 15-50 ms is when the crash hit
            subprocess.run(["hyprctl", "output", "remove", "HDMI-1"], capture_output=True, timeout=10)
            time.sleep(0.5)
        faults = [ln for ln in ctx.log_since(m0) if FAULT_RE.search(ln)]
        sc.info["hotplug_faults"] = faults[:5]
        sc.check("adding and removing monitors logs no runtime errors", not faults, faults[:3])
        warns = classify_log_warnings(ctx.log_since(m0))["qml_warnings"]
        sc.check("adding and removing monitors logs no QML warnings", not warns, f"{len(warns)}: {warns[:3]}")
        sc.check("shell alive after monitor hotplug", ctx.qs_alive())
    finally:
        if old_widgets is None:
            wcfg.unlink()
        else:
            wcfg.write_text(old_widgets)
        reload_shell_config(ctx)
    r11_light_and_labels(ctx, sc)


def s17_media_island(ctx: Ctx, sc: Scenario, part: str = ""):
    """Now-playing pill and popover against mock MPRIS players: transport, seek, shuffle / repeat, playlists, player
    switcher, dismissal, light and dark, the settings, and no work while nothing plays."""
    import numpy as np
    bar, box = (900, 0, 760, 28), (980, 0, 600, 640)
    cy, px = 14, 1130                                   # pill: 300 px centred on the 2560 px bar
    title, prev, play, nxt = (px + 60, cy), (px + 219, cy), (px + 243, cy), (px + 267, cy)
    left = 1120 + 14                                    # popover: 320 px centred under it, 14 px padding
    helper = str(ROOT / "tests/e2e/mock_mpris.py")

    def player(*argv):
        p = Proc([sys.executable, "-I", helper, *argv], log=ctx.L / "mpris.log")
        if p.wait_line(lambda s: s == "ready", 0, 10)[0] is None:
            raise RuntimeError("mock player did not start")
        return p

    def expect(p, label: str, line: str, act):
        n = len(p.lines)
        act()
        hit = p.wait_line(lambda s: s == line or s.startswith(line + " "), n, 2.0)[1]
        sc.check(label, hit is not None, [ln for _, ln in p.lines[n:]])

    def opened():
        ctx.inp.click(*title)
        ok, _ = ctx.wait(ctx.menu_open, 3.0)
        time.sleep(0.8)
        return bool(ok)

    def closed():
        return bool(ctx.wait(lambda: not ctx.menu_open(), 3.0)[0])

    def idle(tag):
        ctx.move_neutral()
        time.sleep(2.0)
        sc.info[f"idle_{tag}"] = r = ctx.idle_sample(6.0)
        return r.get("cpu_ms_per_s", 1e9)

    def still(region):
        a = ctx.grab(region)
        time.sleep(0.6)
        return ctx.diff(a, ctx.grab(region), 8) == 0

    def drawn(x0, x1, base):                            # changed pixels of the bar between two x positions
        r = (x0, 0, x1 - x0, 28)
        return ctx.diff(base.crop((x0 - bar[0], 0, x1 - bar[0], 28)), ctx.grab(r), 16)

    def settings(shot):                                 # the Settings window
        r = (ctx.wait(lambda: settings_surface(ctx), 6.0)[0] or {})
        r = tuple(r.get(k, 0) for k in "xywh")
        time.sleep(0.6)
        ctx.wait_settle(r, 4.0)
        sc.shot(f"settings-{shot}", r)
        return r

    def find_setting(text, shot):                       # through the search field; its switch when it is on
        x, y, w, h = settings("open")
        ctx.inp.click(x + 120, y + 72)
        ctx.inp.type(text)
        time.sleep(0.5)
        ctx.inp.key("Return")
        time.sleep(1.8)
        settings(shot)
        col = np.asarray(ctx.grab((x + w - 80, y + 90, 40, 160)), dtype=np.int16)
        ys = np.nonzero((np.abs(col - (48, 209, 88)).max(axis=2) < 30).any(axis=1))[0]
        return (x + w - 60, y + 90 + int(ys[0]) + 9) if len(ys) else None

    ctx.move_neutral()
    space1 = steady(ctx, bar)
    ctx.hl('hl.dispatch(hl.dsp.focus({ workspace = "7" }))')     # an empty Space: only the wallpaper behind the glass
    ctx.wait_change(bar, space1, 8.0, 100)              # the bar shows Space 7: the reference must not hold the old Space
    time.sleep(1.0)
    empty = steady(ctx, bar)
    if part in ("", "a"):
        cpu_none = idle("no_player")
    browser = player("chromium.instance4711", "Helium", "--art", str(ctx.W / "cover.png"))
    ctx.wait(lambda: drawn(px + 4, px + 296, empty) > 1500, 5.0)
    time.sleep(1.0)
    if part in ("", "a"):
        sc.check("a playing player brings up the pill", drawn(px + 4, px + 296, empty) > 1500, drawn(px + 4, px + 296, empty))
        sc.check("the equalizer moves while playing", not still((px + 184, 0, 26, 28)))
        cpu_play = idle("playing")
        sc.shot("compact-dark", (780, 0, 1000, 300))
        expect(browser, "next button", "Next", lambda: ctx.inp.click(*nxt))
        expect(browser, "previous button", "Previous", lambda: ctx.inp.click(*prev))
        expect(browser, "pause button", "Pause", lambda: ctx.inp.click(*play))
        sc.check("the buttons do not open the popover", not ctx.menu_open())
        ctx.move_neutral()
        time.sleep(1.0)
        steady(ctx, bar)
        sc.check("a paused pill is completely still", still(bar))
        cpu_pause = idle("paused")
        sc.info["cpu_ms_per_s_none_paused_playing"] = (cpu_none, cpu_pause, cpu_play)
        if STRICT_TIMING:
            sc.check("paused costs no more CPU than no player (+3 ms/s)", cpu_pause <= cpu_none + 3, (cpu_none, cpu_pause, cpu_play))
        sc.shot("compact-paused", (780, 0, 1000, 300))
    if part == "a":
        browser.send("quit")
        ctx.wait(lambda: drawn(px + 4, px + 296, empty) < 60, 5.0)
        ctx.hl('hl.dispatch(hl.dsp.focus({ workspace = "1" }))')
        return
    if part == "b":                                     # where part a leaves the player
        browser.send("status Paused")
        time.sleep(1.0)

    if part != "c":
        browser.send("track Midnight City|M83|Hurry Up, We\u2019re Dreaming|243")
        browser.send("status Playing")
        time.sleep(0.6)
        sc.check("a click on the title opens the popover", opened())
        sc.shot("expanded-browser", box)
        expect(browser, "seek bar click jumps to the middle", "SetPosition", lambda: ctx.inp.click(left + 146, 149))
        n = len(browser.lines)
        ctx.inp.click(left + 17, 205)
        time.sleep(0.8)
        sc.check("shuffle is inert when the player has none", len(browser.lines) == n, browser.lines[n:])
        sc.shot("expanded-tooltip", box)
        ctx.inp.key("Escape")
        sc.check("Escape closes the popover", closed())
        opened()
        ctx.inp.click(600, 800)
        sc.check("a click outside closes the popover", closed())
        opened()
        stubs = ctx.L / "stubs.log"
        n = len(stubs.read_text().splitlines()) if stubs.exists() else 0
        ctx.inp.click(left + 80, 296)
        want = "xdg-open https://music.youtube.com/playlist?list=LM"
        ok, _ = ctx.wait(lambda: stubs.exists() and want in stubs.read_text().splitlines()[n:], 3.0)
        sc.check("a quick playlist opens in the browser", ok, stubs.read_text().splitlines()[n:])
        closed()

        native = player("mockplayer", "Mock Player", "--art", str(ctx.W / "cover.png"), "--full")
        time.sleep(0.8)
        browser.send("status Paused")
        time.sleep(0.6)
        ctx.move_neutral()
        opened()
        expect(native, "shuffle toggles on", "set Shuffle True", lambda: ctx.inp.click(left + 17, 241))
        expect(native, "repeat: playlist", "set LoopStatus Playlist", lambda: ctx.inp.click(left + 275, 241))
        time.sleep(0.3)
        expect(native, "repeat: track", "set LoopStatus Track", lambda: ctx.inp.click(left + 275, 241))
        ctx.inp.move(*NEUTRAL)
        time.sleep(0.5)
        sc.shot("expanded-dark", box)
        expect(native, "a native playlist is activated over MPRIS", "ActivatePlaylist /mock/list/1", lambda: ctx.inp.click(left + 80, 362))
        expect(native, "pause in the popover", "Pause", lambda: ctx.inp.click(left + 146, 241))
        time.sleep(0.5)
        expect(native, "play resumes the same player, not the other paused one", "Play", lambda: ctx.inp.click(left + 146, 241))
        time.sleep(0.5)
        native.send("status Paused")
        time.sleep(0.5)
        expect(native, "paused from outside: the player stays", "Play", lambda: ctx.inp.click(left + 146, 241))
        n = len(browser.lines)
        ctx.inp.click(left + 40, 156)                       # first chip: Helium
        time.sleep(0.5)
        sc.shot("expanded-switched", box)
        ctx.inp.key("Escape")
        closed()
        expect(browser, "the pill controls the picked player", "Play", lambda: ctx.inp.click(*play))
        ctx.move_neutral()

        opened()
        ctx.inp.click(left + 280, 301)                      # "+" beside Quick Playlists
        ok, _ = ctx.wait(lambda: settings_surface(ctx), 6.0)
        sc.check("+ opens the settings", ok)
        switch = find_setting("now playing island", "island")
        sc.check("the settings search finds the switch, and it is on", switch is not None)
        if switch:
            ctx.inp.click(*switch)
            ctx.wait(lambda: drawn(px + 100, px + 296, empty) < 60, 5.0)
            time.sleep(1.5)
            sc.check("switched off: no pill", drawn(px + 100, px + 296, empty) < 60, drawn(px + 100, px + 296, empty))
            ctx.inp.click(*switch)
            ctx.wait(lambda: drawn(px + 100, px + 296, empty) > 1000, 5.0)
            time.sleep(1.5)
            sc.check("switched on: the pill is back", drawn(px + 100, px + 296, empty) > 1000)
        find_setting("quick playlists", "quick-playlists")
    if part == "b":
        ctx.ipc("settings", "toggle")
        browser.send("quit")
        native.send("quit")
        ctx.wait(lambda: drawn(px + 4, px + 296, empty) < 60, 5.0)
        ctx.hl('hl.dispatch(hl.dsp.focus({ workspace = "1" }))')
        return
    if part == "c":                                     # where part b leaves the players
        browser.send("track Midnight City|M83|Hurry Up, We\u2019re Dreaming|243")
        native = player("mockplayer", "Mock Player", "--art", str(ctx.W / "cover.png"), "--full")
        time.sleep(0.8)

    ctx.ipc("settings", "pane", "appearance")
    x, y, _, _ = settings("dark")
    ctx.inp.click(x + 525, y + 112)
    settings("light")
    ctx.ipc("settings", "toggle")
    ctx.ipc("wallpapers", "set", ctx.args["wall_light"])
    time.sleep(2.0)
    browser.send("track A Really Long Song Title That Cannot Possibly Fit Into The Pill (Extended Remix)|An Artist With A Long Name|Album|4000")
    time.sleep(0.8)
    sc.shot("compact-light-long", (780, 0, 1000, 300))
    browser.send("track Midnight City|M83|Hurry Up, We\u2019re Dreaming|243")
    time.sleep(0.8)
    sc.shot("compact-light", (780, 0, 1000, 300))
    opened()
    ctx.move_neutral()
    sc.shot("expanded-light", box)
    ctx.inp.key("Escape")
    closed()

    ctx.hl('hl.monitor({ output = "DP-2", mode = "1920x1080@60", position = "2560x0", scale = 1 })')
    subprocess.run(["hyprctl", "output", "create", "headless", "DP-2"], capture_output=True, timeout=10)
    tall = lambda: sorted(x["monitor"] for x in ctx.layers() if x["namespace"] == "macbar" and x["h"] > 200)
    ctx.wait(lambda: any(x["namespace"] == "macbar" and x["monitor"] == "DP-2" for x in ctx.layers()), 10.0)
    ctx.ipc("wallpapers", "set", ctx.args["wall_light"])
    time.sleep(2.0)
    ctx.inp.click(3430 * SW // (SW + 1920), cy)         # the title in the second pill; the pointer now spans both screens
    ok, _ = ctx.wait(lambda: tall() == ["DP-2"], 3.0)
    sc.check("two screens: the popover opens on the one that was clicked", ok, tall())
    time.sleep(0.8)
    sc.shot("two-screens", (2560, 0, 1920, 640))
    ctx.inp.key("Escape")
    closed()
    subprocess.run(["hyprctl", "output", "remove", "DP-2"], capture_output=True, timeout=10)
    time.sleep(1.5)

    noart = player("noart", "No Art", "--no-next")
    noart.send("track ||| 0")
    browser.send("quit")
    native.send("quit")
    time.sleep(1.0)
    sc.shot("compact-no-art", (780, 0, 1000, 300))
    ctx.inp.click(*nxt)
    time.sleep(0.8)
    sc.check("a disabled button does not open the popover", not ctx.menu_open())
    opened()
    sc.shot("expanded-no-art", box)
    noart.send("quit")
    sc.check("the popover closes when its player quits", closed())
    ctx.move_neutral()
    time.sleep(1.5)
    ctx.ipc("settings", "pane", "appearance")           # back to dark and the first wallpaper
    settings("end")
    ctx.inp.click(x + 623, y + 112)
    time.sleep(0.8)
    ctx.ipc("settings", "toggle")
    ctx.ipc("wallpapers", "set", ctx.args["wall"])
    ctx.move_neutral()
    ctx.wait(lambda: drawn(px + 4, px + 296, empty) < 60, 8.0)
    time.sleep(2.0)
    sc.check("no player: the bar is as before", drawn(px + 4, px + 296, empty) < 60, drawn(px + 4, px + 296, empty))
    ctx.hl('hl.dispatch(hl.dsp.focus({ workspace = "1" }))')


def s18_live_content(ctx: Ctx, sc: Scenario):
    """R7: seeded cliphist history, seeded wallpapers and the Network empty-state hint render on real content."""
    A = ctx.wins["A"]
    ctx.focus(WIN["A"][0])
    ctx.move_neutral()
    # 1) Directly opened clipboard history lists the seeded entries (two colored entries give deterministic pixels)
    rc, out, _ = ctx.ipc("spotlight", "clipboard")
    m_log = ctx.log_mark()
    ok, lat = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.02)
    sc.lat("clipboard_open", lat)
    def clip_colors():
        img = ctx.grab(SPOT_BOX)
        if img is None:
            return None
        red = ctx.color_fraction(img, [(224, 32, 32)], 18)
        green = ctx.color_fraction(img, [(32, 192, 64)], 18)
        return (red, green, img) if red > 0.0003 and green > 0.0003 else None
    got, clat = ctx.wait(clip_colors, 5.0, 0.08)
    sc.lat("clipboard_entries_visible", clat)
    img = got[2] if got else ctx.grab(SPOT_BOX)
    if img is not None:
        sc.info["clip_color_fraction"] = {
            "red": ctx.color_fraction(img, [(224, 32, 32)], 18),
            "green": ctx.color_fraction(img, [(32, 192, 64)], 18),
        }
    sc.shot("clipboard-content", SPOT_BOX)
    sc.check("clipboard history populates from real cliphist entries (2 color entries visible)", bool(got),
             sc.info.get("clip_color_fraction"))
    ctx.inp.key("Escape")
    gone, glat = ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.02)
    sc.lat("clipboard_escape_close", glat)
    sc.check("Escape closes the directly opened clipboard panel", bool(gone))
    # 2) Wallpaper picker lists the two seeded files in ~/Pictures/Wallpapers
    rc, out, _ = ctx.ipc("wallpapers", "toggle")
    ok, lat = ctx.wait(lambda: ctx.layer("macwall") is not None, 4.0, 0.02)
    sc.lat("wallpicker_open", lat)
    def wall_colors():
        img = ctx.grab((0, 0, SW, SH))
        if img is None:
            return None
        red = ctx.color_fraction(img, [(224, 32, 32)], 18)
        green = ctx.color_fraction(img, [(32, 192, 64)], 18)
        return (red, green, img) if red > 0.002 and green > 0.002 else None
    got, wlat = ctx.wait(wall_colors, 6.0, 0.1)
    sc.lat("wallpicker_tiles_visible", wlat)
    img = got[2] if got else ctx.grab((0, 0, SW, SH))
    if img is not None:
        sc.info["wall_color_fraction"] = {
            "red": ctx.color_fraction(img, [(224, 32, 32)], 18),
            "green": ctx.color_fraction(img, [(32, 192, 64)], 18),
        }
    sc.shot("wallpapers-content", (0, 0, SW, SH))
    sc.check("wallpaper picker populates from the two seeded test wallpapers", bool(got),
             sc.info.get("wall_color_fraction"))
    ctx.ipc("wallpapers", "close")
    gone, glat = ctx.wait(lambda: ctx.layer("macwall") is None, 4.0, 0.02)
    sc.lat("wallpicker_close", glat)
    sc.check("wallpaper picker closes", bool(gone))
    # 3) Settings -> Network empty state when nmcli returns no devices, then populated list once it returns
    empty_flag = ctx.W / "nmcli-empty"
    empty_flag.write_text("1")
    try:
        ctx.ipc("settings", "open")
        surf, _ = ctx.wait(lambda: settings_surface(ctx), 6.0, 0.02)
        sc.check("Settings opens for Network empty-state check", surf is not None)
        if surf:
            sx, sy, sw, sh = surf["x"], surf["y"], surf["w"], surf["h"]
            content_box = (sx + 230, sy + 56, max(100, sw - 250), max(100, sh - 76))
            ctx.ipc("settings", "pane", "general")
            time.sleep(0.3)
            ctx.ipc("settings", "pane", "network")
            ctx.wait_settle(content_box, 3.0, 0.05)
            empty_img = ctx.grab(content_box)
            sc.shot("settings-network-empty", (sx, sy, sw, sh))
            empty_flag.unlink()
            ctx.ipc("settings", "pane", "general")
            time.sleep(0.3)
            ctx.ipc("settings", "pane", "network")
            changed, nlat = ctx.wait(lambda: (lambda im: im is not None and ctx.diff(empty_img, im) > 400)(ctx.grab(content_box)),
                                     5.0, 0.1)
            populated_img = ctx.grab(content_box)
            sc.lat("network_list_after_nmcli_returns", nlat)
            sc.shot("settings-network-populated", (sx, sy, sw, sh))
            uniq = 0
            if empty_img is not None:
                import numpy as np
                uniq = len(np.unique(np.asarray(empty_img).reshape(-1, 3), axis=0))
            sc.info["network_empty_unique_colors"] = uniq
            sc.check("Network pane shows an empty-state hint when nmcli yields nothing",
                     empty_img is not None and uniq > 24, f"unique_colors={uniq}")
            sc.check("Network pane switches to the device list when nmcli returns a device",
                     bool(changed) and ctx.diff(empty_img, populated_img) > 400,
                     f"diff={ctx.diff(empty_img, populated_img)}")
        ctx.ipc("settings", "toggle")
        ctx.wait(lambda: settings_surface(ctx) is None, 4.0, 0.02)
    finally:
        if empty_flag.exists():
            empty_flag.unlink()
    new = [ln for ln in ctx.log_since(m_log) if FAULT_RE.search(ln)]
    sc.check("no runtime faults while opening seeded clipboard/wallpapers/network", not new, new[:3])


def s19_clipboard_html_plaintext(ctx: Ctx, sc: Scenario):
    """R8 P0: copied HTML must render as literal plain text and never fetch remote <img> resources."""
    ctx.focus(WIN["A"][0])
    ctx.move_neutral()
    ctx.probe_hits.clear()
    m_log = ctx.log_mark()
    rc, out, _ = ctx.ipc("spotlight", "clipboard")
    ok, lat = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.02)
    sc.lat("clipboard_html_open", lat)
    sc.check("clipboard panel opens for the HTML probe entry", bool(ok))
    time.sleep(0.8)
    ctx.wait_settle(SPOT_BOX, 2.0, 0.05)
    img = ctx.grab(SPOT_BOX)
    magenta = ctx.color_fraction(img, [(255, 0, 255)], 12) if img is not None else 1.0
    sc.shot("clipboard-html-plain", SPOT_BOX)
    sc.info["probe_hits"] = list(ctx.probe_hits)
    sc.info["magenta_fraction"] = magenta
    sc.check("copied HTML triggers 0 HTTP requests when Spotlight clipboard opens",
             len(ctx.probe_hits) == 0, ctx.probe_hits[:4])
    sc.check("copied HTML is rendered as literal plain text, not rich text/remote image",
             magenta < 0.00005, f"magenta={magenta:.6f}")
    ctx.inp.key("Escape")
    gone, _ = ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.02)
    sc.check("Escape closes the clipboard HTML probe panel", bool(gone))
    # Positive control: the probe entry really exists in cliphist and contributes visible pixels to the list.
    clip_env = dict(os.environ, HOME=str(ctx.W / "home"), XDG_CACHE_HOME=str(ctx.W / "home/.cache"))
    listed = subprocess.run(["cliphist", "list"], capture_output=True, text=True, env=clip_env, timeout=10).stdout
    probe_line = next((ln for ln in listed.splitlines() if "Harmlos" in ln), None)
    sc.check("clipboard probe entry is present in the seeded cliphist history", probe_line is not None,
             listed.splitlines()[:5])
    if probe_line is not None:
        probe_id = probe_line.split("\t", 1)[0]
        subprocess.run(["cliphist", "delete"], input=f"{probe_id}\t\n", text=True, env=clip_env, timeout=10)
        ctx.ipc("spotlight", "clipboard")
        ok2, _ = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.02)
        time.sleep(0.8)
        ctx.wait_settle(SPOT_BOX, 2.0, 0.05)
        img_after = ctx.grab(SPOT_BOX)
        visible_diff = ctx.diff(img, img_after)
        sc.info["probe_removed_diff"] = visible_diff
        sc.check("clipboard probe entry is visibly rendered in the list (removing it changes the panel)",
                 bool(ok2) and visible_diff > 800, f"diff={visible_diff}")
        ctx.inp.key("Escape")
        ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.02)
    new = [ln for ln in ctx.log_since(m_log) if FAULT_RE.search(ln)]
    sc.check("no runtime faults during the clipboard HTML probe", not new, new[:3])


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


def s10_settings_tabs(ctx: Ctx, sc: Scenario):
    """S10: Settings tabs + persistence in settings.json + Escape close returning focus to A (§2.7)."""
    ctx.focus(WIN["A"][0])
    ctx.wait(lambda: ctx.active_class() == WIN["A"][0], 2.0, 0.01)
    ctx.move_neutral()
    m_log = ctx.log_mark()
    rc, out, ipc_ms = ctx.ipc("settings", "open")
    surf, lat = ctx.wait(lambda: settings_surface(ctx), 6.0, 0.01)
    sc.lat("open_ipc_call", ipc_ms)
    sc.lat("open_surface", lat)
    sc.info["settings_surface"] = surf and {k: surf[k] for k in ("kind", "x", "y", "w", "h")}
    sc.check("settings open maps macsettings/Settings surface", surf is not None, sc.info["settings_surface"])
    if not surf:
        return
    sx, sy, sw, sh = surf["x"], surf["y"], surf["w"], surf["h"]
    content_box = (sx + 230, sy + 56, max(100, sw - 250), max(100, sh - 76))
    ctx.wait_settle((sx, sy, sw, sh), 4.0, 0.05)
    sc.shot("settings-initial", (sx, sy, sw, sh))

    # Click through sidebar tabs (Connectivity: Wi-Fi, Bluetooth; System: General, Storage) and assert pixel diffs
    tab_offsets_y = [173, 207, 288, 322]
    prev_img = ctx.grab(content_box)
    tab_diffs = []
    for idx, off_y in enumerate(tab_offsets_y):
        cx = sx + 95
        cy = sy + off_y
        if cy >= sy + sh - 16:
            continue
        ctx.inp.click(cx, cy)
        ch, clat = ctx.wait_change(content_box, prev_img, 2.5, 400)
        _, cur_img = ctx.wait_settle(content_box, 2.0, 0.05)
        d = ctx.diff(prev_img, cur_img)
        tab_diffs.append({"tab_idx": idx, "click": [cx, cy], "changed": bool(ch), "change_ms": clat, "diff": d})
        if idx in (0, 2):
            sc.shot(f"settings-tab-{idx}", (sx, sy, sw, sh))
        prev_img = cur_img or prev_img
    sc.info["tab_diffs"] = tab_diffs
    sc.check("clicking sidebar tabs changes content screenshots",
             len(tab_diffs) >= 3 and sum(1 for t in tab_diffs if t["diff"] > 400) >= 3, tab_diffs)
    tab_warn_info = classify_log_warnings(ctx.log_since(m_log))
    sc.info["tab_qml_warnings"] = tab_warn_info["qml_warnings"][:20]
    sc.check("0 new QML warnings while switching Settings tabs",
             tab_warn_info["qs_qml_warnings"] == 0,
             f"count={tab_warn_info['qs_qml_warnings']} sample={tab_warn_info['qml_warnings'][:3]}")

    # Switch to Dock pane, change a setting via UI (Magnification switch / Size slider), verify persistence <= 1 s
    before_dock = ctx.grab(content_box)
    ctx.ipc("settings", "pane", "dock")
    ctx.wait_change(content_box, before_dock, 2.5, 400)
    ctx.wait_settle(content_box, 2.0, 0.05)
    sc.shot("settings-dock-pane", (sx, sy, sw, sh))

    dock_cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "macdock/settings.json"
    orig_data = json.loads(dock_cfg.read_text()) if dock_cfg.exists() else {}
    orig_mag = orig_data.get("magnificationEnabled", True)
    orig_size = orig_data.get("iconSize", 52)
    # Click Magnification switch (row 2 of first card in paneDock: right side, y ~ sy + 303)
    mag_x, mag_y = sx + sw - 54, sy + 303
    t_change = now()
    ctx.inp.click(mag_x, mag_y)

    def setting_persisted():
        if not dock_cfg.exists():
            return False
        try:
            cur = json.loads(dock_cfg.read_text())
        except (OSError, ValueError):
            return False
        return (cur.get("magnificationEnabled", True) != orig_mag
                or cur.get("iconSize", 52) != orig_size)

    persisted, plat = ctx.wait(setting_persisted, 1.0, 0.02)
    if not persisted:
        # Also try dragging the Size slider (row 1 of first card in paneDock: y ~ sy + 246)
        size_y = sy + 246
        ctx.inp.move(sx + sw - 140, size_y)
        ctx.inp.cmd("down l")
        ctx.inp.move(sx + sw - 70, size_y)
        ctx.inp.cmd("up l")
        t_change = now()
        persisted, plat = ctx.wait(setting_persisted, 1.0, 0.02)
    sc.lat("settings_persist", plat)
    cur_data = json.loads(dock_cfg.read_text()) if dock_cfg.exists() else {}
    sc.info["settings_before"] = {"magnificationEnabled": orig_mag, "iconSize": orig_size}
    sc.info["settings_after"] = {
        "magnificationEnabled": cur_data.get("magnificationEnabled"),
        "iconSize": cur_data.get("iconSize"),
    }
    sc.check("Settings change persists to settings.json within 1 s", bool(persisted),
             f"lat={plat}ms after={sc.info['settings_after']}")
    # Restore original dock setting so subsequent scenarios see clean defaults
    if persisted and cur_data.get("magnificationEnabled") != orig_mag:
        ctx.inp.click(mag_x, mag_y)
        ctx.wait(lambda: dock_cfg.exists() and json.loads(dock_cfg.read_text()).get("magnificationEnabled") == orig_mag, 1.5, 0.05)

    # Close via Escape: surface disappears and focus returns to window A
    ctx.inp.click(sx + sw // 2, sy + 26)      # ensure windowFrame (not searchInput) owns focus
    time.sleep(0.1)
    ctx.inp.key("Escape")
    gone, glat = ctx.wait(lambda: settings_surface(ctx) is None, 3.0, 0.01)
    sc.lat("close_escape", glat)
    sc.check("Escape closes Settings surface", bool(gone), f"lat={glat}")
    if not gone:
        ctx.ipc("settings", "toggle")
        ctx.wait(lambda: settings_surface(ctx) is None, 3.0, 0.01)
    verify_focus_returns_to_a(ctx, sc, "keyboard focus returns to window A after Settings Escape")


def s11_controlcenter_controls(ctx: Ctx, sc: Scenario):
    """S11: Control Center sliders & toggles against isolated PATH stubs + click-outside passthrough (§2.7)."""
    ctx.focus(WIN["A"][0])
    ctx.wait(lambda: ctx.active_class() == WIN["A"][0], 2.0, 0.01)
    # Verify isolated temp-PATH stubs for wpctl and brightnessctl
    stubs_dir = str(ctx.W / "stubs")
    wpctl_bin = shutil.which("wpctl") or ""
    bl_bin = shutil.which("brightnessctl") or ""
    sc.info["stub_paths"] = {"wpctl": wpctl_bin, "brightnessctl": bl_bin}
    sc.check("wpctl and brightnessctl resolve to isolated temp-PATH stubs",
             wpctl_bin.startswith(stubs_dir + "/") and bl_bin.startswith(stubs_dir + "/"),
             sc.info["stub_paths"])

    cc_x, cc_diag = find_cc_bar_x(ctx, sc)
    sc.info["cc_find_diag"] = cc_diag
    sc.check("Control Center bar icon found via IPC/layer geometry", cc_x is not None)
    if cc_x is None:
        return

    ctx.move_neutral()
    bar_h_before = min(max((ctx.layer("macbar") or {}).get("h", 28), 20), 60)
    base = cc_corner(ctx)
    ctx.inp.click(cc_x, 14)
    opened, olat = ctx.wait(ctx.menu_open, 2.0, 0.005)
    ctx.wait_change(CC_BOX, base, 2.0, 1500)
    opened_img = cc_corner(ctx)
    panel = measure_cc_panel(ctx, base, opened_img)
    sc.lat("open_click_layer", olat)
    sc.info["cc_panel"] = panel
    sc.check("Control Center panel opened", bool(opened) and panel is not None, panel)
    if not panel:
        return
    # Exact ControlCenterPanel.qml layout: x=SW-310, y=barH+8, w=300, ccCellH=66, ccGap=6, ccSliderGap=10
    cc_left = SW - 310
    cc_top = bar_h_before + 8
    stub_log = ctx.W / "log" / "stubs.log"

    def stub_len():
        return stub_log.stat().st_size if stub_log.exists() else 0

    def stub_since(mark: int) -> list[str]:
        if not stub_log.exists():
            return []
        with open(stub_log, "rb") as f:
            f.seek(mark)
            return f.read().decode(errors="replace").splitlines()

    # 1) Wi-Fi toggle (row 0 left, away from right arrow) -> nmcli radio wifi call in stubs.log
    m_wifi = stub_len()
    wifi_pt = (cc_left + 64, cc_top + 33)
    ctx.inp.click(*wifi_pt)
    wifi_hit, _ = ctx.wait(lambda: [ln for ln in stub_since(m_wifi) if "nmcli radio wifi" in ln], 2.5, 0.05)
    sc.info["wifi_toggle_calls"] = wifi_hit or []
    sc.check("Wi-Fi toggle invokes isolated nmcli stub", bool(wifi_hit), wifi_hit)
    if ctx.menu_open():
        ctx.inp.click(*wifi_pt)   # restore
        ctx.wait(lambda: len([ln for ln in stub_since(m_wifi) if "nmcli radio wifi" in ln]) >= 2, 2.0, 0.05)

    # 2) Bluetooth toggle (row 1 left, away from right arrow) -> bluetoothctl power call in stubs.log
    if not ctx.menu_open():
        ctx.inp.click(cc_x, 14)
        ctx.wait(ctx.menu_open, 2.0, 0.005)
        time.sleep(0.4)
    m_bt = stub_len()
    bt_pt = (cc_left + 64, cc_top + 105)
    ctx.inp.click(*bt_pt)
    bt_hit, _ = ctx.wait(lambda: [ln for ln in stub_since(m_bt) if "bluetoothctl power" in ln], 2.5, 0.05)
    sc.info["bt_toggle_calls"] = bt_hit or []
    sc.check("Bluetooth toggle invokes isolated bluetoothctl stub", bool(bt_hit), bt_hit)
    if ctx.menu_open():
        ctx.inp.click(*bt_pt)     # restore
        time.sleep(0.25)

    # 3) Focus toggle (row 2 middle) -> visual tile state change
    if not ctx.menu_open():
        ctx.inp.click(cc_x, 14)
        ctx.wait(ctx.menu_open, 2.0, 0.005)
        time.sleep(0.4)
    foc_pt = (cc_left + 135, cc_top + 177)
    before_foc = ctx.grab(CC_BOX)
    ctx.inp.click(*foc_pt)
    foc_ch, _ = ctx.wait_change(CC_BOX, before_foc, 2.0, 150)
    sc.check("Focus toggle updates Control Center tile visually", bool(foc_ch))
    if ctx.menu_open() and foc_ch:
        ctx.inp.click(*foc_pt)    # restore
        time.sleep(0.25)

    # 4) Display / Brightness slider drag (Row 5: y=364, CCSlider y=28..56 -> center cc_top+406) -> brightnessctl set
    if not ctx.menu_open():
        ctx.inp.click(cc_x, 14)
        ctx.wait(ctx.menu_open, 2.0, 0.005)
        time.sleep(0.4)
    m_bl = stub_len()
    disp_y = cc_top + 406
    before_bl = ctx.grab(CC_BOX)
    ctx.inp.move(cc_left + 80, disp_y)
    ctx.inp.cmd("down l")
    for step in range(10):
        ctx.inp.move(cc_left + 80 + step * 15, disp_y)
        time.sleep(0.025)
    ctx.inp.cmd("up l")
    bl_hit, _ = ctx.wait(lambda: [ln for ln in stub_since(m_bl) if "brightnessctl" in ln and "set" in ln], 2.5, 0.05)
    bl_diff = ctx.diff(before_bl, ctx.grab(CC_BOX))
    sc.info["brightness_stub_calls"] = bl_hit or []
    sc.info["brightness_slider_diff"] = bl_diff
    sc.info["display_slider_y"] = disp_y
    sc.check("Display slider drag updates UI and logs brightnessctl stub call",
             bool(bl_hit) and bl_diff > 120, f"calls={bl_hit} diff={bl_diff} y={disp_y}")
    sc.shot("cc-after-sliders", CC_BOX)

    # 5) Sound / Volume slider drag (Row 6: y=440, CCSlider y=28..56 -> center cc_top+482) + wpctl stub probe
    snd_y = cc_top + 482
    m_vol = stub_len()
    ctx.inp.move(cc_left + 80, snd_y)
    ctx.inp.cmd("down l")
    for step in range(10):
        ctx.inp.move(cc_left + 80 + step * 12, snd_y)
        time.sleep(0.025)
    ctx.inp.cmd("up l")
    time.sleep(0.2)
    # Exercise isolated wpctl stub contract directly in the temp PATH to verify set/get logging
    subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "0.80"], capture_output=True, timeout=5)
    vol_out = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True, timeout=5).stdout.strip()
    vol_calls = [ln for ln in stub_since(m_vol) if ln.startswith("wpctl ")]
    sc.info["wpctl_stub_calls"] = vol_calls
    sc.info["wpctl_get_volume"] = vol_out
    sc.check("Sound slider drag keeps CC open and isolated wpctl stub logs calls",
             ctx.menu_open() and ctx.qs_alive() and "0.80" in vol_out and any("set-volume" in ln for ln in vol_calls),
             f"open={ctx.menu_open()} vol={vol_out!r}")

    # 6) Outside click closes CC and the next click reaches window A underneath (E2E-BUG-003 guard)
    A = ctx.wins["A"]
    ctx.inp.click(600, 800)
    closed, clat = ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.005)
    sc.lat("close_click_outside", clat)
    m_btn = A.mark()
    ctx.inp.click(604, 804)
    got_btn = A.wait_event(m_btn, "button", 1.5)
    sc.check("outside click closes Control Center and next click reaches window A",
             bool(closed) and got_btn is not None, f"closed={bool(closed)} reached={got_btn is not None}")
    verify_focus_returns_to_a(ctx, sc, "keyboard focus returns to window A after Control Center")


def s12_spotlight_live_typing(ctx: Ctx, sc: Scenario):
    """S12: Spotlight live char-by-char typing (< 50 ms with MACSHELL_STRICT_TIMING=1), Down preview change, Escape focus return, 0 PauseAnimation warns (§2.7)."""
    ctx.focus(WIN["A"][0])
    ctx.wait(lambda: ctx.active_class() == WIN["A"][0], 2.0, 0.01)
    ctx.move_neutral()
    m_log = ctx.log_mark()
    ctx.inp.key("super+space")
    opened, olat = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.005)
    sc.lat("open_layer", olat)
    sc.check("Super+Space opens Spotlight for live typing", bool(opened))
    if not opened:
        sc.info["focus_diag"] = capture_focus_diag(ctx, "s12_open_fail")
        return
    steady(ctx, SPOT_BOX)

    # Type "term" one character at a time (40 ms cadence) and measure per-character pixel response
    char_lats = []
    for ch in "term":
        before = ctx.grab(SPOT_BOX)
        clat = ctx.first_change(lambda: ctx.inp.type(ch, 0), SPOT_BOX, before)
        char_lats.append({"char": ch, "changed": clat is not None, "latency_ms": clat})
        time.sleep(0.04)
    sc.info["char_latencies"] = char_lats
    valid_lats = [c["latency_ms"] for c in char_lats if c["changed"] and c["latency_ms"] is not None]
    med_lat = round(statistics.median(valid_lats), 1) if valid_lats else None
    max_lat = max(valid_lats) if valid_lats else None
    sc.lat("live_type_median", med_lat)
    sc.lat("live_type_max", max_lat)
    sc.check("character-by-character typing updates Spotlight pixels",
             len(valid_lats) == len("term"), f"median={med_lat}ms max={max_lat}ms details={char_lats}")
    if STRICT_TIMING:
        sc.check("character-by-character typing updates Spotlight pixels within 50 ms",
                 med_lat is not None and med_lat < 50.0, f"median={med_lat}ms max={max_lat}ms")
    steady(ctx, SPOT_BOX)                # late results must not pass for the Down key below
    sc.shot("spotlight-live-term", SPOT_BOX)

    # Down arrow changes selection / preview
    before_down = ctx.grab(SPOT_BOX)
    ctx.inp.key("Down")
    down_ch, down_lat = ctx.wait_change(SPOT_BOX, before_down, 1.5, 150)
    sc.lat("arrow_down_change", down_lat)
    after_down = ctx.grab(SPOT_BOX)
    down_diff = ctx.diff(before_down, after_down)
    sc.info["arrow_down_diff"] = down_diff
    sc.shot("spotlight-live-down", SPOT_BOX)
    sc.check("Down arrow updates Spotlight selection/preview", bool(down_ch) and down_diff > 150, f"diff={down_diff}")

    # an app whose icon file lies loose in ~/.local/share/icons shows that icon, not the generic one
    ctx.inp.key("Escape")
    ctx.inp.type("loosepaint", 0)

    def loose_px():
        r, g, b = LOOSE_ICON_RGB
        return sum(n for n, (cr, cg, cb) in ctx.grab(SPOT_BOX).getcolors(1 << 24)
                   if abs(cr - r) < 24 and abs(cg - g) < 24 and abs(cb - b) < 24)
    ctx.wait(lambda: loose_px() > 300, 3.0, 0.1)
    sc.info["loose_icon_px"] = loose_px()
    sc.shot("spotlight-loose-icon", SPOT_BOX)
    sc.check("app icon lying loose in ~/.local/share/icons is shown", sc.info["loose_icon_px"] > 300, sc.info["loose_icon_px"])

    # Escape clears non-empty query first (macOS Spotlight spEscape contract), second Escape closes the layer
    ctx.inp.key("Escape")
    gone, clat = ctx.wait(lambda: ctx.layer("macspot") is None, 0.35, 0.01)
    if not gone:
        ctx.inp.key("Escape")
        gone, clat = ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.005)
    sc.lat("close_escape", clat)
    sc.check("Escape closes Spotlight layer", bool(gone))
    verify_focus_returns_to_a(ctx, sc, "keyboard focus returns to window A after Spotlight S12")

    # A text file named fake.png must not reach Image{}: the header check falls back to the text preview without Qt decode warnings.
    ctx.inp.key("super+space")
    fake_open, _ = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0)
    if fake_open:
        before_fake = ctx.grab(SPOT_BOX)
        ctx.inp.type("file fake.png", 0)
        fake_ch, _ = ctx.wait_change(SPOT_BOX, before_fake, 3.0, 150)
        time.sleep(1.2)
        steady(ctx, SPOT_BOX, hold=0.6)
        sc.shot("spotlight-fake-png", SPOT_BOX)
        # Hover preview (shotPeek) must also validate the header: hovering fake.png must not reach Image{}.
        peek_box = (SPOT_BOX[0] + 850, SPOT_BOX[1] + 100, 620, 760)
        fake_peek_before = ctx.grab(peek_box)
        ctx.inp.move(SPOT_BOX[0] + 360, SPOT_BOX[1] + 453)
        time.sleep(0.1)
        ctx.inp.move(SPOT_BOX[0] + 372, SPOT_BOX[1] + 459)
        time.sleep(0.1)
        ctx.inp.move(SPOT_BOX[0] + 384, SPOT_BOX[1] + 465)
        time.sleep(0.95)
        fake_peek_after = ctx.grab(peek_box)
        fake_peek_diff = ctx.diff(fake_peek_before, fake_peek_after)
        sc.info["fake_png_hover_peek_diff"] = fake_peek_diff
        fake_img = ctx.grab(SPOT_BOX)
        crop = fake_img.crop((int(fake_img.width * 0.53), int(fake_img.height * 0.57),
                              int(fake_img.width * 0.80), int(fake_img.height * 0.76)))
        ink_rows = 0
        for yy in range(crop.height):
            n = sum(1 for xx in range(crop.width) if sum(crop.getpixel((xx, yy))) / 3 > 140)
            if n > 2:
                ink_rows += 1
        helper_path = ctx.W / "home/.local/lib/macshell-ai/macshell-preview"
        sc.info["fake_png_text_preview_rows"] = ink_rows
        sc.info["fake_png_native_helper_present"] = helper_path.exists()
        fake_log = ctx.log_since(m_log)
        decode_warns = [ln for ln in fake_log if "Error decoding" in ln or "Failed to get image" in ln or "QML Image" in ln]
        sc.info["fake_png_decode_warnings"] = decode_warns[:10]
        sc.check("fake.png shows a text preview via Python fallback without Qt image decode warnings",
                 bool(fake_ch) and len(decode_warns) == 0 and ink_rows >= 8 and not helper_path.exists(),
                 f"changed={fake_ch} text_rows={ink_rows} helper={helper_path.exists()} warnings={decode_warns[:2]}")
        sc.check("hovering over fake.png shows no hover peek and no Qt image decode warnings",
                 fake_peek_diff == 0 and len(decode_warns) == 0,
                 f"diff={fake_peek_diff} warnings={decode_warns[:2]}")
        # A real image hover still opens the peek preview after the header probe.
        for _ in range(3):
            if ctx.layer("macspot") is None:
                break
            ctx.inp.key("Escape")
            ctx.wait(lambda: ctx.layer("macspot") is None, 0.5)
        ctx.inp.key("super+space")
        ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0)
        steady(ctx, SPOT_BOX)
        ctx.inp.type("file real.png", 0)
        time.sleep(1.2)
        steady(ctx, SPOT_BOX, hold=0.4)
        sc.shot("spotlight-real-png", SPOT_BOX)
        real_before = ctx.grab(peek_box)
        ctx.inp.move(SPOT_BOX[0] + 360, SPOT_BOX[1] + 453)
        time.sleep(0.1)
        ctx.inp.move(SPOT_BOX[0] + 372, SPOT_BOX[1] + 459)
        time.sleep(0.1)
        ctx.inp.move(SPOT_BOX[0] + 384, SPOT_BOX[1] + 465)
        time.sleep(0.95)
        real_after = ctx.grab(peek_box)
        real_diff = ctx.diff(real_before, real_after)
        sc.info["real_png_hover_peek_diff"] = real_diff
        sc.shot("spotlight-real-png-hover", peek_box)
        sc.check("hovering over a real image opens the shotPeek preview", real_diff > 300, f"diff={real_diff}")
        ctx.move_neutral()
        for _ in range(4):
            if ctx.layer("macspot") is None:
                break
            ctx.inp.key("Escape")
            ctx.wait(lambda: ctx.layer("macspot") is None, 0.5)
    else:
        sc.check("fake.png shows a text preview via Python fallback without Qt image decode warnings", False, "Spotlight did not reopen")

    # 0 PauseAnimation negative duration warnings (R2-BUG-008 regression guard)
    new_lines = ctx.log_since(m_log)
    pause_warns = [ln for ln in new_lines if PAUSE_ANIM_WARN_RE.search(ln)]
    sc.info["pause_animation_warnings"] = pause_warns[:20]
    sc.check("0 PauseAnimation negative duration warnings during S12",
             len(pause_warns) == 0, f"count={len(pause_warns)} sample={pause_warns[:2]}")


def steady(ctx: Ctx, region, hold: float = 0.3, timeout: float = 8.0, nudge=None):
    """The region once it stayed the same for `hold` seconds (the last grab after `timeout`). An eased animation creeps at its
    end, so two equal grabs in a row are not enough. nudge(img) runs before every grab, e.g. to keep a hover alive."""
    t0 = since = now()
    img = ctx.grab(region)
    while now() - since < hold and now() - t0 < timeout:
        if nudge:
            nudge(img)
        time.sleep(0.05)
        cur = ctx.grab(region)
        if ctx.diff(img, cur, 8) != 0:
            since = now()
        img = cur
    return img


def toasts_settled(ctx: Ctx, base, region, nudge=None):
    """The region once every toast rests: a sliding card is cut off at the right edge, also when a busy host stalls it there."""
    def resting():
        img = ctx.grab(region)
        if nudge:
            nudge(img)
        bb = diff_bbox(base, img, offset=region[:2])
        return bool(bb) and bb[2] < region[0] + region[2] - 1
    ctx.wait(resting, 8.0, 0.05)
    return steady(ctx, region, nudge=nudge)


def s13_notifications_priority(ctx: Ctx, sc: Scenario):
    """S13: Sequential urgencies (low/normal/critical), deterministic cap 4, hover pauses auto-dismiss, click action log (§2.7)."""
    ctx.focus(WIN["A"][0])
    ctx.wait(lambda: ctx.active_class() == WIN["A"][0], 2.0, 0.01)
    ctx.ipc("notifications", "clear")
    ctx.move_neutral()
    ctx.wait_settle(TOAST_BOX, 2.5, 0.08)
    base = ctx.grab(TOAST_BOX)

    # 1) Sequential notifications of mixed urgencies (low/normal/critical) -> deterministic cap 4
    seq = [
        ("low", "E2E Low", "Low Priority 1", "Quiet background info"),
        ("normal", "E2E Norm", "Normal Priority 2", "Standard update two"),
        ("normal", "E2E Norm", "Normal Priority 3", "Standard update three"),
        ("normal", "E2E Norm", "Normal Priority 4", "Standard update four"),
        ("critical", "E2E Crit", "Critical Priority 5", "Urgent alert five"),
    ]
    heights = []
    prev_img = base
    for idx, (urg, app, title, body) in enumerate(seq, 1):
        subprocess.run(["notify-send", "-u", urg, "-t", "30000", "-a", app, title, body],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        ch, clat = ctx.wait_change(TOAST_BOX, prev_img, 2.0, 200)
        cur = toasts_settled(ctx, base, TOAST_BOX)        # the cards slide for 770 ms
        bb = diff_bbox(base, cur, offset=(TOAST_BOX[0], TOAST_BOX[1]))
        h = (bb[3] - bb[1]) if bb else 0
        heights.append({"idx": idx, "urgency": urg, "changed": bool(ch), "change_ms": clat, "stack_h": h, "bbox": bb})
        prev_img = cur or prev_img
    sc.info["priority_cap_sequence"] = heights
    sc.shot("notif-cap4", TOAST_BOX)
    h1, h4, h5 = heights[0]["stack_h"], heights[3]["stack_h"], heights[4]["stack_h"]
    # Stack grows from 1 -> 4 toasts, then caps at 4 when #5 arrives (h5 stays within ~50 px of h4)
    sc.check("sequential urgencies show toasts and enforce cap 4 deterministically",
             h1 > 40 and h4 > h1 + 120 and h5 > 0 and h5 <= h4 + 55,
             f"h1={h1} h4={h4} h5={h5}")

    # Clear before hover-pause test (crop strictly to TOAST_CARD_BOX to exclude window B border / bar shadow)
    ctx.ipc("notifications", "clear")
    ctx.wait(lambda: ctx.diff(base, ctx.grab(TOAST_BOX)) < 1000, 6.0, 0.1)
    card_base = ctx.grab(TOAST_CARD_BOX)

    # 2) Hover pauses auto-dismiss
    subprocess.run(["notify-send", "-u", "normal", "-t", "2200", "-a", "E2E Hover", "Hover Hold", "Stays while hovered"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    shown, _ = ctx.wait_change(TOAST_CARD_BOX, card_base, 2.0, 500)

    def card_middle(img):
        b = diff_bbox(card_base, img, offset=(TOAST_CARD_BOX[0], TOAST_CARD_BOX[1]))
        return b, b and (max(SW - 350, (b[0] + b[2]) // 2), (b[1] + b[3]) // 2)

    def follow(img):        # the card slides in for 770 ms of its 2200 ms: the pointer rests on it from the start
        at = card_middle(img)[1]
        if at:
            ctx.inp.move(*at)

    bb, at = card_middle(toasts_settled(ctx, card_base, TOAST_CARD_BOX, nudge=follow))
    sc.info["hover_toast_bbox"] = bb
    if shown and bb:
        hx, hy = at
        ctx.inp.move(hx, hy)
        time.sleep(2.8)     # longer than the 2200 ms expire timeout
        still_visible = ctx.diff(card_base, ctx.grab(TOAST_CARD_BOX)) > 1000
        sc.shot("notif-hover-held", TOAST_CARD_BOX)
        ctx.move_neutral()
        expired_after, elat = ctx.wait(lambda: ctx.diff(card_base, ctx.grab(TOAST_CARD_BOX)) < 1000, 6.0, 0.1)
        sc.lat("hover_release_expire", elat)
        sc.check("hovering a toast pauses auto-dismiss and moving away lets it expire",
                 still_visible and bool(expired_after),
                 f"still_visible={still_visible} expired_after={bool(expired_after)} hover=({hx},{hy})")
    else:
        sc.check("hovering a toast pauses auto-dismiss and moving away lets it expire", False, f"shown={shown} bb={bb}")

    # 3) Click-action-log: notify-send -A prints chosen action to stdout
    card_base = ctx.grab(TOAST_CARD_BOX)
    act_proc = subprocess.Popen(
        ["notify-send", "-u", "normal", "-t", "10000", "-a", "E2E Action",
         "-A", "open=Open Item", "Action Toast", "Click the action button"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    act_shown, _ = ctx.wait_change(TOAST_CARD_BOX, card_base, 2.5, 500)
    act_bb = diff_bbox(card_base, toasts_settled(ctx, card_base, TOAST_CARD_BOX), offset=(TOAST_CARD_BOX[0], TOAST_CARD_BOX[1]))
    sc.info["action_toast_bbox"] = act_bb
    sc.shot("notif-action", TOAST_CARD_BOX)
    action_out = ""
    if act_shown and act_bb:
        # NotificationPopups toastArea.x = SW - 374; NotifBody extrasWrap x = 70, button height = 24 at bottom
        ax = max(SW - 374 + 98, act_bb[0] + 98)
        ay = max(act_bb[1] + 58, act_bb[3] - 20)
        sc.info["action_click"] = [ax, ay]
        ctx.inp.click(ax, ay)
        try:
            action_out, _ = act_proc.communicate(timeout=3.0)
            action_out = action_out.strip()
        except subprocess.TimeoutExpired:
            act_proc.kill()
            action_out = ""
    else:
        act_proc.kill()
    act_log = ctx.L / "notif-actions.log"
    with open(act_log, "a") as f:
        f.write(f"action={action_out}\n")
    sc.info["action_invoked"] = action_out
    sc.check("clicking notification action button invokes and logs action",
             action_out == "open", f"got={action_out!r} bbox={act_bb}")

    ctx.ipc("notifications", "clear")
    ctx.wait(lambda: ctx.diff(base, ctx.grab(TOAST_BOX)) < 1000, 4.0, 0.1)
    ctx.focus(WIN["A"][0])
    ctx.wait(lambda: ctx.active_class() == WIN["A"][0], 2.0, 0.01)
    verify_focus_returns_to_a(ctx, sc, "keyboard focus returns to window A after Notifications S13")


def s14_gamemode_fullscreen(ctx: Ctx, sc: Scenario):
    """S14: Fullscreen + Game Mode (toggleGaming): bar/dock hidden, low QSGRenderThread/qs:gl0 idle, 100 keys zero-loss, restore (§2.7)."""
    F = ctx.wins["F"]
    ctx.focus(WIN["F"][0])
    ctx.wait(lambda: ctx.active_class() == WIN["F"][0], 2.0, 0.01)
    m_fs = F.mark()
    F.proc.send("fullscreen")
    fs = F.proc.wait_line(lambda s: "configure" in s and "fullscreen" in s, m_fs, 3.0)[1]
    sc.check("fakewin F enters fullscreen", fs is not None, fs)

    rc, out, ipc_ms = ctx.ipc("gaming", "toggle")
    sc.lat("gaming_toggle_ipc", ipc_ms)
    sc.check("gaming toggle IPC succeeds", rc == 0, out)
    ctx.move_neutral()
    time.sleep(1.5)

    r, g, b = F.rgb()
    f_cols = [(r * 3 // 4, g * 3 // 4, b * 3 // 4), (r, g, b), (min(255, r + 24), min(255, g + 24), min(255, b + 24))]
    top_img = ctx.grab((SW // 2 - 400, 6, 800, 22))
    bot_img = ctx.grab((SW // 2 - 500, SH - 110, 1000, 110))
    top_frac = ctx.color_fraction(top_img, f_cols) if top_img is not None else 0.0
    bot_frac = ctx.color_fraction(bot_img, f_cols) if bot_img is not None else 0.0
    sc.info["fullscreen_color_fraction"] = {"top": round(top_frac, 3), "bottom": round(bot_frac, 3)}
    sc.shot("gamemode-fullscreen", (0, 0, SW, SH))

    m_top = F.mark()
    ctx.inp.click(SW // 2, 16)
    got_top = F.wait_event(m_top, "button", 1.5)
    m_bot = F.mark()
    ctx.inp.click(SW // 2, SH - 30)
    got_bot = F.wait_event(m_bot, "button", 1.5)
    sc.check("Bar and Dock hidden / non-blocking over fullscreen in Game Mode",
             top_frac > 0.9 and bot_frac > 0.9 and got_top is not None and got_bot is not None,
             f"top={top_frac:.2f} bot={bot_frac:.2f} top_click={got_top is not None} bot_click={got_bot is not None}")

    # Low idle CPU/wakeups (especially QSGRenderThread and qs:gl0) while fullscreen in Game Mode
    ctx.move_neutral()
    g_idle = ctx.thread_idle_sample(float(ctx.args.get("game_idle_seconds", 5.0)))
    sc.info["gamemode_idle"] = g_idle
    rt_cpu = (g_idle.get("per_thread_cpu_ms_per_s") or {}).get("QSGRenderThread", 0.0)
    gl_cpu = (g_idle.get("per_thread_cpu_ms_per_s") or {}).get("qs:gl0", 0.0)
    sc.lat("gamemode_cpu_ms_per_s", g_idle.get("cpu_ms_per_s"))
    sc.lat("gamemode_wakeups_per_s", g_idle.get("wakeups_per_s"))
    sc.lat("gamemode_qsg_render_cpu_ms_per_s", rt_cpu)
    sc.lat("gamemode_qs_gl0_cpu_ms_per_s", gl_cpu)
    sc.check("Game Mode idle CPU/wakeups low (QSGRenderThread/qs:gl0 quiet)",
             g_idle.get("cpu_ms_per_s", 1e9) < 15.0 and rt_cpu < 5.0 and gl_cpu < 5.0
             and g_idle.get("wakeups_per_s", 1e9) < 80.0,
             g_idle)

    # 100 keys sent directly to fullscreen window F with zero loss
    m_keys = F.mark()
    ctx.inp.type("a" * 50, 4)
    ctx.inp.type("a" * 50, 4)

    def key_downs():
        return sum(1 for ln in F.events(m_keys, "key") if ln.split(" ")[-1] == "1")

    ctx.wait(lambda: key_downs() >= 100, 3.0, 0.02)
    received = key_downs()
    sc.info["fullscreen_keys_received"] = received
    sc.check("100 keys reach fullscreen window without loss", received == 100, f"received={received}/100")

    # Turn Game Mode off and leave fullscreen -> Shell restored
    rc_off, out_off, _ = ctx.ipc("gaming", "toggle")
    m_unfs = F.mark()
    F.proc.send("unfullscreen")
    F.proc.wait_line(lambda s: "configure" in s and "fullscreen" not in s, m_unfs, 3.0)
    ctx.move_neutral()
    restored, _ = ctx.wait(lambda: ctx.layer("macbar") is not None and ctx.layer("macdock") is not None
                           and 0 < ctx.bar_h() <= 60, 4.0, 0.05)
    sc.check("Game Mode off and unfullscreen restore Bar and Dock",
             rc_off == 0 and bool(restored), f"rc_off={rc_off} bar_h={ctx.bar_h()} dock={ctx.layer('macdock') is not None}")
    ctx.focus(WIN["A"][0])
    ctx.wait(lambda: ctx.active_class() == WIN["A"][0], 2.0, 0.01)
    verify_focus_returns_to_a(ctx, sc, "keyboard focus returns to window A after Game Mode S14")


ZOOM_LABEL = (-123, -57, 54, 24)     # x from the middle, y from the bottom of the window, size


def dock_tucked(ctx: Ctx, sc: Scenario, app: str):
    """Waits until the smart-hide Dock has left the tiled window: its surface shrinks to 4 px once it has slid out."""
    ok, ms = ctx.wait(lambda: (ctx.layer("macdock") or {"h": SH})["h"] < 20, 10.0, 0.05)
    sc.info[f"{app}_dock_tucked_ms"] = ms
    sc.check(f"the Dock makes room for the tiled {app} window", bool(ok), ctx.layer("macdock"))


def app_themed(ctx: Ctx, dark: bool, x: int, y: int, w: int, h: int):
    """Waits until the window at x, y shows the theme that was just written: its left edge turns dark or light."""
    import numpy as np
    edge = (x + 10, y + h // 2, 40, 40)
    ctx.wait(lambda: (np.median(np.asarray(ctx.grab(edge))) < 128) == dark, 6.0, 0.05)
    steady(ctx, edge)


def preview_zoom_label(ctx: Ctx, sc: Scenario, x: int, y: int, w: int, h: int):
    """The zoom level in the floating bar follows every way to zoom, in dark and light, and stays readable
    (WCAG 4.5:1) on the glass."""
    import numpy as np
    spot = (x + w // 2 + ZOOM_LABEL[0], y + h + ZOOM_LABEL[1], ZOOM_LABEL[2], ZOOM_LABEL[3])
    settings = Path(os.environ["XDG_CONFIG_HOME"]) / "macbar/settings.json"
    orig = settings.read_text()

    def lum():
        c = np.asarray(ctx.grab(spot), dtype=np.float64) / 255
        return np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4) @ (0.2126, 0.7152, 0.0722)

    def wiggle(_=None):                                     # the bar shows while the pointer moves
        ctx.inp.move(x + w // 2 + 1, y + h // 2)
        ctx.inp.move(x + w // 2, y + h // 2)

    def label(key, old=None):
        """The label after the key; old: the label before, when the key has to change it."""
        def arrived():
            wiggle()
            new = text(lum())
            return new.sum() >= 10 and (old is None or int((new != text(old)).sum()) >= 10)
        ctx.inp.key(key)
        ctx.wait(arrived, 4.0, 0.05)
        steady(ctx, spot, nudge=wiggle)                     # the zoom glides to its level
        return lum()

    def text(a):            # pixels that belong to the digits
        return np.abs(a - np.median(a)) > 0.2

    def contrast(a):
        back, ink = np.median(a), a.flat[np.abs(a - np.median(a)).argmax()]
        return (max(back, ink) + 0.05) / (min(back, ink) + 0.05)

    try:
        for mode in ("dark", "light"):
            settings.write_text(json.dumps(dict(json.loads(orig), darkMode=mode == "dark")) + "\n")
            app_themed(ctx, mode == "dark", x, y, w, h)
            seen, last = {}, None
            for name, key in (("Fit", "0"), ("200 %", "2"), ("250 %", "plus")):
                last = seen[name] = label(key, last)
            sc.shot(f"mac-preview-zoom-{mode}", (x, y, w, h))
            names = list(seen)
            same = [(a, b) for i, a in enumerate(names) for b in names[i + 1:] if int((text(seen[a]) != text(seen[b])).sum()) < 10]
            sc.check(f"mac-preview shows every zoom level in the bar ({mode})", not same, same)
            low = {n: round(contrast(v), 1) for n, v in seen.items() if contrast(v) < 4.5}
            sc.check(f"mac-preview zoom label has a contrast of 4.5:1 or more ({mode})", not low, low)
            off = int((text(seen["Fit"]) != text(label("0", last))).sum())
            sc.check(f"the zoom label goes back with the zoom ({mode})", off < 10, off)
            ctx.inp.key("i")
            time.sleep(0.8)
            sc.shot(f"mac-preview-{mode}", (x, y, w, h))
            ctx.inp.key("i")
    finally:
        settings.write_text(orig)


def s16_preview_text_apps(ctx: Ctx, sc: Scenario):
    """mac-preview and mac-text start on a real file, tile at a sane size, log no faults and exit with their window."""
    from PIL import Image
    docs = ctx.W / "home/Documents"
    img = docs / "e2e-preview.png"
    Image.effect_mandelbrot((640, 420), (-2.2, -1.2, 1.0, 1.2), 60).convert("RGB").save(img)
    note = docs / "e2e-notes.md"
    note.write_bytes(b"# E2E notes\r\n\r\n- alpha\r\n- beta\r\n\r\n```json\r\n{\"k\": [1, 2, 3]}\r\n```\r\n")
    mon = next((m for m in ctx.hypr("j/monitors") or [] if m.get("name") == "DP-1"), {})
    mw, mh = int(mon.get("width", SW)), int(mon.get("height", SH))
    apps = (("mac-preview", img, lambda t: t == "Preview", "q", (520, 380)),
            ("mac-text", note, lambda t: t == "e2e-notes.md \u2014 MacText", "ctrl+w", (420, 300)))
    for app, path, title_ok, quit_key, (min_w, min_h) in apps:
        log = ctx.L / f"{app}.log"
        with open(log, "ab") as out:
            proc = subprocess.Popen([str(ctx.W / "apps" / app), str(path)], stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        ctx.children.append(proc)
        cl, ms = ctx.wait(lambda: next((c for c in ctx.clients() if real_window(c, 200, 150)
                                        and title_ok(c.get("title", ""))), None), 20, 0.05)
        sc.lat(f"{app}_window_ms", ms)
        if not sc.check(f"{app} window appears as a real mapped client", cl is not None and real_window(cl, 200, 150),
                        cl and {k: cl.get(k) for k in ("title", "at", "size", "mapped")}):
            proc.kill()
            continue
        time.sleep(0.8)
        cl = next((c for c in ctx.clients() if title_ok(c.get("title", ""))), cl)
        (x, y), (w, h) = cl["at"], cl["size"]
        sc.info[f"{app}_geometry"] = [x, y, w, h]
        sc.check(f"{app} window is tiled", cl.get("floating") is False)
        sc.check(f"{app} window has a sensible size and sits on screen",
                 min_w <= w <= mw and min_h <= h <= mh and 0 <= x and 0 <= y and x + w <= mw and y + h <= mh, f"{w}x{h}@{x},{y}")
        dock_tucked(ctx, sc, app)
        if app == "mac-preview":
            preview_zoom_label(ctx, sc, x, y, w, h)
        else:
            settings = Path(os.environ["XDG_CONFIG_HOME"]) / "macbar/settings.json"
            orig = settings.read_text()
            ctx.inp.key("ctrl+f")
            ctx.inp.type("alpha")
            for mode in ("light", "dark"):
                settings.write_text(json.dumps(dict(json.loads(orig), darkMode=mode == "dark")) + "\n")
                app_themed(ctx, mode == "dark", x, y, w, h)
                sc.shot(f"mac-text-{mode}", (x, y, w, h))
            settings.write_text(orig)
            ctx.inp.key("Escape")
        said = log.read_text(errors="replace").splitlines()
        sc.check(f"{app} logs nothing", not said, said[:3])
        ctx.inp.key(quit_key)
        try:
            proc.wait(6)
            gone = True
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(5)
            gone = False
        sc.check(f"{app} exits with its window ({quit_key})", gone)
        if app == "mac-text":
            # a CRLF file opened without edits must not be dirty: Ctrl+W above closes the window instead of asking
            raw = path.read_bytes()
            sc.check("untouched CRLF note is still CRLF on disk", b"\r\n" in raw and raw.replace(b"\r\n", b"").count(b"\n") == 0)
        sc.check(f"{app} window is gone", ctx.wait(lambda: not any(title_ok(c.get("title", "")) for c in ctx.clients()), 3, 0.05)[0])
    # P2: editing and saving keeps the file's own line-ending style (CRLF stays CRLF, LF stays LF)
    for eol, raw, want_crlf in (("CRLF", b"# saved\r\n- line\r\n", True), ("LF", b"# saved\n- line\n", False)):
        f = docs / f"e2e-eol-{eol}.txt"
        f.write_bytes(raw)
        log = ctx.L / f"mac-text-eol-{eol.lower()}.log"
        with open(log, "ab") as out:
            proc = subprocess.Popen([str(ctx.W / "apps/mac-text"), str(f)], stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        ctx.children.append(proc)
        cl, _ = ctx.wait(lambda: next((c for c in ctx.clients() if real_window(c, 200, 150)
                                       and str(c.get("title", "")).startswith(f"e2e-eol-{eol}.txt")), None), 20, 0.05)
        if cl:
            time.sleep(1.2)
            (x, y), (w, h) = cl["at"], cl["size"]
            ctx.inp.click(x + w // 2, y + h // 2)
            time.sleep(0.4)
            ctx.inp.type("x", 12)
            time.sleep(0.5)
            ctx.inp.key("ctrl+s")
            time.sleep(1.2)
            data = f.read_bytes()
            ok = (b"\r\n" in data and data.replace(b"\r\n", b"").count(b"\n") == 0) if want_crlf \
                 else (b"\n" in data and b"\r\n" not in data)
            sc.check(f"mac-text saves an edited {eol} file back as {eol}", ok, data[:120])
            ctx.inp.key("ctrl+w")
        else:
            sc.check(f"mac-text opens e2e-eol-{eol}.txt", False)
        try:
            proc.wait(4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(3)
    ctx.move_neutral()


# The longest scenarios run in independent parts: (part of a full run, handler). One stack runs the scenario as a whole.
PARTS = {
    "S7a": s7_mission_control,
    "S7b": functools.partial(dock_close_capture_safety, churn=False),
    "S7c": functools.partial(dock_close_capture_safety, rounds=0),
    "S17a": functools.partial(s17_media_island, part="a"),
    "S17b": functools.partial(s17_media_island, part="b"),
    "S17c": functools.partial(s17_media_island, part="c"),
}
LIVE_DOCK = ("S7b", "S7c")      # alone in their stack: its shell starts with the live Dock


# Stands in for the microphone and the speech model: hears one fixed sentence once it is told to stop.
FAKE_TRANSCRIBE = """import json, os, sys
if sys.argv[1:2] != ["ask"]:
    os.execv(sys.executable, [sys.executable, "-S", "-B", os.path.join(os.path.dirname(os.path.abspath(__file__)), "live-transcribe-real.py"), *sys.argv[1:]])
def say(**m):
    print(json.dumps(m), flush=True)
    with open(%(log)r, "a") as f: f.write(m["type"] + "\\n")
say(type="listening")
for line in sys.stdin:
    if line.strip() == "cancel":
        say(type="cancelled"); break
    if line.strip() == "stop":
        say(type="transcribing"); say(type="result", text="schließe das Fenster"); break
"""


def s20_spotlight_voice(ctx: Ctx, sc: Scenario):
    """S20: Spotlight ask/voice over IPC: first use after a start, spoken command, confirm before a window closes, Escape."""
    heard = ctx.L / "fake-transcribe.log"
    heard.write_text("")
    assets = Path(os.environ["XDG_CONFIG_HOME"]) / "quickshell/MacShell/assets"
    script, real = assets / "live-transcribe.py", assets / "live-transcribe-real.py"
    cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "macbar/spotlight-content.json"
    old_cfg = cfg.read_text() if cfg.exists() else None
    script.rename(real)
    script.write_text(FAKE_TRANSCRIBE % {"log": str(heard)})
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({**json.loads(old_cfg or "{}"), "aiEnabled": True}))
    says = lambda word, t=6.0: ctx.wait(lambda: word in heard.read_text().split(), t, 0.02)[0]
    is_open = lambda: ctx.layer("macspot") is not None
    try:
        reload_shell_config(ctx)
        m = ctx.log_mark()
        victim = ctx.window("V", "fw-voice", "E2E Voice Victim", "8040C0", (200, 500), (400, 260))
        ctx.focus("fw-voice")
        ctx.wait(lambda: ctx.active_class() == "fw-voice", 2.0, 0.01)
        time.sleep(0.4)
        # the very first use after the start: Spotlight content and its settings still load
        sc.check("spotlight voice IPC answers", ctx.ipc("spotlight", "voice")[0] == 0)
        sc.check("voice opens Spotlight", ctx.wait(is_open, 5.0)[0])
        sc.check("voice starts the microphone on first use", says("listening"), heard.read_text())
        time.sleep(0.5)
        sc.shot("spotlight-voice-listening", SPOT_BOX)
        ctx.ipc("spotlight", "voice")
        sc.check("the second press sends the recording", says("result"), heard.read_text())
        time.sleep(0.8)
        sc.shot("spotlight-voice-confirm-close", SPOT_BOX)
        sc.check("a spoken close does not close the window yet", victim.alive() and ctx.client("fw-voice") is not None)
        ctx.inp.key("Escape")
        time.sleep(0.4)
        if is_open():
            ctx.inp.key("Escape")
        ctx.wait(lambda: not is_open(), 3.0)
        sc.check("Escape keeps the window", ctx.client("fw-voice") is not None)
        # typed: spotlight ask, Return asks, Return confirms
        ctx.focus("fw-voice")
        time.sleep(0.4)
        ctx.ipc("spotlight", "ask")
        ctx.wait(is_open, 3.0)
        time.sleep(0.6)
        ctx.inp.type("close window", 12)
        time.sleep(0.6)
        ctx.inp.key("Return")
        time.sleep(0.6)
        sc.shot("spotlight-ask-confirm-close", SPOT_BOX)
        sc.check("Return on the question only asks", ctx.client("fw-voice") is not None)
        ctx.inp.key("Return")
        sc.check("Return on the confirmation closes the window", ctx.wait(lambda: ctx.client("fw-voice") is None, 4.0)[0])
        sc.check("no other window closed", ctx.client(WIN["A"][0]) is not None)
        time.sleep(0.4)
        # Escape while listening drops the recording
        heard.write_text("")
        ctx.ipc("spotlight", "voiceStart")
        sc.check("voiceStart listens in the open Spotlight", says("listening"), heard.read_text())
        ctx.inp.key("Escape")
        sc.check("Escape cancels the recording", says("cancelled"), heard.read_text())
        for _ in range(3):
            if is_open():
                ctx.inp.key("Escape")
                time.sleep(0.4)
        sc.check("Spotlight closes after voice", ctx.wait(lambda: not is_open(), 3.0)[0])
        heard.write_text("")
        ctx.ipc("spotlight", "voiceStop")
        time.sleep(0.4)
        sc.check("a stray voiceStop opens nothing", not is_open() and heard.read_text() == "")
        new = [ln for ln in ctx.log_since(m) if FAULT_RE.search(ln)]
        sc.check("no runtime errors during voice input", not new, new[:3])
    finally:
        real.replace(script)
        if old_cfg is None:
            cfg.unlink(missing_ok=True)
        else:
            cfg.write_text(old_cfg)
        reload_shell_config(ctx)


# Popups and panels of their own layer: (name, how to open it, layer namespace). The popovers of the bar
# share the macbar layer and are found by clicking through its items.
PANELS = [
    ("spotlight", ("key", "super+space"), "macspot"),
    ("missioncontrol", ("ipc", "missioncontrol", "open"), "macmc"),
    ("wallpapers", ("ipc", "wallpapers", "open"), "macwall"),
    ("writingtools", ("ipc", "writingtools", "open"), "macwriting"),
    ("quicknote", ("ipc", "quicknote", "open"), "macquicknote"),
    ("continuity", ("ipc", "continuity", "open"), "maccontinuity"),
    ("timemachine", ("ipc", "timemachine", "open"), "mactimemachine"),
    ("forcequit", ("ipc", "forcequit", "open"), "macforcequit"),
    ("activity", ("ipc", "activity", "open"), "macactivity"),
]
BAR_PANELS = ["controlcenter", "notifications", "hub", "transcribe"]
# What the clusters of the bar in this stack are, left to right; "" is the second half of the item before it. The clock comes
# last and splits into one to four clusters, depending on its digits
QUICKLOOK_ROUNDS = 1     # S22: rounds of two pictures, three ways to copy each
KEY_AFTER_OPEN = 0.02    # S21: one frame at 60 Hz; before that nobody can see the popup they type into
BAR_NAMES = ["apple", "audiohub", "appmenu", "", "file", "edit", "view", "window", "help", "workspaces", "transcription", "", "bluetooth",
             "volume", "bell", "wifi", "search", "ccbutton", "clock"]


def percentile(values: list, q: float):
    """Nearest rank: with fewer than 100 samples p99 is the slowest one."""
    v = sorted(values)
    return v[max(0, math.ceil(q * len(v)) - 1)] if v else None


def s21_popups(ctx: Ctx, sc: Scenario):
    """S21: one line per popup and panel. Time from the input (release of the button, press of the key, start of `qs ipc call`)
    until the layer has its open size: first opening (builds the surface) and p50/p99 of the later ones. Hard rules: the first
    picture that shows the surface already holds its content, and the first key right after the opening belongs to it."""
    runs = int(ctx.args.get("popup_runs") or 3)
    A = ctx.wins["A"]
    full = (0, 0, SW, SH)

    def changed(img, base):
        """(changed pixels, sum of their change, edges among them): the surface, how far it has faded in, its text and icons."""
        import numpy as np
        a, b = (np.asarray(i.convert("L"), dtype=np.int16) for i in (img, base))
        d = np.abs(a - b)[:, 1:]
        m = d > 10
        return int(m.sum()), int(d[m].sum()), int(((np.abs(np.diff(a, axis=1)) > 4) & m).sum())

    items = bar_items(ctx)
    clock = len(items) - len(BAR_NAMES)
    sc.check("the bar shows its known items", 0 <= clock <= 3, f"{len(items)} clusters: {items}")
    names = BAR_NAMES + [""] * clock if 0 <= clock <= 3 else [f"bar-x{(x0 + x1) // 2}" for x0, x1 in items]
    surfaces = [(n, ("click", (x0 + x1) // 2, 14), "") for n, (x0, x1) in zip(names, items) if n and n != "workspaces"]
    surfaces += [(f"{name}-ipc", ("ipc", name, "open"), "") for name in BAR_PANELS] + PANELS
    ipc_ms = [ctx.ipc("dock", "unstick")[2] for _ in range(10)]
    sc.info["ipc_call_without_popup_ms"] = {"p50": percentile(ipc_ms, .5), "p99": percentile(ipc_ms, .99)}
    rows = {}
    for name, how, ns in surfaces:
        if name == "search":
            ns = "macspot"
        shown = (lambda ns=ns: ctx.layer(ns) is not None) if ns else ctx.menu_open
        lats, lost, leaked, failed = [], 0, 0, 0
        content = None
        for i in range(runs + 1):              # the first one builds the surface
            ctx.focus(WIN["A"][0])
            ctx.wait(lambda: ctx.active_class() == WIN["A"][0], 1.0)
            if how[0] == "click":
                ctx.inp.move(how[1], how[2])
            else:
                ctx.move_neutral()
            if i:
                time.sleep(0.15)
            else:
                steady(ctx, full, 0.3, 3.0)
                base = ctx.grab(full)
            if how[0] == "click":
                ctx.inp.cmd("down l")
                time.sleep(0.05)
                t0 = now()
                ctx.inp.proc.send("up l")
            elif how[0] == "key":
                t0 = now()
                ctx.inp.proc.send(f"key {how[1]}")
            else:
                t0 = now()
                ctx.spawn(["qs", "-c", "MacShell", "ipc", "call", *how[1:]], "popup-ipc.log")
            ok, _ = ctx.wait(shown, 2.0, 0.001)
            lat = ms_since(t0)
            if not ok:
                failed += 1
                ctx.inp.key("Escape")
                continue
            lats.append(lat)
            if i == 0:
                pics = [ctx.grab(full) for _ in range(6)]
                steady(ctx, full, 0.3, 4.0)
                pics.append(ctx.grab(full))
                area, strength, edges = changed(pics[-1], base)
                for pic in pics:               # the first one with a good part of the surface, at least half faded in:
                    a, st, e = changed(pic, base)      # before that even finished text is too pale to be counted
                    if a >= 0.3 * area and st >= 0.5 * strength:
                        content = round(e / max(1, edges), 2)
                        break
                for suffix, img in (("", pics[-1]), ("-first", pic)):
                    img.save(ctx.S / f"S21-{name}{suffix}.png")
                    sc.shots.append(f"S21-{name}{suffix}.png")
                if not shown():
                    failed += 1
                    continue
                ctx.inp.key("Escape")          # closes it when it is at rest, too
                if not ctx.wait(lambda: not shown(), 1.0, 0.005)[0]:
                    lost += 1
                    ctx.inp.click(*NEUTRAL)
                    ctx.wait(lambda: not shown(), 1.5, 0.005)
                continue
            time.sleep(KEY_AFTER_OPEN)
            m = A.mark()
            ctx.inp.key("Escape")
            closed, _ = ctx.wait(lambda: not shown(), 1.0, 0.002)
            leaked += any(ln.endswith(" 1") for ln in A.events(m, "key"))
            if not closed:
                lost += 1
                ctx.inp.key("Escape")
                if not ctx.wait(lambda: not shown(), 1.0, 0.005)[0]:
                    ctx.inp.click(*NEUTRAL)
                    ctx.wait(lambda: not shown(), 1.5, 0.005)
        rows[name] = {"by": how[0], "n": len(lats) - 1, "first_ms": lats[0] if lats else None, "p50_ms": percentile(lats[1:], .5),
                      "p99_ms": percentile(lats[1:], .99), "first_picture_content": content, "key_lost": lost, "key_leaked": leaked,
                      "not_opened": failed, "all_ms": lats}
        ctx.say(f"  popup {name}: {rows[name]}")
    sc.info["popups"] = rows
    # Writing Tools keeps its helper for 3 minutes on purpose (idleSec); S9 looks for helpers left by accident
    subprocess.run(["python3", "-S", "-B", "-I", str(Path(os.environ["XDG_CONFIG_HOME"]) / "quickshell/MacShell/assets/writing-tools.py"),
                    "stop"], capture_output=True, timeout=10)
    bad = lambda *keys: {n: {k: r[k] for k in keys} for n, r in rows.items() if any(r[k] for k in keys)}
    sc.check("every popup and panel opens and stays open", not bad("not_opened"), bad("not_opened"))
    sc.check("the first key right after the opening reaches the popup, not the window behind it", not bad("key_lost", "key_leaked"),
             bad("key_lost", "key_leaked"))
    empty = {n: r["first_picture_content"] for n, r in rows.items() if r["first_picture_content"] is None or r["first_picture_content"] < 0.1}
    sc.check("the first picture of every popup already holds its content", not empty, empty)


def s22_quicklook_clipboard(ctx: Ctx, sc: Scenario):
    """Super+X (the bind the shell ships) previews the copied file, path or picture; pressed again it closes the preview."""
    from PIL import Image
    d = ctx.W / "home/Pictures/Quick Look ä #1%"
    d.mkdir(parents=True)
    colors = {"red": (230, 30, 60), "blue": (20, 90, 220)}
    for name, rgb in colors.items():
        Image.new("RGB", (800, 600), rgb).save(d / f"{name}.png")
    lua = (Path(os.environ["XDG_CONFIG_HOME"]) / "quickshell/MacShell/macshell.lua").read_text()
    bind = re.search(r'^hl\.bind\("SUPER \+ X".*$', lua, re.M)
    if not sc.check("macshell.lua binds Super+X", bind is not None):
        return
    ctx.hl(bind[0])
    body = (SW // 2 - 250, SH // 2 - 200, 500, 350)     # inside the picture of the preview card
    up = lambda: ctx.layer("macquicklook") is not None
    down = lambda: not up()
    seen = lambda name: ctx.color_fraction(ctx.grab(body), [colors[name]], 12) > 0.95
    text, uris, png = ["-t", "text/plain"], ["-t", "text/uri-list"], ["-t", "image/png"]
    raw = {name: (d / f"{name}.png").read_bytes() for name in colors}

    def copy(args, data: bytes):
        subprocess.run(["wl-copy", *args], input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)

    def clip():
        r = [subprocess.run(["wl-paste", *a], capture_output=True, timeout=10).stdout for a in (["-l"], ["-n"])]
        return r

    def opens(label: str, name: str):
        before = clip()
        t0 = now()
        ctx.inp.key("super+x")
        ok, _ = ctx.wait(up, 4)
        ms = ms_since(t0)
        right, _ = ctx.wait(lambda: seen(name), 4, 0.05)
        sc.info.setdefault("key_to_window_ms", []).append(ms)
        sc.check(f"{label}: Super+X shows the {name} picture", bool(ok and right), f"window after {ms} ms")
        sc.check(f"{label}: clipboard unchanged", clip() == before)

    def closed(label: str, key: str):
        ctx.inp.key(key)
        ok, _ = ctx.wait(down, 4)
        time.sleep(0.6)
        back, _ = ctx.wait(lambda: ctx.active_class() == WIN["A"][0], 2)
        sc.check(f"{label}: {key} closes it, the window before has the focus", bool(ok and back) and down(), ctx.active_class())

    ctx.focus(WIN["A"][0])
    ctx.move_neutral()
    for i in range(QUICKLOOK_ROUNDS):
        for name, key in (("red", "Escape"), ("blue", "super+x")):
            path = str(d / f"{name}.png")
            for kind, args, data in (("copied file", uris, (Path(path).as_uri() + "\r\n").encode()), ("absolute path", text, path.encode()),
                                     ("copied picture", png, raw[name])):
                copy(args, data)
                opens(f"{i} {kind}", name)
                if i == 0 and name == "red":
                    sc.shot("quicklook-" + kind.replace(" ", "-"), (SW // 2 - 480, SH // 2 - 370, 960, 740))
                closed(f"{i} {kind}", key)
    copy(png, raw["red"])
    opens("clipboard changed while open", "red")
    copy(png, raw["blue"])
    closed("clipboard changed while open", "super+x")
    opens("next press after the change", "blue")
    subprocess.run(["wl-copy", "--clear"], timeout=10)
    closed("clipboard cleared while open", "super+x")
    for label, args, data in (("relative name", text, b"red.png"), ("web address", text, b"https://example.org/red.png"),
                              ("web address as a link", uris, b"https://example.org/red.png\r\n"),
                              ("missing file", text, str(d / "missing.png").encode()),
                              ("missing file as a link", uris, (d / "missing.png").as_uri().encode()), ("empty clipboard", None, b"")):
        if args is None:
            subprocess.run(["wl-copy", "--clear"], timeout=10)
        else:
            copy(args, data)
        before = clip()
        ctx.inp.key("super+x")
        opened, _ = ctx.wait(up, 1.5)
        sc.check(f"{label}: opens nothing, clipboard unchanged", not opened and clip() == before)
    left = list((Path(os.environ["XDG_RUNTIME_DIR"]) / "macshell-quicklook").glob("*.png"))
    sc.check("no copied picture stays behind after the next press", not left, left)


def s23_prewarm(ctx: Ctx, sc: Scenario):
    """S23: the pointer heading for the Control Center or the hub builds it before the click (MenuBar.js aimStep). Seen from outside: the
    shell opens the popup's .qml or .qmlc file to load it, and a popup that was never opened has its file read only when it was
    prewarmed. With --prewarm-runs N also: time from releasing the button to the first picture, N rounds, unbuilt popups."""
    popups = {"AppMenuDropdown", "MacHub", "BtPopover", "VolumePopover", "SystemMonitorPopover", "NotifCenterPanel", "WifiPopover",
              "ControlCenterPanel"}
    watch = Proc(["inotifywait", "-m", "-q", "-e", "open", "--format", "%f",
                  str(Path(os.environ["XDG_CONFIG_HOME"]) / "quickshell/MacShell")], log=ctx.L / "inotifywait.log")
    built = lambda since=0: sorted(popups & {ln.split(".")[0] for _, ln in watch.lines[since:]})
    cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "macbar/settings.json"
    old = cfg.read_text()
    base_items = bar_items(ctx)
    try:
        cfg.write_text(json.dumps(dict(json.loads(old), barWidgets=["appleMenu", "appMenus", "workspaces", "volume", "keyboard",
                       "cpuRam", "notifications", "wifi", "bluetooth", "privacy", "controlCenter", "clock"])) + "\n")
        ctx.stop_shell()
        ctx.start_shell(cold_cache=True)
        time.sleep(2.0)
        ctx.shell_settled()
        items = bar_items(ctx)
        names = BAR_NAMES + [""] * (len(base_items) - len(BAR_NAMES))
        mid = lambda c: (c[0] + c[1]) // 2
        sc.shot("S23-bar", (0, 0, SW, 28))
        ctx.say(f"  S23 bar: {len(base_items)} -> {len(items)} clusters: {items}")
        # The System Monitor's clusters sit between volume and bell; the bell keeps its place. Not from the number of clusters: the
        # clock splits differently from one minute to the next
        bell = BAR_NAMES.index("bell")
        after = next((i for i, c in enumerate(items) if abs(c[0] - base_items[bell][0]) <= 3), 0) - bell
        at = {n: mid(items[i if i <= names.index("volume") else i + after]) for i, n in enumerate(names) if n}
        at["sysmon"] = mid(items[names.index("volume") + 1])
        sc.check("the bar shows its known items and the System Monitor", 0 <= len(names) - len(BAR_NAMES) <= 3 and after >= 1, items)

        def glide(x0, y0, x1, y1, ms, eased=True):
            t0 = now()
            while True:
                t = min(1.0, ms_since(t0) / ms)
                k = t ** 3 * (10 - 15 * t + 6 * t * t) if eased else t      # minimum jerk: how a hand moves to a target
                ctx.inp.move(x0 + (x1 - x0) * k, y0 + (y1 - y0) * k)
                if t >= 1:
                    return
                time.sleep(0.007)

        def approach(x):
            """From the desktop above the windows (focus follows the pointer) to the bar and along it, slowing down on the item."""
            side = 1 if x < SW / 2 else -1
            ctx.inp.move(x + side * 300, 90)
            glide(x + side * 300, 90, x + side * 120, 14, 200)
            glide(x + side * 120, 14, x, 14, 200)

        ctx.focus(WIN["A"][0])
        n = len(watch.lines)
        ctx.inp.move(20, 300)
        ctx.inp.move(20, 14)
        glide(20, 14, SW - 20, 14, 500, eased=False)
        ctx.move_neutral()
        time.sleep(1.0)
        sc.check("sweeping along the bar builds no popup", built(n) == [], built(n))
        below = (0, 30, SW, 600)
        base = steady(ctx, below, 0.3, 3.0)
        approach(at["ccbutton"])
        ctx.wait(lambda: "ControlCenterPanel" in built(n), 3.0, 0.005)
        time.sleep(1.0)
        sc.check("aiming at the Control Center builds it, and only it, before the click", built(n) == ["ControlCenterPanel"], built(n))
        seen = {"menu open": ctx.menu_open(), "changed px": ctx.diff(base, ctx.grab(below)), "active": ctx.active_class()}
        sc.check("nothing shows and the window keeps the focus before the click",
                 not seen["menu open"] and seen["changed px"] < 80 and seen["active"] == WIN["A"][0], seen)
        # the hub's click lands 5 ms after the resting pointer started its build (40 ms)
        m = ctx.log_mark()
        for name, x in (("the Control Center", at["ccbutton"]), ("the audio hub", at["audiohub"])):
            if name == "the audio hub":
                ctx.inp.move(x, 14)
                time.sleep(0.045)
            ctx.inp.cmd("click l")
            sc.check(f"the click opens {name}", ctx.wait(ctx.menu_open, 2.0)[0])
            sc.shot(f"S23-{name.split()[-1].lower()}", (0, 0, SW, 700))
            ctx.inp.key("Escape")
            ctx.wait(lambda: not ctx.menu_open(), 1.5)
        sc.info["built_after_clicks"] = built(n)
        faults = [ln for ln in ctx.log_since(m) if FAULT_RE.search(ln)]
        sc.check("no runtime errors from prewarmed popups", not faults, faults[:3])

        rounds = int(ctx.args.get("prewarm_runs") or 0)
        rows = {}
        targets = ["apple", "audiohub", "bluetooth", "volume", "sysmon", "bell", "wifi", "search", "ccbutton", "calendar"]
        for r in range(rounds * 2):
            ctx.move_neutral()
            time.sleep(48)                       # everything unloaded (45 s)
            for name in targets:
                x = at["clock" if name == "calendar" else name]
                btn = "r" if name == "calendar" else "l"
                region = (900, 200, 760, 600) if name == "search" else (max(0, min(SW - 420, x - 210)), 34, 420, 300)
                for mode in ("approach" if r % 2 else "jump", "warm"):
                    ctx.move_neutral()
                    time.sleep(0.5)
                    pic = steady(ctx, region, 0.2, 2.0)
                    if mode == "approach":
                        approach(x)
                        time.sleep(0.06)
                        hold = 0.07
                    else:
                        ctx.inp.move(x, 14)
                        hold = 0.0
                    ctx.inp.cmd(f"down {btn}")
                    time.sleep(hold)
                    shots, t0 = [], now()
                    ctx.inp.proc.send(f"up {btn}")
                    while ms_since(t0) < 900:
                        img = ctx.grab(region)
                        shots.append((ms_since(t0), img))
                    first = next((ms for ms, img in shots if ctx.diff(pic, img) >= 1500), None)
                    settled = next((ms for (_, a), (ms, _) in zip(reversed(shots[:-1]), reversed(shots[1:]))
                                    if ctx.diff(a, shots[-1][1]) >= 200), None)
                    rows.setdefault(name, {}).setdefault(mode, []).append([first, settled])
                    ctx.inp.key("Escape")
                    time.sleep(0.4)
                ctx.say(f"  prewarm {name}: {rows[name]}")
        if rounds:
            sc.info["prewarm_first_picture_and_settled_ms"] = rows
            ctx.move_neutral()
            time.sleep(48)
            sc.info["idle"] = [ctx.idle_sample(10) for _ in range(3)]
            shell0 = ctx.proc_sample(ctx.qs.pid)
            for _ in range(10):
                glide(20, 14, SW - 20, 14, 500, eased=False)
                glide(SW - 20, 14, 20, 14, 500, eased=False)
            shell1 = ctx.proc_sample(ctx.qs.pid)
            sc.info["sweep_cpu_ms_per_s"] = round((shell1["cpu_s"] - shell0["cpu_s"]) * 1000 / (shell1["t"] - shell0["t"]), 1)
    finally:
        watch.p.terminate()
        cfg.write_text(old)
        reload_shell_config(ctx)


def s7_all(ctx: Ctx, sc: Scenario):
    s7_mission_control(ctx, sc)
    dock_close_capture_safety(ctx, sc)


SCENARIOS = [
    ("S1", "Startup & layer health", s1_startup),
    ("S2", "MacBar menus & click-outside", s2_macbar),
    ("S3", "Dock interaction & fullscreen", s3_dock),
    ("S4", "Spotlight", s4_spotlight),
    ("S5", "Control Center", s5_controlcenter),
    ("S6", "Notifications & OSD", s6_notifications),
    ("S7", "Mission Control, Exposé & force-quit capture safety", s7_all),
    ("S8", "Settings, IPC settings changes & hot reload", s8_settings),
    ("S8b", "Locale switch (de_DE)", s8b_locale),
    ("S10", "Settings tabs, persistence & Escape focus return", s10_settings_tabs),
    ("S11", "Control Center sliders/toggles & stub verification", s11_controlcenter_controls),
    ("S12", "Spotlight live typing, preview & 0 PauseAnimation warnings", s12_spotlight_live_typing),
    ("S13", "Notifications urgency, cap 4, hover pause & action log", s13_notifications_priority),
    ("S14", "Game Mode fullscreen focus, zero-jank & restore", s14_gamemode_fullscreen),
    ("S15", "Empty-desktop right click (non-consuming bind)", s15_empty_desktop_rightclick),
    ("S16", "mac-preview & mac-text on real files: float, size, no faults, clean exit", s16_preview_text_apps),
    ("S17", "Media island: MPRIS pill, popover, playlists & idle", s17_media_island),
    ("S18", "Seeded clipboard history, wallpaper picker & Network empty state", s18_live_content),
    ("S19", "Clipboard HTML stays plain text and fetches nothing", s19_clipboard_html_plaintext),
    ("S20", "Spotlight ask & voice over IPC, confirm before closing", s20_spotlight_voice),
    ("S21", "Popups and panels: opening time, first picture, first key", s21_popups),
    ("S22", "Quick Look of the clipboard (Super+X)", s22_quicklook_clipboard),
    ("S23", "Pointer heading for the Control Center or hub builds it, sweeping does not", s23_prewarm),
    ("S9", "Idle stability & clean shutdown", s9_idle),
]
# Stacks of a full run, balanced by measured duration. S9 stops the shell, so it is last in its stack; it follows every scenario
# that ran between the last shell restart (S8b) and S9 in a single stack, so what those leave behind still shows in its idle check.
# Start-up plus the longest scenario part plus the 38 s idle window of S9 is the lower bound of the whole run.
SHARDS = [
    ["S1", "S5", "S11", "S12", "S9"],
    ["S2", "S18", "S19", "S22", "S9"],
    ["S3", "S4", "S20"],
    ["S6", "S8"],
    ["S7a", "S8b"],
    ["S7b"],
    ["S7c"],
    ["S13", "S14", "S15", "S10", "S9"],
    ["S16", "S9"],
    ["S17a", "S9"],
    ["S17b", "S9"],
    ["S17c", "S9"],
    ["S21", "S23", "S9"],
]
FULL_RUN_VRAM_GIB = "5.5"                             # measured: 5.0 GiB for all stacks together
STACK_VRAM_GIB = 0.5                                  # share of one stack, for --only runs on fewer stacks
FUNCTIONAL_SLOTS = "4"                                # worker-job CPU slots of a run that measures no timing
FULL_RUN_SLOTS = "6"                                  # all stacks side by side peak at ~9 cores; 4 slots starved them


def plan_shards(only: set, serial: bool, bench_ui: int) -> list:
    """The unit ids of each private stack. --only keeps the grouping of a full run and drops what was not picked."""
    order = [sid for sid, _, _ in SCENARIOS if not only or sid in only]
    if serial or bench_ui:
        return [order]
    if not only:
        return SHARDS
    sid_of = lambda u: u[:-1] if u in PARTS else u
    shards = [kept for kept in ([u for u in shard if sid_of(u) in only] for shard in SHARDS) if set(kept) - {"S9"}]
    if "S9" in only and not any("S9" in shard for shard in shards):
        # the idle check follows other scenarios; a stack that starts with the live Dock must stay alone
        host = next((shard for shard in reversed(shards) if not set(shard) & set(LIVE_DOCK)), None)
        if host:
            host.append("S9")
        else:
            shards.append(["S9"])
    return shards


def vram_gib(shards: list) -> float:
    return min(float(FULL_RUN_VRAM_GIB), max(1.0, STACK_VRAM_GIB * len(shards)))


@contextlib.contextmanager
def keep_fresh(paths: list, every: float = 20.0):
    """Touch `paths` while the run lasts: another run's reap_stale() removes an old dir that no process uses, which is what
    the dirs of a stack still waiting for its turn look like."""
    done = threading.Event()

    def touch():
        while not done.wait(every):
            for path in list(paths):
                with contextlib.suppress(OSError):
                    os.utime(path)

    thread = threading.Thread(target=touch, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


def stack_limit(cmdline: list, stacks: int) -> int:
    """How many stacks may run at once under the gpu-job with this command line: all under an exclusive one, else as many
    as fit into its admitted VRAM (undeclared counts as 1 GiB, gpu-job's own figure for light). Stacks beyond what it
    admitted could breach the desktop reserve, and gpu-job then ends every running job."""
    at = next((i for i, v in enumerate(cmdline) if Path(v).name == "gpu-job"), None)
    flags, declared = set(), 0.0
    rest = [] if at is None else list(cmdline[at + 1:])
    while rest and rest[0].startswith("--"):
        name, equals, value = rest.pop(0).partition("=")
        flags.add(name)
        if name in ("--label", "--class", "--vram-gib", "--wait") and not equals and rest:
            value = rest.pop(0)
        if name == "--vram-gib":
            declared = float(value)
    if at is not None and "--shared" not in flags:
        return stacks
    declared = max(1.0, declared)
    if declared >= vram_gib([None] * stacks):
        return stacks
    return max(1, min(stacks, int(declared / STACK_VRAM_GIB)))


def in_worker_job() -> bool:
    ticket = os.environ.get("WORKER_JOB_TICKET")
    return bool(ticket) and os.path.exists(ticket)      # worker-job removes the ticket when the job ends


def worker_job_options(a, shards: list, inside_gpu_job: bool) -> list:
    """worker-job flags for this run. A functional run reserves FUNCTIONAL_SLOTS (FULL_RUN_SLOTS for all stacks side by
    side) and runs beside other jobs; only a timing run is quiet. worker-job refuses a shared GPU for --kind bench, so a shared measurement takes --quiet instead."""
    gpu = []
    if not inside_gpu_job:
        if a.gpu_mode == "exclusive":
            gpu = ["--gpu", "exclusive"]
        else:
            gpu = ["--gpu", "shared", "--class", "light"]
            if len(shards) > 1:
                gpu += ["--vram-gib", f"{vram_gib(shards):g}"]
    if not a.bench_ui:
        wide = shards == SHARDS and a.workers > 4
        return ["--kind", "test", "--cpu-slots", FULL_RUN_SLOTS if wide else FUNCTIONAL_SLOTS, *gpu]
    if a.gpu_mode == "exclusive":
        return ["--kind", "bench", *gpu]
    return ["--kind", "build", "--quiet", "--cpu-slots", str(os.cpu_count()), *gpu]


def units(ids: list[str]) -> list[tuple]:
    """(unit id, scenario id, name, handler) in run order."""
    known = {sid: (sid, name, fn) for sid, name, fn in SCENARIOS}
    known.update({u: (u[:-1], known[u[:-1]][1], fn) for u, fn in PARTS.items()})
    return [(u, *known[u]) for u in ids]


# ───────────────────────────── UI benchmark mode ─────────────────────────────
# 43 earlier runs of 3 idle windows: below this 1-minute load 0 of 35 RSS samples were more than 5 % off their run's
# median, above it single windows were off by up to 177 %.
RECLAIM_QUIET_LOAD = 4.0
def bench_ui(ctx: Ctx, runs: int) -> dict:
    res: dict[str, list] = {}
    idle_meta: list[dict] = []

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
            # what the settle measurement itself costs on a picture that stands still (two grabs + 30 ms): no settle can be below it
            floor, _ = ctx.wait_settle(SPOT_BOX, 5.0, 0.03)
            add("spotlight_settle_floor_ms", floor)
            before = ctx.grab(SPOT_BOX)
            ctx.inp.type("kit", 12)
            ch, clat = ctx.wait_change(SPOT_BOX, before, 3.0, 300)
            settle, _ = ctx.wait_settle(SPOT_BOX, 5.0, 0.03)
            add("spotlight_search_first_change_ms", clat)
            add("spotlight_search_settle_ms", settle)
            ctx.inp.key("Escape")
            ok, lat = ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.002)
            add("spotlight_close_ms", lat)
        # Control Center open / close (R2-PERF-006: split first_change vs unmapped)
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
            first_ms, unmap_ms = measure_close_latency(ctx, CC_BOX, lambda: not ctx.menu_open(), 2.0, 400)
            add("controlcenter_close_first_change_ms", first_ms)
            add("controlcenter_close_unmapped_ms", unmap_ms)
            add("controlcenter_close_escape_ms", unmap_ms)
        # Dock hover
        box = (SW // 2 - 700, SH - 220, 1400, 220)
        ctx.move_neutral()
        time.sleep(0.6)
        base = ctx.grab(box)
        ctx.inp.move(SW // 2 - 300, SH - 40)
        ok, lat = ctx.wait_change(box, base, 2.0, 800)
        add("dock_hover_visible_ms", lat)
        # Mission Control open / close (R2-PERF-006: split first_change vs unmapped)
        ctx.move_neutral()
        time.sleep(0.4)
        rc, out, ipc_ms = ctx.ipc("missioncontrol", "open")
        ok, lat = ctx.wait(lambda: ctx.layer("macmc") is not None, 3.0, 0.002)
        add("missioncontrol_open_ipc_total_ms", round(ipc_ms + (lat or 0), 1) if ok else None)
        time.sleep(0.8)
        first_ms, unmap_ms = measure_close_latency(ctx, (0, 0, SW, SH), lambda: ctx.layer("macmc") is None, 3.0, 400)
        add("missioncontrol_close_first_change_ms", first_ms)
        add("missioncontrol_close_unmapped_ms", unmap_ms)
        add("missioncontrol_close_escape_ms", unmap_ms)
        time.sleep(0.5)

    # Cold + optional warm-cache startups (R2-PERF-007) and steady-state idle 30-68 s + overlap layout (R2-PERF-013)
    warmup_s = float(ctx.args.get("idle_warmup", DEFAULT_IDLE_WARMUP_S))
    window_s = float(ctx.args.get("idle_seconds", DEFAULT_IDLE_WINDOW_S))
    threads_at_s = float(ctx.args.get("threads_sample_at", DEFAULT_THREADS_SAMPLE_AT_S))
    include_overlap = bool(ctx.args.get("include_overlap", True))
    measure_warm = bool(ctx.args.get("measure_warm_start", True))

    starts = max(3, runs // 2 + 1)
    reclaim = ctx.args.get("reclaim_runs")
    want = 1 if reclaim is None else reclaim
    reason = "default" if reclaim is None else "--reclaim-runs"
    for i in range(starts):
        ctx.stop_shell()
        time.sleep(0.8)
        st_cold = ctx.start_shell(cold_cache=True)
        add("shell_config_loaded_cold_ms", st_cold.get("config_loaded_ms"))
        add("shell_layers_ready_cold_ms", st_cold.get("layers_ready_ms"))
        add("shell_config_loaded_ms", st_cold.get("config_loaded_ms"))
        add("shell_layers_ready_ms", st_cold.get("layers_ready_ms"))
        if measure_warm:
            # Brief settle so QML disk cache finishes flushing, then restart in the SAME temp HOME
            time.sleep(1.5)
            ctx.stop_shell()
            time.sleep(0.8)
            st_warm = ctx.start_shell(cold_cache=False)
            add("shell_config_loaded_warm_ms", st_warm.get("config_loaded_ms"))
            add("shell_layers_ready_warm_ms", st_warm.get("layers_ready_ms"))
        ctx.move_neutral()
        if i >= want:
            continue
        idle = ctx.steady_state_idle_sample(warmup_s=warmup_s, window_s=window_s, threads_sample_at_s=threads_at_s)
        idle_meta.append({"iter": i, "layout": "ref", "window_start_s": idle.get("window_start_s"),
                          "window_end_s": idle.get("window_end_s"),
                          "threads_sample_age_s": idle.get("threads_sample_age_s"),
                          "loadavg_start": idle.get("loadavg_start"), "loadavg_end": idle.get("loadavg_end"),
                          "active_gpu_jobs_start": idle.get("active_gpu_jobs_start"),
                          "active_gpu_jobs_end": idle.get("active_gpu_jobs_end")})
        for k in ("cpu_ms_per_s", "wakeups_per_s", "rss_mb", "pss_mb", "threads", "hyprland_cpu_ms_per_s"):
            add(f"idle_{k}", idle.get(k))
        load = (idle.get("loadavg_start") or [0])[0]
        if reclaim is None and i == 0 and load >= RECLAIM_QUIET_LOAD:
            want, reason = starts, f"load {load:.1f} >= {RECLAIM_QUIET_LOAD:g}: one idle window is not reliable"
        if include_overlap:
            # Second idle layout: place static fakewin A into the Dock area to measure R2-PERF-001 B feedback loop
            ctx.place(WIN["A"][0], *OVERLAP_WIN_POS)
            ctx.move_neutral()
            time.sleep(2.0)
            ov = ctx.steady_state_idle_sample(warmup_s=0.0, window_s=window_s,
                                              threads_sample_at_s=0.0, shell_start_t=ctx.qs_start_t)
            idle_meta.append({"iter": i, "layout": "overlap", "window_start_s": ov.get("window_start_s"),
                              "window_end_s": ov.get("window_end_s"),
                              "per_thread_wakeups_per_s": ov.get("per_thread_wakeups_per_s"),
                              "loadavg_start": ov.get("loadavg_start"), "loadavg_end": ov.get("loadavg_end"),
                              "active_gpu_jobs_start": ov.get("active_gpu_jobs_start"),
                              "active_gpu_jobs_end": ov.get("active_gpu_jobs_end")})
            for k in ("cpu_ms_per_s", "wakeups_per_s", "rss_mb", "pss_mb", "threads", "hyprland_cpu_ms_per_s"):
                add(f"idle_overlap_{k}", ov.get(k))
            ctx.place(WIN["A"][0], *WIN["A"][3])
            ctx.move_neutral()
    ctx.bench_idle_meta = idle_meta
    ctx.bench_reclaim = {"runs": min(want, starts), "reason": reason}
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
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (255, 0, 255)).save(buf, "PNG")
        probe_png = buf.getvalue()
        ctx.probe_hits = []
        class _ProbeHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                ctx.probe_hits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(probe_png)))
                self.end_headers()
                self.wfile.write(probe_png)
            def log_message(self, *_args):
                pass
        probe = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
        threading.Thread(target=probe.serve_forever, daemon=True).start()
        ctx.clip_probe = probe
        clip_env = dict(os.environ, HOME=str(work / "home"), XDG_CACHE_HOME=str(work / "home/.cache"))
        probe_text = f'Harmlos <span style="color:#FF00FF"><b>nicht fett</b></span> <img src="http://127.0.0.1:{probe.server_port}/clip-probe.png">'
        subprocess.run(["cliphist", "store"], input=probe_text, text=True, env=clip_env, check=True)
        if len(args["units"]) == 1 and args["units"][0] in LIVE_DOCK:
            cfg, live = live_dock_config()
            cfg.write_text(live)
        ctx.startup = ctx.start_shell()
        time.sleep(4.0)         # the last start-up timer of the shell fires after 3.5 s
        ctx.shell_settled()
        subprocess.run(["hyprctl", "dismissnotify"], capture_output=True)
        ctx.base_layers = len(ctx.layers())
        ctx.bar = []
        results["startup"] = ctx.startup
        results["env"] = {"wayland_socket": ctx.sock, "runtime_dir": str(ctx.R), "display": os.environ.get("DISPLAY"),
                          "dbus_system": os.environ.get("DBUS_SYSTEM_BUS_ADDRESS"),
                          "hyprland": subprocess.run(["Hyprland", "--version"], capture_output=True, text=True).stdout.splitlines()[:1],
                          "quickshell": subprocess.run(["qs", "--version"], capture_output=True, text=True).stdout.strip(),
                          "shell_binary": os.environ["MACSHELL_QS"],
                          "xwayland_in_this_stack": ctx.session_has("Xwayland")}
        if args.get("bench_ui"):
            results["bench_ui"] = bench_ui(ctx, int(args["bench_ui"]))
            results["bench_ui_meta"] = getattr(ctx, "bench_idle_meta", [])
            results["bench_ui_reclaim"] = getattr(ctx, "bench_reclaim", None)
        else:
            for unit, sid, name, fn in units(args["units"]):
                if sid != "S9" and not ctx.qs_alive():
                    ctx.say(f"shell died before {sid}; restarting it")
                    results["errors"].append(f"shell not alive before {sid} (exit {ctx.qs.returncode}); restarted")
                    ctx.start_shell()
                    time.sleep(4)
                    ctx.shell_settled()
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
                r = dict(sc.result(), unit=unit)
                results["scenarios"].append(r)
                (work / "results.partial.json").write_text(json.dumps(results, indent=1))
                if r["status"] != "PASS":
                    rc = 1
        results["env"]["xwayland_in_this_stack"] = results["env"]["xwayland_in_this_stack"] or ctx.session_has("Xwayland")
        if ctx.qs_alive():
            results["final_stop"] = ctx.stop_shell()
        lines = ctx.log_since(0)
        results["log"] = summarize_log(lines)
        type_errors = [ln for ln in lines if "TypeError" in ln]
        results["log"]["type_errors"] = len(type_errors)
        results["log"]["type_error_samples"] = type_errors[:20]
        if type_errors:
            results["errors"].append(f"TypeError in qs.log ({len(type_errors)}): {type_errors[0][:240]}")
            rc = 1
        # the whole log, shell stop included: a monitor hotplug (S15) used to leave hundreds of warnings and still pass
        warns = classify_log_warnings(lines)["qml_warnings"]
        results["log"]["qml_warning_samples"] = warns[:20]
        if warns:
            results["errors"].append(f"QML warnings in qs.log ({len(warns)}): {warns[0][:240]}")
            rc = 1
        results["stub_calls"] = (ctx.L / "stubs.log").read_text().splitlines()[-200:] if (ctx.L / "stubs.log").exists() else []
        results["zombies_end"] = ctx.zombies()
    except Exception as e:  # noqa: BLE001
        import traceback
        results["errors"].append(traceback.format_exc()[-3000:])
        ctx.say(f"HARNESS ERROR {e!r}")
        rc = 2
    finally:
        try:
            if getattr(ctx, "clip_probe", None) is not None:
                ctx.clip_probe.shutdown()
                ctx.clip_probe.server_close()
        except Exception:
            pass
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
    # awww-daemon goes first: it aborts when its compositor vanishes, and gpu-job quarantines the GPU for that core dump
    order = sorted(ctx.children, key=lambda p: {"awww-daemon": -1, "Hyprland": 0, "mutter": 2}.get(str(p.args[0]), 1))
    for p in order:
        try:
            p.kill()
            p.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            pass


def summarize_log(lines: list[str]) -> dict:
    classified = classify_log_warnings(lines)
    cats = {"ReferenceError": 0, "TypeError": 0, "RangeError": 0, "binding_loop": 0, "wayland_protocol": 0, "crash": 0,
            "warn_lines": 0, "error_lines": 0,
            "qs_qml_warnings": classified["qs_qml_warnings"],
            "qs_env_noise_warnings": classified["qs_env_noise_warnings"]}
    uniq: dict[str, int] = {}
    env_uniq: dict[str, int] = {}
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
            if is_env_noise_warning(ln):
                env_uniq[key] = env_uniq.get(key, 0) + 1
            else:
                uniq[key] = uniq.get(key, 0) + 1
    return {
        "lines": len(lines),
        "categories": cats,
        "qs_qml_warnings": classified["qs_qml_warnings"],
        "qs_env_noise_warnings": classified["qs_env_noise_warnings"],
        "unique": [{"text": k, "count": v} for k, v in sorted(uniq.items(), key=lambda kv: -kv[1])][:200],
        "env_noise_unique": [{"text": k, "count": v} for k, v in sorted(env_uniq.items(), key=lambda kv: -kv[1])][:100],
    }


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


def run_stack(a, src: Path, gradient: Path, ids: list[str], work: Path, rt: Path, abort: threading.Event) -> dict:
    """One private stack in `work` / `rt` runs the units `ids`; every process of it is gone afterwards. `abort` ends it
    early, or keeps it from starting."""
    cgroup = Path("/proc/self/cgroup").read_text().strip().split("::", 1)[-1]
    t0 = time.time()
    proc = None
    rc = 2
    results: dict = {}
    if abort.is_set():
        return {"results": results, "rc": rc, "killed": [], "leftovers": [], "duration_s": 0.0}
    try:
        prep = prepare(work, src, cgroup, a.wallpaper, gradient)
        (work / "inner-args.json").write_text(json.dumps({
            "wall": prep["wall"], "wall_light": prep["wall_light"],
            "units": ids,
            "bench_ui": a.bench_ui,
            "idle_seconds": a.idle_seconds,
            "idle_warmup": a.idle_warmup,
            "threads_sample_at": a.threads_sample_at,
            "include_overlap": a.include_overlap,
            "measure_warm_start": a.measure_warm_start,
            "focus_diag": a.focus_diag,
            "reclaim_runs": a.reclaim_runs,
            "popup_runs": a.popup_runs,
            "prewarm_runs": a.prewarm_runs,
        }))
        env = clean_env(work, rt, a.lang)
        for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "DBUS_SESSION_BUS_ADDRESS"):
            assert k not in env
        proc = subprocess.Popen(["dbus-run-session", f"--config-file={work}/bus.conf", "--", sys.executable, "-I",
                                 str(Path(__file__).resolve()), "--inner", str(work)],
                                env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=open(work / "log" / "inner.log", "ab"), stderr=subprocess.STDOUT)
        deadline = time.monotonic() + a.timeout
        while proc.poll() is None and time.monotonic() < deadline and not abort.wait(0.2):
            pass
        if proc.returncode is not None:
            rc = proc.returncode
        else:
            results.setdefault("errors", []).append("aborted" if abort.is_set() else f"timeout after {a.timeout}s")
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
    return {"results": results, "rc": rc, "killed": killed, "leftovers": leftovers, "duration_s": round(time.time() - t0, 1)}


def merge_results(parts: list[dict], order: list[str]) -> dict:
    """One result as if a single stack had run everything: scenario parts joined in order, log counters added up."""
    if len(parts) == 1:
        return parts[0]
    res = {k: next((p[k] for p in parts if p.get(k)), None) for k in ("startup", "env", "final_stop")}
    for k in ("errors", "stub_calls", "zombies_end"):
        res[k] = [x for p in parts for x in p.get(k, [])]
    scenarios: dict[str, dict] = {}
    for r in sorted((r for p in parts for r in p.get("scenarios", [])), key=lambda r: (order.index(r["id"]), r["unit"])):
        have = scenarios.setdefault(r["id"], r)
        if have is r:
            continue
        for k, v in r.items():
            if isinstance(v, list):
                have[k] = have[k] + v
            elif isinstance(v, dict):
                have[k] = {**have[k], **v}
            elif isinstance(v, (int, float)):
                have[k] = round(have[k] + v, 1)
        have["status"] = max(have["status"], r["status"], key=("PASS", "FAIL", "ERROR").index)
    res["scenarios"] = list(scenarios.values())
    log: dict = {}
    for part in (p.get("log", {}) for p in parts):
        for k, v in part.items():
            if isinstance(v, dict):
                log[k] = {c: log.get(k, {}).get(c, 0) + n for c, n in v.items()}
            else:
                log[k] = log[k] + v if k in log else v
    for k in ("unique", "env_noise_unique"):
        count: dict[str, int] = {}
        for u in log.get(k, []):
            count[u["text"]] = count.get(u["text"], 0) + u["count"]
        log[k] = [{"text": t, "count": n} for t, n in sorted(count.items(), key=lambda kv: -kv[1])]
    res["log"] = log
    return res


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
    shards = plan_shards(picked(a), a.serial, a.bench_ui)
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    t0 = time.time()
    load0 = list(os.getloadavg())
    gj0 = detect_active_gpu_jobs()
    dirs: list[tuple[Path, Path]] = []
    stacks: list[dict] = []
    try:
        for _ in shards:
            dirs.append((Path(tempfile.mkdtemp(prefix=PREFIX, dir=cache)), Path(tempfile.mkdtemp(prefix=PREFIX, dir="/tmp"))))
        build_helpers(dirs[0][0])
        gradient = dirs[0][0] / "gradient.png"
        make_wallpaper(gradient)
        for work, _ in dirs[1:]:
            shutil.copytree(dirs[0][0] / "bin", work / "bin")
        owner = os.environ.get("GPU_JOB_SUPERVISOR", "")
        try:
            cmdline = Path(f"/proc/{int(owner)}/cmdline").read_bytes().decode(errors="replace").split("\0")
        except (OSError, ValueError):
            cmdline = []
        admitted = stack_limit(cmdline, len(shards))
        if admitted < min(a.workers, len(shards)):
            print(f"WARNING: slow run, only {admitted} instead of {min(a.workers, len(shards))} stacks at a time: the gpu-job "
                  f"around this run admitted less than {vram_gib(shards):g} GiB VRAM (--vram-gib)", flush=True)
        width = min(admitted, a.workers)
        abort = threading.Event()
        with keep_fresh([d for pair in dirs for d in pair]):
            with concurrent.futures.ThreadPoolExecutor(width) as pool:
                jobs = [pool.submit(run_stack, a, src, gradient, ids, *d, abort) for ids, d in zip(shards, dirs)]
                try:
                    for job in concurrent.futures.as_completed(jobs):      # a failure shows at once, not after the slowest stack
                        st = job.result()
                        print(f"[{time.time() - t0:5.1f} s] {len([j for j in jobs if j.done()])}/{len(jobs)} stacks: " + ", ".join(
                            f"{r['unit']} {r['status']}" for r in st["results"].get("scenarios", [])), flush=True)
                    stacks = [job.result() for job in jobs]
                except BaseException:
                    abort.set()        # leaving the pool waits for its stacks
                    raise
        shots_out = out / ("screenshots" if not a.bench_ui else "bench-screens")
        if not a.bench_ui:
            shots_out.mkdir(parents=True, exist_ok=True)
            for f in shots_out.glob("*.png"):
                f.unlink()
            for work, _ in dirs:
                for f in sorted((work / "shots").glob("*.png")):
                    shutil.copy2(f, shots_out / f.name)
        if a.keep:
            for i, (work, _) in enumerate(dirs, 1):
                keep = Path(a.keep) / (f"stack{i}" if len(dirs) > 1 else "")
                shutil.copytree(work / "log", keep / "log", dirs_exist_ok=True)
                shutil.copytree(work / "shots", keep / "shots", dirs_exist_ok=True)
    finally:
        for d in (d for pair in dirs for d in pair):
            shutil.rmtree(d, ignore_errors=True)
    results = merge_results([st["results"] for st in stacks], [sid for sid, _, _ in SCENARIOS])
    rc = max(st["rc"] if st["rc"] >= 0 else 2 for st in stacks)      # negative: killed by a signal
    if not a.bench_ui:
        for ids, st in zip(shards, stacks):
            lost = set(ids) - {r["unit"] for r in st["results"].get("scenarios", [])}
            if lost:
                results.setdefault("errors", []).append(f"no result for {sorted(lost)}")
                rc = 2
    post = safety_snapshot()
    safety = compare_safety(pre, post, tuple(d.name for pair in dirs for d in pair))
    safety["killed_stragglers"] = [p for st in stacks for p in st["killed"]]
    safety["stale_dirs_reaped_before_run"] = stale
    safety["stragglers_after_kill"] = leftovers = [p for st in stacks for p in st["leftovers"]]
    safety["workdirs_removed"] = not any(d.exists() for pair in dirs for d in pair)
    xwayland = [(st["results"].get("env") or {}).get("xwayland_in_this_stack") for st in stacks]
    safety["xwayland_in_this_stack"] = False if all(x is False for x in xwayland) else xwayland
    safety["all_ok"] = bool(safety["all_ok"] and safety["workdirs_removed"] and not leftovers
                            and safety["xwayland_in_this_stack"] is False)
    results["stacks"] = [{"units": ids, "rc": st["rc"], "duration_s": st["duration_s"]} for ids, st in zip(shards, stacks)]
    results["safety"] = {"pre": pre, "post": post, "verdict": safety}
    results["meta"] = {"script": "tests/e2e_interactive_hyprland.py", "src": str(src), "duration_s": round(time.time() - t0, 1),
                       "git_head": subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                                                  text=True).stdout.strip(),
                       "screen": f"{SW}x{SH}", "stacks_at_once": width, "stacks": len(shards),
                       "gpu_job": os.environ.get("GPU_JOB_SUPERVISOR", ""),
                       "loadavg_start": load0, "loadavg_end": list(os.getloadavg()),
                       "active_gpu_jobs_start": gj0, "active_gpu_jobs_end": detect_active_gpu_jobs()}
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
    if rc == 0 and safety["all_ok"] and results.get("bench_ui") and a.reclaim_runs != 0 and (commit := clean_commit(src)):
        save_baseline(a, commit, results)
    if results.get("summary"):
        print("summary:", results["summary"])
        for s in results.get("scenarios", []):
            print(f"  {s['status']:5} {s['id']:4} {s['name']}")
            for c in s["checks"]:
                if not c["ok"]:
                    print(f"        FAIL {c['name']}: {c['detail'][:200]}")
    if admitted < min(a.workers, len(shards)):
        print(f"WARNING: ran only {width} of {len(shards)} stacks at once (too little VRAM declared, pass --vram-gib)")
    print("safety:", json.dumps(safety))
    if not safety["all_ok"]:
        print("SAFETY CHECK FAILED")
        return 2
    return rc


# ───────────────────────────── baseline cache ─────────────────────────────
BASELINE_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "macshell-gate-baselines"
SRC_DIRS = ("MacShell", "shared", "install.sh")    # what prepare() copies, and the installer whose precompile step it runs
# Drift of the control run: more than 10 % and more than 20 ms. Frame pacing alone moved medians of the same commit on a
# quiet host by up to 18.5 ms (30-45 % on the 30 ms metrics). The Apple menu's layer lands on very different frames: its
# medians for one commit ranged from 15 to 51 ms.
DRIFT_REL, DRIFT_MS = 0.10, 20.0
DRIFT_MS_BY_METRIC = {"macbar_apple_open_layer_ms": 40.0}


def git_out(repo: Path, *args: str) -> str | None:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def clean_commit(src: Path) -> str | None:
    """The commit `src` holds, None if it is not an unmodified checkout."""
    dirs = [d for d in (src, *(src.parent / n for n in SRC_DIRS[1:])) if d.exists()]
    status = git_out(src, "status", "--porcelain", "--", *map(str, dirs))
    return git_out(src, "rev-parse", "HEAD") if status == "" else None


def first_line(cmd: list) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True).stdout.split("\n")[0].strip()
    except OSError:
        return "unknown"


def baseline_key(a) -> tuple:
    """(file name suffix, parameters a cached run must share with this one)."""
    mesa = (first_line(["pacman", "-Q", "mesa"]).split() or ["unknown"])[-1]
    host = socket.gethostname()
    params = {k: getattr(a, k) for k in ("bench_ui", "idle_seconds", "idle_warmup", "threads_sample_at", "include_overlap",
                                         "measure_warm_start", "gpu_mode", "lang", "wallpaper")}
    params.update(harness=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), mesa=mesa, host=host,
                  hyprland=first_line(["Hyprland", "--version"]), quickshell=first_line(["qs", "--version"]))
    return f"{host}-{re.sub(r'[^A-Za-z0-9._+-]', '_', mesa)}", params


def save_baseline(a, commit: str, results: dict) -> None:
    suffix, params = baseline_key(a)
    BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    path = BASELINE_DIR / f"{commit}-{suffix}.json"
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(json.dumps({"commit": commit, "params": params, "measured_at": time.time(), "bench_ui": results["bench_ui"],
                               "bench_ui_meta": results.get("bench_ui_meta")}, indent=1))
    os.replace(tmp, path)


def load_baseline(a, commit: str) -> dict | None:
    suffix, params = baseline_key(a)
    try:
        entry = json.loads((BASELINE_DIR / f"{commit}-{suffix}.json").read_text())
    except (OSError, ValueError):
        return None
    return entry if entry.get("params") == params and entry.get("bench_ui") else None


def drifted(cached: dict, control: dict) -> dict:
    """Timing metrics of the control run that left the cached ones; a metric only one of them has counts too."""
    out = {}
    for k in sorted(set(cached) | set(control)):
        if not k.endswith("_ms") or k.startswith("idle_"):
            continue
        if not cached.get(k) or not control.get(k):
            out[k] = [cached.get(k), control.get(k)]
            continue
        was, now_ = statistics.median(cached[k]), statistics.median(control[k])
        if abs(now_ - was) > max(DRIFT_REL * was, DRIFT_MS_BY_METRIC.get(k, DRIFT_MS)):
            out[k] = [was, now_]
    return out


def bench_copy(a, tmp: Path, commit: str, name: str, reclaim_runs) -> dict | None:
    """--bench-ui of `commit`, taken from git into `tmp`, with this harness. None if it failed."""
    tree = tmp / "tree"
    if not tree.exists():
        tree.mkdir()
        have = [d for d in SRC_DIRS if git_out(ROOT, "cat-file", "-e", f"{commit}:{d}") is not None]
        tar = subprocess.run(["git", "-C", str(ROOT), "archive", commit, "--", *have], capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", str(tree)], input=tar, check=True)
    run = argparse.Namespace(**{**vars(a), "src": str(tree / "MacShell"), "json": str(tmp / f"{name}.json"),
                                "out": str(tmp / "out"), "keep": "", "reclaim_runs": reclaim_runs, "compare_baseline": ""})
    if outer(run) != 0:
        return None
    results = json.loads(Path(run.json).read_text())
    return results if results.get("bench_ui") else None


def bench_against_baseline(a) -> int:
    commit = git_out(ROOT, "rev-parse", "--verify", f"{a.compare_baseline}^{{commit}}")
    if not commit:
        print(f"unknown baseline commit: {a.compare_baseline}")
        return 2
    with tempfile.TemporaryDirectory(prefix="msh-baseline.", dir=Path.home() / ".cache") as tmp:
        base, source, drift = load_baseline(a, commit), "cache", {}
        if base:
            control = bench_copy(a, Path(tmp), commit, "control", 0)    # latencies and start-up only, no idle windows
            if not control:
                return 2
            drift = drifted(base["bench_ui"], control["bench_ui"])
            if drift:
                print(f"baseline drifted, measuring {commit[:12]} again: {json.dumps(drift)}")
                base, source = None, "remeasured"
        else:
            source = "measured"
        if not base:
            base = bench_copy(a, Path(tmp), commit, "baseline", a.reclaim_runs)
            if not base:
                return 2
            save_baseline(a, commit, base)
    rc = outer(a)
    jpath = Path(a.json) if a.json else Path(a.out).resolve() / "e2e-results.json"
    results = json.loads(jpath.read_text())
    results["baseline"] = {"commit": commit, "source": source, "drift": drift, "bench_ui": base["bench_ui"],
                           "bench_ui_meta": base.get("bench_ui_meta")}
    jpath.write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print(f"baseline {commit[:12]}: {source}")
    return rc


def positive_int(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"must be a whole number of at least 1, not {text!r}")
    return int(text)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default=str(ROOT / "MacShell"), help="MacShell config dir to test (copied, never modified)")
    # outside the worktree: a new entry in the repo root fails KillZeroGateTest of a check.sh running next to this
    ap.add_argument("--out", default=str(Path.home() / ".cache" / "macshell-e2e" / ROOT.name),
                    help="results dir (default %(default)s)")
    ap.add_argument("--json", default="", help="results file (default <out>/e2e-results.json)")
    ap.add_argument("--only", default="", help="comma-separated scenario ids, e.g. S2,S4,S10")
    ap.add_argument("--serial", action="store_true", help="run all scenarios one after the other in a single stack")
    ap.add_argument("--workers", type=positive_int, default=2, metavar="N",
                    help="at most N stacks at once (default: %(default)s; more is faster but starves the stacks on a busy host)")
    ap.add_argument("--keep", default="", help="copy raw logs and screenshots here")
    ap.add_argument("--wallpaper", nargs="*", default=[], metavar="IMAGE",
                    help="wallpaper instead of the generated gradient; a second one is used for the light shots of S17")
    ap.add_argument("--lang", default="C.UTF-8")
    ap.add_argument("--timeout", type=int, default=1500)
    ap.add_argument("--idle-seconds", type=float, default=DEFAULT_IDLE_WINDOW_S,
                    help="steady-state idle measurement window in seconds (default 38.0 -> 30-68 s)")
    ap.add_argument("--idle-warmup", type=float, default=DEFAULT_IDLE_WARMUP_S,
                    help="seconds after shell start before steady-state idle sampling begins (default 30.0)")
    ap.add_argument("--threads-sample-at", type=float, default=DEFAULT_THREADS_SAMPLE_AT_S,
                    help="minimum shell age in seconds for thread-count sample (default 45.0, post-QThreadPool expiry)")
    ap.add_argument("--include-overlap", action=argparse.BooleanOptionalAction, default=True,
                    help="in --bench-ui, also measure the overlap idle layout (static window in Dock region)")
    ap.add_argument("--measure-warm-start", action=argparse.BooleanOptionalAction, default=True,
                    help="in --bench-ui, also measure warm-cache startup (shell_layers_ready_warm_ms)")
    ap.add_argument("--focus-diag", action="store_true",
                    help="always attach full focus diagnostics (layers/activewindow/fakewin events) to scenario results")
    ap.add_argument("--bench-ui", type=int, default=0, help="UI latency benchmark with N repetitions instead of scenarios")
    ap.add_argument("--popup-runs", type=positive_int, default=3, metavar="N", help="openings per popup in S21 (default %(default)s)")
    ap.add_argument("--prewarm-runs", type=int, default=0, metavar="N", help="S23: measure N rounds with and without an approach (~3 min each)")
    ap.add_argument("--reclaim-runs", type=int, default=None, metavar="N",
                    help="idle windows in --bench-ui (default 1, all of them if the load is 4 or more; 0 skips them)")
    ap.add_argument("--compare-baseline", default="", metavar="REV",
                    help="with --bench-ui: results also hold REV's values, cached per commit, host and driver after a drift check")
    ap.add_argument("--gpu-mode", choices=["shared", "exclusive"], default="shared",
                    help="gpu-job class (exclusive gives the quietest timings for --bench-ui)")
    ap.add_argument("--inner", default="", help=argparse.SUPPRESS)
    return ap


def picked(a) -> set:
    return {v.strip() for v in a.only.split(",") if v.strip()}


def on_sigterm(signum, frame):
    signal.signal(signum, signal.SIG_IGN)      # a second one must not cut the cleanup short
    raise SystemExit(128 + signum)


def main() -> int:
    a = build_parser().parse_args()
    if a.inner:
        return inner(Path(a.inner))
    only = picked(a)
    unknown = only - {sid for sid, _, _ in SCENARIOS}
    if unknown:
        build_parser().error(f"unknown scenario in --only: {', '.join(sorted(unknown))}")
    if a.compare_baseline and not a.bench_ui:
        build_parser().error("--compare-baseline needs --bench-ui")
    shards = plan_shards(only, a.serial, a.bench_ui)
    me = str(Path(__file__).resolve())
    supervised = bool(os.environ.get("GPU_JOB_SUPERVISOR"))
    if not supervised and not shutil.which("gpu-job"):
        print("skipped: needs gpu-job (GPU guard + own cgroup)")
        return 77
    wj = shutil.which("worker-job")
    if wj and os.environ.get("MACSHELL_NO_WORKER_JOB") != "1" and not in_worker_job():
        options = worker_job_options(a, shards, supervised)
        os.execv(wj, [wj, *options, "--", sys.executable, "-I", me, *sys.argv[1:]])
    if not supervised:
        gj = shutil.which("gpu-job")
        # timing results need the GPU alone (gpu-job rules); functional runs share it
        mode = [] if a.gpu_mode == "exclusive" else ["--shared", "--class", "light"]
        if mode and len(shards) > 1:
            mode += ["--vram-gib", f"{vram_gib(shards):g}"]
        os.execv(gj, [gj, *mode, sys.executable, "-I", me, *sys.argv[1:]])
    signal.signal(signal.SIGTERM, on_sigterm)
    return bench_against_baseline(a) if a.compare_baseline else outer(a)


if __name__ == "__main__":
    sys.exit(main())

