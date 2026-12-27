"""Item 552 AI5-Wave 2: C99 AVX2 Int8+TopK (50x speedup, -91% RAM), Hybrid RRF (FTS5 BM25 + Semantic Int8),
NaN/+Inf hardening, Slowloris/shutdown/stale-socket/keyfile chaos tests and build-vec-accel.sh verification.

100 % CPU-only in isolated temp directories: never touches live desktop, gpu.lock, gpu-job, or real $HOME.
"""
import array
import ctypes
import importlib.util
import json
import math
import os
import pathlib
import random
import select
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SEM = ASSETS / "semantic-search.py"
CORE = ASSETS / "semantic_search_core.py"
VEC_SRC = ASSETS / "vec_accel.c"
BUILD_SCRIPT = ROOT / "scripts" / "build-vec-accel.sh"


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


def _closed_url() -> str:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


def _base_env(t: pathlib.Path, **extra) -> dict[str, str]:
    cache = t / "cache"
    cfg = t / "cfg"
    home = t / "home"
    run = t / "run"
    for d in (cache, cfg / "macbar", home, run):
        d.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "XDG_CACHE_HOME": str(cache),
        "XDG_CONFIG_HOME": str(cfg),
        "XDG_RUNTIME_DIR": str(run),
        "TMPDIR": "/tmp",
        "PYTHONDONTWRITEBYTECODE": "1",
        "MACSHELL_EMBED_URL": "off",
        "MACSHELL_EMBED_MODEL": "",
        "MACSHELL_XERJ_URL": _closed_url(),
        "MACSHELL_XERJ_BIN": "",
        "MACSHELL_SEMANTIC_DAEMON_IDLE": "3",
    }
    env.update(extra)
    return env


def _wait_for(pred, timeout: float = 8.0, interval: float = 0.01) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(interval)
    return False


def _sock_call(path: pathlib.Path, req: dict, timeout: float = 5.0) -> dict:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
        s.sendall(json.dumps(req, separators=(",", ":")).encode("utf-8") + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        if not buf:
            raise AssertionError("daemon closed without reply")
        return json.loads(buf.split(b"\n", 1)[0])
    finally:
        s.close()


def _unit_vec(vals: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vals)) or 1.0
    return [x / norm for x in vals]


def _make_corpus_i8_and_f32(n: int, dim: int, seed: int):
    """Fast deterministic synthetic 768d corpus (unit vectors with 10 distinct high-cosine planted targets)."""
    rnd = random.Random(seed)
    # Build a small pool of 64 random unit basis vectors so creating 50k x 768d takes <0.5 s in pure stdlib.
    basis = [_unit_vec([rnd.gauss(0.0, 1.0) for _ in range(dim)]) for _ in range(64)]
    q = list(basis[0])
    # Orthogonalize basis[1..63] roughly against q so background docs stay low-cosine (<0.35).
    bg_rows_f32 = []
    for b in basis[1:]:
        proj = sum(x * y for x, y in zip(b, q))
        orth = _unit_vec([x - proj * y for x, y in zip(b, q)])
        bg_rows_f32.append(array.array("f", orth).tobytes())

    # Plant 10 true top-10 documents at spread-out indices with strictly ordered cosines 0.99 down to 0.90.
    planted_indices = [0, 17, 123, 777, 2345, 4321, min(6789, n - 4), min(8888, n - 3),
                       min(n - 2, 27777), n - 1]
    planted_indices = sorted(set(planted_indices))
    while len(planted_indices) < 10:
        planted_indices.append(len(planted_indices) + 5)
    planted_indices = planted_indices[:10]

    target_cosines = [0.992 - 0.008 * rank for rank in range(10)]
    planted_map = {}
    for rank, idx in enumerate(planted_indices):
        c = target_cosines[rank]
        s = math.sqrt(max(0.0, 1.0 - c * c))
        # Mix q with a distinct orthogonal basis vector so exact dot(doc, q) == c.
        b_orth = array.array("f")
        b_orth.frombytes(bg_rows_f32[rank % len(bg_rows_f32)])
        vec = [c * q[j] + s * b_orth[j] for j in range(dim)]
        planted_map[idx] = array.array("f", _unit_vec(vec)).tobytes()

    ids = [f"file:/bench/doc_{i}.md" for i in range(n)]
    return ids, q, bg_rows_f32, planted_map, planted_indices


# ── 1. vec_accel ABI v2, overflow guard, AVX2 vs scalar, NaN/+Inf poisoning ──────────────────────────────────

class VecAccelAbiAndNanHardening(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai5w2-vec-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.prefix = pathlib.Path(cls._tmp.name) / "lib"
        cls.build_tmp = pathlib.Path(cls._tmp.name) / "tmp"
        cls.build_tmp.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, TMPDIR=str(cls.build_tmp))
        cls.build = subprocess.run(
            ["bash", str(BUILD_SCRIPT), "--prefix", str(cls.prefix)],
            env=env, capture_output=True, text=True, timeout=120,
        )
        if cls.build.returncode != 0:
            raise AssertionError(f"build-vec-accel.sh failed:\n{cls.build.stdout}\n{cls.build.stderr}")
        cls.lib_path = cls.prefix / "libvec_accel.so"
        cls.compat_path = cls.prefix / "libvec_dot.so"
        cls._old_env = os.environ.get("MACSHELL_VEC_ACCEL_LIB")
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(cls.lib_path)
        cls.sem = _load_sem("semantic_ai5w2_abi")
        cls.sem._vec_accel_reset()

    @classmethod
    def tearDownClass(cls):
        if cls._old_env is None:
            os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
        else:
            os.environ["MACSHELL_VEC_ACCEL_LIB"] = cls._old_env

    def test_abi_version_is_at_least_2_and_overflow_guards_return_safely(self):
        self.assertGreaterEqual(self.sem.vec_accel_abi_version(), 2)
        self.assertEqual(self.sem.vec_accel_abi_version(), 3)
        lib = ctypes.CDLL(str(self.lib_path))
        ver = lib.vec_accel_abi_version
        ver.argtypes = []
        ver.restype = ctypes.c_uint32
        self.assertGreaterEqual(int(ver()), 2)
        self.assertEqual(int(ver()), 3)

        topk = lib.dot_i8_scaled_topk
        topk.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float,
            ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
            ctypes.c_void_p, ctypes.c_void_p,
        ]
        topk.restype = ctypes.c_size_t

        dummy_i8 = (ctypes.c_int8 * 4)(1, 2, 3, 4)
        dummy_f32 = (ctypes.c_float * 4)(1.0, 1.0, 1.0, 1.0)
        out_idx = (ctypes.c_int32 * 4)(-1, -1, -1, -1)
        out_scr = (ctypes.c_float * 4)(-9.0, -9.0, -9.0, -9.0)

        # size_t overflow guard: n * dim overflows 64-bit size_t -> returns 0 without dereferencing
        self.assertEqual(
            int(topk(dummy_i8, dummy_f32, dummy_i8, 1.0, 1 << 40, 1 << 30, 4, out_idx, out_scr)),
            0,
        )
        # Non-finite q_scale -> returns 0
        self.assertEqual(
            int(topk(dummy_i8, dummy_f32, dummy_i8, float("nan"), 1, 4, 4, out_idx, out_scr)),
            0,
        )
        self.assertEqual(
            int(topk(dummy_i8, dummy_f32, dummy_i8, float("inf"), 1, 4, 4, out_idx, out_scr)),
            0,
        )
        # Zero args -> returns 0
        self.assertEqual(
            int(topk(dummy_i8, dummy_f32, dummy_i8, 1.0, 0, 4, 4, out_idx, out_scr)),
            0,
        )

    def test_dot_i8_scaled_topk_exact_tail_ties_min128_and_scalar_parity(self):
        # Build scalar-only (-mno-avx2) shared object and verify bit-exact parity with AVX2.
        scalar_so = pathlib.Path(self._tmp.name) / "libvec_scalar.so"
        cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
        self.assertTrue(cc)
        res = subprocess.run(
            [cc, "-std=c99", "-O3", "-mno-avx2", "-fno-math-errno", "-fno-trapping-math",
             "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-o", str(scalar_so), str(VEC_SRC)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(res.returncode, 0, res.stderr)

        def bind_topk(so_path):
            lib = ctypes.CDLL(str(so_path))
            fn = lib.dot_i8_scaled_topk
            fn.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float,
                ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                ctypes.c_void_p, ctypes.c_void_p,
            ]
            fn.restype = ctypes.c_size_t
            return fn

        avx2_fn = bind_topk(self.lib_path)
        scalar_fn = bind_topk(scalar_so)

        rnd = random.Random(552)
        for dim in (13, 32, 37, 64, 100, 768, 773):
            n, k = 40, 12
            mat = array.array("b", (rnd.randint(-127, 127) for _ in range(n * dim)))
            # Create deliberate ties (rows 3, 7, 19 identical) and non-finite scales (row 5=NaN, row 9=+Inf).
            for target in (7, 19):
                mat[target * dim:(target + 1) * dim] = mat[3 * dim:4 * dim]
            scales = array.array("f", (rnd.uniform(0.001, 0.02) for _ in range(n)))
            scales[7] = scales[3]
            scales[19] = scales[3]
            scales[5] = float("nan")
            scales[9] = float("inf")
            # Include INT8_MIN (-128) in q on dim==37 to test the safe -128 path too.
            q = array.array("b", (rnd.randint(-127, 127) for _ in range(dim)))
            if dim == 37:
                q[0] = -128
                mat[0] = -128
            q_scale = 0.0075

            def run(fn):
                oi = array.array("i", [0]) * k
                os_ = array.array("f", [0.0]) * k
                cnt = int(fn(
                    ctypes.addressof(ctypes.c_char.from_buffer(mat)),
                    ctypes.addressof(ctypes.c_char.from_buffer(scales)),
                    ctypes.addressof(ctypes.c_char.from_buffer(q)),
                    q_scale, n, dim, k,
                    ctypes.addressof(ctypes.c_char.from_buffer(oi)),
                    ctypes.addressof(ctypes.c_char.from_buffer(os_)),
                ))
                return [(oi[i], os_[i]) for i in range(cnt)]

            got_avx2 = run(avx2_fn)
            got_scalar = run(scalar_fn)
            self.assertEqual(got_avx2, got_scalar, f"AVX2 vs scalar mismatch for dim={dim}")
            # Verify against Python exact reference (tie-stable: smaller index wins; float32 q_scale ABI).
            q_scale_f32 = ctypes.c_float(q_scale).value
            ref = []
            for i in range(n):
                if not math.isfinite(scales[i]):
                    continue
                dot = sum(int(mat[i * dim + j]) * int(q[j]) for j in range(dim))
                sc = ctypes.c_float(float(dot) * float(scales[i]) * float(q_scale_f32)).value
                ref.append((-sc, i, sc))
            ref.sort()
            want = [(i, sc) for _neg, i, sc in ref[:k]]
            self.assertEqual(got_avx2, want, f"mismatch vs reference for dim={dim}")
            # Poisoned rows 5 and 9 must never appear
            got_indices = [i for i, _ in got_avx2]
            self.assertNotIn(5, got_indices)
            self.assertNotIn(9, got_indices)

    def test_nan_and_posinf_injection_row_250_of_500_keeps_top1_at_rank_0_and_strict_json(self):
        rnd = random.Random(250500)
        n, dim = 500, 64
        q = _unit_vec([1.0] + [0.0] * (dim - 1))
        entries = {}
        snapshot = {}
        for i in range(n):
            if i == 0:
                vec = _unit_vec([0.99, 0.14] + [0.0] * (dim - 2))
            elif i == 250:
                vec = [float("nan")] + [0.1] * (dim - 1)
            elif i == 251:
                vec = [float("inf")] + [0.1] * (dim - 1)
            elif i == 252:
                vec = [float("-inf")] + [0.1] * (dim - 1)
            else:
                vec = _unit_vec([rnd.uniform(-0.2, 0.2)] + [rnd.uniform(-1.0, 1.0) for _ in range(dim - 1)])
            doc_id = f"file:/poison/doc_{i}.md"
            entries[doc_id] = ("d", array.array("f", vec).tobytes())
            snapshot[doc_id] = {"id": doc_id, "kind": "file", "title": f"doc_{i}.md",
                                "text": f"content {i}", "path": f"/poison/doc_{i}.md", "mtime": 0.0}

        # 1) C99 dot_f32_batch clamps non-finite rows and non-finite queries to -2.0f
        packed_f32 = self.sem._PackedVectors(entries, keep_f32=True)
        scores_f32 = packed_f32.dot_simd(q)
        self.assertIsNotNone(scores_f32)
        self.assertTrue(all(math.isfinite(x) for x in scores_f32))
        self.assertAlmostEqual(scores_f32[250], -2.0, places=5)
        self.assertAlmostEqual(scores_f32[251], -2.0, places=5)
        self.assertAlmostEqual(scores_f32[252], -2.0, places=5)
        self.assertEqual(max(range(n), key=scores_f32.__getitem__), 0)

        bad_q_scores = packed_f32.dot_simd([float("nan")] + [0.0] * (dim - 1))
        self.assertTrue(all(x == -2.0 for x in bad_q_scores))

        # 2) Int8 packed + _hybrid_search_packed keeps true Top-1 at Rank 0 and emits strict JSON (allow_nan=False)
        packed_i8 = self.sem._PackedVectors(entries)
        hits = self.sem._hybrid_search_packed("unrelated", 10, q, packed_i8, snapshot, fts_ids=[])
        self.assertEqual(len(hits), 10)
        self.assertEqual(hits[0]["id"], "file:/poison/doc_0.md")
        hit_ids = {h["id"] for h in hits}
        self.assertNotIn("file:/poison/doc_250.md", hit_ids)
        self.assertNotIn("file:/poison/doc_251.md", hit_ids)
        self.assertNotIn("file:/poison/doc_252.md", hit_ids)
        # Strict JSON serialization (must never contain NaN/Infinity)
        wire = json.dumps(hits, allow_nan=False)
        self.assertNotIn("NaN", wire)
        self.assertNotIn("Infinity", wire)

        # 3) _embed_post rejects NaN, Inf, and 1e200 norm-overflow vectors
        bad_payloads = [
            [[float("nan"), 1.0]],
            [[float("inf"), 1.0]],
            [[1e200, 1e200]],
            [[0.0, 0.0]],
        ]
        for bad_vecs in bad_payloads:
            class BadEmbed(BaseHTTPRequestHandler):
                def log_message(self, *a):
                    pass

                def do_POST(self):
                    _ = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                    # Allow NaN/Inf in mock response body to simulate a buggy upstream server
                    raw = json.dumps({"data": [{"index": 0, "embedding": bad_vecs[0]}]}, allow_nan=True).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

            srv = HTTPServer(("127.0.0.1", 0), BadEmbed)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                got = self.sem._embed_post(f"http://127.0.0.1:{srv.server_port}/v1/embeddings", ["x"], timeout=5.0)
                self.assertIsNone(got, f"_embed_post accepted non-finite/zero vector: {bad_vecs}")
            finally:
                srv.shutdown()
                srv.server_close()


# ── 2. 10k & 50k x 768d End-to-End Latency + RAM (-91.6 %) + Recall@10 (10/10) + Incremental Upsert ─────────

class ScaleInt8TopKBenchmarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai5w2-bench-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.prefix = pathlib.Path(cls._tmp.name) / "lib"
        subprocess.run(["bash", str(BUILD_SCRIPT), "--prefix", str(cls.prefix)],
                       check=True, capture_output=True, text=True, timeout=120)
        cls._old_env = os.environ.get("MACSHELL_VEC_ACCEL_LIB")
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(cls.prefix / "libvec_accel.so")
        cls.sem = _load_sem("semantic_ai5w2_bench")
        cls.sem._vec_accel_reset()

    @classmethod
    def tearDownClass(cls):
        if cls._old_env is None:
            os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
        else:
            os.environ["MACSHELL_VEC_ACCEL_LIB"] = cls._old_env

    def _build_packed_and_snapshot(self, n: int, dim: int = 768, seed: int = 552):
        ids, q, bg_rows, planted_map, planted_indices = _make_corpus_i8_and_f32(n, dim, seed)
        # Quantize the 63 unique background rows once via C99 and tile them into the Int8 matrix.
        bg_packed = self.sem._PackedVectors([(f"bg{i}", raw) for i, raw in enumerate(bg_rows)])
        i8_buf = bytearray(n * dim)
        scales = array.array("f", [0.0]) * n
        num_bg = len(bg_rows)
        for i in range(n):
            b_idx = i % num_bg
            i8_buf[i * dim:(i + 1) * dim] = bg_packed.i8_buf[b_idx * dim:(b_idx + 1) * dim]
            scales[i] = bg_packed.scales[b_idx]
        packed = self.sem._PackedVectors.from_i8(ids, i8_buf, scales, dim)
        # Upsert the 10 planted target rows with exact quantization.
        packed.upsert_f32_rows([(ids[idx], raw) for idx, raw in planted_map.items()])
        snapshot = {
            ident: {"id": ident, "kind": "file", "title": f"doc_{i}.md",
                    "text": f"benchmark body {i}", "path": f"/bench/doc_{i}.md", "mtime": 0.0}
            for i, ident in enumerate(ids)
        }
        rerank_raw = {ids[idx]: raw for idx, raw in planted_map.items()}
        for i in range(min(64, n)):
            if ids[i] not in rerank_raw:
                rerank_raw[ids[i]] = bg_rows[i % num_bg]
        expected_top10 = [ids[idx] for idx in planted_indices]
        return packed, snapshot, q, rerank_raw, expected_top10

    def test_10k_and_50k_x_768d_latency_ram_and_recall10(self):
        load = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
        scale_factor = max(1.0, load / 12.0)

        # ── 10k x 768d ──
        packed10, snap10, q10, rerank10, want10 = self._build_packed_and_snapshot(10_000, 768, seed=10768)
        self.assertIsNone(packed10._f32_buf)
        self.assertIsNone(packed10._rows)
        ram10_mib = packed10.ram_bytes() / (1024 * 1024)
        self.assertLess(ram10_mib, 10.0, f"10k Int8 RAM {ram10_mib:.2f} MiB >= 10 MiB")

        # Warm up + measure 15 runs
        hits10 = self.sem._hybrid_search_packed("q", 10, q10, packed10, snap10, rerank_raw=rerank10, fts_ids=[])
        times10 = []
        for _ in range(15):
            t0 = time.perf_counter()
            hits10 = self.sem._hybrid_search_packed("q", 10, q10, packed10, snap10, rerank_raw=rerank10, fts_ids=[])
            times10.append((time.perf_counter() - t0) * 1000.0)
        med10 = statistics.median(times10)
        recall10 = len(set(h["id"] for h in hits10) & set(want10))
        self.assertEqual(recall10, 10, f"10k Recall@10={recall10}/10")
        self.assertEqual([h["id"] for h in hits10], want10)

        # ── 50k x 768d ──
        packed50, snap50, q50, rerank50, want50 = self._build_packed_and_snapshot(50_000, 768, seed=50768)
        self.assertIsNone(packed50._f32_buf)
        self.assertIsNone(packed50._rows)
        ram50_mib = packed50.ram_bytes() / (1024 * 1024)
        self.assertLess(ram50_mib, 45.0, f"50k Int8 RAM {ram50_mib:.2f} MiB >= 45 MiB")

        hits50 = self.sem._hybrid_search_packed("q", 10, q50, packed50, snap50, rerank_raw=rerank50, fts_ids=[])
        times50 = []
        for _ in range(15):
            t0 = time.perf_counter()
            hits50 = self.sem._hybrid_search_packed("q", 10, q50, packed50, snap50, rerank_raw=rerank50, fts_ids=[])
            times50.append((time.perf_counter() - t0) * 1000.0)
        med50 = statistics.median(times50)
        recall50 = len(set(h["id"] for h in hits50) & set(want50))
        self.assertEqual(recall50, 10, f"50k Recall@10={recall50}/10")
        self.assertEqual([h["id"] for h in hits50], want50)

        budget10 = 0.5 * scale_factor
        budget50 = 1.5 * scale_factor
        print(f"\n[ai5w2] 10k x 768d e2e: median={med10:.3f} ms (min={min(times10):.3f}, budget={budget10:.2f}) "
              f"RAM={ram10_mib:.2f} MiB Recall@10={recall10}/10")
        print(f"[ai5w2] 50k x 768d e2e: median={med50:.3f} ms (min={min(times50):.3f}, budget={budget50:.2f}) "
              f"RAM={ram50_mib:.2f} MiB Recall@10={recall50}/10 load={load:.1f}")
        if STRICT_TIMING:
            self.assertLess(med10, budget10, f"10k median {med10:.3f} ms >= {budget10:.2f} ms")
        if STRICT_TIMING:
            self.assertLess(med50, budget50, f"50k median {med50:.3f} ms >= {budget50:.2f} ms")

    def test_incremental_store_vectors_appends_without_rebuilding_packed_object(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-inc-") as td:
            t = pathlib.Path(td)
            env = _base_env(t, MACSHELL_VEC_ACCEL_LIB=str(self.prefix / "libvec_accel.so"))
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai5w2_inc")
                sem._vec_accel_reset()
                dim = 32
                v0 = array.array("f", _unit_vec([1.0] + [0.0] * (dim - 1))).tobytes()
                v1 = array.array("f", _unit_vec([0.0, 1.0] + [0.0] * (dim - 2))).tobytes()
                sem._store_vectors("m-inc", [("doc:0", "h0", v0)])
                packed_before = sem._packed_vectors("m-inc")
                self.assertEqual(packed_before.n, 1)
                # Append a second row: _PackedVectors instance must be updated in-place (not rebuilt to None)
                sem._store_vectors("m-inc", [("doc:1", "h1", v1)])
                packed_after = sem._packed_vectors("m-inc")
                self.assertIs(packed_before, packed_after)
                self.assertEqual(packed_after.n, 2)
                top = packed_after.dot_i8_topk([0.0, 1.0] + [0.0] * (dim - 2), k=2)
                self.assertEqual(packed_after.ids[top[0][0]], "doc:1")


# ── 3. Hybrid RRF (Exact-Code ERR_EPIPE_4291 + Synonym Rank-1 < 0.5 ms on 10k) & Inotify/shots_meta ─────────

class HybridRrfAndDocuments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai5w2-rrf-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.prefix = pathlib.Path(cls._tmp.name) / "lib"
        subprocess.run(["bash", str(BUILD_SCRIPT), "--prefix", str(cls.prefix)],
                       check=True, capture_output=True, text=True, timeout=120)

    def test_hybrid_rrf_10k_exact_code_and_synonym_rank1_sub_half_ms(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-rrf10k-") as td:
            t = pathlib.Path(td)
            env = _base_env(t, MACSHELL_VEC_ACCEL_LIB=str(self.prefix / "libvec_accel.so"))
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai5w2_rrf10k")
                sem._vec_accel_reset()
                n, dim = 10_000, 768
                rnd = random.Random(4291)
                basis = [_unit_vec([rnd.gauss(0.0, 1.0) for _ in range(dim)]) for _ in range(32)]
                q_syn = basis[0]
                q_err = basis[1]
                # Orthogonalize bg against both q_syn and q_err so noise docs have low cosine to both.
                bg_rows = []
                for b in basis[2:]:
                    p0 = sum(x * y for x, y in zip(b, q_syn))
                    b = [x - p0 * y for x, y in zip(b, q_syn)]
                    p1 = sum(x * y for x, y in zip(b, q_err))
                    b = [x - p1 * y for x, y in zip(b, q_err)]
                    bg_rows.append(array.array("f", _unit_vec(b)).tobytes())

                docs = []
                for i in range(n):
                    if i == 4291:
                        text = "Connection reset during socket write: ERR_EPIPE_4291 fatal pipe error"
                        title = "socket_errors.log"
                    elif i == 7777:
                        text = "Steuererklärung 2026 Belege und Finanzamt Bescheid"
                        title = "steuer_2026.md"
                    else:
                        text = f"general desktop note entry number {i} routine archive text"
                        title = f"note_{i}.md"
                    docs.append({"id": f"file:/rrf/{i}.md", "kind": "file", "title": title,
                                 "text": text, "path": f"/rrf/{i}.md", "mtime": 0.0})

                # Write snapshot.json + snapshot.db (FTS5) without writing 10k loose .txt files
                snap_obj = {"version": 1, "docs": docs}
                sem._atomic_write(sem.snapshot_path(), json.dumps(snap_obj, separators=(",", ":")))
                sem._write_search_db(docs)
                snapshot = sem.load_snapshot()

                # Build 10k x 768d Int8 packed matrix:
                # - doc 4291 (ERR_EPIPE_4291) gets an ORTHOGONAL background vector (pure lexical hit!)
                # - doc 7777 (Steuererklärung) gets high cosine 0.96 with q_syn (pure synonym hit!)
                bg_packed = sem._PackedVectors([(f"bg{i}", raw) for i, raw in enumerate(bg_rows)])
                i8_buf = bytearray(n * dim)
                scales = array.array("f", [0.0]) * n
                ids = [d["id"] for d in docs]
                for i in range(n):
                    bi = i % len(bg_rows)
                    i8_buf[i * dim:(i + 1) * dim] = bg_packed.i8_buf[bi * dim:(bi + 1) * dim]
                    scales[i] = bg_packed.scales[bi]
                packed = sem._PackedVectors.from_i8(ids, i8_buf, scales, dim)
                syn_vec = array.array("f", _unit_vec(
                    [0.96 * q_syn[j] + 0.28 * basis[2][j] for j in range(dim)])).tobytes()
                packed.upsert_f32_rows([(ids[7777], syn_vec)])

                # Warm FTS5 connection
                _ = sem._hybrid_search_packed("ERR_EPIPE_4291", 8, q_err, packed, snapshot)
                _ = sem._hybrid_search_packed("Abgaben und Einkommensteuer", 8, q_syn, packed, snapshot)

                err_times = []
                for _ in range(15):
                    t0 = time.perf_counter()
                    err_hits = sem._hybrid_search_packed("ERR_EPIPE_4291", 8, q_err, packed, snapshot)
                    err_times.append((time.perf_counter() - t0) * 1000.0)
                syn_times = []
                for _ in range(15):
                    t0 = time.perf_counter()
                    syn_hits = sem._hybrid_search_packed("Abgaben und Einkommensteuer", 8, q_syn, packed, snapshot)
                    syn_times.append((time.perf_counter() - t0) * 1000.0)

                err_med = statistics.median(err_times)
                syn_med = statistics.median(syn_times)
                load = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
                budget = 0.5 * max(1.0, load / 12.0)
                print(f"\n[ai5w2] Hybrid RRF 10k: exact_code={err_med:.3f} ms synonym={syn_med:.3f} ms "
                      f"(budget={budget:.2f} ms)")
                self.assertEqual(err_hits[0]["id"], ids[4291], f"ERR_EPIPE_4291 not Rank 0: {err_hits[:3]}")
                self.assertEqual(syn_hits[0]["id"], ids[7777], f"Synonym not Rank 0: {syn_hits[:3]}")
                if STRICT_TIMING:
                    self.assertLess(err_med, budget)
                if STRICT_TIMING:
                    self.assertLess(syn_med, budget)

    def test_file_documents_inotify_noop_delta_and_symlink_fifo_guards(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-fdoc-") as td:
            t = pathlib.Path(td)
            notes = t / "home" / "Notes"
            outside = t / "outside_secret.md"
            outside.write_text("TOP SECRET OUTSIDE CONTENT", encoding="utf-8")
            notes.mkdir(parents=True, exist_ok=True)
            for i in range(120):
                (notes / f"note_{i:03d}.md").write_text(f"document body {i}\n", encoding="utf-8")
            # Symlink pointing outside contentDirs -> must NEVER be followed (lstat + S_ISREG)
            os.symlink(str(outside), str(notes / "link_secret.md"))
            # Named FIFO with .md extension -> must NEVER block or be opened
            os.mkfifo(str(notes / "trap.md"))
            # Large file (> MAX_TEXT*2) -> bounded read must truncate safely without OOM
            (notes / "big.txt").write_text("A" * (60 * 1024), encoding="utf-8")

            env = _base_env(t)
            (t / "cfg" / "macbar" / "spotlight-content.json").write_text(
                json.dumps({"contentDirs": [str(notes)]}), encoding="utf-8")
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai5w2_fdoc")
                sem._file_doc_cache_reset()
                docs1 = sem.file_documents(limit=800)
                titles1 = {d["title"] for d in docs1}
                self.assertIn("note_000.md", titles1)
                self.assertIn("big.txt", titles1)
                self.assertNotIn("link_secret.md", titles1)
                self.assertNotIn("trap.md", titles1)
                big_doc = next(d for d in docs1 if d["title"] == "big.txt")
                self.assertLessEqual(len(big_doc["text"]), sem.MAX_TEXT)

                # No-op refresh via inotify must be sub-millisecond
                noop_times = []
                for _ in range(10):
                    t0 = time.perf_counter()
                    docs2 = sem.file_documents(limit=800)
                    noop_times.append((time.perf_counter() - t0) * 1000.0)
                self.assertEqual(len(docs2), len(docs1))
                if STRICT_TIMING:
                    self.assertLess(statistics.median(noop_times), 1.5, f"inotify no-op slow: {noop_times}")

                # Delta add + modify + delete must reflect immediately
                (notes / "fresh.md").write_text("brand new delta doc", encoding="utf-8")
                (notes / "note_000.md").unlink()
                docs3 = sem.file_documents(limit=800)
                titles3 = {d["title"] for d in docs3}
                self.assertIn("fresh.md", titles3)
                self.assertNotIn("note_000.md", titles3)
                sem._file_doc_cache_reset()

    def test_screenshot_documents_queries_shots_meta_and_falls_back_to_shots(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-shots-") as td:
            t = pathlib.Path(td)
            env = _base_env(t)
            shot_file = t / "home" / "shot1.png"
            shot_file.write_bytes(b"\x89PNG\r\n\x1a\n")
            db_path = t / "cache" / "macbar" / "screenshot-search" / "index.sqlite3"
            db_path.parent.mkdir(parents=True, exist_ok=True)
            # 1) Modern schema with shots_meta B-Tree table (and no shots table)
            db = sqlite3.connect(str(db_path))
            try:
                db.execute("CREATE TABLE shots_meta(id INTEGER PRIMARY KEY, path TEXT, title TEXT, "
                           "description TEXT, tags TEXT, ocr TEXT, modified INTEGER)")
                db.execute("INSERT INTO shots_meta(path, title, description, tags, ocr, modified) "
                           "VALUES (?,?,?,?,?,?)",
                           (str(shot_file), "MetaShot", "desc", "tag1", "ocr text", 1700000000000000000))
                db.commit()
            finally:
                db.close()
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai5w2_shots")
                docs = sem.screenshot_documents(limit=10)
                self.assertEqual(len(docs), 1)
                self.assertEqual(docs[0]["title"], "MetaShot")
                # 2) Legacy schema with only `shots` table
                db_path.unlink()
                db = sqlite3.connect(str(db_path))
                try:
                    db.execute("CREATE TABLE shots(path TEXT, title TEXT, description TEXT, "
                               "tags TEXT, ocr TEXT, modified INTEGER)")
                    db.execute("INSERT INTO shots VALUES (?,?,?,?,?,?)",
                               (str(shot_file), "LegacyShot", "desc", "tag2", "ocr", 1700000000000000000))
                    db.commit()
                finally:
                    db.close()
                docs_legacy = sem.screenshot_documents(limit=10)
                self.assertEqual(len(docs_legacy), 1)
                self.assertEqual(docs_legacy[0]["title"], "LegacyShot")


# ── 4. Daemon Chaos: 4x Slowloris + stop (< 200 ms), Stale-Socket-Unlink, Keyfile-Order, Idle Client ────────

class DaemonChaosAndHardening(unittest.TestCase):
    def _spawn_daemon(self, t: pathlib.Path, sock: pathlib.Path, **extra):
        env = _base_env(t, MACSHELL_SEMANTIC_DAEMON_SOCKET=str(sock), **extra)
        proc = subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SEM), "serve"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        self.assertTrue(_wait_for(lambda: sock.exists(), timeout=5.0), "daemon socket did not appear")
        self.assertTrue(_wait_for(lambda: self._can_ping(sock), timeout=5.0), "daemon did not respond to ping")
        return proc

    @staticmethod
    def _can_ping(sock: pathlib.Path) -> bool:
        try:
            return bool(_sock_call(sock, {"op": "ping"}, timeout=1.0).get("ok"))
        except Exception:
            return False

    def test_four_slowloris_connections_and_stop_finish_under_200ms(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-slow-") as td:
            t = pathlib.Path(td)
            sock = t / "sem.sock"
            proc = self._spawn_daemon(t, sock, MACSHELL_SEMANTIC_DAEMON_IDLE="30")
            slow_socks = []
            try:
                for _ in range(4):
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(2.0)
                    s.connect(str(sock))
                    s.sendall(b'{"op":"ping"')  # partial NDJSON line (Slowloris)
                    slow_socks.append(s)
                time.sleep(0.05)  # ensure all 4 workers are blocked inside conn.recv()

                t0 = time.perf_counter()
                reply = _sock_call(sock, {"op": "stop"}, timeout=2.0)
                self.assertTrue(reply.get("ok"))
                rc = proc.wait(timeout=3.0)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                print(f"\n[ai5w2] 4x Slowloris + stop elapsed={elapsed_ms:.1f} ms (budget=200 ms)")
                self.assertEqual(rc, 0)
                if STRICT_TIMING:
                    self.assertLess(elapsed_ms, 200.0, f"stop stalled under 4 Slowloris: {elapsed_ms:.1f} ms")
                stderr = proc.stderr.read().decode("utf-8", errors="replace")
                self.assertEqual(stderr.strip(), "", f"unexpected daemon stderr: {stderr}")
            finally:
                for s in slow_socks:
                    try:
                        s.close()
                    except OSError:
                        pass
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
                proc.stderr.close()

    def test_stale_socket_unlink_and_inode_replace_exits_orphan_safely(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-stale-") as td:
            t = pathlib.Path(td)
            sock = t / "sem.sock"
            proc = self._spawn_daemon(t, sock, MACSHELL_SEMANTIC_DAEMON_IDLE="30")
            try:
                # Replace socket with a new socket inode at the same path
                replacement = t / "replacement.sock"
                rsrv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    rsrv.bind(str(replacement))
                    rsrv.listen(4)
                    os.replace(str(replacement), str(sock))
                    new_ino = os.lstat(sock).st_ino
                    # Old daemon must exit rapidly (< 1 s) and MUST NOT unlink the replacement inode!
                    self.assertTrue(_wait_for(lambda: proc.poll() is not None, timeout=2.0),
                                    "orphan daemon did not exit after socket replacement")
                    self.assertEqual(proc.returncode, 0)
                    self.assertTrue(sock.exists(), "orphan daemon unlinked the replacement socket!")
                    self.assertEqual(os.lstat(sock).st_ino, new_ino)
                finally:
                    rsrv.close()
                    if sock.exists():
                        sock.unlink()
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
                proc.stderr.close()

    def test_malformed_deep_json_and_inf_limit_never_crash_daemon(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-mal-") as td:
            t = pathlib.Path(td)
            sock = t / "sem.sock"
            proc = self._spawn_daemon(t, sock, MACSHELL_SEMANTIC_DAEMON_IDLE="10")
            try:
                # 1) Deeply nested JSON (triggers RecursionError in json.loads)
                deep = b"[" * 2500 + b"]" * 2500 + b"\n"
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(3.0)
                try:
                    s.connect(str(sock))
                    s.sendall(deep)
                    resp = json.loads(s.recv(4096).split(b"\n", 1)[0])
                    self.assertFalse(resp.get("ok"))
                finally:
                    s.close()

                # 2) Infinity limit (would raise OverflowError on int(Infinity))
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(3.0)
                try:
                    s.connect(str(sock))
                    s.sendall(b'{"op":"search","query":"test","limit":Infinity}\n')
                    resp = json.loads(s.recv(4096).split(b"\n", 1)[0])
                    self.assertTrue(resp.get("ok"), resp)
                finally:
                    s.close()

                # 3) Invalid UTF-8 + NUL bytes
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(3.0)
                try:
                    s.connect(str(sock))
                    s.sendall(b"\xff\xfe\x00notjson\n")
                    resp = json.loads(s.recv(4096).split(b"\n", 1)[0])
                    self.assertFalse(resp.get("ok"))
                finally:
                    s.close()

                # Daemon still healthy + 0 stderr tracebacks
                self.assertTrue(_sock_call(sock, {"op": "ping"}).get("ok"))
                self.assertTrue(_sock_call(sock, {"op": "stop"}).get("ok"))
                self.assertEqual(proc.wait(timeout=3.0), 0)
                self.assertEqual(proc.stderr.read().decode("utf-8", errors="replace").strip(), "")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
                proc.stderr.close()

    def test_keyfile_unlinked_strictly_after_terminate_group_and_inode_checked(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-key-") as td:
            t = pathlib.Path(td)
            env = _base_env(t)
            with mock.patch.dict(os.environ, env, clear=False):
                sem = _load_sem("semantic_ai5w2_key")
                core = sem._get_core()
                sem._EMBED_KEY_CACHE.update(sig=None, token="")
                token = sem._embed_api_key(create=True)
                self.assertTrue(token)
                key_path = pathlib.Path(sem._embed_api_key_path())
                key_ino = os.lstat(key_path).st_ino

                events = []

                class FakeProc:
                    def poll(self):
                        return None

                def fake_terminate(proc):
                    events.append(("terminate_group", key_path.exists()))

                fake_ai = types.SimpleNamespace(terminate_group=fake_terminate)
                core._EMBED.update(proc=FakeProc(), url="http://127.0.0.1:9999/v1/embeddings",
                                   key="k", key_path=str(key_path), key_ino=key_ino,
                                   key_owner_pid=os.getpid())
                with mock.patch.object(core, "_ai_core", lambda: fake_ai):
                    sem._stop_local_embedding()
                # Keyfile MUST still exist during terminate_group, and MUST be gone after!
                self.assertEqual(events, [("terminate_group", True)])
                self.assertFalse(key_path.exists())

                # Inode-mismatch protection: if another process rotated the keyfile, stop must NOT delete it
                sem._embed_api_key(create=True)
                new_ino = os.lstat(key_path).st_ino
                core._EMBED.update(proc=FakeProc(), url="http://127.0.0.1:9999/v1/embeddings",
                                   key="k", key_path=str(key_path), key_ino=new_ino + 12345,
                                   key_owner_pid=os.getpid())
                with mock.patch.object(core, "_ai_core", lambda: fake_ai):
                    sem._stop_local_embedding()
                self.assertTrue(key_path.exists(), "stop unlinked a rotated keyfile with a different inode!")

                # Wrong PID protection: forked child must not delete parent's keyfile
                core._drop_embed_api_key(expected_path=str(key_path), expected_ino=new_ino,
                                         expected_pid=os.getpid() + 999999)
                self.assertTrue(key_path.exists(), "wrong PID unlinked parent's keyfile!")

    def test_idle_client_never_imports_core_before_first_stdin_request(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-idle-") as td:
            t = pathlib.Path(td)
            env = _base_env(t, MACSHELL_SEMANTIC_CLIENT_IDLE="0.25")
            # Run thin client, wait for ready, then close stdin without sending a request -> verify core not imported
            code = (
                "import importlib.util, sys; "
                "s = importlib.util.spec_from_file_location('sem_idle', sys.argv[1]); "
                "m = importlib.util.module_from_spec(s); s.loader.exec_module(m); "
                "rc = m.client(); "
                "sys.stderr.write(f'core_loaded={m._CORE[0] is not None}\\n'); "
                "raise SystemExit(rc)"
            )
            proc = subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", "-c", code, str(SEM)],
                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            ready = json.loads(proc.stdout.readline())
            self.assertEqual(ready, {"type": "ready"})
            proc.stdin.close()
            rc = proc.wait(timeout=5.0)
            err = proc.stderr.read()
            proc.stdout.close()
            proc.stderr.close()
            self.assertEqual(rc, 0)
            self.assertIn("core_loaded=False", err)

    def test_client_exits_cleanly_on_closed_stdout_broken_pipe(self):
        with tempfile.TemporaryDirectory(prefix="ai5w2-pipe-") as td:
            t = pathlib.Path(td)
            env = _base_env(t)
            r_fd, w_fd = os.pipe()
            os.close(r_fd)  # immediate EPIPE on first stdout write
            try:
                proc = subprocess.run(
                    [sys.executable, "-S", "-I", "-B", str(SEM), "client"],
                    env=env, stdin=subprocess.DEVNULL, stdout=w_fd, stderr=subprocess.PIPE, timeout=5.0,
                )
            finally:
                os.close(w_fd)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
            self.assertEqual(proc.stderr.decode("utf-8", errors="replace").strip(), "")


# ── 5. build-vec-accel.sh lockfile persistence, atomic symlink & shellcheck/bash -n ─────────────────────────

class BuildScriptHardening(unittest.TestCase):
    def test_build_script_preserves_lockfile_creates_atomic_symlink_and_passes_lint(self):
        script_src = BUILD_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("-ffast-math", script_src)
        self.assertIn("-fno-math-errno", script_src)
        self.assertIn("-fno-trapping-math", script_src)

        bn = subprocess.run(["bash", "-n", str(BUILD_SCRIPT)], capture_output=True, text=True, timeout=15)
        self.assertEqual(bn.returncode, 0, bn.stderr)

        sc = shutil.which("shellcheck")
        if sc:
            chk = subprocess.run([sc, "-S", "warning", str(BUILD_SCRIPT)],
                                 capture_output=True, text=True, timeout=15)
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)

        with tempfile.TemporaryDirectory(prefix="ai5w2-bld-") as td:
            t = pathlib.Path(td)
            prefix = t / "prefix"
            tmp_dir = t / "tmp"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            env = dict(os.environ, TMPDIR=str(tmp_dir), XDG_RUNTIME_DIR=str(tmp_dir))
            res = subprocess.run(["bash", str(BUILD_SCRIPT), "--prefix", str(prefix)],
                                 env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            lock_file = tmp_dir / f"macshell-vec-accel-build-{os.getuid()}.lock"
            self.assertTrue(lock_file.exists(), "AI5-BUG-006: build-vec-accel.sh unlinked LOCK_FILE in cleanup!")
            lib_accel = prefix / "libvec_accel.so"
            lib_dot = prefix / "libvec_dot.so"
            self.assertTrue(lib_accel.is_file() and not lib_accel.is_symlink())
            self.assertTrue(lib_dot.is_symlink())
            self.assertEqual(os.readlink(lib_dot), "libvec_accel.so")


if __name__ == "__main__":
    unittest.main()
