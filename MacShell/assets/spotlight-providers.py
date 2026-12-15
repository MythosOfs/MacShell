#!/usr/bin/env python3
"""App content for MacShell Spotlight: Helium bookmarks / history / audible tabs, Hyprland windows, MPRIS players and
note contents. Run as `python3 -I spotlight-providers.py search <query>`; prints one JSON list.

Every provider runs in its own thread under one shared deadline (PROVIDER_BUDGET). A provider that is slow, missing or
broken returns nothing and never holds up the others. Child processes get a shorter timeout than the deadline and are
killed on exit, so nothing keeps running after the answer is printed.
"""

from __future__ import annotations

import json
import math
import os
import re
import signal
import stat
import subprocess
import sys
import threading
import time

# One start per Spotlight keystroke: sqlite3, socket and urllib.parse load inside the providers that need them
# (no Helium profile, no tab bridge: never), and `which` below replaces the shutil import.

PROVIDER_BUDGET = 0.15          # seconds per provider (they run in parallel)
CHILD_TIMEOUT = 0.13            # child processes must end before the budget so none outlives the script
MAX_PER_KIND = 3
MAX_TOTAL = 8
CONTENT_EXTS = ("md", "markdown", "txt", "org", "rst", "tex")
DEFAULT_CONTENT_DIRS = ("~/Documents", "~/Notes")

_children: set[subprocess.Popen] = set()
_children_lock = threading.Lock()


def _kill_tree(proc: subprocess.Popen) -> bytes:
    """Kill the whole process group (a shell wrapper may have spawned the real tool), reap it, return output."""
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        out, _ = proc.communicate(timeout=1)
        return out or b""
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return b""


def which(name: str) -> str:
    """Full path of a command on PATH, or ''."""
    for d in (os.environ.get("PATH") or os.defpath).split(os.pathsep):
        p = os.path.join(d, name)
        if d and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def run_child(cmd: list[str], timeout: float = CHILD_TIMEOUT) -> str:
    """Run cmd, return stdout (partial output on timeout). Never raises."""
    try:
        # Own session: killing the child also stops anything it forked (`exec sleep 30`, wrappers).
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                start_new_session=True)
    except OSError:
        return ""
    with _children_lock:
        _children.add(proc)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        out = _kill_tree(proc)
    finally:
        with _children_lock:
            _children.discard(proc)
    return (out or b"").decode("utf-8", errors="replace")


def kill_children() -> None:
    with _children_lock:
        procs = list(_children)
    for proc in procs:
        _kill_tree(proc)


def match_score(query: str, *fields: str) -> int:
    """0 = no match. Whole-field 100, prefix 90, word start 75, substring 55, all words somewhere 40."""
    q = query.strip().lower()
    if not q:
        return 0
    best = 0
    for f in fields:
        s = (f or "").lower()
        if not s:
            continue
        if s == q:
            return 100
        if s.startswith(q):
            best = max(best, 90)
        elif re.search(r"(^|[\s/._\-:|·—])" + re.escape(q), s):
            best = max(best, 75)
        elif q in s:
            best = max(best, 55)
    if best == 0:
        words = q.split()
        joined = " ".join((f or "").lower() for f in fields)
        if len(words) > 1 and all(w in joined for w in words):
            best = 40
    return best


def web_url(url: str) -> str:
    """Only http(s) URLs are offered; javascript:, file:, chrome:// and friends are dropped."""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return url if parts.scheme in ("http", "https") and parts.netloc else ""


# ── Helium (Chromium) ────────────────────────────────────────────────────────

def config_home() -> str:
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")


def helium_dir() -> str:
    env = os.environ.get("MACSHELL_HELIUM_PROFILE")
    if env:
        return os.path.expanduser(env)
    return os.path.join(config_home(), "net.imput.helium", "Default")


def provide_bookmarks(query: str, deadline: float) -> list[dict]:
    path = os.path.join(helium_dir(), "Bookmarks")
    try:
        if os.stat(path).st_size > 32 * 1024 * 1024:
            return []
        with open(path, encoding="utf-8") as f:
            data = json.loads(f.read())
    except (OSError, ValueError):
        return []
    from urllib.parse import urlsplit
    hits: list[dict] = []
    stack = [r for r in (data.get("roots") or {}).values() if isinstance(r, dict)]
    while stack and time.monotonic() < deadline:
        node = stack.pop()
        if node.get("type") == "folder":
            stack.extend(c for c in node.get("children") or [] if isinstance(c, dict))
            continue
        url = web_url(str(node.get("url") or ""))
        name = str(node.get("name") or "")
        if not url:
            continue
        sc = match_score(query, name, urlsplit(url).netloc, url)
        if sc:
            hits.append({"kind": "bookmark", "title": name or url, "sub": urlsplit(url).netloc,
                         "score": sc + 6, "action": {"type": "url", "url": url}})
    return hits


def history_db_uri(path: str) -> str:
    # immutable=1: no locks, no journal/WAL reads, so a running Helium (which keeps History locked) never blocks us
    # and we never touch its files. A page the browser is writing at this instant may be missing; that is fine here.
    from urllib.parse import quote
    return "file:" + quote(str(path)) + "?mode=ro&immutable=1"


def provide_history(query: str, deadline: float) -> list[dict]:
    path = os.path.join(helium_dir(), "History")
    if not os.path.isfile(path):
        return []
    q = query.strip()
    if len(q) < 2:
        return []
    import sqlite3
    from urllib.parse import urlsplit
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    try:
        con = sqlite3.connect(history_db_uri(path), uri=True, timeout=0, check_same_thread=False)
    except sqlite3.Error:
        return []
    try:
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 2000)
        rows = con.execute(
            "SELECT url, title, visit_count, last_visit_time FROM urls "
            "WHERE hidden = 0 AND (title LIKE ? ESCAPE '\\' OR url LIKE ? ESCAPE '\\') "
            "ORDER BY visit_count DESC, last_visit_time DESC LIMIT 40", (like, like)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    hits = []
    for url, title, visits, _last in rows:
        url = web_url(str(url or ""))
        if not url:
            continue
        title = str(title or "")
        sc = match_score(q, title, urlsplit(url).netloc, url)
        if sc:
            bonus = min(10, int(math.log2(1 + max(0, int(visits or 0)))))
            hits.append({"kind": "history", "title": title or url, "sub": urlsplit(url).netloc,
                         "score": sc + bonus, "action": {"type": "url", "url": url}})
    return hits


def _unix_peer_ok(sock: socket.socket) -> bool:
    """Only talk to a same-uid peer (SO_PEERCRED), so a foreign socket cannot feed us fake tabs/actions."""
    import socket
    import struct
    if not hasattr(socket, "SO_PEERCRED"):
        return True
    try:
        pid, uid, _gid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    except (OSError, struct.error):
        return False
    return uid == os.getuid()


def provide_tabs(query: str, deadline: float) -> list[dict]:
    """Audible Helium tabs from the tab-mixer bridge (contrib/helium-tab-mixer), when it runs."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        return []
    sock_path = os.path.join(runtime, "macshell-helium-audio.sock")
    try:
        info = os.lstat(sock_path)           # never follow a planted symlink to an attacker socket
    except OSError:
        return []
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        return []
    import socket
    buf = b""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(max(0.01, deadline - time.monotonic()))
            s.connect(sock_path)
            if not _unix_peer_ok(s):
                return []
            while b"\n" not in buf and len(buf) < 1024 * 1024:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
        snap = json.loads(buf.split(b"\n", 1)[0])
    except (OSError, ValueError):
        return []
    if not isinstance(snap, dict) or snap.get("type") != "tabs":
        return []
    hits = []
    for t in snap.get("tabs") or []:
        if not isinstance(t, dict):
            continue
        title, domain = str(t.get("title") or ""), str(t.get("domain") or "")
        sc = match_score(query, title, domain)
        if sc:
            hits.append({"kind": "tab", "title": title or domain, "sub": domain,
                         "score": sc + 4, "action": {"type": "focus_class", "class": "helium"}})
    return hits


# ── Hyprland windows ─────────────────────────────────────────────────────────

def provide_windows(query: str, deadline: float) -> list[dict]:
    hyprctl = which("hyprctl")
    if not hyprctl:
        return []
    try:
        clients = json.loads(run_child([hyprctl, "-j", "clients"]) or "[]")
    except ValueError:
        return []
    hits = []
    for c in clients if isinstance(clients, list) else []:
        if not isinstance(c, dict) or c.get("mapped") is False:
            continue
        title, cls = str(c.get("title") or ""), str(c.get("class") or "")
        addr = str(c.get("address") or "")
        if not re.fullmatch(r"0x[0-9a-fA-F]+", addr):
            continue
        ws = c.get("workspace") if isinstance(c.get("workspace"), dict) else {}
        ws_id = ws.get("id") if isinstance(ws.get("id"), int) else 0
        sc = match_score(query, title, cls)
        if sc:
            hits.append({"kind": "window", "title": title or cls, "sub": cls + (f" · Desktop {ws_id}" if ws_id > 0 else ""),
                         "score": sc + 10, "action": {"type": "window", "address": addr, "workspace": ws_id, "class": cls}})
    return hits


# ── MPRIS (playerctl) ────────────────────────────────────────────────────────

MEDIA_WORDS = ("media", "music", "musik", "playing", "now playing", "player", "pause", "play")


def provide_media(query: str, deadline: float) -> list[dict]:
    playerctl = which("playerctl")
    if not playerctl:
        return []
    out = run_child([playerctl, "-a", "metadata", "--format",
                     "{{playerName}}\t{{status}}\t{{xesam:title}}\t{{xesam:artist}}\t{{playerInstance}}"])
    q = query.strip().lower()
    hits = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        name, status, title, artist, inst = (p.strip() for p in parts[:5])
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,96}", inst or ""):
            continue
        sc = match_score(q, title, artist, name)
        if not sc and any(q == w or (len(q) >= 3 and w.startswith(q)) for w in MEDIA_WORDS):
            sc = 70
        if sc:
            playing = status.lower() == "playing"
            hits.append({"kind": "media", "title": title or name,
                         "sub": " · ".join(x for x in (artist, name.capitalize(), "Playing" if playing else status) if x),
                         "score": sc + 8 + (4 if playing else 0), "playing": playing,
                         "action": {"type": "media", "player": inst, "op": "play-pause"}})
    return hits


# ── note / document contents (ripgrep) ───────────────────────────────────────

def configured_dirs() -> list[str]:
    """contentDirs from ~/.config/macbar/spotlight-content.json (written by shell-ai.py config-set)."""
    try:
        with open(os.path.join(config_home(), "macbar", "spotlight-content.json"), encoding="utf-8") as f:
            dirs = json.loads(f.read()).get("contentDirs")
    except (OSError, ValueError, AttributeError):
        return []
    return [d for d in dirs if isinstance(d, str)] if isinstance(dirs, list) else []


def content_dirs() -> list[str]:
    raw = os.environ.get("MACSHELL_SPOTLIGHT_CONTENT_DIRS")
    dirs = raw.split(":") if raw else configured_dirs() or list(DEFAULT_CONTENT_DIRS)
    home = os.path.realpath(os.path.expanduser("~"))
    out = []
    for d in dirs[:8]:
        p = os.path.realpath(os.path.expanduser(d.strip())) if d.strip() else ""
        # never scan / or the whole home directory, only folders below it (or elsewhere, when configured explicitly)
        if p and p not in ("/", home) and os.path.isdir(p):
            out.append(p)
    return out


def provide_content(query: str, deadline: float) -> list[dict]:
    q = query.strip()
    rg = which("rg")
    dirs = content_dirs()
    if not rg or not dirs or len(q) < 3:
        return []
    cmd = [rg, "--no-heading", "--with-filename", "--line-number", "--ignore-case", "--fixed-strings", "--null",
           "--max-count", "1", "--max-filesize", "1M", "--max-depth", "6", "--max-columns", "300", "--max-columns-preview",
           "--threads", "2", "--no-messages"]
    for ext in CONTENT_EXTS:
        cmd += ["-g", "*." + ext]
    cmd += ["--", q] + dirs
    timeout = max(0.01, min(CHILD_TIMEOUT, deadline - time.monotonic() - 0.01))
    home = os.path.expanduser("~")
    hits = []
    for line in run_child(cmd, timeout).splitlines()[:40]:
        # --null puts a NUL between the file name and "line:text", so a path containing a colon still parses.
        if "\0" in line:
            path, rest = line.split("\0", 1)
            lineno, _, text = rest.partition(":")
            if not lineno.isdigit():
                continue
        else:
            parts = line.split(":", 2)
            if len(parts) < 3 or not parts[1].isdigit():
                continue
            path, text = parts[0], parts[2].strip()
        text = text.strip()
        name = os.path.basename(path)
        shown = "~" + path[len(home):] if path.startswith(home + "/") else path
        sc = 50 + (10 if match_score(q, name) else 0)
        hits.append({"kind": "content", "title": name, "sub": text[:120] + " · " + shown,
                     "score": sc, "action": {"type": "path", "path": path}})
    return hits


PROVIDERS = {
    "windows": provide_windows,
    "media": provide_media,
    "bookmarks": provide_bookmarks,
    "history": provide_history,
    "tabs": provide_tabs,
    "content": provide_content,
}


def rank(hits: list[dict]) -> list[dict]:
    hits.sort(key=lambda h: -int(h.get("score", 0)))
    seen_urls: set[str] = set()
    seen_pages: set[tuple[str, str]] = set()
    per_kind: dict[str, int] = {}
    out = []
    for h in hits:
        a = h.get("action") or {}
        if a.get("type") == "url":
            # a bookmarked page also sits in history, and one page often has several URLs: keep the better-ranked row
            page = (h["title"], h["sub"])
            if a["url"] in seen_urls or page in seen_pages:
                continue
            seen_urls.add(a["url"])
            seen_pages.add(page)
        k = h["kind"]
        if per_kind.get(k, 0) >= MAX_PER_KIND:
            continue
        per_kind[k] = per_kind.get(k, 0) + 1
        out.append(h)
        if len(out) >= MAX_TOTAL:
            break
    return out


def search(query: str, providers: list[str] | None = None, budget: float = PROVIDER_BUDGET) -> list[dict]:
    if not query.strip():
        return []
    names = [n for n in (providers or list(PROVIDERS)) if n in PROVIDERS]
    deadline = time.monotonic() + budget
    results: dict[str, list[dict]] = {}

    def worker(name: str) -> None:
        try:
            results[name] = PROVIDERS[name](query, deadline)
        except Exception:               # a broken provider must not break the search
            results[name] = []

    threads = [threading.Thread(target=worker, args=(n,), daemon=True) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0.0, deadline + 0.02 - time.monotonic()))
    hits = [h for n in names for h in results.get(n, [])]
    return rank(hits)


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[1] == "search":
        try:
            out = search(argv[2][:200])
        finally:
            kill_children()
        sys.stdout.write(json.dumps(out, separators=(",", ":")))
        sys.stdout.flush()
        os._exit(0)                     # do not wait for a provider thread that missed its deadline
    sys.stdout.write("[]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
