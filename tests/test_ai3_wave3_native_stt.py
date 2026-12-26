"""Item 550 AI3-Wave 3: native in-process STT ABI guard, discovery, VAD tail, recording prewarm, req-id guard.

All tests are deterministic, isolated and 100% CPU-only: no live audio, no live daemon, no GPU and no gpu-job.
"""
import ctypes
import importlib.machinery
import importlib.util
import json
import os
import re
import socket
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


def _load_lt():
    loader = importlib.machinery.SourceFileLoader("w3_native_stt_live_transcribe", LIVE_TRANSCRIBE_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


lt = _load_lt()


class _FakeFn:
    def __init__(self, fn):
        self._fn = fn
        self.restype = None
        self.argtypes = None

    def __call__(self, *args):
        return self._fn(*args)


class _FakeLib:
    """Stand-in for ctypes.CDLL that allows function attribute assignments."""

    def __init__(self, sizes=None, include_abi=True):
        self._sizes = sizes or {}
        if include_abi:
            self.transcribe_abi_struct_size = _FakeFn(lambda which: self._sizes.get(int(which), 0))

    def __getattr__(self, name):
        if name.startswith("transcribe_"):
            return _FakeFn(lambda *a: 0)
        raise AttributeError(name)


class _MissingAbiLib(_FakeLib):
    def __init__(self):
        super().__init__(include_abi=False)

    def __getattr__(self, name):
        if name == "transcribe_abi_struct_size":
            raise AttributeError(name)
        return super().__getattr__(name)


class AbiGuardTests(unittest.TestCase):
    def setUp(self):
        lt._NATIVE_LIBS.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib_path = os.path.join(self.tmp.name, "libtranscribe.so")
        Path(self.lib_path).write_bytes(b"fake")

    def tearDown(self):
        lt._NATIVE_LIBS.clear()

    def _with_cdll(self, fake):
        return mock.patch("ctypes.CDLL", return_value=fake)

    def test_mismatched_sizes_raise_oserror_before_any_init(self):
        fake = _FakeLib({0: 32, 1: 24, 2: 999})
        with self._with_cdll(fake):
            with self.assertRaises(OSError) as cm:
                lt._native_ctypes(self.lib_path)
        self.assertIn("RunParams", str(cm.exception))
        self.assertNotIn(self.lib_path, lt._NATIVE_LIBS)

    def test_zero_size_and_missing_symbol_raise_oserror(self):
        fake = _FakeLib({0: 32, 1: 0, 2: 112})
        with self._with_cdll(fake):
            with self.assertRaises(OSError):
                lt._native_ctypes(self.lib_path)
        with self._with_cdll(_MissingAbiLib()):
            with self.assertRaises(OSError):
                lt._native_ctypes(self.lib_path)

    def test_correct_sizes_are_accepted(self):
        fake = _FakeLib({0: 32, 1: 24, 2: 112})
        with self._with_cdll(fake):
            wrapped = lt._native_ctypes(self.lib_path)
        self.assertEqual(wrapped["path"], self.lib_path)
        self.assertIs(wrapped["lib"], fake)

    def test_open_session_abi_mismatch_falls_back_to_cli_in_stt_session(self):
        model = Path(self.tmp.name) / "cohere.gguf"
        model.write_bytes(b"GGUF" + b"\x00" * 16)
        bin_path = Path(self.tmp.name) / "transcribe-cli"
        bin_path.write_text("#!/bin/sh\nexit 0\n")
        bin_path.chmod(0o755)
        fake = _FakeLib({0: 32, 1: 24, 2: 999})

        sess = lt.SttModelSession()
        env = {
            "MACSHELL_TRANSCRIBE_NATIVE": "1",
            "MACSHELL_TRANSCRIBE_LIB": self.lib_path,
        }
        with mock.patch.dict(os.environ, env, clear=False), self._with_cdll(fake):
            reused, load_ms = sess.ensure_loaded(model=str(model), bin_path=str(bin_path), nano=False)
            self.assertFalse(reused)
            self.assertGreaterEqual(load_ms, 0.0)
            self.assertEqual(sess.backend, "mmap-cli")
            self.assertIsNone(sess._native)
            sess.unload()

    def test_open_native_raises_oserror_on_abi_mismatch(self):
        model = Path(self.tmp.name) / "cohere.gguf"
        model.write_bytes(b"GGUF")
        fake = _FakeLib({0: 16, 1: 24, 2: 112})
        with mock.patch.dict(os.environ, {"MACSHELL_TRANSCRIBE_LIB": self.lib_path}, clear=False), \
                self._with_cdll(fake):
            with self.assertRaises(OSError):
                lt.open_native_transcribe_session(str(model))


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.local_lib = self.home / ".local/lib/macshell-stt/libtranscribe.so"
        self.fast_lib = self.home / "models/macshell-ai-bench/r3/builds/transcribe-fast/lib/libtranscribe.so"
        self.stock_lib = self.home / "models/macshell-ai-bench/tools/transcribe.cpp/build/lib/libtranscribe.so"
        for p in (self.local_lib, self.fast_lib, self.stock_lib):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"fake")

    def _env(self, **extra):
        env = dict(os.environ)
        for k in ("MACSHELL_TRANSCRIBE_LIB", "MACSHELL_TRANSCRIBE_BIN"):
            env.pop(k, None)
        env.update(extra)
        return env

    def test_lib_discovery_precedence(self):
        with mock.patch.object(lt, "HOME", str(self.home)), mock.patch.dict(os.environ, self._env(), clear=True):
            self.assertEqual(lt.discover_transcribe_lib(), os.path.realpath(self.local_lib))
            self.local_lib.unlink()
            self.assertEqual(lt.discover_transcribe_lib(), os.path.realpath(self.fast_lib))
            self.fast_lib.unlink()
            self.assertEqual(lt.discover_transcribe_lib(), os.path.realpath(self.stock_lib))
            explicit = self.home / "explicit.so"
            explicit.write_bytes(b"x")
            with mock.patch.dict(os.environ, {"MACSHELL_TRANSCRIBE_LIB": str(explicit)}, clear=False):
                self.assertEqual(lt.discover_transcribe_lib(), os.path.realpath(explicit))

    def test_default_build_install_path_is_discovered_without_env(self):
        script = Path(BUILD_SCRIPT).read_text(encoding="utf-8")
        match = re.search(r'DEFAULT_PREFIX="\$\{HOME\}(/[^"]+)"', script)
        self.assertIsNotNone(match, "DEFAULT_PREFIX not found in build-libtranscribe.sh")
        self.assertIn("-DCMAKE_INSTALL_LIBDIR=.", script)
        self.assertIn('TRANSCRIBE_SO="$LIBDIR/libtranscribe.so"', script)
        prefix = self.home / match.group(1).lstrip("/")
        fresh = prefix / "libtranscribe.so"
        fresh.parent.mkdir(parents=True, exist_ok=True)
        fresh.write_bytes(b"fresh-default-install")
        # There must be no legacy lib/ copy: the default build installs directly at <prefix>/libtranscribe.so.
        legacy = prefix / "lib" / "libtranscribe.so"
        if legacy.exists():
            legacy.unlink()
        env = self._env()
        with mock.patch.object(lt, "HOME", str(self.home)), mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(lt.discover_transcribe_lib(), os.path.realpath(fresh))

    def test_bin_discovery_prefers_transcribe_fast(self):
        fast_bin = self.home / "models/macshell-ai-bench/r3/builds/transcribe-fast/bin/transcribe-cli"
        stock_bin = self.home / "models/macshell-ai-bench/tools/transcribe.cpp/build/bin/transcribe-cli"
        fast_bin.parent.mkdir(parents=True, exist_ok=True)
        stock_bin.parent.mkdir(parents=True, exist_ok=True)
        fast_bin.write_text("#!/bin/sh\n")
        stock_bin.write_text("#!/bin/sh\n")
        self.assertEqual(lt._discover_transcribe_bin(str(self.home), {}), str(fast_bin))
        fast_bin.unlink()
        self.assertEqual(lt._discover_transcribe_bin(str(self.home), {}), str(stock_bin))
        override = str(self.home / "custom-cli")
        self.assertEqual(
            lt._discover_transcribe_bin(str(self.home), {"MACSHELL_TRANSCRIBE_BIN": override}),
            override,
        )


class VadStreamingParameterTests(unittest.TestCase):
    def test_defaults(self):
        self.assertAlmostEqual(lt.STREAM_MIN_CHUNK_S, 1.6)
        self.assertAlmostEqual(lt.STREAM_MAX_CHUNK_S, 5.5)
        self.assertAlmostEqual(lt.STREAM_POLL_INTERVAL_S, 0.10)

    def test_streaming_transcriber_defaults_use_constants(self):
        st = lt.StreamingTranscriber("/tmp/none.wav", "/tmp", lambda *_a, **_k: {"text": ""})
        self.assertAlmostEqual(st.min_chunk_s, 1.6)
        self.assertAlmostEqual(st.max_chunk_s, 5.5)
        self.assertAlmostEqual(st.poll_interval, 0.10)

    def test_env_overrides_and_clamping(self):
        with mock.patch.dict(os.environ, {
            "MACSHELL_STT_STREAM_MIN_CHUNK_S": "2.0",
            "MACSHELL_STT_STREAM_MAX_CHUNK_S": "6.5",
            "MACSHELL_STT_STREAM_POLL_S": "0.15",
        }, clear=False):
            mod = _load_lt()
            self.assertAlmostEqual(mod.STREAM_MIN_CHUNK_S, 2.0)
            self.assertAlmostEqual(mod.STREAM_MAX_CHUNK_S, 6.5)
            self.assertAlmostEqual(mod.STREAM_POLL_INTERVAL_S, 0.15)
        with mock.patch.dict(os.environ, {
            "MACSHELL_STT_STREAM_MIN_CHUNK_S": "999",
            "MACSHELL_STT_STREAM_MAX_CHUNK_S": "0.01",
            "MACSHELL_STT_STREAM_POLL_S": "0.0001",
        }, clear=False):
            mod = _load_lt()
            self.assertLessEqual(mod.STREAM_MIN_CHUNK_S, 10.0)
            self.assertGreaterEqual(mod.STREAM_MAX_CHUNK_S, mod.STREAM_MIN_CHUNK_S)
            self.assertAlmostEqual(mod.STREAM_POLL_INTERVAL_S, 0.02)
        with mock.patch.dict(os.environ, {
            "MACSHELL_STT_STREAM_MIN_CHUNK_S": "not-a-number",
            "MACSHELL_STT_STREAM_MAX_CHUNK_S": "nan",
            "MACSHELL_STT_STREAM_POLL_S": "inf",
        }, clear=False):
            mod = _load_lt()
            self.assertAlmostEqual(mod.STREAM_MIN_CHUNK_S, 1.6)
            self.assertAlmostEqual(mod.STREAM_MAX_CHUNK_S, 5.5)
            self.assertAlmostEqual(mod.STREAM_POLL_INTERVAL_S, 2.0)  # inf clamped to hi


class RecordingPrewarmTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _fake_core(self, free):
        core = mock.Mock()
        core.vram_free_bytes.return_value = free
        return core

    def test_skipped_when_disabled_or_low_vram(self):
        sock_path = os.path.join(self.tmp.name, "shell-ai.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(sock_path)
        srv.listen(1)
        self.addCleanup(srv.close)
        srv.settimeout(0.2)
        env = {"MACSHELL_SUMMARY_RESIDENT": "1", "MACSHELL_STT_PREWARM_SUMMARY": "0",
               "MACSHELL_SHELL_AI_SOCKET": sock_path}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(lt, "_shared_core", return_value=self._fake_core(8 * 1024 ** 3)):
            self.assertFalse(lt._prewarm_summary_once())
            with self.assertRaises(socket.timeout):
                srv.accept()
        env["MACSHELL_STT_PREWARM_SUMMARY"] = "1"
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(lt, "_shared_core", return_value=self._fake_core(5 * 1024 ** 3)):
            self.assertFalse(lt._prewarm_summary_once())
            with self.assertRaises(socket.timeout):
                srv.accept()

    def test_spawn_returns_none_when_env_disabled(self):
        with mock.patch.dict(os.environ, {"MACSHELL_STT_PREWARM_SUMMARY": "0"}, clear=False):
            self.assertIsNone(lt._spawn_summary_prewarm())

    def test_high_vram_sends_prewarm_ping_and_never_gpu_job(self):
        sock_path = os.path.join(self.tmp.name, "shell-ai.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(sock_path)
        srv.listen(1)
        srv.settimeout(2.0)
        self.addCleanup(srv.close)
        received = []

        def accept_once():
            try:
                conn, _ = srv.accept()
                with conn:
                    data = b""
                    while b"\n" not in data:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    received.append(json.loads(data.split(b"\n", 1)[0]))
            except OSError:
                pass

        th = threading.Thread(target=accept_once, daemon=True)
        th.start()
        env = {"MACSHELL_SUMMARY_RESIDENT": "1", "MACSHELL_STT_PREWARM_SUMMARY": "1",
               "MACSHELL_SHELL_AI_SOCKET": sock_path}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(lt, "_shared_core", return_value=self._fake_core(8 * 1024 ** 3)), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("gpu-job forbidden")):
            self.assertTrue(lt._prewarm_summary_once())
        th.join(timeout=2.0)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0].get("op"), "prewarm")
        self.assertNotIn("gpu-job", json.dumps(received[0]))

    def test_daemon_start_is_non_blocking_with_slow_prewarm(self):
        release = threading.Event()
        started = threading.Event()
        calls = []

        def slow_prewarm():
            calls.append(1)
            started.set()
            release.wait(timeout=2.0)
            return True

        rec_dir = self.tmp.name

        class FakeRecorder:
            def __init__(self, *a, **k):
                self.path = os.path.join(rec_dir, "rec.wav")
                self.tmpdir = rec_dir
                self.proc = None

            def start(self):
                pass

            def seconds(self):
                return 1

            def stop(self, timeout=10.0):
                return 0

            def cleanup(self):
                pass

        avail = {
            "available": True, "bin": "/bin/true", "model": "/tmp/model.gguf",
            "nanoModel": "/tmp/nano.gguf", "summaryAvailable": False,
            "summaryBin": "", "summaryModel": "",
        }
        daemon = lt.Daemon(use_worker=False, streaming=False)
        env = {"MACSHELL_SUMMARY_RESIDENT": "1", "MACSHELL_STT_PREWARM_SUMMARY": "1"}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(lt, "availability", return_value=avail), \
                mock.patch.object(lt, "Recorder", FakeRecorder), \
                mock.patch.object(lt, "_prewarm_summary_once", side_effect=slow_prewarm):
            t0 = time.monotonic()
            res = daemon.start(source="mic", mode="note", language="de")
            elapsed = time.monotonic() - t0
            self.assertEqual(res["state"], "recording")
            if STRICT_TIMING:
                self.assertLess(elapsed, 0.5, "Daemon.start must not wait for the prewarm thread")
            self.assertTrue(started.wait(timeout=1.0))
            self.assertEqual(len(calls), 1)
            release.set()
            time.sleep(0.05)
            daemon.cleanup()

    def test_spawn_thread_is_daemon(self):
        release = threading.Event()
        with mock.patch.dict(os.environ, {
            "MACSHELL_SUMMARY_RESIDENT": "1", "MACSHELL_STT_PREWARM_SUMMARY": "1",
        }, clear=False), mock.patch.object(lt, "_prewarm_summary_once", side_effect=lambda: release.wait(1.0)):
            th = lt._spawn_summary_prewarm()
            self.assertIsNotNone(th)
            self.assertTrue(th.daemon)
            release.set()
            th.join(timeout=1.0)


class SafeReqIdTests(unittest.TestCase):
    def test_rejects_bool_list_dict_and_mirrors_int_or_short_str(self):
        self.assertIsNone(lt._safe_req_id(True))
        self.assertIsNone(lt._safe_req_id(False))
        self.assertIsNone(lt._safe_req_id([1, 2]))
        self.assertIsNone(lt._safe_req_id({"a": 1}))
        self.assertIsNone(lt._safe_req_id(None))
        self.assertEqual(lt._safe_req_id(0), 0)
        self.assertEqual(lt._safe_req_id(17), 17)
        self.assertEqual(lt._safe_req_id("abc"), "abc")
        long_id = "x" * 100
        self.assertEqual(lt._safe_req_id(long_id), "x" * 64)
        self.assertEqual(len(lt._safe_req_id(long_id)), 64)

    def test_client_request_sanitizes_id_in_done_reply(self):
        written = []

        class FakeClient:
            def write(self, obj):
                written.append(obj)

        with tempfile.TemporaryDirectory() as d:
            sock = os.path.join(d, "no.sock")
            with mock.patch.object(lt, "SOCKET_PATH", sock):
                lt._client_request({"cmd": "status", "id": [1, 2]}, FakeClient())
                lt._client_request({"cmd": "status", "id": {"a": 1}}, FakeClient())
                lt._client_request({"cmd": "status", "id": "req-1"}, FakeClient())
        ids = [w.get("id") for w in written]
        self.assertEqual(ids, [None, None, "req-1"])


class BuildScriptTests(unittest.TestCase):
    def test_syntax_and_executable(self):
        self.assertTrue(os.path.isfile(BUILD_SCRIPT))
        self.assertTrue(os.access(BUILD_SCRIPT, os.X_OK))
        res = subprocess.run(["bash", "-n", BUILD_SCRIPT], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_required_cpu_only_flags_and_ldd_guard(self):
        text = Path(BUILD_SCRIPT).read_text(encoding="utf-8")
        for flag in (
            "-DTRANSCRIBE_BUILD_SHARED=ON",
            "-DTRANSCRIBE_VULKAN=OFF",
            "-DTRANSCRIBE_METAL=OFF",
            "-DTRANSCRIBE_CUDA=OFF",
            "-DTRANSCRIBE_HIP=OFF",
            "-DTRANSCRIBE_BUILD_TESTS=OFF",
            "-DTRANSCRIBE_BUILD_EXAMPLES=OFF",
            "-DGGML_NATIVE=ON",
            "-DCMAKE_BUILD_TYPE=Release",
        ):
            self.assertIn(flag, text)
        self.assertIn("ldd", text)
        self.assertIn("libggml-vulkan", text)
        self.assertIn("libvulkan", text)
        self.assertIn("libcuda", text)
        self.assertIn("libhip", text)
        self.assertIn("trap cleanup EXIT", text)
        self.assertIn("flock", text)


if __name__ == "__main__":
    unittest.main()
