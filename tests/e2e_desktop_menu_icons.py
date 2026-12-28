#!/usr/bin/env python3
"""Headless-Hyprland end-to-end check of the desktop right-click menu with and without the desktop icons:
  D1 the menu opens 6 of 6 times with icons, after switching them off and on live in Settings, and after a start without them;
     no icon stays behind when they go off, the icon rows are missing from the menu, its two entries open Settings
  D2 without icons: no menu over a window or the Dock, "Widget Settings" over a widget, nothing over an interactive widget
  D3 without icons: no xdg-user-dir call, no folder scan or watcher, no desktop window at rest; video memory at rest
  D4 without icons: a right-click over a normal, fullscreen or special-workspace window starts no process and reaches the window;
     on the empty desktop it starts exactly one
  python3 -I tests/e2e_desktop_menu_icons.py --out <dir> [--src <MacShell dir>]
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("dog", Path(__file__).resolve().parent / "e2e_dogfood_fixes.py")
dog = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = dog
spec.loader.exec_module(dog)
e2e = dog.e2e
e2e.__file__ = __file__

ROOT = Path(__file__).resolve().parents[1]
SW, SH = e2e.SW, e2e.SH
SPOT = (900, 600)                       # empty desktop, away from the icons, the widgets and the Dock
AREA = (700, 450, 700, 600)
ICONS = (SW - 420, 40, 420, 700)        # icons fill the rightmost columns first
WIDGETS = {"widgets": [
    {"id": "d-clock", "type": "clock", "size": "small", "screen": "DP-1", "x": 200, "y": 300},
    {"id": "d-notes", "type": "notes", "size": "small", "screen": "DP-1", "x": 200, "y": 700}]}
IDLE_VRAM_MIB = 78                      # without icons, with LEAN below, measured before the menu worked without them
LEAN = {"macbar": {"barGlass": False, "txEnabled": False, "showGpu": True, "glassBlur": 43, "glassLiquid": 1.75, "glassRim": 0.45,
                   "weekStartsMonday": True, "showBatteryPercent": True, "clockAppEnabled": True,
                   "barWidgets": ["appleMenu", "volume", "cpuRam", "appMenus", "bluetooth", "notifications", "wifi", "controlCenter", "clock"]},
        "macdock": {"glassLive": False, "iconSize": 52, "magnification": 1.7, "hideMode": "smart"}}
base_prepare = dog.prepare


def prepare(work, *rest):
    out = base_prepare(work, *rest)
    for name in ("xdg-user-dir", "find", "qs"):
        stub = work / "stubs" / name
        stub.write_text(f'#!/bin/sh\nprintf "%s|%s|%s\\n" {name} "$PWD" "$*" >> "{work}/log/desktop-calls.log"\nexec /usr/bin/{name} "$@"\n')
        stub.chmod(0o755)
    cfg = work / "home/.config/macwidgets/settings.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps(WIDGETS) + "\n")
    return out


def set_icons(ctx, on: bool) -> None:
    """In the settings file, then a restart (the shell reads it only at load)."""
    p = ctx.W / "home/.config/macdock/settings.json"
    p.write_text(json.dumps(dict(json.loads(p.read_text()), desktopIcons=on)) + "\n")
    e2e.reload_shell_config(ctx)
    ctx.wait(lambda: ctx.layer("macdock") is not None, 8, 0.05)
    time.sleep(1.5)


def menu_at(ctx, x: int, y: int, area, shot=None) -> dict:
    """Right-click there: did the menu window come up, and how tall is what it drew?"""
    import numpy as np

    ctx.move_neutral()
    time.sleep(0.4)
    base = ctx.grab(area)
    ctx.inp.click(x, y, "r")
    up, ms = ctx.wait(lambda: ctx.layer("macdesktopmenu") is not None, 1.5, 0.01)
    time.sleep(0.6)
    after = ctx.grab(area)
    rows = np.where((np.abs(np.asarray(after, np.int16) - np.asarray(base, np.int16)).max(axis=2) > 12).sum(axis=1) > 60)[0]
    if shot:
        shot[0].shot(shot[1], area)
    return {"open": bool(up), "ms": ms if up else None, "height": int(rows[-1] - rows[0] + 1) if len(rows) else 0}


def close_menu(ctx) -> bool:
    ctx.inp.key("Escape")
    gone, _ = ctx.wait(lambda: ctx.layer("macdesktopmenu") is None and ctx.layer("macdesktop") is None, 2, 0.02)
    return bool(gone)


def six(ctx, sc, tag: str) -> list:
    out = []
    for i in range(6):
        out.append(menu_at(ctx, *SPOT, AREA, (sc, f"menu-{tag}") if i == 0 else None))
        ctx.inp.key("Escape")
        ctx.wait(lambda: ctx.layer("macdesktopmenu") is None, 2, 0.02)
    sc.info[tag] = out
    good = [r for r in out if r["open"] and r["height"] > 30]
    sc.check(f"{tag}: the right-click menu opens 6 of 6 times", len(good) == 6, f"{len(good)}/6")
    return out


def dock_icons_setting(ctx) -> bool:
    return json.loads((ctx.W / "home/.config/macdock/settings.json").read_text()).get("desktopIcons", True)


def toggle_live(ctx, sc, want: bool) -> None:
    """The Desktop Icons switch in Settings > Desktop & Dock, clicked like a user does."""
    import numpy as np

    ctx.ipc("settings", "pane", "dock")
    ctx.wait(lambda: e2e.settings_surface(ctx), 5, 0.05)
    time.sleep(1.0)
    x, y, w, h = dog.surf_box(e2e.settings_surface(ctx))
    ctx.inp.key("ctrl+f")
    ctx.inp.type("Desktop Icons")
    ctx.inp.key("Return")               # the search scrolls to the row, which lights up for 1.4 s
    time.sleep(0.6)
    lit = ctx.grab((x, y, w, h))
    time.sleep(2.0)
    sc.shot(f"settings-before-{want}", (x, y, w, h))
    changed = np.abs(np.asarray(lit, np.int16) - np.asarray(ctx.grab((x, y, w, h)), np.int16)).max(axis=2) > 4
    ys = np.where(changed.sum(axis=1) > w // 3)[0]
    if not len(ys):
        raise RuntimeError("the search did not light up the Desktop Icons row")
    xs = np.where(changed[ys[0]:ys[-1] + 1].sum(axis=0) > len(ys) // 2)[0]
    ctx.inp.click(x + int(xs[-1]) - 36, y + int(ys[0] + ys[-1]) // 2)
    ok, _ = ctx.wait(lambda: dock_icons_setting(ctx) is want, 3, 0.05)
    sc.check(f"the Settings switch turns the icons {'on' if want else 'off'}", bool(ok))
    ctx.ipc("settings", "toggle")
    ctx.wait(lambda: e2e.settings_surface(ctx) is None, 3, 0.05)
    ctx.move_neutral()
    time.sleep(1.2)


def d1_menu(ctx, sc):
    dog.move_fakewins_to_ws(ctx, "2")
    set_icons(ctx, True)
    with_icons = ctx.grab(ICONS)
    sc.shot("icons-on")
    pid = ctx.qs.pid
    tall = six(ctx, sc, "icons-on")
    toggle_live(ctx, sc, False)
    sc.shot("icons-off-live")
    without = ctx.grab(ICONS)
    sc.check("the icons are gone after switching them off", ctx.diff(with_icons, without) > 1500, ctx.diff(with_icons, without))
    sc.check("no desktop window stays mapped after switching them off", ctx.layer("macdesktop") is None)
    short = six(ctx, sc, "icons-off-live")
    sc.check("the menu without icons lacks the icon rows", 30 < short[0]["height"] < tall[0]["height"] - 60,
             [tall[0]["height"], short[0]["height"]])
    toggle_live(ctx, sc, True)
    sc.check("the icons are back after switching them on", ctx.diff(with_icons, ctx.grab(ICONS)) < 1500, ctx.diff(with_icons, ctx.grab(ICONS)))
    six(ctx, sc, "icons-on-live")
    sc.check("all of this in one shell process", ctx.qs.pid == pid and ctx.qs_alive())
    set_icons(ctx, False)
    sc.check("a start without icons shows none", ctx.diff(without, ctx.grab(ICONS)) < 1500, ctx.diff(without, ctx.grab(ICONS)))
    six(ctx, sc, "icons-off-start")
    for name, dy in (("Desktop Settings", 16), ("Change Wallpaper", 38)):
        menu_at(ctx, *SPOT, AREA)
        ctx.inp.click(SPOT[0] + 90, SPOT[1] + dy)
        ok, _ = ctx.wait(lambda: e2e.settings_surface(ctx), 4, 0.05)
        time.sleep(1.0)
        sc.shot(f"entry-{name.replace(' ', '-')}")
        sc.check(f"{name} opens Settings", bool(ok))
        if ok:
            ctx.ipc("settings", "toggle")
            ctx.wait(lambda: e2e.settings_surface(ctx) is None, 3, 0.05)


def d2_hits(ctx, sc):
    set_icons(ctx, False)
    ax, ay = e2e.WIN["A"][3]
    for name, x, y in (("a window", ax + 700, ay + 500), ("the Dock", SW // 2, SH - 40)):
        r = menu_at(ctx, x, y, (max(0, x - 350), max(0, y - 500), 700, 540))
        sc.shot(f"over-{name.split()[-1]}")
        sc.check(f"no desktop menu over {name}", not r["open"], r)
        ctx.inp.key("Escape")
        time.sleep(0.4)
    dog.move_fakewins_to_ws(ctx, "2")
    time.sleep(0.4)
    r = menu_at(ctx, 270, 370, (0, 40, 800, 900), (sc, "over-widget"))
    sc.check("a menu of one row over a widget", r["open"] and 15 < r["height"] < 45, r)
    close_menu(ctx)
    r = menu_at(ctx, 270, 770, (0, 40, 800, 1200), (sc, "over-interactive-widget"))
    sc.check("no desktop menu over an interactive widget", not r["open"], r)
    ctx.inp.key("Escape")


def d3_rest(ctx, sc):
    dog.move_fakewins_to_ws(ctx, "2")
    calls = ctx.W / "log/desktop-calls.log"
    desktop = str(ctx.W / "home/Desktop")

    def desktop_calls() -> list:
        lines = calls.read_text().splitlines() if calls.exists() else []
        return [ln for ln in lines if ln.startswith("xdg-user-dir|") or ln.startswith(f"find|{desktop}|")]

    def watchers() -> list:
        cmds = [ctx.proc_cmd(p) for p in ctx.descendants(ctx.qs.pid)]
        return [c for c in cmds if "inotifywait" in c and desktop in c]

    def mem() -> str:
        return subprocess.run([sys.executable, "-I", str(ROOT / "scripts/gate/mem.py"), str(ctx.qs.pid)],
                              capture_output=True, text=True).stdout.strip()

    calls.unlink(missing_ok=True)
    set_icons(ctx, True)
    sc.info["calls_with_icons"] = desktop_calls()
    kinds = {c.split("|")[0] for c in desktop_calls()}
    sc.check("the probe sees the calls and the watcher while the icons are on", kinds == {"xdg-user-dir", "find"} and bool(watchers()),
             [desktop_calls(), watchers()])
    ctx.stop_shell()
    calls.unlink(missing_ok=True)
    (ctx.W / "home/.config/macwidgets/settings.json").unlink()      # widgets have video memory of their own
    for name, look in LEAN.items():
        p = ctx.W / f"home/.config/{name}/settings.json"
        if name == "macdock":
            look = dict(look, dockFolders=[{"path": str(ctx.W / "home/Downloads"), "name": "Downloads", "view": "fan"}])
        p.write_text(json.dumps(dict(json.loads(p.read_text()), **look)) + "\n")
    set_icons(ctx, False)
    (ctx.W / "home/Desktop/while-off.txt").write_text("x\n")
    time.sleep(30)
    sc.info["mem_idle"] = mem()
    vram = float(sc.info["mem_idle"].split()[0])
    sc.check(f"idle video memory within {IDLE_VRAM_MIB} MiB plus noise", 0 < vram <= IDLE_VRAM_MIB + 6, vram)
    layers = sorted({str(x.get("namespace")) for x in ctx.layers()})
    sc.info["layers_idle"] = layers
    sc.check("no desktop window at rest", not {"macdesktop", "macdesktopmenu"} & set(layers), layers)
    for _ in range(3):
        menu_at(ctx, *SPOT, AREA)
        sc.check("menu and desktop window go away together", close_menu(ctx))
    sc.check("no xdg-user-dir call and no scan without icons", not desktop_calls(), desktop_calls())
    sc.check("no folder watcher without icons", not watchers(), watchers())
    sc.info["mem_after_menu"] = mem()
    time.sleep(50)                      # the menu window is dropped 45 s after it closed
    sc.info["mem_after_menu_50s"] = mem()


def d4_no_process(ctx, sc):
    set_icons(ctx, False)
    calls = ctx.W / "log/desktop-calls.log"

    def menu_calls() -> int:
        return sum(ln.startswith("qs|") and "desktopmenu" in ln for ln in calls.read_text().splitlines()) if calls.exists() else 0

    def over_window(tag: str, key: str, x: int, y: int) -> None:
        app = e2e.WIN[key][0]
        ctx.move_neutral()
        ctx.inp.move(x, y)
        time.sleep(0.4)
        before, mark, seen = menu_calls(), ctx.wins[key].mark(), False
        for _ in range(6):
            ctx.inp.click(btn="r")
            up, _ms = ctx.wait(lambda: ctx.layer("macdesktopmenu") is not None, 0.3, 0.02)
            seen = seen or bool(up)
        time.sleep(1.0)
        sc.shot(f"over-{tag}")
        pressed = len([ln for ln in ctx.wins[key].events(mark, "button") if ln.split()[2:4] == ["273", "1"]])
        sc.info[tag] = {"client": ctx.client(app), "ipc": menu_calls() - before, "pressed": pressed}
        sc.check(f"{tag}: the window gets all 6 right-clicks", pressed == 6, pressed)
        sc.check(f"{tag}: no desktop menu", not seen and ctx.layer("macdesktopmenu") is None)
        sc.check(f"{tag}: no qs ipc process", menu_calls() == before, menu_calls() - before)

    ax, ay = e2e.WIN["A"][3]
    ctx.focus(e2e.WIN["A"][0])
    over_window("normal", "A", ax + 700, ay + 500)
    full = e2e.WIN["F"][0]
    ctx.focus(full)
    ctx.hl("hl.dispatch(hl.dsp.window.fullscreen())")
    ok, _ = ctx.wait(lambda: (ctx.client(full) or {}).get("fullscreen") == 2, 4, 0.05)
    sc.check("the window is fullscreen", bool(ok), ctx.client(full))
    over_window("fullscreen", "F", *SPOT)
    ctx.hl("hl.dispatch(hl.dsp.window.fullscreen())")
    ctx.wait(lambda: (ctx.client(full) or {}).get("fullscreen") == 0, 4, 0.05)

    dog.move_fakewins_to_ws(ctx, "2")
    before = menu_calls()
    six(ctx, sc, "empty-desktop")
    sc.check("empty desktop: one qs ipc process per right-click", menu_calls() - before == 6, menu_calls() - before)

    alpha = e2e.WIN["A"][0]
    toggle = 'hl.dispatch(hl.dsp.workspace.toggle_special("e2e"))'
    ctx.hl(f'hl.dispatch(hl.dsp.window.move({{ workspace = "special:e2e", follow = false, window = "class:^{alpha}$" }}))')
    before = menu_calls()
    r = menu_at(ctx, *SPOT, AREA)
    sc.check("a window on a closed special workspace does not block the menu", r["open"] and menu_calls() - before == 1, r)
    close_menu(ctx)
    ctx.hl(toggle)
    time.sleep(0.8)
    c = ctx.client(alpha)
    over_window("special", "A", c["at"][0] + c["size"][0] // 2, c["at"][1] + c["size"][1] // 2)
    ctx.hl(toggle)


def clean_log(fn):
    def run(ctx, sc):
        fn(ctx, sc)
        res = sc.result()
        bad = res["log_faults"] + res["log_warnings"]
        sc.check("no QML warning and no binding loop", not bad, bad[:5])
    return run


e2e.prepare = prepare
e2e.SCENARIOS = [
    ("D1", "Desktop menu with, without and after switching the icons", clean_log(d1_menu)),
    ("D2", "Without icons: windows, Dock and widgets", clean_log(d2_hits)),
    ("D3", "Without icons: nothing runs at rest", clean_log(d3_rest)),
    ("D4", "Without icons: no process for a right-click over a window", clean_log(d4_no_process)),
]
e2e.SHARDS = [["D1"], ["D2"], ["D3"], ["D4"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
