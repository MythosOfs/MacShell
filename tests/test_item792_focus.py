"""Item 792: a scheduled Focus ends what it started and nothing else, also when the shell restarts in between."""
import json
import time
import unittest

from macbar_rt import Sandbox

HOUR = 3600


class FocusCase(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        self.box.stub("awww", "exit 0")

    def schedule(self, start, end):
        """Sleep, scheduled from `start` to `end` hours relative to now."""
        clock = lambda h: time.strftime("%H:%M", time.gmtime(time.time() + h * HOUR))
        return [{"id": "sleep", "schedule": {"enabled": True, "start": clock(start), "end": clock(end), "days": list(range(7))}}]

    def start(self, start, end, js="", **values):
        """(Re)start the shell while Sleep's schedule covers `start`..`end`; returns the Focus it settles on."""
        old = json.loads(self.box.settings_file.read_text()) if self.box.settings_file.exists() else {}
        self.box.settings(**{**old, "focusProfiles": self.schedule(start, end), **values})
        return self.box.bar(f"""after(1200, () => {{ {js};
            after(900, () => done({{ focus: bar.focusActiveId, dnd: bar.dnd, notifDnd: bar.notifDnd }})); }});""")

    def assertFocus(self, out, focus):
        self.assertEqual(out, {"focus": focus, "dnd": focus != "", "notifDnd": focus != ""})


class ScheduleTest(FocusCase):
    def test_ends_after_a_restart(self):
        self.assertFocus(self.start(-1, 1), "sleep")
        self.assertFocus(self.start(-1, 1), "sleep")
        self.assertFocus(self.start(-2, -1), "")

    def test_ends_with_settings_from_before_the_update(self):
        self.assertFocus(self.start(-2, -1, focusActiveId="sleep", dnd=True, notifDnd=True), "")

    def test_ends_when_the_schedule_is_removed(self):
        self.assertFocus(self.start(-1, 1), "sleep")
        gone = [{**self.schedule(-1, 1)[0], "schedule": {"enabled": False}}]
        self.assertFocus(self.start(-1, 1, focusProfiles=gone), "")

    def test_manual_focus_comes_back(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.setUp()
                self.assertFocus(self.start(-3, -2, 'bar.setFocusMode("dnd", false)'), "dnd")
                self.assertFocus(self.start(-1, 1), "sleep")
                if restart:
                    self.assertFocus(self.start(-1, 1), "sleep")
                self.assertFocus(self.start(-2, -1), "dnd")
                self.assertFocus(self.start(-3, -2), "dnd")

    def test_ended_by_hand_stays_off_for_that_night_only(self):
        self.assertFocus(self.start(-1, 1, 'bar.setFocusMode("", false)'), "")
        self.assertFocus(self.start(-1, 1), "")
        self.assertFocus(self.start(-1, 1, focusOverrideAt=(time.time() - 20 * HOUR) * 1000), "sleep")


if __name__ == "__main__":
    unittest.main()
