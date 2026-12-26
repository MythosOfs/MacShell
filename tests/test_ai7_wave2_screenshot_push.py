"""AI7-Wave 2 regression tests for MacShell screenshot-search push indexing.

Covers keep-alive vision connection reset on oversize/undrained bodies, the hard bounded search
cursor (MAX_SEARCH_SCAN_ROWS), the 30 s languages cooldown incl. osd.traineddata edge cases, and
real daemon push eventing (watch/unwatch, debounce, reconnect+resubscribe, watch_fallback), plus the
review fixes: refused-watch fallback without a 4 Hz retry livelock, daemon fd ownership under
watch/disconnect churn (no EBADF exit, no fd leak), folder-routed pushes and a non-blocking index pass.
"""

from __future__ import annotations

from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socket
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


class RawSock:
    """Minimal NDJSON socket for daemon tests that only need line level control."""

    def __init__(self, path, timeout: float = 3.0):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(path)
        self.buf = b""

    def send(self, obj: dict) -> None:
        self.sock.sendall(json.dumps(obj, separators=(",", ":")).encode("utf-8") + b"\n")

    def read(self, timeout: float = 3.0):
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buf:
            rem = deadline - time.monotonic()
            if rem <= 0:
                return None
            self.sock.settimeout(rem)
            try:
                chunk = self.sock.recv(65536)
            except (socket.timeout, TimeoutError):
                return None
            except OSError:
                return None
            if not chunk:
                return None
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        try:
            return json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            return None

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class FakeWatchDaemon(threading.Thread):
    """Scriptable daemon socket: confirms the first watch, then refuses every resubscribe.

    Used to prove the client emits one watch_fallback and stops watching instead of retrying the
    refused subscribe at 4 Hz. Requests are counted so a retry storm is visible in the test.
    """

    def __init__(self, path, refuse_after: int = 1):
        super().__init__(daemon=True)
        self.path = path
        self.refuse_after = refuse_after
        self.watch_requests = 0
        self.connections = 0
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(path)
        self.srv.listen(16)
        self.srv.settimeout(0.2)

    def run(self):
        while not self._stopped.is_set():
            try:
                conn, _ = self.srv.accept()
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                break
            with self._lock:
                self.connections += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        buf = b""
        try:
            conn.settimeout(5.0)
            while not self._stopped.is_set():
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        req = json.loads(line.decode("utf-8", errors="replace"))
                    except ValueError:
                        continue
                    op = req.get("op") if isinstance(req, dict) else ""
                    if op == "watch":
                        with self._lock:
                            self.watch_requests += 1
                            count = self.watch_requests
                        if count <= self.refuse_after:
                            conn.sendall(b'{"ok":true,"result":{"watching":true}}\n')
                            time.sleep(0.05)
                            conn.close()  # simulate a daemon restart right after the confirmation
                            return
                        # No watch_fallback push: the client itself must report the refusal.
                        conn.sendall(b'{"ok":true,"result":{"watching":false,'
                                     b'"reason":"fake refusal"}}\n')
                    elif op == "ping":
                        conn.sendall(b'{"ok":true,"result":{"pong":true}}\n')
                    else:
                        conn.sendall(b'{"ok":true,"result":[]}\n')
        except (OSError, ValueError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def stop(self):
        self._stopped.set()
        try:
            self.srv.close()
        except OSError:
            pass


class IsolatedBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ai7-w2-shot-")
        self.addCleanup(self._tmp.cleanup)
        self.t = Path(self._tmp.name)
        self.home = self.t / "home"
        self.cache = self.t / "cache"
        self.config = self.t / "config"
        self.desktop = self.home / "Desktop"
        self.folder = self.home / "Pictures" / "Screenshots"
        for d in (self.home, self.cache, self.config, self.desktop, self.folder):
            d.mkdir(parents=True, exist_ok=True)
        # Restrictive PATH: no tesseract/magick/inotifywait may be started from these tests.
        self.bindir = self.t / "bin"
        self.bindir.mkdir(parents=True, exist_ok=True)
        self.watcher_marker = self.t / "inotifywait.spawned"
        fake_watcher = self.bindir / "inotifywait"
        fake_watcher.write_text(f'#!/bin/sh\necho spawn >> "{self.watcher_marker}"\nexit 127\n')
        fake_watcher.chmod(0o755)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_CONFIG_HOME": str(self.config),
            "PATH": str(self.bindir),
            "PYTHONDONTWRITEBYTECODE": "1",
            "MACSHELL_SCREENSHOT_VISION_PORT": "0",
        }
        self._procs = []
        self._socks = []
        self.addCleanup(self._cleanup)

    def track_proc(self, p):
        self._procs.append(p)
        return p

    def track_sock(self, path):
        s = str(path)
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

    def start_daemon(self, sock_path: str, extra_env=None, idle: str = "15"):
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock_path,
               "MACSHELL_SCREENSHOT_DAEMON_IDLE": idle}
        if extra_env:
            env.update(extra_env)
        proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", str(SHOT), "serve"],
                                env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.track_proc(proc)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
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


class NdjsonClient:
    """The shipped `client` subprocess, with line-collecting helpers for push events."""

    def __init__(self, env):
        self.proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", str(SHOT), "client"],
                                     env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, bufsize=1)
        self.lines: list[str] = []
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        for line in self.proc.stdout:
            with self._lock:
                self.lines.append(line.rstrip("\n"))

    def send(self, op: str, **fields):
        payload = {"id": 0, "op": op, **fields}
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def wait_line(self, predicate, timeout: float = 5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                for line in self.lines:
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if predicate(msg):
                        return msg
            time.sleep(0.01)
        return None

    def wait_cond(self, condition, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.01)
        return condition()

    def messages(self) -> list:
        out = []
        with self._lock:
            for line in self.lines:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
        return out

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        if self.proc.poll() is None:
            try:
                self.proc.wait(timeout=2)
            except Exception:
                self.proc.kill()


class VisionOversizeKeepAliveTest(IsolatedBase):
    """AI7-Wave2 #1: oversize/undrained keep-alive bodies reset the shared vision connection."""

    def _serve_vision(self, first_status: int):
        state = {"posts": 0, "connections": 0}

        class Server(HTTPServer):
            def get_request(self):
                request, addr = super().get_request()
                state["connections"] += 1
                return request, addr

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                state["posts"] += 1
                if state["posts"] == 1:
                    body = b"{" + b" " * (160 * 1024)
                    self.send_response(first_status)
                else:
                    body = json.dumps({"choices": [{"message": {"content": json.dumps({
                        "title": "Second Shot", "description": "second view", "tags": ["second"],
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

    def _run_batch(self, first_status: int, name: str):
        mod = _load(name)
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        port, state = self._serve_vision(first_status)
        for i in range(2):
            (self.folder / f"Screenshot-2027-01-0{i + 1}_00000{i}.png").write_bytes(
                b"\x89PNG\r\n\x1a\n" + f"body-{i}".encode())
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        real_which = mod.shutil.which

        def fake_which(binary):
            if binary in ("magick", "tesseract"):
                return None
            return real_which(binary)

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", side_effect=fake_which), \
                unittest.mock.patch.object(mod, "_port_owned_by_current_uid", return_value=True):
            result = mod.index(db, str(self.folder), port, 0)
            rows = db.execute("SELECT path, vision_done FROM shots_meta ORDER BY path").fetchall()
        return result, rows, state

    def test_oversize_200_skips_first_image_and_indexes_second(self):
        result, rows, state = self._run_batch(200, "ai7_vision_oversize_200")
        self.assertEqual(result["vision"], "on")
        self.assertEqual(state["posts"], 2)
        # A closed poisoned connection forces a fresh TCP connection for image #2 (no ResponseNotReady).
        self.assertEqual(state["connections"], 2)
        done = [row for row in rows if row[1] == 1]
        skipped = [row for row in rows if row[1] is None]
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(done), 1, f"second image must be indexed, rows={rows}")
        self.assertEqual(len(skipped), 1, f"oversize image must be skipped, rows={rows}")

    def test_oversize_422_rejects_first_image_and_indexes_second(self):
        result, rows, state = self._run_batch(422, "ai7_vision_oversize_422")
        self.assertEqual(result["vision"], "on")
        self.assertEqual(state["posts"], 2)
        self.assertEqual(state["connections"], 2)
        self.assertEqual(len(rows), 2)
        done = [row for row in rows if row[1] == 1]
        rejected = [row for row in rows if row[1] == -1]
        self.assertEqual(len(done), 1, f"second image must be indexed, rows={rows}")
        self.assertEqual(len(rejected), 1, f"huge 422 image must be rejected, rows={rows}")


class BoundedSearchCursorTest(IsolatedBase):
    """AI7-Wave2 #2: the search cursor stops at MAX_SEARCH_SCAN_ROWS instead of walking 5k dead rows."""

    def _db(self, mod):
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return db_path

    def _rows(self, mod, db, dead: int, live: int):
        entries = []
        for i in range(dead):
            entries.append((os.path.basename(str(self.folder / f"dead-{i}.png")), "cursor", "dead cursor",
                            "dead", str(self.folder / f"dead-{i}.png"), f"dead-{i}",
                            2_000_000_000_000_000_000 - i))
        live_paths = []
        for i in range(live):
            path = self.folder / f"Screenshot-live-{i}.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\n")
            live_paths.append(str(path))
            entries.append((path.name, "cursor", "live cursor", "live", str(path), f"live-{i}",
                            1_000_000_000_000_000_000 + i))
        with db:
            db.executemany(
                "INSERT INTO shots_meta(name, title, description, tags, path, stamp, modified) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", entries)
        return live_paths

    def test_scan_is_capped_with_5000_dead_entries(self):
        mod = _load("ai7_scan_cap")
        self.addCleanup(mod._close_db_cache)
        db_path = self._db(mod)
        with closing(mod.open_index_db(db_path)) as db:
            self._rows(mod, db, 5000, 3)
        scans = []
        core = mod._core()
        real_check = core._is_regular_non_symlink

        def counting_check(path):
            scans.append(path)
            return real_check(path)

        with unittest.mock.patch.dict(os.environ, {**self.env, "MACSHELL_SCREENSHOT_MAX_SCAN_ROWS": "512"},
                                      clear=False), \
                unittest.mock.patch.object(core, "_is_regular_non_symlink", side_effect=counting_check):
            started = time.monotonic()
            hits = mod.search("cursor", limit=60)
            elapsed = time.monotonic() - started
        self.assertLessEqual(len(scans), 512, f"scan must stop at the cap, walked {len(scans)} rows")
        self.assertLess(elapsed, 5.0, "capped search must terminate quickly")
        self.assertLessEqual(len(hits), 60)

    def test_live_entries_after_dead_prefix_are_all_returned(self):
        mod = _load("ai7_scan_live")
        self.addCleanup(mod._close_db_cache)
        db_path = self._db(mod)
        with closing(mod.open_index_db(db_path)) as db:
            live = self._rows(mod, db, 100, 10)
        with unittest.mock.patch.dict(os.environ, self.env, clear=False):
            hits = mod.search("cursor", limit=10)
            hits_empty = mod.search("", limit=10)
        self.assertEqual({hit["path"] for hit in hits}, set(live))
        self.assertEqual(len(hits), 10)
        self.assertEqual({hit["path"] for hit in hits_empty}, set(live))
        self.assertEqual(len(hits_empty), 10)


class LanguagesCooldownTest(IsolatedBase):
    """AI7-Wave2 #3: 30 s languages cooldown, osd.traineddata filtering and stale-language reset."""

    def _mod(self, name):
        mod = _load(name)
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        return mod

    def _db(self, mod):
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return db_path

    def test_osd_traineddata_is_never_an_ocr_language(self):
        mod = self._mod("ai7_lang_osd")
        tessdata = self.t / "fake-tessdata"
        tessdata.mkdir()
        (tessdata / "osd.traineddata").write_bytes(b"")
        only_osd = {"tessdata_dirs": lambda: [tessdata]}
        with unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.dict(mod.__dict__, only_osd):
            # osd.traineddata is orientation detection only: no OCR language may be picked from it.
            self.assertEqual(mod.ocr_languages(), "")
            (tessdata / "deu.traineddata").write_bytes(b"")
            self.assertEqual(mod.ocr_languages(), "deu")

    def test_missing_tesseract_keeps_languages_check_immediate(self):
        mod = self._mod("ai7_lang_missing")
        core = mod._core()
        db_path = self._db(mod)
        real_which = mod.shutil.which

        def fake_which(binary):
            if binary == "tesseract":
                return None
            return real_which(binary)

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", side_effect=fake_which):
            result = mod.index(db, str(self.folder), 0, 0)
        self.assertFalse(result["ocr"])
        state = next(iter(core._INOTIFY_STATES.values()))
        self.assertEqual(state["languages"], "")
        self.assertEqual(state["languages_next_check"], 0.0,
                         "without tesseract the next fast path must re-check immediately")

    def test_present_tesseract_starts_recheck_cooldown(self):
        mod = self._mod("ai7_lang_cooldown")
        core = mod._core()
        db_path = self._db(mod)
        real_which = mod.shutil.which

        def fake_which(binary):
            if binary == "tesseract":
                return "/usr/bin/tesseract"
            return real_which(binary)

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.dict(os.environ, {**self.env, "MACSHELL_SCREENSHOT_LANGUAGES_RECHECK": "30"},
                                         clear=False), \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", side_effect=fake_which), \
                unittest.mock.patch.dict(mod.__dict__, {"ocr_languages": lambda: ""}):
            mod.index(db, str(self.folder), 0, 0)
        state = next(iter(core._INOTIFY_STATES.values()))
        self.assertEqual(state["languages"], "")
        self.assertGreater(state["languages_next_check"], time.monotonic(),
                           "a present tesseract without languages must wait for the 30 s cooldown")

    def test_vanished_tesseract_resets_languages_state(self):
        mod = self._mod("ai7_lang_vanish")
        core = mod._core()
        db_path = self._db(mod)
        (self.folder / "Screenshot-2027-02-01_000001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        real_which = mod.shutil.which

        def fake_which(binary):
            if binary == "tesseract":
                return "/usr/bin/tesseract"
            return real_which(binary)

        def boom(_pending, _languages):
            raise FileNotFoundError("tesseract")

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", side_effect=fake_which), \
                unittest.mock.patch.dict(mod.__dict__, {"ocr_languages": lambda: "eng",
                                                        "_ocr_pending": lambda _p, _l: []}):
            mod.index(db, str(self.folder), 0, 0)
            state = next(iter(core._INOTIFY_STATES.values()))
            self.assertEqual(state["languages"], "eng")
            with unittest.mock.patch.dict(mod.__dict__, {"_ocr_pending": boom}):
                mod.index(db, str(self.folder), 0, 0)
        self.assertEqual(state["languages"], "", "a vanished tesseract must reset the cached languages")
        self.assertGreater(state["languages_next_check"], time.monotonic(), "reset must start the cooldown")

    def test_rename_since_ms_is_part_of_the_no_op_fast_path(self):
        mod = self._mod("ai7_lang_rename")
        core = mod._core()
        db_path = self._db(mod)
        calls = []

        def fake_process(_db, _port, rename_since_ms, _languages, _state=None):
            calls.append(rename_since_ms)
            return "off", False

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(core, "_process_media", side_effect=fake_process):
            mod.index(db, str(self.folder), 0, 0)
            first_calls = len(calls)
            mod.index(db, str(self.folder), 0, 0)
            self.assertEqual(len(calls), first_calls, "unchanged rename_since_ms must stay on the fast path")
            state = next(iter(core._INOTIFY_STATES.values()))
            self.assertEqual(state.get("last_rename_since_ms"), 0)
            mod.index(db, str(self.folder), 0, 12345)
            self.assertEqual(len(calls), first_calls + 1, "a changed rename_since_ms must re-run the pass")
            self.assertEqual(calls[-1], 12345)
            self.assertEqual(state.get("last_rename_since_ms"), 12345)


class DaemonPushEventingTest(IsolatedBase):
    """AI7-Wave2 #4: the daemon pushes debounced `indexed` events over the client socket."""

    def _client(self, sock_path, extra_env=None):
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock_path,
               "MACSHELL_SCREENSHOT_DAEMON_IDLE": "15"}
        if extra_env:
            env.update(extra_env)
        client = NdjsonClient(env)
        self.addCleanup(client.close)
        ready = client.wait_line(lambda msg: msg.get("type") == "ready", timeout=5.0)
        self.assertIsNotNone(ready, "client must announce ready")
        return client

    def _watch(self, client, folder=None, timeout: float = 5.0):
        client.send("watch", folder=str(folder or self.folder), rename_since_ms=0)
        msg = client.wait_line(lambda m: m.get("type") in ("watch", "watch_fallback"), timeout=timeout)
        self.assertIsNotNone(msg, "client must answer the watch request")
        return msg

    def test_new_screenshot_is_pushed_without_inotifywait(self):
        sock = self.track_sock(self.t / "push.sock")
        client = self._client(sock)
        watched = self._watch(client)
        self.assertEqual(watched.get("type"), "watch", f"watch must be active, got {watched}")
        self.assertTrue(watched.get("ok"))
        shot = self.folder / "Screenshot-2027-03-01_101010.png"
        started = time.monotonic()
        shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"push-body")
        event = client.wait_line(lambda m: m.get("type") == "indexed", timeout=5.0)
        elapsed = time.monotonic() - started
        self.assertIsNotNone(event, f"a new screenshot must push an indexed event within 5 s; "
                                   f"elapsed={elapsed:.3f}s lines={client.messages()}")
        self.assertTrue(event.get("ok"))
        if STRICT_TIMING:
            self.assertLessEqual(elapsed, 1.5, f"push event took {elapsed:.3f}s")
        client.send("search", query="Screenshot")
        hits = client.wait_line(lambda m: isinstance(m.get("result"), list) and m.get("ok"), timeout=5.0)
        self.assertIsNotNone(hits, "search must still answer while the push watch is active")
        self.assertIn(str(shot), [hit["path"] for hit in hits["result"]])
        self.assertFalse(self.watcher_marker.exists(), "push watch must not spawn inotifywait")

    def test_daemon_restart_reconnects_and_resubscribes(self):
        sock = self.track_sock(self.t / "restart.sock")
        daemon = self.start_daemon(sock)
        client = self._client(sock)
        self.assertEqual(self._watch(client).get("type"), "watch")
        daemon.kill()
        daemon.wait(timeout=3)
        resubscribed = client.wait_cond(
            lambda: len([m for m in client.messages() if m.get("type") == "watch" and m.get("ok") is True]) >= 2,
            timeout=10.0)
        self.assertTrue(resubscribed, "client must reconnect to a restarted daemon and resubscribe")
        shot = self.folder / "Screenshot-2027-03-02_202020.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"after-restart")
        event = client.wait_line(lambda m: m.get("type") == "indexed", timeout=10.0)
        self.assertIsNotNone(event, "client must reconnect to a restarted daemon and resubscribe")
        self.assertTrue(event.get("ok"))
        client.send("search", query="Screenshot")
        hits = client.wait_line(lambda m: isinstance(m.get("result"), list) and m.get("ok"), timeout=5.0)
        self.assertIsNotNone(hits)
        self.assertIn(str(shot), [hit["path"] for hit in hits["result"]])

    def test_inotify_failure_emits_watch_fallback(self):
        sock = self.track_sock(self.t / "fallback.sock")
        self.start_daemon(sock, extra_env={"MACSHELL_SCREENSHOT_PUSH_INOTIFY": "0"})
        client = self._client(sock)
        msg = self._watch(client, timeout=5.0)
        self.assertEqual(msg.get("type"), "watch_fallback",
                         f"without inotify the daemon must push a watch_fallback, got {msg}")
        self.assertTrue(msg.get("reason"))


class DaemonWatchRefusedTest(IsolatedBase):
    """AI7-Wave2 (A): a daemon that answers `watching: false` must end in one fallback, not a retry loop."""

    def _client(self, sock_path):
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock_path,
               "MACSHELL_SCREENSHOT_DAEMON_IDLE": "15"}
        client = NdjsonClient(env)
        self.addCleanup(client.close)
        self.assertIsNotNone(client.wait_line(lambda m: m.get("type") == "ready", timeout=5.0))
        return client

    def test_refused_resubscribe_stops_retrying_and_reports_client_side(self):
        sock = str(self.t / "faked.sock")
        fake = FakeWatchDaemon(sock)
        fake.start()
        self.addCleanup(fake.stop)
        deadline = time.monotonic() + 5.0
        while not os.path.exists(sock) and time.monotonic() < deadline:
            time.sleep(0.01)
        client = self._client(sock)
        client.send("watch", folder=str(self.folder), rename_since_ms=0)
        confirmed = client.wait_line(lambda m: m.get("type") == "watch", timeout=5.0)
        self.assertIsNotNone(confirmed, f"the fake daemon must confirm the first watch: {client.messages()}")
        fallback = client.wait_line(lambda m: m.get("type") == "watch_fallback", timeout=5.0)
        self.assertIsNotNone(fallback, f"a refused resubscribe must be reported: {client.messages()}")
        self.assertIn("fake refusal", str(fallback.get("reason")))
        time.sleep(1.2)
        with fake._lock:
            requests = fake.watch_requests
        self.assertEqual(requests, 2,
                         f"the client must stop after one refused resubscribe, saw {requests} watch requests")
        messages = client.messages()
        self.assertEqual(len([m for m in messages if m.get("type") == "watch_fallback"]), 1,
                         f"exactly one watch_fallback per watch intent: {messages}")

    def test_refused_resubscribe_emits_one_fallback_without_retry_loop(self):
        sock = self.track_sock(self.t / "refused.sock")
        daemon = self.start_daemon(sock)
        client = self._client(sock)
        client.send("watch", folder=str(self.folder), rename_since_ms=0)
        first = client.wait_line(lambda m: m.get("type") in ("watch", "watch_fallback"), timeout=5.0)
        self.assertEqual(first.get("type"), "watch", f"initial watch must work, got {first}")

        # Remove every watchable directory: the respawned daemon can only answer `watching: false`.
        shutil.rmtree(self.folder)
        shutil.rmtree(self.desktop)
        daemon.kill()
        daemon.wait(timeout=3)

        fallback = client.wait_line(lambda m: m.get("type") == "watch_fallback", timeout=10.0)
        self.assertIsNotNone(fallback, f"a refused resubscribe must emit watch_fallback, lines={client.messages()}")
        self.assertTrue(fallback.get("reason"))
        # Give the old 4 Hz livelock time to show up: no repeated watch/fallback churn, client still idle.
        time.sleep(1.2)
        messages = client.messages()
        self.assertEqual(len([m for m in messages if m.get("type") == "watch_fallback"]), 1,
                         f"exactly one watch_fallback per watch intent, lines={messages}")
        self.assertEqual(len([m for m in messages if m.get("type") == "watch"]), 1,
                         f"a refused watch must not be retried in a loop, lines={messages}")
        self.assertIsNone(client.proc.poll(), "the client must stay alive after a refused watch")


class DaemonWatchStabilityTest(IsolatedBase):
    """AI7-Wave2 (B): watch/disconnect churn must never kill the daemon or leak inotify fds."""

    def _fd_count(self, pid: int) -> int:
        try:
            return len(os.listdir(f"/proc/{pid}/fd"))
        except OSError:
            return -1

    def test_rapid_watch_disconnect_churn_keeps_daemon_alive(self):
        sock = self.track_sock(self.t / "churn.sock")
        daemon = self.start_daemon(sock, extra_env={"MACSHELL_SCREENSHOT_PUSH_DEBOUNCE_MS": "150"})
        baseline = self._fd_count(daemon.pid)
        self.assertGreater(baseline, 0, "daemon must be up before measuring fds")
        errors: list = []
        # A long lived watcher: its registration and inotify fd must survive the whole churn.
        steady = RawSock(sock, timeout=5.0)
        self.addCleanup(steady.close)
        steady.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
        self.assertTrue((steady.read(3.0) or {}).get("result", {}).get("watching"))
        (self.folder / "Screenshot-2027-06-000000.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"steady")
        self.assertIsNotNone(steady.read(5.0), "the steady watcher must receive pushes")

        def churn(worker: int):
            for i in range(15):
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    s.settimeout(2.0)
                    s.connect(sock)
                    s.sendall(json.dumps({"op": "watch", "folder": str(self.folder),
                                          "rename_since_ms": 0}).encode("utf-8") + b"\n")
                    buf = b""
                    while b"\n" not in buf:
                        chunk = s.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                    if i % 2:
                        s.sendall(b'{"op":"unwatch"}\n')
                    # Keep inotify events flowing so select() is busy while watch fds are retired.
                    (self.folder / f"Screenshot-2027-06-{worker:02d}{i:02d}.png").write_bytes(
                        b"\x89PNG\r\n\x1a\n" + f"{worker}-{i}".encode())
                    s.close()  # disconnect without unwatch: the fd is retired by the handler thread
                except OSError as error:
                    errors.append(error)
                    try:
                        s.close()
                    except OSError:
                        pass

        workers = [threading.Thread(target=churn, args=(w,)) for w in range(6)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=120)
        self.assertEqual(errors, [], f"churn connections must not fail: {errors[:3]}")
        self.assertIsNone(daemon.poll(), f"watch churn must not kill the daemon (exit={daemon.poll()})")
        self.assertTrue(_sock_call(sock, {"op": "ping"}, timeout=3.0).get("ok"),
                        "a retired watch fd must not break the daemon (no EBADF exit)")
        # The steady watcher survived the churn: its registration + inotify fd are still owned correctly.
        (self.folder / "Screenshot-2027-06-999999.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"after")
        survivor = steady.read(5.0)
        self.assertIsNotNone(survivor, "a watch must survive unrelated watch/unwatch churn")
        self.assertEqual(survivor.get("type"), "indexed")
        steady.close()
        time.sleep(0.6)
        self.assertLessEqual(self._fd_count(daemon.pid), baseline + 8,
                             "watch churn must not leak inotify fds")


class DaemonWatchRoutingTest(IsolatedBase):
    """AI7-Wave2 (C): pushes are routed by folder and the index pass never blocks accept/search."""

    def setUp(self):
        super().setUp()
        self.folder_b = self.home / "OtherShots"
        self.folder_b.mkdir(parents=True, exist_ok=True)
        self.mod = _load("ai7_push_routing")
        self.addCleanup(self.mod._close_db_cache)
        self.addCleanup(self.mod._close_all_inotify_states)
        self.sock_path = str(self.t / "inproc.sock")
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": self.sock_path,
               "MACSHELL_SCREENSHOT_DAEMON_IDLE": "10",
               "MACSHELL_SCREENSHOT_PUSH_DEBOUNCE_MS": "100"}
        env_patch = unittest.mock.patch.dict(os.environ, env, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        # serve() installs signal handlers and a wakeup fd, which only a main thread may do.
        signal_patch = unittest.mock.patch.object(signal, "signal")
        signal_patch.start()
        self.addCleanup(signal_patch.stop)
        wakeup_patch = unittest.mock.patch.object(signal, "set_wakeup_fd", return_value=-1)
        wakeup_patch.start()
        self.addCleanup(wakeup_patch.stop)
        self.index_calls: list = []
        self._errors: list = []

    def _daemon(self):
        def run():
            try:
                self.mod.serve()
            except BaseException as error:  # pragma: no cover - reported by the assertions below
                self._errors.append(error)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        # AI7-Wave2/R6-Wave9B: a bare connect() only proves bind()+listen(); serve() creates the
        # daemon's own socket-directory inotify fd *after* that and before entering its select loop.
        # Answering a ping proves the main loop is running, so every fd the daemon opens at startup is
        # already visible and a baseline measured afterwards is stable.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            probe = None
            try:
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                probe.settimeout(0.2)
                probe.connect(self.sock_path)
                probe.sendall(b'{"op":"ping"}\n')
                reply = b""
                while b"\n" not in reply:
                    chunk = probe.recv(4096)
                    if not chunk:
                        break
                    reply += chunk
                probe.close()
                if json.loads(reply.split(b"\n", 1)[0].decode("utf-8")).get("ok"):
                    break
            except (OSError, ValueError, IndexError):
                if probe is not None:
                    probe.close()
                time.sleep(0.01)
        self.addCleanup(thread.join, 5.0)
        self.addCleanup(self._stop)
        self.assertEqual(self._errors, [])
        return thread

    def _stop(self):
        try:
            _sock_call(self.sock_path, {"op": "stop"}, timeout=0.5)
        except Exception:
            pass
        try:
            os.unlink(self.sock_path)
        except OSError:
            pass

    def test_push_is_routed_to_the_watched_folder_only(self):
        self._daemon()

        def fast_index(req):
            self.index_calls.append(dict(req))
            return {"ok": True, "result": {"ocr": False, "vision": "off", "pending": False}}

        with unittest.mock.patch.dict(self.mod.__dict__, {"_daemon_index_request": fast_index}):
            a = RawSock(self.sock_path)
            self.addCleanup(a.close)
            b = RawSock(self.sock_path)
            self.addCleanup(b.close)
            a.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
            self.assertTrue((a.read(3.0) or {}).get("result", {}).get("watching"))
            b.send({"op": "watch", "folder": str(self.folder_b), "rename_since_ms": 0})
            self.assertTrue((b.read(3.0) or {}).get("result", {}).get("watching"))
            (self.folder / "Screenshot-2027-05-01_101010.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"a")
            event = a.read(3.0)
            self.assertIsNotNone(event, "the subscriber of the changed folder must get the push")
            self.assertEqual(event.get("type"), "indexed")
            self.assertTrue(event.get("ok"))
            self.assertTrue(self.index_calls, "the index pass must run")
            self.assertEqual(self.index_calls[-1]["folder"], str(self.folder))
            self.assertIsNone(b.read(1.0), "a subscriber of another folder must not receive that push")

    def test_watch_fds_are_released_by_the_main_loop(self):
        # This test measures inotify fds for the whole process, so the daemon must not idle out and
        # close its own socket-directory watch while the retired-watch drain is still being asserted.
        os.environ["MACSHELL_SCREENSHOT_DAEMON_IDLE"] = "60"
        self._daemon()

        def inotify_fds() -> int:
            count = 0
            for fd in os.listdir("/proc/self/fd"):
                try:
                    target = os.readlink(f"/proc/self/fd/{fd}")
                except OSError:
                    continue
                if "inotify" in target:
                    count += 1
            return count

        def fast_index(req):
            return {"ok": True, "result": {"ocr": False, "vision": "off", "pending": False}}

        with unittest.mock.patch.dict(self.mod.__dict__, {"_daemon_index_request": fast_index}):
            # The daemon answered a ping in _daemon(), so its startup fds (incl. the socket-dir
            # inotify watch) already exist; settle any other async startup fd before the baseline.
            baseline = inotify_fds()
            settle = time.monotonic() + 1.0
            while time.monotonic() < settle:
                time.sleep(0.05)
                if inotify_fds() == baseline:
                    break
                baseline = inotify_fds()
            for _ in range(12):
                conn = RawSock(self.sock_path)
                try:
                    conn.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
                    self.assertTrue((conn.read(3.0) or {}).get("result", {}).get("watching"))
                    self.assertGreaterEqual(inotify_fds(), baseline + 1,
                                            "an active watch must own exactly its own inotify fd")
                    conn.send({"op": "unwatch"})
                    self.assertTrue(conn.read(3.0))
                finally:
                    conn.close()
            # Poll until the daemon main loop has drained every retired fd (CI runs this under heavy
            # parallel load, so the wake -> drain -> close round trip is not instantaneous), but keep
            # the equality assertion strict: any fd still open after the deadline is a real leak.
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if inotify_fds() == baseline:
                    break
                time.sleep(0.02)
            self.assertEqual(inotify_fds(), baseline,
                             "every retired watch fd must be closed by the daemon main loop")

    def test_index_pass_does_not_block_accept_search_or_ping(self):
        self._daemon()
        started = threading.Event()
        release = threading.Event()

        def slow_index(req):
            self.index_calls.append(dict(req))
            started.set()
            release.wait(8.0)
            return {"ok": True, "result": {"ocr": False, "vision": "off", "pending": False}}

        with unittest.mock.patch.dict(self.mod.__dict__, {"_daemon_index_request": slow_index}):
            a = RawSock(self.sock_path)
            self.addCleanup(a.close)
            a.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
            self.assertTrue((a.read(3.0) or {}).get("result", {}).get("watching"))
            (self.folder / "Screenshot-2027-05-02_202020.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"b")
            self.assertTrue(started.wait(5.0), "the debounced index pass must start")
            started_at = time.monotonic()
            probe = RawSock(self.sock_path)
            self.addCleanup(probe.close)
            probe.send({"op": "ping"})
            reply = probe.read(1.0)
            ping_latency = time.monotonic() - started_at
            self.assertIsNotNone(reply, "accept+ping must answer while an index pass is running")
            self.assertTrue(reply.get("ok"))
            if STRICT_TIMING:
                self.assertLess(ping_latency, 0.6, f"ping must not wait for the index pass ({ping_latency:.2f}s)")
            started_at = time.monotonic()
            probe.send({"op": "search", "query": "Screenshot"})
            reply = probe.read(2.0)
            self.assertIsNotNone(reply, "search must answer while an index pass is running")
            if STRICT_TIMING:
                self.assertLess(time.monotonic() - started_at, 1.0)
            release.set()
            event = a.read(5.0)
            self.assertIsNotNone(event, "the finished index pass must still push its result")
            self.assertEqual(event.get("type"), "indexed")

class PushWatchQmlContractTest(unittest.TestCase):
    """AI7-Wave2 #4d: ScreenshotSearch.qml gates watcher/timer on the push watch."""

    def setUp(self):
        self.src = QML.read_text(encoding="utf-8")

    def test_push_gates_watcher_and_polling_timer(self):
        self.assertIn("property bool pushActive", self.src)
        self.assertRegex(self.src, r"id: screenshotWatcher\s*\n\s*running: root\.watchActive && !root\.pushActive",
                         "inotifywait must stay off while the daemon pushes events")
        self.assertRegex(self.src, r"interval: 20000\s*\n\s*running: [^\n]*!root\.pushActive",
                         "the 20 s polling timer must stay off while the daemon pushes events")
        self.assertRegex(self.src, r"interval: 300000\s*\n\s*running: [^\n]*pushActive",
                         "the 5 min safety net must stay enabled for the push watch")
        self.assertRegex(self.src, r"id: clientIdleTimer[\s\S]{0,260}if \(!root\.pushActive",
                         "the client idle timer must not stop the push watch")

    def test_watch_op_and_fallback_handling(self):
        self.assertRegex(self.src, r'op:\s*"watch"', "QML must subscribe with op watch")
        self.assertRegex(self.src, r'msg\.type === "watch_fallback"[\s\S]{0,260}watchWanted',
                         "watch_fallback must fall back to the inotifywait watcher")
        self.assertRegex(self.src, r'msg\.type === "indexed"',
                         "QML must consume pushed indexed events")


if __name__ == "__main__":
    unittest.main()
