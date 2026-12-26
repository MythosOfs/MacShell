"""Wave 5 hardening tests for untouched tools/contrib/hypr-macshell helpers."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parent.parent


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestColabDataCleanLine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module(REPO / "tools" / "shell-ai-tiny" / "generate_data_colab.py",
                              "wave5_generate_data_colab")

    def test_clean_line_keeps_decimal_requests(self):
        self.assertEqual(self.mod.clean_line("10.5 minuten timer"), "10.5 minuten timer")
        self.assertEqual(self.mod.clean_line("1.5 minuten bitte"), "1.5 minuten bitte")

    def test_clean_line_still_strips_real_numbering(self):
        self.assertEqual(self.mod.clean_line("1. timer 5 minuten"), "timer 5 minuten")
        self.assertEqual(self.mod.clean_line("2) bitte lauter"), "bitte lauter")
        self.assertEqual(self.mod.clean_line("- öffne spotify"), "öffne spotify")


class TestTrainColabPreTokenizer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module(REPO / "tools" / "shell-ai-tiny" / "train_colab.py",
                              "wave5_train_colab")

    def test_discover_pre_tokenizer_runs_convert_without_name_error(self):
        hub = types.ModuleType("huggingface_hub")
        hub.snapshot_download = lambda base: "/fake/base"
        gguf = types.ModuleType("gguf")

        class FakeReader:
            fields = {"tokenizer.ggml.pre": types.SimpleNamespace(contents=lambda: [b"gpt2"])}

            def __init__(self, path):
                self.path = path

        gguf.GGUFReader = FakeReader
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.dict(sys.modules, {"huggingface_hub": hub, "gguf": gguf}), \
                mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            pre = self.mod._discover_pre_tokenizer("base", td, td)
            self.assertEqual(pre, "gpt2")
            self.assertTrue(run.called)
            self.assertEqual((Path(td) / "pre_tokenizer.txt").read_text(encoding="utf-8"), "gpt2")


class TestWallpauseFallbackDir(unittest.TestCase):
    def test_marker_is_created_when_state_dir_is_missing(self):
        script = REPO / "hypr-macshell" / "scripts" / "macshell-wallpause.sh"
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            env = {
                "HOME": str(t / "home"),
                "PATH": "/usr/bin:/bin",
                "XDG_RUNTIME_DIR": str(t / "no-runtime"),
                "XDG_STATE_HOME": str(t / "state"),
                "XDG_CACHE_HOME": str(t / "cache"),
            }
            proc = subprocess.run(["/bin/sh", str(script), "HDMI-A-1", "pause"],
                                  env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            marker = t / "state" / "macshell" / "macshell-mpv-HDMI-A-1.paused"
            self.assertTrue(marker.is_file(), "pause marker was lost because the run dir was not created")
            self.assertEqual(marker.read_text(encoding="utf-8").strip(), "true")


class TestNestedShotsTrapCleanup(unittest.TestCase):
    def test_failed_pkill_does_not_abort_trap_cleanup(self):
        script = REPO / "contrib" / "hypr-terminal-glass" / "test" / "nested-shots.sh"
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            fake = t / "bin"
            fake.mkdir()
            tmpdir = t / "tmp"
            tmpdir.mkdir()
            stopped = t / "stopped"
            (fake / "python3").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            (fake / "pkill").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            (fake / "hypr-test").write_text(
                "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$MARKER\"\n", encoding="utf-8")
            for p in fake.iterdir():
                p.chmod(0o755)
            env = {
                "HOME": str(t / "home"),
                "PATH": f"{fake}:/usr/bin:/bin",
                "TMPDIR": str(tmpdir),
                "MARKER": str(stopped),
                "XDG_RUNTIME_DIR": str(t / "runtime"),
            }
            proc = subprocess.run(["bash", str(script), str(t / "out")],
                                  env=env, capture_output=True, text=True, timeout=15)
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(stopped.is_file() and stopped.read_text(encoding="utf-8").strip(),
                            "hypr-test stop was skipped after pkill returned 1")
            self.assertEqual(list(tmpdir.iterdir()), [],
                             "temporary work dir leaked after the EXIT trap aborted")


class TestVramReleaseMissingPid(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module(
            REPO / "contrib" / "hypr-terminal-glass" / "test" / "vram-release.py",
            "wave5_vram_release")

    def test_missing_process_reports_zero_instead_of_raising(self):
        self.assertEqual(self.mod.vram_mib(2**31 - 1), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
