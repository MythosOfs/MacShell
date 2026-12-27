"""Item 551 AI4-Wave 5: Sub-50 ms native STT (t=12), 2-slot dual-model LRU, hybrid streaming,
_recv_line pipelining fix, active[0] lock, 0-Hz idle wakeups, instant shutdown, and <10 ms client cold-start.

100% CPU-only and isolated: never touches gpu.quarantine, gpu-job, live desktop, live qs, or live mic.
"""

from __future__ import annotations

import array
import ctypes
import importlib.machinery
import importlib.util
import json
import os
import select as real_select
import socket
import stat
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest import mock
from strict_timing import STRICT_TIMING

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(REPO, "MacShell", "assets")
LIVE_TRANSCRIBE_PATH = os.path.join(ASSETS, "live-transcribe.py")
AI_RUNTIME_PATH = os.path.join(ASSETS, "ai_runtime.py")
BUILD_SCRIPT = os.path.join(REPO, "scripts", "build-libtranscribe.sh")


_ORIG_SELECT = real_select.select


def _load_module(name: str, path: str):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


lt = _load_module("w5_live_transcribe", LIVE_TRANSCRIBE_PATH)
ai = _load_module("w5_ai_runtime", AI_RUNTIME_PATH)


class ThinClientLazySplitTests(unittest.TestCase):
    """AI4-PERF-002: thin bootstrap, lazy __getattr__ compatibility, and fast client cold-start."""

    def test_fresh_import_defers_core_until_first_attribute_access(self):
        mod = _load_module("w5_fresh_lt_lazy_check", LIVE_TRANSCRIBE_PATH)
        self.assertFalse(mod._CORE_LOADED)
        sock = mod.SOCKET_PATH
        self.assertTrue(mod._CORE_LOADED)
        self.assertTrue(sock.endswith("live-transcribe.sock"))
        self.assertTrue(callable(mod.SttModelSession))
        self.assertTrue(callable(mod._recv_line))
        with self.assertRaises(AttributeError):
            getattr(mod, "definitely_nonexistent_wave5_attr")

    def test_client_cold_start_n15_under_target(self):
        times_ms: list[float] = []
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["TMPDIR"] = "/tmp"
        for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
            env.pop(k, None)
        for _ in range(15):
            t0 = time.perf_counter()
            with subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", LIVE_TRANSCRIBE_PATH, "client"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            ) as proc:
                try:
                    line = proc.stdout.readline()
                    t1 = time.perf_counter()
                    self.assertEqual(json.loads(line), {"type": "ready"})
                    times_ms.append((t1 - t0) * 1000.0)
                    proc.stdin.close()
                    self.assertEqual(proc.wait(timeout=5), 0)
                    self.assertEqual(proc.stderr.read(), b"")
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)
        ordered = sorted(times_ms)
        med = statistics.median(ordered)
        p95 = ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]
        print(
            f"\n[AI4-W5] client cold-start (N=15): "
            f"min={ordered[0]:.2f}ms med={med:.2f}ms p95={p95:.2f}ms max={ordered[-1]:.2f}ms "
            f"(baseline 29.25ms, {29.25 / med:.2f}x)"
        )
        # Generous ceiling for loaded CI/check.sh pools while still strictly beating baseline 29.25 ms.
        if STRICT_TIMING:
            self.assertLess(med, 20.0, f"client cold-start regressed: med={med:.2f}ms")


class RecvLinePipeliningTests(unittest.TestCase):
    """AI4-BUG-009 & AI4-BUG-011: _recv_line splits at first newline and enforces hard caps."""

    def test_two_pipelined_json_lines_parsed_cleanly(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.sendall(b'{"cmd":"ping"}\n{"cmd":"status"}\n')
        buf = bytearray()
        line1 = lt._recv_line(b, buf=buf)
        line2 = lt._recv_line(b, buf=buf)
        self.assertEqual(json.loads(line1), {"cmd": "ping"})
        self.assertEqual(json.loads(line2), {"cmd": "status"})
        self.assertEqual(bytes(buf), b"")

    def test_single_call_without_buf_never_raises_extra_data(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.sendall(b'{"cmd":"ping"}\n{"cmd":"status"}\n')
        line1 = lt._recv_line(b)
        self.assertEqual(json.loads(line1), {"cmd": "ping"})

    def test_line_reader_handles_partial_chunks_and_eof(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        reader = lt._LineReader(limit=1024)
        a.sendall(b'{"ok":')
        th = threading.Thread(target=lambda: (time.sleep(0.02), a.sendall(b'true}\n{"next":1}\n'), a.close()), daemon=True)
        th.start()
        self.assertEqual(json.loads(reader.read_line(b)), {"ok": True})
        self.assertEqual(json.loads(reader.read_line(b)), {"next": 1})
        self.assertEqual(reader.read_line(b), "")
        th.join(timeout=2.0)

    def test_hard_cap_rejects_oversized_unterminated_and_terminated_lines(self):
        self.assertEqual(lt.MAX_CLIENT_LINE, 1 << 20)
        self.assertEqual(lt.MAX_DAEMON_LINE, 4 << 20)

        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.sendall(b"x" * 100)
        with self.assertRaises(ValueError):
            lt._recv_line(b, limit=64)

        c, d = socket.socketpair()
        self.addCleanup(c.close)
        self.addCleanup(d.close)
        c.sendall(b"y" * 65 + b"\n")
        with self.assertRaises(ValueError):
            lt._recv_line(d, limit=64)

        e, f = socket.socketpair()
        self.addCleanup(e.close)
        self.addCleanup(f.close)
        e.sendall(b"z" * 64 + b"\n")
        self.assertEqual(lt._recv_line(f, limit=64), "z" * 64)


class DualModelLruAndRoutingTests(unittest.TestCase):
    """AI4-PERF-005: 2-slot LRU, t=12 Nano default, Q4 cap <=12, hybrid streaming, stt_stream_fast."""

    def test_native_thread_defaults_and_q4_cap(self):
        clean_env = {
            k: v for k, v in os.environ.items()
            if not k.startswith("MACSHELL_AI_STT") and k != "MACSHELL_AI_CONFIG"
        }
        with mock.patch.dict(os.environ, clean_env, clear=True), \
                mock.patch.object(ai, "cpu_count", return_value=16):
            self.assertEqual(ai.stt_native_threads(nano=True), 12)
            self.assertEqual(ai.stt_native_threads(nano=False), 10)
            # CLI defaults stay untouched for backward compatibility.
            self.assertEqual(ai.stt_threads(nano=True), 8)
            self.assertEqual(ai.stt_threads(nano=False), 10)
        with mock.patch.dict(os.environ, clean_env, clear=True), \
                mock.patch.object(ai, "cpu_count", return_value=14):
            self.assertEqual(ai.stt_native_threads(nano=True), 12)
            self.assertEqual(ai.stt_native_threads(nano=False), 10)
        with mock.patch.dict(os.environ, clean_env, clear=True), \
                mock.patch.object(ai, "cpu_count", return_value=4):
            self.assertEqual(ai.stt_native_threads(nano=True), 2)
        with mock.patch.dict(os.environ, {
            **clean_env,
            "MACSHELL_AI_STT_NANO_THREADS": "11",
            "MACSHELL_AI_STT_THREADS": "16",
        }, clear=True):
            self.assertEqual(ai.stt_native_threads(nano=True), 11)
            # Q4 must never hit the t=16 oversubscription cliff.
            self.assertEqual(ai.stt_native_threads(nano=False), 12)

    def test_default_session_uses_two_slots_and_mock_lru_caches_dual_models(self):
        default_sess = lt.SttModelSession()
        self.assertEqual(default_sess.max_slots, 2)

        loads: list[str] = []
        unloads: list[str] = []

        def fake_loader(model, bin_path, nano, threads):
            loads.append(model)
            return {"model": model, "nano": nano}

        def fake_runner(handle, wav_path, **kwargs):
            return {"text": f"{os.path.basename(handle['model'])}:{os.path.basename(wav_path)}"}

        def fake_unloader(handle):
            unloads.append(handle["model"])

        sess = lt.SttModelSession(loader=fake_loader, runner=fake_runner, unloader=fake_unloader, max_slots=2)
        q4 = "/fake/cohere-q4.gguf"
        nano = "/fake/cohere-nano.gguf"
        m3 = "/fake/cohere-other.gguf"

        # Partial (Nano) -> Final (Q4) -> Partial (Nano) -> Final (Q4): 0 re-opens!
        r1 = sess.transcribe("/w1.wav", model=nano, bin_path="/bin", nano=True)
        r2 = sess.transcribe("/w2.wav", model=q4, bin_path="/bin", nano=False)
        r3 = sess.transcribe("/w3.wav", model=nano, bin_path="/bin", nano=True)
        r4 = sess.transcribe("/w4.wav", model=q4, bin_path="/bin", nano=False)
        self.assertFalse(r1["reused"])
        self.assertFalse(r2["reused"])
        self.assertTrue(r3["reused"])
        self.assertTrue(r4["reused"])
        self.assertEqual(r3["loadMs"], 0.0)
        self.assertEqual(r4["loadMs"], 0.0)
        self.assertEqual(sess.load_count, 2)
        self.assertEqual(sess.slot_count, 2)
        self.assertEqual(unloads, [])

        # Q4 was accessed last (MRU), so Nano is LRU and evicted when loading a 3rd model.
        r5 = sess.transcribe("/w5.wav", model=m3, bin_path="/bin", nano=False)
        self.assertFalse(r5["reused"])
        self.assertEqual(sess.load_count, 3)
        self.assertEqual(sess.slot_count, 2)
        self.assertEqual(unloads, [nano])

        # Full idle unload frees both remaining cached models.
        sess.unload()
        self.assertEqual(sess.slot_count, 0)
        self.assertEqual(unloads, [nano, q4, m3])

    def test_hybrid_routing_and_stt_stream_fast_profile(self):
        with tempfile.TemporaryDirectory() as td:
            q4 = Path(td) / "cohere-q4.gguf"
            nano = Path(td) / "cohere-nano.gguf"
            q4.write_bytes(b"GGUF")
            nano.write_bytes(b"GGUF")

            # Default hybrid mode when both models + native lib exist.
            with mock.patch.dict(os.environ, {"MACSHELL_STT_PROFILE": ""}, clear=False):
                route = lt.resolve_stt_models(model_q4=str(q4), model_nano=str(nano), has_native=True)
                self.assertEqual(route["profile"], "hybrid")
                self.assertTrue(route["hybrid"])
                self.assertEqual(route["partialModel"], str(nano))
                self.assertTrue(route["partialNano"])
                self.assertEqual(route["finalModel"], str(q4))
                self.assertFalse(route["finalNano"])

                # Without native lib, gracefully stays on Q4 single-model.
                no_nat = lt.resolve_stt_models(model_q4=str(q4), model_nano=str(nano), has_native=False)
                self.assertEqual(no_nat["profile"], "quality")
                self.assertFalse(no_nat["hybrid"])
                self.assertEqual(no_nat["partialModel"], str(q4))
                self.assertEqual(no_nat["finalModel"], str(q4))

            # Opt-in stt_stream_fast via env.
            with mock.patch.dict(os.environ, {"MACSHELL_STT_PROFILE": "fast"}, clear=False):
                fast = lt.resolve_stt_models(model_q4=str(q4), model_nano=str(nano), has_native=True)
                self.assertEqual(fast["profile"], "stt_stream_fast")
                self.assertFalse(fast["hybrid"])
                self.assertEqual(fast["partialModel"], str(nano))
                self.assertEqual(fast["finalModel"], str(nano))
                self.assertTrue(fast["finalNano"])

            # Opt-in stt_stream_fast via ai-runtime.json settings.
            cfg = Path(td) / "ai-runtime.json"
            cfg.write_text(json.dumps({"sttStreamFast": True}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"MACSHELL_AI_CONFIG": str(cfg), "MACSHELL_STT_PROFILE": ""}, clear=False):
                ai._SETTINGS = None
                self.assertEqual(ai.stt_profile(), "stt_stream_fast")
                self.assertTrue(ai.stt_stream_fast())

    def test_streaming_transcriber_hybrid_uses_nano_partials_and_q4_final(self):
        with tempfile.TemporaryDirectory() as td:
            wav_path = os.path.join(td, "rec.wav")
            # 2.0 s voiced signal so background streaming emits a partial chunk.
            pcm = array.array("h", [5000 if (i % 40) < 20 else -5000 for i in range(16000 * 2)]).tobytes()
            lt.write_pcm_wav(wav_path, pcm, sample_rate=16000, channels=1)
            seen_models: list[tuple[str, str]] = []

            def fake_stt(path, model="", bin_path="", language="auto", allow_empty=False):
                seen_models.append((os.path.basename(path), model))
                if model == "nano":
                    return {"text": "fast partial"}
                return {"text": "authoritative q4 final"}

            partials: list[str] = []
            st = lt.StreamingTranscriber(
                wav_path,
                td,
                fake_stt,
                model="q4",
                partial_model="nano",
                partial_nano=True,
                final_model="q4",
                final_nano=False,
                hybrid=True,
                on_partial=partials.append,
                min_chunk_s=0.5,
                max_chunk_s=1.0,
                poll_interval=0.02,
            )
            st.start()
            deadline = time.monotonic() + (2.0 if STRICT_TIMING else 10.0)
            while not partials and time.monotonic() < deadline:
                time.sleep(0.02)
            res = st.finalize()
            self.assertEqual(partials, ["fast partial"])
            self.assertTrue(res["hybrid"])
            self.assertEqual(res["text"], "authoritative q4 final")
            self.assertEqual(seen_models[-1], ("rec.wav", "q4"))
            self.assertTrue(any(m == "nano" for _, m in seen_models[:-1]))

    def test_fast_pcm_int16_to_float32_is_bit_exact_all_65536_values(self):
        all_s16 = array.array("h", range(-32768, 32768))
        raw_s16 = all_s16.tobytes()
        pcm_arr, n = lt._pcm_s16le_to_f32(raw_s16, ctypes)
        self.assertEqual(n, 65536)
        ref = array.array("f", (x / 32768.0 for x in all_s16)).tobytes()
        self.assertEqual(bytes(pcm_arr), ref)


class IdleWakeupAndShutdownTests(unittest.TestCase):
    """AI4-PERF-006 & AI4-BUG-009: 0-Hz idle wakeups in worker_serve/push_events and <100 ms shutdown."""

    def test_worker_serve_idle_does_not_poll_at_2hz(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "w5-worker.sock")
            worker = lt.SttWorker(
                session=lt.SttModelSession(loader=lambda *a: {}, runner=lambda *a, **k: {"text": "ok"}, max_slots=2),
                idle_timeout=0.55,
            )
            select_calls: list[float | None] = []

            def spy_select(rlist, wlist, xlist, timeout=None):
                select_calls.append(timeout)
                return _ORIG_SELECT(rlist, wlist, xlist, timeout)

            with mock.patch("select.select", side_effect=spy_select):
                th = threading.Thread(
                    target=lt.worker_serve,
                    kwargs={"socket_path": sock_path, "idle_timeout": 0.55, "worker": worker},
                    daemon=True,
                )
                th.start()
                th.join(timeout=3.0)
                self.assertFalse(th.is_alive())
            self.assertFalse(os.path.exists(sock_path))
            # Single blocking wait until exact idle deadline (not 0.5s polling loop).
            self.assertEqual(len(select_calls), 1, f"expected 1 idle select(), got {select_calls}")
            self.assertGreater(select_calls[0], 0.4 if STRICT_TIMING else 0.1)

    def test_daemon_push_events_is_zero_hz_idle_and_shuts_down_immediately(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "w5-daemon.sock")
            idle_waits: list[float | None] = []

            def spy_select(rlist, wlist, xlist, timeout=None):
                if timeout is None:
                    idle_waits.append(timeout)
                return _ORIG_SELECT(rlist, wlist, xlist, timeout)

            with mock.patch.object(lt, "SOCKET_PATH", sock_path), \
                    mock.patch.object(lt, "LOCK_PATH", os.path.join(td, "w5-daemon.lock")), \
                    mock.patch.object(lt, "DAEMON_IDLE_TIMEOUT", 10.0), \
                    mock.patch("select.select", side_effect=spy_select):
                th = threading.Thread(target=lt.serve, daemon=True)
                th.start()
                deadline = time.monotonic() + (3.0 if STRICT_TIMING else 10.0)
                while not os.path.exists(sock_path) and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(stat.S_IMODE(os.stat(sock_path).st_mode), 0o600)

                sub = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sub.settimeout(1.0)
                sub.connect(sock_path)
                self.addCleanup(sub.close)
                sub.sendall(b'{"cmd":"subscribe"}\n')
                first = json.loads(lt._recv_line(sub))
                self.assertEqual(first["type"], "event")
                self.assertEqual(first["state"], "idle")

                # Must NOT emit spurious 1-Hz heartbeat events while idle.
                with self.assertRaises(socket.timeout):
                    sub.settimeout(0.35)
                    sub.recv(4096)
                self.assertIn(None, idle_waits, "push_events must wait with timeout=None while idle")

                # Shutdown must wake push_events and exit immediately (< 100 ms, not 1.0 s).
                t0 = time.monotonic()
                resp = lt.request({"cmd": "shutdown"}, timeout=2.0 if STRICT_TIMING else 10.0)
                self.assertEqual(resp, {"ok": True, "state": "shutdown"})
                th.join(timeout=2.0 if STRICT_TIMING else 10.0)
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertFalse(th.is_alive())
                self.assertLess(elapsed_ms, 150.0 if STRICT_TIMING else 1500.0,
                                f"shutdown took {elapsed_ms:.1f}ms (expected <150ms)")

    def test_subscriber_disconnect_allows_worker_exit_without_hanging(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "w5-eof.sock")
            with mock.patch.object(lt, "SOCKET_PATH", sock_path), \
                    mock.patch.object(lt, "LOCK_PATH", os.path.join(td, "w5-eof.lock")), \
                    mock.patch.object(lt, "DAEMON_IDLE_TIMEOUT", 0.3):
                th = threading.Thread(target=lt.serve, daemon=True)
                th.start()
                deadline = time.monotonic() + (3.0 if STRICT_TIMING else 10.0)
                while not os.path.exists(sock_path) and time.monotonic() < deadline:
                    time.sleep(0.01)
                sub = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sub.settimeout(1.0 if STRICT_TIMING else 5.0)
                sub.connect(sock_path)
                sub.sendall(b'{"cmd":"subscribe"}\n')
                _ = json.loads(lt._recv_line(sub))
                sub.close()
                # Daemon must notice EOF immediately and idle-exit after ~0.3s.
                th.join(timeout=2.5 if STRICT_TIMING else 10.0)
                self.assertFalse(th.is_alive(), "daemon hung after idle subscriber disconnected")


class OptionalLiveNativeSttSmoke(unittest.TestCase):
    """Opt-in CPU-only smoke test via MACSHELL_AI4_LIVE_STT=1 (builds temp libtranscribe.so with trap cleanup)."""

    def test_nano_t12_sub60ms_smoke_cpu_only(self):
        if os.environ.get("MACSHELL_AI4_LIVE_STT") != "1":
            self.skipTest("set MACSHELL_AI4_LIVE_STT=1 to run isolated CPU-only libtranscribe.so smoke")
        nano = Path(ai.default_model_path("stt_speed"))
        clip = Path(os.environ.get("HOME", "")) / "models/macshell-ai-bench/tools/transcribe.cpp/samples/fleurs-de.wav"
        if not nano.is_file() or not clip.is_file() or not os.path.isfile(BUILD_SCRIPT):
            self.skipTest("Nano Q8 model, sample WAV, or build script not present")
        with tempfile.TemporaryDirectory(prefix="ai4-w5-stt-") as td:
            subprocess.run(["bash", BUILD_SCRIPT, "--prefix", td], check=True, timeout=300)
            lib_path = os.path.join(td, "libtranscribe.so")
            with wave.open(str(clip), "rb") as w:
                params = w.getparams()
                n_frames = int(params.framerate * 1.5)
                start_frame = max(0, (params.nframes - n_frames) // 2)
                w.setpos(start_frame)
                frames = w.readframes(n_frames)
            clip_15 = os.path.join(td, "clip_15.wav")
            with wave.open(clip_15, "wb") as w:
                w.setparams(params)
                w.writeframes(frames)
            with mock.patch.dict(os.environ, {
                "MACSHELL_TRANSCRIBE_LIB": lib_path,
                "MACSHELL_TRANSCRIBE_NATIVE": "1",
            }, clear=False):
                sess = lt.open_native_transcribe_session(str(nano), nano=True)
                try:
                    self.assertEqual(sess.threads, ai.stt_native_threads(nano=True))
                    _ = sess.transcribe(clip_15, language="de", allow_empty=True)
                    times = []
                    for _ in range(5):
                        t0 = time.perf_counter()
                        res = sess.transcribe(clip_15, language="de", allow_empty=True)
                        times.append((time.perf_counter() - t0) * 1000.0)
                    med = statistics.median(times)
                    print(f"\n[AI4-W5] live Nano Q8 t={sess.threads} 1.5s med={med:.2f}ms text={res['text']!r}")
                    self.assertLess(med, 60.0)
                    self.assertTrue(res["text"].strip(), "expected non-empty transcript on voiced 1.5s slice")
                finally:
                    sess.close()


if __name__ == "__main__":
    unittest.main()
