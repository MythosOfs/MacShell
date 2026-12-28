"""Item 575 AI8-Wave 2: 4-row AVX2/FMA dot_f32 tiling, 2x VNNI unroll, top-k prefetch lookahead,
4x s16le unroll, zero-slack pre-sized packed matrix load, lock-free SQLite rerank I/O, atomic snapshot
cache, single stat-pair db search and bytearray daemon request scanning.
100 % CPU-only in isolated temp directories; never touches the live desktop, GPU lock, or real $HOME.
"""
import array
import ctypes
import importlib.util
import math
import os
import pathlib
import random
import select
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SEM = ASSETS / "semantic-search.py"
VEC_SRC = ASSETS / "vec_accel.c"
BUILD_SCRIPT = ROOT / "scripts" / "build-vec-accel.sh"
EMBED_SCHEMA = ("CREATE TABLE IF NOT EXISTS embeddings("
                "id TEXT NOT NULL, model TEXT NOT NULL, digest TEXT NOT NULL, vec BLOB NOT NULL, "
                "PRIMARY KEY(id, model))")


def _cc():
    for candidate in ("gcc", "cc", "clang"):
        path = pathlib.Path("/usr/bin") / candidate
        if path.is_file():
            return candidate
    return "cc"


def _load_sem(name: str):
    spec = importlib.util.spec_from_file_location(name, SEM)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def _ptr(obj):
    anchor = ctypes.c_char.from_buffer(obj)
    return ctypes.c_void_p(ctypes.addressof(anchor)), anchor


def _bind_kernels(so_path):
    lib = ctypes.CDLL(str(so_path))
    lib.vec_accel_abi_version.argtypes = []
    lib.vec_accel_abi_version.restype = ctypes.c_uint32
    lib.dot_f32_batch.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_void_p]
    lib.dot_f32_batch.restype = None
    lib.s16le_to_f32.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    lib.s16le_to_f32.restype = None
    lib.dot_i8_scaled_topk.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_float, ctypes.c_size_t, ctypes.c_size_t,
                                       ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    lib.dot_i8_scaled_topk.restype = ctypes.c_size_t
    return lib


class VecAccelKernels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai8w2-vec-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = pathlib.Path(cls._tmp.name)
        prefix = cls.tmp / "prefix"
        build_tmp = cls.tmp / "build-tmp"
        build_tmp.mkdir()
        env = dict(os.environ, TMPDIR=str(build_tmp), XDG_RUNTIME_DIR=str(build_tmp))
        res = subprocess.run(
            ["bash", str(BUILD_SCRIPT), "--prefix", str(prefix), "--march", "x86-64"],
            env=env, capture_output=True, text=True, timeout=120,
        )
        if res.returncode != 0:
            raise AssertionError(f"build-vec-accel.sh failed:\n{res.stdout}\n{res.stderr}")
        cls.script_lib = _bind_kernels(prefix / "libvec_accel.so")
        cc = _cc()
        variants = {
            "scalar": ["-mno-avx2"],
            "avx2": ["-mavx2", "-mfma"],
            "vnni": ["-march=sapphirerapids"],
        }
        cls.libs = {}
        for name, flags in variants.items():
            so = cls.tmp / f"libvec_{name}.so"
            comp = subprocess.run(
                [cc, "-std=c99", "-O3", *flags, "-fno-math-errno", "-fno-trapping-math",
                 "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-pedantic",
                 "-o", str(so), str(VEC_SRC)],
                capture_output=True, text=True, timeout=120,
            )
            if comp.returncode != 0:
                raise AssertionError(f"{name} compile is not warning-free:\n{comp.stderr}")
            cls.libs[name] = _bind_kernels(so)

    def test_scalar_avx2_and_vnni_builds_compile_warning_free_with_abi_v3(self):
        self.assertEqual(set(self.libs), {"scalar", "avx2", "vnni"})
        for name, lib in list(self.libs.items()) + [("script", self.script_lib)]:
            self.assertEqual(int(lib.vec_accel_abi_version()), 3, name)

    def test_s16le_to_f32_exact_parity_for_every_length_up_to_1025(self):
        rnd = random.Random(575)
        lengths = list(range(0, 65)) + [127, 128, 129, 255, 256, 257, 511, 512, 513, 1024, 1025]
        for n in lengths:
            src = array.array("h", (rnd.randint(-32768, 32767) for _ in range(n)))
            src_ptr = _ptr(src)[0] if n else None
            ref = [float(v) * (1.0 / 32768.0) for v in src]
            for name in ("avx2",):
                dst = array.array("f", [9.0]) * n
                dst_ptr = _ptr(dst)[0] if n else None
                self.libs[name].s16le_to_f32(src_ptr, n, dst_ptr)
                self.assertEqual(list(dst), ref, f"s16le_to_f32 mismatch on {name} n={n}")
            if n <= 64:
                dst = array.array("f", [9.0]) * n
                dst_ptr = _ptr(dst)[0] if n else None
                self.libs["scalar"].s16le_to_f32(src_ptr, n, dst_ptr)
                self.assertEqual(list(dst), ref, f"s16le_to_f32 scalar mismatch n={n}")

    def test_dot_f32_batch_parity_edge_dims_counts_nan_and_inf(self):
        rnd = random.Random(575384)
        dims = [1, 2, 3, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 64, 65, 96, 384, 769]
        counts = [0, 1, 2, 3, 4, 5, 7, 8, 9, 16, 33, 64]
        for dim in dims:
            for n in counts:
                mat = array.array("f", (rnd.uniform(-1.0, 1.0) for _ in range(n * dim)))
                qvec = array.array("f", (rnd.uniform(-1.0, 1.0) for _ in range(dim)))
                scores = {}
                for name in ("scalar", "avx2"):
                    out = array.array("f", [0.0]) * n
                    self.libs[name].dot_f32_batch(_ptr(mat)[0] if n else None, _ptr(qvec)[0],
                                                  n, dim, _ptr(out)[0] if n else None)
                    scores[name] = list(out)
                for i in range(n):
                    ref = math.fsum(mat[i * dim:(i + 1) * dim][j] * qvec[j] for j in range(dim))
                    self.assertTrue(math.isclose(scores["avx2"][i], ref, rel_tol=1e-5, abs_tol=1e-6),
                                    f"dim={dim} n={n} row={i}: {scores['avx2'][i]} vs {ref}")
                if n >= 4:
                    poisoned = array.array("f", mat)
                    poisoned[0] = float("nan")
                    poisoned[dim] = float("inf")
                    poisoned[(n - 1) * dim + dim - 1] = float("-inf")
                    out = array.array("f", [0.0]) * n
                    self.libs["avx2"].dot_f32_batch(_ptr(poisoned)[0], _ptr(qvec)[0], n, dim,
                                                    _ptr(out)[0])
                    self.assertEqual(out[0], -2.0, f"NaN row not clamped dim={dim} n={n}")
                    self.assertEqual(out[1], -2.0, f"Inf row not clamped dim={dim} n={n}")
                    self.assertEqual(out[n - 1], -2.0, f"-Inf row not clamped dim={dim} n={n}")
                    self.assertTrue(all(math.isfinite(v) for v in out))
                bad_q = array.array("f", qvec)
                bad_q[0] = float("nan")
                out = array.array("f", [0.0]) * n
                self.libs["avx2"].dot_f32_batch(_ptr(mat)[0] if n else None, _ptr(bad_q)[0], n, dim,
                                                _ptr(out)[0] if n else None)
                self.assertTrue(all(v == -2.0 for v in out), f"non-finite query dim={dim} n={n}")

    def test_dot_f32_batch_four_row_tiling_beats_scalar_kernel(self):
        rnd = random.Random(5754)
        # 256 rows (384 KiB) stay in the L2/L3 cache: a larger matrix measures the RAM of the host, not the kernel.
        n, dim, rounds = 256, 384, 32
        mat = array.array("f", (rnd.uniform(-1.0, 1.0) for _ in range(n * dim)))
        qvec = array.array("f", (rnd.uniform(-1.0, 1.0) for _ in range(dim)))
        out = array.array("f", [0.0]) * n
        mat_ptr, _keep_m = _ptr(mat)
        q_ptr, _keep_q = _ptr(qvec)
        out_ptr, _keep_o = _ptr(out)

        def best_ms(lib):
            lib.dot_f32_batch(mat_ptr, q_ptr, n, dim, out_ptr)
            samples = []
            for _ in range(7):
                start = time.perf_counter()
                for _ in range(rounds):
                    lib.dot_f32_batch(mat_ptr, q_ptr, n, dim, out_ptr)
                samples.append(time.perf_counter() - start)
            return min(samples) * 1000.0

        scalar_ms = best_ms(self.libs["scalar"])
        avx2_ms = best_ms(self.libs["avx2"])
        self.assertGreater(scalar_ms, 0.0)
        speedup = scalar_ms / avx2_ms
        self.assertGreaterEqual(speedup, 1.5,
                                f"4-row AVX2 tiling only {speedup:.2f}x faster "
                                f"({avx2_ms:.3f} ms vs {scalar_ms:.3f} ms)")

    def test_dot_i8_scaled_topk_prefetch_lookahead_keeps_exact_ranking(self):
        rnd = random.Random(57597)
        for dim in (1, 31, 32, 33, 64, 127, 384, 768):
            for n in (1, 3, 4, 5, 8, 33, 97):
                mat = array.array("b", (rnd.randint(-128, 127) for _ in range(n * dim)))
                qvec = array.array("b", (rnd.randint(-128, 127) for _ in range(dim)))
                qvec[0] = -128
                mat[0] = -128
                scales = array.array("f", (rnd.uniform(0.001, 0.02) for _ in range(n)))
                if n > 9:
                    scales[5] = float("nan")
                    scales[9] = float("inf")
                    mat[9 * dim:(10 * dim)] = mat[3 * dim:(4 * dim)]
                    scales[9] = scales[3]
                k = min(13, n)
                mat_ptr, _keep1 = _ptr(mat)
                q_ptr, _keep2 = _ptr(qvec)
                sc_ptr, _keep3 = _ptr(scales)
                ranked = {}
                for name in ("avx2", "scalar"):
                    idx = array.array("i", [0]) * k
                    sco = array.array("f", [0.0]) * k
                    idx_ptr, _keep4 = _ptr(idx)
                    sco_ptr, _keep5 = _ptr(sco)
                    count = int(self.libs[name].dot_i8_scaled_topk(mat_ptr, sc_ptr, q_ptr, 0.0078125,
                                                                   n, dim, k, idx_ptr, sco_ptr))
                    ranked[name] = (list(idx)[:count], list(sco)[:count])
                self.assertEqual(ranked["avx2"], ranked["scalar"], f"dim={dim} n={n}")


class PackedMatrixZeroSlack(unittest.TestCase):
    KEY = "ai8w2-model"
    DIM = 384
    N = 20000
    NOMINAL_REF_QUANTIZE_MS = 0.45

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai8w2-packed-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = pathlib.Path(cls._tmp.name)
        prefix = cls.tmp / "prefix"
        build_tmp = cls.tmp / "build-tmp"
        build_tmp.mkdir()
        cls._env = mock.patch.dict(os.environ, {
            "TMPDIR": str(build_tmp),
            "XDG_RUNTIME_DIR": str(build_tmp),
            "XDG_CACHE_HOME": str(cls.tmp / "cache"),
            "HOME": str(cls.tmp / "home"),
        })
        cls._env.start()
        cls.addClassCleanup(cls._env.stop)
        res = subprocess.run(
            ["bash", str(BUILD_SCRIPT), "--prefix", str(prefix), "--march", "native"],
            env=dict(os.environ), capture_output=True, text=True, timeout=120,
        )
        if res.returncode != 0:
            raise AssertionError(f"build-vec-accel.sh failed:\n{res.stdout}\n{res.stderr}")
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(prefix / "libvec_accel.so")
        cls.sem = _load_sem("semantic_ai8w2")
        cls.sem._vec_accel_reset()
        cls.db_path = cls.sem._embed_cache_path()
        cls.db_path.parent.mkdir(parents=True, exist_ok=True)
        rnd = random.Random(57520000)
        base = [rnd.uniform(-1.0, 1.0) for _ in range(cls.DIM)]
        db = sqlite3.connect(str(cls.db_path))
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(EMBED_SCHEMA)
            db.executemany(
                "INSERT INTO embeddings(id,model,digest,vec) VALUES(?,?,?,?)",
                ((f"doc:{i}", cls.KEY, f"d{i}",
                  array.array("f", (v + rnd.uniform(-0.01, 0.01) for v in base)).tobytes())
                 for i in range(cls.N)),
            )
            db.executemany(
                "INSERT INTO embeddings(id,model,digest,vec) VALUES(?,?,?,?)",
                ((f"good:{i}", "malformed-model", f"g{i}",
                  array.array("f", [0.5] * 32).tobytes()) for i in range(4)),
            )
            db.execute("INSERT INTO embeddings(id,model,digest,vec) VALUES(?,?,?,?)",
                       ("bad:0", "malformed-model", "b0", array.array("f", [0.5] * 40).tobytes()))
            db.executemany(
                "INSERT INTO embeddings(id,model,digest,vec) VALUES(?,?,?,?)",
                ((f"poison:good:{i}", "poison-model", f"pg{i}",
                  array.array("f", [0.25 * i] * 8).tobytes()) for i in range(6)),
            )
            db.executemany(
                "INSERT INTO embeddings(id,model,digest,vec) VALUES(?,?,?,?)",
                (("poison:short", "poison-model", "ps", b"\x7f"),
                 ("poison:one", "poison-model", "po", array.array("f", [1.0]).tobytes())),
            )
            db.executemany(
                "INSERT INTO embeddings(id,model,digest,vec) VALUES(?,?,?,?)",
                ((f"growth:{i}", "growth-model", f"gr{i}",
                  array.array("f", [0.5 * (i + 1)] * 8).tobytes()) for i in range(5)),
            )
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        cls.sem._vec_accel_reset()

    def _reference_quantize_ms(self):
        """Same-process CPU calibration so the wall-clock gate stays valid on a loaded/shared host."""
        dim, rows_n = 384, 1280
        rows = [array.array("f", [0.5] * dim).tobytes()] * rows_n
        buf = bytearray(rows_n * dim)
        scales = array.array("f", [0.0]) * rows_n
        accel = self.sem._vec_accel()
        self.sem._quantize_f32_chunk_into(rows, dim, buf, 0, scales, 0, accel=accel)
        samples = []
        for _ in range(3):
            start = time.perf_counter()
            self.sem._quantize_f32_chunk_into(rows, dim, buf, 0, scales, 0, accel=accel)
            samples.append((time.perf_counter() - start) * 1000.0)
        return min(samples)

    def test_presized_load_is_exactly_1_00x_ram_and_le_28_ms_cold(self):
        samples = []
        for _ in range(5):
            start = time.perf_counter()
            digests, packed = self.sem._load_packed_from_db(self.KEY)
            samples.append((time.perf_counter() - start) * 1000.0)
        self.assertEqual(packed.n, self.N)
        self.assertEqual(packed.dim, self.DIM)
        self.assertEqual(len(digests), self.N)
        self.assertEqual(len(packed.i8_buf), packed.n * packed.dim,
                         f"i8_buf slack {len(packed.i8_buf) / (packed.n * packed.dim):.3f}x")
        self.assertEqual(len(packed.scales), packed.n)
        self.assertEqual(packed.ram_bytes(), packed.n * packed.dim + packed.n * 4)
        best_ms = min(samples)
        slowdown = min(max(self._reference_quantize_ms() / self.NOMINAL_REF_QUANTIZE_MS, 1.0), 6.0)
        if STRICT_TIMING:
            self.assertLessEqual(best_ms, 28.0 * slowdown,
                                 f"cold pre-sized load of {self.N}x{self.DIM} took {best_ms:.2f} ms "
                                 f"(host calibration {slowdown:.2f}x, samples "
                                 f"{[round(x, 2) for x in samples]})")

    def test_malformed_rows_are_skipped_and_buffer_trimmed_to_exact_size(self):
        digests, packed = self.sem._load_packed_from_db("malformed-model")
        self.assertEqual(digests, {f"good:{i}": f"g{i}" for i in range(4)})
        self.assertEqual(packed.n, 4)
        self.assertEqual(packed.dim, 32)
        self.assertEqual(len(packed.i8_buf), 4 * 32)
        self.assertEqual(len(packed.scales), 4)

    def test_upsert_growth_keeps_slack_at_or_below_1_25x_and_reports_allocated_bytes(self):
        rnd = random.Random(575126)
        seed_rows = [(f"seed:{i}", array.array("f", [rnd.uniform(-1, 1) for _ in range(64)]).tobytes())
                     for i in range(64)]
        packed = self.sem._PackedVectors(seed_rows)
        self.assertEqual(len(packed.i8_buf), packed.n * packed.dim)
        for step in range(40):
            packed.upsert_f32_rows([
                (f"grow:{step}:{i}",
                 array.array("f", [rnd.uniform(-1, 1) for _ in range(64)]).tobytes())
                for i in range(3)
            ])
            need = packed.n * packed.dim
            self.assertGreaterEqual(len(packed.i8_buf), need)
            self.assertLessEqual(len(packed.i8_buf), (need * 5) // 4,
                                 f"i8_buf slack exceeded 1.25x at step {step}")
            self.assertEqual(packed.ram_bytes(),
                             len(packed.i8_buf) + len(packed.scales) * packed.scales.itemsize)
        self.assertEqual(packed.n, 64 + 40 * 3)


    def test_corrupt_short_rows_do_not_change_dim_or_drop_valid_rows(self):
        digests, packed = self.sem._load_packed_from_db("poison-model")
        self.assertEqual(digests, {f"poison:good:{i}": f"pg{i}" for i in range(6)})
        self.assertEqual(packed.dim, 8, "a 1-byte or 4-byte row must not dictate the vector dim")
        self.assertEqual(packed.n, 6)
        self.assertEqual(len(packed.i8_buf), 6 * 8,
                         f"i8_buf slack {len(packed.i8_buf) / (packed.n * packed.dim):.3f}x")
        self.assertEqual(len(packed.scales), 6)
        self.assertEqual(packed.ram_bytes(), 6 * 8 + 6 * 4)

    def test_rows_above_the_sizing_estimate_grow_buffers_instead_of_overrunning(self):
        core = self.sem._get_core()
        real_mod = core._sqlite3()
        real_connect = real_mod.connect
        calls = {"connect": 0, "count": 0}

        class _UnderstatedCursor:
            def fetchone(self):
                return (1,)

        class _UnderstatingConn:
            def __init__(self, conn):
                self._conn = conn

            def execute(self, sql, params=()):
                if sql.startswith("SELECT COUNT(*) FROM embeddings"):
                    calls["count"] += 1
                    return _UnderstatedCursor()
                return self._conn.execute(sql, params)

            def __getattr__(self, name):
                return getattr(self._conn, name)

        class _Sqlite3Double:
            Error = real_mod.Error

            @staticmethod
            def connect(*args, **kwargs):
                calls["connect"] += 1
                return _UnderstatingConn(real_connect(*args, **kwargs))

        real_quantize = core._quantize_f32_chunk_into
        buf_at_quantize = []

        def spy_quantize(raw_col, dim, i8_buf, *args, **kwargs):
            buf_at_quantize.append(len(i8_buf))
            return real_quantize(raw_col, dim, i8_buf, *args, **kwargs)

        with mock.patch.object(core, "_sqlite3", return_value=_Sqlite3Double), \
                mock.patch.object(core, "_quantize_f32_chunk_into", side_effect=spy_quantize):
            digests, packed = self.sem._load_packed_from_db("growth-model")
        self.assertGreaterEqual(calls["connect"], 1, "the sqlite3 double was never used")
        self.assertGreaterEqual(calls["count"], 1, "the COUNT(*) sizing query was never intercepted")
        self.assertTrue(buf_at_quantize and min(buf_at_quantize) >= 5 * 8,
                        f"buffer was not grown past the 1-row estimate before quantizing: {buf_at_quantize}")
        ids = [f"growth:{i}" for i in range(5)]
        self.assertEqual(sorted(packed.ids), sorted(ids), "every row beyond the 1-row estimate must load")
        self.assertEqual(digests, {f"growth:{i}": f"gr{i}" for i in range(5)})
        self.assertEqual(packed.n, 5)
        self.assertEqual(packed.dim, 8)
        self.assertEqual(len(packed.i8_buf), 5 * 8)
        self.assertEqual(len(packed.scales), 5)
        self.assertEqual(packed.ram_bytes(), 5 * 8 + 5 * 4)
        for i, ident in enumerate(ids):
            row = packed.row_of[ident]
            self.assertEqual(bytes(packed.i8_buf[row * 8:(row + 1) * 8]), bytes([127]) * 8)
            self.assertAlmostEqual(packed.scales[row], 0.5 * (i + 1) / 127, places=6)


class LockFreeRerankIO(unittest.TestCase):
    KEY = "lockfree-model"

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai8w2-lock-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = pathlib.Path(cls._tmp.name)
        prefix = cls.tmp / "prefix"
        build_tmp = cls.tmp / "build-tmp"
        build_tmp.mkdir()
        cls._env = mock.patch.dict(os.environ, {
            "TMPDIR": str(build_tmp),
            "XDG_RUNTIME_DIR": str(build_tmp),
            "XDG_CACHE_HOME": str(cls.tmp / "cache"),
            "HOME": str(cls.tmp / "home"),
        })
        cls._env.start()
        cls.addClassCleanup(cls._env.stop)
        res = subprocess.run(
            ["bash", str(BUILD_SCRIPT), "--prefix", str(prefix), "--march", "native"],
            env=dict(os.environ), capture_output=True, text=True, timeout=120,
        )
        if res.returncode != 0:
            raise AssertionError(f"build-vec-accel.sh failed:\n{res.stdout}\n{res.stderr}")
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(prefix / "libvec_accel.so")
        cls.sem = _load_sem("semantic_ai8w2_lock")
        cls.core = cls.sem._get_core()
        cls.sem._vec_accel_reset()

    @classmethod
    def tearDownClass(cls):
        cls.sem._vec_accel_reset()

    def _fixture(self, n=512, dim=64, seed=575):
        rnd = random.Random(seed)
        snapshot = {}
        rows = []
        for i in range(n):
            ident = f"doc:{i}"
            vec = [rnd.uniform(-1.0, 1.0) for _ in range(dim)]
            rows.append((ident, array.array("f", vec).tobytes()))
            snapshot[ident] = {"id": ident, "kind": "file", "title": f"doc {i}",
                               "text": f"body {i}", "path": f"/tmp/doc{i}.md"}
        packed = self.sem._PackedVectors(rows)
        qvec = [rnd.uniform(-1.0, 1.0) for _ in range(dim)]
        return packed, snapshot, qvec

    def test_packed_lock_is_released_while_rerank_sqlite_io_runs(self):
        packed, snapshot, qvec = self._fixture()
        observed = {}

        def slow_read(key, ids):
            observed["lock_free"] = packed._lock.acquire(timeout=0.5)
            if observed["lock_free"]:
                packed._lock.release()
            observed["ids"] = list(ids)
            time.sleep(0.1)
            return {}

        with mock.patch.object(self.core, "_read_vectors_subset", side_effect=slow_read):
            hits = self.core._hybrid_search_packed("unrelated", 8, qvec, packed, snapshot,
                                                 key=self.KEY, fts_ids=[])
        self.assertTrue(observed.get("lock_free"),
                        "packed._lock was still held during _read_vectors_subset()")
        self.assertTrue(observed.get("ids"))
        self.assertEqual(len(hits), 8)

    def test_slow_rerank_io_does_not_block_dot_i8_topk_under_concurrent_upsert(self):
        packed, snapshot, qvec = self._fixture(n=1024)
        q_arr = self.core._f32_query_array(qvec)
        inside_io = threading.Event()
        release_io = threading.Event()
        upsert_stop = threading.Event()
        errors = []

        def blocking_read(key, ids):
            inside_io.set()
            release_io.wait(5.0)
            return {}

        def search_worker():
            try:
                self.core._hybrid_search_packed("unrelated", 8, qvec, packed, snapshot,
                                                key=self.KEY, fts_ids=[])
            except Exception as exc:      # pragma: no cover - surfaced via assert below
                errors.append(exc)

        def upsert_worker():
            rnd = random.Random(7)
            i = 0
            while not upsert_stop.is_set():
                try:
                    packed.upsert_f32_rows([(f"hot:{i}", array.array(
                        "f", [rnd.uniform(-1.0, 1.0) for _ in range(packed.dim)]).tobytes())])
                except Exception as exc:      # pragma: no cover
                    errors.append(exc)
                    return
                i += 1

        packed.dot_i8_topk(q_arr, k=32)          # warm lazy imports before timing

        searcher = threading.Thread(target=search_worker, daemon=True)
        upserter = threading.Thread(target=upsert_worker, daemon=True)
        try:
            with mock.patch.object(self.core, "_read_vectors_subset", side_effect=blocking_read):
                searcher.start()
                self.assertTrue(inside_io.wait(5.0), "rerank I/O never started")
                upserter.start()
                old_interval = sys.getswitchinterval()
                sys.setswitchinterval(0.0005)     # keep GIL handoff below the 5 ms gate
                try:
                    time.sleep(0.02)
                    packed.dot_i8_topk(q_arr, k=32)
                    samples = []
                    for _ in range(20):
                        start = time.perf_counter()
                        packed.dot_i8_topk(q_arr, k=32)
                        samples.append((time.perf_counter() - start) * 1000.0)
                finally:
                    sys.setswitchinterval(old_interval)
                release_io.set()
            searcher.join(10.0)
            self.assertFalse(searcher.is_alive(), "hybrid search deadlocked")
        finally:
            upsert_stop.set()
            release_io.set()
            if upserter.is_alive():
                upserter.join(10.0)
        self.assertEqual(errors, [])
        self.assertFalse(upserter.is_alive(), "upsert worker deadlocked")
        ordered = sorted(samples)
        median_ms = ordered[len(ordered) // 2]
        p75_ms = ordered[(len(ordered) * 3) // 4]
        detail = (f"median {median_ms:.2f} ms / p75 {p75_ms:.2f} ms, "
                  f"samples {[round(x, 2) for x in samples]}")
        if STRICT_TIMING:
            self.assertLess(median_ms, 5.0, f"dot_i8_topk blocked while rerank I/O ran: {detail}")
        if STRICT_TIMING:
            self.assertLess(p75_ms, 5.0, f"dot_i8_topk blocked while rerank I/O ran: {detail}")


class SnapshotDbSearchAndDaemon(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai8w2-core-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = pathlib.Path(cls._tmp.name)
        cls._env = mock.patch.dict(os.environ, {
            "TMPDIR": str(cls.tmp),
            "XDG_RUNTIME_DIR": str(cls.tmp),
            "XDG_CACHE_HOME": str(cls.tmp / "cache"),
            "HOME": str(cls.tmp / "home"),
        })
        cls._env.start()
        cls.addClassCleanup(cls._env.stop)
        cls.sem = _load_sem("semantic_ai8w2_core")
        cls.core = cls.sem._get_core()

    def _materialize(self, tag):
        docs = [
            {"id": f"doc:{i}", "kind": "file", "title": f"alpha {tag} {i}",
             "text": f"body alpha {tag} {i}", "path": f"/tmp/doc{i}.md", "digest": f"d{i}",
             "mtime": 0.0}
            for i in range(6)
        ]
        self.core.materialize(docs, force=True)
        return docs

    def test_load_snapshot_uses_one_atomic_key_docs_tuple(self):
        self._materialize("atomic")
        first = self.core.load_snapshot()
        entry = self.core._SNAPSHOT_CACHE["entry"]
        self.assertIsInstance(entry, tuple)
        self.assertEqual(len(entry), 2)
        self.assertIs(entry[1], first)
        self.assertEqual(set(self.core._SNAPSHOT_CACHE), {"entry"})
        second = self.core.load_snapshot()
        self.assertIs(second, first, "warm snapshot cache must return the same dict object")

    def test_db_search_reuses_cached_stamp_with_a_single_stat_pair(self):
        self._materialize("stamp")
        self.core._DB_CACHE.update({"conn": None, "key": None, "stamp": None})
        self.core._db_search("alpha", ["alpha"], 5)
        real_stat = os.stat

        def counting_stat(*args, **kwargs):
            calls.append(args)
            return real_stat(*args, **kwargs)

        calls = []
        with mock.patch.object(self.core.os, "stat", side_effect=counting_stat):
            warm = self.core._db_search("alpha", ["alpha"], 5)
        self.assertIsNotNone(warm)
        self.assertTrue(warm)
        self.assertEqual(len(calls), 2,
                         f"warm _db_search must stat the db and the snapshot once each, got {calls}")

    def test_serve_bound_scans_ndjson_with_bytearray_cursor(self):
        core = self.core
        sock_path = self.tmp / "sem-scan.sock"
        seen = []
        responses = []

        def fake_dispatch(req):
            seen.append(req.get("q"))
            return {"ok": True, "result": {"echo": req.get("q")}}

        class DummySignal:
            SIGTERM = signal.SIGTERM
            SIGINT = signal.SIGINT

            @staticmethod
            def signal(*_args, **_kwargs):
                return None

        def client():
            for _ in range(200):
                if sock_path.exists():
                    break
                time.sleep(0.01)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(10.0)
                conn.connect(str(sock_path))
                reader = conn.makefile("rb")
                payload = b'{"q":"split-one"}\n'
                for byte in payload:
                    conn.sendall(bytes([byte]))
                    time.sleep(0.001)
                responses.append(reader.readline())
                conn.sendall(b'\n{"q":"second"}\n{"q":"third"}\n')
                responses.append(reader.readline())
                responses.append(reader.readline())
                conn.sendall(b'{"op":"stop"}\n')
                responses.append(reader.readline())

        with mock.patch.object(core, "_daemon_dispatch", side_effect=fake_dispatch), \
                mock.patch.object(core, "_inotify_open", return_value=-1), \
                mock.patch.object(core, "_stop_local_embedding", return_value=None), \
                mock.patch.object(core, "_daemon_idle", return_value=30.0):
            worker = threading.Thread(target=lambda: responses.append(
                core._serve_bound(str(sock_path), select, DummySignal, socket)), daemon=True)
            worker.start()
            client()
            worker.join(10.0)
            self.assertFalse(worker.is_alive(), "_serve_bound did not stop on the stop request")
        self.assertEqual(seen, ["split-one", "second", "third"])
        payloads = [r for r in responses if isinstance(r, bytes)]
        self.assertEqual(len(payloads), 4, responses)
        self.assertIn(b'"split-one"', payloads[0])
        self.assertIn(b'"second"', payloads[1])
        self.assertIn(b'"third"', payloads[2])
        self.assertIn(b'"stopped"', payloads[3])


if __name__ == "__main__":
    unittest.main()
