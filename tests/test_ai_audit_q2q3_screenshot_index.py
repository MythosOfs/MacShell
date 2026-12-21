"""Screenshot index: stamp survives st_dev changes (btrfs reboots); vision_state never connects to the socket."""

from __future__ import annotations

from contextlib import closing
import importlib.util
import os
from pathlib import Path
import select
import socket
import sqlite3
import sys
import tempfile
import types
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, ASSETS / file)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


class StampTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="shot-q2-")
        self.addCleanup(tmp.cleanup)
        self.t = Path(tmp.name)
        home = self.t / "home"
        (home / "Desktop").mkdir(parents=True)
        env = unittest.mock.patch.dict(os.environ, {
            "HOME": str(home), "XDG_CONFIG_HOME": str(self.t / "config"), "XDG_CACHE_HOME": str(self.t / "cache")})
        env.start()
        self.addCleanup(env.stop)
        self.folder = self.t / "shots"
        self.folder.mkdir()
        self.core = _load("q2_core", "screenshot_search_core.py")
        self.addCleanup(self.core._close_db_cache)
        self.shot = self.folder / "Screenshot-2026-12-01_10-00-00.png"
        self.shot.write_bytes(b"\x89PNG\r\n\x1a\nxx")
        self.db_path = self.t / "index.sqlite3"

    def _index(self):
        with closing(self.core.open_index_db(self.db_path)) as db:
            with unittest.mock.patch.object(self.core, "_process_media", return_value=({}, 0, {})), \
                    unittest.mock.patch.object(self.core, "_compute_languages", return_value=""):
                result, _ = self.core._full_index(db, str(self.folder), 0, 0)
            return result["indexed"], db.execute("SELECT stamp, ocr FROM shots_meta").fetchall()

    def test_stamp_has_no_device(self):
        info = self.shot.lstat()
        self.assertEqual(self.core.file_stamp(info), f"{info.st_ino}:{info.st_size}:{info.st_mtime_ns}")
        gate = _load("q2_gate", "screenshot-index-check.py")
        files = eval(gate.signature(str(self.t / "home"), str(self.folder)))[0]
        self.assertEqual(files, [[str(self.shot), self.core.file_stamp(info)]])

    def test_device_change_keeps_row(self):
        self.assertEqual(self._index()[0], 1)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("UPDATE shots_meta SET ocr='kept text'")
        real = self.shot.lstat()
        fake = types.SimpleNamespace(st_dev=real.st_dev + 18, st_ino=real.st_ino, st_size=real.st_size,
                                     st_mtime_ns=real.st_mtime_ns)
        self.assertNotEqual(fake.st_dev, real.st_dev)
        self.assertEqual(self.core.file_stamp(fake), self.core.file_stamp(real))
        count, rows = self._index()
        self.assertEqual(count, 0)
        self.assertEqual(rows[0][1], "kept text")

    def test_legacy_four_part_stamp_migrated_not_reindexed(self):
        self._index()
        info = self.shot.lstat()
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("UPDATE shots_meta SET stamp=?, ocr='kept text'",
                       (f"55:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}",))
        count, rows = self._index()
        self.assertEqual(count, 0)
        self.assertEqual(rows, [(self.core.file_stamp(info), "kept text")])
        self.assertEqual(self._index()[0], 0)

    def test_real_changes_still_detected(self):
        self._index()
        self.shot.write_bytes(b"\x89PNG\r\n\x1a\nlonger content")
        self.assertEqual(self._index()[0], 2)  # delete + insert

    def test_read_image_ignores_legacy_device_but_catches_change(self):
        info = self.shot.lstat()
        stamp = self.core.file_stamp(info)
        self.assertEqual(self.core.read_image(str(self.shot), stamp), self.shot.read_bytes())
        self.shot.write_bytes(b"\x89PNG\r\n\x1a\nchanged!!")
        with self.assertRaises(self.core.ImageChanged):
            self.core.read_image(str(self.shot), stamp)


class VisionStateTest(unittest.TestCase):
    def setUp(self):
        self.gate = _load("q3_gate", "screenshot-index-check.py")

    def _state(self, port):
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SCREENSHOT_VISION_PORT": str(port)}):
            return self.gate.vision_state()

    def test_listener_detected_without_any_connection(self):
        with socket.socket() as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(8)
            port = srv.getsockname()[1]
            with unittest.mock.patch.object(socket.socket, "connect", side_effect=AssertionError("connect")), \
                    unittest.mock.patch.object(socket.socket, "connect_ex", side_effect=AssertionError("connect_ex")):
                self.assertEqual(self._state(port), [port, 1])
            self.assertEqual(select.select([srv], [], [], 0.2)[0], [], "a connection reached the listener")

    def test_no_listener(self):
        with socket.socket() as srv:
            srv.bind(("127.0.0.1", 0))
            port = srv.getsockname()[1]
        self.assertEqual(self._state(port), [port, 0])

    def test_invalid_port(self):
        self.assertEqual(self._state("x"), [0, 0])
        self.assertEqual(self._state(0), [0, 0])
        self.assertEqual(self._state(70000), [0, 0])


if __name__ == "__main__":
    unittest.main()
