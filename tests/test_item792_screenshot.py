"""Item 792 (SS-A, SS-B): a screenshot that fails says so, and "saved" never points into the runtime dir."""
import json
import unittest

from macbar_rt import Sandbox
from strict_timing import STRICT_TIMING

PICKER_START_BUDGET_MS = 1000 if STRICT_TIMING else 5000

SAVE = 'bar.shotFinish("", ""); '
TWO_SCREENS = {"screens": [{"name": n, "x": x, "y": 0, "width": 800, "height": 600, "logicalDpi": 96, "logicalBaseDpi": 96,
                            "dpr": 1} for n, x in (("DP-1", 0), ("DP-2", 800))]}


class ShotCase(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        self.box.stub("grim", 'for f; do :; done; printf PNG > "$f"')
        self.box.stub("wl-copy", "cat > /dev/null")
        self.box.stub("notify-send", "")
        self.box.stub("xdg-user-dir", 'case "$1" in DESKTOP) echo "$HOME/Desktop";; PICTURES) echo "$HOME/Pictures";; esac')
        # Qt's offscreen platform has no layer-shell window for the region picker
        cfg = self.box.dir / "cfg/MacShell"
        (cfg / "FakeWindow.qml").write_text("import QtQuick\nItem { property var screen; property color color; property int exclusionMode }\n")
        backend = cfg / "MacBarScreenshotBackend.qml"
        text = backend.read_text(encoding="utf-8").replace("PanelWindow {", "FakeWindow {")
        backend.write_text("\n".join(line for line in text.split("\n") if "WlrLayershell." not in line
                                     and "anchors { left: true" not in line), encoding="utf-8")
        self.shots = self.box.home / "Pictures/Screenshots"

    def finish(self, js=SAVE, ms=2000, **settings):
        self.box.settings(**settings)
        self.box.bar(js + f"after({ms}, done);")
        return self.box.calls("notify-send")

    def start(self):
        out = self.box.bar("bar.shotStart(); when(() => !bar.shotBusy, () => after(400, () => done({ open: bar.shotOpen,"
                           " names: bar.screenshotBackend().shotNames })));")
        return out, self.box.calls("notify-send")


class SaveTest(ShotCase):
    def test_failed_grim_gives_one_message_even_with_notifications_off(self):
        self.box.stub("grim", "exit 1")
        told = self.finish(screenshotNotify=False)
        self.assertEqual(len(told), 1, told)
        self.assertIn("Screenshot failed", told[0])

    def test_hanging_wl_copy_does_not_block_the_next_shot(self):
        self.box.stub("wl-copy", f'mkdir "{self.box.dir}/hung" 2>/dev/null && exec sleep 100; cat > /dev/null')
        self.finish(SAVE + SAVE, 13000, screenshotSave=True, screenshotClipboard=True)
        self.assertEqual(len(self.box.calls("grim")), 2)

    def test_hanging_grim_is_given_up(self):
        self.box.stub("grim", "exec sleep 100")
        told = self.finish(ms=12500)
        self.assertEqual(len(told), 1, told)
        self.assertIn("Screenshot failed", told[0])

    def test_clipboard_only_with_failing_wl_copy_lands_in_pictures(self):
        self.box.stub("wl-copy", "exit 1")
        told = self.finish(screenshotSave=False, screenshotClipboard=True)
        saved = list(self.shots.glob("*.png"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(len(told), 1, told)
        self.assertIn(str(saved[0]), told[0])

    def test_unwritable_folder_falls_back_to_pictures(self):
        (self.box.home / "file").write_text("x")
        told = self.finish(screenshotSave=True, screenshotDesktop=False, screenshotDir=str(self.box.home / "file/sub"))
        saved = list(self.shots.glob("*.png"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(len(told), 1, told)
        self.assertIn(str(saved[0]), told[0])

    def test_nowhere_to_save_says_only_temporary(self):
        (self.box.home / "file").write_text("x")
        (self.box.home / "Pictures").write_text("x")
        told = self.finish(screenshotNotify=False, screenshotSave=True, screenshotDesktop=False,
                           screenshotDir=str(self.box.home / "file/sub"))
        self.assertEqual(len(told), 1, told)
        self.assertNotIn("saved", told[0])
        self.assertIn("only temporary", told[0])
        self.assertIn(str(self.box.runtime), told[0])


class PickerTest(ShotCase):
    def two_screens(self):
        conf = self.box.dir / "screens.json"
        conf.write_text(json.dumps(TWO_SCREENS), encoding="utf-8")
        self.box.platform = f"offscreen:configfile={conf}"

    def test_one_dead_output_leaves_the_other_usable(self):
        self.two_screens()
        self.box.stub("grim", 'case "$*" in *DP-2*) exit 1;; esac; for f; do :; done; printf PPM > "$f"')
        out, told = self.start()
        self.assertEqual(len(self.box.calls("grim")), 2, "needs two outputs")
        self.assertEqual(out, {"open": True, "names": ["DP-1"]})
        self.assertEqual(told, [])

    def test_no_output_gives_one_message(self):
        self.two_screens()
        self.box.stub("grim", "exit 1")
        out, told = self.start()
        self.assertFalse(out["open"])
        self.assertEqual(len(told), 1, told)
        self.assertIn("Screenshot failed", told[0])

    # DP-2 hangs for 10 s; stopped, it still delivers its file 0.3 s later, like a grim that was just finishing
    SLOW = ('case "$*" in *DP-2*) trap \'sleep 0.3; for f; do :; done; printf LATE > "$f"; echo late >> "$0.late"; exit 0\' TERM;'
            ' sleep 10 & wait;; esac; for f; do :; done; printf PPM > "$f"')
    STATE = "({ open: bar.shotOpen, busy: bar.shotBusy, names: bar.screenshotBackend().shotNames })"

    def ppms(self):
        return sorted(p.name for p in self.box.runtime.glob("macshot-*.ppm"))

    def test_hanging_output_does_not_delay_the_other_and_is_given_up(self):
        self.two_screens()
        self.box.stub("grim", 'case "$*" in *DP-2*) exec sleep 10;; esac; for f; do :; done; printf PPM > "$f"')
        out = self.box.bar("var t0 = Date.now(); bar.shotStart(); when(() => bar.shotOpen, () => { var ms = Date.now() - t0;"
                           f" after(3500, () => {{ var s = {self.STATE}; s.ms = ms;"
                           " s.running = bar.screenshotBackend().shotSnaps.length; done(s); }); });")
        self.assertLess(out.pop("ms"), PICKER_START_BUDGET_MS)
        self.assertEqual(out, {"open": True, "busy": False, "names": ["DP-1"], "running": 0})

    def test_close_while_an_output_hangs_stays_closed_and_leaves_no_file(self):
        self.two_screens()
        self.box.stub("grim", self.SLOW)
        out = self.box.bar("bar.shotStart(); when(() => bar.shotOpen, () => { bar.shotClose(); var reopened = false;"
                           " bar.shotOpenChanged.connect(() => { reopened = true; });"
                           f" after(3000, () => {{ var s = {self.STATE}; s.reopened = reopened; done(s); }}); }});")
        self.assertEqual((out["open"], out["busy"], out["reopened"]), (False, False, False))
        self.assertTrue((self.box.bin / "grim.late").exists(), "the hanging grim must have written its file after the close")
        self.assertEqual(self.ppms(), [])
        self.assertEqual(self.box.calls("notify-send"), [])

    def test_next_press_after_closing_starts_at_once_and_keeps_its_files(self):
        self.two_screens()
        self.box.stub("grim", self.SLOW)
        out = self.box.bar("bar.shotStart(); when(() => bar.shotOpen, () => { bar.shotStart(); var t0 = Date.now(); bar.shotStart();"
                           " when(() => bar.shotOpen, () => { var ms = Date.now() - t0;"
                           f" after(1000, () => {{ var s = {self.STATE}; s.ms = ms; done(s); }}); }}); }});")
        self.assertLess(out.pop("ms"), PICKER_START_BUDGET_MS)
        self.assertEqual(out, {"open": True, "busy": False, "names": ["DP-1"]})
        self.assertIn("macshot-2-DP-1.ppm", self.ppms())
        self.assertFalse([p for p in self.ppms() if p.startswith("macshot-1-")])

    def test_late_picker_waits_until_the_selection_ends(self):
        self.two_screens()
        self.box.stub("grim", 'case "$*" in *DP-2*) sleep 0.8;; esac; for f; do :; done; printf PPM > "$f"')
        out = self.box.bar("var b = bar.screenshotBackend(); bar.shotStart(); when(() => bar.shotOpen, () => { b.shotHold = true;"
                           " when(() => b.shotSnaps.length === 0, () => { var held = b.shotNames; b.shotHold = false;"
                           " done({ held: held, after: b.shotNames }); }); });")
        self.assertEqual(out, {"held": ["DP-1"], "after": ["DP-1", "DP-2"]})

    def test_leftovers_of_a_crashed_shell_are_removed(self):
        self.two_screens()
        (self.box.runtime / "macshot-7-DP-1.ppm").write_text("old")
        self.start()
        self.assertEqual(self.ppms(), ["macshot-1-DP-1.ppm", "macshot-1-DP-2.ppm"])


if __name__ == "__main__":
    unittest.main()
