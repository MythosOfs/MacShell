"""Item 557 AI6-Wave 6: Live Transcribe / STT hardening (atomic bind, subscribe isolation,
inotify stale-socket watch, O(T) incremental VAD frame cache, zero-LUT PCM conversion and
in-memory PCM transcription).

100% CPU-only and isolated: no GPU, no llama-server, no live microphone, no real transcription
model. Every test uses temporary directories only.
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
import unittest
from pathlib import Path
from unittest import mock

from strict_timing import STRICT_TIMING

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "MacShell", "assets")
CORE_PATH = os.path.join(ASSETS, "live_transcribe_core.py")
LIVE_TRANSCRIBE_PATH = os.path.join(ASSETS, "live-transcribe.py")


def _load_module(name: str, path: str):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


lt = _load_module("ai6_w6_live_transcribe", LIVE_TRANSCRIBE_PATH)
CORE_SRC = Path(CORE_PATH).read_text(encoding="utf-8")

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


def _connect(path: str, timeout: float = 2.0) -> socket.socket:
    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    c.settimeout(timeout)
    c.connect(path)
    return c


def _connect_retry(path: str, timeout: float = 10.0) -> socket.socket:
    deadline = time.monotonic() + timeout
    while True:
        try:
            return _connect(path)
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.005)


def _sine_pcm(seconds: float, freq: float = 220.0, amp: int = 6000) -> bytes:
    n = int(seconds * SAMPLE_RATE)
    return struct.pack(
        f"<{n}h",
        *[int(amp * math.sin(2.0 * math.pi * freq * i / SAMPLE_RATE)) for i in range(n)],
    )


class _RecordingWav:
    """Append-only 16 kHz mono WAV file the StreamingTranscriber can poll while it grows."""

    def __init__(self, path: str) -> None:
        self.path = path
        with open(path, "wb") as f:
            f.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36, b"WAVE", b"fmt ", 16, 1, 1,
                                SAMPLE_RATE, SAMPLE_RATE * 2, 2, 16, b"data", 0))

    def append(self, pcm: bytes) -> None:
        with open(self.path, "ab") as f:
            f.write(pcm)


class AtomicBindTests(unittest.TestCase):
    def test_source_has_no_unlink_then_bind_window(self):
        self.assertIn("_bind_daemon_socket", CORE_SRC)
        self.assertIn("bind_unix_listener", CORE_SRC)
        self.assertNotIn("server.bind(str(sock_path))", CORE_SRC,
                         "unlink()+bind() left a bind race window (AI6-W6)")
        # ai_core.bind_unix_listener publishes the path only after server.listen(64) succeeded.
        self.assertIn("server.listen(64)", CORE_SRC)
        self.assertEqual(CORE_SRC.count("_bind_daemon_socket(sock_path)"), 2,
                         "worker_serve and serve must both bind atomically")

    def test_bind_replaces_stale_path_atomically_and_is_immediately_connectable(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "ai6-bind.sock")
            Path(sock_path).write_text("stale", encoding="utf-8")
            stale_inode = os.stat(sock_path).st_ino
            server, bound_inode = lt._bind_daemon_socket(sock_path)
            try:
                self.assertEqual(bound_inode, os.stat(sock_path).st_ino)
                self.assertNotEqual(bound_inode, stale_inode)
                self.assertTrue(stat.S_ISSOCK(os.stat(sock_path).st_mode))
                self.assertEqual(stat.S_IMODE(os.stat(sock_path).st_mode), 0o600)
                # The listener is complete before the path is published: a connect cannot be refused.
                probe = _connect(sock_path)
                probe.close()
            finally:
                server.close()
                try:
                    os.unlink(sock_path)
                except OSError:
                    pass

    def test_hundred_parallel_connects_see_no_bind_race(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "ai6-bind100.sock")
            th = threading.Thread(
                target=lt.worker_serve,
                kwargs={"socket_path": sock_path, "idle_timeout": 10.0, "worker": _quiet_worker()},
                daemon=True,
            )
            th.start()
            _wait_for_socket(sock_path)
            errors: list = []
            ok = [0]
            barrier = threading.Barrier(100)

            def connect_once() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    c = _connect(sock_path, timeout=5.0)
                    try:
                        c.sendall(b'{"cmd":"ping"}\n')
                    finally:
                        c.close()
                    ok[0] += 1
                except OSError as err:   # EAGAIN = kernel backlog backpressure, not a bind race
                    errors.append(err)

            threads = [threading.Thread(target=connect_once) for _ in range(100)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10.0)
            races = [e for e in errors if isinstance(e, (ConnectionRefusedError, FileNotFoundError))]
            self.assertEqual(races, [], f"{len(races)} of 100 parallel connects hit the bind race window")
            self.assertEqual([e for e in errors if not isinstance(e, BlockingIOError)], [],
                             f"unexpected connect errors: {errors}")
            self.assertGreaterEqual(ok[0], 50, f"only {ok[0]}/100 parallel connects succeeded")
            c = _connect_retry(sock_path)   # the burst may still fill the backlog; the daemon has to drain it
            try:
                c.sendall(b'{"cmd":"ping"}\n')
                self.assertTrue(_read_json_line(c).get("ok"))
            finally:
                c.close()
            c = _connect_retry(sock_path)
            try:
                c.sendall(b'{"cmd":"shutdown"}\n')
                _read_json_line(c)
            finally:
                c.close()
            th.join(timeout=3.0)
            self.assertFalse(th.is_alive())


class SlowlorisAndSubscribeIsolationTests(unittest.TestCase):
    def test_request_deadline_and_subscriber_cap(self):
        self.assertEqual(lt.REQUEST_READ_TIMEOUT, 5.0)
        self.assertEqual(lt.MAX_SUBSCRIBER_CONNS, 8)

    def test_inotify_stale_socket_watch_is_wired_into_both_select_loops(self):
        self.assertEqual(CORE_SRC.count("inotify_watch_dir("), 2)
        self.assertEqual(CORE_SRC.count("drain_inotify("), 2)
        self.assertIn("socket_matches(sock_path, bound_inode)", CORE_SRC)
        self.assertEqual(CORE_SRC.count("server.setblocking(False)"), 2)

    def test_daemon_connection_threads_are_capped_and_availability_is_cached(self):
        self.assertEqual(CORE_SRC.count("conn_sem = _threading().BoundedSemaphore(32)"), 2)
        self.assertIn("daemon.status(avail=cached_avail)", CORE_SRC)

    def _serve(self, td: str, idle: float = 10.0):
        sock_path = os.path.join(td, "ai6-daemon.sock")
        lock_path = os.path.join(td, "ai6-daemon.lock")
        patches = [
            mock.patch.object(lt, "SOCKET_PATH", sock_path),
            mock.patch.object(lt, "LOCK_PATH", lock_path),
            mock.patch.object(lt, "DAEMON_IDLE_TIMEOUT", idle),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        th = threading.Thread(target=lt.serve, daemon=True)
        th.start()
        self.addCleanup(th.join, 3.0)
        _wait_for_socket(sock_path)
        return sock_path, th

    def test_half_request_is_disconnected_at_the_read_deadline(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(lt, "REQUEST_READ_TIMEOUT", 0.2):
            sock_path, th = self._serve(td)
            c = _connect(sock_path, timeout=5.0)
            try:
                c.sendall(b'{"cmd":"sta')
                with c.makefile("rb") as f:      # read() returns only once the daemon has closed the connection
                    self.assertFalse(json.loads(f.read())["ok"])
            finally:
                c.close()
                lt.request({"cmd": "shutdown"}, timeout=2.0)
                th.join(timeout=3.0)
            self.assertFalse(th.is_alive())

    def test_subscribe_streams_are_isolated_from_twelve_busy_rpc_slots(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path, th = self._serve(td)
            slow = []
            try:
                # Fill every RPC slot with a slowloris style half request (no newline).
                for _ in range(lt.MAX_CONCURRENT_CONNS):
                    c = _connect(sock_path, timeout=8.0)
                    c.sendall(b'{"cmd":"sta')
                    slow.append(c)
                time.sleep(0.10)
                # A subscribe connection must still be admitted on its own (separate) cap.
                sub = _connect(sock_path)
                try:
                    sub.sendall(b'{"cmd":"subscribe"}\n')
                    first = _read_json_line(sub)
                    self.assertEqual(first.get("type"), "event")
                    self.assertEqual(first.get("ok"), True)
                finally:
                    sub.close()
            finally:
                for c in slow:
                    c.close()
            # The RPC slots free up again once the slow clients are gone.
            deadline = time.monotonic() + 8.0
            status = None
            while time.monotonic() < deadline:
                status = lt.request({"cmd": "status"}, timeout=1.0)
                if isinstance(status, dict) and status.get("ok"):
                    break
                time.sleep(0.05)
            self.assertTrue(isinstance(status, dict) and status.get("ok"), status)
            self.assertEqual(lt.request({"cmd": "shutdown"}, timeout=2.0),
                             {"ok": True, "state": "shutdown"})
            th.join(timeout=3.0)
            self.assertFalse(th.is_alive())

    def test_subscriber_cap_is_bounded_and_reports_busy(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path, th = self._serve(td)
            subs = []
            try:
                for _ in range(lt.MAX_SUBSCRIBER_CONNS):
                    c = _connect(sock_path)
                    c.sendall(b'{"cmd":"subscribe"}\n')
                    self.assertEqual(_read_json_line(c).get("type"), "event")
                    subs.append(c)
                extra = _connect(sock_path)
                try:
                    extra.sendall(b'{"cmd":"subscribe"}\n')
                    self.assertEqual(_read_json_line(extra), {"ok": False, "error": "busy"})
                finally:
                    extra.close()
                # RPC slots stay free even with the subscriber cap exhausted.
                self.assertTrue(lt.request({"cmd": "status"}, timeout=2.0).get("ok"))
            finally:
                for c in subs:
                    c.close()
            lt.request({"cmd": "shutdown"}, timeout=2.0)
            th.join(timeout=3.0)

    def test_open_subscriber_does_not_pin_the_idle_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path, th = self._serve(td, idle=0.30)
            sub = _connect(sock_path)
            try:
                sub.sendall(b'{"cmd":"subscribe"}\n')
                self.assertEqual(_read_json_line(sub).get("type"), "event")
                th.join(timeout=3.0)
                self.assertFalse(th.is_alive(), "open subscribe stream pinned the idle shutdown")
                sub.settimeout(1.0)
                # AI7-W3: the idle shutdown says goodbye first, then the stream ends with a clean EOF.
                self.assertEqual(_read_json_line(sub), {"type": "done", "ok": True,
                                                       "idleShutdown": True, "subscribe": True})
                self.assertEqual(sub.recv(4096), b"", "subscriber did not get a clean EOF")
            finally:
                sub.close()
            self.assertFalse(os.path.exists(sock_path))

    def test_external_unlink_is_detected_by_inotify_while_a_subscriber_is_open(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path, th = self._serve(td, idle=10.0)
            sub = _connect(sock_path)
            try:
                sub.sendall(b'{"cmd":"subscribe"}\n')
                self.assertEqual(_read_json_line(sub).get("type"), "event")
                t0 = time.monotonic()
                os.unlink(sock_path)                      # external stale-socket event
                th.join(timeout=3.0)
                elapsed = time.monotonic() - t0
                self.assertFalse(th.is_alive(), "daemon ignored the external unlink (no inotify watch)")
                if STRICT_TIMING:
                    self.assertLess(elapsed, 2.0, f"stale socket detected only after {elapsed:.2f}s")
            finally:
                sub.close()


class KvCachePrefixTests(unittest.TestCase):
    def test_common_system_is_byte_identical_to_notif_ai_core(self):
        notif = _load_module("ai6_w6_notif_ai_core", os.path.join(ASSETS, "notif_ai_core.py"))
        self.assertEqual(lt.COMMON_SYSTEM, notif.COMMON_SYSTEM,
                         "SLOT_NOTIF KV-cache prefix drifted from notif-ai's COMMON_SYSTEM")

    def test_summary_messages_start_with_the_shared_system_prefix(self):
        msgs = lt.summary_messages("Transkript: hallo")
        self.assertEqual(
            msgs,
            [
                {"role": "system", "content": lt.COMMON_SYSTEM},
                {"role": "user", "content": "Transkript: hallo"},
            ],
        )

    def test_summarize_via_resident_server_sends_the_shared_prefix(self):
        sent: list = []

        class FakeCore:
            @staticmethod
            def endpoint_ok(raw):
                return (raw, 0) if str(raw).startswith("http://127.0.0.1:") else None

            @staticmethod
            def http_json(host, port, method, path, body, key, timeout):
                sent.append(body)
                return 200, {"choices": [{"message": {"content": "- Punkt A\n- Punkt B"}}]}

        real_load = lt._load

        def fake_load(stem):
            return FakeCore() if stem == "ai_core" else real_load(stem)

        with (
            mock.patch.dict(os.environ, {"MACSHELL_SUMMARY_ENDPOINT": "http://127.0.0.1:9/v1"}),
            mock.patch.object(lt, "_load", side_effect=fake_load),
        ):
            out = lt.summarize_via_resident_server("Transkript: hallo")
        self.assertEqual(out, "- Punkt A\n- Punkt B")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["messages"][0], {"role": "system", "content": lt.COMMON_SYSTEM})
        self.assertEqual(sent[0]["messages"][1]["role"], "user")
        self.assertTrue(sent[0]["cache_prompt"])


class VadIncrementalCacheTests(unittest.TestCase):
    def _streamer(self, td: str, wav: _RecordingWav) -> "lt.StreamingTranscriber":
        return lt.StreamingTranscriber(
            wav.path,
            td,
            lambda path, **kw: {"text": "chunk"},
            model="m.gguf",
            bin_path="/bin/true",
            min_chunk_s=1000.0,          # never cut: the tail keeps growing (worst case for O(T²))
            max_chunk_s=2000.0,
            poll_interval=0.01,
        )

    def test_frame_cache_only_computes_new_frames(self):
        with tempfile.TemporaryDirectory() as td:
            wav = _RecordingWav(os.path.join(td, "rec.wav"))
            st = self._streamer(td, wav)
            blocks = [_sine_pcm(0.5)] * 60         # 30 s of audio in 0.5 s increments
            calls: list = []
            real = lt.frames_rms

            def counting(samples, frame_samples):
                calls.append(len(samples))
                return real(samples, frame_samples)

            with mock.patch.object(lt, "frames_rms", side_effect=counting):
                for block in blocks:
                    wav.append(block)
                    st._drain_ready_chunks()
            total_samples = sum(len(b) // 2 for b in blocks)
            self.assertEqual(sum(calls), total_samples, "frames were recomputed (O(T²) rescan)")
            self.assertEqual(st._pcm_reads, len(blocks) * len(blocks[0]),
                             "PCM was reread from disk instead of reading only new bytes")
            self.assertEqual(len(st._vad_rms), total_samples // FRAME_SAMPLES)

    def test_cached_rms_matches_a_full_rescan(self):
        with tempfile.TemporaryDirectory() as td:
            wav = _RecordingWav(os.path.join(td, "rec.wav"))
            st = self._streamer(td, wav)
            for _ in range(6):
                wav.append(_sine_pcm(0.25))
                st._drain_ready_chunks()
            tail = bytes(st._vad_buf)
            self.assertEqual(st._vad_rms, lt.pcm_frame_rms(tail, FRAME_SAMPLES))
            self.assertEqual(
                lt.find_vad_cut_point(tail, sample_rate=SAMPLE_RATE, rms=st._vad_rms),
                lt.find_vad_cut_point(tail, sample_rate=SAMPLE_RATE),
            )

    def test_cursor_advance_keeps_the_frame_grid_aligned(self):
        with tempfile.TemporaryDirectory() as td:
            wav = _RecordingWav(os.path.join(td, "rec.wav"))
            st = self._streamer(td, wav)
            wav.append(_sine_pcm(2.0))
            st._append_new_pcm()
            self.assertGreater(len(st._vad_rms), 10)
            for advance in (FRAME_BYTES * 3, FRAME_BYTES * 10 + 2, FRAME_BYTES * 7 + 480 * 2 * 1):
                st._advance_cursor(advance)
                self.assertEqual(st._vad_rms, lt.pcm_frame_rms(bytes(st._vad_buf), FRAME_SAMPLES))

    def test_two_minutes_of_vad_polling_is_o_of_t(self):
        with tempfile.TemporaryDirectory() as td:
            wav = _RecordingWav(os.path.join(td, "rec.wav"))
            st = self._streamer(td, wav)
            blocks = [_sine_pcm(0.5)] * 240        # 120 s: the O(T²) rescan grows quadratically, the poll loop linearly
            lt.pcm_frame_rms(bytes(blocks[0]), FRAME_SAMPLES)   # warm the SIMD/lazy caches outside both timings
            t0 = time.monotonic()
            for block in blocks:
                wav.append(block)
                st._drain_ready_chunks()
            incremental = time.monotonic() - t0
            t0 = time.monotonic()
            for i in range(1, len(blocks) + 1):
                lt.pcm_frame_rms(bytes(blocks[0]) * i, FRAME_SAMPLES)   # the old O(T²) pattern
            rescan = time.monotonic() - t0
            if STRICT_TIMING:
                self.assertLess(incremental * 4.0, rescan,
                                f"incremental VAD {incremental * 1000:.1f}ms vs rescan {rescan * 1000:.1f}ms")


class ZeroLutPcmTests(unittest.TestCase):
    def test_conversion_matches_the_reference_scaling_exactly(self):
        values = [-32768, -32767, -12345, -1, 0, 1, 2, 1000, 32766, 32767, -256, 256]
        raw = struct.pack(f"<{len(values)}h", *values)
        arr, n = lt._pcm_s16le_to_f32(raw, ctypes)
        self.assertEqual(n, len(values))
        got = list(arr)
        want = [struct.unpack("<f", struct.pack("<f", v / 32768.0))[0] for v in values]
        self.assertEqual(got, want)

    def test_ten_seconds_of_pcm_convert_without_a_lut_budget(self):
        pcm = _sine_pcm(10.0)
        t0 = time.monotonic()
        arr, n = lt._pcm_s16le_to_f32(pcm, ctypes)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertEqual(n, len(pcm) // 2)
        self.assertAlmostEqual(arr[0], struct.unpack("<h", pcm[:2])[0] / 32768.0, places=7)
        if STRICT_TIMING:
            self.assertLess(elapsed_ms, 60.0, f"10 s PCM conversion took {elapsed_ms:.1f}ms")

    def test_edge_lengths_are_handled(self):
        empty, n = lt._pcm_s16le_to_f32(b"", ctypes)
        self.assertEqual(n, 0)
        self.assertEqual(len(empty), 0)
        arr, n = lt._pcm_s16le_to_f32(b"\x01\x00\x02", ctypes)   # odd trailing byte is dropped
        self.assertEqual(n, 1)
        self.assertAlmostEqual(arr[0], 1.0 / 32768.0, places=9)


class _FakeNative:
    def __init__(self) -> None:
        self.calls: list = []
        self.threads = 1

    def transcribe(self, wav_path="", language="auto", timeout=300.0, allow_empty=False, pcm=None):
        self.calls.append({"wav_path": wav_path, "pcm": pcm})
        return {"text": "hallo welt", "realtime": None}


class _FakeWrappedLib:
    """Minimal transcribe.cpp C API stand-in: records the float PCM handed to transcribe_run."""

    def __init__(self) -> None:
        self.seen: list = []
        self.lib = self

    # transcribe.cpp surface used by _NativeTranscribeSession
    def transcribe_status_string(self, _status):
        return b"status"

    def transcribe_run_params_init(self, _rp):
        return None

    def transcribe_run(self, _session, pcm, n, _rp):
        self.seen.append([float(pcm[i]) for i in range(min(n, 4))])
        self.seen.append(n)
        return 0

    def transcribe_full_text(self, _session):
        return b" in memory "

    def transcribe_session_free(self, _sess):
        return None

    def transcribe_model_free(self, _model):
        return None


class _RunParams(ctypes.Structure):
    _fields_ = [("task", ctypes.c_int), ("timestamps", ctypes.c_int), ("language", ctypes.c_char_p)]


class InMemoryPcmTests(unittest.TestCase):
    def test_native_session_transcribes_pcm_without_any_wav_file(self):
        lib = _FakeWrappedLib()
        session = lt._NativeTranscribeSession(
            {"lib": lib, "ctypes": ctypes, "RunParams": _RunParams},
            model=None,
            session=None,
            threads=1,
        )
        pcm = struct.pack("<4h", 0, 16384, -16384, 32767)
        res = session.transcribe(pcm=pcm)
        self.assertEqual(res, {"text": "in memory", "realtime": None})
        self.assertEqual(lib.seen[1], 4)
        self.assertAlmostEqual(lib.seen[0][1], 0.5, places=7)

    def test_native_session_still_accepts_a_wav_path(self):
        lib = _FakeWrappedLib()
        session = lt._NativeTranscribeSession(
            {"lib": lib, "ctypes": ctypes, "RunParams": _RunParams},
            model=None,
            session=None,
            threads=1,
        )
        with tempfile.TemporaryDirectory() as td:
            wav_path = os.path.join(td, "c.wav")
            lt.write_pcm_wav(wav_path, struct.pack("<4h", 0, 100, 200, 300))
            self.assertEqual(session.transcribe(wav_path)["text"], "in memory")
        self.assertEqual(lib.seen[1], 4)

    def test_model_session_uses_pcm_directly_and_never_writes_a_wav(self):
        fake = _FakeNative()
        sess = lt.SttModelSession(loader=lambda *a: {}, runner=None, max_slots=2)
        key = ("in-memory.gguf", "/bin/true", False, None)
        sess._slots[key] = {"handle": fake, "native": fake, "active_threads": 1,
                            "backend": "ctypes", "mm": None, "fd": None}
        sess._sync_active(key)
        with mock.patch.object(lt, "write_pcm_wav", side_effect=AssertionError("no chunk WAV expected")):
            out = sess.transcribe("", model=key[0], bin_path=key[1], nano=False, pcm=b"\x00\x01" * 10)
        self.assertEqual(out["text"], "hallo welt")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0]["pcm"], b"\x00\x01" * 10)

    def test_stream_chunk_hands_pcm_to_the_worker_without_a_disk_wav(self):
        class FakeWorker:
            def __init__(self) -> None:
                self.calls: list = []

            def ensure_running(self, wait: float = 4.0) -> bool:
                return True

            def transcribe(self, wav_path="", **kw):
                self.calls.append({"wav_path": wav_path, **kw})
                return {"ok": True, "text": "hallo"}

        with tempfile.TemporaryDirectory() as td:
            worker = FakeWorker()
            wav_path = os.path.join(td, "rec.wav")
            lt.write_pcm_wav(wav_path, struct.pack("<4h", 0, 1, 2, 3))
            st = lt.StreamingTranscriber(wav_path, td, lambda path, **kw: {"text": "wav"},
                                         model="m.gguf", bin_path="/bin/true",
                                         worker_client=worker)
            with mock.patch.object(lt, "write_pcm_wav", side_effect=AssertionError("no disk WAV")):
                st._transcribe_pcm_chunk(b"\x00\x02" * 32, had_overlap=False)
            self.assertEqual(st.transcript, "hallo")
            self.assertEqual(worker.calls[0]["pcm"], b"\x00\x02" * 32)
            self.assertEqual(worker.calls[0]["wav_path"], "")
            self.assertEqual(sorted(os.listdir(td)), ["rec.wav"])

    def test_stream_chunk_falls_back_to_a_wav_for_runner_backends(self):
        seen: list = []

        def runner_transcribe(path, **kw):
            seen.append(os.path.exists(path))
            return {"text": "vom wav"}

        with tempfile.TemporaryDirectory() as td:
            wav_path = os.path.join(td, "rec.wav")
            lt.write_pcm_wav(wav_path, struct.pack("<4h", 0, 1, 2, 3))
            st = lt.StreamingTranscriber(wav_path, td, runner_transcribe,
                                         model="m.gguf", bin_path="/bin/true")
            st._transcribe_pcm_chunk(b"\x00\x02" * 32, had_overlap=False)
            self.assertEqual(st.transcript, "vom wav")
            self.assertEqual(seen, [True], "the WAV must exist while the runner reads it")
            self.assertEqual(sorted(os.listdir(td)), ["rec.wav"], "chunk WAV was not cleaned up")

    def test_worker_protocol_carries_base64_pcm_and_keeps_the_wav_contract(self):
        recorded: dict = {}

        class FakeSession:
            def transcribe(self, wav_path="", **kw):
                recorded.update({"wav_path": wav_path, **kw})
                return {"text": "pcm-ok"}

        worker = lt.SttWorker(session=FakeSession(), idle_timeout=5.0)
        pcm = b"\x00\x01" * 8
        resp, stop = worker.handle({"cmd": "transcribe", "pcmB64": lt._encode_pcm_b64(pcm)})
        self.assertFalse(stop)
        self.assertTrue(resp.get("ok"))
        self.assertEqual(recorded["pcm"], pcm)
        self.assertEqual(recorded["wav_path"], "")

        recorded.clear()
        resp, _stop = worker.handle({"cmd": "transcribe", "wavPath": "/tmp/x.wav"})
        self.assertTrue(resp.get("ok"))
        self.assertEqual(recorded["wav_path"], "/tmp/x.wav")
        self.assertIsNone(recorded["pcm"])

        bad, _stop = worker.handle({"cmd": "transcribe", "pcmB64": "!!!not-base64!!!"})
        self.assertFalse(bad.get("ok"))

    def test_worker_client_sends_pcm_instead_of_a_wav_path(self):
        client = lt.SttWorkerClient(socket_path="/nonexistent.sock")
        payloads: list = []

        def fake_request(payload, timeout=5.0):
            payloads.append(payload)
            return {"ok": True, "text": "ok"}

        with mock.patch.object(client, "request", side_effect=fake_request):
            client.transcribe(model="m", pcm=b"\x01\x02" * 4)
            client.transcribe("/tmp/x.wav", model="m")
        self.assertEqual(lt._decode_pcm_b64(payloads[0]["pcmB64"]), b"\x01\x02" * 4)
        self.assertNotIn("wavPath", payloads[0])
        self.assertEqual(payloads[1]["wavPath"], "/tmp/x.wav")
        self.assertNotIn("pcmB64", payloads[1])


if __name__ == "__main__":
    unittest.main()
