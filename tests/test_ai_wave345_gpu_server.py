"""Item 547 AI-Wave 3+4+5A: shared GPU text server, Writing prompt layout, GPU vision, router slot check, prewarm.

Everything runs against fake llama-servers in a private HOME / XDG runtime dir; nothing touches a live daemon,
a real model or the GPU. The real speedups are measured by the isolated gpu-job bench, not here.
"""
import contextlib
import importlib.util
import json
import os
import pathlib
import shlex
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


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ASSETS / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


host = load("shell_ai_w345", "shell-ai.py")
core = host._core()
writing = load("writing_tools_w345", "writing-tools.py")
notif = load("notif_ai_w345", "notif-ai.py")

# Fake llama-server: logs argv and request bodies, exits at once on -ngl 99 when FAKE_GPU_FAIL is set (gpu-job's
# exit 75 on low VRAM), sleeps FAKE_LOAD_SEC before listening. The router (model *-tiny) answers FAKE_WIRE or `chat`.
FAKE_LLAMA = r'''
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
argv = sys.argv[1:]
open(os.environ["FAKE_ARGS"], "a").write(json.dumps(argv) + "\n")
if os.environ.get("FAKE_GPU_FAIL") and "-ngl" in argv and argv[argv.index("-ngl") + 1] == "99":
    sys.exit(75)
port = int(argv[argv.index("--port") + 1])
key = open(argv[argv.index("--api-key-file") + 1]).read().strip()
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
        open(os.environ["FAKE_BODIES"], "a").write(json.dumps(body) + "\n")
        if str(body.get("model", "")).endswith("-tiny"):
            return self.reply(200, {"choices": [{"message": {"content": os.environ.get("FAKE_WIRE", "chat")}}]})
        if not body.get("stream"):
            return self.reply(200, {"choices": [{"message": {"content": "ok"}}]})
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        for piece in ("Gut ", "so."):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": piece}}]}) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''

# The Shell AI daemon as it runs for real, except that gpu-job is "present" and the VRAM reading comes from FAKE_VRAM.
DAEMON = r'''
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("shell_ai_host", os.path.join(sys.argv[1], "shell-ai.py"))
host = importlib.util.module_from_spec(spec); spec.loader.exec_module(host)
core = host._core()
core.gpu_prefix = lambda: True
core.vram_free_bytes = lambda: int(os.environ["FAKE_VRAM"])
sys.exit(core.serve_main())
'''

GIB = 1024 ** 3


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = pathlib.Path(self.tmp.name)
        (t / "run").mkdir(mode=0o700)
        (t / "cfg" / "macbar").mkdir(parents=True)
        self.model = t / "model.gguf"
        self.model.write_bytes(b"GGUF" * 8)
        self.llama = t / "llama-server"
        self.llama.write_text("#!" + sys.executable + " -I\n" + FAKE_LLAMA, encoding="utf-8")
        self.llama.chmod(0o755)
        self.args, self.bodies = t / "args", t / "bodies"
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(t), "XDG_RUNTIME_DIR": str(t / "run"),
                    "XDG_CONFIG_HOME": str(t / "cfg"), "XDG_CACHE_HOME": str(t / "cache"),
                    "MACSHELL_MODELS_DIR": str(t / "models"), "MACSHELL_LLAMA_SERVER": str(self.llama),
                    "MACSHELL_SHELL_AI_IDLE": "20", "FAKE_ARGS": str(self.args), "FAKE_BODIES": str(self.bodies),
                    "FAKE_VRAM": str(16 * GIB)}
        self.daemon = None

    def tearDown(self):
        if self.daemon is not None:
            with contextlib.suppress(OSError, ValueError):
                core._core.request_unix(str(self.t / "run" / core.SHELL_AI_SOCK), {"op": "stop"}, 10)
            try:
                self.daemon.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.daemon.kill()
                self.daemon.wait(5)
        self.tmp.cleanup()

    def shell_config(self, **cfg):
        (self.t / "cfg" / "macbar" / "spotlight-content.json").write_text(json.dumps(cfg), encoding="utf-8")

    def start_daemon(self, **env):
        self.daemon = subprocess.Popen([sys.executable, "-B", "-I", "-c", DAEMON, str(ASSETS)], env={**self.env, **env},
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sock, end = self.t / "run" / core.SHELL_AI_SOCK, time.monotonic() + 10
        while not sock.exists():
            self.assertIsNone(self.daemon.poll(), "shell-ai daemon died")
            self.assertLess(time.monotonic(), end, "shell-ai daemon did not listen")
            time.sleep(0.02)

    def starts(self):
        return [json.loads(l) for l in self.args.read_text().splitlines()] if self.args.exists() else []

    def bodies_sent(self):
        return [json.loads(l) for l in self.bodies.read_text().splitlines()] if self.bodies.exists() else []

    @contextlib.contextmanager
    def client_side(self, gpu=True):
        """This process as Writing Tools / Notif AI: private env, gpu-job present (or not) for the lease client."""
        shared = writing._shared_core()
        nshared = notif._shared_core()
        with unittest.mock.patch.dict(os.environ, self.env, clear=False), \
                unittest.mock.patch.object(shared, "gpu_prefix", lambda: gpu), \
                unittest.mock.patch.object(nshared, "gpu_prefix", lambda: gpu):
            shared._LEASE_OWNED.clear()
            nshared._LEASE_OWNED.clear()
            yield


class SharedGpuTextServer(Sandbox):
    """AI-PERF-003: Writing Tools and Notif AI borrow the Shell AI daemon's GPU server instead of CPU copies."""

    def setUp(self):
        super().setUp()
        self.shell_config(aiEnabled=True, aiModel=str(self.model), notifAiEnabled=True, notifAiModel=str(self.model))
        (self.t / "cfg" / "macbar" / "writing-tools.json").write_text(json.dumps({"model": str(self.model)}))

    def test_writing_and_notif_share_one_server_that_outlives_the_lease_connection(self):
        self.start_daemon()
        with self.client_side():
            d = writing.Daemon()
            first = d.rewrite("proofread", "Das is ein Tset.", "")
            second = d.rewrite("concise", "Das is ein Tset.", "")
            n = notif.NotifDaemon()
            triage = n._chat([{"role": "user", "content": "Signal: hallo"}], 8)
        self.assertEqual((first["ok"], first["text"], first["model"]), (True, "Gut so.", str(self.model)))
        self.assertTrue(second["ok"])
        self.assertEqual(triage, "ok")
        self.assertIsNone(d.proc, "Writing Tools started its own CPU server next to the shared one")
        self.assertIsNone(n.proc, "Notif AI started its own CPU server next to the shared one")
        starts = self.starts()
        self.assertEqual(len(starts), 1, "the shared server was started more than once")
        self.assertEqual(starts[0][starts[0].index("-ngl") + 1], "99")
        self.assertIn("--cache-prompt", starts[0])
        bodies = self.bodies_sent()
        self.assertEqual([b["model"] for b in bodies],
                         ["macshell-writing-tools", "macshell-writing-tools", "macshell-notif-ai"])
        self.assertTrue(all(b.get("cache_prompt") is True for b in bodies), "a request went out without cache_prompt")
        self.assertEqual([b["temperature"] for b in bodies], [0.2, 0.2, 0.0], "sampling changed per feature")
        # The server was spawned for a connection thread that has ended by now: PDEATHSIG must hang on the
        # daemon's persistent worker thread, or the model would have died with that thread.
        time.sleep(0.5)
        status = core._core.request_unix(str(self.t / "run" / core.SHELL_AI_SOCK), {"op": "status"}, 5)
        self.assertTrue(status["llama"], "the shared server died with the thread that leased it")

    def test_no_vram_headroom_falls_back_to_the_cpu_server(self):
        self.start_daemon(FAKE_VRAM=str(3 * GIB))           # below model + work buffers + 3 GiB reserve
        with self.client_side():
            d = writing.Daemon()
            try:
                out = d.rewrite("proofread", "Das is ein Tset.", "")
            finally:
                proc = d.proc
                d.stop_llama()
        self.assertTrue(out["ok"])
        self.assertIsNotNone(proc, "no CPU fallback server")
        starts = self.starts()
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0][starts[0].index("-ngl") + 1], "0")
        self.assertIn("--device", starts[0])

    def test_a_different_shell_chat_model_is_not_swapped_out(self):
        other = self.t / "other.gguf"
        other.write_bytes(b"GGUF" * 8)
        self.shell_config(aiEnabled=True, aiModel=str(other))
        self.start_daemon()
        lease = core._core.request_unix(str(self.t / "run" / core.SHELL_AI_SOCK),
                                        {"op": "lease", "model": str(self.model)}, 10)
        self.assertEqual(lease, {"ok": False, "error": "model"})
        self.assertEqual(self.starts(), [])

    def test_lease_rejects_a_non_gguf_path(self):
        self.start_daemon()
        lease = core._core.request_unix(str(self.t / "run" / core.SHELL_AI_SOCK),
                                        {"op": "lease", "model": "relative.gguf"}, 10)
        self.assertEqual(lease, {"ok": False, "error": "bad request"})

    def test_without_gpu_job_no_daemon_is_contacted(self):
        with self.client_side(gpu=False):
            self.assertIsNone(writing._shared_core().lease_shared_text(str(self.model)))
        self.assertFalse((self.t / "run" / core.SHELL_AI_SOCK).exists(), "a Shell AI daemon was spawned")

    def test_a_listener_that_is_not_the_reported_pid_gets_no_trust(self):
        srv = socket.socket()                            # a port racer: this process, not the reported server
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        other = subprocess.Popen(["sleep", "30"], start_new_session=True)
        fake = {"ok": True, "port": srv.getsockname()[1], "key": "k", "pid": other.pid, "model": str(self.model)}
        shared = writing._shared_core()
        try:
            with self.client_side(), unittest.mock.patch.object(shared._core, "request_unix", lambda *a: fake):
                self.assertIsNone(shared.lease_shared_text(str(self.model)))
        finally:
            srv.close()
            other.kill()
            other.wait()


class WritingPromptLayout(unittest.TestCase):
    """AI-PERF-006: the system prompt is the same for every mode, the mode instruction comes before the text."""
    TEXT = "Hallo Team, morgen ist das Meeting um zehn. Bitte bringt die Zahlen mit."

    def test_system_prompt_is_shared_and_the_task_precedes_the_text(self):
        systems = set()
        for mode in ("concise", "professional", "casual", "proofread", "summary"):
            system, user = (m["content"] for m in writing.build_messages(mode, self.TEXT))
            systems.add(system)
            self.assertTrue(user.startswith("Aufgabe (" + writing.MODES[mode] + "): " + writing.MODE_PROMPTS[mode]), mode)
            self.assertTrue(user.endswith("Text:\n" + self.TEXT), mode)
        self.assertEqual(len(systems), 1, "a mode switch changes the system prompt and drops the cached prefix")
        translate = writing.build_messages("translate", self.TEXT)[0]["content"]
        self.assertTrue(translate.startswith(systems.pop()), "translate does not reuse the shared prefix")

    def test_the_task_is_one_shared_prefix_across_texts(self):
        a = writing.build_messages("concise", self.TEXT)
        b = writing.build_messages("concise", "Ein ganz anderer Text.")
        prefix = os.path.commonprefix([a[1]["content"], b[1]["content"]])
        self.assertTrue(prefix.endswith("\n\nText:\n"))
        c = writing.build_messages("proofread", self.TEXT, "Für Slack.")
        self.assertIn("Zusätzliche Anweisung: Für Slack.", c[1]["content"])

    def test_requests_ask_for_prompt_caching(self):
        self.assertIs(writing.build_chat_body([], True)["cache_prompt"], True)

    def test_translate_names_the_target_language_at_the_end_of_the_user_turn(self):
        for text, target in ((self.TEXT, "Englische"), ("Hi team, the meeting is at ten tomorrow. Please bring the "
                                                       "numbers.", "Deutsche")):
            user = writing.build_messages("translate", text, "Für Slack.")[1]["content"]
            self.assertIn("\n\nText:\n" + text + "\n\n", user)
            self.assertTrue(user.endswith("Gib nur die Übersetzung ins " + target + " aus."), user[-120:])


class LeaseSnapshot(unittest.TestCase):
    """Review of Item 547: a lease read beside a stop/restart must never mix two servers or crash the reply."""

    class Proc:
        def __init__(self, pid):
            self.pid = pid

        def poll(self):
            return None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.model = os.path.join(self.tmp.name, "chat.gguf")
        pathlib.Path(self.model).write_bytes(b"GGUF")

    def tearDown(self):
        self.tmp.cleanup()

    def bare(self):
        import queue
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d._jobs, d.last, d.idle = queue.Queue(), time.monotonic(), 300.0
        return d

    def lease_over_socket(self, d, model):
        a, b = socket.socketpair()
        try:
            b.sendall(json.dumps({"op": "lease", "model": model}).encode() + b"\n")
            if not d.handle(a):
                return None                     # queued for the worker thread
            return json.loads(b.recv(4096).split(b"\n")[0])
        finally:
            a.close()
            b.close()

    def test_a_lease_beside_a_restart_is_always_one_whole_server(self):
        d, served, errors, done, leases = self.bare(), set(), [], threading.Event(), []

        def swap():
            i, end = 0, time.monotonic() + 1.5
            while time.monotonic() < end:
                i += 1
                d.stop_llama()
                d.port, d.key, d.proc = 20000 + i, "k%d" % i, self.Proc(40000 + i)
                d.model, d._verified = self.model, True
                served.add((20000 + i, "k%d" % i, 40000 + i))
                getattr(d, "_publish_lease", lambda: None)()
            done.set()

        def lease():
            while not done.is_set():
                try:
                    r = self.lease_over_socket(d, self.model)
                except Exception as e:          # the old code raised AttributeError on proc None
                    errors.append(repr(e))
                    continue
                if r and r.get("ok"):
                    leases.append(1)
                    if (r["port"], r["key"], r["pid"]) not in served or r["model"] != self.model:
                        errors.append(r)

        interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)             # switch threads between bytecodes, where the old reads tore
        self.addCleanup(sys.setswitchinterval, interval)
        with unittest.mock.patch.object(core._core, "terminate_group", lambda p: None):
            readers = [threading.Thread(target=lease) for _ in range(4)]
            for t in readers:
                t.start()
            swap()
            for t in readers:
                t.join()
        self.assertEqual(errors[:3], [])
        self.assertGreater(len(leases), 100, "the readers barely overlapped the restarts")

    def test_a_dead_or_other_model_server_is_not_lent_from_the_fast_path(self):
        d = self.bare()
        d.port, d.key, d.proc, d.model, d._verified = 20001, "k", self.Proc(4242), self.model, True
        d._publish_lease()
        self.assertEqual(self.lease_over_socket(d, self.model)["pid"], 4242)
        other = os.path.join(self.tmp.name, "other.gguf")
        pathlib.Path(other).write_bytes(b"GGUF")
        self.assertIsNone(self.lease_over_socket(d, other), "another model must queue, not borrow this one")
        d.reap()                                # still alive: nothing to forget
        d.proc.poll = lambda: 1
        self.assertIsNone(self.lease_over_socket(d, self.model), "a dead server must not be lent")

    def test_a_symlinked_model_path_shares_the_same_server(self):
        d = self.bare()
        link = os.path.join(self.tmp.name, "link.gguf")
        os.symlink(self.model, link)
        d.port, d.key, d.proc, d.model, d._verified = 20001, "k", self.Proc(4242), self.model, True
        d._publish_lease()
        self.assertEqual(self.lease_over_socket(d, link)["model"], self.model)

    def test_a_lease_holds_the_server_through_a_long_borrowed_request(self):
        d = self.bare()
        d.idle = 30.0
        d.port, d.key, d.proc, d.model, d._verified = 20001, "k", self.Proc(4242), self.model, True
        d._publish_lease()
        self.lease_over_socket(d, self.model)
        self.assertGreaterEqual(d.last + d.idle - time.monotonic(), core.LEASE_HOLD - 5)

    def test_the_client_rejects_a_reply_for_another_model_or_a_bogus_port(self):
        other = os.path.join(self.tmp.name, "other.gguf")
        good = {"ok": True, "port": 20001, "key": "k", "pid": 4242, "model": self.model}
        cases = [({}, True), ({"model": other}, False), ({"port": True}, False), ({"port": 70000}, False),
                 ({"pid": 0}, False), ({"model": None}, False)]
        for change, ok in cases:
            reply = {**good, **change}
            core._LEASE_OWNED.clear()
            with unittest.mock.patch.object(core, "gpu_prefix", lambda: True), \
                    unittest.mock.patch.object(core._core, "with_daemon", lambda req, spawn, r=reply: r), \
                    unittest.mock.patch.object(core._core, "port_owned_by_process_group", lambda port, pid: True):
                got = core.lease_shared_text(self.model)
            self.assertEqual(got is not None, ok, change)
        core._LEASE_OWNED.clear()


class VisionOnGpu(Sandbox):
    """AI-PERF-004 + AI-BUG-007: vision under gpu-job --shared with headroom, CPU when that fails, timeout from tokens."""

    def bare(self):
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.router = core.LlamaSlot()
        d.vproc, d.vmodel, d.vmmproj, d.vport, d.vkey, d._vverified = None, "", "", 0, "", False
        return d

    def vision(self, vram, **env):
        mm = self.t / "mmproj.gguf"
        mm.write_bytes(b"GGUF" * 8)
        d = self.bare()
        with unittest.mock.patch.dict(os.environ, {**self.env, **env}), \
                unittest.mock.patch.object(core, "gpu_prefix", lambda: True), \
                unittest.mock.patch.object(core, "vram_free_bytes", lambda: vram):
            try:
                err = d.ensure_vision(str(self.model), str(mm))
                return err, d.vgpu, [a[a.index("-ngl") + 1] for a in self.starts()]
            finally:
                d.stop_vision()

    def test_gpu_vision_cmd_keeps_the_image_token_cap(self):
        cmd = core.build_vision_cmd("/m.gguf", "/mm.gguf", 1, pathlib.Path("/k"), server="/fake/llama", gpu=True)
        self.assertEqual(cmd[0], "/fake/llama")
        self.assertEqual(cmd[cmd.index("-ngl") + 1], "99")
        self.assertEqual(cmd[cmd.index("--image-max-tokens") + 1], str(core.AI_RUNTIME.image_max_tokens()))
        self.assertNotIn("--device", cmd)
        self.assertNotIn("--mmproj-device", cmd)
        cpu = core.build_vision_cmd("/m.gguf", "/mm.gguf", 1, pathlib.Path("/k"), server="/fake/llama")
        self.assertEqual(cpu[cpu.index("-ngl") + 1], "0")

    def test_headroom_puts_vision_on_the_gpu(self):
        self.assertEqual(self.vision(16 * GIB), ("", True, ["99"]))

    def test_without_headroom_vision_stays_on_the_cpu(self):
        self.assertEqual(self.vision(3 * GIB), ("", False, ["0"]))

    def test_a_failed_gpu_start_retries_on_the_cpu(self):
        self.assertEqual(self.vision(16 * GIB, FAKE_GPU_FAIL="1"), ("", False, ["99", "0"]))

    def test_timeout_follows_the_token_count(self):
        t = core.vision_timeout
        self.assertLess(t("x", 400, True), t("x", 400, False))
        self.assertLess(t("x", 100, False), t("x", 400, False))
        self.assertLess(t("x", 400, True), t("x" * 3000, 400, True))
        self.assertLessEqual(t("x" * 100000, 4000, False), core.VISION_TIMEOUT)
        self.assertGreater(t("x", 400, False), 60, "the CPU fallback gets less time than the old 60 s cut-off")

    def test_screen_question_uses_the_derived_timeout(self):
        d = self.bare()
        d.vgpu, seen = True, []
        cfg = {**host.load_config(), "aiVisionEnabled": True, "aiVisionEndpoint": ""}
        with unittest.mock.patch.object(host, "load_config", lambda: cfg), \
                unittest.mock.patch.object(core, "capture_screen_b64", lambda: ("aW1n", {}, "")), \
                unittest.mock.patch.object(core, "resolve_vision_model", lambda c: "/m.gguf"), \
                unittest.mock.patch.object(core, "resolve_vision_mmproj", lambda c: "/mm.gguf"), \
                unittest.mock.patch.object(d, "ensure_vision", lambda m, mm: ""), \
                unittest.mock.patch.object(d, "_complete", lambda h, p, b, k, timeout, *a: seen.append(timeout) or (
                    200, {"choices": [{"message": {"content": "Ein Editor."}}]})):
            out = d.answer_screen("Was ist das?")
        self.assertEqual(out["answer"], "Ein Editor.")
        self.assertEqual(seen, [core.vision_timeout(core.context_question("screen", "Was ist das?"), 400, True)])
        self.assertLess(seen[0], core.VISION_TIMEOUT)


# gpu-job's admission, simulated: FAKE_ROOM GiB are left next to a job that declared but does not use its VRAM. A job that
# declares more waits --wait seconds and ends with 124; one that declares nothing gets in, as with the real tool.
FAKE_GPU_JOB = r'''
import json, os, sys, time
argv = sys.argv[1:]
open(os.environ["FAKE_JOBS"], "a").write(json.dumps(argv) + "\n")
opts = {"--wait": "3600", "--vram-gib": "0"}
while argv[0].startswith("--"):
    name = argv.pop(0)
    if name != "--shared":
        opts[name] = argv.pop(0)
if os.environ.get("FAKE_EXIT"):
    sys.exit(int(os.environ["FAKE_EXIT"]))
if float(opts["--vram-gib"]) > float(os.environ["FAKE_ROOM"]):
    time.sleep(float(opts["--wait"]))
    sys.exit(124)
os.execv(argv[0], argv)
'''


class VramDeclaration(Sandbox):
    """Item 999: chat and vision declare their measured VRAM to gpu-job and wait 3 s at most, not an hour."""
    bare = VisionOnGpu.bare

    def setUp(self):
        super().setUp()
        self.gj, self.jobs = self.t / "gpu-job", self.t / "jobs"
        self.gj.write_text("#!" + sys.executable + " -I\n" + FAKE_GPU_JOB, encoding="utf-8")
        self.gj.chmod(0o755)
        self.mm = self.t / "mmproj.gguf"
        for path, gib in ((self.model, 2.33), (self.mm, 0.42)):     # sparse files of the real sizes
            with open(path, "wb") as f:
                f.truncate(int(gib * GIB))

    @contextlib.contextmanager
    def gpu(self, room, **env):
        real = core.resolve_llama_prefix
        with unittest.mock.patch.dict(os.environ, {**self.env, "FAKE_JOBS": str(self.jobs), "FAKE_ROOM": str(room), **env}), \
                unittest.mock.patch.object(core, "vram_free_bytes", lambda: 13 * GIB), \
                unittest.mock.patch.object(core, "resolve_llama_prefix", lambda server=None, **k: real(
                    server or "", gpu_job_path=str(self.gj), system_llama=str(self.llama), **k)):
            yield

    def declared(self, cmd):
        head = cmd[:cmd.index(str(self.llama))]
        self.assertEqual(head[:2], [str(self.gj), "--shared"])
        self.assertEqual(head[head.index("--wait") + 1], "3")
        return float(head[head.index("--vram-gib") + 1])

    def test_commands_declare_the_measured_need(self):
        key = pathlib.Path("/k")
        with self.gpu(9):
            one, three = (self.declared(core.build_llama_cmd(str(self.model), 1, key, draft="", slots=n)) for n in (1, 3))
            vision = self.declared(core.build_vision_cmd(str(self.model), str(self.mm), 1, key, gpu=True))
            draft = self.declared(core.build_llama_cmd(str(self.model), 1, key, draft=str(self.mm), slots=1))
        # measured peaks with Qwen3-4B / Qwen3VL-4B: 2858, 3470 and 3615 MiB
        for need, mib in ((one, 2858), (three, 3470), (vision, 3615)):
            self.assertGreaterEqual(need * 1024, mib)
            self.assertLess(need * 1024, mib + 200)
        self.assertGreater(draft, one, "the MTP draft model counts too")

    def test_gemma_e2b_declares_less_than_its_file(self):
        """Its per-layer embeddings stay in RAM: 2766 MiB of GGUF (with MTP draft), 1633 / 1671 MiB of VRAM measured."""
        gemma, draft = self.t / "gemma-4-E2B-it-Q4_0.gguf", self.t / "mtp-gemma-4-E2B-it-Q4_0.gguf"
        for path, size in ((gemma, 2841481184), (draft, 59235872)):
            with open(path, "wb") as f:
                f.truncate(size)
        with self.gpu(9):
            for slots, mib in ((1, 1633), (3, 1671)):
                need = self.declared(core.build_llama_cmd(str(gemma), 1, pathlib.Path("/k"), draft=str(draft), slots=slots))
                self.assertGreaterEqual(need * 1024, mib)
                self.assertLess(need * 1024, mib + 200)

    def test_an_override_or_the_cpu_vision_server_declares_nothing(self):
        with self.gpu(9):
            for cmd in (core.build_llama_cmd(str(self.model), 1, pathlib.Path("/k"), server="/fake/llama", draft=""),
                        core.build_vision_cmd(str(self.model), str(self.mm), 1, pathlib.Path("/k"))):
                self.assertNotIn("--vram-gib", cmd)

    def ask(self, d):
        cfg = {**host.load_config(), "aiEnabled": True, "aiEndpoint": "", "aiTinyEnabled": False, "aiModel": str(self.model)}
        with unittest.mock.patch.object(host, "load_config", lambda: cfg):
            t0 = time.monotonic()
            reply, backend = d._prepare_backend()
            return reply, backend, time.monotonic() - t0

    def test_chat_beside_a_reserving_job_says_the_gpu_is_busy(self):
        d = self.bare()
        with self.gpu(1):
            reply, backend, took = self.ask(d)
        d.stop_llama()
        self.assertIsNone(backend)
        self.assertFalse(reply["ok"])
        self.assertIn("GPU ist gerade belegt", reply["answer"])
        self.assertNotIn("could not start", reply["answer"])
        self.assertLessEqual(took, 5)
        self.assertEqual(self.starts(), [], "no model was loaded next to the other job")

    def test_chat_starts_when_the_need_fits(self):
        d = self.bare()
        with self.gpu(9):
            try:
                reply, backend, _ = self.ask(d)
            finally:
                d.stop_llama()
        self.assertIsNone(reply)
        self.assertEqual(backend[0], "127.0.0.1")

    def test_other_exits_are_named_for_what_they_are(self):
        for code, text in (("75", "GPU ist gerade belegt"), ("125", "GPU ist gerade gesperrt"), ("1", "llama-server exited")):
            with self.subTest(code=code), self.gpu(9, FAKE_EXIT=code):
                self.assertIn(text, self.ask(self.bare())[0]["answer"])

    def test_vision_beside_a_reserving_job_runs_on_the_cpu(self):
        d = self.bare()
        with self.gpu(1), unittest.mock.patch.object(core._core, "cpu_llama_prefix", lambda server=None: [str(self.llama)]):
            try:
                err = d.ensure_vision(str(self.model), str(self.mm))
                self.assertEqual((err, d.vgpu), ("", False))
            finally:
                d.stop_vision()
        self.assertEqual([a[a.index("-ngl") + 1] for a in self.starts()], ["0"])


class VisionUnit(unittest.TestCase):
    """Item 999: contrib/macshell-vision/macshell-vision-model.service, its real ExecStart against a fake sysfs."""

    def start(self, free_mib, gpu_exit=0):
        unit = (ROOT / "contrib/macshell-vision/macshell-vision-model.service").read_text(encoding="utf-8")
        line = unit.replace("\\\n", "").split("\nExecStart=", 1)[1].split("\n", 1)[0]
        with tempfile.TemporaryDirectory() as td:
            t = pathlib.Path(td)
            for d in ("gpu", ".local/bin", "Development/dev/gpu-job/state"):
                (t / d).mkdir(parents=True)
            (t / "Development/dev/gpu-job/state/gpu.lock").touch()
            (t / "gpu/mem_info_vram_total").write_text(str(16304 << 20))
            (t / "gpu/mem_info_vram_used").write_text(str(16304 - free_mib << 20))
            for path, code in ((t / ".local/bin/gpu-job", gpu_exit), (t / "llama-server", 0)):
                path.write_text(f'#!/bin/sh\necho "${{0##*/}} $*" >> {t}/log\nexit {code}\n')
                path.chmod(0o755)
            for old, new in (("/sys/bus/pci/devices/0000:2d:00.0", f"{t}/gpu"), ("/usr/bin/llama-server", f"{t}/llama-server"),
                             ("%h", td), ("$$", "$")):
                self.assertIn(old, line)
                line = line.replace(old, new)
            subprocess.run(shlex.split(line), check=True, timeout=10)
            return (t / "log").read_text().splitlines()

    def test_below_7300_mib_the_cpu_model_starts_without_a_gpu_attempt(self):
        for free in (6500, 7299):
            with self.subTest(free=free):
                (only,) = self.start(free)
                self.assertTrue(only.startswith("llama-server "), only)
                self.assertIn("Qwen3VL-2B", only)
                self.assertIn("-ngl 0 ", only)

    def test_from_7300_mib_the_gpu_model_starts(self):
        for free in (7300, 8000):
            with self.subTest(free=free):
                (only,) = self.start(free)
                self.assertTrue(only.startswith("gpu-job --shared --wait 3 --vram-gib 3.6 "), only)
                self.assertIn("Qwen3VL-4B", only)
                self.assertIn("-ngl 99", only)

    def test_a_refused_gpu_start_still_falls_back_to_the_cpu(self):
        self.assertEqual([l.split()[0] for l in self.start(8000, gpu_exit=75)], ["gpu-job", "llama-server"])


class FakeRouter:
    def __init__(self, wire):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                b = json.dumps({"choices": [{"message": {"content": wire}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class RouterSlotsAreVerbatim(unittest.TestCase):
    """AI-BUG-009: a string slot the router did not copy from the question hands the question to the chat model."""

    def route(self, question, wire):
        router = FakeRouter(wire)
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.router = core.LlamaSlot()
        chat = []
        try:
            with unittest.mock.patch.object(d, "_prepare_backend", lambda force_chat=False: (None, ("h", 1, "k"))), \
                    unittest.mock.patch.object(d, "_answer_chat", lambda q, *a, **k: chat.append(q) or {"chat": q}), \
                    unittest.mock.patch.object(core, "content_search", lambda q: []):
                return d._answer_tiny(question, "127.0.0.1", router.srv.server_address[1], "k"), chat
        finally:
            router.close()

    def test_an_invented_query_falls_back_to_chat(self):
        q = "suche nach meinen notizen über docker"
        out, chat = self.route(q, 'search_files query="docker desktop"')
        self.assertEqual((out, chat), ({"chat": q}, [q]))

    def test_copied_slots_still_run_as_actions(self):
        out, chat = self.route("Öffne  SPOTIFY und Lautstärke 30", 'open_app name="Spotify"\nset_volume percent=30')
        self.assertEqual(chat, [])
        self.assertEqual(out["actions"], [{"tool": "open_app", "args": {"name": "Spotify"}},
                                          {"tool": "set_volume", "args": {"percent": 30}}])
        out, chat = self.route("suche nach docker in meinen notizen", 'search_files query="docker"')
        self.assertEqual(chat, [])

    def test_an_invented_timer_label_falls_back_too(self):
        self.assertEqual(self.route("timer 5 minuten", 'start_timer minutes=5, label="Nudeln"')[1],
                         ["timer 5 minuten"])

    def test_cancel_during_tiny_router(self):
        """AI2-BUG-009 / AI2-BUG-015: cancel aborts a slow router request and skips chat fallback."""
        started = threading.Event()
        release = threading.Event()

        class SlowRouter(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                started.set()
                release.wait(timeout=3.0)
                b = json.dumps({"choices": [{"message": {"content": "chat"}}]}).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
                except OSError:
                    pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), SlowRouter)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.router = core.LlamaSlot()
        chat_calls = []
        cancel = threading.Event()
        try:
            def cancel_soon():
                started.wait(timeout=2.0)
                cancel.set()

            threading.Thread(target=cancel_soon, daemon=True).start()
            with unittest.mock.patch.object(d, "_prepare_backend",
                                            lambda force_chat=False: chat_calls.append("prep") or (None, ("h", 1, "k"))), \
                    unittest.mock.patch.object(d, "_answer_chat",
                                               lambda *a, **k: chat_calls.append("chat") or {"ok": True}):
                t0 = time.monotonic()
                out = d._answer_tiny("Was ist ein Thread?", "127.0.0.1", srv.server_address[1], "k", cancel=cancel)
                elapsed = time.monotonic() - t0
            self.assertEqual(out, {"ok": False, "error": "cancelled", "answer": ""})
            self.assertEqual(chat_calls, [], "chat model must not start after cancel during router")
            self.assertLess(elapsed, 2.8, "cancel must not wait for the full slow router response")
            if STRICT_TIMING:
                self.assertLess(elapsed, 1.5)
        finally:
            release.set()
            srv.shutdown()
            srv.server_close()


class ParallelPrewarm(Sandbox):
    """AI-PERF-009: Spotlight-open loads the chat model next to the router, so a `chat` question does not wait."""

    def setUp(self):
        super().setUp()
        tiny = self.t / "models" / "shell-ai-tiny" / "phase2d_orpo-Q4_K_M.gguf"
        tiny.parent.mkdir(parents=True)
        tiny.write_bytes(b"GGUF" * 8)
        self.shell_config(aiEnabled=True, aiModel=str(self.model))
        self.env["FAKE_LOAD_SEC"] = "2.0"

    def tearDown(self):
        subprocess.run([sys.executable, "-B", "-I", str(ASSETS / "shell-ai.py"), "stop"], env=self.env,
                       capture_output=True, timeout=30)
        super().tearDown()

    def run_cli(self, *args):
        out = subprocess.run([sys.executable, "-B", "-I", str(ASSETS / "shell-ai.py"), *args], env=self.env,
                             capture_output=True, text=True, timeout=60, check=True).stdout
        return json.loads(out)

    def test_without_vram_headroom_only_the_router_prewarms(self):
        self.start_daemon(FAKE_VRAM=str(GIB))
        warm = core._core.request_unix(str(self.t / "run" / core.SHELL_AI_SOCK), {"op": "prewarm"}, 30)
        self.assertTrue(warm["ok"])
        self.assertEqual(["--grammar-file" in a for a in self.starts()], [True], "the chat model started without VRAM")

    def test_router_and_chat_model_load_at_the_same_time(self):
        t0 = time.monotonic()
        warm = self.run_cli("prewarm")
        answer = self.run_cli("ask", "Was ist ein Thread?")
        elapsed = time.monotonic() - t0
        self.assertTrue(warm["ok"] and warm["tiny"])
        self.assertEqual(answer["answer"], "ok")
        self.assertEqual(sorted("--grammar-file" in a for a in self.starts()), [False, True],
                         "expected exactly one router and one chat model start")
        if STRICT_TIMING:
            self.assertLess(elapsed, 3.6, "the chat model only started loading after the router (2 s + 2 s)")


class GrammarComment(unittest.TestCase):
    def test_no_reference_to_the_removed_service(self):
        for path in (ASSETS / "shell-ai.gbnf", ROOT / "tools" / "shell-ai-tiny" / "shell_ai.gbnf"):
            self.assertNotIn("qwen4-llama.service", path.read_text(encoding="utf-8"), path)


if __name__ == "__main__":
    unittest.main()
