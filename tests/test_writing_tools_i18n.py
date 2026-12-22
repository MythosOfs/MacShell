#!/usr/bin/env python3
"""Writing Tools source strings are English; German, Spanish and Russian live in shared/lang/."""
import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QML = [ROOT / "MacShell" / "WritingTools.qml", ROOT / "MacShell" / "WritingToolsWindow.qml"]
LANG = ROOT / "shared" / "lang"
KEY_RE = re.compile(r'I18n\.tr\("((?:[^"\\]|\\.)*)"\)')
GERMAN_RE = re.compile(r"[äöüßÄÖÜ]|\b(Anwenden|Vorschau|Abbrechen|Kopieren|Ersetzen|Knapper|Lockerer|Zusammenfassen|Anweisung|Markiere|Auswahl|Zwischenablage)\b")
# the English text is the key itself, so these are the same word in every language
SAME_EVERYWHERE = {"Text", "Diff", "Writing Tools"}


def load_lang(code: str) -> dict:
    src = (LANG / f"{code}.js").read_text(encoding="utf-8")
    body = src.split("var strings = {", 1)[1].rsplit("};", 1)[0]
    body = re.sub(r"^\s*//.*$", "", body, flags=re.M)
    return json.loads("{" + body + "}")


class WritingToolsI18n(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = sorted({json.loads('"' + k + '"') for f in QML for k in KEY_RE.findall(f.read_text(encoding="utf-8"))})
        cls.lang = {code: load_lang(code) for code in ("de", "es", "ru")}

    def test_source_strings_are_english(self):
        self.assertGreater(len(self.keys), 20)
        german = [k for k in self.keys if GERMAN_RE.search(k)]
        self.assertEqual(german, [], f"German source strings in I18n.tr: {german}")

    def test_every_key_is_translated(self):
        for code, strings in self.lang.items():
            missing = [k for k in self.keys if k not in strings]
            self.assertEqual(missing, [], f"{code}.js misses {missing}")

    def test_translations_differ_from_english(self):
        for code, strings in self.lang.items():
            same = [k for k in self.keys if k not in SAME_EVERYWHERE and strings[k] == k]
            self.assertEqual(same, [], f"{code}.js has untranslated strings: {same}")

    def test_i18n_tr_returns_english_german_spanish_russian(self):
        node = """
const fs = require("fs");
function lang(code) {
  let s = fs.readFileSync(process.argv[1] + "/" + code + ".js", "utf8");
  s = s.replace(/^\\.pragma.*$/m, "").replace("var strings =", "globalThis.strings =");
  new Function(s)();
  const d = globalThis.strings;
  return (t) => d[t] !== undefined ? d[t] : t;
}
const keys = JSON.parse(process.argv[2]);
const out = { en: {}, de: {}, es: {}, ru: {} };
const tr = { de: lang("de"), es: lang("es"), ru: lang("ru") };
for (const k of keys) {
  out.en[k] = k;
  for (const c of ["de", "es", "ru"]) out[c][k] = tr[c](k);
}
console.log(JSON.stringify(out));
"""
        proc = subprocess.run(["node", "-e", node, str(LANG), json.dumps(self.keys)],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        got = json.loads(proc.stdout)
        self.assertEqual(got["en"]["Apply"], "Apply")
        self.assertEqual(got["de"]["Apply"], "Anwenden")
        self.assertEqual(got["es"]["Apply"], "Aplicar")
        self.assertEqual(got["ru"]["Apply"], "Применить")
        self.assertEqual(got["en"]["From Clipboard"], "From Clipboard")
        self.assertEqual(got["de"]["From Clipboard"], "Aus der Zwischenablage")
        for code in ("de", "es", "ru"):
            self.assertEqual(sorted(got[code]), self.keys)


if __name__ == "__main__":
    unittest.main()
