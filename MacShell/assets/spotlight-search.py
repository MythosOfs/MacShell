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


def _core_cache_path(st):
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    directory = os.path.join(base, "macshell", "spotlight")
    key = "%s-%s-%s" % (os.path.basename(_CORE_PATH), getattr(st, "st_mtime_ns", 0), getattr(st, "st_size", 0))
    return directory, os.path.join(directory, "core-" + key + ".pyc")


def _read_core_source() -> bytes:
    fd = os.open(_CORE_PATH, os.O_RDONLY | os.O_CLOEXEC)
    try:
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _load_core_code(st):
    import marshal
    header = (b"MSCORE1\0" + str(sys.hexversion).encode() + b"\0" +
              str(getattr(st, "st_mtime_ns", 0)).encode() + b"\0" + str(st.st_size).encode() + b"\0")
    try:
        directory, path = _core_cache_path(st)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            if os.fstat(fd).st_uid == os.getuid():
                raw = os.read(fd, 16 * 1024 * 1024)
            else:
                raw = b""
        finally:
            os.close(fd)
        if raw.startswith(header):
            code = marshal.loads(raw[len(header):])
            if code is not None:
                return code
    except Exception:
        pass
    code = compile(_read_core_source(), _CORE_PATH, "exec")
    try:
        directory, path = _core_cache_path(st)
        os.makedirs(directory, mode=0o700, exist_ok=True)
        if os.stat(directory).st_mode & 0o077:
            os.chmod(directory, 0o700)
        import tempfile
        fd, tmp_path = tempfile.mkstemp(prefix=".core-", dir=directory)
        try:
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fd = -1
                    fh.write(header)
                    fh.write(marshal.dumps(code))
            finally:
                if fd >= 0:
                    os.close(fd)
            os.replace(tmp_path, path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
    except Exception:
        pass
    return code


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
            try:
                st = os.stat(_CORE_PATH)
            except OSError:
                st = None
            if st is not None:
                code = _load_core_code(st)
                exec(code, mod.__dict__)
            else:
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
