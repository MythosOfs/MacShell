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
def _token_re():
    return _re().compile(r"[\wÄÖÜäöüß-]{2,}", _re().UNICODE)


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
    if isinstance(dirs, list) and dirs:
        return [d for d in dirs if isinstance(d, str) and d.strip()]
    return [str(_Path(os.path.expanduser("~")) / d) for d in DEFAULT_DIRS]


def _clean(text: str, limit: int = MAX_TEXT) -> str:
    return _re().sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(text or ""))[:limit]


def _run_text(cmd: list[str], timeout: float = 2.0) -> str:
    try:
        proc = _subprocess().run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, _subprocess().SubprocessError):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


def file_documents(limit: int = 800) -> list[dict]:
    docs: list[dict] = []
    seen: set[str] = set()
    for root in configured_dirs():
        base = _Path(os.path.expanduser(root))
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS]
            if len(_Path(dirpath).relative_to(base).parts) >= 3:
                dirnames[:] = []
            for name in filenames:
                if name.startswith(".") or len(docs) >= limit:
                    continue
                p = _Path(dirpath) / name
                if p.suffix.lower() not in TEXT_EXTS:
                    continue
                key = str(p)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    st = p.stat()
                    if not (0 < st.st_size <= 512 * 1024):
                        continue
                    raw = p.read_bytes()[:MAX_TEXT * 2]
                except OSError:
                    continue
                if b"\x00" in raw:
                    continue
                text = raw.decode("utf-8", errors="replace")
                docs.append({"id": "file:" + key, "kind": "file", "title": name, "text": _clean(text),
                             "path": key, "mtime": float(st.st_mtime)})
    return docs


def screenshot_documents(limit: int = 500) -> list[dict]:
    db_path = _xdg("XDG_CACHE_HOME", _Path(os.path.expanduser("~")) / ".cache") / "macbar" / "screenshot-search" / "index.sqlite3"
    if not db_path.is_file():
        return []
    docs: list[dict] = []
    try:
        uri = db_path.as_uri() + "?mode=ro"
        with _lazy("contextlib").closing(_sqlite3().connect(uri, uri=True, timeout=1)) as db:
            rows = db.execute("SELECT path, title, description, tags, ocr, modified FROM shots "
                              "ORDER BY modified DESC LIMIT ?", (limit,)).fetchall()
    except _sqlite3().Error:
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


def materialize(docs: list[dict], force: bool = False) -> dict:
    """Write changed documents only. Returns counts plus the file->id map for search result mapping."""
    out_dir = docs_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    state = _read_state()
    if force:
        state = {}
    changed = 0
    new_state: dict[str, dict] = {}
    by_file: dict[str, str] = {}
    for doc in docs:
        content = _doc_content(doc)
        digest = _digest(content)
        fname = _hashlib().sha1(doc["id"].encode("utf-8", "replace")).hexdigest() + ".txt"
        target = out_dir / fname
        entry = state.get(doc["id"])
        if not entry or entry.get("hash") != digest or entry.get("file") != fname or not target.is_file():
            _atomic_write(target, content)
            changed += 1
        new_state[doc["id"]] = {"file": fname, "hash": digest, "kind": doc.get("kind", "")}
        by_file[fname] = doc["id"]
    keep = {v["file"] for v in new_state.values()}
    for path in out_dir.glob("*.txt"):
        if path.name not in keep:
            try:
                path.unlink()
            except OSError:
                pass
    state_changed = new_state != state
    if state_changed:
        _atomic_write(state_path(), _json().dumps(new_state, ensure_ascii=False, separators=(",", ":")))
    snapshot = {"version": 1, "docs": [{k: d.get(k) for k in ("id", "kind", "title", "text", "path", "mtime")}
                                        for d in docs]}
    snap_text = _json().dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
    try:
        old_snap = snapshot_path().read_text(encoding="utf-8")
    except OSError:
        old_snap = ""
    if force or snap_text != old_snap:
        _atomic_write(snapshot_path(), snap_text)
        _write_search_db(snapshot["docs"])
    elif _search_db_stamp() != _snapshot_stamp():
        _write_search_db(snapshot["docs"])      # no db yet (first run after an update) or a failed earlier write
    return {"docs": len(docs), "changed": changed, "state_written": state_changed,
            "by_file": by_file, "by_id": {d["id"]: d for d in docs}}


# The snapshot is read once per (inode, size, mtime) and kept as plain dicts in RAM: a 2,4 MB snapshot.json used
# to be parsed on every query (AI2-PERF-005). materialize() replaces the file atomically, so the stamp is reliable.
_SNAPSHOT_CACHE = {"key": None, "docs": None, "lock": threading.Lock()}


def load_snapshot() -> dict:
    path = snapshot_path()
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (str(path), st.st_ino, st.st_size, st.st_mtime_ns)
    cache = _SNAPSHOT_CACHE
    if cache["key"] == key and cache["docs"] is not None:
        return cache["docs"]
    try:
        raw = _json().loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    docs = raw.get("docs") if isinstance(raw, dict) else None
    if not isinstance(docs, list):
        return {}
    loaded = {d["id"]: d for d in docs if isinstance(d, dict) and isinstance(d.get("id"), str)}
    with cache["lock"]:
        cache["key"], cache["docs"] = key, loaded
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


def _write_search_db(docs: list) -> None:
    """The snapshot as SQLite for fallback_search: an FTS5 trigram index over the lowercased haystack finds the
    candidate documents, so a query no longer parses the whole snapshot.json (1500 docs x 4000 chars).
    Same documents in the same order as load_snapshot(); stamped with the snapshot it was built from."""
    sqlite3 = _sqlite3()
    target = search_db_path()
    fd, tmp = _tempfile().mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    os.close(fd)
    os.chmod(tmp, 0o600)
    try:
        by_id = {d["id"]: d for d in docs if isinstance(d, dict) and isinstance(d.get("id"), str)}
        with _lazy("contextlib").closing(sqlite3.connect(tmp)) as db:
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
            db.execute("CREATE TABLE docs(pos INTEGER PRIMARY KEY, id TEXT, kind TEXT, title TEXT, text TEXT,"
                       " path TEXT, hay TEXT)")
            db.execute("CREATE VIRTUAL TABLE fts USING fts5(hay, content='docs', content_rowid='pos',"
                       " tokenize='trigram case_sensitive 1')")
            db.executemany("INSERT INTO docs VALUES (?,?,?,?,?,?,?)", (
                (pos, d.get("id"), d.get("kind", "file"), str(d.get("title") or ""), str(d.get("text") or ""),
                 d.get("path", ""), (str(d.get("title") or "") + "\n" + str(d.get("text") or "")).lower())
                for pos, d in enumerate(by_id.values())))
            db.execute("INSERT INTO fts(fts) VALUES('rebuild')")
            db.execute("INSERT INTO meta VALUES('snapshot', ?)", (_snapshot_stamp(),))
            db.commit()
        os.replace(tmp, target)
    except (OSError, UnicodeError, sqlite3.Error):
        try:
            os.unlink(tmp)
        except OSError:
            pass


_DB_CACHE = {"key": None, "conn": None, "lock": threading.Lock()}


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
    cache["conn"], cache["key"] = conn, key
    return conn, key


def _db_search(q: str, terms: list[str], limit: int):
    """fallback_search over the search db; None when the db is missing or older than snapshot.json."""
    sqlite3 = _sqlite3()
    try:
        stamp = _snapshot_stamp()
        db_path = search_db_path()
        cache = _DB_CACHE
        with cache["lock"]:
            db, key = _db_connection(db_path)
            try:
                row = db.execute("SELECT v FROM meta WHERE k='snapshot'").fetchone()
                if not row or row[0] != stamp:
                    return None
                # Python's `term in hay` per term (duplicates count, as before) and the phrase bonus, in SQL.
                cols = " + ".join("(instr(d.hay, ?) > 0)" for _ in terms)
                sel = f"SELECT d.pos, instr(d.hay, ?) > 0, {cols} FROM docs d"
                if all(len(t) >= 3 for t in terms):
                    # trigram: a quoted string matches exactly the documents that contain it as a substring
                    match = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)
                    rows = db.execute(sel + " JOIN fts ON fts.rowid = d.pos WHERE fts MATCH ? ORDER BY d.pos",
                                      (q, *terms, match)).fetchall()
                else:
                    rows = db.execute(sel + " ORDER BY d.pos", (q, *terms)).fetchall()
                scored = []
                for pos, phrase, matched in rows:
                    if not matched:
                        continue
                    score = (20.0 if phrase else 0.0) + matched * 6.0 + min(len(terms), matched) / max(len(terms), 1) * 8.0
                    scored.append((pos, round(score, 2)))
                scored.sort(key=lambda r: -r[1])
                top = scored[:limit]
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
                raise
    except (OSError, UnicodeError, sqlite3.Error):
        return None
    results = []
    for pos, score in top:
        ident, kind, title, text, path = info[pos]
        results.append({"id": ident if ident is not None else "", "kind": kind, "title": _clean(title, 120),
                        "sub": _clean(text.strip().replace("\n", " "), 160), "path": path, "score": score})
    return results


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


def xerj_available(url: str | None = None, timeout: float = 0.3) -> bool:
    target = (url or xerj_url())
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

_EMBED = {"proc": None, "url": "", "key": "", "lock": threading.Lock()}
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
    """ai_core.py, loaded lazily: cpu_llama_prefix keeps the gpu-job PATH wrapper out (AI2-BUG-001), plus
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


# AI3-BUG-012 / AI3-PERF-006: the bearer token of the auto-started embedding server is read from disk once and then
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
    try:
        cache_root().mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(cache_root(), 0o700)
        except OSError:
            pass
        token = _lazy("secrets").token_hex(24)
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, token.encode("ascii"))
        finally:
            os.close(fd)
        try:
            os.chmod(path, 0o600)          # an existing file keeps its old mode without this
        except OSError:
            pass
        _EMBED_KEY_CACHE.update(sig=None, token=token)
        return token
    except OSError:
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


def _drop_embed_api_key() -> None:
    """AI3-BUG-012: the token dies with the server it belongs to, so nothing stale outlives it in the private dir."""
    _EMBED_KEY_CACHE.update(sig=None, token="")
    path = _embed_api_key_path()
    try:
        os.unlink(path)
    except OSError:
        pass


def _stop_local_embedding_locked() -> None:
    proc = _EMBED.get("proc")
    _EMBED.update(proc=None, url="", key="")
    if proc is not None:
        _drop_embed_api_key()          # rotate: the next start creates a fresh 0600 token file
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
    if not key_file or not _embed_key_file_ready(key_file):
        key_file = ""                         # no private key file: start the server without auth rather than garbage
    argv = _h("_embed_server_argv")(prefix, model, flags, port, key_file)
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=env, start_new_session=True, close_fds=True)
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
                _EMBED.update(proc=proc, url=url, key=key)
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
    lexical index immediately and lets _schedule_background_embed() warm the vectors up.
    """
    with _EMBED["lock"]:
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


def _embed_post(url: str, texts: list[str], timeout: float = 30.0) -> list[list[float]] | None:
    safe_url = _loopback_endpoint(url)
    if not safe_url:
        return None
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
        with _lazy("contextlib").closing(http.HTTPConnection(hostport, timeout=timeout)) as conn:
            conn.request("POST", path, body, headers)
            response = conn.getresponse()
            raw = response.read(32 * 1024 * 1024)
            if response.status != 200:
                return None
            data = _json().loads(raw)
    except (OSError, ValueError, _lazy("http.client").HTTPException):
        return None
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) != len(texts):
        return None
    if all(isinstance(r, dict) and isinstance(r.get("index"), int) for r in rows):
        rows = sorted(rows, key=lambda r: r["index"])
    vectors: list[list[float]] = []
    for row in rows:
        vec = row.get("embedding") if isinstance(row, dict) else None
        if not isinstance(vec, list) or not vec:
            return None
        try:
            floats = [float(x) for x in vec]
        except (TypeError, ValueError):
            return None
        norm = sum(x * x for x in floats) ** 0.5
        if norm <= 0 or norm != norm:
            return None
        vectors.append([x / norm for x in floats])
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


# ── AI4-PERF-001: CPU-only SIMD vector engine (libvec_dot.so via stdlib ctypes; 0 external deps) ─────────────

HERE = os.path.dirname(os.path.abspath(__file__))
VEC_ACCEL_LIB_ENV = "MACSHELL_VEC_ACCEL_LIB"
_VEC_ACCEL = {"key": None, "loaded": False, "lib": None, "path": "",
              "dot_f32_batch": None, "dot_i8_batch": None}
_VEC_ACCEL_LOCK = threading.Lock()


def vec_accel_candidates() -> list[str]:
    """Discovery order: MACSHELL_VEC_ACCEL_LIB > ~/.local/lib/macshell-ai > next to semantic-search.py."""
    out: list[str] = []
    override = (os.environ.get(VEC_ACCEL_LIB_ENV) or "").strip()
    if override:
        out.append(os.path.expanduser(override))
    out.append(os.path.join(os.path.expanduser("~"), ".local", "lib", "macshell-ai", "libvec_dot.so"))
    out.append(os.path.join(HERE, "libvec_dot.so"))
    seen: set[str] = set()
    unique: list[str] = []
    for path in out:
        if path and path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def _vec_accel_key(candidates: list[str]):
    key = []
    for path in candidates:
        try:
            st = os.stat(path)
            key.append((path, st.st_ino, st.st_size, st.st_mtime_ns))
        except OSError:
            key.append((path, None))
    return tuple(key)


def _vec_accel_reset() -> None:
    with _VEC_ACCEL_LOCK:
        _VEC_ACCEL.update(key=None, loaded=False, lib=None, path="",
                          dot_f32_batch=None, dot_i8_batch=None)


def _vec_accel():
    """The loaded libvec_dot.so descriptor or None; loaded once via stdlib ctypes, works under -S -I -B."""
    candidates = vec_accel_candidates()
    key = _vec_accel_key(candidates)
    cache = _VEC_ACCEL
    if cache["loaded"] and cache["key"] == key:
        return cache if cache["lib"] is not None else None
    with _VEC_ACCEL_LOCK:
        candidates = vec_accel_candidates()
        key = _vec_accel_key(candidates)
        if cache["loaded"] and cache["key"] == key:
            return cache if cache["lib"] is not None else None
        ctypes = _lazy("ctypes")
        for path in candidates:
            if not os.path.isfile(path):
                continue
            try:
                lib = ctypes.CDLL(path)
                fn = lib.dot_f32_batch
            except (OSError, AttributeError):
                continue
            fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
            fn.restype = None
            i8 = None
            try:
                i8 = lib.dot_i8_batch
                i8.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
                i8.restype = None
            except AttributeError:
                i8 = None
            cache.update(key=key, loaded=True, lib=lib, path=path, dot_f32_batch=fn, dot_i8_batch=i8)
            return cache
        cache.update(key=key, loaded=True, lib=None, path="", dot_f32_batch=None, dot_i8_batch=None)
        return None


def vec_accel_path() -> str:
    accel = _vec_accel()
    return accel["path"] if accel else ""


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


def _dot_f32_batch_simd(mat, qvec, n: int, dim: int, accel=None):
    """Run libvec_dot.dot_f32_batch over `n` contiguous dim-float rows; returns array('f') or None."""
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
    """Pure-stdlib fallback: pre-unpacked array('f') rows with math.sumprod (3.5x faster than zip-sum)."""
    sumprod = _lazy("math").sumprod
    return [sumprod(row, qvec) for row in rows]


class _PackedVectors:
    """In-RAM cosine matrix: one contiguous float32 bytearray plus pre-unpacked array('f') rows."""

    __slots__ = ("ids", "row_of", "n", "dim", "buf", "rows", "_ctypes_mat", "_mat_ptr")

    def __init__(self, entries: dict):
        array = _lazy("array")
        ids: list[str] = []
        raws: list[bytes] = []
        dim = 0
        for ident, entry in entries.items():
            if not isinstance(entry, (tuple, list)) or len(entry) < 2:
                continue
            raw = entry[1]
            if not isinstance(raw, (bytes, bytearray, memoryview)):
                continue
            raw = bytes(raw)
            if len(raw) < 4 or len(raw) % 4:
                continue
            if not dim:
                dim = len(raw) // 4
            if len(raw) != dim * 4:
                continue
            ids.append(str(ident))
            raws.append(raw)
        self.ids = ids
        self.row_of = {ident: index for index, ident in enumerate(ids)}
        self.n = len(ids)
        self.dim = dim
        self._ctypes_mat = None
        self._mat_ptr = None
        if not ids:
            self.buf = bytearray()
            self.rows = []
            return
        buf = bytearray(self.n * dim * 4)
        rows = []
        offset = 0
        for raw in raws:
            end = offset + len(raw)
            buf[offset:end] = raw
            row = array.array("f")
            row.frombytes(raw)
            rows.append(row)
            offset = end
        self.buf = buf
        self.rows = rows

    def _matrix_pointer(self, ctypes):
        if self._mat_ptr is None:
            self._ctypes_mat = ctypes.c_char.from_buffer(self.buf)
            self._mat_ptr = ctypes.c_void_p(ctypes.addressof(self._ctypes_mat))
        return self._mat_ptr

    def dot_simd(self, qvec):
        """C99-SIMD scores via dot_f32_batch; None when libvec_dot.so is not loaded."""
        if len(qvec) != self.dim:
            return None
        accel = _vec_accel()
        if not accel or not accel.get("dot_f32_batch"):
            return None
        if not self.n:
            return _lazy("array").array("f")
        ctypes = _lazy("ctypes")
        array = _lazy("array")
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

    def dot_python(self, qvec):
        """Pre-unpacked array('f') + stdlib math.sumprod fallback scores."""
        if len(qvec) != self.dim:
            return []
        return _dot_f32_batch_python(self.rows, qvec)

    def dot(self, qvec):
        """SIMD when libvec_dot.so is available, otherwise the math.sumprod fallback."""
        scores = self.dot_simd(qvec)
        if scores is not None:
            return scores
        return self.dot_python(qvec)


# Normalised float32 vectors and query vectors in RAM: a warm search does 0 SQLite reads and 0 SHA-256 calls.
_VECTORS = {"key": None, "vectors": {}, "queries": {}, "packed": None, "lock": threading.Lock()}
_STATE = {"daemon": False, "bg": None, "bg_lock": threading.Lock()}
# Online queries win over the background embedding: the daemon yields between batches while a search is running.
_QUERIES = {"active": 0, "lock": threading.Lock()}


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


def _vectors(key: str) -> dict[str, tuple[str, bytes]]:
    cache = _VECTORS
    with cache["lock"]:
        if cache["key"] != key:
            cache["key"], cache["vectors"], cache["queries"], cache["packed"] = key, _read_vectors(key), {}, None
        return cache["vectors"]


def _packed_vectors(key: str) -> _PackedVectors:
    """The loaded vectors packed once into a contiguous SIMD bytearray + pre-unpacked array('f') rows."""
    cache = _VECTORS
    with cache["lock"]:
        if cache["key"] != key:
            cache["key"], cache["vectors"], cache["queries"], cache["packed"] = key, _read_vectors(key), {}, None
        if cache["packed"] is None:
            cache["packed"] = _PackedVectors(cache["vectors"])
        return cache["packed"]


def _store_vectors(key: str, rows: list[tuple[str, str, bytes]]) -> None:
    """Persist new vectors in embeddings.sqlite3 (0600) and put them into the RAM cache as well."""
    if not rows:
        return
    _daemon_results_clear()
    sqlite3 = _sqlite3()
    path = _embed_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        with _lazy("contextlib").closing(sqlite3.connect(str(path), timeout=5)) as db:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS embeddings("
                       "id TEXT NOT NULL, model TEXT NOT NULL, digest TEXT NOT NULL, vec BLOB NOT NULL, "
                       "PRIMARY KEY(id, model))")
            db.executemany("INSERT OR REPLACE INTO embeddings(id, model, digest, vec) VALUES (?,?,?,?)",
                           [(ident, key, digest, raw) for ident, digest, raw in rows])
            db.commit()
    except (OSError, sqlite3.Error):
        pass
    with _VECTORS["lock"]:
        if _VECTORS["key"] == key:
            for ident, digest, raw in rows:
                _VECTORS["vectors"][ident] = (digest, raw)
            _VECTORS["packed"] = None


def _query_vector(endpoint: str, query: str) -> list[float] | None:
    """The query embedding; inside the daemon a small LRU keeps repeat searches at 0 HTTP round trips."""
    cache = _VECTORS
    if _STATE["daemon"]:
        with cache["lock"]:
            hit = cache["queries"].get((endpoint, query))
        if hit is not None:
            return hit
    qvecs = _embed_post(endpoint, [query], timeout=10.0)
    if not qvecs:
        return None
    qvec = qvecs[0]
    if _STATE["daemon"]:
        with cache["lock"]:
            if len(cache["queries"]) >= 256:
                cache["queries"].clear()
            cache["queries"][(endpoint, query)] = qvec
    return qvec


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
    """Warm the missing document vectors on a daemon thread, never on the request path (AI2-BUG-004).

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
        thread = threading.Thread(target=_background_embed_loop, name="semantic-embed", daemon=True)
        _STATE["bg"] = thread
        thread.start()
        return True


def _background_embed_loop() -> None:
    """Embed the missing documents in throttled 8-document batches until every document has a vector (AI2-BUG-004)."""
    try:
        budget = float(os.environ.get("MACSHELL_SEMANTIC_EMBED_BUDGET") or 300.0)
    except ValueError:
        budget = 300.0
    try:
        endpoint, key = _h("embedding_url")()
        if not endpoint:
            return
        deadline = time.monotonic() + max(5.0, budget)
        limit = _max_docs()
        while time.monotonic() < deadline:
            snapshot = load_snapshot()
            if not snapshot:
                return
            vectors = _vectors(key)
            missing = [doc for doc in snapshot.values() if str(doc.get("id") or "") not in vectors]
            if not missing:
                return
            batch = missing[:min(8, limit)]
            got = _embed_post(endpoint, [_doc_input(doc) for doc in batch], timeout=60.0)
            if not got:
                return
            rows = [(str(doc.get("id") or ""), _digest(_doc_content(doc)),
                     _lazy("array").array("f", vec).tobytes()) for doc, vec in zip(batch, got)]
            _store_vectors(key, rows)
            while time.monotonic() < deadline:
                with _QUERIES["lock"]:
                    busy = _QUERIES["active"] > 0
                if not busy:
                    break
                time.sleep(0.01)
    finally:
        if not _STATE["daemon"]:
            _stop_local_embedding()


def _embed_search(query: str, limit: int, endpoint: str, key: str) -> list[dict] | None:
    """Cosine ranking over the in-RAM vectors. None means "vectors not ready": the caller ranks lexically now."""
    snapshot = load_snapshot()
    if not snapshot:
        return None
    docs = _ranked_docs(snapshot, query)
    missing = [doc for doc in docs if str(doc.get("id") or "") not in _vectors(key)]
    if missing and len(missing) <= _embed_sync_max():
        while missing:
            batch = missing[:32]
            got = _embed_post(endpoint, [_doc_input(doc) for doc in batch], timeout=60.0)
            if not got:
                break
            _store_vectors(key, [(str(doc.get("id") or ""), _digest(_doc_content(doc)),
                                  _lazy("array").array("f", vec).tobytes()) for doc, vec in zip(batch, got)])
            missing = missing[len(batch):]
        vectors = _vectors(key)
        missing = [doc for doc in docs if str(doc.get("id") or "") not in vectors]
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
        dim = len(qvec)
        scored = []
        if packed.n and packed.dim == dim:
            scores = packed.dot(qvec)
            for doc in docs:
                idx = packed.row_of.get(str(doc.get("id") or ""))
                if idx is None:
                    continue
                score = float(scores[idx])
                title = str(doc.get("title") or "")
                snippet = str(doc.get("text") or "").strip().replace("\n", " ")
                scored.append((score, {"id": str(doc.get("id") or ""), "kind": doc.get("kind", "file"),
                                       "title": _clean(title, 120), "sub": _clean(snippet, 160),
                                       "path": doc.get("path", ""), "score": round(score * 100.0, 2)}))
    finally:
        with _QUERIES["lock"]:
            _QUERIES["active"] -= 1
    scored.sort(key=lambda r: -r[0])
    return [hit for _, hit in scored[:limit]]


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
    result = materialize(docs, force=force)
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
    return {"docs": len(snap), "kinds": kinds, "xerj": _h("xerj_available")(), "prefix": PREFIX,
            "docs_dir": str(docs_dir())}


# ── persistent query daemon (AI-PERF-008) ───────────────────────────────────

def _daemon_socket_path() -> str:
    for key in ("MACSHELL_SEMANTIC_DAEMON_SOCKET", "MACSHELL_SEMANTIC_SEARCH_SOCKET",
                "MACSHELL_SEMANTIC_SOCKET", "MACSHELL_SEARCH_DAEMON_SOCKET"):
        value = os.environ.get(key)
        if value:
            return os.path.abspath(value)
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(cache, "macbar", "run", "semantic-search.sock")
    if len(path.encode()) > 100:
        import hashlib
        fallback_dir = os.path.join("/tmp", f"macshell-{os.getuid()}")
        path = os.path.join(fallback_dir, f"{hashlib.sha1(path.encode()).hexdigest()[:10]}-sem.sock")
    return path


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


def _daemon_connect(path: str, timeout: float = 10.0, wait: float = 0.0):
    """Connect to the daemon socket. A starting daemon publishes its socket only after listen(), so a refused
    connect (socket exists, no listener yet) is retried; a missing socket only during the auto-start grace."""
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
            if waited >= wait + (0.0 if missing else 1.5):
                raise
            time.sleep(min(0.02, delay))
            delay = min(0.05, delay * 1.5)


def _payload(req: dict) -> bytes:
    return _json().dumps(req, separators=(",", ":")).encode("utf-8") + b"\n"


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
    resp = _json().loads(buf.split(b"\n", 1)[0].decode("utf-8", errors="replace"))
    if not isinstance(resp, dict) or not resp.get("ok"):
        raise RuntimeError(str((resp or {}).get("error") if isinstance(resp, dict) else "daemon error"))
    return resp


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
    with open(path + ".lock", "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return _daemon_connect(path, timeout)
        except OSError:
            pass
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        entry = os.path.join(HERE, "semantic-search.py")
        if not os.path.isfile(entry):
            entry = os.path.abspath(__file__)
        subprocess.Popen([sys.executable, "-S", "-I", "-B", entry, "serve"], env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True)
        return _daemon_connect(path, timeout, wait=5.0)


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
                conn.close()          # AI4-BUG-004: 0 FD leaks on success and on failure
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
        try:
            limit = max(1, min(40, int(req.get("limit", 8))))
        except (TypeError, ValueError):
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
        bind_lock = open(path + ".bind.lock", "a+", encoding="utf-8")
    except OSError:
        return 1
    try:
        try:
            fcntl.flock(bind_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            # another serve() owns the bind lock: answer 0 once its socket is live, never start a duplicate
            for _ in range(100):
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
    if len(tmp_path.encode("utf-8")) > 100:      # AF_UNIX sun_path guard (AI4-BUG-005)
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
        wake_r, wake_w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)   # AI4-PERF-006: no polling timer
    except (AttributeError, OSError):
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_r, False)
        os.set_blocking(wake_w, False)

    def wake() -> None:
        try:
            os.write(wake_w, b"\x01")
        except OSError:
            pass

    _STATE["daemon"] = True
    idle = _daemon_idle()
    stop = _lazy("threading").Event()
    active = [0]
    active_lock = _lazy("threading").Lock()
    last = [time.monotonic()]

    def on_signal(_sig, _frame):
        stop.set()
        wake()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    workers = []
    max_buffer = 4 * 1024 * 1024            # AI4-BUG-011: bounded daemon NDJSON buffer

    def handle(conn) -> None:
        try:
            try:
                uid = _lazy("struct").unpack(
                    "3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            except (OSError, AttributeError):
                return
            if uid != os.getuid():
                return
            conn.settimeout(max(1.0, min(60.0, idle + 5.0)))
            buf = b""
            while not stop.is_set():
                try:
                    chunk = conn.recv(2097152)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                if len(buf) > max_buffer:
                    try:
                        conn.sendall(b'{"ok":false,"error":"request too large"}\n')
                    except OSError:
                        pass
                    return
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    shutdown = False
                    try:
                        req = _json().loads(line.decode("utf-8", errors="replace"))
                    except ValueError:
                        resp = {"ok": False, "error": "bad request"}
                    else:
                        req = req if isinstance(req, dict) else {}
                        op = req.get("op") or req.get("cmd")
                        if op in ("stop", "shutdown"):
                            resp = {"ok": True, "result": {"stopped": True}}
                            shutdown = True
                        else:
                            try:
                                resp = _daemon_dispatch(req)
                            except Exception as error:
                                resp = {"ok": False, "error": str(error)}
                    try:
                        conn.sendall(_json().dumps(resp, separators=(",", ":")).encode("utf-8") + b"\n")
                    except OSError:
                        return
                    if shutdown:
                        stop.set()      # only after the reply is on the wire, otherwise the client sees EOF
                        wake()
                    with active_lock:
                        last[0] = time.monotonic()
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with active_lock:
                active[0] -= 1
                last[0] = time.monotonic()
            wake()

    while not stop.is_set():
        with active_lock:
            busy = active[0] > 0
            remaining = idle - (time.monotonic() - last[0])
        if remaining <= 0 and not busy:
            break
        timeout = None if busy else max(0.0, remaining)
        try:
            ready, _, _ = select.select([srv, wake_r], [], [], timeout)
        except InterruptedError:
            continue
        except (OSError, ValueError):
            break
        if wake_r in ready:
            try:
                while os.read(wake_r, 4096):
                    pass
            except (BlockingIOError, OSError):
                pass
            workers[:] = [w for w in workers if w.is_alive()]   # AI4-BUG-005: prune finished workers
        if stop.is_set():
            break
        if not ready:
            if not os.path.exists(path):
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
        with active_lock:
            active[0] += 1
            last[0] = time.monotonic()
        workers[:] = [w for w in workers if w.is_alive()]
        worker = _lazy("threading").Thread(target=handle, args=(conn,), daemon=True)
        worker.start()
        workers.append(worker)
    for worker in list(workers):
        worker.join(timeout=1.0)          # let an in-flight reply finish before the process exits
    _stop_local_embedding()
    try:
        srv.close()
    except (OSError, ValueError):
        pass
    for fd in (wake_r, wake_w):
        try:
            os.close(fd)
        except (OSError, ValueError):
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
    """AI3-BUG-011: only an int (never bool) or a short str may be mirrored back as NDJSON `id`; never a list/dict."""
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
        out.write('{"type":"ready"}\n')
        out.flush()
    time_mod = _lazy("time")
    select = _lazy("select")
    idle_limit = _client_idle()
    max_line = 1024 * 1024
    conn = None
    timeout = 30.0
    last_activity = time_mod.monotonic()
    pending = b""
    discard = False
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        fd = None

    def emit(reply: dict) -> bool:
        try:
            out.write(_json().dumps(reply, ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()
        except (OSError, ValueError):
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
        except ValueError:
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
                time_mod.sleep(0.02)
                result = _daemon_call(req, timeout)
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
    sys.stdout.write(_json().dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


import atexit as _atexit
_atexit.register(_stop_local_embedding)

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
