"""Canonical Linux inotify ctypes wrapper for MacShell daemons.

Single source of truth for libc `inotify_init1` / `inotify_add_watch`, non-blocking
event draining, and event-struct parsing. Heavy `ctypes` loading happens lazily on
first use so thin CLI/client paths pay zero startup overhead.
"""

from __future__ import annotations

import errno
import os
import stat
import struct
import threading
import time

IN_MODIFY = 0x00000002
IN_ATTRIB = 0x00000004
IN_CLOSE_WRITE = 0x00000008
IN_MOVED_FROM = 0x00000040
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100
IN_DELETE = 0x00000200
IN_DELETE_SELF = 0x00000400
IN_MOVE_SELF = 0x00000800
IN_UNMOUNT = 0x00002000
IN_Q_OVERFLOW = 0x00004000
IN_IGNORED = 0x00008000
IN_ISDIR = 0x40000000

IN_NONBLOCK = 0o0004000   # 0x00000800
IN_CLOEXEC = 0o2000000    # 0x00080000

IN_WATCH_MASK = (
    IN_CLOSE_WRITE | IN_MODIFY | IN_CREATE | IN_DELETE
    | IN_MOVED_TO | IN_MOVED_FROM | IN_DELETE_SELF | IN_MOVE_SELF
)
IN_REBUILD_MASK = IN_Q_OVERFLOW | IN_DELETE_SELF | IN_MOVE_SELF | IN_UNMOUNT | IN_IGNORED
IN_SOCKET_DIR_MASK = IN_ATTRIB | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE

_EVENT_STRUCT = struct.Struct("=iIII")
_UNSET = object()
_LIBC_FUNCS = _UNSET
_LIBC_LOCK = threading.Lock()


def _load_libc():
    """Return cached `(inotify_init1, inotify_add_watch, inotify_rm_watch)` callables or Nones."""
    global _LIBC_FUNCS
    if _LIBC_FUNCS is not _UNSET:
        return _LIBC_FUNCS
    with _LIBC_LOCK:
        if _LIBC_FUNCS is not _UNSET:
            return _LIBC_FUNCS
        try:
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            if not (hasattr(libc, "inotify_init1") and hasattr(libc, "inotify_add_watch")):
                libc = ctypes.CDLL("libc.so.6", use_errno=True)
            init1 = libc.inotify_init1
            init1.argtypes = [ctypes.c_int]
            init1.restype = ctypes.c_int
            add_watch_fn = libc.inotify_add_watch
            add_watch_fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            add_watch_fn.restype = ctypes.c_int
            rm_watch_fn = getattr(libc, "inotify_rm_watch", None)
            if rm_watch_fn is not None:
                rm_watch_fn.argtypes = [ctypes.c_int, ctypes.c_int]
                rm_watch_fn.restype = ctypes.c_int
            _LIBC_FUNCS = (init1, add_watch_fn, rm_watch_fn)
        except Exception:  # noqa: BLE001 - non-Linux or missing libc falls back cleanly to -1
            _LIBC_FUNCS = (None, None, None)
        return _LIBC_FUNCS


def init(flags: int = IN_NONBLOCK | IN_CLOEXEC) -> int:
    """Create a non-blocking CLOEXEC inotify fd, or return -1 when unavailable."""
    init1, _, _ = _load_libc()
    if init1 is None:
        return -1
    try:
        fd = int(init1(flags))
    except Exception:  # noqa: BLE001 - ctypes failure degrades to unavailable (-1)
        return -1
    return fd if fd >= 0 else -1


def add_watch(fd: int, path, mask: int = IN_WATCH_MASK) -> int:
    """Add a watch on `path` for `mask` to an existing inotify fd; returns wd >= 0 or -1."""
    if fd is None or fd < 0:
        return -1
    _, add_watch_fn, _ = _load_libc()
    if add_watch_fn is None:
        return -1
    try:
        return int(add_watch_fn(fd, os.fsencode(os.fspath(path)), mask))
    except Exception:  # noqa: BLE001 - invalid path or ctypes failure degrades to -1
        return -1


def watch_dir(path, mask: int = IN_SOCKET_DIR_MASK) -> int:
    """Create an inotify fd watching one directory (closing the fd if adding the watch fails)."""
    fd = init()
    if fd < 0:
        return -1
    wd = add_watch(fd, path, mask)
    if wd < 0:
        try:
            os.close(fd)
        except OSError:
            pass
        return -1
    return fd


def drain(fd: int) -> bool:
    """Discard all queued bytes on a non-blocking inotify fd (for wakeup-only watchers).

    Returns True on a normal drain to EAGAIN/EWOULDBLOCK and False on EBADF or a hard OSError.
    """
    if fd is None or fd < 0:
        return False
    while True:
        try:
            data = os.read(fd, 4096)
        except InterruptedError:
            continue
        except OSError as err:
            return err.errno in (errno.EAGAIN, errno.EWOULDBLOCK)
        if not data:
            return True


def drain_nonblocking(fd: int) -> None:
    """Drain all queued bytes from a non-blocking fd (e.g. a self-pipe wakeup).

    Retries on EINTR (InterruptedError), terminates cleanly on EOF (empty read) so a closed
    write end can never spin, and stops on BlockingIOError/OSError.
    """
    if fd is None or fd < 0:
        return
    while True:
        try:
            chunk = os.read(fd, 4096)
        except InterruptedError:
            continue
        except (BlockingIOError, OSError):
            return
        if not chunk:
            return


def rm_watch(fd: int, wd: int) -> bool:
    """Remove watch descriptor `wd` from inotify fd; returns True when the kernel accepted it."""
    if fd is None or fd < 0 or wd is None or wd < 0:
        return False
    _, _, rm_watch_fn = _load_libc()
    if rm_watch_fn is None:
        return False
    try:
        return int(rm_watch_fn(fd, wd)) == 0
    except Exception:  # noqa: BLE001 - ctypes failure degrades to unavailable (False)
        return False


def read_events(fd: int) -> list[tuple[int, int, bytes]] | None:
    """Non-blocking inotify drain. Returns `[(wd, mask, name_bytes), ...]` or `None` on hard error."""
    if fd is None or fd < 0:
        return None
    events: list[tuple[int, int, bytes]] = []
    unpack = _EVENT_STRUCT.unpack_from
    while True:
        try:
            data = os.read(fd, 65536)
        except BlockingIOError:
            break
        except InterruptedError:
            continue
        except OSError as err:
            if err.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                break
            return None
        if not data:
            break
        off = 0
        size = len(data)
        while off + 16 <= size:
            wd, mask, _cookie, name_len = unpack(data, off)
            off += 16
            end = min(off + name_len, size)
            name = data[off:end].split(b"\x00", 1)[0]
            off += name_len
            events.append((wd, mask, name))
    return events


def ignore_termination_signals(signals=("SIGTERM", "SIGINT"), *, sig_mod=None) -> None:
    """Switch termination signals to SIG_IGN so a second SIGTERM cannot abort daemon cleanup.

    Uses getattr guards for SIG_IGN and signal constants and ignores OSError/ValueError
    (e.g. when called from a non-main thread).
    """
    if sig_mod is None:
        import signal as sig_mod
    sig_ign = getattr(sig_mod, "SIG_IGN", None)
    if sig_ign is None:
        return
    for name in signals:
        signum = getattr(sig_mod, name, None) if isinstance(name, str) else name
        if signum is None:
            continue
        try:
            sig_mod.signal(signum, sig_ign)
        except (OSError, ValueError):
            pass


class WakeupSignalGuard:
    """Lock-free SIGTERM/SIGINT handler backed by signal.set_wakeup_fd.

    Only installs handlers on the main thread (no-op off the main thread). Registers
    `set_wakeup_fd` BEFORE `signal.signal` so no signal can arrive without writing a wake
    byte to `wake_w`. Calling `teardown()` sets SIG_IGN and restores the prior wakeup fd
    BEFORE the caller closes the wake pipe.
    """

    def __init__(self, wake_w: int, *, sig_mod=None) -> None:
        self._signalled = [False]
        self._sig_mod = sig_mod
        self._is_main = threading.current_thread() is threading.main_thread()
        self._old_wfd: int | None = None
        self._wakeup_set = False
        if not self._is_main:
            return
        if self._sig_mod is None:
            import signal as _signal_mod
            self._sig_mod = _signal_mod
        sig_mod_ref = self._sig_mod
        signalled = self._signalled

        def _on_signal(_signum, _frame) -> None:
            signalled[0] = True

        try:
            self._old_wfd = sig_mod_ref.set_wakeup_fd(wake_w, warn_on_full_buffer=False)
            self._wakeup_set = True
        except (OSError, ValueError, AttributeError):
            self._old_wfd = None
            self._wakeup_set = False
        for name in ("SIGTERM", "SIGINT"):
            signum = getattr(sig_mod_ref, name, None)
            if signum is None:
                continue
            try:
                sig_mod_ref.signal(signum, _on_signal)
            except (OSError, ValueError):
                pass

    @property
    def signalled(self) -> bool:
        return self._signalled[0]

    def teardown(self) -> None:
        """Ignore SIGTERM/SIGINT and restore the previous wakeup fd before closing wake_w."""
        if not self._is_main:
            return
        sig_mod_ref = self._sig_mod
        if sig_mod_ref is None:
            return
        ignore_termination_signals(sig_mod=sig_mod_ref)
        if self._wakeup_set and self._old_wfd is not None:
            old_wfd = self._old_wfd
            self._wakeup_set = False
            self._old_wfd = None
            try:
                sig_mod_ref.set_wakeup_fd(old_wfd)
            except (OSError, ValueError, AttributeError):
                pass


def install_wakeup_signals(wake_w: int, *, sig_mod=None) -> WakeupSignalGuard:
    """Install a lock-free WakeupSignalGuard for `wake_w`."""
    return WakeupSignalGuard(wake_w, sig_mod=sig_mod)


def reap_processes(procs: list, lock=None) -> None:
    """Poll and drop exited Popen handles from `procs` (thread-safe when `lock` is provided)."""
    def _reap() -> None:
        alive = []
        for proc in procs:
            try:
                if proc.poll() is None:
                    alive.append(proc)
            except Exception:  # noqa: BLE001 - exited/broken process handle is dropped instead of leaking
                pass
        procs[:] = alive

    if lock is not None:
        with lock:
            _reap()
    else:
        _reap()


def track_process(procs: list, proc, lock=None) -> None:
    """Append a newly spawned Popen handle to `procs` under `lock` when provided."""
    if lock is not None:
        with lock:
            procs.append(proc)
    else:
        procs.append(proc)


def await_daemon(proc, attempt, grace: float = 0.0, hang: float = 30.0):
    """Return attempt() as soon as the daemon `proc` accepts; until then attempt() raises OSError.

    A busy host needs seconds for a daemon's imports, so it may take as long as it lives; `hang` bounds one that never
    listens. After its exit only a daemon that beat it to the lock can answer. The search daemons exit 0 only once that one
    answers; dictation's exits 0 before, so its winner gets `grace` more seconds. Any other exit fails at once.
    """
    limit = time.monotonic() + hang
    delay = 0.005
    exited = False
    while True:
        rc = proc.poll()      # before the attempt, so the last one still sees what an exited daemon left behind
        try:
            return attempt()
        except OSError:
            now = time.monotonic()
            if rc is not None and not exited:
                exited = True
                limit = min(limit, now + (grace if rc == 0 else 0.0))
            if now >= limit:
                raise
        time.sleep(delay)
        delay = min(0.02, delay * 2)


def spawn_detached(args, procs: list, lock=None, *, popen=None):
    """Reap finished children in `procs`, spawn a detached child with close_fds=True, and track it.

    Returns None on success or the OSError raised by Popen on failure.
    """
    reap_processes(procs, lock)
    import subprocess as _sub
    popen_fn = popen if popen is not None else _sub.Popen
    try:
        proc = popen_fn(
            args,
            stdin=_sub.DEVNULL,
            stdout=_sub.DEVNULL,
            stderr=_sub.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        return exc
    track_process(procs, proc, lock)
    return None


def open_lock_fd(path, mode: int = 0o600) -> int:
    """Open or create a 0600 regular lock file with O_NOFOLLOW | O_CLOEXEC.

    Refuses symlinks (ELOOP) and non-regular or foreign-owned files (PermissionError).
    """
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(os.fspath(path), flags, mode)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            raise PermissionError(f"insecure lock file: {path}")
        if stat.S_IMODE(st.st_mode) != mode:
            os.fchmod(fd, mode)
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_lock_file(path, file_mode: str = "a+", mode: int = 0o600):
    """Open a symlink-safe 0600 lock file (O_NOFOLLOW | O_CLOEXEC) and return a text handle."""
    fd = open_lock_fd(path, mode=mode)
    try:
        return os.fdopen(fd, file_mode, encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise
