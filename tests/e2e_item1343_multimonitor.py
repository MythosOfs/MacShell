#!/usr/bin/env python3
"""Several monitors (offsets, fractional scales, hotplug) in the isolated stack of e2e_interactive_hyprland.py (same options, own scenarios).

    python3 -I tests/e2e_item1343_multimonitor.py --out <dir> [--only M1,M2] [--src <other MacShell dir>]
"""
from __future__ import annotations

import importlib.util
import json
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

# next to DP-1 (2560x1440 at 0,0), with offsets and fractional scales
MON = {"DP-2": ("1920x1200@60", "2560x200", 1.25), "DP-3": ("1920x1080@60", "4096x-100", 1.5)}


def monitors(ctx) -> dict:
    return {m["name"]: m for m in ctx.hypr("j/monitors") or []}


def rect(m: dict) -> tuple:
    return m["x"], m["y"], round(m["width"] / m["scale"]), round(m["height"] / m["scale"])


def on(ctx, monitor: str, ns: str) -> list:
    return [x for x in ctx.layers() if x["monitor"] == monitor and x["namespace"] == ns]


def plug(ctx, *names: str) -> None:
    for n in names:
        mode, pos, scale = MON[n]
        ctx.hl(f'hl.monitor({{ output = "{n}", mode = "{mode}", position = "{pos}", scale = {scale} }})')
        subprocess.run(["hyprctl", "output", "create", "headless", n], capture_output=True, timeout=10)
    ok, _ = ctx.wait(lambda: all(on(ctx, n, "macbar") and on(ctx, n, "macdock") for n in names), 10.0, 0.05)
    assert ok, f"bar and Dock did not appear on {names}"
    time.sleep(1.0)


def unplug(ctx, name: str) -> None:
    subprocess.run(["hyprctl", "output", "remove", name], capture_output=True, timeout=10)
    ok, _ = ctx.wait(lambda: name not in monitors(ctx), 5.0, 0.05)
    assert ok, f"{name} is still there"


def focus_monitor(ctx, name: str) -> None:
    x, y, w, h = rect(monitors(ctx)[name])
    ctx.hl(f'hl.dispatch(hl.dsp.focus({{ monitor = "{name}" }}))')
    ctx.hl(f"hl.dispatch(hl.dsp.cursor.move({{ x = {x + w // 2}, y = {y + h // 2} }}))")
    ok, _ = ctx.wait(lambda: monitors(ctx)[name]["focused"], 3.0, 0.05)
    assert ok, f"{name} did not get the focus"
    time.sleep(0.3)


def send_to(ctx, app_id: str, workspace) -> None:
    ctx.hl(f'hl.dispatch(hl.dsp.window.move({{ workspace = "{workspace}", follow = false, window = "class:^{app_id}$" }}))')
    time.sleep(0.4)


def shot(ctx, sc, name: str, output: str) -> None:
    subprocess.run(["grim", "-o", output, str(ctx.S / f"{sc.sid}-{name}-{output}.png")], timeout=20)


def state(ctx, app_id: str) -> dict:
    c = ctx.client(app_id) or {}
    return {k: c.get(k) for k in ("monitor", "at", "size", "workspace", "fullscreen")}


def drag(ctx, monitor: str, dx: int) -> None:
    """Drag to the right, from left of the middle of a monitor."""
    x, y, w, h = rect(monitors(ctx)[monitor])
    for i, cmd in ((0, "down l"), (1, None), (2, "up l")):
        ctx.hl(f"hl.dispatch(hl.dsp.cursor.move({{ x = {x + (w - dx) // 2 + dx * i // 2}, y = {y + h // 2} }}))")
        time.sleep(0.15)
        if cmd:
            ctx.inp.cmd(cmd)


def arrow_px(ctx, sc, monitor: str) -> int:
    """Pixels in the pen colour (#FF453A) in the middle of a monitor: the drawing in the markup editor."""
    from PIL import Image
    shot(ctx, sc, "arrow", monitor)
    im = Image.open(ctx.S / f"{sc.sid}-arrow-{monitor}.png").convert("RGB")
    im = im.crop((im.width * 3 // 8, im.height * 3 // 8, im.width * 5 // 8, im.height * 5 // 8))
    return sum(n for n, (r, g, b) in im.getcolors(1 << 24) if r > 240 and 50 < g < 90 and 40 < b < 80)


def m1_overlays(ctx, sc) -> None:
    """An overlay whose monitor is unplugged moves to the one that is left, and still closes there."""
    img = str(ctx.W / "home/Pictures/Wallpapers/e2e-red.png")
    cases = [("quicklook", "open", [img], "close"), ("capture", "toolbar", [], "toolbar"), ("capture", "markup", [img], "closeMarkup"),
             ("capture", "thumb", [img], "dismissThumb"), ("timemachine", "open", [], "close"), ("continuity", "toggle", [], "close"),
             ("finder", "toggle", [], "close"), ("writingtools", "toggle", [], "close"), ("quicknote", "toggle", [], "close")]
    for target, fn, args, close in cases:
        what = f"{target}.{fn}"
        plug(ctx, "DP-2")
        focus_monitor(ctx, "DP-2")
        before = {x["namespace"] for x in ctx.layers()}
        ctx.ipc(target, fn, *args)
        new = lambda: {x["namespace"] for x in ctx.layers() if x["monitor"] == "DP-2"} - before
        ok, _ = ctx.wait(new, 5.0, 0.05)
        assert ok, f"{what}: did not open on DP-2"
        ns = sorted(new())[0]
        if ns == "macmarkup":
            time.sleep(1.0)
            drag(ctx, "DP-2", 300)
            time.sleep(0.5)
            n = arrow_px(ctx, sc, "DP-2")
            assert n > 200, f"the drag drew no arrow: {n} px"
        unplug(ctx, "DP-2")
        ok, _ = ctx.wait(lambda: len(on(ctx, "DP-1", ns)) == 1, 3.0, 0.05)
        sc.check(f"{what}: moves to DP-1 when DP-2 is unplugged", bool(ok), f"{ns}: {[x['namespace'] for x in ctx.layers()]}")
        time.sleep(0.7)
        shot(ctx, sc, ns, "DP-1")
        if ns == "macmarkup":
            n = arrow_px(ctx, sc, "DP-1")
            sc.check(f"{what}: the drawing is still there", n > 200, f"{n} px")
        ctx.ipc(target, close)
        ok, _ = ctx.wait(lambda: not any(x["namespace"] == ns for x in ctx.layers()), 3.0, 0.05)
        sc.check(f"{what}: closes there, no surface left behind", bool(ok))
        time.sleep(0.5)
    sc.check("the shell is alive", ctx.qs_alive())


def m2_dock_rects(ctx, sc) -> None:
    """The icon rects the minimize animation aims at lie inside the Dock's own surface, on every edge and monitor."""
    genie = ctx.W / "home/.local/bin/macshell-genie"       # with this helper present the Dock writes its icon rects to a file
    genie.parent.mkdir(parents=True, exist_ok=True)
    genie.write_text("#!/bin/sh\nexit 0\n")
    genie.chmod(0o755)
    ctx.stop_shell()
    ctx.start_shell()
    plug(ctx, "DP-2")

    def outside(name: str):
        """None = nothing to judge yet, else the icons whose centre is not on the Dock surface."""
        p = ctx.R / f"macshell-dock-rects-{name}.json"
        dock = on(ctx, name, "macdock")
        rects = json.loads(p.read_text()) if p.exists() else {}
        if not rects or not dock:
            return None
        d = dock[0]
        return {k: r for k, r in rects.items()
                if not (d["x"] <= r[0] + r[2] / 2 <= d["x"] + d["w"] and d["y"] <= r[1] + r[3] / 2 <= d["y"] + d["h"])}

    for pos in ("bottom", "left", "right"):
        ctx.ipc("dock", "position", pos)
        time.sleep(2.5)
        for name in ("DP-1", "DP-2"):
            ctx.wait(lambda: outside(name) == {}, 3.0, 0.1)
            bad = outside(name)
            sc.check(f"Dock {pos}, {name}: icon rects lie on the Dock", bad == {}, f"{bad} dock={on(ctx, name, 'macdock')}"[:300])
    ctx.focus("fw-beta")
    time.sleep(0.4)
    ctx.ipc("minimize", "active")
    for i in range(6):
        ctx.screenshot(f"M2-minimize-right-{i}")
    ctx.wait(lambda: state(ctx, "fw-beta")["workspace"]["name"] == "special:minimized", 4.0, 0.05)
    ctx.ipc("minimize", "restoreLast")
    time.sleep(1.0)


def m3_coverage(ctx, sc) -> None:
    """Bar auto-hide in fullscreen follows the fullscreen window: per monitor, through workspace moves, unplug and special workspaces."""
    def hidden(name: str) -> bool:
        return monitors(ctx)[name]["reserved"][1] == 0        # an auto-hidden bar gives its strip back

    def expect(tag: str, what: str, want: dict) -> None:
        ok, _ = ctx.wait(lambda: all(hidden(n) == v for n, v in want.items()), 4.0, 0.05)
        sc.check(what, bool(ok), f"hidden={ {n: hidden(n) for n in monitors(ctx)} } want={want} {state(ctx, 'fw-full')}")
        for n in monitors(ctx):
            shot(ctx, sc, tag, n)

    def fullscreen_on(name: str) -> None:
        ctx.focus("fw-full")
        time.sleep(0.4)
        ctx.wins["F"].proc.send("fullscreen")
        ok, _ = ctx.wait(lambda: state(ctx, "fw-full")["fullscreen"] == 2, 4.0, 0.05)
        assert ok and state(ctx, "fw-full")["monitor"] == monitors(ctx)[name]["id"], state(ctx, "fw-full")

    plug(ctx, "DP-2", "DP-3")
    ctx.ipc("menubar", "autohide", "fullscreen")
    ws = monitors(ctx)["DP-2"]["activeWorkspace"]["id"]
    send_to(ctx, "fw-full", ws)
    fullscreen_on("DP-2")
    expect("fullscreen", "fullscreen on DP-2 hides only its bar", {"DP-1": False, "DP-2": True, "DP-3": False})
    focus_monitor(ctx, "DP-1")
    time.sleep(1.0)              # let the coverage check of the focus change pass: the next one has to come from the move
    ctx.hl(f'hl.dispatch(hl.dsp.workspace.move({{ workspace = "{ws}", monitor = "DP-3" }}))')
    ok, _ = ctx.wait(lambda: state(ctx, "fw-full")["monitor"] == monitors(ctx)["DP-3"]["id"], 3.0, 0.05)
    assert ok, "the workspace did not move to DP-3"
    expect("ws-moved", "workspace moved away unfocused: the bar of DP-2 is back", {"DP-1": False, "DP-2": False, "DP-3": False})
    ctx.hl(f'hl.dispatch(hl.dsp.focus({{ workspace = "{ws}" }}))')
    expect("ws-shown", "shown on DP-3: only that bar hides", {"DP-1": False, "DP-2": False, "DP-3": True})
    unplug(ctx, "DP-3")
    time.sleep(1.0)
    expect("unplugged", "DP-3 unplugged: bars follow what is shown now",
           {n: m["activeWorkspace"]["id"] == ws for n, m in monitors(ctx).items()})
    ctx.wins["F"].proc.send("unfullscreen")
    ctx.wait(lambda: state(ctx, "fw-full")["fullscreen"] == 0, 4.0, 0.05)
    expect("left", "fullscreen left: every bar is back", {"DP-1": False, "DP-2": False})
    # a fullscreen window on a special workspace lies above the active workspace
    focus_monitor(ctx, "DP-2")
    send_to(ctx, "fw-full", "special:e2e")
    toggle = 'hl.dispatch(hl.dsp.workspace.toggle_special("e2e"))'
    ctx.hl(toggle)
    ok, _ = ctx.wait(lambda: monitors(ctx)["DP-2"]["specialWorkspace"]["name"] == "special:e2e", 3.0, 0.05)
    assert ok, "the special workspace did not open on DP-2"
    fullscreen_on("DP-2")
    expect("special", "fullscreen on a special workspace hides the bar", {"DP-1": False, "DP-2": True})
    ctx.hl(toggle)
    expect("special-closed", "special workspace closed: the bar is back", {"DP-1": False, "DP-2": False})


def m4_minimize(ctx, sc) -> None:
    """A window minimized on a monitor that is then unplugged comes back on a visible workspace, inside a monitor."""
    def visible(app_id: str) -> bool:
        s = state(ctx, app_id)
        shown = {m["id"]: (rect(m), m["activeWorkspace"]["id"]) for m in monitors(ctx).values()}
        if s["monitor"] not in shown or not s["at"]:
            return False
        (x, y, w, h), ws = shown[s["monitor"]]
        cx, cy = s["at"][0] + s["size"][0] / 2, s["at"][1] + s["size"][1] / 2
        return s["workspace"]["id"] == ws and x <= cx < x + w and y <= cy < y + h

    for app_id, mid in (("fw-full", False), ("fw-beta", True)):
        plug(ctx, "DP-2")
        send_to(ctx, app_id, monitors(ctx)["DP-2"]["activeWorkspace"]["id"])
        ctx.focus(app_id)
        time.sleep(0.6)
        assert state(ctx, app_id)["monitor"] == monitors(ctx)["DP-2"]["id"], state(ctx, app_id)
        ctx.ipc("minimize", "active")
        if not mid:
            ctx.wait(lambda: state(ctx, app_id)["workspace"]["name"] == "special:minimized", 4.0, 0.05)
            time.sleep(0.5)
        unplug(ctx, "DP-2")
        time.sleep(1.5)
        ctx.say(f"{app_id} minimized: {state(ctx, app_id)}")
        ctx.ipc("minimize", "restoreLast")
        ok, _ = ctx.wait(lambda: visible(app_id), 4.0, 0.05)
        when = "while it minimizes" if mid else "after it was minimized"
        sc.check(f"monitor unplugged {when}: the restored window is visible", bool(ok),
                 f"{state(ctx, app_id)} { {n: (rect(m), m['activeWorkspace']) for n, m in monitors(ctx).items()} }")
        shot(ctx, sc, f"restored-{app_id}", "DP-1")


H.SCENARIOS = [
    ("M1", "Overlays outlive their monitor", m1_overlays),
    ("M2", "Dock icon rects on every edge", m2_dock_rects),
    ("M3", "Bar auto-hide per monitor", m3_coverage),
    ("M4", "Minimized window of an unplugged monitor", m4_minimize),
]
H.SHARDS = [[s] for s, _, _ in H.SCENARIOS]
H.PARTS = {}

if __name__ == "__main__":
    sys.exit(H.main())
