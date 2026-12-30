#!/usr/bin/env python3
"""Headless-Hyprland checks for Notification Center, wallpaper picker, Dock stacks and config reloads (dogfooding round 14):
  R1 Notification Center: a half-typed reply stays in sight after the next message of the same app
  R2 Wallpaper picker: a click on its own surface keeps it open, a click beside it closes it
  R3 Wallpaper picker: the selection stays on the picture that Space makes a favourite
  R4 Dock folder as grid and list: a click on its own surface keeps it open, a click beside it closes it
  R5 Config reloads while System Settings builds in the background leave no "still in the process of being created"
  R6 Mission Control: an even number of quick toggles leaves it closed, also while it still waits to open again
  R7 App Exposé: letting go of the mouse beside the pressed window card picks nothing
  python3 -I tests/e2e_dogfood_r14.py --out <dir> [--src <MacShell dir>]
"""
from __future__ import annotations

import importlib.util
import json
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
CENTER = (SW - 420, 0, 420, 700)
PICKER = ((SW - 980) // 2, (SH - 640) // 2, 980, 640)


def themes(fn):
    def run(ctx, sc):
        for mode in ("dark", "light"):
            old = e2e.set_appearance(mode == "dark")
            try:
                e2e.reload_shell_config(ctx)
                ctx.move_neutral()
                fn(ctx, sc, mode)
            finally:
                e2e.restore_appearance(old)
    return run


def send(summary: str, body: str) -> None:
    """A notification of the app "E2E Chat" that can be answered in place."""
    subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                    "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.Notify",
                    "E2E Chat", "0", "", summary, body, "['inline-reply', 'Reply']", "{}", "3000"],
                   check=True, capture_output=True, timeout=10)


def r1_reply_survives(ctx, sc, mode):
    ctx.ipc("notifications", "clear")
    log = ctx.L / f"replies-{mode}.log"
    with open(log, "w") as out:
        mon = subprocess.Popen(["dbus-monitor", "--session", "interface='org.freedesktop.Notifications',member='NotificationReplied'"],
                               stdout=out, stderr=subprocess.STDOUT)
    ctx.children.append(mon)
    try:
        send("Robin", "Are you coming tonight?")
        time.sleep(4.5)                     # the banner goes to Notification Center
        ctx.ipc("notifications", "open")
        ctx.wait(ctx.menu_open, 3.0, 0.02)
        ctx.move_neutral()
        e2e.steady(ctx, CENTER)
        ctx.inp.click(CENTER[0] + 139, 212)         # Reply
        time.sleep(0.4)
        ctx.inp.type("On my ")
        e2e.steady(ctx, CENTER, timeout=2)
        sc.shot(f"reply-started-{mode}", CENTER)
        send("Robin", "Bring snacks!")
        ctx.move_neutral()
        time.sleep(1.2)
        sc.shot(f"reply-second-message-{mode}", CENTER)
        blue = ctx.color_fraction(ctx.grab((SW - 85, 100, 60, 300)), [(10, 132, 255)], 14)       # the Send button beside the field
        sc.check(f"the reply field stays in sight when the second message arrives ({mode})", blue > 0.03, blue)
        ctx.inp.type("way")
        ctx.inp.key("Return")
        ctx.wait(lambda: "On my way" in log.read_text(), 3.0, 0.05)
        sc.check(f"the whole reply reaches the app after a second message ({mode})", "On my way" in log.read_text(),
                 [ln.strip() for ln in log.read_text().splitlines() if "string" in ln][-3:])
    finally:
        mon.kill()
        mon.wait(5)
        ctx.inp.key("Escape")
        ctx.ipc("notifications", "clear")


def open_picker(ctx) -> bool:
    ctx.ipc("wallpapers", "toggle")
    ctx.wait(lambda: ctx.layer("macwall") is not None, 4.0, 0.02)
    ctx.move_neutral()

    def tiles():
        img = ctx.grab(PICKER)
        return img is not None and all(ctx.color_fraction(img, [c], 18) > 0.02 for c in ((224, 32, 32), (32, 192, 64)))
    return bool(ctx.wait(tiles, 6.0, 0.1)[0])


def r2_picker_clicks(ctx, sc, mode):
    x, y, w, h = PICKER
    for name, px, py in (("title", x + 40, y + 31), ("status line", x + 700, y + 68), ("edge", x + 8, y + 300)):
        if not sc.check(f"the picker opens ({name}, {mode})", open_picker(ctx)):
            return
        ctx.inp.click(px, py)
        closed = ctx.wait(lambda: ctx.layer("macwall") is None, 1.5, 0.05)[0]
        sc.shot(f"picker-{name.replace(' ', '-')}-{mode}", (x - 60, y - 60, w + 120, h + 120))
        sc.check(f"a click on its {name} keeps the picker open ({mode})", not closed)
        if not closed:
            ctx.inp.click(x - 200, y + 300)
            sc.check(f"a click beside it closes the picker ({name}, {mode})",
                     ctx.wait(lambda: ctx.layer("macwall") is None, 3.0, 0.05)[0])


def r3_picker_favourite(ctx, sc):
    cfg = dog.cfg_file("macbar/settings.json")

    def favs():
        return [Path(p).name for p in json.loads(cfg.read_text()).get("wallpaperFavs") or []]
    sc.check("the picker opens", open_picker(ctx))
    ctx.inp.key("Right")                    # e2e-green, [e2e-red]
    ctx.inp.key("space")
    ctx.wait(lambda: favs() == ["e2e-red.png"], 4.0, 0.05)
    e2e.steady(ctx, PICKER)
    sc.shot("favourite", PICKER)
    sc.check("Space makes the selected picture a favourite", favs() == ["e2e-red.png"], favs())
    ctx.inp.key("space")
    ctx.wait(lambda: favs() == [], 4.0, 0.05)
    e2e.steady(ctx, PICKER)
    sc.shot("favourite-undone", PICKER)
    sc.check("a second Space takes the same picture out again", favs() == [], favs())
    ctx.inp.key("space")
    ctx.wait(lambda: favs() != [], 4.0, 0.05)
    e2e.steady(ctx, PICKER)
    sc.shot("favourite-again", PICKER)
    sc.check("a third Space makes the same picture a favourite again", favs() == ["e2e-red.png"], favs())
    ctx.inp.key("Escape")
    ctx.wait(lambda: ctx.layer("macwall") is None, 3.0, 0.05)


def r4_stack_clicks(ctx, sc):
    import numpy as np
    dog.move_fakewins_to_ws(ctx, "2")
    area = (1380, 960, 600, 405)
    try:
        for view in ("grid", "list"):
            sc.check(f"the folder shows as {view}", dog.set_folder_view_bottom(ctx, view))
            ctx.move_neutral()
            base = e2e.steady(ctx, area)
            ctx.inp.click(*dog.FOLDER_BOTTOM)
            ctx.wait(lambda: ctx.diff(base, ctx.grab(area)) > 20000, 4.0, 0.05)
            shown = e2e.steady(ctx, area)
            box = e2e.diff_bbox(base, shown, offset=area[:2], thr=22)
            sc.shot(f"stack-{view}", area)
            if not sc.check(f"the {view} opens", box is not None and box[3] - box[1] > 100, box):
                continue
            ctx.inp.click((box[0] + box[2]) // 2, box[1] + 22)      # header, right of the folder name
            time.sleep(0.8)
            after = np.asarray(ctx.grab(area), dtype=np.int16)
            sc.shot(f"stack-{view}-clicked", area)
            near = lambda img: float(np.abs(after - np.asarray(img, dtype=np.int16)).mean())
            held = near(shown) < near(base)
            sc.check(f"a click on its header keeps the {view} open", held, {"to_open": near(shown), "to_closed": near(base)})
            if held:
                ctx.inp.click(area[0] - 200, area[1])
                sc.check(f"a click beside it closes the {view}",
                         ctx.wait(lambda: ctx.diff(base, ctx.grab(area)) < 2000, 3.0, 0.05)[0])
    finally:
        ctx.inp.key("Escape")
        dog.set_folder_view_bottom(ctx, "fan")
        dog.move_fakewins_to_ws(ctx, "1")


def r5_reload_during_prewarm(ctx, sc):
    shell = dog.cfg_file("quickshell/MacShell/shell.qml")
    loads = lambda: sum("Configuration Loaded" in ln for ln in ctx.log_since(0))
    warns = lambda m: [ln for ln in ctx.log_since(m) if "in the process of being created" in ln]
    # A warning comes from the teardown, so it belongs to the wait before that reload. The last reload only ends the last wait.
    mark, warned, waited = ctx.log_mark(), {}, "start"
    for delay in (3.6, 3.8, 4.0, 4.2, 4.4, 4.6, 4.8, 5.0, None):
        seen, m = loads(), ctx.log_mark()
        with open(shell, "a") as f:
            f.write("\n// reload\n")
        if not sc.check(f"the config reloads (after {waited})", ctx.wait(lambda: loads() > seen, 20.0, 0.02)[0]):
            return
        time.sleep(delay or 3)
        warned[waited] = len(warns(m))
        waited = delay
    hits = warns(mark)
    sc.info["warnings_by_wait_before_reload"] = warned
    sc.check("no reload tears down a half-built item", not hits, f"{len(hits)} warnings, {warned}")


def r6_quick_toggles(ctx, sc):
    shown = lambda: ctx.layer("macmc") is not None
    for target in ("missioncontrol", "expose"):
        for n in (4, 6, 8, 10):
            for _ in range(n):
                ctx.ipc(target, "toggle")
                time.sleep(0.05)
            time.sleep(1.5)
            sc.shot(f"{target}-{n}-toggles", (0, 0, SW, SH))
            if not sc.check(f"{n} quick toggles leave {target} closed", not shown()):
                ctx.inp.key("Escape")
                ctx.wait(lambda: not shown(), 3.0, 0.02)
                time.sleep(0.6)


def r7_release_beside_card(ctx, sc):
    shown = lambda: ctx.layer("macmc") is not None
    ctx.move_neutral()
    for beside in (True, False):
        ctx.ipc("expose", "app", e2e.WIN["B"][0])
        sc.check("App Exposé opens", ctx.wait(shown, 3.0, 0.02)[0])
        time.sleep(1.2)
        hit = ctx.color_center(ctx.grab(), ctx.wins["B"].rgb(), 18)
        if not sc.check("the card of window B is there", hit is not None):
            return
        ctx.inp.move(*hit[:2])
        ctx.inp.cmd("down l")
        if beside:
            ctx.inp.move(8, SH // 2)
        time.sleep(0.2)
        ctx.inp.cmd("up l")
        closed = ctx.wait(lambda: not shown(), 1.5, 0.05)[0]
        sc.shot(f"released-{'beside' if beside else 'on-card'}", (0, 0, SW, SH))
        if beside:
            sc.check("letting go beside the card keeps App Exposé open", not closed)
            ctx.inp.key("Escape")
            ctx.wait(lambda: not shown(), 3.0, 0.02)
            time.sleep(0.6)
        else:
            sc.check("letting go on the card picks its window", bool(closed) and ctx.wait(
                lambda: ctx.active_class() == e2e.WIN["B"][0], 3.0, 0.05)[0], ctx.active_class())


e2e.prepare = dog.prepare
e2e.PARTS = {}
e2e.SCENARIOS = [
    ("R1", "Notification Center: reply in progress", themes(r1_reply_survives)),
    ("R2", "Wallpaper picker: clicks on its own surface", themes(r2_picker_clicks)),
    ("R3", "Wallpaper picker: selection after Space", r3_picker_favourite),
    ("R4", "Dock folder: clicks on its own surface", r4_stack_clicks),
    ("R5", "Config reload while Settings builds", r5_reload_during_prewarm),
    ("R6", "Mission Control: quick toggles", r6_quick_toggles),
    ("R7", "App Exposé: release beside a card", r7_release_beside_card),
]
e2e.SHARDS = [["R1", "R2", "R6", "R7"], ["R3", "R4", "R5"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
