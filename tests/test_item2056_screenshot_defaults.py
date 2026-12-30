"""Item 2056: new screenshots default to <Pictures>/Screenshots with a sortable, collision-free filename."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "MacShell" / "MacBarScreenshotBackend.qml"
BAR = ROOT / "MacShell" / "MacBar.qml"
GATE = ROOT / "MacShell" / "assets" / "screenshot-index-check.py"
SEARCH_QML = ROOT / "MacShell" / "ScreenshotSearch.qml"


def shot_script():
    text = BACKEND.read_text(encoding="utf-8")
    marker = "readonly property string shotFinishScript: ["
    start = text.index(marker) + len(marker) - 1
    end = text.index('].join("\\n")', start) + 1
    return "\n".join(json.loads(text[start:end]))


class DefaultFolderTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.pictures = self.home / "Bilder"
        self.desktop = self.home / "Schreibtisch"
        self.clip = self.root / "clip.png"
        self.notify = self.root / "notify.log"
        self.pictures.mkdir()

        def stub(name, body):
            path = self.bin / name
            path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
            path.chmod(0o755)

        stub("date", 'printf "2026-12-31_12-34-56\\n"')
        stub("wl-copy", f'cat > "{self.clip}"')
        stub("notify-send", f'printf "%s\\n" "$*" >> "{self.notify}"')
        stub("xdg-user-dir", f'case "$1" in DESKTOP) printf "%s\\n" "{self.desktop}";; PICTURES) printf "%s\\n" "{self.pictures}";; esac')

    def run_shot(self, dest="", desktop="0", tmp_name="macshot-out-1.png"):
        tmp = self.root / tmp_name
        tmp.write_bytes(b"\x89PNG\r\n\x1a\nfresh")
        env = {**os.environ, "HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}"}
        res = subprocess.run(
            ["sh", "-c", shot_script(), "sh", dest, "1", "0", "1", str(tmp), "@", desktop],
            env=env, capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        saved = [line.split("SAVED:", 1)[1] for line in res.stdout.splitlines() if line.startswith("SAVED:")]
        self.assertEqual(len(saved), 1, res.stdout + res.stderr)
        return Path(saved[0])

    def test_default_uses_xdg_pictures_screenshots_and_clean_name(self):
        first = self.run_shot(tmp_name="macshot-out-1.png")
        self.assertEqual(first.parent, self.pictures / "Screenshots")
        self.assertRegex(first.name, r"^Screenshot-2026-12-31_12-34-56\.png$")
        self.assertEqual(first.read_bytes(), b"\x89PNG\r\n\x1a\nfresh")
        self.assertEqual(sorted(p.name for p in first.parent.iterdir()), [first.name])

        second = self.run_shot(tmp_name="macshot-out-2.png")
        third = self.run_shot(tmp_name="macshot-out-3.png")
        self.assertEqual(second.name, "Screenshot-2026-12-31_12-34-56-2.png")
        self.assertEqual(third.name, "Screenshot-2026-12-31_12-34-56-3.png")
        self.assertEqual(sorted(p.name for p in first.parent.iterdir()),
                         ["Screenshot-2026-12-31_12-34-56-2.png",
                          "Screenshot-2026-12-31_12-34-56-3.png",
                          "Screenshot-2026-12-31_12-34-56.png"])

    def test_explicit_desktop_opt_in_still_lands_on_desktop(self):
        saved = self.run_shot(desktop="1")
        self.assertEqual(saved.parent, self.desktop)
        self.assertRegex(saved.name, r"^Screenshot-2026-12-31_12-34-56\.png$")

    def test_explicit_folder_overrides_default(self):
        custom = self.home / "Eigene"
        saved = self.run_shot(dest=str(custom))
        self.assertEqual(saved.parent, custom)

    def test_missing_xdg_user_dir_keeps_desktop_opt_in_on_desktop(self):
        xdg = self.bin / "xdg-user-dir"
        xdg.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        xdg.chmod(0o755)
        saved = self.run_shot(desktop="1")
        self.assertEqual(saved.parent, self.home / "Desktop")

    def test_missing_xdg_user_dir_default_falls_back_to_pictures_screenshots(self):
        xdg = self.bin / "xdg-user-dir"
        xdg.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        xdg.chmod(0o755)
        saved = self.run_shot()
        self.assertEqual(saved.parent, self.home / "Pictures" / "Screenshots")

    def test_shell_defaults_prefer_pictures_screenshots(self):
        bar = BAR.read_text(encoding="utf-8")
        self.assertRegex(bar, r"property bool screenshotDesktop: false\b")
        self.assertRegex(bar, r"property string screenshotDir: \"\"")
        self.assertIn("XDG_PICTURES_DIR", SEARCH_QML.read_text(encoding="utf-8"))

    def test_index_gate_reads_xdg_pictures_screenshots_by_default(self):
        shots = self.pictures / "Screenshots"
        shots.mkdir(parents=True)
        shot = shots / "Screenshot-2026-12-31_12-34-56.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n")
        cfg = self.root / "config"
        cfg.mkdir()
        (cfg / "user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/Bilder"\n', encoding="utf-8")
        env = {**os.environ, "HOME": str(self.home), "XDG_CONFIG_HOME": str(cfg),
               "XDG_CACHE_HOME": str(self.root / "cache")}
        code = (
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('gate', sys.argv[1])\n"
            "gate = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(gate)\n"
            "print(gate.signature(sys.argv[2], ''))\n"
        )
        out = subprocess.check_output([sys.executable, "-I", "-B", "-c", code, str(GATE), str(self.home)],
                                      env=env, text=True, timeout=30)
        self.assertIn(str(shot), out)


if __name__ == "__main__":
    unittest.main()
