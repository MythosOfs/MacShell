"""Deferred streaming Int8 sidecar flush, zero-copy write/load, O(1) backfill bypass and SIMD fallback."""
import array
import ctypes
import importlib.util
import json
import math
import os
import pathlib
import random
import select
import signal
import socket
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import tracemalloc
import types
import unittest
import unittest.mock as mock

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


def _env(t: pathlib.Path, **extra) -> dict:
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


def _scalar():
    return {"quantize_f32_to_i8_batch": None, "dot_i8_batch": None, "dot_i8_scaled_topk": None,
            "dot_i8_scaled_batch": None, "dot_f32_batch": None}


def _rows(n, dim=8, prefix="doc"):
    rows = []
    for i in range(n):
        vec = [0.0] * dim
        vec[i % dim] = 1.0
        vec[(i * 3 + 1) % dim] += 0.25
        rows.append((f"{prefix}:{i}", f"dg{i}", array.array("f", vec).tobytes()))
    return rows


class DeferredSidecarFlush(unittest.TestCase):
    def test_128_batches_write_at_most_twice_and_loop_end_flushes_final_snapshot(self):
        with tempfile.TemporaryDirectory(prefix="ai10-flush-") as td:
            with mock.patch.dict(os.environ, _env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai10_flush")
                core = sem._get_core()
                key = "flush-model"
                dim = 8
                n = 128 * 32
                snapshot = {}
                for i in range(n):
                    ident = f"doc:{i}"
                    snapshot[ident] = {"id": ident, "kind": "file", "title": ident, "text": f"body {i}",
                                       "path": f"/flush/{i}.md", "mtime": float(i), "digest": f"dg{i}"}

                def fake_embed(_endpoint, texts, timeout=60.0):
                    return [[1.0] + [0.0] * (dim - 1) for _ in texts]

                calls = {"writes": 0}
                real_write = core._write_i8_sidecar

                def counting_write(*args, **kwargs):
                    calls["writes"] += 1
                    return real_write(*args, **kwargs)

                def fake_h(name):
                    if name == "embedding_url":
                        return lambda: ("http://127.0.0.1:9/v1/embeddings", key)
                    raise AssertionError(name)

                with mock.patch.object(core, "_vec_accel", return_value=_scalar()), \
                        mock.patch.object(core, "load_snapshot", return_value=snapshot), \
                        mock.patch.object(core, "_embed_batch_size", return_value=32), \
                        mock.patch.object(core, "_embed_post", side_effect=fake_embed), \
                        mock.patch.object(core, "_h", side_effect=fake_h), \
                        mock.patch.object(core, "_embed_http_close", return_value=None), \
                        mock.patch.object(core, "_stop_local_embedding", return_value=None), \
                        mock.patch.object(core, "_write_i8_sidecar", side_effect=counting_write):
                    core._packed_vectors(key)
                    core._background_embed_loop()
                self.assertLessEqual(calls["writes"], 2,
                                     f"128 deferred batches caused {calls['writes']} sidecar writes")
                sidecar = core._i8_sidecar_path()
                self.assertTrue(sidecar.is_file())
                loaded = core._load_i8_sidecar(key)
                self.assertIsNotNone(loaded, "the loop-end final flush must leave a valid complete sidecar")
                self.assertEqual(loaded[1].n, n)
                self.assertEqual(loaded[0], {f"doc:{i}": f"dg{i}" for i in range(n)})

    def test_shutdown_finally_flushes_dirty_sidecar(self):
        with tempfile.TemporaryDirectory(prefix="ai10-shutdown-") as td:
            t = pathlib.Path(td)
            with mock.patch.dict(os.environ, _env(t), clear=False):
                sem = _load_sem("ai10_shutdown")
                core = sem._get_core()
                key = "shutdown-model"
                with mock.patch.object(core, "_vec_accel", return_value=_scalar()):
                    core._packed_vectors(key)
                    core._store_vectors(key, _rows(1, prefix="first"))
                    self.assertEqual(core._load_i8_sidecar(key)[1].n, 1)
                    core._store_vectors(key, _rows(1, prefix="second"))
                    self.assertTrue(core._VECTORS.get("sidecar_dirty"),
                                    "second store must be deferred, not written under the lock")
                    raw = core._i8_sidecar_path().read_bytes()
                    magic_len = len(core._I8_SIDECAR_MAGIC)
                    head_len = struct.unpack("<I", raw[magic_len:magic_len + 4])[0]
                    header = json.loads(raw[magic_len + 4:magic_len + 4 + head_len].decode("utf-8"))
                    self.assertEqual(header["n"], 1,
                                     "deferred second store must not be on disk before the final flush")

                    class ExplodingSelect:
                        @staticmethod
                        def select(*_args, **_kwargs):
                            raise RuntimeError("injected select failure")

                    class DummySignal:
                        SIGTERM = 15
                        SIGINT = 2

                        @staticmethod
                        def signal(*_args, **_kwargs):
                            return None

                    ino_r, ino_w = os.pipe()
                    sock_path = t / "shutdown.sock"
                    try:
                        with mock.patch.object(core, "_inotify_open", return_value=ino_r), \
                                mock.patch.object(core, "_inotify_watch", return_value=0), \
                                mock.patch.object(core, "_daemon_idle", return_value=0.05), \
                                mock.patch.object(core.os, "pipe2",
                                                  side_effect=lambda _flags: os.pipe()):
                            with self.assertRaises(RuntimeError):
                                core._serve_bound(str(sock_path), ExplodingSelect(), DummySignal(), socket)
                    finally:
                        for fd in (ino_r, ino_w):
                            try:
                                os.close(fd)
                            except OSError:
                                pass
                loaded = core._load_i8_sidecar(key)
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded[1].n, 2, "teardown must flush vectors stored after the last periodic flush")


class MultiBatchBackgroundWarmup(unittest.TestCase):
    def test_short_idle_daemon_never_exits_in_the_middle_of_a_multi_batch_warmup(self):
        with tempfile.TemporaryDirectory(prefix="ai10-warmup-") as td:
            t = pathlib.Path(td)
            env = _env(t, MACSHELL_EMBED_URL="http://127.0.0.1:9/v1/embeddings",
                       MACSHELL_SEMANTIC_EMBED_BUDGET="60")
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("ai10_warmup")
                core = sem._get_core()
                n = 300
                snapshot = {}
                for i in range(n):
                    ident = f"file:/warmup/{i}.md"
                    snapshot[ident] = {"id": ident, "kind": "file", "title": f"w{i}.md", "text": f"body {i}",
                                       "path": f"/warmup/{i}.md", "mtime": float(i), "digest": f"dg{i}"}
                batches: list[int] = []

                def slow_embed(_endpoint, texts, timeout=60.0):
                    batches.append(len(texts))
                    time.sleep(0.05)      # per batch slower than the idle window: a mid-warmup exit loses vectors
                    return [[1.0, 0.5] for _ in texts]

                class DummySignal:
                    SIGTERM = signal.SIGTERM
                    SIGINT = signal.SIGINT

                    @staticmethod
                    def signal(*_args, **_kwargs):
                        return None

                scheduled: list[bool] = []

                def trigger():
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        if core._schedule_background_embed():
                            scheduled.append(True)
                            return
                        time.sleep(0.005)

                with mock.patch.object(core, "_vec_accel", return_value=_scalar()), \
                        mock.patch.object(core, "load_snapshot", return_value=snapshot), \
                        mock.patch.object(core, "_embed_batch_size", return_value=32), \
                        mock.patch.object(core, "_embed_post", side_effect=slow_embed), \
                        mock.patch.object(core, "_embed_http_close", return_value=None), \
                        mock.patch.object(core, "_daemon_idle", return_value=0.1):
                    helper = threading.Thread(target=trigger, daemon=True)
                    helper.start()
                    self.assertEqual(core._serve_bound(str(t / "warmup.sock"), select, DummySignal, socket), 0)
                    helper.join(5.0)
                self.assertEqual(scheduled, [True], "the background warmup never started")
                self.assertEqual(batches, [32] * 9 + [12],
                                 f"the warmup stopped after {len(batches)} of 10 batches: {batches}")
                db = sqlite3.connect(str(core._embed_cache_path()))
                try:
                    rows = db.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
                finally:
                    db.close()
                self.assertEqual(rows, n)


class StreamingSidecarIO(unittest.TestCase):
    def test_streaming_write_and_load_bit_parity_and_bounded_peak_ram(self):
        with tempfile.TemporaryDirectory(prefix="ai10-stream-") as td:
            t = pathlib.Path(td)
            with mock.patch.dict(os.environ, _env(t), clear=False):
                sem = _load_sem("ai10_stream")
                core = sem._get_core()
                rnd = random.Random(1010)
                n, dim = 4000, 256
                ids = [f"file:/bench/{i}.md" for i in range(n)]
                i8 = bytearray(array.array("b", (rnd.randint(-128, 127) for _ in range(n * dim))))
                scales = array.array("f", (rnd.uniform(0.001, 0.02) for _ in range(n)))
                packed = core._PackedVectors.from_i8(ids, i8, scales, dim)
                digests = {ident: f"{i:064x}" for i, ident in enumerate(ids)}
                with mock.patch.object(core, "_vec_accel", return_value=_scalar()):
                    tracemalloc.start()
                    self.assertTrue(core._write_i8_sidecar("stream-key", packed, digests))
                    _cur, write_peak = tracemalloc.get_traced_memory()
                    tracemalloc.stop()
                    sidecar = core._i8_sidecar_path()
                    sidecar_size = sidecar.stat().st_size
                    matrix_bytes = n * dim
                    self.assertLess(write_peak, matrix_bytes,
                                    f"streaming write peaked at {write_peak} bytes (matrix {matrix_bytes})")
                    tracemalloc.start()
                    loaded = core._load_i8_sidecar("stream-key")
                    _cur, load_peak = tracemalloc.get_traced_memory()
                    tracemalloc.stop()
                    self.assertIsNotNone(loaded)
                    self.assertLess(load_peak, sidecar_size * 3.0,
                                    f"streaming load peaked at {load_peak} bytes (sidecar {sidecar_size})")
                    got_digests, got_packed = loaded
                    self.assertEqual(got_digests, digests)
                    self.assertEqual(got_packed.ids, ids)
                    self.assertEqual(bytes(got_packed.i8_buf), bytes(i8))
                    self.assertEqual(list(got_packed.scales), list(scales))
                    self.assertEqual(got_packed.dim, dim)
                    self.assertEqual(os.stat(sidecar).st_mode & 0o777, 0o600)
                    self.assertEqual(list(sidecar.parent.glob(sidecar.name + ".*.tmp")), [])


class O1BackfillBypass(unittest.TestCase):
    def test_fully_embedded_corpus_skips_ranked_docs_and_answers_fast(self):
        with tempfile.TemporaryDirectory(prefix="ai10-bypass-") as td:
            with mock.patch.dict(os.environ, _env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai10_bypass")
                core = sem._get_core()
                key = "bypass-key"
                n = 15000
                snapshot = {}
                for i in range(n):
                    ident = f"file:/bench/{i}.md"
                    snapshot[ident] = {"id": ident, "kind": "file", "title": f"n{i}.md",
                                       "text": f"body {i}", "path": f"/bench/{i}.md",
                                       "mtime": float(i), "digest": f"dg{i}"}
                packaged = types.SimpleNamespace(row_of={ident: i for i, ident in enumerate(snapshot)},
                                                 _lock=threading.RLock(), n=n)
                state = {"key": key, "vectors": {}, "queries": {}, "digests": {},
                         "packed": packaged, "reconciled": {}, "lock": threading.RLock(),
                         "vectors_gen": 0, "all_embedded": None}
                max_docs = core._max_docs()
                state["reconciled"][key] = ("stamp", min(n, max_docs))
                ranked_calls = []

                def ranked(*args, **kwargs):
                    ranked_calls.append(1)
                    raise AssertionError("_ranked_docs must be skipped when every document is embedded")

                with mock.patch.object(core, "load_snapshot", return_value=snapshot), \
                        mock.patch.object(core, "_snapshot_stamp", return_value="stamp"), \
                        mock.patch.object(core, "_packed_vectors", return_value=packaged), \
                        mock.patch.object(core, "_ranked_docs", side_effect=ranked), \
                        mock.patch.object(core, "_schedule_background_embed",
                                          side_effect=AssertionError("no backfill when all embedded")), \
                        mock.patch.object(core, "_query_vector", return_value=[1.0, 0.0]), \
                        mock.patch.object(core, "_hybrid_search_packed", return_value=[{"id": "hit"}]), \
                        mock.patch.object(core, "_VECTORS", state):
                    self.assertEqual(core._embed_search("query", 8, "http://127.0.0.1:9", key),
                                     [{"id": "hit"}])
                    samples = []
                    for _ in range(20):
                        started = time.perf_counter()
                        hits = core._embed_search("query", 8, "http://127.0.0.1:9", key)
                        samples.append((time.perf_counter() - started) * 1000.0)
                        self.assertEqual(hits, [{"id": "hit"}])
                    self.assertIsNotNone(core._VECTORS.get("all_embedded"),
                                         "the all-embedded generation cache must be populated")
                self.assertEqual(ranked_calls, [])
                if STRICT_TIMING:
                    self.assertLess(min(samples), 1.0,
                                    f"O(1) bypass query took {min(samples):.3f} ms at {n} docs")

    def test_purge_between_known_snapshot_and_publication_does_not_poison_all_embedded_cache(self):
        with tempfile.TemporaryDirectory(prefix="ai10-bypass-race-") as td:
            with mock.patch.dict(os.environ, _env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai10_bypass_race")
                core = sem._get_core()
                key = "bypass-race-key"
                snapshot = {
                    "file:/race/a.md": {"id": "file:/race/a.md", "kind": "file", "title": "a.md",
                                        "text": "alpha", "path": "/race/a.md", "mtime": 2.0,
                                        "digest": "dga"},
                    "file:/race/b.md": {"id": "file:/race/b.md", "kind": "file", "title": "b.md",
                                        "text": "beta", "path": "/race/b.md", "mtime": 1.0,
                                        "digest": "dgb"},
                }
                packaged = types.SimpleNamespace(row_of={ident: i for i, ident in enumerate(snapshot)},
                                                 _lock=threading.RLock(), n=len(snapshot))
                state = {"key": key, "vectors": {}, "queries": {}, "digests": {},
                         "packed": packaged, "reconciled": {key: ("stamp", len(snapshot))}, "lock": threading.RLock(),
                         "vectors_gen": 0, "all_embedded": None}
                real_known = core._row_ids_snapshot
                ranked_calls = []

                def known_then_purge(packed):
                    known = real_known(packed)
                    # A concurrent purge removes a row and bumps the generation after the known snapshot.
                    state["vectors_gen"] += 1
                    state["all_embedded"] = None
                    return known

                def ranked(*args, **kwargs):
                    ranked_calls.append(1)
                    return list(snapshot.values())

                with mock.patch.object(core, "load_snapshot", return_value=snapshot), \
                        mock.patch.object(core, "_snapshot_stamp", return_value="stamp"), \
                        mock.patch.object(core, "_packed_vectors", return_value=packaged), \
                        mock.patch.object(core, "_row_ids_snapshot", side_effect=known_then_purge), \
                        mock.patch.object(core, "_ranked_docs", side_effect=ranked), \
                        mock.patch.object(core, "_schedule_background_embed",
                                          side_effect=AssertionError("no backfill for this race")), \
                        mock.patch.object(core, "_query_vector", return_value=[1.0, 0.0]), \
                        mock.patch.object(core, "_hybrid_search_packed", return_value=[{"id": "hit"}]), \
                        mock.patch.object(core, "_VECTORS", state):
                    self.assertEqual(core._embed_search("query", 8, "http://127.0.0.1:9", key),
                                     [{"id": "hit"}])
                    self.assertIsNone(core._VECTORS.get("all_embedded"),
                                      "a stale pre-purge known set must not poison the all-embedded cache")
                self.assertEqual(len(ranked_calls), 1)


class SimdAvailability(unittest.TestCase):
    def test_missing_cc_gracefully_falls_back_without_repo_writes(self):
        repo_lib = ROOT / "MacShell" / "assets" / "libvec_accel.so"
        existed = repo_lib.exists()
        with tempfile.TemporaryDirectory(prefix="ai10-nocc-") as td:
            t = pathlib.Path(td)
            empty_bin = t / "empty-bin"
            empty_bin.mkdir()
            env = _env(t, PATH=str(empty_bin))
            env.pop("MACSHELL_VEC_ACCEL_LIB", None)
            env.pop("CC", None)
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
                os.environ.pop("CC", None)
                core = _load_sem("ai10_nocc")._get_core()
                core._vec_accel_reset()
                self.assertIsNone(core._vec_accel())
                status = core.vec_accel_status()
                self.assertFalse(status["vecAccel"])
                self.assertEqual(status["abiVersion"], 0)
                self.assertFalse((t / "home" / ".local" / "lib" / "macshell-ai" / "libvec_accel.so").exists())
                self.assertEqual(repo_lib.exists(), existed, "auto-build must never write into the repo assets dir")
                dot = core._PackedVectors.from_i8(["a"], bytearray([1] * 8), array.array("f", [0.5]), 8)
                top = dot.dot_i8_topk([1.0] * 8, k=1)
                self.assertEqual(len(top), 1)

    def test_zero_byte_cc_stub_cannot_poison_target_and_cleans_temp_files(self):
        with tempfile.TemporaryDirectory(prefix="ai10-cczero-") as td:
            t = pathlib.Path(td)
            stub = t / "cc-zero"
            stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            stub.chmod(0o755)
            env = _env(t)
            env.pop("MACSHELL_VEC_ACCEL_LIB", None)
            env.pop("CC", None)
            env["CC"] = str(stub)
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
                os.environ["CC"] = str(stub)
                core = _load_sem("ai10_cczero")._get_core()
                core._vec_accel_reset()
                self.assertIsNone(core._vec_accel())
                status = core.vec_accel_status()
                self.assertFalse(status["vecAccel"])
                target_dir = t / "home" / ".local" / "lib" / "macshell-ai"
                target = target_dir / "libvec_accel.so"
                self.assertFalse(target.exists(), "a zero-byte compiler output must never be published")
                self.assertEqual(list(target_dir.glob(".libvec_accel.so.*.tmp")), [])
                self.assertEqual(target_dir.stat().st_mode & 0o777, 0o700)
                self.assertEqual(core._vec_accel_auto_target(), str(target))

    def test_user_dir_autobuild_is_atomic_0600_cached_and_abi3_parity(self):
        with tempfile.TemporaryDirectory(prefix="ai10-build-") as td:
            t = pathlib.Path(td)
            env = _env(t)
            env.pop("MACSHELL_VEC_ACCEL_LIB", None)
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
                sem = _load_sem("ai10_build")
                core = sem._get_core()
                core._vec_accel_reset()
                runs = {"count": 0}
                import subprocess
                real_run = subprocess.run

                def counting_run(*args, **kwargs):
                    runs["count"] += 1
                    return real_run(*args, **kwargs)

                with mock.patch.object(subprocess, "run", side_effect=counting_run):
                    accel = core._vec_accel()
                    self.assertIsNotNone(accel, "auto-build should produce a loadable libvec_accel.so")
                    path = pathlib.Path(accel["path"])
                    self.assertTrue(path.is_file())
                    self.assertTrue(str(path.resolve()).startswith(str(t.resolve())))
                    self.assertFalse(str(path.resolve()).startswith(str(ROOT.resolve())))
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(int(accel["abi_version"]), 3)
                    self.assertEqual(runs["count"], 1)
                    core._vec_accel_reset()
                    again = core._vec_accel()
                    self.assertIsNotNone(again)
                    self.assertEqual(pathlib.Path(again["path"]), path)
                    self.assertEqual(runs["count"], 1, "the cached user-dir build must not recompile")

                rnd = random.Random(1011)
                dim, n, k = 33, 19, 7
                i8 = bytearray(array.array("b", (rnd.randint(-128, 127) for _ in range(n * dim))))
                scales = array.array("f", (rnd.uniform(0.001, 0.02) for _ in range(n)))
                ids = [f"d{i}" for i in range(n)]
                packed = core._PackedVectors.from_i8(ids, i8, scales, dim)
                qvec = [rnd.uniform(-1.0, 1.0) for _ in range(dim)]
                q_i8, q_scale = core._quantize_query_i8(qvec, accel={})
                q_scale_f32 = ctypes.c_float(float(q_scale)).value
                with mock.patch.object(core, "_vec_accel",
                                       return_value=dict(again, quantize_f32_to_i8_batch=None)):
                    got = packed.dot_i8_topk(qvec, k=k)
                ref = []
                for i in range(n):
                    row = [value - 256 if value >= 128 else value for value in i8[i * dim:(i + 1) * dim]]
                    dot = sum(row[j] * int(q_i8[j]) for j in range(dim))
                    score = ctypes.c_float(float(dot) * float(scales[i]) * q_scale_f32).value
                    ref.append((-score, i, score))
                ref.sort()
                self.assertEqual(got, [(i, sc) for _neg, i, sc in ref[:k]])


if __name__ == "__main__":
    unittest.main()
