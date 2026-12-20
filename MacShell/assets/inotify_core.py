"""Canonical Linux inotify ctypes wrapper for MacShell daemons.

Single source of truth for libc `inotify_init1` / `inotify_add_watch`, non-blocking
event draining, and event-struct parsing. Heavy `ctypes` loading happens lazily on
first use so thin CLI/client paths pay zero startup overhead.
"""

from __future__ import annotations

import errno
import os
import struct
import threading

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
