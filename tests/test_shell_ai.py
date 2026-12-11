"""Tests for MacShell/assets/shell-ai.py: tool allowlist, reply parsing, local-only endpoints, idle unload."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "assets" / "shell-ai.py"
spec = importlib.util.spec_from_file_location("shell_ai", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

# Fake llama-server: answers /health and one chat completion with a tool call, records its pid.
FAKE_LLAMA = r'''
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
key = open(sys.argv[sys.argv.index("--api-key-file") + 1]).read().strip()
open(os.environ["FAKE_LLAMA_PID"], "w").write(str(os.getpid()))
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self.reply(200, {"status": "ok"})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer " + key:
            return self.reply(401, {})
        names = sorted(t["function"]["name"] for t in body["tools"])
        call = {"name": "set_volume", "arguments": json.dumps({"percent": 30})}
        self.reply(200, {"choices": [{"message": {"content": ",".join(names), "tool_calls": [{"function": call}]}}]})
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


class ToolAllowlist(unittest.TestCase):
    def test_unknown_tools_are_rejected(self):
        for name in ("run_shell", "rm", "sudo", "exec", "", None, 5, "set_volume "):
            self.assertIsNone(mod.validate_action(name, {}), name)

    def test_arguments_are_checked_and_clamped(self):
        self.assertEqual(mod.validate_action("set_volume", '{"percent": 250}'), {"tool": "set_volume", "args": {"percent": 100}})
        self.assertEqual(mod.validate_action("set_dnd", {"on": True}), {"tool": "set_dnd", "args": {"on": True}})
        bad = [("set_volume", {"percent": "30"}), ("set_volume", {"percent": True}), ("set_volume", {"percent": float("nan")}),
               ("set_volume", {"percent": 30, "cmd": "rm -rf ~"}), ("set_volume", "not json"), ("set_volume", [30]),
               ("set_volume", {}), ("set_dnd", {"on": 1}), ("set_appearance", {"mode": "; reboot"})]
        for name, args in bad:
            self.assertIsNone(mod.validate_action(name, args), (name, args))

    def test_every_tool_offered_to_the_model_is_in_the_allowlist(self):
        offered = {t["function"]["name"] for t in mod.openai_tools()}
        self.assertEqual(offered, set(mod.TOOLS))
        self.assertNotIn("run_shell", offered)


class ReplyParsing(unittest.TestCase):
    def msg(self, **m):
        return {"choices": [{"message": m}]}

    def test_native_tool_call(self):
        r = mod.parse_reply(self.msg(content="", tool_calls=[{"function": {"name": "set_volume", "arguments": '{"percent": 30}'}}]))
        self.assertEqual(r["action"], {"tool": "set_volume", "args": {"percent": 30}})
        self.assertEqual(r["refused"], "")

    def test_disallowed_tool_is_refused_without_action(self):
        r = mod.parse_reply(self.msg(content="", tool_calls=[{"function": {"name": "run_shell", "arguments": '{"cmd": "rm -rf ~"}'}}]))
        self.assertIsNone(r["action"])
        self.assertEqual(r["refused"], "run_shell")
        self.assertTrue(r["answer"])

    def test_json_call_in_text_is_understood(self):
        r = mod.parse_reply(self.msg(content='Sure. {"name": "set_appearance", "arguments": {"mode": "dark"}}'))
        self.assertEqual(r["action"], {"tool": "set_appearance", "args": {"mode": "dark"}})
        self.assertEqual(r["answer"], "Sure.")

    def test_garbage_reply(self):
        self.assertIsNone(mod.parse_reply({"choices": []})["action"])
        self.assertIsNone(mod.parse_reply({"choices": [{"message": "x"}]})["action"])

    def test_desktop_actions_go_back_to_the_shell_only_validated(self):
        d = mod.Daemon.__new__(mod.Daemon)
        out = d.finish({"answer": "", "action": {"tool": "set_volume", "args": {"percent": 30}}, "refused": ""})
        self.assertEqual(out["action"]["tool"], "set_volume")
        self.assertIsNone(d.finish({"answer": "no", "action": None, "refused": "run_shell"})["action"])


class Endpoints(unittest.TestCase):
    def test_loopback_only(self):
        self.assertEqual(mod.endpoint_ok("http://127.0.0.1:8080"), ("127.0.0.1", 8080))
        self.assertEqual(mod.endpoint_ok("http://localhost:11434/v1"), ("127.0.0.1", 11434))
        for url in ("http://192.168.1.5:8080", "https://api.openai.com", "http://127.0.0.1.evil.com:80",
                    "file:///etc/passwd", "http://[::ffff:8.8.8.8]:80", "http://127.0.0.1:99999", ""):
            self.assertIsNone(mod.endpoint_ok(url), url)


class Daemon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        self.run_dir, self.cfg, self.pidfile = t / "run", t / "cfg", t / "llama.pid"
        self.run_dir.mkdir(mode=0o700)
        (self.cfg / "macbar").mkdir(parents=True)
        self.model = t / "tiny.gguf"
        self.model.write_bytes(b"GGUF")
        llama = t / "llama-server"
        llama.write_text("#!" + sys.executable + " -I\n" + FAKE_LLAMA, encoding="utf-8")
        llama.chmod(0o755)
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(t), "XDG_RUNTIME_DIR": str(self.run_dir),
                    "XDG_CONFIG_HOME": str(self.cfg), "XDG_CACHE_HOME": str(t / "cache"),
                    "MACSHELL_LLAMA_SERVER": str(llama), "MACSHELL_SHELL_AI_IDLE": "1.5", "FAKE_LLAMA_PID": str(self.pidfile)}

    def tearDown(self):
        subprocess.run([sys.executable, "-I", str(SCRIPT), "stop"], env=self.env, capture_output=True, timeout=20)
        self.tmp.cleanup()

    def config(self, **cfg):
        (self.cfg / "macbar" / "spotlight-content.json").write_text(json.dumps(cfg), encoding="utf-8")

    def cli(self, *args):
        out = subprocess.run([sys.executable, "-I", str(SCRIPT), *args], env=self.env, capture_output=True,
                             text=True, timeout=60, check=True).stdout
        return json.loads(out)

    def alive(self, pid):
        try:
            with open(f"/proc/{pid}/stat") as f:
                return f.read().split(") ", 1)[1][0] != "Z"
        except OSError:
            return False

    def test_off_by_default_starts_nothing(self):
        r = self.cli("ask", "Stell die Lautstärke auf 30")
        self.assertEqual(r["error"], "disabled")
        time.sleep(0.3)
        self.assertEqual(list(self.run_dir.iterdir()), [])
        self.assertFalse(self.pidfile.exists())

    def test_ask_starts_the_model_and_idle_unloads_it(self):
        self.config(aiEnabled=True, aiModel=str(self.model))
        r = self.cli("ask", "Stell die Lautstärke auf 30")
        self.assertEqual(r["action"], {"tool": "set_volume", "args": {"percent": 30}})
        self.assertIn("set_volume", r["answer"])          # the fake echoes the tool names it was offered
        self.assertNotIn("run_shell", r["answer"])
        pid = int(self.pidfile.read_text())
        self.assertTrue(self.alive(pid))
        sock = self.run_dir / "macshell-shell-ai.sock"
        self.assertEqual(sock.stat().st_mode & 0o777, 0o600)
        end = time.monotonic() + 10
        while time.monotonic() < end and (self.alive(pid) or sock.exists()):
            time.sleep(0.1)
        self.assertFalse(self.alive(pid), "llama-server still running after the idle timeout")
        self.assertFalse(sock.exists())
        self.assertFalse((self.run_dir / "macshell-shell-ai.key").exists())

    def test_auto_model_uses_the_smallest_found_and_settings_keep_the_exact_path(self):
        models = pathlib.Path(self.tmp.name) / "models"
        (models / "a").mkdir(parents=True)
        (models / "b").mkdir()
        (models / "a" / "big.gguf").write_bytes(b"GGUF" * 64)
        (models / "b" / "small.gguf").write_bytes(b"GGUF")
        self.env["MACSHELL_MODELS_DIR"] = str(models)
        self.config(aiEnabled=True)
        self.assertEqual(self.cli("config")["aiModel"], "")
        self.assertEqual(self.cli("ask", "hallo")["action"]["tool"], "set_volume")   # Auto started a model
        self.cli("stop")
        # the Settings pop-up stores the exact path of a found model, or "" again for Auto
        for value in (str(models / "a" / "big.gguf"), "~/models/b/small.gguf", ""):
            subprocess.run([sys.executable, "-I", str(SCRIPT), "config-set", "aiModel", value], env=self.env, check=True,
                           capture_output=True, timeout=20)
            self.assertEqual(self.cli("config")["aiModel"], value)

    def test_auto_without_models_says_so(self):
        self.env["MACSHELL_MODELS_DIR"] = str(pathlib.Path(self.tmp.name) / "none")
        self.config(aiEnabled=True)
        self.assertEqual(self.cli("ask", "hallo")["error"], "no-model")
        self.assertFalse(self.pidfile.exists())

    def test_remote_endpoint_is_refused(self):
        self.config(aiEnabled=True, aiEndpoint="http://203.0.113.7:8080")
        r = self.cli("ask", "hallo")
        self.assertEqual(r["error"], "endpoint")
        self.assertFalse(self.pidfile.exists())


if __name__ == "__main__":
    unittest.main()
