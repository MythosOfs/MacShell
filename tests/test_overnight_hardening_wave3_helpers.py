"""Regression tests for Wave 3 hardening of untouched helper entry points."""
from __future__ import annotations

import ast
import importlib.util
import os
import pathlib
import struct
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"
SCRIPTS = ROOT / "scripts"


def _load(path: pathlib.Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_gate_function(path: pathlib.Path, func_name: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    body = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef))]
    ns = {}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), ns)
    return ns[func_name]


class GateAndCacheHardeningTests(unittest.TestCase):
    def test_settings_open_client_rejects_non_object_hyprctl_json(self) -> None:
        client = _load_gate_function(SCRIPTS / "gate" / "settings_open.py", "client")
        old_run = subprocess.run
        try:
            for payload in ("{}", "[1]", '["window"]', "null", "123", '"text"'):
                with self.subTest(payload=payload):
                    def fake_run(*args, **kwargs):
                        return SimpleNamespace(stdout=payload, returncode=0)

                    subprocess.run = fake_run
                    self.assertIsNone(client())
            subprocess.run = lambda *a, **k: SimpleNamespace(stdout='[{"class":"firefox"}]', returncode=0)
            self.assertEqual(client(), {"class": "firefox"})
        finally:
            subprocess.run = old_run

    def test_check_cache_node_version_survives_blocked_cache_parent(self) -> None:
        cc = _load(SCRIPTS / "check-cache.py", "macshell_check_cache_wave3")
        old_cache = os.environ.get("MACSHELL_CACHE_DIR")
        old_nocache = os.environ.get("MACSHELL_CHECK_NOCACHE")
        try:
            with tempfile.TemporaryDirectory(prefix="macshell-cache-wave3-") as td:
                blocked = pathlib.Path(td) / "blocked"
                blocked.write_text("not a directory", encoding="utf-8")
                os.environ["MACSHELL_CACHE_DIR"] = str(blocked)
                os.environ.pop("MACSHELL_CHECK_NOCACHE", None)
                version = cc._cached_node_version(sys.executable, sys.executable, "sig")
                self.assertTrue(version.startswith("Python "))
        finally:
            if old_cache is None:
                os.environ.pop("MACSHELL_CACHE_DIR", None)
            else:
                os.environ["MACSHELL_CACHE_DIR"] = old_cache
            if old_nocache is not None:
                os.environ["MACSHELL_CHECK_NOCACHE"] = old_nocache


class ImageDimsHardeningTests(unittest.TestCase):
    def test_truncated_header_chunks_print_nothing(self) -> None:
        script = ASSETS / "image-dims.py"
        cases = {
            "short-sof.jpg": (
                b"\xff\xd8\xff\xe0\x00\x02"
                b"\xff\xc0\x00\x02" + struct.pack(">BHH", 8, 123, 456)
            ),
            "short-ihdr.png": (
                b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 0) + b"IHDR" + struct.pack(">II", 321, 123)
            ),
        }
        with tempfile.TemporaryDirectory(prefix="macshell-dims-wave3-") as td:
            for name, data in cases.items():
                with self.subTest(name=name):
                    p = pathlib.Path(td) / name
                    p.write_bytes(data)
                    r = subprocess.run(
                        [sys.executable, "-I", str(script), str(p)],
                        capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(r.stdout, "")


class ClientWrapperHardeningTests(unittest.TestCase):
    def test_screenshot_search_tag_accepts_dash_path_after_double_dash(self) -> None:
        mod = _load(ASSETS / "screenshot-search.py", "macshell_ss_wave3")
        old_argv = sys.argv
        try:
            sys.argv = ["screenshot-search.py", "tag", "--", "-shot.png", "screen"]
            self.assertEqual(mod._tag_arguments(), ["-shot.png", "screen", "", "", ""])
            sys.argv = ["screenshot-search.py", "tag", "-shot.png", "screen"]
            self.assertIsNone(mod._tag_arguments())
        finally:
            sys.argv = old_argv

    def test_closed_stdin_client_exits_cleanly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-client-wave3-") as td:
            runtime = pathlib.Path(td) / "run"
            runtime.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith(("MACSHELL_", "PYTHON"))}
            env.update({
                "HOME": td,
                "XDG_RUNTIME_DIR": str(runtime),
                "XDG_CONFIG_HOME": str(pathlib.Path(td) / "config"),
                "XDG_DATA_HOME": str(pathlib.Path(td) / "data"),
                "XDG_CACHE_HOME": str(pathlib.Path(td) / "cache"),
                "XDG_STATE_HOME": str(pathlib.Path(td) / "state"),
            })
            r = subprocess.run(
                ["/bin/sh", "-c", 'exec 0<&-; exec "$@"', "sh", sys.executable,
                 str(ASSETS / "screenshot-search.py"), "client"],
                env=env, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, '{"type":"ready"}\n')
            self.assertEqual(r.stderr, "")


if __name__ == "__main__":
    unittest.main()
