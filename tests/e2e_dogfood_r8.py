#!/usr/bin/env python3
"""Headless-Hyprland checks for the menu-bar popovers (dogfooding round 8):
  R1 System Monitor: a click on its own surface keeps it open, and it hangs under the middle of its bar item
  R2 System Monitor: the bar item stays reachable with every value switched off
  R3 Calendar: a click on a day keeps it open
  R4 Status-item menu: rows without an icon show only their text, icons and check marks stay
  R5 System Monitor and Input Source popovers stay on screen with a small UI scale
  python3 -I tests/e2e_dogfood_r8.py --out <dir> [--src <MacShell dir>]
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("dog", HERE / "e2e_dogfood_fixes.py")
dog = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = dog
spec.loader.exec_module(dog)
e2e = dog.e2e
e2e.__file__ = __file__

SW, SH = e2e.SW, e2e.SH
RIGHT = (SW - 1000, 0, 1000, 800)


def configure(ctx, dark: bool, widgets: list, **settings) -> int:
    """Restarts the shell with these bar widgets and settings; returns the bar height."""
    e2e.set_appearance(dark)
    cfg = dog.cfg_file("macbar/settings.json")
    cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), barWidgets=["appleMenu", *widgets],
                              txEnabled=False, showSearch=False, **settings)) + "\n")
    e2e.reload_shell_config(ctx)
    ctx.move_neutral()
    e2e.steady(ctx, (0, 0, SW, 28))
    return ctx.bar_h()


def right_items(ctx) -> list:
    return [c for c in e2e.bar_items(ctx) if c[0] > SW // 2]


def sysmon_item(ctx, dark: bool, **settings) -> tuple:
    """Shows the System Monitor item left of the clock; returns the bar height and the item's clusters."""
    configure(ctx, dark, ["clock"])
    clock = right_items(ctx)[0][0]
    bar_h = configure(ctx, dark, ["cpuRam", "clock"], **settings)
    return bar_h, [c for c in right_items(ctx) if c[1] < clock - 6]


def open_at(ctx, x: int, bar_h: int, button: str = "l"):
    """Clicks the bar at x; returns the box [x0, y0, x1, y1, n] of what opened below the bar, or None."""
    below = (RIGHT[0], bar_h + 2, RIGHT[2], RIGHT[3])
    base = ctx.grab(below)
    ctx.inp.click(x, bar_h // 2, button)
    ctx.wait(ctx.menu_open, 3.0, 0.02)
    ctx.inp.move(x, bar_h // 2 + 1)
    return e2e.diff_bbox(base, e2e.steady(ctx, below), offset=below[:2], thr=8)


def stays_open(ctx, x: int, y: int) -> bool:
    ctx.inp.click(x, y)
    return not ctx.wait(lambda: not ctx.menu_open(), 1.5, 0.05)[0]


def close(ctx):
    ctx.inp.key("Escape")
    ctx.wait(lambda: not ctx.menu_open(), 3.0, 0.02)
    ctx.move_neutral()


def themes(fn):
    def run(ctx, sc):
        for mode in ("dark", "light"):
            fn(ctx, sc, mode)
    return run


def r1_sysmon_popover(ctx, sc, mode):
    bar_h, items = sysmon_item(ctx, mode == "dark", showGpu=False)
    if not sc.check(f"the item is in the bar ({mode})", bool(items), right_items(ctx)):
        return
    mid = (items[0][0] + items[-1][1]) / 2
    box = open_at(ctx, int(mid), bar_h)
    sc.shot(f"sysmon-{mode}", RIGHT)
    if not sc.check(f"the System Monitor popover opens ({mode})", box is not None and box[3] - box[1] > 200, box):
        return
    off = (box[0] + box[2]) / 2 - mid
    sc.check(f"it hangs under the middle of its bar item ({mode})", abs(off) <= 5, f"off by {off} px")
    held = stays_open(ctx, (box[0] + box[2]) // 2 + 20, box[1] + 24)
    e2e.steady(ctx, RIGHT, timeout=2)
    sc.shot(f"sysmon-clicked-{mode}", RIGHT)
    sc.check(f"a click on its own surface keeps it open ({mode})", held)
    close(ctx)


def r2_sysmon_all_off(ctx, sc, mode):
    off = dict.fromkeys(("showCpu", "showRam", "showGpu", "showDisk", "showTemp", "showNet"), False)
    bar_h, items = sysmon_item(ctx, mode == "dark", **off)
    sc.shot(f"bar-all-off-{mode}", (SW - 400, 0, 400, 40))
    if sc.check(f"the item keeps a symbol with every value off ({mode})", len(items) == 1, items):
        sc.check(f"the symbol opens the popover ({mode})", open_at(ctx, sum(items[0]) // 2, bar_h) is not None)
        close(ctx)


def r3_calendar(ctx, sc, mode):
    bar_h = configure(ctx, mode == "dark", ["clock"])
    box = open_at(ctx, sum(right_items(ctx)[-1]) // 2, bar_h, "r")
    sc.shot(f"calendar-{mode}", RIGHT)
    if not sc.check(f"the calendar opens ({mode})", box is not None and box[3] - box[1] > 200, box):
        return
    held = stays_open(ctx, (box[0] + box[2]) // 2, box[3] - 90)
    e2e.steady(ctx, RIGHT, timeout=2)
    sc.shot(f"calendar-clicked-{mode}", RIGHT)
    sc.check(f"a click on a day keeps the calendar open ({mode})", held)
    close(ctx)


def r4_tray_menu(ctx, sc, mode):
    import numpy as np
    bar_h = configure(ctx, mode == "dark", ["clock"])
    for kind in ("plain", "lead"):
        strip = (SW - 600, 0, right_items(ctx)[0][0] - 4 - (SW - 600), bar_h)      # left of the clock
        idle = ctx.grab(strip)
        log = ctx.L / f"tray-{kind}-{mode}.log"
        with open(log, "w") as out:
            mock = subprocess.Popen([sys.executable, "-I", str(HERE / "e2e/mock_tray_menu.py"), kind], stdout=out, stderr=subprocess.STDOUT)
        ctx.children.append(mock)
        try:
            shown, _ = ctx.wait(lambda: e2e.diff_bbox(idle, ctx.grab(strip), offset=strip[:2]), 8.0, 0.1)
            if not sc.check(f"the status item appears ({kind}, {mode})", bool(shown), log.read_text()[-300:]):
                continue
            icon = e2e.diff_bbox(idle, e2e.steady(ctx, strip), offset=strip[:2])
            box = open_at(ctx, (icon[0] + icon[2]) // 2, bar_h)
            if not sc.check(f"its menu opens ({kind}, {mode})", box is not None and box[3] - box[1] > 60, box):
                continue
            left, top = box[0], bar_h + 3
            sc.shot(f"tray-{kind}-{mode}", (left - 10, 0, 300, 180))

            def ink(row, x0, x1):       # contrasting pixels of a 26 px row, x from the left edge of the menu
                a = np.asarray(ctx.grab((left + x0, top + 7 + 26 * row + 4, x1 - x0, 18)).convert("L"), dtype=np.int16)
                return int((np.abs(a - np.median(a)) > 30).sum())
            if kind == "plain":
                # the text starts 20 px from the edge; the stray symbol started at 18 px and lay on the first letters
                gap = [ink(i, 13, 19) for i in range(2)]
                sc.check(f"no symbol lies on the text of rows without an icon ({mode})", gap == [0, 0], gap)
            else:
                lead = [ink(i, 14, 34) for i in range(4)]
                sc.info[f"lead_ink_{mode}"] = lead
                sc.check(f"a row without an icon has an empty icon column ({mode})", lead[0] == 0, lead)
                sc.check(f"check mark and icon are still there ({mode})", lead[1] > 5 and lead[2] > 5, lead)
            close(ctx)
        finally:
            mock.kill()
            mock.wait(5)
            ctx.wait(lambda: not e2e.diff_bbox(idle, ctx.grab(strip)), 5.0, 0.1)


def r5_small_scale(ctx, sc, mode):
    # two layouts (the Input Source item only shows with more than one): the test's virtual keyboard has a fixed single one
    real, stub = shutil.which("hyprctl"), ctx.W / "stubs/hyprctl"
    devices = {"keyboards": [{"name": "kbd", "main": True, "layout": "us,de", "active_keymap": "English (US)", "active_layout_index": 0}]}
    stub.write_text(f"#!/bin/sh\n[ \"$*\" = \"-j devices\" ] && exec echo '{json.dumps(devices)}'\nexec {real} \"$@\"\n")
    stub.chmod(0o755)
    try:
        for widget, button in (("cpuRam", "l"), ("keyboard", "r")):
            bar_h = configure(ctx, mode == "dark", [widget], uiScaleManual=0.7)
            ctx.wait(lambda: right_items(ctx), 5.0, 0.1)
            items = right_items(ctx)
            if not sc.check(f"{widget} is in the bar ({mode})", bool(items), items):
                continue
            box = open_at(ctx, sum(items[-1]) // 2, bar_h, button)
            sc.shot(f"small-{widget}-{mode}", (SW - 400, 0, 400, 400))
            sc.check(f"the {widget} popover ends before the screen edge ({mode})", box is not None and box[2] < SW - 2, box)
            close(ctx)
    finally:
        stub.unlink()


e2e.prepare = dog.prepare
e2e.PARTS = {}
e2e.SCENARIOS = [
    ("R1", "System Monitor popover: position and clicks", themes(r1_sysmon_popover)),
    ("R2", "System Monitor item with every value off", themes(r2_sysmon_all_off)),
    ("R3", "Calendar: clicks on days", themes(r3_calendar)),
    ("R4", "Status-item menu without icons", themes(r4_tray_menu)),
    ("R5", "Popovers at a small UI scale", themes(r5_small_scale)),
]
e2e.SHARDS = [["R1", "R2"], ["R3", "R4"], ["R5"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
