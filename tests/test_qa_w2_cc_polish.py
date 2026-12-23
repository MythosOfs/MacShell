"""QA-W2-CC: Control Center desktop-icon show-through backing and compact Wi-Fi/Bluetooth subtitles."""
import pathlib
import re
import unittest

SHELL = pathlib.Path(__file__).resolve().parents[1] / "MacShell"


class QaW2CcPolishTest(unittest.TestCase):
    def setUp(self):
        self.src = (SHELL / "ControlCenterPanel.qml").read_text(encoding="utf-8")

    def test_control_center_has_theme_aware_frosted_backing(self):
        backing = re.search(r"Rectangle \{\s*\n\s*id: ccBacking\b[^}]*?\n\s*\}", self.src, re.S)
        self.assertIsNotNone(backing, "Control Center needs a frosted backing rectangle")
        block = backing.group(0)
        self.assertIn("x: -12; y: -12; width: cc.width + 24; height: cc.height + 24", block)
        self.assertNotIn("border.width", block)
        self.assertIn("ccg.dark", block)
        # near-opaque in both glass modes: at 0.90 a sharp desktop icon label behind the panel kept 10 %
        # of its contrast and stayed readable through the gaps and the translucent tiles
        self.assertRegex(block, r"Qt\.rgba\(0\.11, 0\.11, 0\.13, [^)]*0\.97\)")
        self.assertRegex(block, r"Qt\.rgba\(0\.96, 0\.96, 0\.98, [^)]*0\.97\)")
        # the backing must sit behind the macOS slab / pages / control grid
        self.assertLess(self.src.index("id: ccBacking"), self.src.index("id: ccWifiPage"))
        self.assertLess(self.src.index("id: ccBacking"), self.src.index("id: ccCol"))

    def test_wifi_bluetooth_subtitles_avoid_truncation(self):
        for comp_id in ("cWifi", "cBt"):
            start = self.src.index(f"id: {comp_id}")
            block = self.src[start:self.src.index("Component {", start + 1)]
            self.assertNotIn('I18n.tr("Not Connected")', block, f"{comp_id} subtitle must stay compact")
            self.assertIn('I18n.tr("Disconnected")', block, f"{comp_id} uses the compact Disconnected label")
            self.assertIn('I18n.tr("Off")', block, f"{comp_id} still shows Off when disabled")
        # "Disconnected" is narrower than the old "Not Connected" and fits the default 2-column tile text area
        self.assertLess(len("Disconnected"), len("Not Connected"))

    def test_disconnected_subtitle_translated_in_all_languages(self):
        lang_dir = SHELL / "shared" / "lang"
        files = sorted(lang_dir.glob("*.js"))
        self.assertTrue(files, "expected at least one language file")
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertRegex(
                text,
                r'"Disconnected"\s*:\s*"[^"]+"',
                f"{path.name} must translate the Disconnected subtitle",
            )


if __name__ == "__main__":
    unittest.main()
