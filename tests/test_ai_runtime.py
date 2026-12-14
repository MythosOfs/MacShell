"""Unit tests for MacShell/assets/ai_runtime.py: Stage-2 models and Stage-3 CPU launch flags."""

import importlib.util
import json
import os
import pathlib
import tempfile
import unittest

ASSETS = pathlib.Path(__file__).resolve().parent.parent / "MacShell" / "assets"
spec = importlib.util.spec_from_file_location("macshell_ai_runtime", ASSETS / "ai_runtime.py")
ai = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ai)

ENV_KEYS = (
    "MACSHELL_MODELS_DIR", "MACSHELL_AI_CONFIG", "MACSHELL_AI_TEXT_THREADS",
    "MACSHELL_AI_BATCH_THREADS", "MACSHELL_AI_EMBED_THREADS", "MACSHELL_AI_TEXT_CTX",
    "MACSHELL_AI_VISION_CTX", "MACSHELL_AI_EMBED_CTX", "MACSHELL_AI_IMAGE_MAX_TOKENS",
    "MACSHELL_AI_POOLING", "MACSHELL_AI_EMBED_BATCH", "MACSHELL_AI_STT_THREADS",
    "MACSHELL_AI_STT_NANO_THREADS", "MACSHELL_AI_NO_REPACK", "MACSHELL_AI_FLASH_ATTN",
    "MACSHELL_AI_CACHE_PROMPT", "MACSHELL_AI_STT_BACKEND", "XDG_CONFIG_HOME",
)


class Env:
    def __init__(self, **values):
        self.values = values
        self.old = {}

    def __enter__(self):
        for key in ENV_KEYS:
            self.old[key] = os.environ.get(key)
            os.environ.pop(key, None)
        os.environ["XDG_CONFIG_HOME"] = "/nonexistent-ai-runtime-test"
        os.environ.update(self.values)
        return self

    def __exit__(self, *exc):
        for key, value in self.old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def pair(flags, name):
    return flags[flags.index(name) + 1]


class CatalogTests(unittest.TestCase):
    def test_default_models_point_at_stage2_winners(self):
        self.assertTrue(ai.DEFAULT_MODELS["text"].endswith("Qwen3-4B-Instruct-2507-Q4_K_M.gguf"))
        self.assertTrue(ai.DEFAULT_MODELS["text_speed"].endswith("Qwen3.5-2B-Q4_K_M.gguf"))
        self.assertTrue(ai.DEFAULT_MODELS["vision"].endswith("Qwen3VL-2B-Instruct-Q4_K_M.gguf"))
        self.assertTrue(ai.DEFAULT_MODELS["vision_mmproj"].endswith("mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf"))
        self.assertTrue(ai.DEFAULT_MODELS["embedding"].endswith("jina-embeddings-v2-base-de-Q8_0.gguf"))
        self.assertTrue(ai.DEFAULT_MODELS["embedding_fallback"].endswith("embeddinggemma-300m-Q8_0.gguf"))
        self.assertTrue(ai.DEFAULT_MODELS["stt"].endswith("cohere-transcribe-2.0-Q4_K_M.gguf"))
        self.assertTrue(ai.DEFAULT_MODELS["stt_speed"].endswith("cohere-transcribe-2.0-nano-Q8_0.gguf"))

    def test_catalog_covers_all_four_roles(self):
        self.assertEqual({item["role"] for item in ai.CATALOG},
                         {ai.ROLE_TEXT, ai.ROLE_VISION, ai.ROLE_EMBED, ai.ROLE_STT})

    def test_default_model_path_is_under_the_models_root(self):
        with Env(MACSHELL_MODELS_DIR="/m/models"):
            expected = str(pathlib.Path("/m/models") / ai.DEFAULT_MODELS["text"])
            self.assertEqual(ai.default_model_path("text"), expected)
            self.assertEqual(ai.default_model_path("missing"), "")


class TextFlagsTests(unittest.TestCase):
    def test_defaults_are_the_verified_stage3_flags(self):
        with Env():
            flags = ai.text_server_flags()
        self.assertEqual(pair(flags, "-c"), "4096")
        self.assertIn("-nr", flags)
        self.assertEqual(pair(flags, "-fa"), "on")
        self.assertEqual(pair(flags, "-t"), str(min(6, ai.cpu_count())))
        self.assertEqual(pair(flags, "-tb"), str(min(8, ai.cpu_count())))
        self.assertIn("--cache-prompt", flags)
        self.assertNotIn("--device", flags)

    def test_cpu_only_adds_device_none(self):
        with Env():
            flags = ai.text_server_flags(cpu_only=True)
        self.assertEqual(pair(flags, "--device"), "none")

    def test_explicit_threads_and_overrides(self):
        with Env(MACSHELL_AI_TEXT_THREADS="3", MACSHELL_AI_BATCH_THREADS="5",
                 MACSHELL_AI_TEXT_CTX="2048", MACSHELL_AI_NO_REPACK="0",
                 MACSHELL_AI_CACHE_PROMPT="0"):
            flags = ai.text_server_flags(cpu_only=True)
            self.assertEqual(pair(flags, "-t"), "3")
            self.assertEqual(pair(flags, "-tb"), "5")
            self.assertEqual(pair(flags, "-c"), "2048")
            self.assertNotIn("-nr", flags)
            self.assertNotIn("--cache-prompt", flags)
            self.assertEqual(ai.text_server_flags(threads=2, batch=7, ctx=1024)[0:2], ["-c", "1024"])

    def test_completion_flags_have_no_server_only_flags(self):
        with Env():
            flags = ai.text_completion_flags()
        self.assertIn("-nr", flags)
        self.assertNotIn("--cache-prompt", flags)
        self.assertNotIn("--device", flags)

    def test_config_file_is_used_when_env_is_absent(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td) / "ai-runtime.json"
            cfg.write_text(json.dumps({"textThreads": 4, "batchThreads": 6, "textCtx": 8192,
                                       "noRepack": False, "cachePrompt": False}), encoding="utf-8")
            with Env(MACSHELL_AI_CONFIG=str(cfg)):
                flags = ai.text_server_flags()
        self.assertEqual(pair(flags, "-t"), "4")
        self.assertEqual(pair(flags, "-tb"), "6")
        self.assertEqual(pair(flags, "-c"), "8192")
        self.assertNotIn("-nr", flags)
        self.assertNotIn("--cache-prompt", flags)


class VisionFlagsTests(unittest.TestCase):
    def test_image_token_cap_and_cpu_only_defaults(self):
        with Env():
            flags = ai.vision_server_flags()
        self.assertEqual(pair(flags, "--image-max-tokens"), "256")
        self.assertEqual(pair(flags, "-c"), "4096")
        self.assertIn("-nr", flags)
        self.assertEqual(pair(flags, "--device"), "none")

    def test_image_token_override(self):
        with Env(MACSHELL_AI_IMAGE_MAX_TOKENS="192"):
            self.assertEqual(pair(ai.vision_server_flags(), "--image-max-tokens"), "192")
        self.assertEqual(pair(ai.vision_server_flags(max_tokens=384), "--image-max-tokens"), "384")


class EmbeddingFlagsTests(unittest.TestCase):
    def test_pooling_mean_batch_and_cpu_only(self):
        with Env():
            flags = ai.embedding_server_flags()
            self.assertEqual(pair(flags, "--pooling"), "mean")
            self.assertEqual(pair(flags, "-t"), str(min(8, ai.cpu_count())))
            self.assertEqual(pair(flags, "-c"), "2048")
            self.assertIn("--embedding", flags)
            self.assertEqual(pair(flags, "--device"), "none")
            self.assertEqual(ai.embedding_batch(), 32)

    def test_overrides(self):
        with Env(MACSHELL_AI_POOLING="cls", MACSHELL_AI_EMBED_BATCH="64",
                 MACSHELL_AI_EMBED_THREADS="2"):
            flags = ai.embedding_server_flags()
            self.assertEqual(pair(flags, "--pooling"), "cls")
            self.assertEqual(pair(flags, "-t"), "2")
            self.assertEqual(ai.embedding_batch(), 64)


class SttFlagsTests(unittest.TestCase):
    def test_defaults_use_up_to_ten_threads_on_cpu(self):
        with Env():
            flags = ai.stt_flags()
            self.assertEqual(pair(flags, "--threads"), str(min(10, ai.cpu_count())))
            self.assertEqual(pair(flags, "--backend"), "cpu")
            nano = ai.stt_flags(nano=True)
            self.assertEqual(pair(nano, "--threads"), str(min(8, ai.cpu_count())))

    def test_threads_and_backend_overrides(self):
        with Env(MACSHELL_AI_STT_THREADS="4", MACSHELL_AI_STT_NANO_THREADS="3",
                 MACSHELL_AI_STT_BACKEND="off"):
            flags = ai.stt_flags()
            self.assertEqual(pair(flags, "--threads"), "4")
            self.assertNotIn("--backend", flags)
            self.assertEqual(pair(ai.stt_flags(nano=True), "--threads"), "3")


if __name__ == "__main__":
    unittest.main()
