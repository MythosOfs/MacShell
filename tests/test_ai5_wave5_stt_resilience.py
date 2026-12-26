"""Item 552 AI5-Wave 5: STT shutdown race, slowloris, stale sockets, resolve_stt_models fallback
matrix, BrokenPipe client exit and build-libtranscribe.sh hardening.

100% CPU-only and isolated: never touches gpu.quarantine, gpu-job, live desktop, live qs, or live mic.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from strict_timing import STRICT_TIMING

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "MacShell", "assets")
LIVE_TRANSCRIBE_PATH = os.path.join(ASSETS, "live-transcribe.py")
BUILD_SCRIPT = os.path.join(REPO, "scripts", "build-libtranscribe.sh")


def _load_module(name: str, path: str):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


lt = _load_module("ai5_w5_live_transcribe", LIVE_TRANSCRIBE_PATH)


def _wait_for_socket(path: str, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if stat.S_ISSOCK(os.stat(path).st_mode):
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    probe.settimeout(0.2)
                    probe.connect(path)
                    return
                finally:
                    probe.close()
        except OSError:
            pass
        time.sleep(0.005)
    raise AssertionError(f"socket did not appear: {path}")


def _read_json_line(sock: socket.socket) -> dict:
    raw = lt._recv_line(sock, limit=1 << 20)
    return json.loads(raw)


def _quiet_worker():
    return lt.SttWorker(
        session=lt.SttModelSession(loader=lambda *a: {}, runner=lambda *a, **k: {"text": "ok"}, max_slots=2),
        idle_timeout=5.0,
    )


class SlowlorisAndShutdownTests(unittest.TestCase):
    def _assert_no_thread_exceptions(self, captured: list) -> None:
        self.assertEqual(captured, [], f"worker thread exceptions/tracebacks: {captured}")

    def test_worker_shutdown_with_four_slowloris_clients_under_200ms(self):
        captured: list = []
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "w5-slow-worker.sock")
            workers = lt.SttWorker(
                session=lt.SttModelSession(loader=lambda *a: {}, runner=lambda *a, **k: {"text": "ok"}, max_slots=2),
                idle_timeout=10.0,
            )
            th = threading.Thread(
                target=lt.worker_serve,
                kwargs={"socket_path": sock_path, "idle_timeout": 10.0, "worker": workers},
                daemon=True,
            )
            with mock.patch.object(threading, "excepthook", side_effect=lambda args: captured.append(args)):
                th.start()
                _wait_for_socket(sock_path)
                slow = []
                for _ in range(4):
                    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    c.settimeout(1.0)
                    c.connect(sock_path)
                    c.sendall(b'{"cmd":"pi')  # no newline: blocked request read
                    slow.append(c)
                time.sleep(0.08)  # let all four handlers enter read_line

                killer = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                killer.settimeout(1.0)
                killer.connect(sock_path)
                t0 = time.monotonic()
                killer.sendall(b'{"cmd":"shutdown"}\n')
                resp = _read_json_line(killer)
                self.assertTrue(resp.get("ok"))
                th.join(timeout=2.0)
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertFalse(th.is_alive(), "worker_serve hung on shutdown")
                if STRICT_TIMING:
                    self.assertLess(elapsed_ms, 200.0, f"worker shutdown took {elapsed_ms:.1f}ms (expected <200ms)")
                self.assertFalse(os.path.exists(sock_path))
                self._assert_no_thread_exceptions(captured)
                killer.close()
                for c in slow:
                    c.close()

    def test_daemon_shutdown_with_four_slowloris_clients_under_200ms(self):
        captured: list = []
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "w5-slow-daemon.sock")
            lock_path = os.path.join(td, "w5-slow-daemon.lock")
            with mock.patch.object(lt, "SOCKET_PATH", sock_path), \
                    mock.patch.object(lt, "LOCK_PATH", lock_path), \
                    mock.patch.object(lt, "DAEMON_IDLE_TIMEOUT", 10.0), \
                    mock.patch.object(threading, "excepthook", side_effect=lambda args: captured.append(args)):
                th = threading.Thread(target=lt.serve, daemon=True)
                th.start()
                _wait_for_socket(sock_path)
                slow = []
                for _ in range(4):
                    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    c.settimeout(1.0)
                    c.connect(sock_path)
                    c.sendall(b'{"cmd":"sta')
                    slow.append(c)
                time.sleep(0.08)

                t0 = time.monotonic()
                resp = lt.request({"cmd": "shutdown"}, timeout=2.0)
                self.assertEqual(resp, {"ok": True, "state": "shutdown"})
                th.join(timeout=2.0)
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertFalse(th.is_alive(), "serve hung on shutdown")
                if STRICT_TIMING:
                    self.assertLess(elapsed_ms, 200.0, f"daemon shutdown took {elapsed_ms:.1f}ms (expected <200ms)")
                self.assertFalse(os.path.exists(sock_path))
                self._assert_no_thread_exceptions(captured)
                for c in slow:
                    c.close()

    def test_subscribe_stream_stays_persistent_past_request_deadline(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "w5-sub.sock")
            lock_path = os.path.join(td, "w5-sub.lock")
            with mock.patch.object(lt, "REQUEST_READ_TIMEOUT", 0.15), \
                    mock.patch.object(lt, "SOCKET_PATH", sock_path), \
                    mock.patch.object(lt, "LOCK_PATH", lock_path), \
                    mock.patch.object(lt, "DAEMON_IDLE_TIMEOUT", 10.0):
                th = threading.Thread(target=lt.serve, daemon=True)
                th.start()
                _wait_for_socket(sock_path)
                sub = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sub.settimeout(1.0)
                sub.connect(sock_path)
                sub.sendall(b'{"cmd":"subscribe"}\n')
                first = _read_json_line(sub)
                self.assertEqual(first.get("type"), "event")
                # Stay open far longer than the 0.15 s request-read deadline without EOF/error.
                sub.settimeout(0.40)
                with self.assertRaises(socket.timeout):
                    sub.recv(4096)
                self.assertTrue(th.is_alive(), "subscribe stream must outlive request deadline")
                self.assertEqual(lt.request({"cmd": "shutdown"}, timeout=2.0),
                                 {"ok": True, "state": "shutdown"})
                th.join(timeout=2.0)
                self.assertFalse(th.is_alive())
                sub.close()


class StaleSocketAndInputHardeningTests(unittest.TestCase):
    def test_stale_socket_replaced_on_start_and_external_unlink_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "w5-stale.sock")
            Path(sock_path).write_text("stale", encoding="utf-8")
            stale_inode = os.stat(sock_path).st_ino
            th = threading.Thread(
                target=lt.worker_serve,
                kwargs={"socket_path": sock_path, "idle_timeout": 0.25, "worker": _quiet_worker()},
                daemon=True,
            )
            th.start()
            _wait_for_socket(sock_path)
            self.assertNotEqual(os.stat(sock_path).st_ino, stale_inode)
            th.join(timeout=2.0)
            self.assertFalse(th.is_alive(), "worker did not idle-exit")
            self.assertFalse(os.path.exists(sock_path), "own socket inode was not unlinked")

            sock2 = os.path.join(td, "w5-replaced.sock")
            th2 = threading.Thread(
                target=lt.worker_serve,
                kwargs={"socket_path": sock2, "idle_timeout": 0.25, "worker": _quiet_worker()},
                daemon=True,
            )
            th2.start()
            _wait_for_socket(sock2)
            os.unlink(sock2)  # external unlink
            Path(sock2).write_text("replacement", encoding="utf-8")
            replacement_inode = os.stat(sock2).st_ino
            th2.join(timeout=2.0)
            self.assertFalse(th2.is_alive(), "worker did not exit cleanly after external socket unlink")
            self.assertTrue(os.path.exists(sock2), "cleanup unlinked a socket path with a different inode")
            self.assertEqual(os.stat(sock2).st_ino, replacement_inode)

    def test_malformed_json_and_recursion_error_are_reported_without_crash(self):
        captured: list = []
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "w5-json.sock")
            worker = _quiet_worker()
            th = threading.Thread(
                target=lt.worker_serve,
                kwargs={"socket_path": sock_path, "idle_timeout": 10.0, "worker": worker},
                daemon=True,
            )
            with mock.patch.object(threading, "excepthook", side_effect=lambda args: captured.append(args)):
                th.start()
                _wait_for_socket(sock_path)
                def roundtrip(raw: bytes) -> dict:
                    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    c.settimeout(1.0)
                    c.connect(sock_path)
                    try:
                        c.sendall(raw)
                        return _read_json_line(c)
                    finally:
                        c.close()

                bad = roundtrip(b'{"cmd": broken\n')
                self.assertFalse(bad.get("ok"))
                deep = b"[" * 2500 + b"0" + b"]" * 2500 + b"\n"
                rec = roundtrip(deep)
                self.assertFalse(rec.get("ok"))
                pong = roundtrip(b'{"cmd":"ping"}\n')
                self.assertTrue(pong.get("ok"))
                roundtrip(b'{"cmd":"shutdown"}\n')
                th.join(timeout=2.0)
                self.assertFalse(th.is_alive())
                self.assertEqual(captured, [], f"unexpected thread tracebacks: {captured}")

    def test_line_reader_enforces_monotonic_request_read_deadline(self):
        with mock.patch.object(lt, "REQUEST_READ_TIMEOUT", 0.15):
            a, b = socket.socketpair()
            self.addCleanup(a.close)
            self.addCleanup(b.close)
            self.assertIsNone(b.gettimeout())
            stop = threading.Event()

            def drip() -> None:
                a.sendall(b'{"cmd":')
                for _ in range(24):
                    if stop.wait(0.05):
                        return
                    try:
                        a.sendall(b" ")
                    except OSError:
                        return

            sender = threading.Thread(target=drip, daemon=True)
            sender.start()
            reader = lt._LineReader(limit=1024)
            t0 = time.monotonic()
            with self.assertRaises(TimeoutError):
                reader.read_line(b)
            elapsed = time.monotonic() - t0
            stop.set()
            sender.join(timeout=1.0)
            # Total budget is monotonic (not reset by each partial chunk).
            self.assertGreaterEqual(elapsed, 0.10)
            self.assertLess(elapsed, 0.80, f"monotonic deadline not enforced: {elapsed:.3f}s")
            if STRICT_TIMING:
                self.assertLess(elapsed, 0.50, f"monotonic deadline not enforced: {elapsed:.3f}s")
            self.assertIsNone(b.gettimeout(), "original socket timeout must be restored")

    def test_allow_nan_false_rejects_nan_response_cleanly(self):
        class NanWorker(lt.SttWorker):
            def handle(self, req):
                if req.get("cmd") == "nan":
                    return {"ok": True, "value": float("nan")}, False
                return super().handle(req)

        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "w5-nan.sock")
            worker = NanWorker(
                session=lt.SttModelSession(loader=lambda *a: {}, runner=lambda *a, **k: {"text": "ok"}, max_slots=2),
                idle_timeout=10.0,
            )
            th = threading.Thread(
                target=lt.worker_serve,
                kwargs={"socket_path": sock_path, "idle_timeout": 10.0, "worker": worker},
                daemon=True,
            )
            th.start()
            _wait_for_socket(sock_path)
            c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c.settimeout(1.0)
            c.connect(sock_path)
            try:
                c.sendall(b'{"cmd":"nan"}\n')
                resp = _read_json_line(c)
            finally:
                c.close()
            self.assertFalse(resp.get("ok"))
            self.assertIn("error", resp)
            c2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c2.settimeout(1.0)
            c2.connect(sock_path)
            try:
                c2.sendall(b'{"cmd":"shutdown"}\n')
                _read_json_line(c2)
            finally:
                c2.close()
            th.join(timeout=2.0)
            self.assertFalse(th.is_alive())

    def test_connection_limits_are_bounded(self):
        self.assertEqual(lt.ACCEPT_BACKLOG, 64)
        self.assertEqual(lt.MAX_CONCURRENT_CONNS, 32)
        self.assertEqual(lt.REQUEST_READ_TIMEOUT, 5.0)
        src = Path(os.path.join(ASSETS, "live_transcribe_core.py")).read_text(encoding="utf-8")
        self.assertIn("server.listen(64)", src)
        self.assertIn("_threading().BoundedSemaphore(32)", src)
        self.assertIn("allow_nan=False", src)


class BrokenPipeClientTests(unittest.TestCase):
    def test_client_exits_zero_when_stdout_consumer_closes_pipe(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["TMPDIR"] = "/tmp"
        for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
            env.pop(k, None)
        with subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", LIVE_TRANSCRIBE_PATH, "client"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        ) as proc:
            ready = proc.stdout.readline()
            self.assertEqual(json.loads(ready), {"type": "ready"})
            proc.stdout.close()  # consumer disappears -> next write gets BrokenPipeError
            try:
                proc.stdin.write(b'{"cmd":"status","id":1}\n')
                proc.stdin.flush()
            except (BrokenPipeError, OSError):
                pass
            try:
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            rc = proc.wait(timeout=5)
            err = proc.stderr.read()
            self.assertEqual(rc, 0, f"client exited {rc}, stderr={err!r}")
            self.assertEqual(err, b"")


class ResolveSttModelsMatrixTests(unittest.TestCase):
    def _paths(self, td: str, q4_exists: bool, nano_exists: bool) -> tuple[str, str]:
        q4 = os.path.join(td, "q4.gguf")
        nano = os.path.join(td, "nano-q8.gguf")
        if q4_exists:
            Path(q4).write_bytes(b"GGUF")
        if nano_exists:
            Path(nano).write_bytes(b"GGUF")
        return q4, nano

    def test_all_five_model_combinations_in_temp_dir(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(lt, "TRANSCRIBE_BIN", "/nonexistent/transcribe"), \
                mock.patch.object(lt, "TRANSCRIBE_MODEL", "/nonexistent/q4.gguf"), \
                mock.patch.object(lt, "TRANSCRIBE_NANO_MODEL", "/nonexistent/nano.gguf"):
            # 1) both present: hybrid default uses Nano partial + Q4 final.
            q4, nano = self._paths(os.path.join(td, "both") if Path(td, "both").mkdir() is None else td, True, True)
            both = lt.resolve_stt_models(profile="hybrid", model_q4=q4, model_nano=nano, has_native=True)
            self.assertEqual(both["profile"], "hybrid")
            self.assertTrue(both["hybrid"])
            self.assertEqual(both["partialModel"], nano)
            self.assertTrue(both["partialNano"])
            self.assertEqual(both["finalModel"], q4)
            self.assertFalse(both["finalNano"])
            self.assertTrue(os.path.exists(both["partialModel"]) and os.path.exists(both["finalModel"]))

            # 2) only Q4 present: hybrid and stt_stream_fast/nano_override fall back to Q4.
            only_q4_dir = os.path.join(td, "only_q4")
            os.mkdir(only_q4_dir)
            q4_only, nano_only_q4 = self._paths(only_q4_dir, True, False)
            for kwargs in (
                {"profile": "hybrid"},
                {"profile": "stt_stream_fast"},
                {"nano_override": True},
            ):
                r = lt.resolve_stt_models(model_q4=q4_only, model_nano=nano_only_q4, has_native=True, **kwargs)
                self.assertEqual(r["profile"], "quality", kwargs)
                self.assertFalse(r["hybrid"])
                self.assertEqual(r["partialModel"], q4_only)
                self.assertEqual(r["finalModel"], q4_only)
                self.assertFalse(r["partialNano"])
                self.assertFalse(r["finalNano"])
                self.assertTrue(os.path.exists(r["finalModel"]))

            # 3) only Nano Q8 present: hybrid must fall back to stt_stream_fast (Nano), never missing Q4.
            only_nano_dir = os.path.join(td, "only_nano")
            os.mkdir(only_nano_dir)
            q4_missing, nano_only = self._paths(only_nano_dir, False, True)
            r3 = lt.resolve_stt_models(profile="hybrid", model_q4=q4_missing, model_nano=nano_only, has_native=True)
            self.assertEqual(r3["profile"], "stt_stream_fast")
            self.assertFalse(r3["hybrid"])
            self.assertEqual(r3["partialModel"], nano_only)
            self.assertEqual(r3["finalModel"], nano_only)
            self.assertTrue(r3["partialNano"])
            self.assertTrue(r3["finalNano"])
            self.assertTrue(os.path.exists(r3["finalModel"]))
            self.assertFalse(os.path.exists(q4_missing))
            # Explicit quality mode also avoids the nonexistent Q4.
            r3q = lt.resolve_stt_models(profile="quality", model_q4=q4_missing, model_nano=nano_only, has_native=True)
            self.assertEqual(r3q["profile"], "stt_stream_fast")
            self.assertEqual(r3q["finalModel"], nano_only)

            # 4) neither present: deterministic reporting, no crash.
            none_dir = os.path.join(td, "none")
            os.mkdir(none_dir)
            q4_none, nano_none = self._paths(none_dir, False, False)
            r4a = lt.resolve_stt_models(profile="hybrid", model_q4=q4_none, model_nano=nano_none, has_native=True)
            r4b = lt.resolve_stt_models(profile="hybrid", model_q4=q4_none, model_nano=nano_none, has_native=True)
            self.assertEqual(r4a, r4b)
            self.assertEqual(r4a["profile"], "quality")
            self.assertFalse(r4a["hybrid"])
            self.assertIs(r4a.get("available"), False)
            self.assertEqual(r4a.get("missing"), ["q4", "nano"])
            self.assertFalse(os.path.exists(r4a["finalModel"]))

            # 5) stt_stream_fast without Nano but with Q4: clean Q4 fallback.
            fast_dir = os.path.join(td, "fast_no_nano")
            os.mkdir(fast_dir)
            q4_fast, nano_missing = self._paths(fast_dir, True, False)
            r5 = lt.resolve_stt_models(profile="stt_stream_fast", model_q4=q4_fast, model_nano=nano_missing, has_native=True)
            self.assertEqual(r5["profile"], "quality")
            self.assertFalse(r5["hybrid"])
            self.assertEqual(r5["partialModel"], q4_fast)
            self.assertEqual(r5["finalModel"], q4_fast)
            self.assertTrue(os.path.exists(r5["finalModel"]))
            # stt_stream_fast with neither model present: deterministic missing reporting.
            r5_none = lt.resolve_stt_models(
                profile="stt_stream_fast", model_q4=q4_none, model_nano=nano_none, has_native=True
            )
            self.assertIs(r5_none.get("available"), False)
            self.assertEqual(r5_none.get("missing"), ["q4", "nano"])


class BuildLibtranscribeHardeningTests(unittest.TestCase):
    def setUp(self):
        self.src = Path(BUILD_SCRIPT).read_text(encoding="utf-8")

    def test_bash_syntax_and_shellcheck_warning_clean(self):
        r = subprocess.run(["bash", "-n", BUILD_SCRIPT], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not shutil.which("shellcheck"):
            self.skipTest("shellcheck not installed")
        sc = subprocess.run(["shellcheck", "-S", "warning", BUILD_SCRIPT],
                            capture_output=True, text=True, timeout=60)
        self.assertEqual(sc.returncode, 0, sc.stdout + sc.stderr)

    def test_lock_file_never_unlinked_in_cleanup(self):
        m = re.search(r"cleanup\(\)\s*\{(.*?)\n\}", self.src, re.S)
        self.assertIsNotNone(m, "cleanup() function not found")
        block = "\n".join(line for line in m.group(1).splitlines() if not line.lstrip().startswith("#"))
        self.assertNotRegex(block, r"rm\s+-f\s+.*LOCK_FILE", "cleanup() must never unlink LOCK_FILE")
        self.assertNotIn('rm -f "$LOCK_FILE"', block)
        self.assertNotIn("$LOCK_FILE", block)

    def test_stage_install_and_atomic_mv_per_so(self):
        self.assertIn('cmake --install "$BUILD_DIR" --prefix "$STAGE_DIR"', self.src)
        self.assertNotIn('cmake --install "$BUILD_DIR" --prefix "$PREFIX"', self.src)
        self.assertRegex(self.src, r'for so in "\$\{STAGE_SOS\[@\]\}"; do')
        self.assertIn('mv -f "$so" "$PREFIX/$(basename "$so")"', self.src)
        self.assertRegex(self.src, r'STAGE_DIR=.*mktemp -d')

    def test_forbidden_regex_covers_cudart_and_opencl(self):
        m = re.search(r"^FORBIDDEN_RE=(.*)$", self.src, re.M)
        self.assertIsNotNone(m, "FORBIDDEN_RE assignment not found")
        line = m.group(1)
        self.assertIn("libcudart", line)
        self.assertIn("libOpenCL", line)
        # Keep the pre-existing GPU guards intact.
        for token in ("libggml-vulkan", "libggml-cuda", "libggml-hip", "libvulkan", "libcuda", "libhip"):
            self.assertIn(token, line)


if __name__ == "__main__":
    unittest.main()
