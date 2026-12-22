#!/usr/bin/env python3
"""Targeted source checks for the desktop UX fixes."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "MacShell"
LANG = ROOT / "shared" / "lang"
TM_ERROR = "Could not read snapshots. Check that Snapper is available and accessible."


def load_lang(code: str) -> dict:
    src = (LANG / f"{code}.js").read_text(encoding="utf-8")
    body = src.split("var strings = {", 1)[1].rsplit("};", 1)[0]
    body = re.sub(r"^\s*//.*$", "", body, flags=re.M)
    return json.loads("{" + body + "}")


class R9UxFixesTest(unittest.TestCase):
    def test_dock_tooltip_is_hidden_while_folder_stack_is_open(self):
        src = (SHELL / "MacDock.qml").read_text(encoding="utf-8")
        tip = re.search(r"readonly property bool tipOn:\s*([^\n]+)", src)
        self.assertIsNotNone(tip)
        self.assertIn("!ui.stackOpen", tip.group(1))
        self.assertRegex(src, r"Connections \{\s*target: ui; function onStackOpenChanged\(\) \{ cell\.hoverSettled = false; \} \}")

    def test_time_machine_listing_error_is_localized_and_wrapped(self):
        src = (SHELL / "EcosystemApps.qml").read_text(encoding="utf-8")
        body = src[src.index("function applyTmListing"):src.index("function startTmDir")]
        self.assertNotRegex(body, r"tmStatus\s*=\s*r\.error")
        self.assertIn(f'I18n.tr("{TM_ERROR}")', body)
        at = src.index('text: root.tmStatus !== "" ? root.tmStatus')
        side = src[max(0, at - 500):at + 500]
        self.assertIn("wrapMode: Text.WordWrap", side)
        self.assertIn("maximumLineCount: 4", side)
        self.assertIn("elide: Text.ElideRight", side)
        foot = src[src.index("visible: root.tmStatus !== \"\"\n"):][:420]
        self.assertIn("width: parent.width", foot)
        self.assertIn("wrapMode: Text.WordWrap", foot)
        self.assertIn("maximumLineCount: 2", foot)
        self.assertIn("elide: Text.ElideRight", foot)
        for code in ("de", "es", "ru"):
            strings = load_lang(code)
            self.assertIn(TM_ERROR, strings, f"{code}.js misses the Time Machine error message")
            self.assertNotEqual(strings[TM_ERROR], TM_ERROR, f"{code}.js leaves the Time Machine error in English")

    def test_macpreview_default_size_is_shared_by_window_and_float_resize(self):
        src = (ROOT / "MacPreview" / "shell.qml").read_text(encoding="utf-8")
        self.assertRegex(src, r"readonly property int defaultWidth:\s*1100\b")
        self.assertRegex(src, r"readonly property int defaultHeight:\s*700\b")
        self.assertRegex(src, r"Window \{[^}]*width: root\.defaultWidth\s*\n\s*height: root\.defaultHeight", re.S)
        resize = src[src.index("hl.dsp.window.resize"):]
        line = resize.splitlines()[0]
        self.assertIn("root.defaultWidth", line)
        self.assertIn("root.defaultHeight", line)
        self.assertNotIn("win.width", line)

    def test_about_window_declares_no_transient_parent(self):
        src = (SHELL / "AboutApp.qml").read_text(encoding="utf-8")
        self.assertRegex(src, r"Window \{[^}]*transientParent:\s*null", re.S)


if __name__ == "__main__":
    unittest.main()
