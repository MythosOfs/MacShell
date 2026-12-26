"""Item 548 AI2-Wave 3: live-transcribe GPU summary lease, audio-safety, worker threads, daemon/client push.

All tests use synthetic WAV fixtures and temp sockets; nothing touches live audio, a live daemon or the GPU.
"""
import http.server
import importlib.machinery
import importlib.util
import json
import os
import select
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

ASSETS = os.path.join(os.path.dirname(__file__), "..", "MacShell", "assets")
LIVE_TRANSCRIBE_PATH = os.path.join(ASSETS, "live-transcribe.py")


def _load(name: str):
    path = os.path.join(ASSETS, name)
    loader = importlib.machinery.SourceFileLoader("w3_" + name.replace("-", "_").replace(".", "_"), path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


lt = _load("live-transcribe.py")


def _sine_pcm(duration_s: float, freq: float = 440.0, amp: int = 8000, rate: int = 16000) -> bytes:
    import array
    import math
    n = int(duration_s * rate)
    samples = array.array("h", (int(amp * math.sin(2.0 * math.pi * freq * i / rate)) for i in range(n)))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


def _silence_pcm(duration_s: float, rate: int = 16000) -> bytes:
    return b"\x00\x00" * int(duration_s * rate)


def _socket_request(sock_path: str, payload: dict, timeout: float = 5.0):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(sock_path)
        s.sendall((json.dumps(payload) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.split(b"\n", 1)[0] or b"null")


class SummarySharedLeaseTests(unittest.TestCase):
    """AI2-BUG-002 / AI2-PERF-004: summary uses shell_ai_core.lease_shared_text + Bearer HTTP, not op=complete."""

    def test_real_lease_shared_text_flow_with_mock_shell_ai_core_and_cpu_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            run_dir = Path(d) / "run"
            run_dir.mkdir(mode=0o700)
            sock_path = run_dir / "macshell-shell-ai.sock"
            model = Path(d) / "qwen-summary.gguf"
            model.write_bytes(b"GGUF")
            seen = []

            class Handler(http.server.BaseHTTPRequestHandler):
                status_code = 200

                def do_POST(self):
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length) or b"{}")
                    seen.append({
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "body": body,
                    })
                    if Handler.status_code != 200:
                        self.send_response(Handler.status_code)
                        self.end_headers()
                        return
                    out = json.dumps({
                        "choices": [{"message": {"content": "Hallo"}}]
                    }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)

                def log_message(self, *_args):
                    pass

            srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
            port = srv.server_address[1]
            threading.Thread(target=srv.serve_forever, daemon=True).start()

            lease_resp = {
                "ok": True, "port": port, "key": "secret-key",
                "pid": os.getpid(), "model": str(model),
            }
            lease_requests = []

            def serve_lease_once():
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.bind(str(sock_path))
                s.listen(4)
                s.settimeout(5.0)
                try:
                    for _ in range(2):
                        conn, _ = s.accept()
                        with conn:
                            raw = conn.recv(65536).decode().strip()
                            lease_requests.append(json.loads(raw))
                            conn.sendall((json.dumps(lease_resp) + "\n").encode())
                except OSError:
                    pass
                finally:
                    s.close()

            th = threading.Thread(target=serve_lease_once, daemon=True)
            th.start()
            core = lt._shared_core()
            core._LEASE_OWNED.clear()
            fake_bin = Path(d) / "llama-completion"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_proc = mock.Mock(returncode=0, stdout="- CPU Fallback\n[end of text]\n", stderr="")
            try:
                with (
                    mock.patch.dict(os.environ, {
                        "XDG_RUNTIME_DIR": str(run_dir),
                        "MACSHELL_SUMMARY_ENDPOINT": "",
                        "MACSHELL_SHELL_AI_SOCKET": "",
                    }),
                    mock.patch.object(lt, "SUMMARY_MODEL", str(model)),
                    mock.patch.object(lt, "SUMMARY_BIN", str(fake_bin)),
                    mock.patch.object(core, "gpu_prefix", lambda: True),
                    mock.patch.object(core._core, "port_owned_by_process_group", lambda p, pid: True),
                    mock.patch.object(lt._subprocess(), "run", return_value=fake_proc) as sub_run,
                ):
                    out = lt.summarize_text("Ein Transkript fuer den GPU Summary Test.")
                    self.assertEqual(out, "Hallo")
                    self.assertEqual(len(seen), 1)
                    self.assertEqual(seen[0]["path"], "/v1/chat/completions")
                    self.assertEqual(seen[0]["auth"], "Bearer secret-key")
                    self.assertEqual(seen[0]["body"]["temperature"], 0.0)
                    self.assertIn("messages", seen[0]["body"])
                    self.assertEqual(lease_requests[0]["op"], "lease")
                    self.assertEqual(os.path.realpath(lease_requests[0]["model"]), os.path.realpath(str(model)))
                    sub_run.assert_not_called()

                    # Shared server fails -> drop lease and fall back to CPU llama-completion.
                    Handler.status_code = 503
                    out2 = lt.summarize_text("Zweiter Test.")
                    self.assertEqual(out2, "- CPU Fallback")
                    sub_run.assert_called_once()
                    self.assertEqual(len(lease_requests), 2)
                    cmd = sub_run.call_args[0][0]
                    self.assertEqual(cmd[cmd.index("-ngl") + 1], "0")
                    self.assertEqual(cmd[cmd.index("--device") + 1], "none")
            finally:
                srv.shutdown()
                srv.server_close()
                core._LEASE_OWNED.clear()

    def _capture_summary_http(self, core):
        calls = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                calls.append({"auth": self.headers.get("Authorization"), "body": body})
                out = json.dumps({"choices": [{"message": {"content": "- Slot Summary"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *_args):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return port, calls

    def test_lease_shared_text_with_slot_sends_exact_server_slot(self):
        """Blocker 2: AI2-Wave-2 lease_shared_text_with_slot(model, role='summary') -> exact id_slot (0 or 2)."""
        with tempfile.TemporaryDirectory() as d:
            model = Path(d) / "summary.gguf"
            model.write_bytes(b"GGUF")
            lease_calls = []

            class SlottedCore:
                slot = 0

                def lease_shared_text_with_slot(self, model_arg, role=""):
                    lease_calls.append((model_arg, role, self.slot))
                    return ("127.0.0.1", SlottedCore.port, "slot-key", self.slot)

                def lease_shared_text(self, model_arg):
                    raise AssertionError("legacy lease_shared_text must not be called when with_slot exists")

                def drop_shared_lease(self):
                    pass

            port, calls = self._capture_summary_http(SlottedCore())
            SlottedCore.port = port
            for slot in (0, 2):
                SlottedCore.slot = slot
                with (
                    mock.patch.dict(os.environ, {"MACSHELL_SUMMARY_ENDPOINT": "", "MACSHELL_SHELL_AI_SOCKET": ""}),
                    mock.patch.object(lt, "_shared_core", return_value=SlottedCore()),
                    mock.patch.object(lt, "SUMMARY_MODEL", str(model)),
                ):
                    out = lt.summarize_text("Transkript fuer Slot-Test.")
                self.assertEqual(out, "- Slot Summary")
                self.assertEqual(calls[-1]["body"].get("id_slot"), slot)
                self.assertEqual(calls[-1]["auth"], "Bearer slot-key")
                self.assertEqual(lease_calls[-1], (str(model), "summary", slot))

    def test_legacy_lease_fallback_never_sends_hardcoded_id_slot(self):
        """Blocker 2: older shell_ai_core without with_slot -> lease_shared_text and NO id_slot in payload."""
        with tempfile.TemporaryDirectory() as d:
            model = Path(d) / "summary.gguf"
            model.write_bytes(b"GGUF")
            legacy_calls = []

            class LegacyCore:
                def lease_shared_text(self, model_arg):
                    legacy_calls.append(model_arg)
                    return ("127.0.0.1", LegacyCore.port, "legacy-key")

                def drop_shared_lease(self):
                    pass

            port, calls = self._capture_summary_http(LegacyCore())
            LegacyCore.port = port
            with (
                mock.patch.dict(os.environ, {
                    "MACSHELL_SUMMARY_ENDPOINT": "",
                    "MACSHELL_SHELL_AI_SOCKET": "",
                    "MACSHELL_SHELL_AI_SLOTS": "3",  # must be ignored: no invented slot heuristic
                }),
                mock.patch.object(lt, "_shared_core", return_value=LegacyCore()),
                mock.patch.object(lt, "SUMMARY_MODEL", str(model)),
            ):
                out = lt.summarize_text("Transkript fuer Legacy-Test.")
            self.assertEqual(out, "- Slot Summary")
            self.assertEqual(legacy_calls, [str(model)])
            self.assertNotIn("id_slot", calls[-1]["body"])
            self.assertEqual(calls[-1]["auth"], "Bearer legacy-key")

    def test_lease_client_validation_rejects_wrong_model_or_bad_port(self):
        with tempfile.TemporaryDirectory() as d:
            model = Path(d) / "summary.gguf"
            other = Path(d) / "other.gguf"
            model.write_bytes(b"GGUF")
            other.write_bytes(b"GGUF")
            core = lt._shared_core()
            base = {"ok": True, "port": 20001, "key": "k", "pid": 4242, "model": str(model)}
            cases = [
                ({"model": str(other)}, False),
                ({"model": None}, False),
                ({"port": True}, False),
                ({"port": 70000}, False),
                ({"pid": 0}, False),
            ]
            for change, ok in cases:
                core._LEASE_OWNED.clear()
                reply = {**base, **change}
                with (
                    mock.patch.object(core, "gpu_prefix", lambda: True),
                    mock.patch.object(core._core, "with_daemon", lambda req, spawn, r=reply: r),
                    mock.patch.object(core._core, "port_owned_by_process_group", lambda p, pid: True),
                ):
                    got = core.lease_shared_text(str(model))
                self.assertEqual(got is not None, ok, change)
            core._LEASE_OWNED.clear()


class StreamingAudioSafetyTests(unittest.TestCase):
    """AI2-BUG-006 / AI2-BUG-011: cursor never advances before success; allow_empty never hides real failures."""

    def test_cursor_does_not_advance_on_failed_chunk_and_full_wav_fallback_recovers_audio(self):
        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "recording.wav")
            pcm = _sine_pcm(3.0) + _silence_pcm(0.4)
            lt.write_pcm_wav(wav, pcm)
            calls = []

            def fake_stt(path, model="", bin_path="", language="auto", allow_empty=False):
                calls.append((os.path.basename(path), allow_empty))
                if os.path.basename(path).startswith("stream-chunk-"):
                    raise RuntimeError("transient stt failure")
                return {"text": "Vollstaendig ohne Audioverlust."}

            streamer = lt.StreamingTranscriber(
                wav, d, fake_stt, min_chunk_s=2.5, max_chunk_s=6.0, poll_interval=0.02,
            )
            try:
                streamer._ensure_header()
                streamer._drain_ready_chunks()
                # First failure: cursor untouched, no audio segment skipped.
                self.assertEqual(streamer._cursor, 0)
                self.assertEqual(streamer.failed_chunks, 0)
                self.assertIn("transient stt failure", streamer.last_error)

                # Second failure on the same chunk: remembered for the full-WAV fallback.
                streamer._drain_ready_chunks()
                self.assertEqual(streamer.failed_chunks, 1)
                self.assertGreater(streamer._cursor, 0)

                result = streamer.finalize()
                self.assertTrue(result["fullFallback"])
                self.assertFalse(result["streamed"])
                self.assertEqual(result["text"], "Vollstaendig ohne Audioverlust.")
                self.assertEqual(calls[-1][0], "recording.wav")
            finally:
                streamer.abort()

    def test_transient_chunk_failure_is_retried_without_losing_the_chunk(self):
        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "recording.wav")
            lt.write_pcm_wav(wav, _sine_pcm(3.0) + _silence_pcm(0.4))
            attempts = []

            def fake_stt(path, model="", bin_path="", language="auto", allow_empty=False):
                attempts.append(os.path.basename(path))
                if len(attempts) == 1:
                    raise RuntimeError("transient")
                return {"text": "Geretteter Text."}

            streamer = lt.StreamingTranscriber(
                wav, d, fake_stt, min_chunk_s=2.5, max_chunk_s=6.0, poll_interval=0.02,
            )
            try:
                streamer._ensure_header()
                streamer._drain_ready_chunks()
                self.assertEqual(streamer._cursor, 0)
                streamer._drain_ready_chunks()
                self.assertEqual(streamer.failed_chunks, 0)
                self.assertGreater(streamer.chunks_processed, 0)
                result = streamer.finalize()
                self.assertTrue(result["streamed"])
                self.assertEqual(result["text"], "Geretteter Text.")
            finally:
                streamer.abort()

    def test_allow_empty_is_forwarded_and_real_errors_are_not_swallowed(self):
        seen = []

        def fake_stt(path, model="", bin_path="", language="auto", allow_empty=False):
            seen.append(allow_empty)
            if allow_empty:
                return {"text": ""}
            return {"text": "x"}

        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "a.wav")
            Path(wav).write_bytes(b"RIFF")
            streamer = lt.StreamingTranscriber(wav, d, fake_stt)
            self.assertEqual(streamer._call_stt(wav, allow_empty=True), {"text": ""})
            self.assertEqual(seen, [True])

        def crashing(path, model="", bin_path="", language="auto", allow_empty=False):
            raise RuntimeError("transcribe.cpp not found")

        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "b.wav")
            Path(wav).write_bytes(b"RIFF")
            streamer = lt.StreamingTranscriber(wav, d, crashing)
            # AI2-BUG-011: a missing binary/crash must NOT collapse to {"text": ""} even with allow_empty=True.
            with self.assertRaises(RuntimeError):
                streamer._call_stt(wav, allow_empty=True)

        def legacy(path, model="", bin_path="", language="auto"):
            return {"text": "legacy ok"}

        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "c.wav")
            Path(wav).write_bytes(b"RIFF")
            streamer = lt.StreamingTranscriber(wav, d, legacy)
            self.assertEqual(streamer._call_stt(wav, allow_empty=True)["text"], "legacy ok")


class WorkerThreadingTests(unittest.TestCase):
    """AI2-BUG-007: ping/status answer immediately while a chunk transcribes under the model lock."""

    def test_ping_and_status_answer_during_slow_transcription(self):
        with tempfile.TemporaryDirectory() as d:
            sock_path = os.path.join(d, "worker.sock")
            started = threading.Event()
            release = threading.Event()

            def loader(model, bin_path, nano, threads):
                return {"model": model}

            def runner(handle, wav_path, **kwargs):
                started.set()
                release.wait(timeout=5.0)
                return {"text": "langsam"}

            session = lt.SttModelSession(loader=loader, runner=runner, unloader=lambda h: None)
            worker = lt.SttWorker(session=session, idle_timeout=5.0)
            srv = threading.Thread(
                target=lt.worker_serve,
                kwargs={"socket_path": sock_path, "idle_timeout": 5.0, "worker": worker},
                daemon=True,
            )
            srv.start()
            client = lt.SttWorkerClient(socket_path=sock_path)
            deadline = time.monotonic() + 3.0
            while client.ping(timeout=0.2) is None and time.monotonic() < deadline:
                time.sleep(0.02)
            try:
                self.assertTrue(client.warmup(model="/fake/m.gguf", bin_path="/fake/bin")["ok"])
                tr = threading.Thread(
                    target=lambda: client.transcribe("/fake/chunk.wav", model="/fake/m.gguf", bin_path="/fake/bin"),
                    daemon=True,
                )
                tr.start()
                self.assertTrue(started.wait(timeout=2.0))

                # While transcribe holds w.lock, ping/status must still be lock-free and fast.
                t0 = time.monotonic()
                ping = client.ping(timeout=0.5)
                elapsed = time.monotonic() - t0
                self.assertIsNotNone(ping)
                self.assertTrue(ping["ok"])
                if STRICT_TIMING:
                    self.assertLess(elapsed, 0.5)
                st = client.request({"cmd": "status"}, timeout=0.5)
                self.assertIsNotNone(st)
                self.assertTrue(st["ok"])
                self.assertTrue(client.ensure_running(wait=0.1), "ensure_running spawned a duplicate worker")
                self.assertEqual(client.ping()["pid"], ping["pid"])
            finally:
                release.set()
                client.shutdown(timeout=3.0)
                srv.join(timeout=3.0)
                self.assertFalse(os.path.exists(sock_path))


class DaemonSafetyAndPushTests(unittest.TestCase):
    """AI2-BUG-016 + client push mode: idle exit, per-connection handling, NDJSON subscribe events."""

    def _start_serve(self, tmpdir: str, env_extra: dict, idle: float = 10.0):
        sock = os.path.join(tmpdir, "live.sock")
        env = dict(os.environ)
        env.update({
            "MACSHELL_TRANSCRIBE_SOCKET": sock,
            "MACSHELL_TRANSCRIBE_IDLE": str(idle),
            "MACSHELL_TRANSCRIBE_USE_WORKER": "0",
            "MACSHELL_TRANSCRIBE_STREAMING": "0",
            "XDG_DATA_HOME": os.path.join(tmpdir, "data"),
        })
        env.update(env_extra)
        proc = subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", LIVE_TRANSCRIBE_PATH, "serve"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
        )
        deadline = time.monotonic() + 5.0
        while not os.path.exists(sock) and time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            time.sleep(0.02)
        return proc, sock

    def test_serve_exits_on_idle_timeout_and_removes_socket(self):
        with tempfile.TemporaryDirectory() as d:
            proc, sock = self._start_serve(d, {}, idle=0.4)
            try:
                self.assertTrue(os.path.exists(sock))
                self.assertEqual(stat.S_IMODE(os.stat(sock).st_mode), 0o600)
                rc = proc.wait(timeout=4.0)
                self.assertEqual(rc, 0)
                self.assertFalse(os.path.exists(sock))
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(3.0)

    def test_status_is_not_blocked_by_slow_start_connection(self):
        with tempfile.TemporaryDirectory() as d:
            bin_dir = Path(d) / "bin"
            bin_dir.mkdir()
            started_marker = Path(d) / "pactl-started"
            gate = Path(d) / "pactl-release"
            pactl = bin_dir / "pactl"
            pactl.write_text(
                f"#!/bin/sh\n: > '{started_marker}'\nwhile [ ! -f '{gate}' ]; do /bin/sleep 0.02; done\necho fake-monitor\n",
                encoding="utf-8",
            )
            pactl.chmod(0o755)
            fake_bin = Path(d) / "transcribe-cli"
            fake_bin.write_text("#!/bin/sh\necho 'text: Hallo'\n", encoding="utf-8")
            fake_bin.chmod(0o755)
            model = Path(d) / "model.gguf"
            model.write_bytes(b"GGUF")
            proc, sock = self._start_serve(d, {
                "PATH": str(bin_dir),
                "MACSHELL_TRANSCRIBE_BIN": str(fake_bin),
                "MACSHELL_TRANSCRIBE_MODEL": str(model),
            }, idle=10.0)
            try:
                result = {}
                start_done = threading.Event()

                def start_request():
                    try:
                        result.setdefault("start", _socket_request(sock, {"cmd": "start", "source": "system"}, 8.0))
                    finally:
                        start_done.set()

                th = threading.Thread(target=start_request, daemon=True)
                th.start()
                deadline = time.monotonic() + 5.0
                while not started_marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(started_marker.exists(), "slow start never reached pactl")
                t0 = time.monotonic()
                st = _socket_request(sock, {"cmd": "status"}, 2.0)
                elapsed = time.monotonic() - t0
                self.assertTrue(st["ok"])
                self.assertFalse(start_done.is_set(), "status was serialized behind the still-blocked start")
                if STRICT_TIMING:
                    self.assertLess(elapsed, 0.6, "status was serialized behind a slow start")
                gate.write_text("release", encoding="utf-8")
                th.join(timeout=6.0)
                self.assertIn("start", result)
                _socket_request(sock, {"cmd": "shutdown"}, 2.0)
                proc.wait(timeout=4.0)
            finally:
                gate.write_text("release", encoding="utf-8")
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(3.0)

    def test_client_forwards_requests_and_push_events(self):
        with tempfile.TemporaryDirectory() as d:
            bin_dir = Path(d) / "bin"
            bin_dir.mkdir()
            pw = bin_dir / "pw-record"
            pw.write_text(
                "#!/bin/sh\n"
                "out=\"\"\n"
                "for a in \"$@\"; do out=\"$a\"; done\n"
                ": > \"$out\"\n"
                "trap 'exit 0' INT TERM\n"
                "while :; do sleep 0.05; done\n",
                encoding="utf-8",
            )
            pw.chmod(0o755)
            fake_bin = bin_dir / "transcribe-cli"
            gate = Path(d) / "release-transcribe"
            fake_bin.write_text(
                f"#!/bin/sh\ni=0\nwhile [ ! -e '{gate}' ] && [ \"$i\" -lt 1500 ]; do sleep 0.02; i=$((i+1)); done\n"
                "echo 'text: Hallo Push'\n",
                encoding="utf-8",
            )
            fake_bin.chmod(0o755)
            model = Path(d) / "model.gguf"
            model.write_bytes(b"GGUF")
            env_extra = {
                "PATH": str(bin_dir),
                "MACSHELL_TRANSCRIBE_BIN": str(fake_bin),
                "MACSHELL_TRANSCRIBE_MODEL": str(model),
            }
            proc, sock = self._start_serve(d, env_extra, idle=10.0)
            client_env = dict(os.environ)
            client_env.update({
                "MACSHELL_TRANSCRIBE_SOCKET": sock,
                "XDG_DATA_HOME": os.path.join(d, "data"),
                "XDG_RUNTIME_DIR": d,
            })
            cli = subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", LIVE_TRANSCRIBE_PATH, "client"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=client_env,
            )
            out_fd = cli.stdout.fileno()
            rx = [b""]

            def read_line(timeout: float = 30.0):
                deadline = time.monotonic() + timeout
                while b"\n" not in rx[0]:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return None
                    r, _, _ = select.select([out_fd], [], [], left)
                    if not r:
                        return None
                    chunk = os.read(out_fd, 65536)
                    if not chunk:
                        return None
                    rx[0] += chunk
                line, rx[0] = rx[0].split(b"\n", 1)
                return json.loads(line.decode()) if line.strip() else {}

            def send(obj: dict):
                cli.stdin.write((json.dumps(obj) + "\n").encode())
                cli.stdin.flush()

            try:
                ready = read_line()
                self.assertEqual(ready, {"type": "ready"})

                send({"id": 1, "cmd": "status"})
                resp = read_line()
                self.assertEqual(resp["type"], "done")
                self.assertEqual(resp["id"], 1)
                self.assertTrue(resp["ok"])

                send({"id": 2, "cmd": "subscribe"})
                ev = read_line()
                self.assertEqual(ev["type"], "event")
                self.assertEqual(ev["id"], 2)
                self.assertEqual(ev["state"], "idle")

                send({"id": 3, "cmd": "start", "source": "mic", "mode": "note", "language": "de"})
                seen_recording = False
                saw_done = False
                deadline = time.monotonic() + 30.0
                while time.monotonic() < deadline and not (seen_recording and saw_done):
                    msg = read_line(2.0)
                    if msg is None:
                        continue
                    if msg.get("type") == "done" and msg.get("id") == 3:
                        saw_done = True
                    if msg.get("type") == "event" and msg.get("state") == "recording":
                        seen_recording = True
                self.assertTrue(seen_recording, "subscribe did not push the recording state")
                self.assertTrue(saw_done)

                send({"id": 4, "cmd": "stop"})
                states = []
                deadline = time.monotonic() + 30.0
                while time.monotonic() < deadline:
                    msg = read_line(2.0)
                    if msg is None:
                        continue
                    if msg.get("type") == "event":
                        states.append(msg.get("state"))
                        if msg.get("state") == "transcribing":
                            gate.touch()
                        if msg.get("state") == "idle" and "transcribing" in states:
                            break
                self.assertIn("transcribing", states)
                self.assertIn("idle", states)
                self.assertEqual(cli.stdin.closed, False)

                _socket_request(sock, {"cmd": "shutdown"}, 10.0)
                proc.wait(timeout=15.0)
            finally:
                try:
                    gate.touch()
                except OSError:
                    pass
                try:
                    cli.stdin.close()
                except OSError:
                    pass
                try:
                    cli.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    cli.kill()
                    cli.wait(3.0)
                try:
                    cli.stdout.close()
                except OSError:
                    pass
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(3.0)


class AdaptiveThreadTests(unittest.TestCase):
    """Punkt 3: busy host avoids 10-thread CLI oversubscription while idle hosts keep Stage-3 threads."""

    def test_high_load_reduces_worker_threads_and_idle_keeps_stage3(self):
        base = lt.AI_RUNTIME.stt_threads(False)
        with (
            mock.patch.object(lt.os, "getloadavg", return_value=(24.0, 24.0, 24.0)),
            mock.patch.object(lt.os, "cpu_count", return_value=14),
        ):
            busy = lt._adaptive_stt_threads(False)
        self.assertLessEqual(busy, 6)
        self.assertGreaterEqual(busy, 4)
        self.assertLessEqual(busy, base)
        with (
            mock.patch.object(lt.os, "getloadavg", return_value=(0.2, 0.2, 0.2)),
            mock.patch.object(lt.os, "cpu_count", return_value=14),
        ):
            self.assertEqual(lt._adaptive_stt_threads(False), base)

    def test_loaded_session_reuses_adaptive_threads_without_model_reload(self):
        with tempfile.TemporaryDirectory() as d:
            model = Path(d) / "cohere.gguf"
            model.write_bytes(b"GGUF")
            binary = Path(d) / "transcribe-cli"
            binary.write_text("#!/bin/sh\n", encoding="utf-8")
            binary.chmod(0o755)
            session = lt.SttModelSession()
            with (
                mock.patch.object(lt, "discover_transcribe_lib", return_value=""),
                mock.patch.object(lt.os, "getloadavg", return_value=(24.0, 24.0, 24.0)),
                mock.patch.object(lt.os, "cpu_count", return_value=14),
            ):
                reused, _ = session.ensure_loaded(model=str(model), bin_path=str(binary), nano=False)
                self.assertFalse(reused)
                self.assertGreaterEqual(session._active_threads, 4)
                self.assertLessEqual(session._active_threads, 6)
                reused2, _ = session.ensure_loaded(model=str(model), bin_path=str(binary), nano=False)
                self.assertTrue(reused2)
                self.assertEqual(session.load_count, 1)
                session.unload()


class NativeSttFallbackTests(unittest.TestCase):
    """AI2-PERF-007: optional ctypes libtranscribe.so with clean CLI/mmap fallback when absent."""

    def test_missing_lib_falls_back_to_mmap_cli_backend(self):
        with tempfile.TemporaryDirectory() as d:
            model = Path(d) / "cohere.gguf"
            model.write_bytes(b"GGUF")
            binary = Path(d) / "transcribe-cli"
            binary.write_text("#!/bin/sh\n", encoding="utf-8")
            binary.chmod(0o755)
            session = lt.SttModelSession()
            with mock.patch.object(lt, "discover_transcribe_lib", return_value=""):
                reused, _ = session.ensure_loaded(model=str(model), bin_path=str(binary), nano=False)
                self.assertFalse(reused)
                self.assertEqual(session.backend, "mmap-cli")
                self.assertIsNone(session._native)
                session.unload()
                self.assertIsNone(session.loaded_key)

    def test_open_native_without_lib_raises_for_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            model = Path(d) / "cohere.gguf"
            model.write_bytes(b"GGUF")
            with mock.patch.dict(os.environ, {"MACSHELL_TRANSCRIBE_LIB": os.path.join(d, "missing.so")}):
                with self.assertRaises(OSError):
                    lt.open_native_transcribe_session(str(model), "")

    def test_discover_ignores_foreign_openkodo_vulkan_bundle_and_accepts_beside_cli_or_env(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bin_dir = root / "bin"
            lib_dir = root / "lib"
            bin_dir.mkdir()
            lib_dir.mkdir()
            cli = bin_dir / "transcribe-cli"
            cli.write_text("#!/bin/sh\n", encoding="utf-8")
            cli.chmod(0o755)
            # Foreign app bundle (old blind scan picked this up) must never be discovered.
            foreign = root / ".local" / "opt" / "openkodo" / "resources" / "node_modules" / \
                "@transcribe-cpp" / "linux-x64-cpu-vulkan" / "libtranscribe.so"
            foreign.parent.mkdir(parents=True)
            foreign.write_bytes(b"ELF")
            # HOME is read at import: without this a library installed in the real ~/.local/lib/macshell-stt is found
            fake_home = mock.patch.dict(lt.discover_transcribe_lib.__globals__, {"HOME": str(root)})
            with (
                fake_home,
                mock.patch.dict(os.environ, {"MACSHELL_TRANSCRIBE_LIB": ""}),
                mock.patch("ctypes.util.find_library", return_value=None),
            ):
                self.assertEqual(lt.discover_transcribe_lib(str(cli)), "")

            # Only the library beside the actually used CLI is accepted without env.
            beside = lib_dir / "libtranscribe.so"
            beside.write_bytes(b"ELF")
            with (
                fake_home,
                mock.patch.dict(os.environ, {"MACSHELL_TRANSCRIBE_LIB": ""}),
                mock.patch("ctypes.util.find_library", return_value=None),
            ):
                self.assertEqual(lt.discover_transcribe_lib(str(cli)), os.path.realpath(str(beside)))

            # Explicit env override wins.
            explicit = root / "explicit-libtranscribe.so"
            explicit.write_bytes(b"ELF")
            with mock.patch.dict(os.environ, {"MACSHELL_TRANSCRIBE_LIB": str(explicit)}):
                self.assertEqual(lt.discover_transcribe_lib(str(cli)), os.path.realpath(str(explicit)))

    def test_native_load_forces_transcribe_backends_cpu_before_cdll(self):
        with tempfile.TemporaryDirectory() as d:
            model = Path(d) / "cohere.gguf"
            model.write_bytes(b"GGUF")
            seen_env = []

            def fake_cdll(path):
                seen_env.append(os.environ.get("TRANSCRIBE_BACKENDS"))
                raise RuntimeError("stop before loading fake library")

            with (
                mock.patch.dict(os.environ, {}, clear=False),
                mock.patch.object(lt, "discover_transcribe_lib", return_value="/fake/libtranscribe.so"),
                mock.patch("ctypes.CDLL", side_effect=fake_cdll),
            ):
                os.environ.pop("TRANSCRIBE_BACKENDS", None)
                os.environ.pop("MACSHELL_TRANSCRIBE_NATIVE", None)
                with self.assertRaises(RuntimeError):
                    lt.open_native_transcribe_session(str(model), "")
                self.assertEqual(seen_env, ["cpu"])
                self.assertEqual(os.environ.get("TRANSCRIBE_BACKENDS"), "cpu")


if __name__ == "__main__":
    unittest.main()
