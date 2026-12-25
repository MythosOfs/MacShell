#!/usr/bin/env python3
"""Desktop-experience round 10: open desktop findings, as source and behaviour checks.

1  windows opened from the apple menu take focus once mapped
4  desktop robustness: Escape closes the background menu, monitor removal does not dereference null,
   renaming onto an existing name says so, New Folder starts in rename mode
5  Control Center: the matte backplate keeps a margin to the right screen edge
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "MacShell"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def block_after(src: str, needle: str, length: int = 1200) -> str:
    at = src.index(needle)
    return src[at:at + length]


class FocusAfterMenuActionTest(unittest.TestCase):
    """P1: requestActivate before the map is too early; Hyprland has to be asked once the window is there."""

    def assert_focus_after_center(self, rel: str):
        src = read(SHELL / rel)
        at = src.index("hl.dsp.window.center")
        window = src[at:at + 900]
        self.assertIn("hl.dsp.focus", window, f"{rel} does not focus its window after mapping/centring")
        self.assertLess(window.index("hl.dsp.window.center"), window.index("hl.dsp.focus"),
                        f"{rel} focuses before it centres/sizes the window")

    def test_about_window_focuses_after_it_is_mapped(self):
        src = read(SHELL / "AboutApp.qml")
        self.assertIn("function winShow(w)", src)
        self.assertIn("!win.mapSeen && ++win.floatTries < 12", src, "About must wait for the compositor's map event")
        self.assert_focus_after_center("AboutApp.qml")

    def test_settings_window_focuses_after_it_is_mapped(self):
        self.assert_focus_after_center("SettingsWindow.qml")

    def test_focus_is_asked_for_once_per_open_not_on_resize(self):
        about = read(SHELL / "AboutApp.qml")
        self.assertIn("property bool focusPending: false", about)
        self.assertRegex(about, r"onVisibleChanged: if \(visible\) \{[^}]*focusPending = true")
        self.assertIn("if (win.focusPending) {", about, "a later resize/UI-scale change must not focus the window again")
        prefs = read(SHELL / "SettingsWindow.qml")
        self.assertRegex(prefs, r"property bool userMoved: false\n    //[^\n]*\n    property bool focusPending: false")
        self.assertRegex(prefs, r"showNormal\(\); applyScaledSize\(\); userMoved = false; floatTries = 0; focusPending = true")
        self.assertIn("if (prefsWindow.focusPending) {", prefs,
                      "onUiSChanged restarts the float timer: it must not pull the focus back")

    def test_dock_reopening_an_already_visible_settings_window_focuses_it(self):
        src = read(SHELL / "MacDock.qml")
        body = block_after(src, "function openPrefs(pane)", 1400)
        self.assertIn("var wasVisible = prefsWindow.visible", body)
        self.assertRegex(body, r"if \(wasVisible\) Hyprland\.dispatch\('hl\.dsp\.focus\(\{ window = \"title:\^\(")
        # the first open goes through SettingsWindow's own float pass, which now ends with the focus dispatch
        self.assertLess(body.index("prefsWindow.visible = true"), body.index("hl.dsp.focus"))


class DesktopRobustnessTest(unittest.TestCase):
    """P2/P3: Escape, monitor hotplug, rename conflict, New Folder."""

    def test_escape_closes_the_background_context_menu(self):
        src = read(SHELL / "DesktopContextOverlay.qml")
        self.assertRegex(src, r"keyboardFocus: \(ctx\.open \|\| sheetOpen\) \? WlrKeyboardFocus\.Exclusive")
        self.assertRegex(src, r"focus: ov\.ctx\.open\s*\n\s*Keys\.onEscapePressed: ov\.ctx\.item = undefined")

    def test_monitor_removal_does_not_dereference_a_null_screen(self):
        src = read(SHELL / "Desktop.qml")
        at = src.index("return root.computeLayout(modelData.name, width, height)")
        near = src[max(0, at - 300):at]
        self.assertIn("if (!modelData) return ({})", near,
                      "the layout map binding has to survive a delegate teardown with modelData == null")

    def test_rename_onto_an_existing_name_is_reported_not_swallowed(self):
        src = read(SHELL / "DesktopContextOverlay.qml")
        body = block_after(src, "function commit()", 2200)
        self.assertNotIn('Quickshell.execDetached(["mv"', body, "a detached mv cannot report a refused rename")
        self.assertIn('if [ -e "$2" ] || [ -L "$2" ]; then exit 3; fi', body)
        self.assertIn('if [ -e "$1" ] || [ -L "$1" ]; then exit 4; fi', body,
                      "mv -n exits 0 when it refuses: the source has to be checked afterwards")
        self.assertIn('I18n.tr("A file with that name already exists.")', body)
        self.assertIn('I18n.tr("The item could not be renamed.")', body)
        self.assertRegex(src, r"visible: renameSheet\.error !== \"\"")
        self.assertRegex(src, r"contentH: error !== \"\" \? 74 : 56")
        # the error strings are translated
        for code in ("de", "es", "ru"):
            lang = read(SHELL / "shared" / "lang" / f"{code}.js")
            self.assertIn('"A file with that name already exists."', lang)
            self.assertIn('"The item could not be renamed."', lang)

    def test_new_folder_starts_in_rename_mode(self):
        src = read(SHELL / "Desktop.qml")
        body = block_after(src, "function newFolder(host)", 900)
        self.assertIn("ctxOverlay.beginRename", body, "New Folder has to open the rename sheet on the new folder")
        self.assertIn('"mkdir", "--", root.dir + "/" + n', body, "the folder the sheet edits must be the one created")
        self.assertIn('root.rawItems.some(function (x) { return x.name === n; })', body)
        self.assertIn("a.newFolder(w)", src)

    def _rename_script(self) -> str:
        src = read(SHELL / "DesktopContextOverlay.qml")
        body = src[src.index("readonly property string script:"):src.index("function start(src, dst)")]
        parts = re.findall(r"'((?:[^'\\]|\\.)*)'", body)
        self.assertGreaterEqual(len(parts), 3, body)
        return "".join(p.replace("\\'", "'") for p in parts)

    def test_rename_conflict_script_leaves_both_files_and_reports(self):
        script = self._rename_script()
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "a.txt").write_text("A")
            (d / "taken.txt").write_text("KEEP")
            conflict = subprocess.run(["sh", "-c", script, "sh", str(d / "a.txt"), str(d / "taken.txt")],
                                      capture_output=True, text=True)
            self.assertEqual(conflict.returncode, 3, conflict.stderr)
            self.assertEqual((d / "a.txt").read_text(), "A")
            self.assertEqual((d / "taken.txt").read_text(), "KEEP", "the existing file must stay untouched")
            ok = subprocess.run(["sh", "-c", script, "sh", str(d / "a.txt"), str(d / "renamed.txt")],
                                capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertFalse((d / "a.txt").exists())
            self.assertEqual((d / "renamed.txt").read_text(), "A")

class ControlCenterBackplateTest(unittest.TestCase):
    """P3: the matte backing sits 12 px around the controls, so the panel needs that much room to the screen edge."""

    def test_panel_keeps_room_for_the_backplate_on_the_right(self):
        src = read(SHELL / "ControlCenterPanel.qml")
        self.assertRegex(src, r"x: Math\.max\(8, uiCtx\.width - width - 24\)")
        self.assertIn("x: -12; y: -12; width: cc.width + 24; height: cc.height + 24", src)
        self.assertGreaterEqual(24, 12, "right margin >= backing overhang")

    def test_panel_backdrop_is_frosted_hard_enough(self):
        src = read(SHELL / "ControlCenterPanel.qml")
        self.assertRegex(src, r"readonly property real bb: Math\.max\(ccg\.blur \* ccg\.blurMul, (?:8[0-9]|9[0-9]|[1-9]\d{2,})\)",
                         "the panel backdrop needs a blur floor high enough to break a desktop icon cell and its label")
        self.assertIn("cc.bb * cc.ds * 1.4 / 64.0", src)
        self.assertNotIn("(ccg.blur * ccg.blurMul) * cc.ds * 1.4 / 64.0", src)


if __name__ == "__main__":
    unittest.main()
