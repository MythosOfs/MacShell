"""AI8-Wave 3 tests: Spotlight window scan parity, basename trigram queries, snapshot and IO hardening.

Covers:
  * mixed-case window lowering fast path (incl. ``İ`` length-changing case folding),
  * 50k-entry basename queries: 1-char scan speed, 3+ char trigram lookup speed, tie-breaking parity,
  * basename trigram index maintenance across upsert/removal,
  * ``_load_content_snapshot`` chaos suite (symlink, oversized, corrupt marshal, out-of-bounds postings),
  * FIFO/symlink file reads never follow or block,
  * ``provide_history`` deadline interruption keeps the cached read-only connection alive.

100% isolated, CPU-only, temporary directories only, no bytecode writes.
"""
from __future__ import annotations

import array
import heapq
import importlib.util
import marshal
import os
import pathlib
import random
import sqlite3
import stat
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib
from unittest import mock
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parents[1]
SEARCH_CORE_PY = ROOT / "MacShell" / "assets" / "spotlight_search_core.py"
PROVIDERS_CORE_PY = ROOT / "MacShell" / "assets" / "spotlight_providers_core.py"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


def _legacy_window_scan(raw_text: str, ql: str) -> int:
    window = max(16 * 1024, len(ql) + 1)
    overlap = max(len(ql) - 1, 0)
    n = len(raw_text)
    start = 0
    while start < n:
        end = min(start + window, n)
        win = raw_text[start:end]
        if win.islower():
            lpos = win.find(ql)
            if lpos >= 0:
                return start + lpos
        else:
            lpos = win.lower().find(ql)
            if lpos >= 0:
                acc = 0
                raw_off = 0
                for ch in win:
                    nxt = acc + len(ch.lower())
                    if lpos < nxt:
                        break
                    acc = nxt
                    raw_off += 1
                return start + raw_off
        if end >= n:
            break
        nxt_start = end - overlap
        start = nxt_start if nxt_start > start else end
    return -1


def _legacy_name_query(entries: list, ql: str, limit: int) -> list[dict]:
    """origin/main 50k basename scan: per-entry tuple build, heappush + heappop."""
    cap = limit * 2
    top: list = []
    seq = 0
    for item in entries:
        if item is None:
            continue
        path_str, is_dir, sz, mt, _mns, name_low = item
        if ql not in name_low:
            continue
        sc = (100 if name_low.startswith(ql) else 80) if is_dir else (95 if name_low.startswith(ql) else 75)
        if len(top) >= cap and (sc, mt) < (top[0][0], top[0][1]):
            continue
        heapq.heappush(top, (sc, mt, seq, path_str, is_dir, sz))
        seq += 1
        if len(top) > cap:
            heapq.heappop(top)
    out = [{"path": p, "isDir": d, "snippet": "", "size": s, "mtime": m, "score": sc}
           for sc, m, _seq, p, d, s in top]
    out.sort(key=lambda r: (-int(r["score"]), -float(r["mtime"])))
    return out[:limit]


def _entries_50k() -> list[tuple]:
    entries = []
    for i in range(50_000):
        if i % 3 == 0:
            path = f"/corpus/a_prefix_{i:05d}.txt"
            name_low = f"a_prefix_{i:05d}.txt"
        else:
            path = f"/corpus/z_{i:05d}_a_mid.txt"
            name_low = f"z_{i:05d}_a_mid.txt"
        entries.append((path, False, i, float(i), i, name_low))
    return entries


def _basename_trigram_index(entries: list[tuple]) -> tuple[dict, int]:
    trigrams: dict[str, array.array] = {}
    postings = 0
    for i, item in enumerate(entries):
        name_low = item[5]
        for tg in {name_low[j:j + 3] for j in range(len(name_low) - 2)}:
            bucket = trigrams.get(tg)
            if bucket is None:
                trigrams[tg] = array.array("I", (i,))
                postings += 1
            else:
                bucket.append(i)
                postings += 1
    return trigrams, postings


def _plain_idx(entries: list[tuple]) -> dict:
    return {
        "entries": entries,
        "entry_by_path": {item[0]: i for i, item in enumerate(entries) if item is not None},
        "free_entry_slots": [],
        "text_files": [],
        "text_by_path": {},
        "free_text_slots": [],
        "trigrams": {},
        "text_bytes": 0,
        "posting_count": 0,
        "ram_bytes": 0,
        "over_entry_cap": False,
        "over_text_cap": False,
        "text_capped": False,
        "scan_roots": [],
    }


class WindowScanTests(unittest.TestCase):
    """Mixed-case bodies must find the first lowercase match without per-char mapping."""

    def test_mixed_case_fast_path_matches_legacy_across_offsets(self):
        ss = _load("ss_ai8w3_window_parity", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        filler = "MixedCase Body Line " * 40
        for pad in (0, 1, 4096, 16_383, 16_384, 16_385, 40_000):
            body = filler[:0] + ("Z" * pad) + "unique Needle Token here\n" + filler
            for needle in ("needle token", "n", "token here"):
                self.assertEqual(
                    ss._find_lowercase_in_windows(body, needle),
                    _legacy_window_scan(body, needle),
                    f"offset mismatch for needle={needle!r} pad={pad}",
                )
                self.assertEqual(ss._find_lowercase_in_windows(body, needle), body.lower().find(needle))

    def test_istanbul_length_changing_case_fold_parity(self):
        ss = _load("ss_ai8w3_window_unicode", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        # ``İ`` (U+0130) lowercases to ``i`` + U+0307, so the lowered window is longer than the raw one.
        lowered = "i\u0307stanbul"
        body = ("Plain filler text " * 900) + "Not Istanbul but İstanbul mixed\n"
        self.assertGreater(len(body.lower()), len(body))
        pos = ss._find_lowercase_in_windows(body, lowered)
        self.assertEqual(pos, body.lower().find(lowered))
        self.assertGreaterEqual(pos, 0)
        self.assertEqual(body[pos:pos + len("İstanbul")], "İstanbul")
        # A needle inside the following window must still map back to the raw offset.
        body2 = body + ("tail " * 9000) + "end İSTANBUL marker\n"
        self.assertEqual(ss._find_lowercase_in_windows(body2, lowered), body2.lower().find(lowered))
        # Raw offsets stay 2 chars behind the lowered copy (both ``İ`` fold into two chars).
        marker_raw = ss._find_lowercase_in_windows(body2, "marker")
        self.assertEqual(marker_raw, _legacy_window_scan(body2, "marker"))
        self.assertEqual(body2[marker_raw:marker_raw + len("marker")], "marker")
        self.assertEqual(body2.lower().find("marker") - marker_raw, 2)

    def test_mixed_case_scan_is_faster_than_char_by_char_mapping(self):
        ss = _load("ss_ai8w3_window_speed", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        body = ("MiXeD cAsE BoDy LiNe " * 800) + "the unique Needle sits in window one\n" + ("Tail Text " * 20_000)
        self.assertEqual(ss._find_lowercase_in_windows(body, "unique needle"),
                         body.lower().find("unique needle"))

        def _best(fn, repeats: int = 15) -> float:
            best = float("inf")
            for _ in range(repeats):
                t0 = time.perf_counter()
                fn(body, "unique needle")
                best = min(best, time.perf_counter() - t0)
            return best

        new_best = _best(ss._find_lowercase_in_windows)
        legacy_best = _best(_legacy_window_scan)
        print(f"\nAI8-WAVE3-WINDOW-SCAN: new={new_best * 1000:.3f}ms legacy={legacy_best * 1000:.3f}ms",
              flush=True)
        self.assertLess(new_best, 0.5 if STRICT_TIMING else 5.0, "mixed-case window fast path stalled")
        if STRICT_TIMING:
            self.assertLess(new_best, 0.002, "mixed-case window fast path too slow")
            self.assertGreater(legacy_best, new_best, "expected the char-by-char mapping to be slower")


class NameQueryTests(unittest.TestCase):
    """50k basename scans: scalar heap fast path plus basename trigram candidates."""

    @classmethod
    def setUpClass(cls):
        cls.ss = _load("ss_ai8w3_names", SEARCH_CORE_PY)
        cls.entries = _entries_50k()
        cls.idx = _plain_idx(cls.entries)
        cls.trigrams, cls.postings = _basename_trigram_index(cls.entries)
        cls.tg_idx = dict(cls.idx, entry_trigrams=cls.trigrams, entry_posting_count=cls.postings)

    @classmethod
    def tearDownClass(cls):
        cls.ss._close_all_root_indexes()

    def test_50k_single_char_speed_and_tie_break_parity(self):
        expected = _legacy_name_query(self.entries, "a", 20)
        for _ in range(3):
            self.ss._search_indexed(self.idx, "a", "a", 20)
            _legacy_name_query(self.entries, "a", 20)
        actual = self.ss._search_indexed(self.idx, "a", "a", 20)
        self.assertEqual(actual, expected, "1-char heap fast path changed ranking or tie-breaking")
        # Interleaved so a load spike under the parallel test runner hits both sides alike.
        new_best = legacy_best = float("inf")
        for _ in range(9):
            t0 = time.perf_counter()
            self.ss._search_indexed(self.idx, "a", "a", 20)
            new_best = min(new_best, time.perf_counter() - t0)
            t0 = time.perf_counter()
            _legacy_name_query(self.entries, "a", 20)
            legacy_best = min(legacy_best, time.perf_counter() - t0)
        print(f"\nAI8-WAVE3-NAME-1CHAR-50K: new={new_best * 1000:.3f}ms legacy={legacy_best * 1000:.3f}ms",
              flush=True)
        if STRICT_TIMING:
            self.assertLess(new_best, 0.040, f"50k 1-char query too slow: {new_best * 1000:.3f} ms")
        if STRICT_TIMING:
            self.assertLess(new_best, legacy_best, "1-char scan did not get faster than the legacy heap")

    def test_50k_trigram_query_speed_and_parity(self):
        ql = "prefix_001"
        expected = _legacy_name_query(self.entries, ql, 20)
        for _ in range(3):
            self.ss._search_indexed(self.tg_idx, ql, ql, 20)
            _legacy_name_query(self.entries, ql, 20)
        actual = self.ss._search_indexed(self.tg_idx, ql, ql, 20)
        self.assertEqual(actual, expected, "trigram candidate scan changed ranking")
        new_best = 9e9
        legacy_best = 9e9
        for _ in range(9):
            t0 = time.perf_counter()
            self.ss._search_indexed(self.tg_idx, ql, ql, 20)
            new_best = min(new_best, time.perf_counter() - t0)
            t0 = time.perf_counter()
            _legacy_name_query(self.entries, ql, 20)
            legacy_best = min(legacy_best, time.perf_counter() - t0)
        print(f"\nAI8-WAVE3-NAME-TRIGRAM-50K: new={new_best * 1000:.3f}ms "
              f"legacy={legacy_best * 1000:.3f}ms", flush=True)
        self.assertLess(new_best, 0.5 if STRICT_TIMING else 5.0,
                        f"trigram name query stalled: {new_best * 1000:.3f} ms")
        if STRICT_TIMING:
            self.assertLess(new_best, 0.002, f"trigram name query too slow: {new_best * 1000:.3f} ms")
            self.assertGreater(legacy_best / new_best, 4.0, "trigram lookup must beat the linear scan")

    def test_trigram_path_keeps_no_match_and_limit_parity(self):
        self.assertEqual(self.ss._search_indexed(self.tg_idx, "zulu_quux", "zulu_quux", 20), [])
        self.assertEqual(self.ss._search_indexed(self.tg_idx, "prefix_001", "prefix_001", 0), [])
        capped = self.ss._search_indexed(self.tg_idx, "prefix_001", "prefix_001", 5)
        self.assertEqual(len(capped), 5)
        self.assertEqual(capped, _legacy_name_query(self.entries, "prefix_001", 5))

    def test_name_trigrams_are_maintained_on_upsert_and_removal(self):
        ss = self.ss
        with tempfile.TemporaryDirectory(prefix="ai8w3-nameidx-", dir="/tmp") as td:
            docs = pathlib.Path(td) / "Documents"
            docs.mkdir()
            alpha = docs / "alpha_report.md"
            alpha.write_text("alpha body\n", encoding="utf-8")
            root = str(pathlib.Path(td).resolve())
            idx = ss._build_root_index(root)
            self.addCleanup(ss._close_root_inotify, idx)
            self.assertIsNone(idx["entry_trigrams"])
            gamma = docs / "gamma_notes.md"
            gamma.write_text("gamma body\n", encoding="utf-8")
            self.assertTrue(ss._root_upsert_path(idx, str(gamma.resolve())))
            self.assertTrue(ss._search_indexed(idx, "g", "g", 5))
            self.assertIsNone(idx["entry_trigrams"], "only a 3+ char name query may build the index")
            ram_before = idx["ram_bytes"]
            self.assertTrue(ss._search_indexed(idx, "rep", "rep", 5))
            self.assertGreater(idx["entry_posting_count"], 0)
            self.assertEqual(idx["ram_bytes"], ss._index_ram_bytes(idx))
            self.assertGreater(idx["ram_bytes"], ram_before)
            self.assertTrue(ss._search_indexed(idx, "report", "report", 5))
            self.assertTrue(ss._search_indexed(idx, "alpha_rep", "alpha_rep", 5))

            beta = docs / "beta_summary.md"
            beta.write_text("beta body\n", encoding="utf-8")
            self.assertTrue(ss._root_upsert_path(idx, str(beta.resolve())))
            self.assertTrue(ss._search_indexed(idx, "summary", "summary", 5))
            self.assertFalse(ss._search_indexed(idx, "summary_x", "summary_x", 5))

            os.unlink(str(beta.resolve()))
            ss._root_remove_entry(idx, str(beta.resolve()))
            self.assertEqual(ss._search_indexed(idx, "summary", "summary", 5), [])
            self.assertTrue(ss._search_indexed(idx, "report", "report", 5))
            for tg in {t for t in idx["entry_trigrams"] if "beta" in t}:
                self.assertTrue(idx["entry_trigrams"][tg], "empty basename trigram bucket left behind")
            self.assertTrue(ss._search_indexed(idx, "gamma_no", "gamma_no", 5))


class SearchSnapshotStalenessTests(unittest.TestCase):
    """Snapshot indexes must check every posting on load and every file before serving it, whatever the size."""

    def test_posting_bound_check_matches_brute_force(self):
        ss = _load("ss_ai8w3_postings", SEARCH_CORE_PY)
        rng = random.Random(575)
        for _ in range(3000):
            n = rng.choice([1, 2, 255, 256, 257, 4000, 4096, 0xFF00, 0xFF01, 0x10000,
                            rng.randrange(1, 1 << 20)])
            pool = [0, 1, n - 1, n, n + 1, 0xFF, 0x100, 0xFFFF, 0x10000, 0xFFFF0000,
                    0xFFFFFFFF, (n & 0xFF00) | 0xFF, rng.randrange(1 << 32), rng.randrange(n)]
            values = [rng.choice(pool) % (1 << 32) for _ in range(rng.randrange(0, 40))]
            blob = array.array("I", values)
            if sys.byteorder != "little":
                blob.byteswap()
            self.assertEqual(ss._postings_below(blob.tobytes(), n), all(v < n for v in values),
                             (n, values))

    def test_changed_and_deleted_files_in_large_snapshot_are_never_served(self):
        with tempfile.TemporaryDirectory(prefix="ai8w3-stale-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            for i in range(2100):
                (docs / f"doc_{i:05d}.md").write_text(f"body tok{i:05d}x\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(base / "cache"),
                                              "HOME": str(base)}):
                ss = _load("ss_ai8w3_stale", SEARCH_CORE_PY)
                self.addCleanup(ss._close_all_root_indexes)
                root = str(base.resolve())
                ss._close_root_inotify(ss._build_root_index(root))
                warm = ss._build_root_index(root)
                ss._close_root_inotify(warm)
                self.assertIn("unverified_text", warm, "second build must come from the snapshot")
                self.assertEqual(len(warm["text_by_path"]), 2100)
                self.assertIsNone(warm["entry_trigrams"])

                # In-place edit and a deletion with the directory mtime put back: only the
                # per-file check can see either change.
                docs_mtime = docs.stat().st_mtime_ns
                last = docs / "doc_02099.md"
                last.write_text("body fresh_marker_x\n", encoding="utf-8")
                st = last.stat()
                os.utime(last, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
                gone = docs / "doc_00001.md"
                gone_path = str(gone.resolve())
                gone.unlink()
                os.utime(docs, ns=(docs.stat().st_atime_ns, docs_mtime))
                self.assertEqual(docs.stat().st_mtime_ns, docs_mtime)

                idx = ss._build_root_index(root)
                self.addCleanup(ss._close_root_inotify, idx)
                self.assertIn("unverified_text", idx)
                self.assertTrue(ss._search_indexed(idx, "d", "d", 5))
                self.assertNotIn("unverified_text", idx, "the first query of any kind must verify")
                self.assertFalse(gone_path in idx["text_by_path"], "deleted file still indexed")
                self.assertFalse(gone_path in idx["entry_by_path"], "deleted file still indexed")
                self.assertTrue(ss._search_indexed(idx, "fresh_marker_x", "fresh_marker_x", 5))
                self.assertEqual(ss._search_indexed(idx, "tok02099x", "tok02099x", 5), [])
                self.assertEqual(ss._search_indexed(idx, "tok00001x", "tok00001x", 5), [])
                self.assertTrue(ss._search_indexed(idx, "tok02098x", "tok02098x", 5))
                edited = idx["entries"][idx["entry_by_path"][str(last.resolve())]]
                self.assertEqual(edited[2], last.stat().st_size)

    def test_changed_and_deleted_files_in_content_snapshot_are_never_served(self):
        with tempfile.TemporaryDirectory(prefix="ai8w3-cstale-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            for i in range(2100):
                (docs / f"doc_{i:05d}.md").write_text(f"body tok{i:05d}x\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(base / "cache"),
                                              "HOME": str(base)}):
                sp = _load("sp_ai8w3_stale", PROVIDERS_CORE_PY)
                self.addCleanup(sp._close_caches)
                dirs = (str(docs.resolve()),)
                sp._close_content_inotify(sp._build_content_index(dirs))
                warm = sp._build_content_index(dirs)
                sp._close_content_inotify(warm)
                self.assertIn("unverified", warm, "second build must come from the snapshot")
                self.assertEqual(len(warm["path_to_idx"]), 2100)

                docs_mtime = docs.stat().st_mtime_ns
                last = docs / "doc_02099.md"
                last.write_text("body fresh_marker_x\n", encoding="utf-8")
                st = last.stat()
                os.utime(last, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
                gone = docs / "doc_00001.md"
                gone_path = str(gone.resolve())
                gone.unlink()
                os.utime(docs, ns=(docs.stat().st_atime_ns, docs_mtime))
                self.assertEqual(docs.stat().st_mtime_ns, docs_mtime)

                state = sp._build_content_index(dirs)
                self.addCleanup(sp._close_content_inotify, state)
                self.assertIn("unverified", state)
                self.assertEqual(sp._query_content_index(state, "tok02099x"), [])
                self.assertNotIn("unverified", state, "the first query must verify")
                self.assertFalse(gone_path in state["path_to_idx"], "deleted file still indexed")
                self.assertEqual(sp._query_content_index(state, "tok00001x"), [])
                self.assertTrue(sp._query_content_index(state, "fresh_marker_x"))
                self.assertTrue(sp._query_content_index(state, "tok02098x"))
                self.assertFalse(state["over_cap"])

    def _edit_behind_snapshot(self, docs: pathlib.Path) -> pathlib.Path:
        """Edit one file in place and put the directory mtime back, so only the per-file check sees it."""
        docs_mtime = docs.stat().st_mtime_ns
        target = docs / "doc_1.md"
        target.write_text("body fresh_marker_x grown well past the old size\n", encoding="utf-8")
        st = target.stat()
        os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        os.utime(docs, ns=(docs.stat().st_atime_ns, docs_mtime))
        return target

    def test_over_cap_reindex_on_first_search_falls_back_to_rg(self):
        with tempfile.TemporaryDirectory(prefix="ai8w3-scap-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            for i in range(3):
                (docs / f"doc_{i}.md").write_text(f"body oldtok{i}x\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(base / "cache"),
                                              "HOME": str(base)}):
                ss = _load("ss_ai8w3_scap", SEARCH_CORE_PY)
                self.addCleanup(ss._close_all_root_indexes)
                root = str(base.resolve())
                ss._close_root_inotify(ss._build_root_index(root))
                target = self._edit_behind_snapshot(docs)
                rg_calls = []

                def fake_rg(q, scan_roots, limit, cap, results, seen, live=None):
                    rg_calls.append(q)
                    results.append({"path": "rg-hit", "isDir": False, "snippet": "",
                                    "size": 0, "mtime": 0.0, "score": 60})

                with mock.patch.object(ss, "INDEX_MAX_RAM_BYTES", 0), \
                        mock.patch.object(ss, "_collect_rg_hits", fake_rg):
                    idx = ss._build_root_index(root)
                    self.addCleanup(ss._close_root_inotify, idx)
                    self.assertIn("unverified_text", idx)
                    hits = ss._search_indexed(idx, "oldtok1x", "oldtok1x", 5)
                self.assertTrue(idx["over_text_cap"], "a failed re-index must switch content to rg")
                self.assertFalse(str(target.resolve()) in idx["text_by_path"])
                self.assertEqual(rg_calls, ["oldtok1x"])
                self.assertEqual([h["path"] for h in hits], ["rg-hit"])

    def test_over_cap_reindex_on_first_content_query_falls_back_to_rg(self):
        with tempfile.TemporaryDirectory(prefix="ai8w3-ccap-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            for i in range(3):
                (docs / f"doc_{i}.md").write_text(f"body oldtok{i}x\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(base / "cache"),
                                              "HOME": str(base)}):
                sp = _load("sp_ai8w3_ccap", PROVIDERS_CORE_PY)
                self.addCleanup(sp._close_caches)
                dirs = (str(docs.resolve()),)
                sp._close_content_inotify(sp._build_content_index(dirs))
                target = self._edit_behind_snapshot(docs)
                rg_hit = {"kind": "content", "title": "rg-hit"}
                with mock.patch.object(sp, "CONTENT_MAX_RAM_BYTES", 0), \
                        mock.patch.object(sp, "content_dirs", return_value=list(dirs)), \
                        mock.patch.object(sp, "_provide_content_rg", return_value=[rg_hit]) as rg:
                    state = sp._build_content_index(dirs)
                    self.assertIn("unverified", state)
                    sp._install_content_state(dirs, state)
                    hits = sp.provide_content("oldtok1x", time.monotonic() + 5)
                    self.assertIsNone(sp._query_content_index(state, "oldtok0x"))
                self.assertTrue(state["over_cap"])
                self.assertFalse(str(target.resolve()) in state["path_to_idx"])
                rg.assert_called_once()
                self.assertEqual(hits, [rg_hit])


class ContentSnapshotChaosTests(unittest.TestCase):
    """A corrupt or hostile content snapshot must be rejected and unlinked, never trusted."""

    def _setup(self, name: str):
        td = tempfile.TemporaryDirectory(prefix=f"ai8w3-{name}-", dir="/tmp")
        self.addCleanup(td.cleanup)
        base = pathlib.Path(td.name)
        docs = base / "Documents"
        docs.mkdir()
        (docs / "note.md").write_text("needle_content body\n", encoding="utf-8")
        patcher = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(base / "cache"),
                                               "HOME": str(base / "home")})
        patcher.start()
        self.addCleanup(patcher.stop)
        sp = _load(f"sp_ai8w3_{name}", PROVIDERS_CORE_PY)
        self.addCleanup(sp._close_caches)
        dirs = (str(docs.resolve()),)
        state = sp._build_content_index(dirs)
        sp._close_content_inotify(state)
        snap = sp._snapshot_path("content", "\x00".join(dirs).encode())
        self.assertIsNotNone(snap)
        self.assertTrue(os.path.exists(snap))
        return sp, dirs, snap

    def _write_payload(self, sp, snap: str, obj) -> None:
        payload = marshal.dumps(obj, 4)
        header = sp._SNAP_HEADER.pack(sp._SNAP_MAGIC, sp._SNAP_VERSION,
                                      zlib.crc32(payload) & 0xFFFFFFFF, len(payload))
        pathlib.Path(snap).write_bytes(header + payload)

    def test_symlink_snapshot_is_rejected_without_touching_target(self):
        sp, dirs, snap = self._setup("symlink")
        target = pathlib.Path(snap).parent / "target.bin"
        target.write_bytes(b"do not delete me")
        os.unlink(snap)
        os.symlink(target, snap)
        self.assertIsNone(sp._load_content_snapshot(dirs))
        self.assertTrue(target.exists())
        self.assertEqual(target.read_bytes(), b"do not delete me")
        self.assertTrue(os.path.islink(snap))
        rebuilt = sp._build_content_index(dirs)
        self.addCleanup(sp._close_content_inotify, rebuilt)
        self.assertTrue(sp._query_content_index(rebuilt, "needle_content"))

    def test_oversized_snapshot_is_rejected(self):
        sp, dirs, snap = self._setup("oversize")
        os.unlink(snap)
        with open(snap, "wb") as fh:
            fh.truncate(128 * 1024 * 1024 + 1)
        self.assertIsNone(sp._load_content_snapshot(dirs))
        self.assertFalse(os.path.exists(snap))

    def test_corrupt_marshal_with_valid_crc_is_rejected(self):
        sp, dirs, snap = self._setup("marshal")
        payload = b"\xa9\x01" * 5000 + b"\xa9\x00"  # deep nesting trips the marshal guard
        header = sp._SNAP_HEADER.pack(sp._SNAP_MAGIC, sp._SNAP_VERSION,
                                      zlib.crc32(payload) & 0xFFFFFFFF, len(payload))
        pathlib.Path(snap).write_bytes(header + payload)
        self.assertIsNone(sp._load_content_snapshot(dirs))
        self.assertFalse(os.path.exists(snap))

    def test_out_of_bounds_posting_index_is_rejected(self):
        sp, dirs, snap = self._setup("postings")
        raw = pathlib.Path(snap).read_bytes()
        obj = list(marshal.loads(raw[sp._SNAP_HEADER.size:]))
        trigrams = list(obj[5])
        self.assertTrue(trigrams)
        key, _bucket = trigrams[0]
        bad = array.array("I", [999_999])
        if sys.byteorder != "little":
            bad.byteswap()
        trigrams[0] = (key, bad.tobytes())
        obj[5] = tuple(trigrams)
        self._write_payload(sp, snap, tuple(obj))
        self.assertIsNone(sp._load_content_snapshot(dirs))
        self.assertFalse(os.path.exists(snap))

    def test_unaligned_and_non_regular_snapshots_are_rejected(self):
        sp, dirs, snap = self._setup("unaligned")
        raw = pathlib.Path(snap).read_bytes()
        obj = list(marshal.loads(raw[sp._SNAP_HEADER.size:]))
        trigrams = list(obj[5])
        key, _bucket = trigrams[0]
        trigrams[0] = (key, b"\x01\x02\x03")
        obj[5] = tuple(trigrams)
        self._write_payload(sp, snap, tuple(obj))
        self.assertIsNone(sp._load_content_snapshot(dirs))
        self.assertFalse(os.path.exists(snap))
        # A directory squatting on the snapshot path is not a regular file and must be left alone.
        pathlib.Path(snap).mkdir()
        self.assertIsNone(sp._load_content_snapshot(dirs))
        self.assertTrue(os.path.isdir(snap))

    def test_duplicate_paths_are_rejected(self):
        sp, dirs, snap = self._setup("dupes")
        raw = pathlib.Path(snap).read_bytes()
        obj = list(marshal.loads(raw[sp._SNAP_HEADER.size:]))
        obj[4] = obj[4] + (obj[4][0],)
        self._write_payload(sp, snap, tuple(obj))
        self.assertIsNone(sp._load_content_snapshot(dirs))
        self.assertFalse(os.path.exists(snap))

    def test_fifo_at_snapshot_path_does_not_hang(self):
        sp, dirs, snap = self._setup("fifo")
        os.unlink(snap)
        os.mkfifo(snap)
        _assert_load_returns_none_without_hanging(self, lambda: sp._load_content_snapshot(dirs), snap)


def _assert_load_returns_none_without_hanging(case: unittest.TestCase, load, fifo: str) -> None:
    out: list = []
    worker = threading.Thread(target=lambda: out.append(load()), daemon=True)
    worker.start()
    worker.join(5.0)
    if worker.is_alive():
        # Release the blocked reader so the suite can go on, then fail.
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        worker.join(5.0)
        case.fail("snapshot open blocked on a FIFO")
    case.assertEqual(out, [None])
    case.assertTrue(stat.S_ISFIFO(os.lstat(fifo).st_mode), "a FIFO is not ours to unlink")


class SearchSnapshotChaosTests(unittest.TestCase):
    """The search snapshot gets the same rejection rules as the content snapshot."""

    def _setup(self, name: str):
        td = tempfile.TemporaryDirectory(prefix=f"ai8w3-s{name}-", dir="/tmp")
        self.addCleanup(td.cleanup)
        base = pathlib.Path(td.name)
        (base / "Documents").mkdir()
        (base / "Documents" / "note.md").write_text("needle_content body\n", encoding="utf-8")
        (base / "Documents" / "other.md").write_text("other body\n", encoding="utf-8")
        patcher = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(base / "cache"),
                                               "HOME": str(base)})
        patcher.start()
        self.addCleanup(patcher.stop)
        ss = _load(f"ss_ai8w3_{name}", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        root = str(base.resolve())
        ss._close_root_inotify(ss._build_root_index(root))
        snap = ss._snapshot_path("search", root.encode())
        self.assertTrue(os.path.exists(snap))
        return ss, root, ss._scan_roots_for(root), snap

    def test_duplicate_entry_or_text_paths_are_rejected(self):
        for column in (3, 4):
            with self.subTest(column=column):
                ss, root, scan_roots, snap = self._setup(f"dupes{column}")
                raw = pathlib.Path(snap).read_bytes()
                obj = list(marshal.loads(raw[ss._SNAP_HEADER.size:]))
                self.assertTrue(obj[column])
                obj[column] = obj[column] + (obj[column][0],)
                payload = marshal.dumps(tuple(obj), 4)
                pathlib.Path(snap).write_bytes(ss._SNAP_HEADER.pack(
                    ss._SNAP_MAGIC, ss._SNAP_VERSION, zlib.crc32(payload) & 0xFFFFFFFF, len(payload)) + payload)
                self.assertIsNone(ss._load_search_snapshot(root, scan_roots))
                self.assertFalse(os.path.exists(snap))

    def test_fifo_at_snapshot_path_does_not_hang(self):
        ss, root, scan_roots, snap = self._setup("fifo")
        os.unlink(snap)
        os.mkfifo(snap)
        _assert_load_returns_none_without_hanging(self, lambda: ss._load_search_snapshot(root, scan_roots), snap)


class HostileFileReadTests(unittest.TestCase):
    """FIFOs and symlinks must never block or be followed when the indexer reads a file."""

    def test_fifo_read_does_not_block(self):
        ss = _load("ss_ai8w3_fifo", SEARCH_CORE_PY)
        sp = _load("sp_ai8w3_fifo", PROVIDERS_CORE_PY)
        with tempfile.TemporaryDirectory(prefix="ai8w3-fifo-", dir="/tmp") as td:
            fifo = os.path.join(td, "pipe.md")
            os.mkfifo(fifo)
            for reader in (ss._read_capped_regular, sp._read_capped_regular):
                t0 = time.monotonic()
                self.assertIsNone(reader(fifo, 4096))
                self.assertLess(time.monotonic() - t0, 1.0 if STRICT_TIMING else 5.0, "FIFO read blocked")
            real = os.path.join(td, "real.md")
            pathlib.Path(real).write_text("needle_content body\n", encoding="utf-8")
            link = os.path.join(td, "link.md")
            os.symlink(real, link)
            self.assertIsNone(ss._read_capped_regular(link, 4096))
            self.assertIsNone(sp._read_capped_regular(link, 4096))
            self.assertEqual(ss._read_capped_regular(real, 4096), b"needle_content body\n")

    def test_file_growing_past_the_cap_during_read_is_rejected(self):
        ss = _load("ss_ai8w3_grow", SEARCH_CORE_PY)
        sp = _load("sp_ai8w3_grow", PROVIDERS_CORE_PY)
        real_fstat = os.fstat

        def fstat_before_growth(fd):
            st = real_fstat(fd)
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid,
                                   st.st_gid, 1, int(st.st_atime), int(st.st_mtime), int(st.st_ctime)))

        with tempfile.TemporaryDirectory(prefix="ai8w3-grow-", dir="/tmp") as td:
            grown = pathlib.Path(td) / "grown.md"
            grown.write_bytes(b"x" * 4097)
            exact = pathlib.Path(td) / "exact.md"
            exact.write_bytes(b"y" * 4096)
            for reader in (ss._read_capped_regular, sp._read_capped_regular):
                with mock.patch("os.fstat", fstat_before_growth):
                    self.assertIsNone(reader(str(grown), 4096), "grown file returned truncated")
                    self.assertEqual(reader(str(exact), 4096), b"y" * 4096)

    def test_build_index_with_fifo_terminates(self):
        ss = _load("ss_ai8w3_fifo_idx", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        with tempfile.TemporaryDirectory(prefix="ai8w3-fifoidx-", dir="/tmp") as td:
            docs = pathlib.Path(td) / "Documents"
            docs.mkdir()
            os.mkfifo(docs / "pipe.md")
            (docs / "note.md").write_text("needle_token body\n", encoding="utf-8")
            t0 = time.monotonic()
            idx = ss._build_root_index(str(pathlib.Path(td).resolve()))
            self.addCleanup(ss._close_root_inotify, idx)
            self.assertLess(time.monotonic() - t0, 5.0 if STRICT_TIMING else 15.0,
                            "FIFO in the tree stalled the index build")
            self.assertEqual(len(ss._search_indexed(idx, "needle_token", "needle_token", 5)), 1)
            self.assertNotIn(str(docs / "pipe.md"), idx["text_by_path"])


class HistoryDeadlineTests(unittest.TestCase):
    """An interrupted query must not drop the cached read-only history connection or its query cache."""

    def test_deadline_interrupt_keeps_cached_connection(self):
        sp = _load("sp_ai8w3_history", PROVIDERS_CORE_PY)
        self.addCleanup(sp._close_caches)
        with tempfile.TemporaryDirectory(prefix="ai8w3-hist-", dir="/tmp") as td:
            base = pathlib.Path(td)
            profile = base / "cfg" / "net.imput.helium" / "Default"
            profile.mkdir(parents=True)
            db = profile / "History"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER,"
                        " typed_count INTEGER, last_visit_time INTEGER, hidden INTEGER)")
            con.executemany(
                "INSERT INTO urls VALUES (?, ?, ?, ?, 0, 1, 0)",
                [(i, f"https://example{i}.test/page", f"Example page {i}", i % 7) for i in range(4000)],
            )
            con.commit()
            con.close()
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(base / "cfg")}):
                first = sp.provide_history("Example page 12", time.monotonic() + 5.0)
                self.assertTrue(first)
                path = str(db)
                self.assertIn(path, sp._HISTORY_CACHE)
                cached_con = sp._HISTORY_CACHE[path][1]
                stat_key = sp._HISTORY_CACHE[path][0]
                cache_keys = set(sp._HISTORY_QUERY_CACHE)
                self.assertTrue(cache_keys)

                interrupted = sp.provide_history("Example page 13", time.monotonic() - 5.0)
                self.assertEqual(interrupted, [])
                self.assertIn(path, sp._HISTORY_CACHE, "interrupted query dropped the cached connection")
                self.assertIs(sp._HISTORY_CACHE[path][1], cached_con)
                self.assertEqual(sp._HISTORY_CACHE[path][0], stat_key)
                self.assertEqual(set(sp._HISTORY_QUERY_CACHE), cache_keys,
                                 "interrupted query flushed the query cache")

                # The cached connection is still usable and the query cache still answers.
                again = sp.provide_history("Example page 12", time.monotonic() + 5.0)
                self.assertTrue(again)
                self.assertEqual(again, first)
                self.assertIn(path, sp._HISTORY_CACHE)


if __name__ == "__main__":
    unittest.main()
