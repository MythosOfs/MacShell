"""ensure_llama() fires one deduplicated, non-blocking 1-token warm-up once a fresh llama-server is healthy."""
import http.server
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

ASSETS = pathlib.Path(__file__).resolve().parent.parent / "MacShell" / "assets"
sys.path.insert(0, str(ASSETS))


def load(name):
    spec = importlib.util.spec_from_file_location(name + "_dx1w5", ASSETS / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wt = load("writing_tools_core")
nai = load("notif_ai_core")


class Mock:
    def __init__(self, post_status=200, post_delay=0.0, post_gate=None):
        self.posts, self.post_status, self.post_delay = [], post_status, post_delay
        self.post_gate = post_gate
        self.seen = threading.Event()
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def _send(self, status, obj):
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(200, {"status": "ok"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.posts.append(body)
                outer.seen.set()
                if outer.post_gate is not None:
                    outer.post_gate.wait(5.0)
                else:
                    time.sleep(outer.post_delay)
                self._send(outer.post_status, {"choices": [{"message": {"content": "x"}}]})

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def make_wt(m):
    d = wt.Daemon()
    patches = [mock.patch.object(wt, "free_port", lambda: m.port),
               mock.patch.object(wt, "build_llama_cmd", lambda *a, **k: ["sleep", "30"]),
               mock.patch.object(wt, "_port_accepts", lambda p: True),
               mock.patch.object(wt, "_port_owned_by_process_group", lambda *a, **k: True)]
    return d, patches


def make_nai(m):
    d = nai.NotifDaemon()
    patches = [mock.patch.object(nai._core, "free_port", lambda: m.port),
               mock.patch.object(nai, "build_cmd", lambda *a, **k: ["sleep", "30"]),
               mock.patch.object(nai, "_port_accepts", lambda p: True),
               mock.patch.object(nai._core, "port_owned_by_process_group", lambda *a, **k: True)]
    return d, patches


class WarmupTests(unittest.TestCase):
    def setUp(self):
        self.thread_errors = []
        hook = threading.excepthook
        threading.excepthook = lambda a: self.thread_errors.append(a)
        self.addCleanup(setattr, threading, "excepthook", hook)

    def start(self, maker, post_status=200, post_delay=0.0, post_gate=None):
        m = Mock(post_status, post_delay, post_gate)
        self.addCleanup(m.close)
        d, patches = maker(m)
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td.name, "XDG_CACHE_HOME": td.name})
        env.start()
        self.addCleanup(env.stop)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(d.stop_llama)
        return d, m

    def settle(self, m, n):
        deadline = time.monotonic() + (5 if n else 0)
        while len(m.posts) < n and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.2)

    def check_body(self, body, system):
        self.assertEqual(body["max_tokens"], 1)
        self.assertIs(body["cache_prompt"], True)
        self.assertIs(body["stream"], False)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(body["messages"][0], {"role": "system", "content": system})

    def test_hot_path_never_warms_up(self):
        for maker in (make_wt, make_nai):
            d, m = self.start(maker)
            self.assertEqual(d.ensure_llama("/m.gguf"), "")
            self.assertEqual(d.ensure_llama("/m.gguf"), "")
            self.settle(m, 0)
            self.assertEqual(m.posts, [])

    def test_prewarm_fires_once_per_proc_and_again_after_restart(self):
        for maker, system in ((make_wt, wt.COMMON_SYSTEM), (make_nai, nai.COMMON_SYSTEM)):
            d, m = self.start(maker)
            self.assertEqual(d.prewarm("/m.gguf"), "")
            self.assertEqual(d.prewarm("/m.gguf"), "")      # already verified: reaches _warm_up, deduped there
            d._warm_up()
            self.settle(m, 1)
            self.assertEqual(len(m.posts), 1)
            self.check_body(m.posts[0], system)
            d.stop_llama()
            self.assertEqual(d.prewarm("/m.gguf"), "")
            self.settle(m, 2)
            self.assertEqual(len(m.posts), 2)
        self.assertEqual(self.thread_errors, [])

    def test_prewarm_does_not_block_return(self):
        for maker in (make_wt, make_nai):
            gate = threading.Event()
            self.addCleanup(gate.set)
            d, m = self.start(maker, post_gate=gate)
            result = []
            worker = threading.Thread(target=lambda: result.append(d.prewarm("/m.gguf")))
            try:
                t0 = time.monotonic()
                worker.start()
                worker.join(2.0)
                elapsed = time.monotonic() - t0
                self.assertFalse(worker.is_alive(), "prewarm must return while the warm-up request is blocked")
                self.assertEqual(result, [""])
                self.assertTrue(m.seen.wait(5))
                self.assertFalse(gate.is_set())
                if STRICT_TIMING:
                    self.assertLess(elapsed, 0.9)
            finally:
                gate.set()
                worker.join(1.0)

    def test_http_500_is_ignored_and_real_requests_still_work(self):
        for maker in (make_wt, make_nai):
            d, m = self.start(maker, post_status=500)
            self.assertEqual(d.prewarm("/m.gguf"), "")
            self.settle(m, 1)
            self.assertEqual(len(m.posts), 1)
            self.assertEqual(d.ensure_llama("/m.gguf"), "")
        self.assertEqual(self.thread_errors, [])

    def test_connection_error_is_ignored(self):
        for maker in (make_wt, make_nai):
            d, m = self.start(maker)
            self.assertEqual(d.prewarm("/m.gguf"), "")
            m.close()                                       # server gone: the warm-up must not raise
            d.stop_llama()
            self.assertEqual(d.proc, None)
            d.port = 1
            d._warm_up()                                    # no proc: nothing to warm, no error
        self.assertEqual(self.thread_errors, [])

    def test_stopped_proc_is_not_warmed(self):
        for maker in (make_wt, make_nai):
            d, m = self.start(maker, post_delay=0.0)
            d.ensure_llama("/m.gguf")
            d._stopping = True
            d._warm_up()
            self.settle(m, 0)
            self.assertEqual(m.posts, [])
            d._stopping = False


if __name__ == "__main__":
    unittest.main()
