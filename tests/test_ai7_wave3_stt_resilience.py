"""Item 563 AI7-Wave 3: Live Transcribe resilience (inotify fd ownership, idle-shutdown handshake,
empty-EOF retry, zero-copy VAD hot path, persistent pread fd, availability cache, QML accent cache).

100% CPU-only and isolated: no GPU, no llama-server, no live microphone, no real transcription
model. Every test uses temporary directories and socket paths only.
"""

from __future__ import annotations

import ctypes
import importlib.machinery
import importlib.util
import json
import math
import os
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

from strict_timing import STRICT_TIMING

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "MacShell", "assets")
CORE_PATH = os.path.join(ASSETS, "live_transcribe_core.py")
LIVE_TRANSCRIBE_PATH = os.path.join(ASSETS, "live-transcribe.py")
POPOVER_PATH = os.path.join(REPO, "MacShell", "LiveTranscribePopover.qml")


def _load_module(name: str, path: str):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


lt = _load_module("ai7_w3_live_transcribe", LIVE_TRANSCRIBE_PATH)
CORE_SRC = Path(CORE_PATH).read_text(encoding="utf-8")
POPOVER_SRC = Path(POPOVER_PATH).read_text(encoding="utf-8")

SAMPLE_RATE = 16000
FRAME_SAMPLES = max(1, int(SAMPLE_RATE * lt.STREAM_VAD_FRAME_MS / 1000))
FRAME_BYTES = FRAME_SAMPLES * 2


def _quiet_worker():
    return lt.SttWorker(
        session=lt.SttModelSession(
            loader=lambda *a: {},
            runner=lambda *a, **k: {"text": "ok"},
            max_slots=2,
        ),
        idle_timeout=5.0,
    )


def _wait_for_socket(path: str, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + (timeout if STRICT_TIMING else timeout * 4.0)
    while time.monotonic() < deadline:
        try:
            if stat.S_ISSOCK(os.stat(path).st_mode):
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    probe.settimeout(0.2 if STRICT_TIMING else 1.0)
                    probe.connect(path)
                    return
                finally:
                    probe.close()
        except OSError:
            pass
        time.sleep(0.005)
    raise AssertionError(f"socket did not appear: {path}")


def _wait_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + (timeout if STRICT_TIMING else timeout * 4.0)
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


def _connect(path: str, timeout: float = 2.0) -> socket.socket:
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(timeout if STRICT_TIMING else timeout * 4.0)
    c.connect(path)
    return c


def _read_json_line(sock: socket.socket) -> dict:
    return json.loads(lt._recv_line(sock, limit=1 << 20))


def _sine_pcm(seconds: float, freq: float = 220.0, amp: int = 6000) -> bytes:
    n = int(seconds * SAMPLE_RATE)
    return struct.pack(
        f"<{n}h",
        *[int(amp * math.sin(2.0 * math.pi * freq * i / SAMPLE_RATE)) for i in range(n)],
    )


class _RecordingWav:
    def __init__(self, path: str) -> None:
        self.path = path
        with open(path, "wb") as f:
            f.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36, b"WAVE", b"fmt ", 16, 1, 1,
                                SAMPLE_RATE, SAMPLE_RATE * 2, 2, 16, b"data", 0))

    def append(self, pcm: bytes) -> None:
        with open(self.path, "ab") as f:
            f.write(pcm)


class InotifyFdOwnershipTests(unittest.TestCase):
    def test_ten_worker_serve_cycles_leak_no_fds(self):
        with tempfile.TemporaryDirectory() as td:
            baseline = len(os.listdir("/proc/self/fd"))
            for idx in range(10):
                sock_path = os.path.join(td, f"w3-fd-{idx}.sock")
                th = threading.Thread(
                    target=lt.worker_serve,
                    kwargs={"socket_path": sock_path, "idle_timeout": 10.0, "worker": _quiet_worker()},
                    daemon=True,
                )
                th.start()
                _wait_for_socket(sock_path)
                client = _connect(sock_path)
                try:
                    client.sendall(b'{"cmd":"shutdown"}\n')
                    self.assertTrue(_read_json_line(client).get("ok"))
                finally:
                    client.close()
                th.join(timeout=5.0 if STRICT_TIMING else 20.0)
                self.assertFalse(th.is_alive(), f"worker_serve cycle {idx} hung on shutdown")
                self.assertTrue(_wait_until(lambda: not os.path.exists(sock_path), timeout=2.0),
                                f"worker socket {idx} was not unlinked")
            self.assertTrue(_wait_until(lambda: len(os.listdir("/proc/self/fd")) == baseline, timeout=3.0),
                            f"fd leak: {baseline} before, {len(os.listdir('/proc/self/fd'))} after 10 cycles")

    def test_close_ino_is_idempotent_in_both_servers(self):
        self.assertEqual(CORE_SRC.count("def close_ino()"), 2,
                         "worker_serve and serve must both own an idempotent close_ino() closure")
        self.assertEqual(CORE_SRC.count("ino_ref[0] = int(ino_fd)"), 2)
        self.assertGreaterEqual(CORE_SRC.count("close_ino()"), 6)


class IdleShutdownHandshakeTests(unittest.TestCase):
    def _serve(self, td: str, idle: float, env_idle: str = ""):
        sock_path = os.path.join(td, "w3-idle.sock")
        lock_path = os.path.join(td, "w3-idle.lock")
        patches = [
            mock.patch.object(lt, "SOCKET_PATH", sock_path),
            mock.patch.object(lt, "LOCK_PATH", lock_path),
            mock.patch.object(lt, "DAEMON_IDLE_TIMEOUT", idle),
            mock.patch.dict(os.environ, {"MACSHELL_TRANSCRIBE_IDLE": env_idle} if env_idle else {}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        th = threading.Thread(target=lt.serve, daemon=True)
        th.start()
        _wait_for_socket(sock_path)
        return sock_path, th

    def test_open_subscriber_gets_clean_idle_shutdown_done_line(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path, th = self._serve(td, idle=10.0, env_idle="0.15")
            sub = _connect(sock_path)
            try:
                sub.sendall(b'{"cmd":"subscribe"}\n')
                self.assertEqual(_read_json_line(sub).get("type"), "event")
                sub.settimeout(3.0 if STRICT_TIMING else 12.0)
                done = _read_json_line(sub)
                self.assertEqual(done, {"type": "done", "ok": True, "idleShutdown": True,
                                        "subscribe": True})
                th.join(timeout=3.0 if STRICT_TIMING else 12.0)
                self.assertFalse(th.is_alive(), "idle shutdown did not finish with a subscriber open")
                self.assertFalse(os.path.exists(sock_path), "socket path outlived the daemon")
            finally:
                sub.close()

    def test_start_after_idle_shutdown_respawns_seamlessly(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path, th = self._serve(td, idle=10.0, env_idle="0.12")
            sub = _connect(sock_path)
            try:
                sub.sendall(b'{"cmd":"subscribe"}\n')
                self.assertEqual(_read_json_line(sub).get("type"), "event")
                sub.settimeout(3.0 if STRICT_TIMING else 12.0)
                self.assertEqual(_read_json_line(sub).get("idleShutdown"), True)
            finally:
                sub.close()
            th.join(timeout=3.0 if STRICT_TIMING else 12.0)
            self.assertFalse(th.is_alive())

            respawned: list = []

            def fake_spawn() -> bool:
                new_th = threading.Thread(target=lt.serve, daemon=True)
                new_th.start()
                respawned.append(new_th)
                try:
                    _wait_for_socket(lt.SOCKET_PATH, timeout=3.0)
                except AssertionError:
                    return False
                return True

            with mock.patch.object(lt, "_spawn_daemon", side_effect=fake_spawn), \
                    mock.patch.object(lt.Daemon, "start",
                                      return_value={"ok": True, "state": "recording"}) as start_mock:
                resp = lt._client_with_daemon({"cmd": "start", "source": "mic"}, 2.0 if STRICT_TIMING else 8.0)
            self.assertTrue(resp.get("ok"), f"start after idle shutdown failed: {resp}")
            self.assertTrue(start_mock.called, "the respawned daemon never handled start")
            for new_th in respawned:
                new_th.join(timeout=3.0 if STRICT_TIMING else 12.0)

    def test_empty_eof_triggers_exactly_one_transparent_retry(self):
        first_peer = socket.socketpair()
        second_peer = socket.socketpair()
        try:
            first_peer[1].close()                       # immediate empty EOF on the first connect
            second_peer[1].sendall(b'{"ok":true,"state":"recording"}\n')
            second_peer[1].close()
            opens: list = []

            class _FakeAc:
                def open_unix(self, path, payload, timeout):
                    opens.append(path)
                    return first_peer[0] if len(opens) == 1 else second_peer[0]

                def with_daemon(self, call, spawn):
                    return call()

            class _FakeClient:
                def __init__(self):
                    self.line = None
                    self.failure = None

                def open(self, connect, rid, final, failure, timeout):
                    sock = connect()
                    buf = b""
                    while b"\n" not in buf:
                        chunk = sock.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                    sock.close()
                    if b"\n" in buf:
                        self.line = json.loads(buf.split(b"\n")[0])
                    else:
                        self.failure = failure

                def write(self, obj):
                    pass

            client = _FakeClient()
            with mock.patch.object(lt, "_load", return_value=_FakeAc()):
                lt._client_request({"cmd": "start", "id": 7}, client)
            self.assertEqual(len(opens), 2, "empty EOF was not retried exactly once")
            self.assertEqual(client.line, {"ok": True, "state": "recording"})
        finally:
            for s in first_peer + second_peer:
                try:
                    s.close()
                except OSError:
                    pass

    def test_spawn_daemon_uses_small_adaptive_backoff(self):
        self.assertIn("delay = 0.005", CORE_SRC)
        self.assertIn("delay = min(0.02, delay * 2)", CORE_SRC)
        self.assertNotIn("time.sleep(0.05)\n    return False", CORE_SRC)


class ZeroCopyAudioTests(unittest.TestCase):
    def _streamer(self, td: str, wav_path: str, **kw) -> "lt.StreamingTranscriber":
        params = dict(model="m.gguf", bin_path="/bin/true", min_chunk_s=1000.0,
                      max_chunk_s=2000.0, poll_interval=0.01)
        params.update(kw)
        return lt.StreamingTranscriber(wav_path, td, lambda path, **k: {"text": "chunk"}, **params)

    def test_pcm_conversion_peak_below_one_mib_for_ten_seconds(self):
        frames = _sine_pcm(10.0)
        c = ctypes
        tracemalloc.start()
        try:
            arr, n = lt._pcm_s16le_to_f32(frames, c)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(n, len(frames) // 2)
        self.assertLess(peak, 1.0 * 1024 * 1024, f"conversion peak {peak / 1024:.0f} KiB exceeds 1 MiB")
        self.assertAlmostEqual(arr[0], 0.0, places=3)

    def test_poll_ticks_without_cut_never_copy_the_whole_tail(self):
        with tempfile.TemporaryDirectory() as td:
            wav = _RecordingWav(os.path.join(td, "rec.wav"))
            st = self._streamer(td, wav.path)
            seen: list = []
            real = lt.find_vad_cut_point

            def spy(pcm, **kw):
                seen.append(pcm)
                return real(pcm, **kw)

            with mock.patch.object(lt, "find_vad_cut_point", side_effect=spy):
                for _ in range(30):
                    wav.append(_sine_pcm(0.1))
                    st._drain_ready_chunks()
            self.assertEqual(len(seen), 30)
            for pcm in seen:
                self.assertIs(pcm, st._vad_buf,
                              "a poll tick copied the whole VAD tail with bytes() instead of passing the buffer")
            self.assertNotIn("tail = bytes(self._vad_buf)", CORE_SRC)

    def test_finalize_runs_no_extra_pcm_frame_rms_scan(self):
        with tempfile.TemporaryDirectory() as td:
            wav = _RecordingWav(os.path.join(td, "rec.wav"))
            pcm = _sine_pcm(0.5)
            wav.append(pcm)
            st = self._streamer(td, wav.path)
            self.assertEqual(st._append_new_pcm(), len(pcm))
            st.chunks_processed = 1
            st.transcript = "hello"
            with mock.patch.object(lt, "pcm_frame_rms", side_effect=AssertionError("extra full rescan")):
                res = st.finalize()
            self.assertTrue(res.get("streamed"), res)
            self.assertTrue(res.get("text", "").startswith("hello"), res)

    def test_persistent_wav_fd_is_closed_by_abort_and_finalize(self):
        for method in ("abort", "finalize"):
            with tempfile.TemporaryDirectory() as td:
                wav = _RecordingWav(os.path.join(td, "rec.wav"))
                wav.append(_sine_pcm(0.1))
                st = self._streamer(td, wav.path)
                fd = st._wav_read_fd()
                self.assertGreaterEqual(fd, 0)
                getattr(st, method)()
                self.assertEqual(st._wav_fd, -1, f"{method}() left _wav_fd open")
                with self.assertRaises(OSError):
                    os.fstat(fd)
                # idempotent second close must not raise
                st._close_wav_fd()

    def test_zero_copy_frame_cache_matches_full_rescan(self):
        with tempfile.TemporaryDirectory() as td:
            wav = _RecordingWav(os.path.join(td, "rec.wav"))
            st = self._streamer(td, wav.path)
            for _ in range(4):
                wav.append(_sine_pcm(0.25))
                st._drain_ready_chunks()
            self.assertEqual(st._vad_rms, lt.pcm_frame_rms(bytes(st._vad_buf), FRAME_SAMPLES))


class AvailabilityCacheTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, lt, "_AVAIL_CACHE", {"key": None, "at": 0.0, "exists": {}})

    def test_nano_only_environment_reports_available(self):
        with tempfile.TemporaryDirectory() as td:
            bina = os.path.join(td, "transcribe-cli")
            nano = os.path.join(td, "nano.gguf")
            Path(bina).write_text("", encoding="utf-8")
            Path(nano).write_text("", encoding="utf-8")
            missing = os.path.join(td, "missing-q4.gguf")
            with mock.patch.object(lt, "TRANSCRIBE_BIN", bina), \
                    mock.patch.object(lt, "TRANSCRIBE_MODEL", missing), \
                    mock.patch.object(lt, "TRANSCRIBE_NANO_MODEL", nano), \
                    mock.patch.object(lt, "SUMMARY_BIN", os.path.join(td, "nope1")), \
                    mock.patch.object(lt, "SUMMARY_MODEL", os.path.join(td, "nope2")), \
                    mock.patch.dict(os.environ, {"MACSHELL_SUMMARY_ENDPOINT": ""}):
                lt._AVAIL_CACHE.update({"key": None, "at": 0.0, "exists": {}})
                self.assertTrue(lt.availability()["available"], "nano-only setup must count as available")
                self.assertFalse(lt.availability()["summaryAvailable"])

    def test_cache_is_keyed_by_paths_so_changes_never_go_stale(self):
        with tempfile.TemporaryDirectory() as td:
            bina = os.path.join(td, "transcribe-cli")
            model_a = os.path.join(td, "a.gguf")
            model_b = os.path.join(td, "b.gguf")
            Path(bina).write_text("", encoding="utf-8")
            Path(model_a).write_text("", encoding="utf-8")
            with mock.patch.object(lt, "TRANSCRIBE_BIN", bina), \
                    mock.patch.object(lt, "TRANSCRIBE_MODEL", model_a), \
                    mock.patch.object(lt, "TRANSCRIBE_NANO_MODEL", os.path.join(td, "nano.gguf")):
                lt._AVAIL_CACHE.update({"key": None, "at": 0.0, "exists": {}})
                self.assertTrue(lt.availability()["available"])
                lt.TRANSCRIBE_MODEL = model_b      # path switch inside the 1 s TTL
                self.assertFalse(lt.availability()["available"],
                                 "path change served a stale cached stat result")
                Path(model_b).write_text("", encoding="utf-8")
                lt._AVAIL_CACHE["at"] = 0.0        # force the short TTL to expire
                self.assertTrue(lt.availability()["available"])


class PopoverAccentTests(unittest.TestCase):
    def test_accent_color_is_computed_once_and_reused(self):
        self.assertLessEqual(POPOVER_SRC.count("Qt.color("), 1,
                             "Qt.color() must be evaluated once and cached in _accentColor")
        self.assertIn("readonly property color _accentColor: Qt.color(_pal.accent)", POPOVER_SRC)
        self.assertIn("txPop._accentColor.r", POPOVER_SRC)


if __name__ == "__main__":
    unittest.main()
