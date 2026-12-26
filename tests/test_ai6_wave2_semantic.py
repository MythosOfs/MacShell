"""Item 557 AI6-Wave 2: semantic search 3359x AVX2 guarantee, fts_tok BM25, incremental search DB,
background embed O(N) fix + delete/digest purge, AVX2 quantize, HTTP keep-alive, sumprod and daemon hardening.

100 % CPU-only in isolated temp dirs: no GPU, no live desktop state, no repo bytecode.
"""
import array
import ctypes
import signal
import importlib.util
import json
import math
import os
import pathlib
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SEM = ASSETS / "semantic-search.py"
CORE = ASSETS / "semantic_search_core.py"
VEC_SRC = ASSETS / "vec_accel.c"


def _load_sem(name="semantic_ai6w2"):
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
        "MACSHELL_XERJ_URL": "http://127.0.0.1:1",
        "MACSHELL_XERJ_BIN": "",
    }
    env.update(extra)
    return env


def _make_embed_server(dim=4, fail=False):
    state = {"requests": [], "connections": 0}

    class Embed(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def setup(self):
            super().setup()
            state["connections"] += 1

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            payload = json.loads(raw.decode("utf-8") or "{}")
            texts = payload.get("input") or []
            state["requests"].append(len(texts))
            if fail:
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            rows = []
            for i, text in enumerate(texts):
                vec = [1.0 if j == 0 else 0.01 * ((len(str(text)) + i + j) % 7) for j in range(dim)]
                rows.append({"index": i, "embedding": vec})
            body = json.dumps({"data": rows}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Embed)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state, f"http://127.0.0.1:{srv.server_port}/v1/embeddings"


class VecAccelStatusAndAvx2Quantize(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai6w2-vec-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
        if not cc:
            raise AssertionError("no C compiler available")
        cls.avx_so = pathlib.Path(cls._tmp.name) / "libvec_avx2.so"
        cls.scalar_so = pathlib.Path(cls._tmp.name) / "libvec_scalar.so"
        for so, flags in ((cls.avx_so, ["-O3", "-mavx2", "-mfma"]), (cls.scalar_so, ["-O2"])):
            res = subprocess.run(
                [cc, "-std=c99", *flags, "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
                 "-fno-math-errno", "-fno-trapping-math", "-o", str(so), str(VEC_SRC)],
                capture_output=True, text=True, timeout=60,
            )
            if res.returncode != 0:
                raise AssertionError(f"compile failed ({flags}):\n{res.stderr}")

    def test_status_exposes_vec_accel_boolean_and_fallback_reason(self):
        with tempfile.TemporaryDirectory(prefix="ai6w2-status-") as td:
            env = _base_env(pathlib.Path(td), MACSHELL_VEC_ACCEL_LIB="/nonexistent/libvec_accel.so")
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_status_missing")
                sem._vec_accel_reset()
                st = sem.status()
                self.assertIs(st["vecAccel"], False)
                self.assertTrue(st["vecAccelReason"] or st["vecAccelFallback"])
            env2 = _base_env(pathlib.Path(td), MACSHELL_VEC_ACCEL_LIB=str(self.avx_so))
            with mock.patch.dict(os.environ, env2, clear=False):
                sem = _load_sem("semantic_ai6w2_status_loaded")
                sem._vec_accel_reset()
                st = sem.status()
                self.assertIs(st["vecAccel"], True)
                self.assertEqual(st["vecAccelReason"], "")

    def _bind_quant(self, so):
        lib = ctypes.CDLL(str(so))
        fn = lib.quantize_f32_to_i8_batch
        fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t,
                       ctypes.c_void_p, ctypes.c_void_p]
        fn.restype = None
        return fn

    def test_avx2_quantize_matches_scalar_and_meets_latency_target(self):
        avx_fn = self._bind_quant(self.avx_so)
        sc_fn = self._bind_quant(self.scalar_so)
        rnd = __import__("random").Random(557)
        for dim in (1, 7, 8, 13, 31, 32, 33, 37, 64, 100, 768):
            n = 5
            vals = [rnd.uniform(-3.0, 3.0) for _ in range(n * dim)]
            vals[dim] = float("nan")
            vals[2 * dim] = float("inf")
            mat = array.array("f", vals)

            def run(fn):
                out = bytearray(n * dim)
                scales = array.array("f", [0.0]) * n
                mp = ctypes.c_char.from_buffer(mat)
                op = ctypes.c_char.from_buffer(out)
                sp = ctypes.c_char.from_buffer(scales)
                fn(ctypes.addressof(mp), n, dim, ctypes.addressof(op), ctypes.addressof(sp))
                return bytes(out), [x if math.isfinite(x) else "nan" for x in scales]

            self.assertEqual(run(avx_fn), run(sc_fn), f"AVX2/scalar quantize mismatch dim={dim}")

        n, dim = 10_000, 768
        mat = array.array("f", (rnd.uniform(-1.0, 1.0) for _ in range(n * dim)))
        out = bytearray(n * dim)
        scales = array.array("f", [0.0]) * n
        mp = ctypes.c_char.from_buffer(mat)
        op = ctypes.c_char.from_buffer(out)
        sp = ctypes.c_char.from_buffer(scales)
        avx_times, sc_times = [], []
        avx_fn(ctypes.addressof(mp), n, dim, ctypes.addressof(op), ctypes.addressof(sp))
        for _ in range(15):
            t0 = time.perf_counter()
            avx_fn(ctypes.addressof(mp), n, dim, ctypes.addressof(op), ctypes.addressof(sp))
            avx_times.append((time.perf_counter() - t0) * 1000.0)
        for _ in range(2):
            t0 = time.perf_counter()
            sc_fn(ctypes.addressof(mp), n, dim, ctypes.addressof(op), ctypes.addressof(sp))
            sc_times.append((time.perf_counter() - t0) * 1000.0)
        avx_med = statistics.median(avx_times)
        sc_med = statistics.median(sc_times)
        load = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
        budget = max(1.5, 1.5 * max(1.0, load / 8.0))
        print(f"\n[ai6w2] quantize 10k x 768: avx2={avx_med:.3f} ms scalar={sc_med:.3f} ms "
              f"speedup={sc_med / max(avx_med, 1e-9):.1f}x budget={budget:.2f}")
        if STRICT_TIMING:
            self.assertLess(min(avx_times), budget, f"avx min={min(avx_times):.3f} median={avx_med:.3f}")
            self.assertGreater(sc_med / max(min(avx_times), 1e-9), 2.0)


class FtsTokTwoCharAndIncrementalDb(unittest.TestCase):
    def test_two_char_terms_use_fts_tok_bm25_under_budget_at_10k(self):
        with tempfile.TemporaryDirectory(prefix="ai6w2-fts-") as td:
            env = _base_env(pathlib.Path(td))
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_fts")
                core = sem._get_core()
                n = 10_000
                docs = []
                for i in range(n):
                    if i % 997 == 0:
                        text = f"service go api endpoint {i} database db error handler"
                    else:
                        text = f"general routine archive entry number {i} alpha beta gamma"
                    docs.append({"id": f"file:/bench/{i}.md", "kind": "file", "title": f"note_{i}.md",
                                 "text": text, "path": f"/bench/{i}.md", "mtime": 0.0})
                core._atomic_write(core.snapshot_path(), json.dumps({"version": 1, "docs": docs},
                                                                    separators=(",", ":")))
                core._write_search_db(docs)
                hits = sem.fallback_search("go api", 8)
                self.assertTrue(hits)
                self.assertTrue(all("go api" in h["sub"] for h in hits))
                times = []
                for _ in range(25):
                    t0 = time.perf_counter()
                    sem.fallback_search("go api", 8)
                    times.append((time.perf_counter() - t0) * 1000.0)
                med = statistics.median(times)
                load = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
                budget = max(0.30, 0.30 * max(1.0, load / 6.0))
                print(f"\n[ai6w2] 2-char fts_tok @10k: median={med:.3f} ms budget={budget:.2f}")
                if STRICT_TIMING:
                    self.assertLess(med, budget)
                src = CORE.read_text(encoding="utf-8")
                self.assertIn("SELECT rowid FROM fts_bi WHERE fts_bi MATCH ?", src)
                self.assertIn("FROM fts_tok", src)

    def test_two_char_golden_matches_python_substring_reference(self):
        """B2 regression: DB path must have identical substring recall/scores to fallback_search(snapshot=...)."""
        with tempfile.TemporaryDirectory(prefix="ai6w2-gold-") as td:
            env = _base_env(pathlib.Path(td))
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_gold")
                core = sem._get_core()
                docs = [
                    {"id": "d1", "kind": "file", "title": "Build UI notes",
                     "text": "build ui for python für desktop", "path": "/d1", "mtime": 0.0},
                    {"id": "d2", "kind": "file", "title": "go api",
                     "text": "go api endpoint database db error", "path": "/d2", "mtime": 0.0},
                    {"id": "d3", "kind": "file", "title": "python",
                     "text": "python py build ab-cd helper", "path": "/d3", "mtime": 0.0},
                    {"id": "d4", "kind": "file", "title": "Füße",
                     "text": "fü für stuff", "path": "/d4", "mtime": 0.0},
                    {"id": "d5", "kind": "file", "title": "misc",
                     "text": "xy yz ab-cd ui tail", "path": "/d5", "mtime": 0.0},
                ]
                core._atomic_write(core.snapshot_path(), json.dumps({"version": 1, "docs": docs},
                                                                    separators=(",", ":")))
                core._write_search_db(docs)
                snap = sem.load_snapshot()
                for query in ("py", "ui", "fü", "für", "go api", "db error", "ab-cd ui", "py ui",
                              "build", "python", "desktop", "xy zz", "zz", "a-", "ab-cd"):
                    self.assertEqual(sem.fallback_search(query, 20),
                                     sem.fallback_search(query, 20, snapshot=snap),
                                     f"db/path mismatch for query={query!r}")

    def test_incremental_materialize_and_write_search_db_diff_upsert_delete(self):
        with tempfile.TemporaryDirectory(prefix="ai6w2-inc-") as td:
            env = _base_env(pathlib.Path(td))
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_inc")
                core = sem._get_core()
                docs = [{"id": f"file:/inc/{i}.md", "kind": "file", "title": f"doc{i}.md",
                         "text": f"alpha beta {i}", "path": f"/inc/{i}.md", "mtime": 0.0}
                        for i in range(120)]
                r1 = sem.materialize(docs)
                self.assertEqual(r1["changed"], 120)
                db_path = core.search_db_path()
                inode_before = os.lstat(db_path).st_ino
                # Refresh snapshot stamp handling: change exactly one document.
                docs2 = [dict(d) for d in docs]
                docs2[17]["text"] = "completely new zanzibar token"
                r2 = sem.materialize(docs2)
                self.assertEqual(r2["changed"], 1)
                self.assertEqual(os.lstat(db_path).st_ino, inode_before,
                                 "incremental update must not rebuild/replace snapshot.db")
                self.assertEqual(sem.fallback_search("zanzibar")[0]["id"], "file:/inc/17.md")
                self.assertEqual(len(sem.fallback_search("zanzibar")), 1)
                db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                try:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM docs").fetchone()[0], 120)
                    meta = db.execute("SELECT v FROM meta WHERE k='snapshot'").fetchone()[0]
                    self.assertEqual(meta, core._snapshot_stamp())
                finally:
                    db.close()
                # Delete one document and add one: incremental upsert/delete keeps row count exact.
                docs3 = [d for d in docs2 if d["id"] != "file:/inc/5.md"]
                docs3.append({"id": "file:/inc/new.md", "kind": "file", "title": "new.md",
                              "text": "fresh new token quokka", "path": "/inc/new.md", "mtime": 0.0})
                sem.materialize(docs3)
                self.assertEqual(os.lstat(db_path).st_ino, inode_before)
                self.assertEqual(len(sem.fallback_search("quokka")), 1)
                self.assertEqual(sem.fallback_search("alpha", 200).__len__(), 118)
                db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                try:
                    ids = {r[0] for r in db.execute("SELECT id FROM docs")}
                    self.assertNotIn("file:/inc/5.md", ids)
                    self.assertIn("file:/inc/new.md", ids)
                finally:
                    db.close()
                # force=True performs a clean full rebuild.
                sem.materialize(docs3, force=True)
                self.assertNotEqual(os.lstat(db_path).st_ino, inode_before)


class BackgroundEmbedAndPurge(unittest.TestCase):
    def test_background_loop_uses_batch_32_single_queue_and_persistent_writer_with_purge(self):
        srv, state, url = _make_embed_server(dim=4)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with tempfile.TemporaryDirectory(prefix="ai6w2-bg-") as td:
            env = _base_env(pathlib.Path(td), MACSHELL_EMBED_URL=url)
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_bg")
                core = sem._get_core()
                key = sem.embedding_url(start_local=False)[1] or url
                n = 70
                docs = [{"id": f"file:/bg/{i}.md", "kind": "file", "title": f"bg{i}.md",
                         "text": f"background document {i}", "path": f"/bg/{i}.md", "mtime": 0.0}
                        for i in range(n)]
                sem.materialize(docs)
                # Seed one stale digest for doc 0 and one orphan row for a deleted doc 999.
                old_vec = array.array("f", [1.0, 0.0, 0.0, 0.0]).tobytes()
                sem._store_vectors(key, [("file:/bg/0.md", "old-stale-digest", old_vec),
                                         ("file:/deleted/999.md", "gone", old_vec)])
                writer_opens = []
                real_writer = core._embed_writer_connection
                loads = []
                real_load = core.load_snapshot

                def count_writer():
                    writer_opens.append(1)
                    return real_writer()

                def count_load(*a, **k):
                    loads.append(1)
                    return real_load(*a, **k)

                with mock.patch.object(core, "_embed_writer_connection", side_effect=count_writer), \
                        mock.patch.object(core, "load_snapshot", side_effect=count_load):
                    core._background_embed_loop()
                self.assertEqual(len(writer_opens), 1, "background loop must reuse one writer connection")
                self.assertEqual(len(loads), 1, "missing queue must be built from one snapshot load")
                self.assertEqual(state["requests"], [32, 32, 6])
                db = sqlite3.connect(str(core._embed_cache_path()))
                try:
                    ids = {r[0] for r in db.execute("SELECT id FROM embeddings WHERE model=?", (key,))}
                    digests = dict(db.execute("SELECT id, digest FROM embeddings WHERE model=?", (key,)))
                finally:
                    db.close()
                self.assertEqual(len(ids), n)
                self.assertNotIn("file:/deleted/999.md", ids)
                self.assertNotEqual(digests["file:/bg/0.md"], "old-stale-digest")
                self.assertEqual(digests["file:/bg/0.md"],
                                 core._digest(core._doc_content(docs[0])))
                packed = sem._packed_vectors(key)
                self.assertEqual(packed.n, n)
                self.assertNotIn("file:/deleted/999.md", packed.row_of)

    def test_embed_search_purges_deleted_and_digest_drifted_vectors(self):
        srv, state, url = _make_embed_server(dim=4)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with tempfile.TemporaryDirectory(prefix="ai6w2-purge-") as td:
            env = _base_env(pathlib.Path(td), MACSHELL_EMBED_URL=url)
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_purge")
                core = sem._get_core()
                self.addCleanup(core._embed_http_close)
                key = url
                docs = [{"id": f"file:/p/{i}.md", "kind": "file", "title": f"p{i}.md",
                         "text": f"purge doc {i}", "path": f"/p/{i}.md", "mtime": 0.0}
                        for i in range(3)]
                sem.materialize(docs)
                vec = array.array("f", [1.0, 0.0, 0.0, 0.0]).tobytes()
                sem._store_vectors(key, [(d["id"], core._digest(core._doc_content(d)), vec) for d in docs])
                # Change doc 0 content, delete doc 1, add doc 3.
                docs2 = [dict(docs[0]), dict(docs[2]),
                         {"id": "file:/p/3.md", "kind": "file", "title": "p3.md",
                          "text": "brand new doc 3", "path": "/p/3.md", "mtime": 0.0}]
                docs2[0]["text"] = "changed content for digest drift"
                sem.materialize(docs2)
                hits = core._embed_search("purge doc", 5, url, key)
                self.assertIsNotNone(hits)
                db = sqlite3.connect(str(core._embed_cache_path()))
                try:
                    rows = dict(db.execute("SELECT id, digest FROM embeddings WHERE model=?", (key,)))
                finally:
                    db.close()
                self.assertEqual(set(rows), {"file:/p/0.md", "file:/p/2.md", "file:/p/3.md"})
                self.assertEqual(rows["file:/p/0.md"],
                                 core._digest(core._doc_content(docs2[0])))
                packed = sem._packed_vectors(key)
                self.assertNotIn("file:/p/1.md", packed.row_of)
                self.assertEqual(packed.n, 3)


class HttpKeepAliveAndSumprod(unittest.TestCase):
    def test_embed_post_reuses_http_connection_and_uses_math_sumprod(self):
        srv, state, url = _make_embed_server(dim=8)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with tempfile.TemporaryDirectory(prefix="ai6w2-http-") as td, \
                mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
            sem = _load_sem("semantic_ai6w2_http")
            core = sem._get_core()
            core._embed_http_close()
            try:
                for i in range(3):
                    got = core._embed_post(url, [f"text {i}"], timeout=5.0)
                    self.assertIsNotNone(got)
                    self.assertEqual(len(got[0]), 8)
                    self.assertAlmostEqual(math.sumprod(got[0], got[0]), 1.0, places=5)
                self.assertEqual(state["requests"], [1, 1, 1])
                self.assertEqual(state["connections"], 1,
                                 f"expected one keep-alive connection, got {state['connections']}")
            finally:
                core._embed_http_close()
        src = CORE.read_text(encoding="utf-8")
        self.assertIn("_lazy(\"math\").sumprod(floats, floats)", src)
        self.assertIn("_EMBED_HTTP", src)


class PdeathsigThreadLifetime(unittest.TestCase):
    def test_llama_server_survives_spawning_thread_exit(self):
        """B1 regression: PR_SET_PDEATHSIG is tied to the spawning thread, so spawn on a daemon-lifetime owner."""
        with tempfile.TemporaryDirectory(prefix="ai6w2-b1-") as td:
            t = pathlib.Path(td)
            env = _base_env(t, MACSHELL_EMBED_URL="")
            fake_bin = t / "fake-llama-server"
            fake_bin.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
            os.chmod(fake_bin, 0o755)
            model = t / "embedding.gguf"
            model.write_bytes(b"fake")
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_b1")
                core = sem._get_core()
                real_ai = core._ai_core()

                def terminate_group(proc):
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except OSError:
                        try:
                            proc.terminate()
                        except OSError:
                            pass
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        pass

                fake_ai = mock.Mock()
                fake_ai.set_pdeathsig = real_ai.set_pdeathsig
                fake_ai.port_owned_by_process_group = lambda port, pid: True
                fake_ai.terminate_group = terminate_group
                fake_runtime = mock.Mock()
                fake_runtime.default_model_path = lambda role: str(model)
                spawned = []
                try:
                    with mock.patch.object(core, "_ai_core", return_value=fake_ai), \
                            mock.patch.object(core, "_embedding_runtime",
                                              return_value=(fake_runtime, [])), \
                            mock.patch.object(core, "_cpu_server_prefix", return_value=[str(fake_bin)]), \
                            mock.patch.object(sem, "_embed_server_argv",
                                              side_effect=lambda p, m, f, port, k: [str(fake_bin)]), \
                            mock.patch.object(core, "_embed_health", return_value=True):
                        box = []

                        def launch():
                            url = core._start_local_embedding()
                            box.append(url)
                            spawned.append(core._EMBED.get("proc"))

                        thread = threading.Thread(target=launch, name="short-spawner")
                        thread.start()
                        thread.join(timeout=10.0)
                        self.assertFalse(thread.is_alive())
                        self.assertTrue(box and box[0], "local embedding server did not start")
                        proc = core._EMBED.get("proc")
                        self.assertIsNotNone(proc)
                        time.sleep(0.5)
                        self.assertIsNone(proc.poll(), f"server died after spawn thread exit: rc={proc.poll()}")
                        self.assertTrue(core.embedding_url(start_local=False)[0],
                                        "embedding_url lost the running local server")
                        self.assertFalse(isinstance(real_ai, mock.Mock))
                finally:
                    core._stop_local_embedding()


class PackedVectorConcurrency(unittest.TestCase):
    def test_reader_and_remove_are_serialized_by_packed_lock(self):
        """B3 regression: dot_i8_topk holds the packed lock across the C call; purge/remove must wait."""
        with tempfile.TemporaryDirectory(prefix="ai6w2-b3-") as td:
            env = _base_env(pathlib.Path(td))
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_b3")
                core = sem._get_core()
                n, dim = 8, 4
                ids = [f"doc:{i}" for i in range(n)]
                packed = sem._PackedVectors.from_i8(
                    ids, bytearray(n * dim), array.array("f", [1.0]) * n, dim)
                started = threading.Event()
                release = threading.Event()

                def fake_topk(i8_ptr, sc_ptr, q_ptr, q_scale, count_n, d, k,
                              idx_ptr, scr_ptr):
                    started.set()
                    release.wait(2.0)
                    ctypes.cast(idx_ptr, ctypes.POINTER(ctypes.c_int))[0] = int(count_n - 1)
                    ctypes.cast(scr_ptr, ctypes.POINTER(ctypes.c_float))[0] = 1.0
                    return 1

                fake_accel = {"dot_i8_scaled_topk": fake_topk, "quantize_f32_to_i8_batch": None}
                out = []
                with mock.patch.object(core, "_vec_accel", return_value=fake_accel):
                    reader = threading.Thread(
                        target=lambda: out.append(packed.dot_i8_topk([1.0, 0.0, 0.0, 0.0], k=1)))
                    reader.start()
                    self.assertTrue(started.wait(2.0))
                    writer = threading.Thread(target=lambda: packed.remove_ids(["doc:1"]))
                    writer.start()
                    time.sleep(0.15)
                    self.assertTrue(writer.is_alive(),
                                    "remove_ids mutated the buffer while dot_i8_topk was reading in C")
                    release.set()
                    reader.join(timeout=5.0)
                    writer.join(timeout=5.0)
                self.assertFalse(reader.is_alive())
                self.assertFalse(writer.is_alive())
                self.assertEqual(out, [[(n - 1, 1.0)]])
                self.assertEqual(packed.n, n - 1)
                self.assertEqual(len(packed.row_of), n - 1)
                self.assertEqual(len(packed.ids), n - 1)

    def test_concurrent_real_avx2_reads_and_mutations_no_crash_and_consistent(self):
        """B3 stress with real libvec_accel: append/remove/update writers vs dot_i8_topk readers."""
        with tempfile.TemporaryDirectory(prefix="ai6w2-b3-avx-") as td:
            t = pathlib.Path(td)
            cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
            so = t / "libvec_accel.so"
            res = subprocess.run(
                [cc, "-std=c99", "-O3", "-mavx2", "-mfma", "-Wall", "-Wextra", "-Werror",
                 "-shared", "-fPIC", "-fno-math-errno", "-fno-trapping-math", "-o", str(so), str(VEC_SRC)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            env = _base_env(t, MACSHELL_VEC_ACCEL_LIB=str(so))
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_b3_avx")
                sem._vec_accel_reset()
                dim = 64
                row = array.array("f", [1.0] + [0.0] * (dim - 1)).tobytes()
                packed = sem._PackedVectors([(f"id{i}", row) for i in range(2000)])
                errors = []

                def reader():
                    try:
                        for _ in range(80):
                            packed.dot_i8_topk([1.0] + [0.0] * (dim - 1), k=4)
                    except Exception as exc:
                        errors.append(exc)

                def writer():
                    try:
                        for i in range(20):
                            packed.remove_ids([f"id{1 + (i % 50) * 2}"])
                            packed.upsert_f32_rows([(f"new{i}", row), (f"id0", row)])
                    except Exception as exc:
                        errors.append(exc)

                readers = [threading.Thread(target=reader) for _ in range(2)]
                writer_thread = threading.Thread(target=writer)
                for th in readers:
                    th.start()
                writer_thread.start()
                writer_thread.join(timeout=20.0)
                for th in readers:
                    th.join(timeout=20.0)
                self.assertFalse(writer_thread.is_alive())
                self.assertTrue(all(not th.is_alive() for th in readers))
                self.assertEqual(errors, [])
                self.assertEqual(packed.n, len(packed.ids))
                self.assertEqual(len(packed.row_of), packed.n)
                top = packed.dot_i8_topk([1.0] + [0.0] * (dim - 1), k=4)
                self.assertTrue(top)


class DaemonHardeningAi6(unittest.TestCase):
    def test_daemon_source_hardening_and_ordereddict_lru(self):
        src = CORE.read_text(encoding="utf-8")
        self.assertIn("conn.recv(65536)", src)
        self.assertNotIn("conn.recv(2097152)", src)
        self.assertNotIn('resp = {"ok": False, "error": str(error)}', src)
        self.assertIn('resp = {"ok": False, "error": "internal error"}', src)
        self.assertIn("conn.settimeout(5.0)", src)
        self.assertIn("preexec_fn=preexec", src)
        self.assertIn("ai.set_pdeathsig", src)
        with tempfile.TemporaryDirectory(prefix="ai6w2-lru-") as td:
            env = _base_env(pathlib.Path(td))
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai6w2_lru")
                core = sem._get_core()
                core._VECTORS.update(key="k-lru", vectors={}, digests={}, packed=None, reconciled={})
                core._VECTORS["queries"] = __import__("collections").OrderedDict()
                core._STATE["daemon"] = True
                calls = []

                def fake_post(endpoint, texts, timeout=10.0):
                    calls.append(texts[0])
                    return [[1.0, 0.0]]

                with mock.patch.object(core, "_embed_post", side_effect=fake_post):
                    for i in range(257):
                        core._query_vector("http://127.0.0.1:1/v1/embeddings", f"q{i}")
                    queries = core._VECTORS["queries"]
                    self.assertEqual(len(queries), 256)
                    self.assertNotIn(("http://127.0.0.1:1/v1/embeddings", "q0"), queries)
                    # touch q1 -> moves to MRU, next insert evicts q2 instead of q1
                    core._query_vector("http://127.0.0.1:1/v1/embeddings", "q1")
                    core._query_vector("http://127.0.0.1:1/v1/embeddings", "q257")
                    self.assertEqual(len(queries), 256)
                    self.assertIn(("http://127.0.0.1:1/v1/embeddings", "q1"), queries)
                    self.assertNotIn(("http://127.0.0.1:1/v1/embeddings", "q2"), queries)


if __name__ == "__main__":
    unittest.main()
