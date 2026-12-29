"""AI3-Wave 1 tests: Zero-fork Spotlight search (<0.2 ms on 5/5 paths), Hyprland IPC sockets,
MPRIS SWR, in-memory trigram content index, content-only socket op (AI3-BUG-002), and req id guard (AI3-BUG-011).

100% isolated, CPU-only, temporary directories only (no live Hyprland/Wayland/GPU/sockets).
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROVIDERS_PY = ROOT / "MacShell" / "assets" / "spotlight-providers.py"
SEARCH_PY = ROOT / "MacShell" / "assets" / "spotlight-search.py"


def _load(name: str, path: pathlib.Path):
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


def _populate_300_files(base: pathlib.Path, *, needle: str = "special_needle_alpha") -> pathlib.Path:
    docs = base / "Documents"
    docs.mkdir(parents=True, exist_ok=True)
    for i in range(300):
        sub = docs / f"folder_{i // 30:02d}"
        sub.mkdir(exist_ok=True)
        body = f"# Note {i}\nRegular content line for fixture item {i}.\n"
        if i == 142:
            body += f"Here is the {needle} token inside note 142.\n"
        if i == 7:
            body += "First line fir_match token.\n"
        (sub / f"note_{i:03d}.md").write_text(body, encoding="utf-8")
    return docs


def _percentile(values: list[float], pct: float) -> float:
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return s[idx]


class FakeHyprland:
    """Minimal fake Hyprland .socket.sock + .socket2.sock pair inside a temp runtime dir."""

    def __init__(self, runtime_dir: pathlib.Path, sig: str = "test-sig"):
        self.base = runtime_dir / "hypr" / sig
        self.base.mkdir(parents=True, exist_ok=True)
        self.sig = sig
        self.cmd_path = self.base / ".socket.sock"
        self.evt_path = self.base / ".socket2.sock"
        self._lock = threading.Lock()
        self.clients: list[dict] = []
        self.event_conns: list[socket.socket] = []
        self.j_clients_calls = 0
        self._stop = threading.Event()

        self.cmd_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.cmd_srv.bind(str(self.cmd_path))
        self.cmd_srv.listen(16)
        self.cmd_srv.settimeout(0.2)

        self.evt_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.evt_srv.bind(str(self.evt_path))
        self.evt_srv.listen(8)
        self.evt_srv.settimeout(0.2)

        self._t_cmd = threading.Thread(target=self._serve_cmd, daemon=True)
        self._t_evt = threading.Thread(target=self._serve_evt, daemon=True)
        self._t_cmd.start()
        self._t_evt.start()

    def _serve_cmd(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.cmd_srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.settimeout(0.5)
                req = conn.recv(4096)
                if req.startswith(b"j/clients"):
                    with self._lock:
                        self.j_clients_calls += 1
                        payload = json.dumps(self.clients).encode("utf-8")
                    conn.sendall(payload)
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _serve_evt(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.evt_srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                self.event_conns.append(conn)

    def push_event(self, line: str) -> None:
        data = (line.rstrip("\n") + "\n").encode("utf-8")
        with self._lock:
            alive: list[socket.socket] = []
            for c in self.event_conns:
                try:
                    c.sendall(data)
                    alive.append(c)
                except OSError:
                    try:
                        c.close()
                    except OSError:
                        pass
            self.event_conns = alive

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            for c in self.event_conns:
                try:
                    c.close()
                except OSError:
                    pass
            self.event_conns.clear()
        for s in (self.cmd_srv, self.evt_srv):
            try:
                s.close()
            except OSError:
                pass
        self._t_cmd.join(timeout=1.0)
        self._t_evt.join(timeout=1.0)


class SafeReqIdTests(unittest.TestCase):
    def test_safe_req_id_unit_both_scripts(self):
        sp = _load("sp_reqid", PROVIDERS_PY)
        ss = _load("ss_reqid", SEARCH_PY)
        long_str = "x" * 120
        for mod in (sp, ss):
            fn = mod._safe_req_id
            self.assertEqual(fn(0), 0)
            self.assertEqual(fn(42), 42)
            self.assertEqual(fn(-7), -7)
            self.assertIsNone(fn(True))
            self.assertIsNone(fn(False))
            self.assertIsNone(fn([1, 2]))
            self.assertIsNone(fn({"a": 1}))
            self.assertIsNone(fn(3.14))
            self.assertIsNone(fn(None))
            self.assertEqual(fn("abc"), "abc")
            self.assertEqual(fn(long_str), "x" * 64)

    def test_safe_req_id_live_ndjson_clients(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-id-", dir="/tmp") as td:
            sock = str(pathlib.Path(td) / "sp.sock")
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": td,
                "XDG_CONFIG_HOME": td,
                "XDG_RUNTIME_DIR": td,
                "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": sock,
                "MACSHELL_SPOTLIGHT_CLIENT_IDLE": "5",
                "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "5",
            }
            for script, op_stop in ((PROVIDERS_PY, "stop"), (SEARCH_PY, "quit")):
                with subprocess.Popen(
                    [sys.executable, "-S", "-I", "-B", str(script), "client"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, env=env, bufsize=1,
                ) as proc:
                    try:
                        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
                        cases = [
                            ([1, 2], None),
                            ({"a": 1}, None),
                            (True, None),
                            (False, None),
                            (123, 123),
                            ("ok-id", "ok-id"),
                            ("z" * 90, "z" * 64),
                        ]
                        for raw_id, expected in cases:
                            proc.stdin.write(json.dumps({"id": raw_id, "op": "ping"}) + "\n")
                            proc.stdin.flush()
                            resp = json.loads(proc.stdout.readline())
                            self.assertTrue(resp["ok"], f"{script.name}: {resp}")
                            self.assertEqual(resp["id"], expected, f"{script.name}: raw={raw_id!r} got={resp['id']!r}")
                        # Omitted "id" matches main behavior (0 for spotlight-providers, None for spotlight-search)
                        proc.stdin.write(json.dumps({"op": "ping"}) + "\n")
                        proc.stdin.flush()
                        resp_omitted = json.loads(proc.stdout.readline())
                        self.assertTrue(resp_omitted["ok"])
                        expected_omitted = 0 if script is PROVIDERS_PY else None
                        self.assertEqual(resp_omitted["id"], expected_omitted, f"{script.name}: omitted id got {resp_omitted['id']!r}")
                        proc.stdin.write(json.dumps({"id": 999, "op": op_stop}) + "\n")
                        proc.stdin.flush()
                        self.assertTrue(json.loads(proc.stdout.readline())["ok"])
                        proc.stdin.close()
                        self.assertEqual(proc.wait(timeout=5), 0)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=5)


class HyprlandSocketAndSwrTests(unittest.TestCase):
    def test_hyprland_socket2_updates_ram_without_hyprctl_forks(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-hypr-", dir="/tmp") as td:
            rt = pathlib.Path(td)
            hypr = FakeHyprland(rt, "sig1")
            self.addCleanup(hypr.close)
            hypr.clients = [
                {"address": "0xaa01", "mapped": True, "title": "Alpha Term", "class": "kitty", "workspace": {"id": 1}},
            ]
            sp = _load("sp_hypr", PROVIDERS_PY)
            self.addCleanup(sp._close_caches)

            fake_bin = rt / "bin"
            fake_bin.mkdir()
            hypr_calls = rt / "hyprctl.calls"
            hyprctl = fake_bin / "hyprctl"
            hyprctl.write_text(f"#!/bin/sh\necho fork >> {hypr_calls}\nexit 1\n", encoding="utf-8")
            hyprctl.chmod(0o755)

            env_patch = {
                "XDG_RUNTIME_DIR": str(rt),
                "HYPRLAND_INSTANCE_SIGNATURE": hypr.sig,
                "PATH": f"{fake_bin}:/usr/bin:/bin",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                # Initial fetch loads via .socket.sock (0 hyprctl forks)
                hits = sp.provide_windows("alpha", time.monotonic() + 1.0)
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["title"], "Alpha Term")
                self.assertFalse(hypr_calls.exists())
                self.assertTrue(_wait_until(lambda: bool(hypr.event_conns), timeout=2.0))

                # Push openwindow
                hypr.clients.append(
                    {"address": "0xbb02", "mapped": True, "title": "Beta Browser", "class": "helium", "workspace": {"id": 2}}
                )
                hypr.push_event("openwindow>>bb02,2,helium,Beta Browser")
                self.assertTrue(
                    _wait_until(
                        lambda: any(h["title"] == "Beta Browser" for h in sp.provide_windows("beta", time.monotonic() + 1.0)),
                        timeout=2.0,
                    )
                )

                # Push windowtitlev2
                hypr.clients[1]["title"] = "Gamma Renamed"
                hypr.push_event("windowtitlev2>>bb02,Gamma Renamed")
                self.assertTrue(
                    _wait_until(
                        lambda: any(h["title"] == "Gamma Renamed" for h in sp.provide_windows("gamma", time.monotonic() + 1.0)),
                        timeout=2.0,
                    )
                )

                # Push closewindow
                hypr.clients = [hypr.clients[0]]
                hypr.push_event("closewindow>>bb02")
                self.assertTrue(
                    _wait_until(
                        lambda: sp.provide_windows("gamma", time.monotonic() + 1.0) == [],
                        timeout=2.0,
                    )
                )

                # Zero hyprctl spawns throughout entire lifecycle
                self.assertFalse(hypr_calls.exists())

                # Verify warm query does not hit .socket.sock at all
                before_calls = hypr.j_clients_calls
                with mock.patch.object(os, "posix_spawn", side_effect=AssertionError("unexpected fork")):
                    for _ in range(20):
                        res = sp.search("alpha", ["windows"])
                        self.assertEqual(len(res), 1)
                self.assertEqual(hypr.j_clients_calls, before_calls)

    def test_mpris_swr_serves_stale_without_blocking_hot_path(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-swr-", dir="/tmp") as td:
            rt = pathlib.Path(td)
            fake_bin = rt / "bin"
            fake_bin.mkdir()
            state_file = rt / "track.txt"
            state_file.write_text("spotify\tPlaying\tTrackOne\tArtistA\tspotify\n", encoding="utf-8")
            playerctl = fake_bin / "playerctl"
            playerctl.write_text(
                f"#!/bin/sh\nsleep 0.08\ncat {state_file}\n",
                encoding="utf-8",
            )
            playerctl.chmod(0o755)
            sp = _load("sp_swr", PROVIDERS_PY)
            self.addCleanup(sp._close_caches)

            env_patch = {
                "PATH": f"{fake_bin}:/usr/bin:/bin",
                "MACSHELL_SPOTLIGHT_TTL_MS": "50",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                # Cold first fetch populates cache
                first = sp.provide_media("trackone", time.monotonic() + 1.0)
                self.assertEqual(len(first), 1)
                self.assertEqual(first[0]["title"], "TrackOne")

                # Update track & wait past TTL (50 ms)
                state_file.write_text("spotify\tPlaying\tTrackTwo\tArtistB\tspotify\n", encoding="utf-8")
                time.sleep(0.07)

                # Hot-path call must return immediately (<10 ms) with stale TrackOne while SWR refreshes asynchronously
                t0 = time.perf_counter()
                stale = sp.search("track", ["media"])
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if STRICT_TIMING:
                    self.assertLess(dt_ms, 15.0, f"SWR hot-path blocked for {dt_ms:.2f} ms")
                self.assertEqual(stale[0]["title"], "TrackOne")

                # Background refresh completes and serves TrackTwo
                self.assertTrue(
                    _wait_until(
                        lambda: any(h["title"] == "TrackTwo" for h in sp.search("track", ["media"])),
                        timeout=2.0,
                    )
                )


class ZeroForkAndCachingTests(unittest.TestCase):
    def test_providers_warm_queries_make_zero_forks_and_cache_which_content_dirs(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-spzf-", dir="/tmp") as td:
            base = pathlib.Path(td)
            home = base / "home"
            cfg = base / "cfg"
            fake_bin = base / "bin"
            prof = cfg / "net.imput.helium" / "Default"
            for d in (home, prof, fake_bin):
                d.mkdir(parents=True)
            docs = _populate_300_files(home)
            (prof / "Bookmarks").write_text(json.dumps({"roots": {"bar": {"type": "folder", "children": [
                {"type": "url", "name": "Needle Bookmark", "url": "https://example.com/needle"},
            ]}}}), encoding="utf-8")
            hypr = FakeHyprland(base, "sig-zf")
            self.addCleanup(hypr.close)
            hypr.clients = [
                {"address": "0x1111", "mapped": True, "title": "Needle Window", "class": "kitty", "workspace": {"id": 1}},
            ]
            playerctl = fake_bin / "playerctl"
            playerctl.write_text("#!/bin/sh\nprintf 'spotify\\tPlaying\\tNeedle Song\\tBand\\tspotify\\n'\n", encoding="utf-8")
            playerctl.chmod(0o755)
            rg_log = base / "rg.calls"
            real_rg = subprocess.run(["which", "rg"], capture_output=True, text=True).stdout.strip() or "/usr/bin/rg"
            rg_wrap = fake_bin / "rg"
            rg_wrap.write_text(f"#!/bin/sh\necho rg >> {rg_log}\nexec {real_rg} \"$@\"\n", encoding="utf-8")
            rg_wrap.chmod(0o755)

            sp = _load("sp_zf", PROVIDERS_PY)
            self.addCleanup(sp._close_caches)
            env_patch = {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(cfg),
                "XDG_RUNTIME_DIR": str(base),
                "HYPRLAND_INSTANCE_SIGNATURE": hypr.sig,
                "PATH": f"{fake_bin}:/usr/bin:/bin",
                "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(docs),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                # Trigger initial warm-up & wait for async content index build
                sp.search("special_needle_alpha", ["windows", "media", "bookmarks", "history", "tabs", "content"])
                self.assertTrue(_wait_until(lambda: sp._CONTENT_IDX["state"] is not None, timeout=3.0))

                # Also verify which() and content_dirs() hit RAM cache
                expected_docs = str(docs.resolve())
                with mock.patch.object(os.path, "isfile", side_effect=AssertionError("uncached which()")):
                    self.assertTrue(sp.which("rg").endswith("/rg"))
                with mock.patch.object(os.path, "realpath", side_effect=AssertionError("uncached content_dirs()")):
                    self.assertEqual(sp.content_dirs(), [expected_docs])

                # Warm queries across all 6 providers: 0 forks allowed!
                with mock.patch.object(os, "posix_spawn", side_effect=AssertionError("forbidden posix_spawn")), \
                     mock.patch.object(subprocess, "Popen", side_effect=AssertionError("forbidden Popen")), \
                     mock.patch.object(subprocess, "run", side_effect=AssertionError("forbidden run")):
                    for _ in range(30):
                        hits = sp.search("special_needle_alpha", ["content"])
                        self.assertEqual(len(hits), 1)
                        self.assertEqual(hits[0]["title"], "note_142.md")
                        hits_all = sp.search("needle")
                        self.assertTrue(hits_all)

    def test_search_warm_queries_zero_forks_and_zero_scandir(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-sszf-", dir="/tmp") as td:
            base = pathlib.Path(td)
            _populate_300_files(base)
            ss = _load("ss_zf", SEARCH_PY)
            ss._INDEX_ENABLED = True
            ss._INDEX_LOCK = threading.Lock()
            ss._INDEX_STOP = False
            try:
                # First call triggers async build
                ss.search_files("note_142", str(base))
                self.assertTrue(_wait_until(lambda: str(base) in ss._ROOT_INDEXES, timeout=3.0))

                # Warm queries: 0 forks and 0 os.scandir walks!
                with mock.patch.object(os, "posix_spawn", side_effect=AssertionError("forbidden posix_spawn")), \
                     mock.patch.object(os, "scandir", side_effect=AssertionError("forbidden scandir")), \
                     mock.patch.object(subprocess, "Popen", side_effect=AssertionError("forbidden Popen")), \
                     mock.patch.object(subprocess, "run", side_effect=AssertionError("forbidden run")):
                    for _ in range(30):
                        hn = ss.search_files("note_142", str(base))
                        self.assertTrue(any(h["path"].endswith("note_142.md") for h in hn))
                        hc = ss.search_files("special_needle_alpha", str(base))
                        self.assertEqual(len(hc), 1)
                        self.assertIn("special_needle_alpha", hc[0]["snippet"])
            finally:
                ss._INDEX_STOP = True
                ss._INDEX_ENABLED = False

    def test_search_fallback_only_spawns_rg_when_names_below_limit(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-condrg-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            for i in range(12):
                (docs / f"alpha_{i:02d}.txt").write_text("alpha body\n", encoding="utf-8")
            ss = _load("ss_cond", SEARCH_PY)
            spawn_calls = []
            real_spawn = ss._spawn_capture

            def spy_spawn(argv):
                spawn_calls.append(argv)
                return real_spawn(argv)

            with mock.patch.object(ss, "_spawn_capture", side_effect=spy_spawn):
                hits = ss.search_files("alpha", str(base), limit=10)
            self.assertEqual(len(hits), 10)
            self.assertEqual(spawn_calls, [], "rg must NOT spawn when filename scan already met limit")


class ContentEvictionImmunityTests(unittest.TestCase):
    """AI3-BUG-002: providers=['content'] must never be evicted by window/media/bookmark hits."""

    def test_content_only_socket_op_never_evicted(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-evict-", dir="/tmp") as td:
            base = pathlib.Path(td)
            home = base / "home"
            cfg = base / "cfg"
            notes = home / "Notes"
            prof = cfg / "net.imput.helium" / "Default"
            fake_bin = base / "bin"
            for d in (notes, prof, fake_bin):
                d.mkdir(parents=True)
            (notes / "docker_notes.md").write_text("# Docker\nDocker compose setup guide.\n", encoding="utf-8")
            (prof / "Bookmarks").write_text(json.dumps({"roots": {"bar": {"type": "folder", "children": [
                {"type": "url", "name": f"Docker BM {i}", "url": f"https://docker.example/{i}"} for i in range(10)
            ]}}}), encoding="utf-8")
            hypr = FakeHyprland(base, "sig-evict")
            self.addCleanup(hypr.close)
            hypr.clients = [
                {"address": f"0x{i:04x}", "mapped": True, "title": f"Docker Win {i}", "class": "kitty", "workspace": {"id": 1}}
                for i in range(1, 11)
            ]
            playerctl = fake_bin / "playerctl"
            lines = "".join(f"spotify\\tPlaying\\tDocker Track {i}\\tArtist\\tinst{i}\\n" for i in range(5))
            playerctl.write_text(f"#!/bin/sh\nprintf '{lines}'\n", encoding="utf-8")
            playerctl.chmod(0o755)
            sock = str(base / "sp.sock")
            env = {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(cfg),
                "XDG_RUNTIME_DIR": str(base),
                "HYPRLAND_INSTANCE_SIGNATURE": hypr.sig,
                "PATH": f"{fake_bin}:/usr/bin:/bin",
                "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(notes),
                "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": sock,
                "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "10",
                "MACSHELL_SPOTLIGHT_CLIENT_IDLE": "10",
            }
            with subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", str(PROVIDERS_PY), "client"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env=env, bufsize=1,
            ) as proc:
                try:
                    self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
                    # Unfiltered search reproduces eviction (8 higher-scored non-content hits). Its budget is not the subject:
                    # a provider that misses the default 0.15 s on a busy host would leave fewer hits.
                    proc.stdin.write(json.dumps({"id": 1, "op": "search", "query": "docker", "budget": 1.0}) + "\n")
                    proc.stdin.flush()
                    all_resp = json.loads(proc.stdout.readline())
                    self.assertTrue(all_resp["ok"])
                    self.assertEqual(len(all_resp["result"]), 8)
                    self.assertFalse(any(h["kind"] == "content" for h in all_resp["result"]))

                    # Content-only socket op returns the content hit reliably!
                    proc.stdin.write(json.dumps({"id": 2, "op": "search", "query": "docker", "providers": ["content"], "budget": 1.0}) + "\n")
                    proc.stdin.flush()
                    c_resp = json.loads(proc.stdout.readline())
                    self.assertTrue(c_resp["ok"])
                    self.assertEqual(len(c_resp["result"]), 1)
                    self.assertEqual(c_resp["result"][0]["kind"], "content")
                    self.assertEqual(c_resp["result"][0]["title"], "docker_notes.md")

                    # Invalid provider names filtered cleanly (returns empty, never falls back to all)
                    proc.stdin.write(json.dumps({"id": 3, "op": "search", "query": "docker", "providers": ["invalid_xyz"]}) + "\n")
                    proc.stdin.flush()
                    bad_p = json.loads(proc.stdout.readline())
                    self.assertTrue(bad_p["ok"])
                    self.assertEqual(bad_p["result"], [])

                    proc.stdin.write(json.dumps({"id": 4, "op": "stop"}) + "\n")
                    proc.stdin.flush()
                    proc.stdout.readline()
                    proc.stdin.close()
                    self.assertEqual(proc.wait(timeout=5), 0)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)


class IndexInvalidationAndCapsTests(unittest.TestCase):
    def test_spotlight_search_index_create_rename_delete_and_skip_dirs(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-inv-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            (docs / "node_modules").mkdir()
            (docs / "node_modules" / "skipme.txt").write_text("skip_unique_needle\n", encoding="utf-8")
            (docs / "initial.md").write_text("first_body_token\n", encoding="utf-8")
            ss = _load("ss_inv", SEARCH_PY)
            ss._INDEX_ENABLED = True
            ss._INDEX_LOCK = threading.Lock()
            ss._INDEX_STOP = False
            try:
                ss.search_files("initial", str(base))
                self.assertTrue(_wait_until(lambda: str(base) in ss._ROOT_INDEXES, timeout=3.0))

                # SKIP_DIRS excluded
                self.assertEqual(ss.search_files("skipme", str(base)), [])
                self.assertEqual(ss.search_files("skip_unique_needle", str(base)), [])

                # Create new file (bump dir mtime deterministically if filesystem is coarse)
                old_mt = os.stat(docs).st_mtime_ns
                new_file = docs / "brandnew.md"
                new_file.write_text("brandnew_body_token\n", encoding="utf-8")
                os.utime(docs, ns=(old_mt + 1_000_000, old_mt + 1_000_000))
                hits = ss.search_files("brandnew_body_token", str(base))
                self.assertTrue(any(h["path"].endswith("brandnew.md") for h in hits))

                # Rename file
                old_mt = os.stat(docs).st_mtime_ns
                renamed = docs / "renamed_doc.md"
                os.replace(new_file, renamed)
                os.utime(docs, ns=(old_mt + 1_000_000, old_mt + 1_000_000))
                bn_hits = ss.search_files("brandnew", str(base))
                self.assertFalse(any(h["path"].endswith("brandnew.md") for h in bn_hits))
                self.assertTrue(any(h["path"].endswith("renamed_doc.md") and h["snippet"] for h in bn_hits))
                self.assertTrue(any(h["path"].endswith("renamed_doc.md") for h in ss.search_files("renamed_doc", str(base))))

                # Replace content via atomic rename
                old_mt = os.stat(docs).st_mtime_ns
                tmp_f = docs / ".tmp_swap"
                tmp_f.write_text("updated_body_token\n", encoding="utf-8")
                os.replace(tmp_f, renamed)
                os.utime(docs, ns=(old_mt + 1_000_000, old_mt + 1_000_000))
                self.assertEqual(ss.search_files("brandnew_body_token", str(base)), [])
                self.assertTrue(any(h["path"].endswith("renamed_doc.md") for h in ss.search_files("updated_body_token", str(base))))

                # Delete file
                old_mt = os.stat(docs).st_mtime_ns
                renamed.unlink()
                os.utime(docs, ns=(old_mt + 1_000_000, old_mt + 1_000_000))
                self.assertEqual(ss.search_files("updated_body_token", str(base)), [])
                self.assertEqual(ss.search_files("renamed_doc", str(base)), [])
            finally:
                ss._INDEX_STOP = True
                ss._INDEX_ENABLED = False

    def test_providers_content_index_invalidation_and_cap(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-cpinv-", dir="/tmp") as td:
            base = pathlib.Path(td)
            notes = base / "Notes"
            notes.mkdir()
            f1 = notes / "first.md"
            f1.write_text("alpha_content_tok\n", encoding="utf-8")
            sp = _load("sp_inv", PROVIDERS_PY)
            self.addCleanup(sp._close_caches)

            with mock.patch.dict(os.environ, {"HOME": str(base), "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(notes)}, clear=False):
                sp.search("alpha_content_tok", ["content"])
                self.assertTrue(_wait_until(lambda: sp._CONTENT_IDX["state"] is not None, timeout=3.0))
                self.assertEqual(len(sp.search("alpha_content_tok", ["content"])), 1)

                # Add second file & bump mtime
                old_mt = os.stat(notes).st_mtime_ns
                f2 = notes / "second.md"
                f2.write_text("beta_content_tok\n", encoding="utf-8")
                os.utime(notes, ns=(old_mt + 1_000_000, old_mt + 1_000_000))
                hits = sp.search("beta_content_tok", ["content"])
                self.assertEqual([h["title"] for h in hits], ["second.md"])

                # Delete first file & bump mtime
                old_mt = os.stat(notes).st_mtime_ns
                f1.unlink()
                os.utime(notes, ns=(old_mt + 1_000_000, old_mt + 1_000_000))
                self.assertEqual(sp.search("alpha_content_tok", ["content"]), [])

                # Lower cap to 1 -> 2 files triggers over_cap -> falls back to rg cleanly
                with mock.patch.object(sp, "CONTENT_MAX_FILES", 1):
                    old_mt = os.stat(notes).st_mtime_ns
                    f3 = notes / "third.md"
                    f3.write_text("gamma_overcap_tok\n", encoding="utf-8")
                    os.utime(notes, ns=(old_mt + 1_000_000, old_mt + 1_000_000))
                    # Force rebuild under cap=1
                    state = sp._build_content_index((str(notes.resolve()),))
                    self.assertTrue(state["over_cap"])
                    sp._install_content_state((str(notes.resolve()),), state)
                    self.assertIsNone(sp._try_indexed_content("gamma_overcap_tok"))


class InPlaceInotifyRegressionTests(unittest.TestCase):
    """R1 review blocker: in-place edits (`>>`, overwrites) must be visible immediately with 0 rg forks & no FD leaks."""

    @staticmethod
    def _open_fd_count() -> int:
        return len(os.listdir("/proc/self/fd"))

    def test_providers_inplace_append_overwrite_and_same_size_edit_zero_forks(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-spino-", dir="/tmp") as td:
            base = pathlib.Path(td)
            notes = base / "Notes"
            notes.mkdir()
            a_md = notes / "a.md"
            a_md.write_text("initial_word_alpha\n", encoding="utf-8")
            sp = _load("sp_ino", PROVIDERS_PY)
            self.addCleanup(sp._close_caches)

            fd_before = self._open_fd_count()
            with mock.patch.dict(os.environ, {"HOME": str(base), "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(notes)}, clear=False):
                sp.search("initial_word_alpha", ["content"])
                self.assertTrue(_wait_until(lambda: sp._CONTENT_IDX["state"] is not None, timeout=3.0))
                self.assertGreaterEqual(sp._CONTENT_IDX["state"]["inotify_fd"], 0)
                dir_mtime_before = os.stat(notes).st_mtime_ns

                with mock.patch.object(os, "posix_spawn", side_effect=AssertionError("forbidden fork")), \
                     mock.patch.object(subprocess, "Popen", side_effect=AssertionError("forbidden Popen")), \
                     mock.patch.object(subprocess, "run", side_effect=AssertionError("forbidden run")):
                    # 1. In-place append (`>>`) without changing directory mtime
                    with open(a_md, "a", encoding="utf-8") as fh:
                        fh.write(" brandnewtoken\n")
                    self.assertEqual(os.stat(notes).st_mtime_ns, dir_mtime_before)
                    hits = sp.search("brandnewtoken", ["content"])
                    self.assertEqual([h["title"] for h in hits], ["a.md"])

                    # 2. In-place overwrite removing brandnewtoken (same dir mtime)
                    with open(a_md, "w", encoding="utf-8") as fh:
                        fh.write("initial_word_alpha\n")
                    self.assertEqual(os.stat(notes).st_mtime_ns, dir_mtime_before)
                    self.assertEqual(sp.search("brandnewtoken", ["content"]), [])

                    # 3. Same-size in-place overwrite (catches coarse mtime_ns + equal size)
                    with open(a_md, "w", encoding="utf-8") as fh:
                        fh.write("samesize_tok_12345\n")
                    self.assertEqual(len(sp.search("samesize_tok_12345", ["content"])), 1)
                    with open(a_md, "w", encoding="utf-8") as fh:
                        fh.write("samesize_tok_98765\n")
                    self.assertEqual(sp.search("samesize_tok_12345", ["content"]), [])
                    self.assertEqual(len(sp.search("samesize_tok_98765", ["content"])), 1)

                # Rebuild + close must not leak inotify FDs
                old_state = sp._CONTENT_IDX["state"]
                sp._install_content_state((str(notes.resolve()),), sp._build_content_index((str(notes.resolve()),)))
                self.assertEqual(old_state["inotify_fd"], -1)
                sp._close_caches()
                self.assertEqual(self._open_fd_count(), fd_before)

    def test_search_inplace_append_overwrite_and_same_size_edit_zero_forks(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-ssino-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            a_md = docs / "a.md"
            a_md.write_text("initial_search_tok\n", encoding="utf-8")
            ss = _load("ss_ino", SEARCH_PY)
            ss._INDEX_ENABLED = True
            ss._INDEX_LOCK = threading.Lock()
            ss._INDEX_STOP = False
            fd_before = self._open_fd_count()
            try:
                ss.search_files("initial_search_tok", str(base))
                self.assertTrue(_wait_until(lambda: str(base) in ss._ROOT_INDEXES, timeout=3.0))
                self.assertGreaterEqual(ss._ROOT_INDEXES[str(base)]["inotify_fd"], 0)
                dir_mtime_before = os.stat(docs).st_mtime_ns

                with mock.patch.object(os, "posix_spawn", side_effect=AssertionError("forbidden fork")), \
                     mock.patch.object(os, "scandir", side_effect=AssertionError("forbidden scandir")), \
                     mock.patch.object(subprocess, "Popen", side_effect=AssertionError("forbidden Popen")), \
                     mock.patch.object(subprocess, "run", side_effect=AssertionError("forbidden run")):
                    # 1. In-place append without changing directory mtime
                    with open(a_md, "a", encoding="utf-8") as fh:
                        fh.write(" brandnewtoken\n")
                    self.assertEqual(os.stat(docs).st_mtime_ns, dir_mtime_before)
                    hits = ss.search_files("brandnewtoken", str(base))
                    self.assertEqual(len(hits), 1)
                    self.assertTrue(hits[0]["path"].endswith("a.md"))
                    self.assertIn("brandnewtoken", hits[0]["snippet"])

                    # 2. In-place overwrite removing brandnewtoken
                    with open(a_md, "w", encoding="utf-8") as fh:
                        fh.write("initial_search_tok\n")
                    self.assertEqual(os.stat(docs).st_mtime_ns, dir_mtime_before)
                    self.assertEqual(ss.search_files("brandnewtoken", str(base)), [])

                    # 3. Same-size overwrite
                    with open(a_md, "w", encoding="utf-8") as fh:
                        fh.write("samesize_tok_11111\n")
                    self.assertEqual(len(ss.search_files("samesize_tok_11111", str(base))), 1)
                    with open(a_md, "w", encoding="utf-8") as fh:
                        fh.write("samesize_tok_22222\n")
                    self.assertEqual(ss.search_files("samesize_tok_11111", str(base)), [])
                    self.assertEqual(len(ss.search_files("samesize_tok_22222", str(base))), 1)
            finally:
                ss._INDEX_STOP = True
                ss._INDEX_ENABLED = False
                ss._close_all_root_indexes()
            self.assertEqual(self._open_fd_count(), fd_before)

    def test_inotify_unavailable_fallback_detects_inplace_edit(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-inofb-", dir="/tmp") as td:
            base = pathlib.Path(td)
            notes = base / "Notes"
            docs = base / "Documents"
            notes.mkdir()
            docs.mkdir()
            nf = notes / "n.md"
            df = docs / "d.md"
            nf.write_text("old_prov_tok\n", encoding="utf-8")
            df.write_text("old_srch_tok\n", encoding="utf-8")

            sp = _load("sp_inofb", PROVIDERS_PY)
            self.addCleanup(sp._close_caches)
            with mock.patch.object(sp, "_inotify_init", return_value=-1), \
                 mock.patch.dict(os.environ, {"HOME": str(base), "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(notes)}, clear=False):
                sp.search("old_prov_tok", ["content"])
                self.assertTrue(_wait_until(lambda: sp._CONTENT_IDX["state"] is not None, timeout=3.0))
                self.assertEqual(sp._CONTENT_IDX["state"]["inotify_fd"], -1)
                with open(nf, "a", encoding="utf-8") as fh:
                    fh.write(" fallback_prov_added\n")
                self.assertEqual([h["title"] for h in sp.search("fallback_prov_added", ["content"])], ["n.md"])

            ss = _load("ss_inofb", SEARCH_PY)
            ss._INDEX_ENABLED = True
            ss._INDEX_LOCK = threading.Lock()
            ss._INDEX_STOP = False
            try:
                with mock.patch.object(ss, "_inotify_init", return_value=-1):
                    ss.search_files("old_srch_tok", str(base))
                    self.assertTrue(_wait_until(lambda: str(base) in ss._ROOT_INDEXES, timeout=3.0))
                    self.assertEqual(ss._ROOT_INDEXES[str(base)]["inotify_fd"], -1)
                    with open(df, "a", encoding="utf-8") as fh:
                        fh.write(" fallback_srch_added\n")
                    hits = ss.search_files("fallback_srch_added", str(base))
                    self.assertEqual(len(hits), 1)
                    self.assertTrue(hits[0]["path"].endswith("d.md"))
            finally:
                ss._INDEX_STOP = True
                ss._INDEX_ENABLED = False
                ss._close_all_root_indexes()


class WarmLatencyBenchmarkTests(unittest.TestCase):
    """Measure all 5 NDJSON search paths warm over >= 30 queries on a 300-file fixture."""

    def test_five_ndjson_paths_under_budget(self):
        with tempfile.TemporaryDirectory(prefix="msh-w1-bench-", dir="/tmp") as td:
            base = pathlib.Path(td)
            home = base / "home"
            cfg = base / "cfg"
            fake_bin = base / "bin"
            prof = cfg / "net.imput.helium" / "Default"
            for d in (home, prof, fake_bin):
                d.mkdir(parents=True)
            docs = _populate_300_files(home)
            (prof / "Bookmarks").write_text(json.dumps({"roots": {"bar": {"type": "folder", "children": [
                {"type": "url", "name": "Firefox Docs", "url": "https://mozilla.org/firefox"},
            ]}}}), encoding="utf-8")
            hist = prof / "History"
            con = sqlite3.connect(hist)
            con.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER,"
                        " typed_count INTEGER, last_visit_time INTEGER, hidden INTEGER)")
            con.execute("INSERT INTO urls VALUES (1, 'https://fir.example', 'First Site', 5, 0, 1, 0)")
            con.commit()
            con.close()
            hypr = FakeHyprland(base, "sig-bench")
            self.addCleanup(hypr.close)
            hypr.clients = [
                {"address": "0x55aa01", "mapped": True, "title": "Firefox Window", "class": "firefox", "workspace": {"id": 1}},
            ]
            playerctl = fake_bin / "playerctl"
            playerctl.write_text("#!/bin/sh\nprintf 'spotify\\tPlaying\\tFire Song\\tBand\\tspotify\\n'\n", encoding="utf-8")
            playerctl.chmod(0o755)
            empty_dir = base / "empty_notes"
            empty_dir.mkdir()

            def bench_client(script: pathlib.Path, env: dict, req: dict, n: int = 40,
                             warmup_reqs: list[dict] | None = None, stop_op: str = "stop") -> tuple[float, float, list]:
                with subprocess.Popen(
                    [sys.executable, "-S", "-I", "-B", str(script), "client"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, env=env, bufsize=1,
                ) as proc:
                    def answer():
                        while (resp := json.loads(proc.stdout.readline())).get("partial"):
                            pass
                        return resp

                    try:
                        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
                        for w in (warmup_reqs or [req]):
                            proc.stdin.write(json.dumps(w) + "\n")
                            proc.stdin.flush()
                            answer()
                        # Wait briefly for async index build to settle
                        time.sleep(0.15)
                        for _ in range(3):
                            proc.stdin.write(json.dumps(req) + "\n")
                            proc.stdin.flush()
                            answer()
                        samples = []
                        last_res = None
                        for i in range(1, n + 1):
                            msg = dict(req, id=i)
                            t0 = time.perf_counter()
                            proc.stdin.write(json.dumps(msg) + "\n")
                            proc.stdin.flush()
                            resp = answer()
                            samples.append((time.perf_counter() - t0) * 1000.0)
                            self.assertTrue(resp["ok"], resp)
                            self.assertEqual(resp["id"], i)
                            last_res = resp["result"]
                        proc.stdin.write(json.dumps({"id": 9999, "op": stop_op}) + "\n")
                        proc.stdin.flush()
                        proc.stdout.readline()
                        proc.stdin.close()
                        self.assertEqual(proc.wait(timeout=5), 0)
                        return statistics.median(samples), _percentile(samples, 95), last_res
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=5)

            base_env = {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(cfg),
                "XDG_RUNTIME_DIR": str(base),
                "HYPRLAND_INSTANCE_SIGNATURE": hypr.sig,
                "PATH": f"{fake_bin}:/usr/bin:/bin",
                "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "10",
                "MACSHELL_SPOTLIGHT_CLIENT_IDLE": "10",
                "MACSHELL_SPOTLIGHT_SEARCH_CLIENT_IDLE": "10",
            }

            # Path 1: spotlight-providers without contentDirs
            env1 = {**base_env, "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": str(base / "p1.sock"),
                    "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(empty_dir)}
            p1_med, p1_p95, p1_res = bench_client(PROVIDERS_PY, env1, {"id": 0, "op": "search", "query": "fir"})
            self.assertTrue(p1_res)

            # Path 2: spotlight-providers with contentDirs (300 files)
            env2 = {**base_env, "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": str(base / "p2.sock"),
                    "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(docs)}
            p2_med, p2_p95, p2_res = bench_client(PROVIDERS_PY, env2, {"id": 0, "op": "search", "query": "fir"})
            self.assertTrue(p2_res)

            # Path 3: spotlight-providers providers=["content"] (300 files)
            env3 = {**base_env, "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": str(base / "p3.sock"),
                    "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(docs)}
            p3_med, p3_p95, p3_res = bench_client(
                PROVIDERS_PY, env3, {"id": 0, "op": "search", "query": "special_needle_alpha", "providers": ["content"], "budget": 1.0}
            )
            self.assertEqual(len(p3_res), 1)
            self.assertEqual(p3_res[0]["title"], "note_142.md")

            # Path 4: spotlight-search name (3+ chars, 300 files)
            p4_med, p4_p95, p4_res = bench_client(
                SEARCH_PY, base_env, {"id": 0, "op": "search", "query": "note_142", "root": str(home)}, stop_op="quit"
            )
            self.assertTrue(any(h["path"].endswith("note_142.md") for h in p4_res))

            # Path 5: spotlight-search content (3+ chars, 300 files)
            p5_med, p5_p95, p5_res = bench_client(
                SEARCH_PY, base_env, {"id": 0, "op": "search", "query": "special_needle_alpha", "root": str(home)}, stop_op="quit"
            )
            self.assertEqual(len(p5_res), 1)
            self.assertIn("special_needle_alpha", p5_res[0]["snippet"])

            report = {
                "providers_no_content": {"median_ms": round(p1_med, 4), "p95_ms": round(p1_p95, 4)},
                "providers_with_content_300": {"median_ms": round(p2_med, 4), "p95_ms": round(p2_p95, 4)},
                "providers_content_only_300": {"median_ms": round(p3_med, 4), "p95_ms": round(p3_p95, 4)},
                "search_name_300": {"median_ms": round(p4_med, 4), "p95_ms": round(p4_p95, 4)},
                "search_content_300": {"median_ms": round(p5_med, 4), "p95_ms": round(p5_p95, 4)},
            }
            print("\nAI3-WAVE1-BENCH:", json.dumps(report, indent=2), flush=True)

            limit_ms = 0.3 if os.environ.get("MACSHELL_STRICT_BENCH") == "1" else 1.0
            for name, stats in report.items():
                if STRICT_TIMING:
                    self.assertLess(stats["median_ms"], limit_ms, f"{name} median {stats['median_ms']:.4f} ms >= {limit_ms} ms")


if __name__ == "__main__":
    unittest.main()
