#!/usr/bin/env python3
"""Fast full-text + filename + metadata search & Quick Look snippet reader for MacShell Spotlight."""

from __future__ import annotations

import os
import select
import stat
import sys
import time

# This script starts once per debounced keystroke, so its start-up is search latency: pathlib, shutil and subprocess
# stay out of this hot path (we use os.path / which / os.posix_spawn + select.poll), and JSON output is written without
# `import json` (whose decoder pulls in `re`). Together that removes ~20 ms of interpreter start.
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


def _which(name: str) -> str:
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


def _collect_capture(pid: int, r_fd: int, deadline: float, *, read_output: bool = True) -> bytes:
    chunks: list[bytes] = []
    try:
        if not read_output:
            _kill_pid(pid)
            return b""
        poller = select.poll()
        poller.register(r_fd, select.POLLIN)
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                _kill_pid(pid)
                break
            ev = poller.poll(int(rem * 1000) + 1)
            if not ev:
                _kill_pid(pid)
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
    if real.startswith(SENSITIVE_PREFIXES) or any(part in real for part in SENSITIVE_SUBSTRINGS):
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


def safe_stat(p: str) -> tuple[int, float]:
    try:
        st = os.stat(p)
        return int(st.st_size), float(st.st_mtime)
    except OSError:
        return 0, 0.0


def search_files(query: str, root_dir: str, limit: int = 40) -> list[dict]:
    q = query.strip()
    if not q:
        return []
    ql = q.lower()
    root = os.path.expanduser(root_dir)
    if not os.path.exists(root):
        return []

    results: list[dict] = []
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
    # --null puts a NUL between the path and "line:text" so paths containing ':' parse cleanly (BUG-126).
    rg_proc = None
    if len(q) >= 3 and os.path.isdir(root):
        rg = _which("rg")
        if rg:
            rg_proc = _spawn_capture(
                [rg, "--no-heading", "--with-filename", "--line-number", "--ignore-case", "--null",
                 "--max-count", "1", "--max-filesize", "512K", "--max-depth", "4",
                 "--fixed-strings", "--", q] + scan_roots
            )
    rg_deadline = time.monotonic() + 2.0

    # 1. Fast filename/folder scan: depth-first in listing order, folders of a directory before its files.
    scandir = os.scandir
    skip_dirs = SKIP_DIRS
    deadline = time.monotonic() + 1.5      # watchdog: a huge/remote tree must not stall Spotlight
    stack = [(base, 0) for base in reversed(scan_roots)]
    stack_pop = stack.pop
    stack_extend = stack.extend
    while stack and len(results) < cap and time.monotonic() <= deadline:
        dirpath, depth = stack_pop()
        dir_hits: list[tuple[str, str, int]] = []
        file_hits: list[tuple[str, str, int]] = []
        subdirs: list[tuple[str, int]] = []
        try:
            with scandir(dirpath) as it:
                for entry in it:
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
                        # depth-5 folders are matched by name; their contents are never listed.
                        if depth < 4:
                            subdirs.append((entry.path, depth + 1))
                        if ql in name or ql in (low := name.lower()):
                            low = name.lower() if ql in name else low
                            dir_hits.append((entry.path, name, 100 if low.startswith(ql) else 80))
                    elif ql in name or ql in (low := name.lower()):
                        is_dir = False
                        try:
                            if entry.is_symlink():
                                is_dir = entry.is_dir()
                        except OSError:
                            is_dir = False
                        if is_dir and name in skip_dirs:
                            continue
                        low = name.lower() if ql in name else low
                        if is_dir:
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

    if rg_proc is not None:
        pid, r_fd = rg_proc
        raw = _collect_capture(pid, r_fd, max(time.monotonic() + 0.05, rg_deadline), read_output=len(results) < limit)
        if raw and len(results) < limit:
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
                add_hit(fpath, False, f"L{lineno}: {text_hit}", 60)
                if len(results) >= cap:
                    break

    results.sort(key=lambda r: (-int(r["score"]), -float(r["mtime"])))
    return results[:limit]


def read_preview(path_str: str, max_chars: int = 2400) -> dict:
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

    # BUG-109: never open or pass FIFOs / devices / sockets to open() or pdftotext.
    if not stat.S_ISREG(st.st_mode):
        return {"ok": True, "kind": "file", "size": 0, "mtime": mt, "text": ""}

    ext = os.path.splitext(real)[1].lower()
    if ext == ".pdf":
        pdftotext = _which("pdftotext")
        if pdftotext:
            proc = _spawn_capture([pdftotext, "-f", "1", "-l", "2", real, "-"])
            if proc is not None:
                raw = _collect_capture(proc[0], proc[1], time.monotonic() + 2.0)
                return {"ok": True, "kind": "pdf", "size": sz, "mtime": mt,
                        "text": raw.decode("utf-8", errors="replace")[:max_chars].strip()}
        return {"ok": True, "kind": "pdf", "size": sz, "mtime": mt, "text": ""}

    if ext in TEXT_EXTS or sz <= 65536:
        try:
            # O_NOFOLLOW + O_NONBLOCK + fstat(S_ISREG): never follow a swapped symlink and never block on a FIFO.
            fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                fst = os.fstat(fd)
                if not stat.S_ISREG(fst.st_mode):
                    return {"ok": True, "kind": "file", "size": 0, "mtime": float(fst.st_mtime), "text": ""}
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
