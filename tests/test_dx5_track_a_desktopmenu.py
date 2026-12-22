"""`ipc call desktopmenu menu` opens the desktop menu at the pointer, not near the top-left corner.

The IPC path creates the desktop window and opens the menu before the compositor's first configure: the host window still
has its default size (100, then 500 px) when the menu is placed. The real `positionAt` / `placeNow` / host-size Connections
of DesktopContextOverlay.qml and the real `placeNear` of Desktop.qml run in a headless Qt `qml` process while the host
grows 100 -> 500 -> 2560x1440 under an open menu.
"""
from __future__ import annotations

import unittest

from test_dx2_w3_reclaim import block, read, run_qml

CLICK = (1280, 700)
MENU_W, MENU_H = 224, 200


def harness(click=CLICK) -> str:
    ov = read("DesktopContextOverlay.qml")
    desk = read("Desktop.qml")
    position = block(ov, "function positionAt()")
    place_now = ov[ov.index("function placeNow()"):ov.index("\n", ov.index("function placeNow()"))]
    host_conn = block(ov, "target: ov.host")
    place_near = block(desk, "function placeNear(")
    return f"""
import QtQuick
Item {{
    id: root
    Item {{ id: hostItem; width: 100; height: 100; property var modelData: ({{ name: "DP-1" }}) }}
    QtObject {{
        id: appStub
        function blockers(screenName, screenW, screenH) {{ return []; }}
        function barBottom() {{ return 30; }}
{place_near}
    }}
    QtObject {{ id: ctxStub; property bool open: true; property real clickX: {click[0]}; property real clickY: {click[1]} }}
    QtObject {{ id: ov; property var app: appStub; property var ctx: ctxStub; property var host: hostItem }}
    Item {{
        id: menu
        width: {MENU_W}; height: {MENU_H}
        property bool placed: false
{position}
        {place_now}
{host_conn}
    }}
    Component.onCompleted: {{
        menu.placeNow();
        hostItem.width = 500; hostItem.height = 500;
        hostItem.width = 2560; hostItem.height = 1440;
        console.log("RESULT " + JSON.stringify({{ x: menu.x, y: menu.y, placed: menu.placed }}));
        Qt.quit();
    }}
}}
"""


class DesktopMenuIpcPositionTest(unittest.TestCase):
    def test_menu_follows_host_resize_to_the_pointer(self):
        r = run_qml(harness())
        self.assertTrue(r["placed"])
        # top-left corner under the pointer, as for a right-click
        self.assertEqual((r["x"], r["y"]), CLICK)

    def test_menu_flips_at_the_screen_edges(self):
        for name, click, want in (
            ("right edge", (2540, 700), (2540 - MENU_W, 700)),
            ("bottom edge", (1280, 1420), (1280, 1420 - MENU_H)),
            ("bottom right corner", (2540, 1420), (2540 - MENU_W, 1420 - MENU_H)),
            ("left edge", (20, 700), (20, 700)),
        ):
            with self.subTest(name):
                r = run_qml(harness(click))
                self.assertEqual((r["x"], r["y"]), want)

    def test_resize_while_closed_does_not_place(self):
        src = harness().replace("property bool open: true", "property bool open: false")
        r = run_qml(src)
        self.assertFalse(r["placed"])
        self.assertEqual((r["x"], r["y"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
