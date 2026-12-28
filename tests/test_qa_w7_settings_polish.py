"""Item 609 (QA-W7): System Settings polish regressions for BUG-11 and BUG-19."""
import pathlib
import re
import subprocess
import tempfile
import unittest

SHELL = pathlib.Path(__file__).resolve().parents[1] / "MacShell"


class QaW7SettingsPolishTest(unittest.TestCase):
    def test_bug11_font_loaders_guarded_by_existence_probe(self):
        src = (SHELL / "SettingsPaneClockLock.qml").read_text(encoding="utf-8")
        self.assertIn("lockFontProbe.running = true", src)
        self.assertNotRegex(src, r"(?m)^\s*FontLoader\s*\{", "a FontLoader outside its Loader warns when the font is missing")
        self.assertIn("active: lockPane.nunitoFontExists", src)
        self.assertIn("active: lockPane.serifFontExists", src)
        m = re.search(r'id: lockFontProbe\s*\n\s*command: \["sh", "-c", "(.*)"\]', src)
        self.assertIsNotNone(m, "font probe command missing")
        cmd = m.group(1).replace('\\"', '"').replace('\\\\', '\\')
        with tempfile.TemporaryDirectory() as home:
            out = subprocess.run(["sh", "-c", cmd], env={"HOME": home}, capture_output=True, text=True, check=True).stdout
            self.assertEqual(out.split(), ["0", "0"])
            fonts = pathlib.Path(home) / ".local/share/fonts"
            (fonts / "Nunito").mkdir(parents=True)
            (fonts / "Nunito/Nunito.ttf").write_bytes(b"x")
            out = subprocess.run(["sh", "-c", cmd], env={"HOME": home}, capture_output=True, text=True, check=True).stdout
            self.assertEqual(out.split(), ["1", "0"])

    def test_bug19_window_regains_focus_when_reactivated(self):
        src = (SHELL / "SettingsWindow.qml").read_text(encoding="utf-8")
        self.assertIn("onActiveChanged: if (active && !activeFocusItem) windowFrame.forceActiveFocus();", src)


if __name__ == "__main__":
    unittest.main()
