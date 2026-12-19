#!/usr/bin/env python3
"""Index saved screenshots and serve ranked Spotlight results as JSON.

Thin entry-point (<2.5 KiB) for <10 ms NDJSON client cold-start; heavy indexing,
schema migration, FTS5 search, and daemon logic live in screenshot_search_core.py.
"""

import sys

_CORE = None


def _core():
    global _CORE
    if _CORE is None:
        import importlib.util
        import os
        script_path = os.path.abspath(__file__)
        core_path = os.path.join(os.path.dirname(script_path), "screenshot_search_core.py")
        mod_name = "macshell_screenshot_search_core" if __name__ == "__main__" else f"macshell_screenshot_search_core_{__name__}"
        spec = importlib.util.spec_from_file_location(mod_name, core_path)
        if spec is None or spec.loader is None:
            raise RuntimeError("screenshot_search_core.py not found next to screenshot-search.py")
        mod = importlib.util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        mod.bind(globals(), script_path)
        _CORE = mod
    return _CORE


def __getattr__(name: str):
    return getattr(_core(), name)


def _client_fast_entry() -> int:
    # AI4-PERF-002: emit ready before importing os/json/core so cold-start stays ~5-7 ms.
    try:
        sys.stdout.write('{"type":"ready"}\n')
        sys.stdout.flush()
    except BrokenPipeError:
        _silence_stdout()
        return 0
    import os
    import select
    idle = 600.0
    for key in ("MACSHELL_SCREENSHOT_CLIENT_IDLE", "MACSHELL_CLIENT_IDLE"):
        raw = os.environ.get(key)
        if raw:
            try:
                idle = max(0.05, min(86400.0, float(raw)))
                break
            except ValueError:
                pass
    ready, _, _ = select.select([0], [], [], idle)
    if not ready:
        return 0
    first = os.read(0, 65536)
    if not first:
        return 0
    return _core().client_loop(ready_emitted=True, initial_data=first)


def _silence_stdout() -> None:
    try:
        import os
        fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(fd, sys.stdout.fileno())
        finally:
            os.close(fd)
    except Exception:
        pass


def main() -> int:
    try:
        if len(sys.argv) >= 2 and sys.argv[1] == "client":
            return _client_fast_entry()
        return _core().main(description=__doc__)
    except BrokenPipeError:
        _silence_stdout()
        return 0


if __name__ == "__main__":
    sys.exit(main())
