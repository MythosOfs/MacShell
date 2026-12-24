#!/usr/bin/env python3
"""System Settings in the private headless stack of e2e_interactive_hyprland.py: Wi-Fi password, Lock Screen Now, Empty Trash,
NTP, cursor theme, keyboard layout, Deutsch, narrow window, plus screenshots (dark, light, narrow).

  python3 -I tests/e2e_r13_w2_a.py --out DIR [--src CHECKOUT/MacShell] [--only V1,V2]
"""
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.dont_write_bytecode = True      # test_repo_invariants allows no __pycache__ in tests/
spec = importlib.util.spec_from_file_location("e2e_central", HERE.parent / "e2e_interactive_hyprland.py")
e2e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2e)
e2e.__file__ = str(HERE)            # the stack re-runs this file, not the central one

NMCLI_JOIN = r"""case "$*" in
*"--ask dev wifi connect"*) IFS= read -r pw; printf 'JOIN %s|%s\n' "$*" "$pw" >> "$MSH_E2E_W/log/join.log"; sleep 2
  [ "$pw" = "right pass" ] && exit 0; echo "Error: Connection activation failed: Secrets were required, but not provided." >&2; exit 4 ;;
esac
"""
TIMEDATECTL = r"""#!/bin/sh
echo "timedatectl $*" >> "$MSH_E2E_W/log/time.log"
f="$MSH_E2E_W/ntp-state"; [ -f "$f" ] || echo active > "$f"
case "$1" in
status) printf '                Time zone: Europe/Berlin (CET, +0100)\n              NTP service: %s\n' "$(cat "$f")" ;;
set-ntp) [ -f "$MSH_E2E_W/ntp-deny" ] && { echo "Failed to set ntp: Access denied" >&2; exit 1; }
  sleep 0.5; if [ "$2" = true ]; then s=active; else s=inactive; fi; (sleep 0.1; echo $s > "$f") & ;;
esac
"""
central_stubs = e2e.write_stubs


def write_stubs(work: Path, cgroup: str) -> None:
    central_stubs(work, cgroup)
    s = work / "stubs"
    nmcli = (s / "nmcli").read_text().split("\n", 1)
    (s / "nmcli").write_text(nmcli[0] + "\n" + NMCLI_JOIN + nmcli[1])
    (s / "timedatectl").write_text(TIMEDATECTL)
    (s / "gsettings").write_text("#!/bin/sh\ncase \"$*\" in *cursor-theme*) echo \"'E2E Theme'\" ;; esac\nexit 0\n")
    (s / "hyprctl").write_text('#!/bin/sh\necho "hyprctl $*" >> "$MSH_E2E_W/log/hyprctl.log"\nexec /usr/bin/hyprctl "$@"\n')
    (s / "ktrash6").write_text('#!/bin/sh\necho "ktrash6 $*" >> "$MSH_E2E_W/log/trash.log"\n')
    for name in ("timedatectl", "gsettings", "hyprctl", "ktrash6"):
        (s / name).chmod(0o755)
    lock = work / "home/.config/quickshell/MacLock/lock-via-ipc.sh"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text('#!/bin/sh\necho locked >> "$MSH_E2E_W/log/lock.log"\n')
    # no NetworkManager on the private D-Bus: Wi-Fi counts as switched on
    bar = work / "home/.config/quickshell/MacShell/MacBar.qml"
    qml = bar.read_text()
    assert "wifiActual: Networking.wifiEnabled" in qml
    bar.write_text(qml.replace("wifiActual: Networking.wifiEnabled", "wifiActual: true"))


e2e.write_stubs = write_stubs

PANES = ["general", "wifi", "lockscreen", "storage", "privacy", "datetime", "accessibility", "keyboard", "wallpaper",
         "menubar", "sharing"]


def open_pane(ctx, pane: str) -> dict:
    ctx.ipc("settings", "pane", pane)
    ctx.wait(lambda: e2e.settings_surface(ctx), 8, 0.1)
    time.sleep(1.2)
    return e2e.settings_surface(ctx)


def region(s: dict) -> tuple:
    return s["x"], s["y"], s["w"], s["h"]


def log(ctx, name: str) -> str:
    p = ctx.L / name
    return p.read_text() if p.exists() else ""


def v1_views(ctx, sc):
    for mode in ("dark", "light"):
        old = e2e.set_appearance(mode == "dark")
        try:
            sc.check(f"shell up ({mode})", e2e.reload_shell_config(ctx))
            for pane in PANES:
                sc.shot(f"{mode}-{pane}", region(open_pane(ctx, pane)))
        finally:
            e2e.restore_appearance(old)
    # the narrowest window the edge handles allow, on the pages with the widest rows
    s = open_pane(ctx, "lockscreen")
    ctx.inp.move(s["x"] + s["w"] - 1, s["y"] + s["h"] // 2)
    ctx.inp.cmd("down l")
    ctx.inp.move(s["x"] + s["w"] - 200, s["y"] + s["h"] // 2)
    ctx.inp.move(s["x"] + 300, s["y"] + s["h"] // 2)
    ctx.inp.cmd("up l")
    time.sleep(1)
    width = e2e.settings_surface(ctx)["w"]
    sc.check("the window cannot get narrower than its rows", width == 700, width)
    for pane in ("lockscreen", "general", "wallpaper", "menubar", "appearance", "wifi"):
        sc.shot(f"narrow-{pane}", region(open_pane(ctx, pane)))


def v2_actions(ctx, sc):
    """Click positions are offsets from the corner of the 800x880 window."""
    s = open_pane(ctx, "storage")

    def click(x, y, pause=0.4):
        ctx.inp.click(s["x"] + x, s["y"] + y)
        time.sleep(pause)

    def shot(name):
        sc.shot(name, region(s))

    def waits(fn, timeout=6.0) -> bool:
        return bool(ctx.wait(fn, timeout, 0.05)[0])

    # Empty Trash: the first click only arms the button, the arming expires
    click(711, 383, 0)
    click(711, 383)
    shot("trash-armed")
    sc.check("a double click on Empty Trash deletes nothing", log(ctx, "trash.log") == "", log(ctx, "trash.log"))
    time.sleep(4.5)
    click(711, 383, 1)
    sc.check("the confirmation expires", log(ctx, "trash.log") == "", log(ctx, "trash.log"))
    click(711, 383)
    sc.check("the second click empties the trash", waits(lambda: "ktrash6" in log(ctx, "trash.log")))

    # NTP: the switch follows the service, a refusal is shown and leaves the switch on
    s = open_pane(ctx, "datetime")
    state = ctx.W / "ntp-state"
    sets = lambda: log(ctx, "time.log").count("set-ntp")

    def shows_on() -> bool:
        r, g, b = ctx.grab((s["x"] + 723, s["y"] + 132, 1, 1)).convert("RGB").getpixel((0, 0))
        return g > r + 60

    sc.check("the switch starts on", shows_on())
    click(740, 132)
    sc.check("NTP switches off", waits(lambda: state.read_text().strip() == "inactive"), log(ctx, "time.log")[-200:])
    time.sleep(2)
    sc.check("the switch shows off once the service stopped", not shows_on())
    click(740, 132, 3)
    sc.check("NTP switches back on", state.read_text().strip() == "active" and shows_on())
    text = (s["x"] + 270, s["y"] + 114, 420, 45)      # the row without its switch
    plain = ctx.grab(text).tobytes()
    (ctx.W / "ntp-deny").write_text("1")
    n = sets()
    click(740, 132, 2.5)
    shot("ntp-denied")
    sc.check("a refused change reaches timedatectl once", sets() == n + 1, sets() - n)
    sc.check("a refused change is explained in the row", ctx.grab(text).tobytes() != plain)

    # Cursor size keeps the theme
    s = open_pane(ctx, "accessibility")
    click(680, 361, 1)
    cur = [ln for ln in log(ctx, "hyprctl.log").splitlines() if "setcursor" in ln]
    sc.check("cursor size keeps the cursor theme", bool(cur) and all("setcursor E2E Theme " in ln for ln in cur), cur[-2:])

    # Wi-Fi password in the page itself
    s = open_pane(ctx, "wifi")
    time.sleep(2)
    joins = lambda: log(ctx, "join.log").splitlines()
    below = (s["x"] + 260, s["y"] + 322, 300, 60)      # left of the pointer
    calm = ctx.grab(below).tobytes()
    click(731, 294)
    sc.check("Join… keeps System Settings open", e2e.settings_surface(ctx) is not None)
    ctx.inp.type("wrong")
    shot("wifi-password")
    ctx.inp.key("Escape")
    time.sleep(0.5)
    sc.check("Escape cancels only the password", not joins() and e2e.settings_surface(ctx) is not None, joins())
    click(731, 294)
    ctx.inp.type("wrong")
    ctx.inp.key("Return")
    sc.check("Return sends the typed password", waits(lambda: len(joins()) == 1 and joins()[0].endswith("connect Nachbar|wrong")), joins())
    shot("wifi-connecting")
    time.sleep(3)
    shot("wifi-refused")
    sc.check("a refused password is reported in the page", ctx.grab(below).tobytes() != calm)
    click(731, 294)
    ctx.inp.type("right pass")
    click(738, 294)
    sc.check("the Join button sends the password", waits(lambda: len(joins()) == 2 and joins()[1].endswith("connect Nachbar|right pass")), joins())
    time.sleep(4)
    sc.check("the error is gone after joining", ctx.grab(below).tobytes() == calm)

    # Lock Screen Now, at the end of the page
    s = open_pane(ctx, "lockscreen")
    ctx.inp.move(s["x"] + 520, s["y"] + 700)
    ctx.inp.cmd("scroll 100")
    time.sleep(2)
    shot("lockscreen-end")
    click(411, 837)
    sc.check("Lock Screen Now runs the lock helper", waits(lambda: "locked" in log(ctx, "lock.log")))


e2e.SCENARIOS = [("V1", "Settings views", v1_views), ("V2", "Settings actions", v2_actions)]
e2e.SHARDS = [["V1"], ["V2"]]
e2e.PARTS = {}

if __name__ == "__main__":
    sys.exit(e2e.main())
