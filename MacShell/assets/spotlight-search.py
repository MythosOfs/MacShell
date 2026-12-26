#!/usr/bin/env python3
"""Fast full-text + filename + metadata search & Quick Look snippet reader: thin client shim (<10 ms cold-start).

Search, preview, and compact array('I') trigram index live in `spotlight_search_core.py` and are loaded only after
`{"type":"ready"}\n` is flushed in `client` mode. Importing this module exposes the full core API directly inside
the module namespace for 100% backward compatibility.
"""

from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_CORE_PATH = os.path.join(_HERE, "spotlight_search_core.py")
_CORE_MOD = None
_CORE_LOCK = None


def _load_core_mod_locked():
    global _CORE_MOD
    if _CORE_MOD is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("spotlight_search_core", _CORE_PATH)
        if spec is None or spec.loader is None:
            raise RuntimeError("spotlight_search_core.py not found")
        mod = importlib.util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        _CORE_MOD = mod
    return _CORE_MOD


def _load_core_mod():
    if _CORE_LOCK is not None:
        with _CORE_LOCK:
            return _load_core_mod_locked()
    return _load_core_mod_locked()


def _warm_client_core() -> None:
    try:
        _load_core_mod().warm_client()
    except Exception:
        pass


def __getattr__(name: str):
    return getattr(_load_core_mod(), name)


def _stdin_waiting() -> bool:
    path = os.path.join(_HERE, "_launcher_boot.py")
    ns = {"__name__": "macshell_launcher_boot", "__file__": path, "__package__": None}
    with open(path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), path, "exec"), ns)
    return ns["stdin_waiting"]()


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "client":
        try:
            sys.stdout.write('{"type":"ready"}\n')
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            return 0
        import threading
        global _CORE_LOCK
        _CORE_LOCK = threading.Lock()
        threading.Thread(target=_warm_client_core, name="spotlight-client-warm", daemon=True).start()
        timeout = 600.0
        for key in ("MACSHELL_SPOTLIGHT_SEARCH_CLIENT_IDLE", "MACSHELL_SPOTLIGHT_CLIENT_IDLE", "MACSHELL_CLIENT_IDLE"):
            raw = os.environ.get(key)
            if raw:
                try:
                    timeout = max(0.05, min(86400.0, float(raw)))
                    break
                except ValueError:
                    pass
        import select
        while True:
            try:
                ready_fds, _, _ = select.select([0], [], [], timeout)
                break
            except InterruptedError:
                continue
            except (OSError, ValueError):
                return 0
        if not ready_fds or not _stdin_waiting():
            return 0
        try:
            return _load_core_mod().client_loop(already_ready=True)
        except (BrokenPipeError, OSError):
            try:
                devnull = os.open(os.devnull, os.O_WRONLY)
                os.dup2(devnull, 1)
                os.close(devnull)
            except OSError:
                pass
            return 0
    return _load_core_mod().main(argv)


if __name__ != "__main__":
    # When imported directly (e.g. importlib in tests), populate module globals from core so isolated loads
    # and mock.patch.object() on any symbol work 100% natively.
    with open(_CORE_PATH, encoding="utf-8") as _core_fh:
        _core_src = _core_fh.read()
    exec(compile(_core_src, _CORE_PATH, "exec"), globals())
    del _core_fh, _core_src
else:
    raise SystemExit(main(sys.argv))
