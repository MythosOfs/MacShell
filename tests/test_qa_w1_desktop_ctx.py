"""QA-W1 regressions: desktop right-click menu on empty and filled desktops, and DesktopIcon label ellipsis/shadow."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MS = ROOT / "MacShell"


def read(name: str) -> str:
    return (MS / name).read_text(encoding="utf-8")


def block(text: str, start: str) -> str:
    k = text.index(start)
    line_end = text.index("\n", k)
    j = text.index("{", k) if "{" in text[k:line_end] else text.rindex("{", 0, k)
    i = text.rindex("\n", 0, j) + 1
    depth = 0
    while True:
        c = text[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[i:j + 1]
        j += 1


class DesktopContextMenuTests(unittest.TestCase):
    def setUp(self):
        self.desk = read("Desktop.qml")
        self.ov = read("DesktopContextOverlay.qml")

    def test_overlay_positions_menu_when_already_open_on_completion(self):
        ov = self.ov
        self.assertRegex(ov, r"function placeNow\(\)\s*\{[^}]*menu\.positionAt\(\);\s*menu\.placed\s*=\s*true;")
        self.assertRegex(ov, r"Component\.onCompleted:\s*if\s*\(ov\.ctx\.open\)\s*\{[^}]*placeNow\(\)")
        self.assertRegex(ov, r"visible:\s*ov\.ctx\.open\s*&&\s*placed")
        self.assertRegex(ov, r"function onShown\(\)\s*\{[\s\S]*?Qt\.callLater\(menu\.placeNow\)")

    def test_filled_desktop_click_away_closes_overlay_cleanly(self):
        ov = self.ov
        i = ov.index("z: 40")
        click_away = ov[i - 200:i + 350]
        self.assertIn("visible: ov.ctx.open", click_away)
        self.assertIn("enabled: ov.ctx.open", click_away)
        self.assertIn("onPressed: ov.ctx.item = undefined", click_away)
        # dctx.show opens the menu before emitting shown(); the overlay must still place itself on first mount.
        show = block(self.desk, "function show(it, mx, my)")
        self.assertLess(show.index("item = it"), show.index("shown()"))
        self.assertIn("Component.onCompleted: if (ov.ctx.open)", ov)

    def test_empty_desktop_uses_non_consuming_bind_without_surface(self):
        desk = self.desk
        # No permanent fullscreen catcher PanelWindow on an empty desktop (VRAM: a bare one costs >5 MiB).
        self.assertNotIn("macdesktopempty", desk)
        self.assertNotIn("id: emptyWin", desk)
        self.assertNotIn("id: emptyPtr", desk)
        self.assertIn("active: root.items.length > 0 || root.anySheetOpen || root.desktopMenuOpen || root.dragActive", desk)
        # Right-click only (mouse:273), non-consuming so left clicks and other layers pass through.
        self.assertIn("mouse:273", desk)
        self.assertIn("{ non_consuming = true }", desk)
        self.assertNotIn("mouse = true", desk)
        self.assertIn("Component.onDestruction", desk)
        # the bind asks for a window under the pointer before it starts a process (behaviour: e2e_desktop_menu_icons.py D4)
        lua = block(desk, "function syncEmptyBind(") + desk[desk.index("readonly property string emptyBindLua"):desk.index("function syncEmptyBind(")]
        self.assertEqual(desk.count("ipc call desktopmenu menu"), 1)
        self.assertLess(lua.index("hl.get_windows("), lua.index('hl.exec_cmd("qs -c MacShell ipc call desktopmenu menu")'))
        self.assertIn("if not (ok and over) then hl.exec_cmd(", lua)
        # the IPC target must not collide with shell.qml's "desktop" handler (duplicate targets: only one registers)
        self.assertEqual(read("ShellMain.qml").count('target: "desktopmenu"'), 0)
        self.assertNotIn("mouse:272", desk)
        self.assertIn("readonly property bool emptyBindWanted: root.items.length === 0 && !root.widgetsEditing", desk)
        self.assertIn('target: "desktopmenu"', desk)
        self.assertIn("function menu(): void { root.emptyMenuRequest(); }", desk)
        self.assertIn('if (name === "configreloaded") root.syncEmptyBind(true);', desk)

    def test_empty_desktop_hit_test_skips_widgets_windows_and_layers(self):
        desk = self.desk
        self.assertIn("function pointOverInteractiveWidget(x, y, screenName)", desk)
        self.assertIn("wd.interactiveRects(screenName)", desk)
        hit = block(desk, "function handleEmptyHit(text)")
        self.assertLess(hit.index("pointOverInteractiveWidget(lx, ly, screen.name)"), hit.index("openMenuAt"))
        self.assertIn("hyprctl monitors -j", desk)
        self.assertIn("hyprctl clients -j", desk)
        self.assertIn("monitors[mi].name === screen.name", hit)
        self.assertIn("clients[ci]", hit)
        self.assertIn("hyprctl layers -j", desk)
        self.assertIn("layers[screenName].levels", block(desk, "function layerBlocksPoint("))
        self.assertIn("root.layerBlocksPoint(layers, screen.name", hit)
        self.assertIn('L.namespace === "macwidgets"', block(desk, "function layerBlocksPoint("))
        self.assertIn("pointOverWidget(lx, ly, screen.name)", hit)
        self.assertIn("overWidget ? { widget: true } : null", hit)
        self.assertIn("Qt.callLater(function () { root.openMenuAt(", hit)

    def test_pending_menu_is_cleaned_up_when_no_window_matches(self):
        desk = self.desk
        self.assertRegex(desk, r"Timer \{\s*id: pendingMenuT[\s\S]*?interval: 1000[\s\S]*?root\.pendingMenu = null; root\.desktopMenuOpen = false;")
        self.assertIn("function takePendingMenu(screenName)", desk)
        self.assertIn("pendingMenuT.stop();", desk)
        self.assertIn("var pm = root.takePendingMenu(modelData.name);", desk)
        self.assertIn("if (pm) dctx.show(pm.item, pm.x, pm.y);", desk)

    def test_icon_label_elides_right_and_uses_soft_shadow(self):
        icon = read("DesktopIcon.qml")
        self.assertIn("maximumLineCount: 2; wrapMode: Text.Wrap; elide: Text.ElideRight", icon)
        self.assertNotIn("Text.ElideMiddle", icon)
        self.assertNotIn("Text.Outline", icon)
        self.assertRegex(icon, r"layer\.effect:\s*MultiEffect\s*\{[^}]*shadowEnabled:\s*true")
        self.assertIn("import QtQuick.Effects", icon)


if __name__ == "__main__":
    unittest.main()
