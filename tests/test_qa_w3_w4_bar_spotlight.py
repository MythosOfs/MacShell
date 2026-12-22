"""QA item 609 (BUG-05/06/08/10): scope and ordering contracts of the Spotlight, menu-bar and Help-menu QML.

QML has no unit runner here, so the handlers are extracted with a brace matcher and checked as logic:
  * BUG-06: after ``uiCtx.pop = ""`` the Spotlight delegates are torn down, so a handler must not touch a delegate or
    context name (``barCtx``, ``cell``, ``ec``) afterwards; they have to be copied to locals first.
  * BUG-05: ``helpSearchInput`` is only in scope inside AppMenuDropdown.qml, which focuses it itself when Help opens.
  * BUG-08: a left click on the keyboard indicator / a tray icon closes the open popover first.
  * BUG-10: leaving Control Center always resets the Edit mode (the state that kept the edit overlay alive).
"""
from __future__ import annotations

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPOT = (ROOT / "MacShell" / "SpotlightPanel.qml").read_text()
BAR = "\n".join((ROOT / "MacShell" / f).read_text() for f in ("MacBarScreen.qml", "BarTray.qml"))
MENU = (ROOT / "MacShell" / "AppMenuDropdown.qml").read_text()


def block_at(text: str, open_idx: int) -> str:
    """Return the text of the {...} block whose '{' is at open_idx (strings skipped)."""
    depth, i, quote = 0, open_idx, None
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[open_idx + 1:i]
        i += 1
    raise AssertionError("unbalanced braces")


def handlers(text: str, head: str):
    """Yield the body of every `head {` handler (e.g. 'onClicked:', 'script:')."""
    for m in re.finditer(re.escape(head) + r"\s*(?:\([^)]*\)\s*=>\s*|mouse\s*=>\s*)?\{", text):
        yield block_at(text, m.end() - 1)


class SpotlightClosesBeforeUseTest(unittest.TestCase):
    CLOSE = 'uiCtx.pop = ""'
    TORN_DOWN = re.compile(r"\b(?:barCtx|cell\.e|ec\.modelData|spPreviewPane\.item)\b")

    def test_no_teardown_state_read_after_pop_reset(self):
        checked = 0
        for head in ("onClicked:", "script:"):
            for body in handlers(SPOT, head):
                if self.CLOSE not in body:
                    continue
                after = body.split(self.CLOSE, 1)[1]
                # strip the ';' of the reset itself, then only local aliases may be used
                with self.subTest(handler=body.strip()[:90]):
                    self.assertIsNone(self.TORN_DOWN.search(after), after)
                checked += 1
        self.assertGreaterEqual(checked, 5)

    def test_app_launch_uses_local_copies_and_guard(self):
        bodies = [b for b in handlers(SPOT, "onClicked:") if "launchApp" in b]
        self.assertEqual(len(bodies), 1)
        b = bodies[0]
        self.assertLess(b.index("var bar = barCtx"), b.index(self.CLOSE))
        self.assertLess(b.index("var app = cell.e"), b.index(self.CLOSE))
        self.assertRegex(b, r'if \(bar && app\) bar\.launchApp\(app\)')


class HelpSearchFocusTest(unittest.TestCase):
    def test_input_id_is_private_to_dropdown(self):
        self.assertIn("id: helpSearchInput", MENU)
        self.assertNotIn("helpSearchInput", BAR)

    def test_dropdown_exposes_focus_method_that_checks_help_mode(self):
        body = block_at(MENU, re.search(r"function focusHelpSearch\(\)\s*\{", MENU).end() - 1)
        self.assertIn('uiRef.pop === "help"', body)
        self.assertIn("helpSearchInput.forceActiveFocus()", body)

    def test_timer_lives_in_dropdown_and_restarts_when_help_opens(self):
        line = next(l for l in MENU.splitlines() if "id: helpFocusT" in l)
        self.assertIn("onTriggered: menuPop.focusHelpSearch()", line)
        self.assertRegex(MENU, r'function onPopChanged\(\) \{[^\n]*if \(uiRef\.pop === "help"\) helpFocusT\.restart\(\);')
        self.assertNotIn("focusHelpSearch", BAR)

    def test_late_loaded_dropdown_focuses_itself(self):
        # the loader builds the dropdown after the 40 ms timer may already have fired
        self.assertRegex(MENU, r'Component\.onCompleted:\s*if \(uiRef && uiRef\.pop === "help"\) Qt\.callLater\(focusHelpSearch\)')


class PopoverClosesOnBarClickTest(unittest.TestCase):
    def test_keyboard_indicator_left_click_closes_popover_before_cycling(self):
        body = next(b for b in handlers(BAR, "onClicked:") if "cycleKeyboardLayout(1)" in b)
        self.assertLess(body.index('ui.pop = ""'), body.index("cycleKeyboardLayout(1)"))
        # right click still opens the kb popover
        self.assertIn('ui.openPop("kb"', body)

    def test_tray_activate_closes_popover_but_menu_items_still_open_theirs(self):
        body = next(b for b in handlers(BAR, "onClicked:") if "tray.modelData.activate()" in b)
        self.assertLess(body.index('ui.pop = ""'), body.index("tray.modelData.activate()"))
        self.assertLess(body.index('ui.pop = ""'), body.index("secondaryActivate()"))
        # the openTray branch must come first and must not be followed by a reset (it toggles ui.pop itself)
        open_branch = body.split("else {", 1)[0]
        self.assertIn("ui.openTray(tray.modelData, p.x)", open_branch)
        self.assertNotIn('ui.pop = ""', open_branch)


class ControlCenterEditResetTest(unittest.TestCase):
    def test_any_exit_from_control_center_resets_edit_mode(self):
        pop_changed = next(handlers(BAR, "onPopChanged:"))
        self.assertRegex(pop_changed, r'if \(pop !== "cc"\) ccEdit = false;')
        self.assertRegex(pop_changed, r'if \(pop !== "cc"\) ccPage = "";')

    def test_edit_mode_state_is_mirrored_to_bar_and_cleared(self):
        self.assertIn("barRef.ccEditing = ccEdit;", BAR)
        self.assertIn("if (!ccEdit) ccQuery = \"\";", BAR)
        self.assertIn('esc === "exitCcEdit") { ccEdit = false;', BAR)


if __name__ == "__main__":
    unittest.main()
