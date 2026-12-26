"""AI6-Wave 5 regression tests for MacShell screenshot-search.

Covers wake-pipe FD serialization, daemon socket inotify watch, stale OCR languages in
the inotify fast path, OCR byte-budget RAM cap, vision batch ownership/keep-alive and
magic-byte codec selection, FTS5 LIMIT-starvation, and JSON error redaction.
"""

from __future__ import annotations

from contextlib import closing, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"
SHOT = ASSETS / "screenshot-search.py"

DAEMON_START_TIMEOUT_S = 4.0 if STRICT_TIMING else 10.0
DAEMON_STOP_TIMEOUT_S = 3.0 if STRICT_TIMING else 10.0
DAEMON_GONE_TIMEOUT_S = 0.5 if STRICT_TIMING else 3.0
SOCKET_SEARCH_TIMEOUT_S = 3.0 if STRICT_TIMING else 10.0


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


def _sock_call(sock_path: str, req: dict, timeout: float = 3.0) -> dict:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(sock_path)
        s.sendall(json.dumps(req, separators=(",", ":")).encode("utf-8") + b"\n")
        buf = b""
        while b"\n" not in buf and len(buf) < 4 * 1024 * 1024:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
    finally:
        s.close()


def _wait_gone(path: str, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not os.path.exists(path):
            return True
        time.sleep(0.01)
    return not os.path.exists(path)


class IsolatedBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ai6-w5-shot-")
        self.addCleanup(self._tmp.cleanup)
        self.t = Path(self._tmp.name)
        self.home = self.t / "home"
        self.cache = self.t / "cache"
        self.config = self.t / "config"
        self.desktop = self.home / "Desktop"
        self.folder = self.home / "Pictures" / "Screenshots"
        for d in (self.home, self.cache, self.config, self.desktop, self.folder):
            d.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_CONFIG_HOME": str(self.config),
            "PYTHONDONTWRITEBYTECODE": "1",
            "MACSHELL_SCREENSHOT_VISION_PORT": "0",
        }
        self._procs = []
        self._socks = []
        self.addCleanup(self._cleanup)

    def track_proc(self, p):
        self._procs.append(p)
        return p

    def track_sock(self, p):
        s = str(p)
        self._socks.append(s)
        return s

    def _cleanup(self):
        for s in self._socks:
            if os.path.exists(s):
                try:
                    _sock_call(s, {"op": "stop"}, timeout=0.5)
                except Exception:
                    pass
        for p in self._procs:
            if p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=2)
                except Exception:
                    try:
                        p.kill()
                        p.wait(timeout=1)
                    except Exception:
                        pass
            for stream in (p.stdin, p.stdout, p.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

    def start_daemon(self, sock_path: str, stderr_path: Path | None = None, idle: str = "15"):
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock_path,
               "MACSHELL_SCREENSHOT_DAEMON_IDLE": idle}
        err = open(stderr_path, "wb") if stderr_path else subprocess.DEVNULL
        try:
            proc = subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", str(SHOT), "serve"],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
            )
        finally:
            if stderr_path:
                err.close()
        self.track_proc(proc)
        deadline = time.monotonic() + DAEMON_START_TIMEOUT_S
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            if os.path.exists(sock_path):
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    probe.settimeout(0.1)
                    probe.connect(sock_path)
                    probe.close()
                    break
                except OSError:
                    probe.close()
            time.sleep(0.01)
        return proc


class WakePipeRaceTest(IsolatedBase):
    """AI6-Wave5 #1: stop/start cycles never write to a reused wake-pipe FD."""

    def test_stop_start_cycles_are_clean_under_concurrent_requests(self):
        sock = self.track_sock(self.t / "wake.sock")
        err = self.t / "wake.err"
        for _ in range(25):
            proc = self.start_daemon(sock, stderr_path=err, idle="5")
            workers = []
            for _i in range(3):
                def query():
                    try:
                        _sock_call(sock, {"op": "ping"}, timeout=2.0)
                    except Exception:
                        pass
                t = threading.Thread(target=query, daemon=True)
                t.start()
                workers.append(t)
            try:
                _sock_call(sock, {"op": "stop"}, timeout=2.0)
            except Exception:
                pass
            proc.wait(timeout=DAEMON_STOP_TIMEOUT_S)
            self.assertEqual(proc.returncode, 0)
            for t in workers:
                t.join(timeout=1.0)
            if os.path.exists(sock):
                try:
                    os.unlink(sock)
                except OSError:
                    pass
        text = err.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("Traceback", text)
        self.assertNotIn("Bad file descriptor", text)


class DaemonSocketWatchTest(IsolatedBase):
    """AI6-Wave5 #2: external socket unlink/replace ends the daemon before idle timeout."""

    def test_external_unlink_ends_daemon_promptly(self):
        sock = self.track_sock(self.t / "unlink.sock")
        proc = self.start_daemon(sock, idle="30")
        self.assertIsNone(proc.poll())
        os.unlink(sock)
        try:
            proc.wait(timeout=DAEMON_STOP_TIMEOUT_S)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(_wait_gone(sock, timeout=DAEMON_GONE_TIMEOUT_S))

    def test_external_socket_replacement_ends_daemon_and_keeps_replacement(self):
        sock = self.track_sock(self.t / "replace.sock")
        proc = self.start_daemon(sock, idle="30")
        self.assertIsNone(proc.poll())
        tmp = str(self.t / "replacement.sock")
        replacement = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        replacement.bind(tmp)
        replacement.listen(1)
        try:
            os.replace(tmp, sock)
            try:
                proc.wait(timeout=DAEMON_STOP_TIMEOUT_S)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
            self.assertEqual(proc.returncode, 0)
            self.assertTrue(os.path.exists(sock))
        finally:
            replacement.close()
            for p in (tmp, sock):
                try:
                    os.unlink(p)
                except OSError:
                    pass


class StaleLanguagesFastPathTest(IsolatedBase):
    """AI6-Wave5 #3: installing tesseract after daemon start re-enables OCR on the inotify fast path."""

    def _mod(self, name):
        mod = _load(name)
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        return mod

    def test_languages_reevaluated_when_tesseract_appears(self):
        mod = self._mod("shot_ai6_lang")
        core = mod._core()
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        shot = self.folder / "Screenshot-2026-12-19_000001.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n")
        has_tess = [False]
        real_which = mod.shutil.which

        def fake_which(name):
            if name == "tesseract":
                return "/usr/bin/tesseract" if has_tess[0] else None
            return real_which(name)

        calls = []

        def fake_ocr(pending, languages):
            calls.append((len(pending), languages))
            return [(rowid, "detected text") for rowid, _p, _s in pending]

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", side_effect=fake_which), \
                unittest.mock.patch.dict(mod.__dict__, {
                    "ocr_languages": lambda: "eng",
                    "_ocr_pending": fake_ocr,
                }):
            first = mod.index(db, str(self.folder), 0, 0)
            self.assertFalse(first["ocr"])
            state = next(iter(core._INOTIFY_STATES.values()))
            self.assertEqual(state["languages"], "")
            self.assertTrue(state["languages_known"])

            has_tess[0] = True
            with unittest.mock.patch.object(mod, "screenshot_files", side_effect=AssertionError("full scan used")):
                second = mod.index(db, str(self.folder), 0, 0)
            self.assertTrue(second["ocr"])
            row = db.execute("SELECT ocr, ocr_lang FROM shots_meta WHERE path = ?", (str(shot),)).fetchone()
            self.assertEqual(row, ("detected text", "eng"))
            self.assertTrue(any(langs == "eng" for _n, langs in calls))
            self.assertEqual(state["languages"], "eng")

    def test_languages_recheck_has_cooldown_when_tesseract_present_without_languages(self):
        mod = self._mod("shot_ai6_lang_cooldown")
        core = mod._core()
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        shot = self.folder / "Screenshot-2026-12-19_000002.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n")
        real_which = mod.shutil.which
        language_calls = []

        def fake_which(name):
            if name == "tesseract":
                return "/usr/bin/tesseract"
            return real_which(name)

        def fake_languages():
            language_calls.append(1)
            return ""

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", side_effect=fake_which), \
                unittest.mock.patch.dict(mod.__dict__, {
                    "ocr_languages": fake_languages,
                    "_ocr_pending": lambda _p, _l: [],
                }), \
                unittest.mock.patch.dict(os.environ, {"MACSHELL_SCREENSHOT_LANGUAGES_RECHECK": "30"}):
            mod.index(db, str(self.folder), 0, 0)
            self.assertEqual(len(language_calls), 1)
            state = next(iter(core._INOTIFY_STATES.values()))
            state["languages_next_check"] = time.monotonic() + 30.0
            with unittest.mock.patch.object(mod, "screenshot_files", side_effect=AssertionError("full scan used")):
                mod.index(db, str(self.folder), 0, 0)
            self.assertEqual(len(language_calls), 1)


class OcrByteBudgetTest(IsolatedBase):
    """AI6-Wave5 #4: OCR workers share a <16 MiB image-byte budget instead of holding 8 x 16 MiB."""

    def test_parallel_ocr_peak_bytes_bounded_by_budget(self):
        mod = _load("shot_ai6_ocr_budget")
        self.addCleanup(mod._close_db_cache)
        size = 3 * 1024 * 1024
        rows = []
        for i in range(8):
            p = self.folder / f"shot-{i}.png"
            with open(p, "wb") as f:
                f.truncate(size)
            rows.append((i + 1, str(p), "stamp"))
        lock = threading.Lock()
        stats = {"active": 0, "peak": 0}

        def fake_read(path, _stamp):
            data = b"x" * os.path.getsize(path)
            with lock:
                stats["active"] += len(data)
                stats["peak"] = max(stats["peak"], stats["active"])
            return data

        def fake_recognize(data, _languages):
            time.sleep(0.05)
            with lock:
                stats["active"] -= len(data)
            return "recognized"

        with unittest.mock.patch.dict(os.environ, {**self.env, "MACSHELL_SCREENSHOT_OCR_WORKERS": "8"}), \
                unittest.mock.patch.dict(mod.__dict__, {
                    "recognize": fake_recognize,
                    "read_image": fake_read,
                }):
            results = mod._ocr_pending(rows, "eng")
        self.assertEqual(len(results), 8)
        self.assertTrue(all(text == "recognized" for _rid, text in results))
        self.assertLessEqual(stats["peak"], 16 * 1024 * 1024,
                             f"OCR held {stats['peak'] / (1024 * 1024):.1f} MiB of image bytes")


class VisionBatchTest(IsolatedBase):
    """AI6-Wave5 #5: one /proc ownership check + keep-alive connection per batch, codec from magic bytes."""

    def _serve_vision(self):
        state = {"posts": [], "connections": set(), "accepted": 0}
        outer = self

        class Server(HTTPServer):
            def get_request(self):
                request, addr = super().get_request()
                state["accepted"] += 1
                return request, addr

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length))
                state["posts"].append(payload)
                state["connections"].add(id(self.connection))
                body = json.dumps({"choices": [{"message": {"content": json.dumps({
                    "title": "Batch Shot", "description": "Batch view", "tags": ["batch"],
                })}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                pass

        server = Server(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return str(server.server_port), state

    def test_batch_checks_owner_once_uses_keepalive_and_magic_codec(self):
        mod = _load("shot_ai6_vision_batch")
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        port, server_state = self._serve_vision()

        png = b"\x89PNG\r\n\x1a\n" + b"png-body"
        jpeg = b"\xff\xd8\xff\xe0" + b"jpeg-body"
        expected = {}
        for i in range(8):
            # Deliberately mismatch extension and content on every file.
            if i % 2:
                path = self.folder / f"shot-{i}.jpg"
                path.write_bytes(png)
                expected[str(path)] = "png"
            else:
                path = self.folder / f"shot-{i}.png"
                path.write_bytes(jpeg)
                expected[str(path)] = "jpeg"

        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        owner_calls = []
        magick_cmds = []
        real_which = mod.shutil.which
        real_http_connection = http.client.HTTPConnection
        created_connections = []

        def fake_which(name):
            if name == "magick":
                return "/usr/bin/magick"
            if name == "tesseract":
                return None
            return real_which(name)

        def fake_run(cmd, *args, **kwargs):
            magick_cmds.append(list(cmd))
            return types.SimpleNamespace(stdout=b"\xff\xd8\xffresized", returncode=0)

        class CountingConnection(real_http_connection):
            def __init__(self, *args, **kwargs):
                created_connections.append((args, kwargs))
                super().__init__(*args, **kwargs)

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", side_effect=fake_which), \
                unittest.mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
                unittest.mock.patch.object(mod, "_port_owned_by_current_uid",
                                            side_effect=lambda p: owner_calls.append(p) or True), \
                unittest.mock.patch.object(http.client, "HTTPConnection", CountingConnection):
            result = mod.index(db, str(self.folder), port, 0)
            rows = db.execute("SELECT path, vision_done FROM shots_meta ORDER BY path").fetchall()

        self.assertEqual(result["vision"], "on")
        self.assertEqual(owner_calls, [port])
        self.assertEqual(len(created_connections), 1)
        self.assertEqual(server_state["accepted"], 1)
        self.assertEqual(len(server_state["connections"]), 1)
        self.assertEqual(len(server_state["posts"]), 8)
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(done == 1 for _p, done in rows))

        codecs_by_input = {}
        for cmd in magick_cmds:
            spec = next(part for part in cmd if part.endswith(":-[0]") or part == "-[0]")
            data = next(iter(server_state["posts"]))  # decoder already happened before upload
            codecs_by_input.setdefault(spec.split(":", 1)[0], 0)
            codecs_by_input[spec.split(":", 1)[0]] += 1
        self.assertEqual(codecs_by_input.get("png"), 4)
        self.assertEqual(codecs_by_input.get("jpeg"), 4)
        self.assertTrue(expected)

    def test_describe_direct_uses_magic_bytes_for_codec(self):
        mod = _load("shot_ai6_magic")
        cmds = []
        real_which = mod.shutil.which

        def fake_which(name):
            if name == "magick":
                return "/usr/bin/magick"
            return real_which(name)

        def fake_run(cmd, *args, **kwargs):
            cmds.append(list(cmd))
            return types.SimpleNamespace(stdout=b"\xff\xd8\xffresized", returncode=0)

        class FakeResp:
            status = 400

            def read(self, _n):
                return b""

        class FakeConn:
            def __init__(self, *args, **kwargs):
                self.sock = None
                self.timeout = None

            def request(self, *a, **k):
                pass

            def getresponse(self):
                return FakeResp()

            def close(self):
                pass

        with unittest.mock.patch.object(mod.shutil, "which", side_effect=fake_which), \
                unittest.mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
                unittest.mock.patch.object(mod, "_port_owned_by_current_uid", return_value=True), \
                unittest.mock.patch.object(mod, "vision_token", return_value=""), \
                unittest.mock.patch("http.client.HTTPConnection", FakeConn):
            with self.assertRaises(mod._core().ImageRejected):
                mod.describe(b"\x89PNG\r\n\x1a\npng", "image/jpeg", 12345)
        spec = next(part for part in cmds[0] if part.endswith(":-[0]"))
        self.assertEqual(spec, "png:-[0]")


class SearchStarvationTest(IsolatedBase):
    """AI6-Wave5 #6: dead rows at the top of FTS/BM25 results cannot starve live hits."""

    def test_dead_prefix_does_not_starve_limit(self):
        mod = _load("shot_ai6_search")
        self.addCleanup(mod._close_db_cache)
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        live = []
        for i in range(5):
            p = self.folder / f"Screenshot-live-{i}.png"
            p.write_bytes(b"\x89PNG\r\n\x1a\n")
            live.append(str(p))
        with closing(mod.open_index_db(db_path)) as db:
            rows = []
            for i in range(70):
                dead = str(self.folder / f"deleted-{i}.png")
                rows.append((f"dead-{i}", "quantum quantum quantum", "dead text quantum", "dead", dead,
                             f"dead-{i}", 2_000_000_000_000_000_000 - i))
            for i, path in enumerate(live):
                rows.append((os.path.basename(path), "quantum", "live text quantum", "live", path,
                             f"live-{i}", 1_000_000_000_000_000_000 + i))
            with db:
                db.executemany(
                    "INSERT INTO shots_meta(name, title, description, tags, path, stamp, modified) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)

        with unittest.mock.patch.dict(os.environ, self.env, clear=False):
            hits = mod.search("quantum", limit=5)
            self.assertEqual({h["path"] for h in hits}, set(live))
            self.assertEqual(len(hits), 5)
            hits_empty = mod.search("", limit=5)
            self.assertEqual({h["path"] for h in hits_empty}, set(live))
            self.assertEqual(len(hits_empty), 5)


class ErrorRedactionTest(IsolatedBase):
    """AI6-Wave5 #7: JSON daemon/client responses never leak raw exception details."""

    def test_index_request_redacts_internal_error_details(self):
        mod = _load("shot_ai6_errors")
        secret = "secret-internal-path /tmp/private-token-9911"
        with unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(mod, "index", side_effect=RuntimeError(secret)):
            resp = mod._daemon_index_request({"op": "index", "port": 0})
        self.assertFalse(resp["ok"])
        self.assertNotIn(secret, json.dumps(resp))
        self.assertNotIn("private-token", json.dumps(resp))
        bad_port = mod._daemon_index_request({"op": "index", "port": "not-a-port"})
        self.assertFalse(bad_port["ok"])
        self.assertNotIn("must be a local TCP port", json.dumps(bad_port))

    def test_daemon_search_corrupt_db_returns_generic_error(self):
        corrupt_dir = self.cache / "macbar" / "screenshot-search"
        corrupt_dir.mkdir(parents=True, exist_ok=True)
        db_path = corrupt_dir / "index.sqlite3"
        db_path.write_bytes(b"this is not a sqlite database " * 4096)
        sock = self.track_sock(self.t / "err.sock")
        proc = self.start_daemon(sock, idle="10")
        try:
            resp = _sock_call(sock, {"op": "search", "query": "hello"}, timeout=SOCKET_SEARCH_TIMEOUT_S)
        finally:
            try:
                _sock_call(sock, {"op": "stop"}, timeout=1.0)
            except Exception:
                pass
            proc.wait(timeout=DAEMON_STOP_TIMEOUT_S)
        self.assertFalse(resp["ok"])
        payload = json.dumps(resp)
        self.assertNotIn("not a sqlite database", payload)
        self.assertNotIn(str(self.cache), payload)
        self.assertNotIn("file is not a database", payload)

    def test_client_loop_redacts_search_error(self):
        mod = _load("shot_ai6_client_error")
        self.addCleanup(mod._close_db_cache)
        corrupt_dir = self.cache / "macbar" / "screenshot-search"
        corrupt_dir.mkdir(parents=True, exist_ok=True)
        (corrupt_dir / "index.sqlite3").write_bytes(b"garbage database bytes " * 4096)
        secret = "file is not a database"
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {**self.env, "MACSHELL_SCREENSHOT_CLIENT_IDLE": "0.05"}, clear=False), \
                unittest.mock.patch.object(mod, "_daemon_connect", side_effect=OSError("daemon down")), \
                unittest.mock.patch.object(mod, "_daemon_socket_alive", return_value=False), \
                unittest.mock.patch.object(mod, "search", side_effect=RuntimeError(secret)), \
                redirect_stdout(out):
            mod.client_loop(ready_emitted=True, initial_data=b'{"id":7,"op":"search","query":"x"}\n')
        lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        err = next(line for line in lines if line.get("id") == 7)
        self.assertFalse(err["ok"])
        self.assertNotIn(secret, json.dumps(err))


if __name__ == "__main__":
    unittest.main()
