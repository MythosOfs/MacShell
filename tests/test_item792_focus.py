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


class WallpaperTest(FocusCase):
    def test_video_returns(self):
        self.box.stub("hyprctl", """case "$*" in *monitors*) echo '[{"name":"DP-1","width":1920}]' ;; *) echo '[]' ;; esac""")
        self.box.stub("mpvpaper", "while :; do sleep 0.1; done")
        self.box.stub("ffprobe", "echo video")
        self.box.stub("ffmpeg", 'for a; do last="$a"; done; echo x > "$last"')
        video, picture = self.box.home / "v.mp4", self.box.home / "focus.png"
        video.write_text("v")
        picture.write_text("p")
        state = self.box.home / ".config/macshell/wallpaper-video"
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.box.settings(wallpaperVideo=str(video), focusProfiles=[{"id": "work", "wallpaper": str(picture)}])
                on = 'bar.setFocusMode("work", false);'
                off = """bar.setFocusMode("", false);
                    after(1500, () => sh("pgrep -r R,S -x mpvpaper | wc -l", n => done({ video: bar.wallpaperVideo, players: n })));"""
                shown = "done({ video: bar.wallpaperVideo, path: bar.wallpaperPath })"
                if restart:
                    out = self.box.bar(f"after(3600, () => {{ {on} after(1200, () => {shown}); }});")
                    self.assertEqual(out, {"video": "", "path": str(picture)})
                    self.assertFalse(state.exists())
                    out = self.box.bar(f"after(4200, () => {shown});")
                    self.assertEqual(out, {"video": "", "path": str(picture)})
                    out = self.box.bar(f"after(300, () => {{ {off} }});")
                else:
                    out = self.box.bar(f"after(3600, () => {{ {on} after(1200, () => {{ {off} }}); }});")
                self.assertEqual(out, {"video": str(video), "players": "1"})
                self.assertEqual(state.read_text().strip(), str(video))

    def test_picture_returns_when_the_focus_picture_was_cleared_meanwhile(self):
        before, picture = self.box.home / "a.png", self.box.home / "focus.png"
        before.write_text("a")
        picture.write_text("p")
        self.box.settings(wallpaperPath=str(before), wallpaperAllSpaces=False,
                          focusProfiles=[{"id": "work", "wallpaper": str(picture)}])
        out = self.box.bar("""after(1200, () => { bar.setFocusMode("work", false);
            after(900, () => { var on = bar.wallpaperPath; bar.updateFocusProfile("work", { wallpaper: "" });
                bar.setFocusMode("", false);
                after(900, () => done({ on: on, off: bar.wallpaperPath, kept: bar.focusPrevWallpaper, spaces: bar.spacesActive })); }); });""")
        self.assertEqual(out, {"on": str(picture), "off": str(before), "kept": "", "spaces": True})


if __name__ == "__main__":
    unittest.main()
