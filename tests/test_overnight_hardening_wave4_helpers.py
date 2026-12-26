"""Item 1433: edge-case hardening for untouched assets helper scripts (wave 4)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import marshal
import os
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"


def _load(name: str, filename: str):
    path = ASSETS / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class InotifyLockFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ino = _load("ino_w4_helpers", "inotify_core.py")

    def test_open_lock_fd_refuses_hardlinked_lock_path(self):
        with tempfile.TemporaryDirectory(prefix="w4-hardlink-") as td:
            victim = pathlib.Path(td) / "victim.txt"
            victim.write_text("keep-victim", encoding="utf-8")
            victim.chmod(0o644)
            lock = pathlib.Path(td) / "lock"
            os.link(victim, lock)
            try:
                fd = self.ino.open_lock_fd(str(lock))
            except PermissionError:
                pass
            else:
                os.close(fd)
                self.fail("open_lock_fd accepted a hardlinked lock path")
            self.assertEqual(stat.S_IMODE(os.stat(victim).st_mode), 0o644)
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep-victim")


class SemanticEmbedArgvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sem = _load("sem_w4_helpers", "semantic-search.py")

    def test_trailing_device_and_ngl_flags_are_dropped(self):
        for trailing in ("--device", "-ngl"):
            with self.subTest(trailing=trailing):
                argv = self.sem._embed_server_argv(
                    ["/usr/bin/llama-server"], "/m.gguf", ["--embedding", trailing], 8123, None
                )
                self.assertEqual(argv.count("--device"), 1, argv)
                self.assertEqual(argv[argv.index("--device") + 1], "none", argv)
                self.assertEqual(argv.count("-ngl"), 1, argv)
                self.assertEqual(argv[argv.index("-ngl") + 1], "0", argv)


class SnapshotHeadDecoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = _load("idx_w4_helpers", "spotlight_index_core.py")

    def test_empty_and_truncated_heads_return_none(self):
        self.assertIsNone(self.core.decode_snapshot_head(b""))
        self.assertIsNone(self.core.decode_snapshot_head(b"\x28"))
        self.assertIsNone(self.core.decode_snapshot_head(b"\x29"))

    def test_tuple_head_roundtrip(self):
        payload = marshal.dumps((("/tmp/a", "/tmp/b"), 1, 2), 4)
        self.assertEqual(self.core.decode_snapshot_head(payload), ["/tmp/a", "/tmp/b"])


class SpotlightClientEintrTests(unittest.TestCase):
    def _run_client(self, filename: str, result_code: int):
        path = ASSETS / filename
        src = path.read_text(encoding="utf-8")
        marker = '\nif __name__ != "__main__":'
        self.assertIn(marker, src)
        ns = {"__name__": "w4_wrapper_" + path.stem, "__file__": str(path), "__package__": None}
        exec(compile(src.split(marker, 1)[0], str(path), "exec"), ns)
        calls = []

        def flaky_select(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise InterruptedError("simulated EINTR")
            return ([0], [], [])

        class FakeCore:
            @staticmethod
            def warm_client():
                return None

            @staticmethod
            def client_loop(**kwargs):
                return result_code

        fake_core = FakeCore()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            if "_warm_client_core" in ns:
                stack.enter_context(mock.patch.dict(ns, {"_warm_client_core": lambda: None}))
            stack.enter_context(mock.patch.dict(ns, {"_load_core_mod": lambda: fake_core}))
            stack.enter_context(mock.patch.dict(ns, {"_stdin_waiting": lambda: True}))
            stack.enter_context(mock.patch("select.select", side_effect=flaky_select))
            rc = ns["main"](["script.py", "client"])
        self.assertEqual(len(calls), 2, "client must retry select after EINTR")
        self.assertEqual(rc, result_code)

    def test_spotlight_search_client_retries_select_eintr(self):
        self._run_client("spotlight-search.py", 41)

    def test_spotlight_providers_client_retries_select_eintr(self):
        self._run_client("spotlight-providers.py", 42)


if __name__ == "__main__":
    unittest.main()
