"""Item 563 AI7-Wave 4: 4-row AVX2/VNNI top-k, scaled batch-dot, ABI v3, build lock/smoke gate,
ttl vector-accel stat, zero-copy rerank, in-place remove_ids, snapshot digests and leak-free daemon teardown.
100 % CPU-only in isolated temp directories; never touches live desktop, GPU lock, or real $HOME.
"""
import array
import ctypes
import importlib.util
import math
import os
import pathlib
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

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


def _bind_lib(so_path):
    lib = ctypes.CDLL(str(so_path))
    lib.vec_accel_abi_version.argtypes = []
    lib.vec_accel_abi_version.restype = ctypes.c_uint32
    lib.vec_accel_isa_flags.argtypes = []
    lib.vec_accel_isa_flags.restype = ctypes.c_uint32
    lib.dot_i8_batch.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_void_p]
    lib.dot_i8_batch.restype = None
    lib.dot_i8_scaled_batch.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                         ctypes.c_float, ctypes.c_size_t, ctypes.c_size_t,
                                         ctypes.c_void_p]
    lib.dot_i8_scaled_batch.restype = None
    lib.dot_i8_scaled_topk.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_float, ctypes.c_size_t, ctypes.c_size_t,
                                        ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    lib.dot_i8_scaled_topk.restype = ctypes.c_size_t
    lib.s16le_to_f32.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    lib.s16le_to_f32.restype = None
    return lib


def _ptr(obj, ctypes_mod):
    anchor = ctypes_mod.c_char.from_buffer(obj)
    return ctypes_mod.c_void_p(ctypes_mod.addressof(anchor)), anchor


class VecAccelAbi3ParityAndBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai7w4-vec-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = pathlib.Path(cls._tmp.name)
        cls.prefix = cls.tmp / "prefix"
        build_tmp = cls.tmp / "build-tmp"
        build_tmp.mkdir()
        env = dict(os.environ, TMPDIR=str(build_tmp), XDG_RUNTIME_DIR=str(build_tmp))
        res = subprocess.run(
            ["bash", str(BUILD_SCRIPT), "--prefix", str(cls.prefix), "--march", "x86-64"],
            env=env, capture_output=True, text=True, timeout=120,
        )
        if res.returncode != 0:
            raise AssertionError(f"build-vec-accel.sh --march x86-64 failed:\n{res.stdout}\n{res.stderr}")
        cls.lib_path = cls.prefix / "libvec_accel.so"
        cls.compat_path = cls.prefix / "libvec_dot.so"
        cc = shutil.which("gcc") or shutil.which("cc") or shutil.which("clang")
        if not cc:
            raise AssertionError("no C compiler found")
        cls.avx2_so = cls.tmp / "libvec_avx2.so"
        cls.scalar_so = cls.tmp / "libvec_scalar.so"
        for flags, out, label in (
            (["-mavx2", "-mfma"], cls.avx2_so, "AVX2/FMA"),
            (["-mno-avx2"], cls.scalar_so, "scalar"),
        ):
            comp = subprocess.run(
                [cc, "-std=c99", "-O3", *flags, "-fno-math-errno", "-fno-trapping-math",
                 "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-pedantic",
                 "-o", str(out), str(VEC_SRC)],
                capture_output=True, text=True, timeout=60,
            )
            if comp.returncode != 0:
                raise AssertionError(f"{label} compile failed:\n{comp.stderr}")
        cls.avx2 = _bind_lib(cls.avx2_so)
        cls.scalar = _bind_lib(cls.scalar_so)
        cls.script_lib = _bind_lib(cls.lib_path)
        cls._old_env = os.environ.get("MACSHELL_VEC_ACCEL_LIB")
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(cls.lib_path)
        cls.sem = _load_sem("semantic_ai7w4")
        cls.sem._vec_accel_reset()

    @classmethod
    def tearDownClass(cls):
        if cls._old_env is None:
            os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
        else:
            os.environ["MACSHELL_VEC_ACCEL_LIB"] = cls._old_env

    def _reset_sem_env(self):
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(self.lib_path)
        self.sem._vec_accel_reset()

    # ── build hardening ─────────────────────────────────────────────────────
    def test_build_script_march_x86_64_uid_lock_and_cleanup(self):
        with tempfile.TemporaryDirectory(prefix="ai7w4-bld-") as td:
            t = pathlib.Path(td)
            tmp_dir = t / "tmp"
            tmp_dir.mkdir()
            prefix = t / "prefix"
            env = dict(os.environ, TMPDIR=str(tmp_dir), XDG_RUNTIME_DIR=str(tmp_dir))
            res = subprocess.run(
                ["bash", str(BUILD_SCRIPT), "--prefix", str(prefix), "--march", "x86-64"],
                env=env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            lock_file = tmp_dir / f"macshell-vec-accel-build-{os.getuid()}.lock"
            self.assertTrue(lock_file.exists(), "UID-scoped lock file must persist after build")
            lib_accel = prefix / "libvec_accel.so"
            lib_dot = prefix / "libvec_dot.so"
            self.assertTrue(lib_accel.is_file() and not lib_accel.is_symlink())
            self.assertTrue(lib_dot.is_symlink())
            self.assertEqual(os.readlink(lib_dot), "libvec_accel.so")
            bad = subprocess.run(
                ["bash", str(BUILD_SCRIPT), "--prefix", str(prefix), "--march", "x86-64;rm"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(bad.returncode, 0, "unsafe --march target must be rejected")
        self.assertFalse(t.exists(), "temp build directory must be cleaned up")

    def test_build_lock_timeout_exit3_does_not_leak_build_dir(self):
        script_src = BUILD_SCRIPT.read_text(encoding="utf-8")
        self.assertLess(script_src.index("trap cleanup EXIT"), script_src.index("mktemp -d"))
        self.assertLess(script_src.index("trap cleanup EXIT"), script_src.index("flock -w 30"))
        with tempfile.TemporaryDirectory(prefix="ai7w4-lock-") as td:
            t = pathlib.Path(td)
            tmp_dir = t / "tmp"
            tmp_dir.mkdir()
            fake_bin = t / "bin"
            fake_bin.mkdir()
            fake_flock = fake_bin / "flock"
            fake_flock.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            fake_flock.chmod(0o755)
            env = dict(os.environ,
                       PATH=f"{fake_bin}:{os.environ.get('PATH', '')}",
                       TMPDIR=str(tmp_dir), XDG_RUNTIME_DIR=str(tmp_dir))
            res = subprocess.run(
                ["bash", str(BUILD_SCRIPT), "--prefix", str(t / "prefix"), "--march", "x86-64"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
            self.assertIn("timed out waiting for build lock", res.stderr)
            leftovers = list(tmp_dir.glob("macshell-vec-build.*"))
            self.assertEqual(leftovers, [], f"BUILD_DIR leaked on lock timeout: {leftovers}")

    # ── ABI v3 + ISAs ───────────────────────────────────────────────────────
    def test_abi_version_3_and_isa_flags_exported(self):
        self.assertEqual(int(self.script_lib.vec_accel_abi_version()), 3)
        self.assertEqual(int(self.avx2.vec_accel_abi_version()), 3)
        self.assertEqual(int(self.scalar.vec_accel_abi_version()), 3)
        avx2_flags = int(self.avx2.vec_accel_isa_flags())
        self.assertTrue(avx2_flags & 1, "AVX2 flag bit 1 expected on -mavx2 build")
        self.assertTrue(avx2_flags & 2, "FMA flag bit 2 expected on -mfma build")
        self.assertEqual(int(self.script_lib.vec_accel_isa_flags()) & ~15, 0)
        self.assertEqual(int(self.scalar.vec_accel_isa_flags()) & ~15, 0)
        self.sem._vec_accel_reset()
        status = self.sem.vec_accel_status()
        self.assertTrue(status["vecAccel"], status)
        self.assertEqual(status["abiVersion"], 3)
        self.assertEqual(status["isaFlags"], int(self.script_lib.vec_accel_isa_flags()))
        self.assertTrue(status["hasTopk"])
        self.assertTrue(status["hasScaledBatch"])
        self.assertEqual(self.sem.vec_accel_abi_version(), 3)

    def test_vec_accel_status_reports_clear_dlopen_error_for_corrupt_so(self):
        corrupt = self.tmp / "corrupt.so"
        corrupt.write_bytes(b"not an ELF shared object")
        with tempfile.TemporaryDirectory(prefix="ai7w4-corrupt-") as td:
            env_patch = {
                "MACSHELL_VEC_ACCEL_LIB": str(corrupt),
                "HOME": td,
                "XDG_DATA_HOME": str(pathlib.Path(td) / "share"),
            }
            try:
                with mock.patch.dict(os.environ, env_patch):
                    self.sem._vec_accel_reset()
                    status = self.sem.vec_accel_status()
                    self.assertFalse(status["vecAccel"], status)
                    self.assertEqual(status["abiVersion"], 0)
                    self.assertEqual(status["isaFlags"], 0)
                    self.assertFalse(status["hasTopk"])
                    self.assertFalse(status["hasScaledBatch"])
                    self.assertIn("failed to load", status["vecAccelReason"])
                    self.assertGreater(len(status["vecAccelReason"]), len("libvec_accel.so failed to load: "))
            finally:
                self._reset_sem_env()

    # ── 4-row AVX2 top-k / batch / scaled-batch parity ──────────────────────
    def test_4row_avx2_vs_scalar_bit_exact_parity_topk_batch_scaled_batch(self):
        ctypes_mod = ctypes
        rnd = random.Random(563)
        for dim in (7, 31, 33, 384, 768):
            n = 37
            k = 11
            mat = array.array("b", (rnd.randint(-128, 127) for _ in range(n * dim)))
            q = array.array("b", (rnd.randint(-128, 127) for _ in range(dim)))
            if dim in (7, 31, 33, 384, 768):
                q[0] = -128
                q[dim - 1] = -128
                mat[dim - 1] = -128
            # Deliberate ties (duplicate rows/scales) and poisoned scales.
            for target in (9, 22):
                mat[target * dim:(target + 1) * dim] = mat[3 * dim:4 * dim]
            scales = array.array("f", (rnd.uniform(0.001, 0.02) for _ in range(n)))
            scales[9] = scales[3]
            scales[22] = scales[3]
            scales[5] = float("nan")
            scales[13] = float("inf")
            q_scale = 0.0078125

            mat_ptr, _k1 = _ptr(mat, ctypes_mod)
            sc_ptr, _k2 = _ptr(scales, ctypes_mod)
            q_ptr, _k3 = _ptr(q, ctypes_mod)

            def run_batch(lib):
                out = array.array("i", [0]) * n
                out_ptr, _ko = _ptr(out, ctypes_mod)
                lib.dot_i8_batch(mat_ptr, q_ptr, n, dim, out_ptr)
                return list(out)

            self.assertEqual(run_batch(self.avx2), run_batch(self.scalar), f"dot_i8_batch dim={dim}")

            def run_scaled(lib):
                out = array.array("f", [0.0]) * n
                out_ptr, _ko = _ptr(out, ctypes_mod)
                lib.dot_i8_scaled_batch(mat_ptr, sc_ptr, q_ptr, q_scale, n, dim, out_ptr)
                return list(out)

            self.assertEqual(run_scaled(self.avx2), run_scaled(self.scalar),
                             f"dot_i8_scaled_batch dim={dim}")

            def run_topk(lib):
                out_idx = array.array("i", [0]) * k
                out_scr = array.array("f", [0.0]) * k
                i_ptr, _ki = _ptr(out_idx, ctypes_mod)
                s_ptr, _ks = _ptr(out_scr, ctypes_mod)
                cnt = int(lib.dot_i8_scaled_topk(mat_ptr, sc_ptr, q_ptr, q_scale,
                                                n, dim, k, i_ptr, s_ptr))
                return [(out_idx[i], out_scr[i]) for i in range(cnt)]

            got_avx = run_topk(self.avx2)
            got_scalar = run_topk(self.scalar)
            self.assertEqual(got_avx, got_scalar, f"topk AVX2 vs scalar dim={dim}")
            # Python exact reference confirms tie-stability and poisoned-scale rejection.
            q_scale_f32 = ctypes.c_float(q_scale).value
            ref = []
            for i in range(n):
                if not math.isfinite(scales[i]):
                    continue
                dot = sum(int(mat[i * dim + j]) * int(q[j]) for j in range(dim))
                sc = ctypes.c_float(float(dot) * float(scales[i]) * float(q_scale_f32)).value
                ref.append((-sc, i, sc))
            ref.sort()
            self.assertEqual(got_avx, [(i, sc) for _neg, i, sc in ref[:k]], f"reference dim={dim}")
            self.assertNotIn(5, [i for i, _ in got_avx])
            self.assertNotIn(13, [i for i, _ in got_avx])

        # Non-finite q_scale clamps to -2.0f in scaled batch, matching dot_simd semantics.
        for bad_scale in (float("nan"), float("inf")):
            out = array.array("f", [9.0]) * 5
            i8 = array.array("b", [1]) * 15
            sc = array.array("f", [1.0]) * 5
            q = array.array("b", [1, 2, 3])
            i_ptr, _k1 = _ptr(i8, ctypes_mod)
            s_ptr, _k2 = _ptr(sc, ctypes_mod)
            q_ptr, _k3 = _ptr(q, ctypes_mod)
            o_ptr, _k4 = _ptr(out, ctypes_mod)
            self.avx2.dot_i8_scaled_batch(i_ptr, s_ptr, q_ptr, bad_scale, 5, 3, o_ptr)
            self.assertTrue(all(x == -2.0 for x in out))

    def test_s16le_to_f32_parity_special_values_and_lengths(self):
        ctypes_mod = ctypes
        for n in (0, 1, 7, 15, 16, 17, 1000):
            if n == 0:
                self.avx2.s16le_to_f32(None, 0, None)
                self.scalar.s16le_to_f32(None, 0, None)
                continue
            vals = [((i * 37) % 65536) - 32768 for i in range(n)]
            if n >= 1:
                vals[0] = -32768
            if n >= 2:
                vals[1] = 0
            if n >= 3:
                vals[2] = 32767
            src = array.array("h", vals)
            src_ptr, _k1 = _ptr(src, ctypes_mod)
            out_avx = array.array("f", [0.0]) * n
            out_scalar = array.array("f", [0.0]) * n
            pa, _k2 = _ptr(out_avx, ctypes_mod)
            ps, _k3 = _ptr(out_scalar, ctypes_mod)
            self.avx2.s16le_to_f32(src_ptr, n, pa)
            self.scalar.s16le_to_f32(src_ptr, n, ps)
            self.assertEqual(list(out_avx), list(out_scalar), f"s16 parity n={n}")
            expected = array.array("f", (float(v) * (1.0 / 32768.0) for v in vals))
            self.assertEqual(list(out_avx), list(expected), f"s16 expected n={n}")
            if n >= 1:
                self.assertEqual(out_avx[0], -1.0)
            if n >= 2:
                self.assertEqual(out_avx[1], 0.0)
            if n >= 3:
                self.assertEqual(out_avx[2], ctypes.c_float(32767.0 / 32768.0).value)

    # ── Python core regressions ─────────────────────────────────────────────
    def test_vec_accel_100_warm_queries_at_most_one_stat_round(self):
        sem = self.sem
        sem._vec_accel_reset()
        self.assertIsNotNone(sem._vec_accel())
        real_stat = os.stat
        calls = [0]

        def counting_stat(*args, **kwargs):
            calls[0] += 1
            return real_stat(*args, **kwargs)

        with mock.patch.object(os, "stat", side_effect=counting_stat):
            for _ in range(100):
                self.assertIsNotNone(sem._vec_accel())
        self.assertLessEqual(calls[0], 1, f"warm _vec_accel did {calls[0]} os.stat calls")

    def test_remove_ids_10k_rows_in_place_preserves_order_indices_no_buffererror(self):
        core = self.sem._get_core()
        n = 10_000
        dim = 8
        ids = [f"doc:{i}" for i in range(n)]
        i8 = bytearray(n * dim)
        scales = array.array("f", [0.0]) * n
        for i in range(n):
            base = (i * 7) % 256
            for j in range(dim):
                i8[i * dim + j] = (base + j * 3) % 256
            scales[i] = 0.001 * ((i % 97) + 1)
        packed = core._PackedVectors.from_i8(ids, i8, scales, dim)
        # Populate cached ctypes buffer exports -> remove_ids must invalidate them (no BufferError).
        packed.dot_i8_topk([0.1] * dim, k=5)
        dropped = {ids[0], ids[1], ids[7], ids[8], ids[9], ids[1234], ids[5000],
                   ids[5678], ids[9999]}
        keep_ids = [ident for ident in ids if ident not in dropped]
        want_i8 = bytearray()
        want_scales = array.array("f")
        for idx, ident in enumerate(ids):
            if ident in dropped:
                continue
            want_i8.extend(i8[idx * dim:(idx + 1) * dim])
            want_scales.append(scales[idx])
        packed.remove_ids(dropped)
        self.assertEqual(packed.n, len(keep_ids))
        self.assertEqual(packed.ids, keep_ids)
        self.assertEqual(packed.row_of, {ident: idx for idx, ident in enumerate(keep_ids)})
        self.assertEqual(packed.i8_buf, want_i8)
        self.assertEqual(len(packed.i8_buf), len(keep_ids) * dim)
        self.assertEqual(packed.scales, want_scales)
        scores = packed.dot_simd([0.1] * dim)
        self.assertEqual(len(scores), len(keep_ids))

    def test_embed_search_snapshot_diff_uses_stored_digest_zero_digest_calls(self):
        core = self.sem._get_core()
        snapshot = {}
        digests = {}
        for ident in ("file:/snap/0.md", "file:/snap/1.md", "file:/snap/2.md"):
            dig = f"digest-{ident}"
            snapshot[ident] = {"id": ident, "kind": "file", "title": ident, "text": "body",
                               "path": "/snap", "mtime": 0.0, "digest": dig}
            digests[ident] = dig
        packed = types.SimpleNamespace(row_of={ident: i for i, ident in enumerate(snapshot)})
        vectors_state = {"key": None, "vectors": {}, "digests": {}, "queries": {},
                         "packed": packed, "reconciled": {}, "lock": threading.RLock()}
        with mock.patch.object(core, "load_snapshot", return_value=snapshot), \
                mock.patch.object(core, "_snapshot_stamp", return_value="new-stamp"), \
                mock.patch.object(core, "_packed_vectors", return_value=packed), \
                mock.patch.object(core, "_vectors", return_value=digests), \
                mock.patch.object(core, "_ranked_docs", return_value=list(snapshot.values())), \
                mock.patch.object(core, "_digest", return_value="SHOULD_NOT_RUN") as dig_mock, \
                mock.patch.object(core, "_query_vector", return_value=[1.0, 0.0]), \
                mock.patch.object(core, "_hybrid_search_packed", return_value=[{"id": "hit"}]), \
                mock.patch.object(core, "_VECTORS", vectors_state):
            out = core._embed_search("q", 5, "http://127.0.0.1:1", "model-key")
        self.assertEqual(out, [{"id": "hit"}])
        self.assertEqual(dig_mock.call_count, 0, "snapshot digest present -> no _digest() calls")

    def test_serve_bound_closes_inotify_and_wake_fds_on_injected_baseexception(self):
        core = self.sem._get_core()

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

        real_pipe2 = os.pipe2
        created_wakes = []

        def fake_pipe2(flags):
            r, w = real_pipe2(flags)
            created_wakes.append((r, w))
            return r, w

        ino_r, ino_w = os.pipe()
        sock_path = self.tmp / "sem-serve-exc.sock"
        try:
            with mock.patch.object(core, "_inotify_open", return_value=ino_r), \
                    mock.patch.object(core, "_inotify_watch", return_value=0), \
                    mock.patch.object(core, "_stop_local_embedding", return_value=None), \
                    mock.patch.object(core, "_daemon_idle", return_value=0.05), \
                    mock.patch.object(core.os, "pipe2", side_effect=fake_pipe2):
                with self.assertRaises(RuntimeError):
                    core._serve_bound(str(sock_path), ExplodingSelect(), DummySignal(), socket)
            self.assertEqual(len(created_wakes), 1)
            for fd in (ino_r, created_wakes[0][0], created_wakes[0][1]):
                with self.assertRaises(OSError):
                    os.fstat(fd)
            self.assertFalse(sock_path.exists())
        finally:
            for fd in (ino_r, ino_w, *(created_wakes[0] if created_wakes else ())):
                try:
                    os.close(fd)
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main()
