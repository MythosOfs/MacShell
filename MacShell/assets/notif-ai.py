#!/usr/bin/env python3
"""Notification AI for MacShell: thin bootstrap, lazy core, persistent NDJSON client.

See notif_ai_core.py for the implementation and CLI documentation. The `client` fast path below
loads only ndjson_client.py until `{"type":"ready"}` has been written; the heavy core is compiled
and imported lazily on the first request (or immediately for every other mode/import).
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# Runtime internals (SO_PEERCRED socket peer check, _port_accepts(self.port), SIGTERM/SIGINT handlers,
# .lock close on flock failure, macshell-notif-ai.key cleanup, proc lock) live in notif_ai_core.py; the
# client fast path below never compiles that module before ready.


def _load_module(name, path, filename):
    ns = {"__name__": name, "__file__": filename, "__package__": None}
    with open(path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), path, "exec"), ns)
    return ns


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "client":
    try:
        os.write(1, b'{"type":"ready"}\n')
    except OSError:
        raise SystemExit(0)
    _ncl = _load_module("macshell_ndjson_client", os.path.join(HERE, "ndjson_client.py"), __file__)
    _core_mods: list = []

    def _handle(req, client):
        if not _core_mods:
            _core_mods.append(_load_module("macshell_notif_ai_core",
                                           os.path.join(HERE, "notif_ai_core.py"), __file__))
        _core_mods[0]["_client_request"](req, client)

    raise SystemExit(_ncl["NdjsonClient"]().run(_handle, idle=3660.0, announce=False))


def _load_core():
    core_path = os.path.join(HERE, "notif_ai_core.py")
    with open(core_path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), core_path, "exec"), globals())


_load_core()

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
