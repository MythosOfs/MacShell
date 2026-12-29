#!/usr/bin/env python3
"""Notification AI for MacShell: summaries, Reduce Interruptions and smart replies.

  notif-ai.py client            persistent stdin/stdout NDJSON client for the shell (0 idle CPU)
  notif-ai.py request           one JSON request on stdin, one JSON answer on stdout (tests / debugging)
  notif-ai.py serve | stop | status
  notif-ai.py config            the notification-AI settings plus the small GGUF models found
  notif-ai.py config-set KEY V

The model runs in a small llama-server on 127.0.0.1, CPU-only (-ngl 0 => 0 MB VRAM) and is stopped again after
notifAiIdleSec without a request; nothing runs while the feature is off. A missing model is not an error: every
op returns ok=false with a reason and the shell falls back to a quiet, non-AI behaviour.

Settings live in the same file as Shell AI (~/.config/macbar/spotlight-content.json); this module only adds the
`notifAi*` keys, read and written through the shared locked config helpers.
"""

from __future__ import annotations

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
_UTIL = __import__("importlib.util", fromlist=["*"])
_spec = _UTIL.spec_from_file_location("macshell_ai_core", os.path.join(HERE, "ai_core.py"))
if _spec is None or _spec.loader is None:
    raise RuntimeError("ai_core.py not found next to notif-ai.py")
_core = _UTIL.module_from_spec(_spec)
_old_dwb = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    _spec.loader.exec_module(_core)
finally:
    sys.dont_write_bytecode = _old_dwb

AI_RUNTIME = _core.load_runtime(HERE, "notif-ai.py")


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

START_TIMEOUT = 90.0
ASK_TIMEOUT = 60.0
# every in-process wait for a model/triage answer is bounded. A crashed worker or a shutdown race
# must wake the connection thread with an error instead of hanging it for the life of the daemon.
WAIT_TIMEOUT = START_TIMEOUT + ASK_TIMEOUT + 10.0
HEALTH_POLL_SEC = 0.02
LEASE_CACHE_TTL = _core.LEASE_CACHE_TTL
SOCK_NAME = "macshell-notif-ai.sock"
LOCK_NAME = "macshell-notif-ai.lock"
KEY_NAME = "macshell-notif-ai.key"
MAX_REQUEST_BYTES = 256 * 1024     # one NDJSON request line; the clients send a few KiB, 300 KiB is abuse
MAX_QUEUED_JOBS = 32
MAX_MODEL_RESPONSE_BYTES = 256 * 1024   # one chat reply from llama-server; past it the answer is unreadable

DISABLED = {"ok": False, "error": "disabled"}
_LAZY = {}


def _lazy(name):
    mod = _LAZY.get(name)
    if mod is None:
        mod = _core.lazy(name)
        _LAZY[name] = mod
    return mod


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
    """use the lease's id_slot when provided (0 for -np 1, 2 for -np 3); None (omit id_slot) for a
    legacy 3-tuple lease. Never hardcode slot 2: a single-slot llama-server rejects or defers unknown slots."""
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
        return core.lease_shared_text_with_slot(model, role="notif")
    return core.lease_shared_text(model)


# ── settings ─────────────────────────────────────────────────────────────────

_CFG_CACHE = {"key": None, "cfg": None}


def config() -> dict:
    """Stat-cached shell config: unchanged mtime/size/inode never re-opens or re-parses the JSON file."""
    path = _core.shell_config_path()
    try:
        st = os.stat(path)
        key = (path, st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    if key is not None and _CFG_CACHE.get("key") == key and _CFG_CACHE.get("cfg") is not None:
        cfg = _CFG_CACHE["cfg"]
        return {**cfg, "contentDirs": list(cfg.get("contentDirs", []))}
    cfg = _core.load_shell_config()
    if key is not None:
        _CFG_CACHE["key"] = key
        _CFG_CACHE["cfg"] = cfg
    return {**cfg, "contentDirs": list(cfg.get("contentDirs", []))}


def enabled(cfg: dict | None = None) -> bool:
    return bool((cfg or config())["notifAiEnabled"])


def _recommended_model() -> str:
    """The Stage-2 text winner next to the other local models, or '' when the user does not have it."""
    rel = AI_RUNTIME.DEFAULT_MODELS["text"]
    p = os.path.join(_core.model_root(), rel)
    return p if os.path.isfile(p) and p.lower().endswith(".gguf") else ""


def resolve_model(cfg: dict | None = None, models: list[dict] | None = None) -> str:
    """notifAiModel, else the Stage-2 text winner when present, else the fastest pick (LFM2), else the smallest."""
    cfg = cfg or config()
    raw = (cfg.get("notifAiModel") or os.environ.get("MACSHELL_NOTIF_AI_MODEL") or "").strip()
    if raw:
        p = os.path.expanduser(raw)
        if not os.path.isabs(p):
            p = os.path.join(os.environ.get("HOME") or os.path.expanduser("~"), p)
        return p if os.path.isfile(p) and p.lower().endswith(".gguf") else ""
    if models is None:
        recommended = _recommended_model()
        if recommended:
            return recommended
        items = _core.find_models(AI_RUNTIME)
    else:
        items = models
    for m in items:
        if "lfm2" in str(m.get("name", "")).lower():
            return str(m["path"])
    return str(items[0]["path"]) if items else ""


# ── parsers (pure, unit-tested) ──────────────────────────────────────────────

def _clean_inline(s: str) -> str:
    re = _lazy("re")
    s = str(s or "").replace("\r", " ").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    s = s.strip("\"'“”„‘’`")
    return s


def parse_summary(text: str, limit: int = 120) -> str:
    """First useful line, stripped of bullets, labels and wrapping quotes; '' when the model gave nothing."""
    re = _lazy("re")
    bullet = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)")
    for raw in str(text or "").splitlines():
        line = bullet.sub("", raw)
        line = re.sub(r"^\s*(?:summary|zusammenfassung|tl;?dr)\s*[:：-]\s*", "", line, flags=re.IGNORECASE)
        line = _clean_inline(line)
        if line:
            return line[:limit].rstrip()
    return ""


def parse_triage(text: str) -> str:
    """One of urgent / normal / low. Defaults to normal on anything unclear (never escalate by accident)."""
    re = _lazy("re")
    low = str(text or "").strip().lower()
    head = re.sub(r"[^a-zäöüß\s]", " ", low)[:48]
    if re.search(r"\b(?:not|non|nicht|kein|keine)\s+(?:so\s+)?(?:urgent|critical|dringend|wichtig|kritisch|asap|sofort)\b", head):
        return "normal"
    if re.search(r"\b(?:urgent|critical|time[- ]sensitive|dringend|wichtig|asap|sofort)\b", head):
        return "urgent"
    if re.search(r"\b(?:low|spam|werbung|newsletter|promo|unwichtig|informational)\b", head):
        return "low"
    return "normal"


def parse_replies(text: str, max_n: int = 3, limit: int = 80) -> list[str]:
    """2–3 short lines, numbering/bullets/quotes removed, duplicates dropped."""
    re = _lazy("re")
    bullet = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)")
    out: list[str] = []
    seen = set()
    for raw in str(text or "").splitlines():
        line = bullet.sub("", raw)
        line = re.sub(r"^\s*(?:reply|antwort)\s*\d*\s*[:：-]\s*", "", line, flags=re.IGNORECASE)
        line = _clean_inline(line)
        if not line or (len(line) == 1 and line.isascii()):
            continue
        low = line.lower()
        if low in ("replies", "antworten", "here are some replies:", "sure"):
            continue
        if low in seen:
            continue
        seen.add(low)
        out.append(line[:limit].rstrip())
        if len(out) >= max_n:
            break
    return out


# ── prompts ──────────────────────────────────────────────────────────────────

# one compact, static system prompt for triage / summary / replies (and triage_batch), so every
# notification feature shares the same KV-cache prefix. The task (with language hint) closes the user turn.
COMMON_SYSTEM = (
    "You handle desktop notifications for a menu bar. Follow the task at the end of the user message. "
    "Answer only in the requested format: no explanations, no quotes, no markdown. "
    "Be concrete and neutral and never invent facts."
)
NOTIF_SYSTEM = COMMON_SYSTEM
TRIAGE_BATCH_WINDOW = 0.15
MAX_TRIAGE_BATCH = 8
TRIAGE_FIFO_BARRIER_MAX = 0.5


def _lang_name(lang: str) -> str:
    return {"de": "German", "en": "English"}.get(str(lang or "").lower(), "")


def summary_messages(app: str, items: list[dict], lang: str = "") -> list[dict]:
    lines = []
    for it in items[:12]:
        s = _clean_inline(it.get("summary", ""))[:120]
        b = _clean_inline(it.get("body", ""))[:200]
        lines.append((s + (": " if s and b else "") + b).strip())
    joined = "\n".join(f"- {l}" for l in lines if l)
    lang_hint = f" Write the line in {_lang_name(lang)}." if _lang_name(lang) else " Match the language of the notifications."
    task = ("Aufgabe (summary): Summarize the notifications from one app in a single short line for a menu bar. "
            "At most 12 words, no quotes, no app name prefix." + lang_hint)
    user = f"App: {_clean_inline(app)[:80]}\nNotifications:\n{joined}\n\n{task}"
    return [{"role": "system", "content": COMMON_SYSTEM}, {"role": "user", "content": user}]


def triage_messages(app: str, summary: str, body: str) -> list[dict]:
    task = ("Aufgabe (triage): Decide whether this notification interrupts the user now. "
            "Answer with exactly one word: urgent, normal or low. "
            "urgent = time-sensitive, from a person needing an answer, security, money, health, deadlines. "
            "normal = ordinary messages. low = marketing, newsletters, routine updates.")
    user = (f"App: {_clean_inline(app)[:80]}\nTitle: {_clean_inline(summary)[:160]}\n"
            f"Body: {_clean_inline(body)[:300]}\n\n{task}")
    return [{"role": "system", "content": COMMON_SYSTEM}, {"role": "user", "content": user}]


def triage_batch_messages(items: list[dict]) -> list[dict]:
    lines = []
    for i, it in enumerate(items[:MAX_TRIAGE_BATCH], 1):
        lines.append(f"{i}. App: {_clean_inline(it.get('app', ''))[:80]} | "
                     f"Title: {_clean_inline(it.get('summary', ''))[:160]} | "
                     f"Body: {_clean_inline(it.get('body', ''))[:300]}")
    task = (f"Aufgabe (triage_batch): Triage each of these {len(lines)} notifications. "
            f"Answer with exactly {len(lines)} lines, one per number, each '<number>=urgent|normal|low'. "
            "urgent = time-sensitive, from a person needing an answer, security, money, health, deadlines. "
            "normal = ordinary messages. low = marketing, newsletters, routine updates.")
    user = "Notifications:\n" + "\n".join(lines) + "\n\n" + task
    return [{"role": "system", "content": COMMON_SYSTEM}, {"role": "user", "content": user}]


def replies_messages(app: str, summary: str, body: str, lang: str = "") -> list[dict]:
    lang_hint = f" Write the replies in {_lang_name(lang)}." if _lang_name(lang) else " Match the language of the message."
    task = ("Aufgabe (replies): Draft two or three short possible replies to this chat notification, one per line, "
            "each at most 8 words, natural and casual. No numbering, no quotes, no explanations." + lang_hint)
    user = (f"App: {_clean_inline(app)[:80]}\nMessage: {_clean_inline(summary)[:160]}\n"
            f"{_clean_inline(body)[:300]}\n\n{task}")
    return [{"role": "system", "content": COMMON_SYSTEM}, {"role": "user", "content": user}]


def parse_triage_batch(text: str, count: int) -> list[str]:
    """Exactly one deterministic urgent|normal|low per notification, defaulting to normal for anything unclear."""
    re = _lazy("re")
    levels = ["normal"] * max(0, count)
    seen = set()
    plain: list[str] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^(\d+)\s*[.):=\-|]\s*(.*)$", line)
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(levels) and idx not in seen:
                levels[idx] = parse_triage(m.group(2))
                seen.add(idx)
            continue
        plain.append(line)
    rest = iter(plain)
    for idx in range(len(levels)):
        if idx not in seen:
            try:
                levels[idx] = parse_triage(next(rest))
            except StopIteration:
                break
    return levels


# ── llama-server (CPU-only) ──────────────────────────────────────────────────

def build_cmd(model: str, port: int, keyfile) -> list[str]:
    return [
        *_core.cpu_llama_prefix(), "-m", model, "--host", "127.0.0.1", "--port", str(port),
        "-np", "1", "--no-warmup", "-ngl", "0", *AI_RUNTIME.text_server_flags(cpu_only=True), "--jinja",
        "--no-webui", "--alias", "macshell-notif-ai", "--api-key-file", str(keyfile),
    ]


class NotifDaemon:
    def __init__(self) -> None:
        self.proc = None
        self.model = ""
        self.port = 0
        self.key = ""
        self._verified = False
        self._proc_lock = _lazy("threading").RLock()
        self.last = time.monotonic()
        self._stop = False
        self._stopping = False      # set in serve()'s cleanup: no new llama-server may start after stop_llama()
        self._lease_cache_obj = _core.SharedLeaseCache()
        self._model_jobs = None     # queue of the model thread while serve() runs
        self._llama_down = None     # set by serve()'s cleanup after stop_llama(): the model thread waits for it to exit
        self._model_busy = False    # the model thread is running a job: a speculative prewarm must not queue behind it
        self._wake_r = self._wake_w = -1
        self._wake_lock = _lazy("threading").RLock()
        self._conns: set = set()
        self._conns_lock = _lazy("threading").RLock()
        self._accept_seq = 0        # strictly monotone order assigned in the single-thread accept() loop
        self._triage_cv = None      # burst collector (150 ms window) while serve() runs
        self._triage_pending: list = []
        self._inflight_seqs: set = set()   # accept_seq values whose connection thread has not enqueued/finished yet
        self._triage_fallback_seq = 0      # monotone ordering for handle() calls without an accept_seq
        self._triage_stop = False
        self.wait_timeout = WAIT_TIMEOUT # overridable so unit tests can force the timeout path fast
        cfg = config()
        self.idle = float(os.environ.get("MACSHELL_NOTIF_AI_IDLE") or cfg["notifAiIdleSec"])

    def _proc_guard(self):
        lock = getattr(self, "_proc_lock", None)
        if lock is None:
            lock = _lazy("threading").RLock()
            self._proc_lock = lock
        return lock

    def stop_llama(self) -> None:
        with self._proc_guard():
            p, self.proc = self.proc, None
            self.model = ""
            self._verified = False
            self._warm_key = None
        # The keep-alive connection went to the server we are about to kill: drop it instead of reusing a dead socket.
        self._drop_model_conn()
        _core.terminate_group(p)

    def prewarm(self, model: str) -> str:
        """Speculative start: also fires the background warm-up. Live requests call ensure_llama() without it."""
        return self.ensure_llama(model, prewarm=True)

    def ensure_llama(self, model: str, prewarm: bool = False) -> str:
        if self._stopping:              # a queued model job must not start a llama-server after stop_llama()
            return "stopping"
        with self._proc_guard():
            if self._stopping:          # cleanup began while we waited for the guard: never spawn now
                return "stopping"
            if self.proc and self.proc.poll() is None and self.model == model:
                if getattr(self, "_verified", False):
                    if prewarm:
                        self._warm_up()
                    return ""
                if _core.port_owned_by_process_group(self.port, self.proc.pid, host="127.0.0.1"):
                    try:
                        status, _ = _core.http_json("127.0.0.1", self.port, "GET", "/health", None, self.key, 0.5)
                        if status == 200:
                            self._verified = True
                            if prewarm:
                                self._warm_up()
                            return ""
                    except Exception:
                        pass
                self.stop_llama()
            self.stop_llama()
            self.port, self.key = _core.free_port(), _lazy("secrets").token_hex(16)
            rd = _core.ensure_runtime_dir()
            keyfile = os.path.join(rd, KEY_NAME)
            fd = _core.open_secure_file(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(self.key + "\n")
            cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.environ.get("HOME") or os.path.expanduser("~"), ".cache")
            log = os.path.join(cache, "macshell", "notif-ai-llama.log")
            os.makedirs(os.path.dirname(log), exist_ok=True)
            subprocess = _lazy("subprocess")
            try:
                log_fd = _core.open_secure_file(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(log_fd, "wb") as lf:
                    self.proc = subprocess.Popen(build_cmd(model, self.port, keyfile), stdin=subprocess.DEVNULL,
                                                 stdout=lf, stderr=subprocess.STDOUT, start_new_session=True,
                                                 preexec_fn=_core.set_pdeathsig)
            except OSError as e:
                return f"could not start llama-server: {e.strerror}"
            self.model = model
            delay = HEALTH_POLL_SEC
            end = time.monotonic() + START_TIMEOUT
            while time.monotonic() < end:
                if self._stopping:
                    # serve()'s cleanup waits for this guard: stop the fresh server and let it through at once.
                    self.stop_llama()
                    return "stopping"
                if self.proc.poll() is not None:
                    self.proc = None
                    self.model = ""
                    return "llama-server exited (see ~/.cache/macshell/notif-ai-llama.log)"
                if _port_accepts(self.port):
                    if not _core.port_owned_by_process_group(self.port, self.proc.pid, host="127.0.0.1"):
                        self.stop_llama()
                        return "the local model port was taken by another process"
                    try:
                        status, _ = _core.http_json("127.0.0.1", self.port, "GET", "/health", None, self.key, 0.5)
                        if status == 200:
                            self._verified = True
                            if prewarm:
                                self._warm_up()
                            return ""
                    except Exception:
                        pass
                time.sleep(delay)
                delay = _core.health_backoff_next(delay)
            self.stop_llama()
            return "the model did not start in time"

    def _warm_up(self) -> None:
        """One 1-token completion in the background so the first real request does not pay prefill/graph setup."""
        body = {"model": "macshell-notif-ai", "temperature": 0.0, "max_tokens": 1, "cache_prompt": True,
                "stream": False, "messages": [{"role": "system", "content": COMMON_SYSTEM},
                                              {"role": "user", "content": "."}],
                "chat_template_kwargs": {"enable_thinking": False}}
        _core.start_llama_warmup(self, self._proc_guard(), body, thread_name="notif-ai-warmup")

    def _chat(self, messages: list[dict], max_tokens: int):
        cfg = config()
        if not cfg["notifAiEnabled"]:
            return DISABLED
        model = resolve_model(cfg)
        if not model:
            return {"ok": False, "error": "no-model"}
        body = {"model": "macshell-notif-ai", "temperature": 0.0, "max_tokens": max_tokens, "cache_prompt": True,
                "messages": messages, "chat_template_kwargs": {"enable_thinking": False}}
        out = self._on_model_thread(lambda: self._complete(model, body))
        if isinstance(out, dict):
            return out
        status, data = out
        if status != 200:
            return {"ok": False, "error": "request", "detail": f"HTTP {status}"}
        if isinstance(data, dict) and data.get("ok") is False and data.get("error"):
            return {"ok": False, "error": str(data["error"])}
        try:
            msg = data["choices"][0]["message"]
            content = msg.get("content") if isinstance(msg, dict) else ""
        except (KeyError, IndexError, TypeError):
            content = ""
        return str(content or "")

    def _drop_model_conn(self) -> None:
        """Close and forget the keep-alive connection (stop, target change, error, truncated or oversized body)."""
        conn, self._keep_conn, self._keep_target = getattr(self, "_keep_conn", None), None, None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def _post_model(self, host: str, port: int, key: str, body: dict):
        """POST /v1/chat/completions on a reused keep-alive connection to the current model target.

        Five consecutive triage requests cost one TCP(+HTTP) handshake instead of five. llama.cpp (cpp-httplib)
        silently closes an idle keep-alive connection after ~5 s or ~5 requests, without a `Connection: close`
        header, so a request on a reused connection can fail with RemoteDisconnected/ConnectionResetError. Such a
        failure is retried exactly once on a fresh connection instead of failing the triage and killing the model.
        The connection is dropped whenever it cannot carry another request: the server asked to close, the body
        exceeded the read cap (unread bytes would poison the next response), the target changed, or the retry failed.
        """
        http = _lazy("http.client")
        json = _lazy("json")
        target = (host, int(port), key)
        conn = getattr(self, "_keep_conn", None)
        if conn is not None and getattr(self, "_keep_target", None) != target:
            self._drop_model_conn()
            conn = None
        # Only a connection that already carried a response can be stale; a brand-new one gets no retry.
        reused = conn is not None and conn.sock is not None
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        payload = json.dumps(body, allow_nan=False)
        last_error = None
        for attempt in range(2 if reused else 1):
            if conn is None:
                conn = http.HTTPConnection(host, int(port), timeout=ASK_TIMEOUT)
                self._keep_conn, self._keep_target = conn, target
            try:
                # `request()` connects lazily, so a reused connection carries the next request without a handshake.
                conn.request("POST", "/v1/chat/completions", payload, headers)
                r = conn.getresponse()
                data = r.read(MAX_MODEL_RESPONSE_BYTES + 1)
            except (OSError, ValueError, http.HTTPException) as e:
                # ConnectionResetError / BrokenPipeError / RemoteDisconnected / BadStatusLine are all covered here.
                no_socket = conn.sock is None      # connect() failed before a single byte went out
                self._drop_model_conn()
                conn = None
                last_error = (e, no_socket)
                continue                           # at most one extra attempt, and only after a reused connection
            if r.will_close or len(data) > MAX_MODEL_RESPONSE_BYTES:
                self._drop_model_conn()
            if len(data) > MAX_MODEL_RESPONSE_BYTES:
                return 413, {"ok": False, "error": "response-too-large"}
            try:
                return r.status, json.loads(data or b"{}")
            except (ValueError, RecursionError):
                return r.status, {}
        raise last_error[0]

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

    def _cached_lease(self, core, model: str):
        return self._lease_cache_holder().get_or_fetch(
            model, lambda: _lease_shared(core, model), key_fn=self._lease_key
        )

    def _drop_lease_cache(self) -> None:
        self._lease_cache_holder().drop()

    def _complete(self, model: str, body: dict):
        core = _shared_core()
        shared = self._cached_lease(core, model)
        if shared:
            self.stop_llama()
            slot = _lease_slot(shared)
            shared_body = {**body, "id_slot": slot} if slot is not None else dict(body)
            if isinstance(shared, dict):
                host, port, key = shared.get("host", "127.0.0.1"), shared["port"], shared.get("key", "")
            else:
                host, port, key = shared[0], shared[1], shared[2]
            status, data, failure = None, {}, None
            try:
                status, data = self._post_model(host, port, key, shared_body)
                if status == 413:
                    return 200, data
            except Exception as e:                         # OSError / HTTPException: the shared server is gone
                failure = e.__class__.__name__
            # gone / 5xx / 408 falls back once, transparently, to the local CPU server; the stale
            # lease is dropped for 408/5xx too instead of being retried against the same dead slot.
            if failure is not None or status == 408 or (isinstance(status, int) and status >= 500):
                core.drop_shared_lease()
                self._drop_lease_cache()
                err = self.ensure_llama(model)
                if err:
                    return {"ok": False, "error": "server", "detail": err}
                try:
                    status, data = self._post_model("127.0.0.1", self.port, self.key, body)
                    return (200, data) if status == 413 else (status, data)
                except Exception as e:
                    self.stop_llama()
                    return {"ok": False, "error": "request", "detail": e.__class__.__name__}
            return status, data
        err = self.ensure_llama(model)
        if err:
            return {"ok": False, "error": "server", "detail": err}
        try:
            status, data = self._post_model("127.0.0.1", self.port, self.key, body)
            return (200, data) if status == 413 else (status, data)
        except Exception as e:
            self.stop_llama()
            return {"ok": False, "error": "request", "detail": e.__class__.__name__}

    def _on_model_thread(self, fn):
        """Run fn() on the daemon's model thread and return its result; inline when not serving."""
        jobs = self._model_jobs
        if jobs is None:
            return fn()
        box: list = []
        done = _lazy("threading").Event()
        try:
            jobs.put_nowait((fn, box, done))
        except _lazy("queue").Full:
            return {"ok": False, "error": "busy"}
        if not done.wait(getattr(self, "wait_timeout", WAIT_TIMEOUT)) or not box:
            return {"ok": False, "error": "timeout"}
        return box[0]

    def _model_worker(self) -> None:
        while True:
            job = self._model_jobs.get()
            if job is None:                 # shutdown sentinel: the queue must not outlive serve()
                down = self._llama_down
                if down is not None:        # llama-server's PDEATHSIG parent: exit only once stop_llama() killed it
                    down.wait()
                return
            fn, box, done = job
            self._model_busy = True
            try:
                box.append(fn())
            except Exception as e:
                box.append({"ok": False, "error": "request", "detail": e.__class__.__name__})
            finally:
                self._model_busy = False
                done.set()

    def prewarm_if_idle(self) -> None:
        """Load the model in the background for an opening panel, never behind a live request or on the GPU lease."""
        cfg = config()
        if not cfg["notifAiEnabled"] or self._stopping:
            return
        model = resolve_model(cfg)
        jobs = self._model_jobs
        if not model or jobs is None or self._model_busy or not jobs.empty():
            return

        def run() -> None:
            try:
                if not self._stopping and not self._cached_lease(_shared_core(), model):
                    self.prewarm(model)
            except Exception:
                pass
        try:
            jobs.put_nowait((run, [], _lazy("threading").Event()))
        except _lazy("queue").Full:
            pass

    def _triage_one(self, app: str, summary: str, body: str) -> dict:
        out = self._chat(triage_messages(app, summary, body), 8)
        if isinstance(out, dict):
            return out
        return {"ok": True, "level": parse_triage(out)}

    def _triage_batch_call(self, items: list[dict]):
        """Returns (levels, error). One item runs the single triage prompt; 2–8 run one batched request."""
        if len(items) == 1:
            it = items[0]
            res = self._triage_one(str(it.get("app") or ""), str(it.get("summary") or ""), str(it.get("body") or ""))
            if not res.get("ok"):
                return None, res
            return [res["level"]], None
        out = self._chat(triage_batch_messages(items), max(8, 8 * len(items) + 8))
        if isinstance(out, dict):
            return None, out
        return parse_triage_batch(out, len(items)), None

    def _inflight_add(self, accept_seq: int) -> None:
        cv = getattr(self, "_triage_cv", None)
        if cv is None or not accept_seq or accept_seq <= 0:
            return
        with cv:
            seqs = getattr(self, "_inflight_seqs", None)
            if seqs is None:
                seqs = self._inflight_seqs = set()
            seqs.add(accept_seq)
            cv.notify_all()

    def _inflight_discard(self, accept_seq: int) -> None:
        cv = getattr(self, "_triage_cv", None)
        if cv is None or not accept_seq or accept_seq <= 0:
            return
        with cv:
            seqs = getattr(self, "_inflight_seqs", None)
            if seqs is not None and accept_seq in seqs:
                seqs.discard(accept_seq)
                cv.notify_all()

    def _triage_queued(self, app: str, summary: str, body: str, accept_seq: int = 0) -> dict:
        """hand a triage request to the 150-ms burst collector (serve only).

        accept_seq comes from the single-thread accept loop; requests without one get a
        monotone fallback_seq. The seq leaves _inflight_seqs atomically when the entry enters _triage_pending.
        """
        box: list = []
        done = _lazy("threading").Event()
        cv = self._triage_cv
        seq = int(accept_seq or 0)
        with cv:
            # a stop or a dead collector must be seen under the lock, before the wait.
            if self._triage_stop:
                return {"ok": False, "error": "stopping"}
            if seq <= 0:
                self._triage_fallback_seq = int(getattr(self, "_triage_fallback_seq", 0)) + 1
                fallback = self._triage_fallback_seq
            else:
                fallback = 0
            seqs = getattr(self, "_inflight_seqs", None)
            if seqs is not None and seq in seqs:
                seqs.discard(seq)
            self._triage_pending.append(((app, summary, body), box, done, seq, fallback))
            cv.notify_all()
        if not done.wait(getattr(self, "wait_timeout", WAIT_TIMEOUT)) or not box:
            with cv:
                for entry in list(self._triage_pending):
                    if entry[2] is done:
                        self._triage_pending.remove(entry)   # drop it so a late batch cannot resurrect it
                        cv.notify_all()
                        break
            return {"ok": False, "error": "timeout"} # bounded, never an endless hang
        return box[0]

    @staticmethod
    def _triage_entry_key(entry) -> tuple:
        seq = entry[3] if len(entry) > 3 else 0
        fallback = entry[4] if len(entry) > 4 else 0
        return (int(seq or 0), int(fallback or 0))

    def _triage_batcher(self) -> None:
        cv = self._triage_cv
        batch: list = []             # the in-flight batch, so a crash mid-call can still wake its waiters
        try:
            while True:
                batch = []
                with cv:
                    while not self._triage_pending and not self._triage_stop:
                        cv.wait()
                    if self._triage_stop or not self._triage_pending:
                        return
                    deadline = time.monotonic() + TRIAGE_BATCH_WINDOW
                    barrier_deadline = None
                    while True:
                        if self._triage_stop:
                            return
                        if not self._triage_pending:
                            break
                        remaining = deadline - time.monotonic()
                        if remaining > 0 and len(self._triage_pending) < MAX_TRIAGE_BATCH:
                            cv.wait(remaining)
                            continue
                        self._triage_pending.sort(key=self._triage_entry_key)
                        boundary_idx = min(len(self._triage_pending), MAX_TRIAGE_BATCH) - 1
                        boundary_seq = self._triage_entry_key(self._triage_pending[boundary_idx])[0]
                        seqs = getattr(self, "_inflight_seqs", None) or ()
                        # FIFO barrier: never dispatch a later accept_seq while an older one is still in flight.
                        if boundary_seq > 0 and any(0 < s < boundary_seq for s in seqs):
                            now = time.monotonic()
                            if barrier_deadline is None:
                                barrier_deadline = now + TRIAGE_FIFO_BARRIER_MAX
                            wait_for = remaining if remaining > 0 else (barrier_deadline - now)
                            wait_for = min(wait_for, barrier_deadline - now)
                            if wait_for <= 0:
                                break
                            cv.wait(wait_for)
                            continue
                        break
                    if self._triage_stop:
                        return
                    if not self._triage_pending:
                        continue
                    self._triage_pending.sort(key=self._triage_entry_key)
                    batch = self._triage_pending[:MAX_TRIAGE_BATCH]
                    del self._triage_pending[:len(batch)]
                items = [{"app": entry[0][0], "summary": entry[0][1], "body": entry[0][2]} for entry in batch]
                try:
                    levels, err = self._triage_batch_call(items)
                except Exception as e:
                    levels, err = None, {"ok": False, "error": "request", "detail": e.__class__.__name__}
                if err is not None or levels is None:
                    err = err or {"ok": False, "error": "request"}
                    for entry in batch:
                        box, ev = entry[1], entry[2]
                        box.append(err)
                        ev.set()
                    continue
                for entry, level in zip(batch, levels):
                    box, ev = entry[1], entry[2]
                    box.append({"ok": True, "level": level})
                    ev.set()
                batch = []
        finally:
            # on shutdown and on an unexpected crash alike, neither a queued nor an in-flight waiter
            # may stay asleep: every event that is still unset gets an error and a set().
            with cv:
                self._triage_stop = True
                leftover, self._triage_pending[:] = self._triage_pending[:], []
            for entry in leftover + [e for e in batch if not e[2].is_set()]:
                box, ev = entry[1], entry[2]
                if not ev.is_set():
                    box.append({"ok": False, "error": "stopping"})
                    ev.set()

    def handle(self, req: dict, accept_seq: int = 0) -> dict:
        if not isinstance(req, dict):
            return {"ok": False, "error": "bad-request"}
        op = req.get("op")
        if op == "stop":
            return {"ok": True, "stopped": True}
        if op in ("status", "ping"):
            # without _proc_guard: ensure_llama() holds it for the whole model start, up to START_TIMEOUT
            running, model = self.proc is not None, self.model
            return {"ok": True, "running": running, "model": model,
                    "idleSec": self.idle, "pid": os.getpid()}
        if not config()["notifAiEnabled"]:
            return dict(DISABLED)
        if op == "prewarm":
            self.prewarm_if_idle()
            return {"ok": True}
        app = str(req.get("app") or "")[:80]
        summary = str(req.get("summary") or "")[:300]
        body = str(req.get("body") or "")[:600]
        lang = str(req.get("lang") or "")[:8]
        if op == "summary":
            items = req.get("items")
            if not isinstance(items, list) or not items:
                return {"ok": False, "error": "empty"}
            items = [it for it in items if isinstance(it, dict)][:12]
            out = self._chat(summary_messages(app, items, lang), 64)
            if isinstance(out, dict):
                return out
            text = parse_summary(out)
            return {"ok": bool(text), "text": text, "error": "" if text else "empty"}
        if op == "triage":
            if self._triage_cv is not None:
                return self._triage_queued(app, summary, body, accept_seq)
            return self._triage_one(app, summary, body)
        if op == "triage_batch":
            items = req.get("items")
            if not isinstance(items, list):
                return {"ok": False, "error": "empty"}
            items = [{"app": str(it.get("app") or "")[:80],
                      "summary": str(it.get("summary") or "")[:300],
                      "body": str(it.get("body") or "")[:600]} for it in items if isinstance(it, dict)]
            if not items:
                return {"ok": False, "error": "empty"}
            items = items[:MAX_TRIAGE_BATCH]
            levels, err = self._triage_batch_call(items)
            if err is not None or levels is None:
                return err or {"ok": False, "error": "request"}
            return {"ok": True, "levels": levels, "results": [{"level": lv} for lv in levels]}
        if op == "replies":
            out = self._chat(replies_messages(app, summary, body, lang), 96)
            if isinstance(out, dict):
                return out
            replies = parse_replies(out)
            return {"ok": bool(replies), "replies": replies}
        return {"ok": False, "error": "unknown-op"}

    def _wake(self) -> None:
        """Let the accept loop re-check its exit conditions (a connection ended, `stop` arrived)."""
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

    def _touch_activity(self) -> None:
        """Update self.last under the same lock as _wake and wake the accept loop once."""
        lock = getattr(self, "_wake_lock", None)
        if lock is None:
            lock = _lazy("threading").RLock()
            self._wake_lock = lock
        with lock:
            self.last = time.monotonic()
            fd = self._wake_w
            if fd >= 0:
                try:
                    os.write(fd, b"x")
                except (BlockingIOError, OSError):
                    pass

    def serve(self) -> int:
        rd = _core.ensure_runtime_dir()
        lock_fd = _core.open_secure_file(os.path.join(rd, LOCK_NAME), os.O_WRONLY | os.O_CREAT, 0o600)
        lock = os.fdopen(lock_fd, "w")
        try:
            _lazy("fcntl").flock(lock, _lazy("fcntl").LOCK_EX | _lazy("fcntl").LOCK_NB)
        except OSError:
            lock.close()
            return 0
        sock = os.path.join(rd, SOCK_NAME)
        _sig = _lazy("signal")
        socket_mod = _lazy("socket")
        threading = _lazy("threading")
        # llama-server gets PR_SET_PDEATHSIG, which Linux ties to the spawning *thread*: spawned from a per-connection
        # thread, the model was SIGTERMed as soon as that connection ended. All model work (spawn, health, chat) runs
        # on one thread that lives as long as the daemon; one at a time also fits llama-server's single slot (-np 1).
        # status/stop keep answering on their own connection threads.
        self._model_jobs = _lazy("queue").Queue(maxsize=MAX_QUEUED_JOBS)
        self._llama_down = threading.Event()
        threading.Thread(target=self._model_worker, daemon=True).start()
        self._wake_r, self._wake_w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        self._triage_cv = threading.Condition()
        self._triage_stop = False
        self._inflight_seqs = set()
        self._triage_fallback_seq = 0
        self._accept_seq = 0
        with self._conns_lock:
            self._conns = set()
        threading.Thread(target=self._triage_batcher, daemon=True).start()
        sem = threading.BoundedSemaphore(32)
        ctrl_sem = threading.BoundedSemaphore(16)
        workers: list = []

        struct_mod = _lazy("struct")
        json_mod = _lazy("json")

        def serve_conn(conn, accept_seq: int, overloaded: bool = False) -> None:
            try:
                with conn:
                    try:
                        # only a same-uid peer may talk to the daemon socket (SO_PEERCRED).
                        uid = struct_mod.unpack("3i", conn.getsockopt(socket_mod.SOL_SOCKET, socket_mod.SO_PEERCRED,
                                                                       12))[1]
                        if uid != os.getuid():
                            return
                        deadline = time.monotonic() + _core.request_read_deadline(5.0)
                        buf = b""
                        while b"\n" not in buf and len(buf) <= MAX_REQUEST_BYTES:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                return
                            conn.settimeout(max(0.05, remaining))
                            chunk = conn.recv(65536)
                            if not chunk:
                                break
                            buf += chunk
                        line = buf.split(b"\n", 1)[0]
                        if len(line) > MAX_REQUEST_BYTES:
                            res = {"ok": False, "error": "request too large"}
                        else:
                            req = json_mod.loads(line or b"{}")
                            op = req.get("op") if isinstance(req, dict) else None
                            if op not in ("triage", "triage_batch"):
                                self._inflight_discard(accept_seq)
                            if overloaded and op not in ("status", "ping", "stop"):
                                res = {"ok": False, "error": "busy"}
                            else:
                                res = self.handle(req, accept_seq)
                        try:
                            payload = json_mod.dumps(res, separators=(",", ":"), allow_nan=False).encode() + b"\n"
                        except (ValueError, TypeError):
                            payload = b'{"ok":false,"error":"non-finite"}\n'
                        conn.settimeout(5.0)
                        conn.sendall(payload)
                        if isinstance(res, dict) and res.get("stopped"):
                            self._stop = True                 # after the reply went out
                    except (OSError, ValueError, RecursionError, struct_mod.error):
                        pass
            finally:
                self._inflight_discard(accept_seq)
                with self._conns_lock:
                    self._conns.discard(conn)
                self._touch_activity()

        def conn_worker(conn, accept_seq: int, overloaded: bool = False) -> None:
            try:
                serve_conn(conn, accept_seq, overloaded)
            finally:
                if overloaded:
                    ctrl_sem.release()
                else:
                    sem.release()

        srv, bound_inode = _core.bind_unix_listener(sock, backlog=64)
        # Installed only now: a SIGTERM that arrives before the socket exists must not leave a half-set-up daemon.
        _sig.signal(_sig.SIGTERM, _core.exit_on_signal)
        if hasattr(_sig, "SIGINT"):
            _sig.signal(_sig.SIGINT, _core.exit_on_signal)
        srv.setblocking(False)
        stale_fd = _core.inotify_watch_dir(rd)
        try:
            # no 1-Hz accept timeout. select sleeps until a client connects, the idle time is up,
            # or _wake() reports a finished connection / stop; 0 idle wakeups.
            select = _lazy("select").select
            while not self._stop:
                if not _core.socket_matches(sock, bound_inode):
                    self._stop = True
                    break
                workers = [t for t in workers if t.is_alive()]
                with self._conns_lock:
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
                if not _core.socket_matches(sock, bound_inode):
                    self._stop = True
                    break
                if srv not in ready:
                    continue
                try:
                    conn, _ = srv.accept()
                except OSError:
                    continue
                # Strictly monotone accept order from this single-thread loop drives deterministic triage batches.
                self._accept_seq += 1
                accept_seq = self._accept_seq
                self._inflight_add(accept_seq)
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
                        self._inflight_discard(accept_seq)
                        continue
                with self._conns_lock:
                    self._conns.add(conn)
                t = threading.Thread(target=conn_worker, args=(conn, accept_seq, overloaded), daemon=True)
                workers.append(t)
                try:
                    t.start()
                except RuntimeError:
                    if acquired:
                        sem.release()
                    else:
                        ctrl_sem.release()
                    self._inflight_discard(accept_seq)
                    with self._conns_lock:
                        self._conns.discard(conn)
                    try:
                        conn.close()
                    except OSError:
                        pass
        finally:
            _core.ignore_termination_signals(sig_mod=_sig)     # a second SIGTERM must not cut the cleanup short
            if stale_fd >= 0:
                try:
                    os.close(stale_fd)
                except OSError:
                    pass
            self._stopping = True
            jobs = self._model_jobs
            if jobs is not None:
                try:
                    jobs.put_nowait(None)
                except Exception:
                    pass
            try:
                self.stop_llama()
            finally:
                if self._llama_down is not None:
                    self._llama_down.set()
            if self._triage_cv is not None:
                with self._triage_cv:
                    self._triage_stop = True
                    self._triage_cv.notify_all()
            with self._conns_lock:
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
            _core.unlink_if_same_inode(sock, bound_inode)
            try:
                os.unlink(os.path.join(rd, KEY_NAME))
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

# ── client ───────────────────────────────────────────────────────────────────

def _spawn_daemon():
    return _core.spawn_daemon([sys.executable, "-S", "-B", "-I", os.path.abspath(__file__), "serve"], _core.set_pdeathsig)


def _sock_path() -> str:
    return os.path.join(_core.ensure_runtime_dir(), SOCK_NAME)


def _request(req: dict, timeout: float) -> dict:
    return _core.request_unix(_sock_path(), req, timeout) or {}


def _with_daemon(req: dict) -> dict:
    try:
        return _core.with_daemon(lambda: _request(req, START_TIMEOUT + ASK_TIMEOUT + 10), _spawn_daemon)
    except ConnectionRefusedError:
        return {"ok": False, "error": "no-daemon"}


def _client_request(req: dict, client) -> None:
    req_id = _core.safe_req_id(req.get("id", 0))
    if req.get("op") == "stop":
        try:
            _request({"op": "stop"}, 5)         # no daemon: nothing to stop, and none is started for it
        except (OSError, ValueError):
            pass
        client.write({"type": "done", "id": req_id, "ok": True})
        return
    if req.get("op") == "prewarm":
        # on the client's own long-lived thread: PR_SET_PDEATHSIG of a spawned daemon hangs on the spawning thread
        if config()["notifAiEnabled"]:
            client.open(lambda: _core.with_daemon(lambda: _core.open_unix(_sock_path(), {"op": "prewarm"}, 5),
                                                  _spawn_daemon),
                        req_id, "prewarm", {"ok": False, "error": "request"}, 5)
        else:
            client.write({"type": "prewarm", "id": req_id, "ok": False, "error": "disabled"})
        return
    # Opened, not awaited: the client's select loop forwards the answer, so the next notification's request is
    # read and sent while this one's model call still runs.
    timeout = START_TIMEOUT + ASK_TIMEOUT + 10
    client.open(lambda: _core.with_daemon(lambda: _core.open_unix(_sock_path(), req, timeout), _spawn_daemon),
                req_id, "done", {"ok": False, "error": "request"}, timeout)


def client_loop() -> int:
    # The daemon is this client's child and dies with it (PDEATHSIG), so the client must outlive the longest
    # notifAiIdleSec (3600 s): leaving earlier would unload a model the user asked to keep warm.
    return _core.NdjsonClient().run(_client_request, idle=3660.0)


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "client":
        return client_loop()
    if cmd == "serve":
        return NotifDaemon().serve()
    if cmd == "request":
        try:
            req = _lazy("json").loads(sys.stdin.read() or "{}")
            out = _with_daemon(req) if isinstance(req, dict) else {"ok": False, "error": "bad-request"}
        except (OSError, ValueError, RecursionError):
            out = {"ok": False, "error": "request"}
    elif cmd in ("stop", "status"):
        try:
            out = _request({"op": cmd}, 5)
        except (OSError, ValueError):
            out = {"ok": True, "running": False}
    elif cmd == "config":
        cfg = load_cfg_for_output()
        out = {**cfg, "models": _core.find_models(AI_RUNTIME), "modelPath": resolve_model(cfg)}
    elif cmd == "config-set" and len(argv) >= 4:
        out = _core.save_shell_config_key(argv[2], argv[3])
    else:
        sys.stderr.write(__doc__ or "")
        return 2
    sys.stdout.write(_lazy("json").dumps(out, separators=(",", ":"), allow_nan=False))
    return 0


def load_cfg_for_output() -> dict:
    cfg = config()
    keys = ("notifAiEnabled", "notifAiSummary", "notifAiPriority", "notifAiReplies", "notifAiModel", "notifAiIdleSec")
    return {k: cfg.get(k) for k in keys}
