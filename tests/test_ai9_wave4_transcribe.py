"""AVX2 frame RMS, persistent binary worker protocol, hybrid voiced finalize, and signal safety."""

from __future__ import annotations

import array
import base64
import ctypes
import importlib.machinery
import importlib.util
import json
import math
import os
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

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "MacShell", "assets")
CORE_PATH = os.path.join(ASSETS, "live_transcribe_core.py")
LIVE_TRANSCRIBE_PATH = os.path.join(ASSETS, "live-transcribe.py")
POPOVER_PATH = os.path.join(REPO, "MacShell", "LiveTranscribePopover.qml")
BUILD_SCRIPT = os.path.join(REPO, "scripts", "build-vec-accel.sh")
CORE_SRC = Path(CORE_PATH).read_text(encoding="utf-8")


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


lt = _load_module("ai9_w4_live_transcribe", LIVE_TRANSCRIBE_PATH)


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


def _read_line(sock: socket.socket) -> dict:
    return json.loads(lt._recv_line(sock, limit=1 << 20))


def _voice_pcm(seconds: float, amp: int = 6000, rate: int = 16000) -> bytes:
    n = int(seconds * rate)
    vals = array.array("h", (amp if (i // 40) % 2 == 0 else -amp for i in range(n)))
    if sys.byteorder != "little":
        vals.byteswap()
    return vals.tobytes()


def _silence_pcm(seconds: float, rate: int = 16000) -> bytes:
    return b"\x00\x00" * int(seconds * rate)


class VecAccelRmsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ai9w4-vec-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.so_path = Path(cls._tmp.name) / "libvec_accel.so"
        comp = subprocess.run(
            ["bash", BUILD_SCRIPT, "--prefix", cls._tmp.name],
            capture_output=True, text=True, timeout=120,
        )
        if comp.returncode != 0:
            raise AssertionError(f"vec_accel build failed:\n{comp.stdout}\n{comp.stderr}")
        cls.lib = ctypes.CDLL(str(cls.so_path))

    def setUp(self):
        self.lib.vec_accel_abi_version.restype = ctypes.c_uint32
        self.lib.frames_rms_s16le.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p]
        self.lib.frames_rms_s16le.restype = ctypes.c_size_t

    def test_abi_v3_additive_symbol_and_frames_rms_parity(self):
        self.assertEqual(int(self.lib.vec_accel_abi_version()), 3)
        self.assertIsNotNone(getattr(self.lib, "frames_rms_s16le", None))
        samples = array.array("h", (int(9000 * math.sin(i * 0.07)) for i in range(16000 * 2)))
        raw = samples.tobytes()
        frame_samples = 480
        n_frames = len(samples) // frame_samples
        out = (ctypes.c_float * n_frames)()
        src = (ctypes.c_int16 * len(samples)).from_buffer_copy(raw)
        got = int(self.lib.frames_rms_s16le(src, len(samples), frame_samples, out))
        self.assertEqual(got, n_frames)
        ref = [
            math.sqrt(sum(int(x) * int(x) for x in samples[i:i + frame_samples]) / frame_samples)
            for i in range(0, len(samples) - frame_samples + 1, frame_samples)
        ]
        max_diff = max(abs(out[i] - ref[i]) for i in range(n_frames))
        self.assertLess(max_diff, 1e-2, f"frames_rms parity diff {max_diff}")
        self.assertLess(max_diff, 1e-3, f"frames_rms precision diff {max_diff}")

        peak = array.array("h", [-32768]) * (frame_samples * 3)
        peak_raw = peak.tobytes()
        peak_out = (ctypes.c_float * 3)()
        peak_src = (ctypes.c_int16 * len(peak)).from_buffer_copy(peak_raw)
        count = int(self.lib.frames_rms_s16le(peak_src, len(peak), frame_samples, peak_out))
        self.assertEqual(count, 3)
        want = math.sqrt(sum(x * x for x in [-32768] * frame_samples) / frame_samples)
        for i in range(3):
            self.assertAlmostEqual(peak_out[i], want, delta=1e-2)

    def test_sixty_second_rms_under_one_millisecond(self):
        frame_samples = 480
        pattern = array.array("h", (int(7000 * math.sin(i * 0.11)) for i in range(1600)))
        samples = pattern * 600
        raw = samples.tobytes()
        n_frames = len(samples) // frame_samples
        out = (ctypes.c_float * n_frames)()
        src = (ctypes.c_int16 * len(samples)).from_buffer_copy(raw)
        best = float("inf")
        for _ in range(5):
            t0 = time.perf_counter()
            count = int(self.lib.frames_rms_s16le(src, len(samples), frame_samples, out))
            best = min(best, time.perf_counter() - t0)
        self.assertEqual(count, n_frames)
        print(f"\n[ai9-w4] 60s frames_rms_s16le={best * 1000:.3f}ms ({n_frames} frames)")
        self.assertLess(best, 1.0 / 1000.0, f"60s frames_rms took {best * 1000:.3f}ms")
        self.assertGreater(out[0], 0.0)

    def test_python_frames_rms_uses_accelerated_helper(self):
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(self.so_path)
        self.addCleanup(lambda: os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None))
        self.addCleanup(lt._FRAMES_RMS_ACCEL.clear)
        lt._FRAMES_RMS_ACCEL.clear()
        samples = array.array("h", (int(5000 * math.sin(i * 0.03)) for i in range(16000)))
        got = lt.frames_rms(samples, 480)
        self.assertIsNotNone(lt._frames_rms_accel(), "frames_rms did not bind frames_rms_s16le")
        ref = [
            math.sqrt(sum(int(x) * int(x) for x in samples[i:i + 480]) / 480)
            for i in range(0, len(samples) - 480 + 1, 480)
        ]
        self.assertEqual(len(got), len(ref))
        self.assertLess(max(abs(a - b) for a, b in zip(got, ref)), 1e-3)

    def test_memoryview_and_odd_tail_use_fast_conversion_path(self):
        values = [-32768, -32767, -1234, -1, 0, 1, 7, 32767, 1234, 5]
        raw = array.array("h", values).tobytes()
        ref = [v / 32768.0 for v in values]
        os.environ["MACSHELL_VEC_ACCEL_LIB"] = str(self.so_path)
        self.addCleanup(lambda: os.environ.pop("MACSHELL_VEC_ACCEL_LIB", None))
        self.addCleanup(lt._S16LE_ACCEL.clear)
        lt._S16LE_ACCEL.clear()
        real_accel = lt._s16le_to_f32_accel()
        self.assertIsNotNone(real_accel)
        calls = []

        def counting(src, n, dst):
            calls.append(n)
            real_accel(src, n, dst)

        with mock.patch.object(lt, "_s16le_to_f32_accel", return_value=counting):
            for source in (
                memoryview(raw),
                memoryview(bytearray(raw)),
                memoryview(raw + b"\x7f")[: len(raw) + 1],
            ):
                arr, n = lt._pcm_s16le_to_f32(source, ctypes)
                self.assertEqual(n, len(values))
                self.assertTrue(all(abs(arr[i] - ref[i]) < 1e-6 for i in range(len(values))))
        self.assertEqual(calls, [len(values)] * 3, "memoryview/odd-tail fell back to Python")


class _FakeSession:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.lock = threading.Lock()
        self._loaded_keys_snapshot = ()
        self.loaded_key = None
        self.max_slots = 2
        self.backend = "mock"
        self.load_count = 0
        self.requests = 0

    def ensure_loaded(self, **kwargs):
        return True, 0.0

    def unload(self) -> None:
        pass

    def transcribe(self, wav_path: str = "", **kwargs):
        with self.lock:
            self.calls.append({"wav_path": wav_path, **kwargs})
        pcm = kwargs.get("pcm")
        if pcm is not None:
            return {"text": f"pcm:{len(pcm)}", "realtime": None}
        return {"text": f"wav:{os.path.basename(wav_path)}", "realtime": None}


class PersistentBinaryWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai9w4-worker-")
        self.addCleanup(self.tmp.cleanup)
        self.sock_path = os.path.join(self.tmp.name, "worker.sock")
        self.session = _FakeSession()
        worker = lt.SttWorker(session=self.session, idle_timeout=30.0)
        self.thread = threading.Thread(
            target=lt.worker_serve,
            kwargs={"socket_path": self.sock_path, "idle_timeout": 30.0, "worker": worker},
            daemon=True,
        )
        self.thread.start()
        _wait_for_socket(self.sock_path)

    def tearDown(self):
        client = lt.SttWorkerClient(socket_path=self.sock_path)
        client.shutdown(timeout=2.0)
        self.thread.join(timeout=3.0)
        self.assertFalse(self.thread.is_alive())

    def test_hundred_binary_pcm_roundtrips_on_one_connection(self):
        client = lt.SttWorkerClient(socket_path=self.sock_path)
        pcm = _voice_pcm(0.1, amp=3000)
        fileno = None
        for i in range(100):
            resp = client.transcribe(model="m.gguf", pcm=pcm)
            self.assertIsNotNone(resp)
            self.assertTrue(resp["ok"])
            self.assertEqual(resp["text"], f"pcm:{len(pcm)}")
            if fileno is None:
                self.assertIsNotNone(client._sock)
                fileno = client._sock.fileno()
            else:
                self.assertEqual(client._sock.fileno(), fileno, "worker connection was recreated mid-stream")
        self.assertEqual(client.shutdown(timeout=2.0).get("state"), "shutdown")

    def test_inbound_pcm_json_key_is_stripped(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(2.0)
            c.connect(self.sock_path)
            c.sendall((json.dumps({
                "cmd": "transcribe", "wavPath": "/tmp/fake.wav", "_pcm": "injected",
            }) + "\n").encode())
            resp = _read_line(c)
        self.assertTrue(resp.get("ok"), resp)
        self.assertEqual(self.session.calls[-1]["wav_path"], "/tmp/fake.wav")
        self.assertIsNone(self.session.calls[-1]["pcm"])

    def test_timeout_is_not_retried_and_closes_socket(self):
        client = lt.SttWorkerClient(socket_path=self.sock_path)

        class _FakeSock:
            closed = False

            def close(self):
                self.closed = True

        fake = _FakeSock()
        client._sock = fake
        attempts = []

        def slow(*_a, **_k):
            attempts.append(1)
            raise TimeoutError("slow request")

        with mock.patch.object(client, "_exchange", side_effect=slow):
            self.assertIsNone(client._persistent_exchange({"cmd": "ping"}, 30.0, None))
        self.assertEqual(len(attempts), 1, "timeout was retried as a fresh Q4 request")
        self.assertTrue(fake.closed)
        self.assertIsNone(client._sock)

    def test_shutdown_kills_proc_after_timeout(self):
        client = lt.SttWorkerClient(socket_path=self.sock_path)

        class _FakeSock:
            closed = False

            def close(self):
                self.closed = True

        class _FakeProc:
            def __init__(self):
                self.killed = False
                self.wait_calls = []

            def wait(self, timeout=None):
                self.wait_calls.append(timeout)
                if len(self.wait_calls) == 1:
                    raise subprocess.TimeoutExpired("worker", timeout)
                return 0

            def kill(self):
                self.killed = True

        fake_sock = _FakeSock()
        fake_proc = _FakeProc()
        client._sock = fake_sock
        client._proc = fake_proc
        attempts = []

        def slow(*_a, **_k):
            attempts.append(1)
            raise TimeoutError("slow shutdown")

        with mock.patch.object(client, "_exchange", side_effect=slow):
            self.assertIsNone(client.shutdown(timeout=3.0))
        self.assertEqual(len(attempts), 1, "timed-out shutdown was retried")
        self.assertTrue(fake_sock.closed)
        self.assertTrue(fake_proc.killed)
        self.assertEqual(fake_proc.wait_calls, [3.0, 2.0])
        self.assertIsNone(client._sock)
        self.assertIsNone(client._proc)

    def test_pcm_b64_compatibility_and_cap(self):
        pcm = b"\x01\x02\x03\x04" * 16
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(2.0)
            c.connect(self.sock_path)
            c.sendall((json.dumps({"cmd": "transcribe", "pcmB64": base64.b64encode(pcm).decode()}) + "\n").encode())
            resp = _read_line(c)
        self.assertTrue(resp.get("ok"), resp)
        self.assertEqual(resp.get("text"), f"pcm:{len(pcm)}")
        self.assertEqual(self.session.calls[-1]["pcm"], pcm)

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(2.0)
            c.connect(self.sock_path)
            c.sendall((json.dumps({"cmd": "transcribe", "pcmLen": lt.MAX_WORKER_PCM_BYTES + 1}) + "\n").encode())
            bad = _read_line(c)
        self.assertFalse(bad.get("ok"))
        self.assertIn("pcmLen", bad.get("error", ""))

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(2.0)
            c.connect(self.sock_path)
            c.sendall((json.dumps({"cmd": "transcribe", "pcmLen": 16}) + "\n").encode() + b"abc")
            c.shutdown(socket.SHUT_WR)
            try:
                truncated = _read_line(c)
            except (OSError, ValueError):
                truncated = {"ok": False}
        self.assertFalse(truncated.get("ok"))
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(2.0)
            c.connect(self.sock_path)
            c.sendall(b'{"cmd":"ping"}\n')
            self.assertTrue(_read_line(c).get("ok"))


class _HybridWorker:
    def __init__(self, block_final: bool = False) -> None:
        self.calls: list[tuple] = []
        self.warmups: list[dict] = []
        self.lock = threading.Lock()
        self.final_started = threading.Event()
        self.release_final = threading.Event()
        if not block_final:
            self.release_final.set()

    def ensure_running(self) -> bool:
        return True

    def warmup(self, model: str = "", bin_path: str = "", nano: bool | None = None,
               threads: int | None = None, timeout: float = 30.0):
        with self.lock:
            self.warmups.append({"model": model, "bin_path": bin_path, "nano": nano})
        if not nano and model:
            self.final_started.set()
            self.release_final.wait(timeout=5.0)
        return {"ok": True}

    def transcribe(self, wav_path: str = "", model: str = "", bin_path: str = "",
                   language: str = "auto", nano: bool | None = None, threads: int | None = None,
                   timeout: float = 300.0, allow_empty: bool = False, pcm: bytes | None = None):
        with self.lock:
            self.calls.append({
                "wav_path": wav_path, "model": model, "nano": nano, "pcm": pcm,
            })
        if model == "nano":
            return {"ok": True, "text": "fast partial"}
        return {"ok": True, "text": "authoritative q4 final"}


class HybridVoicedFinalizeTests(unittest.TestCase):
    def _write_wav(self, td: str, silence_s: float, voice_s: float) -> str:
        path = os.path.join(td, "rec.wav")
        pcm = _silence_pcm(silence_s) + _voice_pcm(voice_s)
        lt.write_pcm_wav(path, pcm, sample_rate=16000, channels=1)
        return path

    def test_prewarm_final_in_background_and_in_memory_q4(self):
        with tempfile.TemporaryDirectory() as td:
            wav_path = self._write_wav(td, 1.0, 2.0)
            worker = _HybridWorker(block_final=True)
            partials: list[str] = []
            st = lt.StreamingTranscriber(
                wav_path, td, lambda *a, **k: {"text": "runner"},
                model="q4", bin_path="/fake/transcribe-bin", partial_model="nano", partial_nano=True,
                final_model="q4", final_nano=False, hybrid=True,
                worker_client=worker, on_partial=partials.append,
                min_chunk_s=0.5, max_chunk_s=1.0, poll_interval=0.02,
            )
            st.start()
            try:
                self.assertTrue(worker.final_started.wait(timeout=2.0), "final model prewarm never started")
                deadline = time.monotonic() + 3.0
                while not partials and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(partials, ["fast partial"],
                                 "blocking Q4 prewarm blocked the running Nano partial")
                self.assertEqual(worker.warmups[0]["model"], "nano")
                self.assertTrue(any(
                    w["model"] == "q4" and w["nano"] is False and w["bin_path"] == "/fake/transcribe-bin"
                    for w in worker.warmups
                ))
            finally:
                worker.release_final.set()
            res = st.finalize()
            self.assertTrue(res["hybrid"])
            self.assertEqual(res["text"], "authoritative q4 final")
            q4_calls = [c for c in worker.calls if c["model"] == "q4"]
            self.assertEqual(len(q4_calls), 1)
            self.assertEqual(q4_calls[0]["wav_path"], "")
            self.assertIsNotNone(q4_calls[0]["pcm"])
            self.assertGreater(len(q4_calls[0]["pcm"]), 0)
            full_len = os.path.getsize(wav_path) - 44
            self.assertLess(len(q4_calls[0]["pcm"]), full_len,
                            "initial pure silence was not trimmed from voiced PCM")

    def test_finalize_falls_back_to_wav_without_spans_or_on_failed_chunks(self):
        with tempfile.TemporaryDirectory() as td:
            voiced = self._write_wav(td, 0.0, 2.0)
            worker = _HybridWorker()
            st = lt.StreamingTranscriber(
                voiced, td, lambda *a, **k: {"text": "runner"},
                model="q4", partial_model="nano", partial_nano=True,
                final_model="q4", final_nano=False, hybrid=True,
                worker_client=worker, min_chunk_s=0.5, max_chunk_s=1.0, poll_interval=0.02,
            )
            st._drain_ready_chunks()
            st.failed_chunks = 1
            st.finalize()
            q4 = [c for c in worker.calls if c["model"] == "q4"][-1]
            self.assertEqual(q4["wav_path"], voiced)
            self.assertIsNone(q4["pcm"])

        with tempfile.TemporaryDirectory() as td:
            voiced = self._write_wav(td, 0.0, 2.0)
            worker = _HybridWorker()
            st = lt.StreamingTranscriber(
                voiced, td, lambda *a, **k: {"text": "runner"},
                model="q4", partial_model="nano", partial_nano=True,
                final_model="q4", final_nano=False, hybrid=True,
                worker_client=worker, min_chunk_s=0.5, max_chunk_s=1.0, poll_interval=0.02,
            )
            st._drain_ready_chunks()
            st._final_pcm = bytearray(b"\x01\x02" * 64)
            with mock.patch.object(lt, "MAX_WORKER_PCM_BYTES", 16):
                st.finalize()
            q4 = [c for c in worker.calls if c["model"] == "q4"][-1]
            self.assertEqual(q4["wav_path"], voiced)
            self.assertIsNone(q4["pcm"])

        with tempfile.TemporaryDirectory() as td:
            silent = os.path.join(td, "silent.wav")
            lt.write_pcm_wav(silent, _silence_pcm(1.0), sample_rate=16000, channels=1)
            worker = _HybridWorker()
            st = lt.StreamingTranscriber(
                silent, td, lambda *a, **k: {"text": "runner"},
                model="q4", partial_model="nano", partial_nano=True,
                final_model="q4", final_nano=False, hybrid=True,
                worker_client=worker, min_chunk_s=0.5, max_chunk_s=1.0, poll_interval=0.02,
            )
            st.finalize()
            q4 = [c for c in worker.calls if c["model"] == "q4"][-1]
            self.assertEqual(q4["wav_path"], silent)
            self.assertIsNone(q4["pcm"])


class SignalAndIdleSafetyTests(unittest.TestCase):
    def _sections(self) -> tuple[str, str]:
        worker = CORE_SRC.split("def worker_serve(")[1].split("class SttWorkerClient")[0]
        daemon = CORE_SRC.split("def serve()")[1].split("# ── persistent NDJSON")[0]
        return worker, daemon

    def test_lock_free_signals_sig_ign_and_atexit_order(self):
        self.assertEqual(CORE_SRC.count("set_wakeup_fd(wake_w, warn_on_full_buffer=False)"), 2)
        self.assertEqual(CORE_SRC.count("signalled = [False]"), 2)
        self.assertNotIn("def on_signal", CORE_SRC)
        for src in self._sections():
            self.assertIn("signalled[0]", src)
            self.assertIn("SIG_IGN", src)
            self.assertIn("set_wakeup_fd(old_wfd)", src)
            self.assertIn("if server is not None:", src)
            self.assertLess(src.index("_bind_daemon_socket(sock_path)"), src.index("atexit.register(cleanup)"))
            finally_pos = src.rindex("finally:")
            self.assertLess(src.index("SIG_IGN", finally_pos), src.index("close_wake()", finally_pos))
            self.assertLess(src.index("set_wakeup_fd(old_wfd)", finally_pos), src.index("close_wake()", finally_pos))

    def test_idle_status_is_lightweight_and_full_status_events_present(self):
        with mock.patch.object(lt, "availability", return_value={"available": False}), \
                mock.patch.object(lt, "SttWorkerClient", side_effect=AssertionError("allocated")):
            status = lt.idle_status()
        self.assertEqual(status["state"], "idle")
        self.assertFalse(status["recording"])
        self.assertFalse(status["available"])
        pop = Path(POPOVER_PATH).read_text(encoding="utf-8")
        self.assertNotIn("applyEvent", pop)
        self.assertNotIn('"type": "tick"', CORE_SRC)
        self.assertIn('send_line(conn, {"type": "event", **st})', CORE_SRC)
        self.assertIn('daemon.status(avail=cached_avail)', CORE_SRC)


if __name__ == "__main__":
    unittest.main()
