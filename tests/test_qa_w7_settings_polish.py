"""Item 609 (QA-W7): System Settings polish regressions for BUG-11, BUG-12, BUG-13, BUG-19."""
import pathlib
import re
import subprocess
import tempfile
import unittest

SHELL = pathlib.Path(__file__).resolve().parents[1] / "MacShell"


class QaW7SettingsPolishTest(unittest.TestCase):
    def test_bug11_font_loaders_guarded_by_existence_probe(self):
        src = (SHELL / "SettingsPaneClockLock.qml").read_text(encoding="utf-8")
        self.assertIn("id: lockFontProbe", src)
        self.assertIn("lockFontProbe.running = true", src)
        self.assertIn('Loader { id: fNunitoLoader; active: lockPane.nunitoFontExists; sourceComponent: FontLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/Nunito/Nunito.ttf") } }', src)
        self.assertIn('Loader { id: fSerifLoader; active: lockPane.serifFontExists; sourceComponent: FontLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/NotoSerifDisplay/NotoSerifDisplay.ttf") } }', src)
        self.assertNotIn('FontLoader { id: fNunito; source:', src)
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

    def test_bug12_sidebar_tracks_active_pane_and_label_fits(self):
        src = (SHELL / "SettingsWindow.qml").read_text(encoding="utf-8")
        self.assertIn("Qt.callLater(scrollNavToCur)", src)
        self.assertIn("function scrollNavToCur()", src)
        fn = re.search(r"function scrollNavToCur\(\) \{(.*?)\n    \}", src, re.S)
        self.assertIsNotNone(fn)
        body = fn.group(1)
        self.assertIn("navFlick.contentY", body)
        self.assertIn("navFlick.contentHeight - navFlick.height", body)
        self.assertIn("y < top", body)
        self.assertIn("y + h > bottom", body)
        self.assertRegex(src, r'x: navItem\.isRow \? 34 : 32\s*\n\s*width: parent\.width - x - 12')

    def test_bug13_disabled_outputs_filtered_only_from_main_picker(self):
        src = (SHELL / "SettingsPaneDisplays.qml").read_text(encoding="utf-8")
        self.assertIn("readonly property var activeMonitors", src)
        self.assertIn("if (entryOf(m.name).enabled !== false) out.push(m);", src)
        # Arrangement and selection must keep draft-disabled monitors so the switch can turn them back on
        # and the Off badge stays reachable.
        self.assertIn("Repeater {\n            model: root.monList\n            delegate: Rectangle {\n                id: monBox", src)
        self.assertIn("for (var i = 0; i < root.monList.length; i++) if (root.monList[i].name === selected) return root.monList[i];", src)
        self.assertIn("for (var i = 0; i < root.monList.length; i++) out.push(rectOf(root.monList[i]));", src)
        self.assertIn('if (selected === "") selected = root.monList[0].name;', src)
        self.assertIn('visible: !monBox.entry.enabled && monBox.height >= 64', src)
        self.assertIn('(!monBox.entry.enabled && monBox.height < 64) ? " · " + I18n.tr("Off") : ""', src)
        # Only the Main display picker filters to active outputs.
        self.assertIn("model: dispPane.activeMonitors.map(function (m) { return m.name; })", src)
        self.assertIn("if (dispPane.activeMonitors[i]) root.setPrimary(dispPane.activeMonitors[i].name);", src)
        self.assertIn("return dispPane.activeMonitors.length > 0 ? 0 : -1;", src)
        self.assertNotIn("model: dispPane.activeMonitors\n", src)
        self.assertNotIn("root.monList.map(function (m) { return m.name; })", src)
        # Switching a selected monitor off must not deselect it; setEntry only patches draft.
        self.assertIn("onToggled: v => { if (dispPane.selectedMonitor) dispPane.setEntry(dispPane.selectedMonitor.name, { enabled: v }); }", src)
        self.assertIn("function setEntry(name, patch) {", src)
        self.assertNotIn("selected = activeMonitors", src)

    def test_bug19_window_regains_focus_when_reactivated(self):
        src = (SHELL / "SettingsWindow.qml").read_text(encoding="utf-8")
        self.assertIn("onActiveChanged: if (active && !activeFocusItem) windowFrame.forceActiveFocus();", src)


if __name__ == "__main__":
    unittest.main()
