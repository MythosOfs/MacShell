#!/usr/bin/env python3
"""App content for MacShell Spotlight: thin NDJSON client shim (<10 ms cold-start).

Daemon, providers, and compact array('I') trigram index live in `spotlight_providers_core.py` and are loaded only
after `{"type":"ready"}\\n` is flushed in `client` mode. Importing this module exposes the full core API directly
inside the module namespace for 100% backward compatibility.
"""

from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_CORE_PATH = os.path.join(_HERE, "spotlight_providers_core.py")
_CORE_MOD = None
_BOOT = None


def _boot():
    global _BOOT
    if _BOOT is None:
        path = os.path.join(_HERE, "_launcher_boot.py")
        ns = {"__name__": "macshell_launcher_boot", "__file__": path, "__package__": None}
        with open(path, "r", encoding="utf-8") as fh:
            exec(compile(fh.read(), path, "exec"), ns)
        _BOOT = ns
    return _BOOT


def _load_core_mod():
    global _CORE_MOD
    if _CORE_MOD is None:
        if not os.path.isfile(_CORE_PATH):
            raise RuntimeError("spotlight_providers_core.py not found")
        _CORE_MOD = _boot()["load_core_module"]("spotlight_providers_core", _CORE_PATH)
    return _CORE_MOD


def __getattr__(name: str):
    return getattr(_load_core_mod(), name)


def _stdin_waiting() -> bool:
    return _boot()["stdin_waiting"]()


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "client":
        try:
            sys.stdout.write('{"type":"ready"}\n')
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            return 0
        # AI5-PERF-004: wait for real stdin data before importing the heavy core module (0 core RAM idle).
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
    # When imported directly (e.g. importlib in tests / shell_ai_core), populate module globals from core so
    # isolated loads and mock.patch.object() on any symbol work 100% natively.
    _boot()["load_core_module"]("spotlight_providers_core", _CORE_PATH, globals(), filename=_CORE_PATH)
else:
    raise SystemExit(main(sys.argv))
