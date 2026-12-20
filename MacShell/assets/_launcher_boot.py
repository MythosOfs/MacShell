"""Zero-dependency bootstrap helpers shared by MacShell's thin AI/Spotlight launchers and ai_core.

Imports nothing at module top level (not even __future__) so loading it lazily on `status`/`stop`
or post-`select` stdin checks adds minimal overhead to cold-start commands.
"""


def runtime_dir():
    """Resolve the user-private runtime directory (XDG_RUNTIME_DIR -> safe /run/user/<uid> -> XDG_STATE_HOME).

    Never falls back to shared /tmp.
    """
    import os
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if rd:
        return rd
    uid = os.getuid()
    run_user = "/run/user/%d" % uid
    try:
        st = os.lstat(run_user)
        import stat
        if stat.S_ISDIR(st.st_mode) and st.st_uid == uid and (stat.S_IMODE(st.st_mode) & 0o077) == 0:
            return run_user
    except OSError:
        pass
    home = os.environ.get("HOME") or os.path.expanduser("~")
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(home, ".local", "state")
    return os.path.join(state, "macshell", "run")


def stdin_waiting(fd=0):
    """True when stdin holds bytes to serve, False when a readable stdin is simply at EOF.

    FIONREAD (Linux TIOCINQ) is the only way to tell the two apart without consuming a request that
    the client loop below has to read from this same fd.
    """
    import fcntl
    try:
        pending = fcntl.ioctl(fd, 0x541B, b"\0\0\0\0")
    except OSError:
        return True
    return int.from_bytes(pending, "little") > 0


_WHICH_STATE = {"cache": {}}
_WHICH_CACHE_MAX = 64


def _which_lock():
    lock = _WHICH_STATE.get("lock")
    if lock is None:
        import _thread
        lock = _WHICH_STATE.setdefault("lock", _thread.allocate_lock())
    return lock


def _is_exec_file(path):
    if not path:
        return False
    import posix
    try:
        st = posix.stat(path)
    except OSError:
        return False
    return (st.st_mode & 0o170000) == 0o100000 and posix.access(path, posix.X_OK)


def _read_path_env(env, default_path):
    if env is not None:
        val = env.get("PATH")
        return default_path if val is None else val
    import sys
    os_mod = sys.modules.get("os")
    if os_mod is not None:
        val = os_mod.environ.get("PATH")
        return default_path if val is None else val
    import posix
    raw = posix.environ.get(b"PATH")
    if raw is None:
        return default_path
    return raw.decode("utf-8", "surrogateescape")


def clear_which_cache():
    """Clear the bounded executable lookup cache."""
    lock = _WHICH_STATE.get("lock")
    if lock is not None:
        with lock:
            _WHICH_STATE["cache"].clear()
    else:
        _WHICH_STATE["cache"].clear()


def which(name, env=None, *, cached=False, default_path="/bin:/usr/bin"):
    """Full path of an executable regular file on PATH, or '' (zero-dep, CWD-safe, no shutil)."""
    if not name:
        return ""
    if "/" in name:
        return name if _is_exec_file(name) else ""
    path_env = _read_path_env(env, default_path)
    if not path_env:
        return ""
    if cached:
        key = (name, path_env)
        lock = _which_lock()
        with lock:
            hit = _WHICH_STATE["cache"].get(key)
        if hit is not None:
            return hit
    found = ""
    for d in path_env.split(":"):
        if not d:
            continue
        p = (d + name) if d.endswith("/") else (d + "/" + name)
        if _is_exec_file(p):
            found = p
            break
    if cached:
        with lock:
            cache = _WHICH_STATE["cache"]
            if len(cache) >= _WHICH_CACHE_MAX:
                cache.clear()
            cache[key] = found
    return found
