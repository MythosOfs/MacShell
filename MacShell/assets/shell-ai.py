#!/usr/bin/env python3
"""Shell AI for MacShell Spotlight: an on-demand small local model instead of Siri.

  shell-ai.py ask QUESTION      answer one question (starts the daemon when needed), prints one JSON object
  shell-ai.py prewarm           start the daemon / model and warm the prompt prefix cache
  shell-ai.py client            persistent stdin/stdout NDJSON client for Spotlight (0 idle CPU, streaming)
  shell-ai.py config            print the settings plus the small GGUF models found under ~/models
  shell-ai.py config-set KEY V  aiEnabled | aiModel | aiEndpoint | aiIdleSec | contentDirs | aiTinyEnabled | aiTinyModel
                                 aiVisionEnabled | aiVisionModel | aiVisionMmproj | aiVisionEndpoint
  shell-ai.py serve | stop | status

Nothing runs until the first question (or Spotlight pre-warm when Shell AI is enabled). The daemon (`serve`)
then starts llama-server (via `gpu-job --shared` when available, else through PATH) or talks to a local
OpenAI-compatible endpoint, and exits after aiIdleSec seconds without a question, taking llama-server with it:
idle costs 0 MB VRAM.

When a tiny CPU tool-router GGUF is present (tools/shell-ai-tiny, default $HOME/models/shell-ai-tiny/
phase2d_orpo-Q4_K_M.gguf, overridable with aiTinyModel), it runs CPU-only (-ngl 0, 0 MB VRAM) as the first
stage: it emits one to three actions in the compact GBNF wire format, or `chat`, which hands the question to
the normal chat model. A missing file is not an error; the normal model path is used as before.

The model can only pick tools from TOOLS. Its arguments are checked here (types, ranges, lengths) and again by the
shell, which runs desktop actions through its own functions. Nothing the model writes reaches a shell command line;
there is no tool that runs commands, deletes files or needs root.

Screen and selection context is opt-in through the `@screen` / `@sel` prefix (or a `context` field on the client
request): `@sel` sends the primary selection plus the active window title/app to the chat model; `@screen` captures
the active window with grim and asks the local Qwen3VL-2B vision model CPU-only (-ngl 0, 0 MB VRAM), or a configured
loopback vision endpoint. Temps screenshots are removed before the call returns.
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_KEYS = {"aiEnabled": bool, "aiModel": str, "aiEndpoint": str, "aiIdleSec": int, "contentDirs": list,
               "aiTinyEnabled": bool, "aiTinyModel": str, "aiVisionEnabled": bool, "aiVisionModel": str,
               "aiVisionMmproj": str, "aiVisionEndpoint": str,
               "notifAiEnabled": bool, "notifAiSummary": bool, "notifAiPriority": bool, "notifAiReplies": bool,
               "notifAiModel": str, "notifAiIdleSec": int}
DEFAULTS = {"aiEnabled": False, "aiModel": "", "aiEndpoint": "", "aiIdleSec": 300, "contentDirs": [],
            "aiTinyEnabled": True, "aiTinyModel": "", "aiVisionEnabled": True, "aiVisionModel": "",
            "aiVisionMmproj": "", "aiVisionEndpoint": "",
            "notifAiEnabled": False, "notifAiSummary": True, "notifAiPriority": False, "notifAiReplies": True,
            "notifAiModel": "", "notifAiIdleSec": 120}
MAX_QUESTION = 500
START_TIMEOUT = 90.0
ASK_TIMEOUT = 60.0
VISION_TIMEOUT = 180.0
CONTEXT_DEFAULT_QUESTION = {
    "screen": "Beschreibe kurz, was auf diesem Bildschirm zu sehen ist.",
    "sel": "Fasse die markierte Auswahl kurz zusammen.",
}
DISABLED_REPLY = {"ok": False, "error": "disabled",
                  "answer": "Shell AI is off. Turn it on in System Settings → Spotlight."}
TINY_DEFAULT_MODEL = "models/shell-ai-tiny/phase2d_orpo-Q4_K_M.gguf"
SMALL_MODEL_MAX = 5 * 1024 ** 3

_CORE = None
_AC = None
_LAZY = {}


def _lazy(name):
    mod = _LAZY.get(name)
    if mod is None:
        mod = __import__(name, fromlist=["*"])
        _LAZY[name] = mod
    return mod


def _core():
    global _CORE
    if _CORE is None:
        util = _lazy("importlib.util")
        here = os.path.dirname(os.path.abspath(__file__))
        spec = util.spec_from_file_location("macshell_shell_ai_core", os.path.join(here, "shell_ai_core.py"))
        if spec is None or spec.loader is None:
            raise RuntimeError("shell_ai_core.py not found next to shell-ai.py")
        mod = util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        mod.bind(globals())
        _CORE = mod
    return _CORE


_RUNTIME = None


def _runtime():
    global _RUNTIME
    if _RUNTIME is None:
        util = _lazy("importlib.util")
        here = os.path.dirname(os.path.abspath(__file__))
        spec = util.spec_from_file_location("macshell_ai_runtime", os.path.join(here, "ai_runtime.py"))
        if spec is None or spec.loader is None:
            raise RuntimeError("ai_runtime.py not found next to shell-ai.py")
        mod = util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        _RUNTIME = mod
    return _RUNTIME


def _ac():
    global _AC
    if _AC is None:
        util = _lazy("importlib.util")
        here = os.path.dirname(os.path.abspath(__file__))
        spec = util.spec_from_file_location("macshell_ai_core", os.path.join(here, "ai_core.py"))
        if spec is None or spec.loader is None:
            raise RuntimeError("ai_core.py not found next to shell-ai.py")
        mod = util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        _AC = mod
    return _AC


def __getattr__(name):
    if name == "AI_RUNTIME":
        value = _runtime()
        globals()[name] = value
        return value
    core = _core()
    value = getattr(core, name)
    globals()[name] = value
    return value


def _get(name):
    if name in globals():
        return globals()[name]
    return globals()["__getattr__"](name)


def _dumps(obj) -> str:
    if obj is None:
        return "null"
    if obj is True:
        return "true"
    if obj is False:
        return "false"
    if isinstance(obj, str):
        out = ['"']
        for ch in obj:
            o = ord(ch)
            if ch == '"':
                out.append('\\"')
            elif ch == "\\":
                out.append("\\\\")
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            elif ch == "\b":
                out.append("\\b")
            elif ch == "\f":
                out.append("\\f")
            elif o < 0x20:
                out.append("\\u%04x" % o)
            else:
                out.append(ch)
        out.append('"')
        return "".join(out)
    if isinstance(obj, (int, float)):
        return repr(obj)
    if isinstance(obj, (list, tuple)):
        return "[" + ",".join(_dumps(v) for v in obj) + "]"
    if isinstance(obj, dict):
        return "{" + ",".join(_dumps(str(k)) + ":" + _dumps(v) for k, v in obj.items()) + "}"
    return _dumps(str(obj))


def clean_text(s: str, limit: int) -> str:
    out = []
    ctrl = False
    for ch in s:
        o = ord(ch)
        if o < 32 or o == 127:
            if not ctrl:
                out.append(" ")
                ctrl = True
        else:
            out.append(ch)
            ctrl = False
    return "".join(out).strip()[:limit]


def parse_context_prefix(text: str) -> tuple[str, str]:
    s = str(text or "").strip()
    low = s.lower()
    for tag in ("screen", "sel"):
        head = "@" + tag
        if low.startswith(head):
            j = len(head)
            if j == len(s) or not (s[j].isalnum() or s[j] == "_"):
                k = j
                while k < len(s) and s[k] in ":,+-\t\r\n ":
                    k += 1
                return tag, s[k:].strip()
    return "", s


def context_question(mode: str, question: str) -> str:
    q = clean_text(question, MAX_QUESTION)
    return q or CONTEXT_DEFAULT_QUESTION.get(mode, "")


# ── settings & model discovery (hot path: no re/pathlib/json unless needed) ───

def config_path():
    pathlib = _lazy("pathlib")
    return pathlib.Path(_ac().shell_config_path())


def load_config() -> dict:
    return _ac().load_shell_config()


def save_config_key(key: str, value: str) -> dict:
    return _ac().save_shell_config_key(key, value)


def is_aux_gguf(filename: str) -> bool:
    return _ac()._is_aux_gguf(filename)


def recommended_text_model() -> str:
    ac = _ac()
    rel = _runtime().DEFAULT_MODELS["text"]
    p = os.path.join(ac.model_root(), rel)
    return p if os.path.isfile(p) and p.lower().endswith(".gguf") else ""


def find_models() -> list[dict]:
    return _ac().find_models(_runtime())


def _sock_path() -> str:
    ac = _ac()
    return os.path.join(ac.ensure_runtime_dir(), "macshell-shell-ai.sock")


_DAEMON_PROCS: list = []


def _spawn_daemon() -> None:
    for proc in list(_DAEMON_PROCS):
        if proc.poll() is not None:
            _DAEMON_PROCS.remove(proc)
    ac = _ac()
    subprocess = ac.lazy("subprocess")
    here = os.path.dirname(os.path.abspath(__file__))
    proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", os.path.join(here, "shell-ai.py"), "serve"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    _DAEMON_PROCS.append(proc)


def request(req: dict, timeout: float) -> dict | None:
    return _ac().request_unix(_sock_path(), req, timeout)


def request_stream(req: dict, timeout: float, on_event) -> dict | None:
    return _ac().request_stream_unix(_sock_path(), req, timeout, on_event)


def _with_daemon(call_fn):
    try:
        return call_fn()
    except (ConnectionRefusedError, FileNotFoundError):
        pass
    _spawn_daemon()
    end = _lazy("time").monotonic() + 3.0
    delay = 0.002
    while _lazy("time").monotonic() < end:
        try:
            return call_fn()
        except (ConnectionRefusedError, FileNotFoundError):
            _lazy("time").sleep(delay)
            if delay < 0.02:
                delay *= 2
    raise ConnectionRefusedError("daemon did not start")


def prewarm() -> dict:
    if not load_config()["aiEnabled"]:
        return DISABLED_REPLY
    timeout = START_TIMEOUT + 20.0
    try:
        return _with_daemon(lambda: request({"op": "prewarm"}, timeout)) or {"ok": False, "error": "request"}
    except (OSError, ValueError):
        return {"ok": False, "error": "request"}


def ask(question: str) -> dict:
    mode, rest = parse_context_prefix(question)
    question = context_question(mode, rest) if mode else clean_text(rest, MAX_QUESTION)
    if not question:
        return {"ok": False, "error": "empty", "answer": ""}
    if not load_config()["aiEnabled"]:
        return DISABLED_REPLY
    req = {"op": "ask", "q": question}
    if mode:
        req["context"] = {"mode": mode}
    timeout = START_TIMEOUT + (VISION_TIMEOUT if mode == "screen" else ASK_TIMEOUT) + 10
    try:
        return _with_daemon(lambda: request(req, timeout)) or {"ok": False, "answer": "No reply."}
    except (OSError, ValueError):
        return {"ok": False, "error": "request", "answer": "Shell AI did not answer in time."}


def _write_ndjson(obj: dict) -> None:
    sys.stdout.write(_dumps(obj) + "\n")
    sys.stdout.flush()


def client_loop() -> int:
    """Persistent stdin/stdout NDJSON client for SpotlightContent.qml (0 idle CPU, streaming, no per-ask spawn)."""
    sys.stdout.write('{"type":"ready"}\n')
    sys.stdout.flush()
    timeout = START_TIMEOUT + ASK_TIMEOUT + 10
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = _lazy("json").loads(line)
        except ValueError:
            continue
        if not isinstance(req, dict):
            continue
        op = req.get("op")
        req_id = req.get("id", 0)
        if op == "prewarm":
            res = prewarm()
            _write_ndjson({"type": "prewarm", "id": req_id, **res})
        elif op == "stop":
            try:
                request({"op": "stop"}, 15)
            except (OSError, ValueError):
                pass
            _write_ndjson({"type": "stop", "id": req_id, "ok": True})
        elif op == "ask":
            mode, rest = parse_context_prefix(str(req.get("q") or ""))
            ctx = req.get("context") if isinstance(req.get("context"), dict) else {}
            ctx = dict(ctx)
            if mode and not ctx.get("mode"):
                ctx["mode"] = mode
            if ctx.get("mode") == "sel":
                if not isinstance(ctx.get("selection"), str):
                    ctx["selection"] = _get("harvest_selection")()
                if not isinstance(ctx.get("window"), dict):
                    ctx["window"] = _get("harvest_active_window")()
            q = context_question(ctx.get("mode", ""), rest) if ctx.get("mode") else clean_text(rest, MAX_QUESTION)
            if not q:
                _write_ndjson({"type": "done", "id": req_id, "ok": False, "error": "empty", "answer": ""})
                continue
            if not load_config()["aiEnabled"]:
                _write_ndjson({"type": "done", "id": req_id, **DISABLED_REPLY})
                continue
            if ctx:
                req = {**req, "context": ctx}
            stream = bool(req.get("stream", True)) and ctx.get("mode") != "screen"
            if ctx.get("mode") == "screen":
                timeout = START_TIMEOUT + VISION_TIMEOUT + 10
            done_sent = False
            try:
                if stream:
                    def forward(ev: dict) -> None:
                        nonlocal done_sent
                        if isinstance(ev, dict):
                            if ev.get("type") == "done":
                                done_sent = True
                            _write_ndjson({"id": req_id, **ev})
                    res = _with_daemon(lambda: request_stream({"op": "ask", "q": q, "stream": True,
                                                               "context": req.get("context")}, timeout, forward))
                    if not done_sent:
                        if isinstance(res, dict):
                            _write_ndjson({"type": "done", "id": req_id, **res})
                        else:
                            _write_ndjson({"type": "done", "id": req_id, "ok": False, "error": "request",
                                           "answer": "Shell AI did not answer in time."})
                else:
                    res = _with_daemon(lambda: request({"op": "ask", "q": q,
                                                            "context": req.get("context")}, timeout))
                    if isinstance(res, dict):
                        _write_ndjson({"type": "done", "id": req_id, **res})
                    else:
                        _write_ndjson({"type": "done", "id": req_id, "ok": False, "error": "request",
                                       "answer": "No reply."})
            except (OSError, ValueError):
                if not done_sent:
                    _write_ndjson({"type": "done", "id": req_id, "ok": False, "error": "request",
                                   "answer": "Shell AI did not answer in time."})
            timeout = START_TIMEOUT + ASK_TIMEOUT + 10
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "ask" and len(argv) >= 3:
        out = ask(argv[2])
    elif cmd == "prewarm":
        out = prewarm()
    elif cmd == "client":
        return client_loop()
    elif cmd == "serve":
        return _core().serve_main()
    elif cmd in ("stop", "status"):
        try:
            out = request({"op": cmd}, 15) or {}
        except (OSError, ValueError):
            out = {"ok": True, "running": False}
    elif cmd == "config":
        out = {**load_config(), "models": find_models()}
    elif cmd == "config-set" and len(argv) >= 4:
        out = save_config_key(argv[2], argv[3])
    else:
        sys.stderr.write(__doc__ or "")
        return 2
    sys.stdout.write(_dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
