"""Lightweight single-source-of-truth model defaults, binary discovery, and idle status for live-transcribe.

Uses only builtin `posix` and `sys` at module top level (no `os`, `__future__`, `json`, `shutil`,
or `ai_runtime`) so `live-transcribe.py status` stays well under the 9 ms cold-start budget while
sharing one source of truth with `ai_runtime.py` and `live_transcribe_core.py`.
"""

import posix
import sys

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


def _env_get(name, default="", env=None):
    if env is not None:
        return env.get(name, default)
    os_mod = sys.modules.get("os")
    if os_mod is not None:
        return os_mod.environ.get(name, default)
    raw = posix.environ.get(name.encode("utf-8"))
    if raw is None:
        return default
    return raw.decode("utf-8", "surrogateescape")


def _join(*parts):
    out = ""
    for p in parts:
        if not p:
            continue
        if p.startswith("/"):
            out = p
        elif not out or out.endswith("/"):
            out += p
        else:
            out += "/" + p
    return out


def _exists(path):
    if not path:
        return False
    try:
        posix.stat(path)
        return True
    except OSError:
        return False


_LAUNCHER_BOOT = None


def _launcher_boot():
    global _LAUNCHER_BOOT
    if _LAUNCHER_BOOT is None:
        here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
        path = here + "/_launcher_boot.py"
        ns = {"__name__": "macshell_launcher_boot", "__file__": path, "__package__": None}
        with open(path, "r", encoding="utf-8") as fh:
            exec(compile(fh.read(), path, "exec"), ns)
        _LAUNCHER_BOOT = ns
    return _LAUNCHER_BOOT


def home_dir(env=None):
    h = _env_get("HOME", "", env=env)
    if h:
        return h
    import os
    return os.path.expanduser("~")


def which(name, env=None):
    """Full path of an executable command on PATH, or '' (delegated to `_launcher_boot.which`)."""
    return _launcher_boot()["which"](name, env=env)


def first_existing(*candidates):
    for c in candidates:
        if c and _exists(c):
            return c
    return ""


def env_or(name, default, env=None):
    value = _env_get(name, "", env=env)
    return value if value else default


def parse_stt_profile(raw_profile, stream_fast):
    """Canonical STT profile normalizer shared with ai_runtime.stt_profile()."""
    raw = str(raw_profile or "").strip().lower()
    if raw in ("fast", "stt_stream_fast", "stream_fast"):
        return "stt_stream_fast"
    if raw in ("quality", "q4"):
        return "quality"
    if raw in ("hybrid", "dual"):
        return "hybrid"
    if isinstance(stream_fast, bool):
        is_fast = stream_fast
    else:
        is_fast = str(stream_fast or "").strip().lower() in ("1", "true", "yes", "on")
    return "stt_stream_fast" if is_fast else "hybrid"


def _read_config_settings(env=None):
    override = _env_get("MACSHELL_AI_CONFIG", "", env=env)
    if override:
        if override.startswith("~"):
            import os
            path = os.path.expanduser(override)
        else:
            path = override
    else:
        base = _env_get("XDG_CONFIG_HOME", "", env=env) or _join(home_dir(env=env), ".config")
        path = _join(base, "macbar", "ai-runtime.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw_text = fh.read()
    except (OSError, UnicodeError):
        return {}
    try:
        import json
        raw = json.loads(raw_text)
    except ValueError:
        return {}
    return raw if isinstance(raw, dict) else {}


def stt_profile(env=None):
    """Resolve STT profile without compiling ai_runtime.py."""
    raw = _env_get("MACSHELL_STT_PROFILE", "", env=env)
    fast = _env_get("MACSHELL_STT_STREAM_FAST", "", env=env)
    if not raw:
        cfg = _read_config_settings(env=env)
        raw = cfg.get("sttProfile", "")
        if not fast:
            fast = cfg.get("sttStreamFast", False)
    elif not fast:
        fast = False
    return parse_stt_profile(raw, fast)


def discover_transcribe_bin(home=None, env=None):
    """Resolve transcribe-cli: explicit env > r3 fast build > stock build > PATH."""
    h = home_dir(env=env) if home is None else home
    override = _env_get("MACSHELL_TRANSCRIBE_BIN", "", env=env)
    if override:
        return override
    bench = _join(h, "models", "macshell-ai-bench")
    return first_existing(
        _join(bench, "r3", "builds", "transcribe-fast", "bin", "transcribe-cli"),
        _join(bench, "tools", "transcribe.cpp", "build", "bin", "transcribe-cli"),
        which("transcribe-cli", env=env),
    )


def discover_summary_bin(home=None, env=None):
    """Resolve summary runner: explicit env > PATH llama-completion > bench/hill-climb > llama-cli."""
    h = home_dir(env=env) if home is None else home
    override = _env_get("MACSHELL_SUMMARY_BIN", "", env=env)
    if override:
        return override
    bench = _join(h, "models", "macshell-ai-bench")
    return first_existing(
        which("llama-completion", env=env),
        _join(bench, "tools", "llama.cpp", "build", "bin", "llama-completion"),
        _join(h, "models", "qwen4-35b-a3b", "hill-climb", "upstream-master",
              "llama-b12977", "llama-completion"),
        _join(bench, "tools", "llama.cpp", "build", "bin", "llama-cli"),
        which("llama-cli", env=env),
    )


def default_model_paths(ai_runtime=None, home=None, env=None):
    """Return (transcribe_model, transcribe_nano_model, summary_model) using canonical DEFAULT_MODELS."""
    h = home_dir(env=env) if home is None else home
    models_root = _join(h, "models")
    if ai_runtime is None:
        defaults = DEFAULT_MODELS
    else:
        defaults = ai_runtime["DEFAULT_MODELS"] if isinstance(ai_runtime, dict) else ai_runtime.DEFAULT_MODELS
    return (
        env_or("MACSHELL_TRANSCRIBE_MODEL", _join(models_root, defaults["stt"]), env=env),
        env_or("MACSHELL_TRANSCRIBE_NANO_MODEL", _join(models_root, defaults["stt_speed"]), env=env),
        env_or("MACSHELL_SUMMARY_MODEL", _join(models_root, defaults["text"]), env=env),
    )


def idle_status_payload(ai_runtime=None, *, transcript_dir, availability, profile=None):
    """Canonical idle status payload shared between live-transcribe.py and live_transcribe_core.py."""
    if profile is None:
        if ai_runtime is None:
            profile = stt_profile()
        else:
            fn = ai_runtime["stt_profile"] if isinstance(ai_runtime, dict) else ai_runtime.stt_profile
            profile = fn()
    out = {
        "ok": True,
        "state": "idle",
        "recording": False,
        "seconds": 0,
        "transcript": "",
        "summary": "",
        "file": "",
        "source": "mic",
        "mode": "note",
        "language": "auto",
        "nano": False,
        "sttProfile": profile,
        "hybrid": False,
        "autoPaste": False,
        "error": "",
        "dir": str(transcript_dir),
    }
    out.update(availability)
    return out


def idle_status_fast(ai_runtime=None, home=None, env=None):
    """No-daemon `status` response without loading live_transcribe_core.py, ai_runtime.py, or os."""
    h = home_dir(env=env) if home is None else home
    transcribe_bin = discover_transcribe_bin(home=h, env=env)
    summary_bin = discover_summary_bin(home=h, env=env)
    model, nano_model, summary_model = default_model_paths(ai_runtime, home=h, env=env)
    data_home = _env_get("XDG_DATA_HOME", "", env=env) or _join(h, ".local", "share")
    transcript_dir = _env_get("MACSHELL_TRANSCRIBE_DIR", "", env=env) or _join(data_home, "macshell", "transcripts")
    endpoint = _env_get("MACSHELL_SUMMARY_ENDPOINT", "", env=env)
    if ai_runtime is None:
        prof = stt_profile(env=env)
    else:
        fn = ai_runtime["stt_profile"] if isinstance(ai_runtime, dict) else ai_runtime.stt_profile
        prof = fn()
    avail = {
        "available": bool(_exists(transcribe_bin) and (_exists(model) or _exists(nano_model))),
        "bin": transcribe_bin,
        "model": model,
        "nanoModel": nano_model,
        "sttProfile": prof,
        "summaryAvailable": bool((_exists(summary_bin) and _exists(summary_model)) or bool(endpoint)),
        "summaryBin": summary_bin,
        "summaryModel": summary_model,
    }
    payload = idle_status_payload(transcript_dir=transcript_dir, availability=avail, profile=prof)
    payload["running"] = False
    return payload
