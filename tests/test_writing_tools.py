"""Tests for MacShell/assets/writing-tools.py: prompts, modes, selection fallback, local endpoint gate, process cleanup."""
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "assets" / "writing-tools.py"
spec = importlib.util.spec_from_file_location("writing_tools", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# Fake CPU llama-server: answers /health and streams one short rewrite. Records pid, argv and the chat body.
FAKE_LLAMA = r'''
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
key = open(sys.argv[sys.argv.index("--api-key-file") + 1]).read().strip()
open(os.environ["FAKE_WRITING_PID"], "w").write(str(os.getpid()))
if os.environ.get("FAKE_WRITING_ARGS"):
    open(os.environ["FAKE_WRITING_ARGS"], "w").write(json.dumps(sys.argv))
REPLY = os.environ.get("FAKE_WRITING_REPLY", "Ein besserer Text.")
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
        if os.environ.get("FAKE_WRITING_BODY"):
            open(os.environ["FAKE_WRITING_BODY"], "w").write(json.dumps(body))
        if not body.get("stream"):
            return self.reply(200, {"choices": [{"message": {"content": REPLY}}]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in (REPLY[:7], REPLY[7:]):
            if piece:
                chunk = {"choices": [{"delta": {"content": piece}}]}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
                self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


class ModesAndPrompts(unittest.TestCase):
    def test_every_mode_builds_messages(self):
        self.assertEqual(set(mod.MODES), set(mod.MODE_PROMPTS))
        for mode in mod.MODES:
            instr = "ins Englische" if mode == "custom" else ""
            msgs = mod.build_messages(mode, "Hallo Welt.", instr)
            self.assertEqual([m["role"] for m in msgs], ["system", "user"])
            self.assertTrue(msgs[0]["content"])
            self.assertIn("Hallo Welt.", msgs[1]["content"])

    def test_unknown_mode_and_empty_text_are_rejected(self):
        with self.assertRaises(mod.RewriteError):
            mod.build_messages("translate-x", "Hallo")
        with self.assertRaises(mod.RewriteError):
            mod.build_messages("concise", "   ")

    def test_custom_mode_requires_an_instruction(self):
        with self.assertRaises(mod.RewriteError):
            mod.build_messages("custom", "Hallo")
        msgs = mod.build_messages("custom", "Hallo", "Mach daraus eine Frage.")
        # user instructions never enter the system role; the task opens the user message.
        self.assertEqual(msgs[0]["content"], mod.COMMON_SYSTEM)
        self.assertNotIn("Mach daraus eine Frage.", msgs[0]["content"])
        self.assertIn("Mach daraus eine Frage.", msgs[1]["content"])
        self.assertTrue(msgs[1]["content"].endswith("Text:\nHallo"))

    def test_extra_instruction_reaches_the_user_turn(self):
        msgs = mod.build_messages("professional", "Hallo", "Für eine E-Mail.")
        self.assertIn("Für eine E-Mail.", msgs[1]["content"])

    def test_translate_target_follows_the_source_language(self):
        de_msgs = mod.build_messages("translate", "Das ist ein deutscher Text und er ist gut.")
        en_msgs = mod.build_messages("translate", "This is an English text and it is good.")
        self.assertEqual(de_msgs[0]["content"], mod.COMMON_SYSTEM)
        self.assertEqual(en_msgs[0]["content"], mod.COMMON_SYSTEM)
        self.assertIn("Zielsprache: Englisch", de_msgs[1]["content"])
        self.assertIn("Zielsprache: Deutsch", en_msgs[1]["content"])
        # the instruction stays at the end of the user turn, never in the system role
        self.assertTrue(de_msgs[1]["content"].endswith("Gib nur die Übersetzung ins Englische aus."))
        self.assertTrue(en_msgs[1]["content"].endswith("Gib nur die Übersetzung ins Deutsche aus."))

    def test_modes_have_distinct_instructions(self):
        seen = {mod.MODE_PROMPTS[m] for m in mod.MODES}
        self.assertEqual(len(seen), len(mod.MODES))


class OutputCleaning(unittest.TestCase):
    def test_think_blocks_and_fences_are_stripped(self):
        self.assertEqual(mod.clean_output("<think>secret</think>Hallo"), "Hallo")
        self.assertEqual(mod.clean_output("```text\nHallo Welt\n```"), "Hallo Welt")
        self.assertEqual(mod.clean_output("  Hallo  "), "Hallo")
        self.assertEqual(mod.clean_output(None), "")

    def test_control_characters_are_removed(self):
        self.assertEqual(mod.clean_text("A\x00B\x1fC", 10), "ABC")

    def test_parse_reply_reads_the_message(self):
        self.assertEqual(mod.parse_reply({"choices": [{"message": {"content": "Hi"}}]}), "Hi")
        self.assertEqual(mod.parse_reply({"choices": []}), "")


class Configuration(unittest.TestCase):
    def test_default_model_never_hardcodes_a_user_name(self):
        path = mod.resolve_model("")
        self.assertTrue(path.endswith("macshell-ai-bench/r2/text/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"))
        self.assertTrue(path.startswith(str(pathlib.Path.home())))

    def test_environment_and_explicit_model_overrides(self):
        with tempfile.TemporaryDirectory() as td:
            old = {k: os_environ(k) for k in ("MACSHELL_MODELS_DIR", "MACSHELL_WRITING_MODEL")}
            try:
                os_environ_set("MACSHELL_MODELS_DIR", td)
                self.assertEqual(mod.resolve_model(""), str(pathlib.Path(td) / mod.DEFAULT_MODEL_REL))
                self.assertEqual(mod.resolve_model("~/x.gguf"), str(pathlib.Path.home() / "x.gguf"))
                os_environ_set("MACSHELL_WRITING_MODEL", "~/y.gguf")
                self.assertEqual(mod.resolve_model(""), str(pathlib.Path.home() / "y.gguf"))
            finally:
                restore_env(old)

    def test_only_loopback_endpoints_are_accepted(self):
        self.assertEqual(mod.endpoint_ok("http://127.0.0.1:8088"), ("127.0.0.1", 8088))
        self.assertEqual(mod.endpoint_ok("http://localhost:8088/v1"), ("127.0.0.1", 8088))
        for url in ("http://192.168.1.2:8088", "https://api.example.com", "http://127.0.0.1.evil.com",
                    "file:///etc/passwd", ""):
            self.assertIsNone(mod.endpoint_ok(url), url)


class LlamaCommand(unittest.TestCase):
    def test_cpu_only_flags(self):
        old_cfg = os_environ("MACSHELL_AI_CONFIG")
        os_environ_set("MACSHELL_AI_CONFIG", "/nonexistent-ai-runtime-test")
        try:
            with tempfile.TemporaryDirectory() as td:
                cmd = mod.build_llama_cmd("/m.gguf", 1234, pathlib.Path(td) / "k", server="/fake/llama", threads=4)
            self.assertEqual(cmd[0], "/fake/llama")
            self.assertIn("-ngl", cmd)
            self.assertEqual(cmd[cmd.index("-ngl") + 1], "0")
            self.assertNotIn("99", [cmd[cmd.index("-ngl") + 1]])
            self.assertEqual(cmd[cmd.index("-t") + 1], "4")
            self.assertEqual(cmd[cmd.index("-tb") + 1], str(mod.AI_RUNTIME.batch_threads()))
            self.assertIn("-nr", cmd)
            self.assertEqual(cmd[cmd.index("-c") + 1], "4096")
            self.assertIn("--cache-prompt", cmd)
            self.assertEqual(cmd[cmd.index("--device") + 1], "none")
            self.assertEqual(cmd[cmd.index("--alias") + 1], "macshell-writing-tools")
            self.assertIn("--api-key-file", cmd)
        finally:
            import os
            if old_cfg is None:
                os.environ.pop("MACSHELL_AI_CONFIG", None)
            else:
                os.environ["MACSHELL_AI_CONFIG"] = old_cfg


class Selection(unittest.TestCase):
    def run_with(self, results):
        calls = []
        seq = iter(results)

        def fake(argv, **kwargs):
            calls.append(list(argv))
            return next(seq)
        return mod.read_selection(fake), calls

    @staticmethod
    def proc(code, out):
        return subprocess.CompletedProcess([], code, out, "")

    def test_primary_selection_wins(self):
        out, calls = self.run_with([self.proc(0, "markierter Text\n")])
        self.assertEqual(out, {"ok": True, "text": "markierter Text", "source": "primary"})
        self.assertEqual(calls[0], ["wl-paste", "-p", "--no-newline"])

    def test_clipboard_is_the_fallback(self):
        out, calls = self.run_with([self.proc(1, ""), self.proc(0, "aus der Zwischenablage")])
        self.assertEqual(out["text"], "aus der Zwischenablage")
        self.assertEqual(out["source"], "clipboard")
        self.assertEqual(calls[1], ["wl-paste", "--no-newline"])

    def test_empty_selection_is_not_an_error(self):
        out, _ = self.run_with([self.proc(1, ""), self.proc(1, "")])
        self.assertEqual(out, {"ok": True, "text": "", "source": ""})


def os_environ(key):
    import os
    return os.environ.get(key)


def os_environ_set(key, value):
    import os
    os.environ[key] = value


def restore_env(old):
    import os
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


class DaemonLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        self.run_dir, self.cfg = t / "run", t / "cfg"
        self.run_dir.mkdir(mode=0o700)
        (self.cfg / "macbar").mkdir(parents=True)
        self.model = t / "model.gguf"
        self.model.write_bytes(b"GGUF")
        llama = t / "llama-server"
        llama.write_text("#!" + sys.executable + " -I\n" + FAKE_LLAMA, encoding="utf-8")
        llama.chmod(0o755)
        self.pidfile = t / "llama.pid"
        self.bodyfile = t / "body.json"
        self.argfile = t / "args.json"
        self.env = {
            "PATH": "/usr/bin:/bin", "HOME": str(t), "XDG_RUNTIME_DIR": str(self.run_dir),
            "XDG_CONFIG_HOME": str(self.cfg), "XDG_CACHE_HOME": str(t / "cache"),
            "MACSHELL_LLAMA_SERVER": str(llama), "MACSHELL_WRITING_IDLE": "1.5",
            "FAKE_WRITING_PID": str(self.pidfile), "FAKE_WRITING_BODY": str(self.bodyfile),
            "FAKE_WRITING_ARGS": str(self.argfile),
        }

    def tearDown(self):
        subprocess.run([sys.executable, "-I", str(SCRIPT), "stop"], env=self.env, capture_output=True, timeout=20)
        self.tmp.cleanup()

    def config(self, **cfg):
        (self.cfg / "macbar" / "writing-tools.json").write_text(json.dumps(cfg), encoding="utf-8")

    def cli(self, *args):
        out = subprocess.run([sys.executable, "-I", str(SCRIPT), *args], env=self.env, capture_output=True,
                             text=True, timeout=120, check=True).stdout
        return json.loads(out)

    def alive(self, pid):
        try:
            with open(f"/proc/{pid}/stat") as f:
                return f.read().split(") ", 1)[1][0] != "Z"
        except OSError:
            return False

    def test_rewrite_streams_and_idle_unloads_the_model(self):
        self.config(enabled=True, model=str(self.model), idleSec=30)
        r = self.cli("rewrite", "professional", "hallo welt, bitte besser")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["text"], "Ein besserer Text.")
        self.assertEqual(r["mode"], "professional")
        self.assertTrue(self.pidfile.exists())
        pid = int(self.pidfile.read_text())
        self.assertTrue(self.alive(pid))
        # the request reached the model with the mode's system prompt and the selection
        body = json.loads(self.bodyfile.read_text())
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertEqual(body["messages"][0]["content"], mod.COMMON_SYSTEM)
        user = body["messages"][1]["content"]
        self.assertTrue(user.endswith("Text:\nhallo welt, bitte besser"))
        self.assertIn("professionell", user.lower())
        self.assertIn("hallo welt", user)
        # CPU-only: no GPU layers
        args = json.loads(self.argfile.read_text())
        self.assertEqual(args[args.index("-ngl") + 1], "0")
        # idle timeout takes llama-server and the socket with it
        sock = self.run_dir / "macshell-writing-tools.sock"
        self.assertEqual(sock.stat().st_mode & 0o777, 0o600)
        end = time.monotonic() + (12 if STRICT_TIMING else 30)
        while time.monotonic() < end and (self.alive(pid) or sock.exists()):
            time.sleep(0.1)
        self.assertFalse(self.alive(pid), "llama-server still running after the idle timeout")
        self.assertFalse(sock.exists())
        self.assertFalse((self.run_dir / "macshell-writing-tools.key").exists())

    def test_stop_kills_the_model_process(self):
        self.config(enabled=True, model=str(self.model), idleSec=300)
        self.cli("rewrite", "concise", "hallo")
        pid = int(self.pidfile.read_text())
        self.assertTrue(self.alive(pid))
        self.cli("stop")
        end = time.monotonic() + (6 if STRICT_TIMING else 20)
        while time.monotonic() < end and self.alive(pid):
            time.sleep(0.1)
        self.assertFalse(self.alive(pid))

    def test_missing_model_is_a_clean_error_without_a_process(self):
        self.config(enabled=True, model="")
        self.env["MACSHELL_MODELS_DIR"] = str(pathlib.Path(self.tmp.name) / "empty")
        r = self.cli("rewrite", "concise", "hallo")
        self.assertEqual(r["error"], "no-model")
        self.assertFalse(self.pidfile.exists())
        # the daemon may exist briefly, but it never starts a model and unloads itself
        sock = self.run_dir / "macshell-writing-tools.sock"
        end = time.monotonic() + (6 if STRICT_TIMING else 20)
        while time.monotonic() < end and sock.exists():
            time.sleep(0.1)
        self.assertFalse(sock.exists())
        self.assertFalse(self.pidfile.exists())

    def test_remote_endpoint_is_refused(self):
        self.config(enabled=True, model=str(self.model), endpoint="http://203.0.113.7:8088")
        r = self.cli("rewrite", "concise", "hallo")
        self.assertEqual(r["error"], "endpoint")
        self.assertFalse(self.pidfile.exists())

    def test_disabled_starts_nothing(self):
        self.config(enabled=False, model=str(self.model))
        r = self.cli("rewrite", "concise", "hallo")
        self.assertEqual(r["error"], "disabled")
        self.assertFalse(self.pidfile.exists())

    def test_config_roundtrip_stores_the_exact_path(self):
        self.cli("config-set", "enabled", "true")
        self.cli("config-set", "model", "~/models/x.gguf")
        cfg = self.cli("config")
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["model"], "~/models/x.gguf")
        self.assertTrue(cfg["modelPath"].endswith("/models/x.gguf"))


if __name__ == "__main__":
    unittest.main()
