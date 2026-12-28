"""Item 575 AI8-Wave 1: shared core, inotify and NDJSON transport hardening."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
import select
import socket
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import warnings

from py_helpers import import_from
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
ai_core = import_from(ASSETS, "ai_core")


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


ndjson_client = _load("ndjson_client_ai8w1", "ndjson_client.py")
inotify_core = _load("inotify_core_ai8w1", "inotify_core.py")
ai_runtime = _load("ai_runtime_ai8w1", "ai_runtime.py")


class _CountingOut(io.StringIO):
    def __init__(self):
        super().__init__()
        self.flushes = 0

    def flush(self):
        self.flushes += 1
        return super().flush()


class _BurstSock:
    def __init__(self, chunk, exc=None):
        self.chunk = chunk
        self.exc = exc
        self.closed = False
        self.recv_calls = 0

    def recv(self, _n):
        self.recv_calls += 1
        if self.exc is not None:
            raise self.exc
        if self.chunk is None:
            return b""
        out, self.chunk = self.chunk, None
        return out

    def close(self):
        self.closed = True


class StreamGuardSharedTimerTests(unittest.TestCase):
    def _pair(self):
        a, b = socket.socketpair()
        return a, b

    def test_two_hundred_sequential_guards_spawn_zero_threads(self):
        a, b = self._pair()
        try:
            prime = ai_core.stream_guard(a, ai_core.CancelGate().event, time.monotonic() + 180.0)
            prime.set()
        finally:
            a.close()
            b.close()
        baseline = threading.active_count()
        t0 = time.monotonic()
        for _ in range(200):
            a, b = self._pair()
            try:
                done = ai_core.stream_guard(a, ai_core.CancelGate().event, time.monotonic() + 180.0)
                self.assertFalse(done.is_set())
                done.set()
                self.assertTrue(done.is_set())
                self.assertTrue(done.wait(1.0))
            finally:
                a.close()
                b.close()
        elapsed = time.monotonic() - t0
        self.assertEqual(threading.active_count(), baseline)
        if STRICT_TIMING:
            self.assertLess(elapsed / 200.0, 100e-6, f"guard setup/teardown took {elapsed / 200.0 * 1e6:.1f} us")

    def test_cancel_and_deadline_fire_socket_shutdown(self):
        a, b = self._pair()
        try:
            cancel = ai_core.CancelGate().event
            done = ai_core.stream_guard(a, cancel, time.monotonic() + 180.0)
            t0 = time.monotonic()
            cancel.set()
            a.settimeout(1.0)
            self.assertEqual(a.recv(16), b"")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.0, "cancel did not wake the stream guard")
            if STRICT_TIMING:
                self.assertLess(elapsed, 0.05)
            done.set()
        finally:
            a.close()
            b.close()

        a, b = self._pair()
        try:
            done = ai_core.stream_guard(a, None, time.monotonic() + 0.02)
            a.settimeout(1.0)
            t0 = time.monotonic()
            self.assertEqual(a.recv(16), b"")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.0, "deadline did not wake the stream guard")
            if STRICT_TIMING:
                self.assertLess(elapsed, 0.5)
            done.set()
        finally:
            a.close()
            b.close()

    def test_5000_finished_guards_behind_long_guard_heap_bounded(self):
        class _Sock:
            def shutdown(self, *_a):
                pass

        gate = ai_core.CancelGate()
        long_done = ai_core.stream_guard(_Sock(), gate.event, time.monotonic() + 3600.0)
        try:
            for _ in range(5000):
                done = ai_core.stream_guard(_Sock(), gate.event, time.monotonic() + 3600.0)
                done.set()
            self.assertLessEqual(len(ai_core._GUARD_HEAP), 65)
            self.assertLess(ai_core._GUARD_DEAD, 64)
            cancelled = [entry for entry in ai_core._GUARD_HEAP if entry[4]]
            self.assertTrue(all(entry[2] is None and entry[3] is None for entry in cancelled))
        finally:
            long_done.set()

    def test_fork_resets_guard_timer_pid_and_heap(self):
        if not hasattr(os, "fork"):
            self.skipTest("os.fork unavailable")

        class _Sock:
            def shutdown(self, *_a):
                pass

        gate = ai_core.CancelGate()
        prime = ai_core.stream_guard(_Sock(), gate.event, time.monotonic() + 3600.0)
        prime.set()
        r, w = os.pipe()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            pid = os.fork()
        if pid == 0:
            os.close(r)
            ok = b"0"
            try:
                a, b = socket.socketpair()
                done = ai_core.stream_guard(a, None, time.monotonic() + 0.05)
                a.settimeout(1.0)
                data = a.recv(16)
                ok = b"1" if data == b"" and ai_core._GUARD_THREAD_PID == os.getpid() else b"2"
                done.set()
                a.close()
                b.close()
            except BaseException as exc:
                ok = b"E" + repr(exc).encode()[:60]
            try:
                os.write(w, ok)
            finally:
                os._exit(0)
        os.close(w)
        data = b""
        while True:
            chunk = os.read(r, 64)
            if not chunk:
                break
            data += chunk
        os.close(r)
        _, status = os.waitpid(pid, 0)
        self.assertTrue(os.WIFEXITED(status), status)
        self.assertEqual(data, b"1")

    def test_shutdown_exception_does_not_kill_shared_timer(self):
        class _BadSock:
            def shutdown(self, *_a):
                raise RuntimeError("boom")

        done = ai_core.stream_guard(_BadSock(), None, time.monotonic() + 0.01)
        time.sleep(0.03)
        done.set()
        a, b = socket.socketpair()
        try:
            done2 = ai_core.stream_guard(a, None, time.monotonic() + 0.02)
            a.settimeout(1.0)
            self.assertEqual(a.recv(16), b"")
            done2.set()
        finally:
            a.close()
            b.close()


class NdjsonTransportTests(unittest.TestCase):
    def test_pump_1000_line_256k_burst_flushes_once_linear(self):
        line = b'{"type":"delta","delta":"' + b"x" * 225 + b'"}\n'
        chunk = line * 1000
        self.assertLessEqual(len(chunk), 256 * 1024)
        sock = _BurstSock(chunk)
        out = _CountingOut()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            client.open(lambda: sock, 9, "done", {"ok": False}, 5.0)
            t0 = time.monotonic()
            client._pump(sock)
            elapsed = time.monotonic() - t0
            self.assertEqual(out.flushes, 1)
        lines = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual(len(lines), 1000)
        self.assertTrue(all(x["id"] == 9 and x["type"] == "delta" for x in lines))
        self.assertIn(sock, client._streams)
        self.assertEqual(len(client._streams[sock][0]), 0)
        self.assertLess(elapsed, 5.0, f"burst pump took {elapsed * 1000:.2f} ms")
        if STRICT_TIMING:
            self.assertLess(elapsed, 0.5, f"burst pump took {elapsed * 1000:.2f} ms")

    def test_blocking_io_and_interrupted_are_not_eof(self):
        for exc in (BlockingIOError(), InterruptedError()):
            with self.subTest(exc=type(exc).__name__):
                sock = _BurstSock(b"", exc=exc)
                out = _CountingOut()
                with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
                    client = ndjson_client.NdjsonClient()
                    client.open(lambda: sock, 1, "done", {"ok": False}, 5.0)
                    client._pump(sock)
                self.assertIn(sock, client._streams)
                self.assertFalse(sock.closed)
                self.assertEqual(out.getvalue(), "")

    def test_sub_millisecond_poll_timeout_rounds_up_to_one_ms(self):
        calls = []

        class _FakePoller:
            def register(self, *_a):
                pass

            def poll(self, timeout):
                calls.append(timeout)
                return []

        client = ndjson_client.NdjsonClient()
        out = _CountingOut()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out), \
             unittest.mock.patch.object(select, "poll", return_value=_FakePoller()), \
             unittest.mock.patch.dict(os.environ, {"MACSHELL_CLIENT_IDLE": ""}), \
             unittest.mock.patch.object(time, "monotonic", side_effect=[100.0, 100.0, 101.0]):
            self.assertEqual(client.run(lambda req, c: None, idle=0.0004, announce=False), 0)
        self.assertEqual(calls, [1])

    def test_closed_fileno_stream_is_finished_immediately(self):
        class _ClosedSock:
            def __init__(self):
                self.closed = False

            def fileno(self):
                return -1

            def close(self):
                self.closed = True

        sock = _ClosedSock()
        client = ndjson_client.NdjsonClient()
        client.open(lambda: sock, 5, "done", {"ok": False, "error": "closed"}, 180.0)
        out = _CountingOut()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out), \
             unittest.mock.patch.object(time, "monotonic", side_effect=[100.0, 100.001, 101.0]):
            self.assertEqual(client.run(lambda req, c: None, idle=0.0, announce=False), 0)
        self.assertTrue(sock.closed)
        self.assertNotIn(sock, client._streams)
        lines = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual(lines, [{"ok": False, "error": "closed", "type": "done", "id": 5}])

    def test_poll_path_handles_ready_stream_without_select_fallback(self):
        a, b = socket.socketpair()
        r, w = os.pipe()
        saved_stdin = os.dup(0)
        os.dup2(r, 0)
        os.close(r)
        try:
            b.sendall(b'{"type":"delta","x":1}\n{"type":"done","ok":true}\n')
            out = _CountingOut()
            client = ndjson_client.NdjsonClient()

            class _Sock:
                def __init__(self, inner):
                    self._inner = inner

                def fileno(self):
                    return self._inner.fileno()

                def recv(self, n):
                    return self._inner.recv(n)

                def close(self):
                    self._inner.close()

            with unittest.mock.patch.object(ndjson_client.sys, "stdout", out), \
                 unittest.mock.patch.object(select, "select", side_effect=AssertionError("select() used")):
                client.open(lambda: _Sock(a), 3, "done", {"ok": False}, 5.0)
                self.assertEqual(client.run(lambda req, c: None, idle=0.02, announce=False), 0)
            lines = [json.loads(x) for x in out.getvalue().splitlines()]
            self.assertEqual(lines, [{"type": "delta", "x": 1, "id": 3},
                                     {"type": "done", "ok": True, "id": 3}])
        finally:
            os.dup2(saved_stdin, 0)
            os.close(saved_stdin)
            os.close(w)
            for s in (a, b):
                try:
                    s.close()
                except OSError:
                    pass


class BindListenerRaceTests(unittest.TestCase):
    def test_eight_threads_bind_atomically_without_stolen_inodes_or_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "daemon.sock")
            barrier = threading.Barrier(8)
            results = []
            errors = []

            def worker():
                try:
                    barrier.wait()
                    srv, inode = ai_core.bind_unix_listener(path)
                    results.append((srv, inode))
                except BaseException as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            try:
                self.assertEqual(errors, [])
                self.assertEqual(len(results), 8)
                inodes = [inode for _, inode in results]
                self.assertEqual(len(set(inodes)), 8)
                for srv, _ in results:
                    self.assertNotEqual(srv.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN), 0)
                self.assertEqual(sum(ai_core.socket_matches(path, ino) for ino in inodes), 1)
                self.assertEqual(sorted(os.listdir(td)), ["daemon.sock"])
            finally:
                for srv, _ in results:
                    srv.close()
                try:
                    os.unlink(path)
                except OSError:
                    pass

    def test_lstat_before_replace_returns_bound_inode(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "daemon.sock")
            events = []
            orig_lstat = os.lstat
            orig_replace = os.replace

            def lstat(p, *args, **kwargs):
                st = orig_lstat(p, *args, **kwargs)
                events.append(("lstat", os.fspath(p), st.st_ino))
                return st

            def replace(src, dst):
                events.append(("replace", os.fspath(src), os.fspath(dst)))
                return orig_replace(src, dst)

            with unittest.mock.patch.object(ai_core.os, "lstat", side_effect=lstat), \
                 unittest.mock.patch.object(ai_core.os, "replace", side_effect=replace):
                srv, inode = ai_core.bind_unix_listener(path)
            try:
                kinds = [e[0] for e in events]
                self.assertEqual(kinds[:2], ["lstat", "replace"])
                tmp, tmp_ino = events[0][1], events[0][2]
                self.assertEqual(events[1][1], tmp)
                self.assertEqual(events[1][2], path)
                self.assertEqual(inode, tmp_ino)
            finally:
                srv.close()
                os.unlink(path)

    def test_eaddrinuse_does_not_unlink_live_tmp_socket(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "daemon.sock")
            live_tmp = os.path.join(td, "live.tmp")
            other = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            other.bind(live_tmp)
            try:
                live_ino = os.lstat(live_tmp).st_ino
                with unittest.mock.patch.object(ai_core, "_bind_tmp_path", return_value=live_tmp):
                    with self.assertRaises(OSError):
                        ai_core.bind_unix_listener(path)
                self.assertTrue(os.path.exists(live_tmp))
                self.assertEqual(os.lstat(live_tmp).st_ino, live_ino)
                self.assertFalse(os.path.exists(path))
            finally:
                other.close()
                try:
                    os.unlink(live_tmp)
                except OSError:
                    pass

    def test_nonblocking_and_long_path_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            name = "s" * 80
            path = os.path.join(td, name)
            self.assertGreater(len(f"{path}.{os.getpid()}.tmp".encode()), 100)
            srv, inode = ai_core.bind_unix_listener(path, nonblocking=True)
            try:
                self.assertIsNotNone(inode)
                self.assertEqual(srv.gettimeout(), 0.0)
                self.assertEqual(os.listdir(td), [name])
            finally:
                srv.close()
                os.unlink(path)


class InotifyHardeningTests(unittest.TestCase):
    def test_drain_returns_bool_and_rm_watch_works(self):
        self.assertIs(inotify_core.drain(-1), False)
        r, w = os.pipe()
        os.close(r)
        try:
            self.assertIs(inotify_core.drain(r), False)
        finally:
            os.close(w)
        fd = inotify_core.init()
        if fd < 0:
            self.skipTest("inotify unavailable")
        try:
            self.assertIs(inotify_core.drain(fd), True)
            with tempfile.TemporaryDirectory() as td:
                wd = inotify_core.add_watch(fd, td, inotify_core.IN_WATCH_MASK)
                self.assertGreaterEqual(wd, 0)
                (pathlib.Path(td) / "f.txt").write_text("x", encoding="utf-8")
                self.assertIs(inotify_core.drain(fd), True)
                self.assertIs(inotify_core.rm_watch(fd, wd), True)
                self.assertIs(inotify_core.rm_watch(fd, wd), False)
                self.assertIs(inotify_core.rm_watch(-1, wd), False)
                self.assertIs(inotify_core.rm_watch(fd, -1), False)
        finally:
            os.close(fd)


class ProcStatParseTests(unittest.TestCase):
    def test_truncated_proc_stat_without_rparen_returns_none(self):
        with tempfile.TemporaryFile() as f:
            f.write(b"1234 (truncated-no-close 1 2 3")
            f.flush()
            with unittest.mock.patch.object(ai_core, "_proc_stat_fd_locked", return_value=f.fileno()):
                self.assertIsNone(ai_core._proc_start_time(1234))

    def test_valid_proc_stat_parses_starttime(self):
        fields = [b"S"] + [str(i).encode() for i in range(3, 21)] + [b"4242", b"0"]
        body = b"1234 (python3) " + b" ".join(fields) + b"\n"
        with tempfile.TemporaryFile() as f:
            f.write(body)
            f.flush()
            with unittest.mock.patch.object(ai_core, "_proc_stat_fd_locked", return_value=f.fileno()):
                self.assertEqual(ai_core._proc_start_time(1234), 4242)


class ConfigCacheTests(unittest.TestCase):
    def test_runtime_settings_atomic_tuple_cache_and_refresh(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "ai-runtime.json")
            pathlib.Path(path).write_text('{"sttThreads": 3}', encoding="utf-8")
            with unittest.mock.patch.dict(os.environ, {"MACSHELL_AI_CONFIG": path}):
                self.assertEqual(ai_runtime.settings()["sttThreads"], 3)
                cached = ai_runtime._SETTINGS
                self.assertIsInstance(cached, tuple)
                self.assertEqual(ai_runtime.settings()["sttThreads"], 3)
                self.assertIs(ai_runtime._SETTINGS, cached)

    def test_shell_config_cache_is_single_tuple(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "macbar", "spotlight-content.json")
            os.makedirs(os.path.dirname(path))
            pathlib.Path(path).write_text('{"aiIdleSec": 45}', encoding="utf-8")
            with unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": td}):
                cfg = ai_core.load_shell_config()
                self.assertEqual(cfg["aiIdleSec"], 45)
                self.assertIsInstance(ai_core._SHELL_CONFIG_CACHE, tuple)
                cfg["contentDirs"].append("mutated")
                self.assertEqual(ai_core.load_shell_config()["contentDirs"], [])


if __name__ == "__main__":
    unittest.main()
