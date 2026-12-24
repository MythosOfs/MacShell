"""Item 858: SettingsBackup.qml really loads in the Menu Bar and the Dock and keeps an unreadable settings.json."""
import json
import re
import unittest

from macbar_rt import Sandbox


class SettingsBackupTest(unittest.TestCase):
    def start(self, bar_text, dock_text):
        box = Sandbox(self)
        # Qt's offscreen platform has no PanelWindow: the Dock runs without its windows
        dock_qml = box.dir / "cfg/MacShell/MacDock.qml"
        text, cut = re.subn(r"^    Variants \{\n.*?^    \}\n", "", dock_qml.read_text(encoding="utf-8"), flags=re.S | re.M)
        self.assertEqual(cut, 1)
        dock_qml.write_text(text, encoding="utf-8")
        files = {n: box.home / f".config/{n}/settings.json" for n in ("macbar", "macdock")}
        for name, text in (("macbar", bar_text), ("macdock", dock_text)):
            files[name].parent.mkdir(parents=True, exist_ok=True)
            files[name].write_text(text, encoding="utf-8")
        out = box.bar("""when(() => dock.settingsReady && !bar.settingsBlocked && !dock.settingsBlocked, () => {
            bar.barHeight = 31; dock.iconSize = 53;
            after(1500, () => done({ bar: bar.settingsBlocked, dock: dock.settingsBlocked })); });""", items="MacDock { id: dock }")
        self.assertEqual(out, {"bar": False, "dock": False})
        self.assertEqual(json.loads(files["macbar"].read_text())["barHeight"], 31)
        self.assertEqual(json.loads(files["macdock"].read_text())["iconSize"], 53)
        return {n: [c.read_text() for c in f.parent.glob("settings.json.corrupt-*")] for n, f in files.items()}

    def test_unreadable_files_are_kept_and_saving_works_again(self):
        self.assertEqual(self.start('{"barHeight": 3', '{ "iconSize": 64, }'),
                         {"macbar": ['{"barHeight": 3'], "macdock": ['{ "iconSize": 64, }']})

    def test_readable_files_are_not_copied(self):
        self.assertEqual(self.start("{}", "{}"), {"macbar": [], "macdock": []})


if __name__ == "__main__":
    unittest.main()
