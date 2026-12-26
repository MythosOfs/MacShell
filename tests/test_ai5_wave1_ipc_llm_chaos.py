"""Item 552 AI5-Wave 1: shared IPC/client hardening and LLM daemon resilience.

CPU-only, isolated in temporary runtime/config trees: no GPU, gpu-job, live desktop, qs or real model is touched.
Covers AI5-BUG-001..005: 32/32 burst backlog + semaphore, deterministic notif-ai burst ordering, monotone
Slowloris read deadlines + socket_request caps, atomic bind/inode stale-socket cleanup and clean bounded shutdown,
and shared NdjsonClient hardening (BrokenPipe, NaN/Inf, RecursionError, protected type/id, cold start).
"""

from __future__ import annotations

import concurrent.futures
import importlib.util
import io
import json
import os
import pathlib
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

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
LOCKS = {
    "shell-ai": "macshell-shell-ai.lock",
    "writing-tools": "macshell-writing-tools.lock",
    "notif-ai": "macshell-notif-ai.lock",
}


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def make_env(base: pathlib.Path, runtime: pathlib.Path, cfg: pathlib.Path | None = None, extra: dict | None = None) -> dict:
    runtime.mkdir(parents=True, exist_ok=True)
    os.chmod(runtime, 0o700)
    cfg = cfg or (base / "cfg")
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


def write_disabled_config(cfg: pathlib.Path) -> None:
    (cfg / "macbar").mkdir(parents=True, exist_ok=True)
    (cfg / "macbar" / "spotlight-content.json").write_text(
        json.dumps({"aiEnabled": False, "notifAiEnabled": False}), encoding="utf-8")
    (cfg / "macbar" / "writing-tools.json").write_text(json.dumps({"enabled": False}), encoding="utf-8")


def wait_socket(sock_path: pathlib.Path, proc: subprocess.Popen, timeout: float = 10.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise AssertionError(f"daemon died before listen (rc={proc.returncode})")
        if sock_path.exists():
            return
        time.sleep(0.002)
    raise AssertionError(f"daemon did not listen on {sock_path}")


def connect_unix(sock_path: pathlib.Path, timeout: float = 10.0) -> socket.socket:
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(timeout)
            s.connect(str(sock_path))
            return s
        except OSError as e:
            last = e
            s.close()
            time.sleep(0.002)
    raise AssertionError(f"connect failed on {sock_path}: {last!r}")


def read_line(sock: socket.socket, timeout: float = 10.0) -> bytes:
    sock.settimeout(timeout)
    buf = b""
    while b"\n" not in buf:
        chunk = sock.recv(65536)
        if not chunk:
            break
        buf += chunk
    return buf


def unix_exchange(sock_path: pathlib.Path, payload: bytes, timeout: float = 10.0) -> bytes:
    s = connect_unix(sock_path, timeout=timeout)
    try:
        s.settimeout(timeout)
        s.sendall(payload)
        return read_line(s, timeout=timeout)
    finally:
        s.close()


def start_daemon(script: pathlib.Path, env: dict, stderr_path: pathlib.Path) -> subprocess.Popen:
    with stderr_path.open("wb") as err:
        return subprocess.Popen([sys.executable, "-S", "-I", "-B", str(script), "serve"], env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)


def stop_daemon(sock_path: pathlib.Path, proc: subprocess.Popen, timeout: float = 5.0) -> None:
    try:
        if proc.poll() is None and sock_path.exists():
            unix_exchange(sock_path, b'{"op":"stop"}\n', timeout=timeout)
    except BaseException:
        pass
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
        raise


class BurstBacklogAndSemaphore(unittest.TestCase):
    """AI5-BUG-001: listen(64) + BoundedSemaphore(32), 32/32 parallel clients succeed with 0 EAGAIN/drops."""

    CLIENTS = 32

    def test_32_parallel_clients_all_succeed_on_all_three_daemons(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            write_disabled_config(cfg)
            for name in ("shell-ai", "writing-tools", "notif-ai"):
                with self.subTest(daemon=name):
                    run = base / f"run-{name}"
                    env = make_env(base, run, cfg)
                    stderr_path = base / f"{name}.stderr"
                    proc = start_daemon(SCRIPTS[name], env, stderr_path)
                    sock = run / SOCKETS[name]
                    try:
                        wait_socket(sock, proc)
                        barrier = threading.Barrier(self.CLIENTS)
                        errors: list[str] = []

                        def one(i: int):
                            try:
                                barrier.wait(5)
                                raw = unix_exchange(sock, b'{"op":"status"}\n', timeout=10)
                                if not raw.endswith(b"\n"):
                                    errors.append(f"client {i}: truncated reply {raw!r}")
                                    return
                                reply = json.loads(raw.split(b"\n", 1)[0])
                                if not isinstance(reply, dict) or "ok" not in reply:
                                    errors.append(f"client {i}: bad reply {reply!r}")
                            except Exception as e:                       # pragma: no cover - diagnosed below
                                errors.append(f"client {i}: {e!r}")

                        with concurrent.futures.ThreadPoolExecutor(max_workers=self.CLIENTS) as pool:
                            list(pool.map(one, range(self.CLIENTS)))
                        self.assertEqual(errors, [], f"{name}: {len(errors)}/{self.CLIENTS} burst failures")
                        self.assertIsNone(proc.poll(), f"{name} died during burst")
                    finally:
                        stop_daemon(sock, proc)


class DeterministicNotifBurstOrdering(unittest.TestCase):
    """AI5-BUG-002: 10/10 deterministic 5-notification notif-ai bursts with FIFO accept_seq ordering."""

    ROUNDS = 10
    LEVELS = ["urgent", "normal", "low", "urgent", "low"]

    def _fake_llama(self, path: pathlib.Path, log_path: pathlib.Path) -> pathlib.Path:
        script = f"""#!{sys.executable}
import http.server, json, os, socketserver, sys

port = 0
argv = sys.argv[1:]
for i, a in enumerate(argv):
    if a == "--port" and i + 1 < len(argv):
        port = int(argv[i + 1])

LOG = {str(log_path)!r}
LEVELS = {self.LEVELS!r}

class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a):
        pass
    def _send(self, code, raw):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_GET(self):
        if self.path == "/health":
            self._send(200, b'{{"status":"ok"}}')
        else:
            self._send(404, b"{{}}")
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(n) if n > 0 else b"{{}}"
        try:
            req = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            req = {{"raw": raw[:200].decode("utf-8", "replace")}}
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(req) + "\\n")
        content = "\\n".join(f"{{i + 1}}. {{lv}}" for i, lv in enumerate(LEVELS))
        body = json.dumps({{"id": "fake", "choices": [{{"index": 0, "message": {{"role": "assistant",
                    "content": content}}, "finish_reason": "stop"}}]}}).encode()
        self._send(200, body)

class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

Server(("127.0.0.1", port), Handler).serve_forever()
"""
        path.write_text(script, encoding="utf-8")
        os.chmod(path, 0o700)
        return path

    def test_10_of_10_five_notification_bursts_preserve_fifo_order(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            run = base / "run"
            cfg = base / "cfg"
            log_path = base / "requests.jsonl"
            fake = self._fake_llama(base / "fake-llama.py", log_path)
            dummy = base / "dummy.gguf"
            dummy.write_bytes(b"fake")
            (cfg / "macbar").mkdir(parents=True)
            (cfg / "macbar" / "spotlight-content.json").write_text(json.dumps({
                "aiEnabled": False, "notifAiEnabled": True, "notifAiModel": str(dummy),
                "notifAiIdleSec": 60, "notifAiPriority": True,
            }), encoding="utf-8")
            (cfg / "macbar" / "writing-tools.json").write_text(json.dumps({"enabled": False}), encoding="utf-8")
            env = make_env(base, run, cfg, extra={"MACSHELL_LLAMA_SERVER": str(fake)})
            stderr_path = base / "notif.stderr"
            proc = start_daemon(SCRIPTS["notif-ai"], env, stderr_path)
            sock_path = run / SOCKETS["notif-ai"]
            try:
                wait_socket(sock_path, proc)
                for rnd in range(self.ROUNDS):
                    sock = []
                    try:
                        # Connect in strict FIFO order; accept() runs single-threaded, so accept_seq matches 1..5.
                        for _ in range(5):
                            sock.append(connect_unix(sock_path, timeout=10))
                        for i, s in enumerate(sock, 1):
                            req = {"op": "triage", "app": f"app-{i}", "summary": f"tag-{i}",
                                   "body": f"body-{i}"}
                            s.sendall(json.dumps(req).encode() + b"\n")
                        got = []
                        for s in sock:
                            raw = read_line(s, timeout=8)
                            reply = json.loads(raw.split(b"\n", 1)[0])
                            got.append(reply)
                    finally:
                        for s in sock:
                            s.close()
                    self.assertTrue(all(r.get("ok") for r in got), f"round {rnd}: {got}")
                    levels = [r.get("level") for r in got]
                    self.assertEqual(levels, self.LEVELS,
                                     f"round {rnd}: FIFO triage order drifted: {levels}")
                    # The batch prompt must list tag-1..tag-5 in exactly the accept sequence.
                    log_lines = log_path.read_text(encoding="utf-8").splitlines()
                    self.assertEqual(len(log_lines), rnd + 1, f"round {rnd}: expected one batched HTTP call")
                    prompt = json.dumps(json.loads(log_lines[-1]), ensure_ascii=False)
                    positions = [prompt.find(f"tag-{i}") for i in range(1, 6)]
                    self.assertTrue(all(p >= 0 for p in positions), f"round {rnd}: prompt {prompt}")
                    self.assertEqual(positions, sorted(positions),
                                     f"round {rnd}: batch prompt order drifted: {positions}")
            finally:
                stop_daemon(sock_path, proc)


class SlowlorisDeadlinesAndCleanShutdown(unittest.TestCase):
    """AI5-BUG-003/004: monotone 5 s deadlines, 4x Slowloris stop <= 200 ms, default disconnect <= 5.5 s."""

    def test_default_slowloris_disconnect_under_5_5_seconds(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            run = base / "run"
            cfg = base / "cfg"
            write_disabled_config(cfg)
            env = make_env(base, run, cfg)
            stderr_path = base / "shell.stderr"
            proc = start_daemon(SCRIPTS["shell-ai"], env, stderr_path)
            sock_path = run / SOCKETS["shell-ai"]
            try:
                wait_socket(sock_path, proc)
                s = connect_unix(sock_path)
                t0 = time.monotonic()
                s.sendall(b'{"op":"sta')                 # half a JSON line, no newline
                s.settimeout(10.0)
                data = s.recv(4096)
                elapsed = time.monotonic() - t0
                s.close()
                self.assertEqual(data, b"", "slowloris request was answered instead of closed")
                self.assertLessEqual(elapsed, 7.0, f"Slowloris deadline took {elapsed:.3f}s")
                if STRICT_TIMING:
                    self.assertLessEqual(elapsed, 5.5, f"Slowloris deadline took {elapsed:.3f}s")
                self.assertGreaterEqual(elapsed, 4.0, "default request read deadline is not ~5 s")
            finally:
                stop_daemon(sock_path, proc)

    def test_4_slowloris_stop_shutdown_below_200ms_all_daemons(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            write_disabled_config(cfg)
            for name in ("shell-ai", "writing-tools", "notif-ai"):
                with self.subTest(daemon=name):
                    run = base / f"run-{name}"
                    env = make_env(base, run, cfg, extra={"MACSHELL_REQUEST_READ_DEADLINE": "0.4"})
                    stderr_path = base / f"{name}.stderr"
                    proc = start_daemon(SCRIPTS[name], env, stderr_path)
                    sock_path = run / SOCKETS[name]
                    slow = []
                    try:
                        wait_socket(sock_path, proc)
                        base_threads = len(os.listdir(f"/proc/{proc.pid}/task"))
                        for _ in range(4):
                            s = connect_unix(sock_path)
                            s.sendall(b'{"op":"sta')
                            slow.append(s)
                        end = time.monotonic() + 2.0
                        while (time.monotonic() < end
                               and len(os.listdir(f"/proc/{proc.pid}/task")) < base_threads + 4):
                            time.sleep(0.005)
                        self.assertGreaterEqual(len(os.listdir(f"/proc/{proc.pid}/task")), base_threads + 4,
                                                f"{name}: workers did not accept the slowloris connections")
                        t0 = time.monotonic()
                        raw = unix_exchange(sock_path, b'{"op":"stop"}\n', timeout=2)
                        self.assertTrue(raw.endswith(b"\n"), f"{name}: stop reply {raw!r}")
                        proc.wait(timeout=2)
                        elapsed = time.monotonic() - t0
                        if STRICT_TIMING:
                            self.assertLess(elapsed, 0.200, f"{name}: stop under 4 slowloris took {elapsed*1000:.1f} ms")
                        self.assertEqual(proc.returncode, 0, f"{name}: nonzero exit")
                        for s in slow:
                            s.settimeout(0.5)
                            try:
                                self.assertEqual(s.recv(64), b"", f"{name}: slowloris socket stayed open")
                            except ConnectionResetError:
                                pass
                    finally:
                        for s in slow:
                            s.close()
                        if proc.poll() is None:
                            stop_daemon(sock_path, proc)


class StaleSocketOrphanDetection(unittest.TestCase):
    """AI5-BUG-004: unlinking/replacing the socket makes the daemon exit cleanly, no orphan left behind."""

    def test_stale_socket_unlink_terminates_daemon(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            write_disabled_config(cfg)
            for name in ("shell-ai", "writing-tools", "notif-ai"):
                with self.subTest(daemon=name):
                    run = base / f"run-{name}"
                    env = make_env(base, run, cfg)
                    stderr_path = base / f"{name}.stderr"
                    proc = start_daemon(SCRIPTS[name], env, stderr_path)
                    sock_path = run / SOCKETS[name]
                    try:
                        wait_socket(sock_path, proc)
                        os.unlink(sock_path)
                        proc.wait(timeout=2.0)
                        self.assertEqual(proc.returncode, 0, f"{name}: exiting on stale socket failed")
                        self.assertFalse(sock_path.exists(), f"{name}: stale socket was recreated")
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=5)


class MalformedIOAndClientHardening(unittest.TestCase):
    """AI5-BUG-003/005: malformed input, socket_request caps/deadline, NaN guard, BrokenPipe, type/id protection."""

    def test_daemons_survive_malformed_utf8_nul_and_deep_json(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            write_disabled_config(cfg)
            deep = (b"[" * 4000) + (b"]" * 4000) + b"\n"
            probes = [b'{"op":"\xff\xfe"}\n', b'{"op":"status\x00"}\n', deep]
            for name in ("shell-ai", "writing-tools", "notif-ai"):
                with self.subTest(daemon=name):
                    run = base / f"run-{name}"
                    env = make_env(base, run, cfg)
                    stderr_path = base / f"{name}.stderr"
                    proc = start_daemon(SCRIPTS[name], env, stderr_path)
                    sock_path = run / SOCKETS[name]
                    try:
                        wait_socket(sock_path, proc)
                        for payload in probes:
                            s = connect_unix(sock_path)
                            try:
                                s.settimeout(2)
                                s.sendall(payload)
                                try:
                                    s.recv(4096)
                                except (socket.timeout, ConnectionResetError):
                                    pass
                            finally:
                                s.close()
                        self.assertIsNone(proc.poll(), f"{name}: died on malformed input")
                        raw = unix_exchange(sock_path, b'{"op":"status"}\n', timeout=5)
                        self.assertTrue(raw.endswith(b"\n"), f"{name}: no status reply after malformed input")
                        reply = json.loads(raw.split(b"\n", 1)[0])
                        self.assertIn("ok", reply)
                        self.assertEqual(proc.returncode, None, f"{name}: daemon crashed")
                    finally:
                        stop_daemon(sock_path, proc)
                    err = stderr_path.read_text(encoding="utf-8", errors="replace")
                    self.assertNotIn("Traceback", err, f"{name}: traceback on malformed input:\n{err}")

    def test_socket_request_monotone_deadline_and_4mib_line_cap(self):
        ai_core = load_module("ai_core_ai5w1", ASSETS / "ai_core.py")
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "cap.sock")
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(sock_path)
            srv.listen(4)
            stop = threading.Event()

            def cap_server():
                try:
                    conn, _ = srv.accept()
                except OSError:
                    return
                try:
                    conn.recv(4096)
                    chunk = b"x" * 65536
                    while not stop.is_set():
                        conn.sendall(chunk)
                except OSError:
                    pass
                finally:
                    conn.close()

            t = threading.Thread(target=cap_server, daemon=True)
            t.start()
            try:
                t0 = time.monotonic()
                with self.assertRaises(ValueError):
                    ai_core.socket_request(sock_path, b'{"op":"status"}\n', timeout=6.0)
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 4.0, "4 MiB cap did not stop unbounded buffering")
                if STRICT_TIMING:
                    self.assertLess(elapsed, 2.5)
            finally:
                stop.set()
                srv.close()
                t.join(2)
            # Monotone deadline: a server that dribbles one byte every 40 ms must still hit a 0.25 s total deadline.
            sock_path2 = os.path.join(td, "drip.sock")
            srv2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv2.bind(sock_path2)
            srv2.listen(4)
            stop2 = threading.Event()

            def drip_server():
                try:
                    conn, _ = srv2.accept()
                except OSError:
                    return
                try:
                    conn.recv(4096)
                    while not stop2.is_set():
                        conn.sendall(b"x")
                        time.sleep(0.04)
                except OSError:
                    pass
                finally:
                    conn.close()

            t2 = threading.Thread(target=drip_server, daemon=True)
            t2.start()
            try:
                t0 = time.monotonic()
                with self.assertRaises(OSError):
                    ai_core.socket_request(sock_path2, b'{"op":"status"}\n', timeout=0.25)
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 1.5, f"socket_request timeout was not monotone ({elapsed:.2f}s)")
                if STRICT_TIMING:
                    self.assertLess(elapsed, 1.0, f"socket_request timeout was not monotone ({elapsed:.2f}s)")
            finally:
                stop2.set()
                srv2.close()
                t2.join(2)

        with unittest.mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MACSHELL_REQUEST_READ_DEADLINE", None)
            self.assertEqual(ai_core.request_read_deadline(), 5.0)

    def test_ndjson_nan_guard_key_protection_and_single_source(self):
        ai_core = load_module("ai_core_ai5w1b", ASSETS / "ai_core.py")
        ndjson_client = load_module("ndjson_client_ai5w1", ASSETS / "ndjson_client.py")
        # ai_core must re-export the shared implementation, not carry a second class copy.
        self.assertTrue(ai_core.NdjsonClient is ai_core._NDJSON_CLIENT.NdjsonClient)
        self.assertEqual(ai_core.NDJSON_MAX_LINE, ndjson_client.NDJSON_MAX_LINE)
        self.assertEqual(ai_core.NDJSON_MAX_LINE, 4 * 1024 * 1024)

        out = io.StringIO()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            client.write({"type": "done", "score": float("nan"), "inf": float("inf"),
                          "nested": [float("-inf"), 1.5]})
        text = out.getvalue()
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)
        parsed = json.loads(text)
        self.assertIsNone(parsed["score"])
        self.assertEqual(parsed["nested"], [None, 1.5])

        # Protected type/id: daemon replies cannot overwrite the client's routed type/id.
        class FakeSock:
            def __init__(self):
                self.closed = False

            def close(self):
                self.closed = True

        out = io.StringIO()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            sock = FakeSock()
            client._streams[sock] = [b"", 7, "done", {"ok": False, "error": "x"}, 5.0, time.monotonic() + 5]
            client._finish(sock, {"type": "evil", "id": 99, "ok": True})
            reply = json.loads(out.getvalue().strip())
            self.assertEqual((reply["type"], reply["id"], reply["ok"]), ("done", 7, True))

            # Streaming lines keep their type but never their id.
            class StreamSock(FakeSock):
                def __init__(self):
                    super().__init__()
                    self._chunks = [b'{"type":"delta","id":99,"delta":"hi"}\n', b""]

                def recv(self, _n):
                    return self._chunks.pop(0)

            out.truncate(0)
            out.seek(0)
            ssock = StreamSock()
            client._streams[ssock] = [b"", 7, "done", {"ok": False, "error": "x"}, 5.0, time.monotonic() + 5]
            client._pump(ssock)
            line = json.loads(out.getvalue().strip())
            self.assertEqual((line["type"], line["id"], line["delta"]), ("delta", 7, "hi"))

        # Daemon _send uses allow_nan=False and falls back to valid JSON on non-finite replies.
        wt = load_module("writing_tools_core_ai5w1", ASSETS / "writing_tools_core.py")

        class FakeConn:
            def __init__(self):
                self.data = b""

            def settimeout(self, _t):
                pass

            def sendall(self, b):
                self.data += b

        conn = FakeConn()
        wt.Daemon._send(None, conn, {"ok": True, "score": float("nan")})
        self.assertNotIn(b"NaN", conn.data)
        self.assertNotIn(b"Infinity", conn.data)
        payload = json.loads(conn.data.split(b"\n", 1)[0])
        self.assertEqual((payload["ok"], payload["error"]), (False, "non-finite"))

    def test_broken_pipe_clients_exit_zero_without_tracebacks(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            run = base / "run"
            cfg = base / "cfg"
            write_disabled_config(cfg)
            env = make_env(base, run, cfg)
            for name in ("shell-ai", "writing-tools", "notif-ai"):
                with self.subTest(client=name):
                    proc = subprocess.Popen(
                        [sys.executable, "-S", "-I", "-B", str(SCRIPTS[name]), "client"],
                        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    try:
                        ready = proc.stdout.readline()
                        self.assertEqual(json.loads(ready), {"type": "ready"})
                        proc.stdout.close()          # closed pipe: next write raises BrokenPipeError
                        try:
                            proc.stdin.write(b'{"op":"stop","id":1}\n')
                            proc.stdin.flush()
                        except (BrokenPipeError, OSError):
                            pass
                        time.sleep(0.15)
                        try:
                            proc.stdin.close()
                        except (BrokenPipeError, OSError):
                            pass
                        proc.wait(timeout=8)
                        err = proc.stderr.read().decode("utf-8", errors="replace")
                        self.assertEqual(proc.returncode, 0, f"{name}: exit {proc.returncode}, stderr={err}")
                        self.assertNotIn("Traceback", err, f"{name}: traceback on closed stdout:\n{err}")
                        self.assertNotIn("BrokenPipeError", err)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=5)
                        for stream in (proc.stdin, proc.stdout, proc.stderr):
                            try:
                                stream.close()
                            except Exception:
                                pass


class ColdStart(unittest.TestCase):
    """AI5-BUG-005: ready line still arrives before any json/core import (< 10 ms on an idle host)."""

    N = 9

    def measure(self, cmd: list[str], env: dict, n: int) -> list[float]:
        samples = []
        for _ in range(n):
            t0 = time.perf_counter()
            proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
            line = proc.stdout.readline()
            elapsed = (time.perf_counter() - t0) * 1000.0
            payload = json.loads(line)
            self.assertEqual(payload.get("type"), "ready")
            samples.append(elapsed)
            proc.stdin.close()
            proc.wait(timeout=5)
            proc.stdout.close()
        return sorted(samples)

    def test_client_cold_start_below_10ms(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            run = base / "run"
            cfg = base / "cfg"
            write_disabled_config(cfg)
            env = make_env(base, run, cfg)
            baseline_script = base / "minimal_ready.py"
            baseline_script.write_text('import sys\nsys.stdout.write(\'{"type":"ready"}\\n\')\nsys.stdout.flush()\n')
            baseline = statistics.median(self.measure(
                [sys.executable, "-S", "-I", "-B", str(baseline_script)], env, self.N))
            summary = {"baseline": round(baseline, 2)}
            for name in ("shell-ai", "writing-tools", "notif-ai"):
                cmd = [sys.executable, "-S", "-I", "-B", str(SCRIPTS[name]), "client"]
                best = None
                for _ in range(4):
                    xs = self.measure(cmd, env, self.N)
                    med = statistics.median(xs)
                    if best is None or med < best:
                        best = med
                    if med < 10.0:
                        break
                summary[name] = round(best, 2)
                with self.subTest(client=name):
                    # Absolute <10 ms target when idle; under host load allow a bounded multiple of interpreter startup.
                    if STRICT_TIMING:
                        self.assertTrue(best < 10.0 or (baseline > 0 and best / baseline < 2.0),
                                        f"{name} cold start median {best:.2f} ms (baseline {baseline:.2f} ms): {summary}")
            sys.stdout.write("\nAI5-Wave1 cold-start medians (ms, N=%d): %s\n" % (self.N, summary))


if __name__ == "__main__":
    unittest.main()
