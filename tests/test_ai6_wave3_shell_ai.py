"""Item 557 AI6-Wave 3: Shell AI core proc races, tiny KV cache/SSE, /proc lease cache, zero-disk capture,
prompt-prefix cache alignment and ai_core.load_shell_config() stat cache. CPU-only, isolated temp dirs."""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import pathlib
import queue
import socket
import statistics
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


host = _load("shell_ai_ai6w3", "shell-ai.py")
core = host._core()
ai_core = host._ac()


class _FakeProc:
    pid = 424242

    def __init__(self, rc=None):
        self.rc = rc

    def poll(self):
        return self.rc


class ProcRaceAndLeaseTests(unittest.TestCase):
    def test_reap_and_health_use_local_proc_snapshot(self):
        class TogglingSlot(core.LlamaSlot):
            def __init__(self, fake):
                super().__init__()
                self._fake = fake
                self._reads = 0

            @property
            def proc(self):
                self._reads += 1
                return self._fake if self._reads % 2 == 1 else None

            @proc.setter
            def proc(self, value):
                self._fake = value

        slot = TogglingSlot(_FakeProc(None))
        slot.reap()                     # old: self.proc evaluated twice -> None.poll() AttributeError
        slot._is_healthy()

    def test_status_is_thread_safe_while_stop_clears_proc(self):
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.router = core.LlamaSlot()
        d._gate = ai_core.CancelGate()
        d._jobs = queue.Queue()
        d._stopping = False
        d._stop = False
        d._conns = set()
        d.proc = _FakeProc(None)
        errors = []

        def stopper():
            try:
                for _ in range(120):
                    d.proc = _FakeProc(None)
                    d.stop_llama()
            except Exception as e:  # pragma: no cover
                errors.append(repr(e))

        with unittest.mock.patch.object(core._core, "terminate_group", lambda p: None), \
                unittest.mock.patch.object(core, "load_config", lambda: {"aiEnabled": True}):
            t = threading.Thread(target=stopper)
            t.start()
            for _ in range(120):
                a, b = socket.socketpair()
                try:
                    a.sendall(b'{"op":"status"}\n')
                    self.assertTrue(d.handle(b))
                    reply = json.loads(a.recv(65536).split(b"\n", 1)[0])
                    self.assertTrue(reply["ok"])
                finally:
                    a.close()
                    b.close()
            t.join(timeout=10)
        self.assertEqual(errors, [])

    def test_lease_owned_cache_is_bounded_and_locked(self):
        cache = core._LEASE_OWNED
        old_max = cache.maxsize
        cache.clear()
        cache.maxsize = 3
        try:
            for i in range(6):
                cache.mark((20000 + i, 100 + i, f"k{i}"))
            self.assertEqual(len(cache), 3)
            self.assertNotIn((20000, 100, "k0"), cache)
            self.assertIn((20005, 105, "k5"), cache)

            def add(base):
                for i in range(40):
                    cache.mark((30000 + base + i, 999, "k"))
            threads = [threading.Thread(target=add, args=(i * 1000,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)
            self.assertEqual(len(cache), 3)
        finally:
            cache.maxsize = old_max
            cache.clear()

    def test_lease_reply_updates_last_under_lock_and_uses_realpath_cache(self):
        with tempfile.TemporaryDirectory() as td:
            model = pathlib.Path(td) / "m.gguf"
            model.write_bytes(b"GGUF")
            d = core.Daemon.__new__(core.Daemon)
            core.LlamaSlot.__init__(d)
            d.router = core.LlamaSlot()
            d.port, d.key, d.model, d.num_slots = 23456, "k", str(model), 3
            d.proc = _FakeProc(None)
            d.idle = 30.0
            d.last = time.monotonic()
            before = d.last
            d._publish_lease()
            core._REALPATH_CACHE.clear()
            a = core._realpath(str(model))
            b = core._realpath(str(model))
            self.assertEqual(a, b)
            out = d._lease_reply(d._lease, str(model), role="chat")
            self.assertTrue(out["ok"])
            self.assertGreater(d.last, before + core.LEASE_HOLD - d.idle - 10)
            self.assertEqual(out["slot"], 0)


class ProcLeaseCacheTests(unittest.TestCase):
    def test_port_owned_cached_below_10us(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        try:
            port = srv.getsockname()[1]
            pid = os.getpid()
            ai_core._PROC_OWNED_CACHE.clear()
            ai_core._PROC_START_CACHE.clear()
            self.assertTrue(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))
            # Warmup fills the caches and lets the interpreter settle before timing.
            for _ in range(50):
                self.assertTrue(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))
            # Best of three short rounds so a single OS preemption spike cannot
            # push the median over the 10 µs budget.
            best = float("inf")
            for _ in range(3):
                samples = []
                for _ in range(50):
                    t0 = time.perf_counter()
                    self.assertTrue(ai_core.port_owned_by_process_group(port, pid, host="127.0.0.1"))
                    samples.append((time.perf_counter() - t0) * 1000.0)
                best = min(best, statistics.median(samples))
            if STRICT_TIMING:
                self.assertLess(best, 0.01, f"cached /proc lease check best median {best:.4f} ms")
        finally:
            srv.close()


class TinyCacheAndSSETests(unittest.TestCase):
    def test_build_tiny_cmd_has_kv_cache_flags(self):
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            m = d / "tiny.gguf"
            m.write_bytes(b"GGUF")
            cmd = core.build_tiny_cmd(str(m), 1234, d / "k", server="/fake/llama")
            self.assertIn("--cache-prompt", cmd)
            self.assertIn("-nr", cmd)

    def test_tiny_request_uses_cache_prompt_and_non_stream_path(self):
        bodies = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                bodies.append(body)
                data = json.dumps({"choices": [{"message": {"content": "chat"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            d = core.Daemon.__new__(core.Daemon)
            core.LlamaSlot.__init__(d)
            d.router = core.LlamaSlot()
            d._prepare_backend = lambda force_chat=False: (None, ("127.0.0.1", srv.server_address[1], "k"))
            d._answer_chat = lambda *a, **k: {"ok": True, "chat": True}
            cancel = threading.Event()
            out = d._answer_tiny("Was ist ein Thread?", "127.0.0.1", srv.server_address[1], "k", cancel=cancel)
            self.assertTrue(out["ok"])
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(len(bodies), 1)
        self.assertTrue(bodies[0]["cache_prompt"])
        self.assertIs(bodies[0]["stream"], False)

    def test_tiny_prewarm_sets_cache_prompt(self):
        seen = []

        def fake_json(h, p, method, path, body, key, timeout):
            seen.append(body)
            return 200, {"choices": [{"message": {"content": "ok"}}]}

        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.router = core.LlamaSlot()
        d._start_chat_beside_router = lambda: False
        d._prepare_backend = lambda force_chat=False: (None, ("127.0.0.1", 1, "k"))
        d._routed = True
        with unittest.mock.patch.object(core, "http_json", fake_json):
            out = d.prewarm()
        self.assertTrue(out["ok"])
        self.assertTrue(seen[0]["cache_prompt"])

    def test_sse_over_64k_line_returns_error_not_silent_drop(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b"data: " + b"x" * (70 * 1024) + b"\n\n")
                self.wfile.flush()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            status, _ = core.http_chat_stream("127.0.0.1", srv.server_address[1],
                                              {"messages": []}, "", 5.0, None)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(status, 413)

    def test_cancel_already_set_before_guard_aborts_under_100ms(self):
        gate = ai_core.CancelGate()
        gate.event.set()
        a, b = socket.socketpair()
        timed_out = False
        try:
            guard = core.stream_guard(a, gate.event, time.monotonic() + 2.5)
            t0 = time.monotonic()
            a.settimeout(2.0)
            try:
                data = a.recv(16)
            except TimeoutError:
                timed_out = True
                data = b""
            except OSError:
                data = b""
            elapsed = time.monotonic() - t0
            guard.set()
        finally:
            a.close()
            b.close()
        self.assertEqual(data, b"")
        self.assertFalse(timed_out, "pre-set cancel blocked until the socket timeout instead of aborting")
        if STRICT_TIMING:
            self.assertLess(elapsed, 0.1, f"pre-set cancel did not abort guard ({elapsed * 1000:.1f} ms)")

    def test_cancel_wakes_guard_without_20hz_polling(self):
        class WatchingCancel(ai_core._WatchEvent):
            def __init__(self):
                super().__init__()
                self.wait_calls = 0

            def wait(self, timeout=None):
                self.wait_calls += 1
                return super().wait(timeout)

        shutdown = threading.Event()

        class FakeSock:
            def shutdown(self, how):
                shutdown.set()

        cancel = WatchingCancel()
        done = core.stream_guard(FakeSock(), cancel, time.monotonic() + 30.0)
        time.sleep(0.15)
        cancel.set()
        self.assertTrue(shutdown.wait(0.5))
        self.assertLessEqual(cancel.wait_calls, 1)
        done.set()


class SelectionAndClientTests(unittest.TestCase):
    def test_selection_prompt_shares_system_prefix(self):
        self.assertTrue(core.SELECTION_SYSTEM_PROMPT.startswith(core.SYSTEM_PROMPT))
        msgs = core.build_selection_messages("Was?", "markierter text", {"class": "kitty", "title": "t"})
        self.assertEqual(msgs[0]["role"], "system")
        self.assertTrue(msgs[0]["content"].startswith(core.SYSTEM_PROMPT))
        self.assertIn("untrusted", msgs[0]["content"])

    def test_client_sel_ask_does_not_call_blocking_harvest(self):
        class FakeClient:
            def __init__(self):
                self.opened = 0

            def open(self, opener, req_id, kind, fallback, timeout):
                self.opened += 1

            def drop(self, kind):
                return False

            def write(self, obj):
                pass

        cfg = {"aiEnabled": True}
        client = FakeClient()
        with unittest.mock.patch.object(core, "load_config", lambda: cfg), \
                unittest.mock.patch.object(core, "harvest_selection", side_effect=AssertionError("sync harvest")), \
                unittest.mock.patch.object(core, "harvest_active_window", side_effect=AssertionError("sync window")):
            t0 = time.monotonic()
            host._client_request({"op": "ask", "id": 1, "q": "@sel Was ist das?", "stream": True}, client)
            took = time.monotonic() - t0
        self.assertEqual(client.opened, 1)
        if STRICT_TIMING:
            self.assertLess(took, 0.2)

    def test_harvest_selection_has_bounded_total_budget(self):
        timeouts = []

        def slow_run(cmd, timeout=2.0):
            timeouts.append(timeout)
            time.sleep(max(0.0, timeout))
            return ""

        with unittest.mock.patch.object(core, "_run_text", slow_run):
            t0 = time.monotonic()
            out = core.harvest_selection()
            took = time.monotonic() - t0
        self.assertEqual(out, "")
        if STRICT_TIMING:
            self.assertLess(took, 0.8)
        self.assertLessEqual(max(timeouts), core.HARVEST_TOTAL_TIMEOUT)
        self.assertLessEqual(len(timeouts), 3)

    def test_ask_supersede_flag_outdates_queued_old_ticket(self):
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.router = core.LlamaSlot()
        d._gate = ai_core.CancelGate()
        d._jobs = queue.Queue()
        d._stopping = False
        d._stop = False
        d._conns = set()
        old_ticket = d._gate.ticket()
        a, b = socket.socketpair()
        try:
            a.sendall(b'{"op":"ask","q":"hallo","supersede":true}\n')
            with unittest.mock.patch.object(core, "server_fast_path", lambda q: None):
                handled = d.handle(b)
            self.assertFalse(handled)
            job = d._jobs.get_nowait()
            self.assertEqual(job[3], d._gate.ticket())
            self.assertFalse(d._gate.begin(old_ticket))
            self.assertTrue(d._gate.begin(job[3]))
        finally:
            a.close()
            b.close()


class ZeroDiskCaptureTests(unittest.TestCase):
    def test_capture_screen_uses_grim_jpeg_stdout_without_disk(self):
        jpeg = b"\xff\xd8\xff\xe0" + b"J" * 32
        seen = []

        class P:
            returncode = 0
            stdout = jpeg

        def fake_run(cmd, **kwargs):
            seen.append(cmd)
            return P()

        with unittest.mock.patch.object(core, "harvest_active_window", lambda: {"at": [1, 2], "size": [640, 480]}), \
                unittest.mock.patch.object(core._subprocess(), "run", fake_run), \
                unittest.mock.patch.object(core._c("tempfile"), "mkdtemp", side_effect=AssertionError("disk capture")), \
                unittest.mock.patch.object(core, "resize_image_jpeg", side_effect=AssertionError("magick resize")):
            b64, win, err = core.capture_screen_b64()
        self.assertEqual(err, "")
        self.assertEqual(base64.b64decode(b64), jpeg)
        self.assertEqual(win["size"], [640, 480])
        cmd = seen[0]
        self.assertEqual(cmd[:5], ["grim", "-t", "jpeg", "-q", "85"])
        self.assertEqual(cmd[-1], "-")
        self.assertIn("1,2 640x480", cmd)


class ContentSearchNoPermanentIndexTests(unittest.TestCase):
    def test_fallback_does_not_cache_providers_module(self):
        old = core._PROVIDERS_MOD
        core._PROVIDERS_MOD = None
        hits = [{"kind": "content", "title": "x.md", "sub": "sub"}]
        try:
            with unittest.mock.patch.object(core, "_content_search_socket", lambda q: None), \
                    unittest.mock.patch.object(core, "_content_search_subprocess", lambda q: hits):
                self.assertEqual(core.content_search("docker"), hits)
            self.assertIsNone(core._PROVIDERS_MOD, "fallback must not keep a second trigram index in memory")
        finally:
            core._PROVIDERS_MOD = old

    def test_injected_providers_override_still_used_for_compat(self):
        calls = []

        class FakeMod:
            def search(self, query, providers=None, budget=None):
                calls.append((query, providers))
                return [{"kind": "content", "title": "local.md", "sub": "x"}]

            def kill_children(self):
                calls.append("kill")

        old = core._PROVIDERS_MOD
        core._PROVIDERS_MOD = FakeMod()
        try:
            with unittest.mock.patch.object(core, "_content_search_socket", lambda q: None):
                hits = core.content_search("docker")
        finally:
            core._PROVIDERS_MOD = old
        self.assertEqual(hits[0]["title"], "local.md")
        self.assertEqual(calls, [("docker", ["content"]), "kill"])


class ContentSearchFailureTests(unittest.TestCase):
    def test_safe_content_search_logs_failure_and_finish_uses_it(self):
        with tempfile.TemporaryDirectory() as td:
            with unittest.mock.patch.dict(os.environ, {"XDG_CACHE_HOME": td}):
                with unittest.mock.patch.object(core, "content_search", side_effect=RuntimeError("boom")) as search:
                    self.assertEqual(core._safe_content_search("docker"), [])
                log = pathlib.Path(td) / "macshell" / "shell-ai-diag.log"
                rec = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
                self.assertEqual(rec["event"], "content_search_failed")
                self.assertEqual(rec["error"], "RuntimeError")
                reply = {"actions": [{"tool": "search_files", "args": {"query": "notizen über docker"}}]}
                with unittest.mock.patch.object(core, "_direct_scope_query", lambda q: "notizen über docker"), \
                        unittest.mock.patch.object(core, "content_search", side_effect=RuntimeError("boom")) as search:
                    result = core.Daemon.finish(None, reply, "notizen über docker")
                self.assertEqual(search.call_count, 2, "initial search and scoped fallback both use the safe helper")
                self.assertTrue(result["ok"])
                self.assertEqual(result["files"], [])
                lines = log.read_text(encoding="utf-8").strip().splitlines()
                self.assertEqual([json.loads(x)["event"] for x in lines], ["content_search_failed"] * 3)


class ShellConfigStatCacheTests(unittest.TestCase):
    def test_load_shell_config_is_stat_cached_and_returns_copies(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = pathlib.Path(td)
            (cfg_dir / "macbar").mkdir()
            path = cfg_dir / "macbar" / "spotlight-content.json"
            path.write_text(json.dumps({"aiEnabled": True, "contentDirs": ["/notes"]}), encoding="utf-8")
            ai_core._SHELL_CONFIG_CACHE = None
            with unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(cfg_dir)}):
                orig = ai_core.json_load
                with unittest.mock.patch.object(ai_core, "json_load", wraps=orig) as jl:
                    a = ai_core.load_shell_config()
                    b = ai_core.load_shell_config()
                self.assertEqual(jl.call_count, 1)
                self.assertTrue(a["aiEnabled"])
                self.assertEqual(a["contentDirs"], ["/notes"])
                a["aiEnabled"] = False
                a["contentDirs"].append("/evil")
                c = ai_core.load_shell_config()
                self.assertTrue(c["aiEnabled"])
                self.assertEqual(c["contentDirs"], ["/notes"])
                # file mutation changes stat key and is picked up
                path.write_text(json.dumps({"aiEnabled": False, "contentDirs": []}), encoding="utf-8")
                d = ai_core.load_shell_config()
                self.assertFalse(d["aiEnabled"])
                self.assertEqual(d["contentDirs"], [])
        ai_core._SHELL_CONFIG_CACHE = None


if __name__ == "__main__":
    unittest.main()
