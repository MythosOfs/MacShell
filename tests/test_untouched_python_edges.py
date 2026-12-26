"""Regression tests for edge cases in previously untouched MacShell Python helpers."""
from __future__ import annotations

import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"


def load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = old
    return module


class GeniusCleanTitleEdges(unittest.TestCase):
    def test_nested_bracket_groups_are_removed_without_leaving_closers(self):
        genius = load_module("genius_lyrics_edges", ROOT / "shared" / "genius-lyrics.py")
        cases = {
            "Song (Live (Remastered))": "Song",
            "Song [Live (Remastered)]": "Song",
            "Song (feat. A (B))": "Song",
            "Song - Radio Edit": "Song",
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                self.assertEqual(genius.clean_title(title), expected)


class TranscribePathsEdges(unittest.TestCase):
    def test_invalid_utf8_config_falls_back_to_default_profile(self):
        paths = load_module("transcribe_paths_edges", ASSETS / "_transcribe_paths.py")
        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td) / "ai-runtime.json"
            cfg.write_bytes(b"\xff\xfe{not utf8")
            env = {"HOME": td, "XDG_CONFIG_HOME": os.path.join(td, "config"),
                   "MACSHELL_AI_CONFIG": str(cfg)}
            self.assertEqual(paths.stt_profile(env=env), "hybrid")


class LauncherStatusClosedStdoutEdges(unittest.TestCase):
    def test_status_without_daemon_exits_cleanly_when_stdout_pipe_is_closed(self):
        scripts = ("notif-ai.py", "writing-tools.py", "shell-ai.py")
        for name in scripts:
            with self.subTest(script=name):
                with tempfile.TemporaryDirectory() as td:
                    env = {
                        "HOME": td,
                        "XDG_RUNTIME_DIR": td,
                        "XDG_STATE_HOME": os.path.join(td, "state"),
                        "PATH": "/usr/bin:/bin",
                    }
                    read_fd, write_fd = os.pipe()
                    os.close(read_fd)
                    try:
                        proc = subprocess.run(
                            [sys.executable, "-S", "-I", "-B", str(ASSETS / name), "status"],
                            env=env, stdout=write_fd, stderr=subprocess.PIPE,
                            text=True, timeout=20,
                        )
                    finally:
                        os.close(write_fd)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stderr, "")


class WritingToolsIdleEdges(unittest.TestCase):
    def test_invalid_writing_idle_env_does_not_crash_daemon_construction(self):
        with tempfile.TemporaryDirectory() as td:
            env = {
                "HOME": td,
                "XDG_RUNTIME_DIR": td,
                "XDG_CONFIG_HOME": os.path.join(td, "config"),
                "XDG_CACHE_HOME": os.path.join(td, "cache"),
                "MACSHELL_WRITING_IDLE": "not-a-number",
                "PATH": "/usr/bin:/bin",
            }
            code = (
                "import importlib.util, math, sys\n"
                "path = sys.argv[1]\n"
                "spec = importlib.util.spec_from_file_location('wt_edges', path)\n"
                "mod = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(mod)\n"
                "d = mod.Daemon()\n"
                "assert math.isfinite(d.idle) and d.idle > 0, d.idle\n"
            )
            proc = subprocess.run(
                [sys.executable, "-I", "-B", "-c", code, str(ASSETS / "writing_tools_core.py")],
                env=env, capture_output=True, text=True, timeout=40,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)


class LauncherWhichEdges(unittest.TestCase):
    def test_relative_path_entries_are_not_resolved_against_cwd(self):
        boot = load_module("launcher_boot_edges", ASSETS / "_launcher_boot.py")
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            tool = bin_dir / "local-tool"
            tool.write_text("#!/bin/sh\n", encoding="utf-8")
            tool.chmod(0o755)
            old = os.getcwd()
            os.chdir(root)
            try:
                self.assertEqual(boot.which("local-tool", env={"PATH": str(bin_dir)}), str(tool))
                self.assertEqual(boot.which("local-tool", env={"PATH": "bin"}), "")
                self.assertEqual(boot.which("local-tool", env={"PATH": "."}), "")
            finally:
                os.chdir(old)


if __name__ == "__main__":
    unittest.main()
