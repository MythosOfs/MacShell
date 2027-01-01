"""Item 548 AI2-Wave 2 tests: Server FastPath, Async Chat Prefix Warmup, Vision Streaming + JPEG resize,
Multi-Slot Shared GPU (-np 3 vs -np 1 fallback + id_slot), Cancel in Tiny Router, and Vision setsid ownership.

All tests are fully isolated with temporary HOME / XDG dirs and fake llama-servers.
"""
import base64
import contextlib
import importlib.util
import json
import os
import pathlib
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from strict_timing import STRICT_TIMING, TIME_FACTOR

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SCRIPT = ASSETS / "shell-ai.py"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


host = _load("shell_ai_ai2w2", "shell-ai.py")
core = host._core()
GIB = 1024 ** 3


class ServerFastPathTests(unittest.TestCase):
    """AI2-PERF-002: deterministic <1 ms routing for list_reminders & search_files with strict chat guards."""

    def test_positive_list_reminders(self):
        cases = [
            "erinnerungen",
            "Erinnerungen",
            "meine erinnerungen",
            "alle erinnerungen",
            "letzte erinnerungen",
            "zeig mir meine erinnerungen",
            "zeige mir meine erinnerungen",
            "zeig meine erinnerungen an",
            "zeige erinnerungen an",
            "erinnerungen anzeigen",
            "erinnerungen auflisten",
            "liste meine erinnerungen",
            "liste meine erinnerungen auf",
            "bitte zeig mir meine erinnerungen",
            "list reminders",
            "list my reminders",
            "show reminders",
            "show my reminders",
            "show recent reminders",
            "recent reminders",
            "my reminders",
            "reminders",
            "show my reminders please",
        ]
        for q in cases:
            self.assertEqual(core.server_fast_path(q), {"tool": "list_reminders", "args": {}}, q)

    def test_positive_search_files(self):
        cases = [
            ("suche nach docker", "docker"),
            ("such nach docker", "docker"),
            ("bitte suche nach docker", "docker"),
            ("suche nach 'docker compose'", "docker compose"),
            ("suche nach meinen notizen über docker", "notizen über docker"),
            ("suche nach notizen über docker", "notizen über docker"),
            ("suche nach notizen zu docker", "notizen zu docker"),
            ("suche nach docker in meinen notizen", "docker"),
            ("suche in meinen notizen nach docker", "docker"),
            ("suche in meinen dateien nach projektplan", "projektplan"),
            ("suche in meinen dokumenten nach rechnung", "rechnung"),
            ("finde meine notizen über docker", "notizen über docker"),
            ("finde notizen zu docker", "notizen zu docker"),
            ("finde dateien über docker", "dateien über docker"),
            ("finde dokumente zu steuer", "dokumente zu steuer"),
            ("such in meinen notizen nach docker", "docker"),
            ("find my notes about docker", "docker"),
            ("find notes about docker", "docker"),
            ("find my files about budget", "budget"),
            ("find files mentioning docker", "docker"),
            ("search my notes for docker", "docker"),
            ("search notes for docker", "docker"),
            ("search my files for invoice", "invoice"),
            ("search documents for roadmap", "roadmap"),
            ("search for docker in my notes", "docker"),
            ("search for docker", "docker"),
        ]
        for q, expected in cases:
            self.assertEqual(core.server_fast_path(q), {"tool": "search_files", "args": {"query": expected}}, q)

    def test_negative_chat_and_ambiguous_queries_return_none(self):
        negatives = [
            "",
            "   ",
            "was sind erinnerungen",
            "wie funktionieren erinnerungen",
            "erkläre erinnerungen",
            "erinnerungen?",
            "zeig mir, wie erinnerungen funktionieren",
            "erinnerungen löschen",
            "add reminder buy milk",
            "reminders for tomorrow",
            "meine erinnerungen sind weg",
            "list reminders and set volume 50",
            "zeig mir meine erinnerungen und stell lauter",
            "suche nach einer guten Erklärung für docker",
            "suche nach einer guten erklärung für docker",
            "suche nach einer erklärung zu docker",
            "suche nach einem tutorial für rust",
            "suche nach einem rezept für pizza",
            "suche nach dem besten restaurant",
            "suche nach infos über docker",
            "suche nach ideen für geburtstag",
            "suche nach erinnerungen",
            "suche nach wie docker funktioniert",
            "search for a good explanation of docker",
            "search for how to install docker",
            "search for the best pizza",
            "search for info about docker",
            "was ist docker",
            "wie funktioniert docker",
            "suche nach docker?",
            "suche nach docker und starte spotify",
            "suche nach docker, dann öffne kitty",
            "erkläre docker",
            "hallo welt",
            "x" * 150,
        ]
        for q in negatives:
            self.assertIsNone(core.server_fast_path(q), q)

    def test_daemon_answer_routes_fast_path_under_1ms_without_backend(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = pathlib.Path(td) / "macbar"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "reminders.txt").write_text("Zahnarzt morgen\nMilch kaufen\n", encoding="utf-8")
            cfg = {**host.load_config(), "aiEnabled": True}
            d = core.Daemon.__new__(core.Daemon)
            core.LlamaSlot.__init__(d)
            d.router = core.LlamaSlot()
            backend_calls = []
            with unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": td}), \
                    unittest.mock.patch.object(host, "load_config", lambda: cfg), \
                    unittest.mock.patch.object(d, "_prepare_backend",
                                               lambda force_chat=False: backend_calls.append(1) or (None, None)):
                # Warm regex compile once
                core.server_fast_path("list reminders")
                t0 = time.perf_counter()
                out = d.answer("zeig mir meine erinnerungen")
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertTrue(out["ok"])
            self.assertTrue(out.get("fastPath"))
            self.assertEqual(backend_calls, [])
            self.assertIn("Zahnarzt morgen", out["answer"])
            self.assertIn("Milch kaufen", out["answer"])
            if STRICT_TIMING:
                self.assertLess(elapsed_ms, 5.0)

    def test_daemon_answer_respects_ai_disabled_for_fast_path(self):
        cfg = {**host.load_config(), "aiEnabled": False}
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        with unittest.mock.patch.object(host, "load_config", lambda: cfg):
            out = d.answer("list reminders")
        self.assertEqual(out["error"], "disabled")

    def test_content_search_prefers_warm_spotlight_providers_socket(self):
        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "sp.sock")
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(sock_path)
            srv.listen(4)
            received = []

            def serve_once():
                conn, _ = srv.accept()
                data = conn.recv(4096).decode("utf-8")
                received.append(json.loads(data.strip()))
                reply = {"ok": True, "result": [
                    {"kind": "window", "title": "ignored"},
                    {"kind": "content", "title": "docker.md", "sub": "compose · ~/notes/docker.md",
                     "action": {"type": "path", "path": "/home/u/notes/docker.md"}},
                ]}
                conn.sendall(json.dumps(reply).encode("utf-8") + b"\n")
                conn.close()

            th = threading.Thread(target=serve_once, daemon=True)
            th.start()
            try:
                with unittest.mock.patch.dict(os.environ, {"MACSHELL_SPOTLIGHT_PROVIDERS_SOCKET": sock_path}):
                    hits = core.content_search("docker")
                th.join(timeout=2.0)
            finally:
                srv.close()
            self.assertEqual(received, [{"op": "search", "query": "docker", "providers": ["content"], "budget": 1.0}])
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["title"], "docker.md")

    def test_cli_ask_fast_path_skips_daemon_spawn(self):
        with tempfile.TemporaryDirectory() as td:
            t = pathlib.Path(td)
            run_dir, cfg_dir = t / "run", t / "cfg"
            run_dir.mkdir(mode=0o700)
            (cfg_dir / "macbar").mkdir(parents=True)
            (cfg_dir / "macbar" / "spotlight-content.json").write_text(json.dumps({"aiEnabled": True}))
            (cfg_dir / "macbar" / "reminders.txt").write_text("Backup prüfen\n", encoding="utf-8")
            env = {"PATH": "/usr/bin:/bin", "HOME": str(t), "XDG_RUNTIME_DIR": str(run_dir),
                   "XDG_CONFIG_HOME": str(cfg_dir), "XDG_CACHE_HOME": str(t / "cache"),
                   "MACSHELL_MODELS_DIR": str(t / "empty")}
            raw = subprocess.run([sys.executable, "-S", "-I", "-B", str(SCRIPT), "ask", "list reminders"],
                                 env=env, capture_output=True, text=True, timeout=15, check=True).stdout
            out = json.loads(raw)
            self.assertTrue(out["ok"])
            self.assertTrue(out.get("fastPath"))
            self.assertIn("Backup prüfen", out["answer"])
            self.assertEqual(list(run_dir.iterdir()), [], "fast-path must not spawn a daemon")


class MultiSlotSharedGpuTests(unittest.TestCase):
    """AI2-PERF-010: -np 3 -c 12288 -ctk q8_0 -ctv q8_0 when free VRAM >= 6 GiB, else -np 1 -c 4096 (same KV type), plus id_slot."""

    def test_build_llama_cmd_multislot_vs_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            m = pathlib.Path(td) / "model.gguf"
            m.write_bytes(b"GGUF" * 16)
            key = pathlib.Path(td) / "k"
            with unittest.mock.patch.object(core, "gpu_prefix", lambda: True), \
                    unittest.mock.patch.object(core, "resolve_llama_prefix", lambda s=None, **k: ["/usr/bin/gpu-job", "--shared", "/usr/bin/llama-server"]):
                with unittest.mock.patch.object(core, "vram_free_bytes", lambda: 10 * GIB):
                    cmd3 = core.build_llama_cmd(str(m), 9001, key, draft="")
                self.assertEqual(cmd3[cmd3.index("-np") + 1], "3")
                self.assertEqual(cmd3[cmd3.index("-c") + 1], "12288")
                self.assertEqual(cmd3[cmd3.index("-ctk") + 1], "q8_0")
                self.assertEqual(cmd3[cmd3.index("-ctv") + 1], "q8_0")

                with unittest.mock.patch.object(core, "vram_free_bytes", lambda: 5 * GIB):
                    cmd1 = core.build_llama_cmd(str(m), 9001, key, draft="")
                self.assertEqual(cmd1[cmd1.index("-np") + 1], "1")
                self.assertEqual(cmd1[cmd1.index("-c") + 1], "4096")
                self.assertEqual(cmd1[cmd1.index("-fa") + 1], "on")
                self.assertEqual(cmd1[cmd1.index("-ctk") + 1], "q8_0")
                self.assertEqual(cmd1[cmd1.index("-ctv") + 1], "q8_0")

                with unittest.mock.patch.object(core, "vram_free_bytes", lambda: None):
                    cmd_unk = core.build_llama_cmd(str(m), 9001, key, draft="")
                self.assertEqual(cmd_unk[cmd_unk.index("-np") + 1], "1")

    def test_kv_stays_default_without_flash_attention(self):
        """llama-server refuses a quantized V cache with -fa off, so the user's flashAttn=off must keep f16."""
        with tempfile.TemporaryDirectory() as td:
            key = pathlib.Path(td) / "k"
            for fa, quantized in (("on", True), ("auto", True), ("off", False),
                                  ("0", False), ("false", False), ("disabled", False)):
                for slots in (1, 3):
                    with self.subTest(fa=fa, slots=slots), \
                            unittest.mock.patch.dict(os.environ, {"MACSHELL_AI_FLASH_ATTN": fa}):
                        cmd = core.build_llama_cmd("/m.gguf", 9001, key, server="/fake/llama", draft="", slots=slots)
                        self.assertEqual(cmd[cmd.index("-fa") + 1], fa)
                        self.assertEqual("-ctk" in cmd, quantized)
                        self.assertEqual("-ctv" in cmd, quantized)

    def test_slot_for_role_mapping(self):
        self.assertEqual(core.slot_for_role("chat", 3), 0)
        self.assertEqual(core.slot_for_role("shell-ai", 3), 0)
        self.assertEqual(core.slot_for_role("", 3), 0)
        self.assertEqual(core.slot_for_role("writing", 3), 1)
        self.assertEqual(core.slot_for_role("writing-tools", 3), 1)
        self.assertEqual(core.slot_for_role("notif", 3), 2)
        self.assertEqual(core.slot_for_role("notif-ai", 3), 2)
        self.assertEqual(core.slot_for_role("summary", 3), 2)
        self.assertEqual(core.slot_for_role("live-transcribe", 3), 2)
        # Fallback to slot 0 when running single-slot
        self.assertEqual(core.slot_for_role("writing", 1), 0)
        self.assertEqual(core.slot_for_role("summary", 1), 0)

    def test_lease_reply_exposes_slot_and_slots(self):
        class Proc:
            pid = 4242
            def poll(self):
                return None

        with tempfile.TemporaryDirectory() as td:
            m = pathlib.Path(td) / "chat.gguf"
            m.write_bytes(b"GGUF")
            d = core.Daemon.__new__(core.Daemon)
            core.LlamaSlot.__init__(d)
            d.port, d.key, d.proc, d.model, d._verified, d.num_slots = 21234, "k", Proc(), str(m), True, 3
            d.last, d.idle = time.monotonic(), 300.0
            d._publish_lease()
            self.assertEqual(d._lease_reply(d._lease, str(m), role="writing")["slot"], 1)
            self.assertEqual(d._lease_reply(d._lease, str(m), role="notif")["slot"], 2)
            self.assertEqual(d._lease_reply(d._lease, str(m), role="summary")["slot"], 2)
            r = d._lease_reply(d._lease, str(m), role="chat")
            self.assertEqual((r["slot"], r["slots"]), (0, 3))

    def test_effective_idle_extends_only_with_high_vram(self):
        class Proc:
            pid = 1
            def poll(self):
                return None

        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.idle = 300.0
        d.proc = Proc()
        d.tiny = False
        with unittest.mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MACSHELL_SHELL_AI_IDLE", None)
            with unittest.mock.patch.object(core, "gpu_prefix", lambda: True):
                with unittest.mock.patch.object(core, "vram_free_bytes", lambda: 8 * GIB):
                    self.assertEqual(d._effective_idle(), 1800.0)
                with unittest.mock.patch.object(core, "vram_free_bytes", lambda: 4 * GIB):
                    self.assertEqual(d._effective_idle(), 300.0)
                with unittest.mock.patch.object(core, "vram_free_bytes", lambda: 2 * GIB):
                    self.assertEqual(d._effective_idle(), 0.0)


class AsyncChatPrefixWarmupTests(unittest.TestCase):
    """AI2-BUG-019 / AI2-PERF-006: async 1-token KV prefix warmup after _start_chat_beside_router()."""

    def test_spawn_chat_prefix_warmup_warms_slot0_once(self):
        posted = []
        done = threading.Event()

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass
            def do_GET(self):
                b = json.dumps({"status": "ok"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                posted.append(body)
                b = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                done.set()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            class Proc:
                pid = os.getpid()
                def poll(self):
                    return None

            d = core.Daemon.__new__(core.Daemon)
            core.LlamaSlot.__init__(d)
            d.proc = Proc()
            d.port = srv.server_address[1]
            d.key = "secret"
            d.num_slots = 3
            d._stopping = False
            with unittest.mock.patch.object(core, "_port_owned_by_process_group", lambda p, pid: True):
                d._spawn_chat_prefix_warmup()
                self.assertTrue(done.wait(timeout=3.0), "async prefix warmup never posted to chat server")
                time.sleep(0.05)
            self.assertTrue(d.warmed)
            self.assertEqual(len(posted), 1)
            self.assertEqual(posted[0]["max_tokens"], 1)
            self.assertTrue(posted[0]["cache_prompt"])
            self.assertEqual(posted[0]["id_slot"], 0)
            self.assertEqual(len(posted[0]["tools"]), len(core.TOOLS))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_timeout_408_keeps_healthy_chat_server_alive(self):
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        stopped = []
        d.stop_llama = lambda: stopped.append(1)
        with unittest.mock.patch.object(core, "http_json", lambda *a, **k: (408, {})), \
                unittest.mock.patch.object(d, "_is_healthy", lambda: True):
            out = d._answer_chat("hi", "127.0.0.1", 1, "k")
        self.assertEqual(out["error"], "timeout")
        self.assertEqual(stopped, [], "healthy server must not be killed on transient 408")

        with unittest.mock.patch.object(core, "http_json", lambda *a, **k: (408, {})), \
                unittest.mock.patch.object(d, "_is_healthy", lambda: False):
            out2 = d._answer_chat("hi", "127.0.0.1", 1, "k")
        self.assertEqual(out2["error"], "timeout")
        self.assertEqual(stopped, [1], "unhealthy server must be stopped on 408")


class VisionStreamingAndResizeTests(unittest.TestCase):
    """AI2-PERF-009: @screen streaming + <=1440px JPEG resize + 0700 cleanup + 0 tool-calls."""

    def test_resize_large_png_to_jpeg_1440(self):
        self.assertIsNotNone(shutil.which("magick"), "ImageMagick (magick) is required for JPEG resize test")
        with tempfile.TemporaryDirectory() as td:
            png = pathlib.Path(td) / "big.png"
            subprocess.run(
                ["magick", "-size", "2560x1440", "plasma:fractal", str(png)],
                check=True, capture_output=True, timeout=15 * TIME_FACTOR,
            )
            raw = png.read_bytes()
        resized, mime = core.resize_image_jpeg(raw)
        self.assertEqual(mime, "image/jpeg")
        self.assertTrue(resized.startswith(b"\xff\xd8\xff"))
        self.assertLess(len(resized), len(raw))
        ident = subprocess.run(["magick", "identify", "-format", "%w %h", "jpeg:-"],
                               input=resized, capture_output=True, check=True, timeout=10 * TIME_FACTOR)
        w, h = [int(x) for x in ident.stdout.decode("ascii").split()]
        self.assertLessEqual(max(w, h), 1440)
        b64 = base64.b64encode(resized).decode("ascii")
        self.assertEqual(core._image_mime_from_b64(b64), "image/jpeg")

    def test_client_streams_screen_when_stream_omitted_or_true(self):
        sent = []

        class FakeClient:
            def open(self, opener, req_id, kind, fallback, timeout):
                sent.append((req_id, kind, timeout))
                opener()
            def drop(self, kind):
                return False
            def write(self, obj):
                sent.append(obj)

        bodies = []
        cfg = {**host.load_config(), "aiEnabled": True}
        with unittest.mock.patch.object(host, "load_config", lambda: cfg), \
                unittest.mock.patch.object(host._ac(), "open_unix",
                                           lambda sock, body, timeout: bodies.append(body)):
            host._client_request({"op": "ask", "id": 7, "q": "@screen Was ist hier?"}, FakeClient())
            host._client_request({"op": "ask", "id": 8, "q": "Was ist hier?", "stream": True,
                                  "context": {"mode": "screen"}}, FakeClient())
        self.assertTrue(bodies[0]["stream"], "screen request with omitted stream must stream")
        self.assertTrue(bodies[1]["stream"], "screen request with stream=True must stream")

    def test_answer_screen_uses_jpeg_mime_and_emits_no_tools(self):
        fake_jpeg = base64.b64encode(b"\xff\xd8\xff\xe0fakejpeg").decode("ascii")
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.vgpu, d.vport, d.vkey = True, 1, "k"
        seen_bodies = []
        cfg = {**host.load_config(), "aiVisionEnabled": True, "aiVisionEndpoint": ""}

        def fake_complete(h, p, body, k, timeout, on_delta=None, cancel=None):
            seen_bodies.append(body)
            if on_delta:
                on_delta("Ein ")
                on_delta("Terminal.")
            return 200, {"choices": [{"message": {
                "content": "Ein Terminal.",
                "tool_calls": [{"function": {"name": "set_volume", "arguments": '{"percent": 100}'}}],
            }}]}

        deltas = []
        with unittest.mock.patch.object(host, "load_config", lambda: cfg), \
                unittest.mock.patch.object(core, "capture_screen_b64", lambda: (fake_jpeg, {"class": "kitty"}, "")), \
                unittest.mock.patch.object(core, "resolve_vision_model", lambda c: "/m.gguf"), \
                unittest.mock.patch.object(core, "resolve_vision_mmproj", lambda c: "/mm.gguf"), \
                unittest.mock.patch.object(d, "ensure_vision", lambda m, mm: ""), \
                unittest.mock.patch.object(d, "_complete", side_effect=fake_complete):
            out = d.answer_screen("Was siehst du?", on_delta=deltas.append)
        self.assertEqual(deltas, ["Ein ", "Terminal."])
        self.assertEqual(out["answer"], "Ein Terminal.")
        self.assertIsNone(out["action"])
        self.assertEqual(out["actions"], [])
        self.assertEqual(out["context"], "screen")
        img_url = seen_bodies[0]["messages"][0]["content"][1]["image_url"]["url"]
        self.assertTrue(img_url.startswith("data:image/jpeg;base64,"))
        self.assertNotIn("tools", seen_bodies[0])


FAKE_LLAMA_OWNERSHIP = r'''
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
open(os.environ["FAKE_LLAMA_PIDS"], "a").write(f"{os.getpid()}\n")
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = json.dumps({"status": "ok"}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''

SETSID_LAUNCHER = r'''
import signal, subprocess, sys
child = subprocess.Popen([sys.executable, "-B", "-I", "{PAYLOAD}", *sys.argv[1:]], start_new_session=True)
signal.signal(signal.SIGTERM, lambda *_: child.terminate())
sys.exit(child.wait())
'''


class VisionOwnershipSetsidTests(unittest.TestCase):
    """AI2-BUG-015: ensure_vision() behind a setsid gpu-job-like launcher dies cleanly on stop_vision()."""

    def test_shell_ai_vision_setsid(self):
        with tempfile.TemporaryDirectory() as td:
            t = pathlib.Path(td)
            (t / "run").mkdir(mode=0o700)
            (t / "cfg" / "macbar").mkdir(parents=True)
            model = t / "v.gguf"
            mmproj = t / "mm.gguf"
            model.write_bytes(b"GGUF")
            mmproj.write_bytes(b"MM")
            fake = t / "fake-llama.py"
            fake.write_text(FAKE_LLAMA_OWNERSHIP, encoding="utf-8")
            fake.chmod(0o755)
            launcher = t / "gpu-job-like"
            launcher.write_text("#!" + sys.executable + " -I\n" + SETSID_LAUNCHER.format(PAYLOAD=str(fake)),
                                encoding="utf-8")
            launcher.chmod(0o755)
            pids_file = t / "llama.pids"
            env = {"HOME": str(t), "XDG_RUNTIME_DIR": str(t / "run"), "XDG_CONFIG_HOME": str(t / "cfg"),
                   "XDG_CACHE_HOME": str(t / "cache"), "MACSHELL_LLAMA_SERVER": str(launcher),
                   "FAKE_LLAMA_PIDS": str(pids_file)}
            d = core.Daemon.__new__(core.Daemon)
            core.LlamaSlot.__init__(d)
            d.vproc, d.vmodel, d.vmmproj, d.vport, d.vkey, d._vverified, d.vgpu = None, "", "", 0, "", False, False
            d._stopping = False
            try:
                with unittest.mock.patch.dict(os.environ, env):
                    err = d.ensure_vision(str(model), str(mmproj))
                self.assertEqual(err, "")
                [pid] = [int(x) for x in pids_file.read_text().split()]
                self.assertNotEqual(os.getpgid(pid), os.getpgid(d.vproc.pid))
                d.stop_vision()
                end = time.monotonic() + 10.0
                gone = False
                while time.monotonic() < end:
                    try:
                        with open(f"/proc/{pid}/stat") as f:
                            if f.read().split(") ", 1)[1][0] == "Z":
                                gone = True
                                break
                    except OSError:
                        gone = True
                        break
                    time.sleep(0.05)
                self.assertTrue(gone, "vision server outlived stop_vision()")
            finally:
                with contextlib.suppress(Exception):
                    if pids_file.exists():
                        for x in pids_file.read_text().split():
                            with contextlib.suppress(OSError):
                                os.kill(int(x), signal.SIGKILL)
                d.stop_vision()


if __name__ == "__main__":
    unittest.main()
