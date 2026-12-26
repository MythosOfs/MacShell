"""Item 546 wave 11: the Python AI daemons. One regression test per bug, plus the perf invariants.

Everything runs against local fakes: an SSE server on 127.0.0.1:0, fake llama-servers, fake unix-socket daemons and
private HOME / XDG dirs in a temp dir. Nothing talks to a live session, a real model or a real daemon socket.
"""
import contextlib
import importlib.util
import json
import os
import pathlib
import queue
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ASSETS / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


host = load("shell_ai_w11", "shell-ai.py")
core = host._core()                     # shell_ai_core bound to its host, as the daemon runs it
writing = load("writing_tools_w11", "writing-tools.py")
notif = load("notif_ai_w11", "notif-ai.py")
lt = load("live_transcribe_w11", "live-transcribe.py")
sem = load("semantic_search_w11", "semantic-search.py")
gate = load("screenshot_index_check_w11", "screenshot-index-check.py")


# ── fake SSE server: chunked text/event-stream, the first token after `delay` seconds ────────────────────────────

class SSEHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    delay = 1.6

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self.wfile.flush()
        try:
            time.sleep(self.server.delay)
            for part in ("Hal", "lo"):
                line = ("data: " + json.dumps({"choices": [{"delta": {"content": part}}]}) + "\n\n").encode()
                self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
                self.wfile.flush()
            line = b"data: [DONE]\n\n"
            self.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(line), line))
            self.wfile.flush()
        except OSError:
            pass


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


@contextlib.contextmanager
def sse_server(delay):
    srv = QuietServer(("127.0.0.1", 0), SSEHandler)
    srv.delay = delay
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()


class SSEFirstTokenTimeout(unittest.TestCase):
    """BUG-102 (shell_ai_core) / BUG-103 (writing-tools): a socket timeout per read marked the response unreadable,
    so a first token later than the slice ("cannot read from timed out object") failed every slow prefill."""

    def test_slow_first_token_returns_the_full_text_in_both_modules(self):
        with sse_server(1.6) as port, ThreadPoolExecutor(2) as pool:
            f_core = pool.submit(core.http_chat_stream, "127.0.0.1", port, {"messages": []}, "", 10.0, None)
            f_writ = pool.submit(writing.http_chat_stream, "127.0.0.1", port, {"messages": []}, "", 10.0, None)
            status, data = f_core.result()
            self.assertEqual(status, 200)
            self.assertEqual(data["choices"][0]["message"]["content"], "Hallo")
            self.assertEqual(f_writ.result(), (200, "Hallo"))

    def test_cancel_while_waiting_for_the_first_token_returns_at_once(self):
        def run_one(fn):
            with sse_server(5.0) as port:
                cancel = threading.Event()
                threading.Timer(0.25, cancel.set).start()
                t0 = time.monotonic()
                status = fn("127.0.0.1", port, {"messages": []}, "", 30.0, None, cancel=cancel)[0]
                return status, time.monotonic() - t0

        pairs = (("shell_ai_core", core.http_chat_stream), ("writing-tools", writing.http_chat_stream))
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda p: (p[0], *run_one(p[1])), pairs))
        for name, status, took in results:
            with self.subTest(name):
                self.assertEqual(status, 499)
                self.assertLess(took, 4.0, "cancel must not wait for the slow first token")
                if STRICT_TIMING:
                    self.assertLess(took, 1.3)

    def test_deadline_still_ends_a_silent_stream(self):
        def run_one(fn):
            with sse_server(5.0) as port:
                t0 = time.monotonic()
                status = fn("127.0.0.1", port, {"messages": []}, "", 0.5, None)[0]
                return status, time.monotonic() - t0

        pairs = (("shell_ai_core", core.http_chat_stream), ("writing-tools", writing.http_chat_stream))
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda p: (p[0], *run_one(p[1])), pairs))
        for name, status, took in results:
            with self.subTest(name):
                self.assertEqual(status, 408)
                self.assertLess(took, 4.0, "deadline must end the silent stream before it finishes")
                if STRICT_TIMING:
                    self.assertLess(took, 1.5)


# ── shell_ai_core daemon paths ────────────────────────────────────────────────────────────────────────────────

class _Alive:
    """A stand-in llama-server process that is still running."""
    pid = 999999

    def poll(self):
        return None


def bare_daemon():
    d = core.Daemon.__new__(core.Daemon)
    core.LlamaSlot.__init__(d)
    d.router = core.LlamaSlot()
    d.vproc, d.vmodel, d.vmmproj, d.vport, d.vkey, d._vverified = None, "", "", 0, "", False
    return d


class RouterTimeoutUnloads(unittest.TestCase):
    """BUG-114: a router that never answers stayed "verified", so every later question waited ASK_TIMEOUT again."""

    def test_hung_router_is_dropped_and_the_next_ask_cold_starts(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)                                   # accepts, never answers
        try:
            d = bare_daemon()
            d.router.proc, d.router.model, d.router._verified = _Alive(), "tiny.gguf", True
            with unittest.mock.patch.object(core, "ASK_TIMEOUT", 0.4), \
                    unittest.mock.patch.object(core._core, "terminate_group"):
                out = d._answer_tiny("hallo", "127.0.0.1", srv.getsockname()[1], "k")
            self.assertEqual(out["error"], "request")
            self.assertIsNone(d.router.proc)
            self.assertFalse(d.router._verified)
            self.assertEqual(d.router.model, "")        # ensure_llama starts a fresh router next time
        finally:
            srv.close()


class SelectionAndScreenCancel(unittest.TestCase):
    """BUG-115: answer_selection / answer_screen ignored cancel and held the generation worker until the reply."""

    def run_cancelled(self, call):
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        t0 = time.monotonic()
        out = call(cancel)
        return out, time.monotonic() - t0

    def test_selection_question_stops_on_cancel(self):
        with sse_server(5.0) as port:
            d = bare_daemon()
            d._prepare_backend = lambda force_chat=False: (None, ("127.0.0.1", port, ""))
            out, took = self.run_cancelled(lambda c: d.answer_selection("Was?", "Text", {}, cancel=c))
        self.assertEqual(out["error"], "cancelled")
        self.assertLess(took, 4.0, "selection cancel must not wait for the slow stream")
        if STRICT_TIMING:
            self.assertLess(took, 1.3)

    def test_screen_question_stops_on_cancel(self):
        with sse_server(5.0) as port:
            d = bare_daemon()
            cfg = {"aiVisionEnabled": True, "aiVisionEndpoint": f"http://127.0.0.1:{port}"}
            with unittest.mock.patch.object(host, "load_config", return_value=cfg), \
                    unittest.mock.patch.object(core, "capture_screen_b64", return_value=("aGk=", {}, "")):
                out, took = self.run_cancelled(lambda c: d.answer_screen("Was?", cancel=c))
        self.assertEqual(out["error"], "cancelled")
        self.assertLess(took, 4.0, "screen cancel must not wait for the slow stream")
        if STRICT_TIMING:
            self.assertLess(took, 1.3)

    def test_streamed_selection_answer_still_arrives(self):
        with sse_server(0.2) as port:
            d = bare_daemon()
            d._prepare_backend = lambda force_chat=False: (None, ("127.0.0.1", port, ""))
            deltas = []
            out = d.answer_selection("Was?", "Text", {}, on_delta=deltas.append, cancel=threading.Event())
        self.assertTrue(out["ok"])
        self.assertEqual(out["answer"], "Hallo")


FAKE_LLAMA = r'''
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
time.sleep(float(os.environ.get("FAKE_LOAD_SEC", "0")))
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = b'{"status":"ok"}'
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
srv = ThreadingHTTPServer(("127.0.0.1", port), H)
with open(os.environ["FAKE_READY"], "w") as f:
    f.write(repr(time.time()))
srv.serve_forever()
'''


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.t = pathlib.Path(self.tmp.name)
        (t / "run").mkdir(mode=0o700)
        (t / "cfg" / "macbar").mkdir(parents=True)
        llama = t / "llama-server"
        llama.write_text("#!" + sys.executable + " -I\n" + FAKE_LLAMA, encoding="utf-8")
        llama.chmod(0o755)
        self.model = t / "model.gguf"
        self.model.write_bytes(b"GGUF" * 8)
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(t), "XDG_RUNTIME_DIR": str(t / "run"),
                    "XDG_CONFIG_HOME": str(t / "cfg"), "XDG_CACHE_HOME": str(t / "cache"),
                    "MACSHELL_MODELS_DIR": str(t / "models"), "MACSHELL_LLAMA_SERVER": str(llama),
                    "FAKE_READY": str(t / "ready"), "FAKE_LOAD_SEC": "0.3"}

    def wait_path(self, path, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if path.exists():
                return True
            time.sleep(0.02)
        return False


class ModelStartProbe(Sandbox):
    """PERF-111: the start loop parsed /proc/net/tcp{,6} every 20 ms for the whole model load."""

    def test_ownership_is_parsed_once_and_ready_is_seen_quickly(self):
        calls = []
        real = core._core.listening_inodes

        def counting(port, host=None):
            calls.append(port)
            return real(port, host=host)

        slot = core.LlamaSlot()
        with unittest.mock.patch.dict(os.environ, self.env), \
                unittest.mock.patch.object(core._core, "listening_inodes", counting):
            try:
                err = slot.ensure_llama(str(self.model), tiny=True)
                done = time.time()
            finally:
                slot.stop_llama()
        self.assertEqual(err, "")
        self.assertLessEqual(len(calls), 2)          # was ~2 per 20 ms poll: ~60 for this 0.6 s load
        ready = float((self.t / "ready").read_text())
        if STRICT_TIMING:
            self.assertLess(done - ready, 0.25)          # poll is still 20 ms; the margin is for a loaded CI box

    def test_a_foreign_listener_is_still_refused_before_the_key_is_sent(self):
        slot = core.LlamaSlot()
        with unittest.mock.patch.dict(os.environ, self.env), \
                unittest.mock.patch.object(core, "_port_owned_by_process_group", return_value=False), \
                unittest.mock.patch.object(core, "http_json", side_effect=AssertionError("key sent")):
            try:
                err = slot.ensure_llama(str(self.model), tiny=True)
            finally:
                slot.stop_llama()
        self.assertIn("taken by another process", err)


def ctxt_switches(pid):
    total = 0
    for task in pathlib.Path(f"/proc/{pid}/task").iterdir():
        try:
            for line in (task / "status").read_text().splitlines():
                if line.startswith(("voluntary_ctxt_switches", "nonvoluntary_ctxt_switches")):
                    total += int(line.split()[1])
        except OSError:
            pass
    return total


class ShellAiIdleWakeups(Sandbox):
    """PERF-110: accept() with a 0.5 s timeout woke the idle daemon twice a second for its whole life."""

    def test_idle_daemon_sleeps_and_stop_is_immediate(self):
        env = dict(self.env, MACSHELL_SHELL_AI_IDLE="60")
        p = subprocess.Popen([sys.executable, "-I", "-B", str(ASSETS / "shell-ai.py"), "serve"], env=env)
        try:
            sock = self.t / "run" / "macshell-shell-ai.sock"
            self.assertTrue(self.wait_path(sock, 10))
            time.sleep(0.5)                              # start-up settles
            before = ctxt_switches(p.pid)
            time.sleep(2.0)
            woke = ctxt_switches(p.pid) - before
            self.assertLessEqual(woke, 1, "the idle daemon still wakes up")
            t0 = time.monotonic()
            s = socket.socket(socket.AF_UNIX)
            s.settimeout(5)
            s.connect(str(sock))
            s.sendall(b'{"op":"stop"}\n')
            self.assertTrue(json.loads(s.recv(4096))["ok"])
            s.close()
            p.wait(timeout=5)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 4.0, "stop must not wait for the idle timeout")
            if STRICT_TIMING:
                self.assertLess(elapsed, 1.0)
        finally:
            p.kill()
            p.wait()

    def test_idle_timeout_still_ends_the_daemon(self):
        env = dict(self.env, MACSHELL_SHELL_AI_IDLE="0.8")
        p = subprocess.Popen([sys.executable, "-I", "-B", str(ASSETS / "shell-ai.py"), "serve"], env=env)
        try:
            self.assertEqual(p.wait(timeout=10), 0)
            self.assertFalse((self.t / "run" / "macshell-shell-ai.sock").exists())
        finally:
            p.kill()
            p.wait()


# ── notif-ai ──────────────────────────────────────────────────────────────────────────────────────────────────

NOTIF_DAEMON = r'''
import importlib.util, os, sys, time
os.umask(0o022)
spec = importlib.util.spec_from_file_location("notif", sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.config = lambda: {"notifAiEnabled": True, "notifAiIdleSec": 30, "notifAiModel": ""}
def slow_chat(self, messages, max_tokens):
    entered = os.environ.get("NOTIF_ENTERED")
    release = os.environ.get("NOTIF_RELEASE")
    if entered:
        open(entered, "w").close()
    deadline = time.monotonic() + 5.0
    while release and not os.path.exists(release) and time.monotonic() < deadline:
        time.sleep(0.02)
    return "Kurz"
m.NotifDaemon._chat = slow_chat
real_chmod = os.chmod
os.chmod = lambda path, mode, *a, **k: None if str(path).endswith(".sock") else real_chmod(path, mode, *a, **k)
sys.exit(m.NotifDaemon().serve())
'''

# A fake llama-server with a chat endpoint that logs its start and every SIGTERM it gets.
FAKE_CHAT_LLAMA = r'''
import json, os, signal, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
log = os.environ["FAKE_LLAMA_LOG"]
def note(what):
    with open(log, "a") as f:
        f.write(f"{what} {os.getpid()} {time.time()!r}\n")
def on_term(*_):
    note("TERM")
    os._exit(0)
signal.signal(signal.SIGTERM, on_term)
note("START")
port = int(sys.argv[sys.argv.index("--port") + 1])
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self.reply({"status": "ok"})
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        time.sleep(0.03)
        self.reply({"choices": [{"message": {"content": "Kurz"}}]})
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''


class NotifAi(Sandbox):
    def ask(self, sock, req, timeout=10):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(timeout)
        s.connect(str(sock))
        s.sendall(json.dumps(req).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        s.close()
        return json.loads(buf or b"null")

    def test_socket_is_private_from_bind_and_status_answers_during_a_model_call(self):
        """BUG-045: bind() then chmod() left the socket world-connectable in between (here chmod is a no-op).
        BUG-112: one connection at a time, so a status or stop waited behind a running model call."""
        script = self.t / "notif-daemon.py"
        script.write_text(NOTIF_DAEMON, encoding="utf-8")
        entered = self.t / "slow-entered"
        release = self.t / "slow-release"
        env = dict(self.env, NOTIF_ENTERED=str(entered), NOTIF_RELEASE=str(release))
        p = subprocess.Popen([sys.executable, "-I", "-B", str(script), str(ASSETS / "notif-ai.py")], env=env)
        try:
            sock = self.t / "run" / notif.SOCK_NAME
            self.assertTrue(self.wait_path(sock, 10))
            self.assertEqual(os.stat(sock).st_mode & 0o777, 0o600)
            slow = threading.Thread(target=self.ask, args=(sock, {"op": "summary", "app": "a",
                                                                  "items": [{"summary": "x"}]}))
            slow.start()
            self.assertTrue(self.wait_path(entered, 5))
            t0 = time.monotonic()
            self.assertTrue(self.ask(sock, {"op": "status"}, timeout=5)["ok"])
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 4.0, "status must answer while a model call runs")
            if STRICT_TIMING:
                self.assertLess(elapsed, 1.0)
            release.write_text("go", encoding="utf-8")
            slow.join(10)
            self.assertEqual(self.ask(sock, {"op": "stop"})["stopped"], True)
            self.assertEqual(p.wait(timeout=5), 0)
        finally:
            p.kill()
            p.wait()

    def test_client_answers_a_second_request_while_the_first_one_runs(self):
        """BUG-112: the client loop awaited each daemon answer inline, so request 2 queued behind request 1."""
        sock = self.t / "run" / notif.SOCK_NAME
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(str(sock))
        srv.listen(8)
        slow_entered = threading.Event()
        release_slow = threading.Event()

        def serve_one(conn):
            with conn:
                req = json.loads(conn.makefile("rb").readline())
                if req.get("app") == "slow":
                    slow_entered.set()
                    release_slow.wait(3.0)
                conn.sendall(json.dumps({"ok": True, "text": req.get("app")}).encode() + b"\n")

        def accept_loop():
            while True:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    return
                threading.Thread(target=serve_one, args=(conn,), daemon=True).start()

        threading.Thread(target=accept_loop, daemon=True).start()
        p = subprocess.Popen([sys.executable, "-I", "-B", str(ASSETS / "notif-ai.py"), "client"], env=self.env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        lines = queue.Queue()
        threading.Thread(target=lambda: [lines.put(json.loads(l)) for l in p.stdout], daemon=True).start()
        try:
            self.assertEqual(lines.get(timeout=10)["type"], "ready")
            p.stdin.write(json.dumps({"id": 1, "op": "summary", "app": "slow"}) + "\n")
            p.stdin.flush()
            self.assertTrue(slow_entered.wait(5.0))
            t0 = time.monotonic()
            p.stdin.write(json.dumps({"id": 2, "op": "summary", "app": "fast"}) + "\n")
            p.stdin.flush()
            first = lines.get(timeout=10)
            self.assertEqual((first["id"], first["text"]), (2, "fast"))
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.5, "second request must not queue behind the first")
            if STRICT_TIMING:
                self.assertLess(elapsed, 1.5)
            release_slow.set()
            second = lines.get(timeout=10)
            self.assertEqual((second["id"], second["type"], second["text"]), (1, "done", "slow"))
        finally:
            release_slow.set()
            p.stdin.close()
            p.wait(timeout=10)
            p.stdout.close()
            srv.close()

    def test_model_survives_its_first_connection_and_a_burst_and_dies_with_the_daemon(self):
        """Wave 11 review: llama-server got PR_SET_PDEATHSIG from a per-connection thread. Linux fires it when that
        thread exits, so the model was SIGTERMed right after the first answer and the next requests hit a dead port."""
        llama = self.t / "llama-chat"
        llama.write_text("#!" + sys.executable + " -I\n" + FAKE_CHAT_LLAMA, encoding="utf-8")
        llama.chmod(0o755)
        log = self.t / "llama.log"
        (self.t / "cfg" / "macbar" / "spotlight-content.json").write_text(
            json.dumps({"notifAiEnabled": True}), encoding="utf-8")
        env = dict(self.env, MACSHELL_LLAMA_SERVER=str(llama), FAKE_LLAMA_LOG=str(log),
                   MACSHELL_NOTIF_AI_MODEL=str(self.model), MACSHELL_NOTIF_AI_IDLE="60")
        events = lambda: [line.split()[0] for line in log.read_text().splitlines()] if log.exists() else []
        req = {"op": "summary", "app": "Mail", "items": [{"summary": "Rechnung", "body": "fällig am Montag"}]}
        p = subprocess.Popen([sys.executable, "-I", "-B", str(ASSETS / "notif-ai.py"), "serve"], env=env)
        try:
            sock = self.t / "run" / notif.SOCK_NAME
            self.assertTrue(self.wait_path(sock, 10))
            self.assertEqual(self.ask(sock, req)["text"], "Kurz")
            time.sleep(0.15)                             # the connection's thread has ended by now
            self.assertEqual(events(), ["START"], "llama-server was killed after the first connection")
            results = []
            burst = [threading.Thread(target=lambda: results.append(self.ask(sock, req))) for _ in range(4)]
            for t in burst:
                t.start()
            for t in burst:
                t.join(15)
            self.assertEqual([r.get("text") for r in results], ["Kurz"] * 4)
            time.sleep(0.15)
            self.assertEqual(events(), ["START"], "llama-server was killed or restarted during the burst")
            self.assertEqual(self.ask(sock, {"op": "stop"})["stopped"], True)
            self.assertEqual(p.wait(timeout=5), 0)
            end = time.monotonic() + 5
            while events() != ["START", "TERM"] and time.monotonic() < end:
                time.sleep(0.02)
            self.assertEqual(events(), ["START", "TERM"])    # the daemon still takes its model with it
        finally:
            p.kill()
            p.wait()
            for line in log.read_text().splitlines() if log.exists() else []:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(int(line.split()[1]), 9)


# ── live-transcribe ───────────────────────────────────────────────────────────────────────────────────────────

class FakeRecorder:
    def __init__(self, source, device="", recorder="auto", monitor=None):
        self.tmpdir = tempfile.mkdtemp(prefix="lt-w11-")
        self.path = os.path.join(self.tmpdir, "recording.wav")
        pathlib.Path(self.path).write_bytes(b"RIFF")
        self.monitor = monitor

    def start(self):
        pass

    def seconds(self):
        return 2

    def stop(self, timeout=10):
        return 0

    def cleanup(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)


AVAILABLE = {"available": True, "bin": "/bin/true", "model": "/tmp/m.gguf", "summaryAvailable": True,
             "summaryBin": "/bin/true", "summaryModel": "/tmp/s.gguf", "nanoModel": ""}


class LiveTranscribe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (unittest.mock.patch.object(lt, "TRANSCRIPT_DIR", pathlib.Path(self.tmp.name)),
                  unittest.mock.patch.object(lt, "availability", return_value=AVAILABLE),
                  unittest.mock.patch.object(lt, "copy_to_clipboard", return_value=True),
                  unittest.mock.patch.object(lt, "paste_text", return_value=True)):
            p.start()
            self.addCleanup(p.stop)

    def test_status_answers_while_a_stop_transcribes(self):
        """BUG-121: the socket loop ran the transcription inside `stop`, so status hung for its whole length."""
        release = threading.Event()

        def slow_transcribe(path, **kw):
            release.wait(10)
            return {"text": "Fertig."}

        with unittest.mock.patch.object(lt, "Recorder", FakeRecorder):
            daemon = lt.Daemon(transcribe=slow_transcribe)
            daemon.start(source="mic")
            t0 = time.monotonic()
            out = lt._handle(daemon, {"cmd": "stop"})
            self.assertEqual(out["state"], "transcribing")
            self.assertEqual(lt._handle(daemon, {"cmd": "status"})["state"], "transcribing")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 5.0, "status must answer while a stop transcribes")
            if STRICT_TIMING:
                self.assertLess(elapsed, 1.0)
            # a summary request meanwhile must not reset the state under the running transcription
            self.assertEqual(lt._handle(daemon, {"cmd": "summary"})["state"], "transcribing")
            release.set()
            end = time.monotonic() + 5
            while daemon.status()["state"] != "idle" and time.monotonic() < end:
                time.sleep(0.02)
        final = daemon.status()
        self.assertEqual((final["state"], final["transcript"]), ("idle", "Fertig."))

    def test_cli_stop_still_prints_the_finished_transcript(self):
        answers = iter([{"ok": True, "state": "transcribing"}, {"ok": True, "state": "idle", "transcript": "T"}])
        with unittest.mock.patch.object(lt, "request", side_effect=lambda *a, **k: next(answers)):
            out = lt._await_idle({"ok": True, "state": "transcribing"})
        self.assertEqual(out["transcript"], "T")

    def test_recorder_stderr_cannot_fill_up_and_block(self):
        """BUG-122: stderr=PIPE was never read; a recorder that logs 64 KiB+ blocked and lost the recording."""
        done = pathlib.Path(self.tmp.name) / "done"
        rec = lt.Recorder("mic", monitor="")
        rec.cmd = [sys.executable, "-I", "-c",
                   "import sys; sys.stderr.write('w' * 102400); sys.stderr.flush(); open(sys.argv[1], 'w').close()",
                   str(done)]
        try:
            rec.start()
            self.assertEqual(rec.proc.wait(timeout=5), 0)
            self.assertTrue(done.exists())
        finally:
            rec.cleanup()

    def test_system_monitor_runs_once_and_outside_the_lock(self):
        """BUG-123: pactl ran under the daemon lock (status blocked up to 10 s), and twice more when it found none."""
        calls = []

        def fake_monitor():
            got = []

            def probe():                                 # another thread, so an RLock held here still blocks it
                ok = daemon.lock.acquire(timeout=0.05)
                if ok:
                    daemon.lock.release()
                got.append(ok)

            t = threading.Thread(target=probe)
            t.start()
            t.join()
            calls.append(got[0])
            return ""

        recorders = []

        class Rec(FakeRecorder):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                recorders.append(self)

        daemon = lt.Daemon()
        with unittest.mock.patch.object(lt, "system_monitor", fake_monitor), \
                unittest.mock.patch.object(lt, "Recorder", Rec):
            status = daemon.start(source="system")
            daemon.cleanup()
        self.assertEqual(calls, [True])                  # called once, and the lock was free meanwhile
        self.assertEqual(recorders, [])                  # item 741 (MS2-6): without a monitor it would record the microphone
        self.assertIn("system sound", status["error"])

    def test_real_recorder_does_not_resolve_a_given_empty_monitor_again(self):
        with unittest.mock.patch.object(lt, "system_monitor", side_effect=AssertionError("resolved twice")):
            rec = lt.Recorder("system", monitor="")
        rec.cleanup()
        self.assertEqual(rec.monitor, "")


# ── screenshot index gate ─────────────────────────────────────────────────────────────────────────────────────

class ScreenshotGateSignature(unittest.TestCase):
    """BUG-120: the gate's signature had st_ctime_ns; tagging a capture (xattrs) bumps ctime only, so every pass
    after a tag looked changed and started the full indexer."""

    def test_metadata_only_change_keeps_the_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp) / "Shots"
            folder.mkdir()
            shot = folder / "a.png"
            shot.write_bytes(b"\x89PNG" + b"0" * 64)
            before = gate.signature(tmp, str(folder))
            time.sleep(0.01)
            try:
                os.setxattr(shot, "user.macshell.window", b"kitty")
            except OSError:
                os.chmod(shot, 0o600)                    # no user xattrs on this fs: chmod bumps ctime the same way
            self.assertEqual(gate.signature(tmp, str(folder)), before)
            shot.write_bytes(b"\x89PNG" + b"1" * 80)     # a real change still counts
            self.assertNotEqual(gate.signature(tmp, str(folder)), before)


# ── ai_runtime ────────────────────────────────────────────────────────────────────────────────────────────────

class AiRuntimeSettingsCache(unittest.TestCase):
    """PERF-112: every flag value re-opened and re-parsed ai-runtime.json (~7 times per flag build)."""

    def test_one_open_per_change_and_same_flags(self):
        rt = load("ai_runtime_w11", "ai_runtime.py")
        with tempfile.TemporaryDirectory() as tmp:
            cfg = pathlib.Path(tmp) / "ai-runtime.json"
            cfg.write_text(json.dumps({"textCtx": 4096, "textThreads": 3}), encoding="utf-8")
            opens = []
            real_open = open

            def counting_open(*a, **k):
                opens.append(a[0])
                return real_open(*a, **k)

            with unittest.mock.patch.dict(os.environ, {"MACSHELL_AI_CONFIG": str(cfg)}):
                for k in [k for k in os.environ if k.startswith("MACSHELL_AI_") and k != "MACSHELL_AI_CONFIG"]:
                    os.environ.pop(k)
                rt.open = counting_open
                try:
                    first = rt.text_server_flags()
                    self.assertEqual(len(opens), 1)
                    self.assertEqual(rt.text_server_flags(), first)
                    self.assertEqual(len(opens), 1)
                    cfg.write_text(json.dumps({"textCtx": 8192, "textThreads": 3, "pad": "xx"}), encoding="utf-8")
                    changed = rt.text_server_flags()
                    self.assertEqual(len(opens), 2)
                finally:
                    del rt.open
            fresh = load("ai_runtime_w11b", "ai_runtime.py")
            with unittest.mock.patch.dict(os.environ, {"MACSHELL_AI_CONFIG": str(cfg)}):
                self.assertEqual(fresh.text_server_flags(), changed)
            self.assertNotEqual(changed, first)


# ── semantic-search ───────────────────────────────────────────────────────────────────────────────────────────

def zipf_corpus(n_docs=300, seed=11):
    rnd = random.Random(seed)
    letters = "abcdefghijklmnopqrstuvwxyzäöüß"
    vocab = list(dict.fromkeys("".join(rnd.choice(letters) for _ in range(rnd.randint(3, 11))) for _ in range(8000)))
    weights = [1 / (r + 1) for r in range(len(vocab))]
    docs = []
    for i in range(n_docs):
        words = rnd.choices(vocab, weights, k=rnd.randint(40, 500))
        docs.append({"id": f"file:/n/{i}", "kind": rnd.choice(["file", "screenshot", "clipboard"]),
                     "title": f"{words[0].title()} {i}.md", "text": " ".join(words)[:4000], "path": f"/n/{i}.md",
                     "mtime": 0.0})
    queries = [" ".join(rnd.choice(vocab[20:2000]) for _ in range(rnd.randint(1, 3))) for _ in range(40)]
    queries += [vocab[0], vocab[1] + " " + vocab[2], "zz", "ok", "über straße", "!!", f"{vocab[5]} {i}", "doc 12",
                " ".join(vocab[:14]), docs[3]["text"][:30], docs[7]["title"].lower()]
    return docs, queries


class SemanticSearchIndex(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = unittest.mock.patch.dict(os.environ, {"XDG_CACHE_HOME": self.tmp.name})
        p.start()
        self.addCleanup(p.stop)

    def test_db_search_returns_the_same_top_k_as_the_snapshot_scan(self):
        """PERF-106: the SQLite FTS5 path must rank exactly like the JSON scan it replaces."""
        docs, queries = zipf_corpus()
        sem.materialize(docs)
        self.assertTrue(sem.search_db_path().is_file())
        self.assertEqual(sem.search_db_path().stat().st_mode & 0o777, 0o600)
        snap = sem.load_snapshot()
        used_db = 0
        for q in queries:
            for limit in (1, 8, 40):
                with self.subTest(q=q, limit=limit):
                    terms = sem._token_re().findall(q.strip().lower())[:12]
                    if terms and sem._db_search(q.strip().lower(), terms, limit) is not None:
                        used_db += 1
                    self.assertEqual(sem.fallback_search(q, limit), sem.fallback_search(q, limit, snapshot=snap))
        self.assertGreater(used_db, 100)

    def test_stale_or_missing_db_falls_back_and_is_rebuilt(self):
        docs, _ = zipf_corpus(40)
        sem.materialize(docs)
        q = docs[0]["text"].split()[0]
        expected = sem.fallback_search(q, 8)
        sem.search_db_path().unlink()
        self.assertEqual(sem.fallback_search(q, 8), expected)       # no db: the JSON scan answers
        sem.materialize(docs)                                       # unchanged snapshot, db missing: rebuilt
        self.assertTrue(sem.search_db_path().is_file())
        docs[0]["text"] = "neuer inhalt"
        sem.materialize(docs)
        self.assertEqual(sem.fallback_search("neuer inhalt", 8)[0]["id"], docs[0]["id"])

    def test_secret_shaped_clipboard_entries_never_reach_the_index(self):
        """BUG-113: cliphist entries went into the plaintext index unfiltered (passwords, tokens, keys)."""
        secrets = ["ghp_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8", "sk-proj-AbCdEf1234567890GhIjKl",
                   "Tr0ub4dor&3xyz", "AKIAIOSFODNN7EXAMPLE", "password: hunter22",
                   "export API_TOKEN=Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MEFCQ0RFRg",
                   "-----BEGIN OPENSSH PRIVATE KEY-----",
                   "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N"]
        keep = ["Einkaufsliste: Milch, Eier, Brot", "https://example.org/docs/page", "Meeting morgen um 10 Uhr",
                "hallo", "/home/user/Documents/notes.md"]
        listing = "\n".join(f"{i}\t{t}" for i, t in enumerate(secrets + keep, 1)) + "\n"
        with unittest.mock.patch.object(sem.shutil, "which", return_value="/usr/bin/cliphist"), \
                unittest.mock.patch.object(sem, "_run_text", return_value=listing):
            clips = sem.clipboard_documents()
        self.assertEqual([d["title"] for d in clips], keep)
        sem.materialize(clips)
        stored = b"".join(p.read_bytes() for p in pathlib.Path(self.tmp.name).rglob("*") if p.is_file())
        for s in secrets:
            self.assertNotIn(s.encode(), stored)
        self.assertIn(b"Einkaufsliste", stored)


if __name__ == "__main__":
    unittest.main()
