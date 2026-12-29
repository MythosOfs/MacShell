#!/usr/bin/env python3
"""Item 1931: the Dock's folder stack in the private headless stacks of e2e_interactive_hyprland.py.
  D1 fan: the icons stand in one straight line above the Dock icon, the stack opens and closes in motion and leaves nothing
     behind, a click right after closing reaches the window below, a click in mid-flight turns the stack around
  D2 grid and list grow out of the Dock and go back into it; light mode; reduced motion shows the stack at once
  python3 -I tests/e2e_dock_stack.py --out <dir> [--src <MacShell dir>]
"""
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # the repo allows no __pycache__ (test_repo_invariants)
spec = importlib.util.spec_from_file_location("e2e", Path(__file__).resolve().parent / "e2e_interactive_hyprland.py")
e2e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2e)
e2e.__file__ = __file__             # the harness starts itself again by this path

FOLDER = (1677, 1400)               # the Downloads folder in the Dock, second from the right
STACK = (1330, 820, 480, 500)       # the room above the Dock
SCENE = (1330, 820, 480, 620)       # with the Dock, for the pictures
MENU = (1590, 1150, 180, 170)
MENU_VIEW = {"fan": (1650, 1171), "grid": (1650, 1193), "list": (1650, 1215)}
harness_prepare = e2e.prepare


def prepare(work, *rest):
    from PIL import Image, ImageDraw
    out = harness_prepare(work, *rest)
    downloads = work / "home/Downloads"
    downloads.mkdir()
    names = [f"alt {i:02}.txt" for i in range(12)] + [
        "Archiv 2026.tar.gz", "Rechnung Dezember.pdf", "Strand.png", "Projekte", "Berge.png", "Notizen zur Praesentation im Januar 2027.txt",
        "Bildschirmfoto.png", "setup.sh"]
    for i, name in enumerate(names):
        f = downloads / name
        if name == "Projekte":
            f.mkdir()
        elif name.endswith(".png"):
            im = Image.new("RGB", (320, 220 if i % 4 else 400), (90 + 6 * i, 150, 250 - 8 * i))
            d = ImageDraw.Draw(im)
            d.ellipse((200, 30, 260, 90), fill=(255, 220, 90))
            d.polygon([(0, im.height), (130, 90), (250, im.height)], fill=(40, 110 + 4 * i, 80))
            im.save(f)
        else:
            f.write_text("x")
        os.utime(f, (1_700_000_000 + i, 1_700_000_000 + i))
    cfg = work / "home/.config/macdock/settings.json"
    cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), hideMode="never", showLabels=False)) + "\n")
    return out


def bar_setting(ctx, **kw):
    f = Path(os.environ["XDG_CONFIG_HOME"]) / "macbar/settings.json"
    f.write_text(json.dumps(dict(json.loads(f.read_text()), **kw)) + "\n")
    dock = Path(os.environ["XDG_CONFIG_HOME"]) / "macdock/settings.json"
    dock.write_text(json.dumps(dict(json.loads(dock.read_text()), **{k: v for k, v in kw.items() if k != "reduceMotion"})) + "\n")
    shell = Path(os.environ["XDG_CONFIG_HOME"]) / "quickshell/MacShell/shell.qml"       # settings.json is only read at load
    loads = sum("Configuration Loaded" in ln for ln in ctx.log_since(0))
    with open(shell, "a") as out:
        out.write("\n// e2e settings reload\n")
    ctx.wait(lambda: sum("Configuration Loaded" in ln for ln in ctx.log_since(0)) > loads, 25.0, 0.05)
    ctx.wait(lambda: sum(x["namespace"] in ("macbar", "macdock") for x in ctx.layers()) == 2, 25.0, 0.05)
    time.sleep(1.5)
    ctx.move_neutral()
    time.sleep(0.5)
    grow_surface(ctx)


def grow_surface(ctx):
    """Point at the folder and open the stack once: the Dock's surface stays large while the pointer is on the Dock.
    Growing it shows the old buffer at the top of the new surface for a moment, which is not what the films are about."""
    ctx.inp.move(*FOLDER)               # the icons under the pointer stay magnified in all pictures
    time.sleep(1.0)
    idle = ctx.grab(STACK)
    for _ in range(2):                  # right after a reload the first click can come too early
        click_folder(ctx)
        if ctx.wait_change(STACK, idle, 1.5)[0]:
            break
    time.sleep(1.0)
    ctx.inp.key("Escape")
    time.sleep(0.8)
    ctx.inp.move(FOLDER[0] + 2, FOLDER[1])      # Hyprland finds the pointer on a resized surface only after a motion
    ctx.inp.move(*FOLDER)
    time.sleep(0.6)


def clear_desktop(ctx):
    for app_id, *_ in e2e.WIN.values():
        ctx.hl(f'hl.dispatch(hl.dsp.window.move({{ workspace = "2", follow = false, window = "class:^{app_id}$" }}))')
    grow_surface(ctx)


def film(ctx, act, seconds=0.8):
    """Grab the stack as fast as possible after `act`: [(ms since act, image)]."""
    act()
    t0, frames = time.monotonic(), []
    while time.monotonic() - t0 < seconds:
        at = (time.monotonic() - t0) * 1000
        frames.append((round(at), ctx.grab(STACK)))
    return frames


def top(base, img):
    """Highest row of STACK that the stack covers; None when it is not there."""
    import numpy as np
    d = np.abs(np.asarray(img, dtype=np.int16) - np.asarray(base, dtype=np.int16)).max(axis=2) > 24
    rows = np.nonzero(d.sum(axis=1) >= 4)[0]
    return int(rows[0]) if len(rows) else None


def between(base, frames, rest):
    """The pictures in which the stack is on its way: visible, but lower than at rest."""
    return [t for t, img in frames if (y := top(base, img)) is not None and y > rest + 8]


def icon_column(base, img):
    """(centre x, height) of everything that stands in the icon column over the Dock icon."""
    import numpy as np
    x0 = FOLDER[0] - STACK[0] - 28
    d = (np.abs(np.asarray(img, dtype=np.int16) - np.asarray(base, dtype=np.int16)).max(axis=2) > 24)[:, x0:x0 + 57]
    rows, out, start = d.any(axis=1), [], None
    for y, on in enumerate(list(rows) + [False]):
        if on and start is None:
            start = y
        elif not on and start is not None:
            cols = np.nonzero(d[start:y].any(axis=0))[0]
            out.append((STACK[0] + x0 + (int(cols[0]) + int(cols[-1])) / 2, y - start))
            start = None
    return [r for r in out if r[1] >= 12]


def click_folder(ctx):
    ctx.inp.click(*FOLDER)


def motion(ctx, sc, view):
    """Open and close once on film; returns the picture without the stack and the one at rest."""
    base = ctx.grab(STACK)
    opened = film(ctx, lambda: click_folder(ctx))
    time.sleep(0.4)                     # the last springs settle, text is exactly on its pixels
    rest = ctx.grab(STACK)
    sc.shot(view, SCENE)
    closed = film(ctx, lambda: ctx.inp.key("Escape"))
    y = top(base, rest)
    sc.info[f"{view}_tops"] = {"rest": y, "open": [(t, top(base, i)) for t, i in opened], "close": [(t, top(base, i)) for t, i in closed]}
    sc.check(f"{view}: the stack is there", y is not None, y)
    if y is None:
        return base, rest
    sc.check(f"{view}: it rises out of the Dock", between(base, opened, y), between(base, opened, y))
    done = [t for t, img in opened if (h := top(base, img)) is not None and h <= y + 8]
    sc.check(f"{view}: it does not flash up before it rises", not done or not [t for t in between(base, opened, y) if t > done[0]], done[:1])
    sc.check(f"{view}: it goes back into the Dock", between(base, closed, y), between(base, closed, y))
    sc.check(f"{view}: nothing is left behind", ctx.diff(base, closed[-1][1]) < 40, ctx.diff(base, closed[-1][1]))
    return base, rest


def d1_fan(ctx, sc):
    clear_desktop(ctx)
    base, rest = motion(ctx, sc, "fan")
    column = icon_column(base, rest)
    xs = [x for x, _ in column]
    sc.check("eight files and the head stand in the column", len(column) == 9, column)
    sc.check("the column is straight and over the Dock icon", bool(xs) and max(xs) - min(xs) <= 3 and abs(sum(xs) / len(xs) - FOLDER[0]) <= 8, xs)

    # a click in mid-flight turns the stack around
    click_folder(ctx)
    time.sleep(0.8)
    ctx.inp.key("Escape")
    time.sleep(0.06)
    click_folder(ctx)
    time.sleep(1.0)
    again = ctx.grab(STACK)
    sc.shot("again", SCENE)
    sc.check("a click while it closes opens it again", ctx.diff(rest, again) < 400, ctx.diff(rest, again))
    ctx.inp.key("Escape")
    time.sleep(0.8)
    click_folder(ctx)
    time.sleep(0.1)
    click_folder(ctx)
    time.sleep(1.0)
    left = ctx.diff(base, ctx.grab(STACK))
    sc.check("a click while it opens closes it", left < 40, left)

    # a double click on the folder: the rows still lie on the Dock icon when the second click comes
    stubs = ctx.L / "stubs.log"
    calls = len(stubs.read_text().splitlines())
    for gap in (0.03, 0.05, 0.07, 0.09, 0.12, 0.15, 0.2):
        click_folder(ctx)
        time.sleep(gap)
        click_folder(ctx)
        time.sleep(0.8)
        if top(base, ctx.grab(STACK)) is not None:
            ctx.inp.key("Escape")
            time.sleep(0.6)
    opened = stubs.read_text().splitlines()[calls:]
    sc.check("a double click on the folder opens no file", not any("Downloads" in s for s in opened), opened)

    # a window below the stack gets the click that follows the closing at once
    app_id, *_ = e2e.WIN["B"]
    ctx.hl(f'hl.dispatch(hl.dsp.window.move({{ workspace = "1", follow = false, window = "class:^{app_id}$" }}))')
    ctx.place(app_id, 1300, 500)
    time.sleep(0.6)
    ctx.inp.move(*FOLDER)
    time.sleep(0.6)
    click_folder(ctx)
    time.sleep(0.8)
    win = ctx.wins["B"]
    calls = len(stubs.read_text().splitlines())
    mark = win.mark()
    ctx.inp.key("Escape")
    time.sleep(0.05)
    ctx.inp.click(FOLDER[0], 1180)
    got = win.wait_event(mark, "button", 1.5)
    opened = stubs.read_text().splitlines()[calls:]
    sc.check("a click right after closing reaches the window below", bool(got), got)
    sc.check("and opens no file", not any("Downloads" in s for s in opened), opened)


def pick_view(ctx, view):
    ctx.inp.move(*FOLDER)
    time.sleep(0.6)
    idle = ctx.grab(MENU)
    ctx.inp.click(*FOLDER, "r")
    ctx.wait_change(MENU, idle, 4.0, 4000)
    ctx.wait_settle(MENU, 2.0)
    ctx.inp.move(*MENU_VIEW[view])
    time.sleep(0.2)
    ctx.wait_settle(MENU, 2.0)
    ctx.inp.click(*MENU_VIEW[view])
    f = Path(os.environ["XDG_CONFIG_HOME"]) / "macdock/settings.json"
    ok = ctx.wait(lambda: (json.loads(f.read_text()).get("dockFolders") or [{}])[0].get("view", "fan") == view, 3.0, 0.05)[0]
    ctx.inp.move(*FOLDER)
    time.sleep(1.0)
    return ok


def d2_views(ctx, sc):
    clear_desktop(ctx)
    for view in ("grid", "list"):
        sc.check(f"'View as {view}' is saved", pick_view(ctx, view))
        motion(ctx, sc, view)
    pick_view(ctx, "fan")
    bar_setting(ctx, darkMode=False, appearanceMode="light")
    _, rest = motion(ctx, sc, "fan-light")
    pill = rest.crop((205, 60, 315, 480)).getdata()
    bright = sum(min(p) > 210 for p in pill)
    sc.check("light mode has light names", bright > 4000, bright)
    bar_setting(ctx, darkMode=True, appearanceMode="dark", reduceMotion=True)
    sc.shot("reduced-before", SCENE)
    base = ctx.grab(STACK)
    opened = film(ctx, lambda: click_folder(ctx))
    sc.shot("reduced", SCENE)
    y = top(base, ctx.grab(STACK))
    sc.check("reduced motion: the stack stands at once", y is not None and not between(base, opened, y), between(base, opened, y or 0))
    closed = film(ctx, lambda: ctx.inp.key("Escape"))
    sc.check("reduced motion: it goes at once", y is not None and not between(base, closed, y) and top(base, closed[-1][1]) is None,
             between(base, closed, y or 0))


e2e.prepare = prepare
e2e.PARTS = {}
e2e.SCENARIOS = [("D1", "Folder stack fan: line, motion, input", d1_fan), ("D2", "Folder stack grid, list, light, reduced motion", d2_views)]
e2e.SHARDS = [["D1"], ["D2"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
