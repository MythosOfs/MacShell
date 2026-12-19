#!/usr/bin/env python3
"""App content for MacShell Spotlight: Helium bookmarks / history / audible tabs, Hyprland windows, MPRIS players and
note contents. Run as `python3 -I spotlight-providers.py search <query>`; prints one JSON list.

Every provider runs in its own thread under one shared deadline (PROVIDER_BUDGET). A provider that is slow, missing or
broken returns nothing and never holds up the others. Child processes get a shorter timeout than the deadline and are
killed on exit, so nothing keeps running after the answer is printed.
"""

from __future__ import annotations

import os
import select
import stat
import sys
import threading
import time

# One start per Spotlight keystroke: json, math, sqlite3, socket and urllib.parse load only inside providers that
# actually run, and os.posix_spawn + select.poll replace subprocess/shutil/re (removing ~14 ms of start-up).

PROVIDER_BUDGET = 0.15          # seconds per provider (they run in parallel)
CHILD_TIMEOUT = 0.13            # child processes must end before the budget so none outlives the script
MAX_PER_KIND = 3
MAX_TOTAL = 8
CONTENT_EXTS = ("md", "markdown", "txt", "org", "rst", "tex")
DEFAULT_CONTENT_DIRS = ("~/Documents", "~/Notes")

_WORD_SEPS = frozenset(" \t\r\n/._-:|·—")
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_INST_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-")

_children: set[int] = set()
_children_lock = threading.Lock()


def _kill_pg(pid: int) -> None:
    """Kill the whole process group (a shell wrapper may have spawned the real tool)."""
    try:
        os.killpg(pid, 9)
    except OSError:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def which(name: str) -> str:
    """Full path of a command on PATH, or ''."""
    for d in (os.environ.get("PATH") or os.defpath).split(os.pathsep):
        if not d:
            continue
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def _spawn_capture(argv: list[str]) -> tuple[int, int] | None:
    r_fd, w_fd = os.pipe()
    devnull = -1
    try:
        devnull = os.open(os.devnull, os.O_RDWR)
        file_actions = [
            (os.POSIX_SPAWN_DUP2, devnull, 0),
            (os.POSIX_SPAWN_DUP2, w_fd, 1),
            (os.POSIX_SPAWN_DUP2, devnull, 2),
        ]
        for fd in (r_fd, w_fd, devnull):
            if fd > 2:
                file_actions.append((os.POSIX_SPAWN_CLOSE, fd))
        os.set_blocking(r_fd, False)
        # Own session: killing the child group also stops anything it forked (`exec sleep 30`, wrappers).
        pid = os.posix_spawn(argv[0], argv, os.environ, file_actions=file_actions, setsid=True)
        os.close(w_fd)
        os.close(devnull)
        return pid, r_fd
    except OSError:
        for fd in (r_fd, w_fd, devnull):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        return None


def run_child(cmd: list[str], timeout: float = CHILD_TIMEOUT) -> str:
    """Run cmd, return stdout (partial output on timeout). Never raises."""
    proc = _spawn_capture(cmd)
    if proc is None:
        return ""
    pid, r_fd = proc
    with _children_lock:
        _children.add(pid)
    chunks: list[bytes] = []
    deadline = time.monotonic() + max(0.0, timeout)
    try:
        poller = select.poll()
        poller.register(r_fd, select.POLLIN)
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                _kill_pg(pid)
                break
            ev = poller.poll(int(rem * 1000) + 1)
            if not ev:
                _kill_pg(pid)
                break
            try:
                data = os.read(r_fd, 65536)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
    finally:
        try:
            os.close(r_fd)
        except OSError:
            pass
        with _children_lock:
            _children.discard(pid)
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
    return b"".join(chunks).decode("utf-8", errors="replace")


def kill_children() -> None:
    with _children_lock:
        for pid in list(_children):
            _kill_pg(pid)


def _has_word_match(q: str, s: str) -> bool:
    start = 0
    while True:
        idx = s.find(q, start)
        if idx < 0:
            return False
        if idx == 0 or s[idx - 1] in _WORD_SEPS or s[idx - 1].isspace():
            return True
        start = idx + 1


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
        elif _has_word_match(q, s):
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
        import json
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
    import math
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


def _unix_peer_ok(sock) -> bool:
    """Only talk to a same-uid peer (SO_PEERCRED), so a foreign socket cannot feed us fake tabs/actions."""
    import socket
    import struct
    if not hasattr(socket, "SO_PEERCRED"):
        return True
    try:
        _pid, uid, _gid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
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
    import json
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
    raw = run_child([hyprctl, "-j", "clients"], max(0.01, min(CHILD_TIMEOUT, deadline - time.monotonic() - 0.02)))
    if not raw:
        return []
    import json
    try:
        clients = json.loads(raw)
    except ValueError:
        return []
    hits = []
    for c in clients if isinstance(clients, list) else []:
        if not isinstance(c, dict) or c.get("mapped") is False:
            continue
        title, cls = str(c.get("title") or ""), str(c.get("class") or "")
        addr = str(c.get("address") or "")
        if len(addr) <= 2 or addr[:2] != "0x" or not all(ch in _HEX_CHARS for ch in addr[2:]):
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
                     "{{playerName}}\t{{status}}\t{{xesam:title}}\t{{xesam:artist}}\t{{playerInstance}}"],
                    max(0.01, min(CHILD_TIMEOUT, deadline - time.monotonic() - 0.02)))
    if not out:
        return []
    q = query.strip().lower()
    hits = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        name, status, title, artist, inst = (p.strip() for p in parts[:5])
        if not (1 <= len(inst) <= 96 and all(ch in _INST_CHARS for ch in inst)):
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
    cfg_path = os.path.join(config_home(), "macbar", "spotlight-content.json")
    try:
        with open(cfg_path, encoding="utf-8") as f:
            raw = f.read()
        import json
        dirs = json.loads(raw).get("contentDirs")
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
    if len(q) < 3:
        return []
    rg = which("rg")
    if not rg:
        return []
    dirs = content_dirs()
    if not dirs:
        return []
    cmd = [rg, "--no-heading", "--with-filename", "--line-number", "--ignore-case", "--fixed-strings", "--null",
           "--max-count", "1", "--max-filesize", "1M", "--max-depth", "6", "--max-columns", "300", "--max-columns-preview",
           "--threads", "2", "--no-messages"]
    for ext in CONTENT_EXTS:
        cmd += ["-g", "*." + ext]
    cmd += ["--", q] + dirs
    # BUG-127: honour the caller's budget (e.g. shell_ai_core passes budget=1.0), leaving 20 ms for teardown.
    # For Spotlight's default PROVIDER_BUDGET=0.15 this stays <= 0.13 s.
    timeout = max(0.01, deadline - time.monotonic() - 0.02)
    home = os.path.expanduser("~")
    hits = []
    for line in run_child(cmd, timeout).split("\n")[:40]:
        if not line:
            continue
        # --null puts a NUL between the file name and "line:text", so a path containing a colon still parses.
        if "\0" in line:
            path, rest = line.split("\0", 1)
            lineno, sep, text = rest.partition(":")
            if not sep or not lineno.isdigit():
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
        if out:
            import json
            sys.stdout.write(json.dumps(out, separators=(",", ":")))
        else:
            sys.stdout.write("[]")
        sys.stdout.flush()
        os._exit(0)                     # do not wait for a provider thread that missed its deadline
    sys.stdout.write("[]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
