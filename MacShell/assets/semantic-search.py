#!/usr/bin/env python3
"""Thin semantic-search entry point: ready-first NDJSON client, lazy core re-export via __getattr__."""
from __future__ import annotations

import os
import sys

_MODS = {}
_CORE = [None]
_INITIAL_STDIN = b""
_LAZY = ("shutil", "sqlite3", "json", "re", "hashlib", "subprocess", "tempfile", "time", "threading",
         "array", "ctypes", "math", "socket", "select", "signal", "struct", "fcntl", "errno", "stat",
         "contextlib", "secrets")


def _lazy(name):
    mod = _MODS.get(name)
    if mod is None:
        if name == "importlib.util":
            __import__("importlib.util")
            mod = sys.modules["importlib.util"]
        elif name == "http.client":
            __import__("http.client")
            mod = sys.modules["http.client"]
        else:
            mod = __import__(name, fromlist=["*"])
        _MODS[name] = mod
    return mod


_BOOT = None


def _boot():
    global _BOOT
    if _BOOT is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_launcher_boot.py")
        ns = {"__name__": "macshell_launcher_boot", "__file__": path, "__package__": None}
        with open(path, "r", encoding="utf-8") as fh:
            exec(compile(fh.read(), path, "exec"), ns)
        _BOOT = ns
    return _BOOT


def _get_core():
    core = _CORE[0]
    if core is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "semantic_search_core.py")
        if not os.path.isfile(path):
            raise RuntimeError("semantic_search_core.py not found next to semantic-search.py")
        core = _boot()["load_core_module"]("macshell_semantic_search_core", path)
        core.bind(globals())
        _CORE[0] = core
    return core


def __getattr__(name):
    if name == "http":
        __import__("http.client")
        mod = sys.modules["http"]
        globals()[name] = mod
        return mod
    if name in _LAZY:
        mod = _lazy(name)
        globals()[name] = mod
        return mod
    value = getattr(_get_core(), name)
    globals()[name] = value
    return value


def _get(name):
    if name in globals():
        return globals()[name]
    return __getattr__(name)


def _safe_req_id(val):
    """AI3-BUG-011: only an int (never bool) or a short str may be mirrored back as NDJSON `id`."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        return val[:64]
    return None


def _client_req_id(parsed):
    ident = _safe_req_id(parsed.get("id"))
    return ident


def _embed_server_argv(prefix, model, flags, port, key_file) -> list[str]:
    """`-ngl 0 --device none`: a CPU-only embedding server never claims the GPU lock nor a GPU device."""
    cleaned = []
    skip = False
    for index, flag in enumerate(flags):
        if skip:
            skip = False
            continue
        if flag in ("--device", "-ngl"):
            if index + 1 < len(flags):
                skip = True
            continue
        cleaned.append(flag)
    argv = [*prefix, "-m", model, *cleaned, "-ngl", "0", "--device", "none",
            "--host", "127.0.0.1", "--port", str(port), "--no-webui"]
    if key_file:
        argv.extend(["--api-key-file", key_file])
    return argv


def client() -> int:
    global _INITIAL_STDIN
    out = sys.stdout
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
    # AI5-PERF-004: wait on select([0]) before importing semantic_search_core (0 core RAM while idle).
    idle = 600.0
    for key in ("MACSHELL_SEMANTIC_CLIENT_IDLE", "MACSHELL_SEMANTIC_NDJSON_IDLE",
                "MACSHELL_SEMANTIC_CLIENT_IDLE_SEC"):
        raw = os.environ.get(key)
        if raw:
            try:
                idle = max(0.05, min(86400.0, float(raw)))
                break
            except ValueError:
                pass
    select = _lazy("select")
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        fd = None
    if fd is not None:
        while True:
            try:
                ready, _, _ = select.select([fd], [], [], idle)
            except InterruptedError:
                continue
            except (OSError, ValueError):
                return 0
            if not ready:
                return 0
            try:
                first = os.read(fd, 65536)
            except InterruptedError:
                continue
            except OSError:
                return 0
            if not first:
                return 0
            _INITIAL_STDIN = first
            break
    return _get_core().client(False)


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd in ("client", "ndjson"):
        return client()
    return _get_core().main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
