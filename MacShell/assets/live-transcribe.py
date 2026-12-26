#!/usr/bin/env python3
"""Local live transcription and audio summaries for MacShell: thin bootstrap, lazy core."""

import posix
import sys

HERE = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_CORE_LOADED = False
_BOOT = None
SOCKET_NAME = "live-transcribe.sock"
def _env_get(key: bytes, default=""):
    os_mod = sys.modules.get("os")
    if os_mod is not None:
        return os_mod.environ.get(key.decode("utf-8"), default)
    raw = posix.environ.get(key)
    return raw.decode("utf-8", "surrogateescape") if raw is not None else default


def _exists(path: str) -> bool:
    try:
        posix.stat(path)
        return True
    except OSError:
        return False


def _boot():
    global _BOOT
    if _BOOT is None:
        path = HERE + "/_launcher_boot.py"
        ns = {"__name__": "macshell_launcher_boot", "__file__": path, "__package__": None}
        with open(path, "r", encoding="utf-8") as fh:
            exec(compile(fh.read(), path, "exec"), ns)
        _BOOT = ns
    return _BOOT


def _load_module(name, path, filename):
    ns = {"__name__": name, "__file__": filename, "__package__": None}
    return _boot()["load_core_module"](name, path, ns, filename=filename)


def _broken_pipe_exit() -> int:
    try:
        devnull = posix.open("/dev/null", posix.O_WRONLY)
        posix.dup2(devnull, sys.stdout.fileno())
        posix.close(devnull)
    except (OSError, ValueError):
        pass
    return 0


def _runtime_dir() -> str:
    return _boot()["runtime_dir"]()


def _socket_path() -> str:
    path = _env_get(b"MACSHELL_TRANSCRIBE_SOCKET", None)
    if path is None:
        rd = _env_get(b"XDG_RUNTIME_DIR") or _runtime_dir()
        path = rd.rstrip("/") + "/macshell/" + SOCKET_NAME
    return path


def _idle_status() -> dict:
    return _load_module("macshell_transcribe_paths", HERE + "/_transcribe_paths.py", __file__)["idle_status_fast"]()


def _print_idle_status() -> None:
    payload = _idle_status()
    simple = all(v is True or v is False or isinstance(v, int)
                 or (isinstance(v, str) and v.isprintable() and '"' not in v and "\\" not in v)
                 for v in payload.values())
    if simple:
        parts = []
        for key, value in payload.items():
            if isinstance(value, str):
                value = '"%s"' % value
            elif isinstance(value, bool):
                value = "true" if value else "false"
            parts.append('"%s": %s' % (key, value))
        sys.stdout.write("{" + ", ".join(parts) + "}\n")
        return
    import json
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n")


def _stdin_waiting() -> bool:
    return _boot()["stdin_waiting"]()


def _client() -> int:
    try:
        posix.write(1, b'{"type":"ready"}\n')
    except OSError:
        return 0
    import select
    try:
        idle = float(_env_get(b"MACSHELL_CLIENT_IDLE") or "3660")
    except ValueError:
        idle = 3660.0
    if not (idle > 0) or idle != idle:
        idle = 3660.0
    idle = min(idle, 86400.0)
    try:
        ready, _, _ = select.select([0], [], [], idle)
    except (OSError, ValueError):
        return 0
    if not ready or not _stdin_waiting():
        return 0
    _ncl = _load_module("macshell_ndjson_client", HERE + "/ndjson_client.py", __file__)
    _core_mods = []

    def _handle(req, client):
        if not _core_mods:
            _core_mods.append(_load_module(
                "macshell_live_transcribe_core",
                HERE + "/live_transcribe_core.py",
                __file__,
            ))
        _core_mods[0]["_client_request"](req, client)

    try:
        return _ncl["NdjsonClient"]().run(_handle, idle=3660.0, announce=False)
    except BrokenPipeError:
        return _broken_pipe_exit()


def _load_core():
    global _CORE_LOADED
    if _CORE_LOADED:
        return
    _CORE_LOADED = True
    import os
    core_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "live_transcribe_core.py")
    _boot()["load_core_module"]("macshell_live_transcribe_core", core_path, globals(), filename=__file__)


def __getattr__(name):
    if name.startswith("__") and name.endswith("__"):
        raise AttributeError(name)
    _load_core()
    if name in globals():
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    _cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if _cmd in ("status", "stop") and not _exists(_socket_path()):
        try:
            if _cmd == "status":
                _print_idle_status()
                sys.stdout.flush()
                raise SystemExit(0)
            sys.stdout.write('{"ok": false, "error": "not recording"}\n')
            sys.stdout.flush()
        except BrokenPipeError:
            raise SystemExit(_broken_pipe_exit())
        raise SystemExit(1)
    if _cmd == "client":
        try:
            raise SystemExit(_client())
        except BrokenPipeError:
            raise SystemExit(_broken_pipe_exit())
    _load_core()
    try:
        _rc = main(sys.argv[1:])
        sys.stdout.flush()
    except BrokenPipeError:
        _rc = _broken_pipe_exit()
    raise SystemExit(_rc)
