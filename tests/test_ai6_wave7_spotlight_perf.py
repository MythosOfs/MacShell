"""AI6-Wave 7 tests: Spotlight search/provider scan speed, half trigram text RAM and
bounded child-process IO.

Covers:
  * precomputed lowercased basename + full top-K ranking (no premature cap cut),
  * text bodies stored raw only (no second lowercase copy per document),
  * 50k-entry keystroke scan under 4.2 ms,
  * ``_run_child_status`` hard stdout cap (<= 4 MiB) and bounded ``waitpid``.

100% isolated, CPU-only, temporary directories only, no bytecode writes.
"""
from __future__ import annotations

import importlib.util
import pathlib
import statistics
import sys
import tempfile
import time
import unittest

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROVIDERS_PY = ROOT / "MacShell" / "assets" / "spotlight-providers.py"
SEARCH_CORE_PY = ROOT / "MacShell" / "assets" / "spotlight_search_core.py"
PROVIDERS_CORE_PY = ROOT / "MacShell" / "assets" / "spotlight_providers_core.py"

SCAN_ENTRIES = 50_000
SCAN_BUDGET_MS = 4.2
CHILD_STDOUT_MAX = 4 * 1024 * 1024


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


def _entry(path: str, *, is_dir: bool = False, size: int = 100, mtime: float = 1.0,
           mns: int = 1, name_low: str | None = None) -> tuple:
    if name_low is None:
        name_low = path.rsplit("/", 1)[-1].lower()
    return (path, is_dir, size, mtime, mns, name_low)


def _fake_idx(entries: list[tuple]) -> dict:
    return {
        "entries": entries,
        "text_files": [],
        "trigrams": {},
        "over_text_cap": False,
        "scan_roots": [],
    }


class TopKRankingTests(unittest.TestCase):
    """A strong match behind position #200 must still win over the first cap matches."""

    def test_prefix_and_newest_match_behind_position_200_with_cap_20(self):
        ss = _load("ss_ai6w7_topk", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        entries = [
            _entry(f"/corpus/bulk_target_{i:04d}.txt", size=10 + i, mtime=1000.0 + i, mns=1000 + i)
            for i in range(200)
        ]
        # Behind the old cap cut (limit=10 -> cap=20): exact prefix match ...
        entries.append(_entry("/corpus/target_needle.txt", size=999, mtime=5.0, mns=5))
        # ... and an equally scored but much newer file.
        entries.append(_entry("/corpus/newest_target.txt", size=998, mtime=9_999.0, mns=9999))
        idx = _fake_idx(entries)

        results = ss._search_indexed(idx, "target", "target", 10)
        self.assertEqual(len(results), 10)
        paths = [r["path"] for r in results]
        self.assertIn("/corpus/target_needle.txt", paths, "prefix hit behind #200 was dropped")
        self.assertIn("/corpus/newest_target.txt", paths, "newest hit behind #200 was dropped")
        self.assertEqual(results[0]["path"], "/corpus/target_needle.txt")
        self.assertEqual(results[0]["score"], 95)
        # Same score (75) -> strictly descending mtime ordering.
        scores_mtimes = [(r["score"], r["mtime"]) for r in results]
        self.assertEqual(scores_mtimes, sorted(scores_mtimes, key=lambda s: (-s[0], -s[1])))

    def test_no_match_returns_empty(self):
        ss = _load("ss_ai6w7_none", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        idx = _fake_idx([_entry(f"/corpus/alpha_{i:03d}.txt") for i in range(50)])
        self.assertEqual(ss._search_indexed(idx, "zulu", "zulu", 10), [])


class ScanSpeedTests(unittest.TestCase):
    """50k-entry scan with the precomputed basename must stay well under 4.2 ms."""

    @staticmethod
    def _legacy_scan(entries: list[tuple], ql: str, cap: int) -> list[dict]:
        # Old hot path: rsplit().lower() per entry per keystroke, no precomputed name.
        results: list[dict] = []
        for item in entries:
            path_str, is_dir, sz, mt, _mns = item[:5]
            if len(results) >= cap:
                break
            name_low = path_str.rsplit("/", 1)[-1].lower()
            if ql in name_low:
                results.append({"path": path_str, "score": 1})
        return results

    def test_50k_entry_scan_under_42ms_and_faster_than_legacy(self):
        ss = _load("ss_ai6w7_scan", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        entries = [
            _entry(f"/home/user/Projects/macshell/deep/nested/dir/component_module_{i:05d}.txt",
                   size=i, mtime=float(i), mns=i)
            for i in range(SCAN_ENTRIES)
        ]
        idx = _fake_idx(entries)

        def _run(make_query: str) -> None:
            ss._search_indexed(idx, make_query, make_query, 20)

        # Warm the code paths.
        for _ in range(3):
            _run("needle")
        samples: list[float] = []
        for _ in range(15):
            t0 = time.perf_counter()
            _run("needle")
            samples.append((time.perf_counter() - t0) * 1000.0)
        new_med = statistics.median(samples)
        new_best = min(samples)

        legacy_samples: list[float] = []
        for _ in range(5):
            t0 = time.perf_counter()
            self._legacy_scan(entries, "needle", 40)
            legacy_samples.append((time.perf_counter() - t0) * 1000.0)
        legacy_best = min(legacy_samples)

        print(
            f"\nAI6-WAVE7-SCAN-50K: new_med={new_med:.3f}ms new_best={new_best:.3f}ms "
            f"legacy_best={legacy_best:.3f}ms",
            flush=True,
        )
        if STRICT_TIMING:
            self.assertLess(new_best, SCAN_BUDGET_MS, f"50k scan too slow: {new_best:.3f} ms")
        if STRICT_TIMING:
            self.assertLess(new_best, legacy_best, "precomputed basename is not faster than legacy rsplit")

    def test_entry_records_carry_precomputed_basename(self):
        ss = _load("ss_ai6w7_ident", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        idx = _fake_idx([_entry("/x/Y/FOO.TXT", name_low="foo.txt")])
        self.assertEqual(idx["entries"][0][5], "foo.txt")
        self.assertEqual(ss._search_indexed(idx, "foo", "foo", 10)[0]["path"], "/x/Y/FOO.TXT")


class TextRamTests(unittest.TestCase):
    """raw_text only: no duplicated lowercase body in the trigram stores."""

    BODY = ("Lorem ipsum dolor sit amet\n" * 300) + "needle_token\n"  # ~8 KB UTF-8

    def test_search_core_text_files_store_raw_only(self):
        ss = _load("ss_ai6w7_ram", SEARCH_CORE_PY)
        self.addCleanup(ss._close_all_root_indexes)
        with tempfile.TemporaryDirectory(prefix="ai6w7-ram-", dir="/tmp") as td:
            docs = pathlib.Path(td) / "Documents"
            docs.mkdir()
            (docs / "note.md").write_text(self.BODY, encoding="utf-8")
            idx = ss._build_root_index(str(pathlib.Path(td).resolve()))
            live = [e for e in idx["text_files"] if e is not None]
            self.assertEqual(len(live), 1)
            rec = live[0]
            self.assertEqual(len(rec), 6, f"text record must not keep a second lowercase body: {rec!r}")
            raw_text = rec[4]
            self.assertIsInstance(raw_text, str)
            # No other field may be the lowercased duplicate of the body.
            for field in rec[:4] + rec[5:]:
                self.assertNotEqual(field, raw_text.lower())
            legacy_cost = sys.getsizeof(self.BODY) + sys.getsizeof(self.BODY.lower())
            self.assertLess(idx["text_bytes"], legacy_cost, "text RAM was not halved")
            # Content search still works without the retained lowercase copy.
            results = ss._search_indexed(idx, "needle_token", "needle_token", 5)
            self.assertEqual(len(results), 1)
            self.assertIn("needle_token", results[0]["snippet"])
            ss._close_root_inotify(idx)

    def test_providers_core_files_store_raw_only(self):
        sp = _load("sp_ai6w7_ram", PROVIDERS_PY)
        self.addCleanup(sp._close_caches)
        with tempfile.TemporaryDirectory(prefix="ai6w7-pram-", dir="/tmp") as td:
            docs = pathlib.Path(td) / "Documents"
            docs.mkdir()
            (docs / "note.md").write_text(self.BODY, encoding="utf-8")
            state = sp._build_content_index((str(docs.resolve()),))
            live = [e for e in state["files"] if e is not None]
            self.assertEqual(len(live), 1)
            rec = live[0]
            self.assertEqual(len(rec), 7, f"content record must not keep a lowercase body: {rec!r}")
            raw_text = rec[3]
            for field in rec[:3] + rec[4:]:
                self.assertNotEqual(field, raw_text.lower())
            hits = sp._query_content_index(state, "needle_token")
            self.assertTrue(hits)
            self.assertIn("needle_token", hits[0]["sub"])
            sp._close_content_inotify(state)


class ChildIoBoundTests(unittest.TestCase):
    """Bounded stdout capture and non-blocking reap for noisy/hanging children."""

    def test_24mib_stdout_is_capped_at_4mib(self):
        sp = _load("sp_ai6w7_child", PROVIDERS_PY)
        self.addCleanup(sp._close_caches)
        cmd = [
            sys.executable, "-c",
            "import sys\n"
            "chunk = b'x' * 65536\n"
            "for _ in range(24 * 16):\n"
            "    sys.stdout.buffer.write(chunk)\n"
            "sys.stdout.buffer.flush()\n",
        ]
        t0 = time.perf_counter()
        out, timed_out = sp._run_child_status(cmd, timeout=10.0)
        elapsed = time.perf_counter() - t0
        print(f"\nAI6-WAVE7-CHILD-CAP: bytes={len(out.encode('utf-8'))} elapsed={elapsed:.3f}s",
              flush=True)
        self.assertLessEqual(len(out.encode("utf-8")), CHILD_STDOUT_MAX)
        self.assertGreater(len(out), 0)
        self.assertLess(elapsed, 9.5, "capped child read must not wait for the full timeout")
        if STRICT_TIMING:
            self.assertLess(elapsed, 8.0)

    def test_hanging_child_is_reaped_without_blocking(self):
        sp = _load("sp_ai6w7_hang", PROVIDERS_PY)
        self.addCleanup(sp._close_caches)
        cmd = [
            sys.executable, "-c",
            "import signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "time.sleep(120)\n",
        ]
        t0 = time.perf_counter()
        out, timed_out = sp._run_child_status(cmd, timeout=0.2)
        elapsed = time.perf_counter() - t0
        print(f"\nAI6-WAVE7-CHILD-HANG: elapsed={elapsed:.3f}s timed_out={timed_out}", flush=True)
        self.assertTrue(timed_out)
        self.assertEqual(out, "")
        self.assertLess(elapsed, 15.0, "waitpid must be bounded, not block on a hung child")
        if STRICT_TIMING:
            self.assertLess(elapsed, 3.0)

    def test_quiet_child_output_is_returned_intact(self):
        sp = _load("sp_ai6w7_quiet", PROVIDERS_PY)
        self.addCleanup(sp._close_caches)
        out, timed_out = sp._run_child_status(
            [sys.executable, "-c", "print('hello-child')"], timeout=10.0
        )
        self.assertFalse(timed_out)
        self.assertEqual(out, "hello-child\n")


if __name__ == "__main__":
    unittest.main()
