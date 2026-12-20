"""Verified CPU-only launch flags and default models for MacShell's local AI roles.

Roles and winners come from the Stage-2 selection and Stage-3 runtime benchmark (2026-12-14):
text (writing, notifications, summaries), vision (screen QA), embeddings (semantic index) and
speech-to-text (live transcription). Every value can be overridden with MACSHELL_AI_* env vars or
~/.config/macbar/ai-runtime.json, so a user without the benchmark files keeps the old defaults.
"""

from __future__ import annotations

import os

ROLE_TEXT = "text"
ROLE_VISION = "vision"
ROLE_EMBED = "embedding"
ROLE_STT = "stt"

DEFAULT_MODELS = {
    "text": "macshell-ai-bench/r2/text/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
    "text_speed": "macshell-ai-bench/r2/text/Qwen3.5-2B-Q4_K_M.gguf",
    "text_mtp": "gemma-4-E2B-it/gemma-4-E2B-it-Q4_0.gguf",
    "vision": "macshell-ai-bench/vision/Qwen3VL-2B-Instruct-Q4_K_M.gguf",
    "vision_mmproj": "macshell-ai-bench/vision/mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf",
    "vision_quality": "macshell-ai-bench/r2/vision/Qwen3VL-4B-Instruct-Q4_K_M.gguf",
    "vision_quality_mmproj": "macshell-ai-bench/r2/vision/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf",
    "embedding": "macshell-ai-bench/r2/embed/jina-embeddings-v2-base-de-Q8_0.gguf",
    "embedding_fallback": "macshell-ai-bench/embed/embeddinggemma-300m-Q8_0.gguf",
    "stt": "macshell-ai-bench/stt/cohere-transcribe-2.0-Q4_K_M.gguf",
    "stt_speed": "macshell-ai-bench/stt/cohere-transcribe-2.0-nano-Q8_0.gguf",
}

# Stage-2 winners and their measured role. role=key into DEFAULT_MODELS.
CATALOG = (
    {"role": ROLE_TEXT, "key": "text", "name": "Qwen3-4B-Instruct-2507", "note": "writing, notif, summaries"},
    {"role": ROLE_TEXT, "key": "text_speed", "name": "Qwen3.5-2B", "note": "speed option"},
    {"role": ROLE_TEXT, "key": "text_mtp", "name": "Gemma 4 E2B + MTP", "note": "ultra-fast GPU MTP option"},
    {"role": ROLE_VISION, "key": "vision", "name": "Qwen3-VL-2B-Instruct", "note": "screen QA"},
    {"role": ROLE_VISION, "key": "vision_quality", "name": "Qwen3-VL-4B-Instruct", "note": "quality option"},
    {"role": ROLE_EMBED, "key": "embedding", "name": "jina-embeddings-v2-base-de", "note": "semantic index"},
    {"role": ROLE_EMBED, "key": "embedding_fallback", "name": "EmbeddingGemma-300m", "note": "multilingual fallback"},
    {"role": ROLE_STT, "key": "stt", "name": "Cohere Transcribe 2.0", "note": "dictation/notes"},
    {"role": ROLE_STT, "key": "stt_speed", "name": "Cohere Transcribe 2.0 Nano", "note": "speed option"},
)


def _home() -> str:
    return os.environ.get("HOME") or os.path.expanduser("~")


def model_root():
    root = os.environ.get("MACSHELL_MODELS_DIR")
    if root:
        return root
    import posixpath
    return posixpath.join(_home(), "models") if os.name == "posix" else os.path.join(_home(), "models")


def default_model_path(key: str) -> str:
    rel = DEFAULT_MODELS.get(key)
    if not rel:
        return ""
    return os.path.join(str(model_root()), rel)


def _config_path() -> str:
    override = os.environ.get("MACSHELL_AI_CONFIG")
    if override:
        return os.path.expanduser(override)
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_home(), ".config")
    return os.path.join(base, "macbar", "ai-runtime.json")


_SETTINGS = None                       # ((path, inode, size, mtime_ns), parsed settings)


def settings() -> dict:
    """The parsed ai-runtime.json. One flag build reads ~7 values; a stat decides whether the file changed, so it is
    opened and parsed once per change instead of once per value. Callers must not mutate the returned dict."""
    global _SETTINGS
    path = _config_path()
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (path, st.st_ino, st.st_size, st.st_mtime_ns)
    cached = _SETTINGS
    if cached is not None and cached[0] == key:
        return cached[1]
    try:
        import json
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    value = raw if isinstance(raw, dict) else {}
    _SETTINGS = (key, value)
    return value


def _value(key: str, env: str, default):
    value = os.environ.get(env)
    if value is None or value == "":
        value = settings().get(key)
    return default if value is None or value == "" else value


def _int(key: str, env: str, default: int, low: int, high: int) -> int:
    try:
        value = int(_value(key, env, default))
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _bool(key: str, env: str, default: bool) -> bool:
    value = _value(key, env, default)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _str(key: str, env: str, default: str) -> str:
    return str(_value(key, env, default)).strip()


def cpu_count() -> int:
    return max(1, int(os.cpu_count() or 1))


def text_threads() -> int:
    return _int("textThreads", "MACSHELL_AI_TEXT_THREADS", min(6, cpu_count()), 1, 256)


def batch_threads() -> int:
    return _int("batchThreads", "MACSHELL_AI_BATCH_THREADS", min(8, cpu_count()), 1, 256)


def embed_threads() -> int:
    return _int("embedThreads", "MACSHELL_AI_EMBED_THREADS", min(8, cpu_count()), 1, 256)


def stt_threads(nano: bool = False) -> int:
    if nano:
        return _int("sttNanoThreads", "MACSHELL_AI_STT_NANO_THREADS", min(8, cpu_count()), 1, 256)
    return _int("sttThreads", "MACSHELL_AI_STT_THREADS", min(10, cpu_count()), 1, 256)


STT_PROFILES = ("hybrid", "stt_stream_fast", "quality")


def stt_native_threads(nano: bool = False) -> int:
    """In-process libtranscribe.so thread default.

    Phase-1 thread sweep: Nano Q8 hits 47.1 ms at t=12 (-21.1% vs t=8), while Q4 hits an
    oversubscription cliff at t=16 (607.1 ms), so Q4 stays capped at 12 (never 16).
    CLI stt_threads() keeps its existing defaults for full compatibility.
    """
    cpus = cpu_count()
    if nano:
        raw = os.environ.get("MACSHELL_AI_STT_NATIVE_NANO_THREADS")
        if raw is None or raw == "":
            raw = os.environ.get("MACSHELL_AI_STT_NANO_THREADS")
        if raw is None or raw == "":
            cfg = settings()
            raw = cfg.get("sttNativeNanoThreads")
            if raw is None or raw == "":
                raw = cfg.get("sttNanoThreads")
        default = min(12, max(1, cpus - 2))
        if raw is None or raw == "":
            return default
        try:
            val = int(raw)
        except (TypeError, ValueError):
            val = default
        return max(1, min(256, val))
    raw = os.environ.get("MACSHELL_AI_STT_NATIVE_THREADS")
    if raw is None or raw == "":
        raw = os.environ.get("MACSHELL_AI_STT_THREADS")
    if raw is None or raw == "":
        cfg = settings()
        raw = cfg.get("sttNativeThreads")
        if raw is None or raw == "":
            raw = cfg.get("sttThreads")
    default = min(10, cpus)
    if raw is None or raw == "":
        return max(1, min(12, default))
    try:
        val = int(raw)
    except (TypeError, ValueError):
        val = default
    return max(1, min(12, val))


def stt_profile() -> str:
    """Active STT model routing profile: 'hybrid' (default), 'stt_stream_fast', or 'quality'."""
    raw = _str("sttProfile", "MACSHELL_STT_PROFILE", "").lower()
    if raw in ("fast", "stt_stream_fast", "stream_fast"):
        return "stt_stream_fast"
    if raw in ("quality", "q4"):
        return "quality"
    if raw in ("hybrid", "dual"):
        return "hybrid"
    if _bool("sttStreamFast", "MACSHELL_STT_STREAM_FAST", False):
        return "stt_stream_fast"
    return "hybrid"


def stt_stream_fast() -> bool:
    """True when the opt-in end-to-end Nano Q8 profile (stt_stream_fast) is active."""
    return stt_profile() == "stt_stream_fast"


def stt_cache_slots() -> int:
    """Resident LRU slot count for SttModelSession (default 2: Nano Q8 + Q4)."""
    return _int("sttCacheSlots", "MACSHELL_STT_CACHE_SLOTS", 2, 1, 4)


def image_max_tokens() -> int:
    return _int("imageMaxTokens", "MACSHELL_AI_IMAGE_MAX_TOKENS", 256, 32, 4096)


def embedding_batch() -> int:
    return _int("embedBatch", "MACSHELL_AI_EMBED_BATCH", 32, 1, 256)


def _ctx(key: str, env: str, default: int) -> int:
    return _int(key, env, default, 256, 131072)


def _common_flags(ctx: int, threads: int, batch: int) -> list[str]:
    flags = ["-c", str(ctx), "-fa", _str("flashAttn", "MACSHELL_AI_FLASH_ATTN", "on"),
             "-t", str(threads), "-tb", str(batch)]
    if _bool("noRepack", "MACSHELL_AI_NO_REPACK", True):
        flags.append("-nr")
    return flags


def text_server_flags(threads: int | None = None, batch: int | None = None,
                      ctx: int | None = None, cpu_only: bool = False,
                      cache_prompt: bool | None = None) -> list[str]:
    """flags appended after -m/-ngl for llama-server text role (Stage-3: -nr, -t 6 -tb 8, -c 4096)."""
    t = text_threads() if threads is None else threads
    b = batch_threads() if batch is None else batch
    c = _ctx("textCtx", "MACSHELL_AI_TEXT_CTX", 4096) if ctx is None else ctx
    flags = _common_flags(c, t, b)
    want_cache = cache_prompt if cache_prompt is not None else _bool("cachePrompt", "MACSHELL_AI_CACHE_PROMPT", True)
    if want_cache:
        flags.append("--cache-prompt")
    if cpu_only:
        flags.extend(["--device", "none"])
    return flags


SPEC_TYPES = ("ngram-mod", "ngram-simple", "ngram-map-k", "ngram-cache")


def text_spec_type() -> str:
    """llama-server speculative type for GPU text servers without an MTP draft.

    Returns "" when explicitly disabled ("none"/"off"), else a whitelisted type (default ngram-mod)."""
    raw = _str("spec_type", "MACSHELL_AI_SPEC_TYPE", "ngram-mod").lower()
    if raw in ("", "none", "off", "disabled", "0", "false"):
        return ""
    return raw if raw in SPEC_TYPES else "ngram-mod"


def text_completion_flags(threads: int | None = None, batch: int | None = None,
                          ctx: int | None = None) -> list[str]:
    """flags for llama-completion (no server-only --cache-prompt/--device)."""
    t = text_threads() if threads is None else threads
    b = batch_threads() if batch is None else batch
    c = _ctx("textCtx", "MACSHELL_AI_TEXT_CTX", 4096) if ctx is None else ctx
    return _common_flags(c, t, b)


def vision_server_flags(threads: int | None = None, batch: int | None = None,
                        ctx: int | None = None, max_tokens: int | None = None,
                        cpu_only: bool = True) -> list[str]:
    """flags for llama-server vision role (Qwen3-VL 2B: --image-max-tokens 256 halves latency)."""
    t = text_threads() if threads is None else threads
    b = batch_threads() if batch is None else batch
    c = _ctx("visionCtx", "MACSHELL_AI_VISION_CTX", 4096) if ctx is None else ctx
    tok = image_max_tokens() if max_tokens is None else max_tokens
    flags = _common_flags(c, t, b)
    flags.extend(["--image-max-tokens", str(tok)])
    if cpu_only:
        flags.extend(["--device", "none"])
    return flags


def embedding_server_flags(threads: int | None = None, batch: int | None = None,
                           ctx: int | None = None, pooling: str | None = None,
                           cpu_only: bool = True) -> list[str]:
    """flags for llama-server embedding role (jina-v2-base-de: --pooling mean, -t 8)."""
    t = embed_threads() if threads is None else threads
    b = batch_threads() if batch is None else batch
    c = _ctx("embedCtx", "MACSHELL_AI_EMBED_CTX", 2048) if ctx is None else ctx
    pool = _str("pooling", "MACSHELL_AI_POOLING", "mean") if pooling is None else pooling
    flags = ["--embedding", *_common_flags(c, t, b), "--pooling", pool]
    if cpu_only:
        flags.extend(["--device", "none"])
    return flags


def stt_flags(nano: bool = False, threads: int | None = None) -> list[str]:
    """flags for transcribe-cli (Cohere 2.0: --threads 10, Nano: --threads 8, CPU backend)."""
    t = stt_threads(nano) if threads is None else threads
    flags = ["--threads", str(t)]
    backend = _str("sttBackend", "MACSHELL_AI_STT_BACKEND", "cpu")
    if backend.lower() not in ("", "off", "none"):
        flags.extend(["--backend", backend])
    return flags
