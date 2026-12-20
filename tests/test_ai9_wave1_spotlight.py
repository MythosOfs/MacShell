"""Spotlight snapshot v4, history RAM cache, keep-alive and QML client hygiene tests."""
from __future__ import annotations

import json
import os
import pathlib
import signal
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SEARCH_CORE = ROOT / "MacShell" / "assets" / "spotlight_search_core.py"
PROVIDERS_CORE = ROOT / "MacShell" / "assets" / "spotlight_providers_core.py"
SEARCH_PY = ROOT / "MacShell" / "assets" / "spotlight-search.py"
PROVIDERS_PY = ROOT / "MacShell" / "assets" / "spotlight-providers.py"
MACBAR_QML = ROOT / "MacShell" / "MacBar.qml"
SPOTIFY_QML = ROOT / "MacShell" / "SpotlightContent.qml"


def _load(name: str, path: pathlib.Path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


def _wait_until(pred, timeout: float = 3.0, step: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(step)
    return False


def _touch_dir(directory: pathlib.Path, delta_ns: int = 1_000_000_000) -> int:
    old = os.stat(directory).st_mtime_ns
    new = max(old + delta_ns, time.time_ns())
    os.utime(directory, ns=(os.stat(directory).st_atime_ns, new))
    return new


def _qml_function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    brace = src.index("{", start)
    depth = 0
    for i in range(brace, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
    raise AssertionError(f"unterminated {name}")


class SearchSnapshotV4Tests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="ai9w1-snap-", dir="/tmp")
        self.addCleanup(self._td.cleanup)
        self.base = pathlib.Path(self._td.name)
        self.root = self.base / "root"
        self.docs = self.root / "Documents"
        self.docs.mkdir(parents=True)
        self.env = mock.patch.dict(os.environ, {
            "HOME": str(self.base / "home"),
            "XDG_CACHE_HOME": str(self.base / "cache"),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.ss = _load(f"ss_ai9w1_{self._testMethodName}", SEARCH_CORE)
        self.addCleanup(self.ss._close_all_root_indexes)

    def test_v4_delta_1000_files_under_15ms_and_remove(self):
        files = []
        for i in range(1000):
            p = self.docs / f"doc_{i:04d}.md"
            p.write_text(f"# Note {i}\nalpha token_{i:04d}\n", encoding="utf-8")
            files.append(p)
        root_s = str(self.root.resolve())
        scan_roots = self.ss._scan_roots_for(root_s)
        idx = self.ss._build_root_index(root_s)
        self.ss._close_root_inotify(idx)
        snap = pathlib.Path(self.ss._snapshot_path("search", root_s.encode()))
        self.assertTrue(snap.exists())
        raw = snap.read_bytes()
        self.assertEqual(raw[:8], self.ss._SNAP_MAGIC)
        self.assertEqual(int.from_bytes(raw[8:12], "little"), 4)
        samples = []
        for round_i in range(5):
            p = files[round_i]
            p.write_text(f"# Note {round_i}\nchanged NEWTOKEN_{round_i:04d}\n", encoding="utf-8")
            _touch_dir(self.docs, 1_000_000_000 + round_i)
            t0 = time.perf_counter()
            warm = self.ss._load_search_snapshot(root_s, scan_roots)
            samples.append((time.perf_counter() - t0) * 1000.0)
            self.assertIsNotNone(warm)
            self.addCleanup(self.ss._close_root_inotify, warm)
            tidx = warm["text_by_path"][str(p)]
            self.assertIn(f"NEWTOKEN_{round_i:04d}", warm["text_files"][tidx][4])
        best = min(samples)
        print(f"\nAI9-WAVE1-SEARCH-1000-DELTA: best={best:.2f}ms med={statistics.median(samples):.2f}ms",
              flush=True)
        self.assertLess(best, 15.0)
        removed = files[20]
        removed.unlink()
        _touch_dir(self.docs, 2_000_000_000)
        warm = self.ss._load_search_snapshot(root_s, scan_roots)
        self.assertIsNotNone(warm)
        self.addCleanup(self.ss._close_root_inotify, warm)
        self.assertNotIn(str(removed), warm["entry_by_path"])
        self.assertNotIn(str(removed), warm["text_by_path"])
        self.ss._close_root_inotify(warm)

    def test_v4_many_dirty_dirs_rejected_before_marshal_loads(self):
        for d in range(20):
            sub = self.docs / f"d{d:02d}"
            sub.mkdir()
            (sub / "note.md").write_text(f"dir {d} body\n", encoding="utf-8")
        root_s = str(self.root.resolve())
        scan_roots = self.ss._scan_roots_for(root_s)
        idx = self.ss._build_root_index(root_s)
        self.ss._close_root_inotify(idx)
        for d in range(17):
            _touch_dir(self.docs / f"d{d:02d}", 1_000_000_000 + d)
        with mock.patch("marshal.loads", side_effect=AssertionError("marshal.loads must not run")):
            self.assertIsNone(self.ss._load_search_snapshot(root_s, scan_roots))
        rebuilt = self.ss._build_root_index(root_s)
        self.addCleanup(self.ss._close_root_inotify, rebuilt)
        self.assertEqual(sum(1 for p in rebuilt["entry_by_path"] if p.endswith("note.md")), 20)

    def test_async_verify_after_inotify_attach_repairs_stale_text(self):
        doc = self.docs / "stale.md"
        doc.write_text("needle original\n", encoding="utf-8")
        root_s = str(self.root.resolve())
        scan_roots = self.ss._scan_roots_for(root_s)
        idx = self.ss._build_root_index(root_s)
        self.ss._close_root_inotify(idx)
        dir_st = os.stat(self.docs)
        doc.write_text("needle replacement\n", encoding="utf-8")
        os.utime(self.docs, ns=(dir_st.st_atime_ns, dir_st.st_mtime_ns))
        started = threading.Event()
        release = threading.Event()
        orig = self.ss._verify_snapshot_text_paths

        def blocked(state, paths):
            started.set()
            release.wait(5.0)
            orig(state, paths)

        with mock.patch.object(self.ss, "_verify_snapshot_text_paths", side_effect=blocked):
            t0 = time.perf_counter()
            warm = self.ss._load_search_snapshot(root_s, scan_roots)
            load_ms = (time.perf_counter() - t0) * 1000.0
            self.addCleanup(self.ss._close_root_inotify, warm)
            self.assertIsNotNone(warm)
            self.assertIn("unverified_text", warm)
            self.assertLess(load_ms, 100.0)
            self.assertTrue(started.wait(1.0), "background verifier did not start after inotify attach")
            release.set()
            ev = warm.get("_verify_event")
            if ev is not None:
                self.assertTrue(ev.wait(3.0))
        warm["_verify_gate"].set()
        self.ss._verify_snapshot_text(warm)
        tidx = warm["text_by_path"][str(doc)]
        self.assertIn("replacement", warm["text_files"][tidx][4])
        hits = self.ss._search_indexed(warm, "replacement", "replacement", 5)
        self.assertTrue(hits)
        self.ss._close_root_inotify(warm)

    def test_content_v4_delta_and_async_verify(self):
        sp = _load(f"sp_ai9w1_{self._testMethodName}", PROVIDERS_CORE)
        self.addCleanup(sp._close_caches)
        for i in range(120):
            (self.docs / f"note_{i:04d}.md").write_text(f"body token_{i:04d}\n", encoding="utf-8")
        dirs = (str(self.docs.resolve()),)
        state = sp._build_content_index(dirs)
        sp._close_content_inotify(state)
        changed = self.docs / "note_0007.md"
        changed.write_text("body DELTA_TOKEN_0007\n", encoding="utf-8")
        _touch_dir(self.docs, 1_000_000_000)
        t0 = time.perf_counter()
        warm = sp._build_content_index(dirs)
        elapsed = (time.perf_counter() - t0) * 1000.0
        self.addCleanup(sp._close_content_inotify, warm)
        self.assertLess(elapsed, 15.0)
        idx = warm["path_to_idx"][str(changed)]
        self.assertIn("DELTA_TOKEN_0007", warm["files"][idx][3])
        self.assertTrue(sp._query_content_index(warm, "DELTA_TOKEN"))
        sp._close_content_inotify(warm)

        second = _load(f"sp_ai9w1_async_{self._testMethodName}", PROVIDERS_CORE)
        self.addCleanup(second._close_caches)
        state2 = second._build_content_index(dirs)
        second._close_content_inotify(state2)
        dir_st = os.stat(self.docs)
        changed.write_text("body ASYNC_TOKEN_0007\n", encoding="utf-8")
        os.utime(self.docs, ns=(dir_st.st_atime_ns, dir_st.st_mtime_ns))
        started = threading.Event()
        release = threading.Event()
        orig = second._verify_snapshot_files_paths

        def blocked(st, paths):
            started.set()
            release.wait(5.0)
            orig(st, paths)

        with mock.patch.object(second, "_verify_snapshot_files_paths", side_effect=blocked):
            async_state = second._load_content_snapshot(dirs)
            self.assertIsNotNone(async_state)
            self.addCleanup(second._close_content_inotify, async_state)
            self.assertIn("unverified", async_state)
            self.assertTrue(started.wait(1.0))
            release.set()
            ev = async_state.get("_verify_event")
            if ev is not None:
                self.assertTrue(ev.wait(3.0))
        async_state["_verify_gate"].set()
        self.assertTrue(second._query_content_index(async_state, "ASYNC_TOKEN_0007"))
        second._close_content_inotify(async_state)


class HistoryRamCacheTests(unittest.TestCase):
    def _make_db(self, base: pathlib.Path, rows: int = 50000) -> pathlib.Path:
        profile = base / "cfg" / "net.imput.helium" / "Default"
        profile.mkdir(parents=True)
        db = profile / "History"
        con = sqlite3.connect(db)
        con.execute(
            "CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER,"
            " typed_count INTEGER, last_visit_time INTEGER, hidden INTEGER)"
        )
        words = "open example page number docs site news wiki"
        data = [
            (i, f"https://example{i}.test/page", f"{words} item {i}", rows - i, 0, rows - i, 0)
            for i in range(rows)
        ]
        con.executemany("INSERT INTO urls VALUES (?, ?, ?, ?, ?, ?, ?)", data)
        con.commit()
        con.close()
        return db

    def test_50k_history_cache_early_exit_prefixes_under_5ms_no_like(self):
        with tempfile.TemporaryDirectory(prefix="ai9w1-hist-", dir="/tmp") as td:
            base = pathlib.Path(td)
            db = self._make_db(base)
            env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(base / "cfg"),
                                               "HOME": str(base / "home")})
            env.start()
            self.addCleanup(env.stop)
            sp = _load(f"sp_ai9w1_hist_{self._testMethodName}", PROVIDERS_CORE)
            self.addCleanup(sp._close_caches)
            real_connect = sqlite3.connect
            sql_calls = []

            class RecordingCon:
                def __init__(self, con):
                    self._con = con

                def execute(self, sql, *args):
                    sql_calls.append(sql)
                    return self._con.execute(sql, *args)

                def __getattr__(self, name):
                    return getattr(self._con, name)

                def close(self):
                    return self._con.close()

            def connect_proxy(*args, **kwargs):
                return RecordingCon(real_connect(*args, **kwargs))

            with mock.patch("sqlite3.connect", side_effect=connect_proxy):
                first = sp.provide_history("open", time.monotonic() + 5.0)
            self.assertEqual(len(first), 40)
            self.assertTrue(sql_calls)
            self.assertTrue(all(" LIKE " not in sql.upper() for sql in sql_calls))
            self.assertTrue(any("ORDER BY visit_count DESC, last_visit_time DESC LIMIT 50000" in sql
                                for sql in sql_calls))
            path = str(db)
            cached = sp._HISTORY_CACHE[path]
            entries = cached[2]
            self.assertEqual(len(entries), 50000)
            self.assertEqual([e[2] for e in entries[:100]],
                             sorted((e[2] for e in entries[:100]), reverse=True))

            orig_score = sp._score_fields
            calls = [0]

            def counting_score(q, fields_low):
                calls[0] += 1
                return orig_score(q, fields_low)

            with mock.patch.object(sp, "_score_fields", side_effect=counting_score):
                early = sp.provide_history("docs", time.monotonic() + 5.0)
            self.assertEqual(len(early), 40)
            self.assertEqual(calls[0], 40)

            queries = ["example", "page", "number", "docs", "site", "news", "wiki", "open"]
            runs = []
            for _ in range(3):
                with sp._HISTORY_LOCK:
                    sp._HISTORY_QUERY_CACHE.clear()
                t0 = time.perf_counter()
                for q in queries:
                    self.assertEqual(len(sp.provide_history(q, time.monotonic() + 5.0)), 40)
                runs.append((time.perf_counter() - t0) * 1000.0)
            best = min(runs)
            print(f"\nAI9-WAVE1-HISTORY-8PREFIX: best={best:.3f}ms med={statistics.median(runs):.3f}ms",
                  flush=True)
            self.assertLess(best, 5.0)


class SpotlightClientAndDaemonTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="ai9w1-daemon-", dir="/tmp")
        self.addCleanup(self._td.cleanup)
        self.base = pathlib.Path(self._td.name)
        self.sock_path = str(self.base / "sp.sock")
        self.env = mock.patch.dict(os.environ, {
            "HOME": str(self.base / "home"),
            "XDG_CACHE_HOME": str(self.base / "cache"),
            "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": self.sock_path,
            "MACSHELL_SPOTLIGHT_CONTENT_DIRS": "",
            "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "30",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        sp = _load(f"sp_ai9w1_{self._testMethodName}", PROVIDERS_CORE)
        self.sp = sp
        self.addCleanup(sp._close_caches)

    def _daemon_env(self, **overrides):
        env = dict(os.environ)
        env.update({
            "PYTHONDONTWRITEBYTECODE": "1",
            "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": self.sock_path,
            "MACSHELL_SPOTLIGHT_CONTENT_DIRS": "",
            "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "30",
            "MACSHELL_SPOTLIGHT_CLIENT_IDLE": "2",
        })
        env.update(overrides)
        return env

    def _start_serve(self, **env_overrides):
        proc = subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(PROVIDERS_PY), "serve"],
            env=self._daemon_env(**env_overrides),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
        self.assertTrue(_wait_until(lambda: os.path.exists(self.sock_path), 3.0), "daemon socket missing")
        return proc

    @staticmethod
    def _recv_line(sock: socket.socket, timeout: float = 2.0) -> bytes:
        sock.settimeout(timeout)
        buf = b""
        while b"\n" not in buf and len(buf) < 1024 * 1024:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
        return buf

    def test_serve_keepalive_past_partial_line_deadline_and_sigterm_stops(self):
        proc = self._start_serve(MACSHELL_SPOTLIGHT_DAEMON_IDLE="15")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.connect(self.sock_path)
        sock.sendall(b'{"op":"ping"}\n')
        self.assertIn(b'"pong":true', self._recv_line(sock))
        time.sleep(5.2)
        sock.sendall(b'{"op":"ping"}\n')
        self.assertIn(b'"pong":true', self._recv_line(sock), "idle connection was cut at 5s")
        slow = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(slow.close)
        slow.connect(self.sock_path)
        slow.sendall(b'{"op":"pi')
        t0 = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=3.0), 0)
        self.assertLess(time.monotonic() - t0, 1.5)
        self.assertTrue(_wait_until(lambda: not os.path.exists(self.sock_path), 2.0))

    def test_lock_free_signal_pattern_and_finally_order(self):
        src = PROVIDERS_CORE.read_text(encoding="utf-8")
        idx = src.index("    def on_signal(_sig, _frame):")
        end = src.index("\n\n", idx)
        handler = src[idx:end]
        self.assertIn("signalled[0] = True", handler)
        for forbidden in ("stop.set", "wake(", "wake_lock", "os.write"):
            self.assertNotIn(forbidden, handler)
        self.assertIn("signalled = [False]", src)
        self.assertIn("signal.set_wakeup_fd(wake_w, warn_on_full_buffer=False)", src)
        finally_idx = src.rindex("    finally:\n        if signal_main:")
        final_block = src[finally_idx:src.index("stop.set()", finally_idx)]
        self.assertIn("signal.SIG_IGN", final_block)
        self.assertIn("signal.set_wakeup_fd(old_wfd)", final_block)
        raw = src[finally_idx:]
        self.assertLess(raw.index("signal.SIG_IGN"), raw.index("signal.set_wakeup_fd(old_wfd)"))
        self.assertLess(raw.index("signal.set_wakeup_fd(old_wfd)"), raw.index("for fd in (wake_r, wake_w)"))

    def test_coalescing_search_client_supersedes_buffered_search(self):
        env = self._daemon_env(HOME=str(self.base / "home"), XDG_CACHE_HOME=str(self.base / "cache"),
                               MACSHELL_SPOTLIGHT_CLIENT_IDLE="0.4")
        proc = subprocess.run(
            [sys.executable, "-S", "-I", "-B", str(SEARCH_PY), "client"],
            input=b'{"id":1,"op":"search","query":"old"}\n{"id":2,"op":"search","query":"new"}\n',
            env=env, capture_output=True, timeout=5,
        )
        lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertIn({"type": "ready"}, lines)
        replies = [m for m in lines if m.get("id") is not None]
        self.assertEqual([m["id"] for m in replies], [2])

    def test_coalescing_provider_client_supersedes_buffered_search(self):
        script = r"""
import importlib.util, json, os, sys
spec = importlib.util.spec_from_file_location("sp_coal", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(mod)
sent = []
class FakeSock:
    def settimeout(self, t): pass
    def sendall(self, data):
        sent.append(json.loads(data))
    def recv(self, n):
        return b'{"ok":true,"result":[{"kind":"bookmark","title":"hit","sub":"x","score":1,"action":{"type":"url","url":"https://e.test"}}]}\n'
    def close(self): pass
mod._daemon_connect = lambda timeout=30.0: FakeSock()
try:
    mod.client_loop()
finally:
    sys.stderr.write(str(len(sent)))
"""
        env = self._daemon_env(HOME=str(self.base / "home"), XDG_CACHE_HOME=str(self.base / "cache"),
                               MACSHELL_SPOTLIGHT_CLIENT_IDLE="0.4")
        proc = subprocess.run(
            [sys.executable, "-S", "-I", "-B", "-c", script, str(PROVIDERS_CORE)],
            input=b'{"id":1,"op":"search","query":"old"}\n{"id":2,"op":"search","query":"new"}\n',
            env=env, capture_output=True, timeout=5,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        self.assertEqual(proc.stderr.decode(), "1")
        lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        replies = [m for m in lines if m.get("id") is not None]
        self.assertEqual([m["id"] for m in replies], [2])

    def test_lock_no_follow_and_zombie_reaping(self):
        src = PROVIDERS_CORE.read_text(encoding="utf-8")
        self.assertIn('os.open(path + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)', src)
        self.assertIn('os.open(path + ".bind.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)', src)
        target = self.base / "lock-target.txt"
        target.write_text("untouched", encoding="utf-8")
        os.symlink(target, self.sock_path + ".lock")
        with self.assertRaises(OSError):
            self.sp._daemon_connect(timeout=0.2)
        self.assertEqual(target.read_text(encoding="utf-8"), "untouched")

        bind_target = self.base / "bind-target.txt"
        bind_target.write_text("untouched", encoding="utf-8")
        os.unlink(self.sock_path + ".lock")
        os.symlink(bind_target, self.sock_path + ".bind.lock")
        proc = subprocess.run(
            [sys.executable, "-S", "-I", "-B", str(PROVIDERS_PY), "serve"],
            env=self._daemon_env(), capture_output=True, timeout=5,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(bind_target.read_text(encoding="utf-8"), "untouched")

        class FakeProc:
            def __init__(self, rc):
                self.rc = rc
                self.polls = 0

            def poll(self):
                self.polls += 1
                return self.rc

        dead = FakeProc(0)
        alive = FakeProc(None)
        with self.sp._SPAWNED_DAEMONS_LOCK:
            self.sp._SPAWNED_DAEMONS[:] = [dead, alive]
        self.addCleanup(self.sp._SPAWNED_DAEMONS.clear)
        self.sp._reap_spawned_daemons()
        self.assertGreaterEqual(dead.polls, 1)
        self.assertEqual(self.sp._SPAWNED_DAEMONS, [alive])
        self.assertLess(src.index("_reap_spawned_daemons()"), src.index("proc = subprocess.Popen"))


class QmlWiringSecurityTests(unittest.TestCase):
    def test_single_consolidated_spotlight_client_and_security(self):
        bar = MACBAR_QML.read_text(encoding="utf-8")
        self.assertEqual(bar.count('spotlightSearchScript, "client"'), 1)
        self.assertNotIn("id: spPreviewProc", bar)
        self.assertNotIn("spPreviewProc", bar)
        self.assertIn("function handleSpotlightClientLine(line)", bar)
        self.assertRegex(bar, r"stdout:\s*SplitParser\s*\{\s*onRead:\s*line\s*=>\s*root\.handleSpotlightClientLine\(line\)")
        self.assertIn('op: "search"', bar)
        self.assertIn('op: "preview"', bar)
        self.assertRegex(bar, r"id:\s*spPreviewWatchdog[\s\S]*?interval:\s*4000[\s\S]*?running:\s*fileSearchProc\.running\s*&&\s*root\.spPreviewInFlight")
        lookup = _qml_function(bar, "lookupWord")
        self.assertIn(r"if (/[\/\\?#]/.test(clean)) return;", lookup)
        self.assertIn("encodeURIComponent(clean)", lookup)
        dict_block = bar[bar.index("id: dictProc"):bar.index("Timer {\n        id: dictDebounce")]
        self.assertIn("curl -g -fsS", dict_block)
        self.assertIn("encodedWord", dict_block)

    def test_spotlight_content_keeps_clients_warm_on_close(self):
        spot = SPOTIFY_QML.read_text(encoding="utf-8")
        close = _qml_function(spot, "onPanelClosed")
        self.assertNotIn("providerProc.running = false", close)
        self.assertNotIn("semProc.running = false", close)
        self.assertIn("clientIdleTimer.restart()", close)
        self.assertIn("++sc.providerReqSeq", close)
        self.assertIn("++sc.semReqSeq", close)
        self.assertRegex(spot, r"id:\s*clientIdleTimer\s*\n\s*interval:\s*30000")
        idle = spot[spot.index("id: clientIdleTimer"):spot.index("id: semDebounce")]
        self.assertIn("providerProc.running = false", idle)
        self.assertIn("semProc.running = false", idle)


if __name__ == "__main__":
    unittest.main()
