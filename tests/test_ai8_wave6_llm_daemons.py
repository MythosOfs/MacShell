"""CPU-only checks for the LLM daemons: notif idle shutdown, bounded queues, overload replies,
keep-alive reuse and oversized model responses. Uses loopback mock endpoints and temporary runtime trees."""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import queue
import select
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


shell_host = _load("shell_ai_ai8w6", "shell-ai.py")
core = shell_host._core()
ai_core = shell_host._ac()
writing = _load("writing_tools_ai8w6", "writing-tools.py")
notif = _load("notif_ai_ai8w6", "notif-ai.py")


class _Quiet(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def _server(handler, **attrs):
    srv = _Quiet(("127.0.0.1", 0), handler)
    for key, value in attrs.items():
        setattr(srv, key, value)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _close_server(srv, release=None):
    if release is not None:
        release.set()
    srv.shutdown()
    srv.server_close()


def make_env(base: pathlib.Path, extra: dict | None = None) -> dict:
    runtime = base / "run"
    runtime.mkdir(parents=True, exist_ok=True)
    os.chmod(runtime, 0o700)
    cfg = base / "cfg"
    (cfg / "macbar").mkdir(parents=True, exist_ok=True)
    cache = base / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    env = {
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
    if extra:
        env.update(extra)
    return env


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


class _BlockingChat(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.hits += 1
        self.server.release.wait(60)


class NotifIdleShutdown(unittest.TestCase):
    def test_twenty_rapid_request_rounds_exit_at_idle_expiry(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            env = make_env(base, {"MACSHELL_NOTIF_AI_IDLE": "0.15"})
            (base / "cfg" / "macbar" / "spotlight-content.json").write_text(
                json.dumps({"notifAiEnabled": False}), encoding="utf-8")
            sock = base / "run" / SOCKETS["notif-ai"]
            answered = 0
            for iteration in range(20):
                started = before = time.monotonic()
                proc = spawn("notif-ai", env)
                try:
                    wait_socket(sock, proc)
                    last = started
                    for _ in range(6):
                        sent = time.monotonic()
                        try:
                            _, reply = timed_exchange(sock, b'{"op":"ping"}\n')
                        except (ConnectionError, FileNotFoundError):
                            # On a loaded host this client can pause longer than the idle time: then the exit is due.
                            self.assertGreaterEqual(time.monotonic() - before, 0.15, f"iteration {iteration}")
                            break
                        before = sent
                        answered += 1
                        self.assertTrue(reply.get("ok"), reply)
                        last = time.monotonic()
                    proc.wait(timeout=3.0)
                    elapsed = time.monotonic() - last
                    self.assertEqual(proc.returncode, 0, f"iteration {iteration}")
                    self.assertGreaterEqual(elapsed, 0.05, f"iteration {iteration}: exited too early")
                    if STRICT_TIMING:
                        self.assertLess(elapsed, 2.0, f"iteration {iteration}: idle hang ({elapsed:.2f} s)")
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)
                    if sock.exists():
                        sock.unlink()
            self.assertGreaterEqual(answered, 120 if STRICT_TIMING else 60, "the daemon hardly answered")


class BoundedQueuesAndBurst(unittest.TestCase):
    def test_shell_ai_queue_cap_refuses_the_33rd_job_with_busy(self):
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.router = core.LlamaSlot()
        d._gate = ai_core.CancelGate()
        d._jobs = queue.Queue(maxsize=core.MAX_QUEUED_JOBS)
        d._stopping = False
        d._stop = False
        d._conns = set()
        for i in range(core.MAX_QUEUED_JOBS):
            self.assertTrue(d._enqueue_job((None, {}, None, i)))
        a, b = socket.socketpair()
        try:
            a.sendall(b'{"op":"ask","q":"hallo","stream":true}\n')
            with unittest.mock.patch.object(core, "server_fast_path", lambda q: None):
                handled = d.handle(b)
            self.assertTrue(handled)
            reply = json.loads(a.recv(65536).split(b"\n", 1)[0])
            self.assertEqual(reply, {"type": "done", "ok": False, "error": "busy", "answer": ""})
        finally:
            a.close()
            b.close()

    def test_writing_tools_queue_cap_refuses_the_33rd_job_with_busy(self):
        d = writing.Daemon.__new__(writing.Daemon)
        d._gate = ai_core.CancelGate()
        d._jobs = queue.Queue(maxsize=writing.MAX_QUEUED_JOBS)
        d._stopping = False
        for i in range(writing.MAX_QUEUED_JOBS):
            self.assertTrue(d._enqueue_job((None, {}, i)))
        a, b = socket.socketpair()
        try:
            a.sendall(b'{"op":"rewrite","mode":"concise","text":"hallo","stream":true}\n')
            handled = d.handle(b)
            self.assertTrue(handled)
            reply = json.loads(a.recv(65536).split(b"\n", 1)[0])
            self.assertEqual(reply, {"type": "done", "ok": False, "error": "busy", "text": ""})
        finally:
            a.close()
            b.close()

    def test_notif_model_queue_cap_returns_busy(self):
        d = notif.NotifDaemon()
        d._model_jobs = queue.Queue(maxsize=1)
        d._model_jobs.put_nowait(("job",))
        self.assertEqual(d._on_model_thread(lambda: 200), {"ok": False, "error": "busy"})

    def _burst(self, script: str, payload: bytes):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            srv = _server(_BlockingChat, hits=0, release=threading.Event())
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
            socks = []
            try:
                wait_socket(sock, proc)
                for _ in range(100):
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    try:
                        s.settimeout(2.0)
                        end = time.monotonic() + 3.0
                        while True:
                            try:
                                s.connect(str(sock))
                                break
                            except BlockingIOError:
                                if time.monotonic() >= end:
                                    raise
                                time.sleep(0.002)
                        s.sendall(payload)
                        socks.append(s)
                    except BaseException:
                        s.close()
                        raise
                pending = set(socks)
                busy = 0
                end = time.monotonic() + 2.0
                while pending and time.monotonic() < end:
                    ready, _, _ = select.select(list(pending), [], [], 0.1)
                    for s in ready:
                        try:
                            buf = s.recv(65536)
                        except OSError:
                            buf = b""
                        if not buf:
                            pending.discard(s)
                            continue
                        line = buf.split(b"\n", 1)[0]
                        reply = json.loads(line)
                        if reply.get("error") == "busy":
                            busy += 1
                        pending.discard(s)
                    if busy >= 68 and len(pending) <= 32:
                        break
                self.assertGreaterEqual(busy, 50, f"{script}: only {busy} immediate busy replies")
                self.assertLessEqual(len(socks) - busy, 40, f"{script}: too many queued connections")
                for op in ("status", "cancel"):
                    took, reply = timed_exchange(sock, json.dumps({"op": op}).encode() + b"\n")
                    if STRICT_TIMING:
                        self.assertLess(took, 0.02, f"{script}: {op} took {took * 1000:.1f} ms under burst")
                    self.assertTrue(reply.get("ok"), reply)
                timed_exchange(sock, b'{"op":"stop"}\n', timeout=1.0)
            finally:
                for s in socks:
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

    def test_shell_ai_100_request_burst_is_bounded_and_control_ops_stay_fast(self):
        self._burst("shell-ai", b'{"op":"ask","q":"Was ist das?","stream":true}\n')


class _ReuseChat(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.server.connections += 1

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.requests += 1
        if self.server.mode == "sse":
            payload = (b'data: ' + json.dumps({"choices": [{"delta": {"content": "ok"}}]}).encode()
                       + b'\n\ndata: [DONE]\n\n')
            ctype = "text/event-stream"
        else:
            payload = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
            ctype = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except OSError:
            pass


class KeepAliveReuse(unittest.TestCase):
    def tearDown(self):
        core._DEFAULT_KA.drop()
        writing._DEFAULT_KA.drop()

    def test_http_chat_json_ten_calls_share_one_tcp_connection(self):
        srv = _server(_ReuseChat, mode="json", requests=0, connections=0)
        port = srv.server_address[1]
        try:
            for i in range(10):
                status, data = core.http_chat_json("127.0.0.1", port, {"messages": []}, "", 5.0)
                self.assertEqual(status, 200)
                self.assertEqual(data["choices"][0]["message"]["content"], "ok")
            self.assertEqual(srv.requests, 10)
            self.assertEqual(srv.connections, 1, "ten router calls did not reuse one connection")
        finally:
            _close_server(srv)

    def test_http_chat_stream_content_length_calls_reuse_one_connection(self):
        srv = _server(_ReuseChat, mode="sse", requests=0, connections=0)
        port = srv.server_address[1]
        try:
            for i in range(10):
                status, text = writing.http_chat_stream("127.0.0.1", port, {"messages": []}, "", 5.0, None)
                self.assertEqual(status, 200)
                self.assertEqual(text, "ok")
            self.assertEqual(srv.requests, 10)
            self.assertEqual(srv.connections, 1, "ten content-length stream calls did not reuse one connection")
        finally:
            _close_server(srv)


class _OversizeChat(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        payload = b'{"choices":[{"message":{"content":"' + b"x" * (300 * 1024) + b'"}}]}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except OSError:
            pass


class NotifOversizedResponse(unittest.TestCase):
    def test_oversized_model_response_is_an_explicit_413_and_drops_connection(self):
        srv = _server(_OversizeChat)
        daemon = notif.NotifDaemon()
        daemon.port, daemon.key, daemon.model = srv.server_address[1], "", "m.gguf"
        try:
            status, data = daemon._post_model("127.0.0.1", srv.server_address[1], "", {"messages": []})
            self.assertEqual(status, 413)
            self.assertFalse(data.get("ok", True))
            self.assertTrue(data.get("error"))
            self.assertIsNone(getattr(daemon, "_keep_conn", None))
        finally:
            daemon._drop_model_conn()
            _close_server(srv)


if __name__ == "__main__":
    unittest.main()
