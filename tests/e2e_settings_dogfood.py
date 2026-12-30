#!/usr/bin/env python3
"""Headless-Hyprland regression suite for System Settings dogfooding fixes:
  G1 pop-up menus work with the arrow keys, Home, End and Enter
  G2 Settings -> Wallpaper: Escape clears the search before it leaves the field
  G3 Settings -> Wallpaper: a favourite toggled further down keeps the scroll position
  G4 Settings -> Users: a cancelled picture chooser does not open a second one
  G5 Settings -> Software Update: the MacShell button opens the page with "Check for updates"
  G6 Settings -> Users: only one sidebar entry is selected
  G7 Spotlight "Shell AI is off": Return opens the page with the switch
  G8 Settings -> Wi-Fi: no "Scan Again" while Wi-Fi is off
  G9 Settings -> Network: green dot for a connected device, "Not Connected" and grey once Wi-Fi is off
  G10 Settings -> Wallpaper: the search field has the same magnifier as the sidebar
  G11 Settings -> Lock Screen: the five clock styles stand in one row
  G12 Quick Look: a broken picture says so, a long path keeps its file name, the kind follows the language, no size for folders
  G13 Settings -> Wallpaper in German: the current wallpaper is a "Bild", not a "Profilbild"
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


def g5_update_button_target(ctx, sc):
    x, y, w, h = open_pane(ctx, "general")
    page = (x + 240, y + 60, w - 250, 400)     # without the Software Update row, whose status text changes by itself
    ctx.move_neutral()
    general = ctx.grab(page)
    open_pane(ctx, "sysupdate")
    sc.shot("g5-software-update", (x, y, w, h))
    sc.check("Software Update is another page than General", ctx.diff(general, ctx.grab(page)) > 5000)
    ctx.inp.click(x + 713, y + 139)
    ctx.move_neutral()
    same, _ = ctx.wait(lambda: ctx.diff(general, ctx.grab(page)) < 500, 4.0, 0.1)
    sc.shot("g5-after-click", (x, y, w, h))
    sc.check("the MacShell Updates button opens General, where the update check is", bool(same),
             ctx.diff(general, ctx.grab(page)))


def g6_single_sidebar_selection(ctx, sc):
    for theme in ("light", "dark"):
        dogfood.set_theme(ctx, theme)
        x, y, w, h = open_pane(ctx, "wifi")
        card = (x + 20, y + 100, 200, 48)
        sidebar = (x + 10, y + 160, 220, h - 170)
        ctx.move_neutral()
        time.sleep(0.5)
        plain, rows = ctx.grab(card), ctx.grab(sidebar)
        ctx.inp.click(x + 150, y + 124)
        ctx.move_neutral()
        time.sleep(1.0)
        sc.shot(f"g6-users-{theme}", (x, y, w, h))
        sc.check(f"{theme}: a click on the account card selects Users & Groups in the list",
                 ctx.diff(rows, ctx.grab(sidebar)) > 5000)
        changed = ctx.diff(plain, ctx.grab(card))
        sc.check(f"{theme}: the account card is not a second selection", changed < 500, changed)


def g7_shell_ai_off_target(ctx, sc):
    x, y, w, h = open_pane(ctx, "menubar")
    page = (x + 240, y + 60, w - 250, h - 70)
    ctx.move_neutral()
    time.sleep(0.5)
    menubar = ctx.grab(page)
    sc.shot("g7-menubar", (x, y, w, h))
    open_pane(ctx, "wifi")
    ctx.ipc("settings", "toggle")
    ctx.wait(lambda: e2e.settings_surface(ctx) is None, 3.0, 0.05)
    ctx.ipc("spotlight", "ask")
    ctx.wait(lambda: ctx.layer("macspot"), 3.0, 0.05)
    time.sleep(1.0)
    sc.shot("g7-shell-ai-off", (800, 400, 960, 400))
    ctx.inp.key("Return")
    opened, _ = ctx.wait(lambda: e2e.settings_surface(ctx), 5.0, 0.05)
    gone, _ = ctx.wait(lambda: ctx.layer("macspot") is None, 3.0, 0.05)
    # the pointer and the antialiasing of single text lines differ (up to 3000), another page differs by 90000
    same, _ = ctx.wait(lambda: ctx.diff(menubar, ctx.grab(page)) < 5000, 4.0, 0.1)
    sc.shot("g7-after-return", (x, y, w, h))
    sc.check("Return opens Settings", bool(opened))
    sc.check("Spotlight does not stay in front of it", bool(gone))
    sc.check("on the Menu Bar page, where the Shell AI switch is", bool(same), ctx.diff(menubar, ctx.grab(page)))


def g8_wifi_off_no_scan(ctx, sc):
    x, y, w, h = open_pane(ctx, "wifi")
    ctx.move_neutral()
    time.sleep(0.5)
    sc.shot("g8-wifi-off", (x, y, w, h))
    # below the card with the "Off" switch the page is one plain colour
    left = ctx.diff(ctx.grab((x + 262, y + 118, 130, 30)), ctx.grab((x + 262, y + 318, 130, 30)))
    sc.check("no Scan Again button while Wi-Fi is off", left < 50, left)


def g9_network_dot(ctx, sc):
    import numpy as np

    flag = ctx.W / "wifi-off"
    was_off = flag.exists()
    try:
        for theme in ("light", "dark"):
            dogfood.set_theme(ctx, theme)
            looks = {}
            for state in ("on", "off"):
                flag.unlink(missing_ok=True) if state == "on" else flag.touch()
                open_pane(ctx, "wifi")          # the page asks for the devices when it opens
                x, y, w, h = open_pane(ctx, "network")
                ctx.move_neutral()
                time.sleep(0.5)
                sc.shot(f"g9-wifi-{state}-{theme}", (x, y, w, h))
                row = (x + 262, y + 60, w - 280, 80)
                looks[state] = ctx.grab(row)
                a = np.asarray(looks[state], dtype=np.int16)
                green = int(((a[..., 1] > 180) & (a[..., 0] < 90) & (a[..., 2] < 130)).sum())
                sc.check(f"{theme}: Wi-Fi {state}: the dot is {'green' if state == 'on' else 'not green'}",
                         (green > 40) == (state == "on"), green)
            changed = ctx.diff(looks["on"], looks["off"])
            sc.check(f"{theme}: the row no longer says Connected with Wi-Fi off", changed > 200, changed)
    finally:
        flag.touch() if was_off else flag.unlink(missing_ok=True)


def g10_wallpaper_search_icon(ctx, sc):
    import numpy as np

    def ink(box):
        a = np.asarray(ctx.grab(box), dtype=np.int16)
        return np.abs(a - a[0, -1]).max(axis=2) > 40

    def trim(m):
        ys, xs = np.nonzero(m)
        return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1] if len(xs) else m[:0, :0]

    for theme in ("light", "dark"):
        dogfood.set_theme(ctx, theme)
        x, y, w, h = open_pane(ctx, "wallpaper")
        ctx.move_neutral()
        time.sleep(0.5)
        sc.shot(f"g10-wallpaper-{theme}", (x, y, w, h))
        side, wall = (trim(ink((x + bx, y + by, 20, 20))) for bx, by in ((22, 62), (271, 384)))
        sc.check(f"{theme}: both fields show a magnifier", side.size > 60 and wall.size > 60, (side.shape, wall.shape))
        sc.check(f"{theme}: it is the same one", max(abs(a - b) for a, b in zip(side.shape, wall.shape)) <= 1,
                 (side.shape, wall.shape))


def g11_clock_styles_in_one_row(ctx, sc):
    import numpy as np

    for theme in ("light", "dark"):
        dogfood.set_theme(ctx, theme)
        x, y, w, h = open_pane(ctx, "lockscreen")
        ctx.move_neutral()
        time.sleep(0.5)
        for _ in range(4):      # to the end of the page, where the tiles are whole
            ctx.inp.move(x + 500, y + 500)
            ctx.inp.cmd("scroll 5")
            time.sleep(0.2)
        time.sleep(0.8)
        sc.shot(f"g11-lockscreen-{theme}", (x, y, w, h))
        a = np.asarray(ctx.grab((x + 250, y + 60, w - 260, h - 70)), dtype=np.int16)
        # the brown of the tiles, from #8C7A6B down to #3E3530: runs of it at least 60 px wide
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        brown = (r - g >= 6) & (r - g <= 22) & (g - b >= 3) & (g - b <= 19) & (r >= 60) & (r <= 142)
        rows = []
        for line in brown:
            edges = np.flatnonzero(np.diff(np.concatenate(([0], line.astype(np.int8), [0]))))
            rows.append(sum(1 for s, e in zip(edges[::2], edges[1::2]) if e - s >= 60))
        # digits, round corners and the selection ring interrupt single lines
        counts = {n: rows.count(n) for n in set(rows) if n}
        sc.check(f"{theme}: a line through the tiles meets all five", sum(counts.values()) > 30 and max(counts, key=counts.get) == 5, counts)


e2e.prepare = prepare
e2e.PARTS = {}
def g12_quicklook(ctx, sc):
    import numpy as np

    d = ctx.W / "home" / ("A rather long folder name for the preview " * 5) / "and one more folder below it"
    d.mkdir(parents=True)
    (d / "broken.png").write_bytes(b"not a picture")
    for name in ("aabb.bin", "bbaa.bin"):
        (d / name).write_bytes(bytes(range(256)) * 20)
    for name, files in (("few", 1), ("many", 400)):
        (d / name).mkdir()
        for i in range(files):
            (d / name / f"{i:03d}-with-a-long-file-name-{'x' * 40}").touch()
    up = lambda: ctx.layer("macquicklook") is not None
    cx, cy = e2e.SW // 2, e2e.SH // 2 - 24
    card = (cx - 440, cy - 300, 880, 600)
    path_line = (cx - 330, cy - 5, 660, 35)
    footer = (cx - 335, cy + 212, 200, 24)

    def look(path, tag):
        ctx.ipc("quicklook", "open", str(path))
        ctx.wait(up, 4)
        time.sleep(1.4)
        sc.shot(f"g12-{tag}", card)
        shots = {"card": ctx.grab(card), "path": ctx.grab(path_line), "footer": ctx.grab(footer)}
        ctx.inp.key("Escape")
        ctx.wait(lambda: not up(), 4)
        time.sleep(0.7)
        return shots

    for theme in ("light", "dark"):
        dogfood.set_theme(ctx, theme)
        ctx.ipc("settings", "close")
        ctx.move_neutral()
        time.sleep(0.6)
        a = np.asarray(look(d / "broken.png", f"broken-{theme}")["card"], dtype=np.int16)[100:500, 60:820]
        want = (179, 0, 15) if theme == "light" else (255, 107, 99)      # dark red on light glass, else it is unreadable
        red = int((np.abs(a - want).max(axis=2) < 30).sum())
        sc.check(f"{theme}: a broken picture shows the error text", red > 60, red)
        one, two = (look(d / f"{n}.bin", f"{n}-{theme}")["path"] for n in ("aabb", "bbaa"))   # equally wide, so only the visible name can differ
        sc.check(f"{theme}: a long path still shows the file name", ctx.diff(one, two) > 30, ctx.diff(one, two))
        few, many = (look(d / n, f"{n}-{theme}")["footer"] for n in ("few", "many"))
        sizes = [(d / n).stat().st_size for n in ("few", "many")]
        sc.check(f"{theme}: folders show no size of their own", sizes[0] != sizes[1] and ctx.diff(few, many) == 0,
                 (sizes, ctx.diff(few, many)))
    english = look(d / "few", "folder-en")["footer"]
    try:
        ctx.stop_shell()
        ctx.start_shell({"LANG": "de_DE.UTF-8", "LC_ALL": "de_DE.UTF-8"})
        ctx.move_neutral()
        time.sleep(1.0)
        german = look(d / "few", "folder-de")["footer"]
    finally:
        ctx.stop_shell()
        ctx.start_shell()
    sc.check("the kind in the footer follows the language", ctx.diff(english, german) > 30, ctx.diff(english, german))


def g13_wallpaper_caption(ctx, sc):
    import numpy as np

    try:
        ctx.stop_shell()
        ctx.start_shell({"LANG": "de_DE.UTF-8", "LC_ALL": "de_DE.UTF-8"})
        x, y, w, h = open_pane(ctx, "wallpaper")
        ctx.move_neutral()
        time.sleep(0.5)
        sc.shot("g13-wallpaper-de", (x, y, w, h))
        a = np.asarray(ctx.grab((x + 535, y + 122, 160, 20)), dtype=np.int16)
    finally:
        ctx.stop_shell()
        ctx.start_shell()
    xs = np.nonzero((np.abs(a - a[0, -1]).max(axis=2) > 60).any(axis=0))[0]
    width = int(xs[-1] - xs[0]) if len(xs) else 0
    sc.check("the caption is as wide as Bild, not Profilbild", 10 < width < 35, width)


e2e.SCENARIOS = [
    ("G1", "Pop-up menus: arrow keys, Home, End, Enter", g1_popup_keys),
    ("G2", "Wallpaper search: Escape clears first", g2_wallpaper_search_escape),
    ("G3", "Wallpaper list keeps its place when a favourite is toggled", g3_wallpaper_favourite_scroll),
    ("G4", "Picture chooser: cancel is final", g4_picture_chooser_cancel),
    ("G5", "Software Update: the MacShell button leads to the update check", g5_update_button_target),
    ("G6", "Sidebar: Users & Groups is selected once", g6_single_sidebar_selection),
    ("G7", "Spotlight: Shell AI is off leads to its switch", g7_shell_ai_off_target),
    ("G8", "Wi-Fi off: nothing to scan", g8_wifi_off_no_scan),
    ("G9", "Network: the dot follows the connection", g9_network_dot),
    ("G10", "Wallpaper search: the magnifier of the sidebar", g10_wallpaper_search_icon),
    ("G11", "Lock Screen: five clock styles in one row", g11_clock_styles_in_one_row),
    ("G12", "Quick Look: errors, long paths, folders", g12_quicklook),
    ("G13", "Wallpaper in German: the caption", g13_wallpaper_caption),
]
e2e.SHARDS = [["G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8"], ["G9", "G10", "G11"], ["G12", "G13"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
