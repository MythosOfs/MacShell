"""Regression tests for screenshot-search SQLite indexes, OCR batching, WAL cache and push daemon."""

from __future__ import annotations

from contextlib import closing
import importlib.util
import json
import os
import select
from pathlib import Path
import signal
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"
SHOT = ASSETS / "screenshot-search.py"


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
    def __init__(self, path, timeout: float = 3.0, rcvbuf: int | None = None):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        if rcvbuf is not None:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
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
            except (socket.timeout, TimeoutError, OSError):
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


class IsolatedBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ai8-w4-shot-")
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
        self._socks: list[str] = []
        self.addCleanup(self._cleanup)

    def track_sock(self, path) -> str:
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

    def db_path(self) -> Path:
        p = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


class IndexPlanAndBatchTest(IsolatedBase):
    def test_10k_row_indexes_and_query_plans(self):
        mod = _load("ai8_sqlite_indexes")
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        db_path = self.db_path()
        base_ns = 1_700_000_000_000_000_000
        pending_ids = set(range(9990, 10000))
        pending_vision = set(range(9992, 10000))
        rows = []
        for i in range(10_000):
            name = f"Screenshot-2027-04-01_{i:06d}.png"
            path = str(self.folder / name)
            ocr_lang = None if i in pending_ids and i % 2 else ("deu" if i in pending_ids else "eng")
            vision_done = None if i in pending_vision else 1
            rows.append((name, f"title {i}", f"desc {i}", "tag", f"ocr {i}", path,
                         f"1:{i}:8:{base_ns + i * 1000}", base_ns + i * 1000,
                         ocr_lang, vision_done))
        with closing(mod.open_index_db(db_path)) as db:
            self.assertFalse(mod.ensure_schema(db))
            indexes = {r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='shots_meta'"
            ).fetchall()}
            for required in ("idx_shots_meta_modified", "idx_shots_meta_path",
                             "idx_shots_meta_vision_pending", "idx_shots_meta_ocr_lang"):
                self.assertIn(required, indexes)
            db.execute("DROP TRIGGER IF EXISTS shots_meta_ai")
            with db:
                db.executemany(
                    "INSERT INTO shots_meta(name, title, description, tags, ocr, path, stamp, modified, ocr_lang, vision_done) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
                db.execute("INSERT INTO shots(shots) VALUES('rebuild')")
            db.execute(mod._SCHEMA_TRIGGER_AI_SQL)
            db.commit()

            core = mod._core()
            plans = {}
            queries = {
                "path": ("SELECT id, stamp FROM shots_meta WHERE path = ?", (str(self.folder / "Screenshot-2027-04-01_009999.png"),)),
                "vision": ("SELECT id, path, stamp FROM shots_meta WHERE vision_done IS NULL ORDER BY modified DESC LIMIT 8", ()),
                "ocr": (core._OCR_PENDING_SQL, ("eng", "eng")),
                "ocr_exists": (core._OCR_PENDING_EXISTS_SQL, ("eng", "eng")),
            }
            for name, (sql, args) in queries.items():
                plan = " ".join(str(r) for r in db.execute("EXPLAIN QUERY PLAN " + sql, args).fetchall())
                plans[name] = plan
            self.assertIn("SEARCH shots_meta USING INDEX idx_shots_meta_path", plans["path"])
            self.assertIn("idx_shots_meta_vision_pending", plans["vision"])
            self.assertNotIn("USE TEMP B-TREE", plans["vision"].upper())
            self.assertEqual(plans["ocr"].count("SEARCH shots_meta USING INDEX idx_shots_meta_ocr_lang"), 3,
                             plans["ocr"])
            self.assertNotIn("SCAN shots_meta", plans["ocr"])
            self.assertIn("SEARCH shots_meta USING INDEX idx_shots_meta_ocr_lang", plans["ocr_exists"])
            self.assertNotIn("SCAN shots_meta", plans["ocr_exists"])

            def median_ms(sql, args, n=30):
                times = []
                for _ in range(n):
                    t0 = time.perf_counter()
                    db.execute(sql, args).fetchall()
                    times.append((time.perf_counter() - t0) * 1000.0)
                return statistics.median(times)

            path_ms = median_ms(*queries["path"])
            vision_ms = median_ms(*queries["vision"])
            ocr_ms = median_ms(*queries["ocr"])
            exists_ms = median_ms(*queries["ocr_exists"])
            old_ocr_ms = median_ms(
                "SELECT id, path, stamp FROM shots_meta WHERE ocr_lang IS NULL OR ocr_lang <> ? "
                "ORDER BY modified DESC LIMIT 24", ("eng",))
            pending = db.execute(core._OCR_PENDING_SQL, ("eng", "eng")).fetchall()
            self.assertEqual(len(pending), 10)
            self.assertEqual([r[0] for r in pending], sorted((i + 1 for i in pending_ids), reverse=True))
            vision_rows = db.execute(queries["vision"][0]).fetchall()
            self.assertEqual(len(vision_rows), 8)
            print(
                f"\n[Screenshot Search 10k] path={path_ms:.3f}ms vision={vision_ms:.3f}ms "
                f"ocr_indexed={ocr_ms:.3f}ms ocr_old={old_ocr_ms:.3f}ms exists={exists_ms:.3f}ms",
                flush=True,
            )
            if STRICT_TIMING:
                self.assertLess(path_ms, 2.0)
                self.assertLess(vision_ms, 2.0)
                self.assertLess(ocr_ms, 5.0)

    def test_ocr_batch_updates_commit_in_one_transaction(self):
        mod = _load("ai8_ocr_batch")
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        db_path = self.db_path()
        base_ns = 1_700_000_000_000_000_000
        with closing(mod.open_index_db(db_path)) as db:
            with db:
                db.executemany(
                    "INSERT INTO shots_meta(name, path, stamp, modified) VALUES (?, ?, ?, ?)",
                    [(f"s{i}.png", str(self.folder / f"s{i}.png"), f"stamp-{i}", base_ns + i)
                     for i in range(24)])
            trace: list[str] = []
            db.set_trace_callback(trace.append)
            core = mod._core()

            def fake_ocr(pending, languages):
                return [(rowid, f"text-{rowid}") for rowid, _path, _stamp in pending]

            with unittest.mock.patch.dict(mod.__dict__, {"_ocr_pending": fake_ocr}):
                vision, pending, progress = core._process_media(db, 0, 0, "eng")
            self.assertEqual(vision, "off")
            self.assertFalse(pending)
            self.assertEqual(progress, {"wrote": 24, "described": 0})
            commits = [sql for sql in trace if sql.strip().upper().startswith("COMMIT")]
            begins = [sql for sql in trace if sql.strip().upper().startswith("BEGIN")]
            self.assertEqual(len(commits), 1, f"batch must commit once: {trace[:8]}")
            self.assertEqual(len(begins), 1, f"batch must run in one transaction: {trace[:8]}")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta WHERE ocr_lang='eng'").fetchone()[0], 24)
            db.set_trace_callback(None)

            updates = [(f"b-{i}", "eng", i) for i in range(1, 25)]
            t0 = time.perf_counter()
            with db:
                db.executemany("UPDATE shots_meta SET ocr=?, ocr_lang=? WHERE id=?", updates)
            batched_ms = (time.perf_counter() - t0) * 1000.0
            t0 = time.perf_counter()
            for update in updates:
                with db:
                    db.execute("UPDATE shots_meta SET ocr=?, ocr_lang=? WHERE id=?", update)
            per_row_ms = (time.perf_counter() - t0) * 1000.0
            print(
                f"\n[Screenshot Search OCR Batch] batched_24={batched_ms:.3f}ms per_row_24={per_row_ms:.3f}ms "
                f"commits 1 vs 24",
                flush=True,
            )

    def test_wal_append_reuses_cached_read_connection(self):
        mod = _load("ai8_wal_cache")
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        db_path = self.db_path()
        first = self.folder / "Screenshot-wal-1.png"
        first.write_bytes(b"\x89PNG\r\n\x1a\n")
        with closing(mod.open_index_db(db_path)) as db:
            with db:
                db.execute(
                    "INSERT INTO shots_meta(name, path, stamp, modified) VALUES (?, ?, ?, ?)",
                    (first.name, str(first), "wal-1", 1))

        core = mod._core()
        opens = []
        real_open = mod._open_search_db

        def counting_open(path):
            opens.append(path)
            return real_open(path)

        with unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.dict(mod.__dict__, {"_open_search_db": counting_open}):
            self.assertEqual(len(mod.search("wal")), 1)
            self.assertEqual(len(opens), 1)
            identity = mod._db_stat_key(str(db_path))
            self.assertEqual(len(identity), 2)
            self.assertEqual(identity, (os.stat(db_path).st_dev, os.stat(db_path).st_ino))
            cached_con = mod._DB_CACHE[str(db_path)][1]

            second = self.folder / "Screenshot-wal-2.png"
            second.write_bytes(b"\x89PNG\r\n\x1a\n")
            writer = sqlite3.connect(db_path)
            try:
                with writer:
                    writer.execute(
                        "INSERT INTO shots_meta(name, title, description, tags, path, stamp, modified) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (second.name, "walappendtoken", "wal body", "wal", str(second), "wal-2", 2))
            finally:
                writer.close()
            self.assertEqual(mod._db_stat_key(str(db_path)), identity,
                             "WAL append must not change the file identity key")
            hits = mod.search("walappendtoken")
            self.assertEqual([h["path"] for h in hits], [str(second)])
            self.assertEqual(len(opens), 1, "WAL append must hit the cached read-only connection")
            self.assertIs(mod._DB_CACHE[str(db_path)][1], cached_con)

            os.unlink(db_path)
            self.assertEqual(mod.search("walappendtoken"), [])
            self.assertNotIn(str(db_path), mod._DB_CACHE)


class InProcessDaemonTest(IsolatedBase):
    def setUp(self):
        super().setUp()
        self.mod = _load("ai8_daemon")
        self.addCleanup(self.mod._close_db_cache)
        self.addCleanup(self.mod._close_all_inotify_states)
        self.sock_path = str(self.t / "daemon.sock")
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": self.sock_path,
               "MACSHELL_SCREENSHOT_DAEMON_IDLE": "10",
               "MACSHELL_SCREENSHOT_PUSH_DEBOUNCE_MS": "60"}
        patcher = unittest.mock.patch.dict(os.environ, env, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        signal_patch = unittest.mock.patch.object(signal, "signal")
        signal_patch.start()
        self.addCleanup(signal_patch.stop)
        wakeup_patch = unittest.mock.patch.object(signal, "set_wakeup_fd", return_value=-1)
        wakeup_patch.start()
        self.addCleanup(wakeup_patch.stop)
        self._errors: list = []

    def _daemon(self):
        def run():
            try:
                self.mod.serve()
            except BaseException as error:
                self._errors.append(error)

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

    def test_slow_watch_subscriber_does_not_stall_search_rpc(self):
        self._daemon()
        started = threading.Event()
        huge = "x" * (4 * 1024 * 1024)

        def slow_index(req):
            started.set()
            return {"ok": True, "result": {"ocr": False, "vision": "off", "pending": False, "pad": huge}}

        with unittest.mock.patch.dict(self.mod.__dict__, {"_daemon_index_request": slow_index}):
            stalled = RawSock(self.sock_path, timeout=3.0, rcvbuf=1024)
            self.addCleanup(stalled.close)
            stalled.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
            self.assertTrue((stalled.read(3.0) or {}).get("result", {}).get("watching"))
            (self.folder / "Screenshot-2027-07-01_000001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            self.assertTrue(started.wait(3.0), "index pass must start")
            ready, _, _ = select.select([stalled.sock], [], [], 3.0)
            self.assertTrue(ready, "daemon never started pushing to the stalled subscriber")

            probe = RawSock(self.sock_path, timeout=2.0)
            self.addCleanup(probe.close)
            t0 = time.perf_counter()
            probe.send({"op": "search", "query": "Screenshot"})
            reply = probe.read(0.8)
            latency = time.perf_counter() - t0
            self.assertIsNotNone(reply, "search must answer while a subscriber stalls on push")
            self.assertTrue(reply.get("ok"))
            self.assertLess(latency, 1.0, f"search RPC stalled behind slow subscriber: {latency:.2f}s")
            if STRICT_TIMING:
                self.assertLess(latency, 0.5, f"search RPC stalled behind slow subscriber: {latency:.2f}s")
            stalled.close()
        self.assertTrue(_sock_call(self.sock_path, {"op": "ping"}, timeout=1.0).get("ok"))

    def test_pending_index_result_rearms_followup_pass(self):
        self._daemon()
        calls = []
        lock = threading.Lock()

        def pending_once(req):
            with lock:
                calls.append(dict(req))
                count = len(calls)
            return {"ok": True, "result": {"ocr": True, "vision": "off",
                                           "pending": count == 1,
                                           "wrote": 1 if count == 1 else 0}}

        with unittest.mock.patch.dict(self.mod.__dict__, {"_daemon_index_request": pending_once}):
            watcher = RawSock(self.sock_path, timeout=3.0)
            self.addCleanup(watcher.close)
            watcher.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
            self.assertTrue((watcher.read(3.0) or {}).get("result", {}).get("watching"))
            (self.folder / "Screenshot-2027-07-02_000001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            first = watcher.read(3.0)
            second = watcher.read(3.0)
            self.assertEqual((first or {}).get("type"), "indexed")
            self.assertTrue(first.get("result", {}).get("pending"))
            self.assertEqual((second or {}).get("type"), "indexed")
            self.assertFalse(second.get("result", {}).get("pending"))
            time.sleep(0.35)
            with lock:
                self.assertEqual(len(calls), 2, f"pending false must not re-arm forever: {calls}")

    def test_pending_without_progress_does_not_rearm(self):
        self._daemon()
        calls = []
        lock = threading.Lock()

        def stuck(req):
            with lock:
                calls.append(dict(req))
            return {"ok": True, "result": {"ocr": True, "vision": "off", "pending": True,
                                           "indexed": 0, "wrote": 0, "described": 0}}

        with unittest.mock.patch.dict(self.mod.__dict__, {"_daemon_index_request": stuck}):
            watcher = RawSock(self.sock_path, timeout=3.0)
            self.addCleanup(watcher.close)
            watcher.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
            self.assertTrue((watcher.read(3.0) or {}).get("result", {}).get("watching"))
            (self.folder / "Screenshot-2027-07-04_000001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            first = watcher.read(3.0)
            self.assertEqual((first or {}).get("type"), "indexed")
            self.assertTrue(first.get("result", {}).get("pending"))
            self.assertIsNone(watcher.read(0.4), "pending without progress must not re-arm")
            time.sleep(0.15)
            self.assertIsNone(watcher.read(0.1))
            with lock:
                self.assertEqual(len(calls), 1, f"no-progress pending spun: {calls}")

            (self.folder / "Screenshot-2027-07-04_000002.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            second = watcher.read(2.0)
            self.assertEqual((second or {}).get("type"), "indexed")
            self.assertIsNone(watcher.read(0.3))
            with lock:
                self.assertEqual(len(calls), 2, "a real new inotify event must still trigger one pass")

    def test_permanently_failing_ocr_image_stops_rearming(self):
        self._daemon()
        ocr_calls = []
        guard = threading.Lock()
        real_which = self.mod.shutil.which

        def fake_which(binary):
            if binary == "tesseract":
                return "/usr/bin/tesseract"
            return real_which(binary)

        def failing_ocr(pending, _languages):
            with guard:
                ocr_calls.append(len(pending))
            return [(rowid, None) for rowid, _path, _stamp in pending]

        with unittest.mock.patch.dict(self.mod.__dict__, {
                "ocr_languages": lambda: "eng",
                "_ocr_pending": failing_ocr,
        }), unittest.mock.patch.object(self.mod.shutil, "which", side_effect=fake_which):
            watcher = RawSock(self.sock_path, timeout=3.0)
            self.addCleanup(watcher.close)
            watcher.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
            self.assertTrue((watcher.read(3.0) or {}).get("result", {}).get("watching"))
            (self.folder / "Screenshot-2027-07-05_000001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            events = []
            deadline = time.monotonic() + 0.65
            while time.monotonic() < deadline:
                msg = watcher.read(max(0.02, deadline - time.monotonic()))
                if msg is None:
                    break
                events.append(msg)
            self.assertGreaterEqual(len(events), 1)
            self.assertLessEqual(len(events), 2, f"stalled OCR image kept re-arming: {events}")
            for event in events:
                self.assertEqual(event.get("type"), "indexed")
                self.assertTrue(event.get("result", {}).get("pending"))
                self.assertEqual(event.get("result", {}).get("wrote"), 0)
            self.assertIsNone(watcher.read(0.35), "permanently failing OCR must stop spinning")
            with guard:
                self.assertLessEqual(len(ocr_calls), 2, f"OCR kept retrying: {ocr_calls}")
                self.assertTrue(ocr_calls)

    def test_pending_rearm_cap_resets_on_new_inotify_event(self):
        self._daemon()
        calls = []
        lock = threading.Lock()

        def progressing(req):
            with lock:
                calls.append(dict(req))
            return {"ok": True, "result": {"ocr": True, "vision": "off", "pending": True,
                                           "indexed": 0, "wrote": 1, "described": 0}}

        with unittest.mock.patch.dict(self.mod.__dict__, {"_daemon_index_request": progressing}):
            watcher = RawSock(self.sock_path, timeout=3.0)
            self.addCleanup(watcher.close)
            watcher.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
            self.assertTrue((watcher.read(3.0) or {}).get("result", {}).get("watching"))
            (self.folder / "Screenshot-2027-07-06_000001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            events = 0
            deadline = time.monotonic() + 2.2
            while time.monotonic() < deadline:
                msg = watcher.read(max(0.05, deadline - time.monotonic()))
                if msg is None:
                    break
                if msg.get("type") == "indexed":
                    events += 1
            with lock:
                first_burst = len(calls)
            cap = self.mod._PENDING_REARM_MAX + 1
            self.assertEqual(events, cap)
            self.assertEqual(first_burst, cap, f"pending re-arm cap must stop the burst: {first_burst} passes")
            time.sleep(0.2)
            with lock:
                self.assertEqual(len(calls), first_burst, "pending re-arming resumed without new events")

            (self.folder / "Screenshot-2027-07-06_000002.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            again = watcher.read(2.0)
            self.assertEqual((again or {}).get("type"), "indexed")
            self.assertEqual((watcher.read(2.0) or {}).get("type"), "indexed")
            with lock:
                self.assertGreaterEqual(len(calls), first_burst + 2, "new inotify event must reset the burst cap")

    def test_watch_subscribers_survive_concurrent_push_and_requests(self):
        previous_interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        self.addCleanup(sys.setswitchinterval, previous_interval)
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SCREENSHOT_PUSH_DEBOUNCE_MS": "1"}):
            self._daemon()

            def quick_index(req):
                return {"ok": True, "result": {"ocr": False, "vision": "off", "pending": False}}

            with unittest.mock.patch.dict(self.mod.__dict__, {"_daemon_index_request": quick_index}):
                subs = []
                for _ in range(4):
                    sub = RawSock(self.sock_path, timeout=3.0)
                    self.addCleanup(sub.close)
                    sub.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 0})
                    self.assertTrue((sub.read(3.0) or {}).get("result", {}).get("watching"))
                    subs.append(sub)
                stats = [{"pong": 0, "indexed": 0, "sent": 0, "closed": False} for _ in subs]

                def reader(sub, stat):
                    while True:
                        msg = sub.read(3.0)
                        if msg is None:
                            stat["closed"] = True
                            return
                        if msg.get("type") == "indexed":
                            stat["indexed"] += 1
                        elif (msg.get("result") or {}).get("pong"):
                            stat["pong"] += 1

                threads = [threading.Thread(target=reader, args=(sub, stat), daemon=True)
                           for sub, stat in zip(subs, stats)]
                for thread in threads:
                    thread.start()
                deadline = time.monotonic() + 2.0
                n = 0
                while time.monotonic() < deadline and not any(stat["closed"] for stat in stats):
                    n += 1
                    (self.folder / f"Screenshot-2027-07-09_{n:06d}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
                    for sub, stat in zip(subs, stats):
                        sub.sock.sendall(b'{"op":"ping"}\n')
                        stat["sent"] += 1
                    time.sleep(0.001)
                end = time.monotonic() + 3.0
                while time.monotonic() < end and not any(stat["closed"] for stat in stats) \
                        and any(stat["pong"] < stat["sent"] for stat in stats):
                    time.sleep(0.02)
                self.assertEqual([stat["closed"] for stat in stats], [False] * len(subs), f"subscriber disconnected: {stats}")
                for stat in stats:
                    self.assertEqual(stat["pong"], stat["sent"])
                    self.assertGreaterEqual(stat["indexed"], 1)
                for sub in subs:
                    sub.close()
                for thread in threads:
                    thread.join(3.0)
        self.assertTrue(_sock_call(self.sock_path, {"op": "ping"}, timeout=1.0).get("ok"))

    def test_float_rename_since_ms_is_truncated_not_dropped(self):
        self._daemon()
        recorded = []

        def record_index(req):
            recorded.append(dict(req))
            return {"ok": True, "result": {"ocr": False, "vision": "off", "pending": False}}

        core = self.mod._core()
        self.assertEqual(core._rename_since_ms(1234.9), 1234)
        self.assertEqual(core._rename_since_ms(1234), 1234)
        self.assertIsNone(core._rename_since_ms(True))
        self.assertIsNone(core._rename_since_ms(float("nan")))
        self.assertIsNone(core._rename_since_ms(float("inf")))
        with unittest.mock.patch.dict(self.mod.__dict__, {"_daemon_index_request": record_index}):
            watcher = RawSock(self.sock_path, timeout=3.0)
            self.addCleanup(watcher.close)
            watcher.send({"op": "watch", "folder": str(self.folder), "rename_since_ms": 1234.75})
            self.assertTrue((watcher.read(3.0) or {}).get("result", {}).get("watching"))
            (self.folder / "Screenshot-2027-07-03_000001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            event = watcher.read(3.0)
            self.assertEqual((event or {}).get("type"), "indexed")
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["rename_since_ms"], 1234)
        self.assertNotIsInstance(recorded[0]["rename_since_ms"], bool)


if __name__ == "__main__":
    unittest.main()
