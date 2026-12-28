"""DX3-W4: Notification Center overflow hints and the Battery sample label."""
import pathlib
import unittest

SHELL = pathlib.Path(__file__).resolve().parents[1] / "MacShell"


class Dx3W4VisualPolishTest(unittest.TestCase):
    def test_notification_center_shows_scrollbar_and_fade_on_overflow(self):
        src = (SHELL / "NotifCenterPanel.qml").read_text(encoding="utf-8")
        self.assertIn("ScrollBar.vertical: ScrollBar", src)
        self.assertIn("visible: nfl.contentHeight > nfl.height && !nfl.atYEnd", src)

    def test_battery_popover_shows_measuring_while_sampling(self):
        src = (SHELL / "BatteryPopover.qml").read_text(encoding="utf-8")
        self.assertIn('batPop.hogsKnown ? I18n.tr("No Apps Using Significant Energy") : I18n.tr("Measuring…")', src)


if __name__ == "__main__":
    unittest.main()
