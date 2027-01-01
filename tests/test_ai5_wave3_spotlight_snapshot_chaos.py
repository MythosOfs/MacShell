"""AI5-Wave 3 tests: atomic binary Spotlight snapshots (AI5-PERF-003), graceful text cap
(AI5-BUG-011), thin-client lazy stdin wait (AI5-PERF-004) and provider daemon chaos hardening
(AI5-BUG-010). 100% isolated, CPU-only, temporary directories only.
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from strict_timing import STRICT_TIMING
from daemon_ready import wait_ready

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


def _populate_corpus(base: pathlib.Path, *, count: int, text_count: int | None = None,
                     body_words: int = 24) -> None:
    docs = base / "Documents"
    docs.mkdir(parents=True, exist_ok=True)
    if text_count is None:
        text_count = count
    for i in range(count):
        if i < text_count:
            words = " ".join(f"word{j % 37}" for j in range(body_words))
            body = f"# Note {i}\n{words}\n" + (f"unique_token_{i:05d}\n" if i % 17 == 0 else "")
            (docs / f"doc_{i:05d}.md").write_text(body, encoding="utf-8")
        else:
            (docs / f"asset_{i:05d}.bin").write_bytes(b"\x00\x01bin" * 8)


class SnapshotPerfTests(unittest.TestCase):
    def test_4k_warm_snapshot_under_10ms_exact_parity_both_cores(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai5w3-4k-", dir="/tmp") as td:
            base = pathlib.Path(td)
            home = base / "home"
            cache = base / "cache"
            home.mkdir()
            docs = base / "home" / "Documents"
            _populate_corpus(home, count=4000)
            env_patch = {
                "HOME": str(home),
                "XDG_CACHE_HOME": str(cache),
                "XDG_CONFIG_HOME": str(base / "cfg"),
                "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(docs.resolve()),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                ss = _load("ss_ai5w3_4k", SEARCH_PY)
                self.addCleanup(ss._close_all_root_indexes)
                sp = _load("sp_ai5w3_4k", PROVIDERS_PY)
                self.addCleanup(sp._close_caches)

                # spotlight-search: cold build writes atomic snapshot
                t0 = time.perf_counter()
                cold = ss._build_root_index(str(base.resolve()))
                cold_ms = (time.perf_counter() - t0) * 1000.0
                self.assertGreater(len(cold["text_by_path"]), 3900)
                cold_results = ss._search_indexed(cold, "unique_token_00000", "unique_token_00000", 20)
                cold_text_count = len(cold["text_by_path"])
                cold_trigrams = len(cold["trigrams"])
                ss._close_root_inotify(cold)
                snap_dir = cache / "macshell" / "spotlight"
                self.assertTrue(snap_dir.is_dir())
                self.assertEqual(snap_dir.stat().st_mode & 0o777, 0o700)
                snaps = list(snap_dir.glob("search-*.snap"))
                self.assertTrue(snaps)
                self.assertEqual(snaps[0].stat().st_mode & 0o777, 0o600)

                warm_samples = []
                warm_cpu = []
                warm_idx = None
                for _ in range(5):
                    t0 = time.perf_counter()
                    c0 = time.process_time()
                    warm_idx = ss._build_root_index(str(base.resolve()))
                    warm_cpu.append((time.process_time() - c0) * 1000.0)
                    warm_samples.append((time.perf_counter() - t0) * 1000.0)
                    if warm_idx is not None:
                        self.assertGreaterEqual(warm_idx["inotify_fd"], -1)
                    ss._close_root_inotify(warm_idx)
                    warm_idx = None
                warm_med = statistics.median(warm_cpu)
                print(
                    f"\nAI5-WAVE3-SEARCH-4K: cold={cold_ms:.2f}ms warm_cpu={warm_med:.2f}ms "
                    f"warm_wall_min={min(warm_samples):.2f}ms",
                    flush=True,
                )
                if STRICT_TIMING:
                    self.assertLess(min(warm_cpu), 10.0)
                warm_idx = ss._build_root_index(str(base.resolve()))
                self.addCleanup(ss._close_root_inotify, warm_idx)
                self.assertEqual(len(warm_idx["text_by_path"]), cold_text_count)
                self.assertEqual(len(warm_idx["trigrams"]), cold_trigrams)
                warm_results = ss._search_indexed(warm_idx, "unique_token_00000", "unique_token_00000", 20)
                self.assertEqual(warm_results, cold_results)
                self.assertTrue(warm_results)

                # spotlight-providers content index warm snapshot
                t0 = time.perf_counter()
                cold_state = sp._build_content_index((str(docs.resolve()),))
                sp_cold_ms = (time.perf_counter() - t0) * 1000.0
                cold_hits = sp._query_content_index(cold_state, "unique_token_00000")
                cold_files = len(cold_state["path_to_idx"])
                cold_tg = len(cold_state["trigrams"])
                sp._close_content_inotify(cold_state)
                self.assertTrue(list(snap_dir.glob("content-*.snap")))
                p_warm_samples = []
                p_warm_cpu = []
                for _ in range(5):
                    t0 = time.perf_counter()
                    c0 = time.process_time()
                    warm_state = sp._build_content_index((str(docs.resolve()),))
                    p_warm_cpu.append((time.process_time() - c0) * 1000.0)
                    p_warm_samples.append((time.perf_counter() - t0) * 1000.0)
                    sp._close_content_inotify(warm_state)
                p_warm_med = statistics.median(p_warm_cpu)
                print(
                    f"AI5-WAVE3-PROVIDERS-4K: cold={sp_cold_ms:.2f}ms warm_cpu={p_warm_med:.2f}ms "
                    f"warm_wall_min={min(p_warm_samples):.2f}ms",
                    flush=True,
                )
                if STRICT_TIMING:
                    self.assertLess(min(p_warm_cpu), 10.0)
                warm_state = sp._build_content_index((str(docs.resolve()),))
                self.addCleanup(sp._close_content_inotify, warm_state)
                self.assertEqual(len(warm_state["path_to_idx"]), cold_files)
                self.assertEqual(len(warm_state["trigrams"]), cold_tg)
                self.assertEqual(sp._query_content_index(warm_state, "unique_token_00000"), cold_hits)
                self.assertTrue(cold_hits)

    def test_20k_corpus_graceful_text_cap_and_warm_snapshot_under_20ms(self):
        with tempfile.TemporaryDirectory(prefix="w3-", dir="/tmp") as td:
            base = pathlib.Path(td)
            home = base / "home"
            cache = base / "cache"
            home.mkdir()
            _populate_corpus(base, count=20000, text_count=5000, body_words=6)
            env_patch = {
                "HOME": str(home),
                "XDG_CACHE_HOME": str(cache),
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                ss = _load("ss_ai5w3_20k", SEARCH_PY)
                self.addCleanup(ss._close_all_root_indexes)
                idx = ss._build_root_index(str(base.resolve()))
                self.assertTrue(idx["text_capped"])
                self.assertFalse(idx["over_text_cap"])
                live_text = [e for e in idx["text_files"] if e is not None]
                self.assertEqual(len(live_text), 4096)
                self.assertGreater(len(idx["trigrams"]), 1000)
                indexed_path = live_text[0][0]
                doc_id = pathlib.Path(indexed_path).stem.split("_")[1]
                token = f"unique_token_{int(doc_id):05d}" if int(doc_id) % 17 == 0 else live_text[0][4].splitlines()[1].split()[0]
                results = ss._search_indexed(idx, "word0", "word0", 10)
                self.assertTrue(results, "trigram index must remain usable after graceful text cap")
                ss._close_root_inotify(idx)
                samples = []
                cpu_samples = []
                for _ in range(5):
                    t0 = time.perf_counter()
                    c0 = time.process_time()
                    warm = ss._build_root_index(str(base.resolve()))
                    cpu_samples.append((time.process_time() - c0) * 1000.0)
                    samples.append((time.perf_counter() - t0) * 1000.0)
                    self.assertTrue(warm["text_capped"])
                    self.assertEqual(len([e for e in warm["text_files"] if e is not None]), 4096)
                    ss._close_root_inotify(warm)
                med = statistics.median(cpu_samples)
                best = min(cpu_samples)
                print(
                    f"\nAI5-WAVE3-SEARCH-20K: warm_cpu_med={med:.2f}ms warm_cpu_min={best:.2f}ms "
                    f"warm_wall_min={min(samples):.2f}ms token={token}",
                    flush=True,
                )
                if STRICT_TIMING:
                    self.assertLess(best, 20.0)
                warm = ss._build_root_index(str(base.resolve()))
                self.addCleanup(ss._close_root_inotify, warm)
                self.assertEqual(len(warm["trigrams"]), len(idx["trigrams"]))
                self.assertEqual(
                    ss._search_indexed(warm, "word0", "word0", 10),
                    results,
                )


class SnapshotCorruptionAndDeltaTests(unittest.TestCase):
    def test_corrupt_truncated_wrong_crc_version_fall_back_to_cold(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai5w3-corrupt-", dir="/tmp") as td:
            base = pathlib.Path(td)
            home = base / "home"
            cache = base / "cache"
            home.mkdir()
            _populate_corpus(home, count=40)
            env_patch = {"HOME": str(home), "XDG_CACHE_HOME": str(cache)}
            with mock.patch.dict(os.environ, env_patch, clear=False):
                ss = _load("ss_ai5w3_corrupt", SEARCH_PY)
                self.addCleanup(ss._close_all_root_indexes)
                sp = _load("sp_ai5w3_corrupt", PROVIDERS_PY)
                self.addCleanup(sp._close_caches)
                idx = ss._build_root_index(str(base.resolve()))
                snap = pathlib.Path(ss._snapshot_path("search", str(base.resolve()).encode()))
                self.assertTrue(snap.exists())
                ss._close_root_inotify(idx)

                # 1. truncated snapshot
                raw = snap.read_bytes()
                snap.write_bytes(raw[:12])
                idx2 = ss._build_root_index(str(base.resolve()))
                self.assertTrue(idx2["text_by_path"])
                ss._close_root_inotify(idx2)
                # 2. wrong CRC
                raw = bytearray(snap.read_bytes())
                raw[-1] ^= 0xFF
                snap.write_bytes(bytes(raw))
                idx3 = ss._build_root_index(str(base.resolve()))
                self.assertTrue(idx3["text_by_path"])
                ss._close_root_inotify(idx3)
                # 3. wrong format version in header
                raw = bytearray(snap.read_bytes())
                raw[8:12] = (999).to_bytes(4, "little")
                snap.write_bytes(bytes(raw))
                idx4 = ss._build_root_index(str(base.resolve()))
                self.assertTrue(idx4["text_by_path"])
                ss._close_root_inotify(idx4)
                # 4. wrong magic
                snap.write_bytes(b"NOTASNAP" + b"\x00" * 32)
                idx5 = ss._build_root_index(str(base.resolve()))
                self.assertTrue(idx5["text_by_path"])
                ss._close_root_inotify(idx5)

                # Provider content snapshot corruption fallback too
                docs = home / "Documents"
                state = sp._build_content_index((str(docs.resolve()),))
                sp._close_content_inotify(state)
                psnap = pathlib.Path(
                    sp._snapshot_path("content", "\x00".join((str(docs.resolve()),)).encode())
                )
                self.assertTrue(psnap.exists())
                psnap.write_bytes(psnap.read_bytes()[:8])
                state2 = sp._build_content_index((str(docs.resolve()),))
                self.assertTrue(state2["path_to_idx"])
                sp._close_content_inotify(state2)

    def test_dir_mtime_and_inplace_edit_after_snapshot_invalidate(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai5w3-delta-", dir="/tmp") as td:
            base = pathlib.Path(td)
            home = base / "home"
            cache = base / "cache"
            home.mkdir()
            docs = home / "Documents"
            docs.mkdir(parents=True)
            target = docs / "alpha.md"
            target.write_text("original marker_old_body\n", encoding="utf-8")
            env_patch = {"HOME": str(home), "XDG_CACHE_HOME": str(cache)}
            with mock.patch.dict(os.environ, env_patch, clear=False):
                ss = _load("ss_ai5w3_delta", SEARCH_PY)
                self.addCleanup(ss._close_all_root_indexes)
                sp = _load("sp_ai5w3_delta", PROVIDERS_PY)
                self.addCleanup(sp._close_caches)
                idx = ss._build_root_index(str(base.resolve()))
                self.assertEqual(len(ss._search_indexed(idx, "marker_old_body", "marker_old_body", 10)), 1)
                ss._close_root_inotify(idx)

                # In-place edit keeps directory mtime; file mtime/size validation must reject stale snapshot.
                body = "updated marker_new_body\n"
                target.write_text(body, encoding="utf-8")
                st = target.stat()
                os.utime(target, ns=(st.st_atime_ns + 1_000_000, st.st_mtime_ns + 1_000_000))
                idx2 = ss._build_root_index(str(base.resolve()))
                self.assertTrue(ss._search_indexed(idx2, "marker_new_body", "marker_new_body", 10))
                self.assertEqual(len(ss._search_indexed(idx2, "marker_old_body", "marker_old_body", 10)), 0)
                ss._close_root_inotify(idx2)

                # New file changes dir_mtime -> snapshot rejected and cold build sees it.
                (docs / "beta.md").write_text("beta marker_dir_new\n", encoding="utf-8")
                idx3 = ss._build_root_index(str(base.resolve()))
                self.assertTrue(ss._search_indexed(idx3, "marker_dir_new", "marker_dir_new", 10))
                ss._close_root_inotify(idx3)

                # Provider content snapshot: in-place edit after snapshot is detected.
                state = sp._build_content_index((str(docs.resolve()),))
                sp._close_content_inotify(state)
                target.write_text("provider marker_provider_updated\n", encoding="utf-8")
                st = target.stat()
                os.utime(target, ns=(st.st_atime_ns + 2_000_000, st.st_mtime_ns + 2_000_000))
                state2 = sp._build_content_index((str(docs.resolve()),))
                hits = sp._query_content_index(state2, "marker_provider_updated")
                self.assertTrue(hits)
                sp._close_content_inotify(state2)


class ProviderDaemonChaosTests(unittest.TestCase):
    def _start_daemon(self, td: pathlib.Path) -> tuple[subprocess.Popen, str, dict]:
        sock_path = str(td / "sp-chaos.sock")
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(td),
            "XDG_CONFIG_HOME": str(td / "cfg"),
            "XDG_RUNTIME_DIR": str(td),
            "XDG_CACHE_HOME": str(td / "cache"),
            "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": sock_path,
            "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "20",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        proc = subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(PROVIDERS_PY), "serve"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            env=env,
        )
        wait_ready(proc, sock_path, hang=3.0 if STRICT_TIMING else 60.0)
        return proc, sock_path, env

    def _recv_json_line(self, s: socket.socket, timeout: float = 2.0) -> dict:
        s.settimeout(timeout)
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        self.assertTrue(buf, "expected JSON line")
        return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))

    def test_slowloris_disconnect_deadline_and_stop_under_four_slowloris(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai5w3-slow-", dir="/tmp") as td:
            proc, sock_path, _env = self._start_daemon(pathlib.Path(td))
            try:
                # Single Slowloris must be disconnected after the monotone 5 s read deadline.
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(sock_path)
                s.sendall(b'{"op":"pi')
                t0 = time.monotonic()
                s.settimeout(7.0)
                try:
                    data = s.recv(4096)
                except (ConnectionResetError, BrokenPipeError):
                    data = b""
                elapsed = time.monotonic() - t0
                s.close()
                print(f"\nAI5-WAVE3-SLOWLORIS-DISCONNECT: {elapsed:.2f}s", flush=True)
                self.assertEqual(data, b"")
                self.assertGreaterEqual(elapsed, 4.2)
                if STRICT_TIMING:
                    self.assertLess(elapsed, 6.8)

                stop_times = []
                slow_clients = []
                try:
                    for _ in range(4):
                        slow = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        slow.connect(sock_path)
                        slow.sendall(b'{"op":"sea')
                        slow_clients.append(slow)
                    time.sleep(0.03)
                    t0 = time.monotonic()
                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stopper:
                        stopper.connect(sock_path)
                        stopper.sendall(b'{"op":"stop"}\n')
                        reply = self._recv_json_line(stopper, timeout=1.0)
                    self.assertTrue(reply.get("ok"))
                    self.assertEqual(proc.wait(timeout=2.0), 0)
                    stop_times.append((time.monotonic() - t0) * 1000.0)
                finally:
                    for slow in slow_clients:
                        try:
                            slow.close()
                        except OSError:
                            pass
                print(f"AI5-WAVE3-STOP-4-SLOWLORIS: {stop_times[0]:.2f}ms", flush=True)
                if STRICT_TIMING:
                    self.assertLess(stop_times[0], 200.0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)

    def test_stale_socket_unlink_no_orphan_recursion_malformed_json_and_broken_pipe_client(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai5w3-stale-", dir="/tmp") as td:
            base = pathlib.Path(td)
            proc, sock_path, env = self._start_daemon(base)
            try:
                # Deeply nested JSON triggers RecursionError in json.loads; daemon answers and stays alive.
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.connect(sock_path)
                    s.sendall(b"[" * 4000 + b"]" * 4000 + b"\n")
                    reply = self._recv_json_line(s)
                    self.assertFalse(reply.get("ok"))
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.connect(sock_path)
                    s.sendall(b'{"op":"ping"}\n')
                    reply = self._recv_json_line(s)
                    self.assertTrue(reply.get("ok"))
                    self.assertTrue(reply.get("result", {}).get("pong"))

                # Unlink stale socket while daemon is idle: daemon must detect inode change and exit cleanly.
                os.unlink(sock_path)
                self.assertTrue(_wait_until(lambda: proc.poll() is not None, timeout=1.0))
                self.assertEqual(proc.wait(timeout=2.0), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)

            # BrokenPipeError in client with closed stdout must exit 0 without traceback.
            client = subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", str(PROVIDERS_PY), "client"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=env,
            )
            try:
                ready = client.stdout.readline()
                self.assertEqual(json.loads(ready), {"type": "ready"})
                client.stdout.close()
                try:
                    client.stdin.write(b'{"id":1,"op":"ping"}\n')
                    client.stdin.flush()
                except BrokenPipeError:
                    pass
                try:
                    client.stdin.close()
                except OSError:
                    pass
                rc = client.wait(timeout=3.0)
                stderr = client.stderr.read()
                self.assertEqual(rc, 0)
                self.assertNotIn(b"Traceback", stderr)
                self.assertNotIn(b"BrokenPipeError", stderr)
            finally:
                if client.poll() is None:
                    client.kill()
                    client.wait(timeout=3)

    def test_lazy_core_import_waits_for_stdin_before_loading(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai5w3-lazy-", dir="/tmp") as td:
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": td,
                "XDG_CONFIG_HOME": td,
                "XDG_RUNTIME_DIR": td,
                "XDG_CACHE_HOME": td,
                "MACSHELL_SPOTLIGHT_CLIENT_IDLE": "0.35",
                "MACSHELL_SPOTLIGHT_SEARCH_CLIENT_IDLE": "0.35",
            }
            for script in (SEARCH_PY, PROVIDERS_PY):
                proc = subprocess.Popen(
                    [sys.executable, "-S", "-I", "-B", str(script), "client"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    env=env,
                )
                try:
                    t0 = time.perf_counter()
                    ready = proc.stdout.readline()
                    self.assertEqual(json.loads(ready), {"type": "ready"})
                    # No request arrives: wrapper waits idle timeout and exits without loading core.
                    proc.stdin.close()
                    self.assertEqual(proc.wait(timeout=3.0), 0)
                    idle_ms = (time.perf_counter() - t0) * 1000.0
                    if STRICT_TIMING:
                        self.assertLess(idle_ms, 2000.0)
                    stderr = proc.stderr.read()
                    self.assertEqual(stderr, b"")
                    # Client mode still exposes full core API when a request arrives.
                    proc2 = subprocess.Popen(
                        [sys.executable, "-S", "-I", "-B", str(script), "client"],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        env=env,
                    )
                    try:
                        self.assertEqual(json.loads(proc2.stdout.readline()), {"type": "ready"})
                        proc2.stdin.write(b'{"id":5,"op":"ping"}\n')
                        proc2.stdin.flush()
                        reply = json.loads(proc2.stdout.readline())
                        self.assertTrue(reply["ok"])
                    finally:
                        if proc2.poll() is None:
                            proc2.kill()
                            proc2.wait(timeout=3)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=3)

    def test_warm_request_does_not_block_the_next_search(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai5w3-warm-", dir="/tmp") as td:
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": td,
                "XDG_CONFIG_HOME": td,
                "XDG_RUNTIME_DIR": td,
                "XDG_CACHE_HOME": td,
                "MACSHELL_SPOTLIGHT_CLIENT_IDLE": "5",
                "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "0.5",
            }
            proc = subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", str(PROVIDERS_PY), "client"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
            )
            try:
                self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
                proc.stdin.write(b'{"id":0,"op":"warm"}\n{"id":1,"op":"search","query":"kit"}\n')
                proc.stdin.flush()
                replies = [json.loads(proc.stdout.readline()) for _ in range(2)]
                self.assertTrue(replies[0].get("warm"), replies)
                search = next(r for r in replies if r.get("id") == 1)
                self.assertTrue(search["ok"], search)
                self.assertIsInstance(search["result"], list)
            finally:
                if proc.stdin is not None:
                    proc.stdin.close()
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)


if __name__ == "__main__":
    unittest.main()
