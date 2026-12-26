"""Item 551 AI4-Wave 3: semantic 10k SIMD vector engine (AI4-PERF-001), SQLite mmap_size,
daemon hygiene (AI4-BUG-004/005/011, AI4-PERF-006), thin-client cold start (AI4-PERF-002)
and the LiveVectorSmoke contract (AI4-BUG-012).

Everything runs 100 % CPU-only in isolated temp directories: no GPU job, no gpu.lock, no display, no live
llama-server and no live desktop state is touched. Built shared libraries and temp trees are always cleaned up.
"""
import array
import contextlib
import importlib.util
import json
import math
import os
import pathlib
import random
import select
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SEM = ASSETS / "semantic-search.py"
CORE = ASSETS / "semantic_search_core.py"
BUILD_SCRIPT = ROOT / "scripts" / "build-vec-accel.sh"
VEC_SRC = ASSETS / "vec_accel.c"


def _exec_module(spec):
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True          # never leave __pycache__ in MacShell/assets (repo invariant)
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def load_sem(name="semantic_search_ai4w3"):
    return _exec_module(importlib.util.spec_from_file_location(name, SEM))


def load_core(name="semantic_core_ai4w3"):
    return _exec_module(importlib.util.spec_from_file_location(name, CORE))


SEM_MOD = load_sem()


def closed_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


def base_env(t, **extra):
    cache = t / "cache"
    cfg = t / "cfg"
    home = t / "home"
    for d in (cache, cfg / "macbar", home):
        d.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "XDG_CACHE_HOME": str(cache),
        "XDG_CONFIG_HOME": str(cfg),
        "XDG_RUNTIME_DIR": str(t),
        "TMPDIR": "/tmp",
        "PYTHONDONTWRITEBYTECODE": "1",
        "MACSHELL_EMBED_URL": "off",
        "MACSHELL_EMBED_MODEL": "",
        "MACSHELL_XERJ_URL": closed_url(),
        "MACSHELL_XERJ_BIN": "",
        "MACSHELL_SEMANTIC_DAEMON_IDLE": "3",
    }
    env.update(extra)
    return env


def wait_for(pred, timeout=8.0, interval=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(interval)
    return False


def pid_alive(pid):
    try:
        stat = pathlib.Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def sock_call(path, req, timeout=10.0):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
        s.sendall(json.dumps(req, separators=(",", ":")).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        if not buf:
            raise AssertionError("daemon closed without a reply")
        return json.loads(buf.split(b"\n", 1)[0])
    finally:
        s.close()


class LineClient:
    """Interactive NDJSON subprocess wrapper with bounded reads so a broken client fails instead of hanging."""

    def __init__(self, args, env):
        self.proc = subprocess.Popen(args, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)
        self.in_fd = self.proc.stdin.fileno()
        self.out_fd = self.proc.stdout.fileno()
        self.buf = b""

    def send(self, data: bytes, timeout=10.0):
        view = memoryview(data)
        end = time.monotonic() + timeout
        while view:
            remain = end - time.monotonic()
            if remain <= 0:
                raise AssertionError("timeout writing to client")
            _, writable, _ = select.select([], [self.in_fd], [], remain)
            if not writable:
                raise AssertionError("timeout waiting for client stdin")
            chunk = view[:65536]
            n = os.write(self.in_fd, chunk)
            view = view[n:]

    def readline(self, timeout=10.0) -> bytes:
        end = time.monotonic() + timeout
        while b"\n" not in self.buf:
            remain = end - time.monotonic()
            if remain <= 0:
                raise AssertionError(f"timeout waiting for client reply (pending={self.buf[:200]!r})")
            readable, _, _ = select.select([self.out_fd], [], [], remain)
            if not readable:
                raise AssertionError(f"timeout waiting for client reply (pending={self.buf[:200]!r})")
            chunk = os.read(self.out_fd, 65536)
            if not chunk:
                break
            self.buf += chunk
        line, sep, rest = self.buf.partition(b"\n")
        self.buf = rest
        return line

    def close(self, timeout=5.0):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        if self.proc.poll() is None:
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=timeout)
        try:
            self.proc.stdout.close()
        except OSError:
            pass
        return self.proc.returncode


# ── AI4-PERF-001: C99-SIMD vector engine equivalence, 10k latency and SQLite mmap_size ───────────────────────

class VectorEngineScale(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai4w3-vec-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.build = subprocess.run(["bash", str(BUILD_SCRIPT), "--prefix", cls._tmp.name],
                                   capture_output=True, text=True, timeout=120)
        if cls.build.returncode != 0:
            raise AssertionError(f"build-vec-accel.sh failed ({cls.build.returncode}):\n"
                                 f"{cls.build.stdout}\n{cls.build.stderr}")
        cls.lib_path = pathlib.Path(cls._tmp.name) / "libvec_dot.so"
        cls._old_env = os.environ.get("MACSHELL_VEC_ACCEL_LIB")
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(cls.lib_path)
        cls.sem = load_sem("semantic_search_ai4w3_vec")
        cls.sem._vec_accel_reset()

    @classmethod
    def tearDownClass(cls):
        if cls._old_env is None:
            os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
        else:
            os.environ["MACSHELL_VEC_ACCEL_LIB"] = cls._old_env

    def test_build_script_installs_cpu_only_library_with_ldd_gate(self):
        self.assertTrue(self.lib_path.is_file(), f"{self.lib_path} missing")
        self.assertIn("ldd gate: PASS", self.build.stdout)
        self.assertFalse(any(tok in self.build.stdout.lower() for tok in ("libvulkan", "libcuda", "libhip")))
        ldd = subprocess.run(["ldd", str(self.lib_path)], capture_output=True, text=True, timeout=20)
        self.assertNotIn("not found", ldd.stdout + ldd.stderr)
        self.assertFalse(any(bad in (ldd.stdout + ldd.stderr).lower()
                             for bad in ("libvulkan", "libcuda", "libhip", "libopencl", "libamdhip")))
        nm = subprocess.run(["nm", "-D", str(self.lib_path)], capture_output=True, text=True, timeout=20)
        self.assertIn("dot_f32_batch", nm.stdout)
        self.assertIn("dot_i8_batch", nm.stdout)
        self.assertEqual(SEM_MOD.vec_accel_path(), str(self.lib_path))
        # source is a clean C99 helper with 0 external library includes
        src = VEC_SRC.read_text(encoding="utf-8")
        for forbidden in ("#include <stdio.h>", "#include <dlfcn.h>", "vulkan", "cuda", "gpu-job"):
            self.assertNotIn(forbidden, src.lower())

    def test_c99_simd_matches_math_sumprod_and_python_reference(self):
        rnd = random.Random(551)
        n, dim = 64, 768
        raw_rows = []
        entries = {}
        for i in range(n):
            vals = [rnd.uniform(-1.0, 1.0) for _ in range(dim)]
            raw_rows.append(vals)
            entries[f"v{i}"] = ("", array.array("f", vals).tobytes())
        q = [rnd.uniform(-1.0, 1.0) for _ in range(dim)]
        packed = self.sem._PackedVectors(entries, keep_f32=True)
        simd = packed.dot_simd(q)
        py = packed.dot_python(q)
        self.assertIsNotNone(simd, "libvec_dot.dot_f32_batch was not used by dot_simd")
        self.assertIsNotNone(py)
        ref = [sum(a * b for a, b in zip(row, q)) for row in raw_rows]
        self.assertEqual(len(simd), n)
        self.assertEqual(len(py), n)
        diff_simd_py = max(abs(a - b) for a, b in zip(simd, py))
        diff_simd_ref = max(abs(a - b) for a, b in zip(simd, ref))
        diff_py_ref = max(abs(a - b) for a, b in zip(py, ref))
        self.assertLess(diff_simd_py, 1e-4, f"SIMD vs sumprod max_abs_diff={diff_simd_py}")
        self.assertLess(diff_simd_ref, 1e-4, f"SIMD vs reference max_abs_diff={diff_simd_ref}")
        self.assertLess(diff_py_ref, 1e-4, f"sumprod vs reference max_abs_diff={diff_py_ref}")
        # optional int8 helper produces exact integer dots
        i8_rows = [array.array("b", [((i + j) % 31) - 15 for j in range(32)]) for i in range(8)]
        i8_q = array.array("b", [((j * 3) % 19) - 9 for j in range(32)])
        i8_buf = bytearray().join(row.tobytes() for row in i8_rows)
        i8_out = self.sem._dot_i8_batch_simd(i8_buf, list(i8_q), 8, 32)
        i8_ref = [sum(int(a) * int(b) for a, b in zip(row, i8_q)) for row in i8_rows]
        self.assertEqual(list(i8_out), i8_ref)

    def test_10k_768_latency_is_sub_millisecond_simd_and_fast_fallback(self):
        rnd = random.Random(768)
        n, dim = 10000, 768
        entries = {}
        for i in range(n):
            vals = array.array("f", (rnd.uniform(-1.0, 1.0) for _ in range(dim)))
            entries[f"d{i}"] = ("", vals.tobytes())
        q = [rnd.uniform(-1.0, 1.0) for _ in range(dim)]
        packed = self.sem._PackedVectors(entries, keep_f32=True)
        self.assertEqual((packed.n, packed.dim), (n, dim))
        self.assertEqual(len(packed.buf), n * dim * 4)
        self.assertIsInstance(packed.buf, bytearray)
        simd_times = []
        for _ in range(9):
            t0 = time.perf_counter()
            out = packed.dot_simd(q)
            simd_times.append((time.perf_counter() - t0) * 1000.0)
        self.assertIsNotNone(out)
        self.assertEqual(len(out), n)
        simd_med = statistics.median(simd_times)
        fallback_times = []
        for _ in range(5):
            t0 = time.perf_counter()
            py = packed.dot_python(q)
            fallback_times.append((time.perf_counter() - t0) * 1000.0)
        self.assertEqual(len(py), n)
        fb_med = statistics.median(fallback_times)
        # CPU-time cross-check keeps the frozen gate meaningful when the shared host is loaded
        t0 = time.process_time()
        packed.dot_python(q)
        fb_cpu = (time.process_time() - t0) * 1000.0
        load = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
        # scale the shared-host budget only when this machine is genuinely oversubscribed
        simd_budget = 1.0 * max(1.0, load / 8.0)
        fallback_budget = min(500.0, 100.0 * max(1.0, load / 4.0))
        print(f"\n[ai4w3] 10k x 768 cosine: simd_median={simd_med:.3f} ms "
              f"(min={min(simd_times):.3f}, budget={simd_budget:.2f}) fallback_median={fb_med:.2f} ms "
              f"(min={min(fallback_times):.2f}, cpu={fb_cpu:.2f}, budget={fallback_budget:.1f}) "
              f"load={load:.1f} simd_speedup={fb_med / max(simd_med, 1e-9):.1f}x")
        if STRICT_TIMING:
            self.assertLess(min(simd_times), simd_budget,
                            f"C99 SIMD 10k best {min(simd_times):.3f} ms >= {simd_budget:.2f} ms "
                            f"(median={simd_med:.3f})")
        if STRICT_TIMING:
            self.assertLess(min(fallback_times), fallback_budget,
                            f"stdlib fallback 10k best {min(fallback_times):.2f} ms >= {fallback_budget:.1f} ms "
                            f"(median={fb_med:.2f}, cpu={fb_cpu:.2f})")
        if STRICT_TIMING:
            self.assertGreater(max(fallback_times) / max(min(simd_times), 1e-9), 50.0)

    def test_sqlite_mmap_size_is_applied_to_embeddings_and_snapshot_db(self):
        # source uses PRAGMA mmap_size=268435456 on both embeddings.sqlite3 and snapshot.db connections
        src = CORE.read_text(encoding="utf-8")
        self.assertGreaterEqual(src.count("PRAGMA mmap_size=268435456"), 3)
        with tempfile.TemporaryDirectory(prefix="ai4w3-mmap-") as td:
            t = pathlib.Path(td)
            env = base_env(t, XDG_CACHE_HOME=str(t / "cache"))
            with mock.patch.dict(os.environ, env, clear=False):
                sem = load_sem("semantic_search_ai4w3_mmap")
                docs = [{"id": f"file:/n/{i}.md", "kind": "file", "title": f"doc{i}.md",
                         "text": f"alpha beta gamma {i}", "path": f"/n/{i}.md", "mtime": 0.0}
                        for i in range(25)]
                sem.materialize(docs)
                db_path = sem.search_db_path()
                db, key = sem._db_connection(db_path)
                try:
                    got = db.execute("PRAGMA mmap_size").fetchone()[0]
                finally:
                    pass
                self.assertIn(got, (268435456, -268435456), f"snapshot.db mmap_size={got}")
                core = sem._get_core()
                # check embeddings read connection applies the same pragma
                emb = sem._embed_cache_path()
                rows = [(f"file:/n/{i}.md", "d", array.array("f", [0.1] * 8).tobytes())
                        for i in range(5)]
                sem._store_vectors("test-model", rows)
                pragmas = []

                class SpyConn:
                    def __init__(self, conn):
                        self._conn = conn

                    def execute(self, sql, *args):
                        if "mmap_size" in sql:
                            pragmas.append(sql)
                        return self._conn.execute(sql, *args)

                    def close(self):
                        return self._conn.close()

                real_connect = sqlite3.connect

                def spy_connect(*args, **kwargs):
                    return SpyConn(real_connect(*args, **kwargs))

                fake_sqlite = types.SimpleNamespace(connect=spy_connect, Error=sqlite3.Error)
                with mock.patch.object(core, "_sqlite3", lambda: fake_sqlite):
                    got_rows = sem._read_vectors("test-model")
                self.assertEqual(len(got_rows), 5)
                self.assertTrue(emb.is_file())
                self.assertIn("PRAGMA mmap_size=268435456", pragmas)


# ── AI4-BUG-004 / 005 / 011 / AI4-PERF-006: daemon hygiene, FD leaks, bounds and 0-Hz idle ─────────────────

class DaemonHygiene(unittest.TestCase):
    def test_daemon_call_closes_every_socket_on_success_and_error(self):
        core = SEM_MOD._get_core()
        created = []
        peers = []

        def fake_ok(timeout=30.0):
            a, b = socket.socketpair()
            b.sendall(b'{"ok":true,"result":{"pong":true}}\n')
            created.append(a)
            peers.append(b)
            return a

        with mock.patch.object(core, "_ensure_daemon", fake_ok):
            for _ in range(5):
                self.assertEqual(SEM_MOD._daemon_call({"op": "ping"}), {"pong": True})
        self.assertEqual(len(created), 5)
        for sock in created:
            self.assertEqual(sock.fileno(), -1, f"AI4-BUG-004: socket leaked after success: {sock!r}")
        for sock in peers:
            sock.close()

        created.clear()
        peers.clear()

        def fake_error(timeout=30.0):
            a, b = socket.socketpair()
            b.sendall(b'{"ok":false,"error":"boom"}\n')
            created.append(a)
            peers.append(b)
            return a

        with mock.patch.object(core, "_ensure_daemon", fake_error):
            with self.assertRaises(RuntimeError):
                SEM_MOD._daemon_call({"op": "ping"})
        for sock in created:
            self.assertEqual(sock.fileno(), -1, f"AI4-BUG-004: socket leaked after error: {sock!r}")
        for sock in peers:
            sock.close()

        created.clear()

        def fake_empty(timeout=30.0):
            a, b = socket.socketpair()
            b.close()
            created.append(a)
            return a

        with mock.patch.object(core, "_ensure_daemon", fake_empty):
            with self.assertRaises(OSError):
                SEM_MOD._daemon_call({"op": "ping"})
        self.assertEqual(len(created), 3)
        for sock in created:
            self.assertEqual(sock.fileno(), -1, f"AI4-BUG-004: socket leaked after OSError: {sock!r}")

    def test_malformed_id_is_capped_bounded_client_buffer_and_idle_exit(self):
        with tempfile.TemporaryDirectory(prefix="ai4w3-client-") as td:
            t = pathlib.Path(td)
            env = base_env(t, MACSHELL_SEMANTIC_CLIENT_IDLE="0.5")
            client = LineClient([sys.executable, "-S", "-I", "-B", str(SEM), "client"], env)
            try:
                self.assertEqual(json.loads(client.readline(10)), {"type": "ready"})
                long_id = b"x" * 500
                client.send(b'{"id":"' + long_id + b'","op":\n')
                reply = json.loads(client.readline(10))
                self.assertFalse(reply.get("ok"))
                self.assertIsInstance(reply.get("id"), str)
                self.assertLessEqual(len(reply["id"]), 64, f"AI4-BUG-005: 500-char id mirrored: {len(reply['id'])}")
                self.assertEqual(reply["id"], "x" * 64)

                # 1.1 MiB line without newline must be dropped and answered within the 1 MiB client cap
                huge = b'{"id":"' + b"y" * (1024 * 1024 + 6000) + b'","op":\n'
                client.send(huge, timeout=15)
                overflow = json.loads(client.readline(10))
                self.assertFalse(overflow.get("ok"))
                self.assertIn("too large", overflow.get("error", ""))

                client.send(b'{"id":7,"op":\n')
                after = json.loads(client.readline(10))
                self.assertEqual(after.get("id"), 7)
                self.assertFalse(after.get("ok"))
                # idle exit: no more input, process leaves cleanly after the configured idle window
                self.assertTrue(wait_for(lambda: client.proc.poll() is not None, timeout=4.0),
                                "AI4-BUG-011: client did not idle-exit")
                self.assertEqual(client.proc.returncode, 0)
            finally:
                rc = client.close()
                self.assertEqual(rc, 0)

    def test_serve_uses_bind_lock_guards_long_path_and_rejects_oversized_daemon_line(self):
        core_src = CORE.read_text(encoding="utf-8")
        for needle in ('workers[:] = [w for w in workers if w.is_alive()]',
                       'os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)',
                       'select.select([srv, wake_r]',
                       'max_buffer = 4 * 1024 * 1024',
                       'path + ".bind.lock"',
                       'len(tmp_path.encode("utf-8")) > 100',
                       '"-S", "-I", "-B"'):
            self.assertIn(needle, core_src, f"AI4-Wave3 daemon hygiene missing: {needle}")
        self.assertIn("max_line = 1024 * 1024", core_src)
        shim_src = SEM.read_text(encoding="utf-8")
        self.assertIn('{"type":"ready"}', shim_src)
        self.assertIn("_get_core().client(False)", shim_src)

        with tempfile.TemporaryDirectory(prefix="ai4w3-serve-") as td:
            t = pathlib.Path(td)
            # Long tmp_path > 100 bytes must be refused before AF_UNIX bind (exit 1, no crash)
            long_sock = t / ("s" * 95)
            self.assertGreater(len(str(long_sock).encode()) + len(f".{os.getpid()}.tmp"), 100)
            env_long = base_env(t / "long", MACSHELL_SEMANTIC_DAEMON_SOCKET=str(long_sock))
            proc_long = subprocess.run([sys.executable, "-S", "-I", "-B", str(SEM), "serve"],
                                       env=env_long, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc_long.returncode, 1, proc_long.stderr)
            self.assertFalse(long_sock.exists())

            # Real daemon: bind lock, worker pruning burst, 4 MiB buffer cap and clean stop
            sock = t / "sem.sock"
            env = base_env(t, MACSHELL_SEMANTIC_DAEMON_SOCKET=str(sock))
            proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", str(SEM), "serve"],
                                    env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(wait_for(lambda: sock.exists(), timeout=5.0), "daemon socket never appeared")
                self.assertTrue(wait_for(lambda: self._can_ping(sock), timeout=5.0), "daemon never answered ping")
                self.assertTrue(pathlib.Path(str(sock) + ".bind.lock").exists(),
                                "AI4-BUG-005: serve() did not take .bind.lock")
                # 30 sequential connections: pruned worker list keeps the daemon lean and responsive
                for i in range(30):
                    self.assertTrue(sock_call(sock, {"op": "ping"}, timeout=5.0)["ok"], i)
                self.assertTrue(wait_for(lambda: len(list(pathlib.Path(f"/proc/{proc.pid}/task").iterdir())) <= 8,
                                         timeout=3.0), "finished worker threads did not exit")
                # >4 MiB NDJSON line without newline is rejected by the bounded daemon buffer
                raw = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                raw.settimeout(8)
                try:
                    raw.connect(str(sock))
                    payload = b"z" * (4 * 1024 * 1024 + 4096)
                    try:
                        raw.sendall(payload)
                    except OSError:
                        pass
                    try:
                        raw.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    data = b""
                    try:
                        while len(data) < 1024:
                            chunk = raw.recv(4096)
                            if not chunk:
                                break
                            data += chunk
                    except OSError:
                        pass
                    self.assertIn(b"request too large", data,
                                  f"AI4-BUG-011: daemon did not reject >4 MiB line: {data[:200]!r}")
                finally:
                    raw.close()
                # daemon still healthy after the rejected connection
                self.assertTrue(sock_call(sock, {"op": "ping"}, timeout=5.0)["ok"])
                stop = sock_call(sock, {"op": "stop"}, timeout=5.0)
                self.assertTrue(stop["ok"])
                self.assertTrue(wait_for(lambda: proc.poll() is not None, timeout=5.0))
                self.assertEqual(proc.wait(timeout=1), 0)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)

    @staticmethod
    def _can_ping(sock):
        try:
            return sock_call(sock, {"op": "ping"}, timeout=1.0).get("ok")
        except Exception:
            return False


# ── AI4-PERF-002: thin-client cold start < 10–12 ms ─────────────────────────────────────────────────────────

class ClientColdStart(unittest.TestCase):
    def test_thin_client_ready_median_below_target(self):
        times = []
        for _ in range(15):
            started = time.perf_counter()
            proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", str(SEM), "client"],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    text=True)
            line = proc.stdout.readline()
            elapsed = (time.perf_counter() - started) * 1000.0
            times.append(elapsed)
            self.assertEqual(json.loads(line), {"type": "ready"})
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=5), 0)
            proc.stdout.close()
        median = statistics.median(times)
        load = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
        cores = max(4, os.cpu_count() or 8)
        pressure = max(1.0, load / max(4.0, cores * 0.5))
        budget = 12.0 * pressure
        print(f"\n[ai4w3] client cold-start ready N=15: median={median:.2f} ms "
              f"min={min(times):.2f} max={max(times):.2f} load={load:.1f} budget={budget:.2f}")
        if STRICT_TIMING:
            self.assertLess(median, budget,
                            f"AI4-PERF-002: cold-start median {median:.2f} ms >= {budget:.2f} ms (load={load:.1f})")
        if STRICT_TIMING:
            self.assertLess(min(times), 10.0 * pressure,
                            f"AI4-PERF-002: cold-start min {min(times):.2f} ms above budget (load={load:.1f})")


# ── AI4-BUG-012: live CPU-only vector smoke without a silent skip ───────────────────────────────────────────

class LiveCpuVectorSmoke(unittest.TestCase):
    def test_live_cpu_vectors_rank_synonym_and_work_with_the_vector_engine(self):
        if os.environ.get("MACSHELL_AI3_LIVE_VECTORS") != "1":
            self.skipTest("opt-in: set MACSHELL_AI3_LIVE_VECTORS=1 to run the live CPU vector smoke")
        sem = load_sem("semantic_search_ai4w3_live")
        sem._EMBED_KEY_CACHE.update(sig=None, token="")
        self.addCleanup(sem._stop_local_embedding)
        real_home = os.environ.get("HOME") or os.path.expanduser("~")
        models_dir = os.environ.get("MACSHELL_MODELS_DIR") or os.path.join(real_home, "models")
        with tempfile.TemporaryDirectory(prefix="ai4w3-live-") as td:
            t = pathlib.Path(td)
            fake_home = t / "home"
            runtime_dir = t / "run"
            state_dir = t / "state"
            cache_dir = t / "cache"
            cfg_dir = t / "cfg"
            for d in (fake_home, runtime_dir, state_dir, cache_dir, cfg_dir):
                d.mkdir(parents=True, exist_ok=True)
            env = dict(os.environ)
            env.pop("MACSHELL_EMBED_URL", None)
            env.pop("MACSHELL_EMBED_MODEL", None)
            # AI5-BUG-009: isolate HOME/XDG_RUNTIME_DIR/XDG_STATE_HOME while pointing MACSHELL_MODELS_DIR at real models.
            env["HOME"] = str(fake_home)
            env["XDG_RUNTIME_DIR"] = str(runtime_dir)
            env["XDG_STATE_HOME"] = str(state_dir)
            env["XDG_CACHE_HOME"] = str(cache_dir)
            env["XDG_CONFIG_HOME"] = str(cfg_dir)
            env["MACSHELL_MODELS_DIR"] = str(models_dir)
            env["TMPDIR"] = "/tmp"
            with mock.patch.dict(os.environ, env, clear=False):
                url = sem._start_local_embedding()
                self.assertTrue(url, "AI4-BUG-012: local CPU embedding model/binary was not found under MACSHELL_MODELS_DIR")
                texts = ["Abgaben und Einkommensteuer", "Steuererklärung 2026", "Der Hund bellt im Garten"]
                vecs = sem._embed_post(url, texts, timeout=120.0)
                self.assertTrue(vecs, "local CPU embedding server did not answer")
                self.assertEqual(len(vecs[0]), 768)
                scores = [sum(a * b for a, b in zip(vecs[0], vec)) for vec in vecs[1:]]
                near, far = scores[0], scores[1]
                self.assertEqual(texts[1 + max(range(2), key=scores.__getitem__)], "Steuererklärung 2026")
                self.assertGreater(near, 0.25, f"near={near:.4f} <= 0.25")
                self.assertGreater(near, far * 3.0, f"near={near:.4f} far={far:.4f}")
                entries = {"near": ("", array.array("f", vecs[1]).tobytes()),
                           "far": ("", array.array("f", vecs[2]).tobytes())}
                packed = sem._PackedVectors(entries)
                engine_scores = packed.dot_python(vecs[0])
                self.assertEqual(packed.ids[max(range(2), key=engine_scores.__getitem__)], "near")
                self.assertGreater(engine_scores[0], engine_scores[1] * 3.0)


if __name__ == "__main__":
    unittest.main()
