#!/usr/bin/env python3
"""Headless-Hyprland checks for the live Dock glass, wallpaper picker, Quick Look and the sound popover (dogfooding round 16):
  D1 Dock glass, live and not: a window that has been still for a while shows its new colour through the Dock
  W1 Wallpaper picker: a click on a tile's star makes it a favourite, applies nothing and keeps the picker open
  W2 Wallpaper picker: Enter on the number pad applies the selected picture and closes the picker
  Q1 Quick Look: the keyboard scrolls a long text, also after a click into it, and a missing file is named in words
  A1 Sound popover: an app that is muted or at 0 % shows a crossed-out speaker and 0 %
  python3 -I tests/e2e_dogfood_r16.py --out <dir> [--src <MacShell dir>]
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("r14", HERE / "e2e_dogfood_r14.py")
r14 = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = r14
spec.loader.exec_module(r14)
dog, e2e, themes, open_picker = r14.dog, r14.e2e, r14.themes, r14.open_picker
e2e.__file__ = __file__

SW, SH = e2e.SW, e2e.SH
PICKER = r14.PICKER
DOCK = (880, 1372, 800, 66)             # inside the Dock, over the window of D1
QUIET_S = 9                             # longer than the capture burst (1.3 s) and several of the 2.5 s single shots after it


def d1_live_glass(ctx, sc):
    import numpy as np
    cfg, live = e2e.live_dock_config()
    orig = cfg.read_text()
    dog.move_fakewins_to_ws(ctx, "2")

    def tint():
        a = np.asarray(ctx.grab(DOCK), dtype=np.int16)
        return round(float((a[..., 0] - a[..., 2]).mean()), 1)       # red minus blue
    try:
        for name, on in (("live", True), ("off", False)):
            cfg.write_text(json.dumps(dict(json.loads(live), glassLive=on)) + "\n")
            e2e.reload_shell_config(ctx)
            w = ctx.window("GL", "fw-glass", "Glass", "c02020", (830, 1000), (900, 435))
            ctx.move_neutral()
            time.sleep(QUIET_S)
            seen = {"red": tint()}
            sc.shot(f"{name}-red", (780, 1100, 1000, 340))
            for col, rgb in (("blue", "2040d0"), ("red again", "c02020")):
                t0 = e2e.now()
                w.proc.send(f"color {rgb}")
                want = (lambda t: t < seen["red"] - 30) if col == "blue" else (lambda t: t > seen["red"] - 10)
                ok, ms = ctx.wait(lambda: want(tint()), 6.0, 0.05)
                seen[col] = tint()
                sc.info[f"{name}_{col}_ms"] = ms
                sc.shot(f"{name}-{col.replace(' ', '-')}", (780, 1100, 1000, 340))
                sc.check(f"the Dock glass ({name}) takes over {col} after {QUIET_S} s of rest", bool(ok), seen)
                time.sleep(QUIET_S)
            w.proc.send("quit")
            ctx.wins.pop("GL")
            time.sleep(1)
    finally:
        cfg.write_text(orig)
        dog.move_fakewins_to_ws(ctx, "1")
        e2e.reload_shell_config(ctx)


def settings(name: str) -> dict:
    return json.loads(dog.cfg_file(f"{name}/settings.json").read_text())


def favs() -> list[str]:
    return [Path(p).name for p in settings("macbar").get("wallpaperFavs") or []]


def tile(i: int) -> tuple[int, int, int, int]:
    """Cell i of the picker's grid (four columns)."""
    w = (PICKER[2] - 38) // 4
    h = round(w * 0.64)
    return PICKER[0] + 16 + i % 4 * w, PICKER[1] + 94 + i // 4 * h, w, h


def w1_star_click(ctx, sc):
    wall = settings("macbar")["wallpaperPath"]
    sc.check("the picker opens", open_picker(ctx))
    x, y, w, h = tile(1)                                    # e2e-green, [e2e-red]
    for want, what in ((["e2e-red.png"], "makes it a favourite"), ([], "takes it out again")):
        ctx.inp.move(x + w // 2, y + h // 2)
        ctx.inp.move(x + w - 24, y + 24)
        time.sleep(0.3)
        sc.shot(f"star-hover-{len(want)}", PICKER)
        ctx.inp.click()
        ctx.wait(lambda: favs() == want, 4.0, 0.05)
        e2e.steady(ctx, PICKER)
        sc.shot(f"star-clicked-{len(want)}", PICKER)
        sc.check(f"a click on the star {what}", favs() == want, favs())
        sc.check("the star keeps the picker open", ctx.layer("macwall") is not None)
        x, y, w, h = tile(0)                                # favourites come first
    sc.check("the star applies no wallpaper", settings("macbar")["wallpaperPath"] == wall, settings("macbar")["wallpaperPath"])
    ctx.inp.key("Escape")
    ctx.wait(lambda: ctx.layer("macwall") is None, 3.0, 0.05)


def w2_keypad_enter(ctx, sc):
    sc.check("the picker opens", open_picker(ctx))
    ctx.inp.key("Right")
    ctx.inp.key("KP_Enter")
    sc.check("Enter on the number pad closes the picker", ctx.wait(lambda: ctx.layer("macwall") is None, 3.0, 0.05)[0])
    got = lambda: Path(settings("macbar")["wallpaperPath"]).name
    ctx.wait(lambda: got() == "e2e-red.png", 4.0, 0.05)
    sc.check("it applies the selected picture", got() == "e2e-red.png", got())


QL = (SW // 2 - 340, SH // 2 - 240, 680, 480)


def q1_quick_look(ctx, sc):
    up = lambda: ctx.layer("macquicklook") is not None
    text = ctx.W / "home/Documents/long.txt"
    text.parent.mkdir(exist_ok=True)
    text.write_text("\n".join(f"Line {i} " + "word " * (i % 17) for i in range(400)))
    body = (QL[0] + 14, QL[1] + 60, QL[2] - 60, QL[3] - 110)        # without the scroll bar, which fades by itself

    def show(path):
        ctx.ipc("quicklook", "open", str(path))
        ctx.wait(up, 4.0, 0.05)
        time.sleep(0.8)
        ctx.move_neutral()
        return e2e.steady(ctx, body)

    def press(key):
        ctx.inp.key(key)
        time.sleep(0.4)
        return e2e.steady(ctx, body)
    for mode in ("dark", "light"):
        old = e2e.set_appearance(mode == "dark")
        try:
            e2e.reload_shell_config(ctx)
            top = show(text)
            sc.shot(f"text-{mode}", QL)
            for clicked in (False, True):
                where = "after a click into the text" if clicked else "right away"
                if clicked:
                    ctx.inp.click(SW // 2, SH // 2)
                    ctx.move_neutral()
                    time.sleep(0.3)
                now = top
                for key in ("Down", "Next", "End"):
                    new = press(key)
                    sc.check(f"{key} scrolls the text {where} ({mode})", ctx.diff(now, new) > 1500, ctx.diff(now, new))
                    now = new
                sc.shot(f"text-end-{mode}-{int(clicked)}", QL)
                now = press("Home")
                sc.check(f"Home goes back to the top {where} ({mode})", ctx.diff(now, top) < 200, ctx.diff(now, top))
            ctx.inp.key("Escape")
            sc.check(f"Escape closes it ({mode})", ctx.wait(lambda: not up(), 3.0, 0.05)[0])
            time.sleep(0.6)
            show(ctx.W / "home/Documents/nope.txt")
            sc.shot(f"missing-{mode}", QL)
            ctx.inp.key("Escape")
            ctx.wait(lambda: not up(), 3.0, 0.05)
        finally:
            e2e.restore_appearance(old)


SPEAKER = (2277, 14)                    # the speaker in the menu bar
WPCTL = "/usr/bin/wpctl"                # the suite's own wpctl on PATH is a stub


def a1_app_volume(ctx, sc):
    conf = Path(os.environ["XDG_CONFIG_HOME"]) / "wireplumber/wireplumber.conf.d"
    conf.mkdir(parents=True, exist_ok=True)
    off = ("alsa", "alsa-midi", "bluez", "bluez-midi", "bluez.seat-monitoring", "libcamera", "v4l2")
    (conf / "e2e.conf").write_text("wireplumber.profiles = { main = { "
                                   + ", ".join(f"monitor.{m} = disabled" for m in off) + " } }\n")
    for cmd in ("pipewire", "wireplumber"):
        ctx.children.append(subprocess.Popen([cmd], stdout=open(ctx.L / f"{cmd}.log", "w"), stderr=subprocess.STDOUT))
        ctx.wait(lambda: (Path(os.environ["XDG_RUNTIME_DIR"]) / "pipewire-0").exists(), 5.0, 0.05)
    time.sleep(1)
    for props in ('node.name=e2e-speaker node.description="Studio Speakers" media.class=Audio/Sink',
                  "node.name=spotify media.class=Stream/Output/Audio application.name=Spotify application.process.binary=spotify"):
        subprocess.run(["pw-cli", "create-node", "adapter", "{ factory.name=support.null-audio-sink object.linger=true "
                        "audio.position=[FL FR] %s }" % props], capture_output=True, timeout=10)
    time.sleep(1)
    status = subprocess.run([WPCTL, "status"], capture_output=True, text=True, timeout=10).stdout
    node = next((ln.split(".")[0].split()[-1] for ln in status.splitlines() if "Spotify" in ln), "")
    if not sc.check("the private PipeWire has the app's stream", node != "", status[-900:]):
        return
    wp = lambda *a: (subprocess.run([WPCTL, a[0], node, a[1]], check=True, timeout=10), time.sleep(0.5))
    for mode in ("dark", "light"):
        old = e2e.set_appearance(mode == "dark")
        try:
            e2e.reload_shell_config(ctx)
            wp("set-mute", "0")
            wp("set-volume", "1.0")
            ctx.move_neutral()
            area = (1900, 30, 600, 460)
            base = e2e.steady(ctx, area)
            ctx.inp.click(*SPEAKER)
            ctx.wait(ctx.menu_open, 4.0, 0.05)
            ctx.move_neutral()
            full = e2e.steady(ctx, area)
            sc.check(f"the sound popover opens ({mode})", ctx.diff(base, full) > 20000)
            seen = {}
            for name, args in (("full", ("set-volume", "1.0")), ("zero", ("set-volume", "0")), ("low", ("set-volume", "0.2")),
                               ("again", ("set-volume", "1.0")), ("muted", ("set-mute", "1"))):
                wp(*args)
                seen[name] = e2e.steady(ctx, area)
                sc.shot(f"{name}-{mode}", area)
            # Muted looks like 0 % (crossed-out speaker, empty track, "0%"), and neither looks like full volume.
            same = ctx.diff(seen["zero"], seen["muted"])
            sc.check(f"a muted app shows the same row as one at 0 % ({mode})", same < 60, same)
            sc.check(f"and not the row of full volume ({mode})", ctx.diff(seen["full"], seen["muted"]) > 200)
            icons = lambda name: seen[name].crop((228, 0, 248, area[3]))        # the column of speakers left of the sliders
            sc.check(f"0 % has another speaker than 20 % ({mode})", ctx.diff(icons("zero"), icons("low")) > 10,
                     ctx.diff(icons("zero"), icons("low")))
            ctx.inp.key("Escape")
            ctx.wait(lambda: not ctx.menu_open(), 3.0, 0.05)
        finally:
            wp("set-mute", "0")
            e2e.restore_appearance(old)


e2e.SCENARIOS = [
    ("D1", "Dock glass: colour change after a rest", d1_live_glass),
    ("W1", "Wallpaper picker: click on the star", w1_star_click),
    ("W2", "Wallpaper picker: Enter on the number pad", w2_keypad_enter),
    ("Q1", "Quick Look: keyboard scrolling, missing file", q1_quick_look),
    ("A1", "Sound popover: muted app and app at 0 %", a1_app_volume),
]
e2e.SHARDS = [["D1"], ["W1", "W2", "Q1"], ["A1"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
