"""Minimal persistent NDJSON client bootstrap shared by the MacShell AI helpers.

Only os/sys are loaded eagerly. `json`, `select` and `time` are imported after the `ready` line has
been written and flushed, so `python3 -S -I -B <helper> client` can announce readiness without
compiling or importing the heavy helper modules. A bounded partial-line buffer keeps a malformed
stream without newlines from growing memory without limit.
"""

from __future__ import annotations

import os
import sys

CLIENT_IDLE = 600.0
NDJSON_MAX_LINE = 4 * 1024 * 1024   # hard cap for one NDJSON line / partial line without a newline
MAX_LINE = NDJSON_MAX_LINE
DELTA_PREFIX = b'{"type":"delta","delta":"'
_JSON = None
_SELECT = None
_DELTA_RE = None


def _json():
    global _JSON
    if _JSON is None:
        import json
        _JSON = json
    return _JSON


def _select():
    global _SELECT
    if _SELECT is None:
        import select
        _SELECT = select
    return _SELECT


def _delta_re():
    global _DELTA_RE
    if _DELTA_RE is None:
        import re
        _DELTA_RE = re.compile(rb'\{"type":"delta","delta":"[\x20-\x21\x23-\x5b\x5d-\x7e]*"\}')
    return _DELTA_RE


def _rid_bytes(req_id):
    """`id` as injectable JSON bytes for int and plain ASCII ids, else None (json.dumps fallback)."""
    if isinstance(req_id, int) and not isinstance(req_id, bool):
        return str(int(req_id)).encode()
    if isinstance(req_id, str) and 0 < len(req_id) <= 64:
        if req_id.isascii() and all(c.isalnum() or c in "_-" for c in req_id):
            return b'"' + req_id.encode() + b'"'
    return None


def _fast_delta_line(line: bytes, rid: bytes | None) -> bytes | None:
    """Append `"id"` to a canonical delta line while preserving strict JSON safety.

    Plain ASCII `{"type":"delta","delta":"<string>"}` lines without escapes, quotes or control characters are
    validated in one byte-regex pass and spliced without parsing. Any non-ASCII byte, escape, extra field or
    doubt takes the strict `json.loads` check; invalid JSON, lone surrogates and trailing garbage return None and
    reach the json.loads/json.dumps fallback.
    """
    if rid is None:
        return None
    if _delta_re().fullmatch(line) is not None:
        return line[:-1] + b',"id":' + rid + b"}"
    if not line.startswith(DELTA_PREFIX) or not line.endswith(b"}"):
        return None
    try:
        obj = _json().loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(obj, dict) or len(obj) != 2 or obj.get("type") != "delta":
        return None
    text = obj.get("delta")
    if not isinstance(text, str):
        return None
    try:
        text.encode("utf-8")            # a lone \ud800 escape parses but is not representable text
    except UnicodeEncodeError:
        return None
    return line[:-1] + b',"id":' + rid + b"}"


def _finite(obj):
    """Replace NaN/Infinity recursively so allow_nan=False never leaks invalid JSON to QML."""
    if isinstance(obj, float):
        if obj != obj or obj in (float("inf"), float("-inf")):
            return None
        return obj
    if isinstance(obj, dict):
        return {k: _finite(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_finite(v) for v in obj]
    if isinstance(obj, tuple):
        return [_finite(v) for v in obj]
    return obj


def _dumps(obj) -> str:
    json = _json()
    try:
        return json.dumps(obj, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError):
        return json.dumps(_finite(obj), separators=(",", ":"), allow_nan=False)


def _mute_stdout() -> None:
    """After a closed stdout pipe, point fd 1 at /dev/null so interpreter shutdown emits no traceback."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, 1)
        finally:
            os.close(devnull)
    except OSError:
        pass


class NdjsonClient:
    """stdin/stdout NDJSON bridge forwarding daemon streams through one select() loop."""

    def __init__(self) -> None:
        # socket -> [buffer, request id, final type, failure reply, timeout, deadline,
        #            connect, seen_any, retry_empty_eof, retried]
        self._streams: dict = {}
        self._broken = False
        self._auto_flush = True
        self._text_pending = False
        self._poller = None
        self._fd_of: dict = {}          # source (0 or socket) -> registered fd
        self._src_of: dict = {}         # registered fd -> source

    def _register(self, src) -> None:
        """Register one source (stdin or a stream socket) with the persistent poller."""
        poller = self._poller
        if poller is None or src in self._fd_of:
            return
        if src == 0:
            fd = 0
        else:
            try:
                fd = src.fileno()
            except (OSError, ValueError, AttributeError):
                return
            if fd <= 0 or fd in self._src_of:
                return
        try:
            poller.register(fd, _select().POLLIN)
        except (OSError, ValueError, KeyError):
            return
        self._fd_of[src] = fd
        self._src_of[fd] = src

    def _unpoll(self, src) -> None:
        fd = self._fd_of.pop(src, None)
        if fd is None:
            return
        if self._src_of.get(fd) is src:
            del self._src_of[fd]
        poller = self._poller
        if poller is not None:
            try:
                poller.unregister(fd)
            except (OSError, ValueError, KeyError):
                pass

    def write(self, obj: dict):
        if self._broken:
            return 0
        try:
            sys.stdout.write(_dumps(obj) + "\n")
            if self._auto_flush:
                sys.stdout.flush()
            else:
                self._text_pending = True
            return 0
        except (BrokenPipeError, OSError):
            self._broken = True
            _mute_stdout()
            return 0

    def _flush(self) -> None:
        self._text_pending = False
        if self._broken:
            return
        try:
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            self._broken = True
            _mute_stdout()

    def _write_raw(self, data: bytes) -> None:
        """Write already serialized lines in one go; text buffered before them is flushed first to keep order."""
        if self._broken:
            return
        try:
            if self._text_pending:
                self._flush()
            buf = getattr(sys.stdout, "buffer", None)
            if buf is None:
                sys.stdout.write(data.decode("utf-8", errors="replace"))
            else:
                buf.write(data)
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            self._broken = True
            _mute_stdout()

    def _flush_raw(self, raw: bytearray) -> None:
        if raw:
            data = bytes(raw)
            del raw[:]
            self._write_raw(data)

    def open(self, connect, req_id, final: str, failure: dict, timeout: float,
             retry_empty_eof: bool = False) -> None:
        """Forward the reply lines of connect()'s socket: typed lines as they are, the last one as `final`.

        With `retry_empty_eof=True`, an EOF before any byte/event arrived triggers exactly one reconnect with the
        remaining timeout instead of emitting `failure` immediately.
        """
        import time
        try:
            sock = connect()
        except (OSError, ValueError):
            self.write({**failure, "type": final, "id": req_id})
            return
        self._streams[sock] = [bytearray(), req_id, final, failure, timeout, time.monotonic() + timeout,
                               connect, False, bool(retry_empty_eof), False, _rid_bytes(req_id)]
        self._register(sock)

    def drop(self, final: str) -> bool:
        """Close the open streams of one kind without an answer (their request was superseded)."""
        gone = [s for s, st in self._streams.items() if st[2] == final]
        for s in gone:
            del self._streams[s]
            self._unpoll(s)
            s.close()
        return bool(gone)

    def _finish(self, sock, reply) -> None:
        st = self._streams.pop(sock)
        self._unpoll(sock)
        sock.close()
        self.write({**(reply if isinstance(reply, dict) else st[3]), "type": st[2], "id": st[1]})

    def _pump(self, sock) -> None:
        old_auto_flush = self._auto_flush
        self._auto_flush = False
        try:
            self._pump_stream(sock)
        finally:
            self._auto_flush = old_auto_flush

    def _pump_stream(self, sock) -> None:
        st = self._streams[sock]
        old_deadline = st[5]
        try:
            chunk = sock.recv(65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            chunk = b""
        if chunk and len(st) > 7:
            st[7] = True                     # any byte arrived: no longer an empty EOF
        buf = st[0]
        if not isinstance(buf, bytearray):
            buf = bytearray(buf)
            st[0] = buf
        if chunk:
            buf.extend(chunk)
        st[5] = self._now() + st[4]
        if len(st) > 10:
            rid = st[10]
        else:
            rid = _rid_bytes(st[1])
            if len(st) == 10:
                st.append(rid)
        raw = bytearray()               # fast-path delta lines of this chunk, written as one block
        pos = 0
        wrote = False
        while True:
            idx = buf.find(b"\n", pos)
            if idx < 0:
                break
            line = bytes(buf[pos:idx])
            pos = idx + 1
            if len(line) > MAX_LINE:
                if pos:
                    del buf[:pos]
                self._flush_raw(raw)
                self._finish(sock, None)
                self._flush()
                return
            if not line.strip():
                continue
            fast = _fast_delta_line(line, rid)
            if fast is not None:
                raw.extend(fast)
                raw.extend(b"\n")
                continue
            try:
                obj = _json().loads(line)
            except (ValueError, RecursionError):
                obj = None
            if isinstance(obj, dict) and obj.get("type") not in (None, "done"):
                self._flush_raw(raw)
                self.write({**obj, "id": st[1]})
                wrote = True
                continue
            if pos:
                del buf[:pos]
            self._flush_raw(raw)
            self._finish(sock, obj)
            self._flush()
            return
        if pos:
            del buf[:pos]
        self._flush_raw(raw)
        if wrote:
            self._flush()
        if len(buf) > MAX_LINE:
            self._finish(sock, None)
            self._flush()
            return
        if not chunk:
            if len(st) > 8 and st[8] and not st[7] and not st[9]:
                # Transparent single retry: EOF before any event (e.g. daemon still loading) -> one reconnect.
                del self._streams[sock]
                self._unpoll(sock)
                sock.close()
                try:
                    new_sock = st[6]()
                except (OSError, ValueError):
                    self.write({**st[3], "type": st[2], "id": st[1]})
                    self._flush()
                    return
                now = self._now()
                remaining = max(0.0, old_deadline - now)
                self._streams[new_sock] = [bytearray(), st[1], st[2], st[3], st[4], now + remaining,
                                           st[6], False, st[8], True, _rid_bytes(st[1])]
                self._register(new_sock)
                return
            self._finish(sock, None)
            self._flush()

    @staticmethod
    def _now() -> float:
        import time
        return time.monotonic()

    def run(self, handle, idle: float = CLIENT_IDLE, announce: bool = True) -> int:
        """handle(request, client) answers one stdin line; it may open() daemon streams. Returns at stdin EOF,
        after `idle` seconds with nothing open, or when an incomplete line exceeds the 4 MiB hard cap.

        `announce=False` lets a thin bootstrap emit the ready line before even loading this module.
        """
        if self._broken:
            return 0
        if announce:
            try:
                sys.stdout.write('{"type":"ready"}\n')
                sys.stdout.flush()
            except (BrokenPipeError, OSError):
                self._broken = True
                _mute_stdout()
                return 0
        import math
        import select
        import time
        default_idle = float(idle)
        try:
            idle = float(os.environ.get("MACSHELL_CLIENT_IDLE") or default_idle)
        except (TypeError, ValueError):
            idle = default_idle
        if not math.isfinite(idle):
            idle = default_idle if math.isfinite(default_idle) else CLIENT_IDLE
        pending = bytearray()
        quiet_since = time.monotonic()
        poller = None
        if hasattr(select, "poll"):
            try:
                poller = select.poll()
            except (OSError, ValueError):
                poller = None
        self._poller = poller
        if poller is not None:
            self._register(0)
            for sock in list(self._streams):
                self._register(sock)
        mask = select.POLLIN | select.POLLHUP | select.POLLERR | select.POLLNVAL
        try:
            while True:
                if self._broken:
                    return 0
                now = time.monotonic()
                for sock in [s for s, st in self._streams.items() if now >= st[5]]:
                    self._finish(sock, None)
                for sock in list(self._streams):
                    try:
                        fileno = sock.fileno()
                    except (OSError, ValueError, AttributeError):
                        fileno = -1
                    if fileno < 0:
                        self._finish(sock, None)
                if self._streams:
                    quiet_since = now                   # an open answer is not quiet, however long it takes
                    wake = min(st[5] for st in self._streams.values())
                else:
                    wake = quiet_since + idle
                    if now >= wake:
                        return 0
                timeout = max(0.0, wake - now)
                ready = None
                if poller is not None:
                    for sock in list(self._streams):
                        self._register(sock)
                    poll_ms = 0 if timeout <= 0 else max(1, math.ceil(timeout * 1000))
                    src_of = self._src_of
                    ready = []
                    for fd, ev in poller.poll(poll_ms):
                        if not ev & mask:
                            continue
                        src = 0 if fd == 0 else src_of.get(fd)
                        if src is not None:
                            ready.append(src)
                if ready is None:
                    ready, _, _ = select.select([0, *self._streams], [], [], timeout)
                if ready:
                    quiet_since = time.monotonic()
                for src in ready:
                    if src != 0:
                        if src in self._streams:    # a request handled in this round may have dropped it
                            self._pump(src)
                        continue
                    try:
                        data = os.read(0, 65536)
                    except OSError:
                        return 0
                    if not data:
                        return 0
                    old_len = len(pending)
                    pending.extend(data)
                    if len(pending) > MAX_LINE and b"\n" not in pending:
                        return 0                    # abort an incomplete line at the cap instead of growing forever
                    line_start = 0
                    search_from = old_len
                    while True:
                        nl = pending.find(b"\n", search_from)
                        if nl < 0:
                            break
                        line = bytes(pending[line_start:nl])
                        line_start = nl + 1
                        search_from = line_start
                        if len(line) > MAX_LINE:
                            return 0
                        try:
                            req = _json().loads(line)
                        except (ValueError, RecursionError):
                            continue
                        if isinstance(req, dict):
                            handle(req, self)
                            if self._broken:
                                return 0
                    if line_start:
                        del pending[:line_start]
                    if len(pending) > MAX_LINE:
                        return 0
        finally:
            self._poller = None
            self._fd_of.clear()
            self._src_of.clear()
            for sock in list(self._streams):
                del self._streams[sock]
                try:
                    sock.close()
                except (OSError, ValueError):
                    pass
