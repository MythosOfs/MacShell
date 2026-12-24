"""Item 792: the last wallpaper picked is the one that stays, only MacShell's own video players are touched, and a video
nobody can see stays paused, also across a shell restart and around Game Mode."""
import json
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


class Desktop(WallpaperCase):
    """One monitor whose desktop is either free or covered by a window."""
    game = {"class": "steam_app_1", "fullscreen": 2}
    evals_fail = 0

    def desktop(self, covered=False, active=None):
        monitor = {"name": "DP-1", "id": 0, "width": 1920, "height": 1080, "transform": 0, "activeWorkspace": {"id": 1}}
        window = {"address": "0x1", "mapped": True, "monitor": 0, "workspace": {"id": 1}, "size": [1920, 1080]}
        self.box.stub("hyprctl", f"""
case "$*" in
    *batch*) ;;
    *monitors*) echo '{json.dumps([monitor])}' ;;
    *clients*) echo '{json.dumps([window] if covered else [])}' ;;
    *activewindow*) echo '{json.dumps(active or {})}' ;;
    getoption*) echo "int: 1" ;;
    eval*) echo x >> evals; [ "$(wc -l < evals)" -gt {self.evals_fail} ] ;;
esac""")

    def paused(self):
        marker = self.box.runtime / "macshell-mpv-DP-1.paused"
        return marker.read_text().strip() if marker.exists() else ""


class PausedVideoTest(Desktop):
    def test_pause_while_the_player_is_being_prepared(self):
        self.desktop()
        self.box.sh(f"""{self.setwall} "{self.path("a-slow.mp4")}" &
            sleep 0.3; echo true > "$XDG_RUNTIME_DIR/macshell-mpv-GONE.paused"
            {self.box.scripts}/macshell-wallpause.sh DP-1 pause; wait; sleep 1""")
        self.assertEqual(self.paused(), "true")
        self.assertFalse((self.box.runtime / "macshell-mpv-GONE.paused").exists())

    def test_shell_restart(self):
        for covered, before in ((True, "true"), (False, "true"), (True, "false")):
            with self.subTest(covered=covered, before=before):
                self.setUp()
                self.desktop(covered)
                self.box.settings(wallpaperVideo=self.path("b.mp4"))
                (self.box.runtime / "macshell-mpv-DP-1.paused").write_text(before + "\n")
                self.box.bar("after(5000, () => done());")
                self.assertTrue(self.box.calls("mpvpaper"), "the video never started")
                self.assertEqual(self.paused(), "true" if covered else "false")


class GameModeTest(Desktop):
    def restored(self):
        return [c for c in self.box.calls("hyprctl eval") if "enabled = true" in c]

    def test_off_is_retried_until_hyprland_answers(self):
        self.evals_fail = 3                                       # the first one is Game Mode going on
        self.desktop()
        out = self.box.bar(f"""
            var players = fn => sh("pgrep -r T -x mpvpaper | wc -l", fn);
            bar.wpApply("{self.path("b.mp4")}");
            after(1500, () => {{ bar.gamingMode = true; after(1000, () => players(on => {{
                bar.gamingMode = false;
                after(1000, () => players(off => after(6000, () => done({{ on: on, off: off }}))));
            }})); }});
        """)
        self.assertEqual(out, {"on": "1", "off": "0"}, "frozen players: only while Game Mode is on")
        self.assertEqual(len(self.restored()), 3)
        self.assertFalse((self.box.runtime / "macshell-gaming.state").exists())

    def test_shell_restart(self):
        for active in (self.game, None):
            with self.subTest(active=active):
                self.setUp()
                self.desktop(active=active)
                (self.box.runtime / "macshell-gaming.state").write_text("blur=1\nshadow=1\nanim=1\nprofile=\n")
                out = self.box.bar("after(3000, () => done({ gaming: bar.gaming }));")
                self.assertEqual(out["gaming"], active is not None)
                self.assertEqual(len(self.restored()), 0 if active else 1)

    def test_missing_script_is_no_warning(self):
        self.desktop()
        (self.box.scripts / "macshell-gaming.sh").unlink()
        self.box.bar("""after(2500, () => { bar.gamingMode = true; after(1000, () => { bar.gamingMode = false;
            after(1000, () => done()); }); });""")
        self.assertNotIn("Process failed to start", "\n".join(l for l in self.box.log.splitlines() if "macshell-gaming" in l))


if __name__ == "__main__":
    unittest.main()
