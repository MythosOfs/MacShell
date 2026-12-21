import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = ROOT / "MacText"
KEY_RE = re.compile(r'I18n\.tr\("((?:[^"\\]|\\.)*)"')


class MacTextEnglishSourceStrings(unittest.TestCase):
    """Source strings are English (an English UI must not show German); German lives in MacText/i18n.js."""

    @classmethod
    def setUpClass(cls):
        js = (TEXT / "i18n.js").read_text(encoding="utf-8")
        cls.de = json.loads("{" + js.split("var de = {", 1)[1].split("};", 1)[0] + "}")
        cls.keys = sorted({k for f in TEXT.glob("*.qml") for k in KEY_RE.findall(f.read_text(encoding="utf-8"))})

    def test_no_german_source_strings(self):
        german = re.compile(r"[äöüß]|\b(Datei|Speichern|Suchen|Ersetzen|Zeile\w*|Zeichen|Abbrechen|Schlie|Unbenannt)", re.I)
        self.assertGreater(len(self.keys), 30)
        self.assertEqual([k for k in self.keys if german.search(k)], [])

    def test_status_bar_position_is_translatable(self):
        src = (TEXT / "StatusBar.qml").read_text(encoding="utf-8")
        self.assertNotIn('"Z "', src)
        self.assertIn('I18n.tr("Ln")', src)
        self.assertIn('I18n.tr("Col")', src)

    def test_every_key_has_a_german_translation(self):
        missing = [k for k in self.keys if k not in self.de and k != "Monospace / Proportional"]
        self.assertEqual(missing, [])

    def test_all_qml_use_the_local_wrapper(self):
        for f in TEXT.glob("*.qml"):
            src = f.read_text(encoding="utf-8")
            self.assertNotIn('import "shared/I18n.js"', src, f.name)


if __name__ == "__main__":
    unittest.main()
