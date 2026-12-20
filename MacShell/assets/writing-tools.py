#!/usr/bin/env python3
"""Writing Tools for MacShell: thin bootstrap, lazy core, persistent NDJSON client.

See writing_tools_core.py for the implementation and CLI documentation. The `client` fast path
below loads only ndjson_client.py until `{"type":"ready"}` has been written; the heavy core is
compiled and imported lazily on the first request (or immediately for every other mode/import).
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SOCKET_NAME = "macshell-writing-tools.sock"
# Runtime internals (stream reset line b'{"type":"reset"}\n', on_reset=emit_reset, _port_accepts(self.port),
# SIGTERM/SIGINT handlers, serve() .lock unlock/close) live in writing_tools_core.py; the client fast path
# below never compiles that module before ready.


def _load_module(name, path, filename):
    ns = {"__name__": name, "__file__": filename, "__package__": None}
    with open(path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), path, "exec"), ns)
    return ns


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


def _load_core():
    core_path = os.path.join(HERE, "writing_tools_core.py")
    with open(core_path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), core_path, "exec"), globals())


def _client() -> int:
    try:
        os.write(1, b'{"type":"ready"}\n')
    except OSError:
        return 0
    _ncl = _load_module("macshell_ndjson_client", os.path.join(HERE, "ndjson_client.py"), __file__)
    _core_mods: list = []

    def _handle(req, client):
        if not _core_mods:
            _core_mods.append(_load_module("macshell_writing_tools_core",
                                           os.path.join(HERE, "writing_tools_core.py"), __file__))
        _core_mods[0]["_client_request"](req, client)

    return _ncl["NdjsonClient"]().run(_handle, announce=False)


if __name__ == "__main__":
    if (sys.argv[1] if len(sys.argv) > 1 else "") in ("status", "stop") and not os.path.exists(_sock_path()):
        os.write(1, b'{"ok":true,"running":false}')
        raise SystemExit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "client":
        raise SystemExit(_client())
    _load_core()
    raise SystemExit(main(sys.argv))
else:
    # Imported directly (tests, shell_ai_core): expose the full core API in this module namespace.
    _load_core()
