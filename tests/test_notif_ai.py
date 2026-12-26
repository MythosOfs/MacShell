"""Unit tests for assets/notif-ai.py: parsers, graceful fallback and the idle-stopping daemon (no model needed)."""

import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "assets" / "notif-ai.py"


def load_module():
    spec = importlib.util.spec_from_file_location("macshell_notif_ai", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


nai = load_module()


class ParserTests(unittest.TestCase):
    def test_summary_strips_bullets_labels_quotes(self):
        self.assertEqual(nai.parse_summary("- Summary: 3 messages about the release\nmore"),
                         "3 messages about the release")
        self.assertEqual(nai.parse_summary('"Anna: are we still on?"'), "Anna: are we still on?")
        self.assertEqual(nai.parse_summary("\n\n  •  Two pings from Ben  "), "Two pings from Ben")
        self.assertEqual(nai.parse_summary(""), "")

    def test_summary_is_single_line_and_bounded(self):
        text = "  " + "x" * 300
        out = nai.parse_summary(text, limit=20)
        self.assertEqual(len(out), 20)
        self.assertNotIn("\n", out)

    def test_triage_levels(self):
        self.assertEqual(nai.parse_triage("urgent"), "urgent")
        self.assertEqual(nai.parse_triage("Urgent - deadline in 10 minutes"), "urgent")
        self.assertEqual(nai.parse_triage("dringend"), "urgent")
        self.assertEqual(nai.parse_triage("not urgent, just a newsletter"), "normal")
        self.assertEqual(nai.parse_triage("low: marketing"), "low")
        self.assertEqual(nai.parse_triage("werbung"), "low")
        self.assertEqual(nai.parse_triage("normal"), "normal")
        self.assertEqual(nai.parse_triage(""), "normal")
        self.assertEqual(nai.parse_triage("banana"), "normal")

    def test_replies_clean_dedupe_and_cap(self):
        text = "1. Sure, sounds good\n2. Sure, sounds good\n- On my way!\nReply 3: Call you later\n"
        self.assertEqual(nai.parse_replies(text), ["Sure, sounds good", "On my way!", "Call you later"])
        self.assertEqual(nai.parse_replies("Only one reply"), ["Only one reply"])
        self.assertEqual(nai.parse_replies("", max_n=3), [])
        long = "word " * 60
        self.assertLessEqual(len(nai.parse_replies(long)[0]), 80)


class ModelResolutionTests(unittest.TestCase):
    def test_prefers_lfm2_then_smallest(self):
        models = [{"name": "Qwen2.5-3B", "path": "/m/qwen.gguf"},
                  {"name": "LFM2-1.2B-Q4_K_M", "path": "/m/lfm.gguf"}]
        self.assertEqual(nai.resolve_model({"notifAiModel": ""}, models), "/m/lfm.gguf")
        self.assertEqual(nai.resolve_model({"notifAiModel": ""}, [models[0]]), "/m/qwen.gguf")
        self.assertEqual(nai.resolve_model({"notifAiModel": ""}, []), "")

    def test_explicit_missing_path_is_empty(self):
        self.assertEqual(nai.resolve_model({"notifAiModel": "/does/not/exist.gguf"}, []), "")

    def test_recommended_stage2_text_winner_wins_when_present(self):
        with tempfile.TemporaryDirectory() as td:
            winner = Path(td) / nai.AI_RUNTIME.DEFAULT_MODELS["text"]
            winner.parent.mkdir(parents=True)
            winner.write_bytes(b"GGUF")
            old = os.environ.get("MACSHELL_MODELS_DIR")
            os.environ["MACSHELL_MODELS_DIR"] = td
            try:
                self.assertEqual(nai.resolve_model({"notifAiModel": ""}), str(winner))
            finally:
                if old is None:
                    os.environ.pop("MACSHELL_MODELS_DIR", None)
                else:
                    os.environ["MACSHELL_MODELS_DIR"] = old


class LaunchCommandTests(unittest.TestCase):
    def test_cmd_carries_stage3_cpu_flags(self):
        with mock.patch.dict(os.environ, {"MACSHELL_AI_CONFIG": "/nonexistent-ai-runtime-test"}):
            cmd = nai.build_cmd("/m.gguf", 1234, Path("/k"))
        self.assertEqual(cmd[cmd.index("-ngl") + 1], "0")
        self.assertEqual(cmd[cmd.index("-c") + 1], "4096")
        self.assertIn("-nr", cmd)
        self.assertIn("--cache-prompt", cmd)
        self.assertEqual(cmd[cmd.index("-tb") + 1], str(nai.AI_RUNTIME.batch_threads()))
        self.assertEqual(cmd[cmd.index("--device") + 1], "none")


class FallbackTests(unittest.TestCase):
    def test_disabled_returns_disabled(self):
        d = nai.NotifDaemon()
        with mock.patch.object(nai, "config", return_value={"notifAiEnabled": False}):
            self.assertEqual(d.handle({"op": "summary", "app": "Discord",
                                       "items": [{"summary": "a", "body": "b"}]}),
                             {"ok": False, "error": "disabled"})

    def test_missing_model_does_not_start_server(self):
        d = nai.NotifDaemon()
        cfg = {"notifAiEnabled": True, "notifAiModel": "/nope/model.gguf", "notifAiIdleSec": 60}
        with mock.patch.object(nai, "config", return_value=cfg):
            res = d.handle({"op": "replies", "app": "Signal", "summary": "hi", "body": "there"})
        self.assertEqual(res["ok"], False)
        self.assertEqual(res["error"], "no-model")
        self.assertIsNone(d.proc)

    def test_bad_requests(self):
        d = nai.NotifDaemon()
        self.assertEqual(d.handle({"op": "nope"})["ok"], False)
        self.assertEqual(d.handle("not-a-dict")["ok"], False)


class DaemonLifetimeTests(unittest.TestCase):
    """The daemon must not linger (zombie) once it has been idle."""

    def test_idle_daemon_exits_and_removes_socket(self):
        with tempfile.TemporaryDirectory() as cfg_home, tempfile.TemporaryDirectory() as rt:
            os.chmod(rt, stat.S_IRWXU)
            cfg_dir = Path(cfg_home) / "macbar"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "spotlight-content.json").write_text(json.dumps({"notifAiEnabled": False}))
            env = dict(os.environ, XDG_CONFIG_HOME=cfg_home, XDG_RUNTIME_DIR=rt,
                       MACSHELL_NOTIF_AI_IDLE="1", PYTHONDONTWRITEBYTECODE="1")
            proc = subprocess.Popen([sys.executable, "-B", "-I", str(SCRIPT), "serve"], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                sock = Path(rt) / nai.SOCK_NAME
                deadline = time.monotonic() + (5 if STRICT_TIMING else 30)
                while time.monotonic() < deadline and not sock.exists() and proc.poll() is None:
                    time.sleep(0.05)
                self.assertIsNone(proc.poll(), "daemon exited before becoming ready")
                try:
                    proc.wait(timeout=6 if STRICT_TIMING else 30)
                except subprocess.TimeoutExpired:
                    self.fail("idle daemon did not exit")
                self.assertFalse(sock.exists(), "socket left behind after idle exit")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(5)


if __name__ == "__main__":
    unittest.main()
