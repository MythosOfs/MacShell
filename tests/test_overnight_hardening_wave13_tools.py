"""Wave 13 hardening: edge cases in untouched non-QML tools and installer scripts.

Every check runs in a private temp directory with isolated HOME/args; nothing touches the
live desktop, Hyprland, greetd or a package manager.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PHASE2D = ROOT / "tools" / "shell-ai-tiny" / "phase2d_prefs.py"
BENCH = ROOT / "tools" / "bench_item498.py"
COMPARE = ROOT / "tools" / "compare_item498.py"
INSTALL_NATIVE = ROOT / "contrib" / "helium-tab-mixer" / "install-native-host.sh"


class Phase2dPrefsNumberValidationTest(unittest.TestCase):
    def run_tool(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(
            [sys.executable, "-I", "-B", str(PHASE2D), *args],
            env=env, capture_output=True, text=True, timeout=45,
        )

    def test_non_finite_and_negative_anchor_scale_is_rejected_cleanly(self):
        with tempfile.TemporaryDirectory(prefix="wave13-p2d-") as td:
            out = str(Path(td) / "prefs.jsonl")
            for scale in ("nan", "inf", "-inf", "-1"):
                with self.subTest(anchor_scale=scale):
                    r = self.run_tool("--out", out, "--edge", "0", "--app-chat", "0",
                                      "--multi", "0", f"--anchor-scale={scale}")
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertIn("anchor-scale", r.stderr.lower())
                    self.assertNotIn("Traceback", r.stderr)

    def test_negative_counts_are_rejected_cleanly(self):
        with tempfile.TemporaryDirectory(prefix="wave13-p2d-") as td:
            out = str(Path(td) / "prefs.jsonl")
            for flag in ("--edge", "--app-chat", "--multi"):
                with self.subTest(flag=flag):
                    r = self.run_tool("--out", out, "--edge", "0", "--app-chat", "0",
                                      "--multi", "0", "--anchor-scale", "0", flag, "-1")
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertIn(flag, r.stderr)
                    self.assertNotIn("Traceback", r.stderr)

    def test_zero_budget_run_still_works(self):
        with tempfile.TemporaryDirectory(prefix="wave13-p2d-") as td:
            out = Path(td) / "prefs.jsonl"
            r = self.run_tool("--out", str(out), "--edge", "0", "--app-chat", "0",
                              "--multi", "0", "--anchor-scale", "0")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(out.read_text(encoding="utf-8"), "")


class BenchItem498MissingRevisionTest(unittest.TestCase):
    def test_missing_revision_fails_closed_instead_of_empty_success(self):
        with tempfile.TemporaryDirectory(prefix="wave13-bench-") as td:
            missing = Path(td) / "no-such-revision"
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            r = subprocess.run(
                [sys.executable, "-I", "-B", str(BENCH), "--rev", str(missing), "--repeat", "1"],
                env=env, capture_output=True, text=True, timeout=45,
            )
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("rev", r.stderr.lower())
            self.assertNotIn("Traceback", r.stderr)


class CompareItem498MissingBaseTest(unittest.TestCase):
    def test_missing_base_tree_fails_cleanly_before_loading(self):
        with tempfile.TemporaryDirectory(prefix="wave13-compare-") as td:
            base = Path(td)
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            for candidate in (base / "missing", base):
                with self.subTest(base=str(candidate)):
                    r = subprocess.run(
                        [sys.executable, "-I", "-B", str(COMPARE), "--base", str(candidate), "--repeat", "1"],
                        env=env, capture_output=True, text=True, timeout=45,
                    )
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertIn("base", r.stderr.lower())
                    self.assertNotIn("Traceback", r.stderr)


class InstallNativeHostTargetValidationTest(unittest.TestCase):
    def test_existing_manifest_directory_is_rejected_without_temp_leak(self):
        with tempfile.TemporaryDirectory(prefix="wave13-native-") as td:
            t = Path(td)
            browser = t / "browser"
            manifest_dir = browser / "NativeMessagingHosts"
            manifest = manifest_dir / "dev.macshell.helium_audio.json"
            manifest.mkdir(parents=True)
            prefix = t / "prefix"
            r = subprocess.run(
                ["bash", str(INSTALL_NATIVE), "--browser-dir", str(browser),
                 "--prefix", str(prefix), "--extension-id", "a" * 32],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("manifest", r.stderr.lower())
            self.assertTrue(manifest.is_dir(), "the foreign directory at the manifest path must stay untouched")
            self.assertEqual(sorted(p.name for p in manifest_dir.iterdir()),
                             ["dev.macshell.helium_audio.json"])
            self.assertFalse((prefix / "helium-audio-bridge.py").exists(),
                             "nothing may be installed when the manifest target is invalid")


if __name__ == "__main__":
    unittest.main()
