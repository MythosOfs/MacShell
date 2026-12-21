#!/usr/bin/env python3
"""Safe file read/write helper for MacText.

Usage:
  file-io.py read <path>
  file-io.py stat <path>
  file-io.py write <path>        (JSON object on stdin: content, encoding, eol)

Prints one compact JSON object per call. Writes are atomic: a temporary file
in the same directory is written, fsynced, chmodded to the target's mode and
renamed over the target with os.replace. Symlink targets and non-regular files
are refused.
"""

import json
import os
import stat as statmod
import sys
import tempfile

READONLY_LIMIT = 20 * 1024 * 1024
REJECT_LIMIT = 200 * 1024 * 1024
PREVIEW_LIMIT = 256 * 1024
BINARY_SNIFF = 8192


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def fail(error, **extra):
    out = {"ok": False, "error": error}
    out.update(extra)
    emit(out)
    return 1


def check_path(path):
    if not isinstance(path, str) or path == "" or "\x00" in path:
        return None
    return os.path.abspath(path)


def detect_encoding(data):
    if data.startswith(b"\xef\xbb\xbf"):
        return "UTF-8", 3
    if data.startswith(b"\xff\xfe"):
        return "UTF-16LE", 2
    if data.startswith(b"\xfe\xff"):
        return "UTF-16BE", 2
    try:
        data.decode("utf-8", "strict")
        return "UTF-8", 0
    except UnicodeDecodeError:
        return "Latin-1", 0


def decode_bytes(data, encoding, start, strict):
    raw = data[start:]
    if encoding == "UTF-8":
        return raw.decode("utf-8", "strict" if strict else "replace")
    if encoding == "UTF-16LE":
        return raw.decode("utf-16-le", "strict" if strict else "replace")
    if encoding == "UTF-16BE":
        return raw.decode("utf-16-be", "strict" if strict else "replace")
    return raw.decode("latin-1")


def detect_eol(text):
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    return "CRLF" if crlf > lf else "LF"


def cmd_read(path):
    p = check_path(path)
    if p is None:
        return fail("invalid-path")
    try:
        st = os.stat(p)
    except FileNotFoundError:
        return fail("not-found", path=p)
    except OSError as exc:
        return fail("io-error", path=p, detail=str(exc))
    if not statmod.S_ISREG(st.st_mode):
        return fail("not-regular", path=p)
    if st.st_size > REJECT_LIMIT:
        return fail("too-large", path=p, size=st.st_size)

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(p, flags)
    except OSError as exc:
        return fail("io-error", path=p, detail=str(exc))
    try:
        fst = os.fstat(fd)
        if not statmod.S_ISREG(fst.st_mode):
            return fail("not-regular", path=p)
        size = fst.st_size
        if size > REJECT_LIMIT:
            return fail("too-large", path=p, size=size)
        head = os.read(fd, min(BINARY_SNIFF, size))
        utf16_bom = head.startswith(b"\xff\xfe") or head.startswith(b"\xfe\xff")
        if not utf16_bom and b"\x00" in head:
            return fail("binary", path=p, size=size)
        readonly = False
        reason = ""
        truncated = False
        if size > READONLY_LIMIT:
            readonly = True
            reason = "large"
            truncated = True
            want = min(PREVIEW_LIMIT, size)
        else:
            want = size
        os.lseek(fd, 0, os.SEEK_SET)
        chunks = []
        remaining = want
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
    except OSError as exc:
        return fail("io-error", path=p, detail=str(exc))
    finally:
        os.close(fd)

    encoding, start = detect_encoding(data)
    try:
        text = decode_bytes(data, encoding, start, not truncated)
    except UnicodeDecodeError:
        encoding, start = "Latin-1", 0
        text = decode_bytes(data, encoding, start, False)
    if not truncated and not os.access(p, os.W_OK):
        readonly = True
        reason = "permissions"
    emit({
        "ok": True,
        "path": p,
        "content": text,
        "encoding": encoding,
        "eol": detect_eol(text),
        "size": size,
        "mode": "readonly" if readonly else "edit",
        "reason": reason,
        "truncated": truncated,
        "mtime_ns": fst.st_mtime_ns,
        "permissions": statmod.S_IMODE(fst.st_mode),
    })
    return 0


def cmd_stat(path):
    p = check_path(path)
    if p is None:
        return fail("invalid-path")
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        emit({"ok": True, "exists": False, "path": p})
        return 0
    except OSError as exc:
        return fail("io-error", path=p, detail=str(exc))
    emit({
        "ok": True,
        "exists": True,
        "path": p,
        "regular": statmod.S_ISREG(st.st_mode),
        "symlink": statmod.S_ISLNK(st.st_mode),
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "permissions": statmod.S_IMODE(st.st_mode),
    })
    return 0


def encode_content(content, encoding, eol):
    text = content.replace("\r\n", "\n").replace("\r", "\n")
    if eol == "CRLF":
        text = text.replace("\n", "\r\n")
    if encoding == "UTF-8":
        return text.encode("utf-8")
    if encoding == "UTF-16LE":
        return b"\xff\xfe" + text.encode("utf-16-le")
    if encoding == "UTF-16BE":
        return b"\xfe\xff" + text.encode("utf-16-be")
    if encoding == "Latin-1":
        return text.encode("latin-1")
    raise ValueError("unsupported-encoding")


def cmd_write(path, payload):
    p = check_path(path)
    if p is None:
        return fail("invalid-path")
    if not isinstance(payload, dict):
        return fail("bad-request")
    content = payload.get("content")
    if not isinstance(content, str):
        return fail("bad-request")
    encoding = payload.get("encoding") or "UTF-8"
    eol = payload.get("eol") or "LF"
    if encoding not in ("UTF-8", "UTF-16LE", "UTF-16BE", "Latin-1"):
        return fail("unsupported-encoding")
    try:
        data = encode_content(content, encoding, eol)
    except UnicodeEncodeError:
        return fail("encoding-error")
    except ValueError as exc:
        return fail(str(exc))

    directory = os.path.dirname(p)
    if not directory or not os.path.isdir(directory):
        return fail("no-such-directory", path=p)

    mode = 0o644
    try:
        lst = os.lstat(p)
    except FileNotFoundError:
        lst = None
    except OSError as exc:
        return fail("io-error", path=p, detail=str(exc))
    if lst is not None:
        if statmod.S_ISLNK(lst.st_mode):
            return fail("symlink", path=p)
        if not statmod.S_ISREG(lst.st_mode):
            return fail("not-regular", path=p)
        mode = statmod.S_IMODE(lst.st_mode)

    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix="." + os.path.basename(p) + ".mactext-", suffix=".tmp", dir=directory)
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(data)
            written = 0
            while written < len(view):
                written += os.write(fd, view[written:])
            os.fsync(fd)
            os.fchmod(fd, mode)
        finally:
            os.close(fd)
        os.replace(tmp_path, p)
        tmp_path = None
        try:
            dfd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
    except OSError as exc:
        return fail("io-error", path=p, detail=str(exc))
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    try:
        st = os.stat(p)
    except OSError:
        st = None
    emit({
        "ok": True,
        "path": p,
        "size": len(data),
        "encoding": encoding,
        "eol": eol,
        "permissions": mode,
        "mtime_ns": st.st_mtime_ns if st else 0,
    })
    return 0


def main(argv):
    if len(argv) < 3:
        return fail("usage")
    cmd, path = argv[1], argv[2]
    if cmd == "read":
        return cmd_read(path)
    if cmd == "stat":
        return cmd_stat(path)
    if cmd == "write":
        line = sys.stdin.readline()
        try:
            payload = json.loads(line) if line else None
        except ValueError:
            return fail("bad-request")
        return cmd_write(path, payload)
    return fail("unknown-command")


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception as exc:
        fail("internal", detail=str(exc))
