#!/usr/bin/env python3
"""Local live transcription and audio summaries for MacShell.

Records the microphone or a PipeWire/PulseAudio monitor with pw-record/parec,
transcribes after stop with transcribe.cpp (Cohere Transcribe 2.0 Q4 by
default, Nano as the speed option) and optionally summarizes the transcript with
the Stage-2 text winner. The Stage-3 CPU flags (--threads 10 for transcribe,
-nr and -t/-tb for the summarizer) come from ai_runtime.py. A small Unix-socket
daemon keeps the recording state so the QML bar can toggle it without holding a
process open.

All paths and flags are configurable through environment variables and
~/.config/macbar/ai-runtime.json; nothing depends on a specific user name or
checkout layout.
"""

from __future__ import annotations

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_MODS = {}


def _load(stem):
    """Load a sibling module (ai_runtime, ai_core) once, without writing bytecode."""
    mod = _MODS.get(stem)
    if mod is None:
        util = __import__("importlib.util", fromlist=["*"])
        spec = util.spec_from_file_location("macshell_" + stem, os.path.join(HERE, stem + ".py"))
        if spec is None or spec.loader is None:
            raise RuntimeError(stem + ".py not found next to live-transcribe.py")
        mod = util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        _MODS[stem] = mod
    return mod


AI_RUNTIME = _load("ai_runtime")
_SHARED: list = []


def _shared_core():
    """shell_ai_core, loaded on first use only: the Shell AI daemon owns the shared GPU text server."""
    if not _SHARED:
        core = _load("shell_ai_core")
        _SHARED.append(core)
    return _SHARED[0]

HOME = os.environ.get("HOME", os.path.expanduser("~"))
# Never a shared /tmp directory: without XDG_RUNTIME_DIR another user could own it, and with it the socket and lock.
# (ai_core is only loaded for that fallback and by the daemon: `status` runs once a second while recording.)
RUNTIME_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or _load("ai_core").runtime_dir(), "macshell")
DATA_HOME = os.environ.get("XDG_DATA_HOME", os.path.join(HOME, ".local", "share"))
TRANSCRIPT_DIR = os.environ.get("MACSHELL_TRANSCRIBE_DIR", os.path.join(DATA_HOME, "macshell", "transcripts"))
SOCKET_PATH = os.environ.get("MACSHELL_TRANSCRIBE_SOCKET", os.path.join(RUNTIME_DIR, "live-transcribe.sock"))
LOCK_PATH = os.path.splitext(SOCKET_PATH)[0] + ".lock"
WORKER_SOCKET_PATH = os.environ.get(
    "MACSHELL_TRANSCRIBE_WORKER_SOCKET", os.path.join(RUNTIME_DIR, "live-transcribe-worker.sock")
)
WORKER_IDLE_TIMEOUT = float(os.environ.get("MACSHELL_TRANSCRIBE_WORKER_IDLE", "180") or "180")
DAEMON_IDLE_TIMEOUT = float(os.environ.get("MACSHELL_TRANSCRIBE_IDLE", "600") or "600")
SHELL_AI_SOCKET_PATH = os.environ.get("MACSHELL_SHELL_AI_SOCKET", "")
SUMMARY_ENDPOINT = os.environ.get("MACSHELL_SUMMARY_ENDPOINT", "")

def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    """Parse a float env var and clamp it into [lo, hi]; invalid/empty falls back to default."""
    raw = os.environ.get(name, "")
    if not raw:
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if val != val:  # NaN
        return default
    return max(lo, min(hi, val))


# Tighter VAD windows keep the final Stop-to-Text tail short (< 150 ms in-process).
STREAM_MIN_CHUNK_S = _env_float("MACSHELL_STT_STREAM_MIN_CHUNK_S", 1.6, 0.3, 10.0)
STREAM_MAX_CHUNK_S = _env_float("MACSHELL_STT_STREAM_MAX_CHUNK_S", 5.5, 1.0, 30.0)
if STREAM_MAX_CHUNK_S < STREAM_MIN_CHUNK_S:
    STREAM_MAX_CHUNK_S = STREAM_MIN_CHUNK_S
STREAM_OVERLAP_S = 0.45
STREAM_VAD_FRAME_MS = 30
STREAM_VAD_SILENCE_MS = 240
STREAM_VAD_RMS_THRESHOLD = 350.0
FINAL_QUIET_RMS_THRESHOLD = 130.0       # too quiet for a live partial, but the final model still gets it
FINAL_FAINT_RMS_THRESHOLD = 60.0        # fainter still: only speech when it also rises above the chunk's own noise
FINAL_FAINT_RISE = 2.5                  # steady noise peaks at 1.1-2.2x its 20th percentile, speech well above
FINAL_VOICED_PAD_MS = 150
STREAM_POLL_INTERVAL_S = _env_float("MACSHELL_STT_STREAM_POLL_S", 0.10, 0.02, 2.0)
_L = {}


def _lazy(name):
    mod = _L.get(name)
    if mod is None:
        mod = __import__(name, fromlist=["*"])
        _L[name] = mod
    return mod


def _Path(*a, **k):
    return _lazy("pathlib").Path(*a, **k)


def _re():
    return _lazy("re")


def _subprocess():
    return _lazy("subprocess")


def _shutil():
    return _lazy("shutil")


def _json():
    return _lazy("json")


def _socket():
    return _lazy("socket")


def _signal():
    return _lazy("signal")


def _threading():
    return _lazy("threading")


def _tempfile():
    return _lazy("tempfile")


SAMPLE_RATE = 16000
SAMPLE_FORMAT = "s16"


_TP = _load("_transcribe_paths")


def _which(name: str) -> str:
    """Full path of a command on PATH, or '' (delegated to shared _transcribe_paths)."""
    return _TP.which(name)


def _first_existing(*candidates: str) -> str:
    return _TP.first_existing(*candidates)


def _env_or(name: str, default: str) -> str:
    return _TP.env_or(name, default)


def _discover_transcribe_bin(home: str | None = None, env: dict | None = None) -> str:
    """Resolve transcribe-cli: explicit env > r3 fast build > stock build > PATH."""
    return _TP.discover_transcribe_bin(home=HOME if home is None else home, env=env)


TRANSCRIBE_BIN = _discover_transcribe_bin()
TRANSCRIBE_MODEL, TRANSCRIBE_NANO_MODEL, SUMMARY_MODEL = _TP.default_model_paths(AI_RUNTIME, home=HOME)
SUMMARY_BIN = _TP.discover_summary_bin(home=HOME)

DEFAULT_SUMMARY_PROMPT = (
    "Fasse das folgende Transkript in 3 bis 6 knappen Stichpunkten zusammen. "
    "Nenne danach konkrete Action Items, falls welche vorkommen. "
    "Antworte in der Sprache des Transkripts (Deutsch oder Englisch), ohne Einleitung.\n\n"
    "Transkript:\n{text}\n"
)

# SLOT_NOTIF (slot 2) is shared with notif-ai; the transcript summary must reuse the exact
# notif_ai_core.COMMON_SYSTEM prefix so the resident slot-2 KV cache survives a summary request.
COMMON_SYSTEM = (
    "You handle desktop notifications for a menu bar. Follow the task at the end of the user message. "
    "Answer only in the requested format: no explanations, no quotes, no markdown. "
    "Be concrete and neutral and never invent facts."
)


def summary_messages(prompt: str) -> list[dict[str, str]]:
    """Messages for the resident text server: shared static system prefix first, then the task."""
    return [{"role": "system", "content": COMMON_SYSTEM}, {"role": "user", "content": prompt}]


def _text(err: BaseException | str) -> str:
    return str(err).strip()


def _is_system_source(source: str) -> bool:
    return str(source or "").lower() in ("system", "monitor", "call")


def resolve_default_monitor(pactl_sources: str, default_sink: str = "") -> str:
    """Find the monitor source for the default sink in `pactl list short sources` output."""
    monitors: list[str] = []
    lines = str(pactl_sources or "").splitlines()
    for line in lines:
        parts = line.split("\t")
        name = parts[1] if len(parts) > 1 else ""
        if name.endswith(".monitor"):
            monitors.append(name)
    if default_sink:
        wanted = default_sink + ".monitor"
        for name in monitors:
            if name == wanted:
                return name
    return monitors[0] if monitors else ""


def system_monitor() -> str:
    """Resolve the default monitor source from the running sound server."""
    try:
        sink = _subprocess().run(
            ["pactl", "get-default-sink"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
        sources = _subprocess().run(
            ["pactl", "list", "short", "sources"], capture_output=True, text=True, timeout=5
        ).stdout
        return resolve_default_monitor(sources, sink)
    except (OSError, _subprocess().SubprocessError):
        return ""


def audio_command(
    source: str,
    out_path: str,
    device: str = "",
    recorder: str = "auto",
    monitor: str = "",
) -> list[str]:
    """Build a 16 kHz mono WAV recording command.

    `source` is "mic" or "system". `recorder` is "auto", "pw-record" or "parec".
    """
    target = "system" if str(source).lower() in ("system", "monitor", "call") else "mic"
    dev = device or (monitor if target == "system" else "")
    rec = recorder
    if rec == "auto":
        if target == "system" and _which("parec"):
            rec = "parec"
        elif _which("pw-record"):
            rec = "pw-record"
        elif _which("parec"):
            rec = "parec"
        else:
            rec = "pw-record"
    if rec == "parec":
        cmd = [
            "parec",
            "--format=" + SAMPLE_FORMAT + "le",
            "--rate=" + str(SAMPLE_RATE),
            "--channels=1",
            "--file-format=wav",
        ]
        if dev:
            cmd.append("--device=" + dev)
        cmd.append(out_path)
        return cmd
    cmd = [
        "pw-record",
        "--rate",
        str(SAMPLE_RATE),
        "--channels",
        "1",
        "--format",
        SAMPLE_FORMAT,
    ]
    if dev:
        cmd.extend(["--target", dev])
    cmd.append(out_path)
    return cmd


def parse_transcribe_output(stdout: str, allow_empty: bool = False) -> dict[str, Any]:
    """Parse transcribe-cli stdout. The CLI prints one `text:` line for the result."""
    text = ""
    saw_text = False
    for match in _re().finditer(r"^text:\s*(.*)$", str(stdout or ""), _re().MULTILINE):
        saw_text = True
        text = match.group(1).strip()
    if text.lower() in ("(empty)", "[empty]", "[blank_audio]"):
        text = ""
    realtime = None
    m = _re().search(r"realtime:\s*([\d.]+)x", str(stdout or ""))
    if m:
        try:
            realtime = float(m.group(1))
        except ValueError:
            realtime = None
    if not text and not (allow_empty and saw_text):
        raise RuntimeError("transcribe.cpp returned no transcript")
    return {"text": text, "realtime": realtime}


def stt_timeout(wav_path: str = "", pcm: bytes | None = None) -> float:
    """Time limit for one transcription: 300 s, for long recordings twice their length."""
    try:
        size = len(pcm) if pcm is not None else os.path.getsize(wav_path)
    except OSError:
        size = 0
    return max(300.0, 2.0 * size / (SAMPLE_RATE * 2))


def _run_transcribe_cli(
    wav_path: str,
    model: str = "",
    bin_path: str = "",
    language: str = "auto",
    timeout: float | None = None,
    threads: int | None = None,
    nano: bool | None = None,
    allow_empty: bool = False,
) -> dict[str, Any]:
    """Invoke transcribe-cli directly (CPU-only, never through gpu-job)."""
    binary = bin_path or TRANSCRIBE_BIN
    weights = model or TRANSCRIBE_MODEL
    if not binary or not os.path.exists(binary):
        raise RuntimeError(
            "transcribe.cpp not found. Set MACSHELL_TRANSCRIBE_BIN or install transcribe-cli."
        )
    if not weights or not os.path.exists(weights):
        raise RuntimeError(
            "Cohere Transcribe model not found. Set MACSHELL_TRANSCRIBE_MODEL to a GGUF file."
        )
    is_nano = (str(weights) == str(TRANSCRIBE_NANO_MODEL)) if nano is None else bool(nano)
    cmd = build_transcribe_cmd(binary, weights, wav_path, language, nano=is_nano, threads=threads)
    try:
        proc = _subprocess().run(cmd, capture_output=True, text=True, timeout=timeout or stt_timeout(wav_path))
    except FileNotFoundError as err:
        raise RuntimeError(f"transcribe.cpp could not start: {err}") from err
    except _subprocess().TimeoutExpired as err:
        raise RuntimeError("transcription timed out") from err
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(detail[-1] if detail else f"transcribe.cpp exited with {proc.returncode}")
    return parse_transcribe_output(proc.stdout, allow_empty=allow_empty)


def build_transcribe_cmd(binary: str, weights: str, wav_path: str, language: str = "auto",
                         nano: bool = False, threads: int | None = None) -> list[str]:
    """transcribe-cli command with the Stage-3 CPU backend and thread count."""
    cmd = [binary, "-m", weights, "-q", "--timestamps", "none"]
    if language and str(language).lower() != "auto":
        cmd.extend(["-l", str(language)])
    cmd.extend(AI_RUNTIME.stt_flags(nano=nano, threads=threads))
    cmd.append(str(wav_path))
    return cmd


def transcribe_audio(
    wav_path: str,
    model: str = "",
    bin_path: str = "",
    language: str = "auto",
    timeout: float | None = None,
    threads: int | None = None,
    nano: bool | None = None,
    use_worker: bool = True,
    worker_socket: str | None = None,
    allow_empty: bool = False,
) -> dict[str, Any]:
    """Transcribe a WAV file, reusing a running persistent STT worker when available."""
    if use_worker and os.environ.get("MACSHELL_TRANSCRIBE_USE_WORKER", "1") != "0":
        sock = _resolve_worker_socket(worker_socket)
        if sock and os.path.exists(sock):
            try:
                client = SttWorkerClient(socket_path=sock)
                res = client.transcribe(
                    wav_path,
                    model=model or TRANSCRIBE_MODEL,
                    bin_path=bin_path or TRANSCRIBE_BIN,
                    language=language,
                    nano=(str(model or TRANSCRIBE_MODEL) == str(TRANSCRIBE_NANO_MODEL)) if nano is None else bool(nano),
                    threads=threads,
                    timeout=timeout,
                    allow_empty=allow_empty,
                )
                if res is not None:
                    return res
            except OSError:
                pass
    return _run_transcribe_cli(
        wav_path,
        model=model,
        bin_path=bin_path,
        language=language,
        timeout=timeout,
        threads=threads,
        nano=nano,
        allow_empty=allow_empty,
    )


def summary_prompt(transcript: str, template: str = DEFAULT_SUMMARY_PROMPT) -> str:
    return template.replace("{text}", str(transcript or "").strip())


def parse_summary_output(stdout: str) -> str:
    """Keep only the model answer; llama.cpp tools may append banners or end markers."""
    text = str(stdout or "")
    text = text.replace("[end of text]", "")
    lines = [ln.rstrip() for ln in text.splitlines()]
    while lines and lines[0].strip() == "":
        lines.pop(0)
    while lines and lines[-1].strip() == "":
        lines.pop()
    result = "\n".join(lines).strip()
    if not result:
        raise RuntimeError("summary model returned no text")
    return result


def _strip_think_tags(text: str) -> str:
    s = str(text or "")
    s = _re().sub(r"<think>.*?</think>", "", s, flags=_re().S)
    s = _re().sub(r"<think>.*$", "", s, flags=_re().S)
    return s.strip()


def _extract_completion_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("text", "content", "summary", "answer"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val
    choices = payload.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        msg = choices[0].get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), str):
            return msg["content"]
        if isinstance(choices[0].get("text"), str):
            return choices[0]["text"]
    return ""


def _shell_ai_socket_path(override: str | None = None) -> str:
    if override is not None:
        return override
    env_sock = os.environ.get("MACSHELL_SHELL_AI_SOCKET", "")
    if env_sock:
        return env_sock
    if SHELL_AI_SOCKET_PATH:
        return SHELL_AI_SOCKET_PATH
    return os.path.join(_load("ai_core").runtime_dir(), "macshell-shell-ai.sock")


PREWARM_MIN_VRAM_BYTES = 6 * 1024 ** 3


def _prewarm_summary_once() -> bool:
    """Non-blocking recording prewarm ping to shell-ai; never starts a server or gpu-job."""
    if os.environ.get("MACSHELL_SUMMARY_RESIDENT", "1") == "0":
        return False
    if os.environ.get("MACSHELL_STT_PREWARM_SUMMARY", "1") == "0":
        return False
    try:
        core = _shared_core()
        free = core.vram_free_bytes()
    except (OSError, ValueError, RuntimeError, AttributeError):
        return False
    if free is None or int(free) < PREWARM_MIN_VRAM_BYTES:
        return False
    sock = _shell_ai_socket_path()
    if not sock or not os.path.exists(sock):
        return False
    try:
        s = _socket().socket(_socket().AF_UNIX, _socket().SOCK_STREAM)
        try:
            s.settimeout(0.75)
            s.connect(sock)
            # shell_ai_core supports op="prewarm" (a "warm" alias is not part of its protocol).
            s.sendall((_json().dumps({"op": "prewarm", "source": "live-transcribe"}, allow_nan=False) + "\n").encode())
        finally:
            s.close()
        return True
    except (OSError, ValueError):
        return False


def _prewarm_summary_worker() -> None:
    try:
        _prewarm_summary_once()
    except Exception:  # noqa: BLE001 - prewarm is best-effort and must never surface
        pass


def _spawn_summary_prewarm() -> Any:
    """Start one short-lived daemon thread for recording prewarm; errors are silently ignored."""
    if os.environ.get("MACSHELL_SUMMARY_RESIDENT", "1") == "0":
        return None
    if os.environ.get("MACSHELL_STT_PREWARM_SUMMARY", "1") == "0":
        return None
    try:
        th = _threading().Thread(target=_prewarm_summary_worker, name="stt-summary-prewarm", daemon=True)
        th.start()
        return th
    except (OSError, RuntimeError):
        return None


def summarize_via_resident_server(
    prompt: str,
    timeout: float = 60.0,
    socket_path: str | None = None,
    endpoint: str | None = None,
) -> str | None:
    """Borrow Shell AI's already-loaded shared GPU text server via shell_ai_core.lease_shared_text.

    Returns the parsed summary text when the leased server answers, or None so the caller falls back cleanly.
    """
    ac = _load("ai_core")
    body = {
        "messages": summary_messages(prompt),
        "max_tokens": 320,
        "temperature": 0.0,
        "cache_prompt": True,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    ep_raw = endpoint if endpoint is not None else (os.environ.get("MACSHELL_SUMMARY_ENDPOINT", "") or SUMMARY_ENDPOINT)
    if ep_raw:
        ep = ac.endpoint_ok(ep_raw)
        if ep:
            try:
                status, data = ac.http_json(ep[0], ep[1], "POST", "/v1/chat/completions", body, "", min(timeout, 90.0))
                if status == 200:
                    raw = _strip_think_tags(_extract_completion_text(data))
                    if raw:
                        return parse_summary_output(raw)
            except (OSError, ValueError, RuntimeError):
                pass
    core = None
    host = port = key = None
    slot: int | None = None
    sock_override = socket_path is not None or bool(os.environ.get("MACSHELL_SHELL_AI_SOCKET", ""))
    sock = _shell_ai_socket_path(socket_path)
    try:
        core = _shared_core()
    except (OSError, ValueError, RuntimeError):
        core = None
    if core is not None:
        try:
            if sock_override:
                if not sock or not os.path.exists(sock):
                    return None
                # Explicit socket override (tests / custom runtime): same lease contract as shell_ai_core.
                r = ac.request_unix(
                    sock,
                    {"op": "lease", "model": SUMMARY_MODEL, "role": "summary"},
                    min(timeout, 90.0),
                )
                if isinstance(r, dict) and r.get("ok"):
                    rport, pid, rkey, served = r.get("port"), r.get("pid"), r.get("key"), r.get("model")
                    if (type(rport) is int and 0 < rport < 65536 and type(pid) is int and pid > 0
                            and isinstance(rkey, str) and rkey and isinstance(served, str)
                            and os.path.realpath(served) == os.path.realpath(SUMMARY_MODEL)
                            and core._core.port_owned_by_process_group(rport, pid)):
                        host, port, key = "127.0.0.1", rport, rkey
                        rslot = r.get("slot")
                        if type(rslot) is int and rslot >= 0:
                            slot = rslot
            elif hasattr(core, "lease_shared_text_with_slot"):
                # Server already decides 0 (-np 1) vs 2 (-np 3) for role="summary".
                got = core.lease_shared_text_with_slot(SUMMARY_MODEL, role="summary")
                if got is not None:
                    host, port, key, slot = got[:4]
            else:
                got = core.lease_shared_text(SUMMARY_MODEL)
                if got is not None:
                    host, port, key = got[:3]
        except (OSError, ValueError, RuntimeError, AttributeError, TypeError):
            host = port = key = None
            slot = None
    if not host or not port or not key:
        return None
    req_body = {**body, "model": "macshell-shell-ai"}
    if type(slot) is int and not isinstance(slot, bool) and slot >= 0:
        req_body["id_slot"] = slot
    try:
        status, data = ac.http_json(host, port, "POST", "/v1/chat/completions", req_body, key, min(timeout, 90.0))
        if status == 200:
            raw = _strip_think_tags(_extract_completion_text(data))
            if raw:
                return parse_summary_output(raw)
    except Exception:  # noqa: BLE001 - shared server failed: drop lease and fall back to CPU
        pass
    try:
        core.drop_shared_lease()
    except (AttributeError, OSError, ValueError, RuntimeError):
        pass
    return None


def build_summary_cmd(binary: str, model: str, prompt: str, threads: int | None = None,
                      batch: int | None = None, ctx: int | None = None) -> list[str]:
    """llama-completion command with Stage-3 CPU-only text flags (-ngl 0 --device none, -nr, -t/-tb, -c 4096)."""
    return [
        binary,
        "-m", model,
        "-ngl", "0",
        "--device", "none",
        "-p", prompt,
        "-n", "320",
        "--temp", "0",
        "--single-turn",
        "--no-display-prompt",
        *AI_RUNTIME.text_completion_flags(threads=threads, batch=batch, ctx=ctx),
    ]


def summarize_text(text: str, timeout: float = 240.0, threads: int | None = None,
                   batch: int | None = None, prefer_resident: bool = True) -> str:
    """Summarize a transcript: prefers the resident shell_ai_core text server, falls back to CPU llama-completion."""
    if not str(text or "").strip():
        raise RuntimeError("nothing to summarize")
    prompt = summary_prompt(text)
    if prefer_resident and os.environ.get("MACSHELL_SUMMARY_RESIDENT", "1") != "0":
        resident = summarize_via_resident_server(prompt, timeout=min(timeout, 90.0))
        if resident:
            return resident
    if not SUMMARY_BIN or not os.path.exists(SUMMARY_BIN):
        raise RuntimeError(
            "Summary model runner not found. Set MACSHELL_SUMMARY_BIN to llama-completion."
        )
    if not SUMMARY_MODEL or not os.path.exists(SUMMARY_MODEL):
        raise RuntimeError(
            "Summary model not found. Set MACSHELL_SUMMARY_MODEL to a GGUF file."
        )
    cmd = build_summary_cmd(SUMMARY_BIN, SUMMARY_MODEL, prompt, threads=threads, batch=batch)
    try:
        proc = _subprocess().run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as err:
        raise RuntimeError(f"summary runner could not start: {err}") from err
    except _subprocess().TimeoutExpired as err:
        raise RuntimeError("summary timed out") from err
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(detail[-1] if detail else f"summary runner exited with {proc.returncode}")
    return parse_summary_output(proc.stdout)


def transcript_path(when: float | None = None, mode: str = "note") -> Path:
    ts = time.localtime(when if when is not None else time.time())
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S", ts)
    kind = "dictation" if str(mode).lower() == "dictation" else "note"
    return _Path(TRANSCRIPT_DIR) / f"{stamp}-{kind}.md"


def write_transcript(text: str, when: float | None = None, mode: str = "note",
                     source: str = "mic", language: str = "auto") -> Path:
    path = transcript_path(when, mode)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        f"# Transcription\n\n"
        f"- date: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(when if when is not None else time.time()))}\n"
        f"- source: {source}\n"
        f"- mode: {mode}\n"
        f"- language: {language}\n\n"
    )
    base, n = path, 1
    while True:
        try:
            with open(path, "x", encoding="utf-8") as out:
                out.write(header + text.strip() + "\n")
            return path
        except FileExistsError:         # another transcript of the same second
            n += 1
            path = base.with_name(f"{base.stem}-{n}.md")


def keep_recording(path: str) -> str:
    """Moves a recording without a transcript out of its temporary folder. Returns where it is now, "" without audio."""
    try:
        if os.path.getsize(path) <= 44:         # only the WAV header
            return ""
    except OSError:
        return ""
    folder = os.path.join(TRANSCRIPT_DIR, "recovery")
    part = ""
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd, part = _tempfile().mkstemp(prefix=time.strftime("%Y-%m-%d_%H-%M-%S-"), suffix=".wav", dir=folder)  # 0600
        with os.fdopen(fd, "wb") as out, open(path, "rb") as src:
            _shutil().copyfileobj(src, out)
        return part
    except OSError:
        if part:
            os.unlink(part)
        return path


def copy_to_clipboard(text: str) -> bool:
    if not str(text or "").strip() or not _which("wl-copy"):
        return False
    try:
        # through stdin: an argument may not start with "-" or be larger than 128 KiB
        return _subprocess().run(["wl-copy"], input=text.encode(), check=False, timeout=5).returncode == 0
    except (OSError, _subprocess().SubprocessError):
        return False


def paste_text(text: str) -> bool:
    """Type the text into the focused window (dictation auto-paste)."""
    if not str(text or "").strip():
        return False
    try:
        if _which("wtype"):
            return _subprocess().run(["wtype", "--", text], check=False, timeout=30).returncode == 0
        if _which("ydotool"):
            return _subprocess().run(["ydotool", "type", "--file", "-"], input=text,
                                     text=True, check=False, timeout=30).returncode == 0
    except (OSError, _subprocess().SubprocessError):
        return False
    return False


_AVAIL_CACHE: dict[str, Any] = {"key": None, "at": 0.0, "exists": {}}
_AVAIL_TTL_S = 1.0


def _cached_exists(key: tuple, path: str, now: float) -> bool:
    """os.path.exists() with a 1 s TTL, so a per-second status poll never stats the model tree twice.

    The cache key includes every relevant path/env value, so a path or env change in tests invalidates
    the entry immediately instead of serving a stale answer.
    """
    cache = _AVAIL_CACHE
    if cache["key"] != key or (now - cache["at"]) >= _AVAIL_TTL_S:
        cache["key"] = key
        cache["at"] = now
        cache["exists"] = {}
    seen = cache["exists"]
    if path not in seen:
        seen[path] = bool(path and os.path.exists(path))
    return seen[path]


def availability() -> dict[str, Any]:
    ep = os.environ.get("MACSHELL_SUMMARY_ENDPOINT", "") or SUMMARY_ENDPOINT
    # Keyed by the relevant paths/env values: a path or env change in tests can never hit a stale entry.
    cache_key = (TRANSCRIBE_BIN, TRANSCRIBE_MODEL, TRANSCRIBE_NANO_MODEL,
                 SUMMARY_BIN, SUMMARY_MODEL, ep)
    now = time.monotonic()
    bin_ok = _cached_exists(cache_key, TRANSCRIBE_BIN, now)
    model_ok = (_cached_exists(cache_key, TRANSCRIBE_MODEL, now)
                or _cached_exists(cache_key, TRANSCRIBE_NANO_MODEL, now))
    return {
        "available": bool(bin_ok and model_ok),
        "bin": TRANSCRIBE_BIN,
        "model": TRANSCRIBE_MODEL,
        "nanoModel": TRANSCRIBE_NANO_MODEL,
        "sttProfile": AI_RUNTIME.stt_profile(),
        "summaryAvailable": bool(
            (_cached_exists(cache_key, SUMMARY_BIN, now)
             and _cached_exists(cache_key, SUMMARY_MODEL, now))
            or bool(ep)
        ),
        "summaryBin": SUMMARY_BIN,
        "summaryModel": SUMMARY_MODEL,
    }


def resolve_stt_models(
    nano_override: bool = False,
    profile: str | None = None,
    *,
    model_q4: str | None = None,
    model_nano: str | None = None,
    has_native: bool | None = None,
) -> dict[str, Any]:
    """Choose partial and final STT models for hybrid dual-model streaming or stt_stream_fast."""
    q4 = TRANSCRIBE_MODEL if model_q4 is None else model_q4
    nano_m = TRANSCRIBE_NANO_MODEL if model_nano is None else model_nano
    if profile is None:
        prof = AI_RUNTIME.stt_profile()
    else:
        raw = str(profile).strip().lower()
        if raw in ("fast", "stt_stream_fast", "stream_fast"):
            prof = "stt_stream_fast"
        elif raw in ("quality", "q4"):
            prof = "quality"
        else:
            prof = "hybrid"
    q4_ok = bool(q4 and os.path.exists(q4))
    nano_ok = bool(nano_m and os.path.exists(nano_m))
    native_ok = (
        bool(discover_transcribe_lib(TRANSCRIBE_BIN))
        if has_native is None
        else bool(has_native)
    )
    if nano_override or prof == "stt_stream_fast":
        if nano_ok or nano_override:
            target = nano_m if (nano_ok or not q4_ok) else q4
            is_nano = bool(target == nano_m and nano_m)
            return {
                "profile": "stt_stream_fast" if is_nano else "quality",
                "partialModel": target,
                "partialNano": is_nano,
                "finalModel": target,
                "finalNano": is_nano,
                "hybrid": False,
                **({} if (nano_ok or q4_ok) else {"available": False, "missing": ["q4", "nano"]}),
            }
        return {
            "profile": "quality",
            "partialModel": q4,
            "partialNano": False,
            "finalModel": q4,
            "finalNano": False,
            "hybrid": False,
            **({} if q4_ok else {"available": False, "missing": ["q4", "nano"]}),
        }
    if prof == "quality":
        if not q4_ok and nano_ok:
            return {
                "profile": "stt_stream_fast",
                "partialModel": nano_m,
                "partialNano": True,
                "finalModel": nano_m,
                "finalNano": True,
                "hybrid": False,
            }
        return {
            "profile": "quality",
            "partialModel": q4,
            "partialNano": False,
            "finalModel": q4,
            "finalNano": False,
            "hybrid": False,
            **({} if q4_ok else {"available": False, "missing": ["q4"] + ([] if nano_ok else ["nano"])}),
        }
    # Default hybrid mode: Nano Q8 (<50 ms at t=12) for live partials, Q4 for final quality (no Denglisch cliff).
    if nano_ok and q4_ok and native_ok:
        return {
            "profile": "hybrid",
            "partialModel": nano_m,
            "partialNano": True,
            "finalModel": q4,
            "finalNano": False,
            "hybrid": True,
        }
    # if Q4 is missing but Nano Q8 is present, never fall back to a nonexistent Q4 path.
    if nano_ok and not q4_ok:
        return {
            "profile": "stt_stream_fast",
            "partialModel": nano_m,
            "partialNano": True,
            "finalModel": nano_m,
            "finalNano": True,
            "hybrid": False,
        }
    if q4_ok:
        return {
            "profile": "quality",
            "partialModel": q4,
            "partialNano": False,
            "finalModel": q4,
            "finalNano": False,
            "hybrid": False,
        }
    # Neither model exists: deterministic reporting (no crash, both paths reported as missing).
    target = nano_m if (nano_ok and nano_m) else q4
    is_nano = bool(target == nano_m and nano_m)
    return {
        "profile": "stt_stream_fast" if is_nano else "quality",
        "partialModel": target,
        "partialNano": is_nano,
        "finalModel": target,
        "finalNano": is_nano,
        "hybrid": False,
        "available": False,
        "missing": ["q4", "nano"],
    }


def _resolve_worker_socket(override: str | None = None) -> str:
    if override is not None:
        return override
    env_sock = os.environ.get("MACSHELL_TRANSCRIBE_WORKER_SOCKET", "")
    return env_sock if env_sock else WORKER_SOCKET_PATH


def _resolve_worker_idle(override: float | None = None) -> float:
    if override is not None:
        return max(0.05, float(override))
    raw = os.environ.get("MACSHELL_TRANSCRIBE_WORKER_IDLE", "")
    if raw:
        try:
            return max(0.05, float(raw))
        except ValueError:
            pass
    return max(0.05, float(WORKER_IDLE_TIMEOUT))


# ── WAV / PCM incremental VAD chunking & transcript merge ─────

def find_wav_data_offset(path: str) -> tuple[int, int, int]:
    """Locate the PCM data offset, sample rate, and channels of a WAV file (works on live growing WAVs)."""
    struct = _lazy("struct")
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return 0, SAMPLE_RATE, 1
    if len(head) < 12 or head[0:4] != b"RIFF" or head[8:12] != b"WAVE":
        return 0, SAMPLE_RATE, 1
    rate = SAMPLE_RATE
    channels = 1
    pos = 12
    while pos + 8 <= len(head):
        cid = head[pos:pos + 4]
        size = struct.unpack_from("<I", head, pos + 4)[0]
        pos += 8
        if cid == b"fmt " and pos + 16 <= len(head):
            _fmt, ch, sr = struct.unpack_from("<HHI", head, pos)
            if ch > 0:
                channels = int(ch)
            if sr > 0:
                rate = int(sr)
        elif cid == b"data":
            return pos, rate, channels
        # Odd-sized chunks are padded to even byte boundaries in RIFF.
        step = size + (size & 1)
        if step <= 0 or pos + step > len(head):
            break
        pos += step
    return 0, rate, channels


def write_pcm_wav(path: str, pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE, channels: int = 1) -> None:
    """Write a 16-bit signed little-endian PCM buffer as a standard WAV file."""
    struct = _lazy("struct")
    n = len(pcm_bytes)
    byte_rate = sample_rate * channels * 2
    block_align = channels * 2
    hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + n, b"WAVE",
        b"fmt ", 16, 1, channels, sample_rate, byte_rate, block_align, 16,
        b"data", n,
    )
    with open(path, "wb") as f:
        f.write(hdr)
        f.write(pcm_bytes)


def frames_rms(samples: Any, frame_samples: int) -> list[float]:
    """Per-frame RMS energy (int16 scale) over an int16 sample sequence via SIMD C or math.sumprod."""
    if frame_samples <= 0:
        return []
    n_samples = len(samples)
    if n_samples < frame_samples:
        return []
    accel = _frames_rms_accel()
    if accel is not None and sys.byteorder == "little":
        fast = _frames_rms_accelerated(accel, samples, n_samples, frame_samples)
        if fast is not None:
            return fast
    math = _lazy("math")
    sumprod = getattr(math, "sumprod", None)     # CPython >= 3.12: C-level dot product, no per-sample bytecode
    inv = 1.0 / frame_samples
    out: list[float] = []
    limit = n_samples - frame_samples + 1
    for i in range(0, limit, frame_samples):
        seg = samples[i:i + frame_samples]
        if sumprod is not None:
            out.append(math.sqrt(sumprod(seg, seg) * inv))
            continue
        s2 = 0
        for x in seg:
            s2 += x * x
        out.append(math.sqrt(s2 * inv))
    return out


def pcm_frame_rms(pcm_bytes: bytes, frame_samples: int = 480) -> list[float]:
    """Compute per-frame RMS energy (int16 scale) over 16-bit mono PCM bytes."""
    n_bytes = (len(pcm_bytes) // 2) * 2
    if n_bytes < frame_samples * 2 or frame_samples <= 0:
        return []
    samples: Any = None
    views: list[Any] = []
    try:
        if sys.byteorder == "little":
            # Zero-copy lane view: no 1.92 MiB array copy per 60 s chunk.
            try:
                mv = pcm_bytes if isinstance(pcm_bytes, memoryview) else memoryview(pcm_bytes)
                if mv is not pcm_bytes:
                    views.append(mv)
                if mv.format != "B":
                    mv = mv.cast("B")
                    views.append(mv)
                samples = mv[:n_bytes].cast("h")
                views.append(samples)
            except (TypeError, ValueError):
                samples = None
        if samples is None:
            array = _lazy("array")
            samples = array.array("h")
            samples.frombytes(bytes(memoryview(pcm_bytes)[:n_bytes]))
            if sys.byteorder != "little":
                samples.byteswap()
        return frames_rms(samples, frame_samples)
    finally:
        for view in views:
            view.release()


def _adaptive_vad_threshold(rms_list: list[float], base: float = STREAM_VAD_RMS_THRESHOLD) -> float:
    if not rms_list:
        return base
    n = len(rms_list)
    ordered = sorted(rms_list[0:n:max(1, n // 64)])
    p20 = ordered[int(len(ordered) * 0.20)]
    p85 = ordered[int(len(ordered) * 0.85)]
    if p85 <= 120.0:
        return base
    return max(180.0, min(base * 2.5, p20 + 0.18 * (p85 - p20)))


def pcm_has_speech(
    pcm_bytes: bytes,
    sample_rate: int = SAMPLE_RATE,
    threshold: float = STREAM_VAD_RMS_THRESHOLD,
    min_speech_frames: int = 4,
    rms: list[float] | None = None,
) -> bool:
    """True when PCM audio contains enough voiced energy frames (prevents silence hallucinations).

    `rms` accepts a precomputed frame-energy list (incremental VAD cache) to skip the rescan.
    """
    frame_samples = max(1, int(sample_rate * STREAM_VAD_FRAME_MS / 1000))
    if rms is None:
        rms = pcm_frame_rms(pcm_bytes, frame_samples)
    if len(rms) < min_speech_frames:
        return False
    thr = min(threshold, max(160.0, _adaptive_vad_threshold(rms, threshold)))
    voiced = 0
    for r in rms:
        if r >= thr:
            voiced += 1
            if voiced >= min_speech_frames:
                return True
    return False


def find_vad_cut_point(
    pcm_bytes: bytes,
    sample_rate: int = SAMPLE_RATE,
    min_chunk_s: float = STREAM_MIN_CHUNK_S,
    max_chunk_s: float = STREAM_MAX_CHUNK_S,
    silence_ms: int = STREAM_VAD_SILENCE_MS,
    base_threshold: float = STREAM_VAD_RMS_THRESHOLD,
    rms: list[float] | None = None,
) -> tuple[int, bool] | None:
    """Return `(cut_byte_offset, need_overlap)` when ready to emit an incremental chunk, else None.

    `rms` accepts the incrementally cached per-frame energies of `pcm_bytes` (O(T) instead of O(T²)).
    """
    frame_s = STREAM_VAD_FRAME_MS / 1000.0
    frame_samples = max(1, int(sample_rate * frame_s))
    frame_bytes = frame_samples * 2
    if rms is None:
        rms = pcm_frame_rms(pcm_bytes, frame_samples)
    min_f = max(1, int(min_chunk_s / frame_s))
    max_f = min(len(rms), max(min_f + 1, int(max_chunk_s / frame_s)))
    if len(rms) <= min_f:
        return None
    min_sil_frames = max(2, int(silence_ms / STREAM_VAD_FRAME_MS))
    thr = _adaptive_vad_threshold(rms[:max_f], base_threshold)
    run = 0
    best_mid = None
    best_len = 0
    for idx in range(min_f, max_f):
        if rms[idx] < thr:
            run += 1
        else:
            if run >= min_sil_frames and run > best_len:
                best_len = run
                best_mid = idx - run // 2
            run = 0
    if run >= min_sil_frames and run > best_len:
        best_len = run
        best_mid = max_f - run // 2
    if best_mid is not None:
        return best_mid * frame_bytes, False
    total_s = len(pcm_bytes) / float(sample_rate * 2)
    if total_s >= max_chunk_s:
        lo = max(min_f, max_f - max(1, int(1.5 / frame_s)))
        best = min(range(lo, max_f), key=lambda k: rms[k])
        return best * frame_bytes, True
    return None


def _norm_word(word: str) -> str:
    return _re().sub(r"^[^\w]+|[^\w]+$", "", word, flags=_re().UNICODE).lower()


def merge_transcript_chunks(prev: str, nxt: str, had_overlap: bool = False) -> str:
    """Join incremental transcript chunks cleanly, deduplicating overlapping boundary words."""
    left = str(prev or "").strip()
    right = str(nxt or "").strip()
    if right.lower() in ("(empty)", "[empty]", "[blank_audio]"):
        right = ""
    if not left:
        return right
    if not right:
        return left
    # Only the trailing window can match, so the prefix is never tokenized (O(1) in the accumulated text).
    tail = left.rsplit(None, 24)
    if len(tail) > 24:
        pw_tail = tail[1:]
        pw_len = 24
    else:
        pw_tail = tail
        pw_len = len(tail)
    nw = right.split()
    pn = [_norm_word(w) for w in pw_tail[-12:]]
    nn = [_norm_word(w) for w in nw[:12]]
    max_k = min(pw_len, len(nw), 12)
    best_k = 0
    for k in range(max_k, 0, -1):
        if pn[-k:] == nn[:k] and all(pn[-k:]):
            if k >= 2 or had_overlap:
                best_k = k
                break
    if best_k > 0:
        rest = nw[best_k:]
        return left if not rest else left + " " + " ".join(rest)
    return left + " " + right


# ── Optional in-process transcribe.cpp C API ─────────────────

_NATIVE_LIBS: dict = {}


def discover_transcribe_lib(bin_path: str = "") -> str:
    """Find libtranscribe.so ONLY via explicit env, MacShell's CPU-only prefix, transcribe-fast, or system paths.

    precedence MACSHELL_TRANSCRIBE_LIB > ~/.local/lib/macshell-stt > transcribe-fast > stock.
    Never scans third-party application bundles (e.g. OpenKodo's cpu-vulkan package): loading a foreign
    Vulkan-enabled build outside gpu-job is forbidden.
    """
    env = os.environ.get("MACSHELL_TRANSCRIBE_LIB", "")
    if env:
        return os.path.realpath(env) if os.path.isfile(env) else ""
    bench = os.path.join(HOME, "models", "macshell-ai-bench")
    transcribe_src = os.path.join(bench, "tools", "transcribe.cpp")
    stt_prefix = os.path.join(HOME, ".local", "lib", "macshell-stt")
    cands: list[str] = [
        # Default install path (`build-libtranscribe.sh --prefix`) plus the legacy prefix/lib layout.
        os.path.join(stt_prefix, "libtranscribe.so"),
        os.path.join(stt_prefix, "lib", "libtranscribe.so"),
        os.path.join(bench, "r3", "builds", "transcribe-fast", "lib", "libtranscribe.so"),
        os.path.join(bench, "r3", "builds", "transcribe-fast", "lib64", "libtranscribe.so"),
    ]
    if bin_path:
        bdir = os.path.dirname(os.path.abspath(bin_path))
        cands.extend([
            os.path.join(bdir, "libtranscribe.so"),
            os.path.join(bdir, "..", "lib", "libtranscribe.so"),
            os.path.join(bdir, "..", "lib64", "libtranscribe.so"),
        ])
    cands.extend([
        os.path.join(transcribe_src, "build-shared", "lib", "libtranscribe.so"),
        os.path.join(transcribe_src, "build-shared", "src", "libtranscribe.so"),
        os.path.join(transcribe_src, "build", "lib", "libtranscribe.so"),
        os.path.join(transcribe_src, "build", "src", "libtranscribe.so"),
        os.path.join(transcribe_src, "src", "libtranscribe.so"),
        "/usr/lib/libtranscribe.so",
        "/usr/lib64/libtranscribe.so",
        "/usr/local/lib/libtranscribe.so",
        "/usr/local/lib64/libtranscribe.so",
    ])
    for c in cands:
        if c and os.path.isfile(c):
            return os.path.realpath(c)
    try:
        import ctypes.util
        found = ctypes.util.find_library("transcribe")
        if found:
            return found
    except (OSError, ImportError):
        pass
    return ""


def _native_ctypes(lib_path: str):
    """Load libtranscribe.so and define the 0.4.x struct layouts (size-aware params initialized by the library)."""
    lib = _NATIVE_LIBS.get(lib_path)
    if lib is not None:
        return lib
    # review blocker: never let libtranscribe probe libggml-vulkan.so outside gpu-job.
    os.environ["TRANSCRIBE_BACKENDS"] = "cpu"
    import ctypes
    c = ctypes

    class ModelLoadParams(c.Structure):
        _fields_ = [
            ("struct_size", c.c_uint64),
            ("backend", c.c_int),
            ("device", c.c_void_p),
            ("no_mmap", c.c_bool),
            ("metadata_only", c.c_bool),
        ]

    class SessionParams(c.Structure):
        _fields_ = [
            ("struct_size", c.c_uint64),
            ("n_threads", c.c_int),
            ("kv_type", c.c_int),
            ("n_ctx", c.c_int32),
        ]

    class RunParams(c.Structure):
        _fields_ = [
            ("struct_size", c.c_uint64),
            ("task", c.c_int),
            ("timestamps", c.c_int),
            ("pnc", c.c_int),
            ("itn", c.c_int),
            ("diarize", c.c_int),
            ("language", c.c_char_p),
            ("target_language", c.c_char_p),
            ("keep_special_tags", c.c_bool),
            ("family", c.c_void_p),
            ("spec_k_drafts", c.c_int32),
            ("vocabulary", c.c_void_p),
            ("n_vocabulary", c.c_int32),
            ("prompt", c.c_char_p),
            ("prefix", c.c_char_p),
            ("transcript_style", c.c_int),
        ]

    loaded = c.CDLL(lib_path)
    # verify the library's public struct sizes BEFORE any *_init() call can write into our buffers.
    try:
        abi_size = loaded.transcribe_abi_struct_size
    except AttributeError as err:
        raise OSError("libtranscribe.so lacks transcribe_abi_struct_size ABI guard") from err
    abi_size.restype = c.c_size_t
    abi_size.argtypes = [c.c_int]
    for which, struct_cls, label in (
        (0, ModelLoadParams, "ModelLoadParams"),
        (1, SessionParams, "SessionParams"),
        (2, RunParams, "RunParams"),
    ):
        try:
            got = int(abi_size(which))
        except (TypeError, ValueError, OverflowError) as err:
            raise OSError(f"libtranscribe ABI query failed for {label}: {err}") from err
        want = int(c.sizeof(struct_cls))
        if got == 0 or got != want:
            raise OSError(
                f"libtranscribe ABI size mismatch for {label}: library={got} binding={want}"
            )
    loaded.transcribe_model_load_file.restype = c.c_int
    loaded.transcribe_model_load_file.argtypes = [c.c_char_p, c.POINTER(ModelLoadParams), c.POINTER(c.c_void_p)]
    loaded.transcribe_model_load_params_init.restype = None
    loaded.transcribe_model_load_params_init.argtypes = [c.POINTER(ModelLoadParams)]
    loaded.transcribe_model_free.restype = None
    loaded.transcribe_model_free.argtypes = [c.c_void_p]
    loaded.transcribe_session_params_init.restype = None
    loaded.transcribe_session_params_init.argtypes = [c.POINTER(SessionParams)]
    loaded.transcribe_session_init.restype = c.c_int
    loaded.transcribe_session_init.argtypes = [c.c_void_p, c.POINTER(SessionParams), c.POINTER(c.c_void_p)]
    loaded.transcribe_session_free.restype = None
    loaded.transcribe_session_free.argtypes = [c.c_void_p]
    loaded.transcribe_run_params_init.restype = None
    loaded.transcribe_run_params_init.argtypes = [c.POINTER(RunParams)]
    loaded.transcribe_run.restype = c.c_int
    loaded.transcribe_run.argtypes = [c.c_void_p, c.POINTER(c.c_float), c.c_int, c.POINTER(RunParams)]
    loaded.transcribe_full_text.restype = c.c_char_p
    loaded.transcribe_full_text.argtypes = [c.c_void_p]
    loaded.transcribe_status_string.restype = c.c_char_p
    loaded.transcribe_status_string.argtypes = [c.c_int]
    loaded.transcribe_backend_available.restype = c.c_bool
    loaded.transcribe_backend_available.argtypes = [c.c_int]
    wrapped = {
        "lib": loaded, "ctypes": c, "ModelLoadParams": ModelLoadParams,
        "SessionParams": SessionParams, "RunParams": RunParams, "path": lib_path,
    }
    _NATIVE_LIBS[lib_path] = wrapped
    return wrapped


_S16LE_ACCEL: list[Any] = []      # [callable | None] one-shot feature detection cache
_FRAMES_RMS_ACCEL: list[Any] = []  # [(raw fn, ctypes) | None] feature detection cache
_BUFFER_PROTOCOL: list[Any] = []   # [(Py_buffer type, acquire, release) | None] one-shot probe


def _buffer_protocol(c: Any) -> Any:
    """`PyObject_GetBuffer` bridge, probed once: it exposes the address of a read-only buffer without copying."""
    if _BUFFER_PROTOCOL:
        return _BUFFER_PROTOCOL[0]
    proto = None
    try:
        class _PyBuffer(c.Structure):
            _fields_ = [
                ("buf", c.c_void_p), ("obj", c.c_void_p), ("len", c.c_ssize_t),
                ("itemsize", c.c_ssize_t), ("readonly", c.c_int), ("ndim", c.c_int),
                ("format", c.c_char_p), ("shape", c.c_void_p), ("strides", c.c_void_p),
                ("suboffsets", c.c_void_p), ("internal", c.c_void_p),
            ]
        acquire = c.pythonapi.PyObject_GetBuffer
        acquire.argtypes = [c.py_object, c.POINTER(_PyBuffer), c.c_int]
        acquire.restype = c.c_int
        release = c.pythonapi.PyBuffer_Release
        release.argtypes = [c.POINTER(_PyBuffer)]
        release.restype = None
        proto = (_PyBuffer, acquire, release)
    except (AttributeError, OSError, TypeError, ValueError):
        proto = None
    _BUFFER_PROTOCOL.append(proto)
    return proto


def _frames_rms_accelerated(accel: Any, samples: Any, n_samples: int, frame_samples: int) -> list[float] | None:
    """SIMD frame RMS over the sample buffer without copying it; None when no safe pointer path exists."""
    raw, c = accel
    keep = None
    view = None
    proto = None
    try:
        if isinstance(samples, memoryview):
            mv = samples
        else:
            try:
                mv = memoryview(samples)
            except TypeError:
                arr = _lazy("array").array("h", samples)
                mv = memoryview(arr)
                keep = arr
        if mv.format != "h":
            mv = mv.cast("h")
        n_samples = len(mv)
        if not mv.c_contiguous:
            return None
        bv = mv.cast("B")
        if bv.readonly:
            proto = _buffer_protocol(c)
            if proto is not None:
                candidate = proto[0]()
                acquired = False
                try:
                    acquired = proto[1](bv, c.byref(candidate), 0) == 0
                except BufferError:
                    acquired = False
                if acquired:
                    view = candidate
                    ptr = c.c_void_p(view.buf)
            if view is None:
                payload = bv.tobytes()
                ptr = c.cast(c.c_char_p(payload), c.c_void_p).value
                keep = payload
        else:
            anchor = c.c_char.from_buffer(bv)
            ptr = c.addressof(anchor)
            keep = anchor
        n_frames = n_samples // frame_samples
        dst = (c.c_float * n_frames)()
        count = int(raw(ptr, n_samples, frame_samples, c.cast(dst, c.c_void_p)))
        if count == n_frames:
            return list(dst)
        return None
    except (OSError, TypeError, ValueError, BufferError):
        return None
    finally:
        if view is not None and proto is not None:
            proto[2](c.byref(view))


def _s16le_to_f32_accel() -> Any:
    """Optional SIMD `s16le_to_f32` helper, feature-detected once via ai_core.load_vec_accel_symbol (None when absent)."""
    if _S16LE_ACCEL:
        return _S16LE_ACCEL[0]
    fn = None
    try:
        loaded = _load("ai_core").load_vec_accel_symbol(
            "s16le_to_f32",
            lambda c: [c.c_void_p, c.c_size_t, c.c_void_p],
            lambda _c: None,
            here=HERE,
        )
    except (OSError, AttributeError, ValueError, TypeError):
        loaded = None
    if loaded is not None:
        raw, c, _lib = loaded

        def _call(src: Any, n: int, dst: Any, _raw: Any = raw, _c: Any = c) -> None:
            # A sliced memoryview must reach the bound of the slice, never its base object.
            proto = _buffer_protocol(_c)
            view = None
            try:
                payload: Any = src
                if isinstance(payload, memoryview):
                    try:
                        if payload.format != "B":
                            payload = payload.cast("B")
                        if not payload.c_contiguous:
                            payload = None
                    except (TypeError, ValueError):
                        payload = None
                if isinstance(payload, bytes) or isinstance(payload, memoryview):
                    # Read-only buffers go through PyObject_GetBuffer: the pointer is the address of
                    # the live bytes, so no 1.92 MiB copy per 60 s chunk.
                    if proto is not None:
                        candidate = proto[0]()
                        acquired = False
                        try:
                            acquired = proto[1](payload, _c.byref(candidate), 0) == 0
                        except BufferError:
                            acquired = False
                        if acquired:
                            view = candidate
                            _raw(_c.c_void_p(view.buf), n, dst)
                            return
                    data = payload if isinstance(payload, bytes) else payload.tobytes()
                    _raw(_c.c_char_p(data), n, dst)
                    return
                payload = payload if payload is not None else src
                anchor = _c.c_char.from_buffer(payload)
                _raw(_c.addressof(anchor), n, dst)
            finally:
                if view is not None and proto is not None:
                    proto[2](_c.byref(view))

        fn = _call
    _S16LE_ACCEL.append(fn)
    return fn


def _frames_rms_accel() -> Any:
    """Optional SIMD `frames_rms_s16le` helper, additive on ABI v3+ libraries (None when absent)."""
    if _FRAMES_RMS_ACCEL:
        return _FRAMES_RMS_ACCEL[0]
    fn = None
    try:
        loaded = _load("ai_core").load_vec_accel_symbol(
            "frames_rms_s16le",
            lambda c: [c.c_void_p, c.c_size_t, c.c_size_t, c.c_void_p],
            lambda c: c.c_size_t,
            here=HERE,
        )
    except (OSError, AttributeError, ValueError, TypeError):
        loaded = None
    if loaded is not None:
        raw, c, _lib = loaded
        fn = (raw, c)
    _FRAMES_RMS_ACCEL.append(fn)
    return fn


def _pcm_s16le_to_f32(frames: bytes, c: Any) -> tuple[Any, int]:
    """Convert little-endian int16 PCM bytes to a ctypes c_float array without any LUT.

    Zero-LUT: no 65 536-entry 2.81 MiB tuple and no 23 ms first-call build. The lane view is zero-copy
    (`memoryview.cast("h")`), the scaling runs as one C-level list/array construction, and the ctypes
    array is a zero-copy view over the float array (`from_buffer`, keeps it alive).
    """
    n = len(frames) // 2
    if n <= 0:
        return (c.c_float * 0)(), 0
    views: list[Any] = []
    try:
        if len(frames) != n * 2:
            frames = frames[: n * 2]
            if isinstance(frames, memoryview):
                views.append(frames)
        inv = 1.0 / 32768.0
        accel = _s16le_to_f32_accel()
        if accel is not None and sys.byteorder == "little" and isinstance(frames, (bytes, bytearray, memoryview)):
            dst = (c.c_float * n)()
            try:
                accel(frames, n, dst)
                return dst, n
            except (OSError, TypeError, ValueError):
                pass
        array = _lazy("array")
        ints: Any = None
        if sys.byteorder == "little":
            try:
                mv = frames if isinstance(frames, memoryview) else memoryview(frames)
                if mv is not frames:
                    views.append(mv)
                if mv.format != "B":
                    mv = mv.cast("B")
                    views.append(mv)
                ints = mv.cast("h")
                views.append(ints)
            except (TypeError, ValueError):
                ints = None
        if ints is None:
            s_ints = array.array("h")
            s_ints.frombytes(bytes(memoryview(frames)) if isinstance(frames, memoryview) else frames)
            if sys.byteorder != "little":
                s_ints.byteswap()
            ints = s_ints
        # One C-level array construction from a map iterator: no intermediate float list (0 MB temp alloc).
        floats = array.array("f", map(inv.__mul__, ints))
        return (c.c_float * n).from_buffer(floats), n
    finally:
        for view in views:
            view.release()


def _make_wake_pipe() -> tuple[int, int]:
    """Create a non-blocking, close-on-exec wake pipe for 0-Hz idle select() loops."""
    if hasattr(os, "pipe2"):
        flags = getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
        return os.pipe2(flags)
    r_fd, w_fd = os.pipe()
    os.set_blocking(r_fd, False)
    os.set_blocking(w_fd, False)
    return r_fd, w_fd


class _NativeTranscribeSession:
    """Loaded transcribe.cpp model + session, reused in-process across chunks (no per-chunk process fork)."""

    def __init__(self, wrapped: dict, model: Any, session: Any, threads: int) -> None:
        self._w = wrapped
        self._model = model
        self._session = session
        self.threads = threads

    @staticmethod
    def _error(wrapped: dict, status: int) -> str:
        msg = wrapped["lib"].transcribe_status_string(int(status))
        return msg.decode("utf-8", "replace") if msg else f"status {status}"

    def transcribe(self, wav_path: str = "", language: str = "auto", timeout: float = 300.0,
                   allow_empty: bool = False, pcm: bytes | None = None) -> dict[str, Any]:
        """Transcribe a WAV file or raw in-memory 16 kHz mono s16le PCM (no disk roundtrip)."""
        c = self._w["ctypes"]
        if pcm is not None:
            # Direct in-memory PCM: the streaming path already has these bytes, no chunk WAV on disk.
            frames = pcm if len(pcm) % 2 == 0 else pcm[: len(pcm) - 1]
        else:
            if not wav_path:
                raise RuntimeError("in-process transcribe requires a WAV path or PCM bytes")
            import wave
            with wave.open(str(wav_path), "rb") as w:
                if w.getsampwidth() != 2:
                    raise RuntimeError("in-process transcribe requires 16-bit PCM WAV")
                rate = w.getframerate()
                channels = w.getnchannels()
                frames = w.readframes(w.getnframes())
            if rate != SAMPLE_RATE or channels != 1:
                raise RuntimeError("in-process transcribe requires 16 kHz mono WAV")
        pcm, n = _pcm_s16le_to_f32(frames, c)
        if n <= 0:
            if allow_empty:
                return {"text": "", "realtime": None}
            raise RuntimeError("transcribe.cpp returned no transcript")
        rp = self._w["RunParams"]()
        self._w["lib"].transcribe_run_params_init(c.byref(rp))
        rp.task = 0            # TRANSCRIBE_TASK_TRANSCRIBE
        rp.timestamps = 0      # TRANSCRIBE_TIMESTAMPS_NONE
        lang = str(language or "auto")
        lang_b = lang.encode("utf-8") if lang.lower() != "auto" else None
        rp.language = lang_b
        status = self._w["lib"].transcribe_run(self._session, pcm, n, c.byref(rp))
        if status != 0:
            raise RuntimeError(self._error(self._w, status))
        raw = self._w["lib"].transcribe_full_text(self._session)
        text = raw.decode("utf-8", "replace").strip() if raw else ""
        if text.lower() in ("(empty)", "[empty]", "[blank_audio]"):
            text = ""
        if not text and not allow_empty:
            raise RuntimeError("transcribe.cpp returned no transcript")
        return {"text": text, "realtime": None}

    def close(self) -> None:
        lib = self._w["lib"]
        sess, self._session = self._session, None
        model, self._model = self._model, None
        try:
            if sess:
                lib.transcribe_session_free(sess)
        finally:
            if model:
                lib.transcribe_model_free(model)


def open_native_transcribe_session(
    weights: str,
    bin_path: str = "",
    threads: int | None = None,
    nano: bool = False,
) -> _NativeTranscribeSession:
    """Load the GGUF once into libtranscribe.so on the CPU backend; raises when the library is unavailable."""
    if os.environ.get("MACSHELL_TRANSCRIBE_NATIVE", "1") == "0":
        raise OSError("native transcribe disabled")
    lib_path = discover_transcribe_lib(bin_path)
    if not lib_path:
        raise OSError("libtranscribe.so not found")
    if not weights or not os.path.isfile(weights):
        raise OSError("Cohere Transcribe model not found")
    # review blocker: force CPU backends BEFORE CDLL/load_file so Vulkan is never touched outside gpu-job.
    os.environ["TRANSCRIBE_BACKENDS"] = "cpu"
    wrapped = _native_ctypes(lib_path)
    c = wrapped["ctypes"]
    lib = wrapped["lib"]
    model = c.c_void_p()
    lp = wrapped["ModelLoadParams"]()
    lib.transcribe_model_load_params_init(c.byref(lp))
    lp.backend = 1         # TRANSCRIBE_BACKEND_CPU: never initialize Vulkan/GPU outside gpu-job
    status = lib.transcribe_model_load_file(os.fsencode(weights), c.byref(lp), c.byref(model))
    if status != 0 or not model:
        raise RuntimeError("libtranscribe model load failed: " + _NativeTranscribeSession._error(wrapped, status))
    try:
        sp = wrapped["SessionParams"]()
        lib.transcribe_session_params_init(c.byref(sp))
        n_thr = int(threads) if threads else int(AI_RUNTIME.stt_native_threads(nano))
        sp.n_threads = max(1, n_thr)
        session = c.c_void_p()
        status = lib.transcribe_session_init(model, c.byref(sp), c.byref(session))
        if status != 0 or not session:
            raise RuntimeError("libtranscribe session init failed: " + _NativeTranscribeSession._error(wrapped, status))
        return _NativeTranscribeSession(wrapped, model, session, sp.n_threads)
    except Exception:
        lib.transcribe_model_free(model)
        raise


# ── Persistent warm STT worker (0600 Unix socket, idle unload, 2-slot dual-model LRU) ─

def _adaptive_stt_threads(nano: bool = False, native: bool = False) -> int:
    """Thread count (native: t=12 Nano / <=12 Q4; CLI: Stage-3), reduced on a contended host."""
    base = int(AI_RUNTIME.stt_native_threads(nano) if native else AI_RUNTIME.stt_threads(nano))
    try:
        load1 = float(os.getloadavg()[0])
        cpus = int(os.cpu_count() or 1)
    except (OSError, AttributeError, ValueError):
        return base
    if cpus >= 8 and load1 > cpus * 0.5:
        return max(4, min(base, 6))
    if cpus < 8 and load1 > cpus * 0.5:
        return max(2, min(base, cpus // 2))
    return base


class SttModelSession:
    """2-slot LRU cache keeping Nano Q8 + Q4 warm in RAM (0 ms swap) with clean idle unload."""

    def __init__(self, loader=None, runner=None, unloader=None, max_slots: int | None = None) -> None:
        self._loader = loader
        self._runner = runner
        self._unloader = unloader
        if max_slots is not None:
            self.max_slots = max(1, int(max_slots))
        elif loader is None and runner is None:
            self.max_slots = int(AI_RUNTIME.stt_cache_slots())
        else:
            # Preserve single-slot eviction semantics for legacy custom-mock callers omitting max_slots.
            self.max_slots = 1
        self._slots: Any = _lazy("collections").OrderedDict()
        self._loaded_keys_snapshot: tuple[tuple[str, str, bool, int | None], ...] = ()
        self.loaded_key: tuple[str, str, bool, int | None] | None = None
        self.handle: Any = None
        self.load_count = 0
        self.requests = 0
        self.backend = "custom" if loader or runner else "mmap-cli"
        self._native: _NativeTranscribeSession | None = None
        self._active_threads: int | None = None
        self._mm: Any = None
        self._fd: int | None = None

    @property
    def slot_count(self) -> int:
        return len(self._slots)

    @property
    def loaded_keys(self) -> list[tuple[str, str, bool, int | None]]:
        return list(self._loaded_keys_snapshot)

    def _sync_active(self, key: tuple[str, str, bool, int | None] | None = None) -> None:
        self._loaded_keys_snapshot = tuple(self._slots.keys())
        if key is None or key not in self._slots:
            if not self._slots:
                self.loaded_key = None
                self.handle = None
                self._native = None
                self._active_threads = None
                self._mm = None
                self._fd = None
                return
            key = next(reversed(self._slots))
        slot = self._slots[key]
        self.loaded_key = key
        self.handle = slot["handle"]
        self._native = slot["native"]
        self._active_threads = slot["active_threads"]
        self.backend = slot["backend"]
        self._mm = slot["mm"]
        self._fd = slot["fd"]

    @staticmethod
    def _release_slot_mmap(slot: dict[str, Any]) -> None:
        mm = slot.get("mm")
        fd = slot.get("fd")
        slot["mm"] = None
        slot["fd"] = None
        if mm is not None:
            try:
                mmap_mod = _lazy("mmap")
                dontneed = getattr(mmap_mod, "MADV_DONTNEED", None)
                if dontneed is not None:
                    mm.madvise(dontneed)
            except (OSError, ValueError):
                pass
            try:
                mm.close()
            except (OSError, ValueError):
                pass
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def _unload_slot(self, slot: dict[str, Any]) -> None:
        native = slot.get("native")
        handle = slot.get("handle")
        slot["native"] = None
        slot["handle"] = None
        if native is not None:
            try:
                native.close()
            except (OSError, RuntimeError, ValueError):
                pass
        if self._unloader is not None:
            try:
                self._unloader(handle)
            except (OSError, RuntimeError, ValueError):
                pass
        self._release_slot_mmap(slot)

    def _release_mmap(self) -> None:
        if self.loaded_key is not None and self.loaded_key in self._slots:
            self._release_slot_mmap(self._slots[self.loaded_key])
        self._mm = None
        self._fd = None

    def unload(self, key: tuple[str, str, bool, int | None] | None = None) -> None:
        if key is not None:
            slot = self._slots.pop(key, None)
            if slot is not None:
                self._unload_slot(slot)
            self._sync_active()
            return
        if not self._slots:
            self._sync_active()
            return
        # Unload all cached sessions (oldest -> newest) so idle unload frees both Nano Q8 and Q4.
        slots = list(self._slots.values())
        self._slots.clear()
        self._sync_active()
        for slot in slots:
            self._unload_slot(slot)

    def ensure_loaded(
        self,
        model: str = "",
        bin_path: str = "",
        nano: bool | None = None,
        threads: int | None = None,
    ) -> tuple[bool, float]:
        """Ensure the model is warm/loaded in the LRU cache. Returns `(reused, load_ms)`."""
        weights = model or TRANSCRIBE_MODEL
        binary = bin_path or TRANSCRIBE_BIN
        is_nano = (str(weights) == str(TRANSCRIBE_NANO_MODEL)) if nano is None else bool(nano)
        key = (str(weights), str(binary), is_nano, threads)
        if key in self._slots:
            self._slots.move_to_end(key)
            self._sync_active(key)
            return True, 0.0
        while len(self._slots) >= self.max_slots:
            _old_key, old_slot = self._slots.popitem(last=False)
            self._unload_slot(old_slot)
        self._sync_active()
        t0 = time.monotonic()
        slot: dict[str, Any] = {
            "handle": None,
            "native": None,
            "active_threads": threads,
            "backend": "custom" if self._loader or self._runner else "mmap-cli",
            "mm": None,
            "fd": None,
        }
        if self._loader is not None:
            slot["handle"] = self._loader(weights, binary, is_nano, threads)
        else:
            if not weights or not os.path.exists(weights):
                raise RuntimeError(
                    "Cohere Transcribe model not found. Set MACSHELL_TRANSCRIBE_MODEL to a GGUF file."
                )
            native = None
            # ggml threads spin at barriers: more threads than CPUs we may run on (taskset, worker-job) make a chunk ~5x slower.
            native_threads = threads if threads is not None else min(
                _adaptive_stt_threads(is_nano, native=True), len(os.sched_getaffinity(0)))
            if os.environ.get("MACSHELL_TRANSCRIBE_NATIVE", "1") != "0":
                try:
                    native = open_native_transcribe_session(
                        weights, binary, threads=native_threads, nano=is_nano
                    )
                except (OSError, RuntimeError, ValueError):
                    native = None
            if native is not None:
                slot["native"] = native
                slot["handle"] = native
                slot["active_threads"] = native.threads
                slot["backend"] = "ctypes"
            else:
                if not binary or not os.path.exists(binary):
                    raise RuntimeError(
                        "transcribe.cpp not found. Set MACSHELL_TRANSCRIBE_BIN or install transcribe-cli."
                    )
                cli_threads = threads if threads is not None else _adaptive_stt_threads(is_nano, native=False)
                slot["active_threads"] = cli_threads
                slot["backend"] = "mmap-cli"
                # Keep the GGUF memory-mapped & pre-faulted in the persistent worker so page-cache weights stay
                # resident across chunks and consecutive recordings (released via MADV_DONTNEED on idle unload).
                fd = os.open(weights, os.O_RDONLY)
                try:
                    size = os.fstat(fd).st_size
                    if size > 0:
                        mmap_mod = _lazy("mmap")
                        mm = mmap_mod.mmap(fd, 0, access=mmap_mod.ACCESS_READ)
                        willneed = getattr(mmap_mod, "MADV_WILLNEED", None)
                        if willneed is not None:
                            try:
                                mm.madvise(willneed)
                            except OSError:
                                pass
                        slot["mm"] = mm
                        slot["fd"] = fd
                    else:
                        os.close(fd)
                except Exception:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    raise
        self._slots[key] = slot
        self._sync_active(key)
        self.load_count += 1
        return False, (time.monotonic() - t0) * 1000.0

    def transcribe(
        self,
        wav_path: str = "",
        model: str = "",
        bin_path: str = "",
        language: str = "auto",
        nano: bool | None = None,
        threads: int | None = None,
        timeout: float = 300.0,
        allow_empty: bool = False,
        pcm: bytes | None = None,
    ) -> dict[str, Any]:
        reused, load_ms = self.ensure_loaded(model=model, bin_path=bin_path, nano=nano, threads=threads)
        t0 = time.monotonic()
        loaded = self.loaded_key
        if loaded is None or loaded not in self._slots:
            raise RuntimeError("STT model failed to load")
        slot = self._slots[loaded]
        weights, binary, is_nano, thr = loaded
        if thr is None:
            thr = slot["active_threads"]
        pcm_tmpdir = ""
        if pcm is not None and not wav_path:
            if self._runner is None and slot["native"] is not None:
                # hand the in-memory PCM straight to transcribe.cpp, no chunk WAV on disk.
                res = slot["native"].transcribe(
                    language=language,
                    timeout=timeout,
                    allow_empty=allow_empty,
                    pcm=pcm,
                )
                self.requests += 1
                out = dict(res)
                out["reused"] = reused
                out["loadCount"] = self.load_count
                out["cachedModels"] = len(self._slots)
                out["loadMs"] = round(load_ms, 2)
                out["elapsedMs"] = round((time.monotonic() - t0) * 1000.0, 2)
                return out
            # Runner / CLI backends take a path: materialise one temporary WAV, never inside the tmpdir.
            pcm_tmpdir = _tempfile().mkdtemp(prefix="stt-pcm-")
            wav_path = os.path.join(pcm_tmpdir, "chunk.wav")
            write_pcm_wav(wav_path, pcm)
        try:
            res = self._transcribe_loaded(slot, wav_path, weights, binary, is_nano, thr, language,
                                          timeout, allow_empty)
        finally:
            if pcm_tmpdir:
                _shutil().rmtree(pcm_tmpdir, ignore_errors=True)
        self.requests += 1
        out = dict(res)
        out["reused"] = reused
        out["loadCount"] = self.load_count
        out["cachedModels"] = len(self._slots)
        out["loadMs"] = round(load_ms, 2)
        out["elapsedMs"] = round((time.monotonic() - t0) * 1000.0, 2)
        return out

    def _transcribe_loaded(
        self,
        slot: dict[str, Any],
        wav_path: str,
        weights: str,
        binary: str,
        is_nano: bool,
        thr: int,
        language: str,
        timeout: float,
        allow_empty: bool,
    ) -> dict[str, Any]:
        if self._runner is not None:
            res = self._runner(
                slot["handle"],
                wav_path,
                model=weights,
                bin_path=binary,
                language=language,
                nano=is_nano,
                threads=thr,
                timeout=timeout,
                allow_empty=allow_empty,
            )
            if isinstance(res, str):
                res = {"text": res, "realtime": None}
        elif slot["native"] is not None:
            res = slot["native"].transcribe(
                wav_path,
                language=language,
                timeout=timeout,
                allow_empty=allow_empty,
            )
        else:
            res = _run_transcribe_cli(
                wav_path,
                model=weights,
                bin_path=binary,
                language=language,
                timeout=timeout,
                threads=thr,
                nano=is_nano,
                allow_empty=allow_empty,
            )
        return res if isinstance(res, dict) else {"text": str(res or ""), "realtime": None}


class SttWorker:
    """Stateful request dispatcher for the persistent STT worker socket server."""

    def __init__(self, session: SttModelSession | None = None, idle_timeout: float | None = None) -> None:
        self.session = session or SttModelSession()
        self.idle_timeout = _resolve_worker_idle(idle_timeout)
        self.last_activity = time.monotonic()
        self.lock = _threading().RLock()

    def status(self) -> dict[str, Any]:
        # Lock-free: ping/status must answer immediately even while a chunk transcribes under self.lock.
        keys = self.session._loaded_keys_snapshot
        key = self.session.loaded_key
        return {
            "ok": True,
            "pid": os.getpid(),
            "loaded": key is not None,
            "model": key[0] if key else "",
            "loadedModels": [k[0] for k in keys],
            "cacheSlots": self.session.max_slots,
            "backend": self.session.backend,
            "loadCount": self.session.load_count,
            "requests": self.session.requests,
            "idleTimeout": self.idle_timeout,
        }

    def handle(self, req: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Handle one NDJSON worker request. Returns `(response, should_stop)`."""
        cmd = str(req.get("cmd", ""))
        self.last_activity = time.monotonic()
        if cmd in ("ping", "status"):
            return self.status(), False
        if cmd == "warmup":
            try:
                with self.lock:
                    reused, load_ms = self.session.ensure_loaded(
                        model=str(req.get("model", "")),
                        bin_path=str(req.get("binPath", "")),
                        nano=req.get("nano"),
                        threads=req.get("threads"),
                    )
                    resp = self.status()
                    resp["reused"] = reused
                    resp["loadMs"] = round(load_ms, 2)
                self.last_activity = time.monotonic()
                return resp, False
            except (OSError, RuntimeError, ValueError) as err:
                return {"ok": False, "error": _text(err), "loadCount": self.session.load_count}, False
        if cmd == "transcribe":
            wav_path = str(req.get("wavPath", ""))
            pcm = req.get("_pcm")
            if pcm is None:
                pcm = _decode_pcm_b64(req.get("pcmB64"))
            if not wav_path and pcm is None:
                return {"ok": False, "error": "missing wavPath"}, False
            try:
                with self.lock:
                    res = self.session.transcribe(
                        wav_path,
                        model=str(req.get("model", "")),
                        bin_path=str(req.get("binPath", "")),
                        language=str(req.get("language", "auto")),
                        nano=req.get("nano"),
                        threads=req.get("threads"),
                        timeout=float(req.get("timeout", 300.0)),
                        allow_empty=bool(req.get("allowEmpty", False)),
                        pcm=pcm,
                    )
                self.last_activity = time.monotonic()
                return {"ok": True, **res}, False
            except (OSError, RuntimeError, ValueError) as err:
                self.last_activity = time.monotonic()
                return {"ok": False, "error": _text(err), "loadCount": self.session.load_count}, False
        if cmd == "unload":
            with self.lock:
                self.session.unload()
                return self.status(), False
        if cmd == "shutdown":
            with self.lock:
                self.session.unload()
            return {"ok": True, "state": "shutdown", "loadCount": self.session.load_count}, True
        return {"ok": False, "error": f"unknown worker command: {cmd}"}, False

    def cleanup(self) -> None:
        with self.lock:
            self.session.unload()


def worker_serve(
    socket_path: str | None = None,
    idle_timeout: float | None = None,
    worker: SttWorker | None = None,
) -> int:
    """Run the persistent warm STT worker on a 0600 Unix socket with automatic idle unload & exit."""
    sock_path = _resolve_worker_socket(socket_path)
    lock_path = os.path.splitext(sock_path)[0] + ".lock"
    if os.path.dirname(sock_path) == RUNTIME_DIR:
        _load("ai_core").ensure_runtime_dir(RUNTIME_DIR)
    else:
        _Path(sock_path).parent.mkdir(parents=True, exist_ok=True)
    fcntl = _lazy("fcntl")
    lock_file = os.fdopen(_load("ai_core").open_secure_file(lock_path, os.O_WRONLY | os.O_CREAT, 0o600), "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_file.close()
        return 0  # another worker already owns this socket

    w = worker or SttWorker(idle_timeout=idle_timeout)
    if idle_timeout is not None:
        w.idle_timeout = _resolve_worker_idle(idle_timeout)
    stop_event = _threading().Event()
    ac = _load("ai_core")
    server: Any = None
    wake_r, wake_w = _make_wake_pipe()
    wake_lock = _threading().RLock()
    wake_closed = [False]
    conns: set = set()
    conns_lock = _threading().Lock()
    conn_sem = _threading().BoundedSemaphore(32)
    workers: list[Any] = []
    bound_inode: int | None = None
    ino_ref = [-1]      # one idempotent owner for the inotify fd (cleanup() + finally, never leaked)

    def close_ino() -> None:
        fd, ino_ref[0] = ino_ref[0], -1
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass

    def wake() -> None:
        with wake_lock:
            if wake_closed[0]:
                return
            try:
                os.write(wake_w, b"x")
            except OSError:
                pass

    def close_wake() -> None:
        with wake_lock:
            if wake_closed[0]:
                return
            wake_closed[0] = True
            for fd in (wake_r, wake_w):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def close_client_sockets() -> None:
        with conns_lock:
            open_conns = list(conns)
        for c in open_conns:
            _shutdown_socket(c)

    def cleanup() -> None:
        try:
            w.cleanup()
        except (OSError, RuntimeError, ValueError):
            pass
        close_client_sockets()
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        _unlink_socket_if_inode(sock_path, bound_inode)
        close_ino()
        close_wake()

    select = _lazy("select")
    struct = _lazy("struct")
    my_uid = os.getuid()
    active_lock = _threading().Lock()
    active = [0]
    busy = [0]

    def handle_conn(conn: Any) -> None:
        try:
            try:
                uid = struct.unpack("3i", conn.getsockopt(_socket().SOL_SOCKET, _socket().SO_PEERCRED, 12))[1]
                if uid != my_uid:
                    return
                reader = _LineReader(limit=MAX_DAEMON_LINE, read_timeout=None)
                while not stop_event.is_set():
                    raw = reader.read_line(conn)
                    if not raw:
                        break
                    try:
                        req = _json().loads(raw)
                    except (ValueError, RecursionError) as err:
                        conn.sendall((_json().dumps({"ok": False, "error": str(err)}, allow_nan=False) + "\n").encode())
                        continue
                    if not isinstance(req, dict):
                        req = {}
                    req.pop("_pcm", None)
                    if str(req.get("cmd", "")) == "transcribe" and req.get("pcmLen") is not None:
                        pcm_len = req.get("pcmLen")
                        if isinstance(pcm_len, bool) or not isinstance(pcm_len, int) or pcm_len < 0 or pcm_len > MAX_WORKER_PCM_BYTES:
                            conn.sendall((_json().dumps({"ok": False, "error": "invalid pcmLen"}, allow_nan=False) + "\n").encode())
                            break
                        with active_lock:
                            busy[0] += 1
                        try:
                            req["_pcm"] = reader.read_exact(conn, pcm_len, read_timeout=REQUEST_READ_TIMEOUT)
                        finally:
                            with active_lock:
                                busy[0] -= 1
                            wake()
                    with active_lock:
                        busy[0] += 1
                    try:
                        resp, should_stop = w.handle(req)
                        conn.sendall((_json().dumps(resp, ensure_ascii=False, allow_nan=False) + "\n").encode())
                    finally:
                        with active_lock:
                            busy[0] -= 1
                        wake()
                    if should_stop:
                        stop_event.set()
                        wake()
                        break
            except (OSError, EOFError, ValueError, RecursionError, struct.error) as err:
                try:
                    conn.sendall((_json().dumps({"ok": False, "error": str(err)}, allow_nan=False) + "\n").encode())
                except (OSError, EOFError, ValueError, RecursionError):
                    pass
        finally:
            with conns_lock:
                conns.discard(conn)
            try:
                conn.close()
            except OSError:
                pass
            with active_lock:
                active[0] -= 1
            try:
                conn_sem.release()
            except ValueError:
                pass

    sig_mod = _signal()
    sig_guard = None
    atexit = _lazy("atexit")
    try:
        sig_guard = ac.install_wakeup_signals(wake_w, sig_mod=sig_mod)
        server, bound_inode = _bind_daemon_socket(sock_path)
        atexit.register(cleanup)
        server.setblocking(False)
        ino_fd = ac.inotify_watch_dir(os.path.dirname(sock_path) or ".")
        ino_ref[0] = int(ino_fd)
        while not stop_event.is_set() and not sig_guard.signalled:
            if _socket_inode(sock_path) != bound_inode:
                stop_event.set()  # socket was unlinked/replaced externally: exit cleanly
                break
            with active_lock:
                n_busy = busy[0]
            if n_busy == 0:
                remaining = (w.last_activity + w.idle_timeout) - time.monotonic()
                if remaining <= 0:
                    break
                timeout: float | None = remaining  # 0-Hz idle wakeup: sleep until exact idle deadline
            else:
                timeout = None
            watch = [server, wake_r] + ([ino_fd] if ino_fd >= 0 else [])
            try:
                ready, _, _ = select.select(watch, [], [], timeout)
            except InterruptedError:
                continue
            except (OSError, ValueError):
                break
            if sig_guard.signalled:
                stop_event.set()
                break
            if wake_r in ready:
                ac.drain_nonblocking(wake_r)
            if ino_fd >= 0 and ino_fd in ready:
                ac.drain_inotify(ino_fd)
                if not ac.socket_matches(sock_path, bound_inode):
                    stop_event.set()  # event-driven: external unlink/replace of our socket
                    break
            if stop_event.is_set():
                break
            if server not in ready:
                continue
            try:
                conn, _ = server.accept()
            except BlockingIOError:
                continue
            except OSError:
                break
            if not conn_sem.acquire(blocking=False):
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            with conns_lock:
                conns.add(conn)
            with active_lock:
                active[0] += 1
            th = _threading().Thread(target=handle_conn, args=(conn,), daemon=True)
            workers.append(th)
            workers[:] = [t for t in workers if t.is_alive()]
            try:
                th.start()
            except RuntimeError:
                with conns_lock:
                    conns.discard(conn)
                with active_lock:
                    active[0] -= 1
                try:
                    conn.close()
                except OSError:
                    pass
                try:
                    conn_sem.release()
                except ValueError:
                    pass
    finally:
        if sig_guard is not None:
            sig_guard.teardown()
        stop_event.set()
        try:
            w.cleanup()
        except (OSError, RuntimeError, ValueError):
            pass
        close_client_sockets()
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        _join_threads_bounded(workers, 1.0)
        _unlink_socket_if_inode(sock_path, bound_inode)
        close_ino()
        close_wake()
        try:
            atexit.unregister(cleanup)
        except (AttributeError, RuntimeError):
            pass
        try:
            lock_file.close()
        except OSError:
            pass
    return 0


class SttWorkerClient:
    """Unix-socket client for the persistent warm STT worker."""

    def __init__(self, socket_path: str | None = None, idle_timeout: float | None = None) -> None:
        self.socket_path = _resolve_worker_socket(socket_path)
        self.idle_timeout = _resolve_worker_idle(idle_timeout)
        self.spawned = False
        self._proc: Any = None
        self._sock: Any = None
        self._lock = _threading().Lock()

    def _close_sock(self) -> None:
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def __del__(self) -> None:
        try:
            self._close_sock()
        except (AttributeError, OSError):
            pass

    def _exchange(self, sock: Any, payload: dict[str, Any], timeout: float, raw: bytes | None) -> str:
        sock.settimeout(timeout)
        sock.sendall((_json().dumps(payload, ensure_ascii=False, allow_nan=False) + "\n").encode())
        if raw:
            sock.sendall(raw)
        line = _recv_line(sock, read_timeout=timeout)
        if not line:
            raise ConnectionError("worker closed connection")
        return line

    def _persistent_exchange(self, payload: dict[str, Any], timeout: float, raw: bytes | None) -> str | None:
        for attempt in range(2):
            try:
                if self._sock is None:
                    sock = _socket().socket(_socket().AF_UNIX, _socket().SOCK_STREAM)
                    try:
                        sock.settimeout(timeout)
                        sock.connect(str(self.socket_path))
                    except BaseException:
                        try:
                            sock.close()
                        except OSError:
                            pass
                        raise
                    self._sock = sock
                return self._exchange(self._sock, payload, timeout, raw)
            except TimeoutError:
                self._close_sock()
                return None
            except OSError:
                self._close_sock()
                if attempt:
                    return None
        return None

    def _ephemeral_exchange(self, payload: dict[str, Any], timeout: float, raw: bytes | None) -> str | None:
        try:
            with _socket().socket(_socket().AF_UNIX, _socket().SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                sock.connect(str(self.socket_path))
                return self._exchange(sock, payload, timeout, raw)
        except OSError:
            return None

    def request(self, payload: dict[str, Any], timeout: float = 5.0,
                raw: bytes | None = None) -> dict[str, Any] | None:
        if not self.socket_path or not os.path.exists(self.socket_path):
            return None
        if self._lock.acquire(blocking=False):
            try:
                line = self._persistent_exchange(payload, timeout, raw)
            finally:
                self._lock.release()
        else:
            line = self._ephemeral_exchange(payload, timeout, raw)
        if line is None:
            return None
        try:
            data = _json().loads(line)
            return data if isinstance(data, dict) else None
        except (ValueError, RecursionError):
            return None

    def ping(self, timeout: float = 0.4) -> dict[str, Any] | None:
        return self.request({"cmd": "ping"}, timeout=timeout)

    def ensure_running(self, wait: float = 4.0) -> bool:
        if self.ping(timeout=0.3) is not None:
            return True
        if self._proc is not None and self._proc.poll() is not None:
            self._proc = None
        try:
            self._proc = _subprocess().Popen(
                [
                    sys.executable, "-S", "-I", "-B",
                    str(_Path(__file__).resolve()),
                    "worker-serve",
                    "--socket", str(self.socket_path),
                    "--idle-timeout", str(self.idle_timeout),
                ],
                stdout=_subprocess().DEVNULL,
                stderr=_subprocess().DEVNULL,
                stdin=_subprocess().DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError:
            return False
        self.spawned = True
        deadline = time.monotonic() + wait
        delay = 0.01
        while time.monotonic() < deadline:
            if self.ping(timeout=0.3) is not None:
                return True
            time.sleep(delay)
            if delay < 0.05:
                delay = min(0.05, delay * 2)
        return False

    def warmup(self, model: str = "", bin_path: str = "", nano: bool | None = None,
               threads: int | None = None, timeout: float = 30.0) -> dict[str, Any] | None:
        return self.request(
            {"cmd": "warmup", "model": model, "binPath": bin_path, "nano": nano, "threads": threads},
            timeout=timeout,
        )

    def transcribe(
        self,
        wav_path: str = "",
        model: str = "",
        bin_path: str = "",
        language: str = "auto",
        nano: bool | None = None,
        threads: int | None = None,
        timeout: float | None = None,
        allow_empty: bool = False,
        pcm: bytes | None = None,
    ) -> dict[str, Any] | None:
        """Transcribe a WAV path or in-memory 16 kHz mono s16le PCM (no chunk WAV on disk)."""
        timeout = timeout or stt_timeout(wav_path, pcm)
        started = time.monotonic()
        payload: dict[str, Any] = {
            "cmd": "transcribe",
            "model": str(model),
            "binPath": str(bin_path),
            "language": str(language),
            "nano": nano,
            "threads": threads,
            "timeout": float(timeout),
            "allowEmpty": bool(allow_empty),
        }
        raw_pcm: bytes | None = None
        if pcm is not None and not wav_path:
            raw_pcm = bytes(pcm)
            payload["pcmLen"] = len(raw_pcm)
        else:
            payload["wavPath"] = str(wav_path)
        if raw_pcm is None:
            resp = self.request(payload, timeout=timeout + 5.0)
        else:
            try:
                resp = self.request(payload, timeout=timeout + 5.0, raw=raw_pcm)
            except TypeError:
                payload.pop("pcmLen", None)
                payload["pcmB64"] = _encode_pcm_b64(raw_pcm)
                resp = self.request(payload, timeout=timeout + 5.0)
        if resp is None:
            if time.monotonic() - started >= timeout:
                self._kill_worker()     # a native run cannot be interrupted; the caller's replacement must not run beside it
            return None
        if not resp.get("ok"):
            raise RuntimeError(str(resp.get("error") or "stt worker transcription failed"))
        return resp

    def _kill_worker(self) -> None:
        pid = int((self.ping() or {}).get("pid") or (self._proc.pid if self._proc is not None else 0))
        self._close_sock()
        if pid <= 0 or pid == os.getpid():
            return
        sig = _signal().SIGKILL
        try:
            if os.getpgid(pid) == pid:      # started by ensure_running(): its transcribe-cli goes too
                os.killpg(pid, sig)
            else:
                os.kill(pid, sig)
        except OSError:
            return
        if self._proc is not None and self._proc.pid == pid:
            self._proc.wait()
            self._proc = None
        deadline = time.monotonic() + 5.0       # another process may have started it: gone when nobody answers any more
        while self.ping() is not None and time.monotonic() < deadline:
            time.sleep(0.01)

    def shutdown(self, timeout: float = 3.0) -> dict[str, Any] | None:
        try:
            resp = self.request({"cmd": "shutdown"}, timeout=timeout)
        finally:
            self._close_sock()
        if self._proc is not None:
            try:
                self._proc.wait(timeout=timeout)
            except _subprocess().TimeoutExpired:
                try:
                    self._proc.kill()
                    self._proc.wait(timeout=2.0)
                except OSError:
                    pass
            self._proc = None
        return resp


class StreamingTranscriber:
    """Incrementally transcribes VAD-segmented chunks during recording so Stop only processes the final tail."""

    def __init__(
        self,
        wav_path: str,
        tmpdir: str,
        transcribe_fn,
        *,
        model: str = "",
        bin_path: str = "",
        language: str = "auto",
        nano: bool = False,
        partial_model: str = "",
        partial_nano: bool | None = None,
        final_model: str = "",
        final_nano: bool | None = None,
        hybrid: bool = False,
        worker_client: SttWorkerClient | None = None,
        on_partial=None,
        min_chunk_s: float = STREAM_MIN_CHUNK_S,
        max_chunk_s: float = STREAM_MAX_CHUNK_S,
        overlap_s: float = STREAM_OVERLAP_S,
        poll_interval: float = STREAM_POLL_INTERVAL_S,
    ) -> None:
        self.wav_path = wav_path
        self.tmpdir = tmpdir
        self.transcribe_fn = transcribe_fn
        self.model = model
        self.bin_path = bin_path
        self.language = language
        self.nano = nano
        self.partial_model = partial_model or model
        self.partial_nano = bool(nano) if partial_nano is None else bool(partial_nano)
        self.final_model = final_model or model
        self.final_nano = bool(nano) if final_nano is None else bool(final_nano)
        self.hybrid = bool(hybrid) and (self.partial_model != self.final_model)
        self.worker_client = worker_client
        self.on_partial = on_partial
        self.min_chunk_s = min_chunk_s
        self.max_chunk_s = max_chunk_s
        self.overlap_s = overlap_s
        self.poll_interval = poll_interval

        self._stop_event = _threading().Event()
        self._thread: Any = None
        self._data_offset = 0
        self._sample_rate = SAMPLE_RATE
        self._channels = 1
        self._cursor = 0
        self._prev_overlap = False
        self.chunks_processed = 0
        self.transcript = ""
        self.last_error = ""
        self._chunk_idx = 0
        self._chunk_retries = 0
        self.failed_chunks = 0
        # unprocessed tail from the cursor plus its incrementally cached per-frame RMS.
        self._vad_buf = bytearray()
        self._vad_rms: list[float] = []
        self._pcm_reads = 0     # diagnostics: number of PCM bytes read from disk (O(T), never O(T²))
        self._wav_fd = -1       # persistent read-only WAV fd: os.pread() instead of open/seek/read per tick
        self._final_pcm = bytearray()
        self._final_pcm_end = 0
        self._prewarm_thread: Any = None

    def start(self) -> None:
        self._thread = _threading().Thread(target=self._run, daemon=True)
        self._thread.start()

    def _wav_read_fd(self) -> int:
        """Lazily open and keep one read-only WAV fd (closed by finalize()/abort(), idempotent)."""
        if self._wav_fd >= 0:
            return self._wav_fd
        try:
            self._wav_fd = os.open(self.wav_path, os.O_RDONLY)
        except OSError:
            self._wav_fd = -1
        return self._wav_fd

    def _close_wav_fd(self) -> None:
        fd, self._wav_fd = self._wav_fd, -1
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass

    def abort(self) -> None:
        try:
            self._stop_event.set()
            if self._thread is not None and self._thread.is_alive():
                self._thread.join(timeout=5.0)
        finally:
            self._close_wav_fd()

    def _call_stt(
        self,
        wav_path: str,
        allow_empty: bool = False,
        *,
        model: str | None = None,
        nano: bool | None = None,
        pcm: bytes | None = None,
    ) -> dict[str, Any]:
        use_model = self.partial_model if model is None else model
        use_nano = self.partial_nano if nano is None else bool(nano)
        if self.worker_client is not None:
            try:
                if self.worker_client.ensure_running():
                    res = self.worker_client.transcribe(
                        wav_path,
                        model=use_model,
                        bin_path=self.bin_path,
                        language=self.language,
                        nano=use_nano,
                        allow_empty=allow_empty,
                        pcm=pcm,
                    )
                    if res is not None:
                        return res
            except OSError:
                pass
        # forward allow_empty consistently; never swallow missing binary / crash / timeout errors.
        kwargs = {
            "model": use_model,
            "bin_path": self.bin_path,
            "language": self.language,
            "allow_empty": allow_empty,
        }
        if pcm is not None:
            kwargs["pcm"] = pcm
        try:
            return self.transcribe_fn(wav_path, **kwargs)
        except TypeError as err:
            message = _text(err)
            if "pcm" in kwargs and "pcm" in message:
                raise
            if "allow_empty" not in message:
                raise
            kwargs.pop("allow_empty", None)
            return self.transcribe_fn(wav_path, **kwargs)

    def _ensure_header(self) -> bool:
        if self._data_offset > 0:
            return True
        offset, rate, ch = find_wav_data_offset(self.wav_path)
        if offset <= 0 or ch != 1:
            return False
        self._data_offset = offset
        self._sample_rate = rate
        self._channels = ch
        return True

    def _frame_samples(self) -> int:
        return max(1, int(self._sample_rate * STREAM_VAD_FRAME_MS / 1000))

    def _extend_frame_cache(self) -> None:
        """Compute RMS only for frames that arrived since the last poll: O(T) total instead of O(T²)."""
        frame_samples = self._frame_samples()
        frame_bytes = frame_samples * 2
        done = len(self._vad_rms) * frame_bytes
        frames = (len(self._vad_buf) - done) // frame_bytes
        if frames <= 0:
            return
        segment = memoryview(self._vad_buf)[done:done + frames * frame_bytes]
        if sys.byteorder == "little":
            # Zero-copy int16 lane view straight into the C-level RMS loop (no bytes() copy per tick).
            self._vad_rms.extend(frames_rms(segment.cast("h"), frame_samples))
            return
        array = _lazy("array")
        samples = array.array("h")
        samples.frombytes(segment.tobytes())
        samples.byteswap()
        self._vad_rms.extend(frames_rms(samples, frame_samples))

    def _append_new_pcm(self) -> int:
        """Read only bytes beyond the cached tail and extend the incremental frame-RMS cache."""
        if not self._ensure_header():
            return 0
        fd = self._wav_read_fd()
        if fd < 0:
            return 0
        try:
            size = os.fstat(fd).st_size
        except OSError:
            return 0
        start = self._data_offset + self._cursor + len(self._vad_buf)
        avail = ((size - start) // 2) * 2
        if avail <= 0:
            return 0
        try:
            data = os.pread(fd, avail, start)
        except OSError:
            return 0
        if not data:
            return 0
        self._extend_vad_buf(data)
        self._pcm_reads += len(data)
        self._extend_frame_cache()
        return len(data)

    def _read_available_pcm(self) -> bytes:
        """Full unprocessed tail from the cursor (used by finalize; the poll loop stays incremental)."""
        self._append_new_pcm()
        return bytes(self._vad_buf)

    def _quiet_speech(self, rms: list[float]) -> bool:
        if pcm_has_speech(b"", sample_rate=self._sample_rate, threshold=FINAL_QUIET_RMS_THRESHOLD, rms=rms):
            return True
        if len(rms) < 4:
            return False
        ordered = sorted(rms)
        return ordered[-4] >= max(FINAL_FAINT_RMS_THRESHOLD, FINAL_FAINT_RISE * ordered[len(ordered) // 5])

    def _collect_voiced_span(self, start_rel: int, end_rel: int) -> None:
        if not self._ensure_header():
            return
        fd = self._wav_read_fd()
        if fd < 0:
            return
        pad = int((FINAL_VOICED_PAD_MS / 1000.0) * self._sample_rate) * 2
        start_abs = max(self._data_offset, self._data_offset + start_rel - pad)
        end_abs = self._data_offset + end_rel + pad
        try:
            size = os.fstat(fd).st_size
        except OSError:
            return
        avail = ((max(0, size - self._data_offset)) // 2) * 2
        end_abs = min(end_abs, self._data_offset + avail)
        start_abs = max(start_abs, self._final_pcm_end)
        if start_abs & 1:
            start_abs += 1
        if end_abs & 1:
            end_abs -= 1
        if end_abs <= start_abs:
            return
        try:
            data = os.pread(fd, end_abs - start_abs, start_abs)
        except OSError:
            return
        if len(data) & 1:
            data = data[:-1]
        if not data:
            return
        self._final_pcm.extend(data)
        self._final_pcm_end = start_abs + len(data)

    def _extend_vad_buf(self, data: bytes) -> None:
        """Append PCM without tripping over a live memoryview export of the tail buffer.

        The zero-copy VAD path exports views of `_vad_buf`; a tracing tool or test mock retaining such
        a view would make `bytearray.resize()` fail. Rebinding a fresh buffer keeps the hot path safe.
        """
        try:
            self._vad_buf.extend(data)
        except BufferError:
            self._vad_buf = bytearray(self._vad_buf)
            self._vad_buf.extend(data)

    def _trim_vad_buf(self, advance: int) -> None:
        """Consume the first `advance` bytes, rebinding on BufferError (see _extend_vad_buf)."""
        try:
            del self._vad_buf[:advance]
        except BufferError:
            self._vad_buf = bytearray(self._vad_buf[advance:])

    def _advance_cursor(self, advance: int) -> None:
        """Consume `advance` bytes of the cached tail and keep the frame cache aligned with it."""
        frame_bytes = self._frame_samples() * 2
        self._cursor += advance
        if advance > 0:
            self._trim_vad_buf(advance)
            dropped = advance // frame_bytes
            if dropped:
                del self._vad_rms[:dropped]
            if advance % frame_bytes:
                self._vad_rms.clear()   # frame grid shifted: recompute once from the remaining tail
                self._extend_frame_cache()

    def _transcribe_pcm_chunk(self, pcm_bytes: bytes, had_overlap: bool, allow_empty: bool = True) -> None:
        """Transcribe one chunk. Hand the PCM to the worker in memory, no stream-chunk-N.wav roundtrip."""
        self._chunk_idx += 1
        res = None
        if self.worker_client is not None:
            try:
                if self.worker_client.ensure_running():
                    res = self.worker_client.transcribe(
                        model=self.partial_model,
                        bin_path=self.bin_path,
                        language=self.language,
                        nano=self.partial_nano,
                        allow_empty=allow_empty,
                        pcm=pcm_bytes,
                    )
            except (OSError, RuntimeError, ValueError):
                res = None
        if res is None:
            # Runner / CLI backends (and tests) keep working unchanged: they take the WAV path.
            chunk_wav = os.path.join(self.tmpdir, f"stream-chunk-{self._chunk_idx}.wav")
            try:
                write_pcm_wav(chunk_wav, pcm_bytes, sample_rate=self._sample_rate, channels=self._channels)
                res = self._call_stt(chunk_wav, allow_empty=allow_empty)
            finally:
                try:
                    os.unlink(chunk_wav)
                except OSError:
                    pass
        piece = res.get("text", res if isinstance(res, str) else "") if isinstance(res, dict) else str(res or "")
        self.chunks_processed += 1
        merged = merge_transcript_chunks(self.transcript, str(piece), had_overlap=had_overlap)
        if merged != self.transcript:
            self.transcript = merged
            if self.on_partial is not None:
                self.on_partial(self.transcript)

    def _drain_ready_chunks(self) -> None:
        overlap_bytes = int(self.overlap_s * self._sample_rate) * 2
        while not self._stop_event.is_set():
            self._append_new_pcm()
            if not self._vad_buf:
                break
            # Pass the live tail buffer (not a bytes() copy): a poll tick without a cut copies nothing.
            cut = find_vad_cut_point(
                self._vad_buf,
                sample_rate=self._sample_rate,
                min_chunk_s=self.min_chunk_s,
                max_chunk_s=self.max_chunk_s,
                rms=self._vad_rms,
            )
            if cut is None:
                break
            cut_bytes, need_overlap = cut
            if cut_bytes <= 0:
                break
            chunk_pcm = bytes(self._vad_buf[:cut_bytes])   # copy only when a chunk is actually emitted
            step = cut_bytes - (overlap_bytes if need_overlap and cut_bytes > overlap_bytes else 0)
            advance = max(2, (step // 2) * 2)
            had_ov = self._prev_overlap
            frame_bytes = self._frame_samples() * 2
            if not pcm_has_speech(chunk_pcm, sample_rate=self._sample_rate, rms=self._vad_rms[:cut_bytes // frame_bytes]):
                # Silence-skipped chunk: advance past it without touching the transcript.
                if self.hybrid and self._quiet_speech(self._vad_rms[:cut_bytes // frame_bytes]):
                    self._collect_voiced_span(self._cursor, self._cursor + cut_bytes)
                self._advance_cursor(advance)
                self._prev_overlap = need_overlap
                self._chunk_retries = 0
                continue
            self._collect_voiced_span(self._cursor, self._cursor + cut_bytes)
            try:
                self._transcribe_pcm_chunk(chunk_pcm, had_overlap=had_ov, allow_empty=True)
            except (OSError, RuntimeError, ValueError) as err:
                # never advance the cursor before the chunk succeeded: audio stays in the tail.
                self.last_error = _text(err)
                self._chunk_retries += 1
                if self._chunk_retries >= 2:
                    # Repeated failure: remember it and let finalize() fall back to a full-WAV transcription.
                    self.failed_chunks += 1
                    self._advance_cursor(advance)
                    self._prev_overlap = need_overlap
                    self._chunk_retries = 0
                break
            self._chunk_retries = 0
            self._advance_cursor(advance)
            self._prev_overlap = need_overlap

    def _prewarm_final_model(self) -> None:
        if self.worker_client is None:
            return
        try:
            self.worker_client.warmup(
                model=self.final_model,
                bin_path=self.bin_path,
                nano=self.final_nano,
            )
        except (OSError, RuntimeError, ValueError):
            pass

    def _run(self) -> None:
        # Warm the persistent STT worker in parallel with the start of recording (hidden off Stop->Text).
        if self.worker_client is not None and not self._stop_event.is_set():
            try:
                if self.worker_client.ensure_running():
                    self.worker_client.warmup(
                        model=self.partial_model,
                        bin_path=self.bin_path,
                        nano=self.partial_nano,
                    )
                    if self.hybrid and not self._stop_event.is_set():
                        self._prewarm_thread = _threading().Thread(
                            target=self._prewarm_final_model, daemon=True
                        )
                        self._prewarm_thread.start()
            except (OSError, RuntimeError, ValueError):
                pass
        while not self._stop_event.is_set():
            self._drain_ready_chunks()
            if self._stop_event.wait(self.poll_interval):
                break

    def finalize(self) -> dict[str, Any]:
        """Stop background polling, finalize with Q4 (hybrid) or fast Nano tail (stt_stream_fast)."""
        try:
            return self._finalize()
        finally:
            self._close_wav_fd()

    def _finalize(self) -> dict[str, Any]:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=60.0)
        t0 = time.monotonic()
        if self.hybrid:
            # Hybrid dual-model: Nano Q8 gave <50 ms live partials; Q4 renders the authoritative final text.
            if self.failed_chunks == 0:
                tail = self._read_available_pcm()
                if self.chunks_processed == 0 and not pcm_has_speech(
                    tail, sample_rate=self._sample_rate, rms=self._vad_rms
                ):
                    self._final_pcm.clear()   # nothing but quiet speech: no span is certain, so take the whole WAV
                elif tail and self._quiet_speech(self._vad_rms):
                    self._collect_voiced_span(self._cursor, self._cursor + len(tail))
            voiced_pcm = bytes(self._final_pcm) if self.failed_chunks == 0 else b""
            if len(voiced_pcm) > MAX_WORKER_PCM_BYTES:
                voiced_pcm = b""
            if voiced_pcm:
                try:
                    res = self._call_stt(
                        "",
                        allow_empty=False,
                        model=self.final_model,
                        nano=self.final_nano,
                        pcm=voiced_pcm,
                    )
                except TypeError as err:
                    if "pcm" not in _text(err):
                        raise
                    res = self._call_stt(
                        self.wav_path,
                        allow_empty=False,
                        model=self.final_model,
                        nano=self.final_nano,
                    )
            else:
                res = self._call_stt(
                    self.wav_path,
                    allow_empty=False,
                    model=self.final_model,
                    nano=self.final_nano,
                )
            text = res.get("text", res if isinstance(res, str) else "") if isinstance(res, dict) else str(res or "")
            return {
                "text": str(text).strip(),
                "chunks": max(1, self.chunks_processed),
                "streamed": False,
                "hybrid": True,
                "finalModel": self.final_model,
                "partialModel": self.partial_model,
                "stopToTextMs": round((time.monotonic() - t0) * 1000.0, 2),
            }
        if self.failed_chunks > 0:
            # a chunk failed repeatedly; transcribe the complete WAV once so no speech is lost.
            res = self._call_stt(
                self.wav_path,
                allow_empty=False,
                model=self.final_model,
                nano=self.final_nano,
            )
            text = res.get("text", res if isinstance(res, str) else "") if isinstance(res, dict) else str(res or "")
            return {
                "text": str(text).strip(),
                "chunks": max(1, self.chunks_processed),
                "streamed": False,
                "fullFallback": True,
                "failedChunks": self.failed_chunks,
                "stopToTextMs": round((time.monotonic() - t0) * 1000.0, 2),
            }
        if self.chunks_processed > 0:
            tail = self._read_available_pcm()
            if tail and pcm_has_speech(tail, sample_rate=self._sample_rate, rms=self._vad_rms):
                self._transcribe_pcm_chunk(tail, had_overlap=self._prev_overlap, allow_empty=True)
            if self.transcript.strip():
                return {
                    "text": self.transcript.strip(),
                    "chunks": self.chunks_processed,
                    "streamed": True,
                    "stopToTextMs": round((time.monotonic() - t0) * 1000.0, 2),
                }
        # Short recording (< min_chunk_s), non-PCM fixture, or silence-skipped stream: transcribe whole file once.
        res = self._call_stt(
            self.wav_path,
            allow_empty=False,
            model=self.final_model,
            nano=self.final_nano,
        )
        text = res.get("text", res if isinstance(res, str) else "") if isinstance(res, dict) else str(res or "")
        return {
            "text": str(text).strip(),
            "chunks": max(1, self.chunks_processed),
            "streamed": False,
            "stopToTextMs": round((time.monotonic() - t0) * 1000.0, 2),
        }


class Recorder:
    """One running pw-record/parec process and its temporary WAV file."""

    def __init__(self, source: str, device: str = "", recorder: str = "auto",
                 monitor: str | None = None) -> None:
        self.tmpdir = _tempfile().mkdtemp(prefix="macshell-transcribe-")
        self.path = str(_Path(self.tmpdir) / "recording.wav")
        # only resolve system_monitor() when caller did not resolve it and no explicit device was given.
        if monitor is None:
            self.monitor = system_monitor() if (_is_system_source(source) and not device) else ""
        else:
            self.monitor = monitor
        self.cmd = audio_command(source, self.path, device, recorder, self.monitor)
        self.proc: _subprocess().Popen[bytes] | None = None
        self.started_at = 0.0

    def start(self) -> None:
        # The recorder must not outlive the daemon: a killed one would leave the microphone open. The kernel sends that
        # signal when the starting *thread* ends, so a thread of its own starts the recorder and stays until it exits.
        started = _threading().Event()
        failed: list[BaseException] = []
        _load("ai_core").lazy("ctypes")         # loaded before the fork: another thread's import lock would hang the child

        def own() -> None:
            try:
                self.proc = _subprocess().Popen(
                    self.cmd,
                    stdout=_subprocess().DEVNULL,
                    stderr=_subprocess().DEVNULL,   # a pipe nobody reads blocks the recorder once 64 KiB queue up
                    preexec_fn=_load("ai_core").set_pdeathsig,
                )
            except Exception as err:  # noqa: BLE001 - raised again in the caller
                failed.append(err)
                return
            finally:
                started.set()
            self.proc.wait()

        _threading().Thread(target=own, daemon=True).start()
        started.wait()
        if failed:
            raise failed[0]
        self.started_at = time.monotonic()

    def seconds(self) -> int:
        if self.started_at <= 0:
            return 0
        return max(0, int(time.monotonic() - self.started_at))

    def stop(self, timeout: float = 10.0) -> int:
        if not self.proc:
            return 0
        if self.proc.poll() is None:
            try:
                self.proc.send_signal(_signal().SIGINT)
            except OSError:
                pass
        try:
            return self.proc.wait(timeout=timeout)
        except _subprocess().TimeoutExpired:
            try:
                self.proc.kill()
            except OSError:
                pass
            return self.proc.wait(timeout=5)

    def cleanup(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.kill()
            except OSError:
                pass
        _shutil().rmtree(self.tmpdir, ignore_errors=True)


def idle_status() -> dict[str, Any]:
    """Lightweight status payload for a not-running daemon without locks, conditions, or worker clients."""
    return _TP.idle_status_payload(AI_RUNTIME, transcript_dir=str(TRANSCRIPT_DIR), availability=availability())


class Daemon:
    """Socket daemon state, separated from the socket loop so it is testable."""

    def __init__(
        self,
        transcribe=transcribe_audio,
        summarize=summarize_text,
        *,
        use_worker: bool | None = None,
        worker_socket: str | None = None,
        worker_idle_timeout: float | None = None,
        streaming: bool | None = None,
        stream_poll_interval: float = STREAM_POLL_INTERVAL_S,
    ) -> None:
        self.transcribe = transcribe
        self.summarize = summarize
        default_worker = (transcribe is transcribe_audio) and (os.environ.get("MACSHELL_TRANSCRIBE_USE_WORKER", "1") != "0")
        self.use_worker = default_worker if use_worker is None else bool(use_worker)
        self.worker_client = (
            SttWorkerClient(socket_path=worker_socket, idle_timeout=worker_idle_timeout)
            if self.use_worker
            else None
        )
        default_stream = os.environ.get("MACSHELL_TRANSCRIBE_STREAMING", "1") != "0"
        self.streaming_enabled = default_stream if streaming is None else bool(streaming)
        self.stream_poll_interval = stream_poll_interval
        self.streamer: StreamingTranscriber | None = None
        self.lock = _threading().RLock()
        self._event_cond = _threading().Condition()
        self._sub_wakes_lock = _threading().Lock()
        self._sub_wakes: set[int] = set()
        self.event_seq = 0
        self._wake: Any = None
        self.state = "idle"
        self.recorder: Recorder | None = None
        self._transcribing: Recorder | None = None      # stopped, but its transcript is not saved yet
        self.generation = 0         # counts recordings: a summary still running for an older one is dropped
        self.seconds = 0
        self.transcript = ""
        self.summary = ""
        self.last_path = ""
        self.error = ""
        self.source = "mic"
        self.mode = "note"
        self.language = "auto"
        self.nano = False
        self.stt_profile = AI_RUNTIME.stt_profile()
        self.hybrid = False
        self.final_model = ""
        self.final_nano = False
        self.auto_paste = False
        self.device = ""
        self.started_at = 0.0

    def _add_sub_wake(self, fd: int) -> None:
        with self._sub_wakes_lock:
            self._sub_wakes.add(fd)

    def _remove_sub_wake(self, fd: int) -> None:
        with self._sub_wakes_lock:
            self._sub_wakes.discard(fd)

    def _wake_subscribers(self) -> None:
        with self._sub_wakes_lock:
            fds = list(self._sub_wakes)
        for fd in fds:
            try:
                os.write(fd, b"x")
            except OSError:
                pass

    def _notify_event(self) -> None:
        cond = self._event_cond
        with cond:
            self.event_seq += 1
            cond.notify_all()
        self._wake_subscribers()
        cb = self._wake
        if cb is not None:
            try:
                cb()
            except OSError:
                pass

    def status(self, avail: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.lock:
            secs = self.seconds
            if self.state == "recording" and self.recorder:
                secs = self.recorder.seconds()
            out = {
                "ok": True,
                "state": self.state,
                "recording": self.state == "recording",
                "seconds": secs,
                "transcript": self.transcript,
                "summary": self.summary,
                "file": self.last_path,
                "source": self.source,
                "mode": self.mode,
                "language": self.language,
                "nano": self.nano,
                "sttProfile": self.stt_profile,
                "hybrid": self.hybrid,
                "autoPaste": self.auto_paste,
                "error": self.error,
                "dir": str(TRANSCRIPT_DIR),
            }
            out.update(availability() if avail is None else avail)
            return out

    def _on_partial_transcript(self, text: str) -> None:
        with self.lock:
            if self.state == "recording":
                self.transcript = text
        self._notify_event()

    def start(self, source: str = "mic", mode: str = "note", language: str = "auto",
              device: str = "", auto_paste: bool = False, nano: bool = False) -> dict[str, Any]:
        system = _is_system_source(source)
        avail = availability()
        # resolve system_monitor() at most once before the lock, and never when device is explicit
        # or the backend is unavailable / already busy.
        need_monitor = (
            system
            and not device
            and avail["available"]
            and self.state not in ("recording", "transcribing")
        )
        monitor = system_monitor() if need_monitor else ""
        with self.lock:
            if self.recorder or self.state in ("recording", "transcribing"):
                return self.status()
            if not avail["available"]:
                self.error = "Transcription backend missing: transcribe.cpp or the speech model is not installed"
                self.state = "idle"
                self._notify_event()
                return self.status()
            if need_monitor and not monitor:
                # without a device the recorder would take the default source, the microphone
                self.error = "could not find the system sound source, nothing was recorded"
                self._notify_event()
                return self.status()
            self.source = "system" if system else "mic"
            self.mode = mode if mode in ("dictation", "ask") else "note"
            self.language = language or "auto"
            self.device = device or ""
            self.auto_paste = bool(auto_paste)
            self.nano = bool(nano)
            self.generation += 1
            self.transcript = ""
            self.summary = ""
            self.error = ""
            self.seconds = 0
            rec = Recorder(self.source, self.device, monitor=monitor)
            try:
                rec.start()
            except OSError as err:
                rec.cleanup()
                self.error = f"could not start recorder: {_text(err)}"
                self.state = "idle"
                self._notify_event()
                return self.status()
            self.recorder = rec
            self.state = "recording"
            self.started_at = time.monotonic()
            route = resolve_stt_models(nano_override=self.nano)
            self.stt_profile = route["profile"]
            self.hybrid = route["hybrid"]
            self.final_model = route["finalModel"]
            self.final_nano = route["finalNano"]
            if self.streaming_enabled:
                streamer = StreamingTranscriber(
                    rec.path,
                    rec.tmpdir,
                    self.transcribe,
                    model=route["finalModel"],
                    bin_path=TRANSCRIBE_BIN,
                    language=self.language,
                    nano=route["finalNano"],
                    partial_model=route["partialModel"],
                    partial_nano=route["partialNano"],
                    final_model=route["finalModel"],
                    final_nano=route["finalNano"],
                    hybrid=route["hybrid"],
                    worker_client=self.worker_client,
                    on_partial=self._on_partial_transcript,
                    poll_interval=self.stream_poll_interval,
                )
                self.streamer = streamer
                streamer.start()
            if getattr(rec, "proc", None) is not None:
                _threading().Thread(target=self._watch_recorder, args=(rec,), daemon=True).start()
            if self.mode != "ask":
                _spawn_summary_prewarm()
            self._notify_event()
            return self.status()

    def _watch_recorder(self, rec: Recorder) -> None:
        """A recorder that ends by itself ends the recording; what it got so far is transcribed."""
        rec.proc.wait()
        with self.lock:
            if self.recorder is not rec:
                return
            self.stop(background=True)
            self.error = self.error or "the recorder stopped by itself"

    def stop(self, background: bool = False) -> dict[str, Any]:
        """background: answer at once with state "transcribing" and transcribe in a worker thread; the caller
        polls status for the result. The socket loop uses it so status keeps answering during a long transcription."""
        with self.lock:
            if self.state != "recording" or not self.recorder:
                if self.state != "transcribing":
                    self.error = "not recording"
                return self.status()
            rec = self.recorder
            streamer = self.streamer
            self.seconds = rec.seconds()
            self.recorder = None
            self.streamer = None
            self._transcribing = rec
            self.state = "transcribing"
            self.error = ""
        self._notify_event()
        if background:
            _threading().Thread(target=self._transcribe, args=(rec, streamer), daemon=True).start()
        else:
            self._transcribe(rec, streamer)
        return self.status()

    def _transcribe(self, rec: Recorder, streamer: StreamingTranscriber | None = None) -> None:
        model = self.final_model or (TRANSCRIBE_NANO_MODEL if self.nano else TRANSCRIBE_MODEL)
        is_nano = self.final_nano if self.final_model else self.nano
        try:
            code = rec.stop()           # up to 15 s, so not under the lock: status keeps answering
            if code != 0:
                with self.lock:
                    self.error = f"recorder exited with {code}"
            if streamer is not None:
                result = streamer.finalize()
            elif self.worker_client is not None and self.worker_client.ensure_running():
                result = self.worker_client.transcribe(
                    rec.path, model=model, bin_path=TRANSCRIBE_BIN, language=self.language, nano=is_nano
                ) or {}
            else:
                result = self.transcribe(rec.path, model=model, bin_path=TRANSCRIBE_BIN,
                                         language=self.language)
            text = result.get("text", result if isinstance(result, str) else "") if isinstance(result, dict) else str(result or "")
            if not str(text).strip():
                raise RuntimeError("empty transcript")
            with self.lock:
                self.transcript = str(text).strip()
                if self.mode == "ask":          # a spoken question is not a transcript to keep
                    self.error = ""
                else:
                    self.last_path = str(write_transcript(
                        self.transcript, mode=self.mode, source=self.source, language=self.language
                    ))
                self._transcribing = None
            if self.mode == "dictation":        # typing takes up to 30 s, so not under the lock either
                copied = copy_to_clipboard(self.transcript)
                if self.auto_paste and not paste_text(self.transcript):
                    with self.lock:
                        self.error = "inserting the text failed" + (", it is in the clipboard" if copied else "")
        except Exception as err:  # noqa: BLE001 - status reports backend problems, never crashes
            with self.lock:
                self.error = _text(err)
        finally:
            if streamer is not None:
                streamer.abort()
            self._release(rec)
            with self.lock:
                self.state = "idle"
            self._notify_event()

    def _release(self, rec: Recorder) -> None:
        """Deletes the temporary recording; without a saved transcript it is kept and the error says where."""
        with self.lock:
            kept = ""
            if self._transcribing is rec:
                self._transcribing = None
                kept = keep_recording(rec.path) if self.mode != "ask" else ""
            if kept:
                self.error = (self.error + ". " if self.error else "") + "Recording kept: " + kept
            if kept != rec.path:
                rec.cleanup()

    def toggle(self, background: bool = False, **kwargs: Any) -> dict[str, Any]:
        with self.lock:
            if self.state == "recording":
                return self.stop(background)
        return self.start(**kwargs)

    def summarize_last(self, text: str = "", background: bool = False) -> dict[str, Any]:
        with self.lock:
            if self.state in ("transcribing", "summarizing"):
                return self.status()            # a background job owns the state; it would be reset under it
            if self.state == "recording":       # leaving that state would orphan the recorder with the microphone open
                self.error = "stop the recording first"
                return self.status()
            body = str(text or self.transcript or "").strip()
            if not body:
                self.error = "no transcript to summarize"
                return self.status()
            self.state = "summarizing"
            self.error = ""
            generation = self.generation
        self._notify_event()
        if background:
            _threading().Thread(target=self._summarize, args=(body, generation), daemon=True).start()
        else:
            self._summarize(body, generation)
        return self.status()

    def _summarize(self, body: str, generation: int) -> None:
        summary = error = ""
        try:
            summary = str(self.summarize(body)).strip()
        except Exception as err:  # noqa: BLE001 - background summary thread surfaces any backend error via self.error
            error = _text(err)
        with self.lock:
            if generation != self.generation:       # a new recording started meanwhile and owns every field
                return
            self.summary = summary or self.summary
            self.error = error or self.error
            self.state = "idle"
        self._notify_event()

    def list_transcripts(self, limit: int = 12) -> list[dict[str, Any]]:
        tdir = _Path(TRANSCRIPT_DIR)
        if not tdir.exists():
            return []
        files = sorted(tdir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        out = []
        for path in files[:limit]:
            try:
                out.append({"path": str(path), "name": path.name,
                            "mtime": path.stat().st_mtime})
            except OSError:
                continue
        return out

    def cleanup(self) -> None:
        streamer = None
        worker_client = None
        with self.lock:
            streamer, self.streamer = self.streamer, None
            rec, self.recorder = self.recorder or self._transcribing, None
            if rec:
                try:
                    rec.stop(3)         # lets it finish the file
                except (OSError, _subprocess().SubprocessError):
                    pass
                self._transcribing = rec
            if self._transcribing:
                self._release(self._transcribing)
            worker_client = self.worker_client
            self.state = "idle"
        if streamer is not None:
            streamer.abort()
        if worker_client is not None and worker_client.spawned:
            worker_client.shutdown()
            worker_client.spawned = False


ASK_MAX_SECONDS = 60


def ask_session(language: str = "auto", nano: bool = False, *, daemon: Daemon | None = None,
                stdin_fd: int = 0, max_seconds: float = ASK_MAX_SECONDS) -> int:
    """One spoken question for Spotlight, in this process: a recording in the transcription daemon stays untouched.

    stdout (NDJSON): listening, partial {text}, transcribing, then result {text} or error {error}.
    stdin: "stop" transcribes, "cancel" or EOF drops the recording. Nothing is written to disk but the temporary WAV.
    """
    import select

    ac = _load("ai_core")

    def emit(kind: str, **fields: Any) -> None:
        _print({"type": kind, **fields})
        sys.stdout.flush()

    d = daemon or Daemon()
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_r, False)
    os.set_blocking(wake_w, False)
    d._wake = lambda: os.write(wake_w, b"x")
    old_term = _signal().signal(_signal().SIGTERM, lambda *_: sys.exit(143))    # the microphone and the WAV must go
    try:
        st = d.start(mode="ask", language=language, nano=nano)
        if st["state"] != "recording":
            emit("error", error=st["error"] or "could not start recording")
            return 1
        emit("listening")
        deadline = time.monotonic() + max_seconds
        shown, pending, stopping = "", b"", False
        while True:
            ready, _, _ = select.select([wake_r, stdin_fd], [], [], max(0.0, deadline - time.monotonic()) if not stopping else None)
            stop = not ready
            if stdin_fd in ready:
                chunk = os.read(stdin_fd, 4096)
                pending += chunk
                lines = pending.split(b"\n")
                pending = lines.pop()
                if not chunk or b"cancel" in lines:
                    return 0
                stop = stop or b"stop" in lines
            if wake_r in ready:
                ac.drain_nonblocking(wake_r)
            if stop and not stopping:
                d.stop(background=True)
            st = d.status(avail={})
            if st["state"] == "idle":
                text = " ".join(st["transcript"].split())
                if st["error"] or not text:
                    emit("error", error=st["error"] or "empty transcript")
                    return 1
                emit("result", text=text)
                return 0
            if st["state"] == "transcribing" and not stopping:
                stopping = True
                emit("transcribing")
            elif st["transcript"] != shown and not stopping:
                shown = st["transcript"]
                emit("partial", text=shown)
    finally:
        if d.worker_client is not None:
            d.worker_client.spawned = False     # the warm speech worker stays for the next question; it exits when idle
        d.cleanup()
        d._wake = None
        _signal().signal(_signal().SIGTERM, old_term)
        os.close(wake_r)
        os.close(wake_w)


MAX_CLIENT_LINE = 1 << 20   # 1 MiB hard cap
MAX_DAEMON_LINE = 4 << 20   # 4 MiB hard cap
MAX_WORKER_PCM_BYTES = 64 << 20   # 64 MiB hard cap for binary PCM framing
REQUEST_READ_TIMEOUT = 5.0  # monotonic request-read deadline (subscribe streams stay persistent)
ACCEPT_BACKLOG = 64         # listen backlog (was 8/16)
MAX_CONCURRENT_CONNS = 32   # bounded connection worker pool
MAX_SUBSCRIBER_CONNS = 8    # subscribe streams get their own cap, never an RPC slot
_DEFAULT_READ_TIMEOUT = object()


def _bind_daemon_socket(sock_path: str, backlog: int = ACCEPT_BACKLOG) -> tuple[Any, int | None]:
    """Atomic daemon socket bind: bind a tmp path, server.listen(64), then os.replace the path.

    unlink()+bind() left a window where a parallel client hit FileNotFoundError or ConnectionRefusedError;
    ai_core.bind_unix_listener() publishes the path only once the listener is complete, so 100 parallel
    connects never see a half-bound socket.
    """
    return _load("ai_core").bind_unix_listener(sock_path, backlog, 0o600)


def _encode_pcm_b64(pcm: bytes) -> str:
    return _lazy("base64").b64encode(bytes(pcm)).decode("ascii")


def _decode_pcm_b64(raw: Any) -> bytes | None:
    """Decode in-memory PCM from a worker request; None for absent/invalid payloads (never a crash)."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return _lazy("base64").b64decode(raw.encode("ascii"), validate=True)
    except (ValueError, TypeError):
        return None


def _shutdown_socket(sock: Any) -> None:
    """Wake and close one client socket; safe if the handler thread already closed it."""
    try:
        sock.shutdown(_socket().SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def _socket_inode(path: str) -> int | None:
    try:
        return os.stat(path).st_ino
    except OSError:
        return None


def _unlink_socket_if_inode(path: str, bound_inode: int | None) -> None:
    """Unlink only our own bound socket inode (never a replacement created after an external unlink)."""
    if bound_inode is None:
        return
    if _socket_inode(path) != bound_inode:
        return
    try:
        _Path(path).unlink()
    except OSError:
        pass


def _join_threads_bounded(threads: list[Any], budget: float = 1.0) -> None:
    """Join all handler threads under one shared monotonic budget (never N × timeout)."""
    deadline = time.monotonic() + max(0.0, float(budget))
    for t in list(threads):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            t.join(timeout=remaining)
        except RuntimeError:
            pass


class _LineReader:
    """Buffered single-line socket reader that splits at the first \\n and keeps pipelined data.

    Normal request reads enforce one monotonic deadline across partial chunks so a
    slowloris client cannot pin a handler thread forever. Pass ``read_timeout=None`` for persistent
    streams (they are still woken/closed by the server SHUT_RDWR on shutdown).
    """

    def __init__(self, limit: int = MAX_CLIENT_LINE, read_timeout: Any = _DEFAULT_READ_TIMEOUT) -> None:
        self.limit = max(1, int(limit))
        self.read_timeout = REQUEST_READ_TIMEOUT if read_timeout is _DEFAULT_READ_TIMEOUT else read_timeout
        self._buf = bytearray()

    def read_line(self, sock: Any, read_timeout: float | None = None) -> str:
        timeout = self.read_timeout if read_timeout is None else read_timeout
        deadline = (time.monotonic() + max(0.001, float(timeout))) if timeout is not None else None
        try:
            orig_timeout = sock.gettimeout()
        except (AttributeError, OSError):
            orig_timeout = None
        try:
            while True:
                nl = self._buf.find(b"\n")
                if nl != -1:
                    line = bytes(self._buf[:nl])
                    del self._buf[: nl + 1]
                    if len(line) > self.limit:
                        raise ValueError("line exceeds maximum length")
                    return line.decode("utf-8", "replace").strip()
                if len(self._buf) >= self.limit:
                    self._buf.clear()
                    raise ValueError("line exceeds maximum length")
                remaining = self.limit - len(self._buf)
                if deadline is not None:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError("request read deadline exceeded")
                    if orig_timeout is not None and orig_timeout > 0:
                        left = min(left, orig_timeout)
                    try:
                        sock.settimeout(left)
                    except (AttributeError, OSError):
                        pass
                part = sock.recv(min(65536, remaining + 1))
                if not part:
                    if not self._buf:
                        return ""
                    line = bytes(self._buf)
                    self._buf.clear()
                    if len(line) > self.limit:
                        raise ValueError("line exceeds maximum length")
                    return line.decode("utf-8", "replace").strip()
                self._buf.extend(part)
                if len(self._buf) > self.limit and b"\n" not in part:
                    self._buf.clear()
                    raise ValueError("line exceeds maximum length")
        finally:
            try:
                sock.settimeout(orig_timeout)
            except (AttributeError, OSError):
                pass


    def read_exact(self, sock: Any, n: int, read_timeout: float | None = None) -> bytearray:
        if not isinstance(n, int) or isinstance(n, bool) or n < 0:
            raise ValueError("invalid byte count")
        timeout = self.read_timeout if read_timeout is None else read_timeout
        deadline = (time.monotonic() + max(0.001, float(timeout))) if timeout is not None else None
        try:
            orig_timeout = sock.gettimeout()
        except (AttributeError, OSError):
            orig_timeout = None
        out = bytearray(n)
        off = 0
        try:
            if self._buf and n > 0:
                take = min(n, len(self._buf))
                out[:take] = self._buf[:take]
                del self._buf[:take]
                off = take
            view = memoryview(out)
            while off < n:
                if deadline is not None:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError("binary payload read deadline exceeded")
                    if orig_timeout is not None and orig_timeout > 0:
                        left = min(left, orig_timeout)
                    try:
                        sock.settimeout(left)
                    except (AttributeError, OSError):
                        pass
                got = sock.recv_into(view[off:], n - off)
                if not got:
                    raise EOFError("unexpected EOF while reading binary payload")
                off += got
            return out
        finally:
            try:
                sock.settimeout(orig_timeout)
            except (AttributeError, OSError):
                pass


def _recv_line(
    sock: _socket().socket,
    limit: int = MAX_CLIENT_LINE,
    buf: bytearray | None = None,
    read_timeout: Any = _DEFAULT_READ_TIMEOUT,
) -> str:
    """Read one newline-delimited line up to `limit` bytes; keeps pipelined remainder in `buf` if provided."""
    reader = _LineReader(limit=limit, read_timeout=read_timeout)
    if buf is not None:
        reader._buf = buf
    return reader.read_line(sock)


def request(payload: dict[str, Any], timeout: float = 5.0) -> dict[str, Any] | None:
    """Send one request to a running daemon; None when it is not running."""
    if not os.path.exists(SOCKET_PATH):
        return None
    try:
        with _socket().socket(_socket().AF_UNIX, _socket().SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(SOCKET_PATH))
            sock.sendall((_json().dumps(payload, allow_nan=False) + "\n").encode())
            raw = _recv_line(sock)
        if not raw:
            return None
        data = _json().loads(raw)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _await_idle(resp: dict[str, Any] | None, timeout: float = 300.0) -> dict[str, Any] | None:
    """The daemon answers stop/summary at once and works in the background; the CLI still prints the result."""
    end = time.monotonic() + timeout
    delay = 0.02
    while resp and resp.get("state") in ("transcribing", "summarizing") and time.monotonic() < end:
        time.sleep(delay)
        if delay < 0.15:
            delay = min(0.15, delay * 1.5)
        nxt = request({"cmd": "status"})
        if nxt is None:                 # the daemon went away: report its last answer
            break
        resp = nxt
    return resp


_SPAWNED_DAEMONS: list = []
_SPAWNED_DAEMONS_LOCK = _threading().Lock()


def _reap_spawned_daemons() -> None:
    """poll() the daemon handles we spawned: a finished Popen otherwise stays a zombie for our lifetime."""
    _load("ai_core").reap_processes(_SPAWNED_DAEMONS, _SPAWNED_DAEMONS_LOCK)


def _spawn_daemon() -> bool:
    _reap_spawned_daemons()
    try:
        proc = _subprocess().Popen(
            [sys.executable, "-S", "-I", "-B", str(_Path(__file__).resolve()), "serve"],
            stdout=_subprocess().DEVNULL,
            stderr=_subprocess().DEVNULL,
            stdin=_subprocess().DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return False
    _load("ai_core").track_process(_SPAWNED_DAEMONS, proc, _SPAWNED_DAEMONS_LOCK)

    def answers() -> bool:
        if request({"cmd": "status"}, timeout=0.3) is None:
            raise ConnectionRefusedError("no answer yet")
        return True

    try:
        # exit 0: another client's daemon holds the lock and may itself still be starting
        return _load("ai_core").await_daemon(proc, answers, grace=7.0)
    except OSError:
        return False


def ensure_daemon() -> bool:
    if request({"cmd": "status"}, timeout=0.3) is not None:
        return True
    return _spawn_daemon()


def _handle(daemon: Daemon, req: dict[str, Any]) -> dict[str, Any]:
    cmd = str(req.get("cmd", ""))
    if cmd == "status":
        return daemon.status()
    if cmd == "start":
        return daemon.start(
            source=str(req.get("source", "mic")),
            mode=str(req.get("mode", "note")),
            language=str(req.get("language", "auto")),
            device=str(req.get("device", "")),
            auto_paste=bool(req.get("autoPaste", False)),
            nano=bool(req.get("nano", False)),
        )
    if cmd == "stop":
        return daemon.stop(background=True)
    if cmd == "toggle":
        return daemon.toggle(
            background=True,
            source=str(req.get("source", "mic")),
            mode=str(req.get("mode", "note")),
            language=str(req.get("language", "auto")),
            device=str(req.get("device", "")),
            auto_paste=bool(req.get("autoPaste", False)),
            nano=bool(req.get("nano", False)),
        )
    if cmd == "summary":
        return daemon.summarize_last(str(req.get("text", "")), background=True)
    if cmd == "list":
        return {"ok": True, "items": daemon.list_transcripts()}
    if cmd == "copy":
        return {"ok": copy_to_clipboard(str(req.get("text", "")))}
    if cmd == "paste":
        return {"ok": paste_text(str(req.get("text", "")))}
    if cmd == "worker_status":
        wc = daemon.worker_client or SttWorkerClient()
        return wc.ping(timeout=0.5) or {"ok": True, "running": False}
    if cmd == "shutdown":
        return {"ok": True, "state": "shutdown"}
    return {"ok": False, "error": f"unknown command: {cmd}"}


def _daemon_idle_timeout(override: float | None = None) -> float:
    if override is not None:
        return max(0.05, float(override))
    raw = os.environ.get("MACSHELL_TRANSCRIBE_IDLE", "")
    if raw:
        try:
            return max(0.05, float(raw))
        except ValueError:
            pass
    return max(0.05, DAEMON_IDLE_TIMEOUT)


def serve() -> int:
    sock_path = SOCKET_PATH
    lock_path = LOCK_PATH
    if os.path.dirname(sock_path) == RUNTIME_DIR:
        _load("ai_core").ensure_runtime_dir(RUNTIME_DIR)  # 0700, ours, not a symlink
    else:
        _Path(sock_path).parent.mkdir(parents=True, exist_ok=True)      # MACSHELL_TRANSCRIBE_SOCKET override
    fcntl = _lazy("fcntl")
    lock_file = os.fdopen(_load("ai_core").open_secure_file(lock_path, os.O_WRONLY | os.O_CREAT, 0o600), "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_file.close()
        return 0  # another daemon already owns the socket

    daemon = Daemon()
    idle_timeout = _daemon_idle_timeout()
    stop_event = _threading().Event()
    ac = _load("ai_core")
    server: Any = None
    select = _lazy("select")
    struct = _lazy("struct")
    json_mod = _json()
    my_uid = os.getuid()
    wake_r, wake_w = _make_wake_pipe()
    wake_lock = _threading().RLock()
    wake_closed = [False]
    conns: set = set()
    sub_conns: set = set()      # open subscribe streams, so an idle shutdown can say goodbye
    sub_locks: dict = {}
    conns_lock = _threading().Lock()
    conn_sem = _threading().BoundedSemaphore(32)
    sub_sem = _threading().BoundedSemaphore(MAX_SUBSCRIBER_CONNS)
    active_lock = _threading().Lock()
    active = [0]      # RPC connections only: an open subscribe stream never pins the idle shutdown
    subs = [0]
    idle_shutdown = [False]     # regular idle-timeout exit (not a signal / stale-socket stop)
    workers: list[Any] = []
    bound_inode: int | None = None
    ino_ref = [-1]      # one idempotent owner for the inotify fd (cleanup() + finally, never leaked)

    def close_ino() -> None:
        fd, ino_ref[0] = ino_ref[0], -1
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass

    def announce_idle_shutdown() -> None:
        """Tell every open popover subscriber why the stream ends, before their sockets go away."""
        with conns_lock:
            open_subs = [(c, sub_locks.get(c)) for c in sub_conns]
        for c, lock in open_subs:
            if lock is None:
                continue
            if not lock.acquire(timeout=0.5):
                continue
            try:
                c.sendall(b'{"type":"done","ok":true,"idleShutdown":true,"subscribe":true}\n')
            except (OSError, ValueError):
                pass
            finally:
                lock.release()

    def close_wake() -> None:
        with wake_lock:
            if wake_closed[0]:
                return
            wake_closed[0] = True
            for fd in (wake_r, wake_w):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def close_client_sockets() -> None:
        with conns_lock:
            open_conns = list(conns)
        for c in open_conns:
            _shutdown_socket(c)

    def cleanup() -> None:
        try:
            daemon.cleanup()
        except (OSError, RuntimeError, ValueError):
            pass
        close_client_sockets()
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        _unlink_socket_if_inode(sock_path, bound_inode)
        close_ino()
        close_wake()

    def wake() -> None:
        with wake_lock:
            if wake_closed[0]:
                return
            try:
                os.write(wake_w, b"x")
            except OSError:
                pass

    def wake_all_events() -> None:
        with daemon._event_cond:
            daemon._event_cond.notify_all()
        daemon._wake_subscribers()

    daemon._wake = wake

    def send_line(conn: Any, obj: dict[str, Any]) -> None:
        conn.sendall((json_mod.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n").encode())

    def push_events(conn: Any, sub_lock: Any) -> None:
        """Push full status events over one long-lived connection (0-Hz idle wait, instant shutdown wake)."""
        last_seq = -1
        last_state = "idle"
        cached_avail: dict[str, Any] | None = None
        ev_r, ev_w = _make_wake_pipe()
        daemon._add_sub_wake(ev_w)
        try:
            while not stop_event.is_set():
                with daemon._event_cond:
                    seq = daemon.event_seq
                if seq != last_seq or last_state == "recording":
                    if cached_avail is None:
                        cached_avail = availability()
                    st = daemon.status(avail=cached_avail)
                    with sub_lock:
                        if stop_event.is_set():
                            break
                        send_line(conn, {"type": "event", **st})
                    last_seq = seq
                    last_state = str(st.get("state", "idle"))
                    if last_state != "recording":
                        cached_avail = None
                if stop_event.is_set():
                    break
                wait_timeout: float | None = 1.0 if last_state == "recording" else None
                try:
                    readable, _, _ = select.select([conn, ev_r], [], [], wait_timeout)
                except InterruptedError:
                    continue
                except (OSError, ValueError):
                    break
                if ev_r in readable:
                    ac.drain_nonblocking(ev_r)
                if conn in readable:
                    try:
                        data = conn.recv(4096)
                        if not data:
                            break
                    except OSError:
                        break
        finally:
            daemon._remove_sub_wake(ev_w)
            for fd in (ev_r, ev_w):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def handle_conn(conn: Any) -> None:
        subscriber = False
        held_sem: Any = None
        pending = True      # accept() already counted this connection as an active RPC client
        try:
            try:
                conn.settimeout(REQUEST_READ_TIMEOUT)   # 5.0 s monotone slowloris deadline
                uid = struct.unpack("3i", conn.getsockopt(_socket().SOL_SOCKET, _socket().SO_PEERCRED, 12))[1]
                if uid != my_uid:
                    return
                raw = _recv_line(conn, limit=MAX_DAEMON_LINE)
                try:
                    req = json_mod.loads(raw) if raw else {}
                except (ValueError, RecursionError) as err:
                    send_line(conn, {"ok": False, "error": str(err)})
                    return
                if not isinstance(req, dict):
                    req = {}
                cmd = str(req.get("cmd", ""))
                # subscribe streams get their own cap and their own counter, so 32 busy RPC
                # threads never starve an open popover and an open popover never blocks idle shutdown.
                subscriber = cmd == "subscribe"
                held_sem = sub_sem if subscriber else conn_sem
                if not held_sem.acquire(blocking=False):
                    send_line(conn, {"ok": False, "error": "busy"})
                    held_sem = None
                    return
                if subscriber:
                    sub_lock = _threading().Lock()
                    with active_lock:
                        active[0] -= 1        # hand the pending RPC slot over to the subscriber counter
                        subs[0] += 1
                    conn.settimeout(0.5)
                    last_activity[0] = time.monotonic()
                    with conns_lock:
                        sub_conns.add(conn)
                        sub_locks[conn] = sub_lock
                    pending = False
                    wake()
                    push_events(conn, sub_lock)
                    return
                resp = _handle(daemon, req)
                send_line(conn, resp)
                if cmd == "shutdown":
                    stop_event.set()
                    wake_all_events()
                    wake()
            except (OSError, ValueError, RecursionError, struct.error) as err:
                if not subscriber:
                    try:
                        send_line(conn, {"ok": False, "error": str(err)})
                    except (OSError, ValueError, RecursionError):
                        pass
        finally:
            with conns_lock:
                conns.discard(conn)
                sub_conns.discard(conn)
                sub_locks.pop(conn, None)
            try:
                conn.close()
            except OSError:
                pass
            became_idle = False
            with active_lock:
                if pending:
                    active[0] -= 1
                    became_idle = (active[0] == 0)
                else:
                    subs[0] -= 1
            if held_sem is not None:
                try:
                    held_sem.release()
                except ValueError:
                    pass
            if became_idle:
                wake()

    last_activity = [time.monotonic()]
    last_state = ["idle"]
    sig_mod = _signal()
    sig_guard = None
    atexit = _lazy("atexit")
    try:
        sig_guard = ac.install_wakeup_signals(wake_w, sig_mod=sig_mod)
        server, bound_inode = _bind_daemon_socket(sock_path)
        atexit.register(cleanup)
        server.setblocking(False)
        ino_fd = ac.inotify_watch_dir(os.path.dirname(sock_path) or ".")
        ino_ref[0] = int(ino_fd)
        while not stop_event.is_set() and not sig_guard.signalled:
            if _socket_inode(sock_path) != bound_inode:
                stop_event.set()  # socket was unlinked/replaced externally: exit cleanly
                break
            now = time.monotonic()
            with daemon.lock:
                state = daemon.state
            if state == "idle" and last_state[0] != "idle":
                last_activity[0] = now
            last_state[0] = state
            with active_lock:
                n_active = active[0]
                n_total = active[0] + subs[0]
            timeout: float | None = None
            if state == "idle" and n_active == 0:
                remaining = (last_activity[0] + idle_timeout) - now
                if remaining <= 0:
                    idle_shutdown[0] = True
                    break
                timeout = remaining
            watch = [server, wake_r] + ([ino_fd] if ino_fd >= 0 else [])
            try:
                ready, _, _ = select.select(watch, [], [], timeout)
            except InterruptedError:
                continue
            except (OSError, ValueError):
                break
            if sig_guard.signalled:
                stop_event.set()
                break
            if wake_r in ready:
                ac.drain_nonblocking(wake_r)
            if ino_fd >= 0 and ino_fd in ready:
                ac.drain_inotify(ino_fd)
                if not ac.socket_matches(sock_path, bound_inode):
                    stop_event.set()  # event-driven stale-socket exit (no idle-timeout orphan)
                    break
            if server in ready:
                try:
                    conn, _ = server.accept()
                except BlockingIOError:
                    continue
                except OSError:
                    break
                if n_total >= MAX_CONCURRENT_CONNS + MAX_SUBSCRIBER_CONNS:
                    try:
                        conn.close()
                    except OSError:
                        pass
                    continue
                last_activity[0] = time.monotonic()
                with conns_lock:
                    conns.add(conn)
                with active_lock:
                    active[0] += 1
                th = _threading().Thread(target=handle_conn, args=(conn,), daemon=True)
                workers.append(th)
                workers[:] = [t for t in workers if t.is_alive()]
                try:
                    th.start()
                except RuntimeError:
                    with conns_lock:
                        conns.discard(conn)
                    with active_lock:
                        active[0] -= 1
                    try:
                        conn.close()
                    except OSError:
                        pass
            if stop_event.is_set():
                break
    finally:
        if sig_guard is not None:
            sig_guard.teardown()
        stop_event.set()
        if idle_shutdown[0]:
            announce_idle_shutdown()
        try:
            wake_all_events()
        except (OSError, RuntimeError, ValueError):
            pass
        try:
            daemon.cleanup()
        except (OSError, RuntimeError, ValueError):
            pass
        close_client_sockets()
        _unlink_socket_if_inode(sock_path, bound_inode)   # unlink before close: no orphan socket path
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        _join_threads_bounded(workers, 1.0)
        close_ino()
        close_wake()
        try:
            atexit.unregister(cleanup)
        except (AttributeError, RuntimeError):
            pass
        try:
            lock_file.close()
        except OSError:
            pass
    return 0


# ── persistent NDJSON client (MacBar.qml preparation) ──

def _client_with_daemon(req: dict[str, Any], timeout: float) -> dict[str, Any]:
    ac = _load("ai_core")
    try:
        out = ac.with_daemon(lambda: ac.request_unix(SOCKET_PATH, req, timeout), _spawn_daemon)
        return out if isinstance(out, dict) else {"ok": False, "error": "bad-reply"}
    except (OSError, ValueError, RuntimeError, RecursionError):
        return {"ok": False, "error": "no-daemon"}


def _safe_req_id(val: Any) -> int | str | None:
    """Mirror only int (not bool) or short str request ids; reject list/dict/etc."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        return val[:64]
    return None


class _LegacyRetrySocket:
    """Fallback socket proxy for open() implementations without retry_empty_eof support."""

    def __init__(self, connect: Any, retries: int = 1) -> None:
        self._connect = connect
        self._sock = connect()
        self._retries = max(0, int(retries))
        self._got_bytes = False

    def fileno(self) -> int:
        return self._sock.fileno()

    def recv(self, size: int) -> bytes:
        data = self._sock.recv(size)
        if data:
            self._got_bytes = True
            return data
        if not self._got_bytes and self._retries > 0:
            self._retries -= 1
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = self._connect()
            return self._sock.recv(size)
        return data

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


# one-shot RPCs that must never fail on a daemon that idle-shut down between connect() and reply
_RETRY_EMPTY_EOF_CMDS = frozenset(("start", "toggle", "summary"))


def _client_request(req: dict[str, Any], client: Any) -> None:
    req_id = _safe_req_id(req.get("id", req.get("reqId", 0)))
    cmd = str(req.get("cmd") or req.get("op") or "")
    ac = _load("ai_core")
    if cmd == "subscribe":
        # One long-lived socket; daemon pushes `{"type":"event", ...}` status lines (partial transcripts, state).
        timeout = 3660.0
        client.open(
            lambda: ac.with_daemon(lambda: ac.open_unix(SOCKET_PATH, {"cmd": "subscribe"}, timeout), _spawn_daemon),
            req_id, "done", {"ok": False, "error": "no-daemon", "subscribe": True}, timeout,
        )
        return
    if cmd == "status" and not os.path.exists(SOCKET_PATH):
        idle = idle_status()
        idle.update({"ok": True, "running": False})
        client.write({"type": "done", "id": req_id, **idle})
        return
    payload = {
        "cmd": cmd,
        "source": req.get("source", "mic"),
        "mode": req.get("mode", "note"),
        "language": req.get("language", "auto"),
        "device": req.get("device", ""),
        "autoPaste": bool(req.get("autoPaste", False)),
        "nano": bool(req.get("nano", False)),
        "text": req.get("text", ""),
    }
    timeout = 8.0 if cmd in ("start", "toggle", "summary", "status", "list", "copy", "paste", "worker_status") else 15.0
    if cmd in ("start", "toggle", "summary", "subscribe"):
        def _connect() -> Any:
            return ac.with_daemon(
                lambda: ac.open_unix(SOCKET_PATH, payload, timeout + 20.0), _spawn_daemon)

        if cmd in _RETRY_EMPTY_EOF_CMDS:
            try:
                client.open(
                    _connect,
                    req_id, "done", {"ok": False, "error": "no-daemon"}, timeout + 20.0,
                    retry_empty_eof=True,
                )
            except TypeError:
                def _open() -> Any:
                    return _LegacyRetrySocket(_connect)
                client.open(
                    _open,
                    req_id, "done", {"ok": False, "error": "no-daemon"}, timeout + 20.0,
                )
        else:
            client.open(
                _connect,
                req_id, "done", {"ok": False, "error": "no-daemon"}, timeout + 20.0,
                retry_empty_eof=False,
            )
        return
    try:
        resp = ac.request_unix(SOCKET_PATH, payload, timeout) if os.path.exists(SOCKET_PATH) else None
    except (OSError, ValueError, RuntimeError, RecursionError):
        resp = None
    if not isinstance(resp, dict):
        resp = {"ok": False, "error": "no-daemon"}
    client.write({"type": "done", "id": req_id, **resp})


def client_loop() -> int:
    """Persistent stdin/stdout NDJSON client for MacBar.qml: 0 idle forks, request/response + push events."""
    return _load("ndjson_client").NdjsonClient().run(_client_request, idle=3660.0)

def _print(payload: dict[str, Any]) -> None:
    print(_json().dumps(payload, ensure_ascii=False, allow_nan=False))


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw:
        sys.stderr.write("usage: live-transcribe.py <start|toggle|ask|stop|status|list|summary|copy|paste|serve|client|shutdown>\n")
        return 2
    class _Args:
        pass
    args = _Args()
    args.cmd = raw[0]
    args.source = "mic"
    args.mode = "note"
    args.language = "auto"
    args.device = ""
    args.auto_paste = False
    args.nano = False
    args.text = ""
    args.worker_socket = None
    args.idle_timeout = None
    if args.cmd in ("start", "toggle"):
        i = 1
        while i < len(raw):
            tok = raw[i]
            if tok in ("--source", "--mode", "--language", "--device") and i + 1 < len(raw):
                val = raw[i + 1]
                if tok == "--source" and val not in ("mic", "system"):
                    sys.stderr.write("invalid --source\n")
                    return 2
                if tok == "--mode" and val not in ("note", "dictation"):
                    sys.stderr.write("invalid --mode\n")
                    return 2
                setattr(args, tok[2:], val)
                i += 2
                continue
            if tok == "--auto-paste":
                args.auto_paste = True
            elif tok == "--nano":
                args.nano = True
            else:
                sys.stderr.write(f"unknown option: {tok}\n")
                return 2
            i += 1
    elif args.cmd == "ask":
        i = 1
        while i < len(raw):
            if raw[i] == "--language" and i + 1 < len(raw):
                args.language = raw[i + 1]
                i += 1
            elif raw[i] == "--nano":
                args.nano = True
            else:
                sys.stderr.write(f"unknown option: {raw[i]}\n")
                return 2
            i += 1
    elif args.cmd in ("worker-serve", "worker-status", "worker-shutdown"):
        i = 1
        while i < len(raw):
            tok = raw[i]
            if tok == "--socket" and i + 1 < len(raw):
                args.worker_socket = raw[i + 1]
                i += 2
                continue
            if tok == "--idle-timeout" and i + 1 < len(raw):
                try:
                    args.idle_timeout = float(raw[i + 1])
                except ValueError:
                    sys.stderr.write("invalid --idle-timeout\n")
                    return 2
                i += 2
                continue
            sys.stderr.write(f"unknown option: {tok}\n")
            return 2
    elif args.cmd == "summary":
        if len(raw) >= 3 and raw[1] == "--text":
            args.text = raw[2]
    elif args.cmd in ("copy", "paste"):
        if len(raw) >= 2:
            args.text_pos = raw[1]
    elif args.cmd not in ("stop", "status", "list", "serve", "shutdown", "client"):
        sys.stderr.write(f"unknown command: {args.cmd}\n")
        return 2

    if args.cmd == "client":
        return client_loop()

    if args.cmd == "ask":
        return ask_session(args.language, args.nano)

    if args.cmd == "serve":
        return serve()

    if args.cmd == "worker-serve":
        return worker_serve(socket_path=args.worker_socket, idle_timeout=args.idle_timeout)

    if args.cmd == "worker-status":
        wc = SttWorkerClient(socket_path=args.worker_socket)
        resp = wc.ping(timeout=0.5)
        _print(resp if resp is not None else {"ok": True, "running": False})
        return 0

    if args.cmd == "worker-shutdown":
        wc = SttWorkerClient(socket_path=args.worker_socket)
        _print(wc.shutdown(timeout=3.0) or {"ok": True, "state": "not running"})
        return 0

    if args.cmd == "status":
        resp = request({"cmd": "status"})
        if resp is None:
            idle = idle_status()
            idle.update({"ok": True, "running": False})
            _print(idle)
        else:
            resp["running"] = True
            _print(resp)
        return 0

    if args.cmd == "start":
        if not ensure_daemon():
            _print({"ok": False, "error": "could not start transcription daemon"})
            return 1
        resp = request({
            "cmd": "start", "source": args.source, "mode": args.mode,
            "language": args.language, "device": args.device,
            "autoPaste": args.auto_paste, "nano": args.nano,
        }, timeout=8)
        _print(resp or {"ok": False, "error": "daemon did not answer"})
        return 0 if resp and resp.get("ok") else 1

    if args.cmd == "toggle":
        if not ensure_daemon():
            _print({"ok": False, "error": "could not start transcription daemon"})
            return 1
        resp = request({
            "cmd": "toggle", "source": args.source, "mode": args.mode,
            "language": args.language, "device": args.device,
            "autoPaste": args.auto_paste, "nano": args.nano,
        }, timeout=8)
        resp = _await_idle(resp)
        _print(resp or {"ok": False, "error": "daemon did not answer"})
        return 0 if resp and resp.get("ok") else 1

    if args.cmd == "stop":
        resp = _await_idle(request({"cmd": "stop"}, timeout=15))
        if resp is None:
            _print({"ok": False, "error": "not recording"})
            return 1
        _print(resp)
        return 0 if resp.get("ok") else 1

    if args.cmd == "summary":
        if args.text:
            try:
                _print({"ok": True, "summary": summarize_text(args.text)})
                return 0
            except Exception as err:  # noqa: BLE001 - CLI always returns structured JSON errors instead of a traceback
                _print({"ok": False, "error": _text(err)})
                return 1
        resp = _await_idle(request({"cmd": "summary"}, timeout=8))
        if resp is None:
            _print({"ok": False, "error": "transcription daemon is not running"})
            return 1
        _print(resp)
        return 0 if resp.get("ok") else 1

    if args.cmd == "list":
        resp = request({"cmd": "list"}, timeout=5)
        if resp is None:
            _print({"ok": True, "items": Daemon().list_transcripts()})
        else:
            _print(resp)
        return 0

    if args.cmd == "copy":
        text = getattr(args, "text_pos", None) if getattr(args, "text_pos", None) is not None else sys.stdin.read()
        _print({"ok": copy_to_clipboard(text)})
        return 0

    if args.cmd == "paste":
        text = getattr(args, "text_pos", None) if getattr(args, "text_pos", None) is not None else sys.stdin.read()
        _print({"ok": paste_text(text)})
        return 0

    if args.cmd == "shutdown":
        _print(request({"cmd": "shutdown"}, timeout=3) or {"ok": True, "state": "not running"})
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
