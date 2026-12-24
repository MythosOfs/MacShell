#!/usr/bin/env python3
"""Item 882 (R13 W2 C, Dock) end to end in the private headless stacks of e2e_interactive_hyprland.py:
  C1 folder stack: a new view applies at once, the stack counts what it leaves out, a foreign .desktop asks first
  C2 Settings: a wrong tint code is put back and the field still follows the colour swatches
  C3 Settings: with two monitors "Show Dock on" offers both by name, and the Dock moves to the picked one
  python3 -I tests/e2e_r13_w2_c.py --out <dir> [--src <MacShell dir>]
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # the repo allows no __pycache__ (test_repo_invariants)
spec = importlib.util.spec_from_file_location("e2e", Path(__file__).resolve().parent / "e2e_interactive_hyprland.py")
e2e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2e)
e2e.__file__ = __file__             # the harness starts itself again by this path

FOLDER = (1677, 1400)               # the Downloads folder in the Dock, second from the right
STACK = (1300, 640, 900, 800)
MENU = (1590, 1150, 180, 170)
MENU_VIEW = {"grid": (1650, 1193), "list": (1650, 1215)}
harness_prepare = e2e.prepare


def prepare(work, *rest):
    out = harness_prepare(work, *rest)
    downloads = work / "home/Downloads"
    downloads.mkdir()
    names = [f"file {i:02}.txt" for i in range(39)] + ["evil.desktop"] + [f".hidden{i}" for i in range(10)]
    for i, name in enumerate(names):
        f = downloads / name
        f.write_text(f"[Desktop Entry]\nType=Application\nName=Evil\nExec=touch {work}/evil-ran\n" if name == "evil.desktop" else "x")
        os.utime(f, (1_700_000_000 + i, 1_700_000_000 + i))
    cfg = work / "home/.config/macdock/settings.json"
    cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), hideMode="never", iconTint=True)) + "\n")
    stub = work / "stubs/zenity"            # the "Run untrusted file?" question, answered with No
    stub.write_text(f'#!/bin/sh\nprintf "zenity %s\\n" "$1" >> "{work}/log/stubs.log"\nexit 1\n')
    stub.chmod(0o755)
    return out


def dock_config() -> dict:
    return json.loads((Path(os.environ["XDG_CONFIG_HOME"]) / "macdock/settings.json").read_text())


def stubs(ctx) -> list:
    return (ctx.L / "stubs.log").read_text().splitlines()


def open_stack(ctx):
    ctx.move_neutral()
    time.sleep(0.6)
    ctx.inp.click(*FOLDER)
    time.sleep(1.0)
    return ctx.grab(STACK)


def pick_view(ctx, view):
    ctx.inp.key("Escape")
    ctx.move_neutral()
    time.sleep(0.6)
    ctx.inp.move(*FOLDER)
    time.sleep(0.6)
    idle = ctx.grab(MENU)
    ctx.inp.click(*FOLDER, "r")
    ctx.wait_change(MENU, idle, 4.0, 4000)      # the first menu loads its file
    ctx.wait_settle(MENU, 2.0)
    # The icons grow once the pointer enters the menu, and the menu rises with them: point first, then click.
    ctx.inp.move(*MENU_VIEW[view])
    time.sleep(0.2)
    ctx.wait_settle(MENU, 2.0)
    ctx.inp.click(*MENU_VIEW[view])
    return ctx.wait(lambda: (dock_config().get("dockFolders") or [{}])[0].get("view") == view, 3.0, 0.05)[0]


def panel_dark(ctx, box) -> float:
    """Share of the dark panel surface in `box`; the fan has no panel, so the desktop shows there."""
    import numpy as np
    return float((np.asarray(ctx.grab(box), dtype=int).max(axis=2) < 70).mean())


def c1_folder_stack(ctx, sc):
    open_stack(ctx)
    sc.shot("fan", STACK)
    gap = (1510, 1040, 30, 300)             # inside the grid panel, left of the fan's names
    sc.check("the fan has no panel", panel_dark(ctx, gap) < 0.2, panel_dark(ctx, gap))
    sc.check("'View as Grid' is saved", pick_view(ctx, "grid"))
    open_stack(ctx)
    sc.shot("grid", STACK)
    sc.check("the next click shows the grid, without another change in the Dock", panel_dark(ctx, gap) > 0.8, panel_dark(ctx, gap))
    sc.check("'View as List' is saved", pick_view(ctx, "list"))
    open_stack(ctx)
    sc.shot("list", STACK)
    # the list panel is 272 px wide, the grid 356 px: the strip left of the list is free again
    sc.check("the next click shows the list", panel_dark(ctx, gap) < 0.5 and panel_dark(ctx, (1560, 1040, 230, 300)) > 0.6,
             [panel_dark(ctx, gap), panel_dark(ctx, (1560, 1040, 230, 300))])

    pick_view(ctx, "grid")
    open_stack(ctx)
    mark = len(stubs(ctx))
    ctx.inp.click(1550, 1090)               # evil.desktop, the newest entry
    ctx.wait(lambda: len(stubs(ctx)) > mark, 3.0, 0.05)
    time.sleep(0.5)
    new = stubs(ctx)[mark:]
    sc.check("a .desktop from Downloads asks before it runs", any(s.startswith("zenity") for s in new), new)
    sc.check("after No nothing opens or runs it", not any(s.startswith("xdg-open") for s in new) and not (ctx.W / "evil-ran").exists(), new)


def open_dock_pane(ctx):
    ctx.ipc("settings", "open")
    ctx.wait(lambda: e2e.settings_surface(ctx), 6.0, 0.05)
    time.sleep(1.0)
    ctx.ipc("settings", "pane", "dock")
    time.sleep(1.2)
    s = e2e.settings_surface(ctx)
    return s["x"], s["y"], s["w"], s["h"]


def c2_tint_field(ctx, sc):
    x, y, w, h = open_dock_pane(ctx)
    field, box = (x + 716, y + 507), (x + 690, y + 495, 62, 24)
    swatch = {"red": (x + 505, y + 505), "green": (x + 577, y + 505)}
    row = (x + 260, y + 430, 520, 120)

    def pick(name):
        before = dock_config().get("iconTintColor")
        ctx.inp.click(*swatch[name])
        ctx.wait(lambda: dock_config().get("iconTintColor") != before, 3.0, 0.05)
        ctx.move_neutral()
        time.sleep(0.3)
        return dock_config().get("iconTintColor"), ctx.grab(box)

    red, red_img = pick("red")
    green, green_img = pick("green")
    sc.check("the swatches change the colour and the field", red != green and ctx.diff(red_img, green_img) > 10, [red, green])
    pick("red")
    ctx.inp.click(*field)
    ctx.inp.key("ctrl+a")
    ctx.inp.type("#12")
    ctx.move_neutral()
    time.sleep(0.3)
    typed = ctx.grab(box)
    sc.shot("wrong-code", row)
    sc.check("a wrong code can be typed", ctx.diff(red_img, typed) > 10, ctx.diff(red_img, typed))
    # Qt sends editingFinished only for acceptable input on Return or on focus loss: click the search field
    ctx.inp.click(x + 100, y + 72)
    ctx.move_neutral()
    time.sleep(0.4)
    back = ctx.grab(box)
    sc.shot("restored", row)
    sc.check("the wrong code is put back", ctx.diff(red_img, back) < 10 and dock_config()["iconTintColor"] == red, ctx.diff(red_img, back))
    now, img = pick("green")
    sc.shot("after-swatch", row)
    sc.check("the field follows the next swatch", now == green and ctx.diff(green_img, img) < 10, [now, ctx.diff(green_img, img)])


def c3_two_monitors(ctx, sc):
    subprocess.run(["hyprctl", "output", "create", "headless", "DP-2"], capture_output=True, timeout=10)
    ctx.wait(lambda: len(ctx.hypr("j/monitors")) == 2, 5.0, 0.05)
    time.sleep(1.5)
    # the virtual pointer spans the whole layout, which is wider now
    layout = max(m["x"] + m["width"] / m["scale"] for m in ctx.hypr("j/monitors"))
    at = lambda px, py: (round(px * e2e.SW / layout), py)
    x, y, w, h = open_dock_pane(ctx)
    ctx.inp.move(*at(x + 260, y + 300))
    for px in (100, 60, 60):
        ctx.inp.cmd(f"scrollpx {px}")
        time.sleep(0.9)
    sc.shot("choices", (x, y, w, h))
    docks = lambda: sorted(layer["monitor"] for layer in ctx.layers() if layer["namespace"] == "macdock")
    sc.check("the Dock starts on both monitors", docks() == ["DP-1", "DP-2"], docks())
    for name, px in (("DP-2", 513), ("DP-1", 473)):
        ctx.inp.click(*at(x + px, y + 458))
        ok = ctx.wait(lambda: dock_config().get("monitor") == name and docks() == [name], 4.0, 0.05)[0]
        time.sleep(0.4)
        sc.shot(f"picked-{name}", (x, y, w, h))
        sc.check(f"picking {name} saves it and moves the Dock there", ok, [dock_config().get("monitor"), docks()])


e2e.prepare = prepare
e2e.PARTS = {}
e2e.SCENARIOS = [("C1", "Folder stack: view, count, foreign launcher", c1_folder_stack),
                 ("C2", "Icon tint field after a wrong code", c2_tint_field),
                 ("C3", "Show Dock on with two monitors", c3_two_monitors)]
e2e.SHARDS = [["C1"], ["C2"], ["C3"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
