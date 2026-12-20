"""Regression tests for OCR quarantine, vision gate, port ownership cache, search coalescing and QML safety net."""

from __future__ import annotations

from contextlib import closing
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from contextlib import redirect_stdout

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"
SHOT = ASSETS / "screenshot-search.py"
GATE = ASSETS / "screenshot-index-check.py"
QML = ROOT / "MacShell" / "ScreenshotSearch.qml"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SHOT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def _load_gate(name: str):
    spec = importlib.util.spec_from_file_location(name, GATE)
    assert spec is not None and spec.loader is not None
    gate = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(gate)
    finally:
        sys.dont_write_bytecode = old
    return gate


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="shot-w3-")
        self.addCleanup(self._tmp.cleanup)
        self.t = Path(self._tmp.name)
        self.home = self.t / "home"
        self.cache = self.t / "cache"
        self.config = self.t / "config"
        self.desktop = self.home / "Desktop"
        self.folder = self.home / "Pictures" / "Screenshots"
        for directory in (self.home, self.cache, self.config, self.desktop, self.folder):
            directory.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_CONFIG_HOME": str(self.config),
            "PYTHONDONTWRITEBYTECODE": "1",
            "MACSHELL_SCREENSHOT_VISION_PORT": "0",
        }

    def db_path(self):
        path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def seed_shots(self, mod, count):
        db_path = self.db_path()
        with closing(mod.open_index_db(db_path)) as db:
            rows = []
            for i in range(count):
                path = self.folder / f"corrupt-{i}.png"
                path.write_bytes(b"\x89PNG\r\n\x1a\nnot-a-real-image")
                info = os.lstat(path)
                rows.append((f"corrupt-{i}.png", str(path), mod.file_stamp(info), info.st_mtime_ns))
            with db:
                db.executemany(
                    "INSERT INTO shots_meta(name, path, stamp, modified) VALUES (?, ?, ?, ?)", rows)
        return db_path


class OcrQuarantineTest(Base):
    def test_24_corrupt_pngs_quarantined_then_no_respawn(self):
        mod = _load("w3_ocr_quarantine")
        self.addCleanup(mod._close_db_cache)
        db_path = self.seed_shots(mod, 24)
        calls = []

        def fake_recognize(_data, _languages):
            calls.append(1)
            raise mod.subprocess.CalledProcessError(1, ["tesseract"])

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.object(mod.shutil, "which", return_value="/usr/bin/tesseract"), \
                unittest.mock.patch.dict(mod.__dict__, {"recognize": fake_recognize}):
            vision, pending, progress = mod._core()._process_media(db, 0, 0, "eng")
            self.assertEqual(vision, "off")
            self.assertFalse(pending)
            self.assertEqual(len(calls), 24)
            self.assertEqual(progress["wrote"], 0)
            rows = db.execute("SELECT ocr, ocr_lang FROM shots_meta").fetchall()
            self.assertEqual(rows, [(None, "failed:eng")] * 24)

            calls.clear()
            vision, pending, progress = mod._core()._process_media(db, 0, 0, "eng")
            self.assertFalse(pending)
            self.assertEqual(calls, [], "quarantined OCR failures must not spawn tesseract again")
            self.assertEqual(progress["wrote"], 0)

    def test_file_change_and_language_switch_retry(self):
        mod = _load("w3_ocr_retry")
        self.addCleanup(mod._close_db_cache)
        core = mod._core()
        db_path = self.seed_shots(mod, 2)
        calls = []

        def fail(_data, _languages):
            calls.append(("fail", _languages))
            raise mod.subprocess.CalledProcessError(1, ["tesseract"])

        def succeed(_data, languages):
            calls.append(("ok", languages))
            return "recovered text"

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(mod.shutil, "which", return_value="/usr/bin/tesseract"), \
                unittest.mock.patch.dict(mod.__dict__, {"recognize": fail}):
            core._process_media(db, 0, 0, "eng")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta WHERE ocr_lang='failed:eng'").fetchone()[0], 2)

            calls.clear()
            with unittest.mock.patch.dict(mod.__dict__, {"recognize": succeed}):
                changed = self.folder / "corrupt-0.png"
                changed.write_bytes(b"\x89PNG\r\n\x1a\nchanged")
                with unittest.mock.patch.object(core, "_compute_languages", return_value="eng"):
                    result, _languages = core._full_index(db, str(self.folder), 0, 0)
                self.assertEqual(result["ocr"], True)
                self.assertEqual(calls, [("ok", "eng")])
                row = db.execute("SELECT ocr, ocr_lang FROM shots_meta WHERE path=?",
                                 (str(changed),)).fetchone()
                self.assertEqual(row, ("recovered text", "eng"))
                untouched = db.execute("SELECT ocr_lang FROM shots_meta WHERE path!=?",
                                       (str(changed),)).fetchone()
                self.assertEqual(untouched[0], "failed:eng")

                calls.clear()
                core._process_media(db, 0, 0, "deu")
                self.assertEqual(len(calls), 2)
                self.assertTrue(all(language == "deu" for _kind, language in calls))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta WHERE ocr_lang='deu'").fetchone()[0], 2)

    def test_missing_tesseract_and_transient_errors_do_not_quarantine(self):
        mod = _load("w3_ocr_missing")
        self.addCleanup(mod._close_db_cache)
        db_path = self.seed_shots(mod, 4)

        def vanished(_data, _languages):
            raise mod.subprocess.CalledProcessError(127, ["tesseract"])

        def timeout(_data, _languages):
            raise mod.subprocess.TimeoutExpired(["tesseract"], 1)

        with closing(mod.open_index_db(db_path)) as db:
            with unittest.mock.patch.object(mod.shutil, "which", return_value=None), \
                    unittest.mock.patch.dict(mod.__dict__, {"recognize": vanished}):
                mod._core()._process_media(db, 0, 0, "eng")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta WHERE ocr_lang IS NULL").fetchone()[0], 4)
            with unittest.mock.patch.object(mod.shutil, "which", return_value="/usr/bin/tesseract"), \
                    unittest.mock.patch.dict(mod.__dict__, {"recognize": timeout}):
                mod._core()._process_media(db, 0, 0, "eng")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta WHERE ocr_lang IS NULL").fetchone()[0], 4)


class VisionGateTest(Base):
    def test_offline_gate_fast_path_and_listener_invalidates_signature(self):
        gate = _load_gate("w3_gate")
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        self.addCleanup(probe.close)
        env = {**self.env, "MACSHELL_SCREENSHOT_VISION_PORT": str(port)}
        with unittest.mock.patch.dict(os.environ, env, clear=False):
            before = gate.signature(str(self.home), "")
        index = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        index.parent.mkdir(parents=True, exist_ok=True)
        index.write_bytes(b"")
        stamp = index.with_name("scan.stamp")
        stamp.write_text(before + "\nclean\n" + json.dumps({"ocr": False, "vision": "off", "pending": False}) + "\n")

        command = [sys.executable, "-S", "-I", "-B", str(GATE), "index"]
        started = time.perf_counter()
        first = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn('"vision": "off"', first.stdout)
        self.assertLess(elapsed_ms, 25.0, f"offline gate clean path took {elapsed_ms:.2f}ms")
        print(f"\n[VisionGate] offline_second_call={elapsed_ms:.2f}ms")

        probe.listen(1)
        self.addCleanup(probe.close)
        with unittest.mock.patch.dict(os.environ, env, clear=False):
            after = gate.signature(str(self.home), "")
        self.assertNotEqual(before, after)
        self.assertIn(str(port), after)

    def test_offline_pending_not_reported_when_vision_unavailable(self):
        mod = _load("w3_vision_pending")
        self.addCleanup(mod._close_db_cache)
        db_path = self.db_path()
        with closing(mod.open_index_db(db_path)) as db:
            with db:
                db.execute("INSERT INTO shots_meta(name, path, stamp, modified) VALUES (?, ?, ?, ?)",
                           ("a.png", str(self.folder / "a.png"), "stamp", 1))
            with unittest.mock.patch.dict(mod.__dict__, {"_port_owned_by_current_uid": lambda _p: False}):
                vision, pending, _progress = mod._core()._process_media(db, 41234, 0, "")
            self.assertEqual(vision, "unavailable")
            self.assertFalse(pending)


class PortOwnershipTest(Base):
    def test_closed_port_fast_false_and_warm_cache(self):
        mod = _load("w3_port_owner")
        core = mod._core()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        self.addCleanup(listener.close)
        core._PORT_OWNER_CACHE.clear()

        samples = []
        for _ in range(100):
            t0 = time.perf_counter()
            result = core._port_owned_by_current_uid(port)
            samples.append((time.perf_counter() - t0) * 1000.0)
            self.assertFalse(result)
        offline_ms = statistics.median(samples)
        print(f"\n[PortOwner] offline_closed={offline_ms:.4f}ms")
        self.assertLess(offline_ms, 0.05)

        listener.listen(64)
        listener.settimeout(0.05)
        import threading
        stop = threading.Event()

        def drain():
            while not stop.is_set():
                try:
                    conn, _addr = listener.accept()
                    conn.close()
                except socket.timeout:
                    continue
                except OSError:
                    break

        acceptor = threading.Thread(target=drain, daemon=True)
        acceptor.start()

        def stop_listener():
            stop.set()
            try:
                listener.close()
            except OSError:
                pass
            acceptor.join(timeout=1.0)

        self.addCleanup(stop_listener)
        self.assertTrue(core._port_owned_by_current_uid(port))
        warm = []
        for _ in range(100):
            t0 = time.perf_counter()
            self.assertTrue(core._port_owned_by_current_uid(port))
            warm.append((time.perf_counter() - t0) * 1000.0)
        warm_ms = statistics.median(warm)
        print(f"[PortOwner] warm_owned={warm_ms:.4f}ms")
        self.assertLess(warm_ms, 0.2)

        stop_listener()
        self.assertFalse(core._port_owned_by_current_uid(port))

    def test_foreign_owned_listener_rejected(self):
        mod = _load("w3_port_foreign")
        core = mod._core()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen(1)
        self.addCleanup(listener.close)
        core._PORT_OWNER_CACHE.clear()
        with unittest.mock.patch.object(core.os, "getuid", return_value=os.getuid() + 1):
            self.assertFalse(core._port_owned_by_current_uid(port))


class SearchCoalescingTest(Base):
    def test_buffered_searches_run_once_and_preserve_ids(self):
        mod = _load("w3_coalesce")
        self.addCleanup(mod._close_db_cache)
        calls = []

        def fake_search(query, limit=60):
            calls.append((query, limit))
            return [{"path": "/x.png", "title": query, "description": "", "tags": []}]

        payload = (
            b'{"id":1,"op":"search","query":"old"}\n'
            b'{"id":2,"op":"ping"}\n'
            b'{"id":3,"op":"search","query":"new"}\n'
        )
        out = io.StringIO()
        env = {**self.env, "MACSHELL_SCREENSHOT_CLIENT_IDLE": "0.05"}
        with unittest.mock.patch.dict(os.environ, env, clear=False), \
                unittest.mock.patch.object(mod, "_daemon_connect", side_effect=OSError("daemon down")), \
                unittest.mock.patch.dict(mod.__dict__, {"search": fake_search}), \
                redirect_stdout(out):
            mod.client_loop(ready_emitted=True, initial_data=payload)
        lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        responses = {line.get("id"): line for line in lines if "id" in line}
        self.assertEqual(calls, [("new", 60)])
        self.assertEqual(responses[1]["result"][0]["title"], "new")
        self.assertEqual(responses[2]["result"], {"pong": True})
        self.assertEqual(responses[3]["result"][0]["title"], "new")
        self.assertTrue(all(responses[i]["ok"] for i in (1, 2, 3)))


class QmlContractTest(unittest.TestCase):
    def test_safety_net_reuses_push_client_socket(self):
        src = QML.read_text(encoding="utf-8")
        self.assertRegex(src, r"interval: 300000\s*\n\s*running: [^\n]*pushActive")
        self.assertRegex(src, r"interval: 300000[\s\S]{0,200}onTriggered: root\.runSafetyIndex\(\)")
        self.assertRegex(src, r"function runSafetyIndex\(\)\s*\{[\s\S]{0,400}"
                          r"root\.pushActive && lookup\.running && root\.clientReady")
        self.assertIn('lookup.write(\'{"id":0,"op":"index"}\\n\')', src)
        self.assertRegex(src, r"if \(msg\.id === 0\) return;")
        gate_src = GATE.read_text(encoding="utf-8")
        exec_lines = [line for line in gate_src.splitlines() if "os.execve(" in line]
        self.assertTrue(exec_lines)
        self.assertTrue(all('"-S", "-I", "-B", FULL' in line for line in exec_lines))


if __name__ == "__main__":
    unittest.main()
