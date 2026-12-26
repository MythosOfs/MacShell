"""Item 1310: wallpaper rescan and appearance reset follow the latest choice."""
import json
import unittest

from macbar_rt import Sandbox


class WallpaperScanTest(unittest.TestCase):
    def test_latest_folder_wins_while_scan_is_running(self) -> None:
        box = Sandbox(self)
        box.stub("hyprctl", "echo '[]'")
        box.stub("gsettings", "exit 0")
        dir_a, dir_b = box.home / "wall-a", box.home / "wall-b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "a.png").write_text("a")
        (dir_b / "b.png").write_text("b")
        out = box.bar(f"""
            when(() => !!bar.wallPickerBackend(), () => {{
                bar.wpSetDir({json.dumps(str(dir_a))});
                bar.wpSetDir({json.dumps(str(dir_b))});
                after(800, () => done({{ files: bar.wpDirList }}));
            }});
        """)
        self.assertEqual(out["files"], [str(dir_b / "b.png")])


class ResetAppearanceTest(unittest.TestCase):
    def test_reset_syncs_system_scheme(self) -> None:
        box = Sandbox(self)
        box.stub("hyprctl", "echo '[]'")
        box.stub("gsettings", "exit 0")
        box.settings(appearanceMode="light", darkMode=False)
        out = box.bar(f"""
            bar.resetSettings();
            after(200, () => done({{ mode: bar.appearanceMode, dark: bar.darkMode }}));
        """)
        self.assertEqual(out, {"mode": "dark", "dark": True})
        sets = [c for c in box.calls("gsettings set") if "color-scheme prefer-dark" in c]
        self.assertTrue(sets, "reset did not update the system color scheme:\n" + "\n".join(box.calls("gsettings")))


if __name__ == "__main__":
    unittest.main()
