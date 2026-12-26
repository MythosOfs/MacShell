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
        if not d or not d.startswith("/"):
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


_CACHE_MAGIC = b"MSBC1"


def _py_tag():
    import importlib.util
    import sys
    info = sys.version_info
    return "%d.%d.%d%s%d:%s" % (
        info.major, info.minor, info.micro, info.releaselevel, info.serial,
        importlib.util.MAGIC_NUMBER.hex(),
    )


def _cache_dir():
    import os
    base = os.environ.get("XDG_CACHE_HOME")
    if not base:
        home = os.environ.get("HOME") or os.path.expanduser("~")
        base = os.path.join(home, ".cache")
    return os.path.join(base, "macbar", "pyc")


def _ready_cache_dir():
    import os
    path = _cache_dir()
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
        st = os.lstat(path)
        if (st.st_mode & 0o170000) != 0o040000 or st.st_uid != os.getuid():
            return None
        if st.st_mode & 0o077:
            os.chmod(path, 0o700)
        return path
    except OSError:
        return None


def _cache_name(name, abspath, tag):
    import hashlib
    key = name + "\0" + abspath + "\0" + tag
    return hashlib.sha256(key.encode("utf-8", "surrogateescape")).hexdigest()[:32] + ".pyc"


def _read_cache(cache_dir, cache_name, fields):
    import hashlib
    import marshal
    import os
    path = os.path.join(cache_dir, cache_name)
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if (st.st_mode & 0o170000) != 0o100000 or st.st_uid != os.getuid() or (st.st_mode & 0o077):
            return None
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        data = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) < 9 + 32 or data[:5] != _CACHE_MAGIC:
        return None
    header_len = int.from_bytes(data[5:9], "big")
    if header_len > 4096 or len(data) < 9 + header_len + 32:
        return None
    try:
        header = data[9:9 + header_len].decode("utf-8")
    except UnicodeDecodeError:
        return None
    if header.split("\0") != fields:
        return None
    digest = data[9 + header_len:9 + header_len + 32]
    payload = data[9 + header_len + 32:]
    if hashlib.sha256(payload).digest() != digest:
        return None
    try:
        code = marshal.loads(payload)
    except Exception:
        return None
    if not hasattr(code, "co_code"):
        return None
    return code


def _write_cache(cache_dir, cache_name, fields, code):
    import hashlib
    import marshal
    import os
    try:
        payload = marshal.dumps(code)
    except (ValueError, TypeError):
        return
    header = "\0".join(fields).encode("utf-8")
    data = (_CACHE_MAGIC + len(header).to_bytes(4, "big") + header
            + hashlib.sha256(payload).digest() + payload)
    tmp = None
    try:
        for _ in range(8):
            candidate = os.path.join(cache_dir, ".tmp-%d-%s" % (os.getpid(), os.urandom(6).hex()))
            flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0))
            try:
                fd = os.open(candidate, flags, 0o600)
                tmp = candidate
                break
            except FileExistsError:
                continue
        if tmp is None:
            return
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                view = view[written:]
        finally:
            os.close(fd)
        os.replace(tmp, os.path.join(cache_dir, cache_name))
        tmp = None
    except OSError:
        pass
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def load_core_module(name, path, namespace=None, *, filename=None):
    """Load a Python source file through the shared per-user marshal bytecode cache.

    The cache lives under $XDG_CACHE_HOME/macbar/pyc (0700 dir, 0600 files) and is validated against
    the source SHA-256, size, mtime_ns, module name, Python version and importlib magic number.
    Missing, corrupt or unwritable cache entries silently fall back to compile().
    """
    import hashlib
    import marshal
    import os
    abspath = os.path.abspath(path)
    with open(path, "rb") as fh:
        source = fh.read()
        st = os.fstat(fh.fileno())
    mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1000000000))
    size = st.st_size
    source_hash = hashlib.sha256(source).digest()
    tag = _py_tag()
    fields = [str(name), tag, str(mtime_ns), str(size), source_hash.hex()]
    cache_dir = _ready_cache_dir()
    cache_name = _cache_name(str(name), abspath, tag)
    code = None
    if cache_dir is not None:
        code = _read_cache(cache_dir, cache_name, fields)
    if code is None:
        code = compile(source, path, "exec")
        if cache_dir is not None:
            _write_cache(cache_dir, cache_name, fields, code)
    import types
    if namespace is not None:
        namespace.setdefault("__name__", name)
        namespace.setdefault("__file__", filename or path)
        namespace.setdefault("__package__", None)
        exec(code, namespace)
        return namespace
    module = types.ModuleType(name)
    module.__file__ = filename or path
    module.__package__ = None
    exec(code, module.__dict__)
    return module
