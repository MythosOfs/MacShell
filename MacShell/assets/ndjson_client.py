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


def _json():
    import json
    return json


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

    def write(self, obj: dict):
        if self._broken:
            return 0
        try:
            sys.stdout.write(_dumps(obj) + "\n")
            if self._auto_flush:
                sys.stdout.flush()
            return 0
        except (BrokenPipeError, OSError):
            self._broken = True
            _mute_stdout()
            return 0

    def _flush(self) -> None:
        if self._broken:
            return
        try:
            sys.stdout.flush()
        except (BrokenPipeError, OSError):
            self._broken = True
            _mute_stdout()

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
                               connect, False, bool(retry_empty_eof), False]

    def drop(self, final: str) -> bool:
        """Close the open streams of one kind without an answer (their request was superseded)."""
        gone = [s for s, st in self._streams.items() if st[2] == final]
        for s in gone:
            del self._streams[s]
            s.close()
        return bool(gone)

    def _finish(self, sock, reply) -> None:
        st = self._streams.pop(sock)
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
                self._finish(sock, None)
                self._flush()
                return
            if not line.strip():
                continue
            try:
                obj = _json().loads(line)
            except (ValueError, RecursionError):
                obj = None
            if isinstance(obj, dict) and obj.get("type") not in (None, "done"):
                self.write({**obj, "id": st[1]})
                wrote = True
                continue
            if pos:
                del buf[:pos]
            self._finish(sock, obj)
            self._flush()
            return
        if pos:
            del buf[:pos]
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
                                           st[6], False, st[8], True]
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
        idle = float(os.environ.get("MACSHELL_CLIENT_IDLE") or idle)
        pending = b""
        quiet_since = time.monotonic()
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
            if hasattr(select, "poll"):
                poller = select.poll()
                src_by_fd = {0: 0}
                poller.register(0, select.POLLIN)
                for sock in list(self._streams):
                    if sock not in self._streams:
                        continue
                    try:
                        fileno = sock.fileno()
                    except (OSError, ValueError, AttributeError):
                        fileno = -1
                    if fileno < 0:
                        self._finish(sock, None)
                        continue
                    if fileno in src_by_fd:
                        continue
                    src_by_fd[fileno] = sock
                    poller.register(fileno, select.POLLIN)
                mask = select.POLLIN | select.POLLHUP | select.POLLERR | select.POLLNVAL
                poll_ms = 0 if timeout <= 0 else max(1, math.ceil(timeout * 1000))
                ready = [src_by_fd[fd] for fd, ev in poller.poll(poll_ms)
                         if ev & mask and fd in src_by_fd]
            if ready is None:
                ready, _, _ = select.select([0, *self._streams], [], [], timeout)
            if ready:
                quiet_since = time.monotonic()
            for src in ready:
                if src != 0:
                    if src in self._streams:        # a request handled in this round may have dropped it
                        self._pump(src)
                    continue
                try:
                    data = os.read(0, 65536)
                except OSError:
                    return 0
                if not data:
                    return 0
                combined = pending + data
                if len(combined) > MAX_LINE and b"\n" not in combined:
                    return 0                        # abort an incomplete line at the cap instead of growing forever
                *lines, pending = combined.split(b"\n")
                if len(pending) > MAX_LINE:
                    return 0
                for line in lines:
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
