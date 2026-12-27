"""Wave 15 hardening: fail-closed edge cases in untouched tools and scripts."""
from __future__ import annotations

import importlib.util
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
WALLPAUSE = ROOT / "hypr-macshell" / "scripts" / "macshell-wallpause.sh"
SOUNDS = ROOT / "hypr-macshell" / "scripts" / "macshell-make-sounds.py"
BENCH_MJS = ROOT / "tools" / "bench_macshell_100x.mjs"
PRUNE_VOCAB = ROOT / "tools" / "shell-ai-tiny" / "prune_vocab.py"
CAPTURES = ROOT / "scripts" / "gate" / "captures.sh"


def load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class WallpauseUnsafePathsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="wave15-wallpause-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.run_dir = self.tmp / "run"
        self.cache = self.tmp / "cache"
        self.state = self.tmp / "state"
        self.home = self.tmp / "home"
        for d in (self.run_dir, self.cache / "macshell", self.home):
            d.mkdir(parents=True)
        self.env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_STATE_HOME": str(self.state),
            "LC_ALL": "C",
        }
        self.marker = self.run_dir / "macshell-mpv-DP-1.paused"

    def run_wallpause(self, *args: str, timeout: float = 5.0):
        return subprocess.run(["sh", str(WALLPAUSE), *args], env=self.env,
                              capture_output=True, text=True, timeout=timeout)

    def test_symlinked_pause_marker_is_refused(self) -> None:
        victim = self.tmp / "victim"
        victim.write_text("KEEP\n", encoding="utf-8")
        self.marker.symlink_to(victim)
        r = self.run_wallpause("DP-1", "pause")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP\n")
        self.assertTrue(self.marker.is_symlink(), "the planted marker symlink must not be replaced or followed")

    def test_fifo_pause_marker_does_not_hang(self) -> None:
        os.mkfifo(self.marker)
        try:
            r = self.run_wallpause("DP-1", "pause", timeout=4.0)
        except subprocess.TimeoutExpired:
            self.fail("wallpause hung writing through a FIFO pause marker")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(stat.S_ISFIFO(os.lstat(self.marker).st_mode))

    def test_fifo_supfile_does_not_hang(self) -> None:
        os.mkfifo(self.cache / "macshell" / "wallsup.pid")
        try:
            r = self.run_wallpause("DP-1", "resume", timeout=4.0)
        except subprocess.TimeoutExpired:
            self.fail("wallpause hung reading a FIFO supervisor pid file")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.marker.read_text(encoding="utf-8").strip(), "false")


class MakeSoundsCliTest(unittest.TestCase):
    def test_unknown_option_is_rejected_without_writing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave15-sounds-") as td:
            out = pathlib.Path(td) / "sounds"
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            r = subprocess.run(
                [sys.executable, "-B", str(SOUNDS), "--dry-run", str(out)],
                env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("dry-run", r.stderr)
            self.assertFalse(out.exists(), "an unknown option must not be ignored and write sounds")


class BenchMjsCliTest(unittest.TestCase):
    def setUp(self) -> None:
        if shutil.which("node") is None:
            self.skipTest("node not installed")
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="wave15-bench-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.missing_root = str(self.tmp / "missing")

    def run_bench(self, *args: str):
        return subprocess.run(["node", str(BENCH_MJS), *args], capture_output=True, text=True, timeout=20)

    def test_repeat_at_first_position_is_validated(self) -> None:
        r = self.run_bench("--repeat", "0", self.missing_root)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("repeat", r.stderr.lower())

    def test_unknown_option_is_rejected(self) -> None:
        r = self.run_bench("--bogus", self.missing_root)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("bogus", r.stderr)


class PruneVocabCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = load_module("wave15_prune_vocab", PRUNE_VOCAB)

    def test_non_positive_vocab_size_is_rejected_before_loading_model(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave15-prune-") as td:
            base = pathlib.Path(td)
            corpus = base / "corpus.txt"
            corpus.write_text("hello world\n", encoding="utf-8")
            out = base / "out"
            for value in ("0", "-5"):
                with self.subTest(value=value):
                    fake = types.ModuleType("transformers")

                    def fail(*_args, **_kwargs):
                        raise AssertionError("tokenizer must not be loaded for an invalid vocab size")

                    fake.AutoTokenizer = types.SimpleNamespace(from_pretrained=fail)
                    with mock.patch.dict(sys.modules, {"transformers": fake}):
                        with self.assertRaises(SystemExit) as cm:
                            self.mod.main(["prune_vocab.py", "--base", "x", "--corpus", str(corpus),
                                           "--vocab-size", value, "--out", str(out)])
                    self.assertEqual(cm.exception.code, 2)
                    self.assertFalse(out.exists())

    def test_malformed_jsonl_corpus_fails_cleanly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave15-prune-json-") as td:
            base = pathlib.Path(td)
            out = base / "out"
            for name, content in (("broken", '{"text": "ok"}\n{not json\n'),
                                  ("scalar", "[1, 2]\n")):
                with self.subTest(name=name):
                    corpus = base / f"{name}.jsonl"
                    corpus.write_text(content, encoding="utf-8")
                    with self.assertRaises(SystemExit) as cm:
                        self.mod.main(["prune_vocab.py", "--base", "x", "--corpus", str(corpus),
                                       "--vocab-size", "16", "--out", str(out)])
                    self.assertEqual(cm.exception.code, 2)
                    self.assertFalse(out.exists())


class GateCapturesSpecTest(unittest.TestCase):
    def _run_spec(self, spec: str):
        td = tempfile.TemporaryDirectory(prefix="wave15-captures-")
        self.addCleanup(td.cleanup)
        tmp = pathlib.Path(td.name)
        gate = tmp / "root" / "scripts" / "gate"
        gate.mkdir(parents=True)
        shutil.copy2(CAPTURES, gate / "captures.sh")
        marker = tmp / "stack.log"
        stack = gate / "stack.sh"
        stack.write_text('#!/bin/bash\nprintf "ran\\n" >> "$STACK_LOG"\nexit 0\n', encoding="utf-8")
        stack.chmod(0o755)
        env = dict(os.environ, STACK_LOG=str(marker))
        r = subprocess.run(
            ["bash", str(gate / "captures.sh"), str(tmp / "out"), str(tmp / "base"), "2", "0", spec],
            env=env, capture_output=True, text=True, timeout=15,
        )
        return r, marker

    def test_invalid_specs_are_rejected_before_spawning_stacks(self) -> None:
        for spec in ("x:ui:typo:0:false", "x:ui:new:0:false:extra", "x:ui:new:0",
                     "../escape:ui:new:0:false", ":ui:new:0:false"):
            with self.subTest(spec=spec):
                r, marker = self._run_spec(spec)
                self.assertEqual(r.returncode, 2, (r.stdout, r.stderr))
                self.assertFalse(marker.exists(), "no stack may be spawned for an invalid spec")
                self.assertIn("spec", r.stderr.lower())


if __name__ == "__main__":
    unittest.main()
