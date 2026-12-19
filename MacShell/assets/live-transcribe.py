#!/usr/bin/env python3
"""Local live transcription and audio summaries for MacShell: thin bootstrap, lazy core.

See live_transcribe_core.py for the full daemon, worker, streaming, and CLI implementation
(including SOCKET_PATH = os.environ.get("MACSHELL_TRANSCRIBE_SOCKET", os.path.join(RUNTIME_DIR, "live-transcribe.sock"))).
The `client` fast path loads only ndjson_client.py until `{"type":"ready"}` has been written;
live_transcribe_core.py, ai_core.py, ai_runtime.py, and json load lazily on the first request.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_CORE_LOADED = False


def _load_module(name, path, filename):
    ns = {"__name__": name, "__file__": filename, "__package__": None}
    with open(path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), path, "exec"), ns)
    return ns


def _broken_pipe_exit() -> int:
    """A closed consumer pipe is a normal EOF for a helper, not an error (silence shutdown flush too)."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        os.close(devnull)
    except (OSError, ValueError):
        pass
    return 0


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "client":
    _ncl = _load_module("macshell_ndjson_client", os.path.join(HERE, "ndjson_client.py"), __file__)
    _core_mods = []

    def _handle(req, client):
        if not _core_mods:
            _core_mods.append(_load_module(
                "macshell_live_transcribe_core",
                os.path.join(HERE, "live_transcribe_core.py"),
                __file__,
            ))
        _core_mods[0]["_client_request"](req, client)

    try:
        _rc = _ncl["NdjsonClient"]().run(_handle, idle=3660.0)
    except BrokenPipeError:
        _rc = _broken_pipe_exit()
    raise SystemExit(_rc)


def _load_core():
    global _CORE_LOADED
    if _CORE_LOADED:
        return
    _CORE_LOADED = True
    core_path = os.path.join(HERE, "live_transcribe_core.py")
    with open(core_path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), core_path, "exec"), globals())


def __getattr__(name):
    if name.startswith("__") and name.endswith("__"):
        raise AttributeError(name)
    _load_core()
    if name in globals():
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    _load_core()
    try:
        _rc = main(sys.argv[1:])
        sys.stdout.flush()
    except BrokenPipeError:
        _rc = _broken_pipe_exit()
    raise SystemExit(_rc)
