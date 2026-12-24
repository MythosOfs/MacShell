"""Item 792: the last wallpaper picked is the one that stays, and only MacShell's own video players are touched."""
import unittest

from macbar_rt import Sandbox

MONITORS = '[{"name":"DP-1","width":1920,"height":1080,"transform":0}]'
PLAYER = "while :; do sleep 0.1; done"


class WallpaperCase(unittest.TestCase):
    def setUp(self):
        self.box = box = Sandbox(self)
        box.stub("hyprctl", f"case \"$*\" in *activewindow*) echo '{{}}' ;; *) echo '{MONITORS}' ;; esac")
        box.stub("mpvpaper", PLAYER)
        box.stub("awww", "exit 0")
        box.stub("ffprobe", "echo video")
        # the still frame of a slow video takes a while; everything else is instant
        box.stub("ffmpeg", 'case "$*" in *slow*frames:v*) sleep 1 ;; esac; for a; do last="$a"; done; echo x > "$last"')
        for name in ("a-slow.mp4", "b.mp4", "pic.png"):
            (box.home / name).write_text(name)
        self.setwall = f'"{box.scripts}/macshell-setwall.sh"'
        self.state = box.home / ".config/macshell/wallpaper-video"

    def path(self, name):
        return str(self.box.home / name)

    def shown(self):
        """The file awww was last told to show."""
        return [c for c in self.box.calls("awww img")][-1].split()[2]


class ForeignPlayerTest(WallpaperCase):
    def test_only_own_players_stop(self):
        for action in ("bar.wpApply(PICTURE)", "bar.resetSettings()"):
            with self.subTest(action=action):
                self.setUp()
                out = self.box.bar(f"""
                    bar.wpApply("{self.path("b.mp4")}");
                    var players = fn => sh("pgrep -r R,S -ax mpvpaper", fn);
                    after(1500, () => players(before => {{
                        {action.replace("PICTURE", f'"{self.path("pic.png")}"')};
                        after(1500, () => players(end => done({{ before: before, end: end }})));
                    }}));
                """, before='setsid mpvpaper mine &')
                own = "macshell-mpv-DP-1.sock"
                self.assertIn(own, out["before"], "MacShell's own player never started")
                self.assertNotIn(own, out["end"])
                self.assertTrue(out["end"].endswith("mpvpaper mine"), "a player MacShell did not start was killed")


class LastPickWinsTest(WallpaperCase):
    def pick(self, *names, gap=0):
        steps = "".join(f'after({1 + i * gap}, () => bar.wpApply("{self.path(n)}"));' for i, n in enumerate(names))
        return self.box.bar(steps + "after(2300, () => done({ path: bar.wallpaperPath, video: bar.wallpaperVideo }));")

    def test_video_then_picture(self):
        for gap in (0, 300):
            with self.subTest(gap=gap):
                self.setUp()
                out = self.pick("a-slow.mp4", "pic.png", gap=gap)
                self.assertEqual((out["path"], out["video"]), (self.path("pic.png"), ""))
                self.assertFalse(self.state.exists(), "the video comes back at the next login")
                self.assertEqual(self.shown(), self.path("pic.png"))

    def test_video_then_video(self):
        for gap in (0, 300):
            with self.subTest(gap=gap):
                self.setUp()
                out = self.pick("a-slow.mp4", "b.mp4", gap=gap)
                self.assertEqual(out["video"], self.path("b.mp4"))
                self.assertEqual(self.state.read_text().strip(), self.path("b.mp4"))
                self.assertEqual(self.shown(), out["path"])
                play = (self.box.home / ".config/macshell/wallpaper-video-play").read_text().strip()
                self.assertTrue(self.box.calls("mpvpaper")[-1].endswith(play))

    def test_setwall_called_twice(self):
        for second in ("pic.png", "b.mp4"):
            with self.subTest(second=second):
                self.setUp()
                self.box.sh(f'{self.setwall} "{self.path("a-slow.mp4")}" & sleep 0.3\n'
                            f'{self.setwall} "{self.path(second)}" > second; wait $!; sleep 1')
                self.assertEqual(self.shown(), (self.box.dir / "second").read_text().strip())
                state = self.state.read_text().strip() if self.state.exists() else ""
                self.assertEqual(state, self.path(second) if second == "b.mp4" else "")


if __name__ == "__main__":
    unittest.main()
