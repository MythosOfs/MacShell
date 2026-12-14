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
`notifAi*` keys, read and written through shell-ai.py's locked config helpers.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load_ai_runtime():
    spec = importlib.util.spec_from_file_location("macshell_ai_runtime", HERE / "ai_runtime.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("ai_runtime.py not found next to notif-ai.py")
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


AI_RUNTIME = _load_ai_runtime()

START_TIMEOUT = 90.0
ASK_TIMEOUT = 60.0
HEALTH_POLL_SEC = 0.02
SOCK_NAME = "macshell-notif-ai.sock"
LOCK_NAME = "macshell-notif-ai.lock"
KEY_NAME = "macshell-notif-ai.key"

DISABLED = {"ok": False, "error": "disabled"}


def _load_shell_ai():
    """Reuse shell-ai.py's vetted process/config helpers instead of copying them."""
    spec = importlib.util.spec_from_file_location("macshell_shell_ai", HERE / "shell-ai.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("shell-ai.py not found next to notif-ai.py")
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


sa = _load_shell_ai()


# ── settings ─────────────────────────────────────────────────────────────────

def config() -> dict:
    return sa.load_config()


def enabled(cfg: dict | None = None) -> bool:
    return bool((cfg or config())["notifAiEnabled"])


def _recommended_model() -> str:
    """The Stage-2 text winner next to the other local models, or '' when the user does not have it."""
    p = Path(AI_RUNTIME.default_model_path("text"))
    return str(p) if p.is_file() and p.suffix.lower() == ".gguf" else ""


def resolve_model(cfg: dict | None = None, models: list[dict] | None = None) -> str:
    """notifAiModel, else the Stage-2 text winner when present, else the fastest pick (LFM2), else the smallest."""
    cfg = cfg or config()
    raw = (cfg.get("notifAiModel") or os.environ.get("MACSHELL_NOTIF_AI_MODEL") or "").strip()
    if raw:
        p = Path(os.path.expanduser(raw))
        if not p.is_absolute():
            p = Path.home() / p
        return str(p) if p.is_file() and p.suffix.lower() == ".gguf" else ""
    if models is None:
        recommended = _recommended_model()
        if recommended:
            return recommended
        items = sa.find_models()
    else:
        items = models
    for m in items:
        if "lfm2" in str(m.get("name", "")).lower():
            return str(m["path"])
    return str(items[0]["path"]) if items else ""


# ── parsers (pure, unit-tested) ──────────────────────────────────────────────

_BULLET = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)")


def _clean_inline(s: str) -> str:
    s = str(s or "").replace("\r", " ").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    s = s.strip("\"'“”„‘’`")
    return s


def parse_summary(text: str, limit: int = 120) -> str:
    """First useful line, stripped of bullets, labels and wrapping quotes; '' when the model gave nothing."""
    for raw in str(text or "").splitlines():
        line = _BULLET.sub("", raw)
        line = re.sub(r"^\s*(?:summary|zusammenfassung|tl;?dr)\s*[:：-]\s*", "", line, flags=re.IGNORECASE)
        line = _clean_inline(line)
        if line:
            return line[:limit].rstrip()
    return ""


def parse_triage(text: str) -> str:
    """One of urgent / normal / low. Defaults to normal on anything unclear (never escalate by accident)."""
    low = str(text or "").strip().lower()
    head = re.sub(r"[^a-zäöüß\s]", " ", low)[:48]
    if re.search(r"\b(?:not|nicht|kein|keine|un)\s*(?:so\s*)?urgent\b", head):
        return "normal"
    if re.search(r"\b(?:urgent|critical|time[- ]sensitive|dringend|wichtig|asap|sofort)\b", head):
        return "urgent"
    if re.search(r"\b(?:low|spam|werbung|newsletter|promo|unwichtig|informational)\b", head):
        return "low"
    return "normal"


def parse_replies(text: str, max_n: int = 3, limit: int = 80) -> list[str]:
    """2–3 short lines, numbering/bullets/quotes removed, duplicates dropped."""
    out: list[str] = []
    seen = set()
    for raw in str(text or "").splitlines():
        line = _BULLET.sub("", raw)
        line = re.sub(r"^\s*(?:reply|antwort)\s*\d*\s*[:：-]\s*", "", line, flags=re.IGNORECASE)
        line = _clean_inline(line)
        if not line or len(line) < 2:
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
    system = ("You summarize a burst of notifications from one app in a single short line for a menu bar. "
              "Be concrete and neutral, at most 12 words, no quotes, no app name prefix." + lang_hint)
    user = f"App: {app}\nNotifications:\n{joined}\n\nOne-line summary:"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def triage_messages(app: str, summary: str, body: str) -> list[dict]:
    system = ("You triage desktop notifications. Decide whether this one interrupts the user now. "
              "Answer with exactly one word: urgent, normal or low. "
              "urgent = time-sensitive, from a person needing an answer, security, money, health, deadlines. "
              "normal = ordinary messages. low = marketing, newsletters, routine updates.")
    user = f"App: {_clean_inline(app)[:80]}\nTitle: {_clean_inline(summary)[:160]}\nBody: {_clean_inline(body)[:300]}\nAnswer:"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def replies_messages(app: str, summary: str, body: str, lang: str = "") -> list[dict]:
    lang_hint = f" Write the replies in {_lang_name(lang)}." if _lang_name(lang) else " Match the language of the message."
    system = ("You draft short chat replies for a notification. Write two or three possible replies, one per line, "
              "each at most 8 words, natural and casual. No numbering, no quotes, no explanations." + lang_hint)
    user = f"App: {_clean_inline(app)[:80]}\nMessage: {_clean_inline(summary)[:160]}\n{_clean_inline(body)[:300]}\nReplies:"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ── llama-server (CPU-only) ──────────────────────────────────────────────────

def _llama_prefix() -> list[str]:
    override = os.environ.get("MACSHELL_LLAMA_SERVER", "")
    if override:
        return [override]
    return ["llama-server"]


def build_cmd(model: str, port: int, keyfile: Path) -> list[str]:
    return [
        *_llama_prefix(), "-m", model, "--host", "127.0.0.1", "--port", str(port),
        "-np", "1", "--no-warmup", "-ngl", "0", *AI_RUNTIME.text_server_flags(cpu_only=True), "--jinja",
        "--no-webui", "--alias", "macshell-notif-ai", "--api-key-file", str(keyfile),
    ]


class NotifDaemon:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.model = ""
        self.port = 0
        self.key = ""
        self.last = time.monotonic()
        cfg = config()
        self.idle = float(os.environ.get("MACSHELL_NOTIF_AI_IDLE") or cfg["notifAiIdleSec"])

    def stop_llama(self) -> None:
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    p.kill()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    pass
        self.model = ""

    def ensure_llama(self, model: str) -> str:
        if self.proc and self.proc.poll() is None and self.model == model:
            if sa._port_owned_by_process_group(self.port, self.proc.pid):
                try:
                    status, _ = sa.http_json("127.0.0.1", self.port, "GET", "/health", None, self.key, 0.5)
                    if status == 200:
                        return ""
                except (OSError, Exception):
                    pass
            self.stop_llama()
        self.stop_llama()
        import secrets
        self.port, self.key = sa.free_port(), secrets.token_hex(16)
        rd = sa.ensure_runtime_dir()
        keyfile = rd / KEY_NAME
        fd = sa._open_secure_file(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(self.key + "\n")
        log = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "macshell" / "notif-ai-llama.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        try:
            log_fd = sa._open_secure_file(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(log_fd, "wb") as lf:
                self.proc = subprocess.Popen(build_cmd(model, self.port, keyfile), stdin=subprocess.DEVNULL,
                                             stdout=lf, stderr=subprocess.STDOUT, start_new_session=True,
                                             preexec_fn=sa.set_pdeathsig)
        except OSError as e:
            return f"could not start llama-server: {e.strerror}"
        self.model = model
        end = time.monotonic() + START_TIMEOUT
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                self.proc = None
                self.model = ""
                return "llama-server exited (see ~/.cache/macshell/notif-ai-llama.log)"
            if sa._listening_inodes(self.port):
                if not sa._port_owned_by_process_group(self.port, self.proc.pid):
                    self.stop_llama()
                    return "the local model port was taken by another process"
                try:
                    status, _ = sa.http_json("127.0.0.1", self.port, "GET", "/health", None, self.key, 0.5)
                    if status == 200:
                        return ""
                except (OSError, Exception):
                    pass
            time.sleep(HEALTH_POLL_SEC)
        self.stop_llama()
        return "the model did not start in time"

    def _chat(self, messages: list[dict], max_tokens: int) -> dict | str:
        cfg = config()
        if not cfg["notifAiEnabled"]:
            return DISABLED
        model = resolve_model(cfg)
        if not model:
            return {"ok": False, "error": "no-model"}
        err = self.ensure_llama(model)
        if err:
            return {"ok": False, "error": "server", "detail": err}
        body = {"model": "macshell-notif-ai", "temperature": 0.0, "max_tokens": max_tokens,
                "messages": messages, "chat_template_kwargs": {"enable_thinking": False}}
        try:
            status, data = sa.http_json("127.0.0.1", self.port, "POST", "/v1/chat/completions", body, self.key, ASK_TIMEOUT)
        except (OSError, Exception) as e:
            self.stop_llama()
            return {"ok": False, "error": "request", "detail": e.__class__.__name__}
        if status != 200:
            return {"ok": False, "error": "request", "detail": f"HTTP {status}"}
        try:
            msg = data["choices"][0]["message"]
            content = msg.get("content") if isinstance(msg, dict) else ""
        except (KeyError, IndexError, TypeError):
            content = ""
        return str(content or "")

    def handle(self, req: dict) -> dict:
        if not isinstance(req, dict):
            return {"ok": False, "error": "bad-request"}
        op = req.get("op")
        if op == "stop":
            return {"ok": True, "stopped": True}
        if op in ("status", "ping"):
            return {"ok": True, "running": self.proc is not None, "model": self.model,
                    "idleSec": self.idle, "pid": os.getpid()}
        if not config()["notifAiEnabled"]:
            return dict(DISABLED)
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
            out = self._chat(triage_messages(app, summary, body), 8)
            if isinstance(out, dict):
                return out
            return {"ok": True, "level": parse_triage(out)}
        if op == "replies":
            out = self._chat(replies_messages(app, summary, body, lang), 96)
            if isinstance(out, dict):
                return out
            replies = parse_replies(out)
            return {"ok": bool(replies), "replies": replies}
        return {"ok": False, "error": "unknown-op"}

    def serve(self) -> int:
        rd = sa.ensure_runtime_dir()
        lock_fd = sa._open_secure_file(rd / LOCK_NAME, os.O_WRONLY | os.O_CREAT, 0o600)
        lock = os.fdopen(lock_fd, "w")
        try:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0                       # another notif-ai daemon already owns the model
        sock = rd / SOCK_NAME
        try:
            sock.unlink()
        except OSError:
            pass
        signal.signal(signal.SIGTERM, sa.exit_on_signal)
        signal.signal(signal.SIGINT, sa.exit_on_signal)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(str(sock))
            os.chmod(sock, 0o600)
            srv.listen(8)
            srv.settimeout(1.0)
            while True:
                if time.monotonic() - self.last > self.idle:
                    break
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with closing(conn):
                    conn.settimeout(5.0)
                    try:
                        buf = b""
                        while b"\n" not in buf and len(buf) < 65536:
                            chunk = conn.recv(65536)
                            if not chunk:
                                break
                            buf += chunk
                        req = json.loads(buf.split(b"\n", 1)[0] or b"{}")
                        res = self.handle(req)
                        if isinstance(req, dict) and req.get("op") == "stop":
                            conn.sendall(json.dumps(res, separators=(",", ":")).encode() + b"\n")
                            self.last = time.monotonic()
                            break
                        conn.sendall(json.dumps(res, separators=(",", ":")).encode() + b"\n")
                        self.last = time.monotonic()
                    except (OSError, ValueError):
                        pass
        finally:
            self.stop_llama()
            try:
                srv.close()
            except OSError:
                pass
            try:
                sock.unlink()
            except OSError:
                pass
            try:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_UN)
            except OSError:
                pass
            lock.close()
        return 0


# ── client ───────────────────────────────────────────────────────────────────

_DAEMON_PROCS: list[subprocess.Popen] = []


def _reap_daemons() -> None:
    for proc in list(_DAEMON_PROCS):
        if proc.poll() is not None:
            _DAEMON_PROCS.remove(proc)


def _spawn_daemon() -> None:
    _reap_daemons()
    proc = subprocess.Popen([sys.executable, "-B", "-I", str(Path(__file__).resolve()), "serve"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True, preexec_fn=sa.set_pdeathsig)
    _DAEMON_PROCS.append(proc)


def _request(req: dict, timeout: float) -> dict:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    with closing(s):
        s.settimeout(timeout)
        s.connect(str(sa.ensure_runtime_dir() / SOCK_NAME))
        s.sendall(json.dumps(req, separators=(",", ":")).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf.split(b"\n", 1)[0] or b"{}")


def _with_daemon(req: dict) -> dict:
    try:
        return _request(req, START_TIMEOUT + ASK_TIMEOUT + 10)
    except (ConnectionRefusedError, FileNotFoundError):
        pass
    _spawn_daemon()
    end = time.monotonic() + 3.0
    while time.monotonic() < end:
        try:
            return _request(req, START_TIMEOUT + ASK_TIMEOUT + 10)
        except (ConnectionRefusedError, FileNotFoundError):
            time.sleep(0.02)
    return {"ok": False, "error": "no-daemon"}


def _write(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def client_loop() -> int:
    _write({"type": "ready"})
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        if not isinstance(req, dict):
            continue
        req_id = req.get("id", 0)
        op = req.get("op")
        if op == "stop":
            try:
                _with_daemon({"op": "stop"})
            except (OSError, ValueError):
                pass
            _write({"type": "done", "id": req_id, "ok": True})
            continue
        try:
            res = _with_daemon(req)
        except (OSError, ValueError) as e:
            res = {"ok": False, "error": "request", "detail": e.__class__.__name__}
        _write({"type": "done", "id": req_id, **res})
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "client":
        return client_loop()
    if cmd == "serve":
        return NotifDaemon().serve()
    if cmd == "request":
        try:
            req = json.loads(sys.stdin.read() or "{}")
            out = _with_daemon(req) if isinstance(req, dict) else {"ok": False, "error": "bad-request"}
        except (OSError, ValueError):
            out = {"ok": False, "error": "request"}
    elif cmd in ("stop", "status"):
        try:
            out = _request({"op": cmd}, 5)
        except (OSError, ValueError):
            out = {"ok": True, "running": False}
    elif cmd == "config":
        cfg = load_cfg_for_output()
        out = {**cfg, "models": sa.find_models(), "modelPath": resolve_model(cfg)}
    elif cmd == "config-set" and len(argv) >= 4:
        out = sa.save_config_key(argv[2], argv[3])
    else:
        sys.stderr.write(__doc__ or "")
        return 2
    sys.stdout.write(json.dumps(out, separators=(",", ":")))
    return 0


def load_cfg_for_output() -> dict:
    cfg = config()
    keys = ("notifAiEnabled", "notifAiSummary", "notifAiPriority", "notifAiReplies", "notifAiModel", "notifAiIdleSec")
    return {k: cfg.get(k) for k in keys}


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
