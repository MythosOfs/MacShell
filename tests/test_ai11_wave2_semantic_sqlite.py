"""Incremental PK batch lookup, optional C bigram acceleration and SQL top-k pushdown for snapshot.db."""
import ctypes
import importlib.util
import json
import operator
import os
import pathlib
import re
import sqlite3
import sys
import tempfile
import time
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


def _base_env(t: pathlib.Path, **extra) -> dict:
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
        "MACSHELL_VEC_ACCEL_LIB": "/nonexistent/libvec_accel.so",
    }
    env.update(extra)
    return env


def _docs(n, text_fn=None):
    docs = []
    for i in range(n):
        text = text_fn(i) if text_fn else f"general routine archive entry number {i} alpha beta gamma"
        docs.append({"id": f"file:/bench/{i}.md", "kind": "file", "title": f"note_{i}.md",
                     "text": text, "path": f"/bench/{i}.md", "mtime": float(i)})
    return docs


def _reference_bigrams(hay: str) -> str:
    if len(hay) < 2:
        return ""
    add = operator.add
    grams = set()
    for run in re.compile(r"[\w-]{2,}", re.UNICODE).findall(hay):
        if len(run) >= 2:
            grams.update(map(add, run, run[1:]))
    return " ".join(grams)


def _tokens(text: str) -> list[str]:
    return sorted(text.split())


def _close_db_cache(core) -> None:
    conn = core._DB_CACHE.get("conn")
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
        core._DB_CACHE.update({"conn": None, "key": None, "stamp": None,
                               "has_fts_tok": False, "has_fts_bi": False})


class IncrementalPkLookup(unittest.TestCase):
    def test_explain_query_plan_uses_integer_primary_key_without_docs_scan(self):
        with tempfile.TemporaryDirectory(prefix="ai11w2-plan-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai11w2_plan")
                core = sem._get_core()
                self.addCleanup(_close_db_cache, core)
                docs = _docs(650)
                sem.materialize(docs, force=True)
                db = sqlite3.connect(f"file:{core.search_db_path()}?mode=ro", uri=True)
                try:
                    plan = db.execute(
                        "EXPLAIN QUERY PLAN SELECT pos, hay, bi FROM docs WHERE pos IN (?,?,?)",
                        (1, 2, 3)).fetchall()
                finally:
                    db.close()
                details = " | ".join(str(row[-1]) for row in plan)
                self.assertIn("SEARCH docs USING INTEGER PRIMARY KEY", details)
                self.assertNotIn("SCAN docs", details)

    def test_incremental_update_and_delete_across_500_doc_chunks_keeps_fts_consistent(self):
        with tempfile.TemporaryDirectory(prefix="ai11w2-chunk-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai11w2_chunk")
                core = sem._get_core()
                self.addCleanup(_close_db_cache, core)
                docs = _docs(640, lambda i: f"alpha beta oldtoken{i} entry {i}")
                sem.materialize(docs, force=True)
                db_path = core.search_db_path()
                inode = os.lstat(db_path).st_ino
                # More than one 500-row chunk: 520 updates + 40 deletes.
                updated = [dict(d) for d in docs]
                for i in range(520):
                    updated[i]["text"] = f"alpha beta freshtoken{i} entry {i}"
                remaining = [d for i, d in enumerate(updated) if i >= 40]
                remaining.append({"id": "file:/bench/extra.md", "kind": "file", "title": "extra.md",
                                  "text": "alpha beta inserted quokka token", "path": "/bench/extra.md",
                                  "mtime": 0.0})
                result = sem.materialize(remaining)
                self.assertEqual(result["changed"], 481)
                self.assertEqual(os.lstat(db_path).st_ino, inode)
                self.assertEqual(len(sem.fallback_search("freshtoken519", 10)), 1)
                self.assertEqual(len(sem.fallback_search("oldtoken600", 10)), 1)
                self.assertEqual(sem.fallback_search("oldtoken0", 10), [])
                self.assertEqual(len(sem.fallback_search("quokka", 10)), 1)
                db = sqlite3.connect(str(db_path))
                try:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM docs").fetchone()[0], 601)
                    ids = {r[0] for r in db.execute("SELECT id FROM docs")}
                    self.assertNotIn("file:/bench/0.md", ids)
                    self.assertIn("file:/bench/extra.md", ids)
                    for table in ("fts", "fts_tok", "fts_bi"):
                        db.execute(f"INSERT INTO {table}({table}) VALUES('integrity-check')")
                finally:
                    db.close()

    def test_incremental_10k_docs_250_changes_and_pk_lookup_benchmark(self):
        with tempfile.TemporaryDirectory(prefix="ai11w2-bench-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai11w2_bench")
                core = sem._get_core()
                self.addCleanup(_close_db_cache, core)
                n = 10_000
                base = _docs(n)
                core._atomic_write(core.snapshot_path(), json.dumps({"version": 1, "docs": base},
                                                                    separators=(",", ":")))
                core._write_search_db(base)
                changed = [dict(d) for d in base]
                for i in range(250):
                    changed[i * 37]["text"] = f"brand new zanzibar quokka token {i} alpha beta"
                samples = []
                loads = [os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0]
                for _ in range(4):
                    started = time.perf_counter()
                    core._write_search_db(changed)
                    samples.append((time.perf_counter() - started) * 1000.0)
                    loads.append(os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0)
                    started = time.perf_counter()
                    core._write_search_db(base)
                    samples.append((time.perf_counter() - started) * 1000.0)
                    loads.append(os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0)
                best = min(samples)
                load = max(loads)
                budget = max(35.0, 35.0 * max(1.0, load / 6.0))
                db = sqlite3.connect(f"file:{core.search_db_path()}?mode=ro", uri=True)
                try:
                    ids = [r[0] for r in db.execute("SELECT id FROM docs ORDER BY pos LIMIT 250")]
                    started = time.perf_counter()
                    for ident in ids:
                        db.execute("SELECT pos, hay, bi FROM docs WHERE id=?", (ident,)).fetchone()
                    old_lookup_ms = (time.perf_counter() - started) * 1000.0
                    positions = list(range(250))
                    started = time.perf_counter()
                    db.execute("SELECT pos, hay, bi FROM docs WHERE pos IN (" +
                               ",".join("?" * len(positions)) + ")", positions).fetchall()
                    new_lookup_ms = (time.perf_counter() - started) * 1000.0
                finally:
                    db.close()
                print(f"\n[ai11w2] 10k docs 250-change incremental: best={best:.2f} ms "
                      f"samples={[round(s, 2) for s in samples]} budget={budget:.2f}; "
                      f"lookup old={old_lookup_ms:.2f} ms new={new_lookup_ms:.3f} ms")
                if STRICT_TIMING:
                    self.assertLess(best, budget, f"incremental _write_search_db took {best:.2f} ms")
                if STRICT_TIMING:
                    self.assertLess(new_lookup_ms, 5.0)
                if STRICT_TIMING:
                    self.assertGreater(old_lookup_ms / max(new_lookup_ms, 0.01), 20.0)


class BigramTokens(unittest.TestCase):
    CASES = [
        "", "a", "ab", "abc", "hello world", "foo-bar_baz qux", "a1 b2-c3",
        "ÄÖÜ äöü ß", "für python desktop", "!!!", "  ", "ab\tcd\nEf",
        "aa aaa aaaa", "ab-cd ef_gh ij", "x" * 64, "mixed ascii and ünicode",
    ]

    def _load(self, td):
        with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
            sem = _load_sem("ai11w2_bigram")
            return sem._get_core()

    def test_pure_python_fallback_parity_and_no_symbol(self):
        with tempfile.TemporaryDirectory(prefix="ai11w2-bigram-") as td:
            core = self._load(td)
            with mock.patch.object(core, "_vec_accel", return_value={"lib": object()}):
                for case in self.CASES:
                    self.assertEqual(_tokens(core._bigram_tokens(case)),
                                     _tokens(_reference_bigrams(case)), repr(case))
            with mock.patch.object(core, "_vec_accel", return_value=None):
                for case in self.CASES:
                    self.assertEqual(_tokens(core._bigram_tokens(case)),
                                     _tokens(_reference_bigrams(case)), repr(case))

    def test_mock_c_symbol_matches_fallback_and_non_ascii_bypasses_c(self):
        with tempfile.TemporaryDirectory(prefix="ai11w2-bigramc-") as td:
            core = self._load(td)
            calls = []

            class FakeCSymbol:
                def __call__(self, data, length, out_addr, cap):
                    calls.append(bytes(data))
                    text = bytes(data)[:length].decode("ascii")
                    out = " ".join(_tokens(_reference_bigrams(text))).encode("ascii")
                    if len(out) > cap:
                        return len(out)
                    if out:
                        ctypes.memmove(out_addr, out, len(out))
                    return len(out)

            lib = types.SimpleNamespace(bigram_tokens_ascii=FakeCSymbol())
            with mock.patch.object(core, "_vec_accel", return_value={"lib": lib}):
                for case in self.CASES:
                    expected = _tokens(_reference_bigrams(case))
                    actual = _tokens(core._bigram_tokens(case))
                    self.assertEqual(actual, expected, repr(case))
                before = len(calls)
                non_ascii = "für python desktop"
                self.assertEqual(_tokens(core._bigram_tokens(non_ascii)),
                                 _tokens(_reference_bigrams(non_ascii)))
                self.assertEqual(len(calls), before, "non-ASCII input must not call the ASCII C symbol")
                self.assertGreater(before, 0, "ASCII input should exercise the C symbol")

    def test_c_hook_falls_back_on_negative_huge_overflow_and_exceptions(self):
        with tempfile.TemporaryDirectory(prefix="ai11w2-bigram-bad-") as td:
            core = self._load(td)
            hay = "alpha beta gamma delta"

            class FakeCSymbol:
                def __init__(self, results):
                    self.results = list(results)
                    self.calls = 0

                def __call__(self, data, length, out_addr, cap):
                    result = self.results[min(self.calls, len(self.results) - 1)]
                    self.calls += 1
                    if isinstance(result, BaseException):
                        raise result
                    return result

            cases = [
                ("negative", [-1]),
                ("size_max", [sys.maxsize * 2 + 1]),
                ("over_max", [core.MAX_BIGRAM_BUF + 1]),
                ("overflow_after_retry", [len(hay) * 3 + 2, len(hay) * 3 + 3]),
                ("huge_after_retry", [len(hay) * 3 + 2, core.MAX_BIGRAM_BUF + 1]),
                ("value_error", [ValueError("bad")]),
                ("overflow_error", [OverflowError("bad")]),
                ("memory_error", [MemoryError("bad")]),
                ("os_error", [OSError("bad")]),
            ]
            expected = _tokens(_reference_bigrams(hay))
            for name, results in cases:
                with self.subTest(name=name):
                    fake = FakeCSymbol(results)
                    lib = types.SimpleNamespace(bigram_tokens_ascii=fake)
                    with mock.patch.object(core, "_vec_accel", return_value={"lib": lib}):
                        self.assertEqual(_tokens(core._bigram_tokens(hay)), expected)
                    self.assertGreater(fake.calls, 0)


class DbSearchTopKPushdown(unittest.TestCase):
    def _setup(self, td):
        sem = _load_sem("ai11w2_dbsearch")
        core = sem._get_core()
        docs = []
        for i in range(320):
            if i % 5 == 0:
                text = "go api endpoint database db error handler"
            elif i % 7 == 0:
                text = "build ui for python für desktop"
            else:
                text = "general routine archive entry alpha beta gamma"
            docs.append({"id": f"file:/s/{i}.md", "kind": "file", "title": f"note_{i}.md",
                         "text": text, "path": f"/s/{i}.md", "mtime": float(i)})
        sem.materialize(docs, force=True)
        return sem, core, docs

    def test_result_parity_topk_tiebreak_and_large_match_set(self):
        with tempfile.TemporaryDirectory(prefix="ai11w2-db-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem, core, _docs_list = self._setup(td)
                self.addCleanup(_close_db_cache, core)
                snap = sem.load_snapshot()
                queries = [
                    ("alpha", 8), ("alpha", 50), ("alpha beta", 8), ("al", 12),
                    ("go api", 8), ("db error", 8), ("py ui", 8), ("build", 100),
                    ("python", 20), ("zzz", 8), ("alpha beta gamma", 25),
                    ("ab-cd", 8), ("fü", 8), ("desktop", 10),
                ]
                for query, limit in queries:
                    db_hits = sem.fallback_search(query, limit)
                    py_hits = sem.fallback_search(query, limit, snapshot=snap)
                    self.assertEqual(db_hits, py_hits, f"mismatch query={query!r} limit={limit}")
                all_hits = sem.fallback_search("general", 400)
                self.assertEqual(all_hits, sem.fallback_search("general", 400, snapshot=snap))
                self.assertGreater(len(all_hits), 150)
                self.assertEqual(len(sem.fallback_search("general", 8)), 8)

    def test_tie_breaking_keeps_document_order(self):
        with tempfile.TemporaryDirectory(prefix="ai11w2-tie-") as td:
            with mock.patch.dict(os.environ, _base_env(pathlib.Path(td)), clear=False):
                sem = _load_sem("ai11w2_tie")
                core = sem._get_core()
                self.addCleanup(_close_db_cache, core)
                docs = [{"id": f"file:/t/{i}.md", "kind": "file", "title": "same",
                         "text": "alpha identical payload", "path": f"/t/{i}.md", "mtime": 0.0}
                        for i in range(40)]
                sem.materialize(docs, force=True)
                hits = sem.fallback_search("alpha", 10)
                self.assertEqual([h["id"] for h in hits],
                                 [f"file:/t/{i}.md" for i in range(10)])
                self.assertEqual(hits, sem.fallback_search("alpha", 10, snapshot=sem.load_snapshot()))


if __name__ == "__main__":
    unittest.main()
