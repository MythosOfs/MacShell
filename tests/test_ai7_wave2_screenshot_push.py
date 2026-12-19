"""AI7-Wave 2 regression tests for MacShell screenshot-search push indexing.

Covers keep-alive vision connection reset on oversize/undrained bodies, the hard bounded search
cursor (MAX_SEARCH_SCAN_ROWS), the 30 s languages cooldown incl. osd.traineddata edge cases, and
real daemon push eventing (watch/unwatch, debounce, reconnect+resubscribe, watch_fallback).
"""

from __future__ import annotations

from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock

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
        event = client.wait_line(lambda m: m.get("type") == "indexed", timeout=1.5)
        elapsed = time.monotonic() - started
        self.assertIsNotNone(event, f"a new screenshot must push an indexed event within 1.5 s; "
                                   f"elapsed={elapsed:.3f}s lines={client.messages()}")
        self.assertTrue(event.get("ok"))
        self.assertLessEqual(elapsed, 1.5)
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
