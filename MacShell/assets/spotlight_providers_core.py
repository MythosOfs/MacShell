#!/usr/bin/env python3
"""Core implementation for MacShell Spotlight providers daemon and in-memory trigram content index.

Loaded lazily by the thin CLI wrapper `spotlight-providers.py` (client mode emits {"type":"ready"} before
importing this module or json).
"""

from __future__ import annotations

from array import array
from bisect import bisect_left
from collections import OrderedDict
import os
from operator import itemgetter
import select
import stat
import struct
import sys
import threading
import time

PROVIDER_BUDGET = 0.15          # seconds per provider (they run in parallel)
CHILD_TIMEOUT = 0.13            # child processes must end before the budget so none outlives the script
CHILD_STDOUT_MAX = 4 * 1024 * 1024  # hard cap for captured stdout (noisy children cannot OOM us)
CHILD_REAP_GRACE = 0.25         # bounded waitpid grace before SIGKILL, then one last short poll
MAX_PER_KIND = 3
MAX_TOTAL = 8
CONTENT_EXTS = ("md", "markdown", "txt", "org", "rst", "tex")
DEFAULT_CONTENT_DIRS = ("~/Documents", "~/Notes")
CLIENT_MAX_LINE_BYTES = 1 * 1024 * 1024
DAEMON_MAX_LINE_BYTES = 4 * 1024 * 1024
HYPR_MAX_PENDING_BYTES = 512 * 1024

_TRIGRAM_ITEM_BYTES = 4         # array('I') item size
_TRIGRAM_KEY_OVERHEAD = 192     # dict entry + 3-char str + array('I') header
_FILE_ENTRY_OVERHEAD = 160      # tuple + path_to_idx entry estimate

_ENTRY_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spotlight-providers.py")

_WORD_SEPS = frozenset(" \t\r\n/._-:|·—")
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_INST_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-")

_children: set[int] = set()
_children_lock = threading.Lock()

_VEC_ACCEL = {"key": None, "loaded": False, "lib": None, "functions": None}
_VEC_ACCEL_LOCK = threading.Lock()


_AI_CORE = None


def _ai_core():
    global _AI_CORE
    if _AI_CORE is None:
        try:
            import importlib.util
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_core.py")
            existing = sys.modules.get("macshell_ai_core")
            if existing is not None and getattr(existing, "__file__", None) == path:
                _AI_CORE = existing
            else:
                spec = importlib.util.spec_from_file_location("macshell_ai_core", path)
                if spec is None or spec.loader is None:
                    raise RuntimeError("ai_core.py not found next to spotlight_providers_core.py")
                mod = importlib.util.module_from_spec(spec)
                old = sys.dont_write_bytecode
                sys.dont_write_bytecode = True
                try:
                    spec.loader.exec_module(mod)
                finally:
                    sys.dont_write_bytecode = old
                sys.modules["macshell_ai_core"] = mod
                _AI_CORE = mod
        except (OSError, ImportError, RuntimeError):
            return None
    return _AI_CORE


def _vec_accel_reset() -> None:
    with _VEC_ACCEL_LOCK:
        _VEC_ACCEL.update(key=None, loaded=False, lib=None, functions=None)


def _vec_accel():
    cache = _VEC_ACCEL
    with _VEC_ACCEL_LOCK:
        ai = _ai_core()
        if ai is None:
            return None
        override = ai.vec_accel_env()
        if cache["loaded"] and cache["key"] == override:
            return cache["functions"]
        functions = None
        lib = None
        for path in ai.vec_accel_candidates():
            if not os.path.isfile(path):
                continue
            try:
                import ctypes
                loaded = ctypes.CDLL(path)
            except (OSError, ImportError):
                continue
            funcs = {}
            fn = getattr(loaded, "intersect_u32_sorted", None)
            if fn is not None:
                fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                               ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
                fn.restype = ctypes.c_size_t
                funcs["intersect_u32_sorted"] = fn
            fn = getattr(loaded, "extract_ascii_trigrams_u32", None)
            if fn is not None:
                fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
                fn.restype = ctypes.c_size_t
                funcs["extract_ascii_trigrams_u32"] = fn
            fn = getattr(loaded, "build_trigram_csr_ascii", None)
            if fn is not None:
                fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
                               ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                               ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
                fn.restype = ctypes.c_int
                funcs["build_trigram_csr_ascii"] = fn
            fn = getattr(loaded, "bigram_tokens_ascii", None)
            if fn is not None:
                fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
                fn.restype = ctypes.c_size_t
                funcs["bigram_tokens_ascii"] = fn
            lib = loaded
            functions = funcs
            break
        cache.update(key=override, loaded=True, lib=lib, functions=functions)
        return functions


def _make_wake_pipe() -> tuple[int, int]:
    if hasattr(os, "pipe2"):
        return os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    r_fd, w_fd = os.pipe()
    os.set_blocking(r_fd, False)
    os.set_blocking(w_fd, False)
    return r_fd, w_fd


def _wake_ctl(ctl: dict) -> None:
    with ctl["lock"]:
        w_fd = ctl["wake_w"]
        if w_fd >= 0:
            try:
                os.write(w_fd, b"\x01")
            except OSError:
                pass


def _close_ctl(ctl: dict) -> None:
    with ctl["lock"]:
        for k in ("wake_r", "wake_w"):
            fd = ctl[k]
            if fd >= 0:
                ctl[k] = -1
                try:
                    os.close(fd)
                except OSError:
                    pass


def _kill_pg(pid: int) -> None:
    """Kill the whole process group (a shell wrapper may have spawned the real tool)."""
    try:
        os.killpg(pid, 9)
    except OSError:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


_WHICH_CACHE: dict[tuple[str, str], str] = {}
_WHICH_LOCK = threading.Lock()


def which(name: str) -> str:
    """Full path of a command on PATH, or '' (cached keyed by PATH)."""
    path_env = os.environ.get("PATH") or os.defpath
    key = (name, path_env)
    with _WHICH_LOCK:
        cached = _WHICH_CACHE.get(key)
    if cached is not None:
        return cached
    found = ""
    for d in path_env.split(os.pathsep):
        if not d:
            continue
        p = os.path.join(d, name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            found = p
            break
    with _WHICH_LOCK:
        if len(_WHICH_CACHE) >= 64:
            _WHICH_CACHE.clear()
        _WHICH_CACHE[key] = found
    return found


def _safe_req_id(val):
    """Allow only int (excluding bool) or str (max 64 chars); otherwise None."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        return val[:64]
    return None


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


def _reap_child(pid: int, grace: float = CHILD_REAP_GRACE) -> None:
    """Reap pid without ever blocking forever: WNOHANG loop, SIGKILL fallback."""
    deadline = time.monotonic() + max(0.0, grace)
    killed = False
    while True:
        try:
            wpid, _status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return
        if wpid == pid:
            return
        if not killed and time.monotonic() >= deadline:
            _kill_pg(pid)
            killed = True
            deadline = time.monotonic() + max(0.0, grace)
        elif killed and time.monotonic() >= deadline:
            # Child ignored SIGKILL (or is stuck in uninterruptible sleep): do not
            # block the provider path; the zombie is reclaimed by the next call.
            return
        time.sleep(0.002)


def _run_child_status(cmd: list[str], timeout: float = CHILD_TIMEOUT) -> tuple[str, bool]:
    """Run cmd, return (stdout, timed_out). Never raises."""
    proc = _spawn_capture(cmd)
    if proc is None:
        return "", False
    pid, r_fd = proc
    with _children_lock:
        _children.add(pid)
    chunks: list[bytes] = []
    total = 0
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
            room = CHILD_STDOUT_MAX - total
            if len(data) >= room:
                chunks.append(data[:room])
                total = CHILD_STDOUT_MAX
                # Hard cap reached: stop reading (the pipe would only grow our
                # heap) and tear the group down.
                _kill_pg(pid)
                break
            chunks.append(data)
            total += len(data)
    finally:
        try:
            os.close(r_fd)
        except OSError:
            pass
        with _children_lock:
            _children.discard(pid)
        _reap_child(pid)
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


def _score_fields(q: str, fields_low) -> int:
    """Score an already stripped/lowercased query against already lowercased fields."""
    if not q:
        return 0
    best = 0
    for s in fields_low:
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
        if len(words) > 1 and all(w in " ".join(fields_low) for w in words):
            best = 40
    return best


def match_score(query: str, *fields: str) -> int:
    """0 = no match. Whole-field 100, prefix 90, word start 75, substring 55, all words somewhere 40."""
    return _score_fields(query.strip().lower(), [(f or "").lower() for f in fields])


def web_url(url: str) -> str:
    """Only http(s) URLs are offered; javascript:, file:, chrome:// and friends are dropped."""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return url if parts.scheme in ("http", "https") and parts.netloc else ""


# ── Daemon-side provider caches ─────────────────────────────────────────────

_CACHE_LOCK = threading.Lock()
_BOOKMARKS_CACHE: dict[str, tuple[tuple[int, int, int], list[tuple[str, str, str, str, str, str]], dict[str, array] | None]] = {}
_HISTORY_LOCK = threading.Lock()
_HISTORY_CACHE: dict[str, tuple[tuple[int, int, int], object, list[tuple[str, str, int, str, str, str, str, int]], dict[str, array] | None]] = {}
_HISTORY_QUERY_CACHE: OrderedDict[tuple[str, tuple[int, int, int], str], list[dict]] = OrderedDict()
_HISTORY_QUERY_CACHE_MAX = 64
_ATEXIT_REGISTERED = False
_TTL_CACHE: dict[str, tuple[tuple, float, list]] = {}
_DEFAULT_TTL_SEC = 0.5
_MEDIA_DEFAULT_TTL_SEC = 2.0
_CLOSING = False
_CONTENT_DIRS_CACHE: tuple | None = None
_HOME_REAL_CACHE: tuple[str, str] | None = None


def _provider_ttl(default: float = _DEFAULT_TTL_SEC) -> float:
    raw = os.environ.get("MACSHELL_SPOTLIGHT_TTL_MS")
    if raw is not None:
        try:
            return max(0.0, min(60.0, float(raw) / 1000.0))
        except ValueError:
            pass
    return default


def _close_caches() -> None:
    global _CLOSING, _CONTENT_DIRS_CACHE, _HOME_REAL_CACHE
    _CLOSING = True
    _stop_hypr_watcher()
    with _HISTORY_LOCK:
        for value in list(_HISTORY_CACHE.values()):
            try:
                value[1].close()
            except Exception:
                pass
        _HISTORY_CACHE.clear()
        _HISTORY_QUERY_CACHE.clear()
    _reap_spawned_daemons()
    with _CACHE_LOCK:
        _BOOKMARKS_CACHE.clear()
        _TTL_CACHE.clear()
        _CONTENT_DIRS_CACHE = None
        _HOME_REAL_CACHE = None
    with _WHICH_LOCK:
        _WHICH_CACHE.clear()
    with _MEDIA_REFRESH_LOCK:
        _MEDIA_REFRESH_STATE["running"] = False
    with _CONTENT_IDX_LOCK:
        old_state = _CONTENT_IDX["state"]
        _CONTENT_IDX["state"] = None
        _CONTENT_IDX["building_key"] = None
        _CONTENT_IDX["building"] = False
    if old_state is not None:
        _close_content_inotify(old_state)


def _reset_closing() -> None:
    global _CLOSING
    _CLOSING = False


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


_PROVIDER_TRIGRAM_TEXT_MAX = 8 * 1024 * 1024


def _ascii_trigram_keys(low: str) -> set[str]:
    if len(low) < 3:
        return set()
    funcs = _vec_accel() if len(low) >= 512 else None
    fn = funcs.get("extract_ascii_trigrams_u32") if funcs else None
    if fn is not None:
        try:
            raw = low.encode("ascii")
        except UnicodeEncodeError:
            raw = None
        if raw is not None:
            import ctypes
            src = ctypes.create_string_buffer(raw, len(raw))
            cap = min(len(raw) - 2, 65536)
            if cap > 0:
                out = array("I", [0]) * cap
                out_anchor = ctypes.c_char.from_buffer(out)
                n = int(fn(ctypes.c_void_p(ctypes.addressof(src)), len(raw),
                           ctypes.c_void_p(ctypes.addressof(out_anchor)), cap))
                size_max = (1 << (8 * ctypes.sizeof(ctypes.c_size_t))) - 1
                if n != size_max:
                    if n > cap:
                        cap = min(n, 1 << 21)
                        out = array("I", [0]) * cap
                        out_anchor = ctypes.c_char.from_buffer(out)
                        n = int(fn(ctypes.c_void_p(ctypes.addressof(src)), len(raw),
                                   ctypes.c_void_p(ctypes.addressof(out_anchor)), cap))
                    if n != size_max and n <= cap:
                        keys = set()
                        add = keys.add
                        for i in range(n):
                            code = out[i]
                            add(chr(code >> 14) + chr((code >> 7) & 127) + chr(code & 127))
                        return keys
    return {low[i:i + 3] for i in range(len(low) - 2)}


def _joined_trigram_index_csr(joined: list[str], fn) -> dict[str, array] | None:
    import ctypes
    n_docs = len(joined)
    if n_docs == 0:
        return {}
    raw = "".join(joined).encode("ascii")
    offs = array("I", [0]) * (n_docs + 1)
    pos = 0
    for i, text in enumerate(joined):
        pos += len(text)
        offs[i + 1] = pos
    src = ctypes.create_string_buffer(raw, max(1, len(raw)))
    src_ptr = ctypes.c_void_p(ctypes.addressof(src))
    off_anchor = ctypes.c_char.from_buffer(offs)
    off_ptr = ctypes.c_void_p(ctypes.addressof(off_anchor))
    nkeys = ctypes.c_size_t(0)
    npost = ctypes.c_size_t(0)
    rc = int(fn(src_ptr, len(raw), off_ptr, n_docs, None, None, None, 0, 0,
                ctypes.byref(nkeys), ctypes.byref(npost)))
    if rc not in (-2, 0):
        return None
    nk = int(nkeys.value)
    np = int(npost.value)
    if nk == 0:
        return {}
    keys = array("I", [0]) * nk
    key_off = array("I", [0]) * (nk + 1)
    posts = array("I", [0]) * np
    keys_anchor = ctypes.c_char.from_buffer(keys)
    key_off_anchor = ctypes.c_char.from_buffer(key_off)
    posts_anchor = ctypes.c_char.from_buffer(posts)
    rc = int(fn(src_ptr, len(raw), off_ptr, n_docs,
                ctypes.c_void_p(ctypes.addressof(keys_anchor)),
                ctypes.c_void_p(ctypes.addressof(key_off_anchor)),
                ctypes.c_void_p(ctypes.addressof(posts_anchor)),
                nk, np, ctypes.byref(nkeys), ctypes.byref(npost)))
    if rc != 0:
        return None
    result: dict[str, array] = {}
    for k in range(nk):
        code = keys[k]
        key = chr(code >> 14) + chr((code >> 7) & 127) + chr(code & 127)
        result[key] = posts[key_off[k]:key_off[k + 1]]
    return result


def _joined_trigram_index(joined: list[str]) -> dict[str, array] | None:
    total = 0
    ascii_only = True
    for text in joined:
        total += len(text)
        if total > _PROVIDER_TRIGRAM_TEXT_MAX:
            return None
        if ascii_only and not text.isascii():
            ascii_only = False
    funcs = _vec_accel() if joined and ascii_only and total >= 1024 else None
    fn = funcs.get("build_trigram_csr_ascii") if funcs else None
    if fn is not None:
        built = _joined_trigram_index_csr(joined, fn)
        if built is not None:
            return built
    buckets: dict[str, list[int]] = {}
    get = buckets.get
    for idx, text in enumerate(joined):
        for tg in {text[i:i + 3] for i in range(len(text) - 2)}:
            bucket = get(tg)
            if bucket is None:
                buckets[tg] = [idx]
            else:
                bucket.append(idx)
    return {tg: array("I", bucket) for tg, bucket in buckets.items()}


def _trigram_candidates(index: dict[str, array] | None, q_low: str) -> list[int] | array | None:
    if index is None:
        return None
    if any(ch.isspace() for ch in q_low):
        tokens = [p for p in q_low.split() if len(p) >= 3]
        if not tokens:
            return None
    else:
        if len(q_low) < 3:
            return None
        tokens = [q_low]
    lists = []
    seen: set[str] = set()
    for tok in tokens:
        for i in range(len(tok) - 2):
            tg = tok[i:i + 3]
            if tg in seen:
                continue
            seen.add(tg)
            bucket = index.get(tg)
            if not bucket:
                return []
            lists.append(bucket)
    if len(lists) == 1:
        return lists[0]
    first = lists[0]
    if all(bucket == first for bucket in lists[1:]):
        return first
    return _intersect_sorted_arrays(lists)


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
    fresh = cached is not None and cached[0] == stat_key
    entries: list[tuple[str, str, str, str, str, str]] | None = cached[1] if fresh else None
    trigrams: dict[str, array] | None = cached[2] if fresh else None
    if entries is None:
        try:
            import json
            with open(path, encoding="utf-8") as f:
                data = json.loads(f.read())
        except (OSError, ValueError):
            return []
        from urllib.parse import urlsplit
        parsed: list[tuple[str, str, str, str, str, str]] = []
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
            netloc = urlsplit(url).netloc
            name = str(node.get("name") or "")
            parsed.append((url, netloc, name, name.lower(), netloc.lower(), url.lower()))
        entries = parsed
        if completed:
            trigrams = _joined_trigram_index([name_low + " " + url_low
                                              for _url, _nl, _nm, name_low, _nll, url_low in entries])
            with _CACHE_LOCK:
                if len(_BOOKMARKS_CACHE) >= 4:
                    _BOOKMARKS_CACHE.clear()
                _BOOKMARKS_CACHE[path] = (stat_key, entries, trigrams)
    q = query.strip().lower()
    hits: list[dict] = []
    candidates = _trigram_candidates(trigrams, q)
    for row_i in (range(len(entries)) if candidates is None else candidates):
        url, netloc, name, name_low, netloc_low, url_low = entries[row_i]
        sc = _score_fields(q, (name_low, netloc_low, url_low))
        if sc:
            hits.append({"kind": "bookmark", "title": name or url, "sub": netloc,
                         "score": sc + 6, "action": {"type": "url", "url": url}})
    return hits


def history_db_uri(path: str) -> str:
    from urllib.parse import quote
    return "file:" + quote(str(path)) + "?mode=ro&immutable=1"


def _history_entries(con) -> list[tuple[str, str, int, str, str, str, str, int]]:
    import math
    rows = con.execute(
        "SELECT url, title, visit_count, last_visit_time FROM urls "
        "WHERE hidden = 0 ORDER BY visit_count DESC, last_visit_time DESC LIMIT 50000"
    ).fetchall()
    entries: list[tuple[str, str, int, str, str, str, str, int]] = []
    for url, title, visits, _last in rows:
        clean = web_url(str(url or ""))
        if not clean:
            continue
        title_s = str(title or "")
        try:
            visits_i = max(0, int(visits or 0))
        except (TypeError, ValueError):
            visits_i = 0
        url_low = clean.lower()
        start = url_low.find("//")
        if start >= 0:
            start += 2
            end = url_low.find("/", start)
            netloc_low = url_low[start:end if end >= 0 else None]
        else:
            netloc_low = ""
        netloc = clean.split("//", 1)[-1].split("/", 1)[0] if "//" in clean else ""
        entries.append((clean, title_s, visits_i, url_low, title_s.lower(), netloc, netloc_low,
                        min(10, int(math.log2(1 + visits_i)))))
    return entries


def _history_trigram_index(entries: list[tuple[str, str, int, str, str, str, str, int]]) -> dict[str, array] | None:
    return _joined_trigram_index([title_low + " " + url_low
                                  for _u, _t, _v, url_low, title_low, _nl, _nll, _b in entries])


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
    if time.monotonic() >= deadline:
        return []
    q_low = q.lower()
    import sqlite3
    with _HISTORY_LOCK:
        cached = _HISTORY_CACHE.get(path)
        con = cached[1] if (cached and cached[0] == stat_key) else None
        q_key = (path, stat_key, q_low)
        q_hits = _HISTORY_QUERY_CACHE.get(q_key)
        if q_hits is not None:
            _HISTORY_QUERY_CACHE.move_to_end(q_key)
            return q_hits
        entries = cached[2] if con is not None else None
        trigrams = cached[3] if con is not None else None
        if con is None:
            if cached:
                try:
                    cached[1].close()
                except Exception:
                    pass
                _HISTORY_CACHE.pop(path, None)
            _HISTORY_QUERY_CACHE.clear()
            try:
                con = sqlite3.connect(history_db_uri(path), uri=True, timeout=0, check_same_thread=False)
            except sqlite3.Error:
                return []
            try:
                con.execute("PRAGMA mmap_size=67108864")
            except sqlite3.Error:
                pass
            if len(_HISTORY_CACHE) >= 4:
                for value in list(_HISTORY_CACHE.values()):
                    try:
                        value[1].close()
                    except Exception:
                        pass
                _HISTORY_CACHE.clear()
            try:
                con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 2000)
                entries = _history_entries(con)
            except sqlite3.OperationalError as error:
                try:
                    con.close()
                except Exception:
                    pass
                if "interrupted" in str(error).lower():
                    return []
                return []
            except sqlite3.Error:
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
            trigrams = _history_trigram_index(entries)
            _HISTORY_CACHE[path] = (stat_key, con, entries, trigrams)
            global _ATEXIT_REGISTERED
            if not _ATEXIT_REGISTERED:
                import atexit
                atexit.register(_close_caches)
                _ATEXIT_REGISTERED = True
        assert entries is not None
        hits: list[dict] = []
        candidates = _trigram_candidates(trigrams, q_low)
        scan = range(len(entries)) if candidates is None else candidates
        for scan_i, row_i in enumerate(scan):
            if (scan_i & 63) == 0 and time.monotonic() >= deadline:
                return []
            url, title, _visits, url_low, title_low, netloc, netloc_low, bonus = entries[row_i]
            sc = _score_fields(q_low, (title_low, netloc_low, url_low))
            if not sc:
                continue
            hits.append({"kind": "history", "title": title or url, "sub": netloc,
                         "score": sc + bonus, "action": {"type": "url", "url": url}})
            if len(hits) >= 40:
                break
        _HISTORY_QUERY_CACHE[q_key] = hits
        if len(_HISTORY_QUERY_CACHE) > _HISTORY_QUERY_CACHE_MAX:
            _HISTORY_QUERY_CACHE.popitem(last=False)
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
        info = os.lstat(sock_path)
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


# ── Hyprland windows (event-driven IPC sockets + 0-Hz idle wake pipe) ────────

_HYPR_LOCK = threading.Lock()
_HYPR_STATE: dict = {
    "key": None,
    "rows": None,
    "ready": False,
    "stop": None,
    "ctl": None,
    "thread": None,
}
_HYPR_EVENTS = frozenset((
    "openwindow", "closewindow", "windowtitle", "windowtitlev2",
    "movewindow", "movewindowv2", "workspace", "workspacev2",
    "activewindow", "activewindowv2",
))


def _hypr_socket_paths() -> tuple[str, str] | None:
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or ""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or ""
    if not sig or not runtime or "/" in sig or ".." in sig:
        return None
    base = os.path.join(runtime, "hypr", sig)
    cmd_sock = os.path.join(base, ".socket.sock")
    evt_sock = os.path.join(base, ".socket2.sock")
    key = (cmd_sock, evt_sock)
    with _HYPR_LOCK:
        if _HYPR_STATE["key"] == key and _HYPR_STATE["ready"]:
            th = _HYPR_STATE["thread"]
            if th is not None and th.is_alive():
                return key
    try:
        ci = os.lstat(cmd_sock)
        ei = os.lstat(evt_sock)
    except OSError:
        return None
    uid = os.getuid()
    if not (stat.S_ISSOCK(ci.st_mode) and ci.st_uid == uid and
            stat.S_ISSOCK(ei.st_mode) and ei.st_uid == uid):
        return None
    return key


def _parse_hypr_clients(raw: str) -> list[tuple[str, str, str, int, str, str]]:
    if not raw:
        return []
    import json
    try:
        clients = json.loads(raw)
    except ValueError:
        return []
    parsed: list[tuple[str, str, str, int, str, str]] = []
    for c in clients if isinstance(clients, list) else []:
        if not isinstance(c, dict) or c.get("mapped") is False:
            continue
        title, cls = str(c.get("title") or ""), str(c.get("class") or "")
        addr = str(c.get("address") or "")
        if len(addr) <= 2 or addr[:2] != "0x" or not all(ch in _HEX_CHARS for ch in addr[2:]):
            continue
        ws = c.get("workspace") if isinstance(c.get("workspace"), dict) else {}
        ws_id = ws.get("id") if isinstance(ws.get("id"), int) else 0
        parsed.append((title, cls, addr, ws_id, title.lower(), cls.lower()))
    return parsed


def _hypr_fetch_clients(cmd_sock: str, timeout: float = 0.25) -> list[tuple[str, str, str, int, str, str]] | None:
    import socket
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(max(0.02, timeout))
            s.connect(cmd_sock)
            if not _unix_peer_ok(s):
                return None
            s.sendall(b"j/clients")
            chunks: list[bytes] = []
            total = 0
            while total < 4 * 1024 * 1024:
                chunk = s.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
        return _parse_hypr_clients(b"".join(chunks).decode("utf-8", errors="replace"))
    except OSError:
        return None


def _stop_hypr_watcher() -> None:
    with _HYPR_LOCK:
        stop_ev = _HYPR_STATE.get("stop")
        ctl = _HYPR_STATE.get("ctl")
        th = _HYPR_STATE.get("thread")
        _HYPR_STATE["key"] = None
        _HYPR_STATE["rows"] = None
        _HYPR_STATE["ready"] = False
        _HYPR_STATE["stop"] = None
        _HYPR_STATE["ctl"] = None
        _HYPR_STATE["thread"] = None
    if stop_ev is not None:
        stop_ev.set()
    if ctl is not None:
        _wake_ctl(ctl)
    if th is not None and th is not threading.current_thread():
        th.join(timeout=1.0)
    if ctl is not None:
        _close_ctl(ctl)


def _hypr_watcher_loop(key: tuple[str, str], stop_ev: threading.Event, ctl: dict) -> None:
    import socket
    cmd_sock, evt_sock = key
    backoff = 0.1
    try:
        while not stop_ev.is_set() and not _CLOSING:
            rows = _hypr_fetch_clients(cmd_sock, 0.25)
            if rows is not None:
                with _HYPR_LOCK:
                    if _HYPR_STATE["key"] == key and not stop_ev.is_set():
                        _HYPR_STATE["rows"] = rows
                        _HYPR_STATE["ready"] = True
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as es:
                    es.settimeout(0.5)
                    es.connect(evt_sock)
                    if not _unix_peer_ok(es):
                        break
                    es.setblocking(False)
                    backoff = 0.1
                    # Fetch once more after connecting socket2 so no event between snapshot & connect is missed.
                    snap = _hypr_fetch_clients(cmd_sock, 0.25)
                    if snap is not None:
                        with _HYPR_LOCK:
                            if _HYPR_STATE["key"] == key and not stop_ev.is_set():
                                _HYPR_STATE["rows"] = snap
                                _HYPR_STATE["ready"] = True
                    pending = b""
                    dropping = False
                    while not stop_ev.is_set() and not _CLOSING:
                        with ctl["lock"]:
                            wake_r = ctl["wake_r"]
                        if wake_r < 0:
                            break
                        try:
                            # Blocks with no timeout until a Hyprland event or wake-pipe shutdown (0 Hz idle).
                            readable, _, _ = select.select([es, wake_r], [], [])
                        except (OSError, ValueError):
                            break
                        if wake_r in readable:
                            _inotify_core().drain_nonblocking(wake_r)
                            if stop_ev.is_set() or _CLOSING:
                                break
                            continue
                        if es not in readable:
                            continue
                        try:
                            data = es.recv(65536)
                        except BlockingIOError:
                            continue
                        except OSError:
                            break
                        if not data:
                            break
                        # Drain any additional buffered events in one shot to coalesce bursts.
                        buf = pending + data
                        for _ in range(8):
                            try:
                                more = es.recv(65536)
                            except BlockingIOError:
                                break
                            except OSError:
                                break
                            if not more:
                                break
                            buf += more
                            if len(buf) > HYPR_MAX_PENDING_BYTES:
                                break
                        if b"\n" not in buf:
                            if dropping or len(buf) > HYPR_MAX_PENDING_BYTES:
                                pending = b""
                                dropping = True
                            else:
                                pending = buf
                            continue
                        lines = buf.split(b"\n")
                        pending = lines.pop()
                        if dropping:
                            lines.pop(0)
                            dropping = False
                        if len(pending) > HYPR_MAX_PENDING_BYTES:
                            pending = b""
                            dropping = True
                        need_refresh = False
                        for raw_line in lines:
                            if b">>" in raw_line:
                                ev = raw_line.split(b">>", 1)[0].decode("ascii", errors="ignore")
                                if ev in _HYPR_EVENTS:
                                    need_refresh = True
                        if need_refresh and not stop_ev.is_set():
                            updated = _hypr_fetch_clients(cmd_sock, 0.25)
                            if updated is not None:
                                with _HYPR_LOCK:
                                    if _HYPR_STATE["key"] == key and not stop_ev.is_set():
                                        _HYPR_STATE["rows"] = updated
                                        _HYPR_STATE["ready"] = True
            except OSError:
                pass
            if stop_ev.is_set() or _CLOSING:
                break
            if stop_ev.wait(backoff):
                break
            backoff = min(2.0, backoff * 2.0)
    finally:
        _close_ctl(ctl)


def _ensure_hypr_watcher(key: tuple[str, str]) -> list[tuple[str, str, str, int, str, str]] | None:
    if _CLOSING:
        return None
    old_stop = None
    old_ctl = None
    with _HYPR_LOCK:
        if _HYPR_STATE["key"] == key:
            th = _HYPR_STATE["thread"]
            if th is not None and th.is_alive():
                return _HYPR_STATE["rows"] if _HYPR_STATE["ready"] else None
        else:
            old_stop = _HYPR_STATE.get("stop")
            old_ctl = _HYPR_STATE.get("ctl")
        wake_r, wake_w = _make_wake_pipe()
        stop_ev = threading.Event()
        ctl = {"wake_r": wake_r, "wake_w": wake_w, "lock": threading.Lock()}
        _HYPR_STATE["key"] = key
        _HYPR_STATE["rows"] = None
        _HYPR_STATE["ready"] = False
        _HYPR_STATE["stop"] = stop_ev
        _HYPR_STATE["ctl"] = ctl
        th = threading.Thread(target=_hypr_watcher_loop, args=(key, stop_ev, ctl), name="hypr-socket2", daemon=True)
        _HYPR_STATE["thread"] = th
        th.start()
    if old_stop is not None:
        old_stop.set()
    if old_ctl is not None:
        _wake_ctl(old_ctl)
    return None


def _format_window_hits(query: str, rows: list[tuple[str, str, str, int, str, str]]) -> list[dict]:
    q = query.strip().lower()
    hits = []
    for title, cls, addr, ws_id, title_low, cls_low in rows:
        sc = _score_fields(q, (title_low, cls_low))
        if sc:
            hits.append({"kind": "window", "title": title or cls, "sub": cls + (f" · Desktop {ws_id}" if ws_id > 0 else ""),
                         "score": sc + 10, "action": {"type": "window", "address": addr, "workspace": ws_id, "class": cls}})
    return hits


def provide_windows(query: str, deadline: float) -> list[dict]:
    sock_paths = _hypr_socket_paths()
    if sock_paths is not None:
        rows = _ensure_hypr_watcher(sock_paths)
        if rows is None:
            rows = _hypr_fetch_clients(sock_paths[0], max(0.02, deadline - time.monotonic() - 0.02))
            if rows is not None:
                with _HYPR_LOCK:
                    if _HYPR_STATE["key"] == sock_paths:
                        _HYPR_STATE["rows"] = rows
                        _HYPR_STATE["ready"] = True
        if rows is not None:
            return _format_window_hits(query, rows)
    hyprctl = which("hyprctl")
    if not hyprctl:
        return []
    ttl = _provider_ttl()
    bin_key = _bin_stat_key(hyprctl, os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", ""))
    rows = None
    now = time.monotonic()
    if ttl > 0:
        with _CACHE_LOCK:
            cached = _TTL_CACHE.get("windows")
            if cached and cached[0] == bin_key and now < cached[1]:
                rows = cached[2]
    if rows is None:
        raw, timed_out = _run_child_status([hyprctl, "-j", "clients"],
                                           max(0.01, min(CHILD_TIMEOUT, deadline - time.monotonic() - 0.02)))
        rows = _parse_hypr_clients(raw)
        if not timed_out and ttl > 0:
            with _CACHE_LOCK:
                _TTL_CACHE["windows"] = (bin_key, time.monotonic() + ttl, rows)
    return _format_window_hits(query, rows)


# ── MPRIS (playerctl, stale-while-revalidate) ────────────────────────────────

MEDIA_WORDS = ("media", "music", "musik", "playing", "now playing", "player", "pause", "play")
_MEDIA_REFRESH_LOCK = threading.Lock()
_MEDIA_REFRESH_STATE: dict = {"running": False}


def _parse_media_output(out: str) -> list[tuple[str, str, str, str, str]]:
    parsed: list[tuple[str, str, str, str, str]] = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        name, status, title, artist, inst = (p.strip() for p in parts[:5])
        if not (1 <= len(inst) <= 96 and all(ch in _INST_CHARS for ch in inst)):
            continue
        parsed.append((name, status, title, artist, inst))
    return parsed


def _format_media_hits(query: str, rows: list[tuple[str, str, str, str, str]]) -> list[dict]:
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


def _trigger_media_refresh(playerctl: str, bin_key: tuple, ttl: float) -> None:
    if _CLOSING:
        return
    with _MEDIA_REFRESH_LOCK:
        if _MEDIA_REFRESH_STATE["running"]:
            return
        _MEDIA_REFRESH_STATE["running"] = True

    def _run() -> None:
        try:
            if _CLOSING:
                return
            out, timed_out = _run_child_status(
                [playerctl, "-a", "metadata", "--format",
                 "{{playerName}}\t{{status}}\t{{xesam:title}}\t{{xesam:artist}}\t{{playerInstance}}"],
                CHILD_TIMEOUT)
            if not timed_out and not _CLOSING:
                parsed = _parse_media_output(out)
                with _CACHE_LOCK:
                    _TTL_CACHE["media"] = (bin_key, time.monotonic() + ttl, parsed)
        finally:
            with _MEDIA_REFRESH_LOCK:
                _MEDIA_REFRESH_STATE["running"] = False

    threading.Thread(target=_run, name="media-swr", daemon=True).start()


def provide_media(query: str, deadline: float) -> list[dict]:
    playerctl = which("playerctl")
    if not playerctl:
        return []
    ttl = _provider_ttl(_MEDIA_DEFAULT_TTL_SEC)
    bin_key = _bin_stat_key(playerctl, os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""))
    rows: list[tuple[str, str, str, str, str]] | None = None
    now = time.monotonic()
    if ttl > 0:
        with _CACHE_LOCK:
            cached = _TTL_CACHE.get("media")
            if cached and cached[0] == bin_key:
                rows = cached[2]
                if now >= cached[1]:
                    _trigger_media_refresh(playerctl, bin_key, ttl)
    if rows is None:
        out, timed_out = _run_child_status(
            [playerctl, "-a", "metadata", "--format",
             "{{playerName}}\t{{status}}\t{{xesam:title}}\t{{xesam:artist}}\t{{playerInstance}}"],
            max(0.01, min(CHILD_TIMEOUT, deadline - time.monotonic() - 0.02)))
        rows = _parse_media_output(out)
        if not timed_out and ttl > 0:
            with _CACHE_LOCK:
                _TTL_CACHE["media"] = (bin_key, time.monotonic() + ttl, rows)
    return _format_media_hits(query, rows)


# ── note / document contents (compact array('I') trigram index + rg fallback) ─

CONTENT_MAX_DEPTH = 6
CONTENT_MAX_FILE_BYTES = 512 * 1024
CONTENT_MAX_FILES = 4000
CONTENT_MAX_RAM_BYTES = 64 * 1024 * 1024
INOTIFY_FALLBACK_INTERVAL = 2.0
INOTIFY_FALLBACK_MIN_FILES = 64
_CONTENT_EXT_SET = frozenset("." + e for e in CONTENT_EXTS)
_CONTENT_SKIP_DIRS = frozenset((".git", "node_modules", "__pycache__", ".cache", ".venv", "venv"))
_CONTENT_IDX_LOCK = threading.Lock()
_CONTENT_IDX: dict = {
    "state": None,
    "building_key": None,
    "building": False,
}


def _read_capped_regular(path: str, max_bytes: int) -> bytes | None:
    """Read a regular file of at most max_bytes without following symlinks or blocking on FIFOs."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        chunks: list[bytes] = []
        total = 0
        while total <= max_bytes:
            chunk = os.read(fd, min(65536, max_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > max_bytes:
            return None
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _find_lowercase_pos(raw_text: str, ql: str) -> int:
    """Index of ql in raw_text.lower(), lowering one 16 KiB window at a time."""
    if raw_text.islower():
        return raw_text.find(ql)
    n = len(raw_text)
    window = max(16 * 1024, len(ql) + 1)
    overlap = max(len(ql) - 1, 0)
    start = 0
    while start < n:
        end = min(start + window, n)
        win = raw_text[start:end]
        if win.islower():
            lpos = win.find(ql)
            if lpos >= 0:
                return start + lpos
        else:
            win_low = win.lower()
            lpos = win_low.find(ql)
            if lpos >= 0:
                if len(win_low) == len(win):
                    return start + lpos
                acc = 0
                raw_off = 0
                for ch in win:
                    nxt = acc + len(ch.lower())
                    if lpos < nxt:
                        break
                    acc = nxt
                    raw_off += 1
                return start + raw_off
        if end >= n:
            break
        nxt_start = end - overlap
        start = nxt_start if nxt_start > start else end
    return -1


def _total_ram_bytes(text_bytes: int, posting_count: int, num_trigrams: int) -> int:
    return text_bytes + posting_count * _TRIGRAM_ITEM_BYTES + num_trigrams * _TRIGRAM_KEY_OVERHEAD


def _fallback_interval() -> float:
    raw = os.environ.get("MACSHELL_SPOTLIGHT_FALLBACK_INTERVAL")
    if raw is not None:
        try:
            return max(0.0, min(60.0, float(raw)))
        except ValueError:
            pass
    return INOTIFY_FALLBACK_INTERVAL


def _posting_add(bucket: array, idx: int) -> bool:
    """Insert idx into sorted array('I') without duplicates. Return True if newly inserted."""
    if not bucket or idx > bucket[-1]:
        bucket.append(idx)
        return True
    pos = bisect_left(bucket, idx)
    if pos < len(bucket) and bucket[pos] == idx:
        return False
    bucket.insert(pos, idx)
    return True


def _posting_discard(bucket: array, idx: int) -> tuple[bool, bool]:
    """Remove idx from sorted array('I'). Return (removed, now_empty)."""
    pos = bisect_left(bucket, idx)
    if pos < len(bucket) and bucket[pos] == idx:
        del bucket[pos]
        return True, len(bucket) == 0
    return False, len(bucket) == 0


def _intersect_sorted_arrays(lists: list) -> list[int] | array:
    if not lists:
        return []
    lists.sort(key=len)
    first = lists[0]
    if len(lists) == 1:
        return first
    funcs = _vec_accel()
    fn = funcs.get("intersect_u32_sorted") if funcs else None
    if fn is not None and all(isinstance(b, array) and b.typecode == "I" for b in lists):
        import ctypes
        cand = first
        for bucket in lists[1:]:
            if not cand or not bucket:
                return []
            if cand is bucket:
                continue
            cap = min(len(cand), len(bucket))
            out = array("I", [0]) * cap
            cand_anchor = ctypes.c_char.from_buffer(cand)
            bucket_anchor = ctypes.c_char.from_buffer(bucket)
            out_anchor = ctypes.c_char.from_buffer(out)
            n = int(fn(ctypes.c_void_p(ctypes.addressof(cand_anchor)), len(cand),
                       ctypes.c_void_p(ctypes.addressof(bucket_anchor)), len(bucket),
                       ctypes.c_void_p(ctypes.addressof(out_anchor)), cap))
            if n <= 0:
                return []
            cand = out if n == cap else out[:n]
        return cand
    cand = list(first)
    cand_is_first = True
    bl = bisect_left
    for bucket in lists[1:]:
        blen = len(bucket)
        clen = len(cand)
        if clen == 0 or blen == 0:
            return []
        small = clen if clen < blen else blen
        large = blen if clen < blen else clen
        if small >= 512 and large < small * 8:
            if cand_is_first and clen == blen and bucket == first:
                continue
            a1 = set(cand)
            a1.intersection_update(bucket)
            cand = sorted(a1)
            cand_is_first = False
        elif clen * 8 < blen:
            nxt: list[int] = []
            append = nxt.append
            lo = 0
            for x in cand:
                pos = bl(bucket, x, lo, blen)
                if pos < blen:
                    if bucket[pos] == x:
                        append(x)
                        lo = pos + 1
                    else:
                        lo = pos
                else:
                    break
            cand = nxt
            cand_is_first = False
        else:
            nxt = []
            append = nxt.append
            i = 0
            j = 0
            a = cand
            b = bucket
            while i < clen and j < blen:
                x = a[i]
                y = b[j]
                if x == y:
                    append(x)
                    i += 1
                    j += 1
                elif x < y:
                    i += 1
                else:
                    j += 1
            cand = nxt
            cand_is_first = False
        if not cand:
            return []
    return cand


def _home_real() -> str:
    global _HOME_REAL_CACHE
    raw = os.path.expanduser("~")
    with _CACHE_LOCK:
        cached = _HOME_REAL_CACHE
    if cached is not None and cached[0] == raw:
        return cached[1]
    real = os.path.realpath(raw)
    with _CACHE_LOCK:
        _HOME_REAL_CACHE = (raw, real)
    return real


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
    global _CONTENT_DIRS_CACHE
    raw_env = os.environ.get("MACSHELL_SPOTLIGHT_CONTENT_DIRS")
    cfg_home = config_home()
    home_raw = os.path.expanduser("~")
    if raw_env:
        cache_key: tuple = ("env", raw_env, home_raw)
    else:
        cfg_path = os.path.join(cfg_home, "macbar", "spotlight-content.json")
        try:
            st = os.stat(cfg_path)
            cfg_stat: tuple = (st.st_ino, st.st_size, st.st_mtime_ns)
        except OSError:
            cfg_stat = (0, 0, 0)
        cache_key = ("cfg", cfg_path, cfg_stat, home_raw)
    with _CACHE_LOCK:
        cached = _CONTENT_DIRS_CACHE
        if cached is not None and cached[0] == cache_key:
            return cached[1]
    dirs = raw_env.split(":") if raw_env else configured_dirs() or list(DEFAULT_CONTENT_DIRS)
    home = _home_real()
    out: list[str] = []
    for d in dirs[:8]:
        p = os.path.realpath(os.path.expanduser(d.strip())) if d.strip() else ""
        if p and p not in ("/", home) and os.path.isdir(p):
            out.append(p)
    with _CACHE_LOCK:
        _CONTENT_DIRS_CACHE = (cache_key, out)
    return out


# ── Linux inotify support for zero-overhead incremental index updates ────────

_IN_MODIFY = 0x00000002
_IN_CLOSE_WRITE = 0x00000008
_IN_MOVED_FROM = 0x00000040
_IN_MOVED_TO = 0x00000080
_IN_CREATE = 0x00000100
_IN_DELETE = 0x00000200
_IN_DELETE_SELF = 0x00000400
_IN_MOVE_SELF = 0x00000800
_IN_UNMOUNT = 0x00002000
_IN_Q_OVERFLOW = 0x00004000
_IN_IGNORED = 0x00008000
_IN_ISDIR = 0x40000000
_IN_NONBLOCK = 0o0004000
_IN_CLOEXEC = 0o2000000
_IN_WATCH_MASK = (
    _IN_CLOSE_WRITE | _IN_MODIFY | _IN_CREATE | _IN_DELETE |
    _IN_MOVED_TO | _IN_MOVED_FROM | _IN_DELETE_SELF | _IN_MOVE_SELF
)
_IN_REBUILD_MASK = _IN_Q_OVERFLOW | _IN_DELETE_SELF | _IN_MOVE_SELF | _IN_UNMOUNT | _IN_IGNORED

_INOTIFY_CORE = None


def _inotify_core():
    global _INOTIFY_CORE
    if _INOTIFY_CORE is None:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inotify_core.py")
        existing = sys.modules.get("macshell_inotify_core")
        if existing is not None and getattr(existing, "__file__", None) == path:
            _INOTIFY_CORE = existing
        else:
            spec = importlib.util.spec_from_file_location("macshell_inotify_core", path)
            if spec is None or spec.loader is None:
                raise RuntimeError("inotify_core.py not found next to spotlight_providers_core.py")
            mod = importlib.util.module_from_spec(spec)
            old = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = old
            sys.modules["macshell_inotify_core"] = mod
            _INOTIFY_CORE = mod
    return _INOTIFY_CORE


def _inotify_init() -> int:
    return _inotify_core().init()


def _inotify_add_watch(fd: int, path: str) -> int:
    return _inotify_add_watch_mask(fd, path, _IN_WATCH_MASK)


def _inotify_add_watch_mask(fd: int, path: str, mask: int) -> int:
    return _inotify_core().add_watch(fd, path, mask)


def _close_content_inotify(state: dict) -> None:
    fd = state.get("inotify_fd", -1)
    if fd >= 0:
        state["inotify_fd"] = -1
        try:
            os.close(fd)
        except OSError:
            pass


def _content_remove_idx(state: dict, idx: int) -> None:
    files = state["files"]
    entry = files[idx]
    if entry is None:
        return
    path, _name, _shown, raw_text, _mt, _sz, text_cost = entry
    trigrams = state["trigrams"]
    low = raw_text.lower()
    if len(low) >= 3:
        for tg in _ascii_trigram_keys(low):
            bucket = trigrams.get(tg)
            if bucket is not None:
                removed, empty = _posting_discard(bucket, idx)
                if removed:
                    state["posting_count"] -= 1
                if empty:
                    del trigrams[tg]
    state["text_bytes"] -= text_cost
    state["ram_bytes"] = _total_ram_bytes(state["text_bytes"], state["posting_count"], len(trigrams))
    files[idx] = None
    state["path_to_idx"].pop(path, None)
    state["free_slots"].append(idx)


def _content_upsert_path(state: dict, path: str) -> bool:
    """Incrementally update/remove one file in content index. Return False if a full rebuild is required."""
    name = os.path.basename(path)
    if not name or name[0] == ".":
        return True
    path_to_idx = state["path_to_idx"]
    old_idx = path_to_idx.get(path)
    try:
        st = os.lstat(path)
    except OSError:
        if old_idx is not None:
            _content_remove_idx(state, old_idx)
        return True
    if stat.S_ISDIR(st.st_mode):
        return name in _CONTENT_SKIP_DIRS
    if not stat.S_ISREG(st.st_mode):
        if old_idx is not None:
            _content_remove_idx(state, old_idx)
        return True
    dot = name.rfind(".")
    if dot < 0 or name[dot:].lower() not in _CONTENT_EXT_SET:
        if old_idx is not None:
            _content_remove_idx(state, old_idx)
        return True
    if st.st_size > CONTENT_MAX_FILE_BYTES:
        if old_idx is not None:
            _content_remove_idx(state, old_idx)
        return True
    raw = _read_capped_regular(path, CONTENT_MAX_FILE_BYTES)
    if raw is None or b"\x00" in raw:
        if old_idx is not None:
            _content_remove_idx(state, old_idx)
        return True
    if old_idx is not None:
        _content_remove_idx(state, old_idx)
    text = raw.decode("utf-8", errors="replace")
    low = text.lower()
    if low == text:
        low = text
    # ``low`` is transient (trigram extraction only) -> half the text RAM.
    text_cost = sys.getsizeof(text) + _FILE_ENTRY_OVERHEAD
    trigrams = state["trigrams"]
    seen_tg = _ascii_trigram_keys(low)
    new_keys = sum(1 for tg in seen_tg if tg not in trigrams) if seen_tg else 0
    est_ram = _total_ram_bytes(
        state["text_bytes"] + text_cost,
        state["posting_count"] + len(seen_tg),
        len(trigrams) + new_keys,
    )
    if est_ram > CONTENT_MAX_RAM_BYTES:
        return False
    if len(path_to_idx) >= CONTENT_MAX_FILES:
        return False
    home = state["home"]
    shown = "~" + path[len(home):] if path.startswith(state["home_prefix"]) else path
    files = state["files"]
    free_slots = state["free_slots"]
    if free_slots:
        idx = free_slots.pop()
        files[idx] = (path, name, shown, text, st.st_mtime_ns, st.st_size, text_cost)
    else:
        idx = len(files)
        files.append((path, name, shown, text, st.st_mtime_ns, st.st_size, text_cost))
    path_to_idx[path] = idx
    state["text_bytes"] += text_cost
    added_postings = 0
    if seen_tg:
        for tg in seen_tg:
            bucket = trigrams.get(tg)
            if bucket is None:
                trigrams[tg] = array("I", (idx,))
                added_postings += 1
            elif _posting_add(bucket, idx):
                added_postings += 1
    state["posting_count"] += added_postings
    state["ram_bytes"] = _total_ram_bytes(state["text_bytes"], state["posting_count"], len(trigrams))
    return True


_SNAP_MAGIC = b"MSAICONT"
_SNAP_VERSION = 4
_SNAP_DIRS_MAGIC = b"MDIR"
_SNAP_DIRS_TRAILER = struct.Struct("<4sI")
_SNAP_MAX_DIRTY_DIRS = 16
_SNAP_HEADER = struct.Struct("<8sIIQ")
_SNAP_U32 = struct.Struct("<I")
_SNAP_I64 = struct.Struct("<q")
_SNAP_F64 = struct.Struct("<d")


def _snapshot_cache_dir() -> str | None:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    directory = os.path.join(base, "macshell", "spotlight")
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        try:
            if stat.S_IMODE(os.stat(directory).st_mode) != 0o700:
                os.chmod(directory, 0o700)
        except OSError:
            pass
        return directory
    except OSError:
        return None


def _snapshot_path(prefix: str, key: bytes) -> str | None:
    import hashlib
    directory = _snapshot_cache_dir()
    if directory is None:
        return None
    return os.path.join(directory, prefix + "-" + hashlib.sha256(key).hexdigest()[:24] + ".snap")


def _discard_corrupt_snapshot(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _encode_snapshot_dirs(dir_mtimes: dict[str, int]) -> bytes:
    parts = [struct.pack("<I", len(dir_mtimes))]
    for d, mt_ns in dir_mtimes.items():
        raw = d.encode("utf-8", errors="surrogatepass")
        parts.append(struct.pack("<Iq", len(raw), int(mt_ns)))
        parts.append(raw)
    return b"".join(parts)


def _decode_snapshot_dirs(blob: bytes) -> dict[str, int]:
    mv = memoryview(blob)
    end = len(mv)
    if end < 4:
        raise ValueError("snapshot dir block truncated")
    (count,) = struct.unpack_from("<I", mv, 0)
    if count > 200000:
        raise ValueError("snapshot dir count invalid")
    off = 4
    out: dict[str, int] = {}
    for _ in range(count):
        if off + 12 > end:
            raise ValueError("snapshot dir entry truncated")
        name_len, mt_ns = struct.unpack_from("<Iq", mv, off)
        off += 12
        if name_len > 65536 or off + name_len > end:
            raise ValueError("snapshot dir name invalid")
        try:
            name = bytes(mv[off:off + name_len]).decode("utf-8", errors="surrogatepass")
        except UnicodeDecodeError:
            raise ValueError("snapshot dir name decode invalid")
        off += name_len
        out[name] = mt_ns
    if off != end:
        raise ValueError("snapshot dir block trailing bytes")
    return out


def _snapshot_dirty_dirs(dir_mtimes: dict[str, int]) -> tuple[list[str], int]:
    dirty: list[str] = []
    for d, old_mt in dir_mtimes.items():
        try:
            changed = os.stat(d).st_mtime_ns != old_mt
        except OSError:
            changed = True
        if changed:
            dirty.append(d)
            if len(dirty) > _SNAP_MAX_DIRTY_DIRS:
                break
    return dirty, len(dirty)


def _save_content_snapshot(dirs: tuple[str, ...], state: dict) -> None:
    import marshal
    key = "\x00".join(dirs).encode("utf-8", errors="surrogatepass")
    path = _snapshot_path("content", key)
    if path is None or state.get("over_cap"):
        return
    trigrams_list: list[tuple[str, bytes]] = []
    for key_s, bucket in state["trigrams"].items():
        raw_bucket = bucket.tobytes()
        if sys.byteorder != "little":
            tmp = array("I")
            tmp.frombytes(raw_bucket)
            tmp.byteswap()
            raw_bucket = tmp.tobytes()
        trigrams_list.append((key_s, raw_bucket))
    trigrams = tuple(trigrams_list)
    files = tuple(e for e in state["files"] if e is not None)
    obj = (
        tuple(dirs),
        state["home"],
        state["home_prefix"],
        state["dir_mtimes"],
        files,
        trigrams,
        state["text_bytes"],
        state["posting_count"],
        state["ram_bytes"],
        bool(state["over_cap"]),
    )
    try:
        payload = marshal.dumps(obj, 4)
        dir_block = _encode_snapshot_dirs(state["dir_mtimes"])
    except (ValueError, TypeError):
        return
    import tempfile
    import zlib
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    crc = zlib.crc32(dir_block, crc) & 0xFFFFFFFF
    header = _SNAP_HEADER.pack(_SNAP_MAGIC, _SNAP_VERSION, crc, len(payload))
    trailer = dir_block + _SNAP_DIRS_TRAILER.pack(_SNAP_DIRS_MAGIC, len(dir_block))
    directory = os.path.dirname(path)
    fd = -1
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".snap-", dir=directory)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fd = -1
            fh.write(header)
            fh.write(payload)
            fh.write(trailer)
        os.replace(tmp_path, path)
        tmp_path = None
    except OSError:
        pass
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _content_remove_subtree(state: dict, d: str) -> None:
    prefix = d + os.sep
    for p in [p for p in state["path_to_idx"] if p == d or p.startswith(prefix)]:
        idx = state["path_to_idx"].get(p)
        if idx is not None:
            _content_remove_idx(state, idx)


def _content_dir_in_scope(d: str, dirs: tuple[str, ...]) -> bool:
    nd = os.path.normpath(d)
    for root in dirs:
        nr = os.path.normpath(root)
        if nd == nr or nd.startswith(nr + os.sep):
            return True
    return False


def _apply_content_delta(state: dict, dirty_dirs: list[str]) -> bool:
    path_to_idx = state["path_to_idx"]
    files = state["files"]
    cache_dir = _snapshot_cache_dir()
    cache_abs = os.path.abspath(cache_dir) if cache_dir else ""
    valid: list[tuple[str, os.stat_result]] = []
    for d in dirty_dirs:
        try:
            dst = os.stat(d)
        except OSError:
            if _content_dir_in_scope(d, state["key"]):
                _content_remove_subtree(state, d)
            state["dir_mtimes"].pop(d, None)
            continue
        if not _content_dir_in_scope(d, state["key"]):
            state["dir_mtimes"][d] = int(dst.st_mtime_ns)
            continue
        if not stat.S_ISDIR(dst.st_mode):
            _content_remove_subtree(state, d)
            state["dir_mtimes"].pop(d, None)
            continue
        valid.append((d, dst))
    plans: list[tuple[str, int, list[str], list[str]]] = []
    for d, dst in valid:
        existing = [p for p in path_to_idx if os.path.dirname(p) == d]
        seen: set[str] = set()
        upserts: list[str] = []
        try:
            with os.scandir(d) as it:
                for entry in it:
                    name = entry.name
                    if not name or name[0] == ".":
                        continue
                    try:
                        is_dir_real = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir_real = False
                    path = entry.path
                    if is_dir_real:
                        if name in _CONTENT_SKIP_DIRS:
                            continue
                        if cache_abs and os.path.abspath(path) == cache_abs:
                            continue
                        if path not in state["dir_mtimes"]:
                            return False
                        continue
                    seen.add(path)
                    old_idx = path_to_idx.get(path)
                    try:
                        st2 = entry.stat(follow_symlinks=False)
                        sz, mns = int(st2.st_size), int(st2.st_mtime_ns)
                    except OSError:
                        sz, mns = 0, 0
                    if old_idx is not None:
                        old_entry = files[old_idx]
                        if old_entry is not None and old_entry[4] == mns and old_entry[5] == sz:
                            continue
                    upserts.append(path)
        except OSError:
            _content_remove_subtree(state, d)
            state["dir_mtimes"].pop(d, None)
            continue
        plans.append((d, int(dst.st_mtime_ns), [p for p in existing if p not in seen], upserts))
    for _d, _mt, stale, _upserts in plans:
        for p in stale:
            idx = path_to_idx.get(p)
            if idx is not None:
                _content_remove_idx(state, idx)
    for d, mt, _stale, upserts in plans:
        for path in upserts:
            if not _content_upsert_path(state, path):
                return False
        state["dir_mtimes"][d] = mt
    return True


def _verify_snapshot_files_paths(state: dict, paths: list[str]) -> None:
    with _CONTENT_IDX_LOCK:
        path_to_idx = state["path_to_idx"]
        files = state["files"]
        work: list[tuple[str, int, int]] = []
        for path in paths:
            idx = path_to_idx.get(path)
            if idx is None:
                continue
            entry = files[idx]
            if entry is None:
                continue
            work.append((path, entry[4], entry[5]))
    lstat = os.lstat
    stale: list[tuple[str, int, int]] = []
    for path, old_mt, old_sz in work:
        try:
            st = lstat(path)
        except OSError:
            stale.append((path, old_mt, old_sz))
            continue
        if st.st_mtime_ns != old_mt or st.st_size != old_sz:
            stale.append((path, old_mt, old_sz))
    if not stale:
        return
    with _CONTENT_IDX_LOCK:
        path_to_idx = state["path_to_idx"]
        files = state["files"]
        stale_paths: set[str] = set()
        for path, old_mt, old_sz in stale:
            idx = path_to_idx.get(path)
            if idx is None:
                continue
            entry = files[idx]
            if entry is None:
                continue
            # Intervening inotify/verify updates win; only act on the exact version we stat'ed.
            if entry[4] != old_mt or entry[5] != old_sz:
                continue
            _content_remove_idx(state, idx)
            stale_paths.add(path)
        for path in stale_paths:
            if not _content_upsert_path(state, path):
                state["over_cap"] = True


def _start_verify_files_async(state: dict) -> None:
    if "unverified" not in state:
        return
    paths = [entry[0] for entry in state["files"] if entry is not None]
    lock = threading.Lock()
    ev = threading.Event()
    gate = threading.Event()
    state["_verify_lock"] = lock
    state["_verify_event"] = ev
    state["_verify_gate"] = gate
    state["_verify_applied"] = False

    def _run() -> None:
        gate.wait()
        try:
            with lock:
                if not state.get("_verify_applied"):
                    _verify_snapshot_files_paths(state, paths)
                    state["_verify_applied"] = True
        except Exception:
            pass
        finally:
            ev.set()

    threading.Thread(target=_run, name="content-verify", daemon=True).start()
    timer = threading.Timer(0.05, gate.set)
    timer.daemon = True
    timer.start()


def _load_content_snapshot(dirs: tuple[str, ...]) -> dict | None:
    import marshal
    key = "\x00".join(dirs).encode("utf-8", errors="surrogatepass")
    path = _snapshot_path("content", key)
    if path is None:
        return None
    max_snapshot_bytes = 128 * 1024 * 1024
    fd = -1
    owned_regular = False
    corrupt = False
    raw = b""
    try:
        try:
            # O_NONBLOCK: a FIFO squatting on the snapshot path must not hang the open.
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            # Includes ELOOP for a symlink: never follow or delete its target.
            return None
        try:
            fst = os.fstat(fd)
        except OSError:
            return None
        if not stat.S_ISREG(fst.st_mode):
            return None
        if fst.st_uid != os.getuid():
            return None
        owned_regular = True
        if fst.st_size > max_snapshot_bytes:
            corrupt = True
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_snapshot_bytes:
                corrupt = True
                return None
            chunks.append(chunk)
        raw = b"".join(chunks)
        try:
            os.close(fd)
        except OSError:
            pass
        fd = -1
        home = os.path.expanduser("~")
        home_prefix = home + "/"
        try:
            hdr_len = _SNAP_HEADER.size
            if len(raw) < hdr_len:
                raise ValueError("truncated snapshot header")
            magic, version, crc, plen = _SNAP_HEADER.unpack_from(raw, 0)
            if magic != _SNAP_MAGIC:
                raise ValueError("snapshot magic mismatch")
            if version != _SNAP_VERSION:
                return None
            trailer_len = _SNAP_DIRS_TRAILER.size
            if len(raw) < hdr_len + trailer_len:
                raise ValueError("truncated snapshot trailer")
            dirs_magic, dirs_len = _SNAP_DIRS_TRAILER.unpack_from(raw, len(raw) - trailer_len)
            if dirs_magic != _SNAP_DIRS_MAGIC or dirs_len > len(raw) - hdr_len - trailer_len:
                raise ValueError("snapshot dir block invalid")
            payload_end = len(raw) - trailer_len - dirs_len
            if plen != payload_end - hdr_len:
                raise ValueError("snapshot payload length mismatch")
            mv = memoryview(raw)
            payload = mv[hdr_len:payload_end]
            dir_block = mv[payload_end:len(raw) - trailer_len]
            import zlib
            computed_crc = zlib.crc32(payload) & 0xFFFFFFFF
            computed_crc = zlib.crc32(dir_block, computed_crc) & 0xFFFFFFFF
            if computed_crc != crc:
                raise ValueError("snapshot crc mismatch")
            block_dir_mtimes = _decode_snapshot_dirs(bytes(dir_block))
            dirty_dirs, dirty_count = _snapshot_dirty_dirs(block_dir_mtimes)
            if dirty_count > _SNAP_MAX_DIRTY_DIRS:
                return None
            obj = marshal.loads(payload)
            if not isinstance(obj, tuple) or len(obj) != 10:
                raise ValueError("snapshot root tuple invalid")
            (
                stored_dirs,
                stored_home,
                stored_prefix,
                dir_mtimes,
                stored_files,
                stored_trigrams,
                text_bytes,
                posting_count,
                ram_bytes,
                over_cap,
            ) = obj
            if tuple(stored_dirs) != dirs or stored_home != home or stored_prefix != home_prefix:
                raise ValueError("snapshot identity mismatch")
            if not isinstance(dir_mtimes, dict) or not isinstance(stored_files, tuple) or not isinstance(stored_trigrams, tuple):
                raise ValueError("snapshot container types invalid")
            if not isinstance(over_cap, bool):
                raise ValueError("snapshot flag invalid")
            if not all(isinstance(v, int) and not isinstance(v, bool) for v in
                       (text_bytes, posting_count, ram_bytes)) or any(v < 0 for v in (text_bytes, posting_count, ram_bytes)):
                raise ValueError("snapshot counters invalid")
            for d, old_mt in dir_mtimes.items():
                if not isinstance(d, str) or not isinstance(old_mt, int) or isinstance(old_mt, bool):
                    raise ValueError("snapshot dir_mtimes invalid")
            if dir_mtimes != block_dir_mtimes:
                raise ValueError("snapshot dir prefix mismatch")
            files = list(stored_files)
            live_files = [item for item in files if item is not None]
            if live_files:
                if not set(map(type, live_files)) <= {tuple}:
                    raise ValueError("snapshot file tuple invalid")
                if set(map(len, live_files)) != {7}:
                    raise ValueError("snapshot file tuple length invalid")
                for j, allowed in enumerate(
                        ({str}, {str}, {str}, {str}, {int}, {int}, {int})):
                    if not set(map(type, map(itemgetter(j), live_files))) <= allowed:
                        raise ValueError("snapshot file types invalid")
            path_to_idx = {entry[0]: i for i, entry in enumerate(files) if entry is not None}
            if len(path_to_idx) != len(live_files):
                raise ValueError("snapshot duplicate paths")
            n_files = len(files)
            trigrams: dict[str, array] = {}
            little = sys.byteorder == "little"
            swar_ok = 0 < n_files <= 0x10000
            swar_cache: dict[int, tuple[int, int, int]] = {}
            if swar_ok:
                c_const = 0x10000 - n_files
                high_pat = b"\x00\x00\xff\xff"
                bit16_pat = b"\x00\x00\x01\x00"
                add_pat = bytes((c_const & 0xFF, (c_const >> 8) & 0xFF, 0, 0))
            for entry in stored_trigrams:
                if type(entry) is not tuple or len(entry) != 2:
                    raise ValueError("snapshot trigram entry invalid")
                key_s, raw_bucket = entry
                if type(key_s) is not str or not isinstance(raw_bucket, (bytes, bytearray, memoryview)):
                    raise ValueError("snapshot trigram types invalid")
                blen = len(raw_bucket)
                if blen & 3:
                    raise ValueError("snapshot trigram bucket unaligned")
                bucket = array("I")
                if blen:
                    if n_files <= 0:
                        raise IndexError("snapshot posting index out of bounds")
                    if swar_ok:
                        masks = swar_cache.get(blen)
                        if masks is None:
                            words = blen >> 2
                            masks = (
                                int.from_bytes(high_pat * words, "little"),
                                int.from_bytes(bit16_pat * words, "little"),
                                int.from_bytes(add_pat * words, "little"),
                            )
                            swar_cache[blen] = masks
                        high_mask, bit16_mask, add_mask = masks
                        x = int.from_bytes(raw_bucket, "little")
                        if (x & high_mask) or ((x + add_mask) & bit16_mask):
                            raise IndexError("snapshot posting index out of bounds")
                    bucket.frombytes(raw_bucket)
                    if not little:
                        bucket.byteswap()
                    if not swar_ok and max(bucket) >= n_files:
                        raise IndexError("snapshot posting index out of bounds")
                trigrams[key_s] = bucket
        except (ValueError, TypeError, EOFError, MemoryError, RecursionError,
                IndexError, struct.error, OSError):
            corrupt = True
            return None
    except OSError:
        return None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if corrupt and owned_regular:
            _discard_corrupt_snapshot(path)
    state = {
        "key": dirs,
        "dir_mtimes": dict(block_dir_mtimes),
        "files": files,
        "path_to_idx": path_to_idx,
        "free_slots": [],
        "trigrams": trigrams,
        "text_bytes": text_bytes,
        "posting_count": posting_count,
        "ram_bytes": ram_bytes,
        "over_cap": over_cap,
        "home": home,
        "home_prefix": home_prefix,
        "inotify_fd": -1,
        "wd_to_dir": {},
        "inotify_ok": False,
        "last_check": time.monotonic(),
        "unverified": True,
    }
    if dirty_dirs:
        if not _apply_content_delta(state, dirty_dirs):
            return None
        if not state["free_slots"] and not state["over_cap"]:
            _save_content_snapshot(dirs, state)
    inotify_fd = _inotify_init()
    wd_to_dir: dict[int, str] = {}
    inotify_ok = inotify_fd >= 0
    if inotify_fd >= 0:
        for d in state["dir_mtimes"]:
            wd = _inotify_add_watch(inotify_fd, d)
            if wd >= 0:
                wd_to_dir[wd] = d
            else:
                inotify_ok = False
        if not wd_to_dir:
            try:
                os.close(inotify_fd)
            except OSError:
                pass
            inotify_fd = -1
            inotify_ok = False
    state["inotify_fd"] = inotify_fd
    state["wd_to_dir"] = wd_to_dir
    state["inotify_ok"] = inotify_ok
    _start_verify_files_async(state)
    return state


def _build_content_index(dirs: tuple[str, ...]) -> dict:
    cached = _load_content_snapshot(dirs)
    if cached is not None:
        return cached
    cache_dir = _snapshot_cache_dir()
    cache_abs = os.path.abspath(cache_dir) if cache_dir else ""
    home = os.path.expanduser("~")
    home_prefix = home + "/"
    dir_mtimes: dict[str, int] = {}
    files: list[tuple[str, str, str, str, str, int, int, int] | None] = []
    path_to_idx: dict[str, int] = {}
    trigrams: dict[str, array] = {}
    text_bytes = 0
    posting_count = 0
    ram_bytes = 0
    over_cap = False
    inotify_fd = _inotify_init()
    wd_to_dir: dict[int, str] = {}
    inotify_ok = inotify_fd >= 0
    getsizeof = sys.getsizeof
    stack: list[tuple[str, int]] = [(d, 0) for d in reversed(dirs)]
    while stack:
        dirpath, depth = stack.pop()
        # Register watch BEFORE scanning so concurrent edits land in inotify queue.
        if inotify_fd >= 0:
            wd = _inotify_add_watch(inotify_fd, dirpath)
            if wd >= 0:
                wd_to_dir[wd] = dirpath
            else:
                inotify_ok = False
        try:
            dst = os.stat(dirpath)
            dir_mtimes[dirpath] = dst.st_mtime_ns
        except OSError:
            continue
        try:
            with os.scandir(dirpath) as it:
                for entry in it:
                    name = entry.name
                    if not name or name[0] == ".":
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_dir:
                        if name in _CONTENT_SKIP_DIRS or depth >= CONTENT_MAX_DEPTH:
                            continue
                        if cache_abs and os.path.abspath(entry.path) == cache_abs:
                            continue
                        stack.append((entry.path, depth + 1))
                        continue
                    dot = name.rfind(".")
                    if dot < 0 or name[dot:].lower() not in _CONTENT_EXT_SET:
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode) or st.st_size > CONTENT_MAX_FILE_BYTES:
                        continue
                    if len(path_to_idx) >= CONTENT_MAX_FILES:
                        over_cap = True
                        stack.clear()
                        break
                    raw = _read_capped_regular(entry.path, CONTENT_MAX_FILE_BYTES)
                    if raw is None or b"\x00" in raw:
                        continue
                    text = raw.decode("utf-8", errors="replace")
                    low = text.lower()
                    if low == text:
                        low = text
                    # ``low`` is transient (trigrams only) -> half the text RAM.
                    text_cost = getsizeof(text) + _FILE_ENTRY_OVERHEAD
                    seen_tg = _ascii_trigram_keys(low)
                    new_keys = sum(1 for tg in seen_tg if tg not in trigrams) if seen_tg else 0
                    est_ram = _total_ram_bytes(
                        text_bytes + text_cost,
                        posting_count + len(seen_tg),
                        len(trigrams) + new_keys,
                    )
                    if est_ram > CONTENT_MAX_RAM_BYTES:
                        over_cap = True
                        stack.clear()
                        break
                    text_bytes += text_cost
                    path = entry.path
                    shown = "~" + path[len(home):] if path.startswith(home_prefix) else path
                    idx = len(files)
                    files.append((path, name, shown, text, st.st_mtime_ns, st.st_size, text_cost))
                    path_to_idx[path] = idx
                    if seen_tg:
                        for tg in seen_tg:
                            bucket = trigrams.get(tg)
                            if bucket is None:
                                trigrams[tg] = array("I", (idx,))
                            else:
                                # idx strictly increases during initial build, keeping every bucket sorted.
                                bucket.append(idx)
                        posting_count += len(seen_tg)
                    ram_bytes = est_ram
        except OSError:
            continue
    # Release unused index memory immediately when cap is exceeded.
    if over_cap:
        files = []
        path_to_idx = {}
        trigrams = {}
        text_bytes = 0
        posting_count = 0
        ram_bytes = 0
    if inotify_fd >= 0 and (over_cap or not wd_to_dir):
        try:
            os.close(inotify_fd)
        except OSError:
            pass
        inotify_fd = -1
        wd_to_dir = {}
        inotify_ok = False
    _state = {
        "key": dirs,
        "dir_mtimes": dir_mtimes,
        "files": files,
        "path_to_idx": path_to_idx,
        "free_slots": [],
        "trigrams": trigrams,
        "text_bytes": text_bytes,
        "posting_count": posting_count,
        "ram_bytes": ram_bytes,
        "over_cap": over_cap,
        "home": home,
        "home_prefix": home_prefix,
        "inotify_fd": inotify_fd,
        "wd_to_dir": wd_to_dir,
        "inotify_ok": inotify_ok,
        "last_check": time.monotonic(),
    }
    if not over_cap:
        _save_content_snapshot(dirs, _state)
    return _state


def _content_mtimes_stale(state: dict) -> bool:
    """Fallback staleness check when inotify is unavailable or incomplete: checks dir mtimes AND file (mtime_ns, size)."""
    for d, old_mt in state["dir_mtimes"].items():
        try:
            if os.stat(d).st_mtime_ns != old_mt:
                return True
        except OSError:
            return True
    for entry in state["files"]:
        if entry is None:
            continue
        path, _name, _shown, _raw_text, old_mt, old_sz, _cost = entry
        try:
            st = os.lstat(path)
        except OSError:
            return True
        if st.st_mtime_ns != old_mt or st.st_size != old_sz:
            return True
    return False


def _fallback_check_is_stale(state: dict) -> bool:
    """Rate-limit full lstat scans when inotify is unavailable on large corpora."""
    interval = _fallback_interval()
    if interval > 0 and len(state["path_to_idx"]) > INOTIFY_FALLBACK_MIN_FILES:
        now = time.monotonic()
        if now - state["last_check"] < interval:
            return False
        state["last_check"] = now
    return _content_mtimes_stale(state)


def _sync_content_inotify(state: dict) -> bool:
    """Drain queued inotify events (~1 us on EAGAIN) and apply incremental updates. Return False if rebuild needed."""
    fd = state["inotify_fd"]
    if fd < 0:
        return not _fallback_check_is_stale(state)
    wd_to_dir = state["wd_to_dir"]
    changed_paths: set[str] = set()
    events = _inotify_core().read_events(fd)
    if events is None:
        return False
    for wd, mask, name_bytes in events:
        if mask & _IN_REBUILD_MASK:
            return False
        dirpath = wd_to_dir.get(wd)
        if dirpath is None:
            continue
        if not name_bytes:
            return False
        try:
            name = os.fsdecode(name_bytes)
        except Exception:
            return False
        if name.startswith("."):
            continue
        if mask & _IN_ISDIR:
            if name not in _CONTENT_SKIP_DIRS:
                return False
            continue
        changed_paths.add(os.path.join(dirpath, name))
    if not state["inotify_ok"] and _fallback_check_is_stale(state):
        return False
    for p in changed_paths:
        if not _content_upsert_path(state, p):
            return False
    return True


def _install_content_state(dirs: tuple[str, ...], new_state: dict) -> None:
    old_state = None
    with _CONTENT_IDX_LOCK:
        old_state = _CONTENT_IDX["state"]
        _CONTENT_IDX["state"] = new_state
    if old_state is not None and old_state is not new_state:
        _close_content_inotify(old_state)


def _start_content_build(dirs: tuple[str, ...]) -> None:
    if _CLOSING or not dirs:
        return
    with _CONTENT_IDX_LOCK:
        if _CONTENT_IDX["building"] and _CONTENT_IDX["building_key"] == dirs:
            return
        _CONTENT_IDX["building"] = True
        _CONTENT_IDX["building_key"] = dirs

    def _run() -> None:
        try:
            state = _build_content_index(dirs)
            if _CLOSING:
                _close_content_inotify(state)
                return
            old_state = None
            with _CONTENT_IDX_LOCK:
                if _CONTENT_IDX["building_key"] == dirs:
                    old_state = _CONTENT_IDX["state"]
                    _CONTENT_IDX["state"] = state
                else:
                    old_state = state
            if old_state is not None and old_state is not state:
                _close_content_inotify(old_state)
        finally:
            with _CONTENT_IDX_LOCK:
                if _CONTENT_IDX["building_key"] == dirs:
                    _CONTENT_IDX["building"] = False

    threading.Thread(target=_run, name="content-index", daemon=True).start()


def _verify_snapshot_files(state: dict) -> None:
    gate = state.get("_verify_gate")
    if gate is not None:
        gate.set()
    ev = state.get("_verify_event")
    if ev is not None:
        ev.wait()
    with _CONTENT_IDX_LOCK:
        state.pop("unverified", None)
        paths = [entry[0] for entry in state["files"] if entry is not None]
    lock = state.get("_verify_lock")
    if lock is not None:
        with lock:
            if not state.get("_verify_applied"):
                _verify_snapshot_files_paths(state, paths)
                with _CONTENT_IDX_LOCK:
                    state["_verify_applied"] = True
    else:
        _verify_snapshot_files_paths(state, paths)
    with _CONTENT_IDX_LOCK:
        state.pop("_verify_gate", None)
        state.pop("_verify_event", None)
        state.pop("_verify_lock", None)
        state.pop("_verify_applied", None)


def _query_content_index(state: dict, query: str) -> list[dict] | None:
    """Indexed content hits, or None when the index is over its caps and rg must answer."""
    with _CONTENT_IDX_LOCK:
        needs_verify = "unverified" in state
    if needs_verify:
        _verify_snapshot_files(state)
    with _CONTENT_IDX_LOCK:
        if state["over_cap"]:
            return None
        ql = query.lower()
        trigrams = state["trigrams"]
        lists = []
        seen_tg: set[str] = set()
        for i in range(len(ql) - 2):
            tg = ql[i:i + 3]
            if tg in seen_tg:
                continue
            seen_tg.add(tg)
            bucket = trigrams.get(tg)
            if not bucket:
                return []
            lists.append(bucket)
        if not lists:
            return []
        cand = _intersect_sorted_arrays(lists)
        if not cand:
            return []
        files = state["files"]
        named: list[int] = []
        rest: list[int] = []
        for idx in cand:
            entry = files[idx]
            if entry is None:
                continue
            if match_score(query, entry[1]):
                named.append(idx)
            else:
                rest.append(idx)
        if not named and not rest:
            return []
        named.sort(key=lambda i: -files[i][4])
        rest.sort(key=lambda i: -files[i][4])
        hits: list[dict] = []
        for sc, tier in ((60, named), (50, rest)):
            for idx in tier:
                if len(hits) >= 40:
                    break
                entry = files[idx]
                path, name, shown, raw_text, mt, _sz, _cost = entry
                # Bodies are stored raw only; windowed lowering avoids a 512 KiB copy.
                pos = _find_lowercase_pos(raw_text, ql)
                if pos < 0:
                    continue
                ls = raw_text.rfind("\n", 0, pos) + 1
                le = raw_text.find("\n", pos)
                if le < 0:
                    le = len(raw_text)
                line_text = raw_text[ls:le].strip()
                if ql not in line_text.lower():
                    for ln in raw_text.splitlines():
                        if ql in ln.lower():
                            line_text = ln.strip()
                            break
                hits.append((-sc, -mt, {"kind": "content", "title": name,
                                        "sub": line_text[:120] + " · " + shown,
                                        "score": sc, "action": {"type": "path", "path": path}}))
            if len(hits) >= 40:
                break
        if not hits:
            return []
        # Rank before capping so a strong/new hit behind low-index candidates wins.
        hits.sort(key=lambda h: (h[0], h[1]))
        return [h[2] for h in hits[:40]]


def _try_indexed_content(query: str) -> list[dict] | None:
    q = query.strip()
    if len(q) < 3:
        return []
    dirs = content_dirs()
    if not dirs:
        return []
    key = tuple(dirs)
    need_sync_rebuild = False
    search_state = None
    with _CONTENT_IDX_LOCK:
        state = _CONTENT_IDX["state"]
        if state is None or state["key"] != key:
            state = None
        elif state["over_cap"]:
            now = time.monotonic()
            if now - state["last_check"] < 2.0:
                return None
            state["last_check"] = now
            dir_changed = False
            for d, old_mt in state["dir_mtimes"].items():
                try:
                    if os.stat(d).st_mtime_ns != old_mt:
                        dir_changed = True
                        break
                except OSError:
                    dir_changed = True
                    break
            if not dir_changed:
                return None
            need_sync_rebuild = True
            active = len(state["path_to_idx"])
        elif not _sync_content_inotify(state):
            need_sync_rebuild = True
            active = len(state["path_to_idx"])
        else:
            search_state = state
    if search_state is not None:
        return _query_content_index(search_state, q)
    if state is None:
        _start_content_build(key)
        return None
    if need_sync_rebuild:
        if active <= 1000:
            new_state = _build_content_index(key)
            _install_content_state(key, new_state)
            if new_state["over_cap"]:
                return None
            return _query_content_index(new_state, q)
        _start_content_build(key)
    return None


def _provide_content_rg(query: str, deadline: float) -> list[dict]:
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
    timeout = max(0.01, deadline - time.monotonic() - 0.02)
    home = os.path.expanduser("~")
    hits = []
    for line in run_child(cmd, timeout).split("\n")[:40]:
        if not line:
            continue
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


def provide_content(query: str, deadline: float) -> list[dict]:
    q = query.strip()
    if len(q) < 3:
        return []
    indexed = _try_indexed_content(q)
    if indexed is not None:
        return indexed
    return _provide_content_rg(q, deadline)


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


_ALLOWED_PROVIDERS = frozenset(PROVIDERS)


def _parse_search_opts(req: dict) -> tuple[list[str] | None, float]:
    raw_p = req.get("providers")
    providers: list[str] | None = None
    if isinstance(raw_p, list):
        providers = [p for p in raw_p if isinstance(p, str) and p in _ALLOWED_PROVIDERS]
    raw_b = req.get("budget")
    budget = PROVIDER_BUDGET
    if isinstance(raw_b, (int, float)) and not isinstance(raw_b, bool):
        fb = float(raw_b)
        if fb == fb and fb not in (float("inf"), float("-inf")):
            budget = max(0.05, min(5.0, fb))
    return providers, budget


def _try_inline_provider(name: str, query: str, deadline: float) -> list[dict] | None:
    """Answer directly in-thread when cached or trivially empty, avoiding duplicate stat/which and thread spawn."""
    now = time.monotonic()
    if name == "windows":
        sock_paths = _hypr_socket_paths()
        if sock_paths is not None:
            rows = _ensure_hypr_watcher(sock_paths)
            if rows is not None:
                return _format_window_hits(query, rows)
            return None
        hyprctl = which("hyprctl")
        if not hyprctl:
            return []
        bin_key = _bin_stat_key(hyprctl, os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", ""))
        with _CACHE_LOCK:
            cached = _TTL_CACHE.get("windows")
            rows = cached[2] if (cached and cached[0] == bin_key and now < cached[1]) else None
        if rows is None:
            return None
        return _format_window_hits(query, rows)
    if name == "media":
        playerctl = which("playerctl")
        if not playerctl:
            return []
        ttl = _provider_ttl(_MEDIA_DEFAULT_TTL_SEC)
        if ttl <= 0:
            return None
        bin_key = _bin_stat_key(playerctl, os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""))
        with _CACHE_LOCK:
            cached = _TTL_CACHE.get("media")
            if cached and cached[0] == bin_key:
                rows = cached[2]
                expired = now >= cached[1]
            else:
                rows = None
                expired = False
        if rows is None:
            return None
        if expired:
            _trigger_media_refresh(playerctl, bin_key, ttl)
        return _format_media_hits(query, rows)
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
        q = query.strip().lower()
        hits = []
        for url, netloc, bname, bname_low, netloc_low, url_low in entries:
            sc = _score_fields(q, (bname_low, netloc_low, url_low))
            if sc:
                hits.append({"kind": "bookmark", "title": bname or url, "sub": netloc,
                             "score": sc + 6, "action": {"type": "url", "url": url}})
        return hits
    if name == "history":
        q_clean = query.strip()
        if len(q_clean) < 2:
            return []
        path = os.path.join(helium_dir(), "History")
        try:
            st = os.stat(path)
            stat_key = (st.st_ino, st.st_size, st.st_mtime_ns)
        except OSError:
            return []
        with _HISTORY_LOCK:
            q_hits = _HISTORY_QUERY_CACHE.get((path, stat_key, q_clean.lower()))
            if q_hits is not None:
                return q_hits
            cached = _HISTORY_CACHE.get(path)
            has_cached = bool(cached and cached[0] == stat_key)
        return provide_history(query, deadline) if has_cached else None
    if name == "tabs":
        runtime = os.environ.get("XDG_RUNTIME_DIR")
        return [] if (not runtime or not os.path.exists(os.path.join(runtime, "macshell-helium-audio.sock"))) else None
    if name == "content":
        return _try_indexed_content(query)
    return None


def search(query: str, providers: list[str] | None = None, budget: float = PROVIDER_BUDGET) -> list[dict]:
    if not query.strip():
        return []
    source = list(PROVIDERS) if providers is None else providers
    names = [n for n in source if n in PROVIDERS]
    if not names:
        return []
    deadline = time.monotonic() + budget
    results: dict[str, list[dict]] = {}

    def worker(name: str) -> None:
        try:
            fn = _provide_content_rg if name == "content" else PROVIDERS[name]
            results[name] = fn(query, deadline)
        except Exception:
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


_SPAWNED_DAEMONS: list = []
_SPAWNED_DAEMONS_LOCK = threading.Lock()


def _reap_spawned_daemons() -> None:
    with _SPAWNED_DAEMONS_LOCK:
        alive = []
        for proc in _SPAWNED_DAEMONS:
            try:
                if proc.poll() is None:
                    alive.append(proc)
            except Exception:
                pass
        _SPAWNED_DAEMONS[:] = alive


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
    lock_fd = os.open(path + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(lock_fd, 0o600)
    except OSError:
        pass
    with os.fdopen(lock_fd, "r+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return connect_once()
        except OSError:
            pass
        _reap_spawned_daemons()
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", _ENTRY_SCRIPT, "serve"], env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True, close_fds=True)
        with _SPAWNED_DAEMONS_LOCK:
            _SPAWNED_DAEMONS.append(proc)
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
    while b"\n" not in buf and len(buf) < DAEMON_MAX_LINE_BYTES:
        chunk = sock.recv(65536)
        if not chunk:
            break
        buf += chunk
    if not buf:
        raise OSError("empty daemon response")
    if b"\n" not in buf and len(buf) >= DAEMON_MAX_LINE_BYTES:
        raise OSError("daemon response too large")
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


def client_loop(*, already_ready: bool = False) -> int:
    """Persistent stdin/stdout NDJSON client for SpotlightContent.qml (0 forks per keystroke)."""
    if not already_ready:
        try:
            sys.stdout.write('{"type":"ready"}\n')
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            return 0
    import json
    idle = _client_idle()
    sock = None
    pending = b""
    dropping = False
    quiet_since = time.monotonic()

    def drop_sock() -> None:
        nonlocal sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
            sock = None

    _json_dumps = json.dumps
    _json_loads = json.loads

    def call_daemon_raw(req: dict, timeout: float = 30.0) -> bytes | None:
        nonlocal sock
        payload = _json_dumps(req, separators=(",", ":")).encode("utf-8") + b"\n"
        last_err = None
        for _ in range(2):
            if sock is None:
                sock = _daemon_connect(timeout=timeout)
            try:
                sock.settimeout(timeout)
                sock.sendall(payload)
                buf = b""
                while b"\n" not in buf and len(buf) < DAEMON_MAX_LINE_BYTES:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                if not buf:
                    raise OSError("empty daemon response")
                if b"\n" not in buf and len(buf) >= DAEMON_MAX_LINE_BYTES:
                    raise OSError("daemon response too large")
                line = buf.split(b"\n", 1)[0]
                prefix = b'{"ok":true,"result":'
                if line.startswith(prefix) and line.endswith(b"}"):
                    raw = line[len(prefix):-1]
                    if raw.startswith(b"[") and raw.endswith(b"]"):
                        return raw
                resp = _json_loads(line.decode("utf-8", errors="replace"))
                if not isinstance(resp, dict) or not resp.get("ok"):
                    raise RuntimeError(str((resp or {}).get("error") if isinstance(resp, dict) else "daemon error"))
                res = resp.get("result")
                return _json_dumps(res if isinstance(res, list) else [], separators=(",", ":")).encode("utf-8")
            except (OSError, ValueError) as err:
                last_err = err
                drop_sock()
        raise OSError(f"daemon unavailable: {last_err}")

    def emit(obj: dict) -> None:
        sys.stdout.buffer.write(_json_dumps(obj, separators=(",", ":")).encode("utf-8") + b"\n")
        sys.stdout.buffer.flush()

    def emit_search_raw(req_id, raw_result: bytes) -> None:
        id_bytes = _json_dumps(req_id, separators=(",", ":")).encode("utf-8")
        sys.stdout.buffer.write(b'{"id":' + id_bytes + b',"ok":true,"result":' + raw_result + b"}\n")
        sys.stdout.buffer.flush()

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
            buf = pending + data
            if b"\n" not in buf:
                if dropping or len(buf) > CLIENT_MAX_LINE_BYTES:
                    if not dropping:
                        emit({"ok": False, "error": "request too large"})
                    pending = b""
                    dropping = True
                else:
                    pending = buf
                continue
            *lines, pending = buf.split(b"\n")
            if dropping:
                lines.pop(0)
                dropping = False
            if len(pending) > CLIENT_MAX_LINE_BYTES:
                emit({"ok": False, "error": "request too large"})
                pending = b""
                dropping = True
            decoded: list[tuple[str, object]] = []
            for line in lines:
                if len(line) > CLIENT_MAX_LINE_BYTES:
                    decoded.append(("too_large", None))
                    continue
                if not line.strip():
                    continue
                try:
                    req = _json_loads(line.decode("utf-8", errors="replace"))
                except (ValueError, RecursionError):
                    decoded.append(("bad_request", None))
                    continue
                if not isinstance(req, dict):
                    decoded.append(("bad_request", None))
                    continue
                decoded.append(("request", req))
            superseded_searches: set[int] = set()
            prev_search = -1
            prev_root = None
            for i, (kind, req) in enumerate(decoded):
                if kind == "request" and isinstance(req, dict):
                    op_val = req.get("op") or req.get("cmd")
                    op_low = op_val.strip().lower() if isinstance(op_val, str) else ""
                    if op_low == "search":
                        raw_root = req.get("root")
                        root_key = os.path.normpath(os.path.expanduser(str(raw_root))) if raw_root else ""
                        if prev_search >= 0 and root_key == prev_root:
                            superseded_searches.add(prev_search)
                        prev_search = i
                        prev_root = root_key
                        continue
                prev_search = -1
                prev_root = None
            for i, (kind, req) in enumerate(decoded):
                if kind == "too_large":
                    emit({"ok": False, "error": "request too large"})
                    continue
                if kind == "bad_request":
                    emit({"ok": False, "error": "bad request"})
                    continue
                assert isinstance(req, dict)
                req_id = _safe_req_id(req["id"]) if "id" in req else 0
                op = req.get("op") or req.get("cmd")
                if isinstance(op, str):
                    op_low = op.strip().lower()
                else:
                    op_low = ""
                if op_low == "search" and i in superseded_searches:
                    continue
                if op_low == "ping":
                    emit({"id": req_id, "ok": True, "result": {"pong": True}})
                elif op_low == "stop":
                    drop_sock()
                    _daemon_stop()
                    emit({"id": req_id, "ok": True, "result": {"stopped": True}})
                elif op_low == "search":
                    query = str(req.get("query") or "")[:200]
                    providers, budget = _parse_search_opts(req)
                    dreq: dict = {"op": "search", "query": query}
                    if providers is not None:
                        dreq["providers"] = providers
                    if "budget" in req:
                        dreq["budget"] = budget
                    try:
                        raw_out = call_daemon_raw(dreq)
                    except Exception:
                        try:
                            out = search(query, providers=providers, budget=budget)
                        except Exception as err:
                            emit({"id": req_id, "ok": False, "error": str(err)})
                            continue
                        emit({"id": req_id, "ok": True, "result": out if isinstance(out, list) else []})
                        continue
                    if raw_out is None:
                        emit({"id": req_id, "ok": True, "result": []})
                    else:
                        emit_search_raw(req_id, raw_out)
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
    try:
        bind_lock_fd = os.open(path + ".bind.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError:
        return 1
    try:
        os.fchmod(bind_lock_fd, 0o600)
    except OSError:
        pass
    bind_lock = os.fdopen(bind_lock_fd, "r+", encoding="utf-8")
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
                return 0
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
            srv.bind(bind_target)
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

    _reset_closing()
    _hypr_paths = _hypr_socket_paths()
    if _hypr_paths is not None:
        _ensure_hypr_watcher(_hypr_paths)
    _cdirs = content_dirs()
    if _cdirs:
        _start_content_build(tuple(_cdirs))

    idle = _daemon_idle()
    stop = threading.Event()
    wake_r, wake_w = _make_wake_pipe()
    wake_lock = threading.Lock()
    wake_w_box = [wake_w]
    # Watch the socket directory for unlink/replace instead of polling.
    socket_dir = os.path.dirname(path) or "."
    sock_inotify_fd = _inotify_init()
    if sock_inotify_fd >= 0:
        sock_dir_mask = _IN_DELETE | _IN_MOVED_FROM | _IN_MOVED_TO | _IN_DELETE_SELF | _IN_MOVE_SELF | _IN_UNMOUNT
        sock_dir_wd = _inotify_add_watch_mask(sock_inotify_fd, socket_dir, sock_dir_mask)
        if sock_dir_wd < 0:
            try:
                os.close(sock_inotify_fd)
            except OSError:
                pass
            sock_inotify_fd = -1

    def wake() -> None:
        with wake_lock:
            w_fd = wake_w_box[0]
            if w_fd >= 0:
                try:
                    os.write(w_fd, b"\x01")
                except OSError:
                    pass

    in_flight = [0]
    active_lock = threading.Lock()
    conns: set = set()
    threads: set[threading.Thread] = set()
    last = [time.monotonic()]
    client_sem = threading.BoundedSemaphore(32)

    signalled = [False]
    signal_main = threading.current_thread() is threading.main_thread()
    old_wfd = None

    def on_signal(_sig, _frame):
        signalled[0] = True

    if signal_main:
        try:
            old_wfd = signal.set_wakeup_fd(wake_w, warn_on_full_buffer=False)
            signal.signal(signal.SIGTERM, on_signal)
            signal.signal(signal.SIGINT, on_signal)
        except (OSError, ValueError):
            pass

    def socket_identity_ok() -> bool:
        if bound_inode is None:
            return True
        try:
            info = os.lstat(path)
        except OSError:
            return False
        return stat.S_ISSOCK(info.st_mode) and info.st_ino == bound_inode

    def handle(conn) -> None:
        cur_thread = threading.current_thread()
        deadline = None
        try:
            buf = b""
            while not stop.is_set():
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    deadline = None
                    if len(line) > DAEMON_MAX_LINE_BYTES:
                        try:
                            conn.sendall(b'{"ok":false,"error":"request too large"}\n')
                        except OSError:
                            return
                        continue
                    if not line.strip():
                        continue
                    want_stop = False
                    with active_lock:
                        in_flight[0] += 1
                        last[0] = time.monotonic()
                    try:
                        try:
                            req = json.loads(line.decode("utf-8", errors="replace"))
                        except (ValueError, RecursionError):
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
                                    query = str(req.get("query") or "")[:200]
                                    providers, budget = _parse_search_opts(req)
                                    resp = {"ok": True, "result": search(query, providers=providers, budget=budget)}
                                except Exception as error:
                                    resp = {"ok": False, "error": str(error)}
                            else:
                                resp = {"ok": False, "error": "unsupported request"}
                        try:
                            encoded = json.dumps(resp, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
                        except (ValueError, TypeError):
                            encoded = b'{"ok":false,"error":"invalid response"}\n'
                        try:
                            conn.settimeout(5.0)
                            conn.sendall(encoded)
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
                            became_idle = in_flight[0] == 0
                        if became_idle:
                            wake()
                if len(buf) > DAEMON_MAX_LINE_BYTES:
                    try:
                        conn.sendall(b'{"ok":false,"error":"request too large"}\n')
                    except OSError:
                        pass
                    break
                if buf:
                    if deadline is None:
                        deadline = time.monotonic() + 5.0
                    remaining_read = deadline - time.monotonic()
                    if remaining_read <= 0:
                        break
                    try:
                        conn.settimeout(remaining_read)
                        chunk = conn.recv(65536)
                    except socket.timeout:
                        break
                    except OSError:
                        break
                else:
                    deadline = None
                    try:
                        conn.settimeout(None)
                        chunk = conn.recv(65536)
                    except (socket.timeout, OSError):
                        break
                if not chunk:
                    break
                buf += chunk
                if b"\n" not in buf and len(buf) > DAEMON_MAX_LINE_BYTES:
                    try:
                        conn.sendall(b'{"ok":false,"error":"request too large"}\n')
                    except OSError:
                        pass
                    break
        finally:
            with active_lock:
                conns.discard(conn)
                threads.discard(cur_thread)
                last[0] = time.monotonic()
            try:
                conn.close()
            except OSError:
                pass
            client_sem.release()

    try:
        while not stop.is_set():
            if signalled[0]:
                stop.set()
                break
            if not socket_identity_ok():
                stop.set()
                wake()
                break
            with active_lock:
                busy = in_flight[0] > 0
                remaining = idle - (time.monotonic() - last[0])
            if remaining <= 0 and not busy:
                break
            # 0 Hz idle wakeups; a directory inotify watch wakes on stale-socket events.
            watch_fds = [srv, wake_r]
            if sock_inotify_fd >= 0:
                watch_fds.append(sock_inotify_fd)
                sel_timeout = None if busy else max(0.01, remaining)
            else:
                # Fallback only when inotify is unavailable: bounded 2 s stale-socket recheck.
                sel_timeout = 2.0 if busy else max(0.01, min(remaining, 2.0))
            try:
                ready, _, _ = select.select(watch_fds, [], [], sel_timeout)
            except (OSError, ValueError):
                break
            if signalled[0]:
                stop.set()
                break
            if wake_r in ready:
                _inotify_core().drain_nonblocking(wake_r)
                if stop.is_set():
                    break
            if sock_inotify_fd >= 0 and sock_inotify_fd in ready:
                _inotify_core().drain(sock_inotify_fd)
                if not socket_identity_ok():
                    stop.set()
                    wake()
                    break
            if srv not in ready:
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
            if not client_sem.acquire(blocking=False):
                try:
                    conn.settimeout(1.0)
                    conn.sendall(b'{"ok":false,"error":"busy"}\n')
                except OSError:
                    pass
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            try:
                t = threading.Thread(target=handle, args=(conn,), daemon=True)
                with active_lock:
                    conns.add(conn)
                    threads.add(t)
                    last[0] = time.monotonic()
                t.start()
            except Exception:
                client_sem.release()
                with active_lock:
                    conns.discard(conn)
                try:
                    conn.close()
                except OSError:
                    pass
    finally:
        if signal_main:
            try:
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                signal.signal(signal.SIGINT, signal.SIG_IGN)
            except (OSError, ValueError):
                pass
            if old_wfd is not None:
                try:
                    signal.set_wakeup_fd(old_wfd)
                except (OSError, ValueError):
                    pass
        stop.set()
        try:
            srv.close()
        except OSError:
            pass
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
        with wake_lock:
            for fd in (wake_r, wake_w):
                try:
                    os.close(fd)
                except OSError:
                    pass
            wake_w_box[0] = -1
        if sock_inotify_fd >= 0:
            try:
                os.close(sock_inotify_fd)
            except OSError:
                pass
            sock_inotify_fd = -1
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
        try:
            return client_loop()
        except (BrokenPipeError, OSError):
            try:
                devnull = os.open(os.devnull, os.O_WRONLY)
                os.dup2(devnull, 1)
                os.close(devnull)
            except OSError:
                pass
            return 0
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
        os._exit(0)
    if len(argv) >= 2 and argv[1] == "stop":
        _daemon_stop()
        return 0
    sys.stdout.write("[]")
    return 0
