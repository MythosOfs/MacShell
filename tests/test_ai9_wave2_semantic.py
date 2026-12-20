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
    def test_1500_doc_snapshot_with_400_known_does_zero_sync_batch_embeds(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-steady-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai9w2_steady")
                core = sem._get_core()
                snapshot = {}
                for i in range(1500):
                    ident = f"file:/steady/{i}.md"
                    snapshot[ident] = {"id": ident, "kind": "file", "title": f"s{i}.md", "text": f"body {i}",
                                       "path": f"/steady/{i}.md", "mtime": 0.0, "digest": f"dg{i}"}
                known_ids = list(snapshot)[:400]
                packed = types.SimpleNamespace(row_of={ident: i for i, ident in enumerate(known_ids)},
                                               _lock=threading.RLock())
                state = {"key": "steady-key", "vectors": {}, "queries": {},
                         "digests": {ident: snapshot[ident]["digest"] for ident in known_ids},
                         "packed": packed, "reconciled": {}, "lock": threading.RLock()}
                batches = []

                def fake_embed(url, texts, timeout=30.0):
                    batches.append(len(texts))
                    return [[1.0, 0.0] for _ in texts]

                with mock.patch.object(core, "load_snapshot", return_value=snapshot), \
                        mock.patch.object(core, "_snapshot_stamp", return_value="steady-stamp"), \
                        mock.patch.object(core, "_packed_vectors", return_value=packed), \
                        mock.patch.object(core, "_row_ids_snapshot", return_value=frozenset(known_ids)), \
                        mock.patch.object(core, "_embed_post", side_effect=fake_embed), \
                        mock.patch.object(core, "_query_vector", return_value=[1.0, 0.0]), \
                        mock.patch.object(core, "_hybrid_search_packed", return_value=[{"id": "hit"}]), \
                        mock.patch.object(core, "_schedule_background_embed", return_value=True) as scheduled, \
                        mock.patch.object(core, "_VECTORS", state):
                    started = time.perf_counter()
                    hits = core._embed_search("query", 8, "http://127.0.0.1:9/v1/embeddings", "steady-key")
                    elapsed_ms = (time.perf_counter() - started) * 1000.0
                self.assertEqual(hits, [{"id": "hit"}], "steady state answers hybrid RRF immediately")
                self.assertEqual([n for n in batches if n > 1], [],
                                 f"the query path embedded synchronously: {batches}")
                scheduled.assert_called_once()
                self.assertLess(elapsed_ms, 50.0)


class DaemonSignalAndLockHygiene(unittest.TestCase):
    def test_signal_handler_is_lock_free_and_teardown_ignores_signals(self):
        src = inspect.getsource(_load_sem("ai9w2_src")._get_core()._serve_bound)
        self.assertIn("signalled = [False]", src)
        self.assertIn("set_wakeup_fd", src)
        self.assertIn("signalled[0]", src)
        self.assertIn("SIG_IGN", src)
        handler = src.split("def on_signal", 1)[1].split("signal.signal(", 1)[0]
        self.assertNotIn("stop.set()", handler, "the signal handler must not touch the Event")
        self.assertNotIn("wake()", handler, "the signal handler must not take the wake lock")
        self.assertNotIn("lock.acquire", handler)

    def test_sigterm_shuts_a_live_daemon_down_without_deadlock(self):
        with tempfile.TemporaryDirectory(prefix="ai9w2-daemon-") as td:
            env = dict(os.environ)
            env.update(_base_env(pathlib.Path(td), MACSHELL_SEMANTIC_DAEMON_IDLE="5"))
            proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", str(SEM), "serve"], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            sock_path = os.path.join(env["XDG_CACHE_HOME"], "macbar", "run", "semantic-search.sock")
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


if __name__ == "__main__":
    unittest.main()
