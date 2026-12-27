import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FileUrlGuardTests(unittest.TestCase):
    def test_node_fileurl_extension_guard(self):
        proc = subprocess.run(["node", str(ROOT / "tests/test_audit_fileurl_edge.mjs")],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class LadybirdHandshakeHardeningTests(unittest.TestCase):
    def setUp(self):
        self.mod = load("audit_ladybird_bridge", "contrib/helium-tab-mixer/ladybird-audio-bridge.py")
        self.token = "a" * 64

    def headers(self, key="dGhlIHNhbXBsZSBub25jZQ==", query=None):
        lines = [
            f"GET /ws?token={query if query is not None else self.token} HTTP/1.1",
            "Host: 127.0.0.1:47321",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
            "Origin: moz-extension://11111111-2222-3333-4444-555555555555",
        ]
        return "\r\n".join(lines).encode("latin-1")

    def test_non_ascii_key_and_token_are_rejected_not_raised(self):
        accept, err = self.mod.parse_ws_upgrade(self.headers(key="\u00e4\u00e4\u00e4"), self.token)
        self.assertIsNone(accept)
        self.assertEqual(err[0], 400)
        accept, err = self.mod.parse_ws_upgrade(self.headers(query="%C3%A4" * 20), self.token)
        self.assertIsNone(accept)
        self.assertEqual(err[0], 403)

    def test_load_token_rejects_directory_and_fifo_without_blocking(self):
        with tempfile.TemporaryDirectory() as td:
            d = os.path.join(td, "token-dir")
            os.mkdir(d, 0o700)
            with self.assertRaises(ValueError):
                self.mod.load_token(d)
            fifo = os.path.join(td, "token-fifo")
            os.mkfifo(fifo, 0o600)
            code = (
                "import importlib.util,sys\n"
                f"spec=importlib.util.spec_from_file_location('lb', {str(ROOT / 'contrib/helium-tab-mixer/ladybird-audio-bridge.py')!r})\n"
                "m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
                "try:\n m.load_token(sys.argv[1])\nexcept ValueError:\n sys.exit(7)\nexcept Exception:\n sys.exit(8)\nsys.exit(0)\n"
            )
            proc = subprocess.run([sys.executable, "-I", "-B", "-c", code, fifo], capture_output=True, timeout=3)
            self.assertEqual(proc.returncode, 7)


class SpotlightPreviewPathTests(unittest.TestCase):
    def test_safe_preview_path_uses_directory_boundaries(self):
        mod = load("audit_spotlight_search_core", "MacShell/assets/spotlight_search_core.py")
        regular = types.SimpleNamespace(st_mode=stat.S_IFREG | 0o600)

        def check(real, expected):
            with mock.patch.object(os, "lstat", return_value=regular), \
                    mock.patch.object(os.path, "realpath", return_value=real):
                self.assertEqual(mod._safe_preview_path("/tmp/x"), expected, real)

        check("/etcetera/notes.txt", "/etcetera/notes.txt")
        check("/development/todo.md", "/development/todo.md")
        check("/bootcamp/readme.txt", "/bootcamp/readme.txt")
        check("/etc/passwd", None)
        check("/dev/shm/x", None)
        check("/home/user/.ssh/id_rsa", None)


class SemanticConfiguredDirsTests(unittest.TestCase):
    def test_invalid_content_dirs_fall_back_to_defaults(self):
        mod = load("audit_semantic_search_core", "MacShell/assets/semantic_search_core.py")
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "macbar" / "spotlight-content.json"
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({"contentDirs": ["", "   ", 5]}), encoding="utf-8")
            env = {"XDG_CONFIG_HOME": td, "HOME": td}
            with mock.patch.dict(os.environ, env, clear=False):
                dirs = mod.configured_dirs()
            expected = [str(Path(td) / d) for d in mod.DEFAULT_DIRS]
            self.assertEqual(dirs, expected)


if __name__ == "__main__":
    unittest.main()
