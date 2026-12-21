"""DX3-W4: Control Center edit mode, Notification Center overflow, Displays Off badge and Battery sample."""
import pathlib
import re
import unittest

SHELL = pathlib.Path(__file__).resolve().parents[1] / "MacShell"


class Dx3W4VisualPolishTest(unittest.TestCase):
    def test_control_center_edit_mode_clears_badge_and_fits_suggestions(self):
        src = (SHELL / "ControlCenterPanel.qml").read_text(encoding="utf-8")
        for title in ("Display", "Sound"):
            header = re.search(
                r'Text \{\s*\n\s*x: 14 \+ \(uiCtx\.ccEdit \? 14 : 0\); y: 8\s*\n'
                r'\s*Behavior on x \{ NumberAnimation \{[^}]*\} \}\s*\n\s*text: I18n\.tr\("' + title + r'"\)',
                src,
            )
            self.assertIsNotNone(header, f"{title} header must inset by 14 px while editing")
        row = re.search(r'Row \{\s*\n\s*id: ccSuggestRow\s*\n\s*spacing: 8\s*\n\s*readonly property real cellW: \(parent.width - 3 \* spacing\) / 4', src)
        self.assertIsNotNone(row, "Suggested tiles must keep the four-column row")
        self.assertIn("wrapMode: Text.WordWrap", src)
        self.assertIn("maximumLineCount: 2", src)

    def test_notification_center_scrollbar_dynamic_height_and_fade(self):
        src = (SHELL / "NotifCenterPanel.qml").read_text(encoding="utf-8")
        self.assertIn("import QtQuick.Controls", src)
        self.assertIn("ScrollBar.vertical: ScrollBar", src)
        self.assertIn("visible: nfl.contentHeight > nfl.height", src)
        self.assertIn(
            "height: Math.min(ncol.height, Math.max(320, Math.round(uiCtx.height * 0.55) - notifPop.chromeH))",
            src,
        )
        self.assertIn("visible: nfl.contentHeight > nfl.height && !nfl.atYEnd", src)
        self.assertIn("orientation: Gradient.Vertical", src)

    def test_displays_compact_monitor_box_inlines_off(self):
        src = (SHELL / "SettingsPaneDisplays.qml").read_text(encoding="utf-8")
        self.assertIn('(!monBox.entry.enabled && monBox.height < 64) ? " · " + I18n.tr("Off") : ""', src)
        self.assertIn("visible: !monBox.entry.enabled && monBox.height >= 64", src)

    def test_battery_popover_shows_measuring_while_sampling(self):
        src = (SHELL / "BatteryPopover.qml").read_text(encoding="utf-8")
        self.assertIn('batPop.hogsKnown ? I18n.tr("No Apps Using Significant Energy") : I18n.tr("Measuring…")', src)
        self.assertIn("batPop.hogsKnown ? palRef.fg2 : Qt.rgba(palRef.fg2.r, palRef.fg2.g, palRef.fg2.b, 0.72)", src)


if __name__ == "__main__":
    unittest.main()
