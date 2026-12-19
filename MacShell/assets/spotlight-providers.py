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


def _load_core_mod():
    global _CORE_MOD
    if _CORE_MOD is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("spotlight_providers_core", _CORE_PATH)
        if spec is None or spec.loader is None:
            raise RuntimeError("spotlight_providers_core.py not found")
        mod = importlib.util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        _CORE_MOD = mod
    return _CORE_MOD


def __getattr__(name: str):
    return getattr(_load_core_mod(), name)


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "client":
        try:
            sys.stdout.write('{"type":"ready"}\n')
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            return 0
        return _load_core_mod().client_loop(already_ready=True)
    return _load_core_mod().main(argv)


if __name__ != "__main__":
    # When imported directly (e.g. importlib in tests / shell_ai_core), populate module globals from core so
    # isolated loads and mock.patch.object() on any symbol work 100% natively.
    with open(_CORE_PATH, encoding="utf-8") as _core_fh:
        _core_src = _core_fh.read()
    exec(compile(_core_src, _CORE_PATH, "exec"), globals())
    del _core_fh, _core_src
else:
    raise SystemExit(main(sys.argv))
