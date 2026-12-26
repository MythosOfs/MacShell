"""Item 550 AI3-Wave 2 tests: VRAM pressure guard, content socket provider filter, warmup lease publish,
ngram-mod / MTP speculative args and the text_mtp speed profile. Fully isolated, CPU-only, no live daemons."""
import importlib.util
import json
import os
import pathlib
import signal
import socket
import tempfile
import threading
import time
import types
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


host = _load("shell_ai_ai3w2", "shell-ai.py")
core = host._core()
runtime = _load("ai_runtime_ai3w2", "ai_runtime.py")
GIB = 1024 ** 3


class _AliveProc:
    def __init__(self, pid=None):
        self.pid = os.getpid() if pid is None else pid
        self.returncode = None

    def poll(self):
        return None


class _FakeSelect:
    """Fake select module: records every timeout and stops the serve loop after the first wait."""
    def __init__(self, owner):
        self.owner = owner
        self.timeouts = []

    def select(self, r, w, x, timeout):
        self.timeouts.append(timeout)
        self.owner._stop = True
        return ([], [], [])


def _serve_probe(daemon, **env):
    """Run Daemon.serve() once with a fake select and isolated runtime dir; yield recorded select timeouts."""
    fake_sel = _FakeSelect(daemon)

    class FakeSignal:
        SIGTERM = signal.SIGTERM

        @staticmethod
        def signal(*args, **kwargs):
            return None

    with tempfile.TemporaryDirectory() as td:
        old_env = os.environ.copy()
        try:
            os.environ.clear()
            os.environ.update(old_env)
            os.environ["XDG_RUNTIME_DIR"] = td
            os.environ.pop("MACSHELL_SHELL_AI_IDLE", None)
            os.environ.pop("MACSHELL_SHELL_AI_SHARED_IDLE", None)
            os.environ.pop("MACSHELL_SHELL_AI_VRAM_POLL_S", None)
            for k, v in env.items():
                os.environ[k] = v
            with unittest.mock.patch.object(core, "_select", lambda: fake_sel), \
                    unittest.mock.patch.object(core, "_signal", lambda: FakeSignal()), \
                    unittest.mock.patch.object(core._core, "terminate_group", lambda p: None):
                rc = daemon.serve()
            self_rc_ok = rc == 0
        finally:
            os.environ.clear()
            os.environ.update(old_env)
    if not self_rc_ok:
        raise AssertionError("serve() returned non-zero")
    return fake_sel.timeouts


class VramPressureGuardTests(unittest.TestCase):
    def _daemon(self):
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.router = core.LlamaSlot()
        d.vproc = None
        d.vmodel = ""
        d.vmmproj = ""
        d.vport = 0
        d.vkey = ""
        d.vgpu = False
        d._vverified = False
        d.last = time.monotonic()
        d._stop = False
        d._stopping = False
        d._conns = set()
        d.idle = 600.0
        d.tiny = False
        return d

    def test_gpu_server_select_is_capped_to_vram_poll_window(self):
        d = self._daemon()
        d.proc = _AliveProc()
        with unittest.mock.patch.object(core, "gpu_prefix", lambda: True), \
                unittest.mock.patch.object(core, "vram_free_bytes", lambda: 10 * GIB):
            timeouts = _serve_probe(d, MACSHELL_SHELL_AI_VRAM_POLL_S="0.25")
        self.assertEqual(len(timeouts), 1)
        self.assertLessEqual(timeouts[0], 0.25 + 1e-6)
        self.assertGreater(timeouts[0], 0.0)

    def test_default_poll_window_is_five_seconds(self):
        d = self._daemon()
        d.proc = _AliveProc()
        with unittest.mock.patch.object(core, "gpu_prefix", lambda: True), \
                unittest.mock.patch.object(core, "vram_free_bytes", lambda: 10 * GIB):
            timeouts = _serve_probe(d)
        self.assertEqual(len(timeouts), 1)
        self.assertLessEqual(timeouts[0], 5.0 + 1e-6)
        self.assertGreater(timeouts[0], 4.0)

    def test_no_gpu_models_keeps_long_sleep_with_zero_extra_wakeups(self):
        d = self._daemon()
        d.proc = None
        with unittest.mock.patch.object(core, "gpu_prefix", lambda: True), \
                unittest.mock.patch.object(core, "vram_free_bytes", lambda: 10 * GIB):
            timeouts = _serve_probe(d)
        self.assertEqual(len(timeouts), 1)
        self.assertGreater(timeouts[0], 500.0)

    def test_vram_pressure_below_reserve_yields_zero_idle(self):
        d = self._daemon()
        d.proc = _AliveProc()
        with unittest.mock.patch.object(core, "gpu_prefix", lambda: True), \
                unittest.mock.patch.object(core, "vram_free_bytes", lambda: 1 * GIB):
            self.assertEqual(d._effective_idle(), 0.0)

    def test_shared_idle_high_vram_default_and_env_override(self):
        self.assertEqual(core.SHARED_IDLE_HIGH_VRAM, 1800.0)
        d = self._daemon()
        d.idle = 300.0
        d.proc = _AliveProc()
        with unittest.mock.patch.object(core, "gpu_prefix", lambda: True), \
                unittest.mock.patch.object(core, "vram_free_bytes", lambda: 10 * GIB):
            with unittest.mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MACSHELL_SHELL_AI_IDLE", None)
                os.environ.pop("MACSHELL_SHELL_AI_SHARED_IDLE", None)
                self.assertEqual(d._effective_idle(), 1800.0)
            with unittest.mock.patch.dict(os.environ, {"MACSHELL_SHELL_AI_SHARED_IDLE": "900"}):
                self.assertEqual(d._effective_idle(), 900.0)
            with unittest.mock.patch.dict(os.environ, {"MACSHELL_SHELL_AI_SHARED_IDLE": "-5"}):
                self.assertEqual(core.shared_idle_high_vram(), 1.0)
                self.assertEqual(d._effective_idle(), 300.0)


class ContentSocketTests(unittest.TestCase):
    def _serve(self, sock_path, response_bytes):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(sock_path)
        srv.listen(4)
        received = []

        def loop():
            try:
                conn, _ = srv.accept()
                data = conn.recv(4096).decode("utf-8")
                try:
                    received.append(json.loads(data.strip()))
                except ValueError:
                    received.append(data)
                conn.sendall(response_bytes)
                conn.close()
            except OSError:
                pass
            finally:
                srv.close()

        th = threading.Thread(target=loop, daemon=True)
        th.start()
        return th, received

    def test_sends_content_provider_filter_and_budget(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "sp.sock")
            reply = {"ok": True, "result": [
                {"kind": "window", "title": "ignored"},
                {"kind": "content", "title": "docker.md", "sub": "notes"},
            ]}
            th, received = self._serve(sock_path, json.dumps(reply).encode() + b"\n")
            try:
                with unittest.mock.patch.dict(os.environ, {"MACSHELL_SPOTLIGHT_PROVIDERS_SOCKET": sock_path}):
                    hits = core._content_search_socket("docker")
                th.join(timeout=2.0 if STRICT_TIMING else 8.0)
            finally:
                pass
            self.assertEqual(received, [{"op": "search", "query": "docker",
                                         "providers": ["content"], "budget": 1.0}])
            self.assertEqual([h["title"] for h in hits], ["docker.md"])

    def test_malformed_and_error_responses_fall_back_in_process(self):
        fallback_calls = []

        class FallbackMod:
            def search(self, query, providers=None, budget=None):
                fallback_calls.append((query, providers, budget))
                return [{"kind": "content", "title": "local.md", "sub": "x"}]

            def kill_children(self):
                pass

        for raw in (b"not json\n", b'{"ok": false, "error": "bad"}\n',
                    b'{"ok": true, "result": []}\n',
                    b'{"ok": true, "fallback": true, "result": [{"kind": "content", "title": "x"}]}\n'):
            with tempfile.TemporaryDirectory() as td:
                sock_path = os.path.join(td, "sp.sock")
                th, _ = self._serve(sock_path, raw)
                old = core._PROVIDERS_MOD
                core._PROVIDERS_MOD = FallbackMod()
                try:
                    with unittest.mock.patch.dict(os.environ, {"MACSHELL_SPOTLIGHT_PROVIDERS_SOCKET": sock_path}):
                        hits = core.content_search("docker")
                    th.join(timeout=2.0 if STRICT_TIMING else 8.0)
                finally:
                    core._PROVIDERS_MOD = old
                self.assertEqual(hits[0]["title"], "local.md")
        self.assertEqual(len(fallback_calls), 4)

    def test_socket_error_falls_back(self):
        calls = []

        class FallbackMod:
            def search(self, query, providers=None, budget=None):
                calls.append(query)
                return []

            def kill_children(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            missing = os.path.join(td, "missing.sock")
            old = core._PROVIDERS_MOD
            core._PROVIDERS_MOD = FallbackMod()
            try:
                with unittest.mock.patch.dict(os.environ, {"MACSHELL_SPOTLIGHT_PROVIDERS_SOCKET": missing}):
                    self.assertEqual(core.content_search("docker"), [])
            finally:
                core._PROVIDERS_MOD = old
        self.assertEqual(calls, ["docker"])


class WarmupLeasePublishTests(unittest.TestCase):
    def _server(self, gate=None):
        entered = threading.Event()

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                entered.set()
                if gate is not None:
                    gate.wait(timeout=3.0 if STRICT_TIMING else 12.0)
                b = json.dumps({"status": "ok"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(n)
                b = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, entered

    def _daemon(self, srv):
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.proc = _AliveProc()
        d.port = srv.server_address[1]
        d.key = "k"
        d.model = "m"
        d.num_slots = 1
        d._stopping = False
        d._starting = True
        d._verified = False
        return d

    def test_health_200_publishes_lease_and_marks_verified(self):
        srv, _ = self._server()
        d = self._daemon(srv)
        published = []
        orig = d._publish_lease

        def spy():
            published.append(True)
            orig()

        d._publish_lease = spy
        try:
            with unittest.mock.patch.object(core, "_port_owned_by_process_group", lambda p, pid: True):
                d._spawn_chat_prefix_warmup()
                end = time.monotonic() + (3.0 if STRICT_TIMING else 12.0)
                while time.monotonic() < end and not d.warmed:
                    time.sleep(0.01)
                self.assertTrue(d.warmed)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertTrue(d._verified)
        self.assertFalse(d._starting)
        self.assertTrue(published)
        self.assertIsNotNone(d._lease)

    def test_stale_warm_seq_does_not_publish(self):
        gate = threading.Event()
        srv, entered = self._server(gate)
        d = self._daemon(srv)
        published = []
        d._publish_lease = lambda: published.append(True)
        try:
            with unittest.mock.patch.object(core, "_port_owned_by_process_group", lambda p, pid: True):
                d._spawn_chat_prefix_warmup()
                self.assertTrue(entered.wait(timeout=2.0 if STRICT_TIMING else 8.0))
                d._warm_seq += 1
                gate.set()
                time.sleep(0.15 if STRICT_TIMING else 0.6)
        finally:
            gate.set()
            srv.shutdown()
            srv.server_close()
        self.assertEqual(published, [])
        self.assertFalse(d._verified)
        self.assertTrue(d._starting)

    def test_stopping_does_not_publish(self):
        gate = threading.Event()
        srv, entered = self._server(gate)
        d = self._daemon(srv)
        published = []
        d._publish_lease = lambda: published.append(True)
        try:
            with unittest.mock.patch.object(core, "_port_owned_by_process_group", lambda p, pid: True):
                d._spawn_chat_prefix_warmup()
                self.assertTrue(entered.wait(timeout=2.0 if STRICT_TIMING else 8.0))
                d._stopping = True
                gate.set()
                time.sleep(0.15 if STRICT_TIMING else 0.6)
        finally:
            gate.set()
            srv.shutdown()
            srv.server_close()
        self.assertEqual(published, [])
        self.assertFalse(d._verified)
        self.assertTrue(d._starting)


class SpeculativeArgsTests(unittest.TestCase):
    def _cmd(self, model, **kwargs):
        key = pathlib.Path(self.td) / "k"
        key.write_text("secret\n")
        with unittest.mock.patch.object(core, "gpu_prefix", lambda: True), \
                unittest.mock.patch.object(core, "resolve_llama_prefix",
                                           lambda s=None, **k: ["/usr/bin/gpu-job", "--shared", "/usr/bin/llama-server"]), \
                unittest.mock.patch.object(core, "vram_free_bytes", lambda: 10 * GIB):
            return core.build_llama_cmd(str(model), 9001, key, **kwargs)

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = self._td.name
        with open(os.path.join(self.td, "ai-runtime.json"), "w") as f:
            f.write("{}")
        self._env = unittest.mock.patch.dict(os.environ, {"MACSHELL_AI_CONFIG": os.path.join(self.td, "ai-runtime.json")})
        self._env.start()
        for k in ("MACSHELL_AI_SPEC_TYPE",):
            os.environ.pop(k, None)

    def tearDown(self):
        self._env.stop()
        self._td.cleanup()

    def test_qwen_without_mtp_gets_ngram_mod(self):
        m = pathlib.Path(self.td) / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
        m.write_bytes(b"GGUF")
        cmd = self._cmd(m, draft="")
        self.assertIn("--spec-type", cmd)
        self.assertEqual(cmd[cmd.index("--spec-type") + 1], "ngram-mod")
        self.assertNotIn("-md", cmd)

    def test_spec_type_none_disables_flag(self):
        m = pathlib.Path(self.td) / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
        m.write_bytes(b"GGUF")
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_AI_SPEC_TYPE": "none"}):
            cmd = self._cmd(m, draft="")
        self.assertNotIn("--spec-type", cmd)

    def test_spec_type_invalid_falls_back_to_default_and_valid_is_honored(self):
        m = pathlib.Path(self.td) / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
        m.write_bytes(b"GGUF")
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_AI_SPEC_TYPE": "bogus"}):
            cmd = self._cmd(m, draft="")
        self.assertEqual(cmd[cmd.index("--spec-type") + 1], "ngram-mod")
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_AI_SPEC_TYPE": "ngram-cache"}):
            cmd = self._cmd(m, draft="")
        self.assertEqual(cmd[cmd.index("--spec-type") + 1], "ngram-cache")

    def test_gemma_with_small_mtp_head_uses_draft_mtp_not_ngram_mod(self):
        m = pathlib.Path(self.td) / "gemma-4-E2B-it-Q4_0.gguf"
        m.write_bytes(b"GGUF")
        draft = pathlib.Path(self.td) / "mtp-gemma-4-E2B-it-Q4_0.gguf"
        draft.write_bytes(b"HEAD" * 64)
        cmd = self._cmd(m)
        self.assertEqual(cmd[cmd.index("--spec-type") + 1], "draft-mtp")
        self.assertEqual(cmd[cmd.index("-md") + 1], str(draft))
        self.assertNotIn("ngram-mod", cmd)

    def test_large_draft_model_is_not_paired_as_mtp(self):
        m = pathlib.Path(self.td) / "gemma-4-E2B-it-Q4_0.gguf"
        m.write_bytes(b"GGUF")
        big = pathlib.Path(self.td) / "mtp-gemma-4-E2B-it-Q4_0.gguf"
        with open(big, "wb") as f:
            f.truncate(610 * 1024 * 1024)
        cmd = self._cmd(m)
        self.assertNotIn("-md", cmd)
        self.assertEqual(cmd[cmd.index("--spec-type") + 1], "ngram-mod")


class AiRuntimeTextMtpTests(unittest.TestCase):
    def test_text_mtp_default_model_and_catalog_entry(self):
        self.assertEqual(runtime.DEFAULT_MODELS["text_mtp"], "gemma-4-E2B-it/gemma-4-E2B-it-Q4_0.gguf")
        self.assertEqual(runtime.DEFAULT_MODELS["text"],
                         "macshell-ai-bench/r2/text/Qwen3-4B-Instruct-2507-Q4_K_M.gguf")
        entries = [item for item in runtime.CATALOG if item["key"] == "text_mtp"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["role"], runtime.ROLE_TEXT)
        self.assertIn("MTP", entries[0]["name"])


if __name__ == "__main__":
    unittest.main()
