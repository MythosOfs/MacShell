"""O(1) transcript-window merge and zero-copy PCM hotpaths (frame RMS, s16le -> f32)."""

from __future__ import annotations

import array
import ctypes
import importlib.machinery
import importlib.util
import math
import os
import struct
import sys
import time
import tracemalloc
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "MacShell", "assets")
CORE_PATH = os.path.join(ASSETS, "live_transcribe_core.py")
FRAME_SAMPLES = 480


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


lt = _load_module("ai11_w4_live_transcribe_core", CORE_PATH)


def reference_merge(prev: str, nxt: str, had_overlap: bool = False) -> str:
    """The pre-optimization algorithm: full tokenization of both sides, 12-word boundary window."""
    left = str(prev or "").strip()
    right = str(nxt or "").strip()
    if right.lower() in ("(empty)", "[empty]", "[blank_audio]"):
        right = ""
    if not left:
        return right
    if not right:
        return left
    pw = left.split()
    nw = right.split()
    pn = [lt._norm_word(w) for w in pw]
    nn = [lt._norm_word(w) for w in nw]
    max_k = min(len(pw), len(nw), 12)
    best_k = 0
    for k in range(max_k, 0, -1):
        if pn[-k:] == nn[:k] and all(pn[-k:]):
            if k >= 2 or had_overlap:
                best_k = k
                break
    if best_k > 0:
        rest = nw[best_k:]
        return left if not rest else left + " " + " ".join(rest)
    return left + " " + right


def pcm(values: list[int]) -> bytes:
    return struct.pack(f"<{len(values)}h", *values)


def ramp_pcm(seconds: float, rate: int = 16000) -> bytes:
    n = int(seconds * rate)
    return pcm([((i * 37) % 65536) - 32768 for i in range(n)])


def assert_close(case: unittest.TestCase, got: list[float], want: list[float]) -> None:
    case.assertEqual(len(got), len(want))
    for a, b in zip(got, want):
        case.assertLessEqual(abs(a - b), 1e-6 * max(1.0, abs(b)), f"{a} != {b}")


def reference_rms(pcm_bytes: bytes, frame_samples: int = FRAME_SAMPLES) -> list[float]:
    n_bytes = (len(pcm_bytes) // 2) * 2
    if n_bytes < frame_samples * 2 or frame_samples <= 0:
        return []
    samples = list(struct.unpack(f"<{n_bytes // 2}h", pcm_bytes[:n_bytes]))
    out = []
    for i in range(0, len(samples) - frame_samples + 1, frame_samples):
        seg = samples[i:i + frame_samples]
        out.append(math.sqrt(sum(x * x for x in seg) / frame_samples))
    return out


def reference_f32(pcm_bytes: bytes) -> list[float]:
    n = len(pcm_bytes) // 2
    if n <= 0:
        return []
    return [v / 32768.0 for v in struct.unpack(f"<{n}h", pcm_bytes[: n * 2])]


def words(count: int) -> str:
    pool = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta")
    return " ".join(pool[i % 8] for i in range(count))


class MergeTranscriptWindowTests(unittest.TestCase):
    def _cases(self) -> list[tuple[str, str, bool]]:
        cases: list[tuple[str, str, bool]] = []
        sizes = (0, 1, 23, 24, 25, 500, 5000)
        # Full, partial, and absent boundary overlap over plain whitespace.
        for size in sizes:
            head = words(size)
            full = words(6) if size >= 6 else words(size)
            partial = ("zeta eta theta " + words(3)).strip()
            cases.extend([
                (head, full, True),
                (head, full, False),
                (head, partial, True),
                (head, partial, False),
                (head, "erster ganz neuer satz", False),
                (head, "zeta eta", True),
                (head, "zeta eta gamma delta epsilon zeta eta theta", False),
            ])
        # Punctuation, casing, multiple spaces, tabs, newlines, empty markers.
        cases.extend([
            ("Wir schreiben die Ergebnisse.", "die Ergebnisse in den Bericht.", True),
            ("Wir schreiben die Ergebnisse", "Ergebnisse in den Bericht.", True),
            ("Erster Satz.", "Erster Satz. Zweiter Satz.", True),
            ("Erster Satz.", "Erster Satz. Zweiter Satz.", False),
            ("  hallo   Welt  ", "  welt   und mehr  ", True),
            ("hallo\nwelt\tsuper", "super\nund\tmehr", True),
            ("hallo welt", "(empty)", True),
            ("hallo welt", "[blank_audio]", False),
            ("", "nur rechts", False),
            ("nur links", "", False),
            ("", "", False),
            (words(30) + "\n" + words(4), words(4) + " " + words(3), True),
            ("alpha ... alpha", "... alpha beta", True),
            ("eins zwei", "eins zwei", False),
        ])
        # Long left side with a 12-word overlap at a newline boundary.
        for size in (24, 25, 500, 5000):
            left = words(size) + "\n  "
            cases.append((left, words(12) + " plus rest", True))
            cases.append((left, "nope " + words(12), False))
        return cases

    def test_exact_parity_with_full_tokenization(self):
        for prev, nxt, had_overlap in self._cases():
            with self.subTest(prev_len=len(prev), nxt=nxt, overlap=had_overlap):
                self.assertEqual(
                    lt.merge_transcript_chunks(prev, nxt, had_overlap),
                    reference_merge(prev, nxt, had_overlap),
                )

    def test_normalization_runs_only_on_the_boundary_window(self):
        for size in (24, 25, 500, 5000):
            prev = " ".join(words(size).split())
            nxt = words(12) + " tail"
            with mock.patch.object(lt, "_norm_word", wraps=lt._norm_word) as norm:
                lt.merge_transcript_chunks(prev, nxt, True)
            self.assertLessEqual(norm.call_count, 24, f"{size} words normalized {norm.call_count} times")

    def test_zero_word_and_single_word_boundaries_stay_identical(self):
        self.assertEqual(lt.merge_transcript_chunks("a" * 5000, "b"), "a" * 5000 + " b")
        self.assertEqual(lt.merge_transcript_chunks("solo", "solo"), "solo solo")

    def test_five_thousand_words_merge_is_constant_time(self):
        prev = words(5000)
        nxt = words(6)
        lt.merge_transcript_chunks(prev, nxt, True)

        def best(fn, rounds: int = 15) -> float:
            samples = []
            for _ in range(rounds):
                t0 = time.perf_counter()
                fn()
                samples.append(time.perf_counter() - t0)
            return min(samples)

        new = best(lambda: lt.merge_transcript_chunks(prev, nxt, True))
        old = best(lambda: reference_merge(prev, nxt, True), rounds=5)
        print(f"\n[ai11-w4] merge_transcript_chunks 5k words: window={new * 1e3:.3f}ms "
              f"full={old * 1e3:.3f}ms speedup={old / new:.0f}x")
        if STRICT_TIMING:
            self.assertLess(new, 0.5e-3, f"window merge took {new * 1e3:.3f}ms")


class PcmFrameRmsZeroCopyTests(unittest.TestCase):
    def test_parity_for_bytes_bytearray_and_sliced_views(self):
        raw = ramp_pcm(0.5)
        want = reference_rms(raw)
        self.assertTrue(want)
        assert_close(self, lt.pcm_frame_rms(raw), want)
        assert_close(self, lt.pcm_frame_rms(bytearray(raw)), want)
        padded = b"\x7f\x7f" + raw + b"\x00"
        view = memoryview(padded)[2:2 + len(raw)]
        assert_close(self, lt.pcm_frame_rms(view), want)
        assert_close(self, lt.pcm_frame_rms(memoryview(raw)), want)

    def test_odd_length_empty_and_short_buffers(self):
        raw = ramp_pcm(0.1)
        assert_close(self, lt.pcm_frame_rms(raw + b"\x01"), reference_rms(raw))
        self.assertEqual(lt.pcm_frame_rms(b""), [])
        self.assertEqual(lt.pcm_frame_rms(b"\x01\x02" * 100), [])
        self.assertEqual(lt.pcm_frame_rms(ramp_pcm(0.01), 0), [])

    def test_non_contiguous_view_falls_back_to_a_copy(self):
        raw = ramp_pcm(0.3)
        interleaved = bytearray(len(raw) * 2)
        interleaved[0::2] = raw
        view = memoryview(interleaved)[0::2]
        self.assertFalse(view.c_contiguous)
        assert_close(self, lt.pcm_frame_rms(view), reference_rms(raw))

    def test_samples_reach_frames_rms_without_a_copy(self):
        raw = ramp_pcm(0.5)
        seen = []
        real = lt.frames_rms

        def spy(samples, frame_samples):
            seen.append((isinstance(samples, memoryview), getattr(samples, "format", None),
                         getattr(samples, "readonly", None), getattr(samples, "obj", None), samples))
            return real(samples, frame_samples)

        with mock.patch.object(lt, "frames_rms", side_effect=spy):
            lt.pcm_frame_rms(raw)
        self.assertEqual(len(seen), 1)
        is_view, fmt, readonly, base, samples = seen[0]
        self.assertTrue(is_view)
        self.assertEqual(fmt, "h")
        self.assertTrue(readonly)
        self.assertIs(base, raw, "frame RMS worked on a copy instead of the caller's bytes")
        try:
            base_after = samples.obj
        except ValueError:
            base_after = None
        self.assertIsNone(base_after, "the local lane view outlived the call")

    def test_sixty_seconds_allocate_far_less_than_the_buffer(self):
        raw = ramp_pcm(60.0)
        self.assertEqual(len(raw), 1920000)
        lt.pcm_frame_rms(raw)   # warm the lazy module and the accelerator cache
        tracemalloc.start()
        try:
            before = tracemalloc.take_snapshot()
            lt.pcm_frame_rms(raw)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertIsNotNone(before)
        print(f"\n[ai11-w4] pcm_frame_rms 60s peak={peak / 1024:.0f}KiB for {len(raw) // 1024}KiB input")
        self.assertLess(peak, len(raw) // 4, f"frame RMS peaked at {peak} bytes (copy of the input?)")

    def test_view_stays_releasable_after_the_call(self):
        raw = ramp_pcm(0.4)
        view = memoryview(raw + b"\x00\x00")[: len(raw)]
        lt.pcm_frame_rms(view)
        view.release()

    def test_failed_frames_rms_releases_the_local_views(self):
        buf = bytearray(ramp_pcm(0.5))
        kept = None
        with mock.patch.object(lt, "frames_rms", side_effect=RuntimeError("boom")):
            try:
                lt.pcm_frame_rms(buf)
            except RuntimeError as exc:
                kept = exc   # a logged traceback keeps the frame, and any lane view in it, alive
        self.assertIsNotNone(kept)
        buf.extend(b"\x01\x02")   # a dangling buffer export would raise BufferError here

    def test_bytearray_caller_stays_resizable_after_success(self):
        buf = bytearray(ramp_pcm(0.5))
        self.assertEqual(len(lt.pcm_frame_rms(buf)), 16)
        buf.extend(b"\x01\x02")


class PcmS16leToF32ZeroCopyTests(unittest.TestCase):
    def test_parity_for_bytes_bytearray_and_sliced_views(self):
        raw = ramp_pcm(0.05)
        want = reference_f32(raw)
        for source in (raw, bytearray(raw), memoryview(raw)):
            arr, n = lt._pcm_s16le_to_f32(source, ctypes)
            self.assertEqual(n, len(want))
            self.assertEqual(list(arr), want)
        padded = b"\x00\x00\x11\x22" + raw
        arr, n = lt._pcm_s16le_to_f32(memoryview(padded)[4:], ctypes)
        self.assertEqual(n, len(want))
        self.assertEqual(list(arr), want)

    def test_odd_length_empty_and_non_contiguous_inputs(self):
        raw = ramp_pcm(0.02)
        arr, n = lt._pcm_s16le_to_f32(raw + b"\x7f", ctypes)
        self.assertEqual(n, len(raw) // 2)
        self.assertEqual(list(arr), reference_f32(raw))
        empty, n = lt._pcm_s16le_to_f32(b"", ctypes)
        self.assertEqual((len(empty), n), (0, 0))
        interleaved = bytearray(len(raw) * 2)
        interleaved[0::2] = raw
        view = memoryview(interleaved)[0::2]
        self.assertFalse(view.c_contiguous)
        arr, n = lt._pcm_s16le_to_f32(view, ctypes)
        self.assertEqual(n, len(raw) // 2)
        self.assertEqual(list(arr), reference_f32(raw))

    def test_accelerator_sees_the_live_buffer_not_a_copy(self):
        raw = ramp_pcm(0.05)
        real = lt._s16le_to_f32_accel()
        self.addCleanup(lt._S16LE_ACCEL.clear)
        seen = []

        def spy(src, n, dst):
            seen.append(src)
            real(src, n, dst)

        with mock.patch.object(lt, "_s16le_to_f32_accel", return_value=spy):
            for source in (raw, memoryview(raw), memoryview(b"\x00\x00" + raw)[2:]):
                arr, n = lt._pcm_s16le_to_f32(source, ctypes)
                self.assertEqual(list(arr), reference_f32(raw))
        self.assertEqual(len(seen), 3)
        self.assertIs(seen[0], raw, "the accelerator got a copy of the bytes")
        for src in seen[1:]:
            self.assertIsInstance(src, memoryview, "accelerator got bytes(): the input was copied")
            self.assertEqual(src.format, "B")
        self.assertIs(seen[1].obj, raw)
        self.assertEqual(seen[2].obj, b"\x00\x00" + raw)

    def test_sixty_seconds_do_not_copy_the_input(self):
        raw = ramp_pcm(60.0)
        self.assertEqual(len(raw), 1920000)
        lt._pcm_s16le_to_f32(raw, ctypes)
        tracemalloc.start()
        try:
            lt._pcm_s16le_to_f32(raw, ctypes)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        print(f"\n[ai11-w4] _pcm_s16le_to_f32 60s peak={peak / 1024:.0f}KiB for {len(raw) // 1024}KiB input")
        extra = peak - 4 * (len(raw) // 2)   # the ctypes float array is the only large allocation
        self.assertLess(extra, len(raw) // 4, f"conversion allocated {extra} extra bytes (input copied?)")

    def test_buffers_are_released_after_the_call(self):
        raw = ramp_pcm(0.02)
        view = memoryview(raw + b"\x00\x00")[: len(raw)]
        lt._pcm_s16le_to_f32(view, ctypes)
        view.release()
        buf = bytearray(raw)
        lt._pcm_s16le_to_f32(buf, ctypes)
        buf.extend(b"\x01\x02")   # an unreleased from_buffer export would forbid the resize

    def test_failed_python_fallback_releases_the_local_views(self):
        buf = bytearray(ramp_pcm(0.02))
        kept = None
        with mock.patch.object(lt, "_s16le_to_f32_accel", return_value=None), \
                mock.patch.object(lt, "map", side_effect=RuntimeError("boom"), create=True):
            try:
                lt._pcm_s16le_to_f32(buf, ctypes)
            except RuntimeError as exc:
                kept = exc   # a logged traceback keeps the frame, and any lane view in it, alive
        self.assertIsNotNone(kept)
        buf.extend(b"\x01\x02")

    def test_odd_length_bytearray_slice_is_released(self):
        buf = bytearray(ramp_pcm(0.02) + b"\x7f")
        arr, n = lt._pcm_s16le_to_f32(buf, ctypes)
        self.assertEqual(n, (len(buf) - 1) // 2)
        buf.extend(b"\x01\x02")

    def test_failed_call_still_releases_the_buffer(self):
        raw = ramp_pcm(0.02)
        view = memoryview(raw + b"\x00\x00")[: len(raw)]
        with mock.patch.object(lt, "_s16le_to_f32_accel", return_value=mock.Mock(side_effect=OSError("boom"))):
            arr, n = lt._pcm_s16le_to_f32(view, ctypes)
        self.assertEqual(list(arr), reference_f32(raw), "fallback after an accelerator failure is wrong")
        view.release()

    def test_accelerated_matches_pure_python_scaling(self):
        raw = ramp_pcm(0.05)
        with mock.patch.object(lt, "_s16le_to_f32_accel", return_value=None):
            slow, n_slow = lt._pcm_s16le_to_f32(raw, ctypes)
        fast, n_fast = lt._pcm_s16le_to_f32(raw, ctypes)
        self.assertEqual((n_slow, n_fast), (len(raw) // 2, len(raw) // 2))
        self.assertEqual(list(slow), list(fast))


class RmsSampleParityTests(unittest.TestCase):
    def test_array_and_memoryview_inputs_agree(self):
        raw = ramp_pcm(0.3)
        expected = lt.frames_rms(array.array("h", struct.unpack(f"<{len(raw) // 2}h", raw)), FRAME_SAMPLES)
        assert_close(self, lt.pcm_frame_rms(raw), expected)
        self.assertGreater(len(expected), 0)


if __name__ == "__main__":
    unittest.main()
