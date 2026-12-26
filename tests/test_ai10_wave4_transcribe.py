"""AI10-B4 regressions: reaped daemon spawn, strided VAD cut parity, recv_into read_exact, zero-copy frames_rms."""

from __future__ import annotations

import array
import importlib.machinery
import importlib.util
import math
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from strict_timing import STRICT_TIMING

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "MacShell", "assets")
LIVE_TRANSCRIBE_PATH = os.path.join(ASSETS, "live-transcribe.py")
BUILD_SCRIPT = os.path.join(REPO, "scripts", "build-vec-accel.sh")


def _load_module(name: str, path: str):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


lt = _load_module("ai10_b4_live_transcribe", LIVE_TRANSCRIBE_PATH)


def _reference_vad_cut(pcm_bytes, rms, sample_rate=16000, min_chunk_s=1.6, max_chunk_s=5.5,
                       silence_ms=240, base_threshold=350.0):
    frame_s = 0.03
    frame_samples = max(1, int(sample_rate * frame_s))
    frame_bytes = frame_samples * 2
    min_f = max(1, int(min_chunk_s / frame_s))
    max_f = min(len(rms), max(min_f + 1, int(max_chunk_s / frame_s)))
    if len(rms) <= min_f:
        return None
    min_sil_frames = max(2, int(silence_ms / 30))
    full = rms[:max_f]
    ordered = sorted(full)
    p20 = ordered[int(len(full) * 0.20)]
    p85 = ordered[int(len(full) * 0.85)]
    thr = base_threshold if p85 <= 120.0 else max(180.0, min(base_threshold * 2.5, p20 + 0.18 * (p85 - p20)))
    run = 0
    best_mid = None
    best_len = 0
    for idx in range(min_f, max_f):
        if rms[idx] < thr:
            run += 1
        else:
            if run >= min_sil_frames and run > best_len:
                best_len = run
                best_mid = idx - run // 2
            run = 0
    if run >= min_sil_frames and run > best_len:
        best_mid = max_f - run // 2
    if best_mid is not None:
        return best_mid * frame_bytes, False
    total_s = len(pcm_bytes) / float(sample_rate * 2)
    if total_s >= max_chunk_s:
        lo = max(min_f, max_f - max(1, int(1.5 / frame_s)))
        best = min(range(lo, max_f), key=lambda k: rms[k])
        return best * frame_bytes, True
    return None


class SpawnedDaemonReapTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lt._SPAWNED_DAEMONS.clear)

    def test_reap_polls_drops_dead_and_keeps_alive(self):
        class FakeProc:
            def __init__(self, rc=None, error=None):
                self.rc = rc
                self.error = error
                self.polls = 0

            def poll(self):
                self.polls += 1
                if self.error is not None:
                    raise self.error
                return self.rc

        dead = FakeProc(rc=0)
        alive = FakeProc(rc=None)
        failed = FakeProc(error=OSError("gone"))
        with lt._SPAWNED_DAEMONS_LOCK:
            lt._SPAWNED_DAEMONS[:] = [dead, alive, failed]
        lt._reap_spawned_daemons()
        self.assertEqual(dead.polls, 1)
        self.assertEqual(alive.polls, 1)
        self.assertEqual(failed.polls, 1)
        self.assertEqual(lt._SPAWNED_DAEMONS, [alive])
        alive.rc = 1
        lt._reap_spawned_daemons()
        self.assertEqual(lt._SPAWNED_DAEMONS, [])

    def test_real_finished_process_is_reaped_without_zombie(self):
        proc = subprocess.Popen([sys.executable, "-B", "-c", "pass"])
        self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
        deadline = time.monotonic() + 5.0
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertIsNotNone(proc.returncode)
        with lt._SPAWNED_DAEMONS_LOCK:
            lt._SPAWNED_DAEMONS[:] = [proc]
        lt._reap_spawned_daemons()
        self.assertEqual(lt._SPAWNED_DAEMONS, [])
        self.assertIsNotNone(proc.returncode)

    def test_spawn_reaps_old_handles_before_starting_and_tracks_new_proc(self):
        events = []

        class FakeProc:
            def poll(self):
                return 0

        new_proc = FakeProc()

        def fake_popen(*args, **kwargs):
            events.append("popen")
            return new_proc

        fake_subprocess = types.SimpleNamespace(Popen=fake_popen, DEVNULL=subprocess.DEVNULL)

        def fake_reap():
            events.append("reap")
            lt._SPAWNED_DAEMONS.clear()

        with mock.patch.object(lt, "_reap_spawned_daemons", side_effect=fake_reap), \
                mock.patch.object(lt, "_subprocess", return_value=fake_subprocess), \
                mock.patch.object(lt, "request", return_value={"ok": True}):
            self.assertTrue(lt._spawn_daemon())
        self.assertEqual(events, ["reap", "popen"])
        self.assertEqual(lt._SPAWNED_DAEMONS, [new_proc])


class StridedVadTests(unittest.TestCase):
    def _strided_threshold(self, rms, base=350.0):
        ordered = sorted(rms[0:len(rms):max(1, len(rms) // 64)])
        p20 = ordered[int(len(ordered) * 0.20)]
        p85 = ordered[int(len(ordered) * 0.85)]
        if p85 <= 120.0:
            return base
        return max(180.0, min(base * 2.5, p20 + 0.18 * (p85 - p20)))

    def test_adaptive_threshold_uses_64_strided_samples(self):
        for n in (1, 17, 63, 64, 65, 183, 2000, 3000):
            rms = [float((i * 37) % 900) + (i % 13) for i in range(n)]
            self.assertEqual(lt._adaptive_vad_threshold(rms), self._strided_threshold(rms), f"n={n}")
        self.assertEqual(lt._adaptive_vad_threshold([0.0] * 100), 350.0)
        self.assertEqual(lt._adaptive_vad_threshold([]), 350.0)

    def test_short_window_under_64_frames_matches_full_sort_cut(self):
        rms = [1500.0] * 12 + [40.0] * 10 + [1500.0] * 8
        self.assertLess(len(rms), 64)
        pcm = b"\x00\x00" * (len(rms) * 480)
        got = lt.find_vad_cut_point(pcm, min_chunk_s=0.3, max_chunk_s=1.0, rms=rms)
        ref = _reference_vad_cut(pcm, rms, min_chunk_s=0.3, max_chunk_s=1.0)
        self.assertEqual(got, ref)
        self.assertEqual(got, (17 * 960, False))

    def test_sixty_second_window_cut_parity(self):
        rms = []
        for i in range(2000):
            phase = i % 100
            if 60 <= phase < 80:
                rms.append(20.0 + (i % 3) * 5.0)
            else:
                rms.append(800.0 + (i % 7) * 50.0)
        pcm = b"\x00\x00" * (16000 * 60)
        got = lt.find_vad_cut_point(pcm, rms=rms)
        ref = _reference_vad_cut(pcm, rms)
        self.assertEqual(got, ref)
        self.assertIsNotNone(got)
        self.assertFalse(got[1])

    def test_sixty_second_no_silence_uses_max_chunk_fallback_parity(self):
        rms = [5000.0] * 2000
        rms[150] = 5.0
        pcm = b"\x00\x00" * (16000 * 60)
        got = lt.find_vad_cut_point(pcm, rms=rms)
        ref = _reference_vad_cut(pcm, rms)
        self.assertEqual(got, ref)
        self.assertIsNotNone(got)
        self.assertTrue(got[1])


class LineReaderReadExactTests(unittest.TestCase):
    def test_buffered_prefix_and_split_socket_payload(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        payload = bytes((i * 29 + 3) & 0xFF for i in range(4096))
        reader = lt._LineReader(limit=1024)
        reader._buf = bytearray(payload[:700])

        def send_rest():
            for off in range(700, len(payload), 333):
                a.sendall(payload[off:off + 333])
                time.sleep(0.002)

        sender = threading.Thread(target=send_rest, daemon=True)
        sender.start()
        got = reader.read_exact(b, len(payload), read_timeout=5.0)
        sender.join(timeout=5.0)
        self.assertFalse(sender.is_alive())
        self.assertIsInstance(got, bytearray)
        self.assertEqual(got, payload)
        self.assertEqual(bytes(reader._buf), b"")

    def test_fully_buffered_read_leaves_pipelined_tail(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        payload = b"binary-payload-1234"
        reader = lt._LineReader(limit=1024)
        reader._buf = bytearray(payload + b"NEXT-LINE\n")
        got = reader.read_exact(b, len(payload), read_timeout=0.5)
        self.assertIsInstance(got, bytearray)
        self.assertEqual(got, payload)
        self.assertEqual(bytes(reader._buf), b"NEXT-LINE\n")

    def test_eof_after_partial_payload_raises_eof_error(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        reader = lt._LineReader(limit=1024)
        reader._buf = bytearray(b"abc")
        a.sendall(b"de")
        a.close()
        with self.assertRaises(EOFError):
            reader.read_exact(b, 10, read_timeout=1.0)

    def test_immediate_eof_raises_eof_error(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.close()
        reader = lt._LineReader(limit=1024)
        with self.assertRaises(EOFError):
            reader.read_exact(b, 4, read_timeout=1.0)

    def test_timeout_is_monotonic_and_restores_socket_timeout(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.settimeout(3.0)
        reader = lt._LineReader(limit=1024)
        t0 = time.monotonic()
        with self.assertRaises(TimeoutError):
            reader.read_exact(b, 16, read_timeout=0.05)
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(elapsed, 0.03)
        self.assertLess(elapsed, 1.5, "read_timeout was ignored; socket used its 3 s default timeout")
        if STRICT_TIMING:
            self.assertLess(elapsed, 0.5)
        self.assertEqual(b.gettimeout(), 3.0)

    def test_four_mib_payload_roundtrip(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        pattern = bytes((i * 31 + 7) & 0xFF for i in range(1 << 16))
        payload = pattern * 64
        self.assertEqual(len(payload), 4 << 20)
        errors = []

        def send():
            try:
                a.sendall(payload)
            except OSError as err:
                errors.append(err)

        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        reader = lt._LineReader(limit=1024)
        got = reader.read_exact(b, len(payload), read_timeout=10.0)
        sender.join(timeout=10.0)
        self.assertFalse(sender.is_alive())
        self.assertEqual(errors, [])
        self.assertIsInstance(got, bytearray)
        self.assertEqual(len(got), len(payload))
        self.assertEqual(got, payload)


class FramesRmsZeroCopyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai10b4-vec-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.so_path = Path(cls._tmp.name) / "libvec_accel.so"
        comp = subprocess.run(
            ["bash", BUILD_SCRIPT, "--prefix", cls._tmp.name],
            capture_output=True, text=True, timeout=120,
        )
        if comp.returncode != 0:
            raise AssertionError(f"vec_accel build failed:\n{comp.stdout}\n{comp.stderr}")

    def setUp(self):
        saved = os.environ.get("MACSHELL_VEC_ACCEL_LIB")

        def restore():
            if saved is None:
                os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None)
            else:
                os.environ["MACSHELL_VEC_ACCEL_LIB"] = saved
            lt._FRAMES_RMS_ACCEL.clear()

        self.addCleanup(restore)
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(self.so_path)
        lt._FRAMES_RMS_ACCEL.clear()
        self.assertIsNotNone(lt._frames_rms_accel(), "frames_rms_s16le was not bound")

    @staticmethod
    def _reference(values, frame_samples):
        return [
            math.sqrt(sum(int(x) * int(x) for x in values[i:i + frame_samples]) / frame_samples)
            for i in range(0, len(values) - frame_samples + 1, frame_samples)
        ]

    def _assert_parity(self, got, ref):
        self.assertEqual(len(got), len(ref))
        max_diff = max((abs(a - b) for a, b in zip(got, ref)), default=0.0)
        self.assertLess(max_diff, 1e-3, f"frames_rms parity diff {max_diff}")

    def test_readonly_memoryview_slice_honours_offset_zero_copy_parity(self):
        frame_samples = 480
        prefix = [1111, -2222, 3333, -4444]
        values = [int(9000 * math.sin(i * 0.071)) for i in range(frame_samples * 2)]
        raw = array.array("h", prefix + values).tobytes()
        ref = self._reference(values, frame_samples)
        start = len(prefix) * 2
        stop = start + len(values) * 2

        sources = {
            "readonly-bytes-slice": memoryview(raw)[start:stop].cast("h"),
            "writable-bytearray-slice": memoryview(bytearray(raw))[start:stop].cast("h"),
            "readonly-byte-view": memoryview(raw)[start:stop],
            "writable-byte-view": memoryview(bytearray(raw))[start:stop],
            "array-memoryview-slice": memoryview(array.array("h", prefix + values))[len(prefix):],
            "raw-bytes-slice": raw[start:stop],
            "raw-bytearray-slice": bytearray(raw[start:stop]),
        }
        for name, source in sources.items():
            with self.subTest(source=name):
                got = lt.frames_rms(source, frame_samples)
                self._assert_parity(got, ref)

    def test_accelerated_and_python_fallback_parity_on_sliced_views(self):
        frame_samples = 320
        values = [int(6500 * math.cos(i * 0.043)) for i in range(frame_samples * 3)]
        raw = array.array("h", [99, -99] + values + [7]).tobytes()
        start = 4
        stop = start + len(values) * 2
        ref = self._reference(values, frame_samples)
        view = memoryview(raw)[start:stop].cast("h")
        fast = lt.frames_rms(view, frame_samples)
        self._assert_parity(fast, ref)
        with mock.patch.object(lt, "_frames_rms_accel", return_value=None):
            fallback = lt.frames_rms(view, frame_samples)
        self._assert_parity(fallback, ref)
        self.assertEqual(len(fast), len(fallback))

    def test_non_contiguous_memoryview_falls_back_to_python_parity(self):
        values = [int(4000 * math.sin(i * 0.11)) for i in range(1200)]
        arr = array.array("h", values)
        view = memoryview(arr)[::2]
        self.assertFalse(view.c_contiguous)
        sliced = values[::2]
        ref = self._reference(sliced, 60)
        got = lt.frames_rms(view, 60)
        self.assertEqual(got, ref)

    def test_short_buffer_and_zero_frame_size_return_empty(self):
        values = [1000, -2000, 3000, -4000, 5000]
        raw = array.array("h", values).tobytes()
        view = memoryview(raw).cast("h")
        got = lt.frames_rms(view, 2)
        self._assert_parity(got, self._reference(values, 2))
        self.assertEqual(lt.frames_rms(view, 0), [])
        self.assertEqual(lt.frames_rms(view, 100), [])


if __name__ == "__main__":
    unittest.main()
