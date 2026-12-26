import array
import importlib.util
import json
import math
import os
import pathlib
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from strict_timing import STRICT_TIMING

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROVIDERS_CORE = ROOT / "MacShell" / "assets" / "spotlight_providers_core.py"
SEARCH_CORE = ROOT / "MacShell" / "assets" / "spotlight_search_core.py"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _wait_until(pred, timeout: float = 10.0, step: float = 0.005) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(step)
    return pred()


class ProviderTrigramIndexTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="ai10b2-provider-")
        self.addCleanup(self._td.cleanup)
        self.base = pathlib.Path(self._td.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.profile = self.base / "profile"
        self.profile.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.base / "cache"),
            "XDG_CONFIG_HOME": str(self.base / "cfg"),
            "MACSHELL_HELIUM_PROFILE": str(self.profile),
        }, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.sp = _load(f"sp_ai10b2_{self._testMethodName}", PROVIDERS_CORE)
        self.addCleanup(self.sp._close_caches)

    def _legacy_history_reference(self, entries, query):
        q = query.strip()
        if len(q) < 2:
            return []
        q_low = q.lower()
        hits = []
        for url, title, visits, url_low, title_low, _netloc, _netloc_low, _bonus in entries:
            start = url_low.find("//")
            if start >= 0:
                start += 2
                end = url_low.find("/", start)
                netloc_low = url_low[start:end if end >= 0 else None]
            else:
                netloc_low = ""
            sc = self.sp._score_fields(q_low, (title_low, netloc_low, url_low))
            if not sc:
                continue
            netloc = url.split("//", 1)[-1].split("/", 1)[0] if "//" in url else ""
            bonus = min(10, int(math.log2(1 + visits)))
            hits.append({"kind": "history", "title": title or url, "sub": netloc,
                         "score": sc + bonus, "action": {"type": "url", "url": url}})
            if len(hits) >= 40:
                break
        return hits

    def _legacy_bookmark_reference(self, entries, query):
        q = query.strip().lower()
        hits = []
        for url, netloc, name, name_low, netloc_low, url_low in entries:
            sc = self.sp._score_fields(q, (name_low, netloc_low, url_low))
            if sc:
                hits.append({"kind": "bookmark", "title": name or url, "sub": netloc,
                             "score": sc + 6, "action": {"type": "url", "url": url}})
        return hits

    def test_history_trigram_index_ranking_parity_and_speedup(self):
        db = self.profile / "History"
        con = sqlite3.connect(db)
        con.execute(
            "CREATE TABLE urls (url TEXT, title TEXT, visit_count INTEGER, "
            "last_visit_time INTEGER, hidden INTEGER)"
        )
        rows = []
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

        first = self.sp.provide_history("quasar", time.monotonic() + 5.0)
        self.assertEqual(len(first), 40)
        cached = self.sp._HISTORY_CACHE[str(db)]
        self.assertEqual(len(cached), 4)
        entries = cached[2]
        self.assertEqual(len(entries), count)
        trigrams = cached[3]
        self.assertIsInstance(trigrams, dict)
        sample = entries[0]
        self.assertEqual(len(sample), 8)
        self.assertEqual(sample[3], sample[0].lower())
        self.assertEqual(sample[4], sample[1].lower())
        self.assertEqual(sample[6], sample[5].lower())
        self.assertEqual(sample[7], min(10, int(math.log2(1 + sample[2]))))
        bucket = trigrams["qua"]
        self.assertIsInstance(bucket, array.array)
        self.assertEqual(bucket.typecode, "I")
        self.assertEqual(list(bucket), sorted(set(bucket)))

        queries = ["quasar", "QUASAR hub", "qu", "example", "docs", "page number", "zzzzzz"]
        for query in queries:
            with self.sp._HISTORY_LOCK:
                self.sp._HISTORY_QUERY_CACHE.clear()
            got = self.sp.provide_history(query, time.monotonic() + 5.0)
            expected = self._legacy_history_reference(entries, query)
            self.assertEqual(got, expected, query)

        legacy_times = []
        indexed_times = []
        for _ in range(3):
            t0 = time.perf_counter()
            expected = self._legacy_history_reference(entries, "quasar")
            legacy_times.append((time.perf_counter() - t0) * 1000.0)
            with self.sp._HISTORY_LOCK:
                self.sp._HISTORY_QUERY_CACHE.clear()
            t0 = time.perf_counter()
            got = self.sp.provide_history("quasar", time.monotonic() + 5.0)
            indexed_times.append((time.perf_counter() - t0) * 1000.0)
            self.assertEqual(got, expected)
        legacy_best = min(legacy_times)
        indexed_best = min(indexed_times)
        print(f"\nAI10-B2-HISTORY: legacy_best={legacy_best:.3f}ms "
              f"indexed_best={indexed_best:.3f}ms speedup={legacy_best / indexed_best:.1f}x",
              flush=True)
        if STRICT_TIMING:
            self.assertLess(indexed_best, 2.0)
        if STRICT_TIMING:
            self.assertGreater(legacy_best / indexed_best, 10.0)

    def test_bookmark_trigram_index_ranking_parity_and_speedup(self):
        children = []
        count = 20000
        for i in range(count):
            name = f"Docs page {i}"
            url = f"https://site{i % 50}.example.test/page/{i}"
            if i % 500 == 0:
                name = f"Quasar Guide {i}"
                url = f"https://quasar{i % 7}.example.test/path/{i}"
            children.append({"type": "url", "name": name, "url": url})
        children.extend([
            {"type": "url", "name": "Ignored script", "url": "javascript:alert(1)"},
            {"type": "url", "name": "Ignored local", "url": "file:///tmp/leak"},
            {"type": "folder", "name": "Nested", "children": [
                {"type": "url", "name": "Nested Quasar", "url": "https://nested.example.test/"},
            ]},
        ])
        bookmarks = {"roots": {"bookmark_bar": {
            "type": "folder", "name": "Bar", "children": children,
        }}}
        path = self.profile / "Bookmarks"
        path.write_text(json.dumps(bookmarks), encoding="utf-8")

        got_first = self.sp.provide_bookmarks("quasar", time.monotonic() + 5.0)
        self.assertTrue(got_first)
        cached = self.sp._BOOKMARKS_CACHE[str(path)]
        self.assertEqual(len(cached), 3)
        entries = cached[1]
        self.assertEqual(len(entries), count + 1)
        trigrams = cached[2]
        self.assertIsInstance(trigrams, dict)
        self.assertIn("qua", trigrams)
        for key in ("qua", "uas", "asa", "sar"):
            self.assertIsInstance(trigrams[key], array.array)
            self.assertEqual(list(trigrams[key]), sorted(set(trigrams[key])))

        queries = ["quasar", "QUASAR Guide", "q", "qu", "docs", "example.test", "nested quasar", "zzzz"]
        for query in queries:
            got = self.sp.provide_bookmarks(query, time.monotonic() + 5.0)
            expected = self._legacy_bookmark_reference(entries, query)
            self.assertEqual(got, expected, query)

        legacy_times = []
        indexed_times = []
        for _ in range(3):
            t0 = time.perf_counter()
            expected = self._legacy_bookmark_reference(entries, "quasar")
            legacy_times.append((time.perf_counter() - t0) * 1000.0)
            t0 = time.perf_counter()
            got = self.sp.provide_bookmarks("quasar", time.monotonic() + 5.0)
            indexed_times.append((time.perf_counter() - t0) * 1000.0)
            self.assertEqual(got, expected)
        legacy_best = min(legacy_times)
        indexed_best = min(indexed_times)
        print(f"\nAI10-B2-BOOKMARKS: legacy_best={legacy_best:.3f}ms "
              f"indexed_best={indexed_best:.3f}ms speedup={legacy_best / indexed_best:.1f}x",
              flush=True)
        self.assertLess(indexed_best, 200.0, f"bookmark indexed query stalled: {indexed_best:.2f} ms")
        if STRICT_TIMING:
            self.assertLess(indexed_best, 2.0)
            self.assertGreater(legacy_best / indexed_best, 10.0)


class ContentEarlyStopTests(unittest.TestCase):
    def setUp(self):
        self.sp = _load(f"sp_ai10b2_content_{self._testMethodName}", PROVIDERS_CORE)
        self.addCleanup(self.sp._close_caches)

    def _reference_content_query(self, state, query):
        ql = query.lower()
        trigrams = state["trigrams"]
        lists = []
        seen_tg = set()
        for i in range(len(ql) - 2):
            tg = ql[i:i + 3]
            if tg in seen_tg:
                continue
            seen_tg.add(tg)
            lists.append(trigrams[tg])
        cand = self.sp._intersect_sorted_arrays(lists)
        files = state["files"]
        hits = []
        for idx in cand:
            entry = files[idx]
            if entry is None:
                continue
            path, name, shown, raw_text, mt, _sz, _cost = entry
            pos = self.sp._find_lowercase_pos(raw_text, ql)
            if pos < 0:
                continue
            ls = raw_text.rfind("\n", 0, pos) + 1
            le = raw_text.find("\n", pos)
            if le < 0:
                le = len(raw_text)
            line_text = raw_text[ls:le].strip()
            if ql not in line_text.lower():
                for ln in raw_text.splitlines():
                    if ql in ln.lower():
                        line_text = ln.strip()
                        break
            sc = 50 + (10 if self.sp.match_score(query, name) else 0)
            hits.append((-sc, -mt, {"kind": "content", "title": name,
                                    "sub": line_text[:120] + " · " + shown,
                                    "score": sc, "action": {"type": "path", "path": path}}))
        hits.sort(key=lambda h: (h[0], h[1]))
        return [h[2] for h in hits[:40]]

    def test_content_query_top40_parity_and_early_stop(self):
        n = 1500
        query = "abcdef"
        false_text = "abc bcd cde def " * 32
        files = [None] * n
        for i in range(n):
            if i < 1440:
                name = f"note_{i:05d}.txt"
                files[i] = (f"/docs/{name}", name, f"/docs/{name}", false_text, float(i), 512, 0)
            else:
                name = (f"abcdef_note_{i:05d}.txt" if i < 1455 else f"note_{i:05d}.txt")
                raw = f"heading\nSegment ABCDEF value {i}\n"
                files[i] = (f"/docs/{name}", name, f"/docs/{name}", raw, 1000.0 + i, len(raw), 0)
        state = {
            "over_cap": False,
            "files": files,
            "trigrams": {tg: array.array("I", range(n)) for tg in ("abc", "bcd", "cde", "def")},
        }

        orig_find = self.sp._find_lowercase_pos
        new_calls = [0]

        def count_new(raw_text, ql):
            new_calls[0] += 1
            return orig_find(raw_text, ql)

        with mock.patch.object(self.sp, "_find_lowercase_pos", side_effect=count_new):
            got = self.sp._query_content_index(state, query)
        expected = self._reference_content_query(state, query)
        self.assertEqual(got, expected)
        self.assertEqual(len(got), 40)
        self.assertEqual(new_calls[0], 40)
        ref_calls = [0]

        def count_ref(raw_text, ql):
            ref_calls[0] += 1
            return orig_find(raw_text, ql)

        with mock.patch.object(self.sp, "_find_lowercase_pos", side_effect=count_ref):
            self.assertEqual(self._reference_content_query(state, query), got)
        self.assertEqual(ref_calls[0], n)

        named = [h["title"] for h in got if h["score"] == 60]
        self.assertEqual(len(named), 15)
        paths = [h["action"]["path"] for h in got]
        self.assertEqual(len(set(paths)), 40)
        matching_paths = {files[i][0] for i in range(1440, n)}
        self.assertTrue(all(p in matching_paths for p in paths))
        self.assertIn("/docs/note_01499.txt", paths)
        self.assertIn("/docs/abcdef_note_01440.txt", paths)

        new_times = []
        for _ in range(3):
            t0 = time.perf_counter()
            self.sp._query_content_index(state, query)
            new_times.append((time.perf_counter() - t0) * 1000.0)
        print(f"\nAI10-B2-CONTENT: new_best={min(new_times):.3f}ms calls=40/1500",
              flush=True)
        if STRICT_TIMING:
            self.assertLess(min(new_times), 5.0)


class WarmTrigramIndexTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="ai10b2-warm-")
        self.addCleanup(self._td.cleanup)
        self.base = pathlib.Path(self._td.name)
        self.home = self.base / "home"
        self.home.mkdir()
        self.env = mock.patch.dict(os.environ, {
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.base / "cache"),
            "XDG_CONFIG_HOME": str(self.base / "cfg"),
            "MACSHELL_SPOTLIGHT_CONTENT_DIRS": "",
        }, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.ss = _load(f"ss_ai10b2_{self._testMethodName}", SEARCH_CORE)
        self.addCleanup(self.ss._close_all_root_indexes)

    def _write_name_snapshot(self, root: pathlib.Path, count: int):
        root.mkdir(parents=True, exist_ok=True)
        entries = []
        for i in range(count):
            extra = "_xyzzy" if i % 1000 == 0 else ""
            name = f"doc_{i:05d}{extra}.txt"
            entries.append((str(root / name), False, 1, 1.0, 100000 + i, name.lower()))
        st = os.stat(root)
        src = {
            "root": str(root),
            "scan_roots": [str(root)],
            "dir_mtimes": {str(root): st.st_mtime_ns},
            "entries": entries,
            "text_files": [],
            "trigrams": {},
            "text_bytes": 0,
            "posting_count": 0,
            "ram_bytes": 0,
            "over_entry_cap": False,
            "over_text_cap": False,
            "text_capped": False,
        }
        self.ss._save_search_snapshot(str(root), src)
        self.assertIsNotNone(self.ss._snapshot_path(
            "search", str(root).encode("utf-8", errors="surrogatepass")))

    def _load_snapshot(self, root: pathlib.Path):
        with mock.patch.object(self.ss, "_start_verify_text_async", lambda idx: None):
            idx = self.ss._load_search_snapshot(str(root), [str(root)])
        self.assertIsNotNone(idx)
        self.addCleanup(self.ss._close_root_inotify, idx)
        return idx

    def test_snapshot_load_warms_entry_trigrams_off_the_first_query(self):
        root = self.base / "root"
        count = 15000
        self._write_name_snapshot(root, count)
        idx = self._load_snapshot(root)
        self.assertIsNone(idx["entry_trigrams"])
        ready = _wait_until(lambda: idx.get("entry_trigrams") is not None, timeout=10.0)
        self.assertTrue(ready)
        calls = [0]
        orig = self.ss._index_name_trigrams

        def spy(*args):
            calls[0] += 1
            return orig(*args)

        with mock.patch.object(self.ss, "_index_name_trigrams", side_effect=spy):
            t0 = time.perf_counter()
            hits = self.ss._search_indexed(idx, "xyzzy", "xyzzy", 20)
            elapsed = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(calls[0], 0)
        self.assertEqual(len(hits), 15)
        self.assertIsNotNone(idx["entry_trigrams"])
        print(f"\nAI10-B2-WARM: first_query={elapsed:.3f}ms sync_build_calls=0", flush=True)
        self.assertLess(elapsed, 200.0, f"warm first query stalled: {elapsed:.2f} ms")
        if STRICT_TIMING:
            self.assertLess(elapsed, 2.0)

    def test_inotify_update_during_warm_build_restarts_and_stays_current(self):
        root = self.base / "root"
        count = 600
        self._write_name_snapshot(root, count)
        orig = self.ss._index_name_trigrams
        started = threading.Event()
        release = threading.Event()
        calls = [0]

        def blocking_first(*args):
            calls[0] += 1
            if calls[0] == 1:
                started.set()
                release.wait(5.0 if STRICT_TIMING else 15.0)
            return orig(*args)

        with mock.patch.object(self.ss, "_index_name_trigrams", side_effect=blocking_first):
            idx = self._load_snapshot(root)
            try:
                self.assertTrue(started.wait(5.0 if STRICT_TIMING else 15.0))
                new_file = root / "unique_zyx.txt"
                new_file.write_text("unique token\n", encoding="utf-8")
                deadline = time.monotonic() + (5.0 if STRICT_TIMING else 15.0)
                while str(new_file) not in idx["entry_by_path"] and time.monotonic() < deadline:
                    with self.ss._INDEX_LOCK:
                        self.ss._sync_root_inotify(idx)
                    time.sleep(0.005)
                self.assertIn(str(new_file), idx["entry_by_path"])
                self.assertGreater(idx["entry_version"], 0)
            finally:
                release.set()
            ready = _wait_until(lambda: idx.get("entry_trigrams") is not None, timeout=10.0)
            self.assertTrue(ready)
            self.assertGreater(calls[0], 1)
            new_eidx = idx["entry_by_path"][str(new_file)]
            self.assertIn(new_eidx, idx["entry_trigrams"]["zyx"])
            hits = self.ss._search_indexed(idx, "zyx", "zyx", 10)
            self.assertEqual([h["path"] for h in hits], [str(new_file)])


class IntersectSortedArraysParityTests(unittest.TestCase):
    def test_dense_and_asymmetric_intersection_parity_both_cores(self):
        for name, path in (("sp_ai10b2_intersect", PROVIDERS_CORE),
                           ("ss_ai10b2_intersect", SEARCH_CORE)):
            mod = _load(name, path)
            dense_a = array.array("I", range(0, 4096, 2))
            dense_b = array.array("I", range(0, 4096, 3))
            dense_c = array.array("I", range(0, 4096, 5))
            expected_dense = sorted(set(dense_a) & set(dense_b) & set(dense_c))
            got_dense = mod._intersect_sorted_arrays([dense_c, dense_a, dense_b])
            self.assertEqual(list(got_dense), expected_dense)
            self.assertEqual(list(mod._intersect_sorted_arrays([dense_a, dense_a])),
                             list(dense_a))

            small = array.array("I", [1, 17, 513, 9999])
            large = array.array("I", range(10000))
            got_asym = mod._intersect_sorted_arrays([small, large])
            self.assertEqual(list(got_asym), [1, 17, 513, 9999])

            near_small = array.array("I", range(0, 2048))
            near_large = array.array("I", range(0, 2048, 8))
            expected_near = sorted(set(near_small) & set(near_large))
            got_near = mod._intersect_sorted_arrays([near_small, near_large])
            self.assertEqual(list(got_near), expected_near)

            self.assertEqual(list(mod._intersect_sorted_arrays([])), [])
            self.assertEqual(list(mod._intersect_sorted_arrays([array.array("I", [3, 9])])), [3, 9])
            disjoint = array.array("I", range(0, 1000, 2))
            odd = array.array("I", range(1, 1000, 2))
            self.assertEqual(list(mod._intersect_sorted_arrays([disjoint, odd])), [])


if __name__ == "__main__":
    unittest.main()
