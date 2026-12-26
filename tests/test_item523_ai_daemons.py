"""Item 523 regressions for the AI helpers: dead tool paths, the idle-timeout race, and cancel / "newest request
wins" through the persistent clients (a blocking client loop used to queue both behind the running generation)."""
import importlib.util
import json
import os
import pathlib
import queue
import shutil
import socket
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


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ASSETS / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


shell_ai = load("shell_ai_523", "shell-ai.py")
writing = load("writing_tools_523", "writing-tools.py")
ai_core = load("ai_core_523", "ai_core.py")

# Fake llama-server. A prompt containing "slow" streams 100 chunks over 10 s and notes when its reader went away;
# everything else answers at once. Every process start is appended to FAKE_STARTS.
FAKE_LLAMA = r'''
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
key = open(sys.argv[sys.argv.index("--api-key-file") + 1]).read().strip()
open(os.environ["FAKE_STARTS"], "a").write(str(os.getpid()) + "\n")
time.sleep(float(os.environ.get("FAKE_LOAD_SEC", "0")))
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self.reply(200, {"status": "ok"})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer " + key:
            return self.reply(401, {})
        q = body["messages"][-1]["content"]
        if str(body.get("model", "")).endswith("-tiny"):      # the router: an action line, or `chat`
            wire = "set_volume percent=30" if "volume" in q.lower() else "chat"
            return self.reply(200, {"choices": [{"message": {"content": wire}}]})
        if not body.get("stream"):
            return self.reply(200, {"choices": [{"message": {"content": "ok"}}]})
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        slow = "slow" in q
        try:
            for i in range(100 if slow else 2):
                piece = {"choices": [{"delta": {"content": ("s%d " % i) if slow else "fast "}}]}
                self.wfile.write(("data: " + json.dumps(piece) + "\n\n").encode()); self.wfile.flush()
                if slow:
                    time.sleep(0.1)
            self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()
        except OSError:
            open(os.environ["FAKE_ABORTED"], "a").write(q[:20] + "\n")
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''


class Sandbox(unittest.TestCase):
    """Private HOME/runtime dir, a fake llama-server and a persistent client whose lines arrive on a queue."""
    script = None
    idle_var = ""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = pathlib.Path(self.tmp.name)
        (t / "run").mkdir(mode=0o700)
        (t / "cfg" / "macbar").mkdir(parents=True)
        self.model = t / "model.gguf"
        self.model.write_bytes(b"GGUF" * 8)
        llama = t / "llama-server"
        llama.write_text("#!" + sys.executable + " -I\n" + FAKE_LLAMA, encoding="utf-8")
        llama.chmod(0o755)
        self.starts, self.aborted = t / "starts", t / "aborted"
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(t), "XDG_RUNTIME_DIR": str(t / "run"),
                    "XDG_CONFIG_HOME": str(t / "cfg"), "XDG_CACHE_HOME": str(t / "cache"),
                    "MACSHELL_MODELS_DIR": str(t / "models"), "MACSHELL_LLAMA_SERVER": str(llama),
                    self.idle_var: "20", "FAKE_STARTS": str(self.starts), "FAKE_ABORTED": str(self.aborted)}
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            p.stdin.close()
            p.wait(timeout=10)
            p.stdout.close()
        subprocess.run([sys.executable, "-I", str(self.script), "stop"], env=self.env, capture_output=True, timeout=30)
        self.tmp.cleanup()

    def client(self):
        p = subprocess.Popen([sys.executable, "-I", str(self.script), "client"], env=self.env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.procs.append(p)
        lines = queue.Queue()
        threading.Thread(target=lambda: [lines.put(json.loads(l)) for l in p.stdout], daemon=True).start()
        self.assertEqual(lines.get(timeout=10)["type"], "ready")
        return p, lines

    def send(self, p, **req):
        p.stdin.write(json.dumps(req) + "\n")
        p.stdin.flush()

    def wait_for(self, lines, pred, timeout):
        """First line matching pred; every line seen on the way is returned too."""
        seen, end = [], time.monotonic() + timeout
        while True:
            try:
                ev = lines.get(timeout=max(0.01, end - time.monotonic()))
            except queue.Empty:
                self.fail(f"no matching line within {timeout} s; saw {seen}")
            seen.append(ev)
            if pred(ev):
                return ev, seen

    def wait_file(self, path, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if path.exists():
                return True
            time.sleep(0.05)
        return False

    def held_open_request_survives_idle(self, sock_name):
        """A connection accepted before the idle timeout must still be answered after it."""
        self.env[self.idle_var] = "1.0"
        daemon = subprocess.Popen([sys.executable, "-I", str(self.script), "serve"], env=self.env)
        try:
            path = self.t / "run" / sock_name
            self.assertTrue(self.wait_file(path, 10))
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(10)
            s.connect(str(path))
            time.sleep(1.7)                               # the idle timeout passes while the request is open
            s.sendall(b'{"op":"status"}\n')
            self.assertTrue(json.loads(s.recv(65536) or b"null")["ok"])
            s.close()
            daemon.wait(timeout=10)                       # and the daemon still idles out afterwards
        finally:
            daemon.kill()
            daemon.wait()


class ShellAiDeadPaths(unittest.TestCase):
    @unittest.skipUnless(shutil.which("rg"), "ripgrep not installed")
    def test_search_files_tool_finds_a_note(self):
        with tempfile.TemporaryDirectory() as td:
            t = pathlib.Path(td)
            (t / "notes").mkdir()
            (t / "notes" / "garden.md").write_text("Die Quokkazebra-Liste liegt im Schuppen.\n", encoding="utf-8")
            (t / "cfg" / "macbar").mkdir(parents=True)
            (t / "cfg" / "macbar" / "spotlight-content.json").write_text(
                json.dumps({"contentDirs": [str(t / "notes")]}), encoding="utf-8")
            env = {"HOME": td, "XDG_CONFIG_HOME": str(t / "cfg"), "XDG_CACHE_HOME": str(t / "cache")}
            with unittest.mock.patch.dict(os.environ, env):
                d = shell_ai.Daemon.__new__(shell_ai.Daemon)
                out = d.finish({"answer": "", "actions": [{"tool": "search_files", "args": {"query": "Quokkazebra"}}]})
        self.assertEqual(out["files"], [str(t / "notes" / "garden.md")])
        self.assertIn("garden.md", out["answer"])

    def test_llama_prefix_without_gpu_job_on_path(self):
        with tempfile.TemporaryDirectory() as td:
            t = pathlib.Path(td)
            llama = t / "llama-server"
            llama.write_text("#!/bin/sh\n", encoding="utf-8")
            llama.chmod(0o755)
            with unittest.mock.patch.dict(os.environ, {"HOME": td, "PATH": str(t / "empty")}):
                self.assertEqual(shell_ai.resolve_llama_prefix(server_override="", system_llama=str(llama)),
                                 ["llama-server"])
                gj = t / ".local" / "bin" / "gpu-job"
                gj.parent.mkdir(parents=True)
                gj.write_text("#!/bin/sh\n", encoding="utf-8")
                gj.chmod(0o755)
                self.assertEqual(shell_ai.resolve_llama_prefix(server_override="", system_llama=str(llama)),
                                 [str(gj), "--shared", str(llama)])

    def test_screen_questions_get_the_long_timeout_and_only_those(self):
        self.assertEqual(shell_ai.ask_timeout("screen"), shell_ai.START_TIMEOUT + shell_ai.VISION_TIMEOUT + 10)
        for mode in ("", "sel"):
            self.assertEqual(shell_ai.ask_timeout(mode), shell_ai.START_TIMEOUT + shell_ai.ASK_TIMEOUT + 10)


class CancelGate(unittest.TestCase):
    def test_a_cancel_outdates_earlier_tickets_only(self):
        g = ai_core.CancelGate()
        old = g.ticket()
        g.supersede()
        self.assertTrue(g.event.is_set())
        self.assertFalse(g.begin(old), "a request queued before the cancel still ran")
        self.assertTrue(g.event.is_set(), "a refused ticket must not clear the cancel")
        self.assertTrue(g.begin(g.ticket()))
        self.assertFalse(g.event.is_set())

    def test_the_superseding_request_runs_and_the_ones_before_it_do_not(self):
        g = ai_core.CancelGate()
        first, second, third = g.supersede(), g.supersede(), g.supersede()
        self.assertEqual([g.begin(first), g.begin(second), g.begin(third)], [False, False, True])


class ShellAiClient(Sandbox):
    script = ASSETS / "shell-ai.py"
    idle_var = "MACSHELL_SHELL_AI_IDLE"

    def setUp(self):
        super().setUp()
        (self.t / "cfg" / "macbar" / "spotlight-content.json").write_text(
            json.dumps({"aiEnabled": True, "aiModel": str(self.model)}), encoding="utf-8")

    def test_a_newer_question_is_answered_without_waiting_for_the_old_one(self):
        p, lines = self.client()
        self.send(p, op="ask", id=1, q="slow question")
        self.wait_for(lines, lambda e: e.get("id") == 1 and e["type"] == "delta", 30)
        t0 = time.monotonic()
        self.send(p, op="ask", id=2, q="quick question")
        done, seen = self.wait_for(lines, lambda e: e.get("id") == 2 and e["type"] == "done", 15)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 9, "the new question waited for the 10 s answer before it")
        if STRICT_TIMING:
            self.assertLess(elapsed, 6, "the new question waited for the 10 s answer before it")
        self.assertTrue(done["ok"])
        self.assertEqual(done["answer"], "fast fast")
        self.assertFalse([e for e in seen if e.get("id") == 1 and e["type"] == "done"],
                         "the superseded question was still answered")
        self.assertTrue(self.wait_file(self.aborted, 5), "the superseded generation kept running")

    def test_cancel_stops_the_generation(self):
        p, lines = self.client()
        self.send(p, op="ask", id=1, q="slow question")
        self.wait_for(lines, lambda e: e.get("id") == 1 and e["type"] == "delta", 30)
        self.send(p, op="cancel", id=0)
        self.assertTrue(self.wait_file(self.aborted, 5), "cancel did not stop the running generation")
        self.send(p, op="ask", id=3, q="quick question")
        done, _ = self.wait_for(lines, lambda e: e.get("id") == 3 and e["type"] == "done", 10)
        self.assertEqual(done["answer"], "fast fast")

    def test_a_question_during_prewarm_keeps_the_model_loading(self):
        self.env["FAKE_LOAD_SEC"] = "1.0"
        p, lines = self.client()
        self.send(p, op="prewarm", id=0)
        self.send(p, op="ask", id=1, q="quick question")
        self.send(p, op="ask", id=2, q="quick question two")      # supersedes id 1 while the model still loads
        got = {}
        self.wait_for(lines, lambda e: got.setdefault(e["type"], e) and {"prewarm", "done"} <= set(got), 30)
        self.assertTrue(got["prewarm"]["ok"])
        self.assertEqual((got["done"]["id"], got["done"]["answer"]), (2, "fast fast"))
        self.assertEqual(len(self.starts.read_text().split()), 1, "a superseded question restarted the model load")

    def test_request_accepted_before_the_idle_timeout_is_answered(self):
        self.held_open_request_survives_idle("macshell-shell-ai.sock")

    def test_stop_is_not_queued_behind_a_waiting_question(self):
        d = shell_ai.Daemon.__new__(shell_ai.Daemon)
        d._gen_lock, d._gate, d._stopping = threading.Lock(), ai_core.CancelGate(), True
        d.answer = lambda *a, **k: self.fail("a question queued behind stop still ran")
        a, b = socket.socketpair()
        with a, b:
            d._run_generation(a, {"op": "ask", "q": "x"}, "x", 0)
            self.assertEqual(json.loads(b.recv(4096))["error"], "cancelled")


class ShellAiRouterSlot(Sandbox):
    """The tiny router and the chat model each keep their own llama-server."""
    script = ASSETS / "shell-ai.py"
    idle_var = "MACSHELL_SHELL_AI_IDLE"

    def setUp(self):
        super().setUp()
        router = self.t / "models" / "shell-ai-tiny" / "phase2d_orpo-Q4_K_M.gguf"
        router.parent.mkdir(parents=True)
        router.write_bytes(b"GGUF" * 8)
        (self.t / "cfg" / "macbar" / "spotlight-content.json").write_text(
            json.dumps({"aiEnabled": True, "aiModel": str(self.model)}), encoding="utf-8")

    def ask(self, question):
        out = subprocess.run([sys.executable, "-I", str(self.script), "ask", question], env=self.env,
                             capture_output=True, text=True, timeout=60, check=True).stdout
        return json.loads(out)

    def test_routing_a_question_does_not_reload_either_model(self):
        self.assertEqual(self.ask("Was ist ein Thread?")["answer"], "ok")
        self.assertEqual(self.ask("volume 30")["action"], {"tool": "set_volume", "args": {"percent": 30}})
        self.assertEqual(self.ask("Und ein Prozess?")["answer"], "ok")
        self.assertEqual(len(self.starts.read_text().split()), 2,
                         "a model was unloaded and started again between questions")
        self.assertEqual({p.name for p in (self.t / "run").glob("*.key")},
                         {"macshell-shell-ai.key", "macshell-shell-ai-tiny.key"})

    def test_stop_takes_both_servers_and_their_keys(self):
        self.ask("Was ist ein Thread?")
        pids = [int(x) for x in self.starts.read_text().split()]
        self.assertEqual(len(pids), 2)
        subprocess.run([sys.executable, "-I", str(self.script), "stop"], env=self.env, capture_output=True, timeout=30)
        end = time.monotonic() + 15
        while time.monotonic() < end and (any(os.path.exists(f"/proc/{p}") for p in pids)
                                          or list((self.t / "run").glob("*.key"))):
            time.sleep(0.05)
        self.assertFalse([p for p in pids if os.path.exists(f"/proc/{p}")], "a model server survived stop")
        self.assertEqual(list((self.t / "run").glob("*.key")), [])


class WritingToolsClient(Sandbox):
    script = ASSETS / "writing-tools.py"
    idle_var = "MACSHELL_WRITING_IDLE"

    def setUp(self):
        super().setUp()
        (self.t / "cfg" / "macbar" / "writing-tools.json").write_text(json.dumps({"model": str(self.model)}),
                                                                      encoding="utf-8")

    def test_a_new_mode_click_replaces_the_running_rewrite(self):
        p, lines = self.client()
        self.send(p, op="rewrite", id=1, mode="concise", text="slow text")
        self.wait_for(lines, lambda e: e.get("id") == 1 and e["type"] == "delta", 30)
        t0 = time.monotonic()
        self.send(p, op="rewrite", id=2, mode="professional", text="quick text")
        done, seen = self.wait_for(lines, lambda e: e.get("id") == 2 and e["type"] == "done", 15)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 9, "the new mode waited for the 10 s rewrite before it")
        if STRICT_TIMING:
            self.assertLess(elapsed, 6, "the new mode waited for the 10 s rewrite before it")
        self.assertEqual(done["text"], "fast fast")
        self.assertFalse([e for e in seen if e.get("id") == 1 and e["type"] == "done"])
        self.assertTrue(self.wait_file(self.aborted, 5), "the replaced rewrite kept generating")

    def test_closing_the_popover_stops_the_rewrite(self):
        p, lines = self.client()
        self.send(p, op="rewrite", id=1, mode="concise", text="slow text")
        self.wait_for(lines, lambda e: e.get("id") == 1 and e["type"] == "delta", 30)
        self.send(p, op="cancel", id=2)
        self.wait_for(lines, lambda e: e["type"] == "cancel" and e["id"] == 2, 5)
        self.assertTrue(self.wait_file(self.aborted, 5), "cancel did not stop the running rewrite")

    def test_request_accepted_before_the_idle_timeout_is_answered(self):
        self.held_open_request_survives_idle("macshell-writing-tools.sock")


class ClientIdleExit(Sandbox):
    """A persistent client is only a pipe to its daemon: quiet for CLIENT_IDLE it exits (it used to stay resident
    until the shell quit), but never under an answer that is still on its way."""
    script = ASSETS / "writing-tools.py"
    idle_var = "MACSHELL_WRITING_IDLE"

    def setUp(self):
        super().setUp()
        self.env["MACSHELL_CLIENT_IDLE"] = "0.6"
        (self.t / "cfg" / "macbar" / "writing-tools.json").write_text(json.dumps({"model": str(self.model)}),
                                                                      encoding="utf-8")

    def test_every_quiet_client_exits_by_itself(self):
        for name in ("shell-ai.py", "writing-tools.py", "notif-ai.py"):
            p = subprocess.Popen([sys.executable, "-I", str(ASSETS / name), "client"], env=self.env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(json.loads(p.stdout.readline())["type"], "ready")
                self.assertEqual(p.wait(timeout=10), 0, name)
            finally:
                p.kill()
                p.wait()
                p.stdin.close()
                p.stdout.close()

    def test_a_client_with_an_answer_on_its_way_stays(self):
        p, lines = self.client()
        self.send(p, op="rewrite", id=1, mode="concise", text="slow text")
        self.wait_for(lines, lambda e: e.get("id") == 1 and e["type"] == "delta", 30)
        time.sleep(1.5)                                   # well past the idle time, the answer still streams
        self.assertIsNone(p.poll(), "the client left under a streaming answer")
        self.wait_for(lines, lambda e: e.get("id") == 1 and e["type"] == "delta", 5)
        self.send(p, op="cancel", id=2)
        self.assertEqual(p.wait(timeout=10), 0)           # nothing open any more: now it may go


class WritingToolsBearerOrder(unittest.TestCase):
    """The Bearer key and the selected text must never reach a port whose listener is not our llama-server."""

    class _Proc:
        pid = os.getpid()

        def poll(self):
            return None

    def daemon(self):
        d = object.__new__(writing.Daemon)
        d.proc, d.model, d.port, d.key, d._verified, d._stopping = self._Proc(), "model.gguf", 45998, "SECRET", False, False
        return d

    def test_owner_is_checked_before_the_health_request(self):
        d, events = self.daemon(), []
        with unittest.mock.patch.object(writing, "http_json", lambda *a, **k: (events.append("http"), (200, {}))[1]), \
                unittest.mock.patch.object(writing, "_port_owned_by_process_group",
                                           lambda port, pid: (events.append("owner"), True)[1]):
            self.assertEqual(d.ensure_llama("model.gguf"), "")
        self.assertEqual(events, ["owner", "http"])

    def test_a_foreign_listener_never_receives_the_key(self):
        d, events = self.daemon(), []

        class Abort(Exception):
            pass

        def no_port():
            raise Abort

        with unittest.mock.patch.object(writing, "http_json", lambda *a, **k: (events.append("http"), (200, {}))[1]), \
                unittest.mock.patch.object(writing, "_port_owned_by_process_group", lambda port, pid: False), \
                unittest.mock.patch.object(writing, "free_port", no_port), \
                unittest.mock.patch.object(writing.Daemon, "stop_llama", lambda self: None):
            with self.assertRaises(Abort):
                d.ensure_llama("model.gguf")
        self.assertEqual(events, [])


class LiveTranscribeRuntimeFiles(unittest.TestCase):
    """The transcription daemon's socket and lock must never live in, or be written through, a shared location."""
    script = ASSETS / "live-transcribe.py"

    def test_no_shared_tmp_fallback_without_a_runtime_dir(self):
        with tempfile.TemporaryDirectory() as td:
            env = {"PATH": "/usr/bin:/bin", "HOME": td, "TMPDIR": "/tmp"}
            code = ("import importlib.util as u, sys; s = u.spec_from_file_location('lt', sys.argv[1]); "
                    "m = u.module_from_spec(s); s.loader.exec_module(m); print(m.SOCKET_PATH)")
            path = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(self.script)], env=env,
                                  capture_output=True, text=True, timeout=30, check=True).stdout.strip()
        self.assertFalse(path.startswith("/tmp/"), path)
        self.assertTrue(path.endswith("/macshell/live-transcribe.sock"), path)

    def test_a_planted_lock_symlink_is_not_written_through(self):
        with tempfile.TemporaryDirectory() as td:
            t = pathlib.Path(td)
            (t / "run" / "macshell").mkdir(parents=True)
            (t / "run").chmod(0o700)
            victim = t / "victim.txt"
            victim.write_text("keep me", encoding="utf-8")
            (t / "run" / "macshell" / "live-transcribe.lock").symlink_to(victim)
            env = {"PATH": "/usr/bin:/bin", "HOME": td, "XDG_RUNTIME_DIR": str(t / "run")}
            p = subprocess.Popen([sys.executable, "-I", "-B", str(self.script), "serve"], env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                self.assertNotEqual(p.wait(timeout=10), 0, "serve accepted a symlinked lock file")
            except subprocess.TimeoutExpired:
                self.fail("serve kept running on a symlinked lock file")
            finally:
                p.kill()
                p.wait()
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep me")
            self.assertEqual((t / "run" / "macshell").stat().st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main()
