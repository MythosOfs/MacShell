"""AI5-Wave 4 regression tests for MacShell screenshot-search.

Covers AI5-PERF-005 (inotify incremental indexer: 10k no-op fast path, 1-file delta,
IN_Q_OVERFLOW fallback), AI5-BUG-012 (limit Infinity/NaN), AI5-BUG-013 (chmod 000 /
symlink loop), AI5-BUG-014 (slowloris deadline, bounded semaphore, stale socket inode,
BrokenPipeError -> exit 0).
"""

from __future__ import annotations

from contextlib import closing, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"
SHOT = ASSETS / "screenshot-search.py"
CORE = ASSETS / "screenshot_search_core.py"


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


def _sock_call(sock_path: str, req: dict, timeout: float = 10.0) -> dict:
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
        self._tmp = tempfile.TemporaryDirectory(prefix="ai5-w4-shot-")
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

    def start_daemon(self, sock_path: str, stderr_path: Path | None = None, idle: str = "15",
                     cmd: list[str] | None = None):
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock_path,
               "MACSHELL_SCREENSHOT_DAEMON_IDLE": idle}
        err = open(stderr_path, "wb") if stderr_path else subprocess.DEVNULL
        try:
            proc = subprocess.Popen(
                cmd or [sys.executable, "-S", "-I", "-B", str(SHOT), "serve"],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
            )
        finally:
            if stderr_path:
                err.close()
        self.track_proc(proc)
        deadline = time.monotonic() + 15.0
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


class InotifyIncrementalIndexerTest(IsolatedBase):
    """AI5-PERF-005: 10k no-op fast path, 1-file delta, IN_Q_OVERFLOW fallback."""

    def _mod(self, name):
        mod = _load(name)
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        return mod

    def test_10k_noop_refresh_under_half_ms_and_one_file_delta(self):
        mod = self._mod("shot_ai5_10k")
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)

        payload = b"\x89PNG\r\n\x1a\n"
        count = 10_000
        for i in range(count):
            (self.folder / f"Screenshot-2026-12-19_{i:06d}.png").write_bytes(payload)

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", return_value=None):
            t_full0 = time.perf_counter()
            res = mod.index(db, str(self.folder), 0, 0)
            full_ms = (time.perf_counter() - t_full0) * 1000.0
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta").fetchone()[0], count)

            # No-op refresh: 0 events + unchanged dirs -> skip 10k lstat + full SELECT.
            with unittest.mock.patch.object(mod, "screenshot_files", side_effect=AssertionError("full scan used")):
                times = []
                for _ in range(10):
                    t0 = time.perf_counter()
                    res2 = mod.index(db, str(self.folder), 0, 0)
                    times.append((time.perf_counter() - t0) * 1000.0)
                noop_ms = min(times)
            self.assertEqual(res2, res)
            if STRICT_TIMING:
                self.assertLess(noop_ms, 0.5, f"10k inotify no-op took {noop_ms:.3f} ms (full baseline {full_ms:.1f} ms)")

            # 1-file delta: create -> appears immediately, delete -> disappears immediately, no full scan.
            new_shot = self.folder / "Screenshot-2026-12-19_999999.png"
            with unittest.mock.patch.object(mod, "screenshot_files", side_effect=AssertionError("full scan used")):
                new_shot.write_bytes(payload)
                t0 = time.perf_counter()
                mod.index(db, str(self.folder), 0, 0)
                add_ms = (time.perf_counter() - t0) * 1000.0
                self.assertIsNotNone(
                    db.execute("SELECT 1 FROM shots_meta WHERE path = ?", (str(new_shot),)).fetchone())
                if STRICT_TIMING:
                    self.assertLess(add_ms, 10.0, f"1-file add delta took {add_ms:.2f} ms")

                new_shot.unlink()
                t0 = time.perf_counter()
                mod.index(db, str(self.folder), 0, 0)
                del_ms = (time.perf_counter() - t0) * 1000.0
                self.assertIsNone(
                    db.execute("SELECT 1 FROM shots_meta WHERE path = ?", (str(new_shot),)).fetchone())
                if STRICT_TIMING:
                    self.assertLess(del_ms, 10.0, f"1-file delete delta took {del_ms:.2f} ms")

    def test_inotify_queue_overflow_falls_back_to_full_scan(self):
        mod = self._mod("shot_ai5_overflow")
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        shot_a = self.folder / "a.png"
        shot_a.write_bytes(b"\x89PNG\r\n\x1a\n")

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", return_value=None):
            mod.index(db, str(self.folder), 0, 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta").fetchone()[0], 1)

            shot_b = self.folder / "b.png"
            shot_b.write_bytes(b"\x89PNG\r\n\x1a\n")
            overflow = [(-1, mod._IN_Q_OVERFLOW, b"")]
            with unittest.mock.patch.dict(mod.__dict__, {"_inotify_drain": lambda _fd: list(overflow)}):
                mod.index(db, str(self.folder), 0, 0)
            paths = {r[0] for r in db.execute("SELECT path FROM shots_meta").fetchall()}
            self.assertEqual(paths, {str(shot_a), str(shot_b)})

            # New directory event also triggers a safe full rebuild.
            sub = self.folder / "sub"
            sub.mkdir()
            mod.index(db, str(self.folder), 0, 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta").fetchone()[0], 2)

    def test_empty_full_scan_initializes_languages_for_delta_ocr(self):
        mod = self._mod("shot_ai5_empty_lang")
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        calls = []

        def fake_ocr(pending, languages):
            calls.append((len(pending), languages))
            return [(rowid, "delta ocr text") for rowid, _path, _stamp in pending]

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", return_value="/usr/bin/tesseract"), \
                unittest.mock.patch.dict(mod.__dict__, {
                    "ocr_languages": lambda: "eng",
                    "_ocr_pending": fake_ocr,
                }):
            result = mod.index(db, str(self.folder), 0, 0)
            self.assertTrue(result["ocr"])
            core = mod._core()
            state = next(iter(core._INOTIFY_STATES.values()))
            self.assertEqual(state["languages"], "eng")
            self.assertTrue(state["languages_known"])

            shot = self.folder / "Screenshot-new.png"
            with unittest.mock.patch.object(mod, "screenshot_files", side_effect=AssertionError("full scan used")):
                shot.write_bytes(b"\x89PNG\r\n\x1a\n")
                mod.index(db, str(self.folder), 0, 0)
            row = db.execute("SELECT ocr, ocr_lang FROM shots_meta WHERE path = ?", (str(shot),)).fetchone()
            self.assertEqual(row, ("delta ocr text", "eng"))
            self.assertTrue(any(langs == "eng" for _n, langs in calls))

    def test_full_index_failure_discards_partial_inotify_state(self):
        mod = self._mod("shot_ai5_rollback")
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        shot = self.folder / "rollback.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n")
        core = mod._core()

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", return_value=None):
            with unittest.mock.patch.object(core, "_full_index", side_effect=RuntimeError("boom")):
                with self.assertRaises(RuntimeError):
                    mod.index(db, str(self.folder), 0, 0)
            self.assertEqual(core._INOTIFY_STATES, {})
            result = mod.index(db, str(self.folder), 0, 0)
            self.assertIsInstance(result, dict)
            self.assertIsNotNone(
                db.execute("SELECT 1 FROM shots_meta WHERE path = ?", (str(shot),)).fetchone())

    def test_cli_index_delegates_to_daemon_and_fallback_skips_inotify(self):
        mod = self._mod("shot_ai5_cli_delegate")
        delegated = {"ocr": False, "vision": "off", "pending": False, "delegated": True}
        with unittest.mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.cache),
            "MACSHELL_SCREENSHOT_VISION_PORT": "0",
        }):
            out = io.StringIO()
            with unittest.mock.patch.object(mod, "_daemon_socket_alive", return_value=True), \
                    unittest.mock.patch.object(mod, "_daemon_call", return_value=delegated) as call, \
                    redirect_stdout(out):
                rc = mod.main_cli(["index"])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out.getvalue()), delegated)
            self.assertEqual(call.call_args.args[0]["op"], "index")

            out2 = io.StringIO()
            core = mod._core()
            with unittest.mock.patch.object(mod, "_daemon_socket_alive", return_value=False), \
                    unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                    unittest.mock.patch.object(mod.shutil, "which", return_value=None), \
                    unittest.mock.patch.object(core, "_make_inotify_state", side_effect=AssertionError("inotify init")), \
                    redirect_stdout(out2):
                rc2 = mod.main_cli(["index"])
            self.assertEqual(rc2, 0)
            self.assertIn("ocr", json.loads(out2.getvalue()))
            self.assertEqual(core._INOTIFY_STATES, {})


class MalformedLimitTest(IsolatedBase):
    """AI5-BUG-012: Infinity/NaN limits yield clean JSON and zero tracebacks."""

    def test_infinity_and_nan_limit_daemon_and_client(self):
        sock = self.track_sock(self.t / "limit.sock")
        err_path = self.t / "daemon.err"
        proc = self.start_daemon(sock, stderr_path=err_path)
        try:
            for raw in (b'{"op":"search","limit":Infinity}\n', b'{"op":"search","limit":NaN}\n'):
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(3.0)
                s.connect(sock)
                try:
                    s.sendall(raw)
                    buf = b""
                    while b"\n" not in buf:
                        chunk = s.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                finally:
                    s.close()
                resp = json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
                self.assertTrue(resp["ok"])
                self.assertEqual(resp["result"], [])
            self.assertTrue(_sock_call(sock, {"op": "ping"})["ok"])
        finally:
            try:
                _sock_call(sock, {"op": "stop"}, timeout=1.0)
            except Exception:
                pass
            proc.wait(timeout=15)
        daemon_err = err_path.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("Traceback", daemon_err)

        # Client NDJSON path: Infinity limit must not crash and must emit clean JSON.
        client = subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SHOT), "client"],
            env={**self.env, "MACSHELL_SCREENSHOT_CLIENT_IDLE": "1"},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.track_proc(client)
        ready = client.stdout.readline()
        self.assertEqual(json.loads(ready)["type"], "ready")
        client.stdin.write(b'{"id":1,"op":"search","limit":Infinity}\n')
        client.stdin.flush()
        line = client.stdout.readline()
        resp = json.loads(line)
        self.assertTrue(resp["ok"])
        client.stdin.close()
        rc = client.wait(timeout=15)
        err = client.stderr.read().decode("utf-8", errors="replace")
        self.assertEqual(rc, 0)
        self.assertNotIn("Traceback", err)


class FilesystemChaosTest(IsolatedBase):
    """AI5-BUG-013: chmod 000 folder and symlink loops never crash indexing."""

    def test_chmod_000_folder_and_symlink_loop(self):
        mod = _load("shot_ai5_chmod")
        self.addCleanup(mod._close_db_cache)
        self.addCleanup(mod._close_all_inotify_states)
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        good = self.folder / "Screenshot-good.png"
        good.write_bytes(b"\x89PNG\r\n\x1a\n")
        loop = self.folder / "loop.png"
        loop.symlink_to(loop)
        locked = self.t / "locked-folder"
        locked.mkdir(parents=True, exist_ok=True)
        (locked / "inside.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        try:
            locked.chmod(0o000)
            with closing(mod.open_index_db(db_path)) as db, \
                    unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                    unittest.mock.patch.object(mod.shutil, "which", return_value=None):
                # Directly verify screenshot_files skips unreadable dirs and symlink loops without raising.
                listed = list(mod.screenshot_files(str(locked)))
                self.assertEqual(listed, [])
                result = mod.index(db, str(locked), 0, 0)
                self.assertIn("ocr", result)
        finally:
            locked.chmod(0o700)

        with closing(mod.open_index_db(db_path)) as db, \
                unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                unittest.mock.patch.object(mod.shutil, "which", return_value=None):
            mod.index(db, str(self.folder), 0, 0)
            paths = [r[0] for r in db.execute("SELECT path FROM shots_meta").fetchall()]
            self.assertEqual(paths, [str(good)])


class DaemonChaosHardeningTest(IsolatedBase):
    """AI5-BUG-014: slowloris shutdown, stale socket inode check, BrokenPipe client exit."""

    def test_four_slowloris_clients_and_stop_under_200ms(self):
        sock = self.track_sock(self.t / "slow.sock")
        proc = self.start_daemon(sock, idle="15")
        self.assertTrue(_sock_call(sock, {"op": "ping"})["ok"])
        slow = []
        try:
            for _ in range(4):
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(3.0)
                s.connect(sock)
                s.sendall(b'{"op":"sea')
                slow.append(s)
            time.sleep(0.1)
            t0 = time.perf_counter()
            self.assertTrue(_sock_call(sock, {"op": "stop"})["ok"])
            rc = proc.wait(timeout=15)
            stop_ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(rc, 0)
            self.assertLess(stop_ms, 200.0 if STRICT_TIMING else 2000.0,
                            f"stop with 4 slowloris clients took {stop_ms:.1f} ms")
        finally:
            for s in slow:
                try:
                    s.close()
                except OSError:
                    pass

    def test_stale_socket_unlink_and_inode_guard(self):
        # 1) Pre-existing stale socket file is unlinked at startup and daemon binds cleanly.
        sock = self.track_sock(self.t / "stale.sock")
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            stale.bind(sock)
        finally:
            stale.close()
        self.assertTrue(os.path.exists(sock))
        proc = self.start_daemon(sock, idle="15")
        self.assertTrue(_sock_call(sock, {"op": "ping"})["ok"])

        # 2) If the path is replaced by a different inode, shutdown must not unlink the new file.
        os.unlink(sock)
        replacement = Path(sock)
        replacement.write_text("new-owner", encoding="utf-8")
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=15), 0)
        self.assertTrue(replacement.exists())
        self.assertEqual(replacement.read_text(encoding="utf-8"), "new-owner")
        self._socks.clear()  # cleanup must not touch the intentionally replaced path

    def test_sigterm_during_main_thread_stop_set_does_not_deadlock(self):
        # Deliver SIGTERM while the main thread holds an Event's Condition lock inside set(): the
        # Python handler then runs re-entrantly in that frame and must not take the same lock.
        prelude = (
            "import os, runpy, signal, sys, threading\n"
            "class Event(threading.Event):\n"
            "    def set(self):\n"
            "        if sys._getframe(1).f_code.co_name != 'serve':\n"
            "            return super().set()\n"
            "        with self._cond:\n"
            "            os.kill(os.getpid(), signal.SIGTERM)\n"
            "            self._flag = True\n"
            "            self._cond.notify_all()\n"
            "threading.Event = Event\n"
            "sys.argv = [sys.argv[1], 'serve']\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n"
        )
        sock = self.track_sock(self.t / "reentrant.sock")
        proc = self.start_daemon(sock, cmd=[sys.executable, "-S", "-I", "-B", "-c", prelude, str(SHOT)])
        self.assertTrue(_sock_call(sock, {"op": "ping"})["ok"])
        os.unlink(sock)  # the main loop sees the lost socket and calls stop.set() itself
        self.assertEqual(proc.wait(timeout=10), 0)

    def test_daemon_op_index_uses_persistent_inotify_state_and_delta(self):
        sock = self.track_sock(self.t / "index-daemon.sock")
        proc = self.start_daemon(sock, idle="15")
        try:
            first = self.folder / "Screenshot-daemon-1.png"
            first.write_bytes(b"\x89PNG\r\n\x1a\n")
            req = {"op": "index", "folder": str(self.folder), "port": 0, "rename_since_ms": 0}
            resp = _sock_call(sock, req)
            self.assertTrue(resp["ok"])
            db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
            with closing(sqlite3.connect(db_path)) as db:
                self.assertEqual(
                    [r[0] for r in db.execute("SELECT path FROM shots_meta").fetchall()],
                    [str(first)])

            second = self.folder / "Screenshot-daemon-2.png"
            second.write_bytes(b"\x89PNG\r\n\x1a\n")
            self.assertTrue(_sock_call(sock, req)["ok"])
            with closing(sqlite3.connect(db_path)) as db:
                paths = {r[0] for r in db.execute("SELECT path FROM shots_meta").fetchall()}
            self.assertEqual(paths, {str(first), str(second)})

            second.unlink()
            self.assertTrue(_sock_call(sock, req)["ok"])
            with closing(sqlite3.connect(db_path)) as db:
                paths = {r[0] for r in db.execute("SELECT path FROM shots_meta").fetchall()}
            self.assertEqual(paths, {str(first)})
        finally:
            try:
                _sock_call(sock, {"op": "stop"}, timeout=1.0)
            except Exception:
                pass
            proc.wait(timeout=15)

    def test_33rd_connection_gets_busy_without_blocking_accept(self):
        sock = self.track_sock(self.t / "sem.sock")
        proc = self.start_daemon(sock, idle="15")
        idle_conns = []
        try:
            for _ in range(32):
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(2.0)
                s.connect(sock)
                idle_conns.append(s)
            time.sleep(0.25)
            extra = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            extra.settimeout(1.0)
            extra.connect(sock)
            try:
                line = extra.recv(4096)
            finally:
                extra.close()
            self.assertEqual(json.loads(line.decode("utf-8")), {"ok": False, "error": "busy"})
        finally:
            for s in idle_conns:
                try:
                    s.close()
                except OSError:
                    pass
        # After the idle clients close, the daemon remains healthy.
        deadline = time.monotonic() + 3.0
        healthy = False
        while time.monotonic() < deadline:
            try:
                if _sock_call(sock, {"op": "ping"}, timeout=0.5)["ok"]:
                    healthy = True
                    break
            except Exception:
                time.sleep(0.05)
        self.assertTrue(healthy)
        deadline = time.monotonic() + 10.0
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                if _sock_call(sock, {"op": "stop"}, timeout=1.0).get("ok"):
                    break
            except Exception:
                pass
            time.sleep(0.05)
        self.assertEqual(proc.wait(timeout=15), 0)

    def test_broken_pipe_client_exits_zero(self):
        # Closed stdout before startup: ready write raises BrokenPipeError -> exit 0, no traceback.
        r_fd, w_fd = os.pipe()
        os.close(r_fd)
        proc = subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SHOT), "client"],
            env={**self.env, "MACSHELL_SCREENSHOT_CLIENT_IDLE": "1"},
            stdin=subprocess.DEVNULL, stdout=w_fd, stderr=subprocess.PIPE,
        )
        self.track_proc(proc)
        os.close(w_fd)
        rc = proc.wait(timeout=15)
        err = proc.stderr.read().decode("utf-8", errors="replace")
        self.assertEqual(rc, 0, f"client rc={rc}, stderr={err}")
        self.assertNotIn("Traceback", err)

        # Closed stdout after ready, on the first response write -> still exit 0.
        r_fd, w_fd = os.pipe()
        proc2 = subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SHOT), "client"],
            env={**self.env, "MACSHELL_SCREENSHOT_CLIENT_IDLE": "1"},
            stdin=subprocess.PIPE, stdout=w_fd, stderr=subprocess.PIPE,
        )
        self.track_proc(proc2)
        os.close(w_fd)
        try:
            with os.fdopen(r_fd, "rb", closefd=True) as reader:
                ready = reader.readline()
                self.assertEqual(json.loads(ready)["type"], "ready")
            proc2.stdin.write(b'{"id":2,"op":"ping"}\n')
            proc2.stdin.flush()
            proc2.stdin.close()
            rc2 = proc2.wait(timeout=15)
            err2 = proc2.stderr.read().decode("utf-8", errors="replace")
            self.assertEqual(rc2, 0, f"client2 rc={rc2}, stderr={err2}")
            self.assertNotIn("Traceback", err2)
        finally:
            try:
                proc2.kill()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
