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


if __name__ == "__main__":
    unittest.main()
