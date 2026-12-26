"""Item 550 AI3-Wave 4 backend hygiene: bounded notif-ai waits (AI3-BUG-003), the writing-tools reset event on the
CPU fallback (AI3-BUG-004), the semantic-search request-id guard (AI3-BUG-011), the RAM-cached 0600 embed key
(AI3-BUG-012 / AI3-PERF-006) and a fakellama mock that routes on the task prompt (AI3-BUG-013).

Every test is deterministic, isolated in its own temp tree and CPU-only: no gpu-job, no GPU, no live llama-server,
no display and no live desktop state is touched. The only opt-in test is the live vector smoke, which skips unless
MACSHELL_AI3_LIVE_VECTORS=1 is set and the model plus the llama-server binary are present.
"""
import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SHOTS = ROOT / "tests" / "e2e" / "ai-notifications-shots.sh"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


notif = load("notif_ai_w3w4", "notif-ai.py")
writing = load("writing_tools_w3w4", "writing-tools.py")
sem = load("semantic_search_w3w4", "semantic-search.py")


class EnvMixin:
    """An isolated HOME / XDG tree per test, so no path outside the temp dir is read or written."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.t = pathlib.Path(self.tmp.name)
        self.home, self.cache, self.cfg, self.run = t / "home", t / "cache", t / "cfg", t / "run"
        for d in (self.home, self.cache, self.cfg / "macbar", self.run):
            d.mkdir(parents=True, exist_ok=True)
        self.env = {"HOME": str(self.home), "XDG_CACHE_HOME": str(self.cache),
                    "XDG_CONFIG_HOME": str(self.cfg), "XDG_RUNTIME_DIR": str(self.run),
                    "TMPDIR": "/tmp", "MACSHELL_EMBED_URL": "off", "MACSHELL_EMBED_MODEL": "",
                    "MACSHELL_XERJ_URL": "", "MACSHELL_XERJ_BIN": ""}
        patcher = mock.patch.dict(os.environ, self.env, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)


# ── AI3-BUG-003: no notif-ai waiter may ever hang ──────────────────────────────────────────────────────────────

class NotifBoundedWaits(EnvMixin, unittest.TestCase):
    def daemon(self):
        d = notif.NotifDaemon()
        d._triage_cv = threading.Condition()
        d._triage_pending = []
        d._triage_stop = False
        d._model_jobs = None
        return d

    def test_rejects_new_triage_requests_once_stopping(self):
        d = self.daemon()
        with d._triage_cv:
            d._triage_stop = True
        started = time.monotonic()
        self.assertEqual(d._triage_queued("App", "Titel", "Body"), {"ok": False, "error": "stopping"})
        if STRICT_TIMING:
            self.assertLess(time.monotonic() - started, 1.0)

    def test_unexpected_batcher_crash_wakes_every_waiter_with_an_error(self):
        d = self.daemon()
        d.wait_timeout = 5.0
        stop_soon = threading.Event()

        def crash(*_a, **_k):
            stop_soon.set()
            raise KeyboardInterrupt("worker crashed")      # escapes the builtin `except Exception`, like a real crash

        d._triage_batch_call = crash
        batcher = threading.Thread(target=d._triage_batcher, daemon=True)
        batcher.start()
        results = []

        def waiter(n):
            results.append(d._triage_queued(f"App{n}", "Titel", "Body"))

        waiters = [threading.Thread(target=waiter, args=(n,), daemon=True) for n in range(3)]
        for w in waiters:
            w.start()
        for w in waiters:
            w.join(5.0)
            self.assertFalse(w.is_alive(), "a queued triage waiter hung after the collector crashed")
        batcher.join(5.0)
        self.assertFalse(batcher.is_alive(), "the crashed collector did not terminate")
        self.assertEqual(len(results), 3)
        for res in results:
            self.assertFalse(res.get("ok"))
            self.assertEqual(res.get("error"), "stopping")
        # After the crash the collector is gone: a further request fails immediately instead of hanging.
        self.assertEqual(d._triage_queued("App", "Titel", "Body"), {"ok": False, "error": "stopping"})

    def test_shutdown_drains_queued_waiters(self):
        d = self.daemon()
        d.wait_timeout = 5.0
        batcher = threading.Thread(target=d._triage_batcher, daemon=True)
        batch_started = threading.Event()
        release = threading.Event()

        def slow(*_a, **_k):
            batch_started.set()
            release.wait(5.0)
            raise RuntimeError("shutdown during the in-flight batch")

        d._triage_batch_call = slow
        results = []
        waiter = threading.Thread(target=lambda: results.append(d._triage_queued("App", "T", "B")), daemon=True)
        batcher.start()
        waiter.start()
        self.assertTrue(batch_started.wait(3.0), "the collector never picked up the request")
        pending = []
        pending.append(("req", [], threading.Event()))   # a waiter queued behind the in-flight batch
        with d._triage_cv:
            d._triage_pending.append(pending[0])
            d._triage_stop = True
            d._triage_cv.notify_all()
        release.set()
        waiter.join(5.0)
        self.assertFalse(waiter.is_alive(), "the waiter hung during shutdown")
        batcher.join(5.0)
        self.assertFalse(batcher.is_alive())
        self.assertTrue(pending[0][2].is_set(), "the queued waiter behind the batch was never woken")
        self.assertEqual(pending[0][1], [{"ok": False, "error": "stopping"}])
        self.assertEqual(results, [{"ok": False, "error": "request", "detail": "RuntimeError"}])

    def test_triage_queued_timeout_is_bounded(self):
        d = self.daemon()
        d.wait_timeout = 0.15                                   # no collector thread at all: nothing answers
        started = time.monotonic()
        self.assertEqual(d._triage_queued("App", "T", "B"), {"ok": False, "error": "timeout"})
        if STRICT_TIMING:
            self.assertLess(time.monotonic() - started, 3.0)
        with d._triage_cv:
            self.assertEqual(d._triage_pending, [], "the timed-out entry stayed in the pending list")

    def test_model_thread_timeout_is_bounded(self):
        d = self.daemon()
        d._model_jobs = __import__("queue").Queue()              # a worker that never dequeues: a dead model thread
        d.wait_timeout = 0.15
        started = time.monotonic()
        self.assertEqual(d._on_model_thread(lambda: {"ok": True}), {"ok": False, "error": "timeout"})
        if STRICT_TIMING:
            self.assertLess(time.monotonic() - started, 3.0)

    def test_model_thread_still_returns_the_inline_result_without_a_worker(self):
        d = self.daemon()
        self.assertEqual(d._on_model_thread(lambda: {"ok": True, "n": 7}), {"ok": True, "n": 7})
        self.assertEqual(notif.WAIT_TIMEOUT, notif.START_TIMEOUT + notif.ASK_TIMEOUT + 10.0)


# ── AI3-BUG-004: the CPU fallback must clear the preview exactly once ──────────────────────────────────────────

class WritingResetEvent(EnvMixin, unittest.TestCase):
    def daemon(self):
        d = writing.Daemon()
        d.shared_model = "/tmp/fake-shared.gguf"
        d._shared_slot = 2
        d.backend = lambda: (None, ("127.0.0.1", 1, "", 2))
        d.ensure_llama = lambda model: ""
        core = types.SimpleNamespace(drop_shared_lease=lambda: None, lease_shared_text_with_slot=None)
        patcher = mock.patch.object(writing, "_shared_core", lambda: core)
        patcher.start()
        self.addCleanup(patcher.stop)
        return d

    def run_rewrite(self, d, first_attempt):
        events = []
        attempts = []

        def chat_once(_backend, _messages, on_delta, _cancel):
            attempts.append(1)
            return first_attempt(on_delta, len(attempts))

        d._chat_once = chat_once
        reply = d.rewrite("proofread", "hallo welt", "", on_delta=lambda delta: events.append(("delta", delta)),
                          on_reset=lambda: events.append(("reset", None)))
        return reply, events

    def test_mid_stream_failure_after_a_delta_emits_exactly_one_reset_before_the_fallback(self):
        d = self.daemon()

        def first(on_delta, n):
            if n == 1:
                on_delta("Hallo ")
                raise OSError("the leased GPU server went away")
            on_delta("Hallo Welt")
            return 200, "Hallo Welt"

        reply, events = self.run_rewrite(d, first)
        self.assertTrue(reply.get("ok"), reply)
        self.assertEqual(reply["text"], "Hallo Welt")
        self.assertEqual([e[0] for e in events], ["delta", "reset", "delta"], events)
        buf = ""
        for kind, val in events:
            if kind == "reset":
                buf = ""
            elif kind == "delta":
                buf += val
        self.assertEqual(buf, "Hallo Welt",
                         "the preview buffer must not receive the answer twice")

    def test_failure_before_the_first_delta_sends_no_reset(self):
        d = self.daemon()

        def first(on_delta, n):
            if n == 1:
                raise OSError("connection refused before the first token")
            on_delta("Hallo Welt")
            return 200, "Hallo Welt"

        reply, events = self.run_rewrite(d, first)
        self.assertTrue(reply.get("ok"), reply)
        self.assertEqual([e[0] for e in events], ["delta"], events)

    def test_ndjson_stream_emits_a_reset_line_only_after_a_partial_answer(self):
        source = (ASSETS / "writing-tools.py").read_text(encoding="utf-8")
        self.assertIn('b\'{"type":"reset"}\\n\'', source)
        self.assertIn("on_reset=emit_reset", source)


# ── AI3-BUG-011 / AI3-BUG-012 / AI3-PERF-006 ──────────────────────────────────────────────────────────────────

class SemanticRequestIdGuard(unittest.TestCase):
    def test_list_and_dict_ids_are_never_mirrored(self):
        self.assertIsNone(sem._safe_req_id([1, 2]))
        self.assertIsNone(sem._safe_req_id({"a": 1}))
        self.assertIsNone(sem._safe_req_id(None))
        self.assertIsNone(sem._safe_req_id(3.5))
        self.assertIsNone(sem._safe_req_id(True), "bool is an int subclass and must not pass as an id")
        self.assertIsNone(sem._safe_req_id(False))

    def test_int_and_short_string_ids_are_mirrored(self):
        self.assertEqual(sem._safe_req_id(7), 7)
        self.assertEqual(sem._safe_req_id(-1), -1)
        self.assertEqual(sem._safe_req_id("q-42"), "q-42")
        long_id = "x" * 200
        self.assertEqual(sem._safe_req_id(long_id), "x" * 64)

    def test_client_source_uses_the_guard_for_the_mirrored_id(self):
        source = (ASSETS / "semantic-search.py").read_text(encoding="utf-8")
        self.assertIn('ident = _safe_req_id(parsed.get("id"))', source)


class SemanticApiKeyCache(EnvMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        sem._EMBED_KEY_CACHE.update(sig=None, token="")
        self.addCleanup(sem._EMBED_KEY_CACHE.update, sig=None, token="")

    def key_path(self):
        return pathlib.Path(sem._embed_api_key_path())

    def write_key(self, token):
        path = self.key_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        path.write_text(token, encoding="utf-8")
        os.chmod(path, 0o600)
        return path

    def test_repeated_reads_hit_the_ram_cache_and_never_reopen_the_file(self):
        self.write_key("a" * 48)
        opened = []
        real_open = io.open or open

        def counting_open(*a, **k):
            opened.append(a[0] if a else k.get("file"))
            return real_open(*a, **k)

        with mock.patch("builtins.open", counting_open):
            self.assertEqual(sem._embed_api_key(create=False), "a" * 48)
            self.assertEqual(len(opened), 1, opened)
            for _ in range(20):
                self.assertEqual(sem._embed_api_key(create=False), "a" * 48)
        self.assertEqual(len(opened), 1, f"the key file was re-read from disk: {opened}")

    def test_a_rotated_file_invalidates_the_cache(self):
        self.write_key("b" * 48)
        self.assertEqual(sem._embed_api_key(create=False), "b" * 48)
        time.sleep(0.002)
        self.write_key("c" * 48)
        os.utime(self.key_path(), None)
        self.assertEqual(sem._embed_api_key(create=False), "c" * 48)
        self.key_path().unlink()
        self.assertEqual(sem._embed_api_key(create=False), "", "a removed key file must not stay cached")
        self.assertEqual(sem._embed_api_key(create=True), sem._embed_api_key(create=False))

    def test_created_key_file_is_0600_in_a_0700_dir(self):
        token = sem._embed_api_key(create=True)
        self.assertTrue(token and len(token) >= 16)
        path = self.key_path()
        self.assertTrue(path.is_file())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sem._embed_api_key(create=False), token)

    def test_a_world_readable_key_file_is_refused(self):
        path = self.write_key("d" * 48)
        os.chmod(path, 0o644)
        self.assertEqual(sem._embed_api_key(create=False), "")


FAKE_EMBED_SERVER = r'''
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

argv = sys.argv[1:]
port = int(argv[argv.index("--port") + 1])
token = ""
if "--api-key-file" in argv:
    with open(argv[argv.index("--api-key-file") + 1], encoding="utf-8") as fh:
        token = fh.read().strip()
log = os.environ.get("MACSHELL_W4_KEYLOG") or ""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _out(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._out(200, {"status": "ok"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            req = {}
        auth = self.headers.get("Authorization") or ""
        if not token or auth != "Bearer " + token:
            self._out(401, {"error": "unauthorized"})
            return
        if log:
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(auth + "\n")
        texts = req.get("input") or []
        self._out(200, {"data": [{"index": i, "embedding": [1.0, 0.0, 0.5]} for i, _ in enumerate(texts)]})


HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


class SemanticKeyFileRoundTrip(EnvMixin, unittest.TestCase):
    """A real HTTP round trip that reads the real --api-key-file, with 0 gpu-job calls."""

    def setUp(self):
        super().setUp()
        sem._EMBED_KEY_CACHE.update(sig=None, token="")
        sem._EMBED.update(proc=None, url="", key="")
        self.addCleanup(sem._stop_local_embedding)
        self.addCleanup(sem._EMBED_KEY_CACHE.update, sig=None, token="")

    def test_bearer_token_from_the_api_key_file_reaches_the_server(self):
        server = self.t / "fake-llama-server"
        server.write_text("#!" + sys.executable + "\n" + FAKE_EMBED_SERVER, encoding="utf-8")
        server.chmod(0o755)
        model = self.t / "jina.gguf"
        model.write_bytes(b"GGUF")
        log = self.t / "auth.log"
        runtime = mock.Mock()
        runtime.default_model_path.return_value = str(model)
        with mock.patch.dict(os.environ, {"MACSHELL_LLAMA_SERVER": str(server),
                                          "MACSHELL_EMBED_START_TIMEOUT": "20",
                                          "MACSHELL_W4_KEYLOG": str(log)}, clear=False), \
                mock.patch.object(sem, "_embedding_runtime", lambda: (runtime, [])):
            url = sem._start_local_embedding()
            self.assertTrue(url, "the CPU embedding server did not come up")
            key = sem._embed_api_key(create=False)
            self.assertTrue(key)
            vecs = sem._embed_post(url, ["hallo", "welt"])
            self.assertIsNotNone(vecs, "the authenticated embedding request failed")
            self.assertEqual(len(vecs), 2)
            norm = (1.0 ** 2 + 0.0 ** 2 + 0.5 ** 2) ** 0.5
            for got, want in zip(vecs[0], [1.0 / norm, 0.0, 0.5 / norm]):
                self.assertAlmostEqual(got, want, places=6)
            self.assertTrue(log.is_file(), "the fake server never logged an authorized request")
            self.assertEqual(log.read_text(encoding="utf-8").strip().splitlines()[-1], "Bearer " + key)
            self.assertEqual(pathlib.Path(sem._embed_api_key_path()).stat().st_mode & 0o777, 0o600)
            argv = (ASSETS / "semantic-search.py").read_text(encoding="utf-8")
            self.assertIn('"--api-key-file", key_file', argv)
            sem._stop_local_embedding()
            self.assertFalse(pathlib.Path(sem._embed_api_key_path()).exists(),
                             "the 0600 key file must not outlive the server it belongs to")

    def test_server_argv_never_calls_gpu_job(self):
        argv = sem._embed_server_argv(["/usr/bin/llama-server"], "/tmp/m.gguf", ["--embedding"], 9999, "/tmp/k")
        self.assertNotIn("gpu-job", argv)
        self.assertEqual(argv[0], "/usr/bin/llama-server")
        self.assertEqual(argv[argv.index("-ngl") + 1], "0")
        self.assertEqual(argv[argv.index("--device") + 1], "none")
        self.assertEqual(argv[argv.index("--api-key-file") + 1], "/tmp/k")


# ── AI3-BUG-013: the fakellama mock routes on the task prompt ─────────────────────────────────────────────────

def embedded_fakellama() -> str:
    """The `fakellama.py` heredoc exactly as the E2E script writes it."""
    script = SHOTS.read_text(encoding="utf-8")
    found = re.search(r"cat > \"\$W/fakellama\.py\" << 'PY'\n(.*?)\nPY\n", script, re.S)
    if not found:
        raise AssertionError("fakellama.py heredoc not found in tests/e2e/ai-notifications-shots.sh")
    return found.group(1)


class NotifShotsMock(unittest.TestCase):
    def handler_class(self):
        source = embedded_fakellama()
        module = types.ModuleType("w4_fakellama")
        with mock.patch("http.server.HTTPServer",
                        lambda *_a, **_k: types.SimpleNamespace(serve_forever=lambda: None)), \
                mock.patch.object(sys, "argv", ["fakellama.py", "--port", "0"]):
            exec(compile(source, "fakellama.py", "exec"), module.__dict__)
        return module

    def answer(self, module, messages):
        raw = json.dumps({"messages": messages}).encode()

        class Fake(module.H):
            def __init__(self):
                self.rfile = io.BytesIO(raw)
                self.headers = {"Content-Length": str(len(raw))}
                self.sent = []

            def _send(self, body, code=200):
                self.sent.append((code, body))

        fake = Fake()
        fake.do_POST()
        self.assertEqual(len(fake.sent), 1)
        return fake.sent[0][1]["choices"][0]["message"]["content"]

    def test_every_op_gets_its_own_mock_answer(self):
        module = self.handler_class()
        self.assertEqual(self.answer(module, notif.summary_messages("Discord", [
            {"summary": "Anna", "body": "Are we still on for tonight?"}])), module.SUMMARY)
        self.assertEqual(notif.parse_triage(self.answer(module, notif.triage_messages(
            "Discord", "Anna", "Are we still on for tonight?"))), "urgent")
        replies = notif.parse_replies(self.answer(module, notif.replies_messages("Discord", "Anna", "Datei?")))
        self.assertEqual(len(replies), 3, replies)

    def test_triage_batch_returns_one_level_per_notification(self):
        module = self.handler_class()
        items = [{"app": "Discord", "summary": f"Anna {i}", "body": f"Nachricht {i}"} for i in range(5)]
        text = self.answer(module, notif.triage_batch_messages(items))
        self.assertEqual(len(text.splitlines()), 5, text)
        levels = notif.parse_triage_batch(text, 5)
        self.assertEqual(levels, ["normal"] * 5)

    def test_each_mock_answer_is_distinct(self):
        module = self.handler_class()
        answers = {self.answer(module, notif.summary_messages("Discord", [{"summary": "s", "body": "b"}])),
                   self.answer(module, notif.triage_batch_messages([{"app": "a", "summary": "s", "body": "b"}])),
                   self.answer(module, notif.replies_messages("Discord", "s", "b"))}
        self.assertEqual(len(answers), 3, "the mock answered more than one op identically")

    def test_script_still_parses(self):
        proc = subprocess.run(["bash", "-n", str(SHOTS)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


# ── opt-in live vector smoke: CPU only, 0 gpu-job calls, skipped when the model is missing ───────────────────

class LiveVectorSmoke(EnvMixin, unittest.TestCase):
    REAL_HOME = os.environ.get("HOME")        # captured before EnvMixin redirects HOME to a temp dir

    def test_local_embedding_vectors_are_768_dim_and_match_a_synonym(self):
        if os.environ.get("MACSHELL_AI3_LIVE_VECTORS") != "1":
            self.skipTest("opt-in: set MACSHELL_AI3_LIVE_VECTORS=1 to run the live CPU vector smoke")
        sem._EMBED_KEY_CACHE.update(sig=None, token="")
        self.addCleanup(sem._stop_local_embedding)
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in ("MACSHELL_EMBED_URL", "MACSHELL_EMBED_MODEL"):
            os.environ.pop(key, None)
        if self.REAL_HOME:
            os.environ["HOME"] = self.REAL_HOME      # AI4-BUG-012: find ~/models/... under the real home
        url = sem._start_local_embedding()
        if not url:
            self.skipTest("no local embedding model or CPU llama-server binary available")
        texts = ["Abgaben und Einkommensteuer", "Steuererklärung 2026", "Der Hund bellt im Garten"]
        vecs = sem._embed_post(url, texts, timeout=120.0)
        if not vecs:
            self.skipTest("the local embedding server did not answer")
        self.assertEqual(len(vecs[0]), 768)
        self.assertEqual(len(vecs), 3)
        scores = [sum(a * b for a, b in zip(vecs[0], vec)) for vec in vecs[1:]]
        near, far = scores[0], scores[1]
        best = max(range(len(scores)), key=scores.__getitem__)
        self.assertEqual(texts[1 + best], "Steuererklärung 2026",
                         f"top-1 was {texts[1 + best]!r}; scores={scores}")
        self.assertGreater(near, 0.25, f"jina-v2-base-de-Q8_0 near score {near:.4f} <= 0.25")
        self.assertGreater(near, far * 3.0, f"near {near:.4f} not > 3x far {far:.4f}")


if __name__ == "__main__":
    unittest.main()
