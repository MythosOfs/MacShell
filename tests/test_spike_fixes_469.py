"""Regression tests for Item 469, Python side.

The screenshot index gate must serve its millisecond "nothing changed" fast path without ever
running the full indexer (and therefore without OCR/ImageMagick) when the screenshot folders are
unchanged. This also guards the pending computation that used to keep the gate from ever settling
on "clean" when the vision server is off.
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "MacShell" / "assets" / "screenshot-search.py"
GATE = ROOT / "MacShell" / "assets" / "screenshot-index-check.py"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class IndexGateFastPathTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.home = self.tmp / "home"
        self.folder = self.home / "Pictures" / "Screenshots"
        self.folder.mkdir(parents=True)
        (self.home / "Desktop").mkdir()
        self.cache = self.tmp / "cache"
        self.env = {**os.environ, "HOME": str(self.home),
                    "XDG_CONFIG_HOME": str(self.home / ".config"),
                    "XDG_CACHE_HOME": str(self.cache)}

    def gate_copy(self):
        directory = self.tmp / "bin"
        directory.mkdir(exist_ok=True)
        gate = directory / "screenshot-index-check.py"
        shutil.copyfile(GATE, gate)
        marker = self.tmp / "full-ran"
        (directory / "screenshot-search.py").write_text(
            "import sys, pathlib\n"
            f"pathlib.Path({str(marker)!r}).write_text('ran')\n"
            "print('{\"ocr\": false, \"vision\": \"off\", \"pending\": false}')\n")
        return gate, marker

    def test_unchanged_folder_skips_the_full_indexer(self):
        shot = self.folder / "Screenshot-2026-12-13_10-00-00.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n")
        gate, marker = self.gate_copy()
        module = load(gate, "gate_copy")
        sig = module.signature(str(self.home), str(self.folder))
        state = self.cache / "macbar" / "screenshot-search"
        state.mkdir(parents=True)
        (state / "index.sqlite3").write_bytes(b"")
        (state / "scan.stamp").write_text(sig + "\nclean\n" + json.dumps({"ocr": False, "vision": "off"}) + "\n")
        result = subprocess.run([sys.executable, "-B", str(gate), "index", f"--folder={self.folder}"],
                                env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker.exists(), "the full indexer must not run when nothing changed")
        self.assertIn("vision", result.stdout)

    def test_changed_folder_runs_the_full_indexer(self):
        gate, marker = self.gate_copy()
        module = load(gate, "gate_copy_changed")
        sig = module.signature(str(self.home), str(self.folder))
        state = self.cache / "macbar" / "screenshot-search"
        state.mkdir(parents=True)
        (state / "index.sqlite3").write_bytes(b"")
        (state / "scan.stamp").write_text(sig + "\nclean\n" + json.dumps({"ocr": False}) + "\n")
        (self.folder / "Screenshot-2026-12-13_10-00-01.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        result = subprocess.run([sys.executable, "-B", str(gate), "index", f"--folder={self.folder}"],
                                env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(marker.exists(), "a changed folder must reach the full indexer")


class PendingComputationTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.home = self.tmp / "home"
        self.folder = self.home / "Pictures" / "Screenshots"
        self.folder.mkdir(parents=True)
        (self.home / "Desktop").mkdir()
        self.cache = self.tmp / "cache"
        self.saved = {k: os.environ.get(k) for k in ("HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME")}
        self.addCleanup(self.restore_env)
        os.environ["HOME"] = str(self.home)
        os.environ["XDG_CACHE_HOME"] = str(self.cache)
        os.environ["XDG_CONFIG_HOME"] = str(self.home / ".config")

    def restore_env(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_vision_off_does_not_keep_the_index_pending(self):
        module = load(SCRIPT, "screenshot_search_pending")
        real_which = module.shutil.which
        module.shutil.which = lambda name: None if name == "tesseract" else real_which(name)
        module.desktop_folder = lambda: self.home / "Desktop"
        try:
            (self.folder / "Screenshot-2026-12-13_10-00-00.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            directory = module.storage()
            directory.mkdir(parents=True)
            with sqlite3.connect(directory / "index.sqlite3") as db:
                result = module.index(db, str(self.folder), 0, 0)
        finally:
            module.shutil.which = real_which
        self.assertFalse(result["ocr"])
        self.assertEqual(result["vision"], "off")
        self.assertFalse(result["pending"],
                         "with the vision server off and no OCR engine, nothing is pending: the gate can cache 'clean'")


if __name__ == "__main__":
    unittest.main()
