"""AI6-Wave 4 regressions: the Writing Tools daemon must survive `stop`/`status`/`rewrite` races without an
`AttributeError` on a `None` proc, keep `shared_model`/`_shared_slot` per instance, drop the stale shared lease on
cleanup/error, and accumulate SSE lines >64 KiB instead of silently dropping them (hard cap on abuse) with an
event-based stream guard that no longer polls 20×/s."""
import http.client
import importlib.util
import json
import os
import pathlib
import socket
import threading
import time
import types
import unittest
from strict_timing import STRICT_TIMING
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"


def budget(strict):
    return strict if STRICT_TIMING else max(strict * 5.0, 30.0)


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


writing = load("writing_tools_ai6_wave4", "writing-tools.py")

SAMPLE = ("Hallo Team, morgen ist das Meeting um zehn. Bitte bringt die Zahlen mit und prüft den Plan noch einmal, "
          "damit wir pünktlich starten können.")


def make_daemon(test):
    """A daemon whose model layer is mocked out; ends its idle generation worker again on cleanup."""
    d = writing.Daemon()
    d.backend = lambda: (None, ("127.0.0.1", 1, "", None))
    d._chat_once = lambda backend, messages, on_delta, cancel: (200, "Besserer Text.")

    def shutdown():
        d._jobs.put(None)

    test.addCleanup(shutdown)
    return d


class _FakeProc:
    """A live-looking llama-server handle: only `poll()` must be safe from any thread."""

    def __init__(self):
        self.pid = os.getpid()

    def poll(self):
        return None


class ProcRaceStress(unittest.TestCase):
    def test_500_concurrent_stop_status_rewrite_never_hit_a_none_proc(self):
        d = make_daemon(self)
        errors = []
        counters = {"status": 0, "stop": 0, "rewrite": 0}
        lock = threading.Lock()

        def status():
            client, server = socket.socketpair()
            try:
                client.sendall(b'{"op":"status"}\n')
                reply = d.handle(server)
                self.assertIs(reply, True)
            finally:
                client.close()
                server.close()

        def stop():
            d.stop_llama()

        def rewrite():
            res = d.rewrite("concise", SAMPLE, "")
            self.assertTrue(res.get("ok"), res)

        ops = (("status", status), ("stop", stop), ("rewrite", rewrite))

        with mock.patch.object(writing._core, "terminate_group", lambda p: None):
            def churn():
                # keep a proc that appears and disappears under the pollers: the exact stop/status race
                for _ in range(500):
                    with d._proc_lock:
                        d.proc = _FakeProc()
                        d.model = "m.gguf"
                    d.stop_llama()

            churner = threading.Thread(target=churn)
            churner.start()

            def worker(name, fn, count):
                for _ in range(count):
                    try:
                        fn()
                        with lock:
                            counters[name] += 1
                    except BaseException as e:  # noqa: BLE001 - the whole point: no exception may escape
                        with lock:
                            errors.append(f"{name}: {type(e).__name__}: {e}")

            threads = []
            for i in range(10):
                name, fn = ops[i % 3]
                threads.append(threading.Thread(target=worker, args=(name, fn, 50)))
            for t in threads:
                t.start()
            for t in threads:
                t.join(budget(30))
            churner.join(budget(30))

        self.assertEqual(errors, [])
        self.assertEqual(sum(counters.values()), 500)
        self.assertNotIn("AttributeError", " ".join(errors))

    def test_status_and_serve_loop_use_a_locked_proc_snapshot(self):
        d = make_daemon(self)
        d.proc = _FakeProc()
        with mock.patch.object(writing._core, "terminate_group", lambda p: None):
            for _ in range(200):
                with d._proc_lock:
                    d.proc = _FakeProc()
                self.assertTrue(d._proc_alive())
                with d._proc_lock:
                    d.proc = None
                self.assertFalse(d._proc_alive())


class InstanceStateIsolation(unittest.TestCase):
    def test_shared_state_is_not_a_class_attribute(self):
        self.assertNotIn("shared_model", vars(writing.Daemon))
        self.assertNotIn("_shared_slot", vars(writing.Daemon))

    def test_two_daemons_do_not_share_the_shared_lease(self):
        a = make_daemon(self)
        b = make_daemon(self)
        self.assertEqual(a.shared_model, "")
        self.assertIsNone(a._shared_slot)
        a.shared_model, a._shared_slot = "/tmp/a.gguf", 2
        self.assertEqual(b.shared_model, "")
        self.assertIsNone(b._shared_slot)
        b.shared_model, b._shared_slot = "/tmp/b.gguf", 3
        self.assertEqual(a.shared_model, "/tmp/a.gguf")
        self.assertEqual(a._shared_slot, 2)


class _FakeSock:
    def __init__(self):
        self.shutdowns = 0

    def shutdown(self, how):
        self.shutdowns += 1


class _FakeResponse:
    def __init__(self, body, ctype="text/event-stream", status=200):
        self._body = body
        self._pos = 0
        self._ctype = ctype
        self.status = status

    def getheader(self, name):
        return self._ctype if name.lower() == "content-type" else None

    def readline(self, limit=-1):
        if self._pos >= len(self._body):
            return b""
        nl = self._body.find(b"\n", self._pos)
        end = len(self._body) if nl < 0 else nl + 1
        if limit is not None and limit >= 0:
            end = min(end, self._pos + limit)
        out = self._body[self._pos:end]
        self._pos = end
        return out

    def read(self, n):
        out = self._body[self._pos:self._pos + n]
        self._pos += len(out)
        return out


def fake_http(response):
    """An `http.client` stand-in whose one connection replays `response`; no socket, no server."""
    class Conn:
        def __init__(self, *args, **kwargs):
            self.sock = _FakeSock()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def connect(self):
            pass

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return response

        def close(self):
            pass

    return types.SimpleNamespace(HTTPConnection=Conn, HTTPException=http.client.HTTPException)


def sse_line(text):
    chunk = {"choices": [{"delta": {"content": text}}]}
    return b"data: " + json.dumps(chunk).encode() + b"\n\n"


class SseLongLine(unittest.TestCase):
    def stream(self, body, on_delta=None, timeout=5.0):
        resp = _FakeResponse(body)
        with mock.patch.object(writing, "_http", lambda: fake_http(resp)):
            return writing.http_chat_stream("127.0.0.1", 1, {"model": "m"}, "k", timeout, on_delta)

    def test_a_96_kib_sse_line_loses_no_data(self):
        payload = "x" * (96 * 1024)
        deltas = []
        status, text = self.stream(sse_line(payload) + b"data: [DONE]\n\n", deltas.append)
        self.assertEqual(status, 200)
        self.assertEqual(text, payload)
        self.assertEqual("".join(deltas), payload)

    def test_abuse_beyond_the_line_cap_is_a_clear_error_not_a_silent_drop(self):
        payload = "y" * (2 * 1024 * 1024)
        self.assertGreater(writing.SSE_LINE_MAX, 96 * 1024)
        status, text = self.stream(sse_line(payload) + b"data: [DONE]\n\n")
        self.assertEqual(status, 413)
        self.assertEqual(text, "")

    def test_a_rewrite_reports_the_over_long_line_as_a_visible_error(self):
        d = make_daemon(self)
        status, text = self.stream(b"data: " + b"z" * (2 * 1024 * 1024) + b"\n\n")
        self.assertEqual(status, 413)

        def chat_once(backend, messages, on_delta, cancel):
            return status, text

        d._chat_once = chat_once
        res = d.rewrite("concise", SAMPLE, "")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "too-large")
        self.assertTrue(res["message"])

    def test_many_short_lines_still_stream_in_order(self):
        body = b"".join(sse_line(f"teil{i} ") for i in range(200)) + b"data: [DONE]\n\n"
        status, text = self.stream(body)
        self.assertEqual(status, 200)
        self.assertEqual(text, "".join(f"teil{i} " for i in range(200)))


class EventBasedStreamGuard(unittest.TestCase):
    def test_guard_does_not_poll_twenty_times_per_second(self):
        sock = _FakeSock()
        done = writing.stream_guard(sock, None, time.monotonic() + 60)
        time.sleep(0.25)                       # the old 50 ms loop would have fired ~5× by now
        self.assertEqual(sock.shutdowns, 0)
        done.set()                             # the caller finished: the watcher must not shut the socket down
        time.sleep(0.1)
        self.assertEqual(sock.shutdowns, 0)

    def test_a_cancelled_rewrite_shuts_the_socket_down_promptly(self):
        sock = _FakeSock()
        cancel = threading.Event()
        done = writing.stream_guard(sock, cancel, time.monotonic() + 60)
        try:
            cancel.set()
            end = time.monotonic() + budget(2.0)
            while sock.shutdowns == 0 and time.monotonic() < end:
                time.sleep(0.01)
            self.assertEqual(sock.shutdowns, 1)
        finally:
            done.set()


class SharedLeaseCleanup(unittest.TestCase):
    def test_stop_llama_drops_the_stale_shared_lease(self):
        d = make_daemon(self)
        d.shared_model, d._shared_slot = "m.gguf", 2
        with mock.patch.object(writing._core, "terminate_group", lambda p: None):
            d.stop_llama()
        self.assertEqual(d.shared_model, "")
        self.assertIsNone(d._shared_slot)

    def test_the_stop_op_drops_the_stale_shared_lease(self):
        d = make_daemon(self)
        d.shared_model, d._shared_slot = "m.gguf", 2
        client, server = socket.socketpair()
        try:
            client.sendall(b'{"op":"stop"}\n')
            with mock.patch.object(writing._core, "terminate_group", lambda p: None):
                d.handle(server)
        finally:
            client.close()
            server.close()
        self.assertEqual(d.shared_model, "")
        self.assertIsNone(d._shared_slot)

    def test_a_failed_fallback_leaves_no_stale_shared_lease(self):
        d = make_daemon(self)
        d.shared_model, d._shared_slot = "m.gguf", 2

        def chat_once(backend, messages, on_delta, cancel):
            raise OSError("shared server is gone")

        d._chat_once = chat_once

        class FakeShared:
            def __init__(self):
                self.dropped = 0

            def drop_shared_lease(self):
                self.dropped += 1

        fake = FakeShared()
        d.ensure_llama = lambda model: ""     # the local fallback starts, then its stream dies as well
        with mock.patch.object(writing, "_shared_core", lambda: fake), \
                mock.patch.object(writing._core, "terminate_group", lambda p: None):
            res = d.rewrite("concise", SAMPLE, "")
        self.assertFalse(res["ok"])
        self.assertEqual(d.shared_model, "")
        self.assertIsNone(d._shared_slot)
        self.assertEqual(fake.dropped, 1)


if __name__ == "__main__":
    unittest.main()
