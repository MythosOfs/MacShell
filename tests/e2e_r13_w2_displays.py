#!/usr/bin/env python3
"""Displays and Focus settings in the isolated stack of e2e_interactive_hyprland.py (same options, own scenarios).

    python3 -I tests/e2e_r13_w2_displays.py --out <dir> [--only D1,D2] [--src <other MacShell dir>]
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True        # no __pycache__ in tests/ (repo invariant)
_spec = importlib.util.spec_from_file_location("e2e_interactive_hyprland", Path(__file__).resolve().parent / "e2e_interactive_hyprland.py")
H = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = H
_spec.loader.exec_module(H)
H.__file__ = __file__            # the harness starts itself again inside the private stack: with these scenarios

ON = {"mode": "2560x1440@60.00", "position": "0x0", "scale": 1, "transform": 0, "enabled": True, "vrr": 0}
OFF = dict(ON, enabled=False)


def config(name: str) -> Path:
    return Path(os.environ["XDG_CONFIG_HOME"]) / name


def restart(ctx, displays: dict | None = None) -> None:
    ctx.stop_shell()
    if displays is not None:
        config("macshell").mkdir(parents=True, exist_ok=True)
        config("macshell/displays.json").write_text(json.dumps({"primary": "DP-1", "modes": {}, "profiles": [], "activeProfile": "", **displays}))
    ctx.start_shell()


def monitors(ctx) -> dict:
    return {m["name"]: m for m in ctx.hypr("j/monitors all") or []}


def active(ctx) -> list:
    return sorted(n for n, m in monitors(ctx).items() if not m["disabled"] and n != "FALLBACK")


def open_pane(ctx, pane: str) -> dict:
    ctx.ipc("settings", "pane", pane)
    surf, _ = ctx.wait(lambda: H.settings_surface(ctx), 6.0, 0.05)
    assert surf, "Settings did not open"
    time.sleep(1.5)
    surf = H.settings_surface(ctx)
    ctx.wait_settle(box(surf), 4.0, 0.1)
    return surf


def box(surf: dict) -> tuple:
    return surf["x"], surf["y"], surf["w"], surf["h"]


def d1_last_display(ctx, sc):
    restart(ctx, {"modes": {"DP-1": OFF}})
    time.sleep(4)
    sc.check("the only display is on after the start", "DP-1" in active(ctx), active(ctx))
    ctx.ipc("settings", "pane", "displays")
    time.sleep(5)
    sc.check("and stays on with the Displays page open", "DP-1" in active(ctx), active(ctx))
    if "DP-1" in active(ctx):
        sc.shot("displays", box(open_pane(ctx, "displays")))


def d2_restart(ctx, sc):
    restart(ctx, {"modes": {"DP-1": dict(ON, scale=1.25)}})
    ok, ms = ctx.wait(lambda: abs(monitors(ctx)["DP-1"]["scale"] - 1.25) < 0.01, 6, 0.05)
    sc.lat("saved_scale_applied", ms)
    sc.check("saved scale 1.25 applies after a restart without opening Displays", ok, monitors(ctx)["DP-1"]["scale"])


def d3_unplug(ctx, sc):
    subprocess.run(["hyprctl", "output", "create", "headless", "DP-2"], capture_output=True, timeout=10)
    ctx.wait(lambda: "DP-2" in active(ctx), 5, 0.05)
    restart(ctx, {"modes": {"DP-1": ON, "DP-2": dict(OFF, position="2560x0"), "WAYLAND-1": OFF}})
    ctx.ipc("settings", "pane", "displays")              # loads the display code in versions that do it only here
    ok, _ = ctx.wait(lambda: active(ctx) == ["DP-1"], 6, 0.05)
    sc.check("start: DP-1 on, DP-2 off as saved", ok, active(ctx))
    subprocess.run(["hyprctl", "output", "remove", "DP-1"], capture_output=True, timeout=10)
    ok, ms = ctx.wait(lambda: "DP-1" not in monitors(ctx) and active(ctx), 8, 0.05)
    sc.lat("display_back_after_unplug", ms)
    sc.check("DP-1 pulled: a remaining display comes on", ok, {n: m["disabled"] for n, m in monitors(ctx).items()})
    subprocess.run(["hyprctl", "output", "create", "headless", "DP-1"], capture_output=True, timeout=10)
    ok, _ = ctx.wait(lambda: active(ctx) == ["DP-1"], 8, 0.05)
    sc.check("DP-1 plugged in again: the saved arrangement is back", ok, active(ctx))
    sc.check("the shell survived", ctx.qs_alive())


def replace_text(ctx, surf, x, y, text) -> None:
    ctx.inp.click(surf["x"] + x, surf["y"] + y)
    ctx.inp.key("ctrl+a")
    ctx.inp.type(text)
    time.sleep(0.3)


def d4_focus(ctx, sc):
    settings = config("macbar/settings.json")

    def profile(pid) -> dict:
        try:
            return next((p for p in json.loads(settings.read_text()).get("focusProfiles") or [] if p["id"] == pid), {})
        except ValueError:
            return {}                                       # caught in the middle of a write

    surf = open_pane(ctx, "focus")
    click = lambda x, y: ctx.inp.click(surf["x"] + x, surf["y"] + y)
    work = profile("work").get("allowApps")
    replace_text(ctx, surf, 650, 564, "firefox, foot")
    click(665, 295)                                         # Configure "Work" while the text is still open
    ok, _ = ctx.wait(lambda: profile("dnd").get("allowApps") == ["firefox", "foot"], 4, 0.05)
    time.sleep(1)
    sc.check("the open text is saved in the profile it was typed in", ok, profile("dnd"))
    sc.check("the other profile keeps its apps", profile("work").get("allowApps") in (work, ["slack", "teams", "mail", "calendar", "thunderbird"]), profile("work"))
    click(665, 242)                                         # back to Do Not Disturb
    time.sleep(0.5)
    replace_text(ctx, surf, 650, 564, "kitty")
    click(740, 677)                                         # Schedule on: rebuilds the fields
    ok, _ = ctx.wait(lambda: profile("dnd").get("schedule", {}).get("enabled") and profile("dnd").get("allowApps") == ["kitty"], 4, 0.05)
    sc.check("a switch keeps the open text", ok, profile("dnd"))
    time.sleep(0.5)
    sc.shot("focus-schedule", box(surf))
    replace_text(ctx, surf, 650, 738, "99:99")
    ctx.inp.key("Return")
    time.sleep(0.8)
    sc.shot("focus-invalid-time", box(surf))
    end = profile("dnd").get("schedule", {}).get("end", "")
    replace_text(ctx, surf, 650, 738, end)
    ctx.inp.key("Return")
    ok, _ = ctx.wait(lambda: end and profile("dnd").get("schedule", {}).get("start") == end, 4, 0.05)
    sc.check("start = end is saved", ok, profile("dnd"))
    time.sleep(0.5)
    sc.shot("focus-start-is-end", box(surf))
    replace_text(ctx, surf, 650, 564, "mpv")
    ctx.ipc("settings", "pane", "displays")                 # leaves the page
    ok, _ = ctx.wait(lambda: profile("dnd").get("allowApps") == ["mpv"], 4, 0.05)
    sc.check("leaving the page saves the open text", ok, profile("dnd"))


def d5_draft(ctx, sc):
    subprocess.run(["hyprctl", "output", "create", "headless", "DP-2"], capture_output=True, timeout=10)
    ctx.wait(lambda: "DP-2" in active(ctx), 5, 0.05)
    restart(ctx, {"modes": {"DP-1": ON, "DP-2": dict(ON, mode="1920x1080@60.00", position="2200x0"), "WAYLAND-1": OFF}})
    time.sleep(2)
    saved = lambda: json.loads(config("macshell/displays.json").read_text()).get("profiles") or []
    move = ctx.inp.move                                     # the virtual pointer spans both outputs (2200 + 1920 px)
    ctx.inp.move = lambda x, y: move(x * 2560 / 4120, y)
    surf = open_pane(ctx, "displays")
    sc.shot("displays-overlap-top", box(surf))
    replace_text(ctx, surf, 609, 436, "Desk")
    ctx.inp.click(surf["x"] + 735, surf["y"] + 436)
    ok, _ = ctx.wait(lambda: [p["name"] for p in saved()] == ["Desk"], 4, 0.05)
    sc.check("Save stores a profile under the typed name", ok, saved())
    ctx.inp.move(surf["x"] + 400, surf["y"] + 600)
    ctx.inp.cmd("scrollpx 1500")
    time.sleep(1)
    sc.shot("displays-overlap", box(surf))
    ctx.inp.click(surf["x"] + 405, surf["y"] + 457)         # Re-arrange in a row
    time.sleep(1)
    sc.shot("displays-rearranged", box(surf))
    ctx.inp.move(surf["x"] + 400, surf["y"] + 600)
    ctx.inp.cmd("scrollpx -1500")
    time.sleep(1)
    replace_text(ctx, surf, 609, 440, "Row")
    sc.shot("displays-draft-top", box(surf))
    ctx.inp.click(surf["x"] + 735, surf["y"] + 440)
    ctx.wait(lambda: len(saved()) == 2, 4, 0.05)
    row = next((p["monitors"]["DP-2"]["position"] for p in saved() if p["name"] == "Row"), "")
    sc.check("Save stores the draft on the canvas, not the live overlap", row not in ("", "2200x0"), saved())


H.SCENARIOS = [
    ("D1", "The last display is never switched off", d1_last_display),
    ("D2", "Saved displays apply after a restart", d2_restart),
    ("D3", "Unplugging the only active display", d3_unplug),
    ("D4", "Focus: typed text survives", d4_focus),
    ("D5", "Displays: draft, overlap, profile", d5_draft),
]
H.SHARDS = [[sid] for sid, _, _ in H.SCENARIOS]
H.PARTS = {}
_options = H.worker_job_options
H.worker_job_options = lambda *a: [*_options(*a), "--run-timeout", "600"]

if __name__ == "__main__":
    sys.exit(H.main())
