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
    def __init__(self, post_status=200, post_delay=0.0):
        self.posts, self.post_status, self.post_delay = [], post_status, post_delay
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
    def run_case(self, maker, post_status=200, post_delay=0.0, expect_posts=1):
        m = Mock(post_status, post_delay)
        d, patches = maker(m)
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(
                os.environ, {"XDG_RUNTIME_DIR": td, "XDG_CACHE_HOME": td}):
            for p in patches:
                p.start()
            try:
                t0 = time.monotonic()
                self.assertEqual(d.ensure_llama("/m.gguf"), "")
                took = time.monotonic() - t0
                if post_delay:
                    self.assertLess(took, post_delay)
                if expect_posts:
                    self.assertTrue(m.seen.wait(5))
                self.assertEqual(d.ensure_llama("/m.gguf"), "")
                self.assertEqual(d.ensure_llama("/m.gguf"), "")
                time.sleep(0.2)
                self.assertEqual(len(m.posts), expect_posts)
                for body in m.posts:
                    self.assertEqual(body["max_tokens"], 1)
                    self.assertIs(body["cache_prompt"], True)
                    self.assertIs(body["stream"], False)
                    self.assertEqual(body["messages"][0]["role"], "system")
            finally:
                d.stop_llama()
                for p in patches:
                    p.stop()
                m.close()
        return m

    def test_writing_tools_single_warmup(self):
        m = self.run_case(make_wt)
        self.assertEqual(m.posts[0]["messages"][0]["content"], wt.COMMON_SYSTEM)

    def test_notif_ai_single_warmup(self):
        m = self.run_case(make_nai)
        self.assertEqual(m.posts[0]["messages"][0]["content"], nai.COMMON_SYSTEM)

    def test_warmup_does_not_block_return(self):
        self.run_case(make_wt, post_delay=1.0)
        self.run_case(make_nai, post_delay=1.0)

    def test_http_500_is_ignored(self):
        self.run_case(make_wt, post_status=500)
        self.run_case(make_nai, post_status=500)

    def test_connection_error_is_ignored(self):
        for maker in (make_wt, make_nai):
            d, _ = maker(Mock())
            d.port, d.key = 1, "k"
            d._warm_up()
            time.sleep(0.2)
            d.stop_llama()


if __name__ == "__main__":
    unittest.main()
