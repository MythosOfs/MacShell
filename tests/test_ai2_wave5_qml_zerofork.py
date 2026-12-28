"""Item 548 AI2-Wave 5: QML-to-Daemon Zero-Fork (AI2-PERF-001), Streaming-Coalescing (AI2-PERF-003),
Screenshot-Search SQLite Cache & Lazy Imports (AI2-PERF-011), Daemon Race/SO_PEERCRED fixes (AI2-BUG-003),
Dynamic Vision Timeout (AI2-BUG-013), and QML Headless Runtime Verification (AI2-BUG-018)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
import pathlib
import re
import shutil
import signal
import socket
import sqlite3
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SPOT = ASSETS / "spotlight-providers.py"
SHOT = ASSETS / "screenshot-search.py"
SPOT_CONTENT = ROOT / "MacShell" / "SpotlightContent.qml"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


def _find_qs() -> str | None:
    return shutil.which("qs") or shutil.which("quickshell")


def _sock_call(path: str | pathlib.Path, req: dict, timeout: float = 10.0) -> dict:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
        s.sendall(json.dumps(req, separators=(",", ":")).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.split(b"\n", 1)[0])
    finally:
        s.close()


def _peer_pid(path: str | pathlib.Path) -> int:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    try:
        s.connect(str(path))
        pid, _uid, _gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        return pid
    finally:
        s.close()


def _pid_alive(pid: int) -> bool:
    try:
        st = pathlib.Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return st.rsplit(")", 1)[1].split()[0] != "Z"


def _wait_gone(path: str | pathlib.Path, pid: int, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not _pid_alive(pid) and not os.path.exists(path):
            return True
        time.sleep(0.02)
    return not _pid_alive(pid) and not os.path.exists(path)


class IsolatedBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai2w5-")
        self.addCleanup(self.tmp.cleanup)
        t = self.t = pathlib.Path(self.tmp.name)
        self.home = t / "home"
        self.cache = t / "cache"
        self.cfg = t / "cfg"
        self.run = t / "run"
        self.bin = t / "bin"
        for d in (self.home, self.cache, self.cfg / "macbar", self.run, self.bin):
            d.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_RUNTIME_DIR": str(self.run),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "TMPDIR": "/tmp",
        }
        self._sockets: list[str] = []
        self._procs: list[subprocess.Popen] = []
        self.addCleanup(self._cleanup_all)

    def track_sock(self, path: str | pathlib.Path) -> str:
        s = str(path)
        self._sockets.append(s)
        return s

    def track_proc(self, proc: subprocess.Popen) -> subprocess.Popen:
        self._procs.append(proc)
        return proc

    def _cleanup_all(self):
        for p in self._procs:
            if p.poll() is None:
                try:
                    p.terminate()
                    p.wait(timeout=2)
                except Exception:
                    try:
                        p.kill()
                        p.wait(timeout=2)
                    except Exception:
                        pass
            for stream in (p.stdin, p.stdout, p.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
        for path in self._sockets:
            if os.path.exists(path):
                try:
                    pid = _peer_pid(path)
                    try:
                        _sock_call(path, {"op": "stop"}, timeout=2)
                    except Exception:
                        pass
                    if not _wait_gone(path, pid, timeout=2.0) and _pid_alive(pid):
                        os.kill(pid, 9)
                except Exception:
                    pass


class ZeroForkClientLatencyTest(IsolatedBase):
    """AI2-PERF-001: persistent NDJSON `client` mode for spotlight-providers & screenshot-search (<1 ms warm)."""

    def _setup_spotlight_fixture(self):
        prof = self.cfg / "net.imput.helium" / "Default"
        prof.mkdir(parents=True, exist_ok=True)
        (prof / "Bookmarks").write_text(json.dumps({"roots": {"bar": {"type": "folder", "children": [
            {"type": "url", "name": "Orchid GitHub", "url": "https://github.com/MythosOfs/Orchid"},
            {"type": "url", "name": "Hyprland Wiki", "url": "https://wiki.hyprland.org"},
        ]}}}), encoding="utf-8")
        hist = prof / "History"
        con = sqlite3.connect(hist)
        con.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER,"
                    " typed_count INTEGER, last_visit_time INTEGER, hidden INTEGER)")
        con.execute("INSERT INTO urls VALUES (1, 'https://orchid.example/docs', 'Orchid Docs', 12, 0, 1, 0)")
        con.commit()
        con.close()
        self.hypr_log = self.t / "hypr.calls"
        hyprctl = self.bin / "hyprctl"
        hyprctl.write_text(
            f"#!/bin/sh\necho 1 >> {self.hypr_log}\nprintf '%s' '"
            + json.dumps([{"address": "0x55aa01", "mapped": True, "title": "Orchid release", "class": "kitty",
                           "workspace": {"id": 1}}])
            + "'\n",
            encoding="utf-8",
        )
        hyprctl.chmod(0o755)
        self.player_log = self.t / "player.calls"
        playerctl = self.bin / "playerctl"
        playerctl.write_text(
            f"#!/bin/sh\necho 1 >> {self.player_log}\n"
            r"printf 'spotify\tPlaying\tOrchid Theme\tThe Gardeners\tspotify\n'" + "\n",
            encoding="utf-8",
        )
        playerctl.chmod(0o755)

    def test_spotlight_client_zerofork_latency_cache_and_reconnect(self):
        self._setup_spotlight_fixture()
        sock = self.track_sock(self.t / "spot-client.sock")
        env = {**self.env, "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": sock, "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "10",
               "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(self.home / "EmptyNotes")}
        proc = self.track_proc(subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SPOT), "client"],
            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        ))
        ready = json.loads(proc.stdout.readline())
        self.assertEqual(ready, {"type": "ready"})

        # First query auto-starts daemon and populates bookmarks/history/TTL caches.
        proc.stdin.write(json.dumps({"id": 1, "op": "search", "query": "orchid"}) + "\n")
        proc.stdin.flush()
        first = json.loads(proc.stdout.readline())
        self.assertTrue(first["ok"])
        self.assertEqual(first["id"], 1)
        self.assertGreaterEqual({h["kind"] for h in first["result"]}, {"bookmark", "history", "window", "media"})
        daemon_pid = _peer_pid(sock)

        # Warm persistent client queries: <1 ms median and TTL cache prevents hyprctl/playerctl reforks!
        latencies_ms = []
        for idx in range(2, 42):
            t0 = time.perf_counter()
            proc.stdin.write(json.dumps({"id": idx, "op": "search", "query": "orchid"}) + "\n")
            proc.stdin.flush()
            resp = json.loads(proc.stdout.readline())
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            self.assertEqual(resp["id"], idx)
            self.assertTrue(resp["ok"])
            self.assertEqual(resp["result"], first["result"])

        med_client = statistics.median(latencies_ms)
        if STRICT_TIMING:
            self.assertLess(med_client, 1.0, f"expected <1 ms client median, got {med_client:.3f} ms")
        hypr_calls = len(self.hypr_log.read_text(encoding="utf-8").splitlines())
        player_calls = len(self.player_log.read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(hypr_calls, 2, f"500 ms TTL cache should avoid reforking hyprctl (got {hypr_calls})")
        self.assertLessEqual(player_calls, 2, f"500 ms TTL cache should avoid reforking playerctl (got {player_calls})")

        # Compare against CLI fork median to verify massive speedup.
        cli_ms = []
        for _ in range(5):
            t0 = time.perf_counter()
            subprocess.run([sys.executable, "-S", "-I", "-B", str(SPOT), "search", "orchid"],
                           env=env, capture_output=True, text=True, check=True, timeout=10)
            cli_ms.append((time.perf_counter() - t0) * 1000.0)
        med_cli = statistics.median(cli_ms)
        if STRICT_TIMING:
            self.assertGreater(med_cli / max(med_client, 1e-6), 20.0,
                               f"client {med_client:.3f} ms vs cli {med_cli:.3f} ms")

        # Stop daemon externally: persistent client transparently reconnects / restarts daemon on next query!
        self.assertTrue(_sock_call(sock, {"op": "stop"})["ok"])
        self.assertTrue(_wait_gone(sock, daemon_pid))
        proc.stdin.write(json.dumps({"id": 99, "op": "search", "query": "orchid"}) + "\n")
        proc.stdin.flush()
        reconnected = json.loads(proc.stdout.readline())
        self.assertEqual(reconnected["id"], 99)
        self.assertTrue(reconnected["ok"])
        self.assertEqual(reconnected["result"], first["result"])

        # EOF closes client cleanly.
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=5), 0)

    def test_screenshot_client_zerofork_latency_and_reconnect(self):
        folder = self.home / "Pictures" / "Screenshots"
        folder.mkdir(parents=True)
        shot = folder / "shot-alpha.png"
        shot.write_bytes(b"png-bytes-alpha")
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True)
        mod = _load("shot_ai2w5_prep", SHOT)
        db = sqlite3.connect(db_path)
        real_which = shutil.which
        try:
            with unittest.mock.patch.object(mod, "ocr_languages", return_value="eng"), \
                    unittest.mock.patch.object(mod, "recognize", return_value="Quartz Beacon 4242"), \
                    unittest.mock.patch.object(mod.shutil, "which",
                                               side_effect=lambda n: "/usr/bin/tesseract" if n == "tesseract"
                                               else real_which(n)), \
                    unittest.mock.patch.dict(os.environ, self.env, clear=False):
                mod.index(db, str(folder), 0, 0)
        finally:
            db.close()

        sock = self.track_sock(self.t / "shot-client.sock")
        env = {**self.env, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": sock, "MACSHELL_SCREENSHOT_DAEMON_IDLE": "10",
               "MACSHELL_SCREENSHOT_VISION_PORT": "0"}
        proc = self.track_proc(subprocess.Popen(
            [sys.executable, "-S", "-B", str(SHOT), "client"],
            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        ))
        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})

        proc.stdin.write(json.dumps({"id": 1, "op": "search", "query": "quartz 4242"}) + "\n")
        proc.stdin.flush()
        first = json.loads(proc.stdout.readline())
        self.assertTrue(first["ok"])
        self.assertEqual([h["path"] for h in first["result"]], [str(shot)])
        daemon_pid = _peer_pid(sock)

        latencies_ms = []
        for idx in range(2, 42):
            t0 = time.perf_counter()
            proc.stdin.write(json.dumps({"id": idx, "op": "search", "query": "quartz 4242"}) + "\n")
            proc.stdin.flush()
            resp = json.loads(proc.stdout.readline())
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            self.assertEqual(resp["id"], idx)
            self.assertTrue(resp["ok"])
            self.assertEqual(resp["result"], first["result"])

        med_client = statistics.median(latencies_ms)
        if STRICT_TIMING:
            self.assertLess(med_client, 1.0, f"expected <1 ms screenshot client median, got {med_client:.3f} ms")

        cli_ms = []
        for _ in range(5):
            t0 = time.perf_counter()
            subprocess.run([sys.executable, "-S", "-B", str(SHOT), "search", "--", "quartz 4242"],
                           env=env, capture_output=True, text=True, check=True, timeout=10)
            cli_ms.append((time.perf_counter() - t0) * 1000.0)
        med_cli = statistics.median(cli_ms)
        if STRICT_TIMING:
            self.assertGreater(med_cli / max(med_client, 1e-6), 20.0,
                               f"client {med_client:.3f} ms vs cli {med_cli:.3f} ms")

        # Daemon stops -> persistent client reconnects transparently.
        self.assertTrue(_sock_call(sock, {"op": "stop"})["ok"])
        self.assertTrue(_wait_gone(sock, daemon_pid))
        proc.stdin.write(json.dumps({"id": 88, "op": "search", "query": "quartz 4242"}) + "\n")
        proc.stdin.flush()
        reconnected = json.loads(proc.stdout.readline())
        self.assertEqual(reconnected["id"], 88)
        self.assertTrue(reconnected["ok"])
        self.assertEqual(reconnected["result"], first["result"])

        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=5), 0)

    def test_persistent_client_does_not_block_daemon_idle_exit(self):
        self._setup_spotlight_fixture()
        sock = self.track_sock(self.t / "spot-idle-client.sock")
        env = {**self.env, "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": sock, "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "0.5",
               "MACSHELL_SPOTLIGHT_CLIENT_IDLE": "10"}
        proc = self.track_proc(subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(SPOT), "client"],
            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        ))
        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
        proc.stdin.write('{"id":1,"op":"search","query":"orchid"}\n')
        proc.stdin.flush()
        self.assertTrue(json.loads(proc.stdout.readline())["ok"])
        daemon_pid = _peer_pid(sock)
        # Even while client remains open and idle, daemon must exit after idle timeout!
        self.assertTrue(_wait_gone(sock, daemon_pid, timeout=5.0))
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=5), 0)


class ScreenshotPerf011AndBug013Test(IsolatedBase):
    """AI2-PERF-011 (SQLite cache + WAL visibility + lazy imports + top-N lstat) & AI2-BUG-013 (dynamic vision timeout)."""

    def test_lazy_imports_at_module_load(self):
        code = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('shot_lazy', {str(SHOT)!r})\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "heavy = ['re', 'json', 'shutil', 'sqlite3', 'subprocess', 'fcntl', 'urllib.parse', 'argparse']\n"
            "loaded = [m for m in heavy if m in sys.modules]\n"
            "print(','.join(loaded))\n"
        )
        out = subprocess.check_output([sys.executable, "-S", "-I", "-B", "-c", code], text=True, timeout=10).strip()
        self.assertEqual(out, "", f"heavy stdlib modules eagerly imported at startup: {out}")

    def test_sqlite_connection_cache_and_wal_invalidation_and_top_n_lstat(self):
        folder = self.home / "Pictures" / "Screenshots"
        folder.mkdir(parents=True)
        shot1 = folder / "s1.png"
        shot2 = folder / "s2.png"
        shot3 = folder / "s3.png"
        for p in (shot1, shot2, shot3):
            p.write_bytes(b"img")
        link_shot = folder / "link.png"
        link_shot.symlink_to(shot1)

        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True)
        writer = sqlite3.connect(db_path)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("""CREATE VIRTUAL TABLE shots USING fts5(
            name, title, description, tags, ocr, path UNINDEXED, stamp UNINDEXED,
            modified UNINDEXED, ocr_lang UNINDEXED, vision_done UNINDEXED,
            tokenize='unicode61 remove_diacritics 2')""")
        writer.execute("INSERT INTO shots VALUES ('s1.png','Alpha One','d','t','nebula',?, '1', 100, 'eng', 1)", (str(shot1),))
        writer.execute("INSERT INTO shots VALUES ('link.png','Alpha Link','d','t','nebula',?, '2', 200, 'eng', 1)", (str(link_shot),))
        writer.execute("INSERT INTO shots VALUES ('s2.png','Alpha Two','d','t','nebula',?, '3', 300, 'eng', 1)", (str(shot2),))
        writer.commit()

        mod = _load("shot_cache_ai2w5", SHOT)
        self.addCleanup(mod._close_db_cache)
        with unittest.mock.patch.dict(os.environ, self.env, clear=False):
            r1 = mod.search("nebula")
            self.assertEqual([h["path"] for h in r1], [str(shot2), str(shot1)])  # symlink skipped!
            key1, con1 = mod._DB_CACHE[str(db_path)]

            # Repeat search with unchanged DB+WAL reuses the exact same SQLite connection object.
            r2 = mod.search("nebula")
            self.assertEqual(r2, r1)
            key2, con2 = mod._DB_CACHE[str(db_path)]
            self.assertEqual(key1, key2)
            self.assertIs(con1, con2)

            # Top-N limit stops lstat checks once limit valid hits are collected.
            r_lim = mod.search("nebula", limit=1)
            self.assertEqual(len(r_lim), 1)
            self.assertEqual(r_lim[0]["path"], str(shot2))

            # Commit a new row into WAL: must be immediately visible via (ino, mtime, wal_mtime) check!
            writer.execute("INSERT INTO shots VALUES ('s3.png','Gamma Three','d','t','quasar',?, '4', 400, 'eng', 1)", (str(shot3),))
            writer.commit()
            r3 = mod.search("quasar")
            self.assertEqual([h["path"] for h in r3], [str(shot3)])

    def test_bug013_dynamic_vision_timeout_and_env_override(self):
        mod = _load("shot_vto_ai2w5", SHOT)
        with unittest.mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MACSHELL_SCREENSHOT_VISION_TIMEOUT", None)
            os.environ.pop("MACSHELL_IMAGE_MAX_TOKENS", None)
            t_default = mod.vision_timeout(mod.PROMPT, 512)
            self.assertGreater(t_default, 120.0)
            self.assertLessEqual(t_default, 180.0)

        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SCREENSHOT_VISION_TIMEOUT": "145"}, clear=False):
            self.assertEqual(mod.vision_timeout(mod.PROMPT, 512), 145.0)
            captured = []

            class FakeConn:
                def __init__(self, host, port, timeout=None):
                    captured.append((host, port, timeout))

                def request(self, *a, **k):
                    pass

                def getresponse(self):
                    class Resp:
                        status = 200

                        def read(self, _n):
                            return json.dumps({"choices": [{"message": {"content": json.dumps({
                                "app": "GitHub", "title": "PR view", "description": "A PR.", "tags": ["git"]
                            })}}]}).encode()
                    return Resp()

                def close(self):
                    pass

            with unittest.mock.patch.object(mod, "_port_owned_by_current_uid", return_value=True), \
                    unittest.mock.patch.object(mod.shutil, "which", return_value=None), \
                    unittest.mock.patch("http.client.HTTPConnection", FakeConn):
                title, _desc, _tags = mod.describe(b"png", "image/png", 12345)
            self.assertEqual(title, "GitHub PR view")
            self.assertEqual(captured, [("127.0.0.1", 12345, 145.0)])


class DaemonRaceAndPeerCredTest(IsolatedBase):
    """AI2-BUG-003: stop-reply-before-exit, concurrent serve() bind-lock, and SO_PEERCRED UID rejection."""

    def test_stop_never_hits_eof_under_rapid_cycles(self):
        for label, script, env_key in (
            ("spot", SPOT, "MACSHELL_SPOTLIGHT_DAEMON_SOCKET"),
            ("shot", SHOT, "MACSHELL_SCREENSHOT_DAEMON_SOCKET"),
        ):
            with self.subTest(daemon=label):
                sock = self.track_sock(self.t / f"race-{label}.sock")
                env = {**self.env, env_key: sock, "MACSHELL_DAEMON_IDLE": "10"}
                for i in range(10):
                    proc = self.track_proc(subprocess.Popen(
                        [sys.executable, "-B", str(script), "serve"],
                        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    ))
                    # Wait until socket accepts
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        if os.path.exists(sock):
                            try:
                                res = _sock_call(sock, {"op": "ping"}, timeout=2.0)
                                if res.get("ok"):
                                    break
                            except OSError:
                                pass
                        time.sleep(0.005)
                    # Stop must ALWAYS return valid JSON {"ok": true} without EOF / JSONDecodeError
                    stop_resp = _sock_call(sock, {"op": "stop"}, timeout=3.0)
                    self.assertTrue(stop_resp.get("ok"), f"iter {i}: {stop_resp}")
                    self.assertEqual(proc.wait(timeout=3.0), 0)
                    self.assertFalse(os.path.exists(sock))

    def test_concurrent_serve_bind_lock_leaves_single_healthy_daemon(self):
        sock = self.track_sock(self.t / "concurrent-spot.sock")
        env = {**self.env, "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": sock, "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "10"}
        procs = [
            self.track_proc(subprocess.Popen(
                [sys.executable, "-B", str(SPOT), "serve"],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))
            for _ in range(4)
        ]
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if os.path.exists(sock):
                try:
                    if _sock_call(sock, {"op": "ping"}, timeout=1.0).get("ok"):
                        break
                except OSError:
                    pass
            time.sleep(0.01)
        # 3 losers exit 0 as soon as they have started and seen the lock; 1 winner serves the socket with 0600 perms.
        deadline = time.monotonic() + 10.0
        while sum(p.poll() is None for p in procs) > 1 and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.25)
        alive = [p for p in procs if p.poll() is None]
        self.assertEqual(len(alive), 1, f"expected 1 winning serve(), got {len(alive)}")
        self.assertEqual(os.stat(sock).st_mode & 0o777, 0o600)
        # Concurrent queries against the winner all succeed.
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: _sock_call(sock, {"op": "search", "query": " "}), range(12)))
        self.assertTrue(all(r.get("ok") for r in results))
        self.assertTrue(_sock_call(sock, {"op": "stop"})["ok"])
        for p in procs:
            self.assertEqual(p.wait(timeout=3.0), 0)

    def test_so_peercred_rejects_foreign_uid(self):
        spot_mod = _load("spot_peercred_ai2w5", SPOT)
        shot_mod = _load("shot_peercred_ai2w5", SHOT)
        foreign_uid = os.getuid() + 1

        class FakeSock:
            def __init__(self, uid: int):
                self._uid = uid

            def getsockopt(self, _lvl, _opt, _len):
                return struct.pack("3i", os.getpid(), self._uid, 0)

        for mod in (spot_mod, shot_mod):
            self.assertTrue(mod._unix_peer_ok(FakeSock(os.getuid())))
            self.assertFalse(mod._unix_peer_ok(FakeSock(foreign_uid)))


class HeadlessQsZeroForkAndStreamingTest(unittest.TestCase):
    """Real Quickshell headless-sway tests for AI2-PERF-001 (0 forks/keystroke), AI2-PERF-003 (0/s spResults rebuilds),
    and AI2-BUG-018 (semProc CLI fallback + crash guard)."""

    def _run_qs(self, setup_fn, shell_body: str, wait_marker: str = "DONE:", timeout_s: float = 15.0) -> str:
        qs = _find_qs()
        self.assertIsNotNone(qs, "qs not installed")
        self.assertIsNotNone(shutil.which("sway"), "sway not installed")
        td = pathlib.Path(tempfile.mkdtemp(prefix="msh-ai2w5-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "h"
        cfg = td / "c"
        run_dir = td / "r"
        assets = td / "assets"
        for d in (home / ".cache", home / ".local/state", cfg, assets):
            d.mkdir(parents=True)
        run_dir.mkdir(mode=0o700)

        shutil.copy2(SPOT_CONTENT, td / "SpotlightContent.qml")
        shutil.copy2(ROOT / "MacShell" / "ShellAiFastPath.js", td / "ShellAiFastPath.js")
        shutil.copy2(ROOT / "MacShell" / "SearchCore.js", td / "SearchCore.js")
        shutil.copytree(ROOT / "MacShell" / "shared", td / "shared")
        setup_fn(td, assets)
        (td / "shell.qml").write_text(shell_body, encoding="utf-8")
        sway_cfg = td / "sway.conf"
        sway_cfg.write_text("output HEADLESS-1 mode 640x480\n", encoding="utf-8")

        base_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(cfg),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(home / ".local/state"),
            "XDG_RUNTIME_DIR": str(run_dir),
            "LANG": "C.UTF-8",
        }
        sway_env = {**base_env, "WLR_BACKENDS": "headless", "WLR_RENDERER": "pixman",
                    "WLR_LIBINPUT_NO_DEVICES": "1", "SWAYSOCK": str(run_dir / "sway.sock")}
        sway = subprocess.Popen(
            ["sway", "-c", str(sway_cfg)],
            env=sway_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )

        def _stop(p: subprocess.Popen) -> None:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    return
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    p.wait(timeout=3)

        self.addCleanup(_stop, sway)
        deadline = time.monotonic() + 8.0
        way = None
        while time.monotonic() < deadline:
            cands = [c for c in sorted(run_dir.glob("wayland-*")) if not c.name.endswith(".lock")]
            if cands:
                way = cands[0].name
                break
            time.sleep(0.05)
        self.assertIsNotNone(way, "headless sway did not create a wayland socket")

        proc = subprocess.Popen(
            [qs, "-p", str(td)],
            env={**base_env, "WAYLAND_DISPLAY": way},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
        )
        self.addCleanup(_stop, proc)
        out_lines = []
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    break
                time.sleep(0.02)
                continue
            out_lines.append(line)
            if wait_marker in line:
                break
        _stop(proc)
        if proc.stdout is not None:
            proc.stdout.close()
        return "".join(out_lines)

    def test_spotlight_content_zero_fork_across_five_keystrokes_and_semantic_fallback(self):
        prov_spawns = []
        sem_spawns = []

        def setup(td: pathlib.Path, assets: pathlib.Path):
            prov_log = td / "prov.log"
            prov_spawns.append(prov_log)
            (assets / "spotlight-providers.py").write_text(
                "import json, pathlib, sys\n"
                f"pathlib.Path({str(prov_log)!r}).open('a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                "sys.stdout.write('{\"type\":\"ready\"}\\n')\n"
                "sys.stdout.flush()\n"
                "for line in sys.stdin:\n"
                "    req = json.loads(line)\n"
                "    q = req.get('query', '')\n"
                "    res = [{'kind':'bookmark','title':'Hit ' + q,'sub':'ex.com','score':100,'action':{'type':'url','url':'https://ex.com'}}]\n"
                "    sys.stdout.write(json.dumps({'id': req.get('id', 0), 'ok': True, 'result': res}) + '\\n')\n"
                "    sys.stdout.flush()\n",
                encoding="utf-8",
            )
            sem_log = td / "sem.log"
            sem_spawns.append(sem_log)
            # Simulate pre-Wave-1 semantic-search.py: `client` exits 2, `search` returns JSON array!
            (assets / "semantic-search.py").write_text(
                "import json, pathlib, sys\n"
                f"pathlib.Path({str(sem_log)!r}).open('a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                "if len(sys.argv) >= 2 and sys.argv[1] == 'client':\n"
                "    sys.exit(2)\n"
                "q = sys.argv[2] if len(sys.argv) >= 3 else ''\n"
                "sys.stdout.write(json.dumps([{'kind':'file','title':'Sem ' + q,'sub':'note','path':'/tmp/a.md'}]))\n",
                encoding="utf-8",
            )

        shell_body = (
            "import QtQuick\nimport Quickshell\n"
            "ShellRoot {\n"
            "  SpotlightContent { id: sc }\n"
            "  property var seq: ['or', 'orc', 'orch', 'orchi', 'orchid']\n"
            "  property int step: 0\n"
            "  Timer {\n"
            "    interval: 80; running: true; repeat: true\n"
            "    onTriggered: {\n"
            "      if (step < seq.length) { sc.request(seq[step]); step++; }\n"
            "      else if (step === seq.length) { sc.requestSemantic('vulkan shader cache'); step++; }\n"
            "      else if (step >= seq.length + 5) {\n"
            "        console.log('DONE:' + JSON.stringify({rf: sc.resultsFor, rows: sc.rows.length, semUseClient: sc.semUseClient, semRf: sc.semResultsFor, semRows: sc.semRows.length}));\n"
            "        sc.onPanelClosed();\n"
            "        Qt.quit();\n"
            "      } else { step++; }\n"
            "    }\n"
            "  }\n"
            "}\n"
        )
        out = self._run_qs(setup, shell_body)
        m = re.search(r"DONE:(\{.*\})", out)
        self.assertIsNotNone(m, out)
        data = json.loads(m.group(1))
        self.assertEqual(data["rf"], "orchid", out)
        self.assertEqual(data["rows"], 1, out)
        # 5 keystrokes -> EXACTLY 1 python process spawn!
        self.assertEqual(len(prov_spawns[0].read_text(encoding="utf-8").splitlines()), 1, out)
        # Semantic client exited 2 -> cleanly fell back to CLI search and got results!
        self.assertFalse(data["semUseClient"], out)
        self.assertEqual(data["semRf"], "vulkan shader cache", out)
        self.assertEqual(data["semRows"], 1, out)

    def test_streaming_coalescing_zero_askitems_rebuilds_during_200_tokens(self):
        def setup(_td: pathlib.Path, assets: pathlib.Path):
            (assets / "shell-ai.py").write_text(
                "import json, sys, time\n"
                "sys.stdout.write('{\"type\":\"ready\"}\\n')\n"
                "sys.stdout.flush()\n"
                "for line in sys.stdin:\n"
                "    req = json.loads(line)\n"
                "    if req.get('op') == 'ask':\n"
                "        rid = req.get('id', 0)\n"
                "        parts = [f't{i} ' for i in range(200)]\n"
                "        for p in parts:\n"
                "            sys.stdout.write(json.dumps({'type':'delta','id':rid,'delta':p}) + '\\n')\n"
                "            sys.stdout.flush()\n"
                "        sys.stdout.write(json.dumps({'type':'done','id':rid,'ok':True,'answer':''.join(parts)}) + '\\n')\n"
                "        sys.stdout.flush()\n",
                encoding="utf-8",
            )

        shell_body = (
            "import QtQuick\nimport Quickshell\n"
            "ShellRoot {\n"
            "  SpotlightContent { id: sc; aiEnabled: true }\n"
            "  property int askItemEvals: 0\n"
            "  property int bodyUpdates: 0\n"
            "  readonly property var cardItems: { askItemEvals++; return sc.askItems('? test'); }\n"
            "  Connections {\n"
            "    target: sc\n"
            "    function onStreamBodyTextChanged() { if (sc.streamBodyText.length > 0) bodyUpdates++; }\n"
            "  }\n"
            "  Timer {\n"
            "    interval: 50; running: true; repeat: false\n"
            "    onTriggered: { askItemEvals = 0; bodyUpdates = 0; sc.ask('test', ''); waitDone.start(); }\n"
            "  }\n"
            "  Timer {\n"
            "    id: waitDone; interval: 40; running: false; repeat: true\n"
            "    onTriggered: {\n"
            "      if (!sc.asking && sc.reply !== null) {\n"
            "        console.log('DONE:' + JSON.stringify({evals: askItemEvals, bodyUpdates: bodyUpdates, len: sc.reply.answer.length, ok: sc.reply.ok}));\n"
            "        Qt.quit();\n"
            "      }\n"
            "    }\n"
            "  }\n"
            "}\n"
        )
        out = self._run_qs(setup, shell_body)
        m = re.search(r"DONE:(\{.*\})", out)
        self.assertIsNotNone(m, out)
        data = json.loads(m.group(1))
        self.assertTrue(data["ok"], out)
        self.assertEqual(data["len"], sum(len(f"t{i} ") for i in range(200)), out)
        # 200 streaming tokens must NEVER cause 200 askItems/spResults rebuilds (only ~3-5 state transitions)!
        self.assertLessEqual(data["evals"], 8, f"spResults/askItems rebuilt too often during streaming: {data}")
        # Coalescing collapses 200 burst deltas into far fewer streamBodyText updates!
        self.assertLess(data["bodyUpdates"], 20, f"expected coalesced body updates, got {data}")


if __name__ == "__main__":
    unittest.main()
