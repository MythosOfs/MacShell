#!/usr/bin/env python3
"""Shell AI for MacShell Spotlight: thin bootstrap, lazy core, persistent NDJSON client.

  shell-ai.py ask QUESTION | prewarm | client | config | config-set KEY V | serve | stop | status

See shell_ai_core.py for the implementation and CLI behavior. The `client` fast path loads only
ndjson_client.py until `{"type":"ready"}` has been written; the heavy core and ai_core are loaded
lazily on the first request (or immediately for every other mode/import).
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SOCKET_NAME = "macshell-shell-ai.sock"
_LAZY = {}
_MODS = {}


def _lazy(name):
    mod = _LAZY.get(name)
    if mod is None:
        mod = __import__(name, fromlist=["*"])
        _LAZY[name] = mod
    return mod


def _load(stem):
    """Load a sibling module (ai_core, ai_runtime, shell_ai_core) once, without writing bytecode."""
    mod = _MODS.get(stem)
    if mod is None:
        util = _lazy("importlib.util")
        spec = util.spec_from_file_location("macshell_" + stem, os.path.join(HERE, stem + ".py"))
        if spec is None or spec.loader is None:
            raise RuntimeError(stem + ".py not found next to shell-ai.py")
        mod = util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        _MODS[stem] = mod
    return mod


def _core():
    mod = _load("shell_ai_core")
    mod.bind(globals())
    return mod


def _runtime():
    return _load("ai_runtime")


def _ac():
    return _load("ai_core")


def __getattr__(name):
    if name == "AI_RUNTIME":
        value = _runtime()
        globals()[name] = value
        return value
    core = _core()
    value = getattr(core, name)
    globals()[name] = value
    return value


def _get(name):
    if name in globals():
        return globals()[name]
    return globals()["__getattr__"](name)


def _runtime_dir():
    """ai_core.runtime_dir() without compiling ai_core, so `status`/`stop` stay a socket lookup."""
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if rd:
        return rd
    uid = os.getuid()
    run_user = "/run/user/%d" % uid
    try:
        st = os.lstat(run_user)
        import stat
        if stat.S_ISDIR(st.st_mode) and st.st_uid == uid and not stat.S_IMODE(st.st_mode) & 0o077:
            return run_user
    except OSError:
        pass
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(
        os.environ.get("HOME") or os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "macshell", "run")


def _sock_path():
    return os.path.join(_runtime_dir(), SOCKET_NAME)


def _ndjson_client():
    """Load the minimal NDJSON client shim without importing the core before ready."""
    path = os.path.join(HERE, "ndjson_client.py")
    ns = {"__name__": "macshell_ndjson_client", "__file__": path, "__package__": None}
    with open(path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), path, "exec"), ns)
    return ns


def client_loop() -> int:
    """Persistent stdin/stdout NDJSON client for SpotlightContent.qml (0 idle CPU, streaming, no per-ask spawn)."""
    try:
        os.write(1, b'{"type":"ready"}\n')      # announce before even loading ndjson_client/core/json
    except OSError:
        return 0
    ncl = _ndjson_client()

    def handle(req, client):
        _get("_client_request")(req, client)

    return ncl["NdjsonClient"]().run(handle, announce=False)


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd in ("status", "stop") and not os.path.exists(_sock_path()):
        os.write(1, b'{"ok":true,"running":false}')
        return 0
    if cmd == "client":
        return client_loop()
    return _core().main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
