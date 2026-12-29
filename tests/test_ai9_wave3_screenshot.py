"""Regression tests for OCR quarantine, vision gate, port ownership cache, search coalescing and QML safety net."""

from __future__ import annotations

from contextlib import closing, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, HTTPServer
from strict_timing import STRICT_TIMING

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
        timings = []
        first = None
        for _ in range(3):
            started = time.perf_counter()
            first = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
            timings.append((time.perf_counter() - started) * 1000.0)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn('"vision": "off"', first.stdout)
        elapsed_ms = statistics.median(timings)
        if STRICT_TIMING:
            self.assertLess(elapsed_ms, 25.0, f"offline gate clean path median took {elapsed_ms:.2f}ms: {timings}")
        print(f"\n[VisionGate] offline_clean_median={elapsed_ms:.2f}ms min={min(timings):.2f}ms")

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
        self.assertLess(offline_ms, 5.0, f"port owner probe stalled: {offline_ms:.4f} ms")
        if STRICT_TIMING:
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
        self.assertLess(warm_ms, 5.0, f"port owner warm probe stalled: {warm_ms:.4f} ms")
        if STRICT_TIMING:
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
    def test_consecutive_buffered_searches_run_once_and_preserve_ids(self):
        mod = _load("w3_coalesce")
        self.addCleanup(mod._close_db_cache)
        calls = []

        def fake_search(query, limit=60):
            calls.append((query, limit))
            return [{"path": "/x.png", "title": query, "description": "", "tags": []}]

        payload = (
            b'{"id":1,"op":"search","query":"old"}\n'
            b'{"id":2,"op":"search","query":"new"}\n'
            b'{"id":3,"op":"ping"}\n'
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
        self.assertEqual(responses[2]["result"][0]["title"], "new")
        self.assertEqual(responses[3]["result"], {"pong": True})
        self.assertTrue(all(responses[i]["ok"] for i in (1, 2, 3)))

    def test_mixed_ops_are_never_reordered_or_coalesced_across_them(self):
        mod = _load("w3_coalesce_mixed")
        self.addCleanup(mod._close_db_cache)
        calls = []
        order = []

        def fake_search(query, limit=60):
            calls.append((query, limit))
            order.append(query)
            return [{"path": f"/{query}.png", "title": query, "description": "", "tags": []}]

        payload = (
            b'{"id":1,"op":"search","query":"one"}\n'
            b'{"id":2,"op":"ping"}\n'
            b'{"id":3,"op":"search","query":"two"}\n'
            b'{"id":4,"op":"search","query":"three"}\n'
        )
        out = io.StringIO()
        env = {**self.env, "MACSHELL_SCREENSHOT_CLIENT_IDLE": "0.05"}
        with unittest.mock.patch.dict(os.environ, env, clear=False), \
                unittest.mock.patch.object(mod, "_daemon_connect", side_effect=OSError("daemon down")), \
                unittest.mock.patch.dict(mod.__dict__, {"search": fake_search}), \
                redirect_stdout(out):
            mod.client_loop(ready_emitted=True, initial_data=payload)
        lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertEqual([line.get("id") for line in lines], [1, 2, 3, 4])
        self.assertEqual(order, ["one", "three"])
        responses = {line.get("id"): line for line in lines}
        self.assertEqual(responses[1]["result"][0]["title"], "one")
        self.assertEqual(responses[2]["result"], {"pong": True})
        self.assertEqual(responses[3]["result"][0]["title"], "three")
        self.assertEqual(responses[4]["result"][0]["title"], "three")


class VisionFastPathTest(Base):
    def _serve_vision(self, port, state):
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length))
                state["posts"].append(payload)
                body = json.dumps({"choices": [{"message": {"content": json.dumps({
                    "title": "Recovered Vision", "description": "vision online", "tags": ["vision"],
                })}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", port), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_fast_path_sees_vision_server_started_later(self):
        mod = _load("w3_vision_late")
        core = mod._core()
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        placeholder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        placeholder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        placeholder.bind(("127.0.0.1", 0))
        port = placeholder.getsockname()[1]
        placeholder.close()

        shot = self.folder / "Screenshot-2027-01-01_000001.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\nbody")
        real_which = mod.shutil.which
        state = {"posts": []}

        def fake_which(name):
            if name in ("magick", "tesseract"):
                return None
            return real_which(name)

        with unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.dict(mod.__dict__, {
                    "desktop_folder": lambda: Path(self.desktop),
                }), \
                unittest.mock.patch.object(mod.shutil, "which", side_effect=fake_which):
            with closing(mod.open_index_db(self.db_path())) as db:
                first = core.index(db, str(self.folder), port, 0)
                self.assertEqual(first["vision"], "unavailable")
                self.assertEqual(first["described"], 0)
                self.assertEqual(state["posts"], [])

                self._serve_vision(port, state)
                second = core.index(db, str(self.folder), port, 0)
                self.assertEqual(second["vision"], "on")
                self.assertEqual(second["described"], 1)
                self.assertEqual(len(state["posts"]), 1)
                row = db.execute("SELECT title, vision_done FROM shots_meta WHERE path=?", (str(shot),)).fetchone()
                self.assertEqual(row, ("Recovered Vision", 1))


class DaemonAsyncIndexTest(Base):
    def _start_daemon(self, mod):
        self.sock_path = str(self.t / "daemon.sock")
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": self.sock_path,
               "MACSHELL_SCREENSHOT_DAEMON_IDLE": "5", "MACSHELL_SCREENSHOT_PUSH_DEBOUNCE_MS": "20"}
        patcher = unittest.mock.patch.dict(os.environ, env, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        signal_patch = unittest.mock.patch.object(signal, "signal")
        signal_patch.start()
        self.addCleanup(signal_patch.stop)
        wakeup_patch = unittest.mock.patch.object(signal, "set_wakeup_fd", return_value=-1)
        wakeup_patch.start()
        self.addCleanup(wakeup_patch.stop)
        errors = []

        def run():
            try:
                mod.serve()
            except BaseException as error:
                errors.append(error)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.settimeout(0.2)
                probe.connect(self.sock_path)
                probe.sendall(b'{"op":"ping"}\n')
                reply = b""
                while b"\n" not in reply:
                    chunk = probe.recv(4096)
                    if not chunk:
                        break
                    reply += chunk
                if json.loads(reply.split(b"\n", 1)[0].decode("utf-8")).get("ok"):
                    break
            except (OSError, ValueError, IndexError):
                time.sleep(0.01)
            finally:
                probe.close()
        else:
            self.fail("daemon did not start")
        self.addCleanup(thread.join, 5.0)
        self.addCleanup(self._stop_daemon)
        self.assertEqual(errors, [])
        return thread

    def _stop_daemon(self):
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(0.5)
            sock.connect(self.sock_path)
            sock.sendall(b'{"op":"stop"}\n')
            sock.recv(4096)
            sock.close()
        except OSError:
            pass
        try:
            os.unlink(self.sock_path)
        except OSError:
            pass

    def test_async_index_queues_worker_without_blocking_lookup_socket(self):
        mod = _load("w3_daemon_async")
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        self._start_daemon(mod)
        started = threading.Event()
        release = threading.Event()
        calls = []
        lock = threading.Lock()

        def slow_index(req):
            with lock:
                calls.append(dict(req))
            started.set()
            release.wait(2.0)
            return {"ok": True, "result": {"ocr": False, "vision": "off", "pending": False}}

        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": self.sock_path,
               "MACSHELL_SCREENSHOT_CLIENT_IDLE": "1"}
        with unittest.mock.patch.dict(mod.__dict__, {"_daemon_index_request": slow_index}), \
                unittest.mock.patch.dict(os.environ, env, clear=False):
            proc = subprocess.Popen(
                [sys.executable, "-B", SHOT, "client"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                bufsize=0, env=env)    # unbuffered: select() does not see a second line that a buffered readline() already took
            try:
                ready = proc.stdout.readline()
                self.assertEqual(json.loads(ready).get("type"), "ready")
                payload = (
                    '{"id":0,"op":"index","async":true,"folder":"%s","rename_since_ms":0,"port":0}\n'
                    '{"id":5,"op":"search","query":"x"}\n'
                ) % str(self.folder).replace("\\", "\\\\").replace('"', '\\"')
                started_at = time.perf_counter()
                proc.stdin.write(payload.encode())
                replies = []
                deadline = started_at + 1.0
                while time.monotonic() < deadline and len(replies) < 2:
                    ready_fds, _, _ = select.select([proc.stdout], [], [], deadline - time.monotonic())
                    if not ready_fds:
                        break
                    line = proc.stdout.readline()
                    if not line:
                        break
                    replies.append(json.loads(line))
                elapsed = time.perf_counter() - started_at
                self.assertTrue(started.wait(1.0 if STRICT_TIMING else 5.0),
                                "background worker must receive the async index job")
                if STRICT_TIMING:
                    self.assertLess(elapsed, 0.5, f"lookup socket blocked for {elapsed:.2f}s")
                by_id = {reply.get("id"): reply for reply in replies}
                self.assertEqual(by_id.get(0), {"id": 0, "ok": True, "queued": True})
                self.assertTrue(by_id.get(5, {}).get("ok"))
                self.assertEqual(len(calls), 1)
            finally:
                release.set()
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3.0)
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    try:
                        stream.close()
                    except (OSError, AttributeError):
                        pass


class QmlContractTest(unittest.TestCase):
    def test_safety_net_reuses_push_client_socket(self):
        src = QML.read_text(encoding="utf-8")
        self.assertRegex(src, r"interval: 300000\s*\n\s*running: [^\n]*pushActive")
        self.assertRegex(src, r"interval: 300000[\s\S]{0,200}onTriggered: root\.runSafetyIndex\(\)")
        self.assertRegex(src, r"function runSafetyIndex\(\)\s*\{[\s\S]{0,400}"
                          r"root\.pushActive && lookup\.running && root\.clientReady")
        self.assertIn('lookup.write(\'{"id":0,"op":"index","async":true}\\n\')', src)
        self.assertRegex(src, r"if \(msg\.id === 0\) \{[\s\S]{0,160}root\.pushActive\) root\.runIndex\(\);")
        self.assertRegex(src, r"function runSafetyIndex\(\)[\s\S]{0,500}root\.runIndex\(\);")
        gate_src = GATE.read_text(encoding="utf-8")
        exec_lines = [line for line in gate_src.splitlines() if "os.execve(" in line]
        self.assertTrue(exec_lines)
        self.assertTrue(all('"-S", "-I", "-B", FULL' in line for line in exec_lines))


if __name__ == "__main__":
    unittest.main()
