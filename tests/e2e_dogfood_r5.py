#!/usr/bin/env python3
"""Headless-Hyprland regression suite for the round 5 dogfooding fixes:
  C1 On-screen display stays clear of notification banners and of the Notification Center
  C2 A replaced notification becomes the visible card of its group
  C3 Clear All dissolves the visible cards one after the other, without waiting for cards folded into a group
  C4 A click inside the calendar keeps it open; in German the week starts on Monday
  C5 Screenshots of the German Notification Center (texts: tests/test_dogfood_r5_i18n.mjs)
  python3 -I tests/e2e_dogfood_r5.py --out <dir> [--src <MacShell dir>] [--only C1,C2]
"""
from __future__ import annotations

import datetime
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location(
    "e2e", Path(__file__).resolve().parent / "e2e_interactive_hyprland.py"
)
e2e = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = e2e
spec.loader.exec_module(e2e)
e2e.__file__ = __file__

SW = e2e.SW
CORNER = (1760, 0, 800, 760)
TOAST = (2200, 40, 340, 70)            # first banner; the OSD used to hide behind it
OSD_ASIDE = (1960, 40, 200, 60)        # where the OSD stands while banners or the panel are up
CARD = (2190, 130, 350, 75)            # first card of the open Notification Center
CLEAR_ALL = (2493, 60)
CLOCK = (2500, 14)
CAL = (2242, 36, 310, 345)
CAL_COL0, CAL_COLW = 2258, 278 / 7


def notify(*args):
    subprocess.run(["notify-send", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True)
    time.sleep(0.25)


def fresh(ctx):
    ctx.inp.key("Escape")
    ctx.move_neutral()
    ctx.ipc("notifications", "close")
    ctx.ipc("notifications", "clear")
    time.sleep(1.5)


def open_center(ctx):
    ctx.ipc("notifications", "open")
    time.sleep(1.6)


def c1_osd_beside_notifications(ctx, sc):
    def press_caps(tag, covered):
        before, aside = ctx.grab(covered), ctx.grab(OSD_ASIDE)
        ctx.ipc("hardware", "capsLock")
        shown, _ = ctx.wait(lambda: ctx.diff(aside, ctx.grab(OSD_ASIDE)) > 300, 1.4, 0.05)
        time.sleep(0.25)
        sc.shot(f"osd-{tag}", CORNER)
        changed = ctx.diff(before, ctx.grab(covered))
        sc.check(f"OSD appears beside the {tag}", bool(shown))
        sc.check(f"OSD leaves the {tag} uncovered", changed < 60, f"{changed} px changed")
        time.sleep(2.5)

    fresh(ctx)
    notify("-a", "Chat", "-u", "critical", "-t", "20000", "Meeting now", "Room 5")
    time.sleep(1.2)
    press_caps("banner", TOAST)
    open_center(ctx)
    press_caps("Notification Center", TOAST)
    fresh(ctx)


def c2_replaced_notification(ctx, sc):
    fresh(ctx)
    tag = ("-h", "string:x-dunst-stack-tag:build")
    notify("-a", "Messenger", "-t", "1500", *tag, "Upload 10 %", "Started")
    notify("-a", "Messenger", "-t", "1500", "Other message", "Second")
    time.sleep(3)
    open_center(ctx)
    before = ctx.grab(CARD)
    sc.shot("before-replace", CORNER)
    notify("-a", "Messenger", "-t", "1500", *tag, "Upload finished", "WWWWWWWWWWWWWWWWWWWW")
    changed, _ = ctx.wait(lambda: ctx.diff(before, ctx.grab(CARD)) > 300, 3.0, 0.05)
    time.sleep(0.8)
    sc.shot("after-replace", CORNER)
    sc.check("The group shows the notification that was just updated", bool(changed))
    fresh(ctx)


def c3_clear_all_order(ctx, sc):
    import numpy as np

    fresh(ctx)
    notify("-a", "Mail", "-t", "1000", "Invoice", "Older single message")
    for i in range(14):
        notify("-a", "Messenger", "-t", "1000", f"Message {i + 1}", "Folded into the group")
    time.sleep(2.5)
    open_center(ctx)
    sc.shot("before-clear", CORNER)
    ctx.inp.move(*CLEAR_ALL)
    time.sleep(0.4)

    def icons():                                    # blue pixels of the two visible app icons, wherever the cards move
        px = np.asarray(ctx.grab((2200, 130, 60, 200)), dtype=np.int16)
        return int((px[..., 2] - px[..., 0] > 120).sum())

    full = icons()
    ctx.inp.click(*CLEAR_ALL)
    gone: dict[str, float] = {}
    end = time.monotonic() + 3
    while time.monotonic() < end and len(gone) < 2:
        left = icons() / max(1, full)
        for name, limit in (("one", 0.55), ("both", 0.05)):
            if left < limit and name not in gone:
                gone[name] = time.monotonic()
                if name == "one":
                    sc.shot("first-card-gone", CORNER)
    gap = round(gone["both"] - gone["one"], 3) if len(gone) == 2 else None
    sc.info["icon_px"] = full
    # one turn is 55 ms; counting the 13 folded cards made it 770 ms
    sc.check("The second visible card follows the first one directly", gap is not None and gap < 0.45, f"gap={gap}")
    time.sleep(2)
    sc.shot("cleared", CORNER)
    fresh(ctx)


def restart(ctx, lang="de_DE.UTF-8", **settings):
    ctx.stop_shell()
    cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "macbar/settings.json"
    data = json.loads(cfg.read_text())
    data.pop("weekStart", None)
    data.pop("weekStartsMonday", None)
    cfg.write_text(json.dumps(data | settings) + "\n")
    ctx.start_shell({"LANG": lang, "LC_ALL": lang})
    time.sleep(3)


def open_calendar(ctx):
    """Opens the calendar; returns the column (0-6) today's blue dot stands in."""
    fresh(ctx)
    ctx.inp.click(*CLOCK, "r")
    ctx.wait(ctx.menu_open, 3.0, 0.05)
    time.sleep(0.6)
    blue = ctx.color_center(ctx.grab(CAL), (10, 132, 255), offset=CAL[:2])
    return int((blue[0] - CAL_COL0) / CAL_COLW) if blue else None


def c4_calendar(ctx, sc):
    monday_col = datetime.date.today().weekday()
    sunday_col = (monday_col + 1) % 7
    # the old version saved its default (false) with every change; that was no choice of the user
    restart(ctx, weekStartsMonday=False)
    col = open_calendar(ctx)
    sc.shot("calendar", CORNER)
    sc.check("German week starts on Monday", col == monday_col, f"today in column {col}, expected {monday_col}")
    for name, pos in (("month title", (2300, 112)), ("a day", (2400, 300))):
        ctx.inp.click(*pos)
        time.sleep(0.5)
        sc.check(f"Calendar stays open after a click on {name}", ctx.menu_open())
    sc.shot("calendar-after-click", CORNER)
    ctx.inp.click(1270, 1120)
    closed, _ = ctx.wait(lambda: not ctx.menu_open(), 3.0, 0.05)
    sc.check("A click outside closes the calendar", bool(closed))
    for name, lang, settings, want in (
        ("Sunday chosen in German", "de_DE.UTF-8", {"weekStart": "sun"}, sunday_col),
        ("Monday chosen in an older version, English", "en_US.UTF-8", {"weekStartsMonday": True}, monday_col),
        ("English default is Sunday", "en_US.UTF-8", {}, sunday_col),
    ):
        restart(ctx, lang, **settings)
        col = open_calendar(ctx)
        sc.check(f"Week start: {name}", col == want, f"today in column {col}, expected {want}")


def c5_german_center(ctx, sc):
    restart(ctx)
    fresh(ctx)
    for i in range(3):
        notify("-a", "Messenger", "-t", "1500", f"Nachricht {i + 1}", "Text")
    notify("-a", "Chat", "-u", "critical", "-t", "4000", "Besprechung", "Raum 5")
    time.sleep(2)
    open_center(ctx)
    sc.shot("center-de", CORNER)
    fresh(ctx)
    ctx.ipc("hardware", "capsLock")
    time.sleep(0.6)
    sc.shot("osd-de", CORNER)


e2e.PARTS = {}
e2e.SCENARIOS = [
    ("C1", "OSD beside notifications", c1_osd_beside_notifications),
    ("C2", "Replaced notification in a group", c2_replaced_notification),
    ("C3", "Clear All order with a folded group", c3_clear_all_order),
    ("C4", "Calendar clicks and German week start", c4_calendar),
    ("C5", "German Notification Center", c5_german_center),
]
e2e.SHARDS = [["C1", "C2", "C3"], ["C4", "C5"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
