"""Shared Spotlight trigram index, sorted-posting intersection, snapshot-dir, and vec_accel helpers.

Single source of truth imported lazily by both `spotlight_providers_core.py` and
`spotlight_search_core.py`.
"""

from __future__ import annotations

from array import array
from bisect import bisect_left
import os
import stat
import struct
import sys
import threading
import time

SNAP_MAX_DIRTY_DIRS = 16

_AI_CORE = None
_LAUNCHER_BOOT = None
_VEC_ACCEL = {"key": None, "loaded": False, "lib": None, "functions": None}
_VEC_ACCEL_LOCK = threading.Lock()


def _launcher_boot():
    global _LAUNCHER_BOOT
    if _LAUNCHER_BOOT is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_launcher_boot.py")
        ns = {"__name__": "macshell_launcher_boot", "__file__": path, "__package__": None}
        with open(path, "r", encoding="utf-8") as fh:
            exec(compile(fh.read(), path, "exec"), ns)
        _LAUNCHER_BOOT = ns
    return _LAUNCHER_BOOT


def which(name: str) -> str:
    """Cached executable lookup on PATH (delegated to canonical `_launcher_boot.which`)."""
    ai = ai_core()
    if ai is not None:
        return ai.which(name, cached=True)
    return _launcher_boot()["which"](name, cached=True)


def clear_which_cache() -> None:
    """Clear the canonical executable lookup cache."""
    ai = ai_core()
    if ai is not None:
        ai.clear_which_cache()
    if _LAUNCHER_BOOT is not None:
        _LAUNCHER_BOOT["clear_which_cache"]()


def ai_core():
    """Lazy-load sibling `ai_core.py` without emitting bytecode."""
    global _AI_CORE
    if _AI_CORE is None:
        try:
            import importlib.util
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_core.py")
            existing = sys.modules.get("macshell_ai_core")
            if existing is not None and getattr(existing, "__file__", None) == path:
                _AI_CORE = existing
            else:
                spec = importlib.util.spec_from_file_location("macshell_ai_core", path)
                if spec is None or spec.loader is None:
                    raise RuntimeError("ai_core.py not found next to spotlight_index_core.py")
                mod = importlib.util.module_from_spec(spec)
                old = sys.dont_write_bytecode
                sys.dont_write_bytecode = True
                try:
                    spec.loader.exec_module(mod)
                finally:
                    sys.dont_write_bytecode = old
                sys.modules["macshell_ai_core"] = mod
                _AI_CORE = mod
        except (OSError, ImportError, RuntimeError):
            return None
    return _AI_CORE


def vec_accel_reset() -> None:
    """Clear the cached Spotlight vec_accel function table."""
    with _VEC_ACCEL_LOCK:
        _VEC_ACCEL.update(key=None, loaded=False, lib=None, functions=None)


def vec_accel():
    """Load Spotlight's optional `libvec_accel.so` symbols via `ai_core` (cached per override)."""
    cache = _VEC_ACCEL
    with _VEC_ACCEL_LOCK:
        ai = ai_core()
        if ai is None:
            return None
        override = ai.vec_accel_env()
        if cache["loaded"] and cache["key"] == override:
            return cache["functions"]
        lib, _path, abi_ver, _isa, _err = ai.load_vec_accel_cdll()
        if lib is None:
            cache.update(key=override, loaded=True, lib=None, functions=None)
            return None
        ctypes = ai.lazy("ctypes")
        bound = ai.bind_vec_accel_symbols(
            lib,
            {
                "intersect_u32_sorted": (
                    [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                     ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t],
                    ctypes.c_size_t,
                    1,
                ),
                "extract_ascii_trigrams_u32": (
                    [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t],
                    ctypes.c_size_t,
                    1,
                ),
                "build_trigram_csr_ascii": (
                    [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
                     ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p],
                    ctypes.c_int,
                    1,
                ),
            },
            abi_version=abi_ver,
        )
        functions = {k: v for k, v in bound.items() if v is not None}
        cache.update(key=override, loaded=True, lib=lib, functions=functions)
        return functions


def ascii_trigram_keys(low: str, *, get_accel=None) -> set[str]:
    """Return unique 3-character trigrams of `low`, using C acceleration on long ASCII inputs."""
    if len(low) < 3:
        return set()
    accel_fn = get_accel if get_accel is not None else vec_accel
    funcs = accel_fn() if len(low) >= 512 else None
    fn = funcs.get("extract_ascii_trigrams_u32") if funcs else None
    if fn is not None:
        try:
            raw = low.encode("ascii")
        except UnicodeEncodeError:
            raw = None
        if raw is not None:
            import ctypes
            src = ctypes.create_string_buffer(raw, len(raw))
            cap = min(len(raw) - 2, 65536)
            if cap > 0:
                out = array("I", [0]) * cap
                out_anchor = ctypes.c_char.from_buffer(out)
                n = int(fn(ctypes.c_void_p(ctypes.addressof(src)), len(raw),
                           ctypes.c_void_p(ctypes.addressof(out_anchor)), cap))
                size_max = (1 << (8 * ctypes.sizeof(ctypes.c_size_t))) - 1
                if n != size_max:
                    if n > cap:
                        cap = min(n, 1 << 21)
                        out = array("I", [0]) * cap
                        out_anchor = ctypes.c_char.from_buffer(out)
                        n = int(fn(ctypes.c_void_p(ctypes.addressof(src)), len(raw),
                                   ctypes.c_void_p(ctypes.addressof(out_anchor)), cap))
                    if n != size_max and n <= cap:
                        keys = set()
                        add = keys.add
                        for i in range(n):
                            code = out[i]
                            add(chr(code >> 14) + chr((code >> 7) & 127) + chr(code & 127))
                        return keys
    return {low[i:i + 3] for i in range(len(low) - 2)}


def posting_add(bucket: array, idx: int) -> bool:
    """Insert idx into sorted array('I') without duplicates. Return True if newly inserted."""
    if not bucket or idx > bucket[-1]:
        bucket.append(idx)
        return True
    pos = bisect_left(bucket, idx)
    if pos < len(bucket) and bucket[pos] == idx:
        return False
    bucket.insert(pos, idx)
    return True


def intersect_sorted_arrays(lists: list, *, get_accel=None) -> list[int] | array:
    """Intersect sorted uint32 arrays/lists, using C SIMD when all inputs are array('I')."""
    if not lists:
        return []
    lists.sort(key=len)
    first = lists[0]
    if len(lists) == 1:
        return first
    funcs = None
    if sum(len(b) for b in lists) >= 50000:
        accel_fn = get_accel if get_accel is not None else vec_accel
        funcs = accel_fn()
    fn = funcs.get("intersect_u32_sorted") if funcs else None
    if fn is not None and all(isinstance(b, array) and b.typecode == "I" for b in lists):
        import ctypes
        cand = first
        for bucket in lists[1:]:
            if not cand or not bucket:
                return []
            if cand is bucket:
                continue
            cap = min(len(cand), len(bucket))
            out = array("I", [0]) * cap
            cand_anchor = ctypes.c_char.from_buffer(cand)
            bucket_anchor = ctypes.c_char.from_buffer(bucket)
            out_anchor = ctypes.c_char.from_buffer(out)
            n = int(fn(ctypes.c_void_p(ctypes.addressof(cand_anchor)), len(cand),
                       ctypes.c_void_p(ctypes.addressof(bucket_anchor)), len(bucket),
                       ctypes.c_void_p(ctypes.addressof(out_anchor)), cap))
            if n <= 0:
                return []
            cand = out if n == cap else out[:n]
        return cand
    cand = list(first)
    cand_is_first = True
    bl = bisect_left
    for bucket in lists[1:]:
        blen = len(bucket)
        clen = len(cand)
        if clen == 0 or blen == 0:
            return []
        small = clen if clen < blen else blen
        large = blen if clen < blen else clen
        if small >= 512 and large < small * 8:
            if cand_is_first and clen == blen and bucket == first:
                continue
            a1 = set(cand)
            a1.intersection_update(bucket)
            cand = sorted(a1)
            cand_is_first = False
        elif clen * 8 < blen:
            nxt: list[int] = []
            append = nxt.append
            lo = 0
            for x in cand:
                pos = bl(bucket, x, lo, blen)
                if pos < blen:
                    if bucket[pos] == x:
                        append(x)
                        lo = pos + 1
                    else:
                        lo = pos
                else:
                    break
            cand = nxt
            cand_is_first = False
        else:
            nxt = []
            append = nxt.append
            i = 0
            j = 0
            a = cand
            b = bucket
            while i < clen and j < blen:
                x = a[i]
                y = b[j]
                if x == y:
                    append(x)
                    i += 1
                    j += 1
                elif x < y:
                    i += 1
                else:
                    j += 1
            cand = nxt
            cand_is_first = False
        if not cand:
            return []
    return cand


def snapshot_cache_dir() -> str | None:
    """Return the 0700 Spotlight snapshot cache directory, creating it if needed."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    directory = os.path.join(base, "macshell", "spotlight")
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        try:
            if stat.S_IMODE(os.stat(directory).st_mode) != 0o700:
                os.chmod(directory, 0o700)
        except OSError:
            pass
        return directory
    except OSError:
        return None


def snapshot_path(prefix: str, key: bytes) -> str | None:
    """Return the hashed snapshot path under `snapshot_cache_dir()`, or None if unavailable."""
    import hashlib
    directory = snapshot_cache_dir()
    if directory is None:
        return None
    return os.path.join(directory, prefix + "-" + hashlib.sha256(key).hexdigest()[:24] + ".snap")


def discard_corrupt_snapshot(path: str) -> None:
    """Best-effort unlink of a corrupt snapshot file."""
    try:
        os.unlink(path)
    except OSError:
        pass


def trim_heap() -> None:
    """Return freed arenas to the OS after big index builds (allocator fragmentation)."""
    import gc
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError, ImportError, ValueError, TypeError):
        pass


SNAP_MAX_AGE_S = 14 * 86400
SNAP_CACHE_CAP_BYTES = 512 * 1024 * 1024
SNAP_HEAD_READ = 4096
SNAP_HEADER_SIZE = struct.calcsize("<8sIIQ")
SNAP_MAGICS = (b"MSAISRCH", b"MSAICONT")


def snapshot_marshal_head_paths(path: str) -> list[str] | None:
    """Decode the first payload element (root str or tuple of dir strs) without loading the snapshot."""
    fd = -1
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        raw = os.read(fd, SNAP_HEADER_SIZE + SNAP_HEAD_READ)
    except OSError:
        return None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) < SNAP_HEADER_SIZE + 2 or raw[:8] not in SNAP_MAGICS:
        return None
    try:
        return decode_snapshot_head(raw[SNAP_HEADER_SIZE:])
    except (UnicodeDecodeError, IndexError, struct.error):
        return None


def decode_snapshot_head(buf: bytes) -> list[str] | None:
    if not buf:
        return None
    if (buf[0] & 0x7F) == 0x28:
        pos = 5
    elif (buf[0] & 0x7F) == 0x29:
        pos = 2
    else:
        return None
    if pos >= len(buf):
        return None

    def read_str(at: int) -> tuple[str, int] | None:
        tag = buf[at] & 0x7F if at < len(buf) else 0
        if tag in (0x7A, 0x5A):
            if at + 2 > len(buf):
                return None
            n, start = buf[at + 1], at + 2
        elif tag in (0x75, 0x61, 0x41, 0x74):
            if at + 5 > len(buf):
                return None
            n, start = struct.unpack_from("<I", buf, at + 1)[0], at + 5
        else:
            return None
        if start + n > len(buf):
            return None
        return buf[start:start + n].decode("utf-8", errors="surrogatepass"), start + n

    if pos >= len(buf):
        return None
    tag = buf[pos] & 0x7F
    if tag in (0x28, 0x29):
        if tag == 0x29:
            if pos + 2 > len(buf):
                return None
            count, pos = buf[pos + 1], pos + 2
        else:
            if pos + 5 > len(buf):
                return None
            count, pos = struct.unpack_from("<I", buf, pos + 1)[0], pos + 5
        out: list[str] = []
        for _ in range(count):
            item = read_str(pos)
            if item is None:
                return None
            out.append(item[0])
            pos = item[1]
        return out
    one = read_str(pos)
    return None if one is None else [one[0]]


def snapshot_gc(directory: str, keep_path: str) -> None:
    """Drop expired/orphaned snapshots and cap the cache dir; never follows symlinks."""
    try:
        now = time.time()
        files: list[tuple[float, int, str]] = []
        with os.scandir(directory) as it:
            for entry in it:
                try:
                    if not entry.name.endswith(".snap") or entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                path = os.path.join(directory, entry.name)
                if path == keep_path:
                    continue
                roots = snapshot_marshal_head_paths(path)
                stale = now - st.st_mtime > SNAP_MAX_AGE_S
                orphan = bool(roots) and not any(os.path.exists(r) for r in roots)
                if stale or orphan:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
                    continue
                files.append((st.st_mtime, st.st_size, path))
        try:
            keep_size = os.lstat(keep_path).st_size
        except OSError:
            keep_size = 0
        total = keep_size + sum(sz for _, sz, _ in files)
        for _mt, sz, path in sorted(files):
            if total <= SNAP_CACHE_CAP_BYTES:
                break
            try:
                os.unlink(path)
                total -= sz
            except OSError:
                pass
    except OSError:
        pass


def encode_snapshot_dirs(dir_mtimes: dict[str, int]) -> bytes:
    """Serialize a `{dir_path: mtime_ns}` mapping into the snapshot trailer binary format."""
    parts = [struct.pack("<I", len(dir_mtimes))]
    for d, mt_ns in dir_mtimes.items():
        raw = d.encode("utf-8", errors="surrogatepass")
        parts.append(struct.pack("<Iq", len(raw), int(mt_ns)))
        parts.append(raw)
    return b"".join(parts)


def decode_snapshot_dirs(blob: bytes) -> dict[str, int]:
    """Decode and validate a serialized snapshot directory-mtime trailer."""
    mv = memoryview(blob)
    end = len(mv)
    if end < 4:
        raise ValueError("snapshot dir block truncated")
    (count,) = struct.unpack_from("<I", mv, 0)
    if count > 200000:
        raise ValueError("snapshot dir count invalid")
    off = 4
    out: dict[str, int] = {}
    for _ in range(count):
        if off + 12 > end:
            raise ValueError("snapshot dir entry truncated")
        name_len, mt_ns = struct.unpack_from("<Iq", mv, off)
        off += 12
        if name_len > 65536 or off + name_len > end:
            raise ValueError("snapshot dir name invalid")
        try:
            name = bytes(mv[off:off + name_len]).decode("utf-8", errors="surrogatepass")
        except UnicodeDecodeError:
            raise ValueError("snapshot dir name decode invalid")
        off += name_len
        out[name] = mt_ns
    if off != end:
        raise ValueError("snapshot dir block trailing bytes")
    return out


def snapshot_dirty_dirs(
    dir_mtimes: dict[str, int],
    max_dirty: int = SNAP_MAX_DIRTY_DIRS,
) -> tuple[list[str], int]:
    """Return `(dirty_dirs, count)` stopping once `count > max_dirty`."""
    dirty: list[str] = []
    for d, old_mt in dir_mtimes.items():
        try:
            changed = os.stat(d).st_mtime_ns != old_mt
        except OSError:
            changed = True
        if changed:
            dirty.append(d)
            if len(dirty) > max_dirty:
                break
    return dirty, len(dirty)
