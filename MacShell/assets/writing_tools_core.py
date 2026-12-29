#!/usr/bin/env python3
"""Writing Tools for MacShell: rewrite the selected text with a small local model.

  writing-tools.py selection            read the Wayland primary selection (clipboard as fallback), prints one JSON object
  writing-tools.py rewrite MODE [TEXT]  rewrite TEXT (or stdin), prints one JSON object; MODE is one of MODES
  writing-tools.py client               persistent stdin/stdout NDJSON client for the popover (streaming, 0 idle CPU)
  writing-tools.py config               print the settings plus the resolved model path
  writing-tools.py config-set KEY VALUE write one setting (enabled | model | endpoint | idleSec)
  writing-tools.py serve | stop | status

Nothing runs until the first rewrite. The daemon then starts llama-server CPU-only (-ngl 0, 0 MB VRAM) or talks to a
local OpenAI-compatible endpoint when one is configured, and exits after idleSec seconds without a request, taking
llama-server with it. A missing model is a normal error the popover shows; it never breaks the shell.

The model path defaults to $HOME/models/macshell-ai-bench/r2/text/Qwen3-4B-Instruct-2507-Q4_K_M.gguf (the Stage-2
winner) and can be overridden in the settings, with MACSHELL_WRITING_MODEL, or through the model directory
MACSHELL_MODELS_DIR. The Stage-3 CPU flags (-nr, -t/-tb, -c 4096, warm prompt cache) come from ai_runtime.py and are
configurable with MACSHELL_AI_* env vars or ~/.config/macbar/ai-runtime.json. No user name is baked in.
"""

from __future__ import annotations

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_UTIL = __import__("importlib.util", fromlist=["*"])
_spec = _UTIL.spec_from_file_location("macshell_ai_core", os.path.join(HERE, "ai_core.py"))
if _spec is None or _spec.loader is None:
    raise RuntimeError("ai_core.py not found next to writing-tools.py")
_core = _UTIL.module_from_spec(_spec)
_old_dwb = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    _spec.loader.exec_module(_core)
finally:
    sys.dont_write_bytecode = _old_dwb
AI_RUNTIME = _core.load_runtime(HERE, "writing-tools.py")


_SHARED: list = []


def _shared_core():
    """shell_ai_core, loaded on first use only: the Shell AI daemon owns the shared GPU text server."""
    if not _SHARED:
        spec = _UTIL.spec_from_file_location("macshell_shell_ai_core", os.path.join(HERE, "shell_ai_core.py"))
        mod = _UTIL.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        _SHARED.append(mod)
    return _SHARED[0]
_LAZY = {}


def _lazy(name):
    mod = _LAZY.get(name)
    if mod is None:
        mod = _core.lazy(name)
        _LAZY[name] = mod
    return mod


def _Path(*a, **k):
    return _lazy("pathlib").Path(*a, **k)


def _json():
    return _lazy("json")


def _re():
    return _lazy("re")


def _subprocess():
    return _lazy("subprocess")


SOCKET_NAME = "macshell-writing-tools.sock"
MAX_TEXT = 12000
MAX_REQUEST_BYTES = 192 * 1024
MAX_QUEUED_JOBS = 32
MAX_INSTRUCTION = 500
START_TIMEOUT = 120.0
REWRITE_TIMEOUT = 180.0
HEALTH_POLL_SEC = 0.05
LEASE_CACHE_TTL = _core.LEASE_CACHE_TTL
SSE_LINE_MAX = 1024 * 1024        # one SSE `data:` line (a JSON chunk) may exceed 64 KiB; cap it explicitly
SSE_TOTAL_MAX = 8 * 1024 * 1024   # hard cap on the whole event stream: past it the answer is unusable
DEFAULT_MODEL_REL = AI_RUNTIME.DEFAULT_MODELS["text"]


def _http():
    """Lazy http.client: `config`/client-ready must not pay for ssl/email.parser (~34 ms here)."""
    import http.client
    return http.client

CONFIG_KEYS = {"enabled": bool, "model": str, "endpoint": str, "idleSec": int}
DEFAULTS = {"enabled": True, "model": "", "endpoint": "", "idleSec": 180}

COMMON_SYSTEM = (
    "Du bist ein präziser Schreibassistent auf einem Linux-Desktop. Antworte ausschließlich mit dem überarbeiteten "
    "Text: keine Einleitung, keine Erklärung, keine Anführungszeichen, kein Codeblock. Behalte die Sprache des "
    "Ausgangstextes bei, außer die Anweisung verlangt etwas anderes. Erfinde keine Fakten und lasse keine "
    "Informationen weg, die für die Bedeutung nötig sind."
)

MODES = {
    "concise": "Knapper",
    "professional": "Professioneller",
    "casual": "Lockerer",
    "proofread": "Korrekturlesen",
    "translate": "Übersetzen (DE↔EN)",
    "summary": "Zusammenfassen / Stichpunkte",
    "custom": "Freitext-Anweisung",
}

MODE_PROMPTS = {
    "concise": "Kürze den Text auf das Wesentliche, ohne Bedeutung zu verlieren. Straffe die Formulierungen und "
               "entferne Füllwörter und Wiederholungen.",
    "professional": "Formuliere den Text professionell, klar und höflich. Geschäftstauglich und präzise, ohne "
                    "Floskeln oder übertriebene Förmlichkeit.",
    "casual": "Formuliere den Text locker, freundlich und natürlich, wie eine Nachricht an eine bekannte Person. "
              "Kein übertriebener Slang, keine Ironie, wenn sie nicht im Original steht.",
    "proofread": "Korrigiere Rechtschreibung, Grammatik und Zeichensetzung. Ändere Stil und Inhalt so wenig wie "
                 "möglich und behalte die Struktur bei.",
    "translate": "Übersetze den Text. Ist er auf Deutsch, übersetze ins Englische; ist er auf Englisch, übersetze ins "
                 "Deutsche. Übersetze natürlich und idiomatisch und behalte Bedeutung und Ton bei.",
    "summary": "Fasse den Text zusammen. Bei mehr als drei Sätzen gib drei bis sechs prägnante Stichpunkte aus, "
               "sonst einen kurzen Satz. Behalte Fakten, Zahlen und Eigennamen.",
    "custom": "Befolge die Anweisung der Person und überarbeite den Text entsprechend.",
}

_GERMAN_WORDS = frozenset(
    "der die das und nicht ist ich wir mit für auf ein eine zu den dem des sich auch aber oder wird werden haben "
    "hat kann noch nur sehr von im am zum zur bei nach über unter vor dass wenn dann als aus".split()
)
_ENGLISH_WORDS = frozenset(
    "the and not is i we with for on a an to of it this that are was were have has can still only very from at by "
    "about into over under before after when then as".split()
)


class RewriteError(ValueError):
    pass


def clean_text(value: object, limit: int) -> str:
    s = value if isinstance(value, str) else ""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = _re().sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    return s.strip()[:limit]


def selected_text(value: object) -> str:
    """The text to rewrite. Over the limit it is an error: a cut text would replace the whole selection."""
    text = clean_text(value, MAX_TEXT + 1)
    if len(text) > MAX_TEXT:
        raise RewriteError(f"Der Text ist zu lang (höchstens {MAX_TEXT} Zeichen).")
    return text


def detect_language(text: str) -> str:
    """Cheap DE/EN guess for the translate hint. Not a translator; the prompt still auto-detects."""
    words = _re().findall(r"[A-Za-zÄÖÜäöüß]+", text.lower())
    if any(ch in text for ch in "äöüÄÖÜß"):
        return "de"
    de = sum(1 for w in words if w in _GERMAN_WORDS)
    en = sum(1 for w in words if w in _ENGLISH_WORDS)
    return "de" if de > en else "en"


# the system prompt is strictly static (COMMON_SYSTEM, ~70 tok) and the task block (mode instruction, custom or extra
# instruction) comes before the selected text, so system + task are one cache prefix for every text of a mode. The
# text stays fenced behind "Text:" and a user instruction never enters the system role (prompt-injection protection).
def _task_prefix(mode: str, note: str) -> str:
    task = "Aufgabe (" + MODES[mode] + "): " + MODE_PROMPTS[mode]
    if mode == "custom":
        task += "\nAnweisung: " + note
    elif note:
        task += "\nZusätzliche Anweisung: " + note
    return task + "\n\nText:\n"


def build_messages(mode: str, text: str, instruction: str = "") -> list[dict]:
    """Build the system + user messages for one mode. Raises RewriteError on bad input."""
    if mode not in MODES:
        raise RewriteError("unknown mode")
    body = selected_text(text)
    if not body:
        raise RewriteError("empty text")
    note = clean_text(instruction, MAX_INSTRUCTION)
    if mode == "custom" and not note:
        raise RewriteError("custom mode needs an instruction")
    user = _task_prefix(mode, note) + body
    if mode == "translate":
        target = "Englisch" if detect_language(body) == "de" else "Deutsch"
        user += "\n\nZielsprache: " + target + ". Gib nur die Übersetzung ins " + target + "e aus."
    return [{"role": "system", "content": COMMON_SYSTEM}, {"role": "user", "content": user}]


def clean_output(value: object) -> str:
    s = value if isinstance(value, str) else ""
    s = _re().sub(r"<think>.*?</think>", "", s, flags=_re().S)
    s = _re().sub(r"<think>.*$", "", s, flags=_re().S)
    s = s.strip()
    # Some small models wrap the whole answer in one fenced block; keep the text, not the fence.
    m = _re().fullmatch(r"```[A-Za-z0-9_+-]*\n(.*?)\n?```", s, flags=_re().S)
    if m:
        s = m.group(1).strip()
    s = _re().sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    return s.strip()


def _config_file() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "macbar", "writing-tools.json")


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    raw = _core.json_load(_config_file(), {})
    if isinstance(raw, dict):
        for k, typ in CONFIG_KEYS.items():
            v = raw.get(k)
            if isinstance(v, typ) and not (typ is int and isinstance(v, bool)):
                cfg[k] = v
    cfg["idleSec"] = max(30, min(3600, int(cfg["idleSec"])))
    return cfg


def save_config_key(key: str, value: str) -> dict:
    if key not in CONFIG_KEYS:
        raise SystemExit("unknown key")
    typ = CONFIG_KEYS[key]
    if typ is bool:
        v = value.strip().lower() in ("1", "true", "yes", "on")
    elif typ is int:
        try:
            v = int(value)
        except (TypeError, ValueError):
            raise SystemExit("value must be an integer")
    else:
        v = value.strip()[:1024]
    _core.locked_update_json(_config_file(), lambda raw: raw.__setitem__(key, v))
    return load_config()


def resolve_model(configured: str = "") -> str:
    """Resolved GGUF path; the file may be missing (the caller reports that). Relative paths use $HOME."""
    home = os.path.expanduser("~")
    cand = configured or os.environ.get("MACSHELL_WRITING_MODEL") or ""
    if cand:
        p = os.path.expanduser(cand)
        if not os.path.isabs(p):
            p = os.path.join(home, p)
    else:
        root = os.environ.get("MACSHELL_MODELS_DIR") or os.path.join(home, "models")
        p = os.path.join(root, DEFAULT_MODEL_REL)
    return p


def endpoint_ok(url: str):
    """Only loopback endpoints: Writing Tools never sends the selection off the machine."""
    return _core.endpoint_ok(url)


SELECTION_TIMEOUT_DEFAULT = 0.8
SELECTION_TIMEOUT_MIN = 0.1
SELECTION_TIMEOUT_MAX = 5.0


def _selection_timeout() -> float:
    """One shared deadline for both selection probes; clamped to [0.1, 5.0] s, default 0.8 s."""
    try:
        value = float(os.environ.get("MACSHELL_WRITING_SELECTION_TIMEOUT") or SELECTION_TIMEOUT_DEFAULT)
    except (TypeError, ValueError):
        value = SELECTION_TIMEOUT_DEFAULT
    if value != value:                  # NaN: keep the default instead of an unusable deadline
        value = SELECTION_TIMEOUT_DEFAULT
    return min(SELECTION_TIMEOUT_MAX, max(SELECTION_TIMEOUT_MIN, value))


def read_selection(run=None) -> dict:
    """Wayland primary selection first, clipboard as fallback. Returns {ok, text, source}.

    Both probes share one monotonic deadline (MACSHELL_WRITING_SELECTION_TIMEOUT, 0.8 s, clamped [0.1, 5.0]): a
    hanging `wl-paste` can no longer add 1.5 s per probe to the popover that asks for the selection.
    """
    if run is None:
        run = _subprocess().run
    deadline = time.monotonic() + _selection_timeout()
    for argv, source in ((["wl-paste", "-p", "--no-newline"], "primary"),
                         (["wl-paste", "--no-newline"], "clipboard")):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            r = run(argv, capture_output=True, text=True, timeout=remaining)
        except (OSError, UnicodeDecodeError, _subprocess().SubprocessError):
            continue                    # UnicodeDecodeError: an image or other binary data was copied
        if getattr(r, "returncode", 1) == 0:
            try:
                text = selected_text(getattr(r, "stdout", ""))
            except RewriteError:
                return {"ok": True, "text": "", "source": source, "error": "too-long"}
            if text:
                return {"ok": True, "text": text, "source": source}
    return {"ok": True, "text": "", "source": ""}


def build_llama_cmd(model: str, port: int, keyfile: Path, server: str | None = None,
                    threads: int | None = None) -> list[str]:
    """CPU-only llama-server for Writing Tools (-ngl 0, no GPU, 0 MB VRAM, no gpu-job)."""
    return [
        *_core.cpu_llama_prefix(server),
        "-m", model,
        "--host", "127.0.0.1",
        "--port", str(port),
        "-np", "1",
        "--no-warmup",
        "-ngl", "0",
        *AI_RUNTIME.text_server_flags(threads=threads, cpu_only=True),
        "--jinja",
        "--no-webui",
        "--alias", "macshell-writing-tools",
        "--api-key-file", str(keyfile),
    ]


def build_chat_body(messages: list[dict], stream: bool, slot: int | None = None) -> dict:
    body = {
        "model": "macshell-writing-tools",
        "messages": messages,
        "temperature": 0.2,
        "top_p": 0.9,
        # a rewrite is about as long as its text; even dense text stays above two characters per token
        "max_tokens": max(1024, sum(len(m["content"]) for m in messages) // 2),
        "stream": bool(stream),
        "cache_prompt": True,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if slot is not None: # writing tools own slot 1 on the shared multi-slot server
        body["id_slot"] = int(slot)
    return body


def parse_reply(data: dict) -> str:
    try:
        msg = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return ""
    content = msg.get("content") if isinstance(msg, dict) else ""
    return clean_output(content)


parse_sse_line = _core.parse_sse_line


def finish_reason(obj: dict) -> str:
    """"" while the answer is still running, "length" when the model ran out of tokens."""
    try:
        return str(obj["choices"][0].get("finish_reason") or "")
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""


def sse_content(obj: dict) -> str:
    try:
        choice = obj["choices"][0]
    except (KeyError, IndexError, TypeError):
        return ""
    delta = choice.get("delta") if isinstance(choice, dict) else None
    if isinstance(delta, dict) and isinstance(delta.get("content"), str):
        return delta["content"]
    # Non-streaming mock servers may answer with a full message in a chunk.
    msg = choice.get("message") if isinstance(choice, dict) else None
    if isinstance(msg, dict) and isinstance(msg.get("content"), str):
        return msg["content"]
    return ""


# ── runtime files ────────────────────────────────────────────────────────────

def runtime_dir():
    return _lazy("pathlib").Path(_core.runtime_dir())


def ensure_runtime_dir(path=None):
    if path is not None:
        _core.ensure_runtime_dir(path)
        return path
    return _lazy("pathlib").Path(_core.ensure_runtime_dir())


def _open_secure_file(path, flags: int, mode: int = 0o600) -> int:
    return _core.open_secure_file(path, flags, mode)


def sock_path():
    return os.path.join(_core.ensure_runtime_dir(), SOCKET_NAME)


def set_pdeathsig() -> None:
    _core.set_pdeathsig()


def exit_on_signal(*_args) -> None:
    _core.exit_on_signal()


def free_port() -> int:
    return _core.free_port()


def _port_owned_by_process_group(port: int, pid: int, host: str | None = "127.0.0.1") -> bool:
    """Ownership proof scoped to loopback: the cached positive proof is keyed per (port, pid, host) and
    re-proves a healthy lease in under 6 µs. A plain two-argument implementation stays supported."""
    try:
        return _core.port_owned_by_process_group(port, pid, host=host)
    except TypeError:
        return _core.port_owned_by_process_group(port, pid)


def _port_accepts(port: int) -> bool:
    """one refused connect instead of parsing /proc/net/tcp{,6} every HEALTH_POLL_SEC."""
    s = _lazy("socket").socket(_lazy("socket").AF_INET, _lazy("socket").SOCK_STREAM)
    try:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0
    except OSError:
        return False
    finally:
        s.close()


def _lease_slot(shared, default=None):
    """The shared server's id_slot when the lease carries one; None (omit id_slot) for a 3-tuple / -np 1 legacy
    lease. Never invent slot 1/2: a single-slot llama-server rejects or defers unknown slots."""
    slot = None
    if isinstance(shared, dict):
        slot = shared.get("slot", shared.get("id_slot"))
    elif isinstance(shared, (tuple, list)) and len(shared) >= 4:
        slot = shared[3]
    try:
        slot = int(slot) if slot is not None and not isinstance(slot, bool) else None
    except (TypeError, ValueError):
        slot = None
    return slot if slot is not None and slot >= 0 else default


def _lease_shared(core, model: str):
    """contract: lease_shared_text_with_slot(model, role=...) returns (host, port, key, slot).

    Older shell_ai_core builds only know lease_shared_text(model) with a 3-tuple: in that case no slot is sent.
    """
    if hasattr(core, "lease_shared_text_with_slot"):
        return core.lease_shared_text_with_slot(model, role="writing")
    return core.lease_shared_text(model)


def http_json(host: str, port: int, method: str, path: str, body: dict | None, key: str,
              timeout: float, keepalive=None) -> tuple[int, dict]:
    return _core.http_json(host, port, method, path, body, key, timeout, keepalive=keepalive)


def stream_guard(sock, cancel, deadline: float):
    """Delegate to the one shared `ai_core.stream_guard`.

    The local copy blocked the watcher thread on `cancel.wait(remaining)` with the full 180 s deadline and only left
    when the cancel fired: twenty sequential rewrites therefore left twenty live threads. The shared guard wakes on
    `done.set()`, unregisters its cancel watcher and returns promptly, with identical signature and semantics.
    """
    return _core.stream_guard(sock, cancel, deadline)


_DEFAULT_KA = _core.KeepAlive(http_factory=lambda: _http())


def http_chat_stream(host: str, port: int, body: dict, key: str, timeout: float,
                     on_delta, cancel=None, keepalive=None) -> tuple[int, str]:
    """POST a streaming completion, forwarding content deltas. Returns (status, accumulated text).

    `timeout` is an overall deadline. A set `cancel` stops it immediately. 499 = cancelled, 408 = timed out,
    413 = the SSE line/stream exceeded SSE_LINE_MAX/SSE_TOTAL_MAX (a hard, visible error instead of a silent drop),
    206 = the answer is incomplete: the model ran out of tokens or the stream ended without its end mark.
    """
    req_body = {**body, "stream": True}
    payload = _json().dumps(req_body, allow_nan=False)
    deadline = time.monotonic() + timeout
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if key:
        headers["Authorization"] = "Bearer " + key
    ka = keepalive if keepalive is not None else _DEFAULT_KA
    with ka._lock:
        for attempt in range(2):
            if cancel is not None and cancel.is_set():
                ka._drop_locked()
                return 499, ""
            if time.monotonic() >= deadline:
                ka._drop_locked()
                return 408, ""
            parts: list[str] = []
            saw_data = False
            conn, reused = ka._acquire_locked(host, port, timeout, http_factory=_http)
            done = None
            try:
                if conn.sock is None:
                    conn.connect()
                done = stream_guard(conn.sock, cancel, deadline)
                conn.request("POST", "/v1/chat/completions", payload, headers)
                r = conn.getresponse()
                if r.status != 200:
                    try:
                        r.read(64 * 1024)
                    except (OSError, ValueError, _http().HTTPException):
                        pass
                    ka._drop_locked()
                    return r.status, ""
                ctype = (r.getheader("Content-Type") or "").lower()
                if "text/event-stream" not in ctype:
                    data = r.read(256 * 1024)
                    if cancel is not None and cancel.is_set():
                        ka._drop_locked()
                        return 499, ""
                    if time.monotonic() >= deadline:
                        ka._drop_locked()
                        return 408, ""
                    if not _core.response_drained(r):
                        ka._drop_locked()
                    try:
                        obj = _json().loads(data or b"{}")
                    except (ValueError, RecursionError):
                        obj = {}
                    text = parse_reply(obj)
                    if text and on_delta is not None:
                        on_delta(text)
                    return (206 if finish_reason(obj) == "length" else r.status), text
                total = 0
                reason = ""
                line_buf = bytearray()
                read_chunk = getattr(r, "read1", None) or r.read
                while True:
                    if cancel is not None and cancel.is_set():
                        ka._drop_locked()
                        return 499, "".join(parts)
                    if time.monotonic() > deadline:
                        ka._drop_locked()
                        return 408, "".join(parts)
                    chunk = read_chunk(8192)
                    if not chunk:
                        if cancel is not None and cancel.is_set():
                            ka._drop_locked()
                            return 499, "".join(parts)
                        if time.monotonic() >= deadline:
                            ka._drop_locked()
                            return 408, "".join(parts)
                        if not line_buf:
                            break
                        if len(line_buf) > SSE_LINE_MAX:
                            ka._drop_locked()
                            return 413, "".join(parts)
                        raw, line_buf = bytes(line_buf), bytearray()
                        kind, obj = parse_sse_line(raw.decode("utf-8", errors="replace"))
                        if kind == "done":
                            reason = reason or "stop"
                        if kind == "data" and obj is not None:
                            reason = finish_reason(obj) or reason
                            delta = sse_content(obj)
                            if delta:
                                saw_data = True
                                parts.append(delta)
                                if on_delta is not None:
                                    on_delta(delta)
                        break
                    total += len(chunk)
                    if total > SSE_TOTAL_MAX:
                        ka._drop_locked()
                        return 413, "".join(parts)
                    line_buf.extend(chunk)
                    prior = saw_data
                    batch: list[str] = []
                    pos = 0
                    finished = False
                    while True:
                        nl = line_buf.find(b"\n", pos)
                        if nl < 0:
                            break
                        if nl - pos > SSE_LINE_MAX:
                            ka._drop_locked()
                            return 413, "".join(parts)
                        raw = bytes(line_buf[pos:nl + 1])
                        pos = nl + 1
                        kind, obj = parse_sse_line(raw.decode("utf-8", errors="replace"))
                        if kind == "done":
                            finished = True
                            reason = reason or "stop"
                            break
                        if kind == "data" and obj is not None:
                            reason = finish_reason(obj) or reason
                            delta = sse_content(obj)
                            if delta:
                                saw_data = True
                                parts.append(delta)
                                batch.append(delta)
                    if pos:
                        del line_buf[:pos]
                    if batch and on_delta is not None:
                        # The first token of the stream goes out alone (immediate preview); the rest of this read
                        # chunk follows as one call instead of one call per token.
                        first = 0 if prior else 1
                        if first:
                            on_delta(batch[0])
                        if len(batch) > first:
                            on_delta("".join(batch[first:]))
                    if finished:
                        break
                    if len(line_buf) > SSE_LINE_MAX:
                        ka._drop_locked()
                        return 413, "".join(parts)
                if not _core.response_drained(r):
                    ka._drop_locked()
                return (206 if reason in ("", "length") else 200), "".join(parts)
            except (OSError, ValueError, _http().HTTPException):
                ka._drop_locked()
                if cancel is not None and cancel.is_set():
                    return 499, "".join(parts)
                if time.monotonic() >= deadline:
                    return 408, "".join(parts)
                if reused and not saw_data and attempt == 0:
                    continue
                raise
            finally:
                if done is not None:
                    done.set()


class Daemon:
    def __init__(self) -> None:
        self.proc: _subprocess().Popen | None = None
        self._proc_lock = _lazy("threading").RLock()   # serve/status poll self.proc while
                                                       # stop_llama()/ensure_llama() swap it -> snapshot under lock
        # the rewrite runs on the Shell AI daemon's GPU server with this GGUF. Per instance, never a
        # class attribute: a mutated class attribute leaked the lease from one daemon (test) into the next.
        self.shared_model = ""
        self._shared_slot = None
        self.model = ""
        self.port = 0
        self.key = ""
        self._verified = False
        self.last = time.monotonic()
        self._stop = False
        self._stopping = False      # set before `stop` waits for the lock, so a queued rewrite does not run in front of it
        self._conns: set = set()    # accepted and not yet answered: the idle timeout must not fire under them
        self._conns_lock = _lazy("threading").RLock()
        self._gate = _core.CancelGate()
        self._cancel = self._gate.event
        self._gen_lock = _lazy("threading").Lock()
        self._wake_lock = _lazy("threading").RLock()
        self._lease_cache_obj = _core.SharedLeaseCache()
        self._jobs: _lazy("queue").Queue = _lazy("queue").Queue(maxsize=MAX_QUEUED_JOBS)
        self._ka = _core.KeepAlive(http_factory=lambda: _http())
        self._wake_r = self._wake_w = -1
        self.idle = load_config()["idleSec"]
        raw_idle = os.environ.get("MACSHELL_WRITING_IDLE")
        if raw_idle:
            try:
                idle = float(raw_idle)
            except ValueError:
                idle = -1.0
            if 0.0 <= idle < float("inf"):
                self.idle = idle
        _lazy("threading").Thread(target=self._gen_worker, daemon=True).start()

    def _proc_snapshot(self):
        """Atomic view of self.proc; a poll on the snapshot can never hit a None mutated by a concurrent stop."""
        lock = getattr(self, "_proc_lock", None)
        if lock is None:
            lock = self._proc_lock = _lazy("threading").RLock()
        with lock:
            return self.proc

    def _proc_alive(self) -> bool:
        p = self._proc_snapshot()
        return p is not None and p.poll() is None

    def _reset_shared(self) -> None:
        """a stopped/failed model must not leave a stale shared lease that a later rewrite routes to."""
        self.shared_model = ""
        self._shared_slot = None

    def stop_llama(self) -> None:
        with self._proc_lock:
            p, self.proc = self.proc, None
            self.model = ""
            self._verified = False
            self._warm_key = None
        ka = getattr(self, "_ka", None)
        if ka is not None:
            ka.drop()
        _core.terminate_group(p)
        self._reset_shared()

    def prewarm(self, model: str) -> str:
        """Speculative start: also fires the background warm-up. Live requests call ensure_llama() without it."""
        return self.ensure_llama(model, prewarm=True)

    def ensure_llama(self, model: str, prewarm: bool = False) -> str:
        if self._proc_alive() and self.model == model:
            if self._verified or (self._ours() and self._healthy()):
                if prewarm:
                    self._warm_up()
                return ""
        self.stop_llama()
        import secrets
        self.port, self.key = free_port(), secrets.token_hex(16)
        rd = ensure_runtime_dir()
        keyfile = rd / "macshell-writing-tools.key"
        fd = _open_secure_file(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(self.key + "\n")
        log = _Path(os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")) / "macshell" / "writing-tools-llama.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        cmd = build_llama_cmd(model, self.port, keyfile)
        try:
            log_fd = _open_secure_file(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(log_fd, "wb") as lf:
                with self._proc_lock:
                    self.proc = _subprocess().Popen(cmd, stdin=_subprocess().DEVNULL, stdout=lf, stderr=_subprocess().STDOUT,
                                                 start_new_session=True, preexec_fn=set_pdeathsig)
        except OSError as e:
            return f"could not start llama-server: {e.strerror}"
        with self._proc_lock:
            self.model = model
        delay = HEALTH_POLL_SEC
        end = time.monotonic() + START_TIMEOUT
        while time.monotonic() < end:
            if self._stopping:             # a superseded rewrite keeps the model loading for the next one
                self.stop_llama()
                return "cancelled"
            p = self._proc_snapshot()
            if p is not None and p.poll() is not None:
                with self._proc_lock:
                    if self.proc is p:
                        self.proc = None
                        self.model = ""
                return "llama-server exited (see ~/.cache/macshell/writing-tools-llama.log)"
            if _port_accepts(self.port):
                if not self._ours():
                    self.stop_llama()
                    return "the local model port was taken by another process"
                if self._healthy():
                    if prewarm:
                        self._warm_up()
                    return ""
            time.sleep(delay)
            delay = _core.health_backoff_next(delay)
        self.stop_llama()
        return "the model did not start in time"

    def _warm_up(self) -> None:
        """One 1-token completion in the background so the first real rewrite does not pay prefill/graph setup."""
        body = {**build_chat_body([{"role": "system", "content": COMMON_SYSTEM},
                                   {"role": "user", "content": _task_prefix("concise", "") + "."}], False),
                "max_tokens": 1}
        lock = getattr(self, "_proc_lock", None)
        if lock is None:
            lock = self._proc_lock = _lazy("threading").RLock()
        _core.start_llama_warmup(self, lock, body, thread_name="writing-tools-warmup")

    def prewarm_if_idle(self) -> None:
        """Load the model in the background for an opening popover, never against a rewrite or the shared GPU server."""
        cfg = load_config()
        if not cfg["enabled"] or cfg["endpoint"] or self._stopping:
            return
        model = resolve_model(cfg["model"])
        if not model.endswith(".gguf") or not os.path.isfile(model):
            return

        if self._gen_lock.locked() or not self._jobs.empty():
            return

        def run() -> None:
            if not self._gen_lock.acquire(blocking=False):
                return
            try:
                if not self._stopping and not self._cached_lease(model):
                    self.prewarm(model)
            finally:
                self._gen_lock.release()
        # the generation worker is the long-lived thread: PR_SET_PDEATHSIG of the spawned llama-server hangs on it
        self._enqueue_job((None, run, None))

    def _ours(self) -> bool:
        """/health carries the Bearer key and every rewrite the selected text, so the listener must be ours:
        a process that raced llama-server to the port would otherwise receive both."""
        p = self._proc_snapshot()
        return p is not None and _port_owned_by_process_group(self.port, p.pid)

    def _healthy(self) -> bool:
        try:
            status, _ = _core.call_with_keepalive(http_json, __name__, "127.0.0.1", self.port, "GET", "/health",
                                                 None, self.key, 0.5, keepalive=getattr(self, "_ka", None))
        except (OSError, _http().HTTPException):
            return False
        self._verified = status == 200
        return self._verified

    def _lease_cache_holder(self):
        holder = getattr(self, "_lease_cache_obj", None)
        if holder is None:
            holder = _core.SharedLeaseCache()
            self._lease_cache_obj = holder
        return holder

    @property
    def _lease_cache(self):
        return self._lease_cache_holder().entry

    @_lease_cache.setter
    def _lease_cache(self, value) -> None:
        self._lease_cache_holder().entry = value

    def _lease_key(self, model: str):
        return self._lease_cache_holder().key(model)

    def _cached_lease(self, model: str):
        return self._lease_cache_holder().get_or_fetch(
            model, lambda: _lease_shared(_shared_core(), model), key_fn=self._lease_key
        )

    def _drop_lease_cache(self) -> None:
        self._lease_cache_holder().drop()

    def backend(self):
        cfg = load_config()
        if not cfg["enabled"]:
            return {"ok": False, "error": "disabled", "text": "",
                    "message": "Writing Tools sind ausgeschaltet."}, None
        endpoint = endpoint_ok(cfg["endpoint"]) if cfg["endpoint"] else None
        if cfg["endpoint"] and not endpoint:
            return {"ok": False, "error": "endpoint", "text": "",
                    "message": "Writing Tools sprechen nur mit einem lokalen Endpoint (http://127.0.0.1:PORT)."}, None
        if endpoint:
            return None, (endpoint[0], endpoint[1], "", None)
        model = resolve_model(cfg["model"])
        if not model.endswith(".gguf") or not os.path.isfile(model):
            return {"ok": False, "error": "no-model", "text": "",
                    "message": "Kein Modell gefunden. Lege " + DEFAULT_MODEL_REL + " unter ~/models ab oder wähle "
                               "in den Einstellungen ein GGUF."}, None
        shared = self._cached_lease(model)
        if shared:
            self.stop_llama()           # the GPU server answers: give the CPU copy's RAM back
            self.shared_model = model
            self._shared_slot = _lease_slot(shared)
            if isinstance(shared, dict):
                return None, (shared.get("host", "127.0.0.1"), shared["port"], shared.get("key", ""),
                              self._shared_slot)
            return None, (shared[0], shared[1], shared[2], self._shared_slot)
        self.shared_model = ""
        self._shared_slot = None
        err = self.ensure_llama(model)
        if err:
            return {"ok": False, "error": "server", "text": "", "message": "Modell konnte nicht starten: " + err}, None
        return None, ("127.0.0.1", self.port, self.key, None)

    def _chat_once(self, backend, messages, on_delta, cancel):
        host, port, key, slot = backend
        return _core.call_with_keepalive(
            http_chat_stream, __name__, host, port, build_chat_body(messages, True, slot), key,
            REWRITE_TIMEOUT, on_delta, cancel, keepalive=getattr(self, "_ka", None),
        )

    def rewrite(self, mode: str, text: str, instruction: str, on_delta=None, cancel=None,
                on_reset=None) -> dict:
        """Rewrite `text`.

        `on_reset` is called at most once, right before the CPU fallback re-streams an answer whose
        first attempt died after it had already emitted deltas: the consumer must clear what it buffered.
        """
        try:
            messages = build_messages(mode, text, instruction)
        except RewriteError as e:
            return {"ok": False, "error": "input", "text": "", "message": str(e)}
        err_reply, backend = self.backend()
        if err_reply or not backend:
            return err_reply or {"ok": False, "error": "server", "text": ""}
        status, raw, failure = None, "", None
        reset_sent = False
        for attempt in range(2):
            emitted = [0]                       # how many delta chunks this attempt already pushed downstream

            def counting_delta(delta: str, _user=on_delta, _count=emitted) -> None:
                _count[0] += 1
                if _user is not None:
                    _user(delta)

            try:
                status, raw = self._chat_once(backend, messages, counting_delta, cancel)
            except (OSError, _http().HTTPException) as e:
                if cancel is not None and cancel.is_set():
                    return {"ok": False, "error": "cancelled", "text": ""}
                status, raw, failure = None, "", ("conn", e)
            else:
                if status == 499:
                    return {"ok": False, "error": "cancelled", "text": ""}
                if status == 200 or (status != 408 and status < 500):
                    break
                failure = ("http", status)
            # a shared server that is gone / 5xx / 408 falls back once, transparently, to the local
            # CPU server instead of showing the user an error; the stale lease is dropped for 408/5xx too.
            if attempt == 0 and self.shared_model:
                # deltas already went out, so the fallback must clear the preview exactly once.
                if emitted[0] >= 1 and not reset_sent:
                    reset_sent = True
                    if on_reset is not None:
                        on_reset()
                model = self.shared_model
                _shared_core().drop_shared_lease()
                self._drop_lease_cache()
                self.shared_model = ""
                self._shared_slot = None
                err = self.ensure_llama(model)
                if err:
                    return {"ok": False, "error": "server", "text": "",
                            "message": "Modell konnte nicht starten: " + err}
                backend = ("127.0.0.1", self.port, self.key, None)
                status, failure = None, None
                continue
            break
        if failure and failure[0] == "conn":
            if not self.shared_model:
                self.stop_llama()
            e = failure[1]
            return {"ok": False, "error": "server", "text": "", "message": "Verbindung zum Modell fehlgeschlagen: "
                    + str(getattr(e, "strerror", e))}
        if status == 408:
            return {"ok": False, "error": "timeout", "text": "", "message": "Das Modell hat zu lange gebraucht."}
        if status == 206:
            return {"ok": False, "error": "truncated", "text": "",
                    "message": "Die Antwort ist unvollständig. Wähle einen kürzeren Text."}
        if status == 413:
            # an over-long SSE line is a hard, visible error now, never a silently dropped answer.
            return {"ok": False, "error": "too-large", "text": "",
                    "message": "Die Modellantwort war zu groß (überlange SSE-Zeile)."}
        if status != 200:
            return {"ok": False, "error": "server", "text": "", "message": f"Modell antwortete mit HTTP {status}."}
        result = clean_output(raw)
        if not result:
            return {"ok": False, "error": "empty", "text": "", "message": "Das Modell hat keinen Text geliefert."}
        return {"ok": True, "text": result, "mode": mode, "model": self.shared_model or self.model or "endpoint"}

    def serve(self) -> int:
        rd = ensure_runtime_dir()
        lock_fd = _open_secure_file(rd / "macshell-writing-tools.lock", os.O_WRONLY | os.O_CREAT, 0o600)
        lock = os.fdopen(lock_fd, "w")
        try:
            _lazy("fcntl").flock(lock, _lazy("fcntl").LOCK_EX | _lazy("fcntl").LOCK_NB)
        except OSError:
            lock.close()
            return 0
        path = rd / SOCKET_NAME
        sock_path = str(path)
        try:
            srv, bound_inode = _core.bind_unix_listener(sock_path, backlog=64)
        except BaseException:
            try:
                _lazy("fcntl").flock(lock, _lazy("fcntl").LOCK_UN)
            except OSError:
                pass
            try:
                lock.close()
            except OSError:
                pass
            raise
        _sig = _lazy("signal")
        _sig.signal(_sig.SIGTERM, exit_on_signal)
        if hasattr(_sig, "SIGINT"):
            _sig.signal(_sig.SIGINT, exit_on_signal)
        # no accept timeout that woke the daemon twice a second while idle. The loop sleeps in
        # select() until a client connects, the idle time is up, or _wake() says a request ended / `stop` arrived.
        self._wake_r, self._wake_w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        select = _lazy("select").select
        threading = _lazy("threading")
        socket_mod = _lazy("socket")
        sem = threading.BoundedSemaphore(32)
        ctrl_sem = threading.BoundedSemaphore(16)
        if not hasattr(self, "_wake_lock"):
            self._wake_lock = threading.RLock()
        workers: list = []
        stale_fd = _core.inotify_watch_dir(str(rd))

        def conn_worker(conn, overloaded: bool, arrived: int) -> None:
            try:
                self._serve_conn(conn, overloaded, arrived)
            finally:
                if overloaded:
                    ctrl_sem.release()
                else:
                    sem.release()

        srv.setblocking(False)
        try:
            while not self._stop:
                if not _core.socket_matches(sock_path, bound_inode):
                    self._stop = True
                    break
                workers = [t for t in workers if t.is_alive()]
                p = self._proc_snapshot()
                if p is not None and p.poll() is not None:
                    with self._proc_lock:
                        if self.proc is p:
                            self.proc, self.model, self._verified = None, "", False
                # An open request holds the daemon: one accepted just before the timeout would lose its answer.
                with self._conns_guard():
                    busy_conns = bool(self._conns)
                wait = None if busy_conns else self.idle - (time.monotonic() - self.last)
                if wait is not None and wait <= 0:
                    break
                watch_fds = [srv, self._wake_r] + ([stale_fd] if stale_fd >= 0 else [])
                ready = select(watch_fds, [], [], wait)[0]
                if self._wake_r in ready:
                    _core.drain_nonblocking(self._wake_r)
                if stale_fd >= 0 and stale_fd in ready:
                    _core.drain_inotify(stale_fd)
                if not _core.socket_matches(sock_path, bound_inode):
                    self._stop = True
                    break
                if srv not in ready:
                    continue
                try:
                    conn, _ = srv.accept()
                except OSError:
                    continue
                arrived = self._gate.arrive()
                acquired = sem.acquire(blocking=False)
                overloaded = not acquired
                if overloaded:
                    if not ctrl_sem.acquire(blocking=False):
                        try:
                            conn.settimeout(0.05)
                            conn.sendall(b'{"ok":false,"error":"busy"}\n')
                        except OSError:
                            pass
                        try:
                            conn.close()
                        except OSError:
                            pass
                        continue
                with self._conns_guard():
                    self._conns.add(conn)
                t = threading.Thread(target=conn_worker, args=(conn, overloaded, arrived), daemon=True)
                workers.append(t)
                try:
                    t.start()
                except RuntimeError:
                    if acquired:
                        sem.release()
                    else:
                        ctrl_sem.release()
                    with self._conns_guard():
                        self._conns.discard(conn)
                    try:
                        conn.close()
                    except OSError:
                        pass
        finally:
            _core.ignore_termination_signals(sig_mod=_sig)
            if stale_fd >= 0:
                try:
                    os.close(stale_fd)
                except OSError:
                    pass
            self._stopping = True
            cancel = getattr(self, "_cancel", None)
            if cancel is not None:
                cancel.set()
            self.stop_llama()
            try:
                self._jobs.put(None, timeout=0.2)
            except Exception:
                pass
            with self._conns_guard():
                conns_snapshot = list(self._conns)
            for conn in conns_snapshot:
                try:
                    conn.shutdown(socket_mod.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    conn.close()
                except OSError:
                    pass
            end = time.monotonic() + 0.2
            for t in list(workers):
                t.join(max(0.0, end - time.monotonic()))
            try:
                srv.close()
            except OSError:
                pass
            _core.unlink_if_same_inode(sock_path, bound_inode)
            try:
                (rd / "macshell-writing-tools.key").unlink()
            except OSError:
                pass
            wake_lock = getattr(self, "_wake_lock", None)
            if wake_lock is None:
                wake_lock = threading.RLock()
                self._wake_lock = wake_lock
            with wake_lock:
                fds, (self._wake_r, self._wake_w) = (self._wake_r, self._wake_w), (-1, -1)
                for fd in fds:
                    if fd >= 0:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
            try:
                _lazy("fcntl").flock(lock, _lazy("fcntl").LOCK_UN)
            except OSError:
                pass
            try:
                lock.close()
            except OSError:
                pass
        return 0

    def _gen_worker(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            conn, req, ticket = job
            if conn is None:                # speculative prewarm: runs here so the server's parent thread lives on
                try:
                    req()
                except Exception:
                    pass
                finally:
                    self.last = time.monotonic()
                continue
            try:
                self._run_generation(conn, req, ticket)
            except Exception:
                pass
            finally:
                self.last = time.monotonic()
                self._close(conn)

    def _wake(self) -> None:
        """Let the accept loop re-check its exit conditions (a request ended, `stop` arrived)."""
        lock = getattr(self, "_wake_lock", None)
        if lock is None:
            lock = _lazy("threading").RLock()
            self._wake_lock = lock
        with lock:
            fd = self._wake_w
            if fd >= 0:
                try:
                    os.write(fd, b"x")
                except (BlockingIOError, OSError):
                    pass

    def _conns_guard(self):
        return _core.ensure_rlock(self, "_conns_lock")

    def _enqueue_job(self, job) -> bool:
        return _core.enqueue_job(self._jobs, job)

    def _close(self, conn) -> None:
        with self._conns_guard():
            self._conns.discard(conn)
        try:
            conn.close()
        except OSError:
            pass
        self._wake()

    def _send(self, conn: _lazy("socket").socket, reply: dict) -> None:
        try:
            conn.settimeout(5)
            try:
                line = _json().dumps(reply, separators=(",", ":"), allow_nan=False)
            except (ValueError, TypeError):
                line = _json().dumps({"type": reply.get("type"), "ok": False, "error": "non-finite"},
                                     separators=(",", ":"), allow_nan=False)
            conn.sendall(line.encode() + b"\n")
        except OSError:
            pass

    def _run_generation(self, conn: _lazy("socket").socket, req: dict, ticket: int) -> None:
        with self._gen_lock:
            if self._stopping or not self._gate.begin(ticket):     # stopped, cancelled or outdated by a newer rewrite
                self._send(conn, {"type": "done", "ok": False, "error": "cancelled", "text": ""})
                return
            mode = req.get("mode") if isinstance(req.get("mode"), str) else "concise"
            text = clean_text(req.get("text"), MAX_TEXT + 1)      # one more, so rewrite() sees an over-long text
            instruction = clean_text(req.get("instruction"), MAX_INSTRUCTION)
            if req.get("stream"):
                def emit_delta(delta: str) -> None:
                    if self._cancel.is_set():
                        return
                    try:
                        conn.settimeout(5)
                        conn.sendall(_json().dumps({"type": "delta", "delta": delta},
                                                separators=(",", ":"), allow_nan=False).encode() + b"\n")
                    except OSError:
                        self._cancel.set()

                def emit_reset() -> None:
                    # the client clears its preview buffer before the fallback re-streams the answer.
                    try:
                        conn.settimeout(5)
                        conn.sendall(b'{"type":"reset"}\n')
                    except OSError:
                        self._cancel.set()
                reply = self.rewrite(mode, text, instruction, on_delta=emit_delta, cancel=self._cancel,
                                     on_reset=emit_reset)
                reply = {"type": "done", **reply}
            else:
                reply = self.rewrite(mode, text, instruction, cancel=self._cancel)
        self._send(conn, reply)

    def _serve_conn(self, conn: _lazy("socket").socket, overloaded: bool = False, arrived: int | None = None) -> None:
        close_conn = True               # False: the generation worker owns the connection and closes it
        try:
            close_conn = self.handle(conn, overloaded, arrived)
        except OSError:
            pass
        finally:
            if close_conn:
                self._close(conn)

    def handle(self, conn: _lazy("socket").socket, overloaded: bool = False, arrived: int | None = None) -> bool:
        deadline = time.monotonic() + _core.request_read_deadline(5.0)
        try:
            uid = _lazy("struct").unpack("3i", conn.getsockopt(_lazy("socket").SOL_SOCKET, _lazy("socket").SO_PEERCRED, 12))[1]
            if uid != os.getuid():
                return True
            buf = b""
            while b"\n" not in buf:
                if len(buf) > MAX_REQUEST_BYTES:
                    self._send(conn, {"ok": False, "error": "request too large"})
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                conn.settimeout(max(0.05, remaining))
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
            line = buf.split(b"\n", 1)[0]
            if len(line) > MAX_REQUEST_BYTES:
                self._send(conn, {"ok": False, "error": "request too large"})
                return True
            req = _json().loads(line or b"{}")
        except (OSError, ValueError, RecursionError, _lazy("struct").error):
            return True
        op = req.get("op") if isinstance(req, dict) else None
        if overloaded and op not in ("status", "cancel", "stop"):
            # a saturated worker pool still answers control ops; every other request is refused at once
            # instead of waiting (and failing) behind 32 blocked generations.
            self._send(conn, {"ok": False, "error": "busy"})
            return True
        if op == "stop":
            # Reply before the stop flag wakes the accept loop so the client never observes EOF instead of the ack.
            self._send(conn, {"ok": True})
            self._stopping = True
            self._cancel.set()
            with self._gen_lock:
                self.stop_llama()
            self._stop = True
            self._wake()
            return True
        elif op == "cancel":
            self._gate.supersede(arrived)
            reply, keep = {"ok": True}, True
        elif op == "prewarm":
            self.prewarm_if_idle()
            reply, keep = {"ok": True}, True
        elif op == "status":
            reply, keep = {"ok": True, "llama": self._proc_alive(), "model": self.model}, True
        elif op == "rewrite" and isinstance(req.get("text"), str) and req["text"].strip():
            if not self._enqueue_job((conn, req, self._gate.supersede(arrived))):
                if req.get("stream"):
                    self._send(conn, {"type": "done", "ok": False, "error": "busy", "text": ""})
                else:
                    self._send(conn, {"ok": False, "error": "busy"})
                return True
            return False
        else:
            reply, keep = {"ok": False, "error": "bad request"}, True
        self._send(conn, reply)
        return keep


# ── client ───────────────────────────────────────────────────────────────────

def _spawn_daemon():
    return _core.spawn_daemon([sys.executable, "-S", "-B", "-I", os.path.abspath(__file__), "serve"])


def request(req: dict, timeout: float) -> dict | None:
    return _core.request_unix(str(sock_path()), req, timeout)


def _with_daemon(call_fn):
    return _core.with_daemon(call_fn, _spawn_daemon)


def rewrite(mode: str, text: str, instruction: str = "") -> dict:
    try:
        text = selected_text(text)
    except RewriteError as e:
        return {"ok": False, "error": "input", "text": "", "message": str(e)}
    if not text:
        return {"ok": False, "error": "input", "text": "", "message": "Kein Text ausgewählt."}
    if not load_config()["enabled"]:
        return {"ok": False, "error": "disabled", "text": "", "message": "Writing Tools sind ausgeschaltet."}
    timeout = START_TIMEOUT + REWRITE_TIMEOUT + 10
    try:
        return _with_daemon(lambda: request({"op": "rewrite", "mode": mode, "text": text,
                                             "instruction": instruction}, timeout)) or {
            "ok": False, "error": "request", "text": ""}
    except (OSError, ValueError):
        return {"ok": False, "error": "request", "text": "", "message": "Writing Tools haben nicht geantwortet."}


def _client_request(req: dict, client) -> None:
    op = req.get("op")
    req_id = _core.safe_req_id(req.get("id", 0))
    if op == "selection":
        client.write({**read_selection(), "type": "selection", "id": req_id})
    elif op in ("cancel", "stop"):
        if op == "cancel":
            client.drop("done")         # the popover closed: its preview has no reader any more
        try:
            request({"op": op}, 5 if op == "cancel" else 15)
        except (OSError, ValueError):
            pass
        client.write({"type": op, "id": req_id, "ok": True})
    elif op == "prewarm":
        cfg = load_config()
        if not cfg["enabled"] or cfg["endpoint"]:
            return
        client.open(lambda: _with_daemon(lambda: _core.open_unix(str(sock_path()), {"op": "prewarm"}, 5)),
                    req_id, "prewarm", {"ok": False, "error": "request"}, 5)
    elif op == "rewrite":
        mode = req.get("mode") if isinstance(req.get("mode"), str) else "concise"
        text = clean_text(req.get("text"), MAX_TEXT + 1)
        instruction = clean_text(req.get("instruction"), MAX_INSTRUCTION)
        try:
            build_messages(mode, text, instruction)
        except RewriteError as e:
            client.write({"type": "done", "id": req_id, "ok": False, "error": "input", "text": "", "message": str(e)})
            return
        if not load_config()["enabled"]:
            client.write({"type": "done", "id": req_id, "ok": False, "error": "disabled", "text": "",
                          "message": "Writing Tools sind ausgeschaltet."})
            return
        client.drop("done")             # the daemon stops the previous rewrite when this one arrives
        body = {"op": "rewrite", "mode": mode, "text": text, "instruction": instruction,
                "stream": bool(req.get("stream", True))}
        timeout = START_TIMEOUT + REWRITE_TIMEOUT + 10
        client.open(lambda: _with_daemon(lambda: _core.open_unix(str(sock_path()), body, timeout)), req_id, "done",
                    {"ok": False, "error": "request", "text": "", "message": "Writing Tools haben nicht geantwortet."},
                    timeout)


def client_loop() -> int:
    """Persistent stdin/stdout NDJSON client for WritingTools.qml (streaming, no per-request spawn)."""
    return _core.NdjsonClient().run(_client_request)


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "selection":
        out = read_selection()
    elif cmd == "rewrite":
        if len(argv) < 3:
            sys.stderr.write(__doc__ or "")
            return 2
        mode = argv[2]
        text = argv[3] if len(argv) >= 4 else sys.stdin.read()
        instruction = ""
        if "--instruction" in argv:
            i = argv.index("--instruction")
            instruction = argv[i + 1] if i + 1 < len(argv) else ""
        out = rewrite(mode, text, instruction)
    elif cmd == "client":
        return client_loop()
    elif cmd == "serve":
        return Daemon().serve()
    elif cmd in ("stop", "status"):
        try:
            out = request({"op": cmd}, 15) or {}
        except (OSError, ValueError):
            out = {"ok": True, "running": False}
    elif cmd == "config":
        cfg = load_config()
        out = {**cfg, "modelPath": resolve_model(cfg["model"]), "modes": MODES}
    elif cmd == "config-set" and len(argv) >= 4:
        out = save_config_key(argv[2], argv[3])
    else:
        sys.stderr.write(__doc__ or "")
        return 2
    sys.stdout.write(_json().dumps(out, separators=(",", ":"), allow_nan=False))
    return 0
