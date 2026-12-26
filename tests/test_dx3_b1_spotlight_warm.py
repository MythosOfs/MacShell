"""DX3-B1: Spotlight client warm-up, entry-trigram race safety and bounded fallback search."""
from __future__ import annotations

import array
import importlib.util
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
SEARCH_CORE = ROOT / "MacShell" / "assets" / "spotlight_search_core.py"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SEARCH_CORE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _synthetic_index(count: int) -> dict:
    entries = [
        (f"/tmp/fire_{i:05d}.txt", False, i, float(i), False, f"fire_{i:05d}.txt", False)
        for i in range(count)
    ]
    return {
        "entries": entries,
        "trigrams": {},
        "text_bytes": 0,
        "posting_count": 0,
        "entry_trigrams": None,
        "entry_posting_count": 0,
        "entry_version": 0,
        "ram_bytes": 0,
    }


class EntryTrigramWarmRaceTests(unittest.TestCase):
    def setUp(self):
        self.ss = _load(f"ss_dx3b1_{self._testMethodName}")
        self.ss._INDEX_STOP = False
        self.addCleanup(setattr, self.ss, "_INDEX_STOP", True)

    def test_entry_trigram_query_waits_for_warm_thread_without_double_build(self):
        ss = self.ss
        idx = _synthetic_index(400)
        orig = ss._index_name_trigrams
        calls = [0]
        started = threading.Event()
        release = threading.Event()

        def blocking_first(*args):
            calls[0] += 1
            if calls[0] == 1:
                started.set()
                release.wait(5.0)
            return orig(*args)

        result = []
        with mock.patch.object(ss, "_index_name_trigrams", side_effect=blocking_first):
            ss._start_entry_trigram_warm(idx)
            try:
                self.assertTrue(started.wait(2.0))
                worker = threading.Thread(target=lambda: result.append(ss._entry_trigram_index(idx)))
                worker.start()
                time.sleep(0.05)
                self.assertTrue(worker.is_alive(), "query must wait instead of building trigrams in parallel")
                release.set()
                worker.join(3.0)
                self.assertFalse(worker.is_alive())
            finally:
                release.set()
                ss._stop_entry_trigram_warm(idx)
        self.assertEqual(calls[0], 400, "warm thread and query must not build the trigram map twice")
        self.assertIs(result[0], idx["entry_trigrams"])
        self.assertIn(399, list(result[0]["ire"]))

    def test_hammer_concurrent_queries_and_warm_share_one_map(self):
        ss = self.ss
        idx = _synthetic_index(1200)
        orig = ss._index_name_trigrams
        calls = [0]
        calls_lock = threading.Lock()

        def counted(*args):
            with calls_lock:
                calls[0] += 1
            return orig(*args)

        results = []
        results_lock = threading.Lock()
        with mock.patch.object(ss, "_index_name_trigrams", side_effect=counted):
            ss._start_entry_trigram_warm(idx)
            ss._start_entry_trigram_warm(idx)
            try:
                def query_loop():
                    for _ in range(30):
                        got = ss._entry_trigram_index(idx)
                        with results_lock:
                            results.append(got)
                workers = [threading.Thread(target=query_loop) for _ in range(6)]
                for w in workers:
                    w.start()
                for w in workers:
                    w.join(5.0)
                    self.assertFalse(w.is_alive())
            finally:
                ss._stop_entry_trigram_warm(idx)
        self.assertEqual(calls[0], 1200)
        self.assertEqual(len(results), 180)
        self.assertTrue(all(r is idx["entry_trigrams"] for r in results))
        self.assertEqual(len(idx["entry_trigrams"]["fir"]), 1200)


class SmallIntersectAndFallbackTests(unittest.TestCase):
    def setUp(self):
        self.ss = _load(f"ss_dx3b1_{self._testMethodName}")

    def test_small_posting_intersection_skips_accel_import(self):
        ss = self.ss
        a = array.array("I", range(0, 1000, 2))
        b = array.array("I", range(0, 1000, 3))
        with mock.patch.object(ss, "_vec_accel", side_effect=AssertionError("accel must stay cold")):
            got = ss._intersect_sorted_arrays([a, b])
        self.assertEqual(list(got), sorted(set(a) & set(b)))

    def test_fallback_while_build_running_is_bounded_and_partial(self):
        ss = self.ss
        self.assertLessEqual(ss.INDEX_BUILD_WAIT, 0.02)
        self.assertLessEqual(ss.FALLBACK_BUILD_DEADLINE, 0.02)
        with tempfile.TemporaryDirectory(prefix="dx3b1-fallback-", dir="/tmp") as td:
            root = pathlib.Path(td).resolve()
            docs = root / "Documents"
            docs.mkdir()
            for i in range(120):
                (docs / f"fire_{i:03d}.txt").write_text("body\n", encoding="utf-8")
            ss._INDEX_ENABLED = True
            ss._INDEX_LOCK = threading.Lock()
            ss._INDEX_STOP = False
            self.addCleanup(setattr, ss, "_INDEX_ENABLED", False)
            self.addCleanup(setattr, ss, "_INDEX_STOP", True)
            self.addCleanup(ss._close_all_root_indexes)
            release = threading.Event()
            started = threading.Event()
            orig_build = ss._build_root_index

            def slow_build(_root):
                started.set()
                release.wait(5.0)
                return orig_build(_root)

            with mock.patch.object(ss, "_build_root_index", side_effect=slow_build):
                ev = ss._start_index_build(str(root))
                self.assertTrue(started.wait(1.0))
                t0 = time.monotonic()
                hits = ss.search_files("fire", str(root), 40)
                elapsed = time.monotonic() - t0
                release.set()
                self.assertTrue(ev.wait(3.0))
            self.assertLess(elapsed, 3.0, "fallback search blocked on the running index build")
            if STRICT_TIMING:
                self.assertLess(elapsed, 0.2, f"fallback search took {elapsed:.3f}s")
            self.assertTrue(hits)
            self.assertTrue(all(h["path"].endswith(".txt") for h in hits))


if __name__ == "__main__":
    unittest.main()
