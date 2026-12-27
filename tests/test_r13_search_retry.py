#!/usr/bin/env python3
"""Item 930: a failing embedding batch is logged and retried one by one instead of silently ending the index run,
and bench_macshell.py writes its default results outside the repo. Runs against a real local HTTP embedding stub."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from strict_timing import STRICT_TIMING

sys.dont_write_bytecode = True
ROOT = pathlib.Path(__file__).resolve().parent.parent
SEM = ROOT / "MacShell" / "assets" / "semantic-search.py"
BENCH = ROOT / "tests" / "bench_macshell.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class EmbedRetry(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="r13-retry-")
        self.addCleanup(td.cleanup)
        self.tmp = pathlib.Path(td.name)
        self.requests = []
        self.reject = lambda texts: None      # texts -> None (answer normally) or an HTTP status
        test = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                texts = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["input"]
                test.requests.append(len(texts))
                status = test.reject(texts)
                body = json.dumps({"error": {"message": "input is too large"}} if status else
                                  {"data": [{"index": i, "embedding": [1.0, 0.5]} for i in range(len(texts))]}).encode()
                with contextlib.suppress(OSError):
                    self.send_response(status or 200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = f"http://127.0.0.1:{srv.server_port}/v1/embeddings"

    def run_embed(self, n, url=None, timeout=None):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.tmp), "XDG_CACHE_HOME": str(self.tmp / "cache"),
               "XDG_CONFIG_HOME": str(self.tmp / "cfg"), "XDG_RUNTIME_DIR": str(self.tmp),
               "MACSHELL_EMBED_URL": url or self.url, "MACSHELL_XERJ_URL": "http://127.0.0.1:1"}
        with mock.patch.dict(os.environ, env, clear=True):
            sem = _load("semantic_r13_retry", SEM)
            core = sem._get_core()
            self.addCleanup(core._embed_http_close)
            sem.materialize([{"id": f"file:/r/{i}.md", "kind": "file", "title": f"private-title-{i}",
                              "text": f"doc number {i};", "path": f"/r/{i}.md", "mtime": 0.0} for i in range(n)])
            real_post = core._embed_post
            post = real_post if timeout is None else (lambda u, texts, timeout_=0, **kw: real_post(u, texts, timeout=timeout))
            err = io.StringIO()
            with mock.patch.object(core, "_embed_batch_size", return_value=4), \
                    mock.patch.object(core, "_embed_post", side_effect=post), contextlib.redirect_stderr(err):
                core._background_embed_loop()
            with contextlib.closing(sqlite3.connect(str(core._embed_cache_path()))) as db:
                done = {int(row[0][len("file:/r/"):-3]) for row in db.execute("SELECT id FROM embeddings")}
        return done, err.getvalue()

    def test_failed_batch_is_logged_and_retried_one_by_one(self):
        self.reject = lambda texts: 500 if len(texts) == 4 and "doc number 4;" in texts[0] else None
        done, log = self.run_embed(12)
        self.assertEqual(done, set(range(12)))
        self.assertEqual(self.requests, [4, 4, 1, 1, 1, 1, 4])
        self.assertIn("batch of 4 at offset 4/12 failed", log)
        self.assertIn("HTTP 500", log)
        self.assertIn("input is too large", log)

    def test_one_bad_document_is_skipped_and_the_rest_embedded(self):
        self.reject = lambda texts: 500 if any("doc number 5;" in t for t in texts) else None
        done, log = self.run_embed(12)
        self.assertEqual(done, set(range(12)) - {5})
        self.assertEqual(self.requests, [4, 4, 1, 1, 1, 1, 4])
        self.assertIn("batch of 1 at offset 5/12 failed", log)
        self.assertIn("11 of 12 missing documents embedded, 1 skipped, 0 not reached", log)
        self.assertNotIn("private-title", log)

    def test_many_bad_documents_in_a_row_do_not_look_like_a_dead_server(self):
        self.reject = lambda texts: 500 if any(f"doc number {i};" in t for t in texts for i in range(8)) else None
        done, _log = self.run_embed(12)
        self.assertEqual(done, set(range(8, 12)))

    def test_batch_timeout_is_logged_and_waits_only_once(self):
        def slow(texts):
            if len(texts) == 4 and "doc number 4;" in texts[0]:
                time.sleep(1.5 if STRICT_TIMING else 4.0)
        self.reject = slow
        done, log = self.run_embed(8, timeout=0.5 if STRICT_TIMING else 1.0)
        self.assertEqual(done, set(range(8)))
        self.assertEqual(self.requests, [4, 4, 1, 1, 1, 1], "a timeout must not resend the same batch")
        self.assertIn("batch of 4 at offset 4/8 failed", log)
        self.assertRegex(log, "(?i)timed out")

    def test_dead_server_ends_the_run_after_three_documents(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{s.getsockname()[1]}/v1/embeddings"
        done, log = self.run_embed(200, url=url)
        self.assertEqual(done, set())
        self.assertEqual(log.count("skipping document"), 3)
        self.assertIn("giving up", log)
        self.assertIn("0 of 200 missing documents embedded, 3 skipped, 197 not reached", log)

    def test_clean_run_logs_nothing(self):
        done, log = self.run_embed(6)
        self.assertEqual((done, log), (set(range(6)), ""))


class BenchDefaultOutput(unittest.TestCase):
    def run_bench(self, home, *args):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run([sys.executable, "-I", "-B", str(BENCH), "--only", "static", "--runs", "1", *args],
                           env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_default_results_land_in_the_cache_and_json_still_wins(self):
        with tempfile.TemporaryDirectory(prefix="r13-bench-") as td:
            home = pathlib.Path(td)
            with mock.patch.dict(os.environ, {"HOME": td}):
                default = pathlib.Path(_load("bench_macshell_r13", BENCH).build_parser().parse_args([]).json)
            self.assertEqual(default, home / ".cache/macshell-bench" / ROOT.name / "baseline-metrics.json")
            explicit = home / "sub" / "mine.json"
            self.run_bench(home, "--json", str(explicit))
            self.assertIn("metrics", json.loads(explicit.read_text()))
            self.assertFalse(default.exists())
            self.run_bench(home)
            self.assertIn("metrics", json.loads(default.read_text()))


if __name__ == "__main__":
    unittest.main()
