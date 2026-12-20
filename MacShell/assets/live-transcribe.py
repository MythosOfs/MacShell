#!/usr/bin/env python3
"""Local live transcription and audio summaries for MacShell: thin bootstrap, lazy core.

`status`/`stop` answer from the socket path alone, `client` loads only ndjson_client.py until a request
arrives, and live_transcribe_core.py, ai_core.py, ai_runtime.py and json load lazily after that.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_CORE_LOADED = False
SOCKET_NAME = "live-transcribe.sock"
# Idle `status` prints availability() from the core; these three rel paths mirror ai_runtime.DEFAULT_MODELS
# (text/stt/stt_speed) so the no-daemon path never compiles ai_runtime.py for three string lookups.
DEFAULT_MODELS = {
    "text": "macshell-ai-bench/r2/text/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
    "stt": "macshell-ai-bench/stt/cohere-transcribe-2.0-Q4_K_M.gguf",
    "stt_speed": "macshell-ai-bench/stt/cohere-transcribe-2.0-nano-Q8_0.gguf",
}


def _load_module(name, path, filename):
    ns = {"__name__": name, "__file__": filename, "__package__": None}
    with open(path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), path, "exec"), ns)
    return ns


def _broken_pipe_exit() -> int:
    """A closed consumer pipe is a normal EOF for a helper, not an error (silence shutdown flush too)."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        os.close(devnull)
    except (OSError, ValueError):
        pass
    return 0


def _home() -> str:
    return os.environ.get("HOME") or os.path.expanduser("~")


def _runtime_dir() -> str:
    """ai_core.runtime_dir() without compiling ai_core, so an idle `status` stays a socket lookup."""
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if rd:
        return rd
    uid = os.getuid()
    run_user = "/run/user/%d" % uid
    try:
        st = os.lstat(run_user)
        import stat
        if stat.S_ISDIR(st.st_mode) and st.st_uid == uid and not stat.S_IMODE(st.st_mode) & 0o077:
            return run_user
    except OSError:
        pass
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(_home(), ".local", "state")
    return os.path.join(state, "macshell", "run")


def _socket_path() -> str:
    return os.environ.get(
        "MACSHELL_TRANSCRIBE_SOCKET",
        os.path.join(os.environ.get("XDG_RUNTIME_DIR") or _runtime_dir(), "macshell", SOCKET_NAME),
    )


def _which(name: str) -> str:
    for d in (os.environ.get("PATH") or os.defpath).split(os.pathsep):
        p = os.path.join(d, name)
        if d and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def _first_existing(*candidates: str) -> str:
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return ""


def _env_or(name: str, default: str) -> str:
    value = os.environ.get(name, "")
    return value if value else default


def _model_path(key: str) -> str:
    return os.path.join(_home(), "models", DEFAULT_MODELS[key])


_SETTINGS = None


def _config_settings() -> dict:
    global _SETTINGS
    if _SETTINGS is None:
        override = os.environ.get("MACSHELL_AI_CONFIG")
        if override:
            path = os.path.expanduser(override)
        else:
            base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_home(), ".config")
            path = os.path.join(base, "macbar", "ai-runtime.json")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                import json
                raw = json.load(fh)
        except (OSError, ValueError):
            raw = {}
        _SETTINGS = raw if isinstance(raw, dict) else {}
    return _SETTINGS


def _value(key: str, env: str, default):
    value = os.environ.get(env)
    if value is None or value == "":
        value = _config_settings().get(key)
    return default if value is None or value == "" else value


def _as_bool(key: str, env: str, default: bool) -> bool:
    value = _value(key, env, default)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _stt_profile() -> str:
    raw = str(_value("sttProfile", "MACSHELL_STT_PROFILE", "")).strip().lower()
    if raw in ("fast", "stt_stream_fast", "stream_fast"):
        return "stt_stream_fast"
    if raw in ("quality", "q4"):
        return "quality"
    if raw in ("hybrid", "dual"):
        return "hybrid"
    if _as_bool("sttStreamFast", "MACSHELL_STT_STREAM_FAST", False):
        return "stt_stream_fast"
    return "hybrid"


def _idle_status() -> dict:
    """live_transcribe_core.idle_status() + {"running": False} for a socket that does not exist."""
    home = _home()
    bench = os.path.join(home, "models", "macshell-ai-bench")
    transcribe_bin = _env_or("MACSHELL_TRANSCRIBE_BIN", "") or _first_existing(
        os.path.join(bench, "r3", "builds", "transcribe-fast", "bin", "transcribe-cli"),
        os.path.join(bench, "tools", "transcribe.cpp", "build", "bin", "transcribe-cli"),
        _which("transcribe-cli"),
    )
    model = _env_or("MACSHELL_TRANSCRIBE_MODEL", _model_path("stt"))
    nano_model = _env_or("MACSHELL_TRANSCRIBE_NANO_MODEL", _model_path("stt_speed"))
    summary_bin = _env_or("MACSHELL_SUMMARY_BIN", "") or _first_existing(
        _which("llama-completion"),
        os.path.join(bench, "tools", "llama.cpp", "build", "bin", "llama-completion"),
        os.path.join(home, "models", "qwen4-35b-a3b", "hill-climb", "upstream-master", "llama-b12977",
                     "llama-completion"),
        os.path.join(bench, "tools", "llama.cpp", "build", "bin", "llama-cli"),
        _which("llama-cli"),
    )
    summary_model = _env_or("MACSHELL_SUMMARY_MODEL", _model_path("text"))
    data_home = os.environ.get("XDG_DATA_HOME", os.path.join(home, ".local", "share"))
    profile = _stt_profile()
    endpoint = os.environ.get("MACSHELL_SUMMARY_ENDPOINT", "")
    return {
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
        "dir": os.environ.get("MACSHELL_TRANSCRIBE_DIR", os.path.join(data_home, "macshell", "transcripts")),
        "available": bool(os.path.exists(transcribe_bin)
                          and (os.path.exists(model) or os.path.exists(nano_model))),
        "bin": transcribe_bin,
        "model": model,
        "nanoModel": nano_model,
        "summaryAvailable": bool((os.path.exists(summary_bin) and os.path.exists(summary_model))
                                 or bool(endpoint)),
        "summaryBin": summary_bin,
        "summaryModel": summary_model,
        "running": False,
    }


def _print_idle_status() -> None:
    """json.dumps(payload, ensure_ascii=False) without importing json unless a value needs escaping."""
    payload = _idle_status()
    simple = all(v is True or v is False or isinstance(v, int)
                 or (isinstance(v, str) and v.isprintable() and '"' not in v and "\\" not in v)
                 for v in payload.values())
    if simple:
        parts = []
        for key, value in payload.items():
            if isinstance(value, str):
                value = '"%s"' % value
            elif isinstance(value, bool):
                value = "true" if value else "false"
            parts.append('"%s": %s' % (key, value))
        sys.stdout.write("{" + ", ".join(parts) + "}\n")
        return
    import json
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n")


def _stdin_waiting() -> bool:
    """True when stdin holds bytes to serve, False when a readable stdin is simply at EOF.

    FIONREAD (Linux TIOCINQ) is the only way to tell the two apart without consuming a request that the
    client loop below has to read from this same fd.
    """
    import fcntl
    try:
        pending = fcntl.ioctl(0, 0x541B, b"\0\0\0\0")
    except OSError:
        return True
    return int.from_bytes(pending, "little") > 0


def _client() -> int:
    try:
        os.write(1, b'{"type":"ready"}\n')
    except OSError:
        return 0
    import select
    idle = float(os.environ.get("MACSHELL_CLIENT_IDLE") or 3660.0)
    try:
        ready, _, _ = select.select([0], [], [], idle)
    except (OSError, ValueError):
        return 0
    if not ready or not _stdin_waiting():
        return 0
    _ncl = _load_module("macshell_ndjson_client", os.path.join(HERE, "ndjson_client.py"), __file__)
    _core_mods = []

    def _handle(req, client):
        if not _core_mods:
            _core_mods.append(_load_module(
                "macshell_live_transcribe_core",
                os.path.join(HERE, "live_transcribe_core.py"),
                __file__,
            ))
        _core_mods[0]["_client_request"](req, client)

    try:
        return _ncl["NdjsonClient"]().run(_handle, idle=3660.0, announce=False)
    except BrokenPipeError:
        return _broken_pipe_exit()


def _load_core():
    global _CORE_LOADED
    if _CORE_LOADED:
        return
    _CORE_LOADED = True
    core_path = os.path.join(HERE, "live_transcribe_core.py")
    with open(core_path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), core_path, "exec"), globals())


def __getattr__(name):
    if name.startswith("__") and name.endswith("__"):
        raise AttributeError(name)
    _load_core()
    if name in globals():
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    _cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if _cmd in ("status", "stop") and not os.path.exists(_socket_path()):
        try:
            if _cmd == "status":
                _print_idle_status()
                sys.stdout.flush()
                raise SystemExit(0)
            print('{"ok": false, "error": "not recording"}')
            sys.stdout.flush()
        except BrokenPipeError:
            raise SystemExit(_broken_pipe_exit())
        raise SystemExit(1)
    if _cmd == "client":
        try:
            raise SystemExit(_client())
        except BrokenPipeError:
            raise SystemExit(_broken_pipe_exit())
    _load_core()
    try:
        _rc = main(sys.argv[1:])
        sys.stdout.flush()
    except BrokenPipeError:
        _rc = _broken_pipe_exit()
    raise SystemExit(_rc)
