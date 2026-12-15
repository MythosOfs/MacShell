#!/usr/bin/env python3
"""Fast full-text + filename + metadata search & Quick Look snippet reader for MacShell Spotlight."""

from __future__ import annotations

import os
import stat
import sys
import time

# This script starts once per debounced keystroke, so its start-up is search latency: pathlib, shutil and subprocess
# load only where a command needs them, and the JSON output is written without `import json` (whose decoder
# pulls in `re`). Together that was two thirds of the interpreter start.
try:
    from _json import encode_basestring_ascii as _quote
except ImportError:                                       # no C accelerator: the plain encoder gives the same text
    from json.encoder import py_encode_basestring_ascii as _quote


def dumps(value) -> str:
    """Compact JSON for the flat results of this script (str, bool, int, float, list, dict), like json.dumps."""
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, dict):
        return "{" + ",".join(_quote(k) + ":" + dumps(v) for k, v in value.items()) + "}"
    return "[" + ",".join(dumps(v) for v in value) + "]"


# Preview must never expose credential stores or system files, and must not follow symlinks.
SENSITIVE_DIR_PARTS = {".ssh", ".gnupg", ".pki", ".aws", ".password-store", ".kube"}
SENSITIVE_PREFIXES = ("/etc", "/proc", "/sys", "/dev", "/root", "/boot")
SENSITIVE_SUBSTRINGS = ("/.local/share/keyrings", "/.mozilla/", "/.config/chromium/", "/.config/google-chrome/")


def _safe_preview_path(p: Path) -> Path | None:
    from pathlib import Path
    try:
        st = p.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return None
    real = Path(os.path.realpath(p))
    if real.parts and set(real.parts) & SENSITIVE_DIR_PARTS:
        return None
    s = str(real)
    if s.startswith(SENSITIVE_PREFIXES) or any(part in s for part in SENSITIVE_SUBSTRINGS):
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


def safe_stat(p) -> tuple[int, float]:
    try:
        st = os.stat(p)
        return int(st.st_size), float(st.st_mtime)
    except OSError:
        return 0, 0.0


def search_files(query: str, root_dir: str, limit: int = 40) -> list[dict[str, Any]]:
    q = query.strip()
    if not q:
        return []
    ql = q.lower()
    root = os.path.expanduser(root_dir)
    if not os.path.exists(root):
        return []

    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    cap = limit * 2                                       # hard global cap: a deep walk cannot grow unbounded

    def add_hit(path_str: str, is_dir: bool, snippet: str, score: int) -> None:
        if path_str in seen or len(results) >= cap:
            return
        seen.add(path_str)
        sz, mt = safe_stat(path_str)
        results.append({
            "path": path_str,
            "isDir": is_dir,
            "snippet": snippet[:160],
            "size": sz,
            "mtime": mt,
            "score": score,
        })

    # Prioritizes Desktop, Documents, Downloads, Notes, Projects
    scan_roots = [p for p in (os.path.join(root, name) for name in
                              ("Documents", "Desktop", "Downloads", "Pictures", "Notes", "Projects", "src"))
                  if os.path.isdir(p)] or [root]

    # 2. Full-text content search via ripgrep (when installed and query >= 3 chars). It starts before the name scan
    # and runs beside it; its output is only read when the names did not fill the list.
    rg_proc = None
    if len(q) >= 3 and os.path.isdir(root):
        import shutil
        import subprocess
        rg = shutil.which("rg")
        if rg:
            try:
                rg_proc = subprocess.Popen(
                    [rg, "--no-heading", "--with-filename", "--line-number", "--ignore-case",
                     "--max-count", "1", "--max-filesize", "512K", "--max-depth", "4",
                     "--fixed-strings", "--", q] + scan_roots,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            except OSError:
                rg_proc = None
    rg_deadline = time.monotonic() + 2.0

    # 1. Fast filename/folder scan: depth-first in listing order, folders of a directory before its files.
    deadline = time.monotonic() + 1.5      # watchdog: a huge/remote tree must not stall Spotlight
    stack = [(base, 0) for base in reversed(scan_roots)]
    while stack and len(results) < cap and time.monotonic() <= deadline:
        dirpath, depth = stack.pop()
        dirs, files, subdirs = [], [], []
        try:
            with os.scandir(dirpath) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    try:
                        is_dir = entry.is_dir()
                    except OSError:
                        is_dir = False
                    if not is_dir:
                        files.append(name)
                    elif name not in SKIP_DIRS:
                        dirs.append(name)
                        # depth-5 folders are matched by name; their contents are never listed. Links are not followed.
                        if depth < 4 and not entry.is_symlink():
                            subdirs.append((entry.path, depth + 1))
        except OSError:
            continue
        for names, is_dir, starts, contains in ((dirs, True, 100, 80), (files, False, 95, 75)):
            for name in names:
                low = name.lower()
                if ql in low:
                    add_hit(os.path.join(dirpath, name), is_dir, "", starts if low.startswith(ql) else contains)
        stack.extend(reversed(subdirs))

    if rg_proc is not None:
        try:
            if len(results) >= limit:
                rg_proc.kill()
            out, _ = rg_proc.communicate(timeout=max(0.05, rg_deadline - time.monotonic()))
            for line in out.splitlines() if len(results) < limit else ():
                parts = line.split(":", 2)
                if len(parts) < 3:
                    continue
                fpath, lineno, text_hit = parts[0], parts[1], parts[2].strip()
                add_hit(fpath, False, f"L{lineno}: {text_hit}", 60)
                if len(results) >= cap:
                    break
        except Exception:
            rg_proc.kill()
            rg_proc.wait()

    results.sort(key=lambda r: (-int(r["score"]), -float(r["mtime"])))
    return results[:limit]


def read_preview(path_str: str, max_chars: int = 2400) -> dict[str, Any]:
    from pathlib import Path
    p = Path(path_str).expanduser()
    if not p.exists():
        return {"ok": False, "error": "missing"}
    safe = _safe_preview_path(p)
    if safe is None:
        return {"ok": False, "error": "forbidden"}
    p = safe
    sz, mt = safe_stat(p)
    if p.is_dir():
        try:
            entries = sorted(e.name for e in p.iterdir() if not e.name.startswith("."))[:16]
        except OSError:
            entries = []
        return {"ok": True, "kind": "dir", "size": sz, "mtime": mt, "text": "\n".join(entries), "count": len(entries)}

    ext = p.suffix.lower()
    if ext == ".pdf":
        import shutil
        import subprocess
        pdftotext = shutil.which("pdftotext")
        if pdftotext:
            try:
                proc = subprocess.run([pdftotext, "-f", "1", "-l", "2", str(p), "-"], capture_output=True, text=True, timeout=2.0, check=False)
                return {"ok": True, "kind": "pdf", "size": sz, "mtime": mt, "text": proc.stdout[:max_chars].strip()}
            except Exception:
                pass
        return {"ok": True, "kind": "pdf", "size": sz, "mtime": mt, "text": ""}

    if ext in TEXT_EXTS or sz <= 65536:
        try:
            # O_NOFOLLOW: even if the path is swapped to a symlink after the check, the open fails.
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                raw = os.read(fd, max_chars * 2)
            finally:
                os.close(fd)
            if b"\x00" not in raw:
                return {"ok": True, "kind": "text", "size": sz, "mtime": mt, "text": raw.decode("utf-8", errors="replace")[:max_chars]}
        except OSError:
            pass
    return {"ok": True, "kind": "file", "size": sz, "mtime": mt, "text": ""}


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[1] == "search":
        root_dir = argv[3] if len(argv) >= 4 else os.path.expanduser("~")
        sys.stdout.write(dumps(search_files(argv[2], root_dir)))
        return 0
    if len(argv) >= 3 and argv[1] == "preview":
        sys.stdout.write(dumps(read_preview(argv[2])))
        return 0
    sys.stdout.write("[]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
