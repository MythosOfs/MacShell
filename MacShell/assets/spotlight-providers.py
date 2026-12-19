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


def _run_child_status(cmd: list[str], timeout: float = CHILD_TIMEOUT) -> tuple[str, bool]:
    """Run cmd, return (stdout, timed_out). Never raises."""
    proc = _spawn_capture(cmd)
    if proc is None:
        return "", False
    pid, r_fd = proc
    with _children_lock:
        _children.add(pid)
    chunks: list[bytes] = []
    timed_out = False
    deadline = time.monotonic() + max(0.0, timeout)
    try:
        poller = select.poll()
        poller.register(r_fd, select.POLLIN)
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                timed_out = True
                _kill_pg(pid)
                break
            ev = poller.poll(int(rem * 1000) + 1)
            if not ev:
                timed_out = True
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
    return b"".join(chunks).decode("utf-8", errors="replace"), timed_out


def run_child(cmd: list[str], timeout: float = CHILD_TIMEOUT) -> str:
    """Run cmd, return stdout (partial output on timeout). Never raises."""
    return _run_child_status(cmd, timeout)[0]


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


# ── Daemon-side provider caches (AI2-PERF-001) ──────────────────────────────

_CACHE_LOCK = threading.Lock()
_BOOKMARKS_CACHE: dict[str, tuple[tuple[int, int, int], list[tuple[str, str, str]]]] = {}
_HISTORY_LOCK = threading.Lock()
_HISTORY_CACHE: dict[str, tuple[tuple[int, int, int], object]] = {}
_ATEXIT_REGISTERED = False
_TTL_CACHE: dict[str, tuple[tuple, float, list]] = {}
_DEFAULT_TTL_SEC = 0.5


def _provider_ttl() -> float:
    raw = os.environ.get("MACSHELL_SPOTLIGHT_TTL_MS")
    if raw is not None:
        try:
            return max(0.0, min(60.0, float(raw) / 1000.0))
        except ValueError:
            pass
    return _DEFAULT_TTL_SEC


def _close_caches() -> None:
    with _HISTORY_LOCK:
        for _key, con in list(_HISTORY_CACHE.values()):
            try:
                con.close()
            except Exception:
                pass
        _HISTORY_CACHE.clear()
    with _CACHE_LOCK:
        _BOOKMARKS_CACHE.clear()
        _TTL_CACHE.clear()


def _bin_stat_key(binary: str, env_sig: str) -> tuple:
    try:
        st = os.stat(binary)
        return (binary, st.st_ino, st.st_size, st.st_mtime_ns, env_sig)
    except OSError:
        return (binary, 0, 0, 0, env_sig)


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
        st = os.stat(path)
        if st.st_size > 32 * 1024 * 1024:
            return []
        stat_key = (st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        with _CACHE_LOCK:
            _BOOKMARKS_CACHE.pop(path, None)
        return []
    with _CACHE_LOCK:
        cached = _BOOKMARKS_CACHE.get(path)
    entries: list[tuple[str, str, str]] | None = cached[1] if (cached and cached[0] == stat_key) else None
    if entries is None:
        try:
            import json
            with open(path, encoding="utf-8") as f:
                data = json.loads(f.read())
        except (OSError, ValueError):
            return []
        from urllib.parse import urlsplit
        parsed: list[tuple[str, str, str]] = []
        stack = [r for r in (data.get("roots") or {}).values() if isinstance(r, dict)]
        completed = True
        while stack:
            if time.monotonic() >= deadline:
                completed = False
                break
            node = stack.pop()
            if node.get("type") == "folder":
                stack.extend(c for c in node.get("children") or [] if isinstance(c, dict))
                continue
            url = web_url(str(node.get("url") or ""))
            if not url:
                continue
            parsed.append((url, urlsplit(url).netloc, str(node.get("name") or "")))
        entries = parsed
        if completed:
            with _CACHE_LOCK:
                if len(_BOOKMARKS_CACHE) >= 4:
                    _BOOKMARKS_CACHE.clear()
                _BOOKMARKS_CACHE[path] = (stat_key, entries)
    hits: list[dict] = []
    for url, netloc, name in entries:
        sc = match_score(query, name, netloc, url)
        if sc:
            hits.append({"kind": "bookmark", "title": name or url, "sub": netloc,
                         "score": sc + 6, "action": {"type": "url", "url": url}})
    return hits


def history_db_uri(path: str) -> str:
    # immutable=1: no locks, no journal/WAL reads, so a running Helium (which keeps History locked) never blocks us
    # and we never touch its files. A page the browser is writing at this instant may be missing; that is fine here.
    from urllib.parse import quote
    return "file:" + quote(str(path)) + "?mode=ro&immutable=1"


def provide_history(query: str, deadline: float) -> list[dict]:
    path = os.path.join(helium_dir(), "History")
    try:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            return []
        stat_key = (st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        with _HISTORY_LOCK:
            old = _HISTORY_CACHE.pop(path, None)
            if old:
                try:
                    old[1].close()
                except Exception:
                    pass
        return []
    q = query.strip()
    if len(q) < 2:
        return []
    import math
    import sqlite3
    from urllib.parse import urlsplit
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with _HISTORY_LOCK:
        cached = _HISTORY_CACHE.get(path)
        con = cached[1] if (cached and cached[0] == stat_key) else None
        if con is None:
            if cached:
                try:
                    cached[1].close()
                except Exception:
                    pass
                _HISTORY_CACHE.pop(path, None)
            try:
                con = sqlite3.connect(history_db_uri(path), uri=True, timeout=0, check_same_thread=False)
            except sqlite3.Error:
                return []
            if len(_HISTORY_CACHE) >= 4:
                for _k, old_con in list(_HISTORY_CACHE.values()):
                    try:
                        old_con.close()
                    except Exception:
                        pass
                _HISTORY_CACHE.clear()
            _HISTORY_CACHE[path] = (stat_key, con)
            global _ATEXIT_REGISTERED
            if not _ATEXIT_REGISTERED:
                import atexit
                atexit.register(_close_caches)
                _ATEXIT_REGISTERED = True
        try:
            con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 2000)
            rows = con.execute(
                "SELECT url, title, visit_count, last_visit_time FROM urls "
                "WHERE hidden = 0 AND (title LIKE ? ESCAPE '\\' OR url LIKE ? ESCAPE '\\') "
                "ORDER BY visit_count DESC, last_visit_time DESC LIMIT 40", (like, like)).fetchall()
        except sqlite3.Error:
            _HISTORY_CACHE.pop(path, None)
            try:
                con.close()
            except Exception:
                pass
            return []
        finally:
            try:
                con.set_progress_handler(None, 0)
            except sqlite3.Error:
                pass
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
    ttl = _provider_ttl()
    bin_key = _bin_stat_key(hyprctl, os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", ""))
    rows: list[tuple[str, str, str, int]] | None = None
    now = time.monotonic()
    if ttl > 0:
        with _CACHE_LOCK:
            cached = _TTL_CACHE.get("windows")
            if cached and cached[0] == bin_key and now < cached[1]:
                rows = cached[2]
    if rows is None:
        raw, timed_out = _run_child_status([hyprctl, "-j", "clients"],
                                           max(0.01, min(CHILD_TIMEOUT, deadline - time.monotonic() - 0.02)))
        parsed: list[tuple[str, str, str, int]] = []
        if raw:
            import json
            try:
                clients = json.loads(raw)
            except ValueError:
                clients = []
            for c in clients if isinstance(clients, list) else []:
                if not isinstance(c, dict) or c.get("mapped") is False:
                    continue
                title, cls = str(c.get("title") or ""), str(c.get("class") or "")
                addr = str(c.get("address") or "")
                if len(addr) <= 2 or addr[:2] != "0x" or not all(ch in _HEX_CHARS for ch in addr[2:]):
                    continue
                ws = c.get("workspace") if isinstance(c.get("workspace"), dict) else {}
                ws_id = ws.get("id") if isinstance(ws.get("id"), int) else 0
                parsed.append((title, cls, addr, ws_id))
        rows = parsed
        if not timed_out and ttl > 0:
            with _CACHE_LOCK:
                _TTL_CACHE["windows"] = (bin_key, time.monotonic() + ttl, rows)
    hits = []
    for title, cls, addr, ws_id in rows:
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
    ttl = _provider_ttl()
    bin_key = _bin_stat_key(playerctl, os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""))
    rows: list[tuple[str, str, str, str, str]] | None = None
    now = time.monotonic()
    if ttl > 0:
        with _CACHE_LOCK:
            cached = _TTL_CACHE.get("media")
            if cached and cached[0] == bin_key and now < cached[1]:
                rows = cached[2]
    if rows is None:
        out, timed_out = _run_child_status(
            [playerctl, "-a", "metadata", "--format",
             "{{playerName}}\t{{status}}\t{{xesam:title}}\t{{xesam:artist}}\t{{playerInstance}}"],
            max(0.01, min(CHILD_TIMEOUT, deadline - time.monotonic() - 0.02)))
        parsed: list[tuple[str, str, str, str, str]] = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) < 5:
                continue
            name, status, title, artist, inst = (p.strip() for p in parts[:5])
            if not (1 <= len(inst) <= 96 and all(ch in _INST_CHARS for ch in inst)):
                continue
            parsed.append((name, status, title, artist, inst))
        rows = parsed
        if not timed_out and ttl > 0:
            with _CACHE_LOCK:
                _TTL_CACHE["media"] = (bin_key, time.monotonic() + ttl, rows)
    q = query.strip().lower()
    hits = []
    for name, status, title, artist, inst in rows:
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


def _try_inline_provider(name: str, query: str, deadline: float) -> list[dict] | None:
    """Answer directly in-thread when cached or trivially empty, avoiding duplicate stat/which and thread spawn."""
    now = time.monotonic()
    if name == "windows":
        hyprctl = which("hyprctl")
        if not hyprctl:
            return []
        bin_key = _bin_stat_key(hyprctl, os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", ""))
        with _CACHE_LOCK:
            cached = _TTL_CACHE.get("windows")
            rows = cached[2] if (cached and cached[0] == bin_key and now < cached[1]) else None
        if rows is None:
            return None
        hits = []
        for title, cls, addr, ws_id in rows:
            sc = match_score(query, title, cls)
            if sc:
                hits.append({"kind": "window", "title": title or cls, "sub": cls + (f" · Desktop {ws_id}" if ws_id > 0 else ""),
                             "score": sc + 10, "action": {"type": "window", "address": addr, "workspace": ws_id, "class": cls}})
        return hits
    if name == "media":
        playerctl = which("playerctl")
        if not playerctl:
            return []
        bin_key = _bin_stat_key(playerctl, os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""))
        with _CACHE_LOCK:
            cached = _TTL_CACHE.get("media")
            rows = cached[2] if (cached and cached[0] == bin_key and now < cached[1]) else None
        if rows is None:
            return None
        q = query.strip().lower()
        hits = []
        for pname, status, title, artist, inst in rows:
            sc = match_score(q, title, artist, pname)
            if not sc and any(q == w or (len(q) >= 3 and w.startswith(q)) for w in MEDIA_WORDS):
                sc = 70
            if sc:
                playing = status.lower() == "playing"
                hits.append({"kind": "media", "title": title or pname,
                             "sub": " · ".join(x for x in (artist, pname.capitalize(), "Playing" if playing else status) if x),
                             "score": sc + 8 + (4 if playing else 0), "playing": playing,
                             "action": {"type": "media", "player": inst, "op": "play-pause"}})
        return hits
    if name == "bookmarks":
        path = os.path.join(helium_dir(), "Bookmarks")
        try:
            st = os.stat(path)
            if st.st_size > 32 * 1024 * 1024:
                return []
            stat_key = (st.st_ino, st.st_size, st.st_mtime_ns)
        except OSError:
            return []
        with _CACHE_LOCK:
            cached = _BOOKMARKS_CACHE.get(path)
            entries = cached[1] if (cached and cached[0] == stat_key) else None
        if entries is None:
            return None
        hits = []
        for url, netloc, bname in entries:
            sc = match_score(query, bname, netloc, url)
            if sc:
                hits.append({"kind": "bookmark", "title": bname or url, "sub": netloc,
                             "score": sc + 6, "action": {"type": "url", "url": url}})
        return hits
    if name == "history":
        if len(query.strip()) < 2:
            return []
        path = os.path.join(helium_dir(), "History")
        try:
            st = os.stat(path)
            stat_key = (st.st_ino, st.st_size, st.st_mtime_ns)
        except OSError:
            return []
        with _HISTORY_LOCK:
            cached = _HISTORY_CACHE.get(path)
            has_cached = bool(cached and cached[0] == stat_key)
        return provide_history(query, deadline) if has_cached else None
    if name == "tabs":
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        return [] if (not runtime or not os.path.exists(os.path.join(runtime, "macshell-helium-audio.sock"))) else None
    if name == "content":
        return [] if (len(query.strip()) < 3 or not content_dirs()) else None
    return None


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

    async_names: list[str] = []
    for n in names:
        try:
            fast = _try_inline_provider(n, query, deadline)
        except Exception:
            fast = []
        if fast is not None:
            results[n] = fast
        else:
            async_names.append(n)

    if async_names:
        threads = [threading.Thread(target=worker, args=(n,), daemon=True) for n in async_names]
        for t in threads:
            t.start()
        for t in threads:
            t.join(max(0.0, deadline + 0.02 - time.monotonic()))
    hits = [h for n in names for h in results.get(n, [])]
    return rank(hits)


# ── persistent query daemon (AI-PERF-008) ───────────────────────────────────

def _daemon_socket_path() -> str:
    for key in ("MACSHELL_SPOTLIGHT_DAEMON_SOCKET", "MACSHELL_SPOTLIGHT_PROVIDERS_SOCKET",
                "MACSHELL_SPOTLIGHT_SOCKET", "MACSHELL_SEARCH_DAEMON_SOCKET"):
        value = os.environ.get(key)
        if value:
            return os.path.abspath(value)
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(base, "macbar", "run", "spotlight-providers.sock")
    if len(path.encode()) > 100:
        import hashlib
        path = os.path.join("/tmp", f"macshell-{os.getuid()}",
                            f"{hashlib.sha1(path.encode()).hexdigest()[:10]}-sp.sock")
    return path


def _daemon_idle() -> float:
    for key in ("MACSHELL_SPOTLIGHT_DAEMON_IDLE", "MACSHELL_SPOTLIGHT_IDLE", "MACSHELL_SEARCH_DAEMON_IDLE",
                "MACSHELL_DAEMON_IDLE"):
        raw = os.environ.get(key)
        if raw:
            try:
                return max(0.05, min(86400.0, float(raw)))
            except ValueError:
                pass
    return 60.0


def _client_idle() -> float:
    for key in ("MACSHELL_SPOTLIGHT_CLIENT_IDLE", "MACSHELL_CLIENT_IDLE"):
        raw = os.environ.get(key)
        if raw:
            try:
                return max(0.05, min(86400.0, float(raw)))
            except ValueError:
                pass
    return 600.0


def _daemon_connect(timeout: float = 30.0):
    import socket
    path = _daemon_socket_path()

    def connect_once():
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(path)
            return s
        except BaseException:
            try:
                s.close()
            except OSError:
                pass
            raise

    try:
        return connect_once()
    except OSError:
        pass
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, mode=0o700, exist_ok=True)
    import fcntl
    import subprocess
    with open(path + ".lock", "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return connect_once()
        except OSError:
            pass
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        subprocess.Popen([sys.executable, "-B", os.path.abspath(__file__), "serve"], env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
        deadline = time.monotonic() + 5.0
        last_error = None
        while time.monotonic() < deadline:
            try:
                return connect_once()
            except OSError as error:
                last_error = error
                time.sleep(0.01)
        raise OSError(f"spotlight daemon did not start: {last_error}")


def _sock_roundtrip(sock, req: dict, timeout: float = 30.0):
    import json
    sock.settimeout(timeout)
    sock.sendall(json.dumps(req, separators=(",", ":")).encode("utf-8") + b"\n")
    buf = b""
    while b"\n" not in buf and len(buf) < 4 * 1024 * 1024:
        chunk = sock.recv(65536)
        if not chunk:
            break
        buf += chunk
    if not buf:
        raise OSError("empty daemon response")
    resp = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", errors="replace"))
    if not isinstance(resp, dict) or not resp.get("ok"):
        raise RuntimeError(str((resp or {}).get("error") if isinstance(resp, dict) else "daemon error"))
    return resp.get("result")


def _daemon_call(req: dict, timeout: float = 30.0):
    last_err = None
    for _attempt in range(2):
        s = _daemon_connect(timeout=timeout)
        try:
            return _sock_roundtrip(s, req, timeout=timeout)
        except (OSError, ValueError) as err:
            last_err = err
        finally:
            try:
                s.close()
            except OSError:
                pass
    raise OSError(f"spotlight daemon call failed: {last_err}")


def client_loop() -> int:
    """Persistent stdin/stdout NDJSON client for SpotlightContent.qml (AI2-PERF-001: 0 forks per keystroke)."""
    import json
    sys.stdout.write('{"type":"ready"}\n')
    sys.stdout.flush()
    idle = _client_idle()
    sock = None
    pending = b""
    quiet_since = time.monotonic()

    def drop_sock() -> None:
        nonlocal sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
            sock = None

    def call_daemon(req: dict, timeout: float = 30.0):
        nonlocal sock
        last_err = None
        for _ in range(2):
            if sock is None:
                sock = _daemon_connect(timeout=timeout)
            try:
                return _sock_roundtrip(sock, req, timeout=timeout)
            except (OSError, ValueError) as err:
                last_err = err
                drop_sock()
        raise OSError(f"daemon unavailable: {last_err}")

    def emit(obj: dict) -> None:
        sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
        sys.stdout.flush()

    try:
        while True:
            now = time.monotonic()
            rem = (quiet_since + idle) - now
            if rem <= 0:
                return 0
            ready, _, _ = select.select([0], [], [], rem)
            if not ready:
                return 0
            data = os.read(0, 65536)
            if not data:
                return 0
            quiet_since = time.monotonic()
            *lines, pending = (pending + data).split(b"\n")
            for line in lines:
                if not line.strip():
                    continue
                try:
                    req = json.loads(line.decode("utf-8", errors="replace"))
                except ValueError:
                    emit({"ok": False, "error": "bad request"})
                    continue
                if not isinstance(req, dict):
                    emit({"ok": False, "error": "bad request"})
                    continue
                req_id = req.get("id", 0)
                op = req.get("op") or req.get("cmd")
                if op == "ping":
                    emit({"id": req_id, "ok": True, "result": {"pong": True}})
                elif op == "stop":
                    drop_sock()
                    _daemon_stop()
                    emit({"id": req_id, "ok": True, "result": {"stopped": True}})
                elif op == "search":
                    query = str(req.get("query") or "")[:200]
                    try:
                        out = call_daemon({"op": "search", "query": query})
                    except Exception:
                        try:
                            out = search(query)
                        except Exception as err:
                            emit({"id": req_id, "ok": False, "error": str(err)})
                            continue
                    emit({"id": req_id, "ok": True, "result": out if isinstance(out, list) else []})
                else:
                    emit({"id": req_id, "ok": False, "error": "unsupported request"})
    finally:
        drop_sock()
        kill_children()
        _close_caches()


def serve() -> int:
    import fcntl
    import json
    import signal
    import socket
    path = _daemon_socket_path()
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, mode=0o700, exist_ok=True)
    try:
        dir_info = os.lstat(directory)
        if not stat.S_ISDIR(dir_info.st_mode) or dir_info.st_uid != os.getuid():
            return 1
    except OSError:
        return 1
    # AI2-BUG-003: serialize bind/probe on a separate bind-lock (never the client's .lock) and publish the socket
    # only after chmod(0600) + listen(64) via atomic os.replace when sun_path permits.
    bind_lock = open(path + ".bind.lock", "a+", encoding="utf-8")
    srv = None
    bound_inode = None
    tmp_path = None
    try:
        fcntl.flock(bind_lock.fileno(), fcntl.LOCK_EX)
        if os.path.lexists(path):
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.settimeout(0.2)
                probe.connect(path)
                return 0                    # another daemon already serves this socket
            except OSError:
                try:
                    info = os.lstat(path)
                    if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
                        os.unlink(path)
                except OSError:
                    return 1
            finally:
                probe.close()
        candidate_tmp = f"{path}.t{os.getpid()}"
        use_atomic = len(candidate_tmp.encode("utf-8")) <= 100
        bind_target = candidate_tmp if use_atomic else path
        if use_atomic and os.path.lexists(candidate_tmp):
            try:
                os.unlink(candidate_tmp)
            except OSError:
                use_atomic = False
                bind_target = path
        old_umask = os.umask(0o177)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(bind_target)           # 0600 from creation, never world-connectable in between
        except OSError:
            srv.close()
            srv = None
            return 1
        finally:
            os.umask(old_umask)
        if use_atomic:
            tmp_path = candidate_tmp
        try:
            os.chmod(bind_target, 0o600)
            srv.listen(64)
            srv.setblocking(False)
            if use_atomic:
                os.replace(candidate_tmp, path)
                tmp_path = None
            bound_inode = os.lstat(path).st_ino
        except OSError:
            srv.close()
            srv = None
            return 1
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        try:
            fcntl.flock(bind_lock.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        bind_lock.close()

    idle = _daemon_idle()
    stop = threading.Event()
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_r, False)
    os.set_blocking(wake_w, False)

    def wake() -> None:
        try:
            os.write(wake_w, b"\x01")
        except OSError:
            pass

    in_flight = [0]
    active_lock = threading.Lock()
    conns: set = set()
    threads: set[threading.Thread] = set()
    last = [time.monotonic()]

    def on_signal(_sig, _frame):
        stop.set()
        wake()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    def handle(conn) -> None:
        cur_thread = threading.current_thread()
        try:
            conn.settimeout(max(1.0, min(30.0, idle + 5.0)))
            buf = b""
            while not stop.is_set():
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                if len(buf) > 4 * 1024 * 1024:
                    break
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    want_stop = False
                    with active_lock:
                        in_flight[0] += 1
                        last[0] = time.monotonic()
                    try:
                        try:
                            req = json.loads(line.decode("utf-8", errors="replace"))
                        except ValueError:
                            resp = {"ok": False, "error": "bad request"}
                        else:
                            req = req if isinstance(req, dict) else {}
                            op = req.get("op") or req.get("cmd")
                            if op in ("stop", "shutdown"):
                                resp = {"ok": True, "result": {"stopped": True}}
                                want_stop = True
                            elif op == "ping":
                                resp = {"ok": True, "result": {"pong": True}}
                            elif op == "search":
                                try:
                                    resp = {"ok": True, "result": search(str(req.get("query") or "")[:200])}
                                except Exception as error:
                                    resp = {"ok": False, "error": str(error)}
                            else:
                                resp = {"ok": False, "error": "unsupported request"}
                        # AI2-BUG-003: flush reply BEFORE stop.set() so stop callers never hit EOF / JSONDecodeError.
                        try:
                            conn.sendall(json.dumps(resp, separators=(",", ":")).encode("utf-8") + b"\n")
                            if want_stop:
                                try:
                                    conn.shutdown(socket.SHUT_WR)
                                except OSError:
                                    pass
                        except OSError:
                            if want_stop:
                                stop.set()
                                wake()
                            return
                        if want_stop:
                            stop.set()
                            wake()
                            return
                    finally:
                        with active_lock:
                            in_flight[0] -= 1
                            last[0] = time.monotonic()
        finally:
            with active_lock:
                conns.discard(conn)
                threads.discard(cur_thread)
                last[0] = time.monotonic()
            try:
                conn.close()
            except OSError:
                pass

    try:
        while not stop.is_set():
            with active_lock:
                busy = in_flight[0] > 0
                remaining = idle - (time.monotonic() - last[0])
            if remaining <= 0 and not busy:
                break
            timeout = 0.5 if busy else max(0.01, min(1.0, remaining))
            try:
                ready, _, _ = select.select([srv, wake_r], [], [], timeout)
            except (OSError, ValueError):
                break
            if wake_r in ready:
                try:
                    os.read(wake_r, 1024)
                except OSError:
                    pass
                if stop.is_set():
                    break
            if srv not in ready:
                if not os.path.exists(path):
                    break
                continue
            try:
                conn, _ = srv.accept()
            except (BlockingIOError, InterruptedError):
                continue
            except OSError:
                break
            if not _unix_peer_ok(conn):
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            t = threading.Thread(target=handle, args=(conn,), daemon=True)
            with active_lock:
                conns.add(conn)
                threads.add(t)
                last[0] = time.monotonic()
            t.start()
    finally:
        stop.set()
        try:
            srv.close()
        except OSError:
            pass
        # Wake idle persistent clients and wait briefly for active handlers to finish sending responses.
        with active_lock:
            open_conns = list(conns)
            live_threads = list(threads)
        for c in open_conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        join_deadline = time.monotonic() + 1.0
        for t in live_threads:
            rem = join_deadline - time.monotonic()
            if rem <= 0:
                break
            t.join(timeout=rem)
        for fd in (wake_r, wake_w):
            try:
                os.close(fd)
            except OSError:
                pass
        kill_children()
        _close_caches()
        if bound_inode is not None:
            try:
                info = os.lstat(path)
                if stat.S_ISSOCK(info.st_mode) and info.st_ino == bound_inode:
                    os.unlink(path)
            except OSError:
                pass
    return 0


def _daemon_stop() -> None:
    path = _daemon_socket_path()
    try:
        import socket
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.5)
        try:
            s.connect(path)
            s.sendall(b'{"op":"stop"}\n')
            try:
                s.recv(4096)
            except OSError:
                pass
        finally:
            s.close()
    except Exception:
        pass


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "serve":
        return serve()
    if len(argv) >= 2 and argv[1] == "client":
        return client_loop()
    if len(argv) >= 3 and argv[1] == "search":
        query = argv[2][:200]
        try:
            out = _daemon_call({"op": "search", "query": query})
        except Exception:
            try:
                out = search(query)
            finally:
                kill_children()
        if out:
            import json
            sys.stdout.write(json.dumps(out, separators=(",", ":")))
        else:
            sys.stdout.write("[]")
        sys.stdout.flush()
        os._exit(0)                     # do not wait for a provider thread that missed its deadline
    if len(argv) >= 2 and argv[1] == "stop":
        _daemon_stop()
        return 0
    sys.stdout.write("[]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
