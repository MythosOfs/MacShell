"""AI9-Wave 5: NDJSON fast path, SSE batch coalescing, @sel cache prefix, daemon lifecycle safety."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
import signal
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from py_helpers import import_from
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
ai_core = import_from(ASSETS, "ai_core")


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


ndjson_client = _load("ndjson_client_ai9w5", "ndjson_client.py")
shell_ai = _load("shell_ai_core_ai9w5", "shell_ai_core.py")
writing = _load("writing_tools_core_ai9w5", "writing_tools_core.py")
notif = _load("notif_ai_core_ai9w5", "notif_ai_core.py")


class _Out(io.StringIO):
    def __init__(self):
        super().__init__()
        self.flushes = 0

    def flush(self):
        self.flushes += 1
        return super().flush()


class _FeedSock:
    """Hands out one canned chunk per recv(), then b"" (EOF)."""

    def __init__(self, chunk):
        self.chunk = chunk
        self.closed = False

    def recv(self, _n):
        out, self.chunk = self.chunk, b""
        return out

    def fileno(self):
        return -1 if self.closed else 7

    def close(self):
        self.closed = True


class NdjsonFastPathTests(unittest.TestCase):
    def _pump(self, chunk, req_id=11):
        sock = _FeedSock(chunk)
        out = _Out()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            client.open(lambda: sock, req_id, "done", {"ok": False, "error": "eof"}, 5.0)
            client._pump(sock)
        return client, sock, out.getvalue()

    def test_2000_delta_lines_keep_order_escapes_and_ids(self):
        payloads = [
            "Ein Thread teilt Speicher.",
            'quote " and backslash \\ inside',
            "Umlaute: äöü ß – €",
            "brace } and { and \\\" mixed",
        ]
        lines = []
        expected = []
        for i in range(2000):
            text = f"{i}: {payloads[i % len(payloads)]}"
            lines.append(json.dumps({"type": "delta", "delta": text}, separators=(",", ":")))
            expected.append(text)
        chunk = ("\n".join(lines) + "\n").encode()

        client, sock, out = self._pump(chunk)
        self.assertIn(sock, client._streams)
        self.assertFalse(sock.closed)
        events = [json.loads(x) for x in out.splitlines()]
        self.assertEqual(len(events), 2000)
        self.assertEqual([e["delta"] for e in events], expected)
        self.assertTrue(all(e["id"] == 11 and e["type"] == "delta" for e in events))

    def test_string_id_and_unusual_line_fall_back_to_json(self):
        sock = _FeedSock(b'{"type":"delta", "delta":"spaced"}\n'
                         b'{"type":"delta","delta":"nested","x":{"a":1}}\n'
                         b'{"type":"nothing","v":1}\n')
        out = _Out()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            client.open(lambda: sock, "req-7", "done", {"ok": False}, 5.0)
            client._pump(sock)
        events = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual(events, [{"type": "delta", "delta": "spaced", "id": "req-7"},
                                  {"type": "delta", "delta": "nested", "x": {"a": 1}, "id": "req-7"},
                                  {"type": "nothing", "v": 1, "id": "req-7"}])

    def test_fast_path_only_accepts_the_exact_delta_shape(self):
        rid = ndjson_client._rid_bytes(9)
        for good in (b'{"type":"delta","delta":"hi \\u00e4 \\ud83d\\ude00 \\"q\\" \\\\ \\n"}',
                     b'{"type":"delta","delta":"raw \xc3\xa4"}',          # valid UTF-8 is valid JSON
                     b'{"type":"delta","delta":""}'):
            with self.subTest(good=good):
                self.assertEqual(ndjson_client._fast_delta_line(good, rid), good[:-1] + b',"id":9}')
        for bad in (
            b'{"type":"delta","delta":"hi","x":1}',      # an extra field: the json round trip keeps it
            b'{"type":"delta","delta":"hi"}x',           # trailing text
            b'{"type":"delta","delta":"\\x41"}',       # unknown escape
            b'{"type":"delta","delta":"\\u12"}',       # truncated \\uXXXX
            b'{"type":"delta","delta":"\xff\xfe"}',    # invalid UTF-8
            b'{"type":"delta","delta":"a\x01b"}',       # unescaped control character
            b'{"type":"delta","delta":"\\ud800"}',     # lone high surrogate
            b'{"type":"delta","delta":"\\udc00"}',     # lone low surrogate
            b'{"type":"delta","delta":"open',            # unterminated string
            b'{"type":"delta","delta":"x\\"',          # trailing backslash
            b'{"type":"delta", "delta":"spaced"}',       # a non-canonical prefix is not spliced
            b'{"type":"delta","delta":5}',               # not a string
            b'{"type":"delta"}',                         # missing field
            b'{"type":"done","delta":"x"}',              # another type
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(ndjson_client._fast_delta_line(bad, rid))
        self.assertIsNone(ndjson_client._fast_delta_line(b'{"type":"delta","delta":"hi"}', None),
                          "a request id that needs json quoting never takes the fast path")

    def test_unusual_lines_keep_their_json_round_trip(self):
        sock = _FeedSock(b'{"type":"delta","delta":"keep","x":1}\n'
                         b'{"type":"delta","delta":"raw \xc3\xa4"}\n'
                         b'{"type":"delta","delta":"\\ud800"}\n')
        out = _Out()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            client.open(lambda: sock, 4, "done", {"ok": False}, 5.0)
            client._pump(sock)
        events = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual([e["delta"] for e in events], ["keep", "raw \u00e4", json.loads('"\\ud800"')])
        self.assertEqual(events[0]["x"], 1, "an extra field must survive instead of being dropped")

    def test_malformed_line_finishes_with_the_failure_reply(self):
        for bad in (b'{"type":"delta","delta":"\xff\xfe"}\n', b'{"type":"delta","delta":"a\x01b"}\n',
                    b'{"type":"delta","delta":"x"}trailing\n'):
            with self.subTest(bad=bad):
                sock = _FeedSock(bad)
                out = _Out()
                with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
                    client = ndjson_client.NdjsonClient()
                    client.open(lambda: sock, 3, "done", {"ok": False, "error": "bad"}, 5.0)
                    client._pump(sock)
                self.assertTrue(sock.closed)
                self.assertNotIn(sock, client._streams)
                self.assertEqual([json.loads(x) for x in out.getvalue().splitlines()],
                                 [{"ok": False, "error": "bad", "type": "done", "id": 3}])

    def test_run_closes_every_open_stream_on_exit(self):
        pair = socket.socketpair()
        r, w = os.pipe()
        saved_stdin = os.dup(0)
        os.dup2(r, 0)
        os.close(r)
        try:
            out = _Out()
            client = ndjson_client.NdjsonClient()
            with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
                client.open(lambda: pair[1], 5, "done", {"ok": False}, 180.0)
                os.close(w)                                  # stdin EOF: run() must leave through its finally
                self.assertEqual(client.run(lambda req, c: None, idle=5.0, announce=False), 0)
            self.assertEqual(client._streams, {})
            self.assertEqual(pair[1].fileno(), -1, "run() finally must close a still-open answer socket")
        finally:
            os.dup2(saved_stdin, 0)
            os.close(saved_stdin)
            pair[0].close()

    def test_microbench_fast_path_against_json_round_trip(self):
        lines = [json.dumps({"type": "delta", "delta": f"token {i} äöü \U0001f600"},
                            separators=(",", ":")).encode() for i in range(2000)]
        self.assertTrue(all(ndjson_client._fast_delta_line(x, b"1") for x in lines),
                        "the benchmark must measure the fast path")
        chunk = b"\n".join(lines) + b"\n"
        t0 = time.perf_counter()
        sock = _FeedSock(chunk)
        out = _Out()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            client.open(lambda: sock, 1, "done", {"ok": False}, 5.0)
            client._pump(sock)
        fast = time.perf_counter() - t0
        t0 = time.perf_counter()
        for line in lines:
            obj = json.loads(line)
            obj["id"] = 1
            json.dumps(obj, separators=(",", ":")).encode()
        plain = time.perf_counter() - t0
        self.assertEqual(len(out.getvalue().splitlines()), 2000)
        print(f"AI9-Wave5 ndjson 2000 deltas: fast-path {fast * 1000:.2f} ms, json round trip "
              f"{plain * 1000:.2f} ms, {plain / fast:.2f}x")
        if STRICT_TIMING:
            self.assertLess(fast, plain, "the injected-id fast path must beat json.loads + json.dumps")


class _ChunkedSse(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    chunks = 2
    events = 10

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for c in range(self.chunks):
            buf = b""
            for i in range(self.events):
                buf += b"data: " + json.dumps({"choices": [{"delta": {"content": f"t{c}-{i} "}}]}).encode() + b"\n\n"
            try:
                self.wfile.write(buf)
                self.wfile.flush()
                time.sleep(0.05)                     # separate OS chunks: one on_delta batch per read
            except OSError:
                return
        try:
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except OSError:
            pass


class SseCoalescingTests(unittest.TestCase):
    def _serve(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _ChunkedSse)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    def test_one_on_delta_per_read_chunk_plus_the_first_token(self):
        srv = self._serve()
        port = srv.server_address[1]
        try:
            deltas = []
            status, data = shell_ai.http_chat_stream("127.0.0.1", port, {"messages": []}, "", 10.0, deltas.append)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(status, 200)
        expected = "".join(f"t{c}-{i} " for c in range(2) for i in range(10))
        self.assertEqual("".join(deltas), expected)
        self.assertEqual(data["choices"][0]["message"]["content"], expected)
        # chunk 1 = first token alone + 9 coalesced, chunk 2 = all 10 coalesced (instead of 20 calls)
        self.assertEqual(len(deltas), 3, deltas)
        self.assertEqual(deltas[0], "t0-0 ")
        self.assertEqual(deltas[1], "".join(f"t0-{i} " for i in range(1, 10)))

    def test_writing_tools_coalesces_the_same_way(self):
        srv = self._serve()
        port = srv.server_address[1]
        try:
            deltas = []
            status, text = writing.http_chat_stream("127.0.0.1", port, {"messages": []}, "", 10.0, deltas.append)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(status, 200)
        self.assertEqual(text, "".join(f"t{c}-{i} " for c in range(2) for i in range(10)))
        self.assertEqual(len(deltas), 3, deltas)


class SelectionCachePrefixTests(unittest.TestCase):
    def _daemon(self):
        d = shell_ai.Daemon.__new__(shell_ai.Daemon)
        shell_ai.LlamaSlot.__init__(d)
        d.router = shell_ai.LlamaSlot()
        d.vport = 0
        d._prepare_backend = lambda force_chat=False: (None, ("127.0.0.1", 1, "k"))
        return d

    def test_selection_request_carries_tools_with_tool_choice_none(self):
        d = self._daemon()
        seen = []

        def fake_post(h, p, method, path, body, k, timeout, **kw):
            seen.append(body)
            return 200, {"choices": [{"message": {"content": "Kurz."}}]}

        with unittest.mock.patch.object(shell_ai, "http_json", fake_post):
            out = d.answer_selection("Was?", "markierter Text", {})
        self.assertTrue(out["ok"])
        self.assertEqual(seen[0]["tools"], shell_ai.openai_tools())
        self.assertEqual(seen[0]["tool_choice"], "none")

    def test_chat_and_selection_render_the_same_system_prefix(self):
        d = self._daemon()
        seen = []

        def fake_post(h, p, method, path, body, k, timeout, **kw):
            seen.append(body)
            return 200, {"choices": [{"message": {"content": "ok"}}]}

        with unittest.mock.patch.object(shell_ai, "http_json", fake_post):
            d._answer_chat("Frage", "127.0.0.1", 1, "k")
            d.answer_selection("Was?", "markierter Text", {})
        self.assertEqual(seen[0]["tools"], seen[1]["tools"])
        self.assertEqual(seen[1]["tool_choice"], "none")


class VramPressureTests(unittest.TestCase):
    def _daemon(self, free):
        d = shell_ai.Daemon.__new__(shell_ai.Daemon)
        shell_ai.LlamaSlot.__init__(d)
        d.router = shell_ai.LlamaSlot()
        live = types.SimpleNamespace(poll=lambda: None)
        d.proc = live
        d.vproc = live
        d.vgpu = True
        stopped = []
        d.stop_llama = lambda: stopped.append("chat")
        d.stop_vision = lambda: stopped.append("vision")
        d.router.stop_llama = lambda: stopped.append("router")
        return d, stopped

    def test_pressure_unloads_only_the_gpu_slots(self):
        d, stopped = self._daemon(1024 ** 3)
        with unittest.mock.patch.object(shell_ai, "gpu_prefix", lambda: "/usr/bin/gpu-job"), \
                unittest.mock.patch.object(shell_ai, "vram_free_bytes", lambda: 1024 ** 3):
            self.assertTrue(d._unload_gpu_under_pressure())
        self.assertEqual(stopped, ["chat", "vision"])
        self.assertNotIn("router", stopped, "the CPU tiny router must keep running under VRAM pressure")

    def test_cpu_chat_model_survives_pressure(self):
        d, stopped = self._daemon(0)
        d.tiny = True
        with unittest.mock.patch.object(shell_ai, "gpu_prefix", lambda: "/usr/bin/gpu-job"), \
                unittest.mock.patch.object(shell_ai, "vram_free_bytes", lambda: 0):
            self.assertTrue(d._unload_gpu_under_pressure())
        self.assertEqual(stopped, ["vision"])

    def test_no_pressure_and_cpu_only_host_change_nothing(self):
        d, stopped = self._daemon(0)
        with unittest.mock.patch.object(shell_ai, "gpu_prefix", lambda: "/usr/bin/gpu-job"), \
                unittest.mock.patch.object(shell_ai, "vram_free_bytes", lambda: 64 * 1024 ** 3):
            self.assertFalse(d._unload_gpu_under_pressure())
        with unittest.mock.patch.object(shell_ai, "gpu_prefix", lambda: ""), \
                unittest.mock.patch.object(shell_ai, "vram_free_bytes", lambda: 0):
            self.assertFalse(d._unload_gpu_under_pressure())
        self.assertEqual(stopped, [])


class _SignalRecorder:
    def __init__(self):
        self.calls = []

    def __call__(self, signum, handler):
        self.calls.append((signum, handler))
        return handler


class DaemonCleanupSignalTests(unittest.TestCase):
    """A second SIGTERM during stop_llama()/stop_vision() must not abort the cleanup."""

    def _env(self, base: pathlib.Path):
        run = base / "run"
        run.mkdir(mode=0o700, exist_ok=True)
        (base / "cfg" / "macbar").mkdir(parents=True, exist_ok=True)
        return {"HOME": str(base), "XDG_RUNTIME_DIR": str(run), "XDG_CONFIG_HOME": str(base / "cfg"),
                "XDG_CACHE_HOME": str(base / "cache")}

    def _serve_in_thread(self, factory, env, extra_env, recorder):
        done = threading.Event()
        errors = []
        box = []

        def run():
            try:
                box.append(factory())
                box[0].serve()
            except BaseException as e:      # pragma: no cover - surfaced as a test failure
                errors.append(e)
            finally:
                done.set()

        with unittest.mock.patch.dict(os.environ, {**env, **extra_env}, clear=False), \
                unittest.mock.patch.object(signal, "signal", recorder):
            t = threading.Thread(target=run, daemon=True)
            t.start()
            self.assertTrue(done.wait(20), "serve() did not return")
            t.join(5)
        self.assertEqual(errors, [])
        return box[0], [call for call in recorder.calls if call[1] is signal.SIG_IGN]

    def test_shell_ai_ignores_late_signals_during_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            recorder = _SignalRecorder()
            daemon, ignored = self._serve_in_thread(shell_ai.Daemon, self._env(pathlib.Path(td)),
                                                    {"MACSHELL_SHELL_AI_IDLE": "0"}, recorder)
        self.assertEqual(sorted(s for s, _ in ignored), [signal.SIGINT, signal.SIGTERM])
        self.assertTrue(daemon._stopping)

    def test_writing_tools_ignores_late_signals_during_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            recorder = _SignalRecorder()
            daemon, ignored = self._serve_in_thread(writing.Daemon, self._env(pathlib.Path(td)),
                                                    {"MACSHELL_WRITING_IDLE": "0"}, recorder)
        self.assertEqual(sorted(s for s, _ in ignored), [signal.SIGINT, signal.SIGTERM])
        self.assertTrue(daemon._stopping)

    def test_notif_ai_ignores_late_signals_and_installs_handlers_after_bind(self):
        with tempfile.TemporaryDirectory() as td:
            recorder = _SignalRecorder()
            env = self._env(pathlib.Path(td))
            daemon, handled = self._serve_in_thread(notif.NotifDaemon, env, {"MACSHELL_NOTIF_AI_IDLE": "0"}, recorder)
            self.assertFalse((pathlib.Path(env["XDG_RUNTIME_DIR"]) / notif.SOCK_NAME).exists(),
                             "the socket must be unlinked by the cleanup")
        self.assertEqual(sorted(s for s, _ in handled), [signal.SIGINT, signal.SIGTERM])
        self.assertTrue(daemon._stopping)
        installed = [i for i, (_, handler) in enumerate(recorder.calls) if handler is not signal.SIG_IGN]
        ignored_at = [i for i, (_, handler) in enumerate(recorder.calls) if handler is signal.SIG_IGN]
        self.assertEqual(len(installed), 2)
        self.assertGreater(min(ignored_at), max(installed), "handlers must be installed before cleanup ignores them")


class NotifStoppingSafetyTests(unittest.TestCase):
    class _Proc:
        def poll(self):
            return None

    def test_ensure_llama_refuses_to_start_after_stop(self):
        d = notif.NotifDaemon()
        d._stopping = True
        started = []
        with unittest.mock.patch.object(notif, "_core") as core:
            core.free_port = lambda: started.append(1) or 1
            self.assertEqual(d.ensure_llama("/m.gguf"), "stopping")
        self.assertEqual(started, [])
        self.assertEqual(d.model, "")

    def test_worker_ends_on_none_sentinel(self):
        d = notif.NotifDaemon()
        d._model_jobs = notif._lazy("queue").Queue(maxsize=4)
        d._model_jobs.put_nowait(None)
        t = threading.Thread(target=d._model_worker, daemon=True)
        t.start()
        t.join(2)
        self.assertFalse(t.is_alive(), "the None sentinel must end the model thread")

    def test_model_thread_outlives_stop_llama_on_the_sentinel(self):
        # llama-server's PDEATHSIG fires when the model thread exits: exiting before stop_llama() sent a second SIGTERM
        d = notif.NotifDaemon()
        d._model_jobs = notif._lazy("queue").Queue(maxsize=4)
        d._llama_down = threading.Event()
        d._model_jobs.put_nowait(None)
        t = threading.Thread(target=d._model_worker, daemon=True)
        t.start()
        t.join(0.3)
        self.assertTrue(t.is_alive(), "the model thread exited before stop_llama() was done")
        d._llama_down.set()
        t.join(2)
        self.assertFalse(t.is_alive(), "the model thread must end once stop_llama() is done")

    def test_cleanup_sets_stopping_and_queues_the_sentinel(self):
        seen = {}

        class _Daemon(notif.NotifDaemon):
            def stop_llama(self):
                seen["stopping_at_stop"] = self._stopping
                seen["sentinel"] = self._model_jobs.qsize()

        with tempfile.TemporaryDirectory() as td:
            run = pathlib.Path(td) / "run"
            run.mkdir(mode=0o700, exist_ok=True)
            recorder = _SignalRecorder()
            done = threading.Event()

            def serve():
                with unittest.mock.patch.object(signal, "signal", recorder), \
                        unittest.mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(run), "HOME": td,
                                                              "MACSHELL_NOTIF_AI_IDLE": "0"}, clear=False):
                    _Daemon().serve()
                done.set()

            threading.Thread(target=serve, daemon=True).start()
            self.assertTrue(done.wait(20))
        self.assertTrue(seen.get("stopping_at_stop"), "_stopping must be set before stop_llama()")
        self.assertGreaterEqual(seen.get("sentinel", 0), 1, "the model thread needs the None sentinel")


class LeaseCacheTests(unittest.TestCase):
    def test_writing_tools_reuses_a_lease_for_15s_and_drops_it_on_error(self):
        d = writing.Daemon()
        calls = []

        class Core:
            def lease_shared_text_with_slot(self, model, role=""):
                calls.append(model)
                return ("127.0.0.1", 9, "k", 1)

            def drop_shared_lease(self):
                pass

        model = "/tmp/m.gguf"
        with unittest.mock.patch.object(writing, "_shared_core", lambda: Core()), \
                unittest.mock.patch.object(d, "_lease_key", lambda m: (m, "stamp")):
            first = d._cached_lease(model)
            second = d._cached_lease(model)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1, "a proven lease must not be re-requested on every rewrite")
        d._drop_lease_cache()
        with unittest.mock.patch.object(writing, "_shared_core", lambda: Core()), \
                unittest.mock.patch.object(d, "_lease_key", lambda m: (m, "stamp")):
            d._cached_lease(model)
        self.assertEqual(len(calls), 2, "dropping the cache must re-prove the lease")

    def test_lease_cache_expires_and_follows_the_config_stamp(self):
        d = writing.Daemon()
        calls = []

        class Core:
            def lease_shared_text_with_slot(self, model, role=""):
                calls.append(model)
                return ("127.0.0.1", 9, "k", 1)

        stamps = ["a"]

        def fake_key(model):
            return (model, stamps[0])

        real_monotonic = time.monotonic
        clock = [1000.0]
        with unittest.mock.patch.object(writing, "_shared_core", lambda: Core()), \
                unittest.mock.patch.object(d, "_lease_key", fake_key), \
                unittest.mock.patch.object(time, "monotonic", lambda: clock[0]):
            d._cached_lease("m")
            clock[0] += writing.LEASE_CACHE_TTL + 1
            d._cached_lease("m")
            stamps[0] = "b"
            d._cached_lease("m")
        self.assertEqual(len(calls), 3, "TTL and config changes must invalidate the cached lease")
        self.assertIs(real_monotonic, time.monotonic)

    def test_notif_cache_is_per_daemon_instance(self):
        class Core:
            def __init__(self):
                self.slots = [0, 2]
                self.calls = 0

            def lease_shared_text_with_slot(self, model, role=""):
                self.calls += 1
                return ("127.0.0.1", 11, "k", self.slots.pop(0))

        core = Core()
        seen = []
        for _ in range(2):
            d = notif.NotifDaemon()
            with unittest.mock.patch.object(notif, "_shared_core", lambda: core), \
                    unittest.mock.patch.object(d, "_post_model", lambda h, p, k, b: (200, b"{}")):
                d._complete("m.gguf", {"messages": []})
            seen.append(d._lease_cache[1][3])
        self.assertEqual(seen, [0, 2], "a fresh daemon must prove its own lease again")



class NotifStoppingDeadlockTests(unittest.TestCase):
    """serve()'s cleanup holds SIG_IGN and then stop_llama(): a model that is still loading must not block it."""

    class _Proc:
        pid = 424242

        def __init__(self):
            self.terminated = False

        def poll(self):
            return None

        def wait(self, _timeout=None):
            return 0

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.terminated = True

    def test_stopping_breaks_the_health_poll_at_once(self):
        d = notif.NotifDaemon()
        d._stopping = False
        proc = self._Proc()
        spawned = []
        killed = []

        def fake_popen(cmd, **kw):
            spawned.append(cmd)
            return proc

        result = []
        with tempfile.TemporaryDirectory() as td:
            run = pathlib.Path(td) / "run"
            run.mkdir(mode=0o700, exist_ok=True)
            env = {"XDG_RUNTIME_DIR": str(run), "XDG_CACHE_HOME": str(pathlib.Path(td) / "cache"),
                   "HOME": td}
            with unittest.mock.patch.dict(os.environ, env, clear=False), \
                    unittest.mock.patch.object(notif, "build_cmd", lambda *a: ["/bin/true"]), \
                    unittest.mock.patch("subprocess.Popen", fake_popen), \
                    unittest.mock.patch.object(notif, "_port_accepts", lambda port: False), \
                    unittest.mock.patch.object(notif._core, "terminate_group", lambda p: killed.append(p)):
                t = threading.Thread(target=lambda: result.append(d.ensure_llama("/m.gguf")), daemon=True)
                t.start()
                self.assertTrue(spawned or t.is_alive())
                deadline = time.monotonic() + 5.0
                while not spawned and time.monotonic() < deadline:
                    time.sleep(0.005)
                self.assertTrue(spawned, "ensure_llama must reach the health-poll loop")
                time.sleep(0.05)                 # let it settle into the poll loop while holding _proc_guard()
                d._stopping = True
                t0 = time.monotonic()
                d.stop_llama()                   # the SIGTERM path: it must not wait for START_TIMEOUT
                waited = time.monotonic() - t0
                t.join(5.0)
        self.assertFalse(t.is_alive())
        self.assertLess(waited, 5.0, f"stop_llama() waited {waited:.2f}s on the model thread")
        if STRICT_TIMING:
            self.assertLess(waited, 0.3)
        self.assertEqual(result, ["stopping"])
        self.assertIn(proc, killed, "the server that just started must be terminated again")
        self.assertIsNone(d.proc)

    def test_stopping_before_the_spawn_never_starts_a_server(self):
        d = notif.NotifDaemon()
        spawned = []
        with unittest.mock.patch("subprocess.Popen", lambda *a, **kw: spawned.append(a)), \
                unittest.mock.patch.object(notif._core, "free_port", lambda: spawned.append("port") or 1):
            d._proc_guard()                              # the guard is free; the flag alone must stop the spawn
            d._stopping = True
            self.assertEqual(d.ensure_llama("/m.gguf"), "stopping")
        self.assertEqual(spawned, [])


class _ClosingKeepAliveServer:
    """Answers one request per connection and then closes its side, leaving the client's socket stale."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.connections = 0
        self._stop = False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except (OSError, socket.timeout):
                continue
            self.connections += 1
            try:
                conn.settimeout(5.0)
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                             b"Content-Type: application/json\r\n\r\n{}")
            except OSError:
                pass
            finally:
                conn.close()

    def close(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass


class KeepAliveRetryTests(unittest.TestCase):
    def test_a_reused_socket_closed_by_the_server_is_retried_once(self):
        srv = _ClosingKeepAliveServer()
        ka = ai_core.KeepAlive()
        try:
            self.assertEqual(ai_core.http_json("127.0.0.1", srv.port, "GET", "/health", None, "", 5.0,
                                               keepalive=ka), (200, {}))
            status, _ = ai_core.http_json("127.0.0.1", srv.port, "GET", "/health", None, "", 5.0, keepalive=ka)
        finally:
            ka.drop()
            srv.close()
        self.assertEqual(status, 200, "the stale keep-alive socket must be replaced by one clean retry")
        self.assertEqual(srv.connections, 2, "exactly one retry: two connections for two requests")

    def test_a_dead_first_connection_is_not_retried(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        ka = ai_core.KeepAlive()
        try:
            with self.assertRaises(OSError):
                ai_core.http_json("127.0.0.1", port, "GET", "/health", None, "", 1.0, keepalive=ka)
        finally:
            ka.drop()

    def test_without_a_keepalive_a_closed_connection_is_not_retried(self):
        srv = _ClosingKeepAliveServer()
        try:
            self.assertEqual(ai_core.http_json("127.0.0.1", srv.port, "GET", "/health", None, "", 5.0), (200, {}))
        finally:
            srv.close()


class _HealthServer(BaseHTTPRequestHandler):
    """HTTP/1.1 keep-alive responder that counts the sockets it accepted."""

    protocol_version = "HTTP/1.1"
    connections: set = set()

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).connections.add(id(self.connection))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


class ShellHealthKeepAliveTests(unittest.TestCase):
    def test_health_probes_share_one_connection(self):
        _HealthServer.connections = set()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _HealthServer)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        ka = shell_ai._core.KeepAlive()
        try:
            for _ in range(3):
                self.assertTrue(shell_ai.health_ok(srv.server_address[1], "", ka))
        finally:
            ka.drop()
            srv.shutdown()
            srv.server_close()
        self.assertEqual(len(_HealthServer.connections), 1,
                         "Shell AI /health must reuse its keep-alive connection instead of reconnecting")

    def test_shell_http_json_forwards_the_keepalive(self):
        marker = object()
        with unittest.mock.patch.object(shell_ai._core, "http_json", return_value=(200, {})) as core_json:
            self.assertEqual(shell_ai.http_json("127.0.0.1", 1, "GET", "/health", None, "", 1.0,
                                                keepalive=marker), (200, {}))
        core_json.assert_called_once_with("127.0.0.1", 1, "GET", "/health", None, "", 1.0, keepalive=marker)

    def test_completion_and_health_reach_the_local_json_helper(self):
        self.assertEqual(getattr(shell_ai._h("http_json"), "__module__", ""), shell_ai.__name__,
                         "call_with_keepalive only forwards for the module that owns the function")
        d = shell_ai.Daemon.__new__(shell_ai.Daemon)
        shell_ai.LlamaSlot.__init__(d)
        with unittest.mock.patch.object(shell_ai._core, "http_json", return_value=(200, {})) as core_json:
            d._complete("127.0.0.1", 1, {"messages": []}, "k", 1.0)
        self.assertIs(core_json.call_args.kwargs["keepalive"], d._ka)


class EffectiveIdleTests(unittest.TestCase):
    def _daemon(self):
        d = shell_ai.Daemon.__new__(shell_ai.Daemon)
        shell_ai.LlamaSlot.__init__(d)
        d.idle = 60.0
        d.tiny = False
        return d

    def test_a_vision_only_gpu_server_reacts_to_vram_pressure(self):
        d = self._daemon()
        d.proc = None
        d.vproc = types.SimpleNamespace(poll=lambda: None)
        d.vgpu = True
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SHELL_AI_IDLE": ""}, clear=False), \
                unittest.mock.patch.object(shell_ai, "gpu_prefix", lambda: "/usr/bin/gpu-job"), \
                unittest.mock.patch.object(shell_ai, "vram_free_bytes", lambda: 0):
            self.assertEqual(d._effective_idle(), 0.0, "a loaded vision model must be unloaded under pressure too")
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SHELL_AI_IDLE": ""}, clear=False), \
                unittest.mock.patch.object(shell_ai, "gpu_prefix", lambda: "/usr/bin/gpu-job"), \
                unittest.mock.patch.object(shell_ai, "vram_free_bytes", lambda: 64 * 1024 ** 3):
            self.assertEqual(d._effective_idle(), 60.0)

    def test_no_gpu_server_keeps_the_plain_idle(self):
        d = self._daemon()
        d.proc = None
        d.vproc = None
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SHELL_AI_IDLE": ""}, clear=False), \
                unittest.mock.patch.object(shell_ai, "gpu_prefix", lambda: "/usr/bin/gpu-job"), \
                unittest.mock.patch.object(shell_ai, "vram_free_bytes", lambda: 0):
            self.assertEqual(d._effective_idle(), 60.0)


if __name__ == "__main__":
    unittest.main()
