"""Item 563 AI7-Wave 1: cross-bind ownership cache, PID-reuse/PGID hardening, shared IPC primitives
(safe_req_id, stream_guard) and transparent empty-EOF single retry in NdjsonClient.open. CPU-only, no GPU."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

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


ndjson_client = _load("ndjson_client_ai7w1", "ndjson_client.py")


def wait_until(pred, timeout: float = 10.0, interval: float = 0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = pred()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not met before timeout")


class _Procs:
    def __init__(self):
        self.procs = []
        self.extra_pids = []

    def start(self, argv):
        p = subprocess.Popen(argv, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        return p

    def close(self):
        for pid in self.extra_pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                p.wait(10)
            except Exception:
                pass


def _run_script(path: pathlib.Path, body: str) -> pathlib.Path:
    path.write_text(body, encoding="utf-8")
    return path


class CrossBindAndReusePortCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = pathlib.Path(self.tmp.name)
        self.procs = _Procs()
        ai_core._PROC_OWNED_CACHE.clear()
        ai_core._PROC_START_CACHE.clear()

    def tearDown(self):
        self.procs.close()
        self.tmp.cleanup()
        ai_core._PROC_OWNED_CACHE.clear()

    def _ours_listener(self, port: int, reuse: bool = False):
        script = _run_script(self.t / "ours_listener.py", (
            "import socket,sys,time\n"
            "s=socket.socket(socket.AF_INET,socket.SOCK_STREAM)\n"
            "if len(sys.argv) > 2 and sys.argv[2] == 'reuse':\n"
            "    s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEPORT,1)\n"
            "s.bind(('127.0.0.1',int(sys.argv[1])))\n"
            "s.listen()\n"
            "time.sleep(60)\n"))
        argv = [sys.executable, "-I", "-B", str(script), str(port)]
        if reuse:
            argv.append("reuse")
        return self.procs.start(argv)

    def _foreign_v6_loopback(self, port: int):
        script = _run_script(self.t / "v6listener.py", (
            "import socket,sys,time\n"
            "s=socket.socket(socket.AF_INET6,socket.SOCK_STREAM)\n"
            "s.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)\n"
            "s.bind(('::1',int(sys.argv[1])))\n"
            "s.listen()\n"
            "time.sleep(60)\n"))
        return self.procs.start([sys.executable, "-I", "-B", str(script), str(port)])

    def _foreign_reuseport_v4(self, port: int):
        script = _run_script(self.t / "reuseport.py", (
            "import socket,sys,time\n"
            "s=socket.socket(socket.AF_INET,socket.SOCK_STREAM)\n"
            "s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEPORT,1)\n"
            "s.bind(('127.0.0.1',int(sys.argv[1])))\n"
            "s.listen()\n"
            "time.sleep(60)\n"))
        return self.procs.start([sys.executable, "-I", "-B", str(script), str(port)])

    def test_host_filter_includes_ipv4_mapped_tcp6_loopback(self):
        allow = ai_core._host_conflict_filter("127.0.0.1")
        self.assertTrue(allow(socket.AF_INET, "127.0.0.1"))
        self.assertTrue(allow(socket.AF_INET, "0.0.0.0"))
        self.assertTrue(allow(socket.AF_INET6, "::"))
        self.assertTrue(allow(socket.AF_INET6, "::ffff:127.0.0.1"))
        self.assertFalse(allow(socket.AF_INET6, "::1"))

    def test_host_scoped_cache_rejects_later_foreign_v6_loopback_listener(self):
        port = ai_core.free_port()
        ours = self._ours_listener(port)
        wait_until(lambda: len(ai_core.listening_inodes(port)) >= 1)
        pid = ours.pid
        try:
            # Cache both the host-scoped (exclusive) and the host=None (non-exclusive) proofs while we are alone.
            self.assertTrue(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))
            self.assertTrue(ai_core.port_owned_by_process_group(port, pid))
            self._foreign_v6_loopback(port)
            wait_until(lambda: len(ai_core.listening_inodes(port)) >= 2)
            # Cross-bind foreign listener on ::1 must reject host=None immediately, host=127.0.0.1 stays true.
            self.assertFalse(ai_core.port_owned_by_process_group(port, pid))
            self.assertTrue(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))
        finally:
            self.assertTrue(ours.poll() is None or ours.returncode is not None)

    def test_reuseport_uses_inode_diff_fast_path_and_rejects_later_joiner(self):
        port = ai_core.free_port()
        ours = self._ours_listener(port, reuse=True)
        wait_until(lambda: len(ai_core.listening_inodes(port)) >= 1)
        pid = ours.pid
        self.assertTrue(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))
        # Warm hits on a shared/reuseport proof must only diff listener inodes, never scan /proc/<pid>/fd.
        real_listdir = os.listdir
        fd_scans = []
        proc_scans = []

        def counting_listdir(path):
            if path == f"/proc/{pid}/fd":
                fd_scans.append(path)
            if path == "/proc":
                proc_scans.append(path)
            return real_listdir(path)

        with unittest.mock.patch.object(ai_core.os, "listdir", side_effect=counting_listdir):
            for _ in range(10):
                self.assertTrue(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))
        self.assertEqual(fd_scans, [], "warm SO_REUSEPORT cache hit scanned /proc/<pid>/fd")
        self.assertEqual(proc_scans, [], "warm SO_REUSEPORT cache hit scanned /proc")

        self._foreign_reuseport_v4(port)
        wait_until(lambda: len(ai_core.listening_inodes(port)) >= 2)
        self.assertFalse(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))


class PidReuseAndPgidHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = pathlib.Path(self.tmp.name)
        self.procs = _Procs()
        ai_core._PROC_OWNED_CACHE.clear()
        ai_core._PROC_START_CACHE.clear()

    def tearDown(self):
        self.procs.close()
        self.tmp.cleanup()
        ai_core._PROC_OWNED_CACHE.clear()

    def test_pid_reuse_same_dir_identity_changed_starttime_invalidates_cache(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        pid = os.getpid()
        try:
            self.assertTrue(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))
            old_start = ai_core._proc_start_time(pid)
            self.assertIsNotNone(old_start)
            st_before = os.stat(f"/proc/{pid}")
            cache_key = (port, pid, "127.0.0.1")
            self.assertIn(cache_key, ai_core._PROC_OWNED_CACHE)
            # Keep the old directory-stat cache entry with the exact same (st_ino, st_ctime_ns) to prove it is
            # never trusted for reuse, and change only the starttime field rendered by /proc/{pid}/stat.
            ai_core._PROC_START_CACHE[(pid, st_before.st_ino, st_before.st_ctime_ns)] = old_start
            stat_fd = ai_core._proc_stat_fd(pid)
            self.assertIsNotNone(stat_fd)
            real_pread = os.pread

            def fake_pread(fd, n, offset):
                data = real_pread(fd, n, offset)
                if fd == stat_fd and offset == 0:
                    close = data.rfind(b")")
                    fields = data[close + 2:].split(maxsplit=20)
                    fields[19] = str(old_start + 12345).encode()
                    data = data[:close + 2] + b" ".join(fields)
                return data

            real_listdir = os.listdir

            def reused_listdir(path):
                # The reused PID's process no longer holds the old socket fd.
                if path == f"/proc/{pid}/fd":
                    return []
                return real_listdir(path)

            with unittest.mock.patch.object(ai_core.os, "stat", return_value=st_before), \
                    unittest.mock.patch.object(ai_core.os, "pread", side_effect=fake_pread), \
                    unittest.mock.patch.object(ai_core.os, "listdir", side_effect=reused_listdir):
                self.assertFalse(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))
            self.assertNotIn(cache_key, ai_core._PROC_OWNED_CACHE)
        finally:
            srv.close()

    def test_setsid_detached_pgid_holder_invalidates_cache(self):
        port = ai_core.free_port()
        leaf_py = _run_script(self.t / "leaf.py", (
            "import os,socket,sys,time\n"
            "port=int(sys.argv[1]); pidfile=sys.argv[2]; trigger=sys.argv[3]; ready=sys.argv[4]\n"
            "s=socket.socket(socket.AF_INET,socket.SOCK_STREAM)\n"
            "s.bind(('127.0.0.1',port)); s.listen()\n"
            "open(pidfile,'w').write(str(os.getpid()))\n"
            "open(ready,'w').write('ready')\n"
            "while not os.path.exists(trigger): time.sleep(0.01)\n"
            "os.setsid()\n"
            "open(ready+'.setsid','w').write('done')\n"
            "time.sleep(60)\n"))
        mid_py = _run_script(self.t / "mid.py", (
            "import subprocess,sys\n"
            "leaf,port,pidfile,trigger,ready=sys.argv[1:]\n"
            "subprocess.Popen([sys.executable,'-I','-B',leaf,port,pidfile,trigger,ready])\n"))
        target_py = _run_script(self.t / "target.py", (
            "import subprocess,sys,time\n"
            "mid,leaf,port,pidfile,trigger,ready=sys.argv[1:]\n"
            "a=subprocess.Popen([sys.executable,'-I','-B',mid,leaf,port,pidfile,trigger,ready])\n"
            "a.wait()\n"
            "time.sleep(60)\n"))
        pidfile, trigger, ready = self.t / "leaf.pid", self.t / "go", self.t / "ready"
        target = self.procs.start([sys.executable, "-I", "-B", str(target_py), str(mid_py),
                                   str(leaf_py), str(port), str(pidfile), str(trigger), str(ready)])
        try:
            wait_until(lambda: ready.exists() and pidfile.exists())
            leaf_pid = int(pidfile.read_text())
            self.procs.extra_pids.append(leaf_pid)
            wait_until(lambda: len(ai_core.listening_inodes(port)) >= 1)
            self.assertEqual(os.getpgid(leaf_pid), target.pid)
            self.assertTrue(ai_core.port_owned_by_process_group(port, target.pid, host="127.0.0.1"))
            key = (port, target.pid, "127.0.0.1")
            self.assertIn(key, ai_core._PROC_OWNED_CACHE)
            trigger.write_text("go")
            wait_until(lambda: (ready.parent / (ready.name + ".setsid")).exists())
            self.assertNotEqual(os.getpgid(leaf_pid), target.pid)
            self.assertFalse(ai_core.port_owned_by_process_group(port, target.pid, host="127.0.0.1"))
            self.assertNotIn(key, ai_core._PROC_OWNED_CACHE)
        finally:
            trigger.write_text("go") if not trigger.exists() else None


class ProcStatFdConcurrencyTests(unittest.TestCase):
    def test_concurrent_stat_reads_and_eviction_never_double_close_or_close_foreign_fd(self):
        real_open, real_pre, real_close = os.open, os.pread, os.close
        pid = os.getpid()
        # Start from a clean fd table owned exclusively by this test.
        for fd in list(ai_core._PROC_STAT_FDS.values()):
            try:
                real_close(fd)
            except OSError:
                pass
        ai_core._PROC_STAT_FDS.clear()
        start = ai_core._proc_start_time(pid)
        self.assertIsNotNone(start)
        s1, s2 = socket.socketpair()
        inode = str(os.fstat(s1.fileno()).st_ino)
        holder = (pid, start, f"/proc/{pid}/fd/{s1.fileno()}", inode, False, 0)

        trail_lock = threading.Lock()
        owned: dict[int, int] = {}
        errors: list = []
        stats = {"opens": 0, "closes": 0, "preads": 0, "synthetic": 0}
        fail_counter = [0]

        def fake_open(path, flags, *args, **kwargs):
            # Synthetic PIDs all open the real self stat file; the returned FDs are genuine OS descriptors.
            target = "/proc/self/stat" if str(path).startswith("/proc/9") else path
            fd = real_open(target, flags, *args, **kwargs)
            with trail_lock:
                if owned.get(fd, 0):
                    errors.append(("double_alloc", fd))
                owned[fd] = 1
                stats["opens"] += 1
                if str(path).startswith("/proc/9"):
                    stats["synthetic"] += 1
            return fd

        def fake_close(fd):
            with trail_lock:
                if owned.get(fd, 0) != 1:
                    errors.append(("bad_close", fd, owned.get(fd, 0)))
                else:
                    owned[fd] = 0
                stats["closes"] += 1
            real_close(fd)

        def fake_pread(fd, n, offset):
            with trail_lock:
                fail_counter[0] += 1
                stats["preads"] += 1
                fail = (fail_counter[0] % 7 == 0)
            if fail:
                raise OSError("forced pread failure")
            return real_pre(fd, n, offset)

        # Drop the fd cached by the warmup _proc_start_time call so the patched tracker owns every fd used below.
        for fd in list(ai_core._PROC_STAT_FDS.values()):
            try:
                real_close(fd)
            except OSError:
                pass
        ai_core._PROC_STAT_FDS.clear()
        old_max = ai_core._PROC_STAT_FD_MAX
        ai_core._PROC_STAT_FD_MAX = 256
        failures = []

        def worker(worker_id):
            try:
                for i in range(500):
                    if i % 4 == 0:
                        ok = ai_core._holders_still_own((holder,), 0, 0)
                        if not isinstance(ok, bool):
                            failures.append("bad holder result")
                    # >300 synthetic PIDs per thread pool forces continuous eviction under contention.
                    fake_pid = 900000 + ((worker_id * 97 + i) % 380)
                    value = ai_core._proc_start_time(pid if i % 5 == 0 else fake_pid)
                    if value is not None and not isinstance(value, int):
                        failures.append("bad starttime")
            except Exception as exc:  # pragma: no cover
                failures.append(repr(exc))

        try:
            with unittest.mock.patch.object(ai_core.os, "open", side_effect=fake_open), \
                    unittest.mock.patch.object(ai_core.os, "close", side_effect=fake_close), \
                    unittest.mock.patch.object(ai_core.os, "pread", side_effect=fake_pread):
                threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(20)
                    self.assertFalse(t.is_alive(), "worker thread hung during proc-stat stress")
                with ai_core._proc_lock():
                    for cached_pid, fd in list(ai_core._PROC_STAT_FDS.items()):
                        ai_core._PROC_STAT_FDS.pop(cached_pid, None)
                        try:
                            ai_core.os.close(fd)
                        except OSError:
                            pass
        finally:
            ai_core._PROC_STAT_FD_MAX = old_max
            ai_core._PROC_STAT_FDS.clear()
            s1.close()
            s2.close()

        self.assertEqual(failures, [])
        self.assertEqual(errors, [], f"fd ownership violations: {errors[:5]}")
        self.assertEqual(stats["opens"], stats["closes"])
        self.assertGreater(stats["synthetic"], 300)
        self.assertGreater(stats["opens"], 300)
        self.assertEqual([fd for fd, count in owned.items() if count], [])


class StreamGuardAndSafeReqIdTests(unittest.TestCase):
    def test_safe_req_id_contract(self):
        fn = ai_core.safe_req_id
        self.assertIsNone(fn(True))
        self.assertIsNone(fn(False))
        self.assertIsNone(fn(None))
        self.assertIsNone(fn([1, 2]))
        self.assertIsNone(fn({"id": 1}))
        self.assertIsNone(fn(3.5))
        self.assertEqual(fn(0), 0)
        self.assertEqual(fn(17), 17)
        self.assertEqual(fn(-1), -1)
        self.assertEqual(fn("abc"), "abc")
        self.assertEqual(fn("x" * 100), "x" * 64)

    def test_guard_done_stops_watcher_thread_quickly_even_far_deadline(self):
        for label, cancel in (("callback", ai_core.CancelGate().event), ("plain", threading.Event()),
                              ("none", None)):
            with self.subTest(cancel=label):
                class FakeSock:
                    def shutdown(self, how):
                        pass
                before = {t.ident for t in threading.enumerate()}
                done = ai_core.stream_guard(FakeSock(), cancel, time.monotonic() + 180.0)
                t0 = time.monotonic()
                done.set()
                end = t0 + 0.05
                lingering = []
                while time.monotonic() < end:
                    lingering = [t for t in threading.enumerate() if t.ident not in before]
                    if not lingering:
                        break
                    time.sleep(0.002)
                elapsed = time.monotonic() - t0
                self.assertEqual(lingering, [], f"{label}: watcher thread still alive after done.set()")
                if STRICT_TIMING:
                    self.assertLess(elapsed, 0.05, f"{label}: watcher thread exit took {elapsed * 1000:.1f} ms")

    def test_cancel_set_and_pre_set_cancel_abort_under_50ms(self):
        for label, gate_mode in (("callback", True), ("plain", False)):
            for pre_set in (False, True):
                with self.subTest(mode=label, pre_set=pre_set):
                    a, b = socket.socketpair()
                    try:
                        if gate_mode:
                            cancel = ai_core.CancelGate().event
                        else:
                            cancel = threading.Event()
                        if pre_set:
                            cancel.set()
                        done = ai_core.stream_guard(a, cancel, time.monotonic() + 180.0)
                        t0 = time.monotonic()
                        if not pre_set:
                            cancel.set()
                        a.settimeout(1.0)
                        try:
                            data = a.recv(16)
                        except OSError:
                            data = b""
                        elapsed = time.monotonic() - t0
                        done.set()
                    finally:
                        a.close()
                        b.close()
                    self.assertEqual(data, b"")
                    self.assertLess(elapsed, 0.8, f"{label}/{pre_set}: abort took {elapsed * 1000:.1f} ms")
                    if STRICT_TIMING:
                        self.assertLess(elapsed, 0.05, f"{label}/{pre_set}: abort took {elapsed * 1000:.1f} ms")


class NdjsonEmptyEofRetryTests(unittest.TestCase):
    class _Sock:
        def __init__(self, chunks):
            self.chunks = list(chunks)
            self.closed = False

        def recv(self, _n):
            return self.chunks.pop(0) if self.chunks else b""

        def close(self):
            self.closed = True

    def test_empty_eof_retries_once_then_streams_without_duplicates(self):
        eof_sock = self._Sock([b""])
        ok_sock = self._Sock([b'{"type":"delta","delta":"hi"}\n', b'{"ok":true}\n'])
        calls = []

        def connect():
            calls.append(1)
            return eof_sock if len(calls) == 1 else ok_sock

        out = io.StringIO()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            client.open(connect, 7, "done", {"ok": False, "error": "eof"}, 5.0, retry_empty_eof=True)
            self.assertEqual(len(calls), 1)
            self.assertIn(eof_sock, client._streams)
            client._pump(eof_sock)                      # EOF before any byte -> one reconnect
            self.assertEqual(len(calls), 2)
            self.assertTrue(eof_sock.closed)
            self.assertEqual(len(client._streams), 1)
            self.assertIn(ok_sock, client._streams)
            client._pump(ok_sock)                       # delta line forwarded once
            self.assertIn(ok_sock, client._streams)
            client._pump(ok_sock)                       # final line -> exactly one done
        lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        deltas = [line for line in lines if line.get("type") == "delta"]
        dones = [line for line in lines if line.get("type") == "done"]
        self.assertEqual(len(deltas), 1)
        self.assertEqual((deltas[0]["id"], deltas[0]["delta"]), (7, "hi"))
        self.assertEqual(len(dones), 1)
        self.assertEqual((dones[0]["id"], dones[0]["ok"]), (7, True))
        self.assertEqual(len(lines), 2)
        self.assertTrue(ok_sock.closed)

    def test_second_empty_eof_finishes_once_without_more_retries(self):
        first, second = self._Sock([b""]), self._Sock([b""])
        calls = []

        def connect():
            calls.append(1)
            return first if len(calls) == 1 else second

        out = io.StringIO()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            client.open(connect, 9, "done", {"ok": False, "error": "eof"}, 5.0, retry_empty_eof=True)
            client._pump(first)
            self.assertEqual(len(calls), 2)
            client._pump(second)
        lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["type"], lines[0]["id"], lines[0]["error"]), ("done", 9, "eof"))
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
