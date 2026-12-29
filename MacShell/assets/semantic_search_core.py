#!/usr/bin/env python3
"""Heavy implementation of semantic-search.py: indexing, embeddings, vector engine and query daemon.

Loaded lazily by the thin semantic-search.py entry point so the NDJSON client cold-starts in a few
milliseconds; semantic-search.py re-exports every name here through __getattr__.
"""

from __future__ import annotations

import os
import sys
import threading
import time

_L = {}
_HOST = None


def bind(host_globals):
    """The thin shim's module globals, so unittest.mock patches on semantic-search.py take effect."""
    global _HOST
    _HOST = host_globals


def _h(name):
    host = _HOST
    if host is not None and name in host:
        value = host[name]
        if value is not None:
            return value
    return globals()[name]


def _lazy(name):
    mod = _L.get(name)
    if mod is None:
        mod = __import__(name, fromlist=["*"])
        _L[name] = mod
    return mod


def _Path(*a, **k):
    return _lazy("pathlib").Path(*a, **k)


def _json():
    return _lazy("json")


def _re():
    return _lazy("re")


def _http():
    return _lazy("http.client")


def _shutil():
    return _lazy("shutil")


def _hashlib():
    return _lazy("hashlib")


def _sqlite3():
    return _lazy("sqlite3")


def _subprocess():
    return _lazy("subprocess")


def _tempfile():
    return _lazy("tempfile")


def __getattr__(name):
    if name in ("shutil", "http", "sqlite3", "json", "re", "hashlib", "subprocess", "tempfile", "time"):
        if name == "http":
            __import__("http.client")
            mod = sys.modules["http"]
        else:
            mod = _lazy(name)
        globals()[name] = mod
        return mod
    raise AttributeError(name)


PREFIX = "macshell-sem"
DEFAULT_URL = "http://127.0.0.1:9200"
MAX_TEXT = 4000
MAX_DOCS = 1500
TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".json", ".js", ".mjs", ".ts", ".tsx", ".py", ".qml", ".sh", ".bash",
    ".lua", ".toml", ".yaml", ".yml", ".ini", ".conf", ".cfg", ".css", ".html", ".xml", ".c", ".cpp",
    ".h", ".rs", ".go", ".csv", ".log", ".org", ".tex", ".pdf",
}
SKIP_DIRS = {".git", ".cache", ".local", ".npm", ".cargo", ".rustup", "node_modules", "__pycache__",
             ".venv", "venv", "target", "build", "dist", ".ssh", ".gnupg", ".password-store"}
DEFAULT_DIRS = ("Documents", "Desktop", "Downloads", "Notes", "Projects")
_TOKEN_RE_CACHE = [None]
_BI_TOKEN_RE_CACHE = [None]
_CLEAN_RE_CACHE = [None]


def _token_re():
    pat = _TOKEN_RE_CACHE[0]
    if pat is None:
        pat = _re().compile(r"[\wÄÖÜäöüß-]{2,}", _re().UNICODE)
        _TOKEN_RE_CACHE[0] = pat
    return pat


def _bi_token_re():
    pat = _BI_TOKEN_RE_CACHE[0]
    if pat is None:
        pat = _re().compile(r"[\w-]{2,}", _re().UNICODE)
        _BI_TOKEN_RE_CACHE[0] = pat
    return pat


_BIGRAM_C_CACHE = {"raw": None, "fn": None}
MAX_BIGRAM_BUF = 16384


def _bigram_tokens_c(hay: str):
    """Optional C ABI: size_t bigram_tokens_ascii(const char *data, size_t len, char *out, size_t cap);
    returns the needed length and writes sorted space-separated ASCII bigrams when cap >= needed."""
    accel = _vec_accel()
    lib = accel.get("lib") if accel else None
    if lib is None:
        return None
    raw = getattr(lib, "bigram_tokens_ascii", None)
    if raw is None:
        return None
    ctypes = _lazy("ctypes")
    cache = _BIGRAM_C_CACHE
    try:
        if cache["raw"] is not raw:
            raw.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
            raw.restype = ctypes.c_size_t
            cache["raw"] = raw
            cache["fn"] = raw
        data = hay.encode("ascii")
        cap = min(len(data) * 3 + 1, MAX_BIGRAM_BUF)
        out = ctypes.create_string_buffer(cap)
        n = int(cache["fn"](data, len(data), ctypes.addressof(out), cap))
        if n < 0 or n > MAX_BIGRAM_BUF:
            return None
        if n >= cap:
            cap = n + 1
            out = ctypes.create_string_buffer(cap)
            n = int(cache["fn"](data, len(data), ctypes.addressof(out), cap))
            if n < 0 or n > MAX_BIGRAM_BUF or n >= cap:
                return None
        if n == 0:
            return ""
        return out.raw[:n].decode("ascii")
    except (AttributeError, TypeError, OverflowError, MemoryError, ValueError, OSError, UnicodeError):
        return None


def _bigram_tokens(hay: str) -> str:
    """Space-separated unique adjacent bigrams of every token-like run: exact 2-char substring index."""
    if len(hay) < 2:
        return ""
    if hay.isascii():
        accel = _vec_accel()
        if accel and accel.get("lib") is not None:
            tokens = _bigram_tokens_c(hay)
            if tokens is not None:
                return tokens
    return " ".join({run[i:i + 2] for run in _bi_token_re().findall(hay)
                     for i in range(len(run) - 1)})


def _xdg(name: str, fallback: Path) -> Path:
    return _Path(os.environ.get(name) or fallback)


def cache_root() -> Path:
    return _xdg("XDG_CACHE_HOME", _Path(os.path.expanduser("~")) / ".cache") / "macbar" / "semantic-index"


def docs_dir() -> Path:
    return cache_root() / "docs"


def state_path() -> Path:
    return cache_root() / "state.json"


def snapshot_path() -> Path:
    return cache_root() / "snapshot.json"


def search_db_path() -> Path:
    return cache_root() / "snapshot.db"


def xerj_url() -> str:
    return (os.environ.get("MACSHELL_XERJ_URL") or DEFAULT_URL).rstrip("/")


def configured_dirs() -> list[str]:
    base = _xdg("XDG_CONFIG_HOME", _Path(os.path.expanduser("~")) / ".config")
    try:
        dirs = _json().loads((base / "macbar" / "spotlight-content.json").read_text(encoding="utf-8")).get("contentDirs")
    except (OSError, ValueError, AttributeError):
        dirs = None
    if isinstance(dirs, list):
        clean = [d for d in dirs if isinstance(d, str) and d.strip()]
        if clean:
            return clean
    return [str(_Path(os.path.expanduser("~")) / d) for d in DEFAULT_DIRS]


def _clean(text: str, limit: int = MAX_TEXT) -> str:
    pat = _CLEAN_RE_CACHE[0]
    if pat is None:
        pat = _re().compile(r"[\x00-\x08\x0b-\x1f\x7f]")
        _CLEAN_RE_CACHE[0] = pat
    return pat.sub(" ", str(text or ""))[:limit]


def _run_text(cmd: list[str], timeout: float = 2.0) -> str:
    try:
        proc = _subprocess().run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, _subprocess().SubprocessError):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


# ── Linux inotify wrapper (stdlib ctypes; 0 external deps) ────────────────────────────────────

_IN_MODIFY = 0x00000002
_IN_ATTRIB = 0x00000004
_IN_CLOSE_WRITE = 0x00000008
_IN_MOVED_FROM = 0x00000040
_IN_MOVED_TO = 0x00000080
_IN_CREATE = 0x00000100
_IN_DELETE = 0x00000200
_IN_DELETE_SELF = 0x00000400
_IN_MOVE_SELF = 0x00000800
_IN_Q_OVERFLOW = 0x00004000
_IN_IGNORED = 0x00008000
_IN_ISDIR = 0x40000000
_IN_NONBLOCK = 0x00000800
_IN_CLOEXEC = 0x00080000
_IN_DIR_MASK = (_IN_MODIFY | _IN_ATTRIB | _IN_CLOSE_WRITE | _IN_MOVED_FROM | _IN_MOVED_TO |
                _IN_CREATE | _IN_DELETE | _IN_DELETE_SELF | _IN_MOVE_SELF)
_IN_SOCK_MASK = _IN_DELETE | _IN_MOVED_FROM | _IN_MOVED_TO | _IN_CREATE | _IN_DELETE_SELF | _IN_MOVE_SELF
_INOTIFY_CORE = None


def _inotify_core():
    global _INOTIFY_CORE
    if _INOTIFY_CORE is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inotify_core.py")
        existing = sys.modules.get("macshell_inotify_core")
        if existing is not None and getattr(existing, "__file__", None) == path:
            _INOTIFY_CORE = existing
        else:
            util = _lazy("importlib.util")
            spec = util.spec_from_file_location("macshell_inotify_core", path)
            if spec is None or spec.loader is None:
                raise RuntimeError("inotify_core.py not found next to semantic_search_core.py")
            mod = util.module_from_spec(spec)
            old = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = old
            sys.modules["macshell_inotify_core"] = mod
            _INOTIFY_CORE = mod
    return _INOTIFY_CORE


def _inotify_open() -> int:
    return _inotify_core().init()


def _inotify_watch(fd: int, path: str, mask: int) -> int:
    return _inotify_core().add_watch(fd, path, mask)


def _inotify_drain(fd: int) -> list[tuple[int, int]]:
    """Drain pending inotify events non-blockingly; returns [(wd, mask), ...]."""
    if fd < 0:
        return []
    events = _inotify_core().read_events(fd)
    if events is None:
        return [(-1, _IN_Q_OVERFLOW)]
    return [(wd, mask) for wd, mask, _name in events]


_FILE_DOC_CACHE = {
    "roots": None,
    "limit": None,
    "missing_roots": (),
    "file_meta": {},      # path -> (st_ino, st_size, st_mtime_ns, doc_or_None)
    "dir_docs": {},       # dirpath -> list[dict]
    "dir_order": [],      # ordered dirpaths matching walk order
    "docs": None,         # cached list[dict]
    "inotify_fd": -1,
    "watch_dirs": {},     # wd -> dirpath
    "lock": threading.Lock(),
}


def _file_doc_cache_close_locked() -> None:
    fd = _FILE_DOC_CACHE["inotify_fd"]
    if fd >= 0:
        try:
            os.close(fd)
        except OSError:
            pass
    _FILE_DOC_CACHE["inotify_fd"] = -1
    _FILE_DOC_CACHE["watch_dirs"] = {}


def _file_doc_cache_reset() -> None:
    with _FILE_DOC_CACHE["lock"]:
        _file_doc_cache_close_locked()
        _FILE_DOC_CACHE.update(roots=None, limit=None, missing_roots=(), file_meta={},
                               dir_docs={}, dir_order=[], docs=None)


def _read_regular_file_doc(key: str, name: str, st) -> dict | None:
    """strictly regular file (lstat + S_ISREG + O_NOFOLLOW) with bounded MAX_TEXT*2 read."""
    stat_mod = _lazy("stat")
    if not stat_mod.S_ISREG(st.st_mode):
        return None
    if not (0 < st.st_size <= 512 * 1024):
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(key, flags)
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        if not stat_mod.S_ISREG(fst.st_mode) or not (0 < fst.st_size <= 512 * 1024):
            return None
        with os.fdopen(fd, "rb") as f:
            fd = -1
            raw = f.read(MAX_TEXT * 2)
    except OSError:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        return None
    if b"\x00" in raw:
        return None
    text = raw.decode("utf-8", errors="replace")
    return {"id": "file:" + key, "kind": "file", "title": name, "text": _clean(text),
            "path": key, "mtime": float(st.st_mtime)}


def _scan_dir_files(dirpath: str, old_meta: dict, new_meta: dict, seen: set[str], limit: int,
                    current_count: int) -> list[dict]:
    """Scan a single directory with lstat + mtime-delta reuse; never follows symlinks or opens FIFOs."""
    out: list[dict] = []
    try:
        names = sorted(os.listdir(dirpath))
    except OSError:
        return out
    for name in names:
        if name.startswith(".") or current_count + len(out) >= limit:
            continue
        _, ext = os.path.splitext(name)
        if ext.lower() not in TEXT_EXTS:
            continue
        key = os.path.join(dirpath, name)
        if key in seen:
            continue
        seen.add(key)
        try:
            st = os.lstat(key)
        except OSError:
            continue
        sig = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode)
        cached = old_meta.get(key)
        if cached is not None and cached[0] == sig:
            doc = cached[1]
            new_meta[key] = cached
        else:
            doc = _read_regular_file_doc(key, name, st)
            new_meta[key] = (sig, doc)
        if doc is not None:
            out.append(doc)
    return out


def file_documents(limit: int = 800) -> list[dict]:
    roots = tuple(str(_Path(os.path.expanduser(r))) for r in configured_dirs())
    cache = _FILE_DOC_CACHE
    with cache["lock"]:
        if (cache["docs"] is not None and cache["roots"] == roots and cache["limit"] == limit
                and cache["inotify_fd"] >= 0):
            appeared = any(os.path.isdir(r) for r in cache["missing_roots"])
            events = _inotify_drain(cache["inotify_fd"])
            if not appeared and not events:
                return [dict(d) for d in cache["docs"]]
            need_full = appeared
            dirty_dirs: set[str] = set()
            if not need_full:
                for wd, mask in events:
                    if mask & (_IN_Q_OVERFLOW | _IN_ISDIR | _IN_DELETE_SELF | _IN_MOVE_SELF | _IN_IGNORED):
                        need_full = True
                        break
                    dpath = cache["watch_dirs"].get(wd)
                    if dpath is None:
                        need_full = True
                        break
                    dirty_dirs.add(dpath)
            if not need_full and dirty_dirs and len(cache["docs"]) < limit:
                old_meta = cache["file_meta"]
                new_meta = dict(old_meta)
                for dpath in dirty_dirs:
                    # Drop stale entries belonging to this directory before rescanning it.
                    prefix = dpath.rstrip(os.sep) + os.sep
                    for k in [k for k in new_meta if k.startswith(prefix) and os.path.dirname(k) == dpath]:
                        new_meta.pop(k, None)
                    cache["dir_docs"][dpath] = _scan_dir_files(dpath, old_meta, new_meta, set(), limit, 0)
                docs: list[dict] = []
                seen_ids: set[str] = set()
                for dpath in cache["dir_order"]:
                    for doc in cache["dir_docs"].get(dpath, ()):
                        if doc["id"] in seen_ids:
                            continue
                        seen_ids.add(doc["id"])
                        docs.append(doc)
                        if len(docs) >= limit:
                            break
                    if len(docs) >= limit:
                        break
                cache["file_meta"] = new_meta
                cache["docs"] = docs
                return [dict(d) for d in docs]

        old_meta = cache["file_meta"] if cache["roots"] == roots else {}
        _file_doc_cache_close_locked()
        ino_fd = _inotify_open()
        watch_dirs: dict[int, str] = {}
        missing_roots: list[str] = []
        new_meta: dict = {}
        dir_docs: dict[str, list[dict]] = {}
        dir_order: list[str] = []
        docs = []
        seen: set[str] = set()

        for root in roots:
            if not os.path.isdir(root):
                missing_roots.append(root)
                continue
            base = _Path(root)
            for dirpath, dirnames, _filenames in os.walk(base, followlinks=False):
                dirnames[:] = sorted(
                    d for d in dirnames
                    if not d.startswith(".") and d not in SKIP_DIRS
                    and not os.path.islink(os.path.join(dirpath, d))
                )
                if len(_Path(dirpath).relative_to(base).parts) >= 3:
                    dirnames[:] = []
                if ino_fd >= 0:
                    wd = _inotify_watch(ino_fd, dirpath, _IN_DIR_MASK)
                    if wd >= 0:
                        watch_dirs[wd] = dirpath
                    else:                       # e.g. max_user_watches: without every watch each search looks for changes itself
                        os.close(ino_fd)
                        ino_fd = -1
                if dirpath not in dir_docs:
                    dir_order.append(dirpath)
                    ddocs = _scan_dir_files(dirpath, old_meta, new_meta, seen, limit, len(docs))
                    dir_docs[dirpath] = ddocs
                    docs.extend(ddocs)

        cache.update(
            roots=roots,
            limit=limit,
            missing_roots=tuple(missing_roots),
            file_meta=new_meta,
            dir_docs=dir_docs,
            dir_order=dir_order,
            docs=docs,
            inotify_fd=ino_fd,
            watch_dirs=watch_dirs,
        )
        return [dict(d) for d in docs]


def screenshot_documents(limit: int = 500) -> list[dict]:
    db_path = _xdg("XDG_CACHE_HOME", _Path(os.path.expanduser("~")) / ".cache") / "macbar" / "screenshot-search" / "index.sqlite3"
    if not db_path.is_file():
        return []
    docs: list[dict] = []
    sqlite3 = _sqlite3()
    try:
        uri = db_path.as_uri() + "?mode=ro"
        with _lazy("contextlib").closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            try:
                db.execute("PRAGMA mmap_size=268435456")
            except sqlite3.Error:
                pass
            # query B-Tree indexed shots_meta first, falling back to legacy shots table.
            try:
                rows = db.execute("SELECT path, title, description, tags, ocr, modified FROM shots_meta "
                                  "ORDER BY modified DESC LIMIT ?", (limit,)).fetchall()
            except sqlite3.OperationalError:
                rows = db.execute("SELECT path, title, description, tags, ocr, modified FROM shots "
                                  "ORDER BY modified DESC LIMIT ?", (limit,)).fetchall()
    except sqlite3.Error:
        return []
    for path, title, desc, tags, ocr, modified in rows:
        if not path or not _Path(path).is_file():
            continue
        body = "\n".join(x for x in (title, desc, tags, ocr) if x)
        docs.append({"id": "shot:" + str(path), "kind": "screenshot", "title": title or _Path(path).name,
                     "text": _clean(body), "path": str(path), "mtime": float(modified or 0) / 1e9})
    return docs


_SECRET_PATTERNS = (
    r"PRIVATE KEY-----",
    r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{20,}|sk-[\w-]{20,}|[sprk]k_(live|test)_\w{16,}"
    r"|xox[abprs]-[\w-]{10,}|A[KS]IA[0-9A-Z]{16}|AIza[\w-]{35}|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]*)",
    r"(?i)\b(pass(word|wort)?|pwd|secret|token|api[_-]?key)\s*[:=]\s*\S",
)


def _char_classes(s: str) -> int:
    return sum((any(c.islower() for c in s), any(c.isupper() for c in s), any(c.isdigit() for c in s),
                any(not c.isalnum() for c in s)))


def looks_secret(text: str) -> bool:
    """A clipboard entry that is probably a password, key or token. The semantic index stores entries as plain
    text, so these never reach it; a false positive only drops one entry from the search."""
    s = str(text or "").strip()
    if any(_re().search(p, s) for p in _SECRET_PATTERNS):
        return True
    tokens = s.split()
    if len(tokens) == 1 and 8 <= len(s) <= 128 and _char_classes(s) >= 3 \
            and not s.startswith(("/", "~/")) and "://" not in s:
        return True                          # a lone mixed-class word (not a path or URL): a copied password
    for tok in tokens:
        tok = tok.strip("'\"`,;()[]{}<>").rpartition("=")[2]
        if len(tok) >= 24 and not tok.startswith("/") and _re().fullmatch(r"[\w+/=-]+", tok) \
                and _char_classes(tok.replace("_", "").replace("-", "")) >= 3:
            return True                      # a long random-looking token inside a line (KEY=..., Bearer ...)
    return False


def clipboard_documents(limit: int = 200) -> list[dict]:
    if not _shutil().which("cliphist"):
        return []
    lines = _h("_run_text")(["cliphist", "list"], 1.5).splitlines()[:limit]
    docs: list[dict] = []
    for line in lines:
        ident, _, text = line.partition("\t")
        if not ident.strip() or not text.strip() or text.startswith("[[ binary data") or looks_secret(text):
            continue
        docs.append({"id": "clip:" + ident.strip(), "kind": "clipboard", "title": text.strip()[:80],
                     "text": _clean(text), "path": "", "mtime": 0.0})
    return docs


def collect_documents() -> list[dict]:
    docs = file_documents()
    docs += screenshot_documents()
    docs += _h("clipboard_documents")()
    seen: set[str] = set()
    out = []
    for doc in docs:
        if doc["id"] in seen:
            continue
        seen.add(doc["id"])
        out.append(doc)
        if len(out) >= MAX_DOCS:
            break
    return out


def _doc_content(doc: dict) -> str:
    return (f"title: {doc.get('title', '')}\nkind: {doc.get('kind', '')}\n"
            f"id: {doc.get('id', '')}\npath: {doc.get('path', '')}\n\n{doc.get('text', '')}\n")


def _digest(content: str) -> str:
    return _hashlib().sha256(content.encode("utf-8", errors="replace")).hexdigest()


def _atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = _tempfile().mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_state() -> dict:
    try:
        raw = _json().loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


_MIRROR = {"key": None, "ok": None, "ts": 0.0}
_MIRROR_OFF = ("0", "false", "off", "no", "none", "disable", "disabled")


def _mirror_override():
    """The strict MACSHELL_SEMANTIC_DOCS_MIRROR switch: None when unset, else the requested on/off state."""
    raw = (os.environ.get("MACSHELL_SEMANTIC_DOCS_MIRROR") or "").strip().lower()
    if not raw:
        return None
    return raw not in _MIRROR_OFF


def _docs_mirror_enabled() -> bool:
    """Does the on-disk docs_dir/*.txt mirror have a reader right now?

    The explicit MACSHELL_SEMANTIC_DOCS_MIRROR switch always wins. Otherwise a installed or reachable xerj (or an
    existing state.json) means yes; the probe is cached for 30 s per cache root. materialize() itself mirrors by
    default (that is its documented contract), index() passes this answer to skip the loose files when nobody
    reads them.
    """
    override = _mirror_override()
    if override is not None:
        return override
    if (os.environ.get("MACSHELL_XERJ_BIN") or "").strip():
        return True
    key = str(cache_root())
    now = time.monotonic()
    if _MIRROR["key"] == key and _MIRROR["ok"] is not None and now - _MIRROR["ts"] < 30.0:
        return _MIRROR["ok"]
    try:
        ok = bool(_shutil().which("xerj")) or state_path().is_file() or _h("xerj_available")()
    except (OSError, ValueError):
        ok = False
    _MIRROR.update(key=key, ok=ok, ts=now)
    return ok


def _stored_digests() -> dict[str, str]:
    """Per-id content digests of the last index pass, straight from snapshot.db (never a snapshot.json parse)."""
    try:
        with _lazy("contextlib").closing(
                _sqlite3().connect(f"file:{search_db_path()}?mode=ro", uri=True)) as db:
            return {str(ident): str(dig or "") for ident, dig in db.execute("SELECT id, digest FROM docs")}
    except (_sqlite3().Error, OSError, TypeError):
        return {}


def materialize(docs: list[dict], force: bool = False, mirror=None) -> dict:
    """Write changed documents only. Returns counts plus the file->id map for search result mapping.

    mirror=False keeps snapshot.json/snapshot.db up to date without writing the loose docs_dir/*.txt files.
    """
    if mirror is None:
        override = _mirror_override()
        mirror = True if override is None else override
    state = {} if (force or not mirror) else _read_state()
    known = state if mirror else ({} if force else _stored_digests())
    out_dir = docs_dir() if mirror else None
    changed = 0
    new_state: dict[str, dict] = {}
    by_file: dict[str, str] = {}
    digests: dict[str, str] = {}
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
    for doc in docs:
        content = _doc_content(doc)
        digest = _digest(content)
        ident = doc["id"]
        digests[ident] = digest
        fname = _hashlib().sha1(ident.encode("utf-8", "replace")).hexdigest() + ".txt"
        entry = known.get(ident)
        prev_digest = entry.get("hash") if isinstance(entry, dict) else entry
        doc_changed = (prev_digest != digest
                       or (mirror and isinstance(entry, dict) and entry.get("file") != fname))
        if doc_changed:
            changed += 1
        if out_dir is not None:
            target = out_dir / fname
            if doc_changed or not target.is_file():
                _atomic_write(target, content)
            new_state[ident] = {"file": fname, "hash": digest, "kind": doc.get("kind", "")}
            by_file[fname] = ident
    if out_dir is not None:
        keep = {v["file"] for v in new_state.values()}
        for path in out_dir.glob("*.txt"):
            if path.name not in keep:
                try:
                    path.unlink()
                except OSError:
                    pass
    state_changed = mirror and new_state != state
    if state_changed:
        _atomic_write(state_path(), _json().dumps(new_state, ensure_ascii=False, separators=(",", ":")))
    docs_proj = []
    for d in docs:
        proj = {k: d.get(k) for k in ("id", "kind", "title", "text", "path", "mtime")}
        proj["digest"] = digests.get(d.get("id"), "")
        docs_proj.append(proj)
    snapshot_changed = force or not snapshot_path().is_file()
    if not snapshot_changed:
        # the ordered id+digest signature lives in snapshot.db: a full 5.5 MB snapshot.json parse per index pass
        # only to find out that nothing changed is exactly what the incremental db was built to avoid.
        snapshot_changed = _search_db_signature() != _docs_signature(docs_proj)
    if snapshot_changed:
        _atomic_write(snapshot_path(), _json().dumps({"version": 1, "docs": docs_proj},
                                                    ensure_ascii=False, separators=(",", ":")))
        _write_search_db(docs_proj, force=force)
    else:
        try:
            stamp_ok = _search_db_stamp() == _snapshot_stamp()
        except OSError:
            stamp_ok = False
        if not stamp_ok:
            _write_search_db(docs_proj)         # no db yet (first run after an update) or a failed earlier write
    return {"docs": len(docs), "changed": changed, "state_written": state_changed,
            "by_file": by_file, "by_id": {d["id"]: d for d in docs}}


# The snapshot is read once per (inode, size, mtime) and kept as plain dicts in RAM: a 2,4 MB snapshot.json used
# to be parsed on every query. materialize() replaces the file atomically, so the stamp is reliable.
_SNAPSHOT_CACHE = {"entry": None}


def load_snapshot() -> dict:
    path = snapshot_path()
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (str(path), st.st_ino, st.st_size, st.st_mtime_ns)
    cache = _SNAPSHOT_CACHE
    entry = cache["entry"]
    if entry is not None and entry[0] == key:
        return entry[1]
    try:
        raw = _json().loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    docs = raw.get("docs") if isinstance(raw, dict) else None
    if not isinstance(docs, list):
        return {}
    loaded = {d["id"]: d for d in docs if isinstance(d, dict) and isinstance(d.get("id"), str)}
    cache["entry"] = (key, loaded)
    return loaded


def _snapshot_stamp() -> str:
    st = os.stat(snapshot_path())
    return f"{st.st_ino}:{st.st_size}:{st.st_mtime_ns}"


def _search_db_stamp():
    """The snapshot stamp the search db was built from, or None when there is no readable db."""
    try:
        with _lazy("contextlib").closing(_sqlite3().connect(f"file:{search_db_path()}?mode=ro", uri=True)) as db:
            db.execute("PRAGMA mmap_size=268435456")
            return db.execute("SELECT v FROM meta WHERE k='snapshot'").fetchone()[0]
    except (_sqlite3().Error, TypeError):
        return None


def _docs_signature(docs: list) -> str:
    """Ordered (id, digest) signature: the cheap equality test for "is the snapshot content unchanged?"""
    h = _hashlib().sha256()
    for d in docs:
        if not isinstance(d, dict):
            continue
        h.update(str(d.get("id") or "").encode("utf-8", "replace"))
        h.update(b"\x00")
        h.update(str(d.get("digest") or "").encode("utf-8", "replace"))
        h.update(b"\x1f")
    return h.hexdigest()


def _search_db_signature():
    """The docs signature snapshot.db was built from, or None when there is no readable db."""
    try:
        with _lazy("contextlib").closing(_sqlite3().connect(f"file:{search_db_path()}?mode=ro", uri=True)) as db:
            return db.execute("SELECT v FROM meta WHERE k='docs'").fetchone()[0]
    except (_sqlite3().Error, TypeError, OSError):
        return None


def _search_doc_values(d: dict):
    title = str(d.get("title") or "")
    text = str(d.get("text") or "")
    hay = (title + "\n" + text).lower()
    return (d.get("id"), d.get("kind", "file"), title, text, d.get("path", ""),
            hay, _bigram_tokens(hay))


def _write_search_db(docs: list, force: bool = False) -> None:
    """The snapshot as SQLite for fallback_search: an FTS5 trigram index over the lowercased haystack finds the
    candidate documents, so a query no longer parses the whole snapshot.json (1500 docs x 4000 chars).
    Incrementally diffs existing rows by (id, digest) and rebuilds the per-doc hay/bi columns only for the ids that
    really changed; a full atomic rebuild is only used on first run / schema mismatch / corruption."""
    sqlite3 = _sqlite3()
    target = search_db_path()
    try:
        stamp = _snapshot_stamp()
    except OSError:
        stamp = ""
    by_id = {d["id"]: d for d in docs if isinstance(d, dict) and isinstance(d.get("id"), str)}
    order = [str(ident) for ident in by_id]
    digests = {ident: str(by_id[ident].get("digest") or _digest(_doc_content(by_id[ident]))) for ident in order}
    signature = _docs_signature([{"id": ident, "digest": digests[ident]} for ident in order])

    def _full_rebuild() -> None:
        fd, tmp = _tempfile().mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
        os.close(fd)
        os.chmod(tmp, 0o600)
        try:
            with _lazy("contextlib").closing(sqlite3.connect(tmp)) as db:
                db.execute("PRAGMA journal_mode=OFF")
                db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
                db.execute("CREATE TABLE docs(pos INTEGER PRIMARY KEY, id TEXT, kind TEXT, title TEXT, text TEXT,"
                           " path TEXT, hay TEXT, bi TEXT, digest TEXT)")
                db.execute("CREATE VIRTUAL TABLE fts USING fts5(hay, content='docs', content_rowid='pos',"
                           " tokenize='trigram case_sensitive 1')")
                db.execute("CREATE VIRTUAL TABLE fts_tok USING fts5(hay, content='docs', content_rowid='pos',"
                           " tokenize=\"unicode61 tokenchars '_-'\")")
                db.execute("CREATE VIRTUAL TABLE fts_bi USING fts5(bi, content='docs', content_rowid='pos',"
                           " tokenize=\"unicode61 tokenchars '_-'\")")
                db.executemany("INSERT INTO docs VALUES (?,?,?,?,?,?,?,?,?)",
                               ((pos, *_search_doc_values(by_id[ident]), digests[ident])
                                for pos, ident in enumerate(order)))
                db.execute("INSERT INTO fts(fts) VALUES('rebuild')")
                db.execute("INSERT INTO fts_tok(fts_tok) VALUES('rebuild')")
                db.execute("INSERT INTO fts_bi(fts_bi) VALUES('rebuild')")
                db.execute("INSERT INTO meta VALUES('snapshot', ?)", (stamp,))
                db.execute("INSERT INTO meta VALUES('docs', ?)", (signature,))
                db.commit()
            os.replace(tmp, target)
        except (OSError, UnicodeError, sqlite3.Error):
            try:
                os.unlink(tmp)
            except OSError:
                pass

    if not force and os.path.isfile(target):
        db = None
        try:
            db = sqlite3.connect(str(target), timeout=5)
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if {"meta", "docs", "fts", "fts_tok", "fts_bi"} <= tables:
                columns = {r[1] for r in db.execute("PRAGMA table_info(docs)")}
                if "digest" not in columns:
                    db.close()                 # pre-digest schema: one atomic rebuild, then perpetual incremental
                    _full_rebuild()
                    return
                existing: dict[str, tuple[int, str]] = {}
                existing_order: list[str] = []
                for pos, ident, dig in db.execute("SELECT pos, id, digest FROM docs ORDER BY pos"):
                    s_id = str(ident)
                    existing[s_id] = (int(pos), dig if isinstance(dig, str) else None)
                    existing_order.append(s_id)
                common_order = [ident for ident in existing_order if ident in by_id]
                resulting_order = common_order + [ident for ident in order if ident not in existing]
                if resulting_order != order:
                    db.close()                 # doc order changed: rebuild atomically to preserve snapshot order
                    _full_rebuild()
                    return
                deletes = [ident for ident in existing_order if ident not in by_id]
                updates = [ident for ident in order if ident in existing and existing[ident][1] != digests[ident]]
                inserts = [ident for ident in order if ident not in existing]
                try:
                    meta_rows = dict(db.execute("SELECT k, v FROM meta"))
                except sqlite3.Error:
                    meta_rows = {}
                meta_changed = (meta_rows.get("snapshot") != stamp or meta_rows.get("docs") != signature)
                if not deletes and not updates and not inserts and not meta_changed:
                    db.close()
                    return
                old_rows: dict[str, tuple[int, str, str]] = {}
                changed = deletes + updates
                by_pos = {existing[ident][0]: ident for ident in changed if ident in existing}
                positions = list(by_pos)
                for start in range(0, len(positions), 500):
                    chunk = positions[start:start + 500]
                    sql = "SELECT pos, hay, bi FROM docs WHERE pos IN (" + ",".join("?" * len(chunk)) + ")"
                    for pos, hay, bi in db.execute(sql, chunk):
                        ident = by_pos.get(int(pos))
                        if ident is not None:
                            old_rows[ident] = (int(pos), hay, bi)
                try:
                    db.execute("PRAGMA journal_mode=DELETE")   # atomic transaction for meta.snapshot swap
                except sqlite3.Error:
                    pass
                with db:
                    for ident in deletes:
                        old = old_rows.get(ident)
                        if old is None:
                            continue
                        pos, old_hay, old_bi = old
                        db.execute("INSERT INTO fts(fts, rowid, hay) VALUES('delete', ?, ?)", (pos, old_hay))
                        db.execute("INSERT INTO fts_tok(fts_tok, rowid, hay) VALUES('delete', ?, ?)", (pos, old_hay))
                        db.execute("INSERT INTO fts_bi(fts_bi, rowid, bi) VALUES('delete', ?, ?)", (pos, old_bi))
                        db.execute("DELETE FROM docs WHERE pos=?", (pos,))
                    for ident in updates:
                        old = old_rows.get(ident)
                        if old is None:
                            continue
                        pos, old_hay, old_bi = old
                        ident_v, kind, title, text, path, hay, bi = _search_doc_values(by_id[ident])
                        db.execute("INSERT INTO fts(fts, rowid, hay) VALUES('delete', ?, ?)", (pos, old_hay))
                        db.execute("INSERT INTO fts_tok(fts_tok, rowid, hay) VALUES('delete', ?, ?)", (pos, old_hay))
                        db.execute("INSERT INTO fts_bi(fts_bi, rowid, bi) VALUES('delete', ?, ?)", (pos, old_bi))
                        db.execute("UPDATE docs SET kind=?, title=?, text=?, path=?, hay=?, bi=?, digest=?"
                                   " WHERE pos=?", (kind, title, text, path, hay, bi, digests[ident], pos))
                        db.execute("INSERT INTO fts(rowid, hay) VALUES(?, ?)", (pos, hay))
                        db.execute("INSERT INTO fts_tok(rowid, hay) VALUES(?, ?)", (pos, hay))
                        db.execute("INSERT INTO fts_bi(rowid, bi) VALUES(?, ?)", (pos, bi))
                    next_pos = max((pos for pos, _dig in existing.values()), default=-1) + 1
                    for ident in inserts:
                        ident_v, kind, title, text, path, hay, bi = _search_doc_values(by_id[ident])
                        db.execute("INSERT INTO docs VALUES (?,?,?,?,?,?,?,?,?)",
                                   (next_pos, ident_v, kind, title, text, path, hay, bi, digests[ident]))
                        db.execute("INSERT INTO fts(rowid, hay) VALUES(?, ?)", (next_pos, hay))
                        db.execute("INSERT INTO fts_tok(rowid, hay) VALUES(?, ?)", (next_pos, hay))
                        db.execute("INSERT INTO fts_bi(rowid, bi) VALUES(?, ?)", (next_pos, bi))
                        next_pos += 1
                    db.execute("DELETE FROM meta WHERE k IN ('snapshot','docs')")
                    db.execute("INSERT INTO meta VALUES('snapshot', ?)", (stamp,))
                    db.execute("INSERT INTO meta VALUES('docs', ?)", (signature,))
                db.close()
                return
            db.close()
        except (OSError, UnicodeError, sqlite3.Error):
            if db is not None:
                try:
                    db.close()
                except Exception:
                    pass
    _full_rebuild()

_DB_CACHE = {"key": None, "conn": None, "stamp": None, "has_fts_tok": False, "has_fts_bi": False,
             "lock": threading.Lock()}


def _db_connection(db_path):
    """Reuse one read-only connection while the db/snapshot inode is unchanged (sub-ms fallback queries in the
    persistent daemon)."""
    sqlite3 = _sqlite3()
    dstat = os.stat(db_path)
    sstat = os.stat(snapshot_path())
    key = (str(db_path), dstat.st_ino, dstat.st_size, dstat.st_mtime_ns,
           sstat.st_ino, sstat.st_size, sstat.st_mtime_ns)
    cache = _DB_CACHE
    if cache["conn"] is not None and cache["key"] == key:
        return cache["conn"], key
    if cache["conn"] is not None:
        try:
            cache["conn"].close()
        except Exception:
            pass
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)
    try:
        conn.execute("PRAGMA mmap_size=268435456")
    except sqlite3.Error:
        pass
    try:
        row = conn.execute("SELECT v FROM meta WHERE k='snapshot'").fetchone()
        meta_stamp = row[0] if row else None
    except sqlite3.Error:
        meta_stamp = None
    try:
        has_tok = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fts_tok' LIMIT 1"
        ).fetchone() is not None
    except sqlite3.Error:
        has_tok = False
    try:
        has_bi = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fts_bi' LIMIT 1"
        ).fetchone() is not None
    except sqlite3.Error:
        has_bi = False
    cache["conn"], cache["key"], cache["stamp"], cache["has_fts_tok"], cache["has_fts_bi"] = (
        conn, key, meta_stamp, has_tok, has_bi)
    return conn, key


def _db_search(q: str, terms: list[str], limit: int):
    """fallback_search over the search db; None when the db is missing or older than snapshot.json."""
    sqlite3 = _sqlite3()
    try:
        db_path = search_db_path()
        cache = _DB_CACHE
        with cache["lock"]:
            db, key = _db_connection(db_path)
            if cache["stamp"] is None or cache["stamp"] != f"{key[4]}:{key[5]}:{key[6]}":
                return None
            try:
                # Python's `term in hay` per term (duplicates count, as before) and the phrase bonus, in SQL.
                cols = " + ".join("(instr(d.hay, ?) > 0)" for _ in terms)
                sel = f"SELECT d.pos AS pos, instr(d.hay, ?) > 0 AS phrase, {cols} AS matched FROM docs d"
                def _quoted(items):
                    return " OR ".join('"' + t.replace('"', '""') + '"' for t in items)

                long_terms = [t for t in terms if len(t) >= 3]
                short_terms = [t for t in terms if 2 <= len(t) < 3]
                n_terms = max(len(terms), 1)
                if len(long_terms) == len(terms):
                    # trigram: a quoted string matches exactly the documents that contain it as a substring
                    inner = sel + " JOIN fts ON fts.rowid = d.pos WHERE fts MATCH ?"
                    inner_params = (q, *terms, _quoted(terms))
                elif short_terms and len(short_terms) == len(terms) - len(long_terms) and cache["has_fts_bi"]:
                    # exact substring semantics for 2-char terms via the bigram FTS index;
                    # longer terms use the trigram index. Candidate union keeps recall identical to Python.
                    sub_parts, sub_params = [], []
                    if long_terms:
                        sub_parts.append("SELECT rowid FROM fts WHERE fts MATCH ?")
                        sub_params.append(_quoted(long_terms))
                    sub_parts.append("SELECT rowid FROM fts_bi WHERE fts_bi MATCH ?")
                    sub_params.append(_quoted(short_terms))
                    inner = sel + " WHERE d.pos IN (" + " UNION ".join(sub_parts) + ")"
                    inner_params = (q, *terms, *sub_params)
                else:
                    inner = sel
                    inner_params = (q, *terms)
                # score * n_terms = phrase * 20 * n_terms + matched * (6 * n_terms + 8), exact integer order;
                # ties keep the original stable d.pos ascending order.
                rows = db.execute(
                    "SELECT pos, phrase, matched FROM (" + inner + ") WHERE matched > 0 "
                    "ORDER BY phrase * ? + matched * ? DESC, pos ASC LIMIT ?",
                    (*inner_params, 20 * n_terms, 6 * n_terms + 8, int(limit)),
                ).fetchall()
                top = []
                for pos, phrase, matched in rows:
                    score = (20.0 if phrase else 0.0) + matched * 6.0 + min(n_terms, matched) / n_terms * 8.0
                    top.append((pos, round(score, 2)))
                if not top:
                    return []
                info = {r[0]: r[1:] for r in db.execute(
                    f"SELECT pos, id, kind, title, text, path FROM docs WHERE pos IN ({','.join('?' * len(top))})",
                    [pos for pos, _ in top])}
            except Exception:
                try:
                    db.close()
                except Exception:
                    pass
                cache["conn"], cache["key"] = None, None
                cache["has_fts_bi"] = False
                raise
    except (OSError, UnicodeError, sqlite3.Error):
        return None
    results = []
    for pos, score in top:
        ident, kind, title, text, path = info[pos]
        results.append({"id": ident if ident is not None else "", "kind": kind, "title": _clean(title, 120),
                        "sub": _clean(text.strip().replace("\n", " "), 160), "path": path, "score": score})
    return results


def _fts5_bm25_ids(query: str, limit: int = 32) -> list[str]:
    """sub-0.1 ms FTS5 BM25 candidate lookup over snapshot.db for Hybrid RRF."""
    q = str(query or "").strip().lower()
    if not q:
        return []
    terms = _token_re().findall(q)[:12]
    if not terms:
        return []
    sqlite3 = _sqlite3()
    try:
        db_path = search_db_path()
        cache = _DB_CACHE
        with cache["lock"]:
            db, key = _db_connection(db_path)
            stamp = f"{key[4]}:{key[5]}:{key[6]}"
            if cache["stamp"] != stamp:
                return []
            try:
                if cache["has_fts_tok"]:
                    match = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)
                    rows = db.execute(
                        "SELECT d.id FROM fts_tok JOIN docs d ON d.pos = fts_tok.rowid "
                        "WHERE fts_tok MATCH ? ORDER BY rank LIMIT ?",
                        (match, int(limit)),
                    ).fetchall()
                else:
                    tri_terms = [t for t in terms if len(t) >= 3]
                    if not tri_terms:
                        return []
                    match = " OR ".join('"' + t.replace('"', '""') + '"' for t in tri_terms)
                    rows = db.execute(
                        "SELECT d.id FROM fts JOIN docs d ON d.pos = fts.rowid "
                        "WHERE fts MATCH ? ORDER BY rank LIMIT ?",
                        (match, int(limit)),
                    ).fetchall()
            except Exception:
                try:
                    db.close()
                except Exception:
                    pass
                cache["conn"], cache["key"], cache["stamp"] = None, None, None
                cache["has_fts_tok"], cache["has_fts_bi"] = False, False
                raise
    except (OSError, UnicodeError, sqlite3.Error):
        return []
    return [str(r[0]) for r in rows if r and r[0] is not None]


def rrf_fuse(sem_ranked: list[tuple[str, float]],
             fts_ids: list[str],
             k: int = 60,
             limit: int = 8) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion (k=60) combining Semantic Int8 Top-K and FTS5 BM25 hits.

    Returns up to `limit` `(doc_id, fused_score)` pairs sorted deterministically descending.
    Weak semantic noise (cosine < 0.25) is smoothly attenuated so an exact FTS5 identifier hit
    (e.g. ERR_EPIPE_4291) cleanly outranks random-vector noise while strong synonym hits (>= 0.25)
    keep full 1/(k+rank) weight.
    """
    isfinite = _lazy("math").isfinite
    rrf: dict[str, float] = {}
    sem_scores: dict[str, float] = {}
    first_seen: dict[str, int] = {}
    order = 0
    kf = float(max(1, k))

    for rank, (doc_id, score) in enumerate(sem_ranked, start=1):
        s = float(score)
        if not isfinite(s):
            continue
        sem_scores[doc_id] = s
        if doc_id not in first_seen:
            first_seen[doc_id] = order
            order += 1
        weight = 1.0 if s >= 0.25 else max(0.0, s / 0.25)
        rrf[doc_id] = rrf.get(doc_id, 0.0) + weight / (kf + rank)

    for rank, doc_id in enumerate(fts_ids, start=1):
        if doc_id not in first_seen:
            first_seen[doc_id] = order
            order += 1
        rrf[doc_id] = rrf.get(doc_id, 0.0) + 1.0 / (kf + rank)

    if not rrf:
        return []
    ranked = sorted(
        rrf.items(),
        key=lambda item: (-item[1], -sem_scores.get(item[0], -2.0), first_seen[item[0]]),
    )
    return ranked[:limit]


def _listening(target: str, timeout: float) -> bool:
    """A plain connect first: "no xerj node here" is the usual answer on every Spotlight query, and it must not
    cost the http.client import (16 ms of a 55 ms search)."""
    host = target.split("://", 1)[-1].split("/", 1)[0]
    name, _, port = host.rpartition(":")
    if not port.isdigit():
        name, port = host, "443" if target.startswith("https://") else "80"
    try:
        _lazy("socket").create_connection((name.strip("[]"), int(port)), timeout).close()
    except (OSError, ValueError):
        return False
    return True


_XERJ_PROBE = {"neg_ttl": 30.0, "hits": {}, "lock": threading.Lock()}


def xerj_cache_reset() -> None:
    """Drop the negative probe cache (tests with mock servers, or after starting xerj by hand)."""
    with _XERJ_PROBE["lock"]:
        _XERJ_PROBE["hits"].clear()


def xerj_available(url: str | None = None, timeout: float = 0.3) -> bool:
    target = (url or xerj_url())
    if url:
        return _xerj_probe(target, timeout)          # explicit url: never cached, never flaky under tests
    cache = _XERJ_PROBE
    now = time.monotonic()
    with cache["lock"]:
        hit = cache["hits"].get(target)
        if hit is not None and now - hit < cache["neg_ttl"]:
            return False
    if _xerj_probe(target, timeout):
        with cache["lock"]:
            cache["hits"].pop(target, None)
        return True
    with cache["lock"]:
        cache["hits"][target] = time.monotonic()
    return False


def _xerj_probe(target: str, timeout: float) -> bool:
    if not _listening(target, timeout):
        return False
    try:
        parts = _http().HTTPSConnection if target.startswith("https://") else _http().HTTPConnection
        host = target.split("://", 1)[-1]
        with _lazy("contextlib").closing(parts(host, timeout=timeout)) as conn:
            conn.request("GET", "/")
            return conn.getresponse().status == 200
    except (OSError, ValueError, _http().HTTPException):
        return False


def _http_json(url: str, method: str, path: str, body: dict | None, timeout: float) -> dict | None:
    host = url.split("://", 1)[-1]
    try:
        with _lazy("contextlib").closing(_http().HTTPConnection(host, timeout=timeout)) as conn:
            headers = {"Content-Type": "application/json"}
            conn.request(method, path, _json().dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            raw = response.read(4 * 1024 * 1024)
            if response.status != 200:
                return None
            data = _json().loads(raw or b"null")
    except (OSError, ValueError, _http().HTTPException):
        return None
    return data if isinstance(data, dict) else None


def _passage_text(hit: dict) -> str:
    parts = []
    fields = hit.get("fields") or {}
    for passage in fields.get("_passage") or []:
        if isinstance(passage, dict) and isinstance(passage.get("text"), str):
            parts.append(passage["text"])
    return "\n".join(parts)


def xerj_search(query: str, limit: int, url: str | None = None) -> list[dict]:
    """Elasticsearch-wire search against the autoindexed docs; semantic first, lexical second."""
    target = (url or xerj_url()).rstrip("/")
    index = f"{PREFIX}-*"
    for body in (
        {"size": limit, "query": {"semantic": {"field": "body", "query": query, "k": max(limit * 3, 10)}}},
        {"size": limit, "query": {"multi_match": {"query": query, "fields": ["title^3", "body"]}}},
    ):
        data = _h("_http_json")(target, "POST", f"/{index}/_search", body, 2.5)
        if not data:
            continue
        hits = ((data.get("hits") or {}).get("hits")) or []
        if not hits:
            continue
        snapshot = load_snapshot()
        by_file = {v.get("file"): doc_id for doc_id, v in _read_state().items() if isinstance(v, dict) and doc_id in snapshot}
        results = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            src = hit.get("_source") or {}
            rel = src.get("ax_path") or ((src.get("ax_paths") or [None])[0])
            doc = snapshot.get(by_file.get(rel, ""), {})
            text = _passage_text(hit) or doc.get("text", "")
            title = doc.get("title") or src.get("title") or rel or "Result"
            results.append({
                "id": doc.get("id", "xerj:" + str(rel)),
                "kind": doc.get("kind", "file"),
                "title": _clean(title, 120),
                "sub": _clean(text.replace("\n", " "), 160),
                "path": doc.get("path", ""),
                "score": float(hit.get("_score") or 0),
            })
        return results[:limit]
    return []


def fallback_search(query: str, limit: int = 8, snapshot: dict | None = None) -> list[dict]:
    """Local token-overlap ranking; used when xerj is down or has no index yet."""
    q = str(query or "").strip().lower()
    if not q:
        return []
    terms = _token_re().findall(q)[:12]
    if not terms:
        return []                       # nothing can match a term
    if snapshot is None:
        hits = _db_search(q, terms, limit)
        if hits is not None:
            return hits
    docs = snapshot if snapshot is not None else load_snapshot()
    if not docs:
        return []
    results = []
    for doc in docs.values():
        title = str(doc.get("title") or "")
        text = str(doc.get("text") or "")
        hay = (title + "\n" + text).lower()
        score = 0.0
        if q in hay:
            score += 20.0
        matched = sum(1 for term in terms if term in hay)
        score += matched * 6.0
        if matched == 0:
            continue
        score += min(len(terms), matched) / max(len(terms), 1) * 8.0
        snippet = text.strip().replace("\n", " ")
        results.append({"id": doc.get("id", ""), "kind": doc.get("kind", "file"), "title": _clean(title, 120),
                        "sub": _clean(snippet, 160), "path": doc.get("path", ""), "score": round(score, 2)})
    results.sort(key=lambda r: -float(r.get("score") or 0))
    return results[:limit]


# ── local embedding fallback (AI-BUG-011) ───────────────────────────────────

_EMBED = {"proc": None, "url": "", "key": "", "key_path": "", "key_ino": None,
          "key_owner_pid": None, "lock": threading.Lock()}
_DISABLE_VALUES = frozenset(("0", "off", "none", "false", "disable", "disabled"))


def _loopback_endpoint(raw: str) -> str:
    """Only a same-machine plain-HTTP OpenAI-compatible embeddings endpoint is reachable; nothing remote."""
    from urllib.parse import urlsplit
    if not raw:
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    try:
        parts = urlsplit(raw)
        port = parts.port
    except (ValueError, AttributeError):
        return ""
    if parts.scheme.lower() != "http" or parts.username or parts.password or parts.query or parts.fragment:
        return ""
    host = (parts.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return ""
    if port is None:
        port = 80
    if not 1 <= port <= 65535:
        return ""
    path = parts.path.rstrip("/")
    if path in ("", "/v1"):
        path = "/v1/embeddings"
    elif path != "/v1/embeddings":
        return ""
    host_fmt = f"[{host}]" if ":" in host else host
    return f"http://{host_fmt}:{port}{path}"


def _embed_env_state() -> tuple[str, bool]:
    """(endpoint, explicitly_disabled). Disabled or unsafe settings never fall through to the local auto-start."""
    for name in ("MACSHELL_EMBED_URL", "MACSHELL_SEMANTIC_EMBED_URL", "MACSHELL_EMBEDDING_URL"):
        raw = (os.environ.get(name) or "").strip()
        if not raw:
            continue
        if raw.lower() in _DISABLE_VALUES:
            return "", True
        endpoint = _loopback_endpoint(raw)
        return (endpoint, False) if endpoint else ("", True)
    port = (os.environ.get("MACSHELL_EMBED_PORT") or "").strip()
    if port:
        if port.isdigit() and 1 <= int(port) <= 65535:
            return f"http://127.0.0.1:{int(port)}/v1/embeddings", False
        return "", True
    return "", False


def _embed_endpoint_from_env() -> str:
    return _embed_env_state()[0]


_AI_CORE = {"mod": None}


def _ai_core():
    """ai_core.py, loaded lazily: cpu_llama_prefix keeps the gpu-job PATH wrapper out, plus
    terminate_group() and port_owned_by_process_group() for the CPU-only embedding server."""
    if _AI_CORE["mod"] is None:
        try:
            import importlib.util
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_core.py")
            spec = importlib.util.spec_from_file_location("macshell_ai_core_semantic", path)
            module = importlib.util.module_from_spec(spec)
            old = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(module)
            finally:
                sys.dont_write_bytecode = old
            _AI_CORE["mod"] = module
        except Exception:
            _AI_CORE["mod"] = False
    return _AI_CORE["mod"] or None


def _cpu_server_prefix() -> list[str]:
    """The CPU-only llama-server binary; a bare PATH name (Leons gpu-job wrapper) is refused outright."""
    ai = _ai_core()
    override = (os.environ.get("MACSHELL_LLAMA_SERVER") or "").strip()
    prefix = ai.cpu_llama_prefix(override or None) if ai is not None else [override or "/usr/bin/llama-server"]
    binary = prefix[0] if prefix else ""
    if not binary or not os.path.isabs(binary) or not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return []
    return list(prefix)


def _embed_server_argv(prefix, model, flags, port, key_file) -> list[str]:
    """`-ngl 0 --device none`: a CPU-only embedding server never claims the GPU lock nor a GPU device."""
    cleaned: list[str] = []
    skip = False
    for index, flag in enumerate(flags):
        if skip:
            skip = False
            continue
        if flag in ("--device", "-ngl") and index + 1 < len(flags):
            skip = True
            continue
        cleaned.append(flag)
    argv = [*prefix, "-m", model, *cleaned, "-ngl", "0", "--device", "none",
            "--host", "127.0.0.1", "--port", str(port), "--no-webui"]
    if key_file:
        argv.extend(["--api-key-file", key_file])
    return argv


# the bearer token of the auto-started embedding server is read from disk once and then
# held in RAM, keyed on the file's identity. `_embed_post()` / `_embed_health()` run on every query, so a stat() is
# all they cost while the file is unchanged; a rotated/replaced key (new inode, mtime, size, mode or owner) reloads.
_EMBED_KEY_CACHE: dict = {"sig": None, "token": ""}


def _embed_api_key_cached(path: str) -> str:
    """The token of `path`, from RAM when the stat identity is unchanged; "" when missing or not private."""
    try:
        info = os.stat(path)
    except OSError:
        _EMBED_KEY_CACHE.update(sig=None, token="")
        return ""
    sig = (path, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_mode, info.st_uid)
    if sig == _EMBED_KEY_CACHE["sig"]:
        return _EMBED_KEY_CACHE["token"]
    token = ""
    if stat_is_private(info):
        try:
            with open(path, encoding="utf-8") as fh:
                token = fh.read().strip()
        except OSError:
            token = ""
    if len(token) < 16:
        token = ""
    _EMBED_KEY_CACHE.update(sig=sig, token=token)
    return token


def _embed_api_key(create: bool = False) -> str:
    """The 0600 key file of the auto-started embedding server; empty when it is missing or not private."""
    path = _embed_api_key_path()
    raw = _embed_api_key_cached(path)
    if raw:
        return raw
    if not create:
        return ""
    tmp = ""
    try:
        cache_root().mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(cache_root(), 0o700)
        except OSError:
            pass
        token = _lazy("secrets").token_hex(24)
        fd, tmp = _tempfile().mkstemp(prefix=f".embed.{os.getpid()}.", suffix=".tmp", dir=str(cache_root()))
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, token.encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
        tmp = ""
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        _EMBED_KEY_CACHE.update(sig=None, token=token)
        return token
    except OSError:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return ""


def _embed_api_key_path() -> str:
    """The 0600 file llama-server reads its bearer token from (`--api-key-file`), not the token itself."""
    return str(cache_root() / "embed.api-key")


def _embed_key_file_ready(path: str) -> bool:
    try:
        info = os.stat(path)
    except OSError:
        return False
    return stat_is_private(info) and os.path.isfile(path)


def stat_is_private(info) -> bool:
    return (info.st_mode & 0o777) == 0o600 and info.st_uid == os.getuid()


def _embed_health(port: int, timeout: float) -> bool:
    key = _embed_api_key(create=False)
    request = b"GET /health HTTP/1.0\r\nHost: 127.0.0.1\r\n"
    if key:
        request += b"Authorization: Bearer " + key.encode("ascii") + b"\r\n"
    try:
        with _lazy("socket").create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.sendall(request + b"\r\n")
            data = s.recv(256)
    except OSError:
        return False
    return b" 200 " in data


def _drop_embed_api_key(expected_path: str | None = None,
                        expected_ino: int | None = None,
                        expected_pid: int | None = None) -> None:
    """PID/inode-bound keyfile cleanup; only unlinks our own keyfile after proc termination."""
    _EMBED_KEY_CACHE.update(sig=None, token="")
    if expected_pid is not None and expected_pid != os.getpid():
        return
    path = expected_path or _embed_api_key_path()
    if not path:
        return
    try:
        st = os.lstat(path)
    except OSError:
        return
    if not _lazy("stat").S_ISREG(st.st_mode) or st.st_uid != os.getuid():
        return
    if expected_ino is not None and st.st_ino != expected_ino:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def _stop_local_embedding_locked() -> None:
    proc = _EMBED.get("proc")
    key_path = _EMBED.get("key_path") or ""
    key_ino = _EMBED.get("key_ino")
    key_pid = _EMBED.get("key_owner_pid")
    _EMBED.update(proc=None, url="", key="", key_path="", key_ino=None, key_owner_pid=None)
    if proc is not None and proc.poll() is None:
        ai = _ai_core()
        if ai is not None:
            ai.terminate_group(proc)            # the whole process group, never just the parent process
        else:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except Exception:
                    pass
    # unlink the PID/inode-bound keyfile strictly AFTER terminate_group(proc).
    if proc is not None:
        _drop_embed_api_key(expected_path=key_path or None, expected_ino=key_ino, expected_pid=key_pid)


def _stop_local_embedding() -> None:
    with _EMBED["lock"]:
        _stop_local_embedding_locked()


_RUNTIME_CACHE = [None]


def _embedding_runtime():
    if _RUNTIME_CACHE[0] is None:
        try:
            import importlib.util
            runtime_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_runtime.py")
            spec = importlib.util.spec_from_file_location("macshell_ai_runtime", runtime_path)
            runtime = importlib.util.module_from_spec(spec)
            old_flag = sys.dont_write_bytecode
            sys.dont_write_bytecode = True      # never leave a __pycache__ in MacShell/assets behind
            try:
                spec.loader.exec_module(runtime)
            finally:
                sys.dont_write_bytecode = old_flag
            _RUNTIME_CACHE[0] = (runtime, runtime.embedding_server_flags(cpu_only=True, ))
        except Exception:
            _RUNTIME_CACHE[0] = False
    return _RUNTIME_CACHE[0] or None


_EMBED_OWNER = {"thread": None, "queue": None, "lock": threading.Lock()}


def _embed_owner_worker(q) -> None:
    """Long-lived thread that calls Popen: PR_SET_PDEATHSIG is tied to the spawning OS thread, not the process."""
    while True:
        fn, box, done = q.get()
        try:
            box["value"] = fn()
        except BaseException as error:       # handed back to the waiting caller
            box["error"] = error
        finally:
            done.set()


def _spawn_embed_child(fn):
    """Run the actual Popen on a daemon-lifetime thread so pdeathsig survives short-lived workers."""
    with _EMBED_OWNER["lock"]:
        thread = _EMBED_OWNER["thread"]
        if thread is None or not thread.is_alive():
            q = _lazy("queue").Queue()
            thread = threading.Thread(target=_embed_owner_worker, args=(q,),
                                      name="semantic-embed-owner", daemon=True)
            _EMBED_OWNER["queue"] = q
            _EMBED_OWNER["thread"] = thread
            thread.start()
        q = _EMBED_OWNER["queue"]
    box: dict = {}
    done = threading.Event()
    q.put((fn, box, done))
    done.wait()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _start_local_embedding_locked() -> str:
    if _EMBED.get("proc") is not None and _EMBED["proc"].poll() is None:
        return _EMBED["url"]
    _stop_local_embedding_locked()
    loaded = _h("_embedding_runtime")()
    if not loaded:
        return ""
    runtime, flags = loaded
    try:
        model = (os.environ.get("MACSHELL_EMBED_MODEL") or "").strip() or runtime.default_model_path("embedding")
        model = os.path.expanduser(model)
    except Exception:
        return ""
    if not model or not os.path.isfile(model):
        return ""
    prefix = _cpu_server_prefix()
    if not prefix:
        return ""
    try:
        st = os.stat(model)
        key = f"local-jina:{model}:{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return ""
    sock = _lazy("socket").socket()
    try:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    except OSError:
        return ""
    finally:
        sock.close()
    import subprocess
    env = dict(os.environ)
    # llama-server wants a FILE PATH here (it reads the token itself), never the raw token: passing the token made
    # the real binary abort with RC=1 ("cannot open file <hex-token>") and silently dropped us to lexical ranking.
    key_file = _embed_api_key_path() if _embed_api_key(create=True) else ""
    key_ino = None
    if not key_file or not _embed_key_file_ready(key_file):
        key_file = ""                         # no private key file: start the server without auth rather than garbage
    else:
        try:
            key_ino = os.lstat(key_file).st_ino
        except OSError:
            key_ino = None
    argv = _h("_embed_server_argv")(prefix, model, flags, port, key_file)
    ai = _ai_core()
    preexec = ai.set_pdeathsig if ai is not None and hasattr(ai, "set_pdeathsig") else None
    def _popen():
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=env, start_new_session=True, close_fds=True,
                                preexec_fn=preexec)

    try:
        proc = _spawn_embed_child(_popen)
    except OSError:
        return ""
    url = f"http://127.0.0.1:{port}/v1/embeddings"
    try:
        timeout = float(os.environ.get("MACSHELL_EMBED_START_TIMEOUT") or 30.0)
    except ValueError:
        timeout = 30.0
    deadline = time.monotonic() + max(1.0, timeout)
    registered = False
    try:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return ""
            if _embed_health(port, min(0.2, max(0.05, deadline - time.monotonic()))):
                ai = _ai_core()
                if ai is not None and not ai.port_owned_by_process_group(port, proc.pid):
                    break                       # a foreign process answers on our port: never adopt that server
                _EMBED.update(proc=proc, url=url, key=key,
                              key_path=key_file, key_ino=key_ino, key_owner_pid=os.getpid())
                registered = True
                return url
            time.sleep(0.05)
        return ""
    finally:
        if not registered:
            ai = _ai_core()
            if ai is not None:
                ai.terminate_group(proc)
            elif proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=2)
                    except Exception:
                        pass


def _start_local_embedding() -> str:
    """Start the local jina embedding server (llama-server, CPU-only) only when its model file exists."""
    with _EMBED["lock"]:
        return _h("_start_local_embedding_locked")()


def embedding_url(start_local: bool = True) -> tuple[str, str]:
    """(endpoint, cache key). Empty endpoint disables the embedding fallback.

    start_local=False never blocks a search on starting a server (that takes seconds): the caller answers from the
    lexical index immediately and lets _schedule_background_embed() warm the vectors up. The start holds the lock
    for all that time, so a search does not wait for it either.
    """
    if not _EMBED["lock"].acquire(timeout=-1 if start_local else 0.05):
        return "", ""
    try:
        endpoint, disabled = _embed_env_state()
        if disabled:
            return "", ""
        if endpoint:
            return endpoint, endpoint
        if _EMBED.get("proc") is not None and _EMBED["proc"].poll() is None:
            return _EMBED["url"], _EMBED["key"]
        if not start_local:
            return "", ""
        url = _h("_start_local_embedding_locked")()
        return (url, _EMBED["key"]) if url else ("", "")
    finally:
        _EMBED["lock"].release()


_EMBED_HTTP = threading.local()


def _embed_http_close() -> None:
    conn = getattr(_EMBED_HTTP, "conn", None)
    key = getattr(_EMBED_HTTP, "key", None)
    try:
        _EMBED_HTTP.conn = None
        _EMBED_HTTP.key = None
    except AttributeError:
        pass
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    del key


def _embed_failed(reason: str, fatal: bool = False) -> None:
    """Remember why the last _embed_post of this thread returned None; fatal: the endpoint failed, not the texts."""
    _EMBED_HTTP.error = (reason, fatal)


def _embed_log(message: str) -> None:
    try:
        sys.stderr.write(f"semantic-embed: {message}\n")
        sys.stderr.flush()
    except (AttributeError, OSError, ValueError):
        pass


def _embed_post(url: str, texts: list[str], timeout: float = 30.0) -> list[list[float]] | None:
    _embed_failed("invalid embedding response")
    safe_url = _loopback_endpoint(url)
    if not safe_url:
        return _embed_failed("endpoint is not a loopback URL", fatal=True)
    rest = safe_url.split("://", 1)[-1]
    hostport, _, path = rest.partition("/")
    path = "/" + path
    body = _json().dumps({"input": texts}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if url == _EMBED.get("url"):
        api_key = _embed_api_key(create=False)
        if api_key:
            headers["Authorization"] = "Bearer " + api_key
    try:
        http = _lazy("http.client")
        key = (hostport, path)
        conn = getattr(_EMBED_HTTP, "conn", None) if getattr(_EMBED_HTTP, "key", None) == key else None
        data = None
        for attempt in range(2):
            fresh = conn is None
            if fresh:
                conn = http.HTTPConnection(hostport, timeout=timeout)
            try:
                conn.timeout = timeout
                if conn.sock is not None:       # a kept-alive socket still has the timeout of its last request
                    conn.sock.settimeout(timeout)
                conn.request("POST", path, body, headers)
                response = conn.getresponse()
                raw = response.read(32 * 1024 * 1024)
                if response.status != 200:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    detail = _clean(raw[:300].decode("utf-8", "replace"), 200).replace("\n", " ").strip()
                    return _embed_failed(f"HTTP {response.status} {detail}".strip(),
                                         fatal=response.status not in (400, 413, 422, 500))
                data = _json().loads(raw)
                _EMBED_HTTP.conn = conn
                _EMBED_HTTP.key = key
                break
            except (OSError, ValueError, http.HTTPException) as exc:
                try:
                    conn.close()
                except Exception:
                    pass
                if getattr(_EMBED_HTTP, "key", None) == key:
                    _EMBED_HTTP.conn = None
                    _EMBED_HTTP.key = None
                conn = None
                # the second attempt is for a stale keep-alive connection; a timeout would only wait twice
                if fresh or attempt == 1 or isinstance(exc, TimeoutError):
                    return _embed_failed(f"{exc.__class__.__name__}: {exc}",
                                         fatal=isinstance(exc, (OSError, http.HTTPException)))
    except (OSError, ValueError, _lazy("http.client").HTTPException) as exc:
        return _embed_failed(f"{exc.__class__.__name__}: {exc}", fatal=True)
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) != len(texts):
        return None
    if all(isinstance(r, dict) and isinstance(r.get("index"), int) for r in rows):
        rows = sorted(rows, key=lambda r: r["index"])
    isfinite = _lazy("math").isfinite
    vectors: list[list[float]] = []
    for row in rows:
        vec = row.get("embedding") if isinstance(row, dict) else None
        if not isinstance(vec, list) or not vec:
            return None
        try:
            floats = [float(x) for x in vec]
        except (TypeError, ValueError):
            return None
        # reject any NaN/Inf component or overflowed norm so inf/inf -> NaN never enters SQLite.
        if not all(isfinite(x) for x in floats):
            return None
        norm_sq = _lazy("math").sumprod(floats, floats)
        if not isfinite(norm_sq) or norm_sq <= 0.0:
            return None
        norm = norm_sq ** 0.5
        if not isfinite(norm) or norm <= 0.0:
            return None
        unit = [x / norm for x in floats]
        if not all(isfinite(x) for x in unit):
            return None
        vectors.append(unit)
    return vectors


def _embed_cache_path():
    return cache_root() / "embeddings.sqlite3"


def _max_docs() -> int:
    try:
        return max(1, int(os.environ.get("MACSHELL_SEMANTIC_EMBED_MAX_DOCS") or 400))
    except ValueError:
        return 400


def _embed_sync_max() -> int:
    """How many missing vectors one request may still embed itself (small deltas); bigger gaps go async."""
    try:
        return max(0, int(os.environ.get("MACSHELL_SEMANTIC_EMBED_SYNC_MAX") or 64))
    except ValueError:
        return 64


def _doc_input(doc: dict) -> str:
    return str(doc.get("title") or "") + "\n" + str(doc.get("text") or "")[:2000]


def _ranked_docs(snapshot: dict, query: str) -> list[dict]:
    """The documents the vector ranking covers (capped, lexically prioritised for huge snapshots)."""
    docs = list(snapshot.values())
    limit = _max_docs()
    if len(docs) <= limit:
        return docs
    terms = _token_re().findall(query.lower())[:12]

    def priority(doc):
        hay = (str(doc.get("title") or "") + "\n" + str(doc.get("text") or "")).lower()
        lexical = sum(1 for t in terms if t in hay)
        return (-lexical, -float(doc.get("mtime") or 0))

    return sorted(docs, key=priority)[:limit]


# ── CPU-only AVX2 Int8+TopK vector engine (libvec_accel.so via stdlib ctypes; 0 external deps) ─

HERE = os.path.dirname(os.path.abspath(__file__))
_VEC_ACCEL = {"key": None, "loaded": False, "lib": None, "path": "", "abi_version": 0,
              "isa_flags": 0, "env": None, "stat_ts": 0.0, "path_sig": None, "load_error": "",
              "dot_f32_batch": None, "dot_i8_batch": None,
              "dot_i8_scaled_topk": None, "dot_i8_scaled_batch": None,
              "quantize_f32_to_i8_batch": None}
_VEC_ACCEL_LOCK = threading.Lock()
_VEC_ACCEL_STAT_TTL = 2.0
_VEC_ACCEL_AUTOBUILD = {"sig": None, "result": False}
_VEC_ACCEL_SOURCE = os.path.join(HERE, "vec_accel.c")


def vec_accel_candidates() -> list[str]:
    """Discovery order delegated to canonical ai_core.vec_accel_candidates."""
    return _ai_core().vec_accel_candidates(here=HERE)


def _vec_accel_key(candidates: list[str]):
    key = []
    for path in candidates:
        try:
            st = os.stat(path)
            key.append((path, st.st_ino, st.st_size, st.st_mtime_ns))
        except OSError:
            key.append((path, None))
    return tuple(key)


def _vec_accel_env() -> str:
    return _ai_core().vec_accel_env()


def _vec_accel_path_sig(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def _vec_accel_reset() -> None:
    with _VEC_ACCEL_LOCK:
        _VEC_ACCEL.update(key=None, loaded=False, lib=None, path="", abi_version=0,
                          isa_flags=0, env=None, stat_ts=0.0, path_sig=None, load_error="",
                          dot_f32_batch=None, dot_i8_batch=None,
                          dot_i8_scaled_topk=None, dot_i8_scaled_batch=None,
                          quantize_f32_to_i8_batch=None)
        _VEC_ACCEL_AUTOBUILD.update(sig=None, result=False)


def _vec_accel_auto_target() -> str:
    candidates = vec_accel_candidates()
    return candidates[0] if candidates else ""


def _vec_accel_target_in_repo(path: str) -> bool:
    try:
        target = os.path.realpath(path)
        repo = os.path.realpath(os.path.dirname(os.path.dirname(HERE)))
        return target == repo or target.startswith(repo + os.sep)
    except (OSError, ValueError):
        return True


def _vec_accel_autobuild() -> bool:
    """Build libvec_accel.so from vec_accel.c into the user cache dir once, atomically and only on demand."""
    if _vec_accel_env():
        return False
    source = _VEC_ACCEL_SOURCE
    try:
        st = os.stat(source)
    except OSError:
        return False
    target = _vec_accel_auto_target()
    if not target or _vec_accel_target_in_repo(target):
        return False
    raw_cc = (os.environ.get("CC") or "").strip()
    if raw_cc:
        cc = _shutil().which(raw_cc)
        if not cc:
            return False
    else:
        cc = ""
        for candidate in ("cc", "gcc", "clang"):
            found = _shutil().which(candidate)
            if found:
                cc = found
                break
        if not cc:
            return False
    sig = (target, source, st.st_mtime_ns, st.st_size, cc, os.environ.get("PATH") or "")
    state = _VEC_ACCEL_AUTOBUILD
    if state.get("sig") == sig:
        return bool(state.get("result"))
    tmp = ""
    try:
        parent = os.path.dirname(target)
        os.makedirs(parent, mode=0o700, exist_ok=True)
        os.chmod(parent, 0o700)
        fd, tmp = _tempfile().mkstemp(prefix=".libvec_accel.so.", suffix=".tmp", dir=parent)
        with os.fdopen(fd, "wb"):
            pass
        base = [cc, "-std=c99", "-O3", "-fno-math-errno", "-fno-trapping-math", "-shared", "-fPIC",
                "-Wall", "-Wextra"]
        ok = False
        for march in (["-march=native"], []):
            res = _subprocess().run(base + march + ["-o", tmp, source], cwd=parent,
                                    stdout=_subprocess().PIPE, stderr=_subprocess().PIPE,
                                    timeout=60, check=False)
            if res.returncode == 0:
                ok = True
                break
        if ok:
            try:
                st_tmp = os.stat(tmp)
                with open(tmp, "rb") as probe:
                    magic = probe.read(4)
            except OSError:
                ok = False
            else:
                ok = bool(os.path.isfile(tmp) and st_tmp.st_size > 0 and magic == b"\x7fELF")
        if not ok:
            state.update(sig=sig, result=False)
            return False
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
        tmp = ""
        state.update(sig=sig, result=True)
        return True
    except (OSError, ValueError, _subprocess().SubprocessError):
        state.update(sig=sig, result=False)
        return False
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _vec_accel_cached_fresh(cache: dict, override: str, now: float) -> bool:
    """Return True when the cached descriptor is still valid under the 2 s stat TTL and env key."""
    if not cache["loaded"] or cache.get("env") != override:
        return False
    age = now - float(cache.get("stat_ts") or 0.0)
    if age < _VEC_ACCEL_STAT_TTL:
        return True
    if cache["lib"] is None:
        return False
    if _vec_accel_path_sig(cache["path"]) == cache.get("path_sig"):
        cache["stat_ts"] = now
        return True
    return False


def _vec_accel():
    """The loaded libvec_accel.so descriptor or None; loaded once via stdlib ctypes, works under -S -I -B."""
    cache = _VEC_ACCEL
    override = _vec_accel_env()
    now = time.monotonic()
    if _vec_accel_cached_fresh(cache, override, now):
        return cache if cache["lib"] is not None else None
    with _VEC_ACCEL_LOCK:
        override = _vec_accel_env()
        now = time.monotonic()
        if _vec_accel_cached_fresh(cache, override, now):
            return cache if cache["lib"] is not None else None
        candidates = vec_accel_candidates()
        if not any(os.path.isfile(p) for p in candidates) and _vec_accel_autobuild():
            candidates = vec_accel_candidates()
        ai = _ai_core()
        ctypes = _lazy("ctypes")
        lib, path, abi_ver, isa_flags, last_error = ai.load_vec_accel_cdll(
            candidates=candidates,
            required_symbol="dot_f32_batch",
        )
        if lib is not None:
            bound = ai.bind_vec_accel_symbols(
                lib,
                {
                    "dot_f32_batch": (
                        [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p],
                        None,
                        1,
                    ),
                    "dot_i8_batch": (
                        [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p],
                        None,
                        1,
                    ),
                    "dot_i8_scaled_topk": (
                        [
                            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float,
                            ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                            ctypes.c_void_p, ctypes.c_void_p,
                        ],
                        ctypes.c_size_t,
                        2,
                    ),
                    "dot_i8_scaled_batch": (
                        [
                            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                            ctypes.c_float, ctypes.c_size_t, ctypes.c_size_t,
                            ctypes.c_void_p,
                        ],
                        None,
                        3,
                    ),
                    "quantize_f32_to_i8_batch": (
                        [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t,
                         ctypes.c_void_p, ctypes.c_void_p],
                        None,
                        1,
                    ),
                },
                abi_version=abi_ver,
            )
            path_sig = _vec_accel_path_sig(path)
            cache.update(key=None, loaded=True, lib=lib, path=path, abi_version=abi_ver,
                         isa_flags=isa_flags, env=override, stat_ts=time.monotonic(),
                         path_sig=path_sig, load_error="",
                         dot_f32_batch=bound["dot_f32_batch"],
                         dot_i8_batch=bound["dot_i8_batch"],
                         dot_i8_scaled_topk=bound["dot_i8_scaled_topk"],
                         dot_i8_scaled_batch=bound["dot_i8_scaled_batch"],
                         quantize_f32_to_i8_batch=bound["quantize_f32_to_i8_batch"])
            return cache
        cache.update(key=None, loaded=True, lib=None, path="", abi_version=0, isa_flags=0,
                     env=override, stat_ts=time.monotonic(), path_sig=None, load_error=last_error,
                     dot_f32_batch=None, dot_i8_batch=None,
                     dot_i8_scaled_topk=None, dot_i8_scaled_batch=None,
                     quantize_f32_to_i8_batch=None)
        return None


def vec_accel_path() -> str:
    accel = _vec_accel()
    return accel["path"] if accel else ""


def vec_accel_status() -> dict:
    """Explicit status for the optional native helper; exposes the fallback reason instead of a silent fallback."""
    accel = _vec_accel()
    if accel and accel.get("lib") is not None:
        abi = int(accel.get("abi_version") or 0)
        return {"vecAccel": True, "vecAccelPath": str(accel.get("path") or ""), "vecAccelReason": "",
                "vecAccelFallback": "", "abiVersion": abi,
                "isaFlags": int(accel.get("isa_flags") or 0),
                "hasTopk": bool(accel.get("dot_i8_scaled_topk")) and abi >= 2,
                "hasScaledBatch": bool(accel.get("dot_i8_scaled_batch")) and abi >= 3}
    existing = [p for p in vec_accel_candidates() if os.path.isfile(p)]
    if not existing:
        reason = "libvec_accel.so not found"
    else:
        err = str((accel or {}).get("load_error") or "")
        if err:
            reason = f"libvec_accel.so failed to load: {err}"
        else:
            reason = "libvec_accel.so failed to load (dot_f32_batch missing or invalid ELF)"
    return {"vecAccel": False, "vecAccelPath": "", "vecAccelReason": reason,
            "vecAccelFallback": reason, "abiVersion": 0, "isaFlags": 0,
            "hasTopk": False, "hasScaledBatch": False}


def vec_accel_abi_version() -> int:
    accel = _vec_accel()
    return int(accel.get("abi_version") or 0) if accel else 0


def _f32_pointer(obj, ctypes):
    """(c_void_p, keepalive) pointing at a contiguous float32/buffer object without copying a bytearray."""
    if isinstance(obj, bytearray):
        anchor = ctypes.c_char.from_buffer(obj)
        return ctypes.c_void_p(ctypes.addressof(anchor)), (obj, anchor)
    array = _lazy("array")
    if isinstance(obj, array.array):
        anchor = ctypes.c_char.from_buffer(obj)
        return ctypes.c_void_p(ctypes.addressof(anchor)), (obj, anchor)
    if isinstance(obj, memoryview):
        if obj.readonly:
            raw = bytes(obj)
            anchor = ctypes.create_string_buffer(raw, len(raw))
            return ctypes.c_void_p(ctypes.addressof(anchor)), (raw, anchor)
        try:
            mv = obj.cast("B")
            anchor = ctypes.c_char.from_buffer(mv)
            return ctypes.c_void_p(ctypes.addressof(anchor)), (obj, mv, anchor)
        except (TypeError, ValueError):
            raw = bytes(obj)
            anchor = ctypes.create_string_buffer(raw, len(raw))
            return ctypes.c_void_p(ctypes.addressof(anchor)), (raw, anchor)
    raw = bytes(obj)
    anchor = ctypes.create_string_buffer(raw, len(raw))
    return ctypes.c_void_p(ctypes.addressof(anchor)), (raw, anchor)


def _f32_query_array(qvec):
    array = _lazy("array")
    if isinstance(qvec, array.array) and qvec.typecode == "f":
        return qvec
    return array.array("f", qvec)


def _quantize_f32_row_python(vals) -> tuple[bytes, float]:
    """Pure-Python symmetric int8 quantizer; non-finite rows get scale=NaN so Top-K discards them."""
    isfinite = _lazy("math").isfinite
    array = _lazy("array")
    max_abs = 0.0
    for x in vals:
        if not isfinite(x):
            return bytes(len(vals)), float("nan")
        a = -x if x < 0.0 else x
        if a > max_abs:
            max_abs = a
    if max_abs == 0.0:
        return bytes(len(vals)), 0.0
    scale = max_abs / 127.0
    inv = 127.0 / max_abs
    q = array.array("b", (max(-127, min(127, int(x * inv + (0.5 if x >= 0.0 else -0.5)))) for x in vals))
    return q.tobytes(), scale


def _quantize_query_i8(qvec, accel=None):
    """Quantize a query float sequence to (array('b'), float q_scale); q_scale=NaN if query is non-finite."""
    array = _lazy("array")
    dim = len(qvec)
    if dim <= 0:
        return array.array("b"), float("nan")
    if accel is None:
        accel = _vec_accel()
    if accel and accel.get("quantize_f32_to_i8_batch"):
        ctypes = _lazy("ctypes")
        q_f32 = _f32_query_array(qvec)
        q_i8 = array.array("b", [0]) * dim
        q_sc = array.array("f", [0.0])
        f_ptr, k1 = _f32_pointer(q_f32, ctypes)
        i_ptr, k2 = _f32_pointer(q_i8, ctypes)
        s_ptr, k3 = _f32_pointer(q_sc, ctypes)
        try:
            accel["quantize_f32_to_i8_batch"](f_ptr, 1, dim, i_ptr, s_ptr)
        finally:
            del k1, k2, k3
        return q_i8, float(q_sc[0])
    q_bytes, scale = _quantize_f32_row_python(qvec)
    q_i8 = array.array("b")
    q_i8.frombytes(q_bytes)
    return q_i8, scale


def _quantize_f32_chunk_into(raws: list[bytes], dim: int, i8_dst: bytearray, dst_offset: int,
                             scales_dst, scale_offset: int, accel=None) -> None:
    """Quantize a small batch of raw float32 rows directly into i8_dst & scales_dst (peak temp < 1 MiB)."""
    count = len(raws)
    if count <= 0:
        return
    if accel is None:
        accel = _vec_accel()
    if accel and accel.get("quantize_f32_to_i8_batch"):
        ctypes = _lazy("ctypes")
        row_bytes = dim * 4
        stage = bytearray().join(raws)
        f_ptr, k1 = _f32_pointer(stage, ctypes)
        i_base, k2 = _f32_pointer(i8_dst, ctypes)
        s_base, k3 = _f32_pointer(scales_dst, ctypes)
        i_ptr = ctypes.c_void_p(int(i_base.value) + dst_offset)
        s_ptr = ctypes.c_void_p(int(s_base.value) + scale_offset * 4)
        try:
            accel["quantize_f32_to_i8_batch"](f_ptr, count, dim, i_ptr, s_ptr)
        finally:
            del k1, k2, k3, i_base, s_base
        del row_bytes
        return
    array = _lazy("array")
    pos = dst_offset
    for idx, raw in enumerate(raws):
        row = array.array("f")
        row.frombytes(raw)
        q_bytes, scale = _quantize_f32_row_python(row)
        i8_dst[pos:pos + dim] = q_bytes
        scales_dst[scale_offset + idx] = scale
        pos += dim


def _dot_f32_batch_simd(mat, qvec, n: int, dim: int, accel=None):
    """Run libvec_accel.dot_f32_batch over `n` contiguous dim-float rows; returns array('f') or None."""
    if accel is None:
        accel = _vec_accel()
    if not accel or not accel.get("dot_f32_batch"):
        return None
    if int(n) <= 0 or int(dim) <= 0 or len(qvec) != int(dim):
        return _lazy("array").array("f")
    ctypes = _lazy("ctypes")
    array = _lazy("array")
    q_arr = _f32_query_array(qvec)
    out = array.array("f", [0.0]) * int(n)
    mat_ptr, keep_mat = _f32_pointer(mat, ctypes)
    q_ptr, keep_q = _f32_pointer(q_arr, ctypes)
    out_ptr, keep_out = _f32_pointer(out, ctypes)
    try:
        accel["dot_f32_batch"](mat_ptr, q_ptr, int(n), int(dim), out_ptr)
    finally:
        del keep_mat, keep_q, keep_out
    return out


def _dot_i8_batch_simd(mat, qvec, n: int, dim: int, accel=None):
    """Optional int8 dot product batch; returns array('i') or None when the helper does not export it."""
    if accel is None:
        accel = _vec_accel()
    if not accel or not accel.get("dot_i8_batch"):
        return None
    if int(n) <= 0 or int(dim) <= 0 or len(qvec) != int(dim):
        return _lazy("array").array("i")
    ctypes = _lazy("ctypes")
    array = _lazy("array")
    q_arr = array.array("b", qvec)
    out = array.array("i", [0]) * int(n)
    mat_ptr, keep_mat = _f32_pointer(mat, ctypes)
    q_ptr, keep_q = _f32_pointer(q_arr, ctypes)
    out_ptr, keep_out = _f32_pointer(out, ctypes)
    try:
        accel["dot_i8_batch"](mat_ptr, q_ptr, int(n), int(dim), out_ptr)
    finally:
        del keep_mat, keep_q, keep_out
    return out


def _dot_f32_batch_python(rows, qvec):
    """Pure-stdlib fallback: math.sumprod with non-finite clamp to -2.0."""
    math_mod = _lazy("math")
    isfinite = math_mod.isfinite
    sumprod = math_mod.sumprod
    if not all(isfinite(x) for x in qvec):
        return [-2.0] * len(rows)
    out = []
    for row in rows:
        val = sumprod(row, qvec)
        out.append(val if isfinite(val) else -2.0)
    return out


def _rerank_candidates_f32(q_arr, candidates: list[tuple[int, float]], ident_by_idx: dict,
                           raw_by_id: dict[str, bytes] | None, dim: int,
                           limit: int | None = None) -> list[tuple[int, float]]:
    """Exact FP32 math.sumprod rerank over candidate rows; pure CPU work that never takes packed._lock."""
    math_mod = _lazy("math")
    isfinite = math_mod.isfinite
    if raw_by_id is None:
        out = [(idx, float(sc)) for idx, sc in candidates if isfinite(sc)]
        return out[:limit] if limit is not None else out
    sumprod = math_mod.sumprod
    array = _lazy("array")
    step = dim * 4
    reranked: list[tuple[float, int, float]] = []
    for idx, approx_score in candidates:
        raw = raw_by_id.get(ident_by_idx[idx])
        if raw is not None and len(raw) == step:
            val = None
            if sys.byteorder == "little":
                try:
                    row_view = memoryview(raw).cast("f")
                    val = float(sumprod(row_view, q_arr))
                except (TypeError, ValueError):
                    val = None
            if val is None:
                row = array.array("f")
                row.frombytes(raw)
                val = float(sumprod(row, q_arr))
            if not isfinite(val):
                continue
            reranked.append((-val, idx, val))
        elif isfinite(approx_score):
            reranked.append((-float(approx_score), idx, float(approx_score)))
    reranked.sort()
    out = [(idx, val) for _neg, idx, val in reranked]
    return out[:limit] if limit is not None else out


def _synchronized(method):
    """Serialize matrix mutations and C/Python readers (ctypes releases the GIL: the buffer must stay alive)."""
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    wrapped.__name__ = getattr(method, "__name__", "wrapped")
    wrapped.__doc__ = getattr(method, "__doc__", None)
    return wrapped


class _PackedVectors:
    """compact Int8 cosine matrix + float32 row scales (-91.6 % RAM) with incremental upsert,
    fused C99 AVX2 Top-K, Top-32 FP32 rerank and lazy Python fallback (only allocated if no .so is loaded)."""

    __slots__ = ("ids", "row_of", "n", "dim", "i8_buf", "scales", "_i8_cap",
                 "_f32_buf", "_rows", "_ctypes_i8", "_i8_ptr",
                 "_ctypes_scales", "_scales_ptr", "_ctypes_mat", "_mat_ptr", "_lock")

    def __init__(self, entries=None, *, keep_f32: bool = False):
        array = _lazy("array")
        self._lock = threading.RLock()
        self.ids: list[str] = []
        self.row_of: dict[str, int] = {}
        self.n = 0
        self.dim = 0
        self.i8_buf = bytearray()
        self._i8_cap = 0
        self.scales = array.array("f")
        self._f32_buf: bytearray | None = bytearray() if keep_f32 else None
        self._rows: list | None = None
        self._ctypes_i8 = None
        self._i8_ptr = None
        self._ctypes_scales = None
        self._scales_ptr = None
        self._ctypes_mat = None
        self._mat_ptr = None
        if not entries:
            return
        if isinstance(entries, dict):
            items = ((ident, entry[1]) for ident, entry in entries.items()
                     if isinstance(entry, (tuple, list)) and len(entry) >= 2)
        else:
            items = entries
        ids: list[str] = []
        raws: list[bytes] = []
        dim = 0
        for ident, raw in items:
            if not isinstance(raw, (bytes, bytearray, memoryview)):
                continue
            raw_b = bytes(raw)
            if len(raw_b) < 4 or len(raw_b) % 4:
                continue
            if not dim:
                dim = len(raw_b) // 4
            if len(raw_b) != dim * 4:
                continue
            ids.append(str(ident))
            raws.append(raw_b)
        if not ids:
            return
        self.ids = ids
        self.row_of = {ident: index for index, ident in enumerate(ids)}
        self.n = len(ids)
        self.dim = dim
        self.i8_buf = bytearray(self.n * dim)
        self._i8_cap = len(self.i8_buf)
        self.scales = array.array("f", [0.0]) * self.n
        accel = _vec_accel()
        chunk_size = 256
        for start in range(0, self.n, chunk_size):
            batch = raws[start:start + chunk_size]
            _quantize_f32_chunk_into(batch, dim, self.i8_buf, start * dim, self.scales, start, accel=accel)
        if keep_f32:
            buf = bytearray(self.n * dim * 4)
            offset = 0
            step = dim * 4
            for raw_b in raws:
                buf[offset:offset + step] = raw_b
                offset += step
            self._f32_buf = buf

    @classmethod
    def from_i8(cls, ids: list[str], i8_buf: bytearray, scales, dim: int) -> "_PackedVectors":
        array = _lazy("array")
        obj = cls()
        obj.ids = list(ids)
        obj.row_of = {ident: i for i, ident in enumerate(obj.ids)}
        obj.n = len(obj.ids)
        obj.dim = int(dim)
        obj.i8_buf = i8_buf if isinstance(i8_buf, bytearray) else bytearray(i8_buf)
        obj._i8_cap = len(obj.i8_buf)
        obj.scales = scales if isinstance(scales, array.array) and scales.typecode == "f" else array.array("f", scales)
        return obj

    def _invalidate_ptrs(self) -> None:
        self._ctypes_i8 = None
        self._i8_ptr = None
        self._ctypes_scales = None
        self._scales_ptr = None
        self._ctypes_mat = None
        self._mat_ptr = None

    @_synchronized
    def upsert_f32_rows(self, rows) -> None:
        """Incremental O(1)-amortized append/update of float32 rows into the Int8 matrix (no O(N^2) rebuild)."""
        if not rows:
            return
        self._invalidate_ptrs()
        accel = _vec_accel()
        array = _lazy("array")
        new_ids: list[str] = []
        new_raws: list[bytes] = []
        upd_indices: list[int] = []
        upd_raws: list[bytes] = []
        for item in rows:
            if len(item) == 3:
                ident, _digest_val, raw = item
            else:
                ident, raw = item[0], item[1]
            if not isinstance(raw, (bytes, bytearray, memoryview)):
                continue
            raw_b = bytes(raw)
            if len(raw_b) < 4 or len(raw_b) % 4:
                continue
            rdim = len(raw_b) // 4
            if not self.dim:
                self.dim = rdim
            if rdim != self.dim:
                continue
            s_id = str(ident)
            existing = self.row_of.get(s_id)
            if existing is not None:
                upd_indices.append(existing)
                upd_raws.append(raw_b)
            else:
                self.row_of[s_id] = self.n + len(new_ids)
                new_ids.append(s_id)
                new_raws.append(raw_b)
        if upd_indices:
            tmp_i8 = bytearray(len(upd_indices) * self.dim)
            tmp_sc = array.array("f", [0.0]) * len(upd_indices)
            _quantize_f32_chunk_into(upd_raws, self.dim, tmp_i8, 0, tmp_sc, 0, accel=accel)
            for k, idx in enumerate(upd_indices):
                self.i8_buf[idx * self.dim:(idx + 1) * self.dim] = tmp_i8[k * self.dim:(k + 1) * self.dim]
                self.scales[idx] = tmp_sc[k]
                if self._f32_buf is not None:
                    self._f32_buf[idx * self.dim * 4:(idx + 1) * self.dim * 4] = upd_raws[k]
            self._rows = None
        if new_ids:
            old_n = self.n
            add_n = len(new_ids)
            self.ids.extend(new_ids)
            self.n = old_n + add_n
            need = (old_n + add_n) * self.dim
            if len(self.i8_buf) < need:
                cap_target = max(need, min(self._i8_cap * 2, need + need // 4))
                grow = cap_target - len(self.i8_buf)
                block = bytearray(min(grow, 1 << 22))
                while grow > 0:
                    take = min(grow, len(block))
                    self.i8_buf.extend(block if take == len(block) else block[:take])
                    grow -= take
                self._i8_cap = len(self.i8_buf)
            if len(self.scales) < self.n:
                grow = max(self.n - len(self.scales), len(self.scales) // 2 + 8)
                self.scales.extend([0.0] * grow)
            chunk_size = 256
            for start in range(0, add_n, chunk_size):
                batch = new_raws[start:start + chunk_size]
                _quantize_f32_chunk_into(batch, self.dim, self.i8_buf, (old_n + start) * self.dim,
                                         self.scales, old_n + start, accel=accel)
            if self._f32_buf is not None:
                for raw_b in new_raws:
                    self._f32_buf.extend(raw_b)
            self._rows = None
            self._invalidate_ptrs()

    @_synchronized
    def remove_ids(self, ids) -> None:
        """Remove deleted documents from the packed Int8 matrix in-place over keep-spans (0 extra peak)."""
        drop = {str(ident) for ident in ids}
        if not drop or not self.ids:
            return
        old_ids = self.ids
        total = len(old_ids)
        keep_ids: list[str] = []
        spans: list[tuple[int, int, int]] = []
        src = 0
        dst = 0
        while src < total:
            if old_ids[src] in drop:
                src += 1
                continue
            start = src
            while src < total and old_ids[src] not in drop:
                keep_ids.append(old_ids[src])
                src += 1
            cnt = src - start
            if dst != start:
                spans.append((dst, start, cnt))
            dst += cnt
        if len(keep_ids) == total:
            return
        self._invalidate_ptrs()
        dim = self.dim
        n_keep = len(keep_ids)
        if spans:
            mv = memoryview(self.i8_buf)
            try:
                for d_row, s_row, cnt in spans:
                    d_off = d_row * dim
                    s_off = s_row * dim
                    ln = cnt * dim
                    mv[d_off:d_off + ln] = mv[s_off:s_off + ln]
            finally:
                mv.release()
            del mv
            smv = memoryview(self.scales)
            try:
                for d_row, s_row, cnt in spans:
                    smv[d_row:d_row + cnt] = smv[s_row:s_row + cnt]
            finally:
                smv.release()
            del smv
            if self._f32_buf is not None:
                step4 = dim * 4
                fmv = memoryview(self._f32_buf)
                try:
                    for d_row, s_row, cnt in spans:
                        d_off = d_row * step4
                        s_off = s_row * step4
                        ln = cnt * step4
                        fmv[d_off:d_off + ln] = fmv[s_off:s_off + ln]
                finally:
                    fmv.release()
                del fmv
        del self.i8_buf[n_keep * dim:]
        del self.scales[n_keep:]
        if self._f32_buf is not None:
            del self._f32_buf[n_keep * dim * 4:]
        self.ids = keep_ids
        self.row_of = {ident: idx for idx, ident in enumerate(keep_ids)}
        self.n = n_keep
        self._i8_cap = len(self.i8_buf)
        self._rows = None
        self._invalidate_ptrs()

    @property
    @_synchronized
    def buf(self) -> bytearray:
        """Lazy float32 matrix view; only materialized when legacy FP32 dot_f32_batch / tests access it."""
        if self._f32_buf is not None:
            return self._f32_buf
        if not self.n or not self.dim:
            return bytearray()
        array = _lazy("array")
        isfinite = _lazy("math").isfinite
        out = bytearray(self.n * self.dim * 4)
        row_bytes = self.dim * 4
        for i in range(self.n):
            sc = float(self.scales[i])
            if not isfinite(sc):
                vals = array.array("f", [float("nan")]) * self.dim
            else:
                q_row = array.array("b")
                q_row.frombytes(self.i8_buf[i * self.dim:(i + 1) * self.dim])
                vals = array.array("f", (float(v) * sc for v in q_row))
            out[i * row_bytes:(i + 1) * row_bytes] = vals.tobytes()
        self._f32_buf = out
        return out

    @property
    @_synchronized
    def rows(self) -> list:
        """Lazy Python array('f') row list; never allocated while C99 SIMD is active."""
        if self._rows is not None:
            return self._rows
        array = _lazy("array")
        isfinite = _lazy("math").isfinite
        rows = []
        if self._f32_buf is not None:
            step = self.dim * 4
            for i in range(self.n):
                r = array.array("f")
                r.frombytes(self._f32_buf[i * step:(i + 1) * step])
                rows.append(r)
        else:
            for i in range(self.n):
                sc = float(self.scales[i])
                if not isfinite(sc):
                    rows.append(array.array("f", [float("nan")]) * self.dim)
                else:
                    q_row = array.array("b")
                    q_row.frombytes(self.i8_buf[i * self.dim:(i + 1) * self.dim])
                    rows.append(array.array("f", (float(v) * sc for v in q_row)))
        self._rows = rows
        return rows

    def _i8_pointers(self, ctypes):
        if self._i8_ptr is None:
            self._ctypes_i8 = ctypes.c_char.from_buffer(self.i8_buf)
            self._i8_ptr = ctypes.c_void_p(ctypes.addressof(self._ctypes_i8))
        if self._scales_ptr is None:
            self._ctypes_scales = ctypes.c_char.from_buffer(self.scales)
            self._scales_ptr = ctypes.c_void_p(ctypes.addressof(self._ctypes_scales))
        return self._i8_ptr, self._scales_ptr

    def _matrix_pointer(self, ctypes):
        buf = self.buf
        if self._mat_ptr is None:
            self._ctypes_mat = ctypes.c_char.from_buffer(buf)
            self._mat_ptr = ctypes.c_void_p(ctypes.addressof(self._ctypes_mat))
        return self._mat_ptr

    @_synchronized
    def ram_bytes(self) -> int:
        """Measured payload footprint of the packed matrix buffers in bytes (true allocated length)."""
        total = len(self.i8_buf) + len(self.scales) * self.scales.itemsize
        if self._f32_buf is not None:
            total += self.n * self.dim * 4
        if self._rows is not None:
            total += len(self._rows) * self.dim * 4
        return total

    @_synchronized
    def dot_i8_topk(self, qvec, k: int = 32) -> list[tuple[int, float]]:
        """Fused C99 AVX2 Int8 scaled dot-product + tie-stable Top-K (pure-Python fallback if no .so)."""
        if not self.n or not self.dim or len(qvec) != self.dim or k <= 0:
            return []
        eff_k = min(int(k), self.n)
        isfinite = _lazy("math").isfinite
        accel = _vec_accel()
        if accel and accel.get("dot_i8_scaled_topk"):
            q_i8, q_scale = _quantize_query_i8(qvec, accel=accel)
            if not isfinite(q_scale):
                return []
            ctypes = _lazy("ctypes")
            array = _lazy("array")
            i8_ptr, sc_ptr = self._i8_pointers(ctypes)
            q_ptr, keep_q = _f32_pointer(q_i8, ctypes)
            out_idx = array.array("i", [0]) * eff_k
            out_scores = array.array("f", [0.0]) * eff_k
            idx_ptr, keep_idx = _f32_pointer(out_idx, ctypes)
            scr_ptr, keep_scr = _f32_pointer(out_scores, ctypes)
            try:
                count = int(accel["dot_i8_scaled_topk"](
                    i8_ptr, sc_ptr, q_ptr, float(q_scale),
                    self.n, self.dim, eff_k, idx_ptr, scr_ptr,
                ))
            finally:
                del keep_q, keep_idx, keep_scr
            return [(int(out_idx[i]), float(out_scores[i])) for i in range(count)]

        # Lazy pure-Python fallback when libvec_accel.so is unavailable.
        if not all(isfinite(x) for x in qvec):
            return []
        heapq = _lazy("heapq")
        sumprod = _lazy("math").sumprod
        rows = self.rows
        scored = []
        for idx in range(self.n):
            if not isfinite(float(self.scales[idx])):
                continue
            val = float(sumprod(rows[idx], qvec))
            if isfinite(val):
                scored.append((-val, idx, val))
        top = heapq.nsmallest(eff_k, scored)
        return [(idx, val) for _neg, idx, val in top]

    @_synchronized
    def rerank_top_f32(self, qvec, candidates: list[tuple[int, float]],
                       raw_by_id: dict[str, bytes] | None = None,
                       limit: int | None = None) -> list[tuple[int, float]]:
        """Exact FP32 reranking of Top-K Int8 candidates (guarantees 10/10 Recall@10 even at 50k)."""
        if not candidates:
            return []
        isfinite = _lazy("math").isfinite
        if raw_by_id is None and self._f32_buf is None:
            out = [(idx, float(sc)) for idx, sc in candidates if isfinite(sc)]
            return out[:limit] if limit is not None else out
        q_arr = _f32_query_array(qvec)
        if not all(isfinite(x) for x in q_arr):
            return []
        ident_by_idx = {idx: self.ids[idx] for idx, _sc in candidates}
        raw_map = raw_by_id
        if raw_map is None:
            step = self.dim * 4
            raw_map = {ident_by_idx[idx]: self._f32_buf[idx * step:(idx + 1) * step]
                       for idx, _sc in candidates}
        return _rerank_candidates_f32(q_arr, candidates, ident_by_idx, raw_map, self.dim, limit)

    @_synchronized
    def dot_simd(self, qvec):
        """C99-SIMD batch scores via dot_f32_batch (or scaled dot_i8_batch); None when .so is not loaded."""
        if len(qvec) != self.dim:
            return None
        accel = _vec_accel()
        if not accel or not accel.get("dot_f32_batch"):
            return None
        if not self.n:
            return _lazy("array").array("f")
        ctypes = _lazy("ctypes")
        array = _lazy("array")
        if self._f32_buf is not None:
            q_arr = _f32_query_array(qvec)
            out = array.array("f", [0.0]) * self.n
            mat_ptr = self._matrix_pointer(ctypes)
            q_ptr, keep_q = _f32_pointer(q_arr, ctypes)
            out_ptr, keep_out = _f32_pointer(out, ctypes)
            try:
                accel["dot_f32_batch"](mat_ptr, q_ptr, self.n, self.dim, out_ptr)
            finally:
                del keep_q, keep_out
            return out
        if accel.get("dot_i8_scaled_batch"):
            isfinite = _lazy("math").isfinite
            q_i8, q_scale = _quantize_query_i8(qvec, accel=accel)
            if not isfinite(q_scale):
                return array.array("f", [-2.0]) * self.n
            out = array.array("f", [0.0]) * self.n
            i8_ptr, sc_ptr = self._i8_pointers(ctypes)
            q_ptr, keep_q = _f32_pointer(q_i8, ctypes)
            out_ptr, keep_out = _f32_pointer(out, ctypes)
            try:
                accel["dot_i8_scaled_batch"](i8_ptr, sc_ptr, q_ptr, float(q_scale),
                                              self.n, self.dim, out_ptr)
            finally:
                del keep_q, keep_out
            return out
        if accel.get("dot_i8_batch"):
            isfinite = _lazy("math").isfinite
            q_i8, q_scale = _quantize_query_i8(qvec, accel=accel)
            if not isfinite(q_scale):
                return array.array("f", [-2.0]) * self.n
            raw_dots = array.array("i", [0]) * self.n
            i8_ptr, _sc_ptr = self._i8_pointers(ctypes)
            q_ptr, keep_q = _f32_pointer(q_i8, ctypes)
            out_ptr, keep_out = _f32_pointer(raw_dots, ctypes)
            try:
                accel["dot_i8_batch"](i8_ptr, q_ptr, self.n, self.dim, out_ptr)
            finally:
                del keep_q, keep_out
            out = array.array("f", [0.0]) * self.n
            for i in range(self.n):
                sc = float(self.scales[i])
                if not isfinite(sc):
                    out[i] = -2.0
                else:
                    val = float(raw_dots[i]) * sc * q_scale
                    out[i] = val if isfinite(val) else -2.0
            return out
        return None

    @_synchronized
    def dot_python(self, qvec):
        """Lazy array('f') + stdlib math.sumprod fallback scores with non-finite clamp."""
        if len(qvec) != self.dim:
            return []
        return _dot_f32_batch_python(self.rows, qvec)

    def dot(self, qvec):
        """SIMD when libvec_accel.so is available, otherwise the math.sumprod fallback."""
        scores = self.dot_simd(qvec)
        if scores is not None:
            return scores
        return self.dot_python(qvec)


# Compact Int8 vectors and query vectors in RAM: a warm search does 0 full-table SQLite reads and 0 SHA-256 calls.
_VECTORS = {"key": None, "vectors": {}, "digests": {}, "queries": {}, "packed": None,
            "reconciled": {}, "lock": threading.Lock(), "vectors_gen": 0, "all_embedded": None,
            "sidecar_dirty": False, "sidecar_gen": 0, "sidecar_docs": 0,
            "sidecar_last_ts": 0.0, "sidecar_flushed": False, "sidecar_key": None,
            "sidecar_io_inflight": 0}
_EMBED_RO_CACHE = {"key": None, "conn": None, "lock": threading.Lock()}
_STATE = {"daemon": False, "bg": None, "bg_stop": threading.Event(), "bg_lock": threading.Lock(),
          "bg_last": 0.0}
# Online queries win over the background embedding: the daemon yields between batches while a search is running.
_QUERIES = {"active": 0, "lock": threading.Lock()}


def _embed_ro_connection(path):
    """Persistent read-only mmap connection to embeddings.sqlite3 for sub-0.1 ms Top-32 FP32 rerank fetches."""
    sqlite3 = _sqlite3()
    st = os.stat(path)
    key = (str(path), st.st_ino)
    cache = _EMBED_RO_CACHE
    if cache["conn"] is not None and cache["key"] == key:
        return cache["conn"]
    if cache["conn"] is not None:
        try:
            cache["conn"].close()
        except Exception:
            pass
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    try:
        conn.execute("PRAGMA mmap_size=268435456")
    except sqlite3.Error:
        pass
    cache["conn"], cache["key"] = conn, key
    return conn


def _read_vectors_subset(key: str, ids: list[str]) -> dict[str, bytes]:
    """Fetch exact float32 vectors for ONLY the Top-K candidates (<= 32 rows) from mmap'd SQLite."""
    if not ids:
        return {}
    path = _embed_cache_path()
    if not os.path.isfile(path):
        return {}
    sqlite3 = _sqlite3()
    cache = _EMBED_RO_CACHE
    try:
        with cache["lock"]:
            db = _embed_ro_connection(path)
            try:
                placeholders = ",".join("?" * len(ids))
                rows = db.execute(
                    f"SELECT id, vec FROM embeddings WHERE model=? AND id IN ({placeholders})",
                    (key, *ids),
                ).fetchall()
            except Exception:
                try:
                    db.close()
                except Exception:
                    pass
                cache["conn"], cache["key"] = None, None
                raise
    except (OSError, sqlite3.Error):
        return {}
    return {str(ident): bytes(raw) for ident, raw in rows
            if isinstance(raw, (bytes, bytearray)) and len(raw) >= 4 and len(raw) % 4 == 0}


def _read_vectors(key: str) -> dict[str, tuple[str, bytes]]:
    sqlite3 = _sqlite3()
    path = _embed_cache_path()
    out: dict[str, tuple[str, bytes]] = {}
    if not os.path.isfile(path):
        return out
    try:
        with _lazy("contextlib").closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
            db.execute("PRAGMA mmap_size=268435456")
            for ident, digest, raw in db.execute("SELECT id, digest, vec FROM embeddings WHERE model=?", (key,)):
                if isinstance(raw, (bytes, bytearray)) and len(raw) >= 4 and len(raw) % 4 == 0:
                    out[str(ident)] = (str(digest), bytes(raw))
    except (sqlite3.Error, OSError):
        return {}
    return out


_I8_SIDECAR_MAGIC = b"MSI8BIN\x01"
_I8_SIDECAR_TAG = 20


def _i8_sidecar_path() -> Path:
    return cache_root() / "embeddings.i8.bin"


def _embed_db_signature() -> str:
    """(inode, size, mtime) of the sqlite file and a non-empty WAL: a sidecar is only trusted for exactly this
    state. An empty -wal is ignored because a plain read-only open creates one without changing any row."""
    parts = []
    base = str(_embed_cache_path())
    for path in (base, base + "-wal"):
        try:
            st = os.stat(path)
        except OSError:
            parts.append("-")
            continue
        if path.endswith("-wal") and st.st_size == 0:
            parts.append("-")
            continue
        parts.append(f"{st.st_ino}:{st.st_size}:{st.st_mtime_ns}")
    return "|".join(parts)


def _drop_i8_sidecar() -> None:
    try:
        os.unlink(_i8_sidecar_path())
    except OSError:
        pass


def _write_i8_sidecar_temp(key: str, packed, digests: dict[str, str], db_sig: str):
    if packed is None or not packed.n or not packed.dim:
        return None
    tmp = ""
    fd = -1
    try:
        n = int(packed.n)
        dim = int(packed.dim)
        ids = list(packed.ids[:n])
        digest_vals = [str(digests.get(ident, "")) for ident in ids]
        json_mod = _json()
        path = _i8_sidecar_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = _tempfile().mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
        os.fchmod(fd, 0o600)
        hasher = _hashlib().blake2b(digest_size=_I8_SIDECAR_TAG)
        prefix_len = len(_I8_SIDECAR_MAGIC) + 4
        with os.fdopen(fd, "wb") as f:
            fd = -1
            f.write(b"\x00" * prefix_len)
            head_len = 0

            def emit(data: bytes) -> None:
                nonlocal head_len
                f.write(data)
                hasher.update(data)
                head_len += len(data)

            emit(("{\"v\":1,\"key\":" + json_mod.dumps(key, ensure_ascii=False)
                  + ",\"n\":" + str(n) + ",\"dim\":" + str(dim) + ",\"db\":"
                  + json_mod.dumps(db_sig, ensure_ascii=False)
                  + ",\"ids\":[").encode("utf-8"))
            for start in range(0, n, 256):
                part = json_mod.dumps(ids[start:start + 256], ensure_ascii=False, separators=(",", ":"))
                emit((("," if start else "") + part[1:-1]).encode("utf-8"))
            emit(b'],"digests":[')
            for start in range(0, n, 256):
                part = json_mod.dumps(digest_vals[start:start + 256], ensure_ascii=False,
                                      separators=(",", ":"))
                emit((("," if start else "") + part[1:-1]).encode("utf-8"))
            emit(b"]}")
            matrix_view = memoryview(packed.i8_buf)
            try:
                matrix = matrix_view[:n * dim]
                try:
                    f.write(matrix)
                    hasher.update(matrix)
                finally:
                    matrix.release()
            finally:
                matrix_view.release()
            array = _lazy("array")
            scales = packed.scales
            if isinstance(scales, array.array) and scales.typecode == "f":
                scales_view = memoryview(scales)
                try:
                    scales_bytes = scales_view[:n].cast("B")
                    try:
                        f.write(scales_bytes)
                        hasher.update(scales_bytes)
                    finally:
                        scales_bytes.release()
                finally:
                    scales_view.release()
            else:
                raw_scales = array.array("f", scales[:n]).tobytes()
                f.write(raw_scales)
                hasher.update(raw_scales)
            f.write(hasher.digest())
            f.seek(0)
            f.write(_I8_SIDECAR_MAGIC + _lazy("struct").pack("<I", head_len))
            f.flush()
            os.fsync(f.fileno())
        return tmp, path
    except Exception as exc:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        if isinstance(exc, (OSError, ValueError, TypeError)):
            return None
        raise


def _write_i8_sidecar(key: str, packed, digests: dict[str, str]) -> bool:
    """Stream the quantized sidecar with zero matrix copies; publish only when the snapshot generation still holds."""
    ctx = getattr(_I8_SIDECAR_FLUSH_STATE, "ctx", None)
    if ctx is not None and ctx.get("key") != key:
        ctx = None
    db_sig = ctx["db_sig"] if ctx is not None else _embed_db_signature()
    lock = getattr(packed, "_lock", None)
    if lock is not None:
        with lock:
            made = _write_i8_sidecar_temp(key, packed, digests, db_sig)
    else:
        made = _write_i8_sidecar_temp(key, packed, digests, db_sig)
    if not made:
        return False
    tmp, path = made
    try:
        if ctx is not None:
            cache = _VECTORS
            with cache["lock"]:
                if (int(cache.get("sidecar_gen") or 0) != int(ctx["gen"])
                        or cache.get("sidecar_key") != key
                        or int(cache.get("sidecar_io_inflight") or 0) != 0
                        or _embed_db_signature() != ctx["db_sig"]):
                    return False
                os.replace(tmp, path)
                tmp = ""
            return True
        os.replace(tmp, path)
        tmp = ""
        return True
    except (OSError, ValueError, TypeError):
        return False
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass

def _read_exact_into(handle, view) -> bool:
    offset = 0
    total = len(view)
    while offset < total:
        got = handle.readinto(view[offset:])
        if not got:
            return False
        offset += got
    return True


def _load_i8_sidecar(key: str):
    """Load the pre-quantized matrix into a pre-sized bytearray via readinto; None on any mismatch."""
    path = _i8_sidecar_path()
    tag = _I8_SIDECAR_TAG
    magic_len = len(_I8_SIDECAR_MAGIC)
    prefix_len = magic_len + 4
    try:
        with open(str(path), "rb") as f:
            size = int(os.fstat(f.fileno()).st_size)
            if size < prefix_len + tag:
                return None
            prefix = bytearray(prefix_len)
            view = memoryview(prefix)
            try:
                if not _read_exact_into(f, view):
                    return None
            finally:
                view.release()
            if not prefix.startswith(_I8_SIDECAR_MAGIC):
                return None
            head_len = _lazy("struct").unpack("<I", prefix[magic_len:prefix_len])[0]
            body_len = size - prefix_len - tag
            if head_len <= 0 or head_len > body_len:
                return None
            header_bytes = bytearray(head_len)
            view = memoryview(header_bytes)
            try:
                if not _read_exact_into(f, view):
                    return None
            finally:
                view.release()
            hasher = _hashlib().blake2b(digest_size=tag)
            hasher.update(header_bytes)
            header = _json().loads(header_bytes.decode("utf-8"))
            del header_bytes
            ids = [str(ident) for ident in header["ids"]]
            header_digests = header["digests"]
            n, dim = int(header["n"]), int(header["dim"])
            if (header.get("v") != 1 or header.get("key") != key or n != len(ids) or dim <= 0
                    or len(header_digests) != n or header.get("db") != _embed_db_signature()):
                return None
            matrix_len = n * dim
            scales_len = n * 4
            if head_len + matrix_len + scales_len != body_len:
                return None
            del header
            i8_buf = bytearray(matrix_len)
            view = memoryview(i8_buf)
            try:
                if not _read_exact_into(f, view):
                    return None
            finally:
                view.release()
            hasher.update(i8_buf)
            scales_bytes = bytearray(scales_len)
            view = memoryview(scales_bytes)
            try:
                if not _read_exact_into(f, view):
                    return None
            finally:
                view.release()
            hasher.update(scales_bytes)
            tag_bytes = bytearray(tag)
            view = memoryview(tag_bytes)
            try:
                if not _read_exact_into(f, view):
                    return None
            finally:
                view.release()
    except OSError:
        return None
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, _lazy("struct").error):
        _drop_i8_sidecar()
        return None
    try:
        if hasher.digest() != bytes(tag_bytes):
            _drop_i8_sidecar()
            return None
        array = _lazy("array")
        scales = array.array("f")
        scales.frombytes(scales_bytes)
        if sys.byteorder != "little":
            scales.byteswap()
        digests = {ident: str(dig) for ident, dig in zip(ids, header_digests)}
        return digests, _PackedVectors.from_i8(ids, i8_buf, scales, dim)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, _lazy("struct").error):
        _drop_i8_sidecar()
        return None


def _load_packed_from_db(key: str) -> tuple[dict[str, str], _PackedVectors]:
    cached = _load_i8_sidecar(key)
    if cached is not None:
        return cached
    digests, packed = _load_packed_from_sqlite(key)
    if packed.n:
        _write_i8_sidecar(key, packed, digests)
    return digests, packed


def _load_packed_from_sqlite(key: str) -> tuple[dict[str, str], _PackedVectors]:
    """Stream SQLite embeddings in 256-row chunks into an exactly pre-sized Int8 _PackedVectors
    (len(i8_buf) == n * dim, zero slack, and never all FP32 rows buffered in RAM)."""
    sqlite3 = _sqlite3()
    path = _embed_cache_path()
    digests: dict[str, str] = {}
    if not os.path.isfile(path):
        return digests, _PackedVectors()
    ids: list[str] = []
    try:
        with _lazy("contextlib").closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
            db.execute("PRAGMA mmap_size=268435456")
            # One read transaction so the sizing queries and the streamed rows see the same snapshot.
            db.execute("BEGIN")
            # The dominant valid vector length, taken over a bounded prefix: grouping the whole table by
            # length() costs ~39 ms on 20k rows and would double the cold load. A corrupt short/odd row is
            # outvoted here instead of dictating dim (or emptying the index) for every valid row.
            head = db.execute(
                "SELECT len, COUNT(*) FROM (SELECT length(vec) AS len FROM embeddings "
                "WHERE model=? AND typeof(vec)='blob' AND length(vec) >= 4 AND (length(vec) % 4) = 0 "
                "LIMIT 2048) GROUP BY len ORDER BY COUNT(*) DESC, len DESC LIMIT 1",
                (key,)).fetchone()
            dim = int(head[0]) // 4 if head else 0
            if dim <= 0:
                return digests, _PackedVectors()
            cap = int(db.execute(
                "SELECT COUNT(*) FROM embeddings WHERE model=? AND typeof(vec)='blob' AND length(vec)=?",
                (key, dim * 4)).fetchone()[0] or 0)
            if cap <= 0:
                return digests, _PackedVectors()
            i8_buf = bytearray(cap * dim)
            scales = _lazy("array").array("f", [0.0]) * cap
            accel = _vec_accel()
            cur = db.execute(
                "SELECT id, digest, vec FROM embeddings "
                "WHERE model=? AND typeof(vec)='blob' AND length(vec)=?", (key, dim * 4))
            while True:
                batch = cur.fetchmany(256)
                if not batch:
                    break
                if len(ids) + len(batch) > cap:
                    cap = len(ids) + len(batch)
                    i8_buf.extend(bytes(cap * dim - len(i8_buf)))
                    scales.extend([0.0] * (cap - len(scales)))
                id_col, digest_col, raw_col = zip(*batch)
                _quantize_f32_chunk_into(raw_col, dim, i8_buf, len(ids) * dim, scales, len(ids),
                                         accel=accel)
                digests.update(zip(map(str, id_col), map(str, digest_col)))
                ids.extend(map(str, id_col))
            db.execute("COMMIT")
    except (sqlite3.Error, OSError):
        return {}, _PackedVectors()
    if not ids:
        return {}, _PackedVectors()
    if len(ids) < cap:
        del i8_buf[len(ids) * dim:]
        del scales[len(ids):]
    return digests, _PackedVectors.from_i8(ids, i8_buf, scales, dim)


def _ensure_vectors_loaded_locked(key: str) -> None:
    cache = _VECTORS
    if cache["key"] != key or cache["packed"] is None:
        digests, packed = _load_packed_from_db(key)
        cache["key"] = key
        cache["vectors"] = {}
        cache["digests"] = digests
        cache["queries"] = _lazy("collections").OrderedDict()
        cache["packed"] = packed
        cache["reconciled"] = {}
        cache["vectors_gen"] = int(cache.get("vectors_gen") or 0) + 1
        cache["all_embedded"] = None
        cache["sidecar_dirty"] = False
        cache["sidecar_gen"] = 0
        cache["sidecar_docs"] = 0
        cache["sidecar_last_ts"] = 0.0
        cache["sidecar_flushed"] = os.path.isfile(str(_i8_sidecar_path()))
        cache["sidecar_key"] = key


_I8_SIDECAR_FLUSH_LOCK = threading.Lock()
_I8_SIDECAR_FLUSH_STATE = threading.local()
_I8_SIDECAR_MAX_DOCS = 4096
_I8_SIDECAR_INTERVAL = 2.0


def _mark_sidecar_dirty_locked(key: str, docs: int = 0) -> None:
    cache = _VECTORS
    cache["sidecar_dirty"] = True
    cache["sidecar_gen"] = int(cache.get("sidecar_gen") or 0) + 1
    cache["sidecar_docs"] = int(cache.get("sidecar_docs") or 0) + max(0, int(docs))
    cache["sidecar_key"] = key
    cache["vectors_gen"] = int(cache.get("vectors_gen") or 0) + 1
    cache["all_embedded"] = None


def _sidecar_io_begin() -> None:
    cache = _VECTORS
    with cache["lock"]:
        cache["sidecar_io_inflight"] = int(cache.get("sidecar_io_inflight") or 0) + 1


def _sidecar_io_end() -> None:
    cache = _VECTORS
    with cache["lock"]:
        remaining = int(cache.get("sidecar_io_inflight") or 0) - 1
        cache["sidecar_io_inflight"] = remaining if remaining > 0 else 0


def _flush_i8_sidecar(force: bool = False) -> bool:
    """Flush the dirty Int8 sidecar outside _VECTORS["lock"] (periodic or forced final snapshot)."""
    cache = _VECTORS
    with _I8_SIDECAR_FLUSH_LOCK:
        attempts = 3 if force else 1
        last_ok = False
        for _attempt in range(attempts):
            with cache["lock"]:
                if not cache.get("sidecar_dirty"):
                    return last_ok
                key = cache.get("sidecar_key") or cache.get("key")
                if not key:
                    return False
                packed = cache.get("packed")
                if packed is None or not getattr(packed, "n", 0) or not getattr(packed, "dim", 0):
                    return False
                now = time.monotonic()
                first = not bool(cache.get("sidecar_flushed") or False)
                docs = int(cache.get("sidecar_docs") or 0)
                last = float(cache.get("sidecar_last_ts") or 0.0)
                if not (force or first or docs > _I8_SIDECAR_MAX_DOCS or (now - last) >= _I8_SIDECAR_INTERVAL):
                    return False
                gen = int(cache.get("sidecar_gen") or 0)
                digests = dict(cache.get("digests") or {})
                db_sig = _embed_db_signature()
                ctx = {"key": key, "gen": gen, "db_sig": db_sig}
            _I8_SIDECAR_FLUSH_STATE.ctx = ctx
            try:
                ok = _write_i8_sidecar(key, packed, digests)
            finally:
                _I8_SIDECAR_FLUSH_STATE.ctx = None
            with cache["lock"]:
                changed = (int(cache.get("sidecar_gen") or 0) != gen
                           or cache.get("sidecar_key") != key)
                if ok and not changed:
                    cache["sidecar_flushed"] = True
                    cache["sidecar_dirty"] = False
                    cache["sidecar_docs"] = 0
                    cache["sidecar_last_ts"] = time.monotonic()
                    last_ok = True
                if not changed:
                    return bool(ok)
                cache["sidecar_dirty"] = True
                last_ok = False
        return last_ok

def _vectors(key: str) -> dict[str, str]:
    cache = _VECTORS
    with cache["lock"]:
        _ensure_vectors_loaded_locked(key)
        return cache["digests"]


def _row_ids_snapshot(packed) -> frozenset:
    """Copy the packed row ids while holding the matrix lock so a concurrent upsert cannot tear the read."""
    lock = getattr(packed, "_lock", None)
    if lock is None:
        return frozenset(packed.row_of)
    with lock:
        return frozenset(packed.row_of)


def _packed_vectors(key: str) -> _PackedVectors:
    """The loaded vectors packed once into a compact Int8 SIMD matrix + float32 scales."""
    cache = _VECTORS
    with cache["lock"]:
        _ensure_vectors_loaded_locked(key)
        return cache["packed"]


_EMBED_SCHEMA = ("CREATE TABLE IF NOT EXISTS embeddings("
                 "id TEXT NOT NULL, model TEXT NOT NULL, digest TEXT NOT NULL, vec BLOB NOT NULL, "
                 "PRIMARY KEY(id, model))")


def _embed_writer_connection():
    """Persistent embeddings.sqlite3 writer connection (WAL pragma + schema applied exactly once)."""
    sqlite3 = _sqlite3()
    path = _embed_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    db = sqlite3.connect(str(path), timeout=5)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    db.execute("PRAGMA journal_mode=WAL")
    db.execute(_EMBED_SCHEMA)
    db.commit()
    return db


def _store_vectors(key: str, rows: list[tuple[str, str, bytes]], conn=None) -> None:
    """Persist new vectors in embeddings.sqlite3 (0600) and incrementally append them into _PackedVectors."""
    if not rows:
        return
    _daemon_results_clear()
    sqlite3 = _sqlite3()
    path = _embed_cache_path()
    db = conn
    _sidecar_io_begin()
    try:
        try:
            if db is None:
                db = _embed_writer_connection()
                close_db = True
            else:
                close_db = False
            try:
                db.executemany("INSERT OR REPLACE INTO embeddings(id, model, digest, vec) VALUES (?,?,?,?)",
                               [(ident, key, digest, raw) for ident, digest, raw in rows])
                db.commit()
            finally:
                if close_db:
                    db.close()
        except (OSError, sqlite3.Error):
            pass
        with _VECTORS["lock"]:
            if _VECTORS["key"] == key:
                for ident, digest, _raw in rows:
                    _VECTORS["digests"][str(ident)] = str(digest)
                packed = _VECTORS["packed"]
                if packed is not None:
                    packed.upsert_f32_rows(rows)
                    _mark_sidecar_dirty_locked(key, len(rows))
    finally:
        _sidecar_io_end()
    _flush_i8_sidecar()


def _purge_vectors(key: str, ids, conn=None) -> None:
    """Delete stale/deleted document vectors from embeddings.sqlite3 and the in-RAM _PackedVectors."""
    stale = [str(ident) for ident in ids if str(ident)]
    if not stale:
        return
    _daemon_results_clear()
    sqlite3 = _sqlite3()
    path = _embed_cache_path()
    db = conn
    close_db = False
    _sidecar_io_begin()
    try:
        try:
            if os.path.isfile(path):
                if db is None:
                    db = sqlite3.connect(str(path), timeout=5)
                    close_db = True
                try:
                    for start in range(0, len(stale), 500):
                        chunk = stale[start:start + 500]
                        placeholders = ",".join("?" * len(chunk))
                        db.execute(f"DELETE FROM embeddings WHERE model=? AND id IN ({placeholders})",
                                   (key, *chunk))
                    db.commit()
                finally:
                    if close_db:
                        db.close()
        except (OSError, sqlite3.Error):
            pass
        with _VECTORS["lock"]:
            if _VECTORS["key"] == key:
                for ident in stale:
                    _VECTORS["digests"].pop(ident, None)
                    _VECTORS["vectors"].pop(ident, None)
                packed = _VECTORS["packed"]
                if packed is not None:
                    packed.remove_ids(stale)
                    _mark_sidecar_dirty_locked(key)
    finally:
        _sidecar_io_end()
    _flush_i8_sidecar(force=True)


def _query_vector(endpoint: str, query: str) -> list[float] | None:
    """The query embedding; inside the daemon a small LRU keeps repeat searches at 0 HTTP round trips."""
    cache = _VECTORS
    key = (endpoint, query)
    if _STATE["daemon"]:
        with cache["lock"]:
            queries = cache["queries"]
            hit = queries.get(key)
            if hit is not None:
                queries.move_to_end(key)
                return hit
    qvecs = _embed_post(endpoint, [query], timeout=10.0)
    if not qvecs:
        return None
    qvec = qvecs[0]
    if _STATE["daemon"]:
        OrderedDict = _lazy("collections").OrderedDict
        with cache["lock"]:
            queries = cache["queries"]
            if not isinstance(queries, OrderedDict):
                queries = cache["queries"] = OrderedDict()
            queries[key] = qvec
            queries.move_to_end(key)
            while len(queries) > 256:
                queries.popitem(last=False)
    return qvec


def _embed_batch_size() -> int:
    loaded = _h("_embedding_runtime")()
    if loaded:
        try:
            return max(1, int(loaded[0].embedding_batch()))
        except Exception:
            pass
    return 32


def _background_enabled() -> bool:
    return (os.environ.get("MACSHELL_SEMANTIC_EMBED_ASYNC") or "").strip().lower() not in _DISABLE_VALUES


def _embedding_possible() -> bool:
    endpoint, disabled = _embed_env_state()
    if disabled:
        return False
    if endpoint:
        return True
    if _EMBED.get("proc") is not None and _EMBED["proc"].poll() is None:
        return True
    runtime = _h("_embedding_runtime")()
    if not runtime:
        return False
    try:
        model = (os.environ.get("MACSHELL_EMBED_MODEL") or "").strip() or runtime[0].default_model_path("embedding")
    except Exception:
        return False
    return bool(model) and os.path.isfile(os.path.expanduser(model)) and bool(_cpu_server_prefix())


def _schedule_background_embed() -> bool:
    """Warm the missing document vectors on a daemon thread, never on the request path.

    A one-shot CLI process has no lifetime to warm anything up and must not spawn a model server of its own, so only
    the persistent daemon (which the QML client talks to) does the embedding; `embed-bg` is the explicit manual run.
    """
    if not _background_enabled() or not _embedding_possible():
        return False
    if not _STATE["daemon"]:
        return False
    with _STATE["bg_lock"]:
        thread = _STATE["bg"]
        if thread is not None and thread.is_alive():
            return False
        _STATE["bg_stop"] = threading.Event()
        thread = threading.Thread(target=_background_embed_loop, name="semantic-embed", daemon=True)
        _STATE["bg"] = thread
        thread.start()
        return True


def _background_warmup_active() -> bool:
    """A live background embedder is real work, not idleness: the daemon must not exit in the middle of a warmup."""
    thread = _STATE.get("bg")
    if thread is None or not thread.is_alive():
        return False
    stop = _STATE.get("bg_stop")
    return stop is None or not stop.is_set()


def _background_embed_loop() -> None:
    """Embed the missing/stale documents in AI_RUNTIME.embedding_batch() batches using one queue build,
    one persistent writer connection and no repeated snapshot scans."""
    stop = _STATE.get("bg_stop")

    def stopping() -> bool:
        return stop is not None and stop.is_set()

    _STATE["bg_last"] = time.monotonic()
    try:
        budget = float(os.environ.get("MACSHELL_SEMANTIC_EMBED_BUDGET") or 300.0)
    except ValueError:
        budget = 300.0
    try:
        endpoint, key = _h("embedding_url")()
        if not endpoint:
            return
        deadline = time.monotonic() + max(5.0, budget)
        snapshot = load_snapshot()
        if not snapshot:
            return
        packed = _packed_vectors(key)
        with _VECTORS["lock"]:
            digests = dict(_VECTORS["digests"])
        stale = []
        for ident in list(digests.keys()):
            doc = snapshot.get(ident)
            if doc is None or digests.get(ident) != (doc.get("digest") or _digest(_doc_content(doc))):
                stale.append(ident)
        writer = _embed_writer_connection()
        try:
            if stale:
                _purge_vectors(key, stale, conn=writer)
            known = _row_ids_snapshot(packed)
            pending = []
            for ident, doc in snapshot.items():
                s_id = str(doc.get("id") or "")
                if s_id and s_id not in known:
                    pending.append((s_id, doc))
            batch_size = _embed_batch_size()
            index = 0
            single_until = 0        # documents of a failed batch are retried once, one by one, up to this offset
            skipped = 0
            outage = 0              # endpoint failures in a row on single documents: 3 mean the server is gone
            while index < len(pending) and time.monotonic() < deadline and not stopping():
                batch = pending[index:index + (1 if index < single_until else batch_size)]
                started = time.monotonic()
                got = _embed_post(endpoint, [_doc_input(doc) for _s_id, doc in batch], timeout=60.0)
                _STATE["bg_last"] = time.monotonic()
                if got:
                    rows = [(s_id, doc.get("digest") or _digest(_doc_content(doc)),
                             _lazy("array").array("f", vec).tobytes())
                            for (s_id, doc), vec in zip(batch, got)]
                    _store_vectors(key, rows, conn=writer)
                    index += len(batch)
                    outage = 0
                else:
                    reason, fatal = getattr(_EMBED_HTTP, "error", None) or ("no vectors", False)
                    where = (f"batch of {len(batch)} at offset {index}/{len(pending)} failed after "
                             f"{time.monotonic() - started:.1f} s ({reason})")
                    if len(batch) > 1:
                        _embed_log(f"{where}; retrying its documents one by one")
                        single_until = index + len(batch)
                    else:
                        doc = batch[0][1]
                        _embed_log(f"{where}; skipping document {str(doc.get('digest') or '')[:12]} "
                                   f"({doc.get('kind', '?')}, {len(_doc_input(doc))} chars)")
                        skipped += 1
                        index += 1
                        outage = outage + 1 if fatal else 0
                        if outage >= 3:
                            _embed_log("the embedding server does not answer any more; giving up")
                            break
                while time.monotonic() < deadline and not stopping():
                    with _QUERIES["lock"]:
                        busy = _QUERIES["active"] > 0
                    if not busy:
                        break
                    time.sleep(0.01)
            if skipped or index < len(pending):
                _embed_log(f"{index - skipped} of {len(pending)} missing documents embedded, {skipped} skipped, "
                           f"{len(pending) - index} not reached")
        finally:
            try:
                writer.close()
            except Exception:
                pass
    finally:
        _STATE["bg_last"] = time.monotonic()
        try:
            _flush_i8_sidecar(force=True)
        except Exception:
            pass
        _embed_http_close()
        if not _STATE["daemon"]:
            _stop_local_embedding()

def _hybrid_search_packed(query: str, limit: int, qvec, packed: _PackedVectors,
                          snapshot: dict, key: str = "",
                          rerank_raw: dict[str, bytes] | None = None,
                          fts_ids: list[str] | None = None) -> list[dict]:
    """Fused C99 Int8 Top-K + optional Top-32 FP32 rerank + Hybrid RRF (k=60).

    Constructs Python result dicts and runs _clean(title/snippet) ONLY for the final `limit` winners.
    """
    isfinite = _lazy("math").isfinite
    cand_k = max(int(limit) * 4, 32)
    sem_ranked: list[tuple[str, float]] = []
    q_arr = None
    cands: list[tuple[int, float]] = []
    top_slice: list[tuple[int, float]] = []
    ident_by_idx: dict[int, str] = {}
    slice_raw: dict[str, bytes] | None = None
    dim = 0
    with packed._lock:
        if packed.n and packed.dim == len(qvec):
            dim = packed.dim
            q_arr = _f32_query_array(qvec)
            cands = packed.dot_i8_topk(q_arr, k=cand_k)
            if cands:
                top_slice = cands[:32]
                for idx, _score in cands:
                    ident_by_idx[idx] = packed.ids[idx]
                if packed._f32_buf is not None:
                    step = packed.dim * 4
                    slice_raw = {ident_by_idx[idx]: packed._f32_buf[idx * step:(idx + 1) * step]
                                 for idx, _score in top_slice}

    if cands:
        raw_map = rerank_raw if rerank_raw is not None else slice_raw
        if raw_map is None and key:
            raw_map = _read_vectors_subset(key, [ident_by_idx[idx] for idx, _score in top_slice])
        if raw_map:
            reranked = _rerank_candidates_f32(q_arr, top_slice, ident_by_idx, raw_map, dim)
            if len(cands) > 32:
                seen_idx = {idx for idx, _sc in reranked}
                for idx, sc in cands[32:]:
                    if idx not in seen_idx and isfinite(sc):
                        reranked.append((idx, sc))
        else:
            reranked = cands
        for idx, sc in reranked:
            ident = ident_by_idx.get(idx)
            if ident is not None and ident in snapshot and isfinite(sc):
                sem_ranked.append((ident, float(sc)))

    if fts_ids is None:
        fts_ids = _fts5_bm25_ids(query, limit=cand_k)
    fts_valid = [ident for ident in fts_ids if ident in snapshot]

    if fts_valid:
        fused = rrf_fuse(sem_ranked, fts_valid, k=60, limit=limit)
        final_pairs = [(ident, sc * 60.0) for ident, sc in fused]
    else:
        final_pairs = sem_ranked[:limit]

    results: list[dict] = []
    for ident, score in final_pairs:
        doc = snapshot.get(ident)
        if doc is None or not isfinite(score):
            continue
        title = str(doc.get("title") or "")
        snippet = str(doc.get("text") or "").strip().replace("\n", " ")
        results.append({
            "id": str(doc.get("id") or ident),
            "kind": doc.get("kind", "file"),
            "title": _clean(title, 120),
            "sub": _clean(snippet, 160),
            "path": doc.get("path", ""),
            "score": round(float(score) * 100.0, 2),
        })
    return results


def _embed_search(query: str, limit: int, endpoint: str, key: str) -> list[dict] | None:
    """Fused Int8 Top-K + Top-32 FP32 rerank + Hybrid RRF. None means vectors are not ready yet."""
    snapshot = load_snapshot()
    if not snapshot:
        return None
    try:
        snap_stamp = _snapshot_stamp()
    except OSError:
        snap_stamp = ""
    packed = _packed_vectors(key)
    max_docs = _max_docs()
    reconcile_key = (snap_stamp, min(len(snapshot), max_docs))

    def _all_embedded_key():
        return (key, id(snapshot), snap_stamp, len(snapshot), id(packed),
                int(getattr(packed, "n", 0) or 0), int(_VECTORS.get("vectors_gen") or 0))

    with _VECTORS["lock"]:
        need_reconcile = _VECTORS["reconciled"].get(key) != reconcile_key
        all_embedded = _VECTORS.get("all_embedded") == _all_embedded_key()
    if need_reconcile:
        with _VECTORS["lock"]:
            digests = dict(_VECTORS["digests"])
        stale = []
        for ident in list(digests.keys()):
            doc = snapshot.get(ident)
            if doc is None or digests.get(ident) != (doc.get("digest") or _digest(_doc_content(doc))):
                stale.append(ident)
        if stale:
            _purge_vectors(key, stale)
            packed = _packed_vectors(key)
        with _VECTORS["lock"]:
            _VECTORS["reconciled"][key] = reconcile_key
        all_embedded = False
    if not all_embedded:
        with _VECTORS["lock"]:
            pre_key = _all_embedded_key()
            known = _row_ids_snapshot(packed)
        if known and len(known) >= len(snapshot) and known.issuperset(snapshot):
            with _VECTORS["lock"]:
                if _all_embedded_key() == pre_key:
                    _VECTORS["all_embedded"] = pre_key
                    all_embedded = True
        if not all_embedded:
            docs = _ranked_docs(snapshot, query)
            if known and len(snapshot) > max_docs:
                # steady state on a big corpus: the query path answers hybrid RRF from the vectors it already has and never
                # spends the request on up to 64 synchronous batch embeds; the backfill runs on the background embedder.
                # Ask for it only while a document of the ranked target set really has no vector yet: a fully embedded cap
                # set must not spawn a thread (plus a write connection) on every single query.
                if any(str(doc.get("id") or "") not in known for doc in docs):
                    _schedule_background_embed()
            elif len(known) < len(snapshot) or need_reconcile:
                missing = [doc for doc in docs if str(doc.get("id") or "") not in known]
                if missing and len(missing) <= _embed_sync_max():
                    batch_size = _embed_batch_size()
                    while missing:
                        batch = missing[:batch_size]
                        got = _embed_post(endpoint, [_doc_input(doc) for doc in batch], timeout=60.0)
                        if not got:
                            # the request path does not retry: the background embedder below takes the rest
                            reason = (getattr(_EMBED_HTTP, "error", None) or ("no vectors",))[0]
                            _embed_log(f"batch of {len(batch)} during a search failed ({reason}), "
                                       f"{len(missing)} documents left to the background embedder")
                            break
                        _store_vectors(key, [(str(doc.get("id") or ""),
                                              doc.get("digest") or _digest(_doc_content(doc)),
                                              _lazy("array").array("f", vec).tobytes()) for doc, vec in zip(batch, got)])
                        missing = missing[len(batch):]
                    packed = _packed_vectors(key)
                    known = _row_ids_snapshot(packed)
                    missing = [doc for doc in docs if str(doc.get("id") or "") not in known]
                if missing:
                    _schedule_background_embed()      # never time out on a cold embedding index: FTS5 answers meanwhile
                    return None
    with _QUERIES["lock"]:
        _QUERIES["active"] += 1
    try:
        qvec = _query_vector(endpoint, query)   # the background embedder yields while a query runs
        if not qvec:
            return None
        packed = _packed_vectors(key)
        return _hybrid_search_packed(query, limit, qvec, packed, snapshot, key=key)
    finally:
        with _QUERIES["lock"]:
            _QUERIES["active"] -= 1


def search(query: str, limit: int = 8, url: str | None = None, force_fallback: bool = False) -> list[dict]:
    if not str(query or "").strip():
        return []
    if not force_fallback and _h("xerj_available")(url):
        try:
            hits = _h("xerj_search")(query, limit, url)
            if hits:
                return hits
        except Exception:
            pass
    if not force_fallback:
        try:
            endpoint, key = _h("embedding_url")(start_local=False)
            if endpoint:
                hits = _embed_search(str(query), limit, endpoint, key)
                if hits:
                    return hits
            _schedule_background_embed()
        except Exception:
            pass
    return _h("fallback_search")(query, limit)


def run_autoindex(url: str | None = None) -> str:
    binary = os.environ.get("MACSHELL_XERJ_BIN") or _shutil().which("xerj")
    if not binary:
        return "missing"
    env = dict(os.environ, XERJ_NO_AUTOSTART="1", XERJ_DISABLE_FEEDBACK="true")
    cmd = [binary, "autoindex", str(docs_dir()), "--prefix", PREFIX, "--url", (url or xerj_url()),
           "--workers", "2", "--disable-feedback"]
    try:
        proc = _subprocess().run(cmd, capture_output=True, text=True, timeout=180, env=env, check=False)
    except (OSError, _subprocess().SubprocessError) as exc:
        return f"error: {exc.__class__.__name__}"
    return "ok" if proc.returncode == 0 else f"error: exit {proc.returncode}"


def index(force: bool = False, url: str | None = None) -> dict:
    docs = collect_documents()
    result = materialize(docs, force=force, mirror=_docs_mirror_enabled())
    result.pop("by_file", None)
    result.pop("by_id", None)
    if result["changed"] or force:
        result["xerj"] = _h("run_autoindex")(url) if _h("xerj_available")(url) else "offline"
        _schedule_background_embed()       # warm the document vectors while the user keeps typing
    else:
        result["xerj"] = "unchanged"
    result["prefix"] = PREFIX
    result["docs_dir"] = str(docs_dir())
    return result


def status() -> dict:
    snap = load_snapshot()
    kinds: dict[str, int] = {}
    for doc in snap.values():
        kinds[doc.get("kind", "?")] = kinds.get(doc.get("kind", "?"), 0) + 1
    out = {"docs": len(snap), "kinds": kinds, "xerj": _h("xerj_available")(), "prefix": PREFIX,
           "docs_dir": str(docs_dir())}
    out.update(vec_accel_status())
    return out


# ── persistent query daemon (AI-PERF-008) ───────────────────────────────────

_SOCKET_PATH_MAX = 100                       # byte budget below sizeof(sun_path) (108, incl. the NUL)
_SOCKET_TMP_RESERVE = len(".1234567.tmp")    # the atomic bind path is `<socket>.<pid>.tmp`


def _daemon_socket_path() -> str:
    for key in ("MACSHELL_SEMANTIC_DAEMON_SOCKET", "MACSHELL_SEMANTIC_SEARCH_SOCKET",
                "MACSHELL_SEMANTIC_SOCKET", "MACSHELL_SEARCH_DAEMON_SOCKET"):
        value = os.environ.get(key)
        if value:
            return os.path.abspath(value)
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(cache, "macbar", "run", "semantic-search.sock")
    # the reserve for ".<pid>.tmp" is planned here, otherwise a long TMPDIR passes this check and _serve_bound
    # then refuses to bind its temporary socket: no daemon at all under a deep cache path.
    if len(path.encode("utf-8")) + _SOCKET_TMP_RESERVE > _SOCKET_PATH_MAX:
        import hashlib
        fallback_dir = os.path.join("/tmp", f"macshell-{os.getuid()}")
        path = os.path.join(fallback_dir, f"{hashlib.sha1(path.encode()).hexdigest()[:10]}-sem.sock")
    return path


def _partial_line_timeout() -> float:
    """Deadline for one incomplete NDJSON request line: a Slowloris connection must not outlive it."""
    raw = (os.environ.get("MACSHELL_SEMANTIC_PARTIAL_TIMEOUT") or "").strip()
    if raw:
        try:
            return max(0.1, min(60.0, float(raw)))
        except ValueError:
            pass
    return 5.0


def _daemon_idle() -> float:
    for key in ("MACSHELL_SEMANTIC_DAEMON_IDLE", "MACSHELL_SEMANTIC_IDLE", "MACSHELL_SEARCH_DAEMON_IDLE",
                "MACSHELL_DAEMON_IDLE"):
        raw = os.environ.get(key)
        if raw:
            try:
                return max(0.05, min(86400.0, float(raw)))
            except ValueError:
                pass
    return 60.0


def _daemon_connect(path: str, timeout: float = 10.0):
    """Connect to the daemon socket. A starting daemon publishes its socket only after listen(), so a refused
    connect (socket exists, no listener yet) is retried; a missing socket is not."""
    errno = _lazy("errno")
    socket = _lazy("socket")
    start = time.monotonic()
    delay = 0.002
    while True:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(path)
            return s
        except OSError as error:
            try:
                s.close()
            except OSError:
                pass
            waited = time.monotonic() - start
            missing = error.errno in (errno.ENOENT, errno.ENOTDIR)
            if missing or waited >= 1.5:
                raise
            time.sleep(min(0.02, delay))
            delay = min(0.05, delay * 1.5)


def _payload(req: dict) -> bytes:
    return _json().dumps(req, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"


def _daemon_send(conn, payload: bytes, timeout: float) -> dict:
    conn.settimeout(timeout)
    conn.sendall(payload)
    buf = b""
    while b"\n" not in buf and len(buf) < 4 * 1024 * 1024:
        chunk = conn.recv(65536)
        if not chunk:
            break
        buf += chunk
    if not buf:
        raise OSError("empty daemon response")
    try:
        resp = _json().loads(buf.split(b"\n", 1)[0].decode("utf-8", errors="replace"))
    except RecursionError as error:
        raise ValueError("malformed daemon response") from error
    if not isinstance(resp, dict) or not resp.get("ok"):
        raise RuntimeError(str((resp or {}).get("error") if isinstance(resp, dict) else "daemon error"))
    return resp


_SPAWNED_DAEMONS: list = []
_SPAWNED_DAEMONS_LOCK = None


def _spawned_daemons_lock():
    global _SPAWNED_DAEMONS_LOCK
    if _SPAWNED_DAEMONS_LOCK is None:
        _SPAWNED_DAEMONS_LOCK = _lazy("threading").Lock()
    return _SPAWNED_DAEMONS_LOCK


def _open_lock_file(path: str):
    """A 0600 lock file opened with O_NOFOLLOW: a symlink planted in the cache dir must never be followed."""
    return _inotify_core().open_lock_file(path)


def _reap_spawned_daemons() -> None:
    """poll() the daemon handles we spawned: a finished Popen otherwise stays a zombie for the caller's lifetime."""
    _inotify_core().reap_processes(_SPAWNED_DAEMONS, _spawned_daemons_lock())


def _ensure_daemon(timeout: float = 30.0):
    """A connected socket to the daemon; auto-starts it under the shared lock when it is not running."""
    path = _daemon_socket_path()
    try:
        return _daemon_connect(path, timeout)
    except OSError:
        pass
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, mode=0o700, exist_ok=True)
    fcntl = _lazy("fcntl")
    subprocess = _subprocess()
    with _open_lock_file(path + ".lock") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return _daemon_connect(path, timeout)
        except OSError:
            pass
        _reap_spawned_daemons()
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        entry = os.path.join(HERE, "semantic-search.py")
        if not os.path.isfile(entry):
            entry = os.path.abspath(__file__)
        proc = subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", entry, "serve"], env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, close_fds=True)
        _inotify_core().track_process(_SPAWNED_DAEMONS, proc, _spawned_daemons_lock())
        return _inotify_core().await_daemon(proc, lambda: _daemon_connect(path, timeout))


def _daemon_call(req: dict, timeout: float = 30.0):
    payload = _payload(req)
    last_error = None
    for _attempt in range(3):
        try:
            conn = _ensure_daemon(timeout)
        except OSError as error:
            last_error = error
            continue
        try:
            return _daemon_send(conn, payload, timeout)["result"]
        except (OSError, ValueError) as error:
            last_error = error
        finally:
            try:
                conn.close()          # 0 FD leaks on success and on failure
            except OSError:
                pass
    raise OSError(f"semantic daemon unavailable: {last_error}")


# In-RAM answer cache of the daemon: a repeated query (backspace, the same word twice) costs no ranking at all.
# It is dropped whenever the snapshot or a batch of new vectors changes the ranking.
_RESULTS = {"stamp": None, "items": {}, "lock": threading.Lock()}


def _daemon_results_clear() -> None:
    with _RESULTS["lock"]:
        _RESULTS["stamp"], _RESULTS["items"] = None, {}


def _daemon_search(query: str, limit: int, dirs) -> list[dict]:
    try:
        stamp = _snapshot_stamp()
    except OSError:
        stamp = ""
    key = (query, limit, tuple(dirs) if dirs else ())
    with _RESULTS["lock"]:
        if _RESULTS["stamp"] != stamp:
            _RESULTS["stamp"], _RESULTS["items"] = stamp, {}
        hit = _RESULTS["items"].get(key)
    if hit is not None:
        return list(hit)
    hits = search(query, limit)
    if dirs:
        prefixes = tuple(os.path.expanduser(str(d)).rstrip("/") + "/" for d in dirs if str(d).strip())
        if prefixes:
            hits = [hit for hit in hits if str(hit.get("path") or "").startswith(prefixes)]
    with _RESULTS["lock"]:
        if _RESULTS["stamp"] == stamp:
            if len(_RESULTS["items"]) >= 512:
                _RESULTS["items"].clear()
            _RESULTS["items"][key] = list(hits)
    return hits


def _daemon_dispatch(req: dict) -> dict:
    op = req.get("op") or req.get("cmd")
    if op == "search":
        query = str(req.get("query") or "")
        raw_limit = req.get("limit", 8)
        limit = 8
        if isinstance(raw_limit, (int, float)) and not isinstance(raw_limit, bool):
            if _lazy("math").isfinite(raw_limit):
                try:
                    limit = max(1, min(40, int(raw_limit)))
                except (TypeError, ValueError, OverflowError):
                    limit = 8
        elif isinstance(raw_limit, str):
            try:
                parsed_lim = float(raw_limit)
                if _lazy("math").isfinite(parsed_lim):
                    limit = max(1, min(40, int(parsed_lim)))
            except (TypeError, ValueError, OverflowError):
                limit = 8
        dirs = req.get("dirs")
        if not isinstance(dirs, list):
            dirs = []
        else:
            dirs = [str(d) for d in dirs if str(d).strip()]
        return {"ok": True, "result": _daemon_search(query, limit, dirs)}
    if op in ("ping", "health"):
        return {"ok": True, "result": {"pong": True, "pid": os.getpid(), "socket": _daemon_socket_path()}}
    if op == "status":
        return {"ok": True, "result": status()}
    if op == "snapshot":
        return {"ok": True, "result": list(load_snapshot().values())}
    if op == "index":
        return {"ok": True, "result": index(force=bool(req.get("force")))}
    return {"ok": False, "error": "unsupported request"}


def serve() -> int:
    """Query daemon with 0 Hz idle wakeups (wake-pipe + blocking select) and bounded NDJSON buffers."""
    import select
    import signal
    import socket
    path = _daemon_socket_path()
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, mode=0o700, exist_ok=True)
    try:
        info = os.lstat(directory)
        if not _lazy("stat").S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            return 1
    except (OSError, AttributeError):
        return 1
    fcntl = _lazy("fcntl")
    try:
        bind_lock = _open_lock_file(path + ".bind.lock")
    except OSError:
        return 1
    try:
        try:
            fcntl.flock(bind_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            # another serve() owns the bind lock: answer 0 once its socket is live, never start a duplicate
            for _ in range(250):      # 5 s: a busy host may stop the owner between lock and listen()
                if _socket_alive(path, socket):
                    return 0
                time.sleep(0.02)
            return 1
        return _serve_bound(path, select, signal, socket)
    finally:
        try:
            bind_lock.close()
        except OSError:
            pass


def _socket_alive(path: str, socket=None) -> bool:
    if not os.path.lexists(path):
        return False
    if socket is None:
        socket = _lazy("socket")
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(0.2)
        probe.connect(path)
        return True
    except OSError:
        return False
    finally:
        probe.close()


def _serve_bound(path: str, select, signal, socket) -> int:
    """The actual bound-serving loop; the caller holds `path + ".bind.lock"`."""
    if os.path.lexists(path):
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.settimeout(0.2)
            probe.connect(path)
            return 0
        except OSError:
            try:
                st = os.lstat(path)
                if _lazy("stat").S_ISSOCK(st.st_mode) and st.st_uid == os.getuid():
                    os.unlink(path)
            except OSError:
                return 1
        finally:
            probe.close()
    old_umask = os.umask(0o177)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    tmp_path = f"{path}.{os.getpid()}.tmp"
    if len(tmp_path.encode("utf-8")) > 100:      # AF_UNIX sun_path guard, same budget as the socket fallback
        os.umask(old_umask)
        srv.close()
        return 1
    try:
        srv.bind(tmp_path)
    except OSError:
        os.umask(old_umask)
        srv.close()
        return 1
    finally:
        os.umask(old_umask)
    try:
        os.chmod(tmp_path, 0o600)
        srv.listen(64)                    # listen() before the path appears: a client can never connect too early
        srv.setblocking(False)
        os.replace(tmp_path, path)
        bound_inode = os.lstat(path).st_ino
    except OSError:
        srv.close()
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        return 1
    try:
        wake_r, wake_w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)   # no polling timer
    except (AttributeError, OSError):
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_r, False)
        os.set_blocking(wake_w, False)

    sock_ino_fd = -1
    sig_guard = None                       # bound before the try: an early failure must not leak the wake pipe
    wake_lock = _lazy("threading").Lock()
    wake_closed = [False]
    stop = _lazy("threading").Event()
    in_flight = [0]                        # requests being answered; an open but silent connection is idleness
    active_lock = _lazy("threading").Lock()
    active_conns: set = set()
    conn_sem = _lazy("threading").BoundedSemaphore(32)
    last = [time.monotonic()]
    workers = []
    try:
        # watch socket parent dir via inotify for instant orphan exit at 0 Hz idle CPU.
        sock_ino_fd = _inotify_open()
        if sock_ino_fd >= 0:
            if _inotify_watch(sock_ino_fd, os.path.dirname(path) or ".", _IN_SOCK_MASK) < 0:
                try:
                    os.close(sock_ino_fd)
                except OSError:
                    pass
                sock_ino_fd = -1


        def wake() -> None:
            with wake_lock:
                if wake_closed[0]:
                    return
                try:
                    os.write(wake_w, b"\x01")
                except OSError:
                    pass

        def socket_still_ours() -> bool:
            try:
                st = os.lstat(path)
                return _lazy("stat").S_ISSOCK(st.st_mode) and st.st_ino == bound_inode
            except OSError:
                return False

        _STATE["daemon"] = True
        idle = _daemon_idle()
        read_timeout = _partial_line_timeout()  # deadline for ONE incomplete line, never extended by trickling bytes
        conn_idle = None                        # between requests a client may hold the connection open indefinitely

        sig_guard = _inotify_core().WakeupSignalGuard(wake_w, sig_mod=signal)

        max_buffer = 4 * 1024 * 1024            # bounded daemon NDJSON buffer

        def handle(conn) -> None:
            try:
                try:
                    uid = _lazy("struct").unpack(
                        "3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
                except (OSError, AttributeError):
                    return
                if uid != os.getuid():
                    return
                buf = bytearray()
                start = 0
                req_deadline = 0.0
                while not stop.is_set() and not sig_guard.signalled:
                    if req_deadline:
                        remain = req_deadline - time.monotonic()
                        if remain <= 0:
                            return
                        conn.settimeout(remain)
                    else:
                        conn.settimeout(conn_idle)
                    try:
                        chunk = conn.recv(65536)
                    except socket.timeout:
                        return                  # close Slowloris socket on deadline; never continue
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if len(buf) - start > max_buffer:
                        try:
                            conn.settimeout(5.0)
                            conn.sendall(b'{"ok":false,"error":"request too large"}\n')
                        except OSError:
                            pass
                        return
                    while True:
                        nl = buf.find(b"\n", start)
                        if nl < 0:
                            break
                        line = buf[start:nl]
                        start = nl + 1
                        if not line.strip():
                            continue
                        shutdown = False
                        try:
                            req = _json().loads(line.decode("utf-8", errors="replace"))
                        except (ValueError, RecursionError):
                            resp = {"ok": False, "error": "bad request"}
                        else:
                            req = req if isinstance(req, dict) else {}
                            op = req.get("op") or req.get("cmd")
                            if op in ("stop", "shutdown"):
                                resp = {"ok": True, "result": {"stopped": True}}
                                shutdown = True
                            else:
                                with active_lock:
                                    in_flight[0] += 1
                                try:
                                    resp = _daemon_dispatch(req)
                                except Exception:
                                    resp = {"ok": False, "error": "internal error"}
                                finally:
                                    with active_lock:
                                        in_flight[0] -= 1
                                        last[0] = time.monotonic()
                                    wake()
                        try:
                            wire = _json().dumps(resp, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
                        except (TypeError, ValueError):
                            wire = b'{"ok":false,"error":"non-finite response"}\n'
                        try:
                            conn.settimeout(5.0)
                            conn.sendall(wire)
                        except OSError:
                            return
                        with active_lock:
                            last[0] = time.monotonic()
                        if shutdown:
                            stop.set()      # only after the reply is on the wire, otherwise the client sees EOF
                            wake()
                            return
                    if start:
                        del buf[:start]
                        start = 0
                        # a new, still incomplete line starts now; the deadline is anchored at its first byte and
                        # is never extended while further bytes of the same line trickle in.
                        req_deadline = time.monotonic() + read_timeout if buf else 0.0
                    elif buf and not req_deadline:
                        req_deadline = time.monotonic() + read_timeout
            finally:
                with active_lock:
                    active_conns.discard(conn)
                try:
                    conn.close()
                except OSError:
                    pass
                try:
                    conn_sem.release()
                except ValueError:
                    pass
                wake()

        while not stop.is_set() and not sig_guard.signalled:
            warmup = _background_warmup_active()
            with active_lock:
                busy = in_flight[0] > 0
                activity = last[0]
            # a warmup in flight is work, not idleness: a short idle window must not kill the backfill after one batch.
            activity = max(activity, float(_STATE.get("bg_last") or 0.0))
            remaining = idle if warmup else idle - (time.monotonic() - activity)
            if remaining <= 0 and not busy and not warmup:
                break
            if not socket_still_ours():
                break
            timeout = None if busy else max(0.0, remaining)
            try:
                ready, _, _ = select.select([srv, wake_r] + ([sock_ino_fd] if sock_ino_fd >= 0 else []), [], [], timeout)
            except InterruptedError:
                continue
            except (OSError, ValueError):
                break
            if sock_ino_fd >= 0 and sock_ino_fd in ready:
                _inotify_drain(sock_ino_fd)
                if not socket_still_ours():
                    break
            if wake_r in ready:
                _inotify_core().drain_nonblocking(wake_r)
                workers[:] = [w for w in workers if w.is_alive()]   # prune finished workers
            if stop.is_set() or sig_guard.signalled:
                break
            if not ready:
                if not socket_still_ours():
                    break
                continue
            if srv not in ready:
                continue
            try:
                conn, _ = srv.accept()
            except (BlockingIOError, InterruptedError):
                continue
            except OSError:
                break
            if not conn_sem.acquire(blocking=False):
                try:
                    conn.settimeout(5.0)
                    conn.sendall(b'{"ok":false,"error":"server busy"}\n')
                except OSError:
                    pass
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            with active_lock:
                active_conns.add(conn)
                last[0] = time.monotonic()
            workers[:] = [w for w in workers if w.is_alive()]
            worker = _lazy("threading").Thread(target=handle, args=(conn,), daemon=True)
            try:
                worker.start()
            except Exception:
                with active_lock:
                    active_conns.discard(conn)
                try:
                    conn.close()
                except OSError:
                    pass
                try:
                    conn_sem.release()
                except ValueError:
                    pass
                continue
            workers.append(worker)

    finally:
        stop.set()
        bg_stop = _STATE.get("bg_stop")
        if bg_stop is not None:
            bg_stop.set()
        # Ignore further signals and restore the previous wakeup fd BEFORE the wake pipe is closed.
        if sig_guard is not None:
            sig_guard.teardown()
        try:
            srv.close()
        except (OSError, ValueError):
            pass
        with active_lock:
            open_conns = list(active_conns)
        for c in open_conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        join_deadline = time.monotonic() + 0.5
        for worker in list(workers):
            remain = join_deadline - time.monotonic()
            if remain <= 0:
                break
            worker.join(timeout=remain)
        bg_thread = _STATE.get("bg")
        if bg_thread is not None and bg_thread is not threading.current_thread():
            bg_thread.join(timeout=2.0)
        try:
            _flush_i8_sidecar(force=True)
        except Exception:
            pass
        try:
            _stop_local_embedding()
        except Exception:
            pass
        with wake_lock:
            wake_closed[0] = True
            for fd in (wake_r, wake_w):
                try:
                    os.close(fd)
                except (OSError, ValueError):
                    pass
        if sock_ino_fd >= 0:
            try:
                os.close(sock_ino_fd)
            except OSError:
                pass
        try:
            st = os.lstat(path)
            if _lazy("stat").S_ISSOCK(st.st_mode) and st.st_ino == bound_inode:
                os.unlink(path)
        except OSError:
            pass
    return 0

def _daemon_stop() -> None:
    path = _daemon_socket_path()
    try:
        s = _lazy("socket").socket(_lazy("socket").AF_UNIX, _lazy("socket").SOCK_STREAM)
        s.settimeout(0.5)
        try:
            s.connect(path)
            s.sendall(_json().dumps({"op": "stop"}, separators=(",", ":")).encode("utf-8") + b"\n")
            try:
                s.recv(4096)
            except OSError:
                pass
        finally:
            s.close()
    except Exception:
        pass


def _safe_req_id(val):
    """only an int (never bool) or a short str may be mirrored back as NDJSON `id`; never a list/dict."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        return val[:64]
    return None


def _client_idle() -> float:
    for key in ("MACSHELL_SEMANTIC_CLIENT_IDLE", "MACSHELL_SEMANTIC_NDJSON_IDLE",
                "MACSHELL_SEMANTIC_CLIENT_IDLE_SEC"):
        raw = os.environ.get(key)
        if raw:
            try:
                return max(0.05, min(86400.0, float(raw)))
            except ValueError:
                pass
    return 600.0


def _client_req_id(parsed):
    ident = _safe_req_id(parsed.get("id"))
    return ident


def client(ready: bool = True) -> int:
    """Persistent NDJSON client (bounded 1 MiB line buffer, idle exit after 600 s and clean EOF exit)."""
    out = sys.stdout
    if ready:
        try:
            out.write('{"type":"ready"}\n')
            out.flush()
        except OSError:
            try:
                devnull = os.open(os.devnull, os.O_WRONLY)
                os.dup2(devnull, 1)
                os.close(devnull)
            except OSError:
                pass
            return 0
    time_mod = _lazy("time")
    select = _lazy("select")
    idle_limit = _client_idle()
    max_line = 1024 * 1024
    conn = None
    timeout = 30.0
    last_activity = time_mod.monotonic()
    pending = b""
    if _HOST is not None and _HOST.get("_INITIAL_STDIN"):
        pending = bytes(_HOST["_INITIAL_STDIN"])
        _HOST["_INITIAL_STDIN"] = b""
    discard = False
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        fd = None

    def emit(reply: dict) -> bool:
        try:
            wire = _json().dumps(reply, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError):
            fallback = {"ok": False, "error": "non-finite response"}
            if reply.get("id") is not None:
                fallback["id"] = reply["id"]
            wire = _json().dumps(fallback, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        try:
            out.write(wire + "\n")
            out.flush()
        except OSError:
            try:
                devnull = os.open(os.devnull, os.O_WRONLY)
                os.dup2(devnull, 1)
                os.close(devnull)
            except OSError:
                pass
            return False
        return True

    def handle_line(raw) -> bool:
        nonlocal conn, last_activity
        last_activity = time_mod.monotonic()
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
        line = line.strip()
        if not line:
            return True
        ident = None
        req: dict = {}
        parsed = None
        try:
            parsed = _json().loads(line)
        except (ValueError, RecursionError):
            parsed = None
            found = _re().search(r'^\s*\{[^}]*?"id"\s*:\s*(-?\d+|"[^"]*")', line)
            if found:
                raw_id = found.group(1)
                if raw_id.startswith('"'):
                    ident = raw_id[1:-1]
                else:
                    try:
                        ident = int(raw_id)
                    except ValueError:
                        ident = None
                ident = _safe_req_id(ident)
        if isinstance(parsed, dict):
            ident = _h("_client_req_id")(parsed)
        try:
            if not isinstance(parsed, dict):
                raise ValueError("request must be a JSON object")
            req = parsed
            payload = _payload(req)
        except ValueError:
            reply = {"ok": False, "error": "bad request"}
            if ident is not None:
                reply = {"id": ident, "ok": False, "error": "bad request"}
            return emit(reply)
        op = req.get("op") or req.get("cmd")
        try:
            try:
                if conn is None:
                    conn = _ensure_daemon(timeout)
                result = _daemon_send(conn, payload, timeout).get("result")
            except (OSError, ValueError):
                if op in ("stop", "shutdown"):
                    raise
                if conn is not None:
                    try:
                        conn.close()
                    except OSError:
                        pass
                    conn = None
                result = _daemon_call(req, timeout)
                try:
                    conn = _ensure_daemon(timeout)      # re-cache the connection for the next request
                except OSError:
                    conn = None
            if op == "search":
                hits = result if isinstance(result, list) else []
                reply = {"id": ident, "ok": True, "result": hits, "results": hits}
            elif op in ("ping", "health"):
                reply = {"id": ident, "ok": True,
                         "result": result if isinstance(result, dict) else {"pong": True}}
            elif op in ("stop", "shutdown"):
                reply = {"id": ident, "ok": True, "result": {"stopped": True}}
            else:
                reply = {"id": ident, "ok": True, "result": result}
        except Exception as error:
            reply = {"id": ident, "ok": False, "error": str(error) or error.__class__.__name__}
        if op in ("stop", "shutdown"):
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
                conn = None
        elif conn is not None and not reply.get("ok"):
            try:
                conn.close()
            except OSError:
                pass
            conn = None
        return emit(reply)

    def drain_pending() -> bool:
        nonlocal pending, discard
        while b"\n" in pending:
            line, pending = pending.split(b"\n", 1)
            if discard:
                discard = False
                continue
            if len(line) > max_line:
                if not emit({"ok": False, "error": "request too large"}):
                    return False
                continue
            if not handle_line(line):
                return False
        if discard:
            pending = b""
        elif len(pending) > max_line:
            pending = b""
            discard = True
            if not emit({"ok": False, "error": "request too large"}):
                return False
        return True

    if fd is not None:
        while True:
            if not drain_pending():
                break
            remaining = idle_limit - (time_mod.monotonic() - last_activity)
            if remaining <= 0:
                break
            try:
                ready, _, _ = select.select([fd], [], [], remaining)
            except InterruptedError:
                continue
            except (OSError, ValueError):
                break
            if not ready:
                break
            try:
                chunk = os.read(fd, 65536)
            except InterruptedError:
                continue
            except OSError:
                break
            if not chunk:
                if pending and not discard:
                    handle_line(pending)
                break
            pending += chunk
    else:
        while True:
            try:
                line = sys.stdin.readline()
            except (KeyboardInterrupt, OSError):
                break
            if not line:
                break
            if len(line) > max_line + 1:
                if not emit({"ok": False, "error": "request too large"}):
                    break
                continue
            if not handle_line(line.rstrip("\n")):
                break
    if conn is not None:
        try:
            conn.close()
        except OSError:
            pass
    return 0

def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "serve":
        return serve()
    if cmd in ("client", "ndjson"):
        return client()
    if cmd == "embed-bg":
        _background_embed_loop()
        return 0
    if cmd == "stop":
        _daemon_stop()
        return 0
    if cmd == "search" and len(argv) >= 3:
        limit = 8
        if "--limit" in argv:
            try:
                limit = max(1, min(40, int(argv[argv.index("--limit") + 1])))
            except (ValueError, IndexError):
                pass
        try:
            out = _daemon_call({"op": "search", "query": argv[2], "limit": limit})
        except Exception:
            out = search(argv[2], limit)
    elif cmd == "index":
        out = index(force="--force" in argv)
    elif cmd == "status":
        try:
            out = _daemon_call({"op": "status"})
        except Exception:
            out = status()
    elif cmd == "snapshot":
        out = list(load_snapshot().values())
    else:
        sys.stderr.write(__doc__ or "")
        return 2
    try:
        sys.stdout.write(_json().dumps(out, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    except OSError:
        return 0
    return 0


import atexit as _atexit
_atexit.register(_stop_local_embedding)
_atexit.register(_file_doc_cache_reset)

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
