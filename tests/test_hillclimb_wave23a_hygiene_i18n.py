"""Hillclimb Wave 23A (Item 546): AI-BUG-010 chat-model discovery, gate signal cleanup plumbing."""
from __future__ import annotations

import importlib.util
import os
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
CORE = ROOT / "MacShell" / "assets" / "ai_core.py"
spec = importlib.util.spec_from_file_location("ai_core_hygiene", CORE)
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)


class ChatModelDropdownTest(unittest.TestCase):
    """AI-BUG-010: find_models offers chat GGUFs only and keeps the recommended text model in the list."""

    def test_router_embedding_vision_and_stt_are_not_chat_models(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            files = [
                root / "shell-ai-tiny" / "phase2d_orpo-Q4_K_M.gguf",
                root / "router-small" / "tiny-router-Q4_K_M.gguf",
                root / "r2" / "text" / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
                root / "r2" / "text" / "Qwen3.5-2B-Q4_K_M.gguf",
                root / "gemma-4-E2B-it" / "gemma-4-E2B-it-Q4_0.gguf",
                root / "r2" / "embed" / "jina-embeddings-v2-base-de-Q8_0.gguf",
                root / "e5" / "multilingual-e5-small.gguf",
                root / "r2" / "vision" / "Qwen3VL-4B-Instruct-Q4_K_M.gguf",
                root / "r2" / "stt" / "cohere-transcribe-2.0-Q4_K_M.gguf",
            ]
            for i, f in enumerate(files):
                f.parent.mkdir(parents=True, exist_ok=True)
                # make the router/embedding files smaller: old code sorted by size and dropped the recommended model at 12
                f.write_bytes(b"G" * (20 + i))
            old = os.environ.get("MACSHELL_MODELS_DIR")
            os.environ["MACSHELL_MODELS_DIR"] = str(root)
            try:
                found = core.find_models()
                names = [m["name"] for m in found]
                self.assertEqual(names, [
                    "Qwen3-4B-Instruct-2507-Q4_K_M", "Qwen3.5-2B-Q4_K_M", "gemma-4-E2B-it-Q4_0",
                ])
                remaining = "\n".join(names).lower()
                for bad in ("router", "orpo", "tiny", "embedding", "e5-small", "qwen3vl", "cohere"):
                    self.assertNotIn(bad, remaining)
            finally:
                if old is None:
                    os.environ.pop("MACSHELL_MODELS_DIR", None)
                else:
                    os.environ["MACSHELL_MODELS_DIR"] = old

    def test_recommended_text_model_stays_past_the_twelve_item_cap(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            rel = "macshell-ai-bench/r2/text/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
            winner = root / rel
            winner.parent.mkdir(parents=True, exist_ok=True)
            winner.write_bytes(b"W" * 5000)
            for i in range(14):
                f = root / f"chat-{i:02d}" / f"chat-{i:02d}-Q4_K_M.gguf"
                f.parent.mkdir(parents=True)
                f.write_bytes(b"C" * (10 + i))
            old = os.environ.get("MACSHELL_MODELS_DIR")
            os.environ["MACSHELL_MODELS_DIR"] = str(root)
            try:
                found = core.find_models()
                self.assertLessEqual(len(found), 12)
                self.assertEqual(found[0]["path"], str(winner), "recommended text model is listed first, never truncated")
            finally:
                if old is None:
                    os.environ.pop("MACSHELL_MODELS_DIR", None)
                else:
                    os.environ["MACSHELL_MODELS_DIR"] = old


class GateCleanupTest(unittest.TestCase):
    def test_check_sh_has_signal_cleanup_without_group_zero_kill(self):
        sh = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")
        self.assertIn("cleanup() {", sh)
        self.assertIn("trap cleanup EXIT", sh)
        self.assertIn("INT", sh)
        self.assertIn("TERM", sh)
        self.assertIn('kill -TERM -- "-$pid"', sh)
        self.assertIn("setsid bash -c", sh)
        self.assertNotIn("kill " + "0", sh)

    def test_perf_010_hardening_uses_100_windows_and_deterministic_counts(self):
        t = (ROOT / "tests" / "test_hillclimb_wave4_dock.mjs").read_text(encoding="utf-8")
        self.assertIn("const N = 100, ENTRIES = 400, REBUILDS = 250", t)
        self.assertIn("assert.equal(oldLookups, REBUILDS * N", t)
        self.assertIn("assert.equal(newLookups, 0", t)
        self.assertIn("before / after >= 5", t)


if __name__ == "__main__":
    unittest.main()
