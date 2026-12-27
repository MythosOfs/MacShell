#!/usr/bin/python3 -I
"""Native-messaging host for the MacShell Tab Mixer extension (Helium / Chromium).

The browser starts this process and talks Chromium native messaging on stdin/stdout (4-byte little-endian length +
UTF-8 JSON). MacShell talks NDJSON on a Unix socket ($XDG_RUNTIME_DIR/macshell-helium-audio.sock, mode 0600):

  bridge -> client  {"type":"tabs","tabs":[{"id":1,"title":"...","domain":"...","muted":false,"volume":100,"favIconUrl":"data:..."}]}
                    {"type":"pong"}
  client -> bridge  {"type":"set_volume","tabId":1,"volume":65}  {"type":"set_muted","tabId":1,"muted":true}  {"type":"ping"}

Every new client gets the current snapshot at once. Commands are validated and only forwarded for tabs in the snapshot.
Single-threaded select loop, no polling; exits when the browser closes stdin and removes the socket it created.
"""

import json
import math
import os
import re
import selectors
import signal
import socket
import stat
import struct
import sys

SOCK_NAME = "macshell-helium-audio.sock"
MAX_FRAME = 1024 * 1024         # browser -> host; our extension sends a few KB
MAX_LINE = 4096                 # one command from a client
MAX_CLIENT_OUT = 1024 * 1024    # a client that does not read is dropped once this much is queued
MAX_CLIENTS = 16
MAX_TABS = 64
MAX_TITLE = 300
MAX_DOMAIN = 253
MAX_ICON = 48 * 1024
ICON_RE = re.compile(r"data:image/(?:png|jpeg|gif|webp|x-icon|vnd\.microsoft\.icon);base64,[A-Za-z0-9+/]+={0,2}")


def socket_path(env=None):
    env = os.environ if env is None else env
    if env.get("MACSHELL_HELIUM_SOCK"):
        return env["MACSHELL_HELIUM_SOCK"]
    rt = env.get("XDG_RUNTIME_DIR")
    if not rt:
        return None             # no shared /tmp fallback: tab titles stay private
    return os.path.join(rt, SOCK_NAME)


def encode_frame(obj):
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
    return struct.pack("<I", len(data)) + data


class FrameDecoder:
    """Incremental decoder for native-messaging frames. feed() returns the complete messages; raises ValueError on
    an oversized frame (the stream cannot be resynchronised after that)."""

    def __init__(self, limit=MAX_FRAME):
        self.buf = bytearray()
        self.limit = limit

    def feed(self, data):
        self.buf += data
        out = []
        while len(self.buf) >= 4:
            (n,) = struct.unpack("<I", self.buf[:4])
            if n > self.limit:
                raise ValueError("frame too large: %d" % n)
            if len(self.buf) < 4 + n:
                break
            raw = bytes(self.buf[4:4 + n])
            del self.buf[:4 + n]
            try:
                out.append(json.loads(raw.decode()))
            except (UnicodeDecodeError, ValueError):
                pass            # a broken message is skipped, the framing itself is still intact
        return out


def _clean_text(s, limit):
    s = "".join(ch for ch in str(s)
                if ch >= " " and ch != "\x7f" and not 0xD800 <= ord(ch) <= 0xDFFF)
    return s[:limit]


def _tab_id(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 2 ** 31 else None


def sanitize_tabs(tabs):
    """Browser snapshot -> the list MacShell gets. Unknown fields are dropped, sizes capped, favicons only as small
    inline raster data: URLs (the shell never fetches anything from the network)."""
    out = []
    if not isinstance(tabs, list):
        return out
    seen = set()
    for t in tabs:
        if not isinstance(t, dict):
            continue
        tid = _tab_id(t.get("id"))
        if tid is None or tid in seen:
            continue
        seen.add(tid)
        vol = t.get("volume", 100)
        if isinstance(vol, bool) or not isinstance(vol, (int, float)) or not math.isfinite(vol):
            vol = 100
        else:
            vol = int(round(max(0, min(100, vol))))
        icon = t.get("favIconUrl")
        icon = icon if isinstance(icon, str) and len(icon) <= MAX_ICON and ICON_RE.fullmatch(icon) else ""
        out.append({
            "id": tid,
            "title": _clean_text(t.get("title") or "", MAX_TITLE),
            "domain": _clean_text(t.get("domain") or "", MAX_DOMAIN),
            "muted": t.get("muted") is True,
            "volume": vol,
            "favIconUrl": icon,
        })
        if len(out) >= MAX_TABS:
            break
    return out


def parse_command(line, known_ids):
    """One NDJSON line from a client -> validated command dict, or None."""
    try:
        msg = json.loads(line)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(msg, dict):
        return None
    kind = msg.get("type")
    if kind == "ping":
        return {"type": "ping"}
    tid = _tab_id(msg.get("tabId"))
    if tid is None or tid not in known_ids:
        return None
    if kind == "set_volume":
        v = msg.get("volume")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        return {"type": "set_volume", "tabId": tid, "volume": int(round(max(0, min(100, v))))}
    if kind == "set_muted" and isinstance(msg.get("muted"), bool):
        return {"type": "set_muted", "tabId": tid, "muted": msg["muted"]}
    return None


class Client:
    def __init__(self, sock):
        self.sock = sock
        self.inbuf = b""
        self.outbuf = b""


class Bridge:
    def __init__(self, path, fin, fout):
        self.path = path
        self.fin = fin
        self.fout = fout
        self.sel = selectors.DefaultSelector()
        self.server = None
        self.ino = None
        self.clients = {}
        self.decoder = FrameDecoder()
        self.browser_outbuf = bytearray()
        self._watching_browser = False
        self.tabs = []
        self.snapshot_line = self._line({"type": "tabs", "tabs": []})

    @staticmethod
    def _line(obj):
        return (json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n").encode()

    # ── socket setup / cleanup ──
    def listen(self):
        try:
            st = os.lstat(self.path)
        except FileNotFoundError:
            st = None
        if st is not None:
            if not stat.S_ISSOCK(st.st_mode):
                raise SystemExit("refusing to replace non-socket %s" % self.path)
            if st.st_uid != os.getuid():
                raise SystemExit("refusing to replace socket owned by another user: %s" % self.path)
            # stale (crashed bridge) or live (another browser profile): either way the newest browser takes over
            os.unlink(self.path)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            srv.bind(self.path)
        finally:
            os.umask(old)
        srv.listen(8)
        srv.setblocking(False)
        self.server = srv
        self.ino = os.lstat(self.path).st_ino
        self.sel.register(srv, selectors.EVENT_READ, "accept")

    def cleanup(self):
        for c in list(self.clients.values()):
            self._drop(c)
        if self.server is not None:
            try:
                self.sel.unregister(self.server)
            except (KeyError, ValueError):
                pass
            self.server.close()
            self.server = None
            try:   # only our own socket: a newer bridge may have taken the path over
                if os.lstat(self.path).st_ino == self.ino:
                    os.unlink(self.path)
            except OSError:
                pass
        # Closes the epoll fd too: a restarted in-process bridge must not leak one selector per instance.
        try:
            self.sel.close()
        except OSError:
            pass

    # ── browser side ──
    def to_browser(self, obj):
        """Queue one frame for the browser. stdout is non-blocking here: a browser that stops reading used to
        block this single-threaded select() loop forever, so a partial write stays buffered until EVENT_WRITE.
        The queue is capped at MAX_CLIENT_OUT: further frames are dropped while the browser is stalled."""
        frame = encode_frame(obj)
        self._flush_browser()
        if len(self.browser_outbuf) + len(frame) <= MAX_CLIENT_OUT:
            self.browser_outbuf += frame
        self._flush_browser()

    def _flush_browser(self):
        try:
            while self.browser_outbuf:
                n = os.write(self.fout, self.browser_outbuf)
                if n == 0:
                    break
                del self.browser_outbuf[:n]
        except BlockingIOError:
            pass
        except OSError:
            raise SystemExit(0)     # browser closed its end of the pipe: nothing left to talk to
        self._watch_browser_writes()

    def _watch_browser_writes(self):
        """Watch stdout for EVENT_WRITE only while a partial frame is pending (pipes can be polled, files not)."""
        want = bool(self.browser_outbuf)
        if want == self._watching_browser:
            return
        try:
            if want:
                self.sel.register(self.fout, selectors.EVENT_WRITE, "browser_out")
            else:
                self.sel.unregister(self.fout)
        except (KeyError, OSError, ValueError):
            return                  # not pollable (plain file/terminal): the writes above already drained it
        self._watching_browser = want

    def on_browser(self, msg):
        if not isinstance(msg, dict) or msg.get("type") != "tabs":
            return
        tabs = sanitize_tabs(msg.get("tabs"))
        line = self._line({"type": "tabs", "tabs": tabs})
        self.tabs = tabs
        if line == self.snapshot_line:
            return
        self.snapshot_line = line
        for c in list(self.clients.values()):
            self._send(c, line)

    # ── clients ──
    def _accept(self):
        try:
            s, _ = self.server.accept()
        except BlockingIOError:
            return
        if len(self.clients) >= MAX_CLIENTS:
            s.close()
            return
        s.setblocking(False)
        c = Client(s)
        self.clients[s.fileno()] = c
        self.sel.register(s, selectors.EVENT_READ, c)
        self._send(c, self.snapshot_line)

    def _drop(self, c):
        if self.clients.pop(c.sock.fileno(), None) is None:
            return
        try:
            self.sel.unregister(c.sock)
        except (KeyError, ValueError):
            pass
        c.sock.close()

    def _send(self, c, data):
        c.outbuf += data
        if len(c.outbuf) > MAX_CLIENT_OUT:
            self._drop(c)
            return
        self._flush(c)

    def _flush(self, c):
        try:
            while c.outbuf:
                n = c.sock.send(c.outbuf)
                if n == 0:
                    break
                c.outbuf = c.outbuf[n:]
        except BlockingIOError:
            pass
        except OSError:
            self._drop(c)
            return
        if c.sock.fileno() in self.clients:
            self.sel.modify(c.sock, selectors.EVENT_READ | (selectors.EVENT_WRITE if c.outbuf else 0), c)

    def _read_client(self, c):
        try:
            data = c.sock.recv(4096)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._drop(c)
            return
        c.inbuf += data
        while b"\n" in c.inbuf:
            line, c.inbuf = c.inbuf.split(b"\n", 1)
            if len(line) > MAX_LINE:
                self._drop(c)
                return
            self.on_command(c, line)
            if c.sock.fileno() not in self.clients:
                return
        if len(c.inbuf) > MAX_LINE:
            self._drop(c)

    def on_command(self, c, line):
        cmd = parse_command(line, {t["id"] for t in self.tabs})
        if cmd is None:
            return
        if cmd["type"] == "ping":
            self._send(c, self._line({"type": "pong"}))
        else:
            self.to_browser(cmd)

    # ── loop ──
    def run(self):
        os.set_blocking(self.fin, False)
        os.set_blocking(self.fout, False)
        self.sel.register(self.fin, selectors.EVENT_READ, "browser")
        while True:
            for key, ev in self.sel.select():
                if key.data == "browser":
                    try:
                        data = os.read(self.fin, 65536)
                    except BlockingIOError:
                        continue
                    if not data:
                        return 0            # browser closed the port
                    try:
                        msgs = self.decoder.feed(data)
                    except ValueError:
                        return 1
                    for m in msgs:
                        self.on_browser(m)
                elif key.data == "browser_out":
                    self._flush_browser()
                elif key.data == "accept":
                    self._accept()
                else:
                    c = key.data
                    if ev & selectors.EVENT_WRITE:
                        self._flush(c)
                    if ev & selectors.EVENT_READ and c.sock.fileno() in self.clients:
                        self._read_client(c)


def main():
    path = socket_path()
    if not path:
        print("helium-audio-bridge: XDG_RUNTIME_DIR is not set", file=sys.stderr)
        return 1

    def stop(*_):
        raise SystemExit(0)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, stop)
    bridge = Bridge(path, sys.stdin.fileno(), sys.stdout.fileno())
    try:
        bridge.listen()
        return bridge.run()
    except BrokenPipeError:
        return 0
    finally:
        for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)
        bridge.cleanup()


if __name__ == "__main__":
    sys.exit(main())
