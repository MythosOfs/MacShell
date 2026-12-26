import array
import ast
import ctypes
import importlib.util
import json
import os
import pathlib
import random
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from strict_timing import STRICT_TIMING

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
VEC_SRC = ASSETS / "vec_accel.c"
PROVIDERS_CORE = ASSETS / "spotlight_providers_core.py"
SEARCH_CORE = ASSETS / "spotlight_search_core.py"
SEM_CORE = ASSETS / "semantic_search_core.py"


def _cc():
    for candidate in ("gcc", "cc", "clang"):
        path = pathlib.Path("/usr/bin") / candidate
        if path.is_file():
            return candidate
    return "cc"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def _ptr(buf):
    anchor = ctypes.c_char.from_buffer(buf)
    return ctypes.c_void_p(ctypes.addressof(anchor)), anchor


_BYTE_BUFFERS = []


def _bytes_ptr(raw):
    buf = ctypes.create_string_buffer(raw, max(1, len(raw)))
    _BYTE_BUFFERS.append(buf)
    return ctypes.c_void_p(ctypes.addressof(buf)), buf


def _bind(so_path):
    lib = ctypes.CDLL(str(so_path))
    lib.vec_accel_abi_version.argtypes = []
    lib.vec_accel_abi_version.restype = ctypes.c_uint32
    lib.intersect_u32_sorted.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
        ctypes.c_void_p, ctypes.c_size_t,
    ]
    lib.intersect_u32_sorted.restype = ctypes.c_size_t
    lib.extract_ascii_trigrams_u32.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
    ]
    lib.extract_ascii_trigrams_u32.restype = ctypes.c_size_t
    lib.build_trigram_csr_ascii.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p,
    ]
    lib.build_trigram_csr_ascii.restype = ctypes.c_int
    lib.bigram_tokens_ascii.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
    ]
    lib.bigram_tokens_ascii.restype = ctypes.c_size_t
    return lib


def _call_intersect(lib, a, b, cap=None):
    cap = min(len(a), len(b)) if cap is None else cap
    out = array.array("I", [0]) * cap
    ap = _ptr(a)[0] if len(a) else None
    bp = _ptr(b)[0] if len(b) else None
    op = _ptr(out)[0] if cap else None
    n = int(lib.intersect_u32_sorted(ap, len(a), bp, len(b), op, cap))
    return list(out[:n]), n


def _call_extract(lib, data, cap=None):
    raw = data if isinstance(data, bytes) else data.encode("utf-8")
    max_out = max(0, len(raw) - 2)
    if cap is None:
        cap = max_out
    out = array.array("I", [0]) * cap
    sp = _bytes_ptr(raw)[0]
    op = _ptr(out)[0] if cap else None
    n = int(lib.extract_ascii_trigrams_u32(sp, len(raw), op, cap))
    return out, n


def _call_bigram(lib, data, cap=None, out_null=False):
    raw = data if isinstance(data, bytes) else data.encode("utf-8")
    if cap is None:
        cap = max(0, len(raw) * 3)
    out = ctypes.create_string_buffer(b"\xaa" * max(1, cap), max(1, cap))
    sp = _bytes_ptr(raw)[0]
    op = None if out_null else ctypes.c_void_p(ctypes.addressof(out))
    n = int(lib.bigram_tokens_ascii(sp, len(raw), op, cap))
    return out.raw[:cap], n


def _call_csr_query(lib, docs):
    raw = "".join(docs).encode("utf-8")
    offs = array.array("I", [0])
    pos = 0
    for doc in docs:
        pos += len(doc.encode("utf-8"))
        offs.append(pos)
    sp = _bytes_ptr(raw)[0]
    offp = _ptr(offs)[0]
    nk = ctypes.c_size_t(0)
    np = ctypes.c_size_t(0)
    rc = int(lib.build_trigram_csr_ascii(sp, len(raw), offp, len(docs), None, None, None,
                                         0, 0, ctypes.byref(nk), ctypes.byref(np)))
    return rc, int(nk.value), int(np.value)


def _call_csr(lib, docs):
    raw = "".join(docs).encode("utf-8")
    offs = array.array("I", [0])
    pos = 0
    for doc in docs:
        pos += len(doc.encode("utf-8"))
        offs.append(pos)
    sp = _bytes_ptr(raw)[0]
    offp = _ptr(offs)[0]
    nk = ctypes.c_size_t(0)
    np = ctypes.c_size_t(0)
    rc = int(lib.build_trigram_csr_ascii(sp, len(raw), offp, len(docs), None, None, None,
                                         0, 0, ctypes.byref(nk), ctypes.byref(np)))
    nkeys = int(nk.value)
    npost = int(np.value)
    keys = array.array("I", [0]) * nkeys
    key_off = array.array("I", [0]) * (nkeys + 1)
    posts = array.array("I", [0]) * npost
    kp = _ptr(keys)[0] if nkeys else None
    kop = _ptr(key_off)[0]
    pp = _ptr(posts)[0] if npost else None
    rc2 = int(lib.build_trigram_csr_ascii(sp, len(raw), offp, len(docs), kp, kop, pp,
                                          nkeys, npost, ctypes.byref(nk), ctypes.byref(np)))
    return rc, rc2, list(keys), list(key_off), list(posts)


def _csr_reference(docs):
    buckets = {}
    for idx, doc in enumerate(docs):
        for i in range(len(doc) - 2):
            code = (ord(doc[i]) << 14) | (ord(doc[i + 1]) << 7) | ord(doc[i + 2])
            bucket = buckets.setdefault(code, [])
            if not bucket or bucket[-1] != idx:
                bucket.append(idx)
    keys = sorted(buckets)
    key_off = [0]
    posts = []
    for code in keys:
        posts.extend(buckets[code])
        key_off.append(len(posts))
    return keys, key_off, posts


def _decode_trigram(code):
    return chr(code >> 14) + chr((code >> 7) & 127) + chr(code & 127)


class VecAccelWave1Tests(unittest.TestCase):
    def tearDown(self):
        _BYTE_BUFFERS.clear()

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai11-vec-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = pathlib.Path(cls._tmp.name)
        cc = _cc()
        variants = {
            "scalar": ["-mno-avx2"],
            "avx2": ["-mavx2", "-mfma"],
        }
        cls.paths = {}
        cls.libs = {}
        for name, flags in variants.items():
            so = cls.tmp / f"libvec_{name}.so"
            res = subprocess.run(
                [cc, "-std=c99", "-O3", *flags, "-fno-math-errno", "-fno-trapping-math",
                 "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-pedantic",
                 "-o", str(so), str(VEC_SRC)],
                capture_output=True, text=True, timeout=120,
            )
            if res.returncode != 0:
                raise AssertionError(f"{name} compile failed:\n{res.stderr}")
            cls.paths[name] = so
            cls.libs[name] = _bind(so)
        vnni_obj = cls.tmp / "vec_vnni.o"
        res = subprocess.run(
            [cc, "-std=c99", "-O3", "-march=sapphirerapids", "-fno-math-errno",
             "-fno-trapping-math", "-fPIC", "-Wall", "-Wextra", "-Werror", "-pedantic",
             "-c", "-o", str(vnni_obj), str(VEC_SRC)],
            capture_output=True, text=True, timeout=120,
        )
        if res.returncode != 0:
            raise AssertionError(f"vnni compile failed:\n{res.stderr}")
        cls.sem = _load("sem_ai11", SEM_CORE)

    def test_abi_version_stays_3_for_all_builds(self):
        for name, lib in self.libs.items():
            self.assertEqual(int(lib.vec_accel_abi_version()), 3, name)

    def test_intersect_u32_sorted_parity_empty_single_balanced_skewed(self):
        rnd = random.Random(1101)
        cases = [
            (array.array("I"), array.array("I")),
            (array.array("I"), array.array("I", [1, 4, 9])),
            (array.array("I", [7]), array.array("I", [7])),
            (array.array("I", [7]), array.array("I", [8])),
            (array.array("I", [1, 17, 513, 9999]), array.array("I", range(10000))),
            (array.array("I", range(0, 4096, 2)), array.array("I", range(0, 4096, 3))),
            (array.array("I", range(0, 2048)), array.array("I", range(0, 2048, 8))),
            (array.array("I", range(0, 1000, 2)), array.array("I", range(1, 1000, 2))),
        ]
        for _ in range(40):
            a = array.array("I", sorted(rnd.sample(range(5000), rnd.randrange(1, 400))))
            b = array.array("I", sorted(rnd.sample(range(5000), rnd.randrange(1, 400))))
            cases.append((a, b))
        for name, lib in self.libs.items():
            for a, b in cases:
                got, n = _call_intersect(lib, a, b)
                expected = sorted(set(a) & set(b))
                self.assertEqual(got, expected, f"{name} n={n} lens={len(a)},{len(b)}")
            self.assertEqual(int(lib.intersect_u32_sorted(None, 0, None, 0, None, 0)), 0)

    def test_intersect_u32_sorted_bounds_cap_never_overruns(self):
        a = array.array("I", range(0, 2000, 2))
        b = array.array("I", range(0, 2000, 3))
        expected = sorted(set(a) & set(b))
        for lib in self.libs.values():
            for cap in (0, 1, 5, len(expected) - 1):
                out = array.array("I", [0xDEADBEEF]) * cap
                ap, bp = _ptr(a)[0], _ptr(b)[0]
                op = _ptr(out)[0] if cap else None
                n = int(lib.intersect_u32_sorted(ap, len(a), bp, len(b), op, cap))
                self.assertEqual(n, min(cap, len(expected)))
                if cap:
                    self.assertEqual(list(out), expected[:cap])

    def test_intersect_four_lists_via_both_cores_with_c_and_fallback(self):
        four = [
            array.array("I", range(0, 4096, 2)),
            array.array("I", range(0, 4096, 3)),
            array.array("I", range(0, 4096, 5)),
            array.array("I", range(0, 4096, 7)),
        ]
        expected = sorted(set(four[0]) & set(four[1]) & set(four[2]) & set(four[3]))
        for name, path in (("sp", PROVIDERS_CORE), ("ss", SEARCH_CORE)):
            mod = _load(f"{name}_ai11_four", path)
            with mock.patch.dict(os.environ, {"MACSHELL_VEC_ACCEL_LIB": str(self.paths["avx2"])}):
                mod._vec_accel_reset()
                self.assertEqual(list(mod._intersect_sorted_arrays(list(four))), expected)
                mod._vec_accel_reset()
            with mock.patch.object(mod, "_vec_accel", return_value=None):
                self.assertEqual(list(mod._intersect_sorted_arrays(list(four))), expected)
            with mock.patch.object(mod, "_vec_accel",
                                   return_value={"intersect_u32_sorted": None}):
                self.assertEqual(list(mod._intersect_sorted_arrays(list(four))), expected)

    def test_extract_ascii_trigrams_parity_and_non_ascii_sentinel(self):
        rnd = random.Random(1102)
        samples = ["", "a", "ab", "abc", "aaaa", "ababab", "Hello, World!", "".join(chr(i) for i in range(128))]
        for n in (5, 17, 100, 777):
            samples.append("".join(chr(rnd.randrange(32, 127)) for _ in range(n)))
        for name, lib in self.libs.items():
            for text in samples:
                out, count = _call_extract(lib, text)
                ref_list = []
                seen = set()
                for i in range(len(text) - 2):
                    code = (ord(text[i]) << 14) | (ord(text[i + 1]) << 7) | ord(text[i + 2])
                    if code not in seen:
                        seen.add(code)
                        ref_list.append(code)
                self.assertEqual(count, len(ref_list), name)
                self.assertEqual(list(out[:count]), ref_list, name)
            raw = b"caf\xc3\xa9"
            out, count = _call_extract(lib, raw)
            self.assertEqual(count, (1 << 64) - 1 if ctypes.sizeof(ctypes.c_size_t) == 8 else (1 << 32) - 1)
            self.assertEqual(int(lib.extract_ascii_trigrams_u32(None, 0, None, 0)), 0)
            text = "abcdefghij"
            full = list(_call_extract(lib, text)[0][:_call_extract(lib, text)[1]])
            cap = 3
            out_cap, count_cap = _call_extract(lib, text, cap=cap)
            self.assertEqual(count_cap, len(full))
            self.assertEqual(list(out_cap), full[:cap])

    def test_bigram_tokens_ascii_exact_parity_with_semantic_core(self):
        samples = [
            "", "a", "ab", "a-b", "foo_bar-baz", "Hello, World!", "12-34 56",
            "abc-def_ghi jkl", "  --__  ", "x" * 300,
        ]
        rnd = random.Random(1103)
        alphabet = "abcXYZ019_- .,/!?;:()[]{}"
        for _ in range(20):
            samples.append("".join(rnd.choice(alphabet) for _ in range(rnd.randrange(2, 120))))
        size_max = (1 << (8 * ctypes.sizeof(ctypes.c_size_t))) - 1
        for name, lib in self.libs.items():
            for text in samples:
                out, count = _call_bigram(lib, text)
                expected = " ".join(sorted(set(self.sem._bigram_tokens(text).split())))
                expected_bytes = expected.encode("ascii")
                self.assertEqual(count, len(expected_bytes), f"{name} {text!r}")
                self.assertEqual(out[:count], expected_bytes, f"{name} {text!r}")
                self.assertEqual(out[count:], b"\xaa" * (len(out) - count))
                _, null_count = _call_bigram(lib, text, out_null=True)
                self.assertEqual(null_count, len(expected_bytes), f"{name} null {text!r}")
            _, unicode_count = _call_bigram(lib, "café")
            self.assertEqual(unicode_count, size_max)
            _, ascii_count = _call_bigram(lib, "café".encode("utf-8"))
            self.assertEqual(ascii_count, size_max)
            self.assertEqual(_call_bigram(lib, b"a")[1], 0)
            self.assertEqual(int(lib.bigram_tokens_ascii(None, 0, None, 0)), 0)
            expected = " ".join(sorted({"ab", "bc", "cd", "de", "ef"})).encode("ascii")
            out_cap, count_cap = _call_bigram(lib, "abcdef", cap=2)
            self.assertEqual(count_cap, len(expected))
            self.assertEqual(out_cap, b"\xaa\xaa")
            out_exact, count_exact = _call_bigram(lib, "abcdef", cap=len(expected))
            self.assertEqual(count_exact, len(expected))
            self.assertEqual(out_exact[:len(expected)], expected)

    def test_build_trigram_csr_ascii_parity_bounds_and_errors(self):
        docs = [
            "Hello world this is doc one",
            "Hello again doc two",
            "short",
            "",
            "xyzzy hello xyzzy",
            "abcabcabc",
        ]
        ref_keys, ref_off, ref_posts = _csr_reference(docs)
        for name, lib in self.libs.items():
            rc, rc2, keys, key_off, posts = _call_csr(lib, docs)
            self.assertEqual(rc, -2, name)
            self.assertEqual(rc2, 0, name)
            self.assertEqual(keys, ref_keys, name)
            self.assertEqual(key_off, ref_off, name)
            self.assertEqual(posts, ref_posts, name)
            rc_q, nk, np = _call_csr_query(lib, docs)
            self.assertEqual((rc_q, nk, np), (-2, len(ref_keys), len(ref_posts)))
            self.assertEqual(_call_csr_query(lib, ["ab", "", "cd"]), (0, 0, 0))
            raw = "".join(docs).encode("ascii")
            offs = array.array("I", [0])
            for doc in docs:
                offs.append(offs[-1] + len(doc))
            sp = _bytes_ptr(raw)[0]
            offp = _ptr(offs)[0]
            nk_c = ctypes.c_size_t(99)
            np_c = ctypes.c_size_t(99)
            keys = array.array("I", [0]) * len(ref_keys)
            key_off = array.array("I", [0]) * (len(ref_keys) + 1)
            posts = array.array("I", [0]) * len(ref_posts)
            kp, kop, pp = _ptr(keys)[0], _ptr(key_off)[0], _ptr(posts)[0]
            rc = int(lib.build_trigram_csr_ascii(sp, len(raw), offp, len(docs), kp, kop, pp,
                                                 len(ref_keys) - 1, len(ref_posts),
                                                 ctypes.byref(nk_c), ctypes.byref(np_c)))
            self.assertEqual(rc, -2)
            rc = int(lib.build_trigram_csr_ascii(sp, len(raw), offp, len(docs), kp, kop, pp,
                                                 len(ref_keys), len(ref_posts) - 1,
                                                 ctypes.byref(nk_c), ctypes.byref(np_c)))
            self.assertEqual(rc, -2)
            bad = b"abc\xc3\xa9def"
            bad_offs = array.array("I", [0, len(bad)])
            rc = int(lib.build_trigram_csr_ascii(_bytes_ptr(bad)[0], len(bad), _ptr(bad_offs)[0], 1,
                                                 None, None, None, 0, 0,
                                                 ctypes.byref(nk_c), ctypes.byref(np_c)))
            self.assertEqual(rc, -1)

    def test_c_intersect_extract_and_csr_speed_assertions(self):
        lib = self.libs["avx2"]
        a = array.array("I", range(0, 60000, 2))
        b = array.array("I", range(0, 60000, 3))
        out = array.array("I", [0]) * min(len(a), len(b))
        ap, bp, op = _ptr(a)[0], _ptr(b)[0], _ptr(out)[0]
        best_c = 1e9
        for _ in range(7):
            t0 = time.perf_counter()
            n = int(lib.intersect_u32_sorted(ap, len(a), bp, len(b), op, len(out)))
            best_c = min(best_c, (time.perf_counter() - t0) * 1000.0)
        self.assertEqual(list(out[:n]), sorted(set(a) & set(b)))

        def py_intersect(x, y):
            i = j = 0
            res = []
            while i < len(x) and j < len(y):
                xv = x[i]
                yv = y[j]
                if xv == yv:
                    res.append(xv)
                    i += 1
                    j += 1
                elif xv < yv:
                    i += 1
                else:
                    j += 1
            return res

        best_py = 1e9
        for _ in range(3):
            t0 = time.perf_counter()
            ref = py_intersect(a, b)
            best_py = min(best_py, (time.perf_counter() - t0) * 1000.0)
        self.assertEqual(list(out[:n]), ref)
        print(f"\nAI11-INTERSECT: c={best_c:.3f}ms python={best_py:.3f}ms speedup={best_py / best_c:.1f}x",
              flush=True)
        if STRICT_TIMING:
            self.assertLess(best_c, 2.0)
        if STRICT_TIMING:
            self.assertGreater(best_py / best_c, 2.0)

        rnd = random.Random(1104)
        words = ["the", "quick", "brown", "fox", "jumps", "over", "lazy", "dog", "hello", "world",
                 "search", "index", "alpha", "beta"]
        text3 = (" ".join(rnd.choice(words) for _ in range(600000)))[:3600000]
        raw = text3.encode("ascii")
        buf = ctypes.create_string_buffer(raw, len(raw))
        src_ptr = ctypes.c_void_p(ctypes.addressof(buf))
        out = array.array("I", [0]) * 65536
        out_ptr = _ptr(out)[0]
        best_extract = 1e9
        for _ in range(3):
            t0 = time.perf_counter()
            count = int(lib.extract_ascii_trigrams_u32(src_ptr, len(raw), out_ptr, len(out)))
            best_extract = min(best_extract, (time.perf_counter() - t0) * 1000.0)
        self.assertGreater(count, 0)
        best_py_extract = 1e9
        for _ in range(2):
            t0 = time.perf_counter()
            py_keys = {text3[i:i + 3] for i in range(len(text3) - 2)}
            best_py_extract = min(best_py_extract, (time.perf_counter() - t0) * 1000.0)
        self.assertEqual({_decode_trigram(c) for c in out[:min(count, len(out))]}, py_keys)
        print(f"AI11-EXTRACT: c={best_extract:.2f}ms python={best_py_extract:.1f}ms "
              f"speedup={best_py_extract / best_extract:.1f}x", flush=True)
        if STRICT_TIMING:
            self.assertLess(best_extract, 80.0)
        if STRICT_TIMING:
            self.assertGreater(best_py_extract / best_extract, 3.0)

        docs = [text3[i * 16000:(i + 1) * 16000] for i in range(500)]
        best_csr = 1e9
        for _ in range(3):
            t0 = time.perf_counter()
            rc, rc2, keys, key_off, posts = _call_csr(lib, docs)
            best_csr = min(best_csr, (time.perf_counter() - t0) * 1000.0)
        self.assertEqual((rc, rc2), (-2, 0))
        self.assertTrue(keys and posts)
        print(f"AI11-CSR: c_two_call={best_csr:.2f}ms keys={len(keys)} postings={len(posts)}",
              flush=True)
        if STRICT_TIMING:
            self.assertLess(best_csr, 250.0)

    def test_provider_helpers_csr_extract_and_fallback_parity(self):
        mod = _load("prov_ai11_helpers", PROVIDERS_CORE)
        docs = [
            "Hello world this is doc one",
            "Short",
            "",
            "xyzzy hello xyzzy again",
            "abcabcabcabc",
            "abcdefghijklmnopqrstuvwxyz" * 60,
        ]
        with mock.patch.dict(os.environ, {"MACSHELL_VEC_ACCEL_LIB": str(self.paths["avx2"])}):
            mod._vec_accel_reset()
            c_idx = mod._joined_trigram_index(docs)
            c_keys = mod._ascii_trigram_keys("abcdefghijklmnopqrstuvwxyz" * 40)
            mod._vec_accel_reset()
        with mock.patch.object(mod, "_vec_accel", return_value=None):
            py_idx = mod._joined_trigram_index(docs)
            py_keys = mod._ascii_trigram_keys("abcdefghijklmnopqrstuvwxyz" * 40)
        with mock.patch.object(mod, "_vec_accel",
                               return_value={"intersect_u32_sorted": None,
                                             "extract_ascii_trigrams_u32": None,
                                             "build_trigram_csr_ascii": None,
                                             "bigram_tokens_ascii": None}):
            none_idx = mod._joined_trigram_index(docs)
        self.assertEqual({k: list(v) for k, v in c_idx.items()},
                         {k: list(v) for k, v in py_idx.items()})
        self.assertEqual({k: list(v) for k, v in none_idx.items()},
                         {k: list(v) for k, v in py_idx.items()})
        self.assertEqual(c_keys, py_keys)
        unicode_text = "café crème brûlée abcdefghijklmnopqrstuvwxyz" * 30
        with mock.patch.object(mod, "_vec_accel", return_value=None):
            self.assertEqual(mod._ascii_trigram_keys(unicode_text),
                             {unicode_text[i:i + 3] for i in range(len(unicode_text) - 2)})

    def test_multiword_history_result_parity_and_speed(self):
        with tempfile.TemporaryDirectory(prefix="ai11-prov-") as td:
            base = pathlib.Path(td)
            home = base / "home"
            profile = base / "profile"
            home.mkdir()
            profile.mkdir()
            env = {
                "HOME": str(home),
                "XDG_CACHE_HOME": str(base / "cache"),
                "XDG_CONFIG_HOME": str(base / "cfg"),
                "MACSHELL_HELIUM_PROFILE": str(profile),
            }
            with mock.patch.dict(os.environ, env, clear=False):
                sp = _load("prov_ai11_hist", PROVIDERS_CORE)
                self.addCleanup(sp._close_caches)
                db = profile / "History"
                con = sqlite3.connect(db)
                con.execute(
                    "CREATE TABLE urls (url TEXT, title TEXT, visit_count INTEGER, "
                    "last_visit_time INTEGER, hidden INTEGER)"
                )
                rows = [
                    ("https://beta.example.test/x", "Alpha gamma delta", 5, 1, 0),
                    ("https://alphabet.test/page", "Café Crème", 4, 2, 0),
                    ("https://gamma.example.test/alpha-beta", "Soup kitchen", 3, 3, 0),
                    ("https://site.example.test/page/1", "open example page number docs", 30000, 4, 0),
                    ("https://quasar.example.test/hub", "Quasar Hub", 20, 5, 0),
                    ("https://nested.example.test/a", "wr att rs", 2, 6, 0),
                ]
                count = 30000
                for i in range(count):
                    title = f"open example page number docs site news wiki item {i}"
                    if i % 500 == 0:
                        title += " quasar hub"
                    rows.append((f"https://site{i % 97}.example.test/page/{i}", title,
                                 count - i, 1000000 + i, 0))
                con.executemany("INSERT INTO urls VALUES (?, ?, ?, ?, ?)", rows)
                con.commit()
                con.close()

                def legacy_reference(entries, query):
                    q = query.strip()
                    if len(q) < 2:
                        return []
                    q_low = q.lower()
                    hits = []
                    for url, title, visits, url_low, title_low, _netloc, _netloc_low, bonus in entries:
                        start = url_low.find("//")
                        if start >= 0:
                            start += 2
                            end = url_low.find("/", start)
                            netloc_low = url_low[start:end if end >= 0 else None]
                        else:
                            netloc_low = ""
                        sc = sp._score_fields(q_low, (title_low, netloc_low, url_low))
                        if not sc:
                            continue
                        netloc = url.split("//", 1)[-1].split("/", 1)[0] if "//" in url else ""
                        hits.append({"kind": "history", "title": title or url, "sub": netloc,
                                     "score": sc + bonus, "action": {"type": "url", "url": url}})
                        if len(hits) >= 40:
                            break
                    return hits

                first = sp.provide_history("alpha beta", time.monotonic() + 5.0)
                self.assertTrue(first)
                entries = sp._HISTORY_CACHE[str(db)][2]
                trigrams = sp._HISTORY_CACHE[str(db)][3]
                self.assertIsNotNone(sp._trigram_candidates(trigrams, "alpha beta"))
                self.assertIsNone(sp._trigram_candidates(trigrams, "ab cd"))
                queries = [
                    "alpha beta", "Alpha gamma delta", "alpha beta gamma",
                    "café", "CAFÉ crème", "ab gamma", "a b", "alpha nomatch",
                    "quasar hub", "quasar hubzzzz", "rs",
                ]
                for query in queries:
                    with sp._HISTORY_LOCK:
                        sp._HISTORY_QUERY_CACHE.clear()
                    got = sp.provide_history(query, time.monotonic() + 5.0)
                    expected = legacy_reference(entries, query)
                    self.assertEqual(got, expected, query)
                best = 1e9
                for _ in range(5):
                    with sp._HISTORY_LOCK:
                        sp._HISTORY_QUERY_CACHE.clear()
                    t0 = time.perf_counter()
                    got = sp.provide_history("quasar hub", time.monotonic() + 5.0)
                    best = min(best, (time.perf_counter() - t0) * 1000.0)
                self.assertEqual(len(got), 40)
                print(f"AI11-HISTORY-MULTIWORD: best={best:.3f}ms", flush=True)
                if STRICT_TIMING:
                    self.assertLess(best, 12.0)

    def test_multiword_bookmarks_result_parity(self):
        with tempfile.TemporaryDirectory(prefix="ai11-bm-") as td:
            base = pathlib.Path(td)
            home = base / "home"
            profile = base / "profile"
            home.mkdir()
            profile.mkdir()
            env = {
                "HOME": str(home),
                "XDG_CACHE_HOME": str(base / "cache"),
                "XDG_CONFIG_HOME": str(base / "cfg"),
                "MACSHELL_HELIUM_PROFILE": str(profile),
            }
            with mock.patch.dict(os.environ, env, clear=False):
                sp = _load("prov_ai11_bm", PROVIDERS_CORE)
                self.addCleanup(sp._close_caches)
                children = [
                    {"type": "url", "name": "Alpha Gamma", "url": "https://beta.example.test/x"},
                    {"type": "url", "name": "Café Crème", "url": "https://unicode.example.test/ü"},
                    {"type": "url", "name": "Soup kitchen", "url": "https://gamma.example.test/alpha-beta"},
                    {"type": "url", "name": "short", "url": "https://ab.example.test/"},
                    {"type": "folder", "name": "Nested", "children": [
                        {"type": "url", "name": "Nested Quasar", "url": "https://nested.example.test/"},
                    ]},
                    {"type": "url", "name": "Ignored", "url": "javascript:alert(1)"},
                ]
                path = profile / "Bookmarks"
                path.write_text(json.dumps({"roots": {"bookmark_bar": {
                    "type": "folder", "name": "Bar", "children": children}}}), encoding="utf-8")

                def legacy_reference(entries, query):
                    q = query.strip().lower()
                    hits = []
                    for url, netloc, name, name_low, netloc_low, url_low in entries:
                        sc = sp._score_fields(q, (name_low, netloc_low, url_low))
                        if sc:
                            hits.append({"kind": "bookmark", "title": name or url, "sub": netloc,
                                         "score": sc + 6, "action": {"type": "url", "url": url}})
                    return hits

                first = sp.provide_bookmarks("alpha beta", time.monotonic() + 5.0)
                self.assertTrue(first)
                entries = sp._BOOKMARKS_CACHE[str(path)][1]
                trigrams = sp._BOOKMARKS_CACHE[str(path)][2]
                self.assertIsNotNone(sp._trigram_candidates(trigrams, "alpha beta"))
                self.assertIsNone(sp._trigram_candidates(trigrams, "a b"))
                queries = [
                    "alpha beta", "Alpha Gamma", "alpha beta gamma", "café crème",
                    "CAFÉ CRÈME", "ab gamma", "a b", "nested quasar", "nomatch word",
                    "short", "ab",
                ]
                for query in queries:
                    got = sp.provide_bookmarks(query, time.monotonic() + 5.0)
                    expected = legacy_reference(entries, query)
                    self.assertEqual(got, expected, query)

    def test_cold_import_defers_tempfile_hashlib_zlib_and_stays_fast(self):
        for path in (SEARCH_CORE, PROVIDERS_CORE):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name, {"tempfile", "hashlib", "zlib"}, path.name)
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, {"tempfile", "hashlib", "zlib"}, path.name)
        probe = (
            "import sys, time\n"
            "path = sys.argv[1]\n"
            "src = open(path, 'rb').read()\n"
            "code = compile(src, path, 'exec')\n"
            "mod = type(sys)('m')\n"
            "mod.__file__ = path\n"
            "t0 = time.perf_counter()\n"
            "exec(code, mod.__dict__)\n"
            "dt = (time.perf_counter() - t0) * 1000.0\n"
            "bad = [n for n in ('tempfile', 'hashlib', 'zlib') if n in sys.modules]\n"
            "print(f'{dt:.4f} {bad}')\n"
        )
        for path in (SEARCH_CORE, PROVIDERS_CORE):
            times = []
            for _ in range(3):
                res = subprocess.run(
                    [sys.executable, "-S", "-I", "-B", "-c", probe, str(path)],
                    capture_output=True, text=True, timeout=20,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                line = res.stdout.strip().splitlines()[-1]
                dt_text, bad_text = line.split(" ", 1)
                self.assertEqual(bad_text, "[]", f"{path.name}: {line}")
                times.append(float(dt_text))
            med = statistics.median(times)
            print(f"AI11-COLD-IMPORT {path.name}: median={med:.2f}ms", flush=True)
            if STRICT_TIMING:
                self.assertLess(med, 20.0, f"{path.name} cold import median {med:.2f}ms")


if __name__ == "__main__":
    unittest.main()
