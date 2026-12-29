#!/usr/bin/env python3
"""Headless-Hyprland end-to-end regression suite for desktop dogfooding fixes:
  B1 Desktop right-click menu dismisses on window open, window focus, and shell popovers
  B2 Settings -> Displays selects the active enabled monitor instead of a disabled output
  B3 Control Center -> Edit Controls Suggested two-line tiles keep clean bottom padding
  B4 Dock folder stack Light Mode pills, List header/thumbnails, and Left vertical Dock mirroring/tail
  B5 Zero QML runtime warnings across cold start, notification updates, and live config reload
  B6 Activity Monitor keyboard control (Tab, arrows, Escape) raises no QML warning
  B7 Settings -> Displays shows the current mode even when the display does not advertise it
  B8 Settings -> Storage bar covers the whole used space, not only the listed folders
  B9 Settings -> Battery hides the charge level on a computer without a battery
  B10 Notification Center: a long app name ends before the time stamp
  B11 Dock stays magnified under a resting pointer after the first click on a folder
  B12 Dock folder list tells file types apart and says when the folder is empty
  B13 Live transcription follows the system language and keeps the Stop button readable in light mode
  python3 -I tests/e2e_dogfood_fixes.py --out <dir> [--src <MacShell dir>]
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
spec = importlib.util.spec_from_file_location(
    "e2e", Path(__file__).resolve().parent / "e2e_interactive_hyprland.py"
)
e2e = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = e2e
spec.loader.exec_module(e2e)
e2e.__file__ = __file__

SW, SH = e2e.SW, e2e.SH
FOLDER_BOTTOM = (1677, 1400)
MENU_BOTTOM = (1590, 1150, 180, 170)
MENU_VIEW_BOTTOM = {"fan": (1650, 1171), "grid": (1650, 1193), "list": (1650, 1215)}
harness_prepare = e2e.prepare


def prepare(work, *rest):
    out = harness_prepare(work, *rest)
    from PIL import Image

    desktop = work / "home/Desktop"
    desktop.mkdir(parents=True, exist_ok=True)
    (desktop / "Readme Notes.txt").write_text("Desktop notes\n")
    (desktop / "Projects").mkdir(exist_ok=True)

    downloads = work / "home/Downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    older = [
        ("Archive-2026.tar.gz", None),
        ("Budget-Notes.txt", None),
        ("Reference-Docs", "dir"),
    ]
    for idx, (name, kind) in enumerate(older):
        p = downloads / name
        if kind == "dir":
            p.mkdir(exist_ok=True)
            (p / "inside.txt").write_text("ok\n")
        else:
            p.write_text("sample content\n")
        os.utime(p, (1_700_000_010 + idx, 1_700_000_010 + idx))

    photos = [
        ("Photo-1.png", (242, 78, 68)),
        ("Photo-2.png", (56, 168, 246)),
        ("Photo-3.png", (72, 212, 114)),
    ]
    for idx, (name, rgb) in enumerate(photos):
        p = downloads / name
        Image.new("RGB", (160, 120), rgb).save(p)
        os.utime(p, (1_700_000_100 + idx, 1_700_000_100 + idx))

    cfg = work / "home/.config/macdock/settings.json"
    cfg.write_text(
        json.dumps(dict(json.loads(cfg.read_text()), hideMode="never")) + "\n"
    )
    return out


def cfg_file(rel: str) -> Path:
    return Path(os.environ["XDG_CONFIG_HOME"]) / rel


def dock_config() -> dict:
    return json.loads(cfg_file("macdock/settings.json").read_text())


def set_theme(ctx, mode: str) -> bool:
    if dock_config().get("appearanceMode") == mode:
        return True
    ctx.ipc("settings", "pane", "appearance")
    surf, _ = ctx.wait(lambda: e2e.settings_surface(ctx), 5.0, 0.05)
    if not surf:
        return False
    time.sleep(0.45)
    surf = e2e.settings_surface(ctx) or surf
    rx_off = 275 if mode == "light" else 175
    ctx.inp.click(int(surf["x"] + surf["w"] - rx_off), int(surf["y"] + 115))
    ok, _ = ctx.wait(
        lambda: dock_config().get("appearanceMode") == mode, 3.0, 0.05
    )
    time.sleep(0.35)
    if e2e.settings_surface(ctx):
        ctx.ipc("settings", "toggle")
        ctx.wait(lambda: e2e.settings_surface(ctx) is None, 3.0, 0.05)
    time.sleep(0.35)
    return bool(ok)


def set_folder_view_bottom(ctx, view: str) -> bool:
    ctx.inp.key("Escape")
    ctx.move_neutral()
    time.sleep(0.45)
    ctx.inp.move(*FOLDER_BOTTOM)
    time.sleep(0.45)
    idle = ctx.grab(MENU_BOTTOM)
    ctx.inp.click(*FOLDER_BOTTOM, "r")
    ctx.wait_change(MENU_BOTTOM, idle, 4.0, 3000)
    ctx.wait_settle(MENU_BOTTOM, 2.0)
    ctx.inp.move(*MENU_VIEW_BOTTOM[view])
    time.sleep(0.2)
    ctx.wait_settle(MENU_BOTTOM, 2.0)
    ctx.inp.click(*MENU_VIEW_BOTTOM[view])
    ok, _ = ctx.wait(
        lambda: (dock_config().get("dockFolders") or [{}])[0].get("view", "fan") == view,
        3.0,
        0.05,
    )
    time.sleep(0.35)
    return bool(ok)


def move_fakewins_to_ws(ctx, ws: str) -> None:
    for _, (app_id, *_rest) in e2e.WIN.items():
        ctx.hl(
            f'hl.dispatch(hl.dsp.window.move({{ workspace = "{ws}", follow = false, window = "class:^{app_id}$" }}))'
        )
    time.sleep(0.35)


def surf_box(surf: dict) -> tuple[int, int, int, int]:
    x0 = max(0, int(surf["x"]))
    y0 = max(0, int(surf["y"]))
    return (x0, y0, min(SW - x0, int(surf["w"])), min(SH - y0, int(surf["h"])))


def detect_left_dock_bounds(ctx) -> tuple[int, int]:
    import numpy as np

    y_start = 140
    strip = np.asarray(ctx.grab((6, y_start, 82, SH - y_start - 20)), dtype=np.int16)
    bg_col = strip[:, -5:, :].mean(axis=1, keepdims=True)
    diff = np.abs(strip[:, 8:60, :] - bg_col).max(axis=2)
    active = (diff > 24).sum(axis=1) > 12
    # Pick longest contiguous vertical run (the Dock pill itself)
    best_len, best_seg = 0, (243 - y_start, 1225 - y_start)
    cur_start = None
    for idx, val in enumerate(active):
        if val and cur_start is None:
            cur_start = idx
        elif not val and cur_start is not None:
            if idx - cur_start > best_len:
                best_len = idx - cur_start
                best_seg = (cur_start, idx - 1)
            cur_start = None
    if cur_start is not None and len(active) - cur_start > best_len:
        best_len = len(active) - cur_start
        best_seg = (cur_start, len(active) - 1)
    if best_len < 200:
        return (243, 1225)
    return (best_seg[0] + y_start, best_seg[1] + y_start)


def b1_desktop_context_dismiss(ctx, sc):
    move_fakewins_to_ws(ctx, "2")
    ctx.move_neutral()
    time.sleep(0.6)

    # 0. A notification banner is no reason to close the menu
    ctx.inp.click(1180, 470, "r")
    ctx.wait(lambda: ctx.layer("macdesktopmenu") is not None, 3.0, 0.05)
    time.sleep(0.3)
    subprocess.run(["notify-send", "-a", "Chat", "New message", "Hello"], timeout=5, check=True)
    time.sleep(0.9)
    sc.shot("b1-desktop-menu-with-banner", (760, 0, SW - 760, 900))
    sc.check("Desktop context menu stays open when a notification banner appears",
             ctx.layer("macdesktopmenu") is not None)
    ctx.inp.key("Escape")
    ctx.ipc("notifications", "clear")
    ctx.wait(lambda: ctx.layer("macdesktopmenu") is None, 3.0, 0.05)
    time.sleep(0.4)

    # 1. Right-click Desktop, then open System Settings over it
    ctx.inp.click(1180, 470, "r")
    opened1, _ = ctx.wait(lambda: ctx.layer("macdesktopmenu") is not None, 3.0, 0.05)
    sc.check("Desktop context menu opens on right-click", bool(opened1))
    time.sleep(0.3)

    ctx.ipc("settings", "pane", "general")
    surf, _ = ctx.wait(lambda: e2e.settings_surface(ctx), 5.0, 0.05)
    time.sleep(0.55)
    sc.shot("b1-desktop-menu-vs-settings", (760, 320, 1040, 760))
    still_up_settings = ctx.layer("macdesktopmenu") is not None
    sc.check(
        "Desktop context menu dismisses when Settings opens",
        surf is not None and not still_up_settings,
        {"settings": surf is not None, "macdesktopmenu": ctx.layer("macdesktopmenu")},
    )
    if still_up_settings:
        ctx.inp.key("Escape")
        time.sleep(0.25)
    if e2e.settings_surface(ctx):
        ctx.ipc("settings", "toggle")
        ctx.wait(lambda: e2e.settings_surface(ctx) is None, 3.0, 0.05)
    time.sleep(0.35)

    # 2. Right-click Desktop, then open Spotlight
    ctx.inp.click(1240, 430, "r")
    ctx.wait(lambda: ctx.layer("macdesktopmenu") is not None, 3.0, 0.05)
    time.sleep(0.3)
    ctx.ipc("spotlight", "toggle")
    ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.05)
    time.sleep(0.45)
    sc.shot("b1-desktop-menu-vs-spotlight", (760, 130, 1040, 740))
    still_up_spot = ctx.layer("macdesktopmenu") is not None
    sc.check(
        "Desktop context menu dismisses when Spotlight opens",
        not still_up_spot,
        ctx.layer("macdesktopmenu"),
    )
    ctx.inp.key("Escape")
    time.sleep(0.25)
    if ctx.layer("macspot") is not None or ctx.layer("macdesktopmenu") is not None:
        ctx.inp.key("Escape")
        time.sleep(0.25)

    # 3. Right-click Desktop on workspace 1, then switch to workspace 2 (where app windows live)
    ctx.inp.click(1420, 520, "r")
    ctx.wait(lambda: ctx.layer("macdesktopmenu") is not None, 3.0, 0.05)
    time.sleep(0.3)
    ctx.hl('hl.dispatch(hl.dsp.focus({ workspace = "2" }))')
    time.sleep(0.55)
    sc.shot("b1-desktop-menu-vs-workspace-switch", (0, 0, SW, 1080))
    still_up_ws = ctx.layer("macdesktopmenu") is not None
    sc.check(
        "Desktop context menu dismisses when switching to another workspace",
        not still_up_ws,
        ctx.layer("macdesktopmenu"),
    )
    if still_up_ws:
        ctx.inp.key("Escape")
        time.sleep(0.25)
    ctx.hl('hl.dispatch(hl.dsp.focus({ workspace = "1" }))')
    time.sleep(0.35)
    move_fakewins_to_ws(ctx, "1")


def b2_settings_displays_primary(ctx, sc):
    import numpy as np

    ctx.ipc("settings", "pane", "displays")
    surf, _ = ctx.wait(lambda: e2e.settings_surface(ctx), 5.0, 0.05)
    sc.check("Displays pane opened", surf is not None)
    if not surf:
        return
    time.sleep(0.9)
    surf = e2e.settings_surface(ctx) or surf
    box = surf_box(surf)
    sc.shot("b2-displays-initial-selection", box)

    # Active DP-1 monitor card sits on the left half of the arrangement canvas
    dp1_crop = np.asarray(
        ctx.grab((box[0] + 350, box[1] + 115, 160, 80)), dtype=np.float32
    )
    dp1_b_minus_r = float((dp1_crop[..., 2] - dp1_crop[..., 0]).mean())

    # Selected monitor controls card toggle switch on the right side (macOS green #30D158 when ON)
    sw_crop = np.asarray(
        ctx.grab((box[0] + box[2] - 100, box[1] + 440, 84, 100)), dtype=np.float32
    )
    sw_on_px = int(
        ((sw_crop[..., 1] - np.maximum(sw_crop[..., 0], sw_crop[..., 2])) > 55).sum()
    )

    sc.info["dp1_canvas_b_minus_r"] = round(dp1_b_minus_r, 2)
    sc.info["selected_switch_on_green_px"] = sw_on_px
    sc.check(
        "Active display DP-1 is selected on the arrangement canvas",
        dp1_b_minus_r > 22.0,
        dp1_b_minus_r,
    )
    sc.check(
        "Selected display controls target an enabled monitor (switch ON)",
        sw_on_px > 200,
        sw_on_px,
    )

    ctx.ipc("settings", "toggle")
    ctx.wait(lambda: e2e.settings_surface(ctx) is None, 3.0, 0.05)
    time.sleep(0.35)


def open_cc_edit(ctx):
    ctx.move_neutral()
    base = e2e.cc_corner(ctx)
    ctx.ipc("controlcenter", "open")
    ctx.wait(ctx.menu_open, 3.0, 0.05)
    ctx.wait_change(e2e.CC_BOX, base, 2.0)
    panel = e2e.measure_cc_panel(ctx, base, e2e.cc_corner(ctx))
    if not panel:
        return None, base
    ctx.inp.click((panel[0] + panel[2]) // 2, panel[3] - 22)
    time.sleep(0.65)
    edit_panel = e2e.measure_cc_panel(ctx, base, ctx.grab(e2e.CC_BOX)) or panel
    return edit_panel, base


def b3_cc_edit_suggested_tiles(ctx, sc):
    import numpy as np

    edit_panel, _ = open_cc_edit(ctx)
    sc.check("Control Center Edit Controls opened", edit_panel is not None, edit_panel)
    if not edit_panel:
        return
    ex0, ey0, ex1, ey1 = edit_panel
    crop_box = (
        max(0, ex0 - 16),
        max(0, ey0 - 12),
        min(SW - max(0, ex0 - 16), (ex1 - ex0) + 32),
        min(SH - max(0, ey0 - 12), (ey1 - ey0) + 28),
    )
    sc.shot("b3-cc-edit-dark", crop_box)

    # Measure bottom clearance below 2-line "Keyboard Brightness" text inside first Suggested tile.
    # Reset/Done row is 28px high above 14px bottom pad, with 10px spacing -> Suggested tile bottom ~ ey1 - 52.
    sug_bottom_y = ey1 - 52
    scan_y0 = sug_bottom_y - 54
    col_strip = np.asarray(
        ctx.grab((ex0 + 28, scan_y0, 44, 54)), dtype=np.int16
    )
    bright_text_rows = np.nonzero((col_strip.min(axis=2) > 165).any(axis=1))[0]
    lowest_text_rel = int(bright_text_rows.max()) if len(bright_text_rows) else 53
    clearance_px = 54 - 1 - lowest_text_rel
    sc.info["cc_edit_panel_height"] = ey1 - ey0
    sc.info["suggested_tile1_bottom_clearance_px"] = clearance_px
    sc.check(
        "Suggested two-line tile keeps >= 11px bottom clearance above rounded border",
        clearance_px >= 11,
        {"clearance_px": clearance_px, "panel_height": ey1 - ey0},
    )

    # The whole search capsule takes the click, not only the line of text in it
    results = (ex0 + 8, ey1 - 172, ex1 - ex0 - 16, 130)
    before = np.asarray(ctx.grab(results), dtype=np.int16)
    ctx.inp.click(ex0 + 30, ey1 - 191 + 12)
    ctx.inp.type("zzz", 40)
    time.sleep(0.6)
    sc.shot("b3-cc-edit-search", crop_box)
    changed = float((np.abs(np.asarray(ctx.grab(results), dtype=np.int16) - before).max(axis=2) > 30).mean())
    sc.check("A click on the edge of the search field focuses it instead of closing the panel",
             ctx.menu_open() and changed > 0.1, {"open": ctx.menu_open(), "changed": changed})
    ctx.inp.key("Escape")
    time.sleep(0.3)

    ctx.inp.key("Escape")
    time.sleep(0.3)
    if ctx.menu_open():
        ctx.inp.key("Escape")
        ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.05)

    # Capture Light Mode Edit Controls too
    set_theme(ctx, "light")
    edit_light, _ = open_cc_edit(ctx)
    if edit_light:
        lx0, ly0, lx1, ly1 = edit_light
        sc.shot(
            "b3-cc-edit-light",
            (
                max(0, lx0 - 16),
                max(0, ly0 - 12),
                min(SW - max(0, lx0 - 16), (lx1 - lx0) + 32),
                min(SH - max(0, ly0 - 12), (ly1 - ly0) + 28),
            ),
        )
    ctx.inp.key("Escape")
    time.sleep(0.3)
    if ctx.menu_open():
        ctx.inp.key("Escape")
        ctx.wait(lambda: not ctx.menu_open(), 2.0, 0.05)
    set_theme(ctx, "dark")


def b4_dock_stack_and_vertical_dock(ctx, sc):
    import numpy as np

    move_fakewins_to_ws(ctx, "2")
    ctx.ipc("dock", "position", "bottom")
    time.sleep(0.5)

    # 1. Light Mode Bottom Dock Fan view
    set_theme(ctx, "light")
    ctx.move_neutral()
    time.sleep(0.4)
    ctx.inp.click(*FOLDER_BOTTOM)
    time.sleep(0.85)
    sc.shot("b4-bottom-fan-light", (1380, 880, 430, 550))
    fan_lbl_crop = np.asarray(ctx.grab((1520, 1000, 125, 320)), dtype=np.int16)
    light_pill_px = int((fan_lbl_crop.min(axis=2) > 210).sum())
    dark_pill_px = int((fan_lbl_crop.max(axis=2) < 60).sum())
    sc.info["light_fan_frosted_pill_px"] = light_pill_px
    sc.info["light_fan_dark_pill_px"] = dark_pill_px
    sc.check(
        "Light Mode Fan stack uses light frosted label pills instead of dark pills",
        light_pill_px > 2500 and dark_pill_px < light_pill_px / 10,      # the dark pixels are the text
        {"frosted_px": light_pill_px, "dark_px": dark_pill_px},
    )
    ctx.inp.key("Escape")
    time.sleep(0.35)

    # 2. Light Mode Bottom Dock List view (right-aligned header link + image thumbnails)
    set_folder_view_bottom(ctx, "list")
    ctx.move_neutral()
    time.sleep(0.45)
    list_box = (1515, 1000, 325, 365)
    bg_list = np.asarray(ctx.grab(list_box), dtype=np.int16)
    ctx.inp.click(*FOLDER_BOTTOM)
    time.sleep(0.85)
    fg_list = np.asarray(ctx.grab(list_box), dtype=np.int16)
    sc.shot("b4-bottom-list-light", (1500, 990, 350, 435))

    panel_mask = np.abs(fg_list - bg_list).max(axis=2) > 22
    ys, xs = np.nonzero(panel_mask)
    if len(xs) > 2000:
        px0, py0, px1 = int(xs.min()), int(ys.min()), int(xs.max())
        # Right third of the 272px List header row should contain accent-blue "Open ↗" link
        hdr_right = fg_list[py0 + 6 : py0 + 30, max(0, px1 - 88) : px1 - 8, :]
        hdr_right_blue = int(((hdr_right[..., 2] - hdr_right[..., 0]) > 65).sum())
        # Top 3 rows ONLY (Photo-3.png, Photo-2.png, Photo-1.png; stops above row 4 Reference-Docs)
        icon_col = fg_list[py0 + 32 : py0 + 116, px0 + 8 : px0 + 34, :]
        sat = icon_col.max(axis=2) - icon_col.min(axis=2)
        thumb_sat_px = int((sat > 80).sum())
    else:
        hdr_right_blue = 0
        thumb_sat_px = 0
    sc.info["list_header_right_blue_px"] = hdr_right_blue
    sc.info["list_image_thumbnail_sat_px"] = thumb_sat_px
    sc.check(
        "List stack header right-aligns the Open action link",
        hdr_right_blue > 20,
        hdr_right_blue,
    )
    sc.check(
        "List stack renders real image thumbnails for image files",
        thumb_sat_px > 60,
        thumb_sat_px,
    )

    set_folder_view_bottom(ctx, "fan")
    set_theme(ctx, "dark")

    # 3. Left Vertical Dock: context menu tail & mirrored Fan stack
    ctx.ipc("dock", "position", "left")
    time.sleep(0.95)
    ctx.move_neutral()
    time.sleep(0.4)
    pill_y0, pill_y1 = detect_left_dock_bounds(ctx)
    sc.info["left_dock_pill_y"] = [pill_y0, pill_y1]

    app0_pt = (44, pill_y0 + 38)
    folder_left_pt = (44, pill_y1 - 94)

    # Grab clean background right next to Left Dock before opening context menu
    probe_box = (86, max(28, pill_y0 - 20), 310, 340)
    bg_menu = np.asarray(ctx.grab(probe_box), dtype=np.int16)
    ctx.inp.move(*app0_pt)
    time.sleep(0.35)
    ctx.inp.click(*app0_pt, "r")
    time.sleep(0.65)
    fg_menu = np.asarray(ctx.grab(probe_box), dtype=np.int16)
    sc.shot("b4-left-dock-ctxmenu", (0, max(28, pill_y0 - 24), 410, 360))

    menu_diff = np.abs(fg_menu - bg_menu).max(axis=2) > 18
    row_counts = menu_diff.sum(axis=1)
    active_menu_rows = np.nonzero(row_counts > 0)[0]
    if len(active_menu_rows) >= 20:
        bottom_band = row_counts[active_menu_rows[-10:]]
        narrow_tail_rows = int(((bottom_band > 0) & (bottom_band <= 38)).sum())
    else:
        narrow_tail_rows = 99
    sc.info["left_ctxmenu_narrow_tail_rows"] = narrow_tail_rows
    sc.check(
        "Left vertical Dock context menu has no orphaned downward bottom tail",
        narrow_tail_rows == 0,
        narrow_tail_rows,
    )

    ctx.inp.key("Escape")
    ctx.move_neutral()
    time.sleep(0.45)

    # Grab clean background right next to Left Dock before opening Fan stack
    fan_box_y0 = max(28, pill_y1 - 460)
    fan_probe = (84, fan_box_y0, 330, min(SH - fan_box_y0, 460))
    bg_fan = np.asarray(ctx.grab(fan_probe), dtype=np.int16)
    ctx.inp.click(*folder_left_pt)
    time.sleep(0.8)
    fg_fan = np.asarray(ctx.grab(fan_probe), dtype=np.int16)
    sc.shot("b4-left-dock-fan", (0, fan_box_y0, 450, min(SH - fan_box_y0, 475)))

    changed_fan = np.abs(fg_fan - bg_fan).max(axis=2) > 22
    sat_fan = (fg_fan.max(axis=2) - fg_fan.min(axis=2)) > 85
    colored_icons = changed_fan & sat_fan
    # Left strip near Left Dock (x = 84..184 -> cols 0..100) vs far right (x = 304..414 -> cols 220..330)
    near_dock_icon_px = int(colored_icons[:, :100].sum())
    far_right_icon_px = int(colored_icons[:, 220:].sum())
    sc.info["left_fan_icon_px"] = {
        "near_left_dock": near_dock_icon_px,
        "far_right": far_right_icon_px,
    }
    sc.check(
        "Left vertical Dock Fan stack anchors file icons beside the Left Dock",
        near_dock_icon_px > 350 and far_right_icon_px < 50,
        {"near_left_dock": near_dock_icon_px, "far_right": far_right_icon_px},
    )

    ctx.inp.key("Escape")
    time.sleep(0.3)
    ctx.ipc("dock", "position", "bottom")
    time.sleep(0.5)
    move_fakewins_to_ws(ctx, "1")


def b5_zero_qml_warnings_and_hotreload(ctx, sc):
    # Exercise notification delivery and synchronous tag replacement in MacBarHubBackend
    for step in ("Step 1", "Step 2"):
        subprocess.run(
            [
                "notify-send",
                "-a",
                "Sync",
                "-h",
                "string:x-dunst-stack-tag:dogfood-sync",
                "Backup Sync",
                step,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        time.sleep(0.25)

    mk = ctx.log_mark()
    hub_qml = cfg_file("quickshell/MacShell/MacBarHubBackend.qml")
    with open(hub_qml, "a", encoding="utf-8") as f:
        f.write("\n")
    reloaded, reload_ms = ctx.wait(
        lambda: any("Configuration Loaded" in ln for ln in ctx.log_since(mk)),
        15.0,
        0.05,
    )
    time.sleep(0.8)
    sc.shot("b5-post-hotreload-bar", (0, 0, SW, 120))
    ctx.ipc("notifications", "clear")
    time.sleep(0.3)

    all_cls = e2e.classify_log_warnings(ctx.log_since(0))
    sc.info["hot_reload_ms"] = reload_ms
    sc.info["qml_warnings"] = all_cls["qml_warnings"]
    sc.info["faults"] = all_cls["faults"]
    sc.check("Live QML configuration reload succeeded", bool(reloaded), reload_ms)
    sc.check(
        "Zero QML runtime or compile warnings across session and reload",
        len(all_cls["qml_warnings"]) == 0 and len(all_cls["faults"]) == 0,
        {"qml_warnings": all_cls["qml_warnings"], "faults": all_cls["faults"]},
    )


def b6_activity_keyboard(ctx, sc):
    ctx.ipc("activity", "open")
    opened, _ = ctx.wait(lambda: ctx.layer("macactivity") is not None, 4.0, 0.05)
    sc.check("Activity Monitor opened", bool(opened))
    time.sleep(0.9)
    mark = ctx.log_mark()
    for key in ("Tab", "Down", "Down", "Up"):
        ctx.inp.key(key)
        time.sleep(0.2)
    sc.shot("b6-activity-after-keys")
    warned = e2e.classify_log_warnings(ctx.log_since(mark))
    sc.check(
        "Tab and arrow keys raise no QML warning",
        not warned["qml_warnings"] and not warned["faults"],
        warned["qml_warnings"][:3],
    )
    ctx.inp.key("Escape")
    closed, _ = ctx.wait(lambda: ctx.layer("macactivity") is None, 3.0, 0.05)
    sc.check("Escape closes the Activity Monitor", bool(closed))


def settings_pane(ctx, sc, pane):
    """Opens the pane and returns its picture as an array (light theme, 1 px = 1 logical px)."""
    import numpy as np

    set_theme(ctx, "light")
    ctx.ipc("settings", "pane", pane)
    surf, _ = ctx.wait(lambda: e2e.settings_surface(ctx), 5.0, 0.05)
    # the display and disk values arrive from helper processes and fade in
    time.sleep(3.0)
    box = surf_box(e2e.settings_surface(ctx) or surf)
    sc.shot(f"{sc.sid.lower()}-{pane}", box)
    img = np.asarray(ctx.grab(box), dtype=np.int16)
    ctx.ipc("settings", "toggle")
    ctx.wait(lambda: e2e.settings_surface(ctx) is None, 3.0, 0.05)
    time.sleep(0.35)
    return img


def b7_displays_current_mode(ctx, sc):
    img = settings_pane(ctx, sc, "displays")
    # value column of the pop-ups, left of the up/down chevrons
    resolution, refresh = img[540:568, 610:742], img[582:610, 610:742]
    ink = {n: int((c.max(axis=2) < 110).sum()) for n, c in (("resolution", resolution), ("refresh", refresh))}
    sc.info["value_ink_px"] = ink
    sc.check("Resolution and refresh rate both show a value", min(ink.values()) > 10, ink)


def b8_storage_bar(ctx, sc):
    disk = os.statvfs(os.environ["HOME"])
    used = (disk.f_blocks - disk.f_bfree) / disk.f_blocks
    img = settings_pane(ctx, sc, "storage")
    bar = img[122, 278:764]
    filled = float((bar.max(axis=1) - bar.min(axis=1) > 40).mean())
    sc.info["used_share"], sc.info["filled_share"] = round(used, 3), round(filled, 3)
    sc.check("Coloured part of the bar matches the used share of the disk", abs(filled - used) < 0.06, sc.info)


def b9_battery_absent(ctx, sc):
    img = settings_pane(ctx, sc, "battery")
    # height of the first card, measured on its white margin left of the text
    white = (img[:, 270] > 250).all(axis=1)
    top = int(white[50:].argmax()) + 50
    height = int((~white[top:]).argmax())
    sc.info["first_card_height"] = height
    sc.check("Without a battery the first card only holds the energy mode", 40 <= height <= 75, height)


def b10_notification_time(ctx, sc):
    import numpy as np

    ctx.ipc("notifications", "clear")
    time.sleep(1.2)
    subprocess.run(["notify-send", "-a", "Update Manager With A Very Long Application Name", "Kernel", "Ready"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    # "now" is too short to collide, "1m ago" is not; the label follows the minute clock
    ripe = time.time() + 60
    time.sleep(60 + 60 - ripe % 60 + 2)
    ctx.ipc("notifications", "open")
    time.sleep(1.4)
    sc.shot("b10-long-app-name", (2150, 30, 410, 330))
    row = np.asarray(ctx.grab((2380, 140, 150, 17)).convert("L"), dtype=np.int16)
    ink = (np.abs(row - np.median(row, axis=0)) > 45).any(axis=0)
    cols = np.flatnonzero(ink)
    gaps = np.diff(cols)
    near_time = [int(g) for c, g in zip(cols, gaps) if c > cols[-1] - 60]
    sc.info["gaps_before_time_px"] = near_time
    sc.check("A clear gap separates the app name from the time stamp", max(near_time, default=0) >= 7, near_time)
    ctx.ipc("notifications", "close")
    time.sleep(0.4)


def b11_dock_magnified_after_click(ctx, sc):
    import numpy as np

    move_fakewins_to_ws(ctx, "2")
    # Dock icons beside the folder; the opened fan does not cover them
    strip = (1380, 1366, 230, 70)
    ctx.move_neutral()
    time.sleep(0.8)
    rest = np.asarray(ctx.grab(strip), dtype=np.int16)
    ctx.inp.move(FOLDER_BOTTOM[0] - 3, FOLDER_BOTTOM[1])
    time.sleep(0.1)
    ctx.inp.move(*FOLDER_BOTTOM)
    time.sleep(0.8)
    hover = np.asarray(ctx.grab(strip), dtype=np.int16)
    ctx.inp.click(*FOLDER_BOTTOM)
    time.sleep(1.0)
    sc.shot("b11-first-click", (1380, 880, 430, 560))
    clicked = np.asarray(ctx.grab(strip), dtype=np.int16)
    diff = {n: round(float(np.abs(a - b).mean()), 2)
            for n, a, b in (("hover_rest", hover, rest), ("click_hover", clicked, hover))}
    sc.info["strip_diff"] = diff
    sc.check("Hovering the folder magnifies the Dock", diff["hover_rest"] > 3, diff)
    sc.check("The Dock keeps its magnification after the first click",
             diff["click_hover"] < diff["hover_rest"] * 0.3, diff)
    ctx.inp.move(1000, 600)
    time.sleep(0.8)
    left = round(float(np.abs(np.asarray(ctx.grab(strip), dtype=np.int16) - rest).mean()), 2)
    sc.check("The Dock shrinks again when the pointer leaves it with the folder open", left < diff["hover_rest"] * 0.3, left)
    ctx.inp.key("Escape")
    ctx.move_neutral()
    time.sleep(0.6)


def b12_stack_types_and_empty(ctx, sc):
    import numpy as np

    downloads = Path(os.environ["HOME"]) / "Downloads"
    downloads.rename(downloads.with_name("Downloads-full"))
    downloads.mkdir()
    names = ("notes.txt", "report.pdf", "song.mp3")
    for idx, name in enumerate(names):
        (downloads / name).write_text("x")
        os.utime(downloads / name, (1_700_000_010 + idx, 1_700_000_010 + idx))
    set_folder_view_bottom(ctx, "list")

    def open_list(name):
        """The list below its header row, as an array."""
        area = (1480, 1000, 400, 365)
        ctx.move_neutral()
        time.sleep(0.6)
        before = np.asarray(ctx.grab(area), dtype=np.int16)
        ctx.inp.click(*FOLDER_BOTTOM)
        time.sleep(1.1)
        after = np.asarray(ctx.grab(area), dtype=np.int16)
        sc.shot(name, (1480, 1000, 400, 440))
        ctx.inp.key("Escape")
        time.sleep(0.4)
        ys, xs = np.nonzero(np.abs(after - before).max(axis=2) > 22)
        if len(xs) < 2000:
            return None
        return after[int(ys.min()) + 34:, int(xs.min()):int(xs.max()) + 1]

    rows = open_list("b12-list-types")
    sc.check("The folder list opens", rows is not None)
    if rows is not None:
        icons = [rows[5 + 30 * i:23 + 30 * i, 17:35] for i in range(len(names))]
        delta = [round(float(np.abs(icons[a] - icons[b]).mean()), 1) for a, b in ((0, 1), (1, 2), (0, 2))]
        sc.info["icon_delta"] = delta
        sc.check("Text, PDF and audio files have different icons", min(delta) > 5, delta)

    for name in names:
        (downloads / name).unlink()
    body = open_list("b12-list-empty")
    ink = 0
    if body is not None:
        line = body[4:52, 40:-40].max(axis=2)
        # text on the dark panel; without the text the panel ends here and the Dock shows through
        ink = int((line > 100).sum()) if (line < 70).mean() > 0.7 else 0
    sc.info["empty_text_ink_px"] = ink
    sc.check("An empty folder says so", ink > 120, ink)
    set_folder_view_bottom(ctx, "fan")
    ctx.move_neutral()
    time.sleep(0.6)
    area = (1480, 1200, 400, 130)
    before = np.asarray(ctx.grab(area), dtype=np.int16)
    ctx.inp.click(*FOLDER_BOTTOM)
    time.sleep(1.1)
    sc.shot("b12-fan-empty", (1480, 1000, 400, 440))
    pill = np.abs(np.asarray(ctx.grab(area), dtype=np.int16) - before).max(axis=2) > 40
    width = int((pill.sum(axis=0) > 8).sum())
    # the folder name alone needs about 90 px
    sc.check("The fan of an empty folder says so too", width > 120, width)
    ctx.inp.key("Escape")
    time.sleep(0.4)
    move_fakewins_to_ws(ctx, "1")


FAKE_TRANSCRIBER = """import json, sys
STATE = {"state": "recording", "transcript": "", "summary": "", "file": "", "seconds": 73,
         "running": True, "available": True, "summaryAvailable": True}
if sys.argv[1:2] == ["client"]:
    print(json.dumps({"type": "ready"}), flush=True)
    for line in sys.stdin:
        msg = json.loads(line)
        if msg.get("cmd") != "subscribe":
            print(json.dumps({**STATE, "type": "done", "id": msg.get("id"), "ok": True}), flush=True)
else:
    print(json.dumps({**STATE, "ok": True}))
"""


def b13_transcribe_language_and_contrast(ctx, sc):
    import numpy as np

    cfg_file("quickshell/MacShell/assets/live-transcribe.py").write_text(FAKE_TRANSCRIBER)
    set_theme(ctx, "light")

    def stop_button(lang):
        """Cut-out of the red main button."""
        ctx.stop_shell()
        ctx.start_shell({"LANG": lang, "LC_ALL": lang})
        time.sleep(1.5)
        ctx.ipc("transcribe", "open")
        time.sleep(1.5)
        area = (SW - 640, 0, 640, 560)
        sc.shot(f"b13-{lang[:2]}", area)
        img = np.asarray(ctx.grab(area), dtype=np.int16)
        ctx.inp.key("Escape")
        time.sleep(0.5)
        red = (img[..., 0] > 200) & (img[..., 1] < 120) & (img[..., 2] < 120)
        rows = np.flatnonzero(red.sum(axis=1) > 40)
        if not len(rows):
            return None
        red[:rows[0]] = red[rows[-1] + 1:] = False
        cols = np.flatnonzero(red.any(axis=0))
        return img[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]

    english, german = stop_button("en_US.UTF-8"), stop_button("de_DE.UTF-8")
    sc.check("The recording shows a red main button", english is not None and german is not None)
    if english is None or german is None:
        return
    dark = int((english.max(axis=2) < 80).sum())
    sc.check("Symbol and label on the red button are white in light mode", dark == 0, dark)
    same = english.shape == german.shape and int((np.abs(english - german).max(axis=2) > 80).sum()) < 20
    sc.check("The button label follows the system language", not same,
             {"en": english.shape, "de": german.shape})


e2e.prepare = prepare
e2e.PARTS = {}
e2e.SCENARIOS = [
    ("B1", "Desktop context menu dismissal on window/popover focus", b1_desktop_context_dismiss),
    ("B2", "Settings Displays selects active primary monitor", b2_settings_displays_primary),
    ("B3", "Control Center Edit Controls Suggested tile layout", b3_cc_edit_suggested_tiles),
    ("B4", "Dock folder stack Light Mode, List thumbnails, and Left Dock mirroring", b4_dock_stack_and_vertical_dock),
    ("B5", "Zero QML warnings across cold start, notification update, and reload", b5_zero_qml_warnings_and_hotreload),
    ("B6", "Activity Monitor keyboard control", b6_activity_keyboard),
    ("B7", "Settings Displays shows an unadvertised current mode", b7_displays_current_mode),
    ("B8", "Settings Storage bar covers the used space", b8_storage_bar),
    ("B9", "Settings Battery without a battery", b9_battery_absent),
    ("B10", "Notification Center long app name and time stamp", b10_notification_time),
    ("B11", "Dock magnification after the first folder click", b11_dock_magnified_after_click),
    ("B12", "Dock folder list file types and empty folder", b12_stack_types_and_empty),
    ("B13", "Live transcription language and light mode contrast", b13_transcribe_language_and_contrast),
]
e2e.SHARDS = [["B1", "B2", "B3", "B4", "B5"], ["B6", "B7", "B8", "B9"], ["B10"], ["B11", "B12", "B13"]]

if __name__ == "__main__":
    sys.exit(e2e.main())
