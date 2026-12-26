"""Item 563 AI7-Wave 5: the 180 s stream-guard thread leak in Writing Tools, accept-loop semaphore starvation in
Shell AI / Writing Tools, the non-SSE cancel race, the O(L) SSE cursor, the shared selection deadline, and
notif-ai's payload cap / keep-alive connection reuse plus `safe_req_id` and loopback host scoping in all clients.

CPU-only: local loopback mock endpoints and temporary runtime/config trees only, no GPU, gpu-job or real model.
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import socket
import subprocess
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
SCRIPTS = {
    "shell-ai": ASSETS / "shell-ai.py",
    "writing-tools": ASSETS / "writing-tools.py",
    "notif-ai": ASSETS / "notif-ai.py",
}
SOCKETS = {
    "shell-ai": "macshell-shell-ai.sock",
    "writing-tools": "macshell-writing-tools.sock",
    "notif-ai": "macshell-notif-ai.sock",
}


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


shell_host = _load("shell_ai_ai7w5", "shell-ai.py")
core = shell_host._core()
ai_core = shell_host._ac()
writing = _load("writing_tools_ai7w5", "writing-tools.py")
notif = _load("notif_ai_ai7w5", "notif-ai.py")


def wait_until(pred, timeout: float = 5.0, interval: float = 0.005):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = pred()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition was not met before the timeout")


class _Quiet(ThreadingHTTPServer):
    """Thread-per-connection mock endpoint whose handler errors must not spam the test output."""

    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def _server(handler, **attrs):
    srv = _Quiet(("127.0.0.1", 0), handler)
    for key, value in attrs.items():
        setattr(srv, key, value)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _close_server(srv, release=None) -> None:
    if release is not None:
        release.set()
    srv.shutdown()
    srv.server_close()


def sse_chunk(text: str) -> bytes:
    return b"data: " + json.dumps({"choices": [{"delta": {"content": text}}]}).encode() + b"\n\n"


class _SseHandler(BaseHTTPRequestHandler):
    """Answers one streaming completion with `server.chunks` deltas, then [DONE]."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for i in range(self.server.chunks):
                line = sse_chunk(f"t{i} ")
                self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
            done = b"data: [DONE]\n\n"
            self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(done), done))
            self.wfile.flush()
        except OSError:
            pass


class _HangingJsonHandler(BaseHTTPRequestHandler):
    """Non-SSE reply: headers announce a body that never arrives (a blocking plain-JSON read)."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "1000000")
        self.end_headers()
        try:
            self.wfile.flush()
        except OSError:
            pass
        self.server.release.wait(30)


class _BlockingChatHandler(BaseHTTPRequestHandler):
    """Accepts a chat POST and never answers it: every daemon worker stays blocked in getresponse()."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.hits += 1
        self.server.release.wait(60)


# ── 1. the 180 s stream-guard thread leak ──────────────────────────────────────────────────────────────────────

class StreamGuardThreadLeak(unittest.TestCase):
    """AI7-Wave 5: the local guard in Writing Tools waited `cancel.wait(remaining)` for the full 180 s deadline, so
    every finished rewrite left a live watcher thread behind. The shared `ai_core.stream_guard` ends on `done.set()`.
    """

    def test_guard_delegates_to_the_shared_core_implementation(self):
        sock = unittest.mock.Mock()
        with unittest.mock.patch.object(writing._core, "stream_guard", return_value="handle") as shared:
            self.assertEqual(writing.stream_guard(sock, None, 12.5), "handle")
        shared.assert_called_once_with(sock, None, 12.5)
        with unittest.mock.patch.object(core._core, "stream_guard", return_value="handle") as shared:
            self.assertEqual(core.stream_guard(sock, None, 7.5), "handle")
        shared.assert_called_once_with(sock, None, 7.5)

    def test_twenty_streams_leave_no_watcher_threads(self):
        srv = _server(_SseHandler, chunks=3)
        port = srv.server_address[1]

        def one(stream_fn):
            gate = ai_core.CancelGate()
            status = stream_fn("127.0.0.1", port, {"messages": []}, "", 180.0, None, cancel=gate.event)[0]
            self.assertEqual(status, 200)

        try:
            for stream_fn in (writing.http_chat_stream, core.http_chat_stream):
                with self.subTest(module=stream_fn.__module__):
                    one(stream_fn)                       # warm: handler thread and caches are in place
                    time.sleep(0.05)
                    base = threading.active_count()
                    for _ in range(20):
                        one(stream_fn)
                    end = time.monotonic() + 0.1
                    while time.monotonic() < end and threading.active_count() > base:
                        time.sleep(0.005)
                    self.assertLessEqual(
                        threading.active_count(), base,
                        f"20 streams left {threading.active_count() - base} live threads behind")
        finally:
            _close_server(srv)


# ── 2. accept-loop semaphore starvation ───────────────────────────────────────────────────────────────────────

def make_env(base: pathlib.Path) -> dict:
    """Isolated HOME/XDG tree for one daemon subprocess (no real config, runtime or cache is touched)."""
    runtime = base / "run"
    runtime.mkdir(parents=True, exist_ok=True)
    os.chmod(runtime, 0o700)
    cfg = base / "cfg"
    (cfg / "macbar").mkdir(parents=True, exist_ok=True)
    cache = base / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(base),
        "XDG_RUNTIME_DIR": str(runtime),
        "XDG_CONFIG_HOME": str(cfg),
        "XDG_CACHE_HOME": str(cache),
        "TMPDIR": "/tmp",
        "PYTHONDONTWRITEBYTECODE": "1",
        "MACSHELL_SHELL_AI_IDLE": "60",
        "MACSHELL_WRITING_IDLE": "60",
        "MACSHELL_NOTIF_AI_IDLE": "60",
    }


def spawn(script: str, env: dict):
    return subprocess.Popen([sys.executable, "-S", "-I", "-B", str(SCRIPTS[script]), "serve"],
                            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def wait_socket(sock_path: pathlib.Path, proc, timeout: float = 15.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise AssertionError(f"daemon died before listen (rc={proc.returncode})")
        if sock_path.exists():
            return
        time.sleep(0.002)
    raise AssertionError(f"daemon did not listen on {sock_path}")


def timed_exchange(sock_path: pathlib.Path, payload: bytes, timeout: float = 5.0):
    """Connect, send one request, read the reply line; returns (elapsed seconds, reply dict)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        t0 = time.monotonic()
        s.connect(str(sock_path))
        s.sendall(payload)
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        elapsed = time.monotonic() - t0
    finally:
        s.close()
    line = buf.split(b"\n", 1)[0]
    return elapsed, (json.loads(line) if line else {})


class AcceptLoopStarvation(unittest.TestCase):
    """AI7-Wave 5: the accept loop no longer blocks on the worker semaphore. 32 connections that hold the 32 worker
    threads (a rewrite/ask whose request line is still streaming in) must not delay status/cancel/stop, and the 33rd
    request is refused with `busy` instead of waiting behind them.
    """

    def _run(self, script: str, blocked_prefix: bytes, busy_op: dict):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            srv = _server(_BlockingChatHandler, hits=0, release=threading.Event())
            endpoint = f"http://127.0.0.1:{srv.server_address[1]}"
            env = make_env(base)
            cfg = base / "cfg" / "macbar"
            if script == "writing-tools":
                (cfg / "writing-tools.json").write_text(
                    json.dumps({"enabled": True, "idleSec": 60, "endpoint": endpoint}), encoding="utf-8")
            else:
                (cfg / "spotlight-content.json").write_text(
                    json.dumps({"aiEnabled": True, "aiEndpoint": endpoint, "aiIdleSec": 60,
                                "aiTinyEnabled": False}), encoding="utf-8")
            sock = base / "run" / SOCKETS[script]
            proc = spawn(script, env)
            held = []
            try:
                wait_socket(sock, proc)
                for i in range(32):
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(5)
                    s.connect(str(sock))
                    # An unfinished ask/rewrite line: the daemon's worker thread sits in recv() for its read deadline
                    # and therefore holds one of the 32 semaphore slots, exactly like a stalled streaming request.
                    s.sendall(blocked_prefix + f" {i} ".encode())
                    held.append(s)
                time.sleep(0.25)                     # let the accept loop take all 32 connections
                for op in ("status", "cancel"):
                    took, reply = timed_exchange(sock, json.dumps({"op": op}).encode() + b"\n")
                    if STRICT_TIMING:
                        self.assertLess(took, 0.1, f"{script}: {op} took {took * 1000:.1f} ms under 32 blocked requests")
                    self.assertTrue(reply.get("ok"), reply)
                took, reply = timed_exchange(sock, json.dumps(busy_op).encode() + b"\n")
                if STRICT_TIMING:
                    self.assertLess(took, 0.1, f"{script}: the 33rd request took {took * 1000:.1f} ms")
                self.assertEqual(reply, {"ok": False, "error": "busy"})
                took, reply = timed_exchange(sock, b'{"op":"stop"}\n')
                if STRICT_TIMING:
                    self.assertLess(took, 0.1, f"{script}: stop took {took * 1000:.1f} ms under 32 blocked requests")
                self.assertTrue(reply.get("ok"), reply)
            finally:
                for s in held:
                    try:
                        s.close()
                    except OSError:
                        pass
                _close_server(srv, release=srv.release)
                if proc.poll() is None:
                    proc.kill()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass

    def test_shell_ai_control_ops_answer_under_blocked_asks(self):
        self._run("shell-ai", b'{"op":"ask","q":"langsam', {"op": "ask", "q": "Was ist das?"})

    def test_writing_tools_control_ops_answer_under_blocked_rewrites(self):
        self._run("writing-tools", b'{"op":"rewrite","mode":"concise","text":"langsam',
                  {"op": "rewrite", "mode": "concise", "text": "Bitte umschreiben."})


# ── 3. non-SSE cancel race and the O(L) SSE cursor ────────────────────────────────────────────────────────────

class NonSseCancelAndSseBurst(unittest.TestCase):
    def test_cancel_during_a_blocking_non_sse_read_returns_499(self):
        srv = _server(_HangingJsonHandler, release=threading.Event())
        port = srv.server_address[1]
        try:
            for name, stream in (("writing-tools", writing.http_chat_stream),
                                 ("shell-ai", core.http_chat_stream)):
                with self.subTest(name):
                    cancel = threading.Event()
                    threading.Timer(0.2, cancel.set).start()
                    t0 = time.monotonic()
                    status = stream("127.0.0.1", port, {"messages": []}, "", 30.0, None, cancel=cancel)[0]
                    took = time.monotonic() - t0
                    self.assertEqual(status, 499)
                    if STRICT_TIMING:
                        self.assertLess(took, 2.0, f"{name}: cancel took {took:.2f} s")
        finally:
            _close_server(srv, release=srv.release)

    def test_a_2000_chunk_sse_burst_streams_cleanly_and_fast(self):
        srv = _server(_SseHandler, chunks=2000)
        port = srv.server_address[1]
        expected = "".join(f"t{i} " for i in range(2000))
        try:
            deltas: list[str] = []
            t0 = time.monotonic()
            status, text = writing.http_chat_stream("127.0.0.1", port, {"messages": []}, "", 30.0, deltas.append)
            writing_took = time.monotonic() - t0
            self.assertEqual(status, 200)
            self.assertEqual(text, expected)
            self.assertEqual("".join(deltas), expected)

            t0 = time.monotonic()
            status, data = core.http_chat_stream("127.0.0.1", port, {"messages": []}, "", 30.0, None)
            shell_took = time.monotonic() - t0
            self.assertEqual(status, 200)
            self.assertEqual(data["choices"][0]["message"]["content"], expected)
            if STRICT_TIMING:
                self.assertLess(writing_took, 5.0)
                self.assertLess(shell_took, 5.0)
        finally:
            _close_server(srv)


# ── 4. selection deadline and notif-ai keep-alive / payload cap ────────────────────────────────────────────────

class SelectionSharedDeadline(unittest.TestCase):
    def test_a_hanging_wl_paste_ends_read_selection_in_under_a_second(self):
        def hanging_run(argv, capture_output=True, text=True, timeout=None):
            return subprocess.run([sys.executable, "-c", "import time; time.sleep(5)"],
                                  capture_output=True, text=True, timeout=timeout)

        t0 = time.monotonic()
        out = writing.read_selection(run=hanging_run)
        took = time.monotonic() - t0
        self.assertEqual(out, {"ok": True, "text": "", "source": ""})
        if STRICT_TIMING:
            self.assertLess(took, 1.0, f"read_selection took {took:.2f} s with a hanging wl-paste")
        self.assertGreaterEqual(took, 0.5)

    def test_the_selection_timeout_is_clamped(self):
        for raw, expected in (("", 0.8), ("abc", 0.8), ("nan", 0.8), ("0", 0.1), ("50", 5.0), ("0.4", 0.4)):
            with self.subTest(raw=raw):
                with unittest.mock.patch.dict(os.environ, {"MACSHELL_WRITING_SELECTION_TIMEOUT": raw}):
                    self.assertEqual(writing._selection_timeout(), expected)


class _ChatHandler(BaseHTTPRequestHandler):
    """A keep-alive llama-server stand-in that can close, or answer oversized, on demand."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.server.connections += 1

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.requests += 1
        if self.server.mode == "silent" and getattr(self.server, "kill_next", False):
            # What cpp-httplib does to an idle keep-alive socket: drop it with no response and no
            # `Connection: close` header, so the client only sees RemoteDisconnected on its next request.
            self.server.kill_next = False
            self.close_connection = True
            return
        if self.server.mode == "oversize":
            payload = b'{"choices":[{"message":{"content":"' + b"x" * (300 * 1024) + b'"}}]}'
        else:
            payload = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        if self.server.mode == "close":
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        try:
            self.wfile.write(payload)
        except OSError:
            pass
        if self.server.mode == "silent":
            self.server.kill_next = True


class _NoLease:
    def lease_shared_text(self, model):
        return None

    def lease_shared_text_with_slot(self, model, role=""):
        return None

    def drop_shared_lease(self):
        pass


class NotifKeepAlive(unittest.TestCase):
    def _complete_five(self, mode: str):
        srv = _server(_ChatHandler, mode=mode, requests=0, connections=0)
        daemon = notif.NotifDaemon()
        daemon.port, daemon.key, daemon.model = srv.server_address[1], "", "m.gguf"
        try:
            with unittest.mock.patch.object(notif, "_shared_core", lambda: _NoLease()), \
                    unittest.mock.patch.object(daemon, "ensure_llama", lambda model: ""):
                outs = [daemon._complete("m.gguf", {"messages": []}) for _ in range(5)]
        finally:
            daemon._drop_model_conn()
            _close_server(srv)
        return [out[0] for out in outs], srv.requests, srv.connections

    def test_five_triage_requests_share_one_keep_alive_connection(self):
        statuses, requests, connections = self._complete_five("keep")
        self.assertEqual(statuses, [200] * 5)
        self.assertEqual(requests, 5)
        self.assertEqual(connections, 1, "the daemon did not reuse its keep-alive connection")

    def test_a_server_close_on_keep_alive_reconnects_cleanly(self):
        statuses, requests, connections = self._complete_five("close")
        self.assertEqual(statuses, [200] * 5)
        self.assertEqual(requests, 5)
        self.assertEqual(connections, 5, "a closed keep-alive connection must be replaced, not reused")

    def test_an_oversized_response_drops_the_connection_and_recovers(self):
        statuses, requests, connections = self._complete_five("oversize")
        self.assertEqual(statuses, [200] * 5)
        self.assertEqual(requests, 5)
        self.assertEqual(connections, 5, "an unread oversized body would poison the next response")

    def test_a_silently_dropped_keep_alive_is_retried_once_without_killing_the_model(self):
        srv = _server(_ChatHandler, mode="silent", requests=0, connections=0, kill_next=False)
        daemon = notif.NotifDaemon()
        daemon.port, daemon.key, daemon.model = srv.server_address[1], "", "m.gguf"
        stops = []
        try:
            with unittest.mock.patch.object(notif, "_shared_core", lambda: _NoLease()), \
                    unittest.mock.patch.object(daemon, "ensure_llama", lambda model: ""), \
                    unittest.mock.patch.object(daemon, "stop_llama", side_effect=lambda: stops.append(1)):
                outs = [daemon._complete("m.gguf", {"messages": []}) for _ in range(2)]
        finally:
            daemon._drop_model_conn()
            _close_server(srv)
        self.assertEqual([out[0] for out in outs], [200, 200])
        self.assertEqual(stops, [], "a silently closed keep-alive socket must not kill the model")
        self.assertEqual(srv.requests, 3, "the stale-socket request was not retried exactly once")
        self.assertEqual(srv.connections, 2, "the retry must use exactly one fresh connection")

    def test_a_300_kib_request_is_refused_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            env = make_env(base)
            (base / "cfg" / "macbar" / "spotlight-content.json").write_text(
                json.dumps({"notifAiEnabled": False}), encoding="utf-8")
            sock = base / "run" / SOCKETS["notif-ai"]
            proc = spawn("notif-ai", env)
            try:
                wait_socket(sock, proc)
                _, reply = timed_exchange(sock, b'{"op":"ping","pad":"' + b"x" * (300 * 1024) + b'"}\n',
                                          timeout=15)
                self.assertEqual(reply, {"ok": False, "error": "request too large"})
                _, reply = timed_exchange(sock, b'{"op":"ping"}\n')
                self.assertTrue(reply.get("ok"), reply)
            finally:
                if proc.poll() is None:
                    proc.kill()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass


# ── 5. safe_req_id in every client and loopback host scoping ──────────────────────────────────────────────────

class _Client:
    def __init__(self):
        self.written: list[dict] = []
        self.opened: list[tuple] = []

    def write(self, obj):
        self.written.append(obj)

    def open(self, opener, req_id, kind, fallback, timeout):
        self.opened.append((req_id, kind))

    def drop(self, kind):
        return False


BAD_IDS = ([1, 2], {"id": 1}, True, False, None, 3.5)


class SafeReqIdInClients(unittest.TestCase):
    def test_shell_ai_client_normalises_list_dict_and_bool_ids(self):
        for bad in BAD_IDS:
            with self.subTest(bad=bad):
                client = _Client()
                with unittest.mock.patch.object(core, "load_config", lambda: {"aiEnabled": False}):
                    core._client_request({"op": "prewarm", "id": bad}, client)
                self.assertEqual(client.written[-1]["id"], None)

    def test_writing_tools_client_normalises_list_dict_and_bool_ids(self):
        for bad in BAD_IDS:
            with self.subTest(bad=bad):
                client = _Client()
                with unittest.mock.patch.object(writing, "read_selection",
                                                lambda: {"ok": True, "text": "", "source": ""}):
                    writing._client_request({"op": "selection", "id": bad}, client)
                self.assertEqual(client.written[-1]["id"], None)

    def test_notif_client_normalises_list_dict_and_bool_ids(self):
        for bad in BAD_IDS:
            with self.subTest(bad=bad):
                client = _Client()
                with unittest.mock.patch.object(notif, "_request", lambda req, timeout: {"ok": True}):
                    notif._client_request({"op": "stop", "id": bad}, client)
                self.assertEqual(client.written[-1]["id"], None)


class LoopbackHostScoping(unittest.TestCase):
    def test_every_internal_call_passes_the_loopback_host(self):
        seen = []

        def fake(port, pid, *, host=None):
            seen.append((port, pid, host))
            return True

        for module in (core, writing):
            seen.clear()
            with unittest.mock.patch.object(module._core, "port_owned_by_process_group", fake):
                self.assertTrue(module._port_owned_by_process_group(4711, 1234))
            self.assertEqual(seen, [(4711, 1234, "127.0.0.1")], module.__name__)

        seen.clear()
        with unittest.mock.patch.object(notif._core, "port_owned_by_process_group", fake):
            self.assertTrue(notif._core.port_owned_by_process_group(4711, 1234, host="127.0.0.1"))
        self.assertEqual(seen, [(4711, 1234, "127.0.0.1")])

    def test_an_old_two_argument_core_is_still_supported(self):
        def legacy(port, pid):
            return port == 4711 and pid == 1234

        for module in (core, writing):
            with unittest.mock.patch.object(module._core, "port_owned_by_process_group", legacy):
                self.assertTrue(module._port_owned_by_process_group(4711, 1234))


if __name__ == "__main__":
    unittest.main()
