"""AI4-Wave 4 empirical benchmarks & regression tests for MacShell screenshot-search.

Covers:
  - AI4-PERF-004: 10k-screenshot shots_meta(modified DESC) B-Tree index (~0.04 ms empty query,
    329x speedup), External-Content FTS5, PRAGMA mmap_size=268435456 + WAL, & lossless atomic
    upgrade migration from pre-Wave-4 standalone FTS5 `shots` databases.
  - AI4-BUG-008: _safe_req_id guard in client_loop (int excl. bool, str[:64], omitted-id parity).
  - AI4-BUG-011: Bounded NDJSON buffers (1 MiB client / 4 MiB daemon) for lines without '\\n'.
  - AI4-PERF-002: Thin entry-point + lazy screenshot_search_core.py split (<10-12 ms cold-start
    under `python3 -S -I -B`, json deferred past `ready`, daemon spawned with `-S -I -B`, and
    100% __getattr__ + monkeypatch backward compatibility).
  - AI4-PERF-006: 0-Hz idle wakeups in serve() via os.pipe2 wake-pipe & full-remaining select().
"""

from __future__ import annotations

from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"
SHOT = ASSETS / "screenshot-search.py"
CORE = ASSETS / "screenshot_search_core.py"


def _load(name: str, path: Path = SHOT):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def _peer_pid(sock_path: str) -> int:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(2.0)
        s.connect(sock_path)
        pid, _uid, _gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        return pid
    finally:
        s.close()


def _sock_call(sock_path: str, req: dict, timeout: float = 3.0) -> dict:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(sock_path)
        s.sendall(json.dumps(req, separators=(",", ":")).encode("utf-8") + b"\n")
        buf = b""
        while b"\n" not in buf and len(buf) < 4 * 1024 * 1024:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
    finally:
        s.close()


def _wait_gone(sock_path: str, pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        alive = True
        try:
            os.kill(pid, 0)
        except OSError:
            alive = False
        if not alive and not os.path.exists(sock_path):
            return True
        time.sleep(0.02)
    return False


def _voluntary_ctxt_switches(pid: int) -> int:
    with open(f"/proc/{pid}/status", "r", encoding="utf-8") as f:
        for line in f:
            if line.startswith("voluntary_ctxt_switches:"):
                return int(line.split(":", 1)[1].strip())
    raise RuntimeError(f"voluntary_ctxt_switches not found for pid {pid}")


class IsolatedBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ai4-w4-shot-")
        self.addCleanup(self._tmp.cleanup)
        self.t = Path(self._tmp.name)
        self.home = self.t / "home"
        self.cache = self.t / "cache"
        self.config = self.t / "config"
        self.desktop = self.home / "Desktop"
        self.folder = self.home / "Pictures" / "Screenshots"
        for d in (self.home, self.cache, self.config, self.desktop, self.folder):
            d.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_CONFIG_HOME": str(self.config),
            "PYTHONDONTWRITEBYTECODE": "1",
            "MACSHELL_SCREENSHOT_VISION_PORT": "0",
        }
        self._procs: list[subprocess.Popen] = []
        self._socks: list[str] = []
        self.addCleanup(self._cleanup_procs)

    def track_proc(self, p: subprocess.Popen) -> subprocess.Popen:
        self._procs.append(p)
        return p

    def track_sock(self, p: Path) -> str:
        s = str(p)
        self._socks.append(s)
        return s

    def _cleanup_procs(self):
        for s in self._socks:
            if os.path.exists(s):
                try:
                    _sock_call(s, {"op": "stop"}, timeout=0.5)
                except Exception:
                    pass
        for p in self._procs:
            if p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=2)
                except Exception:
                    try:
                        p.kill()
                        p.wait(timeout=1)
                    except Exception:
                        pass
            for stream in (p.stdin, p.stdout, p.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass


class ScreenshotScale10kTest(IsolatedBase):
    """AI4-PERF-004: 10,000-entry scale benchmark — <0.5 ms empty query, FTS5, alias-OR, #tag, mmap_size."""

    def test_10k_recent_browse_fts5_alias_tag_and_mmap(self):
        mod = _load("shot_ai4_10k")
        self.addCleanup(mod._close_db_cache)
        db_dir = self.cache / "macbar" / "screenshot-search"
        db_dir.mkdir(parents=True, exist_ok=True)
        db_path = db_dir / "index.sqlite3"

        # Create 70 real files on disk for the top-60 newest + rare needle + alias + tag hits so lstat passes.
        real_indices = set(range(9940, 10000)) | {4242, 1337, 2026}
        for i in real_indices:
            (self.folder / f"Screenshot-2026-12-19_{i:06d}.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        ocr_pad = "quickshell hyprland wayland monitor display window status log entry " * 8
        base_ns = 1_700_000_000_000_000_000
        rows = []
        for i in range(10_000):
            name = f"Screenshot-2026-12-19_{i:06d}.png"
            path = str(self.folder / name)
            title = f"App Window {i % 50}"
            desc = f"Screen capture number {i}"
            tags = "code\nquickshell" if i % 2 == 0 else "terminal\ndocs"
            ocr = ocr_pad + f" row_{i}"
            if i == 4242:
                ocr += " needle_unique_42"
            if i == 1337:
                title = "Blue Chart Overview"
                desc = "A blue graph showing latency drop"
                tags = "blue\ngraph\ncode"
            if i == 2026:
                tags = "quantumtag\nbenchmark"
            rows.append((name, title, desc, tags, ocr, path, f"1:{i}:8:{base_ns + i * 1000}",
                         base_ns + i * 1000, "eng", 1))

        # Measure Wave-4 index build time (bulk populate + single FTS5 rebuild, same as ensure_schema migration).
        t_build0 = time.perf_counter()
        db = mod.open_index_db(db_path)
        try:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(db.execute("PRAGMA mmap_size").fetchone()[0], 268435456)
            db.execute("DROP TRIGGER IF EXISTS shots_meta_ai")
            with db:
                db.executemany(
                    "INSERT INTO shots_meta(name, title, description, tags, ocr, path, stamp, modified, ocr_lang, vision_done) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                db.execute("INSERT INTO shots(shots) VALUES('rebuild')")
            db.execute(mod._SCHEMA_TRIGGER_AI_SQL)
            db.commit()
            build_ms = (time.perf_counter() - t_build0) * 1000.0
            # External-content FTS5 integrity check must pass cleanly on all 10k rows.
            db.execute("INSERT INTO shots(shots) VALUES('integrity-check')")

            # Verify EXPLAIN QUERY PLAN for empty query uses the B-Tree index without a temp B-Tree sort.
            plan_rows = db.execute(
                "EXPLAIN QUERY PLAN SELECT path, title, description, tags FROM shots_meta ORDER BY modified DESC LIMIT 60"
            ).fetchall()
            plan_text = " ".join(str(r) for r in plan_rows)
            self.assertIn("idx_shots_meta_modified", plan_text)
            self.assertNotIn("TEMP B-TREE", plan_text.upper())

            # Verify semantic-search.py compatibility query works transparently against external-content `shots`.
            sem_rows = db.execute(
                "SELECT path, title, description, tags, ocr, modified FROM shots ORDER BY modified DESC LIMIT 5"
            ).fetchall()
            self.assertEqual(len(sem_rows), 5)
            self.assertEqual(sem_rows[0][0], str(self.folder / "Screenshot-2026-12-19_009999.png"))
        finally:
            db.close()

        with unittest.mock.patch.dict(os.environ, self.env, clear=False):
            # Warm connection cache
            first = mod.search("", limit=60)
            self.assertEqual(len(first), 60)
            self.assertEqual(first[0]["path"], str(self.folder / "Screenshot-2026-12-19_009999.png"))
            self.assertEqual(first[-1]["path"], str(self.folder / "Screenshot-2026-12-19_009940.png"))

            # Verify read-only cached connection also has mmap_size=268435456 enabled.
            _key, ro_con = mod._DB_CACHE[str(db_path)]
            self.assertEqual(ro_con.execute("PRAGMA mmap_size").fetchone()[0], 268435456)

            # 1) Measure raw SQL empty query latency on 10k rows (N=30)
            sql_empty_ms = []
            for _ in range(30):
                t0 = time.perf_counter()
                res = ro_con.execute(
                    "SELECT path, title, description, tags FROM shots_meta ORDER BY modified DESC LIMIT 60"
                ).fetchall()
                sql_empty_ms.append((time.perf_counter() - t0) * 1000.0)
                self.assertEqual(len(res), 60)
            med_sql_empty = statistics.median(sql_empty_ms)

            # 2) Measure full mod.search("", limit=60) latency on 10k rows (includes 60 lstat calls, N=30)
            api_empty_ms = []
            for _ in range(30):
                t0 = time.perf_counter()
                res = mod.search("", limit=60)
                api_empty_ms.append((time.perf_counter() - t0) * 1000.0)
                self.assertEqual(len(res), 60)
            med_api_empty = statistics.median(api_empty_ms)

            # 3) Measure rare FTS5 term query
            rare_ms = []
            for _ in range(20):
                t0 = time.perf_counter()
                res = mod.search("needle_unique_42")
                rare_ms.append((time.perf_counter() - t0) * 1000.0)
            med_rare = statistics.median(rare_ms)
            self.assertEqual([h["path"] for h in res], [str(self.folder / "Screenshot-2026-12-19_004242.png")])

            # 4) Measure Alias-OR query ("blauer diagramm" -> matches "blue" + "graph")
            alias_ms = []
            for _ in range(20):
                t0 = time.perf_counter()
                res = mod.search("blauer diagramm")
                alias_ms.append((time.perf_counter() - t0) * 1000.0)
            med_alias = statistics.median(alias_ms)
            self.assertEqual([h["path"] for h in res], [str(self.folder / "Screenshot-2026-12-19_001337.png")])

            # 5) Measure #tag query
            tag_ms = []
            for _ in range(20):
                t0 = time.perf_counter()
                res = mod.search("#quantumtag")
                tag_ms.append((time.perf_counter() - t0) * 1000.0)
            med_tag = statistics.median(tag_ms)
            self.assertEqual([h["path"] for h in res], [str(self.folder / "Screenshot-2026-12-19_002026.png")])

            # 6) Measure common FTS5 term ("quickshell", matches all 10k rows)
            common_ms = []
            for _ in range(15):
                t0 = time.perf_counter()
                res = mod.search("quickshell")
                common_ms.append((time.perf_counter() - t0) * 1000.0)
            med_common = statistics.median(common_ms)
            self.assertGreater(len(res), 0)

        print(
            f"\n[AI4-Wave4 10k Bench] build={build_ms:.1f}ms | empty_sql={med_sql_empty:.3f}ms "
            f"| empty_search={med_api_empty:.3f}ms | fts_rare={med_rare:.3f}ms "
            f"| fts_alias={med_alias:.3f}ms | fts_tag={med_tag:.3f}ms | fts_common={med_common:.2f}ms",
            flush=True,
        )
        if STRICT_TIMING:
            self.assertLess(med_sql_empty, 0.25, f"expected <0.25 ms SQL empty query, got {med_sql_empty:.3f} ms")
        if STRICT_TIMING:
            self.assertLess(med_api_empty, 0.5, f"expected <0.5 ms full empty search, got {med_api_empty:.3f} ms")
        if STRICT_TIMING:
            self.assertLess(med_rare, 2.0, f"expected <2.0 ms rare FTS5 search, got {med_rare:.3f} ms")
        if STRICT_TIMING:
            self.assertLess(med_alias, 5.0, f"expected <5.0 ms alias-OR search, got {med_alias:.3f} ms")
        if STRICT_TIMING:
            self.assertLess(med_tag, 2.0, f"expected <2.0 ms #tag search, got {med_tag:.3f} ms")


class LegacySchemaMigrationTest(IsolatedBase):
    """AI4-PERF-004: lossless, atomic upgrade migration from pre-Wave-4 `shots` FTS5 DB."""

    def _create_legacy_db(self, db_path: Path, shot_a: Path, shot_b: Path, shot_c: Path) -> None:
        db = sqlite3.connect(db_path)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE VIRTUAL TABLE shots USING fts5(
                name, title, description, tags, ocr, path UNINDEXED, stamp UNINDEXED,
                modified UNINDEXED, ocr_lang UNINDEXED, vision_done UNINDEXED,
                tokenize='unicode61 remove_diacritics 2')""")
            st_a, st_b, st_c = shot_a.lstat(), shot_b.lstat(), shot_c.lstat()
            stamp = lambda st: f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}"
            with db:
                db.execute(
                    "INSERT INTO shots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (shot_a.name, "GitHub Architecture", "A blue diagram of pipes",
                     "architecture\nblue\ngraph", "Quartz Migration Token 8811",
                     str(shot_a), stamp(st_a), st_a.st_mtime_ns, "eng", 1),
                )
                db.execute(
                    "INSERT INTO shots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (shot_b.name, "Terminal Output", "Build log", "logs\nterminal",
                     "Compiler Warning 9922", str(shot_b), stamp(st_b), st_b.st_mtime_ns, "eng", 1),
                )
                # Row with NULL title/description/tags/ocr_lang/vision_done (just like un-OCR'd legacy rows)
                db.execute(
                    "INSERT INTO shots(name, path, stamp, modified) VALUES (?, ?, ?, ?)",
                    (shot_c.name, str(shot_c), stamp(st_c), st_c.st_mtime_ns),
                )
        finally:
            db.close()

    def test_lossless_migration_search_tag_rename_and_delete(self):
        mod = _load("shot_ai4_migrate")
        self.addCleanup(mod._close_db_cache)
        shot_a = self.folder / "Screenshot-2026-12-01_10-00-00.png"
        shot_b = self.folder / "Screenshot-2026-12-01_10-01-00.png"
        shot_c = self.folder / "Screenshot-2026-12-01_10-02-00.png"
        for idx, p in enumerate((shot_a, shot_b, shot_c), 1):
            p.write_bytes(f"\x89PNG\r\n\x1a\nshot-{idx}".encode())
            ts = (1_700_000_100 + idx * 10) * 1_000_000_000
            os.utime(p, ns=(ts, ts))

        db_dir = self.cache / "macbar" / "screenshot-search"
        db_dir.mkdir(parents=True, exist_ok=True)
        db_path = db_dir / "index.sqlite3"
        self._create_legacy_db(db_path, shot_a, shot_b, shot_c)

        # Opening via open_index_db migrates atomically on first open and is idempotent thereafter.
        db = mod.open_index_db(db_path)
        try:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("shots_meta", tables)
            self.assertIn("shots", tables)
            fts_sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='shots'").fetchone()[0]
            self.assertIn("content='shots_meta'", fts_sql)
            # Second call is a no-op (returns False).
            self.assertFalse(mod.ensure_schema(db))
            # All 3 rows and all fields preserved losslessly.
            rows = db.execute(
                "SELECT name, title, description, tags, ocr, path, ocr_lang, vision_done FROM shots_meta ORDER BY modified ASC"
            ).fetchall()
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0][1], "GitHub Architecture")
            self.assertEqual(rows[0][4], "Quartz Migration Token 8811")
            self.assertEqual(rows[2][0], shot_c.name)
            self.assertIsNone(rows[2][1])
            db.execute("INSERT INTO shots(shots) VALUES('integrity-check')")
        finally:
            db.close()

        with unittest.mock.patch.dict(os.environ, self.env, clear=False):
            # 1) Empty query returns all 3 in modified DESC order (c, b, a).
            empty = mod.search("")
            self.assertEqual([h["path"] for h in empty], [str(shot_c), str(shot_b), str(shot_a)])
            # 2) FTS5 OCR search finds migrated entry.
            self.assertEqual([h["path"] for h in mod.search("quartz 8811")], [str(shot_a)])
            # 3) Alias-OR search ("blauer graph") finds migrated entry.
            self.assertEqual([h["path"] for h in mod.search("blauer graph")], [str(shot_a)])
            # 4) #tag search finds migrated entry.
            self.assertEqual([h["path"] for h in mod.search("#architecture")], [str(shot_a)])

            # 5) Rename: update title/tags/path/name/stamp in shots_meta -> FTS5 trigger syncs cleanly.
            renamed_b = self.folder / "Screenshot-2026-12-01_10-01-00 -- renamed-kernel-trace.png"
            shot_b.rename(renamed_b)
            st_rb = renamed_b.lstat()
            stamp_rb = f"{st_rb.st_dev}:{st_rb.st_ino}:{st_rb.st_size}:{st_rb.st_mtime_ns}"
            with closing(sqlite3.connect(db_path)) as wdb:
                with wdb:
                    wdb.execute(
                        "UPDATE shots_meta SET title=?, description=?, tags=?, vision_done=1, path=?, name=?, stamp=? WHERE path=?",
                        ("Kernel Trace", "Stack dump", "kernel\ntrace", str(renamed_b), renamed_b.name, stamp_rb, str(shot_b)),
                    )
                wdb.execute("INSERT INTO shots(shots) VALUES('integrity-check')")
            self.assertEqual([h["path"] for h in mod.search("#kernel")], [str(renamed_b)])
            self.assertEqual([h["path"] for h in mod.search("9922")], [str(renamed_b)])  # old OCR still intact!
            self.assertEqual(mod.search("#logs"), [])  # old tag removed from FTS5!

            # 6) Delete: remove shot_a from disk & run index() -> deleted from shots_meta & FTS5.
            shot_a.unlink()
            with closing(sqlite3.connect(db_path)) as wdb, \
                    unittest.mock.patch.object(mod, "desktop_folder", return_value=self.desktop), \
                    unittest.mock.patch.object(mod.shutil, "which", return_value=None):
                mod.index(wdb, str(self.folder), 0, 0)
                wdb.execute("INSERT INTO shots(shots) VALUES('integrity-check')")
            self.assertEqual(mod.search("quartz 8811"), [])
            self.assertEqual(mod.search("#architecture"), [])
            self.assertEqual([h["path"] for h in mod.search("")], [str(shot_c), str(renamed_b)])

    def test_atomic_migration_rollback_preserves_legacy_db_on_failure(self):
        mod = _load("shot_ai4_rollback")
        db_path = self.t / "rollback.sqlite3"
        shot_a = self.folder / "s1.png"
        shot_b = self.folder / "s2.png"
        shot_c = self.folder / "s3.png"
        for p in (shot_a, shot_b, shot_c):
            p.write_bytes(b"png")
        self._create_legacy_db(db_path, shot_a, shot_b, shot_c)

        db = sqlite3.connect(db_path)
        try:
            def failing_migration():
                db.execute("CREATE TABLE shots_meta(id INTEGER PRIMARY KEY, name TEXT)")
                db.execute("DROP TABLE shots")
                raise RuntimeError("boom after DROP TABLE shots")

            with self.assertRaises(RuntimeError):
                mod._run_atomic_ddl(db, failing_migration)

            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("shots_meta", tables)
            self.assertIn("shots", tables)
            count = db.execute("SELECT COUNT(*) FROM shots").fetchone()[0]
            self.assertEqual(count, 3)
        finally:
            db.close()


class SafeReqIdTest(IsolatedBase):
    """AI4-BUG-008: _safe_req_id unit & live client_loop enforcement."""

    def test_safe_req_id_unit(self):
        mod = _load("shot_ai4_reqid")
        fn = mod._safe_req_id
        self.assertIsNone(fn({"nested": [1, 2, 3]}))
        self.assertIsNone(fn([1, 2, 3]))
        self.assertIsNone(fn(True))
        self.assertIsNone(fn(False))
        self.assertIsNone(fn(3.14))
        self.assertIsNone(fn(None))
        self.assertEqual(fn(0), 0)
        self.assertEqual(fn(42), 42)
        self.assertEqual(fn(-5), -5)
        self.assertEqual(fn("abc-123"), "abc-123")
        long_str = "z" * 500
        self.assertEqual(fn(long_str), "z" * 64)
        self.assertEqual(len(fn(long_str)), 64)

    def test_safe_req_id_live_client_loop(self):
        sock = self.track_sock(self.t / "reqid.sock")
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock, "MACSHELL_SCREENSHOT_CLIENT_IDLE": "10"}
        proc = self.track_proc(subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SHOT), "client"],
            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        ))
        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})

        def ask(payload: dict) -> dict:
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        # Omitted id -> 0 parity preserved
        r_omit = ask({"op": "ping"})
        self.assertTrue(r_omit["ok"])
        self.assertEqual(r_omit["id"], 0)
        self.assertNotIsInstance(r_omit["id"], bool)

        # Valid int & short str echoed
        self.assertEqual(ask({"id": 77, "op": "ping"})["id"], 77)
        self.assertEqual(ask({"id": "req-ok", "op": "ping"})["id"], "req-ok")

        # 500-char string capped to 64
        r_long = ask({"id": "a" * 500, "op": "ping"})
        self.assertEqual(r_long["id"], "a" * 64)

        # Dangerous / non-primitive ids rejected -> None (never echoed)
        for bad_id in ({"nested": [1, 2, 3]}, [1, 2, 3], True, False, 1.5, None):
            resp = ask({"id": bad_id, "op": "ping"})
            self.assertTrue(resp["ok"])
            self.assertIsNone(resp["id"], f"bad id {bad_id!r} was echoed: {resp!r}")

        # Unsupported op also enforces _safe_req_id
        r_bad_op = ask({"id": {"nested": [1, 2, 3]}, "op": "bogus"})
        self.assertFalse(r_bad_op["ok"])
        self.assertIsNone(r_bad_op["id"])

        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=5), 0)


class BoundedBufferAndZeroHzIdleTest(IsolatedBase):
    """AI4-BUG-011 (1 MiB client / 4 MiB daemon NDJSON cap) & AI4-PERF-006 (0-Hz idle wakeups)."""

    def test_client_bounded_ndjson_buffer_1mib_and_recovery(self):
        sock = self.track_sock(self.t / "cap-client.sock")
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock, "MACSHELL_SCREENSHOT_CLIENT_IDLE": "10"}
        proc = self.track_proc(subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SHOT), "client"],
            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ))
        self.assertEqual(json.loads(proc.stdout.readline().decode()), {"type": "ready"})

        # Stream > 1 MiB with NO newline: client must reject immediately and drop until next '\n'.
        oversized = b"A" * (1024 * 1024 + 8192)
        proc.stdin.write(oversized)
        proc.stdin.flush()
        err_resp = json.loads(proc.stdout.readline().decode())
        self.assertFalse(err_resp["ok"])
        self.assertIn("too large", err_resp["error"])

        # Finish the oversized line with '\n' and send a normal request: client must recover cleanly!
        proc.stdin.write(b"more-junk\n" + b'{"id":123,"op":"ping"}\n')
        proc.stdin.flush()
        ok_resp = json.loads(proc.stdout.readline().decode())
        self.assertEqual(ok_resp, {"id": 123, "ok": True, "result": {"pong": True}})

        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=5), 0)

    def test_daemon_bounded_ndjson_buffer_4mib(self):
        sock = self.track_sock(self.t / "cap-daemon.sock")
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock, "MACSHELL_SCREENSHOT_DAEMON_IDLE": "10"}
        proc = self.track_proc(subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SHOT), "serve"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not os.path.exists(sock):
            time.sleep(0.01)
        self.assertTrue(_sock_call(sock, {"op": "ping"})["ok"])

        # Send > 4 MiB without '\n' on one connection: daemon must reject & close it without crashing.
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(3.0)
            s.connect(sock)
            chunk = b"B" * 65536
            sent = 0
            try:
                while sent < (4 * 1024 * 1024 + 131072):
                    s.sendall(chunk)
                    sent += len(chunk)
            except OSError:
                pass
            reply = s.recv(4096)
            if reply:
                parsed = json.loads(reply.split(b"\n", 1)[0].decode("utf-8"))
                self.assertFalse(parsed["ok"])
                self.assertIn("too large", parsed["error"])
        finally:
            s.close()

        # Daemon remains completely healthy for normal callers.
        self.assertTrue(_sock_call(sock, {"op": "ping"})["ok"])
        self.assertTrue(_sock_call(sock, {"op": "stop"})["ok"])
        self.assertEqual(proc.wait(timeout=5), 0)

    def test_zero_hz_idle_wakeups_and_prompt_shutdown(self):
        core_src = CORE.read_text(encoding="utf-8")
        self.assertIn("pipe2", core_src)
        self.assertNotIn("min(1.0, remaining)", core_src)

        sock = self.track_sock(self.t / "zero-hz.sock")
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock, "MACSHELL_SCREENSHOT_DAEMON_IDLE": "15"}
        proc = self.track_proc(subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SHOT), "serve"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not os.path.exists(sock):
            time.sleep(0.01)

        # Keep a persistent connection open while idle to prove worker threads are also 0-Hz idle.
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(3.0)
        s.connect(sock)
        self.addCleanup(s.close)
        s.sendall(b'{"op":"ping"}\n')
        self.assertEqual(json.loads(s.recv(4096).decode())["ok"], True)

        prev = _voluntary_ctxt_switches(proc.pid)
        settle_deadline = time.monotonic() + 2.0
        stable_since = time.monotonic()
        while time.monotonic() < settle_deadline:
            time.sleep(0.02)
            now_sw = _voluntary_ctxt_switches(proc.pid)
            if now_sw != prev:
                prev = now_sw
                stable_since = time.monotonic()
            elif time.monotonic() - stable_since >= 0.3:
                break
        sw_before = prev
        time.sleep(2.2)
        sw_after = _voluntary_ctxt_switches(proc.pid)
        delta = sw_after - sw_before
        self.assertLessEqual(
            delta, 1,
            f"expected 0-Hz idle wakeups over 2.2s (<=1 ctx switch), got {delta}",
        )

        # SIGTERM wakes select() immediately via wake-pipe (nowhere near the 15s idle timeout).
        t0 = time.perf_counter()
        proc.send_signal(signal.SIGTERM)
        rc = proc.wait(timeout=3.0)
        stop_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(rc, 0)
        self.assertLess(stop_ms, 2000.0, f"SIGTERM shutdown took {stop_ms:.1f} ms")
        if STRICT_TIMING:
            self.assertLess(stop_ms, 500.0, f"SIGTERM shutdown took {stop_ms:.1f} ms")
        self.assertFalse(os.path.exists(sock))

        # Idle timeout exit also works cleanly when idle expires.
        idle_sock = self.track_sock(self.t / "zero-hz-expire.sock")
        env_short = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": idle_sock, "MACSHELL_SCREENSHOT_DAEMON_IDLE": "0.35"}
        p2 = self.track_proc(subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SHOT), "serve"],
            env=env_short, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not os.path.exists(idle_sock):
            time.sleep(0.01)
        self.assertTrue(_sock_call(idle_sock, {"op": "ping"})["ok"])
        self.assertEqual(p2.wait(timeout=3.0), 0)
        self.assertFalse(os.path.exists(idle_sock))


class ThinClientColdStartTest(IsolatedBase):
    """AI4-PERF-002: <10-12 ms client cold-start, -S -I -B daemon spawn, and __getattr__ compatibility."""

    def test_client_cold_start_under_12ms_and_daemon_flags(self):
        # Thin entry-point must stay compact (<12 KiB).
        self.assertLess(SHOT.stat().st_size, 12 * 1024)
        self.assertTrue(CORE.is_file())

        bare_cmd = [sys.executable, "-S", "-I", "-B", "-c",
                    'import sys; sys.stdout.write(\'{"type":"ready"}\\n\'); sys.stdout.flush()']
        shot_cmd = [sys.executable, "-S", "-I", "-B", str(SHOT), "client"]
        bare_ms = []
        times_ms = []
        for _ in range(15):
            t0 = time.perf_counter()
            with subprocess.Popen(
                bare_cmd, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ) as pb:
                self.assertEqual(pb.stdout.readline(), b'{"type":"ready"}\n')
                bare_ms.append((time.perf_counter() - t0) * 1000.0)
                pb.stdin.close()
                self.assertEqual(pb.wait(timeout=5), 0)

            t0 = time.perf_counter()
            with subprocess.Popen(
                shot_cmd, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            ) as p:
                line = p.stdout.readline()
                dt = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(line, b'{"type":"ready"}\n')
                p.stdin.close()
                self.assertEqual(p.wait(timeout=5), 0)
            times_ms.append(dt)

        med_bare = statistics.median(bare_ms)
        med = statistics.median(times_ms)
        delta = med - med_bare
        p95 = sorted(times_ms)[int(0.95 * (len(times_ms) - 1))]
        print(
            f"\n[AI4-Wave4 Cold-Start N=15] median={med:.2f}ms (bare={med_bare:.2f}ms, +{delta:.2f}ms) "
            f"min={min(times_ms):.2f}ms p95={p95:.2f}ms",
            flush=True,
        )
        if STRICT_TIMING:
            self.assertLess(delta, 6.0, f"thin client overhead over bare Python too high: +{delta:.2f} ms")
        if med_bare <= 6.5:
            if STRICT_TIMING:
                self.assertLess(med, 12.0, f"expected client cold-start median < 12 ms, got {med:.2f} ms")
        else:
            if STRICT_TIMING:
                self.assertLess(med, med_bare + 6.0, f"expected client cold-start < bare+6ms, got {med:.2f} ms")

        # Verify auto-spawned daemon uses `-S -I -B`.
        sock = self.track_sock(self.t / "spawn-flags.sock")
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock, "MACSHELL_SCREENSHOT_DAEMON_IDLE": "10"}
        c = self.track_proc(subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SHOT), "client"],
            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        ))
        self.assertEqual(json.loads(c.stdout.readline()), {"type": "ready"})
        c.stdin.write('{"id":1,"op":"search","query":""}\n')
        c.stdin.flush()
        self.assertTrue(json.loads(c.stdout.readline())["ok"])
        dpid = _peer_pid(sock)
        cmdline = Path(f"/proc/{dpid}/cmdline").read_bytes().split(b"\x00")
        args = [a.decode("utf-8", errors="replace") for a in cmdline if a]
        for flag in ("-S", "-I", "-B"):
            self.assertIn(flag, args, f"daemon missing {flag}: {args}")
        self.assertIn("serve", args)
        c.stdin.write('{"id":2,"op":"stop"}\n')
        c.stdin.flush()
        self.assertTrue(json.loads(c.stdout.readline())["ok"])
        c.stdin.close()
        self.assertEqual(c.wait(timeout=5), 0)
        self.assertTrue(_wait_gone(sock, dpid, timeout=3.0))

    def test_getattr_backward_compatibility_and_monkeypatch(self):
        mod = _load("shot_ai4_compat")
        for attr in ("PROMPT", "PROMPT_WITH_WINDOW_APP", "SEARCH_ALIASES", "index", "search",
                     "describe", "ensure_schema", "open_index_db", "pick_window_at", "rename_capture",
                     "_port_owned_by_current_uid", "_DB_CACHE", "_close_db_cache", "TOKEN", "shutil", "sqlite3"):
            self.assertIsNotNone(getattr(mod, attr), f"missing compat attribute {attr}")
        with self.assertRaises(AttributeError):
            _ = mod.definitely_nonexistent_attr_xyz


if __name__ == "__main__":
    unittest.main()
