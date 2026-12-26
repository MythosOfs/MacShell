import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "MacShell" / "assets" / "screenshot-search.py"
GATE = SCRIPT.with_name("screenshot-index-check.py")
CORE = SCRIPT.with_name("screenshot_search_core.py")
SHOT_BACKEND = ROOT / "MacShell" / "MacBarScreenshotBackend.qml"


def load_core():
    spec = importlib.util.spec_from_file_location("macshell_screenshot_core_item1329", CORE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def extract_shot_finish_script():
    text = SHOT_BACKEND.read_text(encoding="utf-8")
    marker = "readonly property string shotFinishScript: ["
    start = text.index(marker) + len(marker) - 1
    end = text.index('].join("\\n")', start) + 1
    return "\n".join(json.loads(text[start:end]))


class IndexGateRelativeFolderTest(unittest.TestCase):
    def test_relative_folder_is_resolved_against_home_like_indexer(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name).resolve()
        home = root / "home"
        (home / "Desktop").mkdir(parents=True)
        (home / "Shots").mkdir()
        cwd = root / "work"
        (cwd / "Shots").mkdir(parents=True)
        home_shot = home / "Shots" / "Screenshot-home.png"
        cwd_shot = cwd / "Shots" / "Screenshot-cwd.png"
        home_shot.write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
        cwd_shot.write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
        env = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
               "XDG_CACHE_HOME": str(home / ".cache")}
        code = (
            "import importlib.util, sys\n"
            "spec = importlib.util.spec_from_file_location('gate', sys.argv[1])\n"
            "gate = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(gate)\n"
            "print(gate.signature(sys.argv[2], sys.argv[3]))\n"
        )
        out = subprocess.check_output([sys.executable, "-I", "-B", "-c", code, str(GATE), str(home), "Shots"],
                                      cwd=cwd, env=env, text=True, timeout=30)
        self.assertIn(str(home_shot), out)
        self.assertNotIn(str(cwd_shot), out)


class ScreenshotDomainNamingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = load_core()

    def test_two_level_country_suffix_uses_registered_name(self):
        self.assertEqual(self.core.site_from_domain("www.example.co.uk"), "example")
        self.assertEqual(self.core.site_from_domain("shop.example.com.au"), "example")
        self.assertEqual(self.core.site_from_domain("docs.example.org.uk"), "example")

    def test_plain_domains_keep_their_name(self):
        self.assertEqual(self.core.site_from_domain("example.com"), "example")
        self.assertEqual(self.core.site_from_domain("www.example.de"), "example")


class ShotFinishCollisionTest(unittest.TestCase):
    def test_exhausted_timestamp_suffix_never_overwrites_an_existing_capture(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name).resolve()
        home = root / "home"
        home.mkdir()
        bin_dir = root / "bin"
        bin_dir.mkdir()
        date = bin_dir / "date"
        date.write_text('#!/bin/sh\nprintf "2026-12-06_20-00-00\\n"\n', encoding="utf-8")
        date.chmod(0o755)

        dest = home / "Shots"
        dest.mkdir()
        base = "Screenshot-2026-12-06_20-00-00"
        existing = {}
        names = [f"{base}.png"] + [f"{base}-{i}.png" for i in range(2, 100)]
        for idx, name in enumerate(names):
            path = dest / name
            payload = f"OLD-{idx}".encode()
            path.write_bytes(payload)
            existing[path] = payload

        tmp = root / "macshot-out.png"
        payload = b"\x89PNG\r\n\x1a\nfresh-capture"
        tmp.write_bytes(payload)
        env = {**os.environ, "HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
        script = extract_shot_finish_script()
        res = subprocess.run(
            ["sh", "-c", script, "sh", str(dest), "1", "0", "0", str(tmp), "@", "0", "", "", "", "", ""],
            env=env, capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        saved_lines = [line.split("SAVED:", 1)[1] for line in res.stdout.splitlines() if line.startswith("SAVED:")]
        self.assertEqual(len(saved_lines), 1, res.stdout + res.stderr)
        saved = Path(saved_lines[0])
        self.assertEqual(saved.parent, dest)
        self.assertEqual(saved.name, f"{base}-100.png")
        self.assertEqual(saved.read_bytes(), payload)
        for path, old in existing.items():
            self.assertEqual(path.read_bytes(), old)


if __name__ == "__main__":
    unittest.main()
