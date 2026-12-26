"""Item 575: SIMD PCM conversion, zero-spin subscriber drain, idle-shutdown write safety, async retry."""

from __future__ import annotations

import ctypes
import importlib.machinery
import importlib.util
import json
import math
import os
import re
import select as select_mod
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from strict_timing import STRICT_TIMING

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "MacShell", "assets")
CORE_PATH = os.path.join(ASSETS, "live_transcribe_core.py")
LIVE_TRANSCRIBE_PATH = os.path.join(ASSETS, "live-transcribe.py")
NDJSON_PATH = os.path.join(ASSETS, "ndjson_client.py")
VEC_SRC = os.path.join(ASSETS, "vec_accel.c")
CORE_SRC = Path(CORE_PATH).read_text(encoding="utf-8")


def _load_module(name: str, path: str):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


lt = _load_module("ai8_w5_live_transcribe", LIVE_TRANSCRIBE_PATH)
ndjson = _load_module("ai8_w5_ndjson_client", NDJSON_PATH)


def _wait_for_socket(path: str, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if stat.S_ISSOCK(os.stat(path).st_mode):
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    probe.settimeout(0.2)
                    probe.connect(path)
                    return
                finally:
                    probe.close()
        except OSError:
            pass
        time.sleep(0.005)
    raise AssertionError(f"socket did not appear: {path}")


def _connect(path: str, timeout: float = 2.0) -> socket.socket:
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(timeout)
    c.connect(path)
    return c


def _read_line(sock: socket.socket) -> dict:
    return json.loads(lt._recv_line(sock, limit=1 << 20))


def _sine_values(seconds: float, freq: float = 220.0, amp: int = 6000) -> list[int]:
    n = int(seconds * 16000)
    return [int(amp * math.sin(2.0 * math.pi * freq * i / 16000)) for i in range(n)]


class SimdPcmAccelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai8w5-simd-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name)
        cls.so_path = cls.tmp / "libvec_accel.so"
        cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
        if not cc:
            raise AssertionError("no C compiler found")
        comp = subprocess.run(
            [cc, "-std=c99", "-O3", "-mavx2", "-mfma", "-fno-math-errno", "-fno-trapping-math",
             "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-pedantic",
             "-o", str(cls.so_path), VEC_SRC],
            capture_output=True, text=True, timeout=60,
        )
        if comp.returncode != 0:
            raise AssertionError(f"vec_accel build failed:\n{comp.stderr}")

    def setUp(self):
        self._saved_env = os.environ.get("MACSHELL_VEC_ACCEL_LIB")
        self.addCleanup(self._restore_env)
        self.addCleanup(lt._S16LE_ACCEL.clear)
        lt._S16LE_ACCEL.clear()

    def _restore_env(self) -> None:
        if self._saved_env is None:
            os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
        else:
            os.environ["MACSHELL_VEC_ACCEL_LIB"] = self._saved_env
        lt._S16LE_ACCEL.clear()

    def test_discovery_prefers_env_then_home_then_here(self):
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(self.so_path)
        lt._S16LE_ACCEL.clear()
        self.assertIsNotNone(lt._s16le_to_f32_accel())

        os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
        lt._S16LE_ACCEL.clear()
        home_so = str(self.tmp / "home-vec.so")
        shutil.copyfile(self.so_path, home_so)
        with mock.patch.object(lt.os.path, "expanduser", return_value=home_so), \
                mock.patch.object(lt, "HERE", str(self.tmp / "no-here")):
            self.assertIsNotNone(lt._s16le_to_f32_accel())

        os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
        lt._S16LE_ACCEL.clear()
        here_dir = self.tmp / "here"
        here_dir.mkdir()
        shutil.copyfile(self.so_path, here_dir / "libvec_accel.so")
        with mock.patch.object(lt.os.path, "expanduser", return_value=str(self.tmp / "no-home.so")), \
                mock.patch.object(lt, "HERE", str(here_dir)):
            self.assertIsNotNone(lt._s16le_to_f32_accel())

    def test_parity_and_twelve_second_timing(self):
        values = _sine_values(12.0)
        raw = struct.pack(f"<{len(values)}h", *values)
        self.assertEqual(len(values), 192000)
        ref = [v / 32768.0 for v in values]

        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(self.so_path)
        lt._S16LE_ACCEL.clear()
        self.assertIsNotNone(lt._s16le_to_f32_accel())

        best_simd = float("inf")
        for _ in range(3):
            t0 = time.perf_counter()
            accel_arr, n = lt._pcm_s16le_to_f32(raw, ctypes)
            best_simd = min(best_simd, time.perf_counter() - t0)
        self.assertEqual(n, len(values))
        self.assertTrue(all(abs(accel_arr[i] - ref[i]) < 1e-6 for i in range(len(ref))))

        lt._S16LE_ACCEL[:] = [None]
        best_py = float("inf")
        for _ in range(3):
            t0 = time.perf_counter()
            py_arr, n_py = lt._pcm_s16le_to_f32(raw, ctypes)
            best_py = min(best_py, time.perf_counter() - t0)
        self.assertEqual(n_py, len(values))
        self.assertTrue(all(abs(py_arr[i] - ref[i]) < 1e-6 for i in range(len(ref))))

        speedup = best_py / best_simd
        print(
            f"\n[AI8-W5] 12s/192k PCM->f32: simd={best_simd * 1000:.3f}ms "
            f"py={best_py * 1000:.3f}ms speedup={speedup:.1f}x"
        )
        if STRICT_TIMING:
            self.assertLess(best_simd, 20.0, f"SIMD conversion too slow: {best_simd * 1000:.3f}ms")
            self.assertGreater(speedup, 3.0, f"SIMD speedup only {speedup:.1f}x")

    def test_fallback_absent_and_odd_trailing_byte(self):
        with mock.patch.object(lt.os.path, "isfile", return_value=False):
            lt._S16LE_ACCEL.clear()
            self.assertIsNone(lt._s16le_to_f32_accel())
            arr, n = lt._pcm_s16le_to_f32(b"\x01\x00\x02", ctypes)
        self.assertEqual(n, 1)
        self.assertAlmostEqual(arr[0], 1.0 / 32768.0, places=9)

    def test_sliced_memoryview_honours_slice_offset(self):
        values = [i * 977 - 20000 for i in range(8)]
        ref = [v / 32768.0 for v in values]
        raw = struct.pack("<2h", 1111, -2222) + struct.pack(f"<{len(values)}h", *values)
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(self.so_path)
        lt._S16LE_ACCEL.clear()
        accel = lt._s16le_to_f32_accel()
        self.assertIsNotNone(accel)
        for backing in (raw, bytearray(raw)):
            view = memoryview(backing)[4:20]
            self.assertEqual(len(view), 16)
            dst = (ctypes.c_float * len(values))()
            accel(view, len(values), dst)
            self.assertTrue(
                all(abs(dst[i] - ref[i]) < 1e-6 for i in range(len(values))),
                f"slice offset dropped for {type(backing).__name__}-backed memoryview",
            )


class WakePipeDrainTests(unittest.TestCase):
    def _run_drain(self, write_bytes: bytes) -> tuple[int, bool]:
        r_fd, w_fd = os.pipe()
        self.addCleanup(os.close, r_fd)
        os.set_blocking(r_fd, False)
        if write_bytes:
            os.write(w_fd, write_bytes)
        os.close(w_fd)
        reads: list = []
        orig_read = os.read

        def spy(fd, n):
            if fd == r_fd:
                reads.append(n)
            return orig_read(fd, n)

        th = threading.Thread(target=lt._load("ai_core").drain_nonblocking, args=(r_fd,), daemon=True)
        with mock.patch.object(os, "read", spy):
            th.start()
            th.join(timeout=1.0)
        return len(reads), th.is_alive()

    def test_data_then_eof_terminates_without_spin(self):
        reads, alive = self._run_drain(b"wake" * 512)
        self.assertFalse(alive, "pipe drain spun on EOF after data")
        self.assertEqual(reads, 2, f"expected one data read plus one EOF read, got {reads}")

    def test_empty_eof_terminates_without_spin(self):
        reads, alive = self._run_drain(b"")
        self.assertFalse(alive, "pipe drain spun on immediate EOF")
        self.assertEqual(reads, 1, f"expected a single EOF read, got {reads}")


def _wait_server_conn(accepted: list, timeout: float = 2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        open_conns = [c for c in accepted if c.fileno() != -1]
        if len(open_conns) == 1:
            return open_conns[0]
        time.sleep(0.01)
    raise AssertionError(f"could not isolate the accepted subscriber conn ({len(accepted)} accepted)")


class _ServeMixin:
    def _serve(self, td: str, idle_timeout: float = 10.0, env_idle: str = ""):
        sock_path = os.path.join(td, "daemon.sock")
        lock_path = os.path.join(td, "daemon.lock")
        env = dict(os.environ)
        if env_idle:
            env["MACSHELL_TRANSCRIBE_IDLE"] = env_idle
        else:
            env.pop("MACSHELL_TRANSCRIBE_IDLE", None)
        patches = [
            mock.patch.object(lt, "SOCKET_PATH", sock_path),
            mock.patch.object(lt, "LOCK_PATH", lock_path),
            mock.patch.object(lt, "DAEMON_IDLE_TIMEOUT", idle_timeout),
            mock.patch.dict(os.environ, env, clear=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        th = threading.Thread(target=lt.serve, daemon=True)
        th.start()
        self.addCleanup(self._join_and_stop, sock_path, th)
        _wait_for_socket(sock_path)
        return sock_path, th

    @staticmethod
    def _join_and_stop(sock_path: str, th: threading.Thread) -> None:
        if th.is_alive() and os.path.exists(sock_path):
            try:
                lt.request({"cmd": "shutdown"}, timeout=1.0)
            except Exception:
                pass
        th.join(timeout=2.0)


class PushEventsDrainTests(_ServeMixin, unittest.TestCase):
    def test_trailing_bytes_drain_without_spin_and_clean_eof(self):
        captured: list = []
        accepted: list = []
        orig_accept = socket.socket.accept

        def spy_accept(self, *a, **kw):
            conn, addr = orig_accept(self, *a, **kw)
            accepted.append(conn)
            return conn, addr

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(threading, "excepthook", side_effect=lambda args: captured.append(args)), \
                mock.patch.object(socket.socket, "accept", spy_accept):
            sock_path, th = self._serve(td)
            sub = _connect(sock_path)
            try:
                sub.sendall(b'{"cmd":"subscribe"}\n')
                self.assertEqual(_read_line(sub).get("type"), "event")
                srv_fd = _wait_server_conn(accepted).fileno()
                polls = [0]
                orig_select = select_mod.select

                def _fd(obj):
                    return obj if isinstance(obj, int) else obj.fileno()

                def spy(rlist, wlist, xlist, timeout=None):
                    if any(_fd(x) == srv_fd for x in rlist):
                        polls[0] += 1
                    return orig_select(rlist, wlist, xlist, timeout)

                with mock.patch("select.select", side_effect=spy):
                    polls[0] = 0
                    sub.sendall(b"trailing bytes that must be consumed\n")
                    time.sleep(0.15)
                    self.assertGreaterEqual(polls[0], 1, "trailing bytes were never drained")
                    self.assertLessEqual(polls[0], 5, f"subscriber select spin: {polls[0]} wakeups")
                    polls[0] = 0
                    time.sleep(0.25)
                    self.assertEqual(polls[0], 0, f"subscriber still polling after drain: {polls[0]}")
                    polls[0] = 0
                    sub.close()
                    time.sleep(0.15)
                    self.assertLessEqual(polls[0], 5, f"EOF spin: {polls[0]} wakeups")
            finally:
                sub.close()
            self.assertTrue(lt.request({"cmd": "status"}, timeout=2.0).get("ok"))
            self.assertEqual(lt.request({"cmd": "shutdown"}, timeout=2.0),
                             {"ok": True, "state": "shutdown"})
            th.join(timeout=3.0)
            self.assertFalse(th.is_alive())
            self.assertEqual(captured, [])


class IdleShutdownWriteSafetyTests(_ServeMixin, unittest.TestCase):
    def test_stalled_and_active_subscribers_get_single_done_and_bounded_exit(self):
        captured: list = []
        accepted: list = []
        orig_accept = socket.socket.accept

        def spy_accept(self, *a, **kw):
            conn, addr = orig_accept(self, *a, **kw)
            accepted.append(conn)
            return conn, addr

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(threading, "excepthook", side_effect=lambda args: captured.append(args)), \
                mock.patch.object(socket.socket, "accept", spy_accept):
            sock_path, th = self._serve(td, idle_timeout=10.0, env_idle="0.40")
            stalled = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stalled.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            stalled.settimeout(1.0)
            stalled.connect(sock_path)
            active = None
            try:
                stalled.sendall(b'{"cmd":"subscribe"}\n')
                self.assertEqual(_read_line(stalled).get("type"), "event")
                server_conn = _wait_server_conn(accepted)
                server_conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 2048)
                server_conn.setblocking(False)
                filler = b"F" * 65536
                filled = 0
                deadline = time.monotonic() + 2.0
                blocked = False
                while time.monotonic() < deadline:
                    try:
                        filled += server_conn.send(filler)
                    except BlockingIOError:
                        blocked = True
                        break
                self.assertTrue(blocked, f"subscriber send buffer never filled ({filled} bytes)")
                server_conn.settimeout(0.5)
                self.assertEqual(stalled.recv(1, socket.MSG_PEEK), b"F",
                                 "filler never reached the unread subscriber")
                active = _connect(sock_path)
                active.sendall(b'{"cmd":"subscribe"}\n')
                first = _read_line(active)
                self.assertEqual(first.get("type"), "event")
                t0 = time.monotonic()
                th.join(timeout=2.5)
                elapsed = time.monotonic() - t0
                self.assertFalse(th.is_alive(), "daemon hung on stalled subscriber idle shutdown")
                if STRICT_TIMING:
                    self.assertLess(elapsed, 1.6, f"idle shutdown took {elapsed:.2f}s")
                self.assertGreaterEqual(elapsed, 0.7, f"stalled send never blocked ({elapsed:.2f}s)")
                line = _read_line(active)
                self.assertEqual(line, {"type": "done", "ok": True,
                                        "idleShutdown": True, "subscribe": True})
                tail = stalled.recv(65536)
                self.assertNotIn(b"idleShutdown", tail, "truncated done line corrupted the stalled stream")
            finally:
                if active is not None:
                    active.close()
                stalled.close()
            self.assertEqual(captured, [])


class NonBlockingClientRetryTests(unittest.TestCase):
    def test_ndjson_client_retries_empty_eof_asynchronously_once(self):
        first_p, first_d = socket.socketpair()
        second_p, second_d = socket.socketpair()
        self.addCleanup(first_p.close)
        self.addCleanup(first_d.close)
        self.addCleanup(second_p.close)
        self.addCleanup(second_d.close)
        first_d.close()
        second_d.sendall(b'{"ok":true,"state":"recording"}\n')
        second_d.close()
        opens: list = []

        def connect():
            opens.append(1)
            return first_p if len(opens) == 1 else second_p

        client = ndjson.NdjsonClient()
        writes: list = []
        client.write = writes.append
        client.open(connect, 7, "done", {"ok": False, "error": "no-daemon"}, 2.0, retry_empty_eof=True)
        self.assertEqual(len(opens), 1)
        self.assertEqual(len(client._streams), 1)
        sock1 = next(iter(client._streams))
        t0 = time.monotonic()
        client._pump(sock1)
        retry_elapsed = time.monotonic() - t0
        if STRICT_TIMING:
            self.assertLess(retry_elapsed, 0.2, "async retry blocked the pump")
        self.assertEqual(len(opens), 2)
        self.assertEqual(writes, [])
        self.assertEqual(len(client._streams), 1)
        sock2 = next(iter(client._streams))
        self.assertIs(sock2, second_p)
        client._pump(sock2)
        self.assertEqual(len(client._streams), 0)
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]["type"], "done")
        self.assertEqual(writes[0]["id"], 7)
        self.assertTrue(writes[0]["ok"])

    def test_retry_is_scoped_to_start_toggle_summary(self):
        self.assertEqual(lt._RETRY_EMPTY_EOF_CMDS, frozenset(("start", "toggle", "summary")))
        calls: list = []

        class FakeClient:
            def open(self, connect, req_id, final, failure, timeout, retry_empty_eof=False):
                calls.append((req_id, final, retry_empty_eof))

            def write(self, obj):
                pass

        class FakeAc:
            def with_daemon(self, call, spawn):
                return call()

            def open_unix(self, path, payload, timeout):
                return socket.socketpair()[0]

        client = FakeClient()
        with mock.patch.object(lt, "_load", return_value=FakeAc()):
            lt._client_request({"cmd": "start", "id": 1}, client)
            lt._client_request({"cmd": "subscribe", "id": 2}, client)
        self.assertEqual(calls[0], (1, "done", True))
        self.assertEqual(calls[1][0], 2)
        self.assertFalse(calls[1][2])

    def test_retry_empty_eof_false_does_not_reconnect(self):
        p, d = socket.socketpair()
        self.addCleanup(p.close)
        self.addCleanup(d.close)
        d.close()
        opens = []

        def connect():
            opens.append(1)
            return p

        client = ndjson.NdjsonClient()
        writes: list = []
        client.write = writes.append
        client.open(connect, 3, "done", {"ok": False, "error": "no-daemon"}, 2.0)
        client._pump(p)
        self.assertEqual(len(opens), 1)
        self.assertEqual(writes, [{"ok": False, "error": "no-daemon", "type": "done", "id": 3}])


class SourceHygieneTests(unittest.TestCase):
    def test_historical_tags_removed_and_fixes_present(self):
        self.assertIsNone(re.search(r"AI(?:-\d|\d)[A-Za-z0-9-]*|AI-[A-Z][A-Za-z0-9-]*", CORE_SRC))
        self.assertNotIn("MSG_PEEK", CORE_SRC)
        self.assertNotIn("settimeout(None)", CORE_SRC)
        self.assertNotIn("from_buffer_copy", CORE_SRC)
        self.assertNotIn("_RetryOnEmptyEofSocket", CORE_SRC)
        self.assertIn("retry_empty_eof=True", CORE_SRC)
        self.assertEqual(CORE_SRC.count("server.setblocking(False)"), 2)
        ai_core_src = Path(os.path.join(ASSETS, "ai_core.py")).read_text(encoding="utf-8")
        self.assertIn("load_vec_accel_symbol", CORE_SRC)
        self.assertIn('os.path.expanduser("~/.local/lib/macshell-ai/libvec_accel.so")', ai_core_src)
        self.assertIn("lambda _c: None", CORE_SRC)
        self.assertIn("fn.restype =", ai_core_src)


if __name__ == "__main__":
    unittest.main()
