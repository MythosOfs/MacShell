"""AI7-Wave 6 tests: Spotlight search hardening.

Covers:
  * mtime-first early-break trigram scan with zero-alloc exact-case fast path,
  * upsert unchanged-file skip + lowercase-only removal fast path,
  * crash-safe corrupt-marshal snapshot recovery (7 chaos cases),
  * lazy slim-tuple top-K heap + non-finite float guard in dumps().

100% isolated, CPU-only, temporary directories only, no bytecode writes.
"""
from __future__ import annotations

import array
import heapq
import importlib.util
import json
import os
import pathlib
import struct
import sys
import tempfile
import time
import tracemalloc
import unittest
import zlib
from unittest import mock
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parents[1]
SEARCH_CORE_PY = ROOT / "MacShell" / "assets" / "spotlight_search_core.py"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


def _write_snapshot(ss, path: str, obj) -> None:
    _write_snapshot_payload(ss, path, _marshal_dumps(obj))


def _marshal_dumps(obj) -> bytes:
    import marshal
    return marshal.dumps(obj, 4)


def _marshal_loads(payload: bytes):
    import marshal
    return marshal.loads(payload)


def _write_snapshot_payload(ss, path: str, payload: bytes) -> None:
    header = ss._SNAP_HEADER.pack(
        ss._SNAP_MAGIC, ss._SNAP_VERSION, zlib.crc32(payload) & 0xFFFFFFFF, len(payload)
    )
    pathlib.Path(path).write_bytes(header + payload)


def _read_snapshot(path: str):
    raw = pathlib.Path(path).read_bytes()
    hdr_len = struct.calcsize("<8sIIQ")
    obj = _marshal_loads(raw[hdr_len:])
    return obj


def _entry(path: str, *, is_dir: bool = False, size: int = 100, mtime: float = 1.0,
           mns: int = 1, name_low: str | None = None) -> tuple:
    if name_low is None:
        name_low = path.rsplit("/", 1)[-1].lower()
    return (path, is_dir, size, mtime, mns, name_low)


class TrigramFastPathTests(unittest.TestCase):
    """1500 x 32 KiB corpus with frequent 'def': same results, fast, low alloc."""

    FILE_COUNT = 1500
    FILE_SIZE = 32 * 1024

    @classmethod
    def setUpClass(cls):
        cls.ss = _load("ss_ai7w6_trigram", SEARCH_CORE_PY)
        cls.text_files = []
        cls.mtimes = []
        filler_line = "def helper_function_" + ("x" * 60) + "\n"
        filler_no_def = "plain filler content " + ("y" * 60) + "\n"
        for i in range(cls.FILE_COUNT):
            if i == cls.FILE_COUNT - 1:
                body = ("line one\nline two\nİstanbul mixed\nDeF target line here\n") + filler_no_def * 450
            elif i % 7 == 0:
                body = ("header\nstill no match\nDeF mixed hit line\n") + filler_no_def * 450
            else:
                body = filler_line * (cls.FILE_SIZE // len(filler_line) + 2)
            path = f"/corpus/file_{i:04d}.txt"
            mt = float(i)
            # Every file carries the 'def' trigram (exact lowercase or mixed-case only).
            cls.text_files.append((path, len(body.encode("utf-8")), mt, i, body, 0))
            cls.mtimes.append(mt)
        bucket = array.array("I", range(cls.FILE_COUNT))
        cls.idx = {
            "entries": [],
            "text_files": cls.text_files,
            "trigrams": {"def": bucket},
            "over_text_cap": False,
            "scan_roots": [],
        }

    def _reference_results(self, ql: str, cap: int) -> list[dict]:
        # Legacy behavior: scan all candidates, collect hits, stable-sort by -mtime.
        hits = []
        for tidx, item in enumerate(self.text_files):
            if item is None:
                continue
            fpath, sz, mt, _mns, raw_text, _cost = item
            low = raw_text.lower()
            pos = low.find(ql)
            if pos < 0:
                continue
            ls = raw_text.rfind("\n", 0, pos) + 1
            le = raw_text.find("\n", pos)
            if le < 0:
                le = len(raw_text)
            line_text = raw_text[ls:le].strip()
            lineno = raw_text.count("\n", 0, pos) + 1
            if ql not in line_text.lower():
                for i, ln in enumerate(raw_text.splitlines(), 1):
                    if ql in ln.lower():
                        lineno = i
                        line_text = ln.strip()
                        break
            hits.append((60, mt, tidx, fpath, sz, line_text, lineno))
        hits.sort(key=lambda h: (-h[0], -h[1]))
        out = []
        for score, mt, _tidx, fpath, sz, line_text, lineno in hits:
            if len(out) >= cap:
                break
            out.append({
                "path": fpath,
                "isDir": False,
                "snippet": f"L{lineno}: {line_text}"[:160],
                "size": sz,
                "mtime": mt,
                "score": score,
            })
        return out

    def test_results_match_reference_with_mtime_ranking_and_mixed_case(self):
        results = self.ss._search_indexed(self.idx, "def", "def", 10)
        expected = self._reference_results("def", 20)[:10]
        self.assertEqual(results, expected)
        self.assertEqual(len(results), 10)
        # Newest file (mixed-case 'DeF' + Unicode 'İ') must rank first.
        self.assertEqual(results[0]["path"], f"/corpus/file_{self.FILE_COUNT - 1:04d}.txt")
        self.assertIn("L4:", results[0]["snippet"])
        self.assertIn("DeF target line here", results[0]["snippet"])
        # Mixed-case-only file hit must include the exact line number.
        mixed = [r for r in results if r["path"] == "/corpus/file_1498.txt"]
        self.assertEqual(len(mixed), 1)
        self.assertIn("L3:", mixed[0]["snippet"])
        mtimes = [r["mtime"] for r in results]
        self.assertEqual(mtimes, sorted(mtimes, reverse=True))

    def test_mixed_case_before_exact_case_returns_first_line(self):
        text = "Foo bar\nfoo bar"
        idx = {
            "entries": [],
            "text_files": [("/corpus/mixed.txt", len(text), 1.0, 1, text, 0)],
            "trigrams": {"foo": array.array("I", [0])},
            "over_text_cap": False,
            "scan_roots": [],
        }
        results = self.ss._search_indexed(idx, "foo", "foo", 5)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["snippet"], "L1: Foo bar")

    def test_query_latency_and_tracemalloc_peak(self):
        # Warm code paths first.
        self.ss._search_indexed(self.idx, "def", "def", 10)
        samples = []
        for _ in range(11):
            t0 = time.perf_counter()
            res = self.ss._search_indexed(self.idx, "def", "def", 10)
            samples.append((time.perf_counter() - t0) * 1000.0)
            self.assertEqual(len(res), 10)
        samples.sort()
        median_ms = samples[len(samples) // 2]
        best_ms = samples[0]
        tracemalloc.start()
        try:
            res = self.ss._search_indexed(self.idx, "def", "def", 10)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(len(res), 10)
        print(
            f"\nAI7-WAVE6-TRIGRAM: median={median_ms:.3f}ms best={best_ms:.3f}ms peak={peak} bytes",
            flush=True,
        )
        if STRICT_TIMING:
            self.assertLess(median_ms, 10.0, f"trigram query too slow: {median_ms:.3f} ms")
        self.assertLess(peak, 512 * 1024, f"trigram query alloc peak too high: {peak} bytes")


class UpsertRemovalTests(unittest.TestCase):
    def test_repeated_upsert_unchanged_file_does_not_open(self):
        ss = _load("ss_ai7w6_upsert", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        with tempfile.TemporaryDirectory(prefix="ai7w6-up-", dir="/tmp") as td:
            docs = pathlib.Path(td) / "Documents"
            docs.mkdir()
            note = docs / "note.txt"
            note.write_text("alpha beta gamma\n", encoding="utf-8")
            root = str(pathlib.Path(td).resolve())
            idx = ss._build_root_index(root)
            self.addCleanup(ss._close_root_inotify, idx)
            path = str(note.resolve())
            self.assertIn(path, idx["text_by_path"])
            real_open = open
            calls = []

            def spy_open(*args, **kwargs):
                calls.append(args[0] if args else None)
                return real_open(*args, **kwargs)

            with mock.patch("builtins.open", spy_open):
                for _ in range(5):
                    self.assertTrue(ss._root_upsert_path(idx, path))
            self.assertEqual(calls, [], "unchanged upsert must skip open()")

    def test_removal_of_already_lowercase_file_is_exact(self):
        ss = _load("ss_ai7w6_remove", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        with tempfile.TemporaryDirectory(prefix="ai7w6-rm-", dir="/tmp") as td:
            docs = pathlib.Path(td) / "Documents"
            docs.mkdir()
            note = docs / "lower.txt"
            body = "already lowercase needle_token body\n"
            note.write_text(body, encoding="utf-8")
            root = str(pathlib.Path(td).resolve())
            idx = ss._build_root_index(root)
            self.addCleanup(ss._close_root_inotify, idx)
            path = str(note.resolve())
            self.assertIn(path, idx["text_by_path"])
            self.assertTrue(idx["text_files"][idx["text_by_path"][path]][4].islower())
            text_bytes_before = idx["text_bytes"]
            postings_before = idx["posting_count"]
            ss._root_remove_text(idx, path)
            self.assertNotIn(path, idx["text_by_path"])
            self.assertTrue(all(item is None for item in idx["text_files"]))
            self.assertLess(idx["text_bytes"], text_bytes_before)
            self.assertLess(idx["posting_count"], postings_before)
            # Every trigram of the removed body must have been discarded.
            for token in ("already", "needle", "lowercase"):
                tg = token[:3]
                self.assertNotIn(tg, idx["trigrams"])
            self.assertEqual(ss._search_indexed(idx, "needle_token", "needle_token", 5), [])


class SnapshotRecoveryTests(unittest.TestCase):
    def _setup_env(self, name: str):
        ss = _load(name, SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        td = tempfile.TemporaryDirectory(prefix="ai7w6-snap-", dir="/tmp")
        self.addCleanup(td.cleanup)
        cache = pathlib.Path(td.name) / "cache"
        cache.mkdir()
        patcher = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)})
        patcher.start()
        self.addCleanup(patcher.stop)
        root = pathlib.Path(td.name) / "root"
        docs = root / "Documents"
        docs.mkdir(parents=True)
        (docs / "note.txt").write_text("alpha needle omega\n", encoding="utf-8")
        root_s = str(root.resolve())
        idx = ss._build_root_index(root_s)
        ss._close_root_inotify(idx)
        scan_roots = ss._scan_roots_for(root_s)
        snap = ss._snapshot_path("search", root_s.encode("utf-8", errors="surrogatepass"))
        self.assertIsNotNone(snap)
        self.assertTrue(os.path.exists(snap), "valid snapshot was not written")
        return ss, root_s, scan_roots, snap

    def _assert_recovers(self, ss, root_s, scan_roots, snap, *, check_unlinked=True):
        self.assertIsNone(ss._load_search_snapshot(root_s, scan_roots))
        if check_unlinked:
            self.assertFalse(os.path.exists(snap), "defective regular .snap was not removed")
        rebuilt = ss._build_root_index(root_s)
        self.addCleanup(ss._close_root_inotify, rebuilt)
        hits = ss._search_indexed(rebuilt, "needle", "needle", 5)
        self.assertTrue(any(h["path"].endswith("note.txt") for h in hits), "rebuild lost corpus")

    def test_a_valid_crc_truncated_entry_tuple(self):
        ss, root_s, scan_roots, snap = self._setup_env("ss_ai7w6_snap_a")
        obj = list(_read_snapshot(snap))
        entries = list(obj[3])
        idx = next(i for i, item in enumerate(entries) if item is not None)
        entries[idx] = entries[idx][:5]  # truncated from 6 to 5 fields
        obj[3] = tuple(entries)
        _write_snapshot(ss, snap, tuple(obj))
        self._assert_recovers(ss, root_s, scan_roots, snap)

    def test_b_valid_crc_unaligned_raw_bucket(self):
        ss, root_s, scan_roots, snap = self._setup_env("ss_ai7w6_snap_b")
        obj = list(_read_snapshot(snap))
        trigrams = list(obj[5])
        self.assertTrue(trigrams)
        key, _bucket = trigrams[0]
        trigrams[0] = (key, b"\x01\x02\x03")  # 3 bytes, not multiple of 4
        obj[5] = tuple(trigrams)
        _write_snapshot(ss, snap, tuple(obj))
        self._assert_recovers(ss, root_s, scan_roots, snap)

    def test_c_valid_crc_out_of_range_tidx(self):
        ss, root_s, scan_roots, snap = self._setup_env("ss_ai7w6_snap_c")
        obj = list(_read_snapshot(snap))
        trigrams = list(obj[5])
        key, _bucket = trigrams[0]
        bad_bucket = array.array("I", [999999])
        if sys.byteorder != "little":
            bad_bucket.byteswap()
        trigrams[0] = (key, bad_bucket.tobytes())
        obj[5] = tuple(trigrams)
        _write_snapshot(ss, snap, tuple(obj))
        self._assert_recovers(ss, root_s, scan_roots, snap)

    def test_d_deeply_nested_marshal_recursion_error(self):
        ss, root_s, scan_roots, snap = self._setup_env("ss_ai7w6_snap_d")
        # Hand-built marshal v4 nesting: TYPE_TUPLE(1) x depth + empty tuple.
        payload = b"\xa9\x01" * 5000 + b"\xa9\x00"
        _write_snapshot_payload(ss, snap, payload)
        with self.assertRaises((RecursionError, ValueError)):
            _marshal_loads(payload)  # sanity: deep payload trips marshal recursion guard
        self._assert_recovers(ss, root_s, scan_roots, snap)
        # Ensure a direct RecursionError from marshal.loads is also contained.
        rebuilt = ss._build_root_index(root_s)
        ss._close_root_inotify(rebuilt)
        self.assertTrue(os.path.exists(snap))
        with mock.patch("marshal.loads", side_effect=RecursionError("too deep")):
            self.assertIsNone(ss._load_search_snapshot(root_s, scan_roots))
        self.assertFalse(os.path.exists(snap))
        rebuilt = ss._build_root_index(root_s)
        self.addCleanup(ss._close_root_inotify, rebuilt)
        hits = ss._search_indexed(rebuilt, "needle", "needle", 5)
        self.assertTrue(any(h["path"].endswith("note.txt") for h in hits))

    def test_e_symlink_at_snapshot_path_is_rejected_without_touching_target(self):
        ss, root_s, scan_roots, snap = self._setup_env("ss_ai7w6_snap_e")
        target = pathlib.Path(snap).parent / "target.bin"
        target.write_bytes(b"do not delete me")
        os.unlink(snap)
        os.symlink(target, snap)
        self.assertIsNone(ss._load_search_snapshot(root_s, scan_roots))
        self.assertTrue(target.exists(), "symlink target must never be deleted")
        self.assertEqual(target.read_bytes(), b"do not delete me")
        self.assertTrue(os.path.islink(snap), "symlink itself must not be unlinked")
        # _build_root_index must still recover (atomic replace overwrites the symlink).
        rebuilt = ss._build_root_index(root_s)
        self.addCleanup(ss._close_root_inotify, rebuilt)
        hits = ss._search_indexed(rebuilt, "needle", "needle", 5)
        self.assertTrue(any(h["path"].endswith("note.txt") for h in hits))
        self.assertTrue(target.exists())

    def test_f_oversized_snapshot_over_128mib(self):
        ss, root_s, scan_roots, snap = self._setup_env("ss_ai7w6_snap_f")
        os.unlink(snap)
        with open(snap, "wb") as fh:
            fh.truncate(128 * 1024 * 1024 + 1)  # sparse; never read into RAM
        self._assert_recovers(ss, root_s, scan_roots, snap)


class HeapAndDumpsTests(unittest.TestCase):
    def test_50k_single_char_query_top40_sorting_and_speed(self):
        ss = _load("ss_ai7w6_heap", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        entries = []
        for i in range(50_000):
            if i % 3 == 0:
                path = f"/corpus/a_prefix_{i:05d}.txt"
                name_low = f"a_prefix_{i:05d}.txt"
            else:
                path = f"/corpus/z_{i:05d}_a_mid.txt"
                name_low = f"z_{i:05d}_a_mid.txt"
            entries.append((path, False, i, float(i), i, name_low))
        idx = {
            "entries": entries,
            "text_files": [],
            "trigrams": {},
            "over_text_cap": False,
            "scan_roots": [],
        }
        expected = sorted(
            ((95 if item[5].startswith("a") else 75, float(item[3]), item[0]) for item in entries),
            key=lambda h: (-h[0], -h[1]),
        )[:20]
        samples = []
        for _ in range(7):
            t0 = time.perf_counter()
            results = ss._search_indexed(idx, "a", "a", 20)
            samples.append((time.perf_counter() - t0) * 1000.0)
        samples.sort()
        best_ms = samples[0]
        print(f"\nAI7-WAVE6-HEAP-50K: best={best_ms:.3f}ms median={samples[3]:.3f}ms", flush=True)
        self.assertEqual(len(results), 20)
        self.assertEqual([r["path"] for r in results], [h[2] for h in expected])
        scored = [(r["score"], r["mtime"]) for r in results]
        self.assertEqual(scored, sorted(scored, key=lambda s: (-s[0], -s[1])))
        if STRICT_TIMING:
            self.assertLess(best_ms, 60.0, f"50k single-char query too slow: {best_ms:.3f} ms")

    def test_limit_zero_and_negative_return_empty(self):
        ss = _load("ss_ai7w6_limit", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        idx = {
            "entries": [_entry("/corpus/a_file.txt", size=10, mtime=2.0, mns=2)],
            "text_files": [],
            "trigrams": {},
            "over_text_cap": False,
            "scan_roots": [],
        }
        self.assertEqual(ss._search_indexed(idx, "a", "a", 0), [])
        self.assertEqual(ss._search_indexed(idx, "a", "a", -1), [])

    def test_tie_breaking_matches_legacy_heap_on_equal_score_mtime(self):
        ss = _load("ss_ai7w6_tie", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        mt = 5.0
        entries = [
            (f"/corpus/a{i}.txt", False, 10 + i, mt, i, f"a{i}.txt")
            for i in range(5)
        ]
        idx = {
            "entries": entries,
            "text_files": [],
            "trigrams": {},
            "over_text_cap": False,
            "scan_roots": [],
        }
        # Exact origin/main heap algorithm: equal (sc, mt) evicts the oldest seq.
        cap = 2
        top = []
        seq = 0
        for path_str, is_dir, sz, emt, _mns, name_low in entries:
            if "a" not in name_low:
                continue
            sc = 95 if name_low.startswith("a") else 75
            rec = {
                "path": path_str,
                "isDir": is_dir,
                "snippet": "",
                "size": sz,
                "mtime": emt,
                "score": sc,
            }
            heapq.heappush(top, (sc, emt, seq, rec))
            seq += 1
            if len(top) > cap:
                heapq.heappop(top)
        expected = [rec for _sc, _mt, _seq, rec in top]
        expected.sort(key=lambda r: (-int(r["score"]), -float(r["mtime"])))
        expected = expected[:1]
        actual = ss._search_indexed(idx, "a", "a", 1)
        self.assertEqual(actual, expected)
        # Regression guard: the buggy '<=' skip kept seq 0 instead of the newer heap winners.
        self.assertEqual(actual[0]["path"], "/corpus/a3.txt")

    def test_dumps_maps_non_finite_floats_to_null(self):
        ss = _load("ss_ai7w6_dumps", SEARCH_CORE_PY)
        text = ss.dumps({"x": float("nan"), "y": float("inf"), "z": float("-inf"),
                         "n": 7, "f": 1.5, "l": [float("nan"), True]})
        self.assertEqual(text, '{"x":null,"y":null,"z":null,"n":7,"f":1.5,"l":[null,true]}')
        parsed = json.loads(text)
        self.assertIsNone(parsed["x"])
        self.assertIsNone(parsed["y"])
        self.assertIsNone(parsed["z"])
        self.assertEqual(parsed["n"], 7)
        self.assertEqual(parsed["f"], 1.5)
        self.assertEqual(parsed["l"], [None, True])


if __name__ == "__main__":
    unittest.main()
