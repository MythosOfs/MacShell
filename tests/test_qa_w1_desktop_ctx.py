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
        self.assertRegex(ov, r"function onShown\(\)\s*\{[\s\S]*?Qt\.callLater\(placeNow\)")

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

    def test_empty_desktop_right_click_catcher_opens_menu(self):
        desk = self.desk
        self.assertIn("active: root.items.length > 0 || root.anySheetOpen || root.desktopMenuOpen || root.dragActive", desk)
        catcher = block(desk, "id: emptyWin")
        self.assertIn("root.items.length === 0", desk)
        self.assertIn("WlrLayershell.namespace: \"macdesktopempty\"", catcher)
        self.assertIn("acceptedButtons: Qt.RightButton", catcher)
        self.assertIn("root.openMenuAt(emptyWin.modelData.name, null, mouse.x, mouse.y)", catcher)
        self.assertIn("pendingMenu = { screen: screenName, item: it, x: mx, y: my }", desk)
        self.assertRegex(desk, r"Component\.onCompleted:\s*if\s*\(root\.pendingMenu[\s\S]*?dctx\.show\(pm\.item, pm\.x, pm\.y\)")
        self.assertNotIn("desktopGlassBackdrop", catcher)
        self.assertNotIn("DockGlassPanel", catcher)

    def test_icon_label_elides_right_and_uses_soft_shadow(self):
        icon = read("DesktopIcon.qml")
        self.assertIn("maximumLineCount: 2; wrapMode: Text.Wrap; elide: Text.ElideRight", icon)
        self.assertNotIn("Text.ElideMiddle", icon)
        self.assertNotIn("Text.Outline", icon)
        self.assertRegex(icon, r"layer\.effect:\s*MultiEffect\s*\{[^}]*shadowEnabled:\s*true")
        self.assertIn("import QtQuick.Effects", icon)


if __name__ == "__main__":
    unittest.main()
