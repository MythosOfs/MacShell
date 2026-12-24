#!/usr/bin/env python3
"""Desktop icons, stacks and menu on two private headless monitors (same stack, options and safety checks as
tests/e2e_interactive_hyprland.py, which this file only imports).

  worker-job --kind e2e --run-timeout 600 -- python3 -I tests/e2e_r13_w2_b.py --out <dir>"""
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # importing the harness must not leave a __pycache__ in the repo
HARNESS = Path(__file__).resolve().parent / "e2e_interactive_hyprland.py"
spec = importlib.util.spec_from_file_location("e2e_harness", HARNESS)
H = importlib.util.module_from_spec(spec)
sys.modules["e2e_harness"] = H
spec.loader.exec_module(H)
H.__file__ = str(Path(__file__).resolve())      # the harness starts itself again for the private stack: that has to be this file

EMPTY = H.NEUTRAL
MENU_LINK, MENU_STACKS, STACK_TRASH = (110, 38), (110, 71), (110, 49)      # rows of the menus, from the pointer
FILES = ("bild 1.png", "bild 2.png", "liste.md", "notiz.txt", "paket.zip")


class Desk:
    def __init__(self, ctx, sc):
        self.ctx, self.sc = ctx, sc
        self.dir = ctx.W / "home/Desktop"
        self.conf = ctx.W / "home/.config/macshell"

    def monitors(self):
        return {m["name"]: m for m in self.ctx.hypr("j/monitors") or []}

    def move(self, x, y, mon="DP-1"):
        """Pointer to a place on a monitor: the virtual pointer's range spans all monitors together."""
        ms = self.monitors()
        w = max(m["x"] + m["width"] for m in ms.values())
        h = max(m["y"] + m["height"] for m in ms.values())
        gx, gy = ms[mon]["x"] + x, ms[mon]["y"] + y
        self.ctx.inp.move(round(gx * H.SW / w), round(gy * H.SH / h))

    def click(self, x, y, mon="DP-1", btn="l"):
        self.move(x, y, mon)
        self.ctx.inp.click(btn=btn)

    def double(self, x, y, mon="DP-1"):
        self.click(x, y, mon)
        self.ctx.inp.click()

    def drag(self, a, b, mon="DP-1", drop=True):
        self.move(*a, mon)
        self.ctx.inp.cmd("down l")
        for i in range(1, 11):
            self.move(a[0] + (b[0] - a[0]) * i / 10, a[1] + (b[1] - a[1]) * i / 10, mon)
            time.sleep(0.03)
        if drop:
            self.ctx.inp.cmd("up l")

    def menu(self):
        """The monitor the right-click menu (or one of its sheets) is on."""
        layer = self.ctx.layer("macdesktopmenu")
        return layer["monitor"] if layer else None

    def open_menu(self, x, y, mon="DP-1"):
        self.click(x, y, mon, "r")
        ok = self.ctx.wait(lambda: self.menu() == mon, 3, 0.05)[0]
        time.sleep(0.4)
        return bool(ok)

    def grab(self, mon, region=(1000, 560, 560, 320)):
        m = self.monitors()[mon]
        return self.ctx.grab((m["x"] + region[0], m["y"] + region[1], *region[2:]))

    def names(self):
        return sorted(p.name for p in self.dir.iterdir())

    def clear(self):
        for p in self.dir.iterdir():
            p.rmdir() if p.is_dir() else p.unlink()
        self.ctx.wait(lambda: self.ctx.layer("macdesktop") is None, 5, 0.05)

    def fill(self):
        (self.dir / "Ordner").mkdir()
        for n in FILES:
            (self.dir / n).write_text(n)
        self.ctx.wait(lambda: self.ctx.layer("macdesktop"), 5, 0.05)
        time.sleep(1.2)

    def add_monitor(self):
        rule = 'hl.monitor({ output = "HDMI-1", mode = "%dx%d@60", position = "%dx0", scale = 1 })' % (H.SW, H.SH, H.SW)
        subprocess.run(["hyprctl", "eval", rule], capture_output=True, timeout=10)
        subprocess.run(["hyprctl", "output", "create", "headless", "HDMI-1"], capture_output=True, timeout=10)
        self.ctx.wait(lambda: any(x["monitor"] == "HDMI-1" and x["namespace"] == "macbar" for x in self.ctx.layers()), 10, 0.05)
        size = [self.monitors().get("HDMI-1", {}).get(k) for k in ("x", "width", "height", "scale")]
        if size != [H.SW, H.SW, H.SH, 1]:
            raise RuntimeError(f"second monitor has the wrong geometry: {size}")
        subprocess.run(["awww", "img", "--transition-type", "none", self.ctx.args["wall"]], capture_output=True, timeout=20)
        time.sleep(1.2)

    def remove_monitor(self):
        subprocess.run(["hyprctl", "output", "remove", "HDMI-1"], capture_output=True, timeout=10)
        self.ctx.wait(lambda: "HDMI-1" not in self.monitors(), 8, 0.05)
        time.sleep(1.0)


def cell(row):
    """Centre of the icon in a row of the rightmost column (48 px icons, 96 x 104 cells)."""
    return 2496, 42 + 104 * row + 34


def unplug(ctx, sc):
    """The monitor goes away while its menu, sheet or drag is open: nothing stays behind on the other one."""
    d = Desk(ctx, sc)
    for what in ("menu", "sheet", "drag"):
        d.add_monitor()
        if what == "drag":
            (d.dir / "a.txt").write_text("a")
            ctx.wait(lambda: any(x["monitor"] == "HDMI-1" and x["namespace"] == "macdesktop" for x in ctx.layers()), 5, 0.05)
            time.sleep(1.0)
            before = d.grab("HDMI-1", (2440, 42, 100, 104))
            d.drag(cell(0), (2000, 700), "HDMI-1", drop=False)
            time.sleep(0.3)
            ready = ctx.diff(before, d.grab("HDMI-1", (2440, 42, 100, 104))) > 200
        else:
            ready = d.open_menu(*EMPTY, "HDMI-1")
            if what == "sheet":
                d.click(EMPTY[0] + MENU_LINK[0], EMPTY[1] + MENU_LINK[1], "HDMI-1")
                time.sleep(0.8)
                ready = ready and d.menu() == "HDMI-1"
        sc.check(f"{what} is open on the second monitor", ready)
        d.remove_monitor()
        if what == "drag":
            ctx.inp.cmd("up l")
            d.clear()
        gone = ctx.wait(lambda: ctx.layer("macdesktop") is None, 3, 0.05)[0]
        sc.check(f"no desktop window stays on the empty desktop after the monitor left with its {what} open", bool(gone))
        sc.check(f"right click opens the menu after the monitor left with its {what} open", d.open_menu(*EMPTY))
        ctx.inp.key("Escape")
        ctx.wait(lambda: d.menu() is None and ctx.layer("macdesktop") is None, 3, 0.05)
        if not sc.checks[-1]["ok"]:
            H.reload_shell_config(ctx)
    sc.check("shell alive after the unplugging", ctx.qs_alive())


def stacks(ctx, sc):
    d = Desk(ctx, sc)
    d.fill()
    d.open_menu(*EMPTY)
    d.click(EMPTY[0] + MENU_STACKS[0], EMPTY[1] + MENU_STACKS[1])
    saved = lambda: json.loads((d.conf / "desktop-stacks.json").read_text()) if (d.conf / "desktop-stacks.json").exists() else None
    ctx.wait(saved, 3, 0.05)
    sc.check("Use Stacks is saved", saved() == {"useStacks": True, "groupBy": "kind"}, saved())
    time.sleep(0.6)
    column = (2440, 42, 110, 640)
    grouped = d.grab("DP-1", column)
    sc.check("shell restarts", H.reload_shell_config(ctx))
    ctx.wait(lambda: ctx.layer("macdesktop"), 5, 0.05)
    time.sleep(1.0)
    diff = ctx.diff(grouped, d.grab("DP-1", column))
    sc.check("the desktop is still stacked after a restart", 0 <= diff < 400, f"{diff} px differ")

    # rows: Ordner, bild (Images), liste + notiz (Documents), paket.zip; found by their order in the folder listing
    images, documents = cell(1), cell(2)
    d.add_monitor()
    base = {m: d.grab(m) for m in ("DP-1", "HDMI-1")}
    changed = lambda m: ctx.diff(base[m], d.grab(m)) > 20000
    d.double(*images)
    sc.check("a double click opens the stack", bool(ctx.wait(lambda: changed("DP-1"), 3, 0.05)[0]))
    time.sleep(0.4)
    sc.shot("dark-stack-two-monitors")
    sc.check("the open stack is only on its own monitor", not changed("HDMI-1"))
    d.click(1280, 662)
    time.sleep(0.4)
    sc.check("a click on the panel keeps it open", changed("DP-1"))
    d.click(*EMPTY)
    sc.check("a click beside the panel closes it", bool(ctx.wait(lambda: not changed("DP-1"), 3, 0.05)[0]))
    d.double(*images, "HDMI-1")
    sc.check("a stack opens on the second monitor", bool(ctx.wait(lambda: changed("HDMI-1"), 3, 0.05)[0]) and not changed("DP-1"))
    d.click(*EMPTY)
    sc.check("a click on the other monitor closes it", bool(ctx.wait(lambda: not changed("HDMI-1"), 3, 0.05)[0]))
    d.remove_monitor()

    d.open_menu(*documents)
    sc.shot("dark-stack-menu")
    d.click(documents[0] - 224 + STACK_TRASH[0], documents[1] + STACK_TRASH[1])
    ctx.wait(lambda: "liste.md" not in d.names(), 4, 0.05)
    sc.check("Move to Trash on a stack removes its files", d.names() == ["Ordner", "bild 1.png", "bild 2.png", "paket.zip"], d.names())
    trashed = sorted(p.name for p in (ctx.W / "home/.local/share/Trash/files").glob("*"))
    sc.check("and they are in the Trash", trashed == ["liste.md", "notiz.txt"], trashed)
    time.sleep(2.0)
    d.drag(cell(1), cell(0))
    ctx.wait(lambda: "bild 1.png" not in d.names(), 4, 0.05)
    inside = sorted(p.name for p in (d.dir / "Ordner").iterdir())
    sc.check("a stack dropped on a folder moves its files into it", inside == ["bild 1.png", "bild 2.png"], (inside, d.names()))


def rename_light(ctx, sc):
    d = Desk(ctx, sc)
    for p in (d.dir / "Ordner").iterdir():
        p.unlink()
    d.clear()
    (d.conf / "desktop-stacks.json").unlink(missing_ok=True)
    old = str(d.dir / "Ordner")
    meta = {"desktop.json": {"DP-1::Ordner": {"x": 2064, "y": 250}, "HDMI-1::Ordner": {"x": 100, "y": 250}},
            "desktop-colors.json": {old: "red"}, "desktop-glyphs.json": {old: "code"}, "desktop-emojis.json": {old: "🎄"}}
    d.conf.mkdir(parents=True, exist_ok=True)
    for f, v in meta.items():
        (d.conf / f).write_text(json.dumps(v))
    d.fill()
    H.set_appearance(False, ctx.args["wall_light"])
    sc.check("shell restarts in light mode", H.reload_shell_config(ctx))
    ctx.wait(lambda: ctx.layer("macdesktop"), 5, 0.05)
    time.sleep(1.0)
    icon = (2064 + 48, 250 + 34)
    sc.check("the folder's menu opens at its saved place", d.open_menu(*icon))
    sc.shot("light-folder-menu")
    d.click(icon[0] + 110, icon[1] + 60)      # Open, Quick Preview, Rename
    time.sleep(0.9)
    ctx.inp.type("paket.zip")
    ctx.inp.key("Return")
    time.sleep(0.8)
    sc.shot("light-rename-error")
    sc.check("a taken name is refused", "Ordner" in d.names() and d.menu() == "DP-1")
    ctx.inp.key("CTRL+a")
    ctx.inp.type("Neu")
    ctx.inp.key("Return")
    ctx.wait(lambda: (d.dir / "Neu").is_dir(), 4, 0.05)
    time.sleep(1.2)
    new = str(d.dir / "Neu")
    now = {f: json.loads((d.conf / f).read_text()) for f in meta}
    want = {f: {k.replace("Ordner", "Neu"): v for k, v in m.items()} for f, m in meta.items()}
    sc.check("the renamed folder keeps place, colour, symbol and emoji on both monitors", now == want and new in now["desktop-colors.json"], now)
    sc.shot("light-renamed")
    d.open_menu(*EMPTY)
    d.click(EMPTY[0] + MENU_LINK[0], EMPTY[1] + MENU_LINK[1])
    time.sleep(0.8)
    ctx.inp.type("/nowhere")
    ctx.inp.key("Return")
    time.sleep(0.8)
    sc.shot("light-link-error")
    ctx.inp.key("Escape")


def desktop(ctx, sc):
    for w in ctx.wins.values():
        w.proc.p.kill()
    ctx.wait(lambda: not ctx.clients(), 5, 0.05)
    Path(ctx.W / "home/Desktop").mkdir(exist_ok=True)
    unplug(ctx, sc)
    stacks(ctx, sc)
    rename_light(ctx, sc)
    faults = [ln for ln in ctx.log_since(sc.log_mark) if H.FAULT_RE.search(ln)]
    sc.check("no runtime errors in the shell log", not faults, faults[:3])


H.SCENARIOS = [("R13B", "desktop stacks, rename and monitor unplugging", desktop)]
H.SHARDS = [["R13B"]]
H.PARTS = {}

if __name__ == "__main__":
    sys.exit(H.main())
