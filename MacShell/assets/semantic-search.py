#!/usr/bin/env python3
"""Semantic Spotlight search over local files, screenshots and clipboard history via xerj.

  semantic-search.py search QUERY [--limit N]   query the xerj node, or the local fallback when it is down
  semantic-search.py index [--force]            incremental re-index (autoindex via xerj when reachable)
  semantic-search.py status                     what the index currently holds

The indexer materialises one small text file per document under ~/.cache/macbar/semantic-index/docs so `xerj
autoindex` can embed it with the node's EmbeddingGemma backend. Only changed documents are rewritten; an unchanged
pass writes nothing at all. When the xerj node is not answering (or no index exists yet), search degrades to a local
token-overlap ranking over the same snapshot, so Spotlight never blocks or crashes.
"""

from __future__ import annotations

import os
import sys
import time

_L = {}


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


def clipboard_documents(limit: int = 200) -> list[dict]:
    if not _shutil().which("cliphist"):
        return []
    lines = _run_text(["cliphist", "list"], 1.5).splitlines()[:limit]
    docs: list[dict] = []
    for line in lines:
        ident, _, text = line.partition("\t")
        if not ident.strip() or not text.strip() or text.startswith("[[ binary data"):
            continue
        docs.append({"id": "clip:" + ident.strip(), "kind": "clipboard", "title": text.strip()[:80],
                     "text": _clean(text), "path": "", "mtime": 0.0})
    return docs


def collect_documents() -> list[dict]:
    docs = file_documents()
    docs += screenshot_documents()
    docs += clipboard_documents()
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
    return {"docs": len(docs), "changed": changed, "state_written": state_changed,
            "by_file": by_file, "by_id": {d["id"]: d for d in docs}}


def load_snapshot() -> dict:
    try:
        raw = _json().loads(snapshot_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    docs = raw.get("docs") if isinstance(raw, dict) else None
    if not isinstance(docs, list):
        return {}
    return {d["id"]: d for d in docs if isinstance(d, dict) and isinstance(d.get("id"), str)}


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
        data = _http_json(target, "POST", f"/{index}/_search", body, 2.5)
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
    docs = snapshot if snapshot is not None else load_snapshot()
    q = str(query or "").strip().lower()
    if not q or not docs:
        return []
    terms = _token_re().findall(q)[:12]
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


def search(query: str, limit: int = 8, url: str | None = None, force_fallback: bool = False) -> list[dict]:
    if not str(query or "").strip():
        return []
    if not force_fallback and xerj_available(url):
        try:
            hits = xerj_search(query, limit, url)
            if hits:
                return hits
        except Exception:
            pass
    return fallback_search(query, limit)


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
        result["xerj"] = run_autoindex(url) if xerj_available(url) else "offline"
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
    return {"docs": len(snap), "kinds": kinds, "xerj": xerj_available(), "prefix": PREFIX,
            "docs_dir": str(docs_dir())}


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "search" and len(argv) >= 3:
        limit = 8
        if "--limit" in argv:
            try:
                limit = max(1, min(40, int(argv[argv.index("--limit") + 1])))
            except (ValueError, IndexError):
                pass
        out = search(argv[2], limit)
    elif cmd == "index":
        out = index(force="--force" in argv)
    elif cmd == "status":
        out = status()
    elif cmd == "snapshot":
        out = list(load_snapshot().values())
    else:
        sys.stderr.write(__doc__ or "")
        return 2
    sys.stdout.write(_json().dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
