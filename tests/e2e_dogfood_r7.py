#!/usr/bin/env python3
"""Headless-Hyprland regression suite for dogfooding round 7 (menu bar menus and the window switcher):
  R1 Help menu search: Up/Down move the highlighted result and Return / keypad Enter run it
  R2 Help menu without a query: Return runs the row the arrow keys highlighted
  R3 Menu bar menus are wide enough for their longest label
  R4 Window switcher with a single window shows a normal title in full, a huge one stays bounded
  python3 -I tests/e2e_dogfood_r7.py --out <dir> [--src <MacShell dir>]
"""
from __future__ import annotations

import importlib.util
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("dogfood", Path(__file__).resolve().parent / "e2e_dogfood_fixes.py")
dog = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = dog
spec.loader.exec_module(dog)
e2e = dog.e2e
e2e.__file__ = __file__

WIKI = "xdg-open https://wiki.hypr.land"
DOCS = "xdg-open https://quickshell.org/docs"


def stub_count(ctx, line: str) -> int:
    log = ctx.L / "stubs.log"
    return log.read_text(errors="replace").count(line) if log.exists() else 0


def open_menu(ctx, steps: int) -> bool:
    """Open the menu bar from the keyboard and walk `steps` titles to the right (5 = Window, 6 = Help)."""
    ctx.move_neutral()
    ctx.focus("fw-alpha")
    time.sleep(0.3)
    ctx.ipc("menubar", "focus")
    ok, _ = ctx.wait(ctx.menu_open, 3.0, 0.05)
    time.sleep(0.5)
    for _ in range(steps):
        ctx.inp.key("Right")
        time.sleep(0.4)
    return bool(ok)


def close_menu(ctx) -> None:
    for _ in range(3):
        if not ctx.menu_open():
            return
        ctx.inp.key("Escape")
        time.sleep(0.4)


def ends_in_ellipsis(ctx, region):
    """(elided?, detail) for the last dark-on-light text run in `region`: an ellipsis is only a few rows of ink high."""
    import numpy as np

    ink = np.asarray(ctx.grab(region).convert("RGB")).max(axis=2) < 120
    cols = np.flatnonzero(ink.any(axis=0))
    if len(cols) == 0:
        return None, "no text"
    tail = ink[:, max(0, cols[-1] - 7):cols[-1] + 1]
    rows = int(tail.any(axis=1).sum())
    return rows <= 4, {"text_x": [int(region[0] + cols[0]), int(region[0] + cols[-1])], "tail_rows": rows}


def r1_help_search_keys(ctx, sc):
    for mode in ("dark", "light"):
        dog.set_theme(ctx, mode)
        # "help" lists: fw-alpha Help, Search..., Hyprland Wiki, Hyprland Keybinds, Reload..., Quickshell Documentation
        for name, keys, enter, want in (("Down", ["Down", "Down"], "Return", WIKI), ("Up", ["Up"], "KP_Enter", DOCS)):
            open_menu(ctx, 6)
            ctx.inp.type("help")
            time.sleep(0.6)
            before, others = stub_count(ctx, want), stub_count(ctx, "xdg-open")
            for k in keys:
                ctx.inp.key(k)
                time.sleep(0.15)
            time.sleep(0.2)
            sc.shot(f"help-search-{name}-{mode}", (300, 0, 700, 330))
            ctx.inp.key(enter)
            ctx.wait(lambda: stub_count(ctx, want) > before, 2.5, 0.05)
            sc.check(f"{mode}: {name} then {enter} runs only the highlighted result",
                     stub_count(ctx, want) == before + 1 and stub_count(ctx, "xdg-open") == others + 1,
                     f"{want}: {before} -> {stub_count(ctx, want)}")
            sc.check(f"{mode}: the menu closes after {enter}", ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.05)[0])
            close_menu(ctx)


def r2_help_return_without_query(ctx, sc):
    for enter in ("Return", "KP_Enter"):
        open_menu(ctx, 6)
        before = stub_count(ctx, DOCS)
        ctx.inp.key("Up")
        time.sleep(0.3)
        sc.shot(f"help-row-{enter}", (300, 0, 700, 330))
        ctx.inp.key(enter)
        ctx.wait(lambda: stub_count(ctx, DOCS) > before, 2.5, 0.05)
        sc.check(f"{enter} runs the highlighted Help row", stub_count(ctx, DOCS) == before + 1)
        close_menu(ctx)
    open_menu(ctx, 6)
    ctx.inp.key("Return")
    time.sleep(0.4)
    sc.check("Return without a highlighted row leaves the menu open", ctx.menu_open())
    close_menu(ctx)


def r3_menu_labels(ctx, sc):
    for mode in ("dark", "light"):
        dog.set_theme(ctx, mode)
        open_menu(ctx, 5)
        sc.shot(f"window-menu-{mode}", (240, 0, 660, 700))
        if mode == "light":
            for label, y in (("Bottom Left Quarter", 337), ("Bottom Right Quarter", 363)):
                elided, detail = ends_in_ellipsis(ctx, (300, y, 400, 22))
                sc.check(f"Window menu shows '{label}' in full", elided is False, detail)
        close_menu(ctx)


def r4_switcher_title(ctx, sc):
    for w in ctx.wins.values():
        w.proc.p.terminate()
    ctx.wait(lambda: not ctx.clients(), 5.0, 0.05)
    band = (900, 637, 760, 18)
    for title, fits in (("Quarterly Report 2026.odt", True), ("A very long document title " * 6, False)):
        win = e2e.FakeWin(ctx, "fw-single", title.strip(), "d8d8e0", (900, 700))
        ctx.wait(lambda: ctx.client("fw-single"), 5.0, 0.05)
        time.sleep(0.8)
        for mode in ("dark", "light"):
            dog.set_theme(ctx, mode)
            ctx.move_neutral()
            ctx.ipc("switcher", "next")
            time.sleep(1.2)
            sc.shot(f"single-{'normal' if fits else 'huge'}-{mode}", (900, 500, 760, 220))
            if mode == "light":
                elided, detail = ends_in_ellipsis(ctx, band)
                if fits:
                    sc.check("A normal title is shown in full", elided is False, detail)
                else:
                    sc.check("A huge title is elided inside a bounded panel",
                             elided is True and detail["text_x"][1] - detail["text_x"][0] <= 420, detail)
            ctx.ipc("switcher", "cancel")
            time.sleep(0.5)
        win.proc.p.terminate()
        ctx.wait(lambda: not ctx.client("fw-single"), 5.0, 0.05)


e2e.SCENARIOS = [
    ("R1", "Help search results from the keyboard", r1_help_search_keys),
    ("R2", "Help menu Return without a query", r2_help_return_without_query),
    ("R3", "Menu bar menu labels are not cut off", r3_menu_labels),
    ("R4", "Window switcher title with one window", r4_switcher_title),
]
e2e.SHARDS = [["R1"], ["R2", "R3"], ["R4"]]          # independent stacks, run in parallel

if __name__ == "__main__":
    sys.exit(e2e.main())
