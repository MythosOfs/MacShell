#!/usr/bin/env python3
"""Core implementation for MacShell Spotlight full-text + filename + metadata search & Quick Look preview.

Loaded lazily by the thin CLI wrapper `spotlight-search.py` (client mode emits {"type":"ready"} before
importing this module or json).
"""

from __future__ import annotations

from array import array
from bisect import bisect_left
import gc
import heapq
import math
import os
import select
import stat
import struct
import sys
import threading
import time

try:
    from _json import encode_basestring_ascii as _quote
except ImportError:
    from json.encoder import py_encode_basestring_ascii as _quote


def dumps(value) -> str:
    """Compact JSON for the flat results of this script (None, str, bool, int, float, list, dict), like json.dumps."""
    if value is None:
        return "null"
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            return "null"
        return repr(value)
    if isinstance(value, int):
        return repr(value)
    if isinstance(value, dict):
        return "{" + ",".join(_quote(k) + ":" + dumps(v) for k, v in value.items()) + "}"
    return "[" + ",".join(dumps(v) for v in value) + "]"


_INDEX_CORE = None


def _index_core():
    global _INDEX_CORE
    if _INDEX_CORE is None:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spotlight_index_core.py")
        existing = sys.modules.get("macshell_spotlight_index_core")
        if existing is not None and getattr(existing, "__file__", None) == path:
            _INDEX_CORE = existing
        else:
            spec = importlib.util.spec_from_file_location("macshell_spotlight_index_core", path)
            if spec is None or spec.loader is None:
                raise RuntimeError("spotlight_index_core.py not found next to spotlight_search_core.py")
            mod = importlib.util.module_from_spec(spec)
            old = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = old
            sys.modules["macshell_spotlight_index_core"] = mod
            _INDEX_CORE = mod
    return _INDEX_CORE


def _ai_core():
    return _index_core().ai_core()


def _vec_accel_reset() -> None:
    _index_core().vec_accel_reset()


def _vec_accel():
    return _index_core().vec_accel()


def _ascii_trigram_keys(low: str) -> set[str]:
    return _index_core().ascii_trigram_keys(low, get_accel=_vec_accel)


def _which(name: str) -> str:
    return _index_core().which(name)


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
        pid = os.posix_spawn(argv[0], argv, os.environ, file_actions=file_actions)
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


def _kill_pid(pid: int) -> None:
    try:
        os.kill(pid, 9)
    except OSError:
        pass


def _collect_capture(pid: int, r_fd: int, deadline: float, *, read_output: bool = True, live=None) -> bytes:
    chunks: list[bytes] = []
    try:
        if not read_output:
            _kill_pid(pid)
            return b""
        poller = select.poll()
        poller.register(r_fd, select.POLLIN)
        if live is not None:
            poller.register(live.stdin_fd, select.POLLIN)
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                _kill_pid(pid)
                break
            ev = poller.poll(int(rem * 1000) + 1)
            if not ev:
                _kill_pid(pid)
                break
            if live is not None and live.interrupted():
                _kill_pid(pid)
                return b""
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
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
    return b"".join(chunks)


# Preview must never expose credential stores or system files, and must not follow symlinks.
SENSITIVE_DIR_PARTS = {".ssh", ".gnupg", ".pki", ".aws", ".password-store", ".kube"}
SENSITIVE_PREFIXES = ("/etc", "/proc", "/sys", "/dev", "/root", "/boot")
SENSITIVE_SUBSTRINGS = ("/.local/share/keyrings", "/.mozilla/", "/.config/chromium/", "/.config/google-chrome/")


def _safe_preview_path(p: str) -> str | None:
    try:
        st = os.lstat(p)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return None
    real = os.path.realpath(p)
    parts = real.split(os.sep)
    if parts and any(part in SENSITIVE_DIR_PARTS for part in parts):
        return None
    if any(real == prefix or real.startswith(prefix + "/") for prefix in SENSITIVE_PREFIXES) \
            or any(part in real for part in SENSITIVE_SUBSTRINGS):
        return None
    return real


SKIP_DIRS = {
    ".git",
    ".cache",
    ".local",
    ".npm",
    ".cargo",
    ".rustup",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "target",
    "build",
}

TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".json", ".js", ".mjs", ".ts", ".tsx", ".py",
    ".qml", ".sh", ".bash", ".fish", ".lua", ".toml", ".yaml", ".yml", ".ini",
    ".conf", ".cfg", ".css", ".html", ".xml", ".c", ".cpp", ".h", ".rs", ".go",
    ".csv", ".log", ".org", ".tex",
}

PREVIEW_DEFAULT_CHARS = 24000      # 2400 silently cut most docs mid-sentence; 24k stays light in TextArea + JSON
PREVIEW_MAX_CHARS = 65536
RG_OVERLAP_DELAY_S = 0.010         # start rg inside a longer name walk (fast hit queries never pay the spawn)
WALK_PROBE_LIMIT = 128             # smaller trees use the pure-Python walk; larger ones probe then walk natively
WALK_FIND_MAX_NODES = 250000
WALK_RECORD_BYTES = 256 * 1024
_WALK_ACCEL = {"checked": False, "entry": None}
_WALK_ACCEL_LOCK = threading.Lock()
CLIENT_MAX_LINE_BYTES = 1 * 1024 * 1024
_TRIGRAM_ITEM_BYTES = 4
_TRIGRAM_KEY_OVERHEAD = 192
_FILE_ENTRY_OVERHEAD = 160


def _walk_accel_reset() -> None:
    with _WALK_ACCEL_LOCK:
        _WALK_ACCEL.update(checked=False, entry=None)


def _walk_accel():
    """Optional libspotlight_walk.so: (ctypes, find_fn, probe_fn, skip_array, nskip); None falls back to Python."""
    if _WALK_ACCEL["checked"]:
        return _WALK_ACCEL["entry"]
    with _WALK_ACCEL_LOCK:
        if _WALK_ACCEL["checked"]:
            return _WALK_ACCEL["entry"]
        entry = None
        try:
            import ctypes
            candidates = []
            if "MACSHELL_SPOTLIGHT_WALK_LIB" in os.environ:
                override = (os.environ.get("MACSHELL_SPOTLIGHT_WALK_LIB") or "").strip()
                if override:
                    candidates.append(os.path.expanduser(override))
            else:
                candidates.append(os.path.expanduser("~/.local/lib/macshell-ai/libspotlight_walk.so"))
                candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "libspotlight_walk.so"))
            skip = tuple(sorted(SKIP_DIRS))
            skip_arr = (ctypes.c_char_p * len(skip))(*[s.encode("utf-8") for s in skip])
            for path in candidates:
                if not path or not os.path.isfile(path):
                    continue
                try:
                    lib = ctypes.CDLL(path)
                    find_fn = lib.spotlight_walk_find
                    find_fn.restype = ctypes.c_int
                    find_fn.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p,
                                        ctypes.c_size_t, ctypes.c_size_t, ctypes.c_longlong, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
                    probe_fn = lib.spotlight_walk_probe
                    probe_fn.restype = ctypes.c_size_t
                    probe_fn.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
                except (OSError, AttributeError):
                    continue
                entry = (ctypes, find_fn, probe_fn, skip_arr, len(skip))
                break
        except ImportError:
            entry = None
        _WALK_ACCEL.update(checked=True, entry=entry)
        return entry


def _walk_accel_probe(entry, roots: list[str]) -> int:
    ctypes, _find, probe_fn, skip_arr, nskip = entry
    total = 0
    for base in roots:
        limit = WALK_PROBE_LIMIT - total
        if limit <= 0:
            return WALK_PROBE_LIMIT
        total += int(probe_fn(os.fsencode(base), skip_arr, nskip, limit))
    return total


def _walk_accel_records(entry, roots: list[str], ql: str, cap: int, deadline: float):
    ctypes, find_fn, _probe, skip_arr, nskip = entry
    buf = ctypes.create_string_buffer(WALK_RECORD_BYTES)
    records: list[tuple[str, str]] = []
    needle = ql.encode("ascii")
    deadline_ns = int(deadline * 1e9)
    for base in roots:
        if len(records) >= cap:
            break
        out_len = ctypes.c_size_t(0)
        n = find_fn(os.fsencode(base), skip_arr, nskip, needle, cap - len(records), WALK_FIND_MAX_NODES,
                    deadline_ns, buf, WALK_RECORD_BYTES, ctypes.byref(out_len))
        if n < 0:
            return None
        data = buf.raw[:out_len.value]
        pos = 0
        end_data = len(data)
        while pos < end_data:
            kind = chr(data[pos])
            nul = data.find(b"\0", pos + 1)
            if nul < 0:
                return None
            records.append((kind, os.fsdecode(data[pos + 1:nul])))
            pos = nul + 1
    return records


def _total_ram_bytes(text_bytes: int, posting_count: int, num_trigrams: int) -> int:
    return text_bytes + posting_count * _TRIGRAM_ITEM_BYTES + num_trigrams * _TRIGRAM_KEY_OVERHEAD


def _posting_add(bucket: array, idx: int) -> bool:
    """Insert idx into sorted array('I') without duplicates. Return True if newly inserted."""
    return _index_core().posting_add(bucket, idx)


def _name_trigrams(name_low: str) -> set[str]:
    if len(name_low) < 3:
        return set()
    return {name_low[i:i + 3] for i in range(len(name_low) - 2)}


def _index_name_trigrams(entry_trigrams: dict[str, array], name_low: str, eidx: int) -> int:
    """Add eidx to the basename trigram postings; return how many postings were created."""
    added = 0
    for tg in _name_trigrams(name_low):
        bucket = entry_trigrams.get(tg)
        if bucket is None:
            entry_trigrams[tg] = array("I", (eidx,))
            added += 1
        elif _posting_add(bucket, eidx):
            added += 1
    return added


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


def _index_ram_bytes(idx: dict) -> int:
    entry_trigrams = idx.get("entry_trigrams") or {}
    return _total_ram_bytes(
        idx["text_bytes"],
        idx["posting_count"] + idx.get("entry_posting_count", 0),
        len(idx["trigrams"]) + len(entry_trigrams),
    )


def _persist_entry_trigrams_locked(idx: dict) -> None:
    if not idx.pop("_persist_entry_trigrams", False):
        return
    if (idx.get("over_entry_cap") or idx.get("over_text_cap") or
            idx.get("free_entry_slots") or idx.get("free_text_slots")):
        return
    root = idx.get("root")
    if root:
        _save_search_snapshot(root, idx)


def _reindex_entry_name(idx: dict, eidx: int, old_name: str, new_name: str) -> None:
    entry_trigrams = idx.get("entry_trigrams")
    if entry_trigrams is None or old_name == new_name:
        return
    count = idx.get("entry_posting_count", 0)
    for tg in _name_trigrams(old_name):
        bucket = entry_trigrams.get(tg)
        if bucket is not None:
            removed, empty = _posting_discard(bucket, eidx)
            if removed:
                count -= 1
            if empty:
                del entry_trigrams[tg]
    count += _index_name_trigrams(entry_trigrams, new_name, eidx)
    idx["entry_posting_count"] = count
    idx["ram_bytes"] = _index_ram_bytes(idx)


def _entry_trigram_index(idx: dict) -> dict[str, array]:
    """Basename trigram postings, warmed in the background; wait for or build them on demand."""
    while True:
        with _INDEX_LOCK:
            entry_trigrams = idx.get("entry_trigrams")
            if entry_trigrams is not None:
                return entry_trigrams
            thread = idx.get("_warm_thread")
            done = idx.get("_warm_done")
            waiting = (thread is not None and done is not None and thread.is_alive()
                       and not done.is_set() and not _INDEX_STOP)
        if not waiting:
            break
        done.wait()
    with _INDEX_LOCK:
        entry_trigrams = idx.get("entry_trigrams")
        if entry_trigrams is not None:
            return entry_trigrams
        entry_trigrams = {}
        count = 0
        for eidx, item in enumerate(idx["entries"]):
            if item is not None:
                count += _index_name_trigrams(entry_trigrams, item[5], eidx)
        idx["entry_trigrams"] = entry_trigrams
        idx["entry_posting_count"] = count
        idx["ram_bytes"] = _index_ram_bytes(idx)
        _persist_entry_trigrams_locked(idx)
        return entry_trigrams


def _warm_entry_trigrams_run(idx: dict, stop_ev: threading.Event, gate: threading.Event,
                             done_ev: threading.Event) -> None:
    try:
        gate.wait(0.05)
        while not stop_ev.is_set() and not _INDEX_STOP:
            with _INDEX_LOCK:
                if idx.get("entry_trigrams") is not None:
                    return
                entries = list(idx["entries"])
                version = idx.get("entry_version", 0)
            trigrams: dict[str, array] = {}
            count = 0
            restarted = False
            for eidx, item in enumerate(entries):
                if (eidx & 255) == 0:
                    with _INDEX_LOCK:
                        if stop_ev.is_set() or _INDEX_STOP or idx.get("entry_trigrams") is not None:
                            return
                        if idx.get("entry_version", 0) != version:
                            restarted = True
                            break
                if item is not None:
                    count += _index_name_trigrams(trigrams, item[5], eidx)
            if restarted:
                continue
            with _INDEX_LOCK:
                if stop_ev.is_set() or _INDEX_STOP or idx.get("entry_trigrams") is not None:
                    return
                if idx.get("entry_version", 0) != version:
                    continue
                idx["entry_trigrams"] = trigrams
                idx["entry_posting_count"] = count
                idx["ram_bytes"] = _index_ram_bytes(idx)
                _persist_entry_trigrams_locked(idx)
                return
    finally:
        done_ev.set()


def _start_entry_trigram_warm(idx: dict) -> None:
    if _INDEX_STOP or _INDEX_LOCK is None:
        return
    with _INDEX_LOCK:
        if idx.get("entry_trigrams") is not None:
            return
        existing = idx.get("_warm_thread")
        if existing is not None and existing.is_alive():
            return
        stop_ev = threading.Event()
        gate = threading.Event()
        done_ev = threading.Event()
        idx["_warm_stop"] = stop_ev
        idx["_warm_done"] = done_ev
        thread = threading.Thread(target=_warm_entry_trigrams_run,
                                  args=(idx, stop_ev, gate, done_ev),
                                  name="spotlight-entry-trigrams", daemon=True)
        # published only once started: a concurrent close joins it without holding the lock
        thread.start()
        idx["_warm_thread"] = thread
    gate.set()


def _stop_entry_trigram_warm(idx: dict | None) -> None:
    if idx is None:
        return
    stop_ev = idx.get("_warm_stop")
    if stop_ev is not None:
        stop_ev.set()
    thread = idx.get("_warm_thread")
    if thread is not None and thread is not threading.current_thread():
        thread.join()


def _basename_trigram_entries(entry_trigrams: dict[str, array], entries: list,
                              ql: str) -> list:
    """Entries whose basename contains every trigram of ql, in entry order."""
    lists = []
    seen_tg: set[str] = set()
    for i in range(len(ql) - 2):
        tg = ql[i:i + 3]
        if tg in seen_tg:
            continue
        seen_tg.add(tg)
        bucket = entry_trigrams.get(tg)
        if not bucket:
            return []
        lists.append(bucket)
    return [entries[i] for i in _intersect_sorted_arrays(lists)]


def _posting_discard(bucket: array, idx: int) -> tuple[bool, bool]:
    """Remove idx from sorted array('I'). Return (removed, now_empty)."""
    pos = bisect_left(bucket, idx)
    if pos < len(bucket) and bucket[pos] == idx:
        del bucket[pos]
        return True, len(bucket) == 0
    return False, len(bucket) == 0


def _intersect_sorted_arrays(lists: list) -> list[int] | array:
    return _index_core().intersect_sorted_arrays(lists, get_accel=_vec_accel)


def _safe_req_id(val):
    """Allow only int (excluding bool) or str (max 64 chars); otherwise None."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        return val[:64]
    return None


def safe_stat(p: str) -> tuple[int, float]:
    try:
        st = os.stat(p)
        return int(st.st_size), float(st.st_mtime)
    except OSError:
        return 0, 0.0


INDEX_MAX_ENTRIES = 50000
INDEX_MAX_TEXT_FILES = 4096
INDEX_MAX_FILE_BYTES = 256 * 1024
INDEX_MAX_RAM_BYTES = 64 * 1024 * 1024
INDEX_MAX_ROOTS = 4
INOTIFY_FALLBACK_INTERVAL = 2.0
INOTIFY_FALLBACK_MIN_FILES = 64
INDEX_BUILD_WAIT = 0.0
FALLBACK_BUILD_DEADLINE = 0.005
FALLBACK_BUILD_MAX_ENTRIES = 64
# Give an immediate first keystroke the GIL before the background crawl starts.
_INDEX_BUILD_START_DELAY = 0.015

_INDEX_ENABLED = False
_INDEX_LOCK = threading.Lock()
_ROOT_INDEXES: dict[str, dict] = {}
_INDEX_BUILDING: set[str] = set()
_INDEX_BUILD_EVENTS: dict[str, threading.Event] = {}
_INDEX_STOP = False
_INDEX_WAKE_FD = -1     # written after every index build, so the client can complete its last answer


class _LiveSearch:
    """One search of the running client: shows its first hits early and gives way to newer input."""

    def __init__(self, stdin_fd: int, show) -> None:
        self.stdin_fd = stdin_fd
        self.show = show
        self.index_pending = False
        self.stopped = False

    def interrupted(self) -> bool:
        if not self.stopped:
            self.stopped = bool(select.select([self.stdin_fd], [], [], 0)[0])
        return self.stopped


def _fallback_interval() -> float:
    raw = os.environ.get("MACSHELL_SPOTLIGHT_FALLBACK_INTERVAL")
    if raw is not None:
        try:
            return max(0.0, min(60.0, float(raw)))
        except ValueError:
            pass
    return INOTIFY_FALLBACK_INTERVAL


def _scan_roots_for(root: str) -> list[str]:
    return [p for p in (os.path.join(root, name) for name in
                        ("Documents", "Desktop", "Downloads", "Pictures", "Notes", "Projects", "src"))
            if os.path.isdir(p)] or [root]


# ── Linux inotify support (lazy-loaded only in client_loop index mode) ───────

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
                raise RuntimeError("inotify_core.py not found next to spotlight_search_core.py")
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
    return _inotify_core().add_watch(fd, path, _IN_WATCH_MASK)


def _close_root_inotify(idx: dict | None) -> None:
    if idx is None:
        return
    _stop_entry_trigram_warm(idx)
    fd = idx.get("inotify_fd", -1)
    if fd >= 0:
        idx["inotify_fd"] = -1
        try:
            os.close(fd)
        except OSError:
            pass


def _close_all_root_indexes() -> None:
    old_list: list[dict] = []
    if _INDEX_LOCK is not None:
        with _INDEX_LOCK:
            old_list = list(_ROOT_INDEXES.values())
            _ROOT_INDEXES.clear()
    else:
        old_list = list(_ROOT_INDEXES.values())
        _ROOT_INDEXES.clear()
    for idx in old_list:
        _close_root_inotify(idx)


def _root_remove_text(idx: dict, fpath: str) -> None:
    tidx = idx["text_by_path"].pop(fpath, None)
    if tidx is None:
        return
    text_files = idx["text_files"]
    item = text_files[tidx]
    if item is None:
        return
    _p, _sz, _mt, _mns, raw_text, text_cost = item
    trigrams = idx["trigrams"]
    # Lowercase copy is not retained; recompute on (rare) removal.
    low = raw_text if raw_text.islower() else raw_text.lower()
    if len(low) >= 3:
        for tg in _ascii_trigram_keys(low):
            bucket = trigrams.get(tg)
            if bucket is not None:
                removed, empty = _posting_discard(bucket, tidx)
                if removed:
                    idx["posting_count"] -= 1
                if empty:
                    del trigrams[tg]
    idx["text_bytes"] -= text_cost
    idx["ram_bytes"] = _index_ram_bytes(idx)
    text_files[tidx] = None
    idx["free_text_slots"].append(tidx)


def _root_remove_entry(idx: dict, fpath: str) -> None:
    _root_remove_text(idx, fpath)
    eidx = idx["entry_by_path"].pop(fpath, None)
    if eidx is None:
        return
    item = idx["entries"][eidx]
    _reindex_entry_name(idx, eidx, item[5] if item is not None else "", "")
    idx["entries"][eidx] = None
    idx["free_entry_slots"].append(eidx)
    idx["entry_version"] = idx.get("entry_version", 0) + 1


def _root_upsert_path(idx: dict, path: str) -> bool:
    """Incrementally update/remove one file in root index. Return False if a full rebuild is required."""
    name = os.path.basename(path)
    if not name or name[0] == ".":
        return True
    try:
        st = os.lstat(path)
    except OSError:
        _root_remove_entry(idx, path)
        return True
    is_sym = stat.S_ISLNK(st.st_mode)
    if stat.S_ISDIR(st.st_mode):
        return name in SKIP_DIRS
    if is_sym:
        try:
            if os.path.isdir(path):
                return name in SKIP_DIRS
        except OSError:
            pass
    is_reg = (not is_sym) and stat.S_ISREG(st.st_mode)
    sz = int(st.st_size)
    mt = float(st.st_mtime)
    mns = int(st.st_mtime_ns)
    entry_by_path = idx["entry_by_path"]
    entries = idx["entries"]
    eidx = entry_by_path.get(path)
    rec = (path, False, sz, mt, mns, name.lower())
    if eidx is not None:
        old_rec = entries[eidx]
        entries[eidx] = rec
        if old_rec is None or old_rec[0] != path or old_rec[5] != rec[5]:
            idx["entry_version"] = idx.get("entry_version", 0) + 1
        _reindex_entry_name(idx, eidx, old_rec[5] if old_rec is not None else "", rec[5])
    else:
        if len(entry_by_path) >= INDEX_MAX_ENTRIES:
            return False
        free_e = idx["free_entry_slots"]
        if free_e:
            eidx = free_e.pop()
            entries[eidx] = rec
        else:
            eidx = len(entries)
            entries.append(rec)
        entry_by_path[path] = eidx
        idx["entry_version"] = idx.get("entry_version", 0) + 1
        _reindex_entry_name(idx, eidx, "", rec[5])
    if idx["over_text_cap"]:
        return True
    text_capped = idx.get("text_capped", False)
    if text_capped and path not in idx["text_by_path"]:
        return True
    dot = name.rfind(".")
    if not is_reg or dot < 0 or name[dot:].lower() not in TEXT_EXTS or sz > INDEX_MAX_FILE_BYTES:
        _root_remove_text(idx, path)
        return True
    tidx = idx["text_by_path"].get(path)
    if tidx is not None:
        item = idx["text_files"][tidx]
        if item is not None and item[1] == sz and item[3] == mns:
            return True
    raw = _read_capped_regular(path, INDEX_MAX_FILE_BYTES)
    if raw is None or b"\x00" in raw:
        _root_remove_text(idx, path)
        return True
    _root_remove_text(idx, path)
    text = raw.decode("utf-8", errors="replace")
    low = text.lower()
    if low == text:
        low = text
    # ``low`` is only transient here (trigram extraction); it is not retained.
    text_cost = sys.getsizeof(text) + _FILE_ENTRY_OVERHEAD
    trigrams = idx["trigrams"]
    seen_tg = _ascii_trigram_keys(low)
    new_keys = sum(1 for tg in seen_tg if tg not in trigrams) if seen_tg else 0
    est_ram = _total_ram_bytes(
        idx["text_bytes"] + text_cost,
        idx["posting_count"] + len(seen_tg) + idx.get("entry_posting_count", 0),
        len(trigrams) + new_keys + len(idx.get("entry_trigrams") or ()),
    )
    if est_ram > INDEX_MAX_RAM_BYTES:
        return False
    if len(idx["text_by_path"]) >= INDEX_MAX_TEXT_FILES:
        idx["text_capped"] = True
        return True
    t_rec = (path, sz, mt, mns, text, text_cost)
    text_files = idx["text_files"]
    free_t = idx["free_text_slots"]
    if free_t:
        tidx = free_t.pop()
        text_files[tidx] = t_rec
    else:
        tidx = len(text_files)
        text_files.append(t_rec)
    idx["text_by_path"][path] = tidx
    idx["text_bytes"] += text_cost
    added_postings = 0
    if seen_tg:
        for tg in seen_tg:
            bucket = trigrams.get(tg)
            if bucket is None:
                trigrams[tg] = array("I", (tidx,))
                added_postings += 1
            elif _posting_add(bucket, tidx):
                added_postings += 1
    idx["posting_count"] += added_postings
    idx["ram_bytes"] = _index_ram_bytes(idx)
    return True


_SNAP_MAGIC = b"MSAISRCH"
_SNAP_VERSION = 5
_SNAP_HEADER = struct.Struct("<8sIIQ")
_SNAP_DIRS_MAGIC = b"MDIR"
_SNAP_DIRS_TRAILER = struct.Struct("<4sI")
_SNAP_MAX_DIRTY_DIRS = 16
_SNAP_U32 = struct.Struct("<I")
_SNAP_I64 = struct.Struct("<q")
_SNAP_F64 = struct.Struct("<d")
_SNAP_ENTRY_TYPES = ({str}, {bool}, {int}, {int, float}, {int}, {str})
_SNAP_TEXT_TYPES = ({str}, {int}, {int, float}, {int}, {str}, {int})
_SWAR_CHUNK_BYTES = 1 << 16


def _check_snapshot_columns(rows: tuple, width: int, allowed: tuple, label: str) -> list[tuple]:
    """Validate the record type/width/column types of a snapshot container and return its columns."""
    if not rows:
        return [()] * width
    if set(map(type, rows)) != {tuple}:
        raise ValueError(f"snapshot {label} tuple invalid")
    columns = list(zip(*rows, strict=True))
    if len(columns) != width:
        raise ValueError(f"snapshot {label} tuple invalid")
    for j, column in enumerate(columns):
        if not set(map(type, column)) <= allowed[j]:
            raise ValueError(f"snapshot {label} types invalid")
    return columns


def _postings_below(blob: bytes, n: int) -> bool:
    """True when every little-endian uint32 in blob (len % 4 == 0) is < n."""
    if not blob:
        return True
    if n <= 0:
        return False
    if n > 0xFF00:
        values = array("I")
        values.frombytes(blob)
        if sys.byteorder != "little":
            values.byteswap()
        return max(values) < n
    # Lanes >= 0xFFFF0000 contain b"\xff\xff"; valid lanes (< 0xFF00) never do,
    # not even across lane borders. Without such lanes, adding (2**16 - n) per
    # 32-bit lane cannot carry into the next lane and sets a bit in 16..31
    # exactly when the lane is >= n: one big-int add/and per chunk instead of
    # boxing every posting. A short last chunk only meets zero lanes, which stay < n.
    if b"\xff\xff" in blob:
        return False
    chunk = _SWAR_CHUNK_BYTES
    rep = int.from_bytes(b"\x01\x00\x00\x00" * (min(len(blob), chunk) >> 2), "little")
    high = rep * 0xFFFF0000
    add = rep * (0x10000 - n)
    from_bytes = int.from_bytes
    for off in range(0, len(blob), chunk):
        if (from_bytes(blob[off:off + chunk], "little") + add) & high:
            return False
    return True


def _decode_snapshot_trigrams(stored: tuple, n_text: int) -> dict[str, array]:
    """Validate snapshot (key, little-endian uint32 bytes) pairs and build the posting dict."""
    if not stored:
        return {}
    if set(map(type, stored)) != {tuple} or set(map(len, stored)) != {2}:
        raise ValueError("snapshot trigram entry invalid")
    keys, raws = zip(*stored)
    if set(map(type, keys)) != {str} or set(map(type, raws)) != {bytes}:
        raise ValueError("snapshot trigram types invalid")
    if any(size & 3 for size in set(map(len, raws))):
        raise ValueError("snapshot trigram bucket unaligned")
    if not _postings_below(b"".join(raws), n_text):
        raise IndexError("snapshot posting index out of bounds")
    little = sys.byteorder == "little"
    trigrams: dict[str, array] = {}
    for key, raw in stored:
        bucket = array("I")
        bucket.frombytes(raw)
        if not little:
            bucket.byteswap()
        trigrams[key] = bucket
    return trigrams


def _snapshot_cache_dir() -> str | None:
    return _index_core().snapshot_cache_dir()


def _snapshot_path(prefix: str, key: bytes) -> str | None:
    return _index_core().snapshot_path(prefix, key)


def _trim_heap() -> None:
    _index_core().trim_heap()


def _snapshot_marshal_head_paths(path: str) -> list[str] | None:
    return _index_core().snapshot_marshal_head_paths(path)


def _snapshot_gc(directory: str, keep_path: str) -> None:
    _index_core().snapshot_gc(directory, keep_path)


def _encode_snapshot_dirs(dir_mtimes: dict[str, int]) -> bytes:
    return _index_core().encode_snapshot_dirs(dir_mtimes)


def _decode_snapshot_dirs(blob: bytes) -> dict[str, int]:
    return _index_core().decode_snapshot_dirs(blob)


def _snapshot_dirty_dirs(dir_mtimes: dict[str, int]) -> tuple[list[str], int]:
    return _index_core().snapshot_dirty_dirs(dir_mtimes, _SNAP_MAX_DIRTY_DIRS)


def _save_search_snapshot(root: str, idx: dict) -> None:
    import marshal
    path = _snapshot_path("search", root.encode("utf-8", errors="surrogatepass"))
    if path is None or idx.get("over_text_cap"):
        return
    trigrams_list: list[tuple[str, bytes]] = []
    for key, bucket in idx["trigrams"].items():
        raw_bucket = bucket.tobytes()
        if sys.byteorder != "little":
            tmp = array("I")
            tmp.frombytes(raw_bucket)
            tmp.byteswap()
            raw_bucket = tmp.tobytes()
        trigrams_list.append((key, raw_bucket))
    trigrams = tuple(trigrams_list)
    entry_trigrams = None
    raw_entries = idx["entries"]
    if idx.get("entry_trigrams") is not None and not any(e is None for e in raw_entries):
        et_list: list[tuple[str, bytes]] = []
        for key, bucket in idx["entry_trigrams"].items():
            raw_bucket = bucket.tobytes()
            if sys.byteorder != "little":
                tmp = array("I")
                tmp.frombytes(raw_bucket)
                tmp.byteswap()
                raw_bucket = tmp.tobytes()
            et_list.append((key, raw_bucket))
        entry_trigrams = tuple(et_list)
    entries = tuple(e for e in raw_entries if e is not None)
    text_files = tuple(e for e in idx["text_files"] if e is not None)
    flags = (1 if idx["over_entry_cap"] else 0) | (2 if idx["over_text_cap"] else 0) | (4 if idx.get("text_capped") else 0)
    obj = (
        root,
        idx["scan_roots"],
        idx["dir_mtimes"],
        entries,
        text_files,
        trigrams,
        entry_trigrams,
        idx["text_bytes"],
        idx["posting_count"],
        idx["ram_bytes"],
        flags,
    )
    try:
        payload = marshal.dumps(obj, 4)
        dir_block = _encode_snapshot_dirs(idx["dir_mtimes"])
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
        _snapshot_gc(directory, path)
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


def _discard_corrupt_snapshot(path: str) -> None:
    _index_core().discard_corrupt_snapshot(path)


def _load_search_snapshot(root: str, scan_roots: list[str]) -> dict | None:
    # Every container marshal and the index dicts allocate here stays alive, so cyclic GC
    # passes triggered by the allocation burst cannot free anything; pause them.
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        return _read_search_snapshot(root, scan_roots)
    finally:
        if gc_was_enabled:
            gc.enable()


def _remove_search_subtree(idx: dict, d: str) -> None:
    prefix = d + os.sep
    for p in [p for p in idx["entry_by_path"] if p == d or p.startswith(prefix)]:
        _root_remove_entry(idx, p)


def _search_dir_in_scope(d: str, scan_roots: list[str]) -> bool:
    nd = os.path.normpath(d)
    for root in scan_roots:
        nr = os.path.normpath(root)
        if nd == nr or nd.startswith(nr + os.sep):
            return True
    return False


def _apply_search_delta(idx: dict, dirty_dirs: list[str]) -> bool:
    entry_by_path = idx["entry_by_path"]
    entries = idx["entries"]
    cache_dir = _snapshot_cache_dir()
    cache_abs = os.path.abspath(cache_dir) if cache_dir else ""
    valid: list[tuple[str, os.stat_result]] = []
    for d in dirty_dirs:
        try:
            dst = os.stat(d)
        except OSError:
            if _search_dir_in_scope(d, idx["scan_roots"]):
                _remove_search_subtree(idx, d)
            idx["dir_mtimes"].pop(d, None)
            continue
        if not _search_dir_in_scope(d, idx["scan_roots"]):
            idx["dir_mtimes"][d] = int(dst.st_mtime_ns)
            continue
        if not stat.S_ISDIR(dst.st_mode):
            _remove_search_subtree(idx, d)
            idx["dir_mtimes"].pop(d, None)
            continue
        valid.append((d, dst))
    plans: list[tuple[str, int, list[str], list[str]]] = []
    for d, dst in valid:
        existing = [p for p in entry_by_path if os.path.dirname(p) == d]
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
                    try:
                        is_sym = entry.is_symlink()
                    except OSError:
                        is_sym = False
                    if is_dir_real:
                        if name in SKIP_DIRS:
                            continue
                        if cache_abs and os.path.abspath(entry.path) == cache_abs:
                            continue
                    elif is_sym:
                        try:
                            if entry.is_dir() and name in SKIP_DIRS:
                                continue
                        except OSError:
                            pass
                    path = entry.path
                    seen.add(path)
                    old_e = entry_by_path.get(path)
                    old_rec = entries[old_e] if old_e is not None else None
                    if is_dir_real:
                        if old_rec is None or not old_rec[1]:
                            return False
                        continue
                    try:
                        st2 = entry.stat(follow_symlinks=False)
                        sz, mns = int(st2.st_size), int(st2.st_mtime_ns)
                    except OSError:
                        sz, mns = 0, 0
                    if old_rec is not None and (old_rec[1] or old_rec[2] != sz or old_rec[4] != mns):
                        upserts.append(path)
                    elif old_rec is None:
                        upserts.append(path)
        except OSError:
            _remove_search_subtree(idx, d)
            idx["dir_mtimes"].pop(d, None)
            continue
        plans.append((d, int(dst.st_mtime_ns), [p for p in existing if p not in seen], upserts))
    for _d, _mt, stale, _upserts in plans:
        for p in stale:
            if p in entry_by_path:
                _root_remove_entry(idx, p)
    for d, mt, _stale, upserts in plans:
        for path in upserts:
            if not _root_upsert_path(idx, path):
                return False
        idx["dir_mtimes"][d] = mt
    return True


def _start_verify_text_async(idx: dict) -> None:
    paths = idx.get("unverified_text")
    if paths is None:
        return
    lock = threading.Lock()
    ev = threading.Event()
    gate = threading.Event()
    idx["_verify_lock"] = lock
    idx["_verify_event"] = ev
    idx["_verify_gate"] = gate
    idx["_verify_applied"] = False

    def _run() -> None:
        gate.wait()
        try:
            with lock:
                if not idx.get("_verify_applied"):
                    _verify_snapshot_text_paths(idx, paths)
                    idx["_verify_applied"] = True
        except Exception:
            pass
        finally:
            ev.set()

    threading.Thread(target=_run, name="spotlight-verify", daemon=True).start()
    timer = threading.Timer(0.05, gate.set)
    timer.daemon = True
    timer.start()


def _read_search_snapshot(root: str, scan_roots: list[str]) -> dict | None:
    import marshal
    path = _snapshot_path("search", root.encode("utf-8", errors="surrogatepass"))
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
        size = int(fst.st_size)
        if size > max_snapshot_bytes:
            corrupt = True
            return None
        chunks: list[bytes] = []
        total = 0
        while total < size:
            chunk = os.read(fd, size - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        raw = chunks[0] if len(chunks) == 1 else b"".join(chunks)
        try:
            os.close(fd)
        except OSError:
            pass
        fd = -1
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
            if not isinstance(obj, tuple) or len(obj) != 11:
                raise ValueError("snapshot root tuple invalid")
            (
                stored_root,
                stored_scan,
                dir_mtimes,
                entries,
                text_files,
                stored_trigrams,
                stored_entry_trigrams,
                text_bytes,
                posting_count,
                ram_bytes,
                flags,
            ) = obj
            if stored_root != root or list(stored_scan) != scan_roots:
                raise ValueError("snapshot root/scan mismatch")
            if not isinstance(dir_mtimes, dict) or not isinstance(entries, tuple) or not isinstance(text_files, tuple):
                raise ValueError("snapshot container types invalid")
            if not isinstance(stored_trigrams, tuple) or not isinstance(flags, int):
                raise ValueError("snapshot trigrams/flags invalid")
            if isinstance(flags, bool):
                raise ValueError("snapshot flags invalid")
            if not all(isinstance(v, int) and not isinstance(v, bool) for v in
                       (text_bytes, posting_count, ram_bytes)) or any(v < 0 for v in (text_bytes, posting_count, ram_bytes)):
                raise ValueError("snapshot counters invalid")
            for d, old_mt in dir_mtimes.items():
                if not isinstance(d, str) or not isinstance(old_mt, int) or isinstance(old_mt, bool):
                    raise ValueError("snapshot dir_mtimes invalid")
            if dir_mtimes != block_dir_mtimes:
                raise ValueError("snapshot dir prefix mismatch")
            entry_paths = _check_snapshot_columns(entries, 6, _SNAP_ENTRY_TYPES, "entry")[0]
            text_cols = _check_snapshot_columns(text_files, 6, _SNAP_TEXT_TYPES, "text")
            trigrams = _decode_snapshot_trigrams(stored_trigrams, len(text_files))
            if stored_entry_trigrams is None:
                entry_trigrams = None
                entry_posting_count = 0
            else:
                if not isinstance(stored_entry_trigrams, tuple):
                    raise ValueError("snapshot entry trigram container invalid")
                entry_trigrams = _decode_snapshot_trigrams(stored_entry_trigrams, len(entries))
                entry_posting_count = sum(len(bucket) for bucket in entry_trigrams.values())
            entry_by_path = dict(zip(entry_paths, range(len(entry_paths))))
            text_by_path = dict(zip(text_cols[0], range(len(text_files))))
            if len(entry_by_path) != len(entries) or len(text_by_path) != len(text_files):
                raise ValueError("snapshot duplicate paths")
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
    idx = {
        "root": root,
        "scan_roots": scan_roots,
        "dir_mtimes": dict(block_dir_mtimes),
        "entries": list(entries),
        "entry_by_path": entry_by_path,
        "free_entry_slots": [],
        "text_files": list(text_files),
        "text_by_path": text_by_path,
        "free_text_slots": [],
        "trigrams": trigrams,
        # Directory mtimes are checked above; per-file mtime/size of the restored text rows
        # is verified in the background after the inotify watches are attached.
        "unverified_text": text_cols[0],
        "entry_trigrams": entry_trigrams,
        "entry_posting_count": entry_posting_count,
        "entry_version": 0,
        "text_bytes": text_bytes,
        "posting_count": posting_count,
        "ram_bytes": ram_bytes,
        "over_entry_cap": bool(flags & 1),
        "over_text_cap": bool(flags & 2),
        "text_capped": bool(flags & 4),
        "inotify_fd": -1,
        "wd_to_dir": {},
        "inotify_ok": False,
        "last_check": time.monotonic(),
    }
    if stored_entry_trigrams is None:
        idx["_persist_entry_trigrams"] = True
    if dirty_dirs:
        if not _apply_search_delta(idx, dirty_dirs):
            return None
        if not idx["free_entry_slots"] and not idx["free_text_slots"] and not idx["over_entry_cap"] and not idx["over_text_cap"]:
            _save_search_snapshot(root, idx)
    inotify_fd = _inotify_init()
    wd_to_dir: dict[int, str] = {}
    inotify_ok = inotify_fd >= 0
    if inotify_fd >= 0:
        for d in idx["dir_mtimes"]:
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
    idx["inotify_fd"] = inotify_fd
    idx["wd_to_dir"] = wd_to_dir
    idx["inotify_ok"] = inotify_ok
    _start_verify_text_async(idx)
    _start_entry_trigram_warm(idx)
    return idx

def _build_root_index(root: str) -> dict:
    scan_roots = _scan_roots_for(root)
    cached = _load_search_snapshot(root, scan_roots)
    if cached is not None:
        return cached
    cache_dir = _snapshot_cache_dir()
    cache_abs = os.path.abspath(cache_dir) if cache_dir else ""
    dir_mtimes: dict[str, int] = {}
    inotify_fd = _inotify_init()
    wd_to_dir: dict[int, str] = {}
    inotify_ok = inotify_fd >= 0
    if inotify_fd >= 0:
        wd = _inotify_add_watch(inotify_fd, root)
        if wd >= 0:
            wd_to_dir[wd] = root
        else:
            inotify_ok = False
    try:
        dir_mtimes[root] = os.stat(root).st_mtime_ns
    except OSError:
        pass
    entries: list[tuple[str, bool, int, float, int, str] | None] = []
    entry_by_path: dict[str, int] = {}
    text_files: list[tuple[str, int, float, int, str, int] | None] = []
    text_by_path: dict[str, int] = {}
    trigrams: dict[str, array] = {}
    text_bytes = 0
    posting_count = 0
    ram_bytes = 0
    over_entry_cap = False
    over_text_cap = False
    text_capped = False

    scandir = os.scandir
    skip_dirs = SKIP_DIRS
    text_exts = TEXT_EXTS
    getsizeof = sys.getsizeof
    # Each scan root gets a fair share of the entry cap first, so a huge ``src`` cannot push out Documents.
    roots_left = list(reversed(scan_roots))
    later: list[tuple[str, int]] = []
    stack: list[tuple[str, int]] = []
    share_end = 0
    while not _INDEX_STOP:
        if roots_left and (not stack or len(entries) >= share_end):
            later.extend(stack)
            share_end = len(entries) + (INDEX_MAX_ENTRIES - len(entries)) // len(roots_left)
            stack = [(roots_left.pop(), 0)]
        elif not stack:
            if not later:
                break
            stack, later = later, []
        dirpath, depth = stack.pop()
        if inotify_fd >= 0 and dirpath != root:
            wd = _inotify_add_watch(inotify_fd, dirpath)
            if wd >= 0:
                wd_to_dir[wd] = dirpath
            else:
                inotify_ok = False
        try:
            dir_mtimes[dirpath] = os.stat(dirpath).st_mtime_ns
        except OSError:
            continue
        dir_entries: list[tuple[str, bool, int, float, int, str]] = []
        file_entries: list[tuple[str, bool, int, float, int, str]] = []
        subdirs: list[tuple[str, int]] = []
        try:
            with scandir(dirpath) as it:
                for entry in it:
                    name = entry.name
                    if not name or name[0] == ".":
                        continue
                    try:
                        is_dir_real = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir_real = False
                    try:
                        is_sym = entry.is_symlink()
                    except OSError:
                        is_sym = False
                    if is_dir_real:
                        if name in skip_dirs:
                            continue
                        if cache_abs and os.path.abspath(entry.path) == cache_abs:
                            continue
                        if depth < 4:
                            subdirs.append((entry.path, depth + 1))
                        try:
                            st = entry.stat(follow_symlinks=False)
                            sz, mt, mns = int(st.st_size), float(st.st_mtime), int(st.st_mtime_ns)
                        except OSError:
                            sz, mt, mns = 0, 0.0, 0
                        dir_entries.append((entry.path, True, sz, mt, mns, name.lower()))
                        continue
                    is_dir = False
                    if is_sym:
                        try:
                            is_dir = entry.is_dir()
                        except OSError:
                            is_dir = False
                        if is_dir and name in skip_dirs:
                            continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                        sz, mt, mns = int(st.st_size), float(st.st_mtime), int(st.st_mtime_ns)
                        is_reg = (not is_sym) and stat.S_ISREG(st.st_mode)
                    except OSError:
                        sz, mt, mns, is_reg = 0, 0.0, 0, False
                    name_low = name.lower()
                    if is_dir:
                        dir_entries.append((entry.path, True, sz, mt, mns, name_low))
                    else:
                        file_entries.append((entry.path, False, sz, mt, mns, name_low))
                        if is_reg and not over_text_cap and not text_capped:
                            dot = name.rfind(".")
                            if dot >= 0 and name[dot:].lower() in text_exts and sz <= INDEX_MAX_FILE_BYTES:
                                if len(text_by_path) >= INDEX_MAX_TEXT_FILES:
                                    text_capped = True
                                else:
                                    raw = _read_capped_regular(entry.path, INDEX_MAX_FILE_BYTES)
                                    if raw is not None and b"\x00" not in raw:
                                        text = raw.decode("utf-8", errors="replace")
                                        low = text.lower()
                                        if low == text:
                                            low = text
                                        # ``low`` stays transient (trigrams only) -> half text RAM.
                                        text_cost = getsizeof(text) + _FILE_ENTRY_OVERHEAD
                                        seen_tg = _ascii_trigram_keys(low)
                                        new_keys = sum(1 for tg in seen_tg if tg not in trigrams) if seen_tg else 0
                                        est_ram = _total_ram_bytes(
                                            text_bytes + text_cost,
                                            posting_count + len(seen_tg),
                                            len(trigrams) + new_keys,
                                        )
                                        if est_ram > INDEX_MAX_RAM_BYTES:
                                            over_text_cap = True
                                        else:
                                            text_bytes += text_cost
                                            tidx = len(text_files)
                                            text_files.append((entry.path, sz, mt, mns, text, text_cost))
                                            text_by_path[entry.path] = tidx
                                            if seen_tg:
                                                for tg in seen_tg:
                                                    bucket = trigrams.get(tg)
                                                    if bucket is None:
                                                        trigrams[tg] = array("I", (tidx,))
                                                    else:
                                                        bucket.append(tidx)
                                                posting_count += len(seen_tg)
                                            ram_bytes = est_ram
        except OSError:
            continue
        for item in dir_entries:
            entry_by_path[item[0]] = len(entries)
            entries.append(item)
            if len(entries) >= INDEX_MAX_ENTRIES:
                over_entry_cap = True
                break
        if not over_entry_cap:
            for item in file_entries:
                entry_by_path[item[0]] = len(entries)
                entries.append(item)
                if len(entries) >= INDEX_MAX_ENTRIES:
                    over_entry_cap = True
                    break
        if over_entry_cap:
            stack.append((dirpath, depth))
            break
        if subdirs:
            stack.extend(reversed(subdirs))

    if over_text_cap or over_entry_cap:
        text_files = []
        text_by_path = {}
        trigrams = {}
        text_bytes = 0
        posting_count = 0
        ram_bytes = 0
    else:
        ram_bytes = _total_ram_bytes(text_bytes, posting_count, len(trigrams))
    entry_trigrams = None
    entry_posting_count = 0
    if not over_entry_cap and not over_text_cap:
        entry_trigrams = {}
        for eidx, item in enumerate(entries):
            if item is not None:
                entry_posting_count += _index_name_trigrams(entry_trigrams, item[5], eidx)
    if inotify_fd >= 0 and (over_entry_cap or not wd_to_dir):
        try:
            os.close(inotify_fd)
        except OSError:
            pass
        inotify_fd = -1
        wd_to_dir = {}
        inotify_ok = False
    _idx = {
        "root": root,
        "scan_roots": scan_roots,
        "dir_mtimes": dir_mtimes,
        "entries": entries,
        "entry_by_path": entry_by_path,
        "free_entry_slots": [],
        "text_files": text_files,
        "text_by_path": text_by_path,
        "free_text_slots": [],
        "trigrams": trigrams,
        "entry_trigrams": entry_trigrams,
        "entry_posting_count": entry_posting_count,
        "entry_version": 0,
        "text_bytes": text_bytes,
        "posting_count": posting_count,
        "ram_bytes": ram_bytes,
        "over_entry_cap": over_entry_cap,
        "unindexed": [(base, 0) for base in roots_left] + later + stack if over_entry_cap else [],
        "over_text_cap": over_text_cap,
        "text_capped": text_capped,
        "inotify_fd": inotify_fd,
        "wd_to_dir": wd_to_dir,
        "inotify_ok": inotify_ok,
        "last_check": time.monotonic(),
    }
    if entry_trigrams is not None:
        _idx["ram_bytes"] = _index_ram_bytes(_idx)
    if not over_entry_cap and not over_text_cap:
        _save_search_snapshot(root, _idx)
    _idx["fresh_build"] = True
    return _idx


def _index_mtimes_stale(idx: dict) -> bool:
    """Fallback staleness check when inotify is unavailable or incomplete: checks dir mtimes AND file (mtime_ns, size)."""
    for d, old_mt in idx["dir_mtimes"].items():
        try:
            if os.stat(d).st_mtime_ns != old_mt:
                return True
        except OSError:
            return True
    for item in idx["entries"]:
        if item is None:
            continue
        path, is_dir, old_sz, _mt, old_mns = item[:5]
        if is_dir:
            continue
        try:
            st = os.lstat(path)
        except OSError:
            return True
        if st.st_mtime_ns != old_mns or st.st_size != old_sz:
            return True
    return False


def _fallback_check_is_stale(idx: dict) -> bool:
    """Rate-limit full lstat scans when inotify is unavailable on large corpora."""
    interval = _fallback_interval()
    if interval > 0 and len(idx["entry_by_path"]) > INOTIFY_FALLBACK_MIN_FILES:
        now = time.monotonic()
        if now - idx["last_check"] < interval:
            return False
        idx["last_check"] = now
    return _index_mtimes_stale(idx)


def _sync_root_inotify(idx: dict) -> bool:
    """Drain queued inotify events (~1 us on EAGAIN) and apply incremental updates. Return False if rebuild needed."""
    fd = idx["inotify_fd"]
    if fd < 0:
        return not _fallback_check_is_stale(idx)
    wd_to_dir = idx["wd_to_dir"]
    root = idx["root"]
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
        if dirpath == root and idx["scan_roots"] != [root]:
            if name in ("Documents", "Desktop", "Downloads", "Pictures", "Notes", "Projects", "src"):
                return False
            continue
        if mask & _IN_ISDIR:
            if name not in SKIP_DIRS:
                return False
            continue
        changed_paths.add(os.path.join(dirpath, name))
    if not idx["inotify_ok"] and _fallback_check_is_stale(idx):
        return False
    for p in changed_paths:
        if not _root_upsert_path(idx, p):
            return False
    return True


def _start_index_build(root: str) -> threading.Event | None:
    if _INDEX_STOP or _INDEX_LOCK is None:
        return None
    with _INDEX_LOCK:
        existing_ev = _INDEX_BUILD_EVENTS.get(root)
        if root in _INDEX_BUILDING:
            return existing_ev
        ev = threading.Event()
        _INDEX_BUILDING.add(root)
        _INDEX_BUILD_EVENTS[root] = ev

    def _run() -> None:
        try:
            time.sleep(_INDEX_BUILD_START_DELAY)
            idx = _build_root_index(root)
            if _INDEX_STOP:
                _close_root_inotify(idx)
                return
            old_evicted: list[dict] = []
            with _INDEX_LOCK:
                if len(_ROOT_INDEXES) >= INDEX_MAX_ROOTS and root not in _ROOT_INDEXES:
                    evicted = _ROOT_INDEXES.pop(next(iter(_ROOT_INDEXES)), None)
                    if evicted is not None:
                        old_evicted.append(evicted)
                prev = _ROOT_INDEXES.get(root)
                _ROOT_INDEXES[root] = idx
                if prev is not None and prev is not idx:
                    old_evicted.append(prev)
            for old in old_evicted:
                _close_root_inotify(old)
            if idx.get("fresh_build"):
                _start_entry_trigram_warm(idx)
            _trim_heap()
        finally:
            done_ev = None
            with _INDEX_LOCK:
                _INDEX_BUILDING.discard(root)
                done_ev = _INDEX_BUILD_EVENTS.pop(root, None)
                if _INDEX_WAKE_FD >= 0:
                    try:
                        os.write(_INDEX_WAKE_FD, b"x")
                    except OSError:
                        pass
            if done_ev is not None:
                done_ev.set()

    threading.Thread(target=_run, name="spotlight-index", daemon=True).start()
    return ev


def _find_lowercase_in_windows(raw_text: str, ql: str) -> int:
    """Find ql in raw_text.lower() using 16 KiB windows (len(ql)-1 overlap); return raw char offset."""
    if not ql:
        return 0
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


def _query_trigram_text(idx: dict, ql: str, results: list[dict], seen: set[str], cap: int) -> None:
    trigrams: dict[str, array] = idx["trigrams"]
    lists = []
    seen_tg: set[str] = set()
    for i in range(len(ql) - 2):
        tg = ql[i:i + 3]
        if tg in seen_tg:
            continue
        seen_tg.add(tg)
        bucket = trigrams.get(tg)
        if not bucket:
            return
        lists.append(bucket)
    if not lists:
        return
    cand = _intersect_sorted_arrays(lists)
    if not cand:
        return
    text_files = idx["text_files"]
    valid: list[int] = []
    for tidx in cand:
        if len(results) >= cap:
            break
        item = text_files[tidx]
        if item is None:
            continue
        if item[0] in seen:
            continue
        valid.append(tidx)
    if not valid:
        return
    # Newest first: all trigram hits share score 60, so mtime ordering is final ranking.
    valid.sort(key=lambda t: -text_files[t][2])
    for tidx in valid:
        if len(results) >= cap:
            break
        item = text_files[tidx]
        if item is None:
            continue
        fpath, sz, mt, _mns, raw_text, _cost = item
        if fpath in seen:
            continue
        # Zero-alloc exact-case fast path only when the body is already fully
        # lowercase; mixed-case bodies scan windows from offset 0 so the very
        # first case-insensitive match wins (same as raw_text.lower().find()).
        if raw_text.islower():
            pos = raw_text.find(ql)
        else:
            pos = _find_lowercase_in_windows(raw_text, ql)
        if pos < 0:
            continue
        ls = raw_text.rfind("\n", 0, pos) + 1
        le = raw_text.find("\n", pos)
        if le < 0:
            le = len(raw_text)
        line_text = raw_text[ls:le].strip()
        lineno = raw_text.count("\n", 0, pos) + 1
        if ql not in line_text.lower():
            for i, ln in enumerate(raw_text.splitlines(), 1):
                if ql in ln.lower():
                    lineno = i
                    line_text = ln.strip()
                    break
        seen.add(fpath)
        results.append({
            "path": fpath,
            "isDir": False,
            "snippet": f"L{lineno}: {line_text}"[:160],
            "size": sz,
            "mtime": mt,
            "score": 60,
        })

def _ranked(results: list[dict], limit: int) -> list[dict]:
    return sorted(results, key=lambda r: (-int(r["score"]), -float(r["mtime"])))[:limit]


def _existing(hits: list[dict]) -> list[dict]:
    """Hits of an index that may lag behind the disk, without the files that are gone."""
    return [h for h in hits if os.path.lexists(h["path"])]


def _start_rg_hits(q: str, scan_roots: list[str]):
    """Spawn rg content search and return (proc, deadline); caller finishes or discards it."""
    rg = _which("rg")
    if not rg:
        return None
    proc = _spawn_capture(
        [rg, "--no-heading", "--with-filename", "--line-number", "--ignore-case", "--null",
         "--max-count", "1", "--max-filesize", "512K", "--max-depth", "4",
         "--threads", str(max(2, min(16, os.cpu_count() or 2))), "--no-mmap",
         "--fixed-strings", "--", q] + scan_roots
    )
    if proc is None:
        return None
    return proc, time.monotonic() + 2.0


def _discard_rg_hits(job) -> None:
    proc, _deadline = job
    _collect_capture(proc[0], proc[1], 0.0, read_output=False)


def _finish_rg_hits(job, limit: int, cap: int,
                    results: list[dict], seen: set[str], live: _LiveSearch | None = None) -> None:
    proc, deadline = job
    # A slow name walk may already have used up the spawn-relative deadline; keep at least a short read window.
    deadline = max(deadline, time.monotonic() + 0.5)
    raw = _collect_capture(proc[0], proc[1], deadline, read_output=True, live=live)
    if not raw or len(results) >= limit:
        return
    out = raw.decode("utf-8", errors="replace")
    for line in out.split("\n"):
        if not line:
            continue
        if "\0" in line:
            fpath, rest = line.split("\0", 1)
            lineno, sep, text_hit = rest.partition(":")
            if not sep or not lineno.isdigit():
                continue
            text_hit = text_hit.strip()
        else:
            parts = line.split(":", 2)
            if len(parts) < 3 or not parts[1].isdigit():
                continue
            fpath, lineno, text_hit = parts[0], parts[1], parts[2].strip()
        if fpath in seen or len(results) >= cap:
            continue
        seen.add(fpath)
        sz, mt = safe_stat(fpath)
        results.append({
            "path": fpath,
            "isDir": False,
            "snippet": f"L{lineno}: {text_hit}"[:160],
            "size": sz,
            "mtime": mt,
            "score": 60,
        })
        if len(results) >= cap:
            break


def _collect_rg_hits(q: str, scan_roots: list[str], limit: int, cap: int,
                     results: list[dict], seen: set[str], live: _LiveSearch | None = None) -> None:
    if live is not None:
        live.show(_ranked(results, limit))
    job = _start_rg_hits(q, scan_roots)
    if job is None:
        return
    _finish_rg_hits(job, limit, cap, results, seen, live)


def _verify_snapshot_text_paths(idx: dict, paths: list[str]) -> None:
    with _INDEX_LOCK:
        text_files = idx["text_files"]
        text_by_path = idx["text_by_path"]
        work: list[tuple[str, int, int]] = []
        for path in paths:
            tidx = text_by_path.get(path)
            if tidx is None:
                continue
            item = text_files[tidx]
            if item is None:
                continue
            work.append((path, item[1], item[3]))
    lstat = os.lstat
    stale: list[tuple[str, int, int]] = []
    for path, old_sz, old_mns in work:
        try:
            st = lstat(path)
        except OSError:
            stale.append((path, old_sz, old_mns))
            continue
        if st.st_mtime_ns != old_mns or st.st_size != old_sz:
            stale.append((path, old_sz, old_mns))
    if not stale:
        return
    with _INDEX_LOCK:
        text_files = idx["text_files"]
        text_by_path = idx["text_by_path"]
        for path, old_sz, old_mns in stale:
            tidx = text_by_path.get(path)
            if tidx is None:
                continue
            item = text_files[tidx]
            if item is None:
                continue
            # Intervening inotify/verify updates win; only act on the exact version we stat'ed.
            if item[1] != old_sz or item[3] != old_mns:
                continue
            if not _root_upsert_path(idx, path):
                # Over the caps: drop the stale row and let rg serve content (_search_indexed).
                _root_remove_text(idx, path)
                idx["over_text_cap"] = True


def _verify_snapshot_text(idx: dict) -> None:
    gate = idx.get("_verify_gate")
    if gate is not None:
        gate.set()
    ev = idx.get("_verify_event")
    if ev is not None:
        ev.wait()
    paths = idx.pop("unverified_text", None)
    lock = idx.get("_verify_lock")
    if lock is not None and paths is not None:
        with lock:
            if not idx.get("_verify_applied"):
                _verify_snapshot_text_paths(idx, paths)
                idx["_verify_applied"] = True
    elif paths is not None:
        _verify_snapshot_text_paths(idx, paths)
    idx.pop("_verify_gate", None)
    idx.pop("_verify_event", None)
    idx.pop("_verify_lock", None)
    idx.pop("_verify_applied", None)


def _search_indexed(idx: dict, q: str, ql: str, limit: int, live: _LiveSearch | None = None) -> list[dict]:
    with _INDEX_LOCK:
        needs_verify = "unverified_text" in idx
    if needs_verify:
        _verify_snapshot_text(idx)
    cap = limit * 2
    if cap <= 0:
        return []
    results: list[dict] = []
    seen: set[str] = set()
    rg_roots: list[str] | None = None
    entry_trigrams = _entry_trigram_index(idx) if len(ql) >= 3 and "entry_trigrams" in idx else None
    with _INDEX_LOCK:
        # Bounded top-``cap`` heap over the full entry scan. No early break: a
        # prefix/newest hit behind entry #200 must still win over a weak match at #1.
        # Store slim tuples; only build result dicts for the final winners.
        idx_entries = idx["entries"]
        items: list = idx_entries
        if entry_trigrams is not None:
            current = idx.get("entry_trigrams")
            if current is not None:
                entry_trigrams = current
            items = _basename_trigram_entries(entry_trigrams, idx_entries, ql)
        heappush = heapq.heappush
        heapreplace = heapq.heapreplace
        top: list[tuple[int, float, int, str, bool, int]] = []
        seq = 0
        full = False
        min_sc = 0
        min_mt = 0.0
        for item in items:
            if item is None:
                continue
            # basename_low is precomputed at index time (no rsplit/lower per keystroke).
            name_low = item[5]
            if ql not in name_low:
                continue
            if name_low.startswith(ql):
                sc = 100 if item[1] else 95
            else:
                sc = 80 if item[1] else 75
            mt = item[3]
            if full:
                if sc < min_sc or (sc == min_sc and mt < min_mt):
                    continue
                heapreplace(top, (sc, mt, seq, item[0], item[1], item[2]))
                seq += 1
                head = top[0]
                min_sc = head[0]
                min_mt = head[1]
            else:
                heappush(top, (sc, mt, seq, item[0], item[1], item[2]))
                seq += 1
                if len(top) >= cap:
                    full = True
                    head = top[0]
                    min_sc = head[0]
                    min_mt = head[1]
        for sc, mt, _seq, path_str, is_dir, sz in top:
            seen.add(path_str)
            results.append({
                "path": path_str,
                "isDir": is_dir,
                "snippet": "",
                "size": sz,
                "mtime": mt,
                "score": sc,
            })
        if len(q) >= 3 and len(results) < limit and not idx.get("over_entry_cap"):
            if not idx["over_text_cap"]:
                _query_trigram_text(idx, ql, results, seen, cap)
            else:
                rg_roots = list(idx["scan_roots"])
    if rg_roots is not None and len(results) < limit:
        _collect_rg_hits(q, rg_roots, limit, cap, results, seen, live)
    return _ranked(results, limit)


def search_files(query: str, root_dir: str, limit: int = 40, live: _LiveSearch | None = None) -> list[dict]:
    q = query.strip()
    if not q:
        return []
    ql = q.lower()
    root = os.path.expanduser(root_dir)
    if not os.path.exists(root):
        return []

    build_pending = False
    capped_idx = None
    if _INDEX_ENABLED and _INDEX_LOCK is not None:
        need_sync_rebuild = False
        active_entries = 0
        idx = None
        search_idx = None
        lagging = False
        with _INDEX_LOCK:
            idx = _ROOT_INDEXES.get(root)
            if idx is not None:
                if idx["over_entry_cap"]:
                    now = time.monotonic()
                    if now - idx["last_check"] >= 2.0:
                        idx["last_check"] = now
                        for d, old_mt in idx["dir_mtimes"].items():
                            try:
                                if os.stat(d).st_mtime_ns != old_mt:
                                    need_sync_rebuild = True
                                    break
                            except OSError:
                                need_sync_rebuild = True
                                break
                        active_entries = len(idx["entry_by_path"])
                elif not _sync_root_inotify(idx):
                    need_sync_rebuild = True
                    active_entries = len(idx["entry_by_path"])
        if idx is None:
            with _INDEX_LOCK:
                search_idx = _ROOT_INDEXES.get(root)
            if search_idx is None:
                build_ev = _start_index_build(root)
                if build_ev is not None:
                    if build_ev.wait(INDEX_BUILD_WAIT):
                        with _INDEX_LOCK:
                            search_idx = _ROOT_INDEXES.get(root)
                    else:
                        build_pending = True
        elif need_sync_rebuild and active_entries <= 2000:
            search_idx = _build_root_index(root)
            with _INDEX_LOCK:
                old_idx = _ROOT_INDEXES.get(root)
                _ROOT_INDEXES[root] = search_idx
            if old_idx is not None and old_idx is not search_idx:
                _close_root_inotify(old_idx)
        else:
            build_ev = _start_index_build(root) if need_sync_rebuild else None
            if build_ev is not None:
                build_ev.wait(INDEX_BUILD_WAIT)
            with _INDEX_LOCK:
                search_idx = _ROOT_INDEXES.get(root, idx)
                lagging = root in _INDEX_BUILDING
        if live is not None:
            live.index_pending = build_pending or lagging
        if search_idx is not None:
            hits = _search_indexed(search_idx, q, ql, limit, live)
            if lagging or search_idx["over_entry_cap"]:
                hits = _existing(hits)
            if not search_idx["over_entry_cap"]:
                return hits
            capped_idx = search_idx

    results: list[dict] = []
    seen: set[str] = set()
    cap = limit * 2

    def add_hit(path_str: str, is_dir: bool, snippet: str, score: int) -> None:
        if path_str in seen or len(results) >= cap:
            return
        seen.add(path_str)
        sz, mt = (0, 0.0) if build_pending else safe_stat(path_str)
        results.append({
            "path": path_str,
            "isDir": is_dir,
            "snippet": snippet[:160],
            "size": sz,
            "mtime": mt,
            "score": score,
        })

    scan_roots = _scan_roots_for(root)
    scandir = os.scandir
    skip_dirs = SKIP_DIRS
    deadline = time.monotonic() + (FALLBACK_BUILD_DEADLINE if build_pending else 1.5)
    max_entries = FALLBACK_BUILD_MAX_ENTRIES if build_pending else 0
    seen_entries = 0
    can_rg = len(q) >= 3 and len(results) < limit and os.path.isdir(root) and not (build_pending and live is not None)
    if capped_idx is None and max_entries == 0 and live is None and ql.isascii():
        accel = _walk_accel()
        if accel is not None and _walk_accel_probe(accel, scan_roots) >= WALK_PROBE_LIMIT:
            # Large fallback tree: run rg from t=0 in parallel with the native walk, so a query costs
            # max(walk, rg) instead of walk + rg.
            job = _start_rg_hits(q, scan_roots) if can_rg else None
            records = _walk_accel_records(accel, scan_roots, ql, cap, deadline)
            if records is None:
                if job is not None:
                    _discard_rg_hits(job)
                    job = None
            else:
                try:
                    for kind, p in records:
                        if len(results) >= cap:
                            break
                        name = p.rsplit("/", 1)[-1]
                        if ql in name:
                            low = name.lower()
                        elif name.islower():
                            continue
                        else:
                            low = name.lower()
                            if ql not in low:
                                continue
                        if kind == "d":
                            add_hit(p, True, "", 100 if low.startswith(ql) else 80)
                        elif kind == "s":
                            try:
                                is_dir = os.path.isdir(p)
                            except OSError:
                                is_dir = False
                            if is_dir:
                                if name in skip_dirs:
                                    continue
                                add_hit(p, True, "", 100 if low.startswith(ql) else 80)
                            else:
                                add_hit(p, False, "", 95 if low.startswith(ql) else 75)
                        else:
                            add_hit(p, False, "", 95 if low.startswith(ql) else 75)
                    if job is not None:
                        if len(results) < limit:
                            _finish_rg_hits(job, limit, cap, results, seen, live)
                        else:
                            _discard_rg_hits(job)
                        job = None
                finally:
                    if job is not None:
                        _discard_rg_hits(job)
                return _ranked(results, limit)
    if capped_idx is not None:
        results.extend(hits)
        seen.update(h["path"] for h in hits)
        stack = list(capped_idx["unindexed"])
        if live is not None and len(results) < limit:
            live.show(results)
    else:
        stack = [(base, 0) for base in reversed(scan_roots)]
    stack_pop = stack.pop
    stack_extend = stack.extend
    # Text search runs in its own process; long name walks start it while they are still running: no-hit
    # queries then cost ~max(walk, rg) instead of walk + rg, and text hits are not starved behind the walk.
    # Fast walks that fill the result list from names (or finish before RG_OVERLAP_DELAY_S) never spawn rg.
    rg_job = None
    rg_attempted = False
    walk_start = time.monotonic()
    monotonic = time.monotonic
    try:
        while stack and len(results) < cap and monotonic() <= deadline:
            if max_entries and seen_entries >= max_entries:
                break
            if live is not None and live.interrupted():
                return []
            dirpath, depth = stack_pop()
            dir_hits: list[tuple[str, str, int]] = []
            file_hits: list[tuple[str, str, int]] = []
            subdirs: list[tuple[str, int]] = []
            try:
                with scandir(dirpath) as it:
                    for entry in it:
                        seen_entries += 1
                        if max_entries and seen_entries > max_entries:
                            break
                        if (seen_entries & 255) == 0:
                            now = monotonic()
                            if now > deadline:
                                break
                            # A long name walk (many files / huge folders) starts rg while it is still running;
                            # a fast walk that fills the list from names never pays for spawning rg.
                            if can_rg and not rg_attempted and len(results) < limit and now - walk_start >= RG_OVERLAP_DELAY_S:
                                rg_attempted = True
                                rg_job = _start_rg_hits(q, scan_roots)
                        name = entry.name
                        if name[0] == ".":
                            continue
                        try:
                            is_dir_real = entry.is_dir(follow_symlinks=False)
                        except OSError:
                            is_dir_real = False
                        if is_dir_real:
                            if name in skip_dirs:
                                continue
                            if depth < 4:
                                subdirs.append((entry.path, depth + 1))
                        if ql in name:
                            low = name.lower()          # prefix boost stays case-insensitive even when the literal substring matched
                        elif name.islower():
                            continue                    # lowercase name: lower(name) == name, so an absent query cannot match
                        else:
                            low = name.lower()
                            if ql not in low:
                                continue
                        if is_dir_real:
                            dir_hits.append((entry.path, name, 100 if low.startswith(ql) else 80))
                        else:
                            is_dir = False
                            try:
                                if entry.is_symlink():
                                    is_dir = entry.is_dir()
                            except OSError:
                                is_dir = False
                            if is_dir:
                                if name in skip_dirs:
                                    continue
                                dir_hits.append((entry.path, name, 100 if low.startswith(ql) else 80))
                            else:
                                file_hits.append((entry.path, name, 95 if low.startswith(ql) else 75))
            except OSError:
                continue
            for p, _n, sc in dir_hits:
                add_hit(p, True, "", sc)
            for p, _n, sc in file_hits:
                add_hit(p, False, "", sc)
            if subdirs:
                stack_extend(reversed(subdirs))

        # While the index is being built the client answers again afterwards, with the content hits.
        job, rg_job = rg_job, None
        if job is None and can_rg and not rg_attempted and len(results) < limit:
            job = _start_rg_hits(q, scan_roots)       # short walk: run rg sequentially as before
        if job is not None:
            if len(results) < limit:
                if live is not None:
                    live.show(_ranked(results, limit))
                _finish_rg_hits(job, limit, cap, results, seen, live)
            else:
                _discard_rg_hits(job)
    finally:
        if rg_job is not None:
            _discard_rg_hits(rg_job)

    return _ranked(results, limit)


def read_preview(path_str: str, max_chars: int = PREVIEW_DEFAULT_CHARS) -> dict:
    p = os.path.expanduser(path_str)
    try:
        os.lstat(p)
    except OSError:
        return {"ok": False, "error": "missing"}
    real = _safe_preview_path(p)
    if real is None:
        return {"ok": False, "error": "forbidden"}
    try:
        st = os.lstat(real)
    except OSError:
        return {"ok": False, "error": "missing"}
    sz, mt = int(st.st_size), float(st.st_mtime)
    if stat.S_ISDIR(st.st_mode):
        try:
            entries = sorted(name for name in os.listdir(real) if not name.startswith("."))[:16]
        except OSError:
            entries = []
        return {"ok": True, "kind": "dir", "size": sz, "mtime": mt, "text": "\n".join(entries), "count": len(entries)}

    if not stat.S_ISREG(st.st_mode):
        return {"ok": True, "kind": "file", "size": 0, "mtime": mt, "text": ""}

    ext = os.path.splitext(real)[1].lower()
    if ext == ".pdf":
        pdftotext = _which("pdftotext")
        if pdftotext:
            proc = _spawn_capture([pdftotext, "-f", "1", "-l", "2", real, "-"])
            if proc is not None:
                raw = _collect_capture(proc[0], proc[1], time.monotonic() + 2.0)
                decoded = raw.decode("utf-8", errors="replace")
                return {"ok": True, "kind": "pdf", "size": sz, "mtime": mt,
                        "text": decoded[:max_chars].strip(), "truncated": len(decoded) > max_chars}
        return {"ok": True, "kind": "pdf", "size": sz, "mtime": mt, "text": ""}

    if ext in TEXT_EXTS or sz <= 65536:
        try:
            fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                fst = os.fstat(fd)
                if not stat.S_ISREG(fst.st_mode):
                    return {"ok": True, "kind": "file", "size": 0, "mtime": float(fst.st_mtime), "text": ""}
                raw = os.read(fd, max_chars * 2)
            finally:
                os.close(fd)
            nul = raw.find(b"\x00")
            if nul < 0:
                decoded = raw.decode("utf-8", errors="replace")
                return {"ok": True, "kind": "text", "size": sz, "mtime": mt, "text": decoded[:max_chars],
                        "truncated": len(decoded) > max_chars or sz > len(raw)}
            if nul >= 64 and raw[:nul].strip():
                # text followed by NUL padding (e.g. a sparse log): preview the text head before the padding
                decoded = raw[:nul].decode("utf-8", errors="replace")
                return {"ok": True, "kind": "text", "size": sz, "mtime": mt, "text": decoded[:max_chars],
                        "truncated": len(decoded) > max_chars or sz > len(raw)}
        except OSError:
            pass
    return {"ok": True, "kind": "file", "size": sz, "mtime": mt, "text": ""}


def _client_idle() -> float:
    for key in ("MACSHELL_SPOTLIGHT_SEARCH_CLIENT_IDLE", "MACSHELL_CLIENT_IDLE"):
        raw = os.environ.get(key)
        if raw:
            try:
                return max(0.05, min(86400.0, float(raw)))
            except ValueError:
                pass
    return 600.0


def _handle_client_request(req: dict, live: _LiveSearch | None = None) -> tuple[dict, bool]:
    req_id = _safe_req_id(req["id"]) if "id" in req else None
    op = str(req.get("op") or req.get("cmd") or "").strip().lower()
    if op == "ping":
        return {"id": req_id, "ok": True, "op": "ping", "pid": os.getpid()}, False
    if op in ("quit", "stop"):
        return {"id": req_id, "ok": True, "op": op}, True
    if op == "search":
        query = str(req.get("query") or "")
        root_dir = str(req.get("root") or "") or os.path.expanduser("~")
        raw_limit = req.get("limit", 40)
        try:
            limit = max(1, min(200, int(raw_limit)))
        except (TypeError, ValueError):
            limit = 40
        return {"id": req_id, "ok": True, "op": "search", "result": search_files(query, root_dir, limit=limit, live=live)}, False
    if op == "preview":
        path_str = str(req.get("path") or "")
        raw_max = req.get("maxChars", PREVIEW_DEFAULT_CHARS)
        try:
            max_chars = max(64, min(PREVIEW_MAX_CHARS, int(raw_max)))
        except (TypeError, ValueError):
            max_chars = PREVIEW_DEFAULT_CHARS
        return {"id": req_id, "ok": True, "op": "preview", "result": read_preview(path_str, max_chars=max_chars)}, False
    return {"id": req_id, "ok": False, "error": f"unknown op: {op}"}, False


_IDLE_TRIM_AFTER = 20.0


def warm_client() -> None:
    global _INDEX_ENABLED, _INDEX_STOP
    _INDEX_ENABLED = True
    _INDEX_STOP = False
    root = os.path.expanduser("~")
    ev = _start_index_build(root)
    if ev is None:
        return
    ev.wait()
    if _INDEX_STOP:
        return
    with _INDEX_LOCK:
        idx = _ROOT_INDEXES.get(root)
    if idx is not None:
        if idx.get("entry_trigrams") is None:
            _start_entry_trigram_warm(idx)
        with _INDEX_LOCK:
            done = idx.get("_warm_done")
            thread = idx.get("_warm_thread")
        if done is not None and thread is not None and thread.is_alive():
            done.wait(2.0)
    gc.collect()


def client_loop(*, already_ready: bool = False) -> int:
    """Persistent stdin/stdout NDJSON client: eliminates per-keystroke/preview Python forks."""
    def write_line(text: str) -> bool:
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    if not already_ready and not write_line('{"type":"ready"}\n'):
        return 0
    import json
    import threading
    global _INDEX_ENABLED, _INDEX_LOCK, _INDEX_STOP, _INDEX_WAKE_FD
    _INDEX_ENABLED = True
    _INDEX_STOP = False
    if _INDEX_LOCK is None:
        _INDEX_LOCK = threading.Lock()
    stdin_fd = sys.stdin.fileno()
    wake_fd, wake_w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    with _INDEX_LOCK:
        _INDEX_WAKE_FD = wake_w
    # The last search, while its answer is incomplete: stopped by newer input, or the index was still being built.
    open_search: dict | None = None
    open_stopped = False
    # Its early hits go out once: the panel answers them with a preview request, which stops the search again.
    open_shown = False

    def answer(req: dict, *, last: bool = False, whole: bool = False, resumed: bool = False) -> tuple[bool, bool]:
        """Handle one request, ``whole``: a search in one go; returns (reader still there, stop requested)."""
        nonlocal open_search, open_stopped, open_shown

        def show(hits: list[dict]) -> None:
            nonlocal open_shown
            if not open_shown:
                open_shown = True
                write_line(dumps({"id": req_id, "ok": True, "op": "search", "partial": True, "result": hits}) + "\n")

        req_id = _safe_req_id(req["id"]) if "id" in req else None
        live = None
        if str(req.get("op") or req.get("cmd") or "").strip().lower() == "search":
            open_search = None
            open_shown = open_shown and resumed
            if not whole:
                live = _LiveSearch(stdin_fd, show)
        try:
            resp, should_stop = _handle_client_request(req, live)
        except Exception as err:  # noqa: BLE001 - NDJSON client loop isolates per-request failures into error responses
            return write_line(dumps({"id": req_id, "ok": False, "error": str(err)}) + "\n"), False
        if live is not None:
            open_stopped = live.stopped
            if live.stopped:
                open_search = req
                return True, False
            if live.index_pending and not last:
                open_search = req
                resp["partial"] = True
        return write_line(dumps(resp) + "\n"), should_stop

    idle = _client_idle()
    pending = b""
    dropping = False
    quiet_since = time.monotonic()
    trimmed = False
    home_root = os.path.expanduser("~")
    with _INDEX_LOCK:
        home_indexed = home_root in _ROOT_INDEXES
    if not home_indexed:
        _start_index_build(home_root)
    try:
        while True:
            if open_search is not None and open_stopped and not select.select([stdin_fd], [], [], 0)[0]:
                if not answer(open_search, resumed=True)[0]:
                    return 0
                continue
            rem = quiet_since + idle - time.monotonic()
            if rem <= 0:
                return 0
            try:
                ready, _, _ = select.select([stdin_fd, wake_fd], [], [], rem if trimmed else min(rem, _IDLE_TRIM_AFTER))
            except InterruptedError:
                continue
            except (OSError, ValueError):
                return 0
            if not ready:
                if trimmed or rem <= _IDLE_TRIM_AFTER:
                    return 0
                trimmed = True
                _trim_heap()
                continue
            if stdin_fd not in ready:
                _inotify_core().drain_nonblocking(wake_fd)
                if open_search is not None:
                    with _INDEX_LOCK:
                        building = os.path.expanduser(str(open_search.get("root") or "") or home_root) in _INDEX_BUILDING
                    if not building and not answer(open_search, last=True)[0]:
                        return 0
                continue
            quiet_since = time.monotonic()
            trimmed = False
            try:
                chunk = os.read(stdin_fd, 65536)
            except InterruptedError:
                continue
            except OSError:
                return 0
            if not chunk:
                if open_search is not None:
                    answer(open_search, whole=True)
                if dropping:
                    return 0
                if pending.strip():
                    lines = [pending]
                    pending = b""
                else:
                    return 0
            else:
                buf = pending + chunk
                if b"\n" not in buf:
                    if dropping or len(buf) > CLIENT_MAX_LINE_BYTES:
                        if not dropping:
                            if not write_line(dumps({"id": None, "ok": False, "error": "request too large"}) + "\n"):
                                return 0
                        pending = b""
                        dropping = True
                    else:
                        pending = buf
                    continue
                parts = buf.split(b"\n")
                lines, pending = parts[:-1], parts[-1]
                if dropping:
                    lines.pop(0)
                    dropping = False
                if len(pending) > CLIENT_MAX_LINE_BYTES:
                    if not write_line(dumps({"id": None, "ok": False, "error": "request too large"}) + "\n"):
                        return 0
                    pending = b""
                    dropping = True
            decoded: list[tuple[str, object]] = []
            for raw_line in lines:
                if len(raw_line) > CLIENT_MAX_LINE_BYTES:
                    decoded.append(("too_large", None))
                    continue
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    req = json.loads(line.decode("utf-8", errors="replace"))
                except (ValueError, RecursionError):
                    decoded.append(("invalid_json", None))
                    continue
                if not isinstance(req, dict):
                    decoded.append(("invalid_request", None))
                    continue
                decoded.append(("request", req))
            superseded_searches: set[int] = set()
            last_search = -1
            prev_search = -1
            prev_root = None
            for i, (kind, req) in enumerate(decoded):
                if kind == "request" and isinstance(req, dict):
                    op = str(req.get("op") or req.get("cmd") or "").strip().lower()
                    if op == "search":
                        root_s = str(req.get("root") or "") or os.path.expanduser("~")
                        root_key = os.path.normpath(os.path.expanduser(root_s))
                        if prev_search >= 0 and root_key == prev_root:
                            superseded_searches.add(prev_search)
                        prev_search = last_search = i
                        prev_root = root_key
                        continue
                prev_search = -1
                prev_root = None
            for i, (kind, req) in enumerate(decoded):
                if kind == "too_large":
                    if not write_line(dumps({"id": None, "ok": False, "error": "request too large"}) + "\n"):
                        return 0
                    continue
                if kind == "invalid_json":
                    if not write_line(dumps({"id": None, "ok": False, "error": "invalid json"}) + "\n"):
                        return 0
                    continue
                if kind == "invalid_request":
                    if not write_line(dumps({"id": None, "ok": False, "error": "invalid request"}) + "\n"):
                        return 0
                    continue
                assert isinstance(req, dict)
                op = str(req.get("op") or req.get("cmd") or "").strip().lower()
                if op == "search" and i in superseded_searches:
                    continue
                reader_there, should_stop = answer(req, whole=not chunk or i != last_search)
                if should_stop or not reader_there:
                    return 0
            if not chunk:
                return 0
    finally:
        _INDEX_STOP = True
        _INDEX_ENABLED = False
        with _INDEX_LOCK:
            _INDEX_WAKE_FD = -1
        os.close(wake_fd)
        os.close(wake_w)
        _close_all_root_indexes()


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "client":
        return client_loop()
    if len(argv) >= 3 and argv[1] == "search":
        root_dir = argv[3] if len(argv) >= 4 else os.path.expanduser("~")
        sys.stdout.write(dumps(search_files(argv[2], root_dir)))
        return 0
    if len(argv) >= 3 and argv[1] == "preview":
        sys.stdout.write(dumps(read_preview(argv[2])))
        return 0
    sys.stdout.write("[]")
    return 0
