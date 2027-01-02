"""Item 2351: Notification Center close spring and window switcher close opacity stay snappy and consistent."""
import pathlib
import re
import unittest

SHELL = pathlib.Path(__file__).resolve().parents[1] / "MacShell"


class CloseLatencyTest(unittest.TestCase):
    def test_notification_center_close_spring_and_reduce_motion(self):
        src = (SHELL / "NotifCenterPanel.qml").read_text(encoding="utf-8")
        m = re.search(r"Spring \{ id: notifPopOpenS;[^\n]*\}", src)
        self.assertIsNotNone(m, "notifPopOpenS spring missing")
        line = m.group(0)
        self.assertIn("response: notifPop.opening ? 0.32 : 0.17", line)
        self.assertIn("epsilon: notifPop.opening ? 0.001 : 0.02", line)
        self.assertIn("animated: !barCtx.reduceMotion && !notifPop.merging", line)
        self.assertIn("visible: openT > 0.002", src)

    def test_switcher_opacity_close_stays_consistent_with_visibility(self):
        panel = (SHELL / "WindowSwitcherPanel.qml").read_text(encoding="utf-8")
        self.assertIn("Behavior on opacity { NumberAnimation { duration: swPanel.shown ? 220 : 160; easing.type: Easing.OutCubic } }", panel)
        self.assertIn("visible: opacity > 0", panel)
        self.assertIn("scale: shown ? 1 : 0.92", panel)
        win = (SHELL / "WindowSwitcherWindow.qml").read_text(encoding="utf-8")
        self.assertIn("(barRef.swOpen && uiRef.toastScreen) || (!!panel && panel.opacity > 0)", win)
        bar = (SHELL / "MacBar.qml").read_text(encoding="utf-8")
        self.assertIn("id: swFocusTimer\n        interval: 60", bar)


if __name__ == "__main__":
    unittest.main()
