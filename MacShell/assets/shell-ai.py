#!/usr/bin/env python3
"""Shell AI for MacShell Spotlight: an on-demand small local model instead of Siri.

  shell-ai.py ask QUESTION      answer one question (starts the daemon when needed), prints one JSON object
  shell-ai.py config            print the settings plus the small GGUF models found under ~/models
  shell-ai.py config-set KEY V  aiEnabled | aiModel | aiEndpoint | aiIdleSec | contentDirs
  shell-ai.py serve | stop | status

Nothing runs until the first question. The daemon (`serve`) then starts llama-server (through PATH, so a GPU guard
wrapper such as gpu-job applies) or talks to a local OpenAI-compatible endpoint, and exits after aiIdleSec seconds
without a question, taking llama-server with it: idle costs 0 MB VRAM.

The model can only pick tools from TOOLS. Its arguments are checked here (types, ranges, lengths) and again by the
shell, which runs desktop actions through its own functions. Nothing the model writes reaches a shell command line;
there is no tool that runs commands, deletes files or needs root.
"""

from __future__ import annotations

import ctypes
import fcntl
import http.client
import importlib.util
import json
import os
import re
import secrets
import signal
import socket
import struct
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
CONFIG_KEYS = {"aiEnabled": bool, "aiModel": str, "aiEndpoint": str, "aiIdleSec": int, "contentDirs": list}
DEFAULTS = {"aiEnabled": False, "aiModel": "", "aiEndpoint": "", "aiIdleSec": 180, "contentDirs": []}
MAX_QUESTION = 500
START_TIMEOUT = 90.0            # model load (gpu-job may also wait for the GPU lock)
ASK_TIMEOUT = 60.0
SMALL_MODEL_MAX = 5 * 1024 ** 3

DISABLED_REPLY = {"ok": False, "error": "disabled",
                  "answer": "Shell AI is off. Turn it on in System Settings → Spotlight."}

SYSTEM_PROMPT = (
    "You are Shell AI, a small assistant inside a Linux desktop's Spotlight search. Answer in the user's language, "
    "in at most three short sentences. When the user asks for one of the available desktop actions, call exactly one "
    "tool. Never invent tools. For questions and general knowledge, answer directly without a tool."
)

TOOLS = {
    "set_volume": {"description": "Set the output volume.",
                   "params": {"percent": ("int", 0, 100)}},
    "set_brightness": {"description": "Set the screen brightness.",
                       "params": {"percent": ("int", 1, 100)}},
    "set_dnd": {"description": "Turn Do Not Disturb on or off.", "params": {"on": ("bool",)}},
    "set_appearance": {"description": "Switch between dark and light mode.",
                       "params": {"mode": ("enum", "dark", "light")}},
    "focus_window": {"description": "Focus an open window by its title or app name.",
                     "params": {"query": ("str", 80)}},
    "open_app": {"description": "Open an installed application by name.", "params": {"name": ("str", 80)}},
    "search_files": {"description": "Search the user's own notes and documents. Only when the user asks to find "
                                    "something in their files or notes, never for general knowledge.",
                     "params": {"query": ("str", 80)}},
    "start_timer": {"description": "Start a countdown timer.",
                    "params": {"minutes": ("num", 0.1, 1440), "label": ("str?", 60)}},
    "list_reminders": {"description": "Show the most recent saved reminders.", "params": {}},
}


def openai_tools() -> list[dict]:
    out = []
    for name, spec in TOOLS.items():
        props, required = {}, []
        for p, t in spec["params"].items():
            kind = t[0]
            if kind == "int":
                props[p] = {"type": "integer", "minimum": t[1], "maximum": t[2]}
            elif kind == "num":
                props[p] = {"type": "number", "minimum": t[1], "maximum": t[2]}
            elif kind == "bool":
                props[p] = {"type": "boolean"}
            elif kind == "enum":
                props[p] = {"type": "string", "enum": list(t[1:])}
            else:
                props[p] = {"type": "string", "maxLength": t[1]}
            if not kind.endswith("?"):
                required.append(p)
        out.append({"type": "function", "function": {"name": name, "description": spec["description"],
                    "parameters": {"type": "object", "properties": props, "required": required}}})
    return out


def clean_text(s: str, limit: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", s).strip()[:limit]


def validate_action(name, args) -> dict | None:
    """Return {"tool", "args"} with checked, normalised arguments, or None when the call is not allowed."""
    if not isinstance(name, str) or name not in TOOLS:
        return None
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except ValueError:
            return None
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return None
    spec = TOOLS[name]["params"]
    if set(args) - set(spec):
        return None
    out = {}
    for p, t in spec.items():
        kind, v = t[0], args.get(p)
        if v is None:
            if kind.endswith("?"):
                continue
            return None
        if kind in ("int", "num"):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
                return None
            v = max(t[1], min(t[2], v))
            out[p] = int(round(v)) if kind == "int" else float(v)
        elif kind == "bool":
            if not isinstance(v, bool):
                return None
            out[p] = v
        elif kind == "enum":
            if v not in t[1:]:
                return None
            out[p] = v
        else:
            if not isinstance(v, str):
                return None
            v = clean_text(v, t[1])
            if not v and not kind.endswith("?"):
                return None
            out[p] = v
    return {"tool": name, "args": out}


# ── settings ─────────────────────────────────────────────────────────────────

def config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "macbar" / "spotlight-content.json"


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    if isinstance(raw, dict):
        for k, typ in CONFIG_KEYS.items():
            v = raw.get(k)
            if isinstance(v, typ) and not (typ is int and isinstance(v, bool)):
                cfg[k] = v
    cfg["aiIdleSec"] = max(30, min(3600, int(cfg["aiIdleSec"])))
    cfg["contentDirs"] = [d for d in cfg["contentDirs"] if isinstance(d, str) and d.strip()][:8]
    return cfg


def save_config_key(key: str, value: str) -> dict:
    if key not in CONFIG_KEYS:
        raise SystemExit("unknown key")
    typ = CONFIG_KEYS[key]
    if typ is bool:
        v = value.strip().lower() in ("1", "true", "yes", "on")
    elif typ is int:
        v = int(value)
    elif typ is list:
        v = [d.strip() for d in re.split(r"[,:\n]", value) if d.strip()][:8]
    else:
        v = value.strip()[:1024]
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raw = {}
    except (OSError, ValueError):
        raw = {}
    raw[key] = v
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return load_config()


def find_models() -> list[dict]:
    """Small chat GGUFs under ~/models (no projectors, no split shards, at most 5 GB), smallest first."""
    root = Path(os.environ.get("MACSHELL_MODELS_DIR") or Path.home() / "models")
    out = []
    try:
        for p in [*root.glob("*/*.gguf"), *root.glob("*/*/*.gguf")]:
            n = p.name.lower()
            if n.startswith("mmproj") or re.search(r"-\d{5}-of-\d{5}\.gguf$", n):
                continue
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if 0 < size <= SMALL_MODEL_MAX:
                out.append({"path": str(p), "name": p.stem, "size": size})
    except OSError:
        pass
    out.sort(key=lambda m: m["size"])
    return out[:12]


def endpoint_ok(url: str) -> tuple[str, int] | None:
    """Only loopback endpoints: Shell AI stays local."""
    try:
        parts = urlsplit(url)
        port = parts.port or 80
    except ValueError:
        return None
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        return None
    return ("127.0.0.1" if parts.hostname == "localhost" else parts.hostname, port)


# ── daemon ───────────────────────────────────────────────────────────────────

def runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/macshell-{os.getuid()}")


def sock_path() -> Path:
    return runtime_dir() / "macshell-shell-ai.sock"


def set_pdeathsig() -> None:
    try:
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM)    # PR_SET_PDEATHSIG
    except OSError:
        pass


def exit_on_signal(*_args) -> None:
    raise SystemExit(0)                    # runs the cleanup in serve(): llama-server stops, socket goes away


def free_port() -> int:
    with closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_json(host: str, port: int, method: str, path: str, body: dict | None, key: str, timeout: float) -> tuple[int, dict]:
    with closing(http.client.HTTPConnection(host, port, timeout=timeout)) as conn:
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = conn.getresponse()
        data = r.read(256 * 1024)
        try:
            return r.status, json.loads(data or b"{}")
        except ValueError:
            return r.status, {}


class Daemon:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.model = ""
        self.port = 0
        self.key = ""
        self.last = time.monotonic()
        self.idle = load_config()["aiIdleSec"]
        if os.environ.get("MACSHELL_SHELL_AI_IDLE"):          # tests only
            self.idle = float(os.environ["MACSHELL_SHELL_AI_IDLE"])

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
                p.wait(5)
        self.model = ""

    def ensure_llama(self, model: str) -> str:
        if self.proc and self.proc.poll() is None and self.model == model:
            return ""
        self.stop_llama()
        server = os.environ.get("MACSHELL_LLAMA_SERVER") or "llama-server"
        self.port, self.key = free_port(), secrets.token_hex(16)
        keyfile = runtime_dir() / "macshell-shell-ai.key"
        fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(self.key + "\n")
        log = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "macshell" / "shell-ai-llama.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        cmd = [server, "-m", model, "--host", "127.0.0.1", "--port", str(self.port), "-c", "4096", "-ngl", "99",
               "--jinja", "--no-webui", "--alias", "macshell-shell-ai", "--api-key-file", str(keyfile)]
        try:
            with open(log, "wb") as lf:
                self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT,
                                             start_new_session=True, preexec_fn=set_pdeathsig)
        except OSError as e:
            return f"could not start llama-server: {e.strerror}"
        self.model = model
        end = time.monotonic() + START_TIMEOUT
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                self.proc = None
                return "llama-server exited (see ~/.cache/macshell/shell-ai-llama.log)"
            try:
                status, _ = http_json("127.0.0.1", self.port, "GET", "/health", None, self.key, 2.0)
                if status == 200:
                    return ""
            except OSError:
                pass
            time.sleep(0.25)
        self.stop_llama()
        return "the model did not start in time (GPU busy?)"

    def answer(self, question: str) -> dict:
        cfg = load_config()
        if not cfg["aiEnabled"]:
            return DISABLED_REPLY
        endpoint = endpoint_ok(cfg["aiEndpoint"]) if cfg["aiEndpoint"] else None
        if cfg["aiEndpoint"] and not endpoint:
            return {"ok": False, "error": "endpoint", "answer": "Shell AI only talks to a local endpoint (http://127.0.0.1:PORT)."}
        if endpoint:
            self.stop_llama()
            host, port, key = endpoint[0], endpoint[1], ""
        else:
            # aiModel "" = Auto (System Settings): the smallest model found under ~/models
            model = os.path.expanduser(cfg["aiModel"]) or next((m["path"] for m in find_models()), "")
            if not model or not model.endswith(".gguf") or not os.path.isfile(model):
                return {"ok": False, "error": "no-model",
                        "answer": "No small model is set. Choose a GGUF (1.5–4B) in System Settings → Spotlight."}
            err = self.ensure_llama(model)
            if err:
                return {"ok": False, "error": "server", "answer": "Shell AI could not start: " + err}
            host, port, key = "127.0.0.1", self.port, self.key
        body = {"model": "macshell-shell-ai", "temperature": 0.2, "max_tokens": 400,
                "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": question}],
                "tools": openai_tools(), "tool_choice": "auto",
                "chat_template_kwargs": {"enable_thinking": False}}
        try:
            status, data = http_json(host, port, "POST", "/v1/chat/completions", body, key, ASK_TIMEOUT)
        except (OSError, http.client.HTTPException) as e:
            return {"ok": False, "error": "request", "answer": f"The model did not answer ({e.__class__.__name__})."}
        if status != 200:
            return {"ok": False, "error": "request", "answer": f"The model returned HTTP {status}."}
        return self.finish(parse_reply(data))

    def finish(self, reply: dict) -> dict:
        action = reply.get("action")
        result = {"ok": True, "answer": reply.get("answer", ""), "action": None, "refused": reply.get("refused", "")}
        if not action:
            return result
        if action["tool"] == "search_files":
            hits = content_search(action["args"]["query"])
            lines = [f"• {h['title']} — {h['sub']}" for h in hits[:5]]
            result["answer"] = (result["answer"] + "\n" if result["answer"] else "") + (
                "\n".join(lines) if lines else "No notes or documents contain “" + action["args"]["query"] + "”.")
            result["files"] = [h["action"]["path"] for h in hits[:5]]
        elif action["tool"] == "list_reminders":
            result["answer"] = recent_reminders()
        else:
            result["action"] = action        # desktop actions run in the shell, through its own functions
        return result

    def serve(self) -> int:
        rd = runtime_dir()
        rd.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = open(rd / "macshell-shell-ai.lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0                                          # another daemon is already serving
        path = sock_path()
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            srv.bind(str(path))
        finally:
            os.umask(old)
        srv.listen(4)
        srv.settimeout(0.5)
        signal.signal(signal.SIGTERM, exit_on_signal)
        try:
            while time.monotonic() - self.last < self.idle:
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    if self.proc and self.proc.poll() is not None:
                        self.proc, self.model = None, ""
                    continue
                with conn:
                    if not self.handle(conn):
                        break
                self.last = time.monotonic()
        finally:
            self.stop_llama()
            srv.close()
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            try:
                (rd / "macshell-shell-ai.key").unlink()
            except FileNotFoundError:
                pass
        return 0

    def handle(self, conn: socket.socket) -> bool:
        conn.settimeout(5)
        try:
            uid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            if uid != os.getuid():
                return True
            buf = b""
            while b"\n" not in buf and len(buf) < 16384:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
            req = json.loads(buf.split(b"\n", 1)[0] or b"{}")
        except (OSError, ValueError, struct.error):
            return True
        op = req.get("op") if isinstance(req, dict) else None
        if op == "stop":
            reply, keep = {"ok": True}, False
        elif op == "status":
            reply, keep = {"ok": True, "llama": bool(self.proc and self.proc.poll() is None), "model": self.model}, True
        elif op == "ask" and isinstance(req.get("q"), str) and req["q"].strip():
            reply, keep = self.answer(clean_text(req["q"], MAX_QUESTION)), True
        else:
            reply, keep = {"ok": False, "error": "bad request"}, True
        try:
            conn.settimeout(5)
            conn.sendall(json.dumps(reply).encode() + b"\n")
        except OSError:
            pass
        return keep


def parse_reply(data: dict) -> dict:
    """OpenAI chat reply -> {"answer", "action" (validated) or None, "refused" (tool name the model tried)}."""
    try:
        msg = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        return {"answer": "The model sent an unreadable reply.", "action": None}
    content = msg.get("content") if isinstance(msg, dict) else ""
    content = re.sub(r"<think>.*?</think>", "", content if isinstance(content, str) else "", flags=re.S).strip()
    name, args = None, None
    calls = msg.get("tool_calls") if isinstance(msg, dict) else None
    if isinstance(calls, list) and calls and isinstance(calls[0], dict):
        fn = calls[0].get("function") or {}
        name, args = fn.get("name"), fn.get("arguments")
    else:
        # small models without native tool calls sometimes answer with the JSON call as text
        m = re.search(r"\{.*\}", content, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
            except ValueError:
                obj = None
            if isinstance(obj, dict) and isinstance(obj.get("name") or obj.get("tool"), str):
                name, args = obj.get("name") or obj.get("tool"), obj.get("arguments", obj.get("args"))
                content = (content[:m.start()] + content[m.end():]).strip()
    action = validate_action(name, args) if name else None
    refused = str(name)[:60] if name and not action else ""
    if refused and not content:
        content = "That is not something Shell AI is allowed to do."
    return {"answer": clean_answer(content), "action": action, "refused": refused}


def clean_answer(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s).strip()[:1500]


def content_search(query: str) -> list[dict]:
    sys.dont_write_bytecode = True       # no __pycache__ next to the installed assets
    spec = importlib.util.spec_from_file_location("spotlight_providers", HERE / "spotlight-providers.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    try:
        return mod.search(query, ["content"], budget=1.0)
    finally:
        mod.kill_children()


def recent_reminders() -> str:
    p = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "macbar" / "reminders.txt"
    try:
        lines = [l.strip() for l in p.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    except OSError:
        lines = []
    return "\n".join("• " + clean_text(l, 160) for l in lines[-5:]) if lines else "No reminders saved yet."


# ── client ───────────────────────────────────────────────────────────────────

def request(req: dict, timeout: float) -> dict | None:
    with closing(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)) as s:
        s.settimeout(timeout)
        s.connect(str(sock_path()))
        s.sendall(json.dumps(req).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf.split(b"\n", 1)[0] or b"null")


def ask(question: str) -> dict:
    question = clean_text(question, MAX_QUESTION)
    if not question:
        return {"ok": False, "error": "empty", "answer": ""}
    if not load_config()["aiEnabled"]:            # off: never start anything
        return DISABLED_REPLY
    timeout = START_TIMEOUT + ASK_TIMEOUT + 10
    try:
        return request({"op": "ask", "q": question}, timeout) or {"ok": False, "answer": "No reply."}
    except (ConnectionRefusedError, FileNotFoundError):
        pass
    except (OSError, ValueError):
        return {"ok": False, "error": "request", "answer": "Shell AI did not answer in time."}
    subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "serve"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    end = time.monotonic() + 3
    while time.monotonic() < end:
        try:
            return request({"op": "ask", "q": question}, timeout) or {"ok": False, "answer": "No reply."}
        except (ConnectionRefusedError, FileNotFoundError):
            time.sleep(0.05)
        except (OSError, ValueError):
            break
    return {"ok": False, "error": "request", "answer": "Shell AI did not answer in time."}


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "ask" and len(argv) >= 3:
        out = ask(argv[2])
    elif cmd == "serve":
        return Daemon().serve()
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
    sys.stdout.write(json.dumps(out, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
