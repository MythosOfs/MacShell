"""Digest-diff incremental snapshot.db, pre-quantized Int8 cold load, steady-state _embed_search and
lock-free daemon signalling."""
import array
import importlib.util
import inspect
import json
import os
import pathlib
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock as mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
SEM = ROOT / "MacShell" / "assets" / "semantic-search.py"
CORE = ROOT / "MacShell" / "assets" / "semantic_search_core.py"


def _load_sem(name):
    spec = importlib.util.spec_from_file_location(name, SEM)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def _base_env(t: pathlib.Path, **extra) -> dict:
    for d in (t / "cache", t / "cfg" / "macbar", t / "home", t / "run", t / "tmp"):
        d.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(t / "home"),
        "XDG_CACHE_HOME": str(t / "cache"),
        "XDG_CONFIG_HOME": str(t / "cfg"),
        "XDG_RUNTIME_DIR": str(t / "run"),
        "TMPDIR": str(t / "tmp"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "MACSHELL_EMBED_URL": "off",
        "MACSHELL_EMBED_MODEL": "",
        "MACSHELL_XERJ_URL": "http://127.0.0.1:1",
        "MACSHELL_XERJ_BIN": "",
        "MACSHELL_SEMANTIC_DOCS_MIRROR": "0",
    }
    env.update(extra)
    return env


def _socket_path_for(env):
    """The socket path the daemon will bind for this environment (long-path fallback included)."""
    core = _load_sem("ai9w2_sockpath")
    with mock.patch.dict(os.environ, env, clear=False):
        return core._daemon_socket_path()


def _docs(n: int, body: str = "routine archive entry alpha beta gamma") -> list[dict]:
    return [{"id": f"file:/bench/{i}.md", "kind": "file", "title": f"note_{i}.md",
             "text": f"{body} {i} " + "x" * 96, "path": f"/bench/{i}.md", "mtime": float(i)}
            for i in range(n)]


class DigestIncrementalDb(unittest.TestCase):
    N = 1500

    def test_one_doc_update_is_under_25ms_and_recomputes_a_single_bigram_index(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-inc-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai9w2_incremental")
                core = sem._get_core()
                docs = _docs(self.N)
                first = core.materialize(docs, force=True)
                self.assertEqual(first["changed"], self.N)
                db_path = core.search_db_path()
                inode_before = os.lstat(db_path).st_ino
                db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                try:
                    columns = {row[1] for row in db.execute("PRAGMA table_info(docs)")}
                    self.assertIn("digest", columns, "snapshot.db must carry the per-doc digest column")
                    digests = dict(db.execute("SELECT id, digest FROM docs"))
                finally:
                    db.close()
                self.assertEqual(len(digests), self.N)
                self.assertEqual(digests["file:/bench/731.md"], core._digest(core._doc_content(docs[731])))

                bigram_calls = []
                real_bigram = core._bigram_tokens

                def counting_bigram(hay):
                    bigram_calls.append(hay)
                    return real_bigram(hay)

                samples = []
                with mock.patch.object(core, "_bigram_tokens", side_effect=counting_bigram):
                    for step in range(4):
                        docs[731] = dict(docs[731], text=f"brand new zanzibar quokka token {step}")
                        started = time.perf_counter()
                        result = core.materialize(docs)
                        samples.append((time.perf_counter() - started) * 1000.0)
                        self.assertEqual(result["changed"], 1)
                self.assertEqual(len(bigram_calls), 4,
                                 "only the changed document may be re-tokenised, not all 1500 rows")
                if STRICT_TIMING:
                    self.assertLess(min(samples), 25.0,
                                    f"1-doc incremental update of {self.N} docs took {min(samples):.2f} ms "
                                    f"(samples {[round(s, 2) for s in samples]})")
                self.assertEqual(os.lstat(db_path).st_ino, inode_before,
                                 "an incremental update must not rebuild snapshot.db")
                self.assertEqual(len(sem.fallback_search("zanzibar")), 1)
                print(f"\n[ai9w2] 1-doc incremental update @{self.N} docs: min={min(samples):.2f} ms "
                      f"samples={[round(s, 2) for s in samples]}")


class Int8SidecarColdLoad(unittest.TestCase):
    N = 900
    DIM = 64
    KEY = "i8-model"

    def _rows(self):
        rows = []
        for i in range(self.N):
            vec = [0.0] * self.DIM
            vec[i % self.DIM] = 1.0
            vec[(i * 7 + 3) % self.DIM] += 0.25
            norm = sum(x * x for x in vec) ** 0.5
            rows.append((f"doc:{i}", f"dg{i}", array.array("f", [x / norm for x in vec]).tobytes()))
        return rows

    def test_pre_quantized_sidecar_is_bit_identical_and_loads_without_requantizing(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-i8-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai9w2_i8")
                core = sem._get_core()
                scalar = {"quantize_f32_to_i8_batch": None, "dot_i8_batch": None, "dot_i8_scaled_topk": None,
                          "dot_i8_scaled_batch": None, "dot_f32_batch": None}
                with mock.patch.object(core, "_vec_accel", return_value=scalar):
                    rows = self._rows()
                    core._packed_vectors(self.KEY)      # the daemon warms the matrix before it stores vectors
                    core._store_vectors(self.KEY, rows)
                    sidecar = core._i8_sidecar_path()
                    self.assertTrue(sidecar.is_file(), "embedding store must maintain the Int8 sidecar")
                    db_digests, db_packed = core._load_packed_from_sqlite(self.KEY)
                    quantize_calls = []
                    real_quantize = core._quantize_f32_chunk_into

                    def counting_quantize(*args, **kwargs):
                        quantize_calls.append(1)
                        return real_quantize(*args, **kwargs)

                    with mock.patch.object(core, "_quantize_f32_chunk_into", side_effect=counting_quantize):
                        digests, packed = core._load_packed_from_db(self.KEY)
                    self.assertEqual(quantize_calls, [], "a valid sidecar must not re-quantize FP32 rows")
                    self.assertEqual(digests, db_digests)
                    self.assertEqual(packed.ids, db_packed.ids)
                    self.assertEqual(bytes(packed.i8_buf), bytes(db_packed.i8_buf))
                    self.assertEqual(list(packed.scales), list(db_packed.scales))
                    self.assertEqual(packed.dim, self.DIM)

                    sidecar_times, sqlite_times = [], []
                    for _ in range(3):
                        started = time.perf_counter()
                        cold_digests, cold = core._load_packed_from_db(self.KEY)
                        sidecar_times.append((time.perf_counter() - started) * 1000.0)
                        started = time.perf_counter()
                        core._load_packed_from_sqlite(self.KEY)
                        sqlite_times.append((time.perf_counter() - started) * 1000.0)
                    self.assertEqual(cold.n, self.N)
                    self.assertEqual(cold_digests, db_digests)
                    best_sidecar = min(sidecar_times)
                    best_sqlite = min(sqlite_times)
                    self.assertLess(best_sidecar, 250.0 if STRICT_TIMING else 5000.0,
                                    f"cold Int8 sidecar load stalled at {best_sidecar:.2f} ms")
                    if STRICT_TIMING:
                        self.assertLess(best_sidecar, 25.0,
                                        f"cold Int8 sidecar load took {best_sidecar:.2f} ms")
                        self.assertLess(best_sidecar, best_sqlite,
                                        f"sidecar {best_sidecar:.2f} ms not faster than FP32 rebuild {best_sqlite:.2f} ms")
                    print(f"\n[ai9w2] Int8 cold load {self.N}x{self.DIM} without .so: "
                          f"sidecar={best_sidecar:.2f} ms fp32-rebuild={best_sqlite:.2f} ms")

                    raw = bytearray(sidecar.read_bytes())
                    raw[len(raw) // 2] ^= 0xFF
                    sidecar.write_bytes(bytes(raw))
                    corrupt_digests, corrupt = core._load_packed_from_db(self.KEY)
                    self.assertEqual(corrupt_digests, db_digests, "corrupt sidecar must fall back to SQLite")
                    self.assertEqual(corrupt.ids, db_packed.ids)
                    self.assertEqual(bytes(corrupt.i8_buf), bytes(db_packed.i8_buf))
                    repaired = core._load_packed_from_db(self.KEY)
                    self.assertEqual(repaired[1].ids, db_packed.ids,
                                     "the fallback must rewrite a valid sidecar")

    def test_stale_sidecar_for_another_model_key_is_ignored(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-i8key-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai9w2_i8key")
                core = sem._get_core()
                with mock.patch.object(core, "_vec_accel", return_value={}):
                    core._packed_vectors(self.KEY)
                    core._store_vectors(self.KEY, self._rows()[:20])
                    self.assertTrue(core._i8_sidecar_path().is_file())
                    self.assertIsNone(core._load_i8_sidecar("other-model"))
                    other = core._load_packed_from_db("other-model")
                    self.assertEqual(other[1].n, 0)


class XerjNegativeTtl(unittest.TestCase):
    def test_negative_probe_result_is_cached_until_the_reset_hook(self):
        class Ok(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with tempfile.TemporaryDirectory(prefix="ai9w2-xerj-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai9w2_xerj_ttl")
                core = sem._get_core()
                probe = socket.socket()
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
                probe.close()
                url = f"http://127.0.0.1:{port}"
                os.environ["MACSHELL_XERJ_URL"] = url
                self.assertFalse(core.xerj_available())
                srv = ThreadingHTTPServer(("127.0.0.1", port), Ok)
                srv.daemon_threads = True
                self.addCleanup(srv.server_close)
                self.addCleanup(srv.shutdown)
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                try:
                    self.assertFalse(core.xerj_available(),
                                     "a negative probe must be cached instead of re-probing on every query")
                    self.assertTrue(core.xerj_available(url), "an explicit url never uses the cache")
                    core.xerj_cache_reset()
                    self.assertTrue(core.xerj_available())
                finally:
                    core.xerj_cache_reset()


class EmbedSearchSteadyState(unittest.TestCase):
    KEY = "steady-key"

    def _snapshot(self, n=1500, hot=400):
        snapshot = {}
        for i in range(n):
            ident = f"file:/steady/{i}.md"
            snapshot[ident] = {"id": ident, "kind": "file", "title": f"s{i}.md", "text": f"body {i}",
                               "path": f"/steady/{i}.md", "mtime": 10000.0 - i if i < hot else 0.0,
                               "digest": f"dg{i}"}
        return snapshot

    def _run(self, core, snapshot, known_ids, batches, scheduled):
        packed = types.SimpleNamespace(row_of={ident: i for i, ident in enumerate(known_ids)},
                                       _lock=threading.RLock())
        state = {"key": self.KEY, "vectors": {}, "queries": {},
                 "digests": {ident: snapshot[ident]["digest"] for ident in known_ids},
                 "packed": packed, "reconciled": {}, "lock": threading.RLock()}

        def fake_embed(url, texts, timeout=30.0):
            batches.append(len(texts))
            return [[1.0, 0.0] for _ in texts]

        with mock.patch.object(core, "load_snapshot", return_value=snapshot), \
                mock.patch.object(core, "_snapshot_stamp", return_value="steady-stamp"), \
                mock.patch.object(core, "_packed_vectors", return_value=packed), \
                mock.patch.object(core, "_embed_post", side_effect=fake_embed), \
                mock.patch.object(core, "_query_vector", return_value=[1.0, 0.0]), \
                mock.patch.object(core, "_hybrid_search_packed", return_value=[{"id": "hit"}]), \
                mock.patch.object(core, "_schedule_background_embed", side_effect=scheduled), \
                mock.patch.object(core, "_VECTORS", state):
            started = time.perf_counter()
            hits = core._embed_search("query", 8, "http://127.0.0.1:9/v1/embeddings", self.KEY)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
        return hits, elapsed_ms

    def test_1500_doc_snapshot_with_400_known_does_zero_sync_batch_embeds(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-steady-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                core = _load_sem("ai9w2_steady")._get_core()
                snapshot = self._snapshot()
                known_ids = list(snapshot)[400:]          # the ranked cap (hot docs) has no vectors yet
                scheduled_calls = []
                batches = []

                def scheduled():
                    scheduled_calls.append(1)
                    return True

                hits, elapsed_ms = self._run(core, snapshot, known_ids, batches, scheduled)
                self.assertEqual(hits, [{"id": "hit"}], "steady state answers hybrid RRF immediately")
                self.assertEqual(batches, [], "the query path must not embed synchronously")
                self.assertEqual(scheduled_calls, [1], "the missing cap documents must be backfilled in the background")
                self.assertLess(elapsed_ms, 1000.0 if STRICT_TIMING else 5000.0,
                                f"_embed_search stalled {elapsed_ms:.1f} ms")
                if STRICT_TIMING:
                    self.assertLess(elapsed_ms, 50.0)

    def test_known_cap_schedules_no_backfill_thread_at_all(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-steady2-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                core = _load_sem("ai9w2_steady2")._get_core()
                core._STATE["bg"] = None
                snapshot = self._snapshot()
                scheduled_calls = []
                threads_before = threading.active_count()

                def scheduled():
                    scheduled_calls.append(1)
                    return True

                hits, elapsed_ms = self._run(core, snapshot, list(snapshot), [], scheduled)
                self.assertEqual(hits, [{"id": "hit"}])
                self.assertEqual(scheduled_calls, [],
                                 "every document already has a vector: the query must not start a backfill")
                self.assertIsNone(core._STATE["bg"])
                self.assertEqual(threading.active_count(), threads_before)
                self.assertLess(elapsed_ms, 1000.0 if STRICT_TIMING else 5000.0,
                                f"_embed_search stalled {elapsed_ms:.1f} ms")
                if STRICT_TIMING:
                    self.assertLess(elapsed_ms, 50.0)

    def test_cap_covered_snapshot_needs_no_backfill_even_with_more_docs(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-steady3-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                core = _load_sem("ai9w2_steady3")._get_core()
                snapshot = self._snapshot()
                scheduled_calls = []

                def scheduled():
                    scheduled_calls.append(1)
                    return True

                # all documents of the ranked cap (the 400 hottest) plus arbitrary others are embedded
                known_ids = [ident for i, ident in enumerate(snapshot) if i < core._max_docs()]
                hits, _elapsed = self._run(core, snapshot, known_ids, [], scheduled)
                self.assertEqual(hits, [{"id": "hit"}])
                self.assertEqual(scheduled_calls, [],
                                 "a fully embedded cap set must not spawn a backfill thread")


class DaemonSignalAndLockHygiene(unittest.TestCase):
    def test_signal_handler_is_lock_free_and_teardown_ignores_signals(self):
        src = inspect.getsource(_load_sem("ai9w2_src")._get_core()._serve_bound)
        self.assertIn("_inotify_core().WakeupSignalGuard(wake_w, sig_mod=signal)", src)
        self.assertIn("sig_guard.signalled", src)
        self.assertIn("sig_guard.teardown()", src)
        self.assertNotIn("def on_signal", src)

    def test_a_silent_open_connection_does_not_keep_an_idle_daemon_alive(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-idle-") as td:
            env = dict(os.environ)
            env.update(_base_env(pathlib.Path(td), MACSHELL_SEMANTIC_DAEMON_IDLE="1"))
            proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", str(SEM), "serve"], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            sock_path = _socket_path_for(env)
            deadline = time.monotonic() + 10.0
            conn = None
            while conn is None and time.monotonic() < deadline:
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    probe.connect(sock_path)
                    conn = probe
                except OSError:
                    probe.close()
                    time.sleep(0.02)
            self.assertIsNotNone(conn, "daemon never accepted a connection")
            self.addCleanup(conn.close)
            conn.sendall(b'{"op":"ping"}\n')
            conn.settimeout(5.0)
            self.assertIn(b'"ok":true', conn.recv(4096))
            try:
                self.assertEqual(proc.wait(timeout=5.0), 0)
            except subprocess.TimeoutExpired:
                self.fail("a silent connection kept the idle daemon running")

    def test_sigterm_shuts_a_live_daemon_down_without_deadlock(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-daemon-") as td:
            # a deep cache path, as under a long Orca TMPDIR: the socket must still bind (sun_path reserve)
            long_cache = pathlib.Path(td) / ("cache_" + "c" * 70) / ("nested_" + "n" * 30)
            env = dict(os.environ)
            env.update(_base_env(pathlib.Path(td), MACSHELL_SEMANTIC_DAEMON_IDLE="20",
                                 XDG_CACHE_HOME=str(long_cache)))
            proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", str(SEM), "serve"], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            sock_path = _socket_path_for(env)
            self.assertGreater(len(os.path.join(env["XDG_CACHE_HOME"], "macbar", "run",
                                                "semantic-search.sock").encode()), 107)
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and not os.path.lexists(sock_path):
                time.sleep(0.02)
            self.assertTrue(os.path.lexists(sock_path), "daemon socket never appeared")
            deadline = time.monotonic() + 5.0
            conn = None
            while time.monotonic() < deadline:
                try:
                    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    probe.settimeout(1.0)
                    probe.connect(sock_path)
                    probe.sendall(b'{"op":"ping"}\n')
                    self.assertIn(b'"ok":true', probe.recv(4096))
                    conn = probe
                    break
                except OSError:
                    time.sleep(0.05)
            else:
                self.fail("daemon never answered a ping")
            self.addCleanup(conn.close)
            # An idle connection stays open well past the 5 s partial-line deadline and answers again.
            time.sleep(5.6)
            conn.settimeout(5.0)
            conn.sendall(b'{"op":"ping"}\n')
            self.assertIn(b'"ok":true', conn.recv(4096),
                          "an idle keep-alive connection was dropped by the 5 s read deadline")
            started = time.monotonic()
            proc.send_signal(15)
            self.assertEqual(proc.wait(timeout=5.0), 0, "SIGTERM must end serve() with a clean exit")
            if STRICT_TIMING:
                self.assertLess(time.monotonic() - started, 3.0)
            self.assertFalse(os.path.lexists(sock_path), "serve() must unlink its socket")

    def test_spawned_daemon_handles_are_reaped_before_the_next_spawn(self):
        core = _load_sem("ai9w2_zombie")._get_core()

        class FakeProc:
            def __init__(self, alive):
                self.alive = alive
                self.polls = 0

            def poll(self):
                self.polls += 1
                return None if self.alive else 0

        dead, alive = FakeProc(False), FakeProc(True)
        core._SPAWNED_DAEMONS[:] = [dead, alive]
        self.addCleanup(core._SPAWNED_DAEMONS.clear)
        core._reap_spawned_daemons()
        self.assertEqual(dead.polls, 1)
        self.assertEqual(core._SPAWNED_DAEMONS, [alive])
        alive.alive = False
        core._reap_spawned_daemons()
        self.assertEqual(core._SPAWNED_DAEMONS, [])

    def test_lock_file_is_0600_and_never_follows_a_symlink(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-lock-") as td:
            core = _load_sem("ai9w2_lock")._get_core()
            t = pathlib.Path(td)
            lock_path = t / "daemon.lock"
            with core._open_lock_file(str(lock_path)) as handle:
                info = os.fstat(handle.fileno())
                self.assertTrue(stat.S_ISREG(info.st_mode))
                self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
                self.assertFalse(os.path.islink(str(lock_path)))
            victim = t / "victim.txt"
            victim.write_text("do not follow", encoding="utf-8")
            link = t / "link.lock"
            os.symlink(victim, link)
            with self.assertRaises(OSError):
                core._open_lock_file(str(link))
            self.assertEqual(victim.read_text(encoding="utf-8"), "do not follow")
            self.assertIn("O_NOFOLLOW", inspect.getsource(core._open_lock_file))


class SlowlorisPartialDeadline(unittest.TestCase):
    PARTIAL = 0.4

    def _spawn(self, td):
        env = dict(os.environ)
        env.update(_base_env(pathlib.Path(td), MACSHELL_SEMANTIC_DAEMON_IDLE="20",
                             MACSHELL_SEMANTIC_PARTIAL_TIMEOUT=str(self.PARTIAL)))
        proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", str(SEM), "serve"], env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        def reap():
            if proc.poll() is None:
                proc.kill()
            proc.wait()

        self.addCleanup(reap)
        path = _socket_path_for(env)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not os.path.lexists(path):
            time.sleep(0.02)
        self.assertTrue(os.path.lexists(path), "daemon socket never appeared")
        return proc, path

    def _connect(self, path):
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                conn.settimeout(2.0)
                conn.connect(path)
                return conn
            except OSError:
                conn.close()
                time.sleep(0.05)
        self.fail("daemon never accepted a connection")

    def test_trickled_bytes_cannot_extend_the_partial_line_deadline(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-slow-") as td:
            _proc, path = self._spawn(td)
            conn = self._connect(path)
            self.addCleanup(conn.close)
            conn.sendall(b'{"op":"pi')
            conn.setblocking(False)
            started = time.monotonic()
            closed_at = None
            trickled = 0
            try:
                while time.monotonic() - started < 3.0:
                    try:
                        conn.send(b" ")
                        trickled += 1
                    except BlockingIOError:
                        pass
                    except OSError:
                        closed_at = time.monotonic() - started
                        break
                    try:
                        if conn.recv(64) == b"":
                            closed_at = time.monotonic() - started
                            break
                    except BlockingIOError:
                        pass
                    except OSError:
                        closed_at = time.monotonic() - started
                        break
                    time.sleep(0.03)
            finally:
                conn.setblocking(True)
            self.assertIsNotNone(closed_at, "a trickled partial line survived far past the deadline")
            self.assertGreater(trickled, 10, "the connection was cut before any trickling happened")
            self.assertLess(closed_at, self.PARTIAL + 0.9 if STRICT_TIMING else 3.0,
                            f"partial line was accepted for {closed_at:.2f} s (deadline {self.PARTIAL} s)")
            self.assertGreaterEqual(closed_at, self.PARTIAL * 0.7,
                                    "the deadline must not fire on the very first bytes of a request")

    def test_a_line_fragmented_within_the_deadline_is_still_served(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-slow-ok-") as td:
            _proc, path = self._spawn(td)
            conn = self._connect(path)
            self.addCleanup(conn.close)
            conn.settimeout(5.0)
            for part in (b'{"op"', b':"pi', b'ng"}\n'):
                conn.sendall(part)
                time.sleep(self.PARTIAL / 4.0)
            self.assertIn(b'"ok":true', conn.recv(4096))


class PreDigestSchemaMigration(unittest.TestCase):
    def _columns(self, db_path):
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            return {row[1] for row in db.execute("PRAGMA table_info(docs)")}
        finally:
            db.close()

    def test_pre_digest_schema_is_migrated_once_by_an_atomic_rebuild(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-mig-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                core = _load_sem("ai9w2_mig")._get_core()
                docs = _docs(20)
                core.materialize(docs, force=True)
                db_path = core.search_db_path()
                self.assertIn("digest", self._columns(db_path))

                db = sqlite3.connect(str(db_path))             # the schema a pre-digest release wrote
                try:
                    with db:
                        db.execute("ALTER TABLE docs DROP COLUMN digest")
                        db.execute("DELETE FROM meta WHERE k='docs'")
                finally:
                    db.close()
                self.assertNotIn("digest", self._columns(db_path))
                inode_before = os.lstat(db_path).st_ino

                core._write_search_db(docs)
                self.assertIn("digest", self._columns(db_path), "the migration must add the digest column")
                self.assertNotEqual(os.lstat(db_path).st_ino, inode_before,
                                    "a schema mismatch must rebuild the whole db atomically")
                db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                try:
                    rows = dict(db.execute("SELECT id, digest FROM docs"))
                finally:
                    db.close()
                self.assertEqual(len(rows), len(docs))
                self.assertTrue(all(rows.values()), "every migrated row must carry a digest")
                self.assertEqual(rows["file:/bench/7.md"], core._digest(core._doc_content(docs[7])))
                self.assertEqual(len(core.fallback_search("alpha beta", 5)), 5,
                                 "the migrated db must still answer FTS queries")

                inode_migrated = os.lstat(db_path).st_ino
                core._write_search_db(docs)
                self.assertEqual(os.lstat(db_path).st_ino, inode_migrated,
                                 "after the migration the db is updated incrementally, never rebuilt")


class Int8SidecarInvalidation(unittest.TestCase):
    def test_a_foreign_wal_write_invalidates_the_sidecar(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-wal-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                core = _load_sem("ai9w2_wal")._get_core()
                key = "wal-model"

                def vec(*values):
                    return array.array("f", values).tobytes()

                core._store_vectors(key, [(f"id{i}", f"dg{i}", vec(float(i), 1.0)) for i in range(3)])
                _digests, packed = core._load_packed_from_db(key)
                self.assertEqual(packed.n, 3)
                self.assertTrue(core._i8_sidecar_path().is_file(), "the cold load must write the sidecar")
                self.assertIsNotNone(core._load_i8_sidecar(key))

                writer = sqlite3.connect(str(core._embed_cache_path()))
                self.addCleanup(writer.close)
                writer.execute("PRAGMA journal_mode=WAL")
                writer.execute("INSERT OR REPLACE INTO embeddings(id, model, digest, vec) VALUES (?,?,?,?)",
                               ("id9", key, "dg9", vec(9.0, 1.0)))
                writer.commit()

                self.assertIsNone(core._load_i8_sidecar(key),
                                  "a row written through the WAL must invalidate the pre-quantized sidecar")
                digests, packed = core._load_packed_from_db(key)
                self.assertEqual(packed.n, 4, "the cold load must fall back to the sqlite rows")
                self.assertEqual(digests["id9"], "dg9")
                self.assertIsNotNone(core._load_i8_sidecar(key), "the sidecar is rewritten for the new db state")


class DocsMirrorSwitch(unittest.TestCase):
    def _reset(self, core):
        core._MIRROR.update(key=None, ok=None, ts=0.0)

    def test_explicit_switch_wins_over_every_probe(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-mirror-") as td:
            t = pathlib.Path(td)
            with mock.patch.dict(os.environ, _base_env(t), clear=False):
                core = _load_sem("ai9w2_mirror")._get_core()
                self._reset(core)
                with mock.patch.object(core, "xerj_available", return_value=True):
                    self.assertFalse(core._docs_mirror_enabled(),
                                     "MACSHELL_SEMANTIC_DOCS_MIRROR=0 must not be overridden by a reachable xerj")
                for raw in ("1", "true", "on"):
                    self._reset(core)
                    with mock.patch.dict(os.environ, {"MACSHELL_SEMANTIC_DOCS_MIRROR": raw}), \
                            mock.patch.object(core, "xerj_available", return_value=False):
                        self.assertTrue(core._docs_mirror_enabled())
                self._reset(core)
                os.environ.pop("MACSHELL_SEMANTIC_DOCS_MIRROR", None)
                with mock.patch.object(core, "xerj_available", return_value=False):
                    self.assertFalse(core._docs_mirror_enabled(), "no xerj, no state.json: nobody reads it")
                self._reset(core)
                with mock.patch.object(core, "xerj_available", return_value=True):
                    self.assertTrue(core._docs_mirror_enabled())

    def test_materialize_keeps_its_contract_and_counts_from_the_db(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-mirror-mat-") as td:
            t = pathlib.Path(td)
            with mock.patch.dict(os.environ, _base_env(t), clear=False):
                core = _load_sem("ai9w2_mirror_mat")._get_core()
                docs = _docs(4)
                first = core.materialize(docs)
                self.assertEqual(first["changed"], 4)
                self.assertEqual(list(core.docs_dir().glob("*.txt")), [],
                                 "an explicit MACSHELL_SEMANTIC_DOCS_MIRROR=0 keeps the loose files off disk")
                self.assertFalse(core.state_path().is_file())
                self.assertTrue(core.search_db_path().is_file())
                second = core.materialize(docs)
                self.assertEqual(second["changed"], 0, "the digests must come from snapshot.db, not state.json")

            with mock.patch.dict(os.environ, _base_env(t, MACSHELL_SEMANTIC_DOCS_MIRROR="1"), clear=False):
                core = _load_sem("ai9w2_mirror_mat1")._get_core()
                self.assertEqual(core.materialize(docs)["changed"], 4)
                self.assertEqual(len(list(core.docs_dir().glob("*.txt"))), 4)
                self.assertTrue(core.state_path().is_file())

    def test_default_materialize_still_mirrors_without_xerj(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-mirror-off-") as td:
            t = pathlib.Path(td)
            with mock.patch.dict(os.environ, _base_env(t), clear=False):
                os.environ.pop("MACSHELL_SEMANTIC_DOCS_MIRROR", None)
                core = _load_sem("ai9w2_mirror_def")._get_core()
                with mock.patch.object(core, "xerj_available", return_value=False):
                    self.assertEqual(core.materialize(_docs(3))["changed"], 3)
                self.assertEqual(len(list(core.docs_dir().glob("*.txt"))), 3,
                                 "materialize() writes the mirror by default; only index() skips it")
                for path in list(core.docs_dir().glob("*.txt")) + [core.state_path()]:
                    path.unlink(missing_ok=True)
                core._MIRROR.update(key=None, ok=None, ts=0.0)
                with mock.patch.object(core, "collect_documents", return_value=_docs(4)), \
                        mock.patch.object(core, "xerj_available", return_value=False), \
                        mock.patch.object(core, "run_autoindex", side_effect=AssertionError("xerj is down")), \
                        mock.patch.object(core, "materialize", wraps=core.materialize) as mat:
                    result = core.index()
                self.assertEqual(result["xerj"], "offline")
                self.assertIs(mat.call_args.kwargs.get("mirror"), False,
                              "index() must pass the reachability decision to materialize()")
                self.assertEqual(list(core.docs_dir().glob("*.txt")), [])


class DaemonSocketPathReserve(unittest.TestCase):
    def test_a_long_cache_path_still_leaves_room_for_the_pid_suffix(self):
        core = _load_sem("ai9w2_sun")._get_core()
        with tempfile.TemporaryDirectory(prefix="ai9w2-sun-") as td:
            long_cache = str(pathlib.Path(td) / ("p" * 70) / ("q" * 40))
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": long_cache}, clear=False):
                os.environ.pop("MACSHELL_SEMANTIC_DAEMON_SOCKET", None)
                path = core._daemon_socket_path()
                self.assertLessEqual(len(path.encode()), 100)
                self.assertLessEqual(len(f"{path}.{os.getpid()}.tmp".encode()), 100,
                                     "the atomic bind path must stay inside the daemon's sun_path budget")
                self.assertTrue(path.startswith("/tmp/macshell-"), path)

    def test_serve_bound_accepts_the_reserved_path(self):
        core = _load_sem("ai9w2_sun2")._get_core()
        self.assertIn("len(tmp_path.encode(\"utf-8\")) > 100", inspect.getsource(core._serve_bound))
        path_src = inspect.getsource(core._daemon_socket_path)
        self.assertIn("_SOCKET_TMP_RESERVE", path_src)
        self.assertIn("> _SOCKET_PATH_MAX", path_src,
                      "the fallback must plan the .<pid>.tmp reserve, not just the socket path")


class DaemonEarlyFailureCleanup(unittest.TestCase):
    def test_setup_exception_does_not_raise_unbound_local_and_leaves_no_fds(self):
        import select
        import signal
        core = _load_sem("ai9w2_early")._get_core()
        with tempfile.TemporaryDirectory(prefix="ai9w2-early-") as td:
            t = pathlib.Path(td)
            env = _base_env(t)
            env.pop("MACSHELL_SEMANTIC_DAEMON_SOCKET", None)
            before = len(os.listdir("/proc/self/fd"))
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("MACSHELL_SEMANTIC_DAEMON_SOCKET", None)
                sock = core._daemon_socket_path()     # short enough for sun_path under any TMPDIR
                os.makedirs(os.path.dirname(sock), mode=0o700, exist_ok=True)
                with mock.patch.object(core, "_daemon_idle", side_effect=RuntimeError("boom")):
                    with self.assertRaises(RuntimeError):
                        core._serve_bound(sock, select, signal, socket)
            self.assertFalse(os.path.lexists(sock), "the socket of a failed serve() must be removed")
            self.assertEqual(len(os.listdir("/proc/self/fd")), before, "the wake pipe must be closed on failure")


if __name__ == "__main__":
    unittest.main()
