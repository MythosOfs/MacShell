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
configurable with MACSHELL_AI_* env vars or ~/.config/macbar/ai-runtime._json(). No user name is baked in.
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


def _http():
    return _lazy("http.client")


def _subprocess():
    return _lazy("subprocess")


SOCKET_NAME = "macshell-writing-tools.sock"
MAX_TEXT = 12000
MAX_INSTRUCTION = 500
START_TIMEOUT = 120.0
REWRITE_TIMEOUT = 180.0
HEALTH_POLL_SEC = 0.05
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


def detect_language(text: str) -> str:
    """Cheap DE/EN guess for the translate hint. Not a translator; the prompt still auto-detects."""
    words = _re().findall(r"[A-Za-zÄÖÜäöüß]+", text.lower())
    if any(ch in text for ch in "äöüÄÖÜß"):
        return "de"
    de = sum(1 for w in words if w in _GERMAN_WORDS)
    en = sum(1 for w in words if w in _ENGLISH_WORDS)
    return "de" if de > en else "en"


def build_messages(mode: str, text: str, instruction: str = "") -> list[dict]:
    """Build the system + user messages for one mode. Raises RewriteError on bad input."""
    if mode not in MODES:
        raise RewriteError("unknown mode")
    body = clean_text(text, MAX_TEXT)
    if not body:
        raise RewriteError("empty text")
    note = clean_text(instruction, MAX_INSTRUCTION)
    if mode == "custom" and not note:
        raise RewriteError("custom mode needs an instruction")
    system = COMMON_SYSTEM + "\n" + MODE_PROMPTS[mode]
    if mode == "translate":
        target = "Englisch" if detect_language(body) == "de" else "Deutsch"
        system += "\nZielsprache: " + target + "."
    if mode == "custom":
        system += "\nAnweisung: " + note
        user = body
    else:
        user = body
        if note:
            user = "Zusätzliche Anweisung: " + note + "\n\nText:\n" + body
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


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
    return s.strip()[:2 * MAX_TEXT]


def config_path():
    return _lazy("pathlib").Path(_config_file())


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


def _atomic_write_json(path, obj: dict) -> None:
    _core.atomic_write_private(os.fspath(path), obj)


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


def model_root():
    root = os.environ.get("MACSHELL_MODELS_DIR") or os.path.join(os.path.expanduser("~"), "models")
    return _lazy("pathlib").Path(root)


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


def read_selection(run=None) -> dict:
    """Wayland primary selection first, clipboard as fallback. Returns {ok, text, source}."""
    if run is None:
        run = _subprocess().run
    for argv, source in ((["wl-paste", "-p", "--no-newline"], "primary"),
                         (["wl-paste", "--no-newline"], "clipboard")):
        try:
            r = run(argv, capture_output=True, text=True, timeout=1.5)
        except (OSError, _subprocess().SubprocessError):
            continue
        if getattr(r, "returncode", 1) == 0:
            text = clean_text(getattr(r, "stdout", "") or "", MAX_TEXT)
            if text:
                return {"ok": True, "text": text, "source": source}
    return {"ok": True, "text": "", "source": ""}


def build_llama_cmd(model: str, port: int, keyfile: Path, server: str | None = None,
                    threads: int | None = None) -> list[str]:
    """CPU-only llama-server for Writing Tools (-ngl 0, no GPU, 0 MB VRAM)."""
    override = server if server is not None else os.environ.get("MACSHELL_LLAMA_SERVER", "")
    prefix = [override] if override else ["llama-server"]
    return [
        *prefix,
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


def build_chat_body(messages: list[dict], stream: bool) -> dict:
    return {
        "model": "macshell-writing-tools",
        "messages": messages,
        "temperature": 0.2,
        "top_p": 0.9,
        "max_tokens": 1024,
        "stream": bool(stream),
        "chat_template_kwargs": {"enable_thinking": False},
    }


def parse_reply(data: dict) -> str:
    try:
        msg = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return ""
    content = msg.get("content") if isinstance(msg, dict) else ""
    return clean_output(content)


def parse_sse_line(line: str) -> tuple[str, dict | None]:
    s = line.strip()
    if not s or not s.startswith("data:"):
        return ("skip", None)
    payload = s[5:].strip()
    if payload == "[DONE]":
        return ("done", None)
    try:
        obj = _json().loads(payload)
    except ValueError:
        return ("skip", None)
    return ("data", obj) if isinstance(obj, dict) else ("skip", None)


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
    return ensure_runtime_dir() / SOCKET_NAME


def set_pdeathsig() -> None:
    _core.set_pdeathsig()


def exit_on_signal(*_args) -> None:
    _core.exit_on_signal()


def free_port() -> int:
    return _core.free_port()


def http_json(host: str, port: int, method: str, path: str, body: dict | None, key: str,
              timeout: float) -> tuple[int, dict]:
    return _core.http_json(host, port, method, path, body, key, timeout)


def http_chat_stream(host: str, port: int, body: dict, key: str, timeout: float,
                     on_delta, cancel=None) -> tuple[int, str]:
    """POST a streaming completion, forwarding content deltas. Returns (status, accumulated text).

    `timeout` is an overall deadline. 499 = cancelled, 408 = timed out.
    """
    req_body = {**body, "stream": True}
    deadline = time.monotonic() + timeout
    with _lazy("contextlib").closing(_http().HTTPConnection(host, port, timeout=timeout)) as conn:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if key:
            headers["Authorization"] = "Bearer " + key
        conn.request("POST", "/v1/chat/completions", _json().dumps(req_body), headers)
        r = conn.getresponse()
        if r.status != 200:
            r.read(64 * 1024)
            return r.status, ""
        ctype = (r.getheader("Content-Type") or "").lower()
        if "text/event-stream" not in ctype:
            data = r.read(256 * 1024)
            try:
                obj = _json().loads(data or b"{}")
            except ValueError:
                obj = {}
            text = parse_reply(obj)
            if text and on_delta is not None:
                on_delta(text)
            return r.status, text
        if conn.sock is not None:
            conn.sock.settimeout(1.0)
        parts: list[str] = []
        total = 0
        while total < 512 * 1024:
            if cancel is not None and cancel.is_set():
                return 499, "".join(parts)
            if time.monotonic() > deadline:
                return 408, "".join(parts)
            try:
                raw = r.readline(65536)
            except _lazy("socket").timeout:
                continue
            if not raw:
                break
            total += len(raw)
            kind, obj = parse_sse_line(raw.decode("utf-8", errors="replace"))
            if kind == "done":
                break
            if kind == "data" and obj is not None:
                delta = sse_content(obj)
                if delta:
                    parts.append(delta)
                    if on_delta is not None:
                        on_delta(delta)
        return 200, "".join(parts)


class Daemon:
    def __init__(self) -> None:
        self.proc: _subprocess().Popen | None = None
        self.model = ""
        self.port = 0
        self.key = ""
        self._verified = False
        self.last = time.monotonic()
        self._stop = False
        self._cancel = _lazy("threading").Event()
        self._gen_lock = _lazy("threading").Lock()
        self._jobs: _lazy("queue").Queue = _lazy("queue").Queue()
        self.idle = load_config()["idleSec"]
        if os.environ.get("MACSHELL_WRITING_IDLE"):
            self.idle = float(os.environ["MACSHELL_WRITING_IDLE"])
        _lazy("threading").Thread(target=self._gen_worker, daemon=True).start()

    def stop_llama(self) -> None:
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, _lazy("signal").SIGTERM)
            except OSError:
                p.terminate()
            try:
                p.wait(10)
            except _subprocess().TimeoutExpired:
                try:
                    os.killpg(p.pid, _lazy("signal").SIGKILL)
                except OSError:
                    p.kill()
                try:
                    p.wait(5)
                except _subprocess().TimeoutExpired:
                    pass
        self.model = ""
        self._verified = False

    def ensure_llama(self, model: str) -> str:
        if self.proc and self.proc.poll() is None and self.model == model:
            if getattr(self, "_verified", False):
                return ""
            try:
                status, _ = http_json("127.0.0.1", self.port, "GET", "/health", None, self.key, 0.5)
                if status == 200:
                    self._verified = True
                    return ""
            except (OSError, _http().HTTPException):
                pass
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
                self.proc = _subprocess().Popen(cmd, stdin=_subprocess().DEVNULL, stdout=lf, stderr=_subprocess().STDOUT,
                                             start_new_session=True, preexec_fn=set_pdeathsig)
        except OSError as e:
            return f"could not start llama-server: {e.strerror}"
        self.model = model
        end = time.monotonic() + START_TIMEOUT
        while time.monotonic() < end:
            if self._cancel.is_set():
                self.stop_llama()
                return "cancelled"
            if self.proc.poll() is not None:
                self.proc = None
                self.model = ""
                return "llama-server exited (see ~/.cache/macshell/writing-tools-llama.log)"
            try:
                status, _ = http_json("127.0.0.1", self.port, "GET", "/health", None, self.key, 0.5)
                if status == 200:
                    self._verified = True
                    return ""
            except (OSError, _http().HTTPException):
                pass
            time.sleep(HEALTH_POLL_SEC)
        self.stop_llama()
        return "the model did not start in time"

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
            return None, (endpoint[0], endpoint[1], "")
        model = resolve_model(cfg["model"])
        if not model.endswith(".gguf") or not os.path.isfile(model):
            return {"ok": False, "error": "no-model", "text": "",
                    "message": "Kein Modell gefunden. Lege " + DEFAULT_MODEL_REL + " unter ~/models ab oder wähle "
                               "in den Einstellungen ein GGUF."}, None
        err = self.ensure_llama(model)
        if err:
            return {"ok": False, "error": "server", "text": "", "message": "Modell konnte nicht starten: " + err}, None
        return None, ("127.0.0.1", self.port, self.key)

    def rewrite(self, mode: str, text: str, instruction: str, on_delta=None, cancel=None) -> dict:
        try:
            messages = build_messages(mode, text, instruction)
        except RewriteError as e:
            return {"ok": False, "error": "input", "text": "", "message": str(e)}
        err_reply, backend = self.backend()
        if err_reply or not backend:
            return err_reply or {"ok": False, "error": "server", "text": ""}
        host, port, key = backend
        try:
            status, raw = http_chat_stream(host, port, build_chat_body(messages, True), key,
                                            REWRITE_TIMEOUT, on_delta, cancel)
        except (OSError, _http().HTTPException) as e:
            self.stop_llama()
            return {"ok": False, "error": "server", "text": "", "message": "Verbindung zum Modell fehlgeschlagen: "
                    + str(getattr(e, "strerror", e))}
        if status == 499:
            return {"ok": False, "error": "cancelled", "text": ""}
        if status == 408:
            return {"ok": False, "error": "timeout", "text": "", "message": "Das Modell hat zu lange gebraucht."}
        if status != 200:
            return {"ok": False, "error": "server", "text": "", "message": f"Modell antwortete mit HTTP {status}."}
        result = clean_output(raw)
        if not result:
            return {"ok": False, "error": "empty", "text": "", "message": "Das Modell hat keinen Text geliefert."}
        return {"ok": True, "text": result, "mode": mode, "model": self.model or "endpoint"}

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
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        srv = _lazy("socket").socket(_lazy("socket").AF_UNIX, _lazy("socket").SOCK_STREAM)
        old = os.umask(0o177)
        try:
            srv.bind(str(path))
        finally:
            os.umask(old)
        srv.listen(4)
        srv.settimeout(0.5)
        _lazy("signal").signal(_lazy("signal").SIGTERM, exit_on_signal)
        try:
            while not self._stop:
                if not self._gen_lock.locked() and time.monotonic() - self.last >= self.idle:
                    break
                try:
                    conn, _ = srv.accept()
                except _lazy("socket").timeout:
                    if self.proc and self.proc.poll() is not None:
                        self.proc, self.model, self._verified = None, "", False
                    continue
                _lazy("threading").Thread(target=self._serve_conn, args=(conn,), daemon=True).start()
        finally:
            self.stop_llama()
            srv.close()
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            try:
                (rd / "macshell-writing-tools.key").unlink()
            except FileNotFoundError:
                pass
        return 0

    def _gen_worker(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            conn, req = job
            try:
                self._run_generation(conn, req)
            except Exception:
                pass
            finally:
                self.last = time.monotonic()
                try:
                    conn.close()
                except OSError:
                    pass

    def _send(self, conn: _lazy("socket").socket, reply: dict) -> None:
        try:
            conn.settimeout(5)
            conn.sendall(_json().dumps(reply, separators=(",", ":")).encode() + b"\n")
        except OSError:
            pass

    def _run_generation(self, conn: _lazy("socket").socket, req: dict) -> None:
        with self._gen_lock:
            if self._stop:
                self._send(conn, {"type": "done", "ok": False, "error": "cancelled", "text": ""})
                return
            self._cancel.clear()        # a new request cancels the previous one; this one starts clean
            mode = req.get("mode") if isinstance(req.get("mode"), str) else "concise"
            text = clean_text(req.get("text"), MAX_TEXT)
            instruction = clean_text(req.get("instruction"), MAX_INSTRUCTION)
            if req.get("stream"):
                def emit_delta(delta: str) -> None:
                    if self._cancel.is_set():
                        return
                    try:
                        conn.settimeout(5)
                        conn.sendall(_json().dumps({"type": "delta", "delta": delta},
                                                separators=(",", ":")).encode() + b"\n")
                    except OSError:
                        self._cancel.set()
                reply = self.rewrite(mode, text, instruction, on_delta=emit_delta, cancel=self._cancel)
                reply = {"type": "done", **reply}
            else:
                reply = self.rewrite(mode, text, instruction)
        self._send(conn, reply)

    def _serve_conn(self, conn: _lazy("socket").socket) -> None:
        try:
            close_conn = self.handle(conn)
        except OSError:
            close_conn = True
        if close_conn:
            try:
                conn.close()
            except OSError:
                pass

    def handle(self, conn: _lazy("socket").socket) -> bool:
        conn.settimeout(5)
        try:
            uid = _lazy("struct").unpack("3i", conn.getsockopt(_lazy("socket").SOL_SOCKET, _lazy("socket").SO_PEERCRED, 12))[1]
            if uid != os.getuid():
                return True
            buf = b""
            while b"\n" not in buf and len(buf) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
            req = _json().loads(buf.split(b"\n", 1)[0] or b"{}")
        except (OSError, ValueError, _lazy("struct").error):
            return True
        op = req.get("op") if isinstance(req, dict) else None
        if op == "stop":
            self._cancel.set()
            with self._gen_lock:
                self.stop_llama()
            self._stop = True
            reply, keep = {"ok": True}, True
        elif op == "cancel":
            self._cancel.set()
            reply, keep = {"ok": True}, True
        elif op == "status":
            reply, keep = {"ok": True, "llama": bool(self.proc and self.proc.poll() is None),
                           "model": self.model}, True
        elif op == "rewrite" and isinstance(req.get("text"), str) and req["text"].strip():
            self._cancel.set()      # a new mode click cancels the running generation before this one is queued
            self._jobs.put((conn, req))
            return False
        else:
            reply, keep = {"ok": False, "error": "bad request"}, True
        self._send(conn, reply)
        return keep


# ── client ───────────────────────────────────────────────────────────────────

_DAEMON_PROCS: list[_subprocess().Popen] = []


def _reap_daemons() -> None:
    for proc in list(_DAEMON_PROCS):
        if proc.poll() is not None:
            _DAEMON_PROCS.remove(proc)


def _spawn_daemon() -> None:
    _reap_daemons()
    proc = _subprocess().Popen([sys.executable, "-S", "-B", "-I", os.path.abspath(__file__), "serve"], stdin=_subprocess().DEVNULL,
                            stdout=_subprocess().DEVNULL, stderr=_subprocess().DEVNULL, start_new_session=True)
    _DAEMON_PROCS.append(proc)


def request(req: dict, timeout: float) -> dict | None:
    with _lazy("contextlib").closing(_lazy("socket").socket(_lazy("socket").AF_UNIX, _lazy("socket").SOCK_STREAM)) as s:
        s.settimeout(timeout)
        s.connect(str(sock_path()))
        s.sendall(_json().dumps(req, separators=(",", ":")).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    return _json().loads(buf.split(b"\n", 1)[0] or b"null")


def request_stream(req: dict, timeout: float, on_event) -> dict | None:
    with _lazy("contextlib").closing(_lazy("socket").socket(_lazy("socket").AF_UNIX, _lazy("socket").SOCK_STREAM)) as s:
        s.settimeout(timeout)
        s.connect(str(sock_path()))
        s.sendall(_json().dumps(req, separators=(",", ":")).encode() + b"\n")
        buf = b""
        last = None
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line:
                    continue
                obj = _json().loads(line)
                last = obj
                if on_event is not None:
                    on_event(obj)
                if isinstance(obj, dict) and obj.get("type") == "done":
                    return obj
        if buf.strip():
            obj = _json().loads(buf)
            last = obj
            if on_event is not None:
                on_event(obj)
    return last


def _with_daemon(call_fn):
    try:
        return call_fn()
    except (ConnectionRefusedError, FileNotFoundError):
        pass
    _spawn_daemon()
    end = time.monotonic() + 3.0
    while time.monotonic() < end:
        try:
            return call_fn()
        except (ConnectionRefusedError, FileNotFoundError):
            time.sleep(0.02)
    raise ConnectionRefusedError("daemon did not start")


def rewrite(mode: str, text: str, instruction: str = "") -> dict:
    text = clean_text(text, MAX_TEXT)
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


def _write_ndjson(obj: dict) -> None:
    sys.stdout.write(_json().dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def client_loop() -> int:
    """Persistent stdin/stdout NDJSON client for WritingTools.qml (streaming, no per-request spawn)."""
    _write_ndjson({"type": "ready"})
    timeout = START_TIMEOUT + REWRITE_TIMEOUT + 10
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = _json().loads(line)
        except ValueError:
            continue
        if not isinstance(req, dict):
            continue
        op = req.get("op")
        req_id = req.get("id", 0)
        if op == "selection":
            _write_ndjson({"type": "selection", "id": req_id, **read_selection()})
        elif op == "cancel":
            try:
                request({"op": "cancel"}, 5)
            except (OSError, ValueError):
                pass
            _write_ndjson({"type": "cancel", "id": req_id, "ok": True})
        elif op == "stop":
            try:
                request({"op": "stop"}, 15)
            except (OSError, ValueError):
                pass
            _write_ndjson({"type": "stop", "id": req_id, "ok": True})
        elif op == "rewrite":
            mode = req.get("mode") if isinstance(req.get("mode"), str) else "concise"
            text = clean_text(req.get("text"), MAX_TEXT)
            instruction = clean_text(req.get("instruction"), MAX_INSTRUCTION)
            try:
                build_messages(mode, text, instruction)
            except RewriteError as e:
                _write_ndjson({"type": "done", "id": req_id, "ok": False, "error": "input", "text": "",
                               "message": str(e)})
                continue
            if not load_config()["enabled"]:
                _write_ndjson({"type": "done", "id": req_id, "ok": False, "error": "disabled", "text": "",
                               "message": "Writing Tools sind ausgeschaltet."})
                continue
            stream = bool(req.get("stream", True))
            done_sent = False
            try:
                if stream:
                    def forward(ev: dict) -> None:
                        nonlocal done_sent
                        if isinstance(ev, dict):
                            if ev.get("type") == "done":
                                done_sent = True
                            _write_ndjson({"id": req_id, **ev})
                    res = _with_daemon(lambda: request_stream(
                        {"op": "rewrite", "mode": mode, "text": text, "instruction": instruction, "stream": True},
                        timeout, forward))
                    if not done_sent:
                        if isinstance(res, dict):
                            _write_ndjson({"type": "done", "id": req_id, **res})
                        else:
                            _write_ndjson({"type": "done", "id": req_id, "ok": False, "error": "request", "text": ""})
                else:
                    res = _with_daemon(lambda: request(
                        {"op": "rewrite", "mode": mode, "text": text, "instruction": instruction}, timeout))
                    if isinstance(res, dict):
                        _write_ndjson({"type": "done", "id": req_id, **res})
                    else:
                        _write_ndjson({"type": "done", "id": req_id, "ok": False, "error": "request", "text": ""})
            except (OSError, ValueError):
                if not done_sent:
                    _write_ndjson({"type": "done", "id": req_id, "ok": False, "error": "request", "text": "",
                                   "message": "Writing Tools haben nicht geantwortet."})
    return 0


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
    sys.stdout.write(_json().dumps(out, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
