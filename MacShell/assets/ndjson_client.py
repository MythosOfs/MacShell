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
MAX_LINE = 1024 * 1024          # hard cap for one NDJSON line / partial line without a newline


def _json():
    import json
    return json


class NdjsonClient:
    """stdin/stdout NDJSON bridge forwarding daemon streams through one select() loop."""

    def __init__(self) -> None:
        self._streams: dict = {}       # socket -> [buffer, request id, final type, failure reply, timeout, deadline]

    def write(self, obj: dict) -> None:
        sys.stdout.write(_json().dumps(obj, separators=(",", ":")) + "\n")
        sys.stdout.flush()

    def open(self, connect, req_id, final: str, failure: dict, timeout: float) -> None:
        """Forward the reply lines of connect()'s socket: typed lines as they are, the last one as `final`."""
        import time
        try:
            sock = connect()
        except (OSError, ValueError):
            self.write({"type": final, "id": req_id, **failure})
            return
        self._streams[sock] = [b"", req_id, final, failure, timeout, time.monotonic() + timeout]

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
        self.write({"type": st[2], "id": st[1], **(reply if isinstance(reply, dict) else st[3])})

    def _pump(self, sock) -> None:
        st = self._streams[sock]
        try:
            chunk = sock.recv(65536)
        except OSError:
            chunk = b""
        st[0] += chunk
        st[5] = self._now() + st[4]
        while b"\n" in st[0]:
            line, st[0] = st[0].split(b"\n", 1)
            if len(line) > MAX_LINE:
                self._finish(sock, None)
                return
            if not line.strip():
                continue
            try:
                obj = _json().loads(line)
            except ValueError:
                obj = None
            if isinstance(obj, dict) and obj.get("type") not in (None, "done"):
                self.write({"id": st[1], **obj})
                continue
            self._finish(sock, obj)
            return
        if len(st[0]) > MAX_LINE:
            self._finish(sock, None)
            return
        if not chunk:
            self._finish(sock, None)

    @staticmethod
    def _now() -> float:
        import time
        return time.monotonic()

    def run(self, handle, idle: float = CLIENT_IDLE) -> int:
        """handle(request, client) answers one stdin line; it may open() daemon streams. Returns at stdin EOF,
        after `idle` seconds with nothing open, or when an incomplete line exceeds the 1 MiB hard cap."""
        sys.stdout.write('{"type":"ready"}\n')
        sys.stdout.flush()
        import select
        import time
        idle = float(os.environ.get("MACSHELL_CLIENT_IDLE") or idle)
        pending = b""
        quiet_since = time.monotonic()
        while True:
            now = time.monotonic()
            for sock in [s for s, st in self._streams.items() if now >= st[5]]:
                self._finish(sock, None)
            if self._streams:
                quiet_since = now                   # an open answer is not quiet, however long it takes
                wake = min(st[5] for st in self._streams.values())
            else:
                wake = quiet_since + idle
                if now >= wake:
                    return 0
            ready, _, _ = select.select([0, *self._streams], [], [], max(0.0, wake - now))
            if ready:
                quiet_since = time.monotonic()
            for src in ready:
                if src != 0:
                    if src in self._streams:        # a request handled in this round may have dropped it
                        self._pump(src)
                    continue
                data = os.read(0, 65536)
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
                    except ValueError:
                        continue
                    if isinstance(req, dict):
                        handle(req, self)
