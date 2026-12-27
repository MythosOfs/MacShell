#!/usr/bin/env python3
"""Headless-Hyprland regression suite for System Settings dogfooding fixes:
  G1 pop-up menus work with the arrow keys, Home, End and Enter
  G2 Settings -> Wallpaper: Escape clears the search before it leaves the field
  G3 Settings -> Wallpaper: a favourite toggled further down keeps the scroll position
  G4 Settings -> Users: a cancelled picture chooser does not open a second one
  python3 -I tests/e2e_settings_dogfood.py --out <dir> [--src <MacShell dir>]
"""
from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("dogfood", Path(__file__).resolve().parent / "e2e_dogfood_fixes.py")
dogfood = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = dogfood
spec.loader.exec_module(dogfood)
e2e = dogfood.e2e
e2e.__file__ = __file__


def prepare(work, *rest):
    out = dogfood.harness_prepare(work, *rest)
    from PIL import Image

    for i in range(30):
        Image.new("RGB", (640, 400), (30 + i * 7, 90, 220 - i * 6)).save(work / f"home/Pictures/Wallpapers/wall-{i:02d}.png")
    # both dialogs exist and are cancelled at once; the calls show in stubs.log
    for name in ("zenity", "kdialog"):
        stub = work / "stubs" / name
        stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "{name}" >> "{work}/log/picker.log"\nexit 1\n')
        stub.chmod(0o755)
    return out


def bar_config() -> dict:
    return json.loads(dogfood.cfg_file("macbar/settings.json").read_text())


def open_pane(ctx, pane):
    ctx.ipc("settings", "pane", pane)
    ctx.wait(lambda: e2e.settings_surface(ctx), 5.0, 0.05)
    time.sleep(1.5)
    return dogfood.surf_box(e2e.settings_surface(ctx))


def g1_popup_keys(ctx, sc):
    scope = lambda: bar_config().get("lockClockScope", "both")
    x, y, w, h = open_pane(ctx, "lockscreen")
    button = (x + 645, y + 609)
    # the menu opens with the current (last) entry on the button, so the entry before it is one row up
    ctx.inp.click(*button)
    time.sleep(0.5)
    ctx.inp.move(x + 640, y + 583)
    ctx.inp.click(x + 641, y + 583)
    ok, _ = ctx.wait(lambda: scope() == "lock", 2.0, 0.05)
    sc.check("a click picks the row under the pointer", bool(ok), scope())
    time.sleep(0.4)
    ctx.inp.click(*button)
    time.sleep(0.5)
    ctx.inp.key("End")
    ctx.inp.key("Escape")
    time.sleep(0.4)
    sc.check("Escape closes the menu without picking", scope() == "lock" and e2e.settings_surface(ctx) is not None, scope())
    for theme in ("light", "dark"):
        dogfood.set_theme(ctx, theme)
        x, y, w, h = open_pane(ctx, "lockscreen")
        for keys, want in ((("Home",), "never"), (("Down",), "lock"), (("End", "Down"), "both"), (("Up", "Up", "Up"), "never"),
                           (("Down", "Down"), "both"), (("Up",), "lock")):
            ctx.inp.click(x + 645, y + 609)
            time.sleep(0.5)
            for key in keys:
                ctx.inp.key(key)
            time.sleep(0.25)
            if keys == ("Home",):
                sc.shot(f"g1-popup-{theme}", (x + 260, y + 500, w - 270, 180))
            ctx.inp.key("Return")
            ok, _ = ctx.wait(lambda: scope() == want, 2.0, 0.05)
            sc.check(f"{theme}: {' '.join(keys)} Enter picks '{want}'", bool(ok), scope())
            if not ok:
                ctx.inp.key("Escape")   # an unanswered menu stays open
            time.sleep(0.4)


def g2_wallpaper_search_escape(ctx, sc):
    x, y, w, h = open_pane(ctx, "wallpaper")
    grid = (x + 265, y + 425, 490, 400)
    ctx.inp.click(x + 500, y + 395)
    ctx.inp.move(x + 500, y + 350)
    time.sleep(0.5)
    everything = ctx.grab(grid)
    ctx.inp.type("red")
    time.sleep(0.8)
    sc.check("typing filters the list", ctx.diff(everything, ctx.grab(grid)) > 50000)
    ctx.inp.key("Escape")
    time.sleep(0.8)
    sc.shot("g2-after-escape", (x, y, w, h))
    left = ctx.diff(everything, ctx.grab(grid))
    sc.check("Escape clears the search and shows every wallpaper again", left < 500, left)
    ctx.inp.key("Escape")
    time.sleep(0.5)
    sc.check("the next Escape only leaves the field", e2e.settings_surface(ctx) is not None)
    ctx.inp.key("Escape")
    closed, _ = ctx.wait(lambda: e2e.settings_surface(ctx) is None, 3.0, 0.05)
    sc.check("the one after that closes the window", bool(closed))


def g3_wallpaper_favourite_scroll(ctx, sc):
    x, y, w, h = open_pane(ctx, "wallpaper")
    top = ctx.grab((x + 265, y + 425, 490, 400))
    ctx.inp.move(x + 500, y + 600)
    for _ in range(12):
        ctx.inp.cmd("scroll 5")
        time.sleep(0.1)
    ctx.wait_settle((x + 265, y + 425, 490, 400))
    sc.check("the list scrolls", ctx.diff(top, ctx.grab((x + 265, y + 425, 490, 400))) > 50000)
    # the favourite moves to the front of the list, so everything after it (the two lower rows) stays where it is
    lower = (x + 265, y + 560, 490, 265)
    ctx.inp.move(x + 700, y + 470)
    time.sleep(0.5)
    before = ctx.grab(lower)
    sc.shot("g3-before-star", (x, y, w, h))
    ctx.inp.click(x + 730, y + 448)
    ok, _ = ctx.wait(lambda: len(bar_config().get("wallpaperFavs") or []) == 1, 3.0, 0.05)
    time.sleep(0.8)
    sc.shot("g3-after-star", (x, y, w, h))
    moved = ctx.diff(before, ctx.grab(lower))
    sc.check("the star marks a favourite", bool(ok), bar_config().get("wallpaperFavs"))
    sc.check("the list stays where it was scrolled to", moved < 500, moved)
    # a different list starts at its top
    ctx.inp.click(x + 555, y + 351)
    time.sleep(0.4)
    ctx.inp.click(x + 467, y + 351)
    time.sleep(0.8)
    sc.shot("g3-after-filter", (x, y, w, h))
    sc.check("changing the filter starts at the top, with the favourite first",
             ctx.diff(before, ctx.grab(lower)) > 50000)


def g4_picture_chooser_cancel(ctx, sc):
    x, y, w, h = open_pane(ctx, "users")
    ctx.inp.click(x + 721, y + 340)
    log = ctx.L / "picker.log"
    ctx.wait(log.exists, 3.0, 0.05)
    time.sleep(1.0)
    calls = log.read_text().split() if log.exists() else []
    sc.check("cancelling the picture chooser is the end of it", calls == ["zenity"], calls)


e2e.prepare = prepare
e2e.PARTS = {}
e2e.SCENARIOS = [
    ("G1", "Pop-up menus: arrow keys, Home, End, Enter", g1_popup_keys),
    ("G2", "Wallpaper search: Escape clears first", g2_wallpaper_search_escape),
    ("G3", "Wallpaper list keeps its place when a favourite is toggled", g3_wallpaper_favourite_scroll),
    ("G4", "Picture chooser: cancel is final", g4_picture_chooser_cancel),
]
e2e.SHARDS = [["G1", "G2", "G3", "G4"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
