#!/usr/bin/python3 -I
"""Loopback WebSocket bridge for the MacShell Tab Mixer extension (Ladybird 2026.51.1+).

Ladybird 2026.51.1 does not implement WebExtension Native Messaging (runtime.connectNative always fails because the
browser starts no external program for an extension). This daemon provides the same Unix-socket NDJSON contract as
helium-audio-bridge.py ($XDG_RUNTIME_DIR/macshell-helium-audio.sock, mode 0600) while talking to the Ladybird
extension over an authenticated loopback WebSocket:

  ws://127.0.0.1:<port>/ws?token=<hex>

Security model:
  - Binds strictly to 127.0.0.1 (IPv4 loopback).
  - Requires a shared secret token (?token=...) loaded from a mode-0600 file and compared with hmac.compare_digest.
  - Requires Origin: moz-extension://... on the WebSocket handshake (blocks cross-site WebSocket hijacking from pages).
  - Optional --allowed-origin pins one exact moz-extension://<uuid> origin.
  - Reuses helium-audio-bridge.py's Bridge, sanitize_tabs, parse_command, socket_path and inode-safe cleanup.
"""

import argparse
import base64
import binascii
import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import stat
import struct
import sys
from urllib.parse import parse_qs, urlsplit

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
DEFAULT_PORT = 47321
MAX_HTTP_HEADER = 16 * 1024
MAX_WS_FRAME = 1024 * 1024      # matches helium-audio-bridge.MAX_FRAME
MAX_WS_OUT = 1024 * 1024
ALLOWED_ORIGIN_PREFIX = "moz-extension://"
HEX_TOKEN_MIN_LEN = 32


def _load_core():
    prev = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        path = Path(__file__).resolve().parent / "helium-audio-bridge.py"
        spec = importlib.util.spec_from_file_location("macshell_helium_audio_bridge", path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load {path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = prev


core = _load_core()


def ws_accept_value(key):
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")


def encode_ws_frame(opcode, payload=b""):
    """Encode an unmasked server-to-client RFC 6455 frame."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    n = len(payload)
    first = 0x80 | (opcode & 0x0F)
    if n < 126:
        hdr = bytes([first, n])
    elif n <= 0xFFFF:
        hdr = struct.pack("!BBH", first, 126, n)
    else:
        hdr = struct.pack("!BBQ", first, 127, n)
    return hdr + payload


def xor_mask(data, mask):
    """Apply the repeating 4-byte RFC 6455 mask to `data`; block XOR via big ints is far faster than a per-byte loop."""
    length = len(data)
    if length == 0:
        return b""
    m = bytes(mask)
    key = (m * ((length + 3) // 4))[:length]
    return (int.from_bytes(data, "big") ^ int.from_bytes(key, "big")).to_bytes(length, "big")


class WSDecoder:
    """Incremental RFC 6455 client-to-server frame decoder.

    Yields (opcode, payload) tuples for complete control and data frames (with fragmented data messages reassembled).
    Raises ValueError on protocol violations (unmasked client frame, reserved bits, oversized frame/message).
    """

    def __init__(self, limit=MAX_WS_FRAME):
        self.buf = bytearray()
        self.limit = limit
        self.frag_opcode = None
        self.frag_buf = bytearray()

    def feed(self, data):
        self.buf += data
        out = []
        while len(self.buf) >= 2:
            b0, b1 = self.buf[0], self.buf[1]
            if b0 & 0x70:
                raise ValueError("unexpected RSV bits")
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked = bool(b1 & 0x80)
            if not masked:
                raise ValueError("client frame must be masked")
            length = b1 & 0x7F
            pos = 2
            if length == 126:
                if len(self.buf) < pos + 2:
                    break
                (length,) = struct.unpack("!H", self.buf[pos:pos + 2])
                pos += 2
            elif length == 127:
                if len(self.buf) < pos + 8:
                    break
                (length,) = struct.unpack("!Q", self.buf[pos:pos + 8])
                pos += 8
            if length > self.limit:
                raise ValueError(f"frame too large: {length}")
            if len(self.buf) < pos + 4 + length:
                break
            mask = bytes(self.buf[pos:pos + 4])
            raw = self.buf[pos + 4:pos + 4 + length]
            del self.buf[:pos + 4 + length]
            payload = xor_mask(raw, mask)

            if opcode >= 0x8:
                # Control frame (ping/pong/close): must not be fragmented and <= 125 bytes.
                if not fin or length > 125:
                    raise ValueError("invalid control frame")
                out.append((opcode, payload))
            elif opcode == 0x0:
                if self.frag_opcode is None:
                    raise ValueError("unexpected continuation frame")
                if len(self.frag_buf) + len(payload) > self.limit:
                    raise ValueError("fragmented message too large")
                self.frag_buf.extend(payload)
                if fin:
                    out.append((self.frag_opcode, bytes(self.frag_buf)))
                    self.frag_opcode = None
                    self.frag_buf.clear()
            elif opcode in (0x1, 0x2):
                if self.frag_opcode is not None:
                    raise ValueError("interleaved data frame")
                if fin:
                    out.append((opcode, payload))
                else:
                    self.frag_opcode = opcode
                    self.frag_buf = bytearray(payload)
            else:
                raise ValueError(f"unsupported opcode: {opcode}")
        return out


def parse_ws_upgrade(raw_headers, expected_token, allowed_origin=None):
    """Validate an HTTP WebSocket upgrade request.

    Returns (accept_key, None) on success, or (None, (status_code, reason)) on rejection.
    """
    try:
        text = raw_headers.decode("latin-1")
    except UnicodeDecodeError:
        return None, (400, "Bad Request")
    lines = text.split("\r\n")
    if not lines:
        return None, (400, "Bad Request")
    parts = lines[0].split(" ")
    if len(parts) != 3 or parts[0] != "GET" or parts[2] not in ("HTTP/1.1", "HTTP/1.0"):
        return None, (400, "Bad Request")
    url = urlsplit(parts[1])
    if url.path != "/ws":
        return None, (404, "Not Found")

    headers = {}
    for line in lines[1:]:
        if not line:
            continue
        if ":" not in line:
            return None, (400, "Bad Request")
        k, v = line.split(":", 1)
        headers[k.strip().lower()] = v.strip()

    host = headers.get("host", "")
    host_name, sep, host_port = host.partition(":")
    if not host_name or host_name.lower() not in ("127.0.0.1", "localhost"):
        return None, (400, "Bad Request")
    if sep and (not host_port.isdigit() or not (0 <= int(host_port) <= 65535)):
        return None, (400, "Bad Request")

    if headers.get("upgrade", "").lower() != "websocket":
        return None, (400, "Bad Request")
    conn_tokens = {t.strip().lower() for t in headers.get("connection", "").split(",")}
    if "upgrade" not in conn_tokens:
        return None, (400, "Bad Request")
    ws_key = headers.get("sec-websocket-key", "")
    if not ws_key or headers.get("sec-websocket-version") != "13":
        return None, (400, "Bad Request")
    try:
        key_bytes = base64.b64decode(ws_key.encode("ascii"), validate=True)
    except (UnicodeEncodeError, ValueError, binascii.Error):
        return None, (400, "Bad Request")
    if len(key_bytes) != 16:
        return None, (400, "Bad Request")

    origin = headers.get("origin", "")
    if not origin.startswith(ALLOWED_ORIGIN_PREFIX):
        return None, (403, "Forbidden")
    if allowed_origin and origin != allowed_origin:
        return None, (403, "Forbidden")

    tokens = parse_qs(url.query).get("token", [])
    supplied = tokens[0] if len(tokens) == 1 else ""
    if not expected_token or not supplied or not hmac.compare_digest(
            supplied.encode("utf-8"), expected_token.encode("utf-8")):
        return None, (403, "Forbidden")

    return ws_accept_value(ws_key), None


def _http_error(code, reason):
    body = reason.encode("ascii")
    return (
        f"HTTP/1.1 {code} {reason}\r\n"
        f"Content-Type: text/plain\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: close\r\n\r\n"
    ).encode("ascii") + body


class WSConn:
    def __init__(self, sock):
        self.sock = sock
        self.upgraded = False
        self.inbuf = b""
        self.outbuf = b""
        self.decoder = WSDecoder()
        self.closing = False


class LadybirdBridge(core.Bridge):
    def __init__(self, sock_path, ws_host, ws_port, token, allowed_origin=None):
        super().__init__(sock_path, -1, -1)
        self.ws_host = ws_host
        self.ws_port = ws_port
        self.token = token
        self.allowed_origin = allowed_origin
        self.ws_server = None
        self.ws_conns = {}
        self.active_ws = None

    def listen_ws(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.ws_host, self.ws_port))
        srv.listen(8)
        srv.setblocking(False)
        self.ws_server = srv
        self.ws_port = srv.getsockname()[1]
        self.sel.register(srv, selectors.EVENT_READ, "ws_accept")

    def cleanup(self):
        for w in list(self.ws_conns.values()):
            self._drop_ws(w)
        if self.ws_server is not None:
            try:
                self.sel.unregister(self.ws_server)
            except (KeyError, ValueError):
                pass
            self.ws_server.close()
            self.ws_server = None
        super().cleanup()

    def to_browser(self, obj):
        if self.active_ws is None:
            return
        data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self._send_ws(self.active_ws, encode_ws_frame(0x1, data))

    def _accept_ws(self):
        try:
            s, _ = self.ws_server.accept()
        except BlockingIOError:
            return
        if len(self.ws_conns) >= core.MAX_CLIENTS:
            s.close()
            return
        s.setblocking(False)
        w = WSConn(s)
        self.ws_conns[s.fileno()] = w
        self.sel.register(s, selectors.EVENT_READ, w)

    def _drop_ws(self, w):
        if self.ws_conns.pop(w.sock.fileno(), None) is None:
            return
        try:
            self.sel.unregister(w.sock)
        except (KeyError, ValueError):
            pass
        try:
            w.sock.close()
        except OSError:
            pass
        if self.active_ws is w:
            self.active_ws = None
            # Browser disconnected: clear tab list so MacShell does not show stale tabs.
            self.on_browser({"type": "tabs", "tabs": []})

    def _send_ws(self, w, data, close_after=False):
        if close_after:
            w.closing = True
        w.outbuf += data
        if len(w.outbuf) > MAX_WS_OUT:
            self._drop_ws(w)
            return
        self._flush_ws(w)

    def _flush_ws(self, w):
        try:
            while w.outbuf:
                n = w.sock.send(w.outbuf)
                if n == 0:
                    self._drop_ws(w)
                    return
                w.outbuf = w.outbuf[n:]
        except BlockingIOError:
            pass
        except OSError:
            self._drop_ws(w)
            return
        if w.closing and not w.outbuf:
            self._drop_ws(w)
            return
        if w.sock.fileno() in self.ws_conns:
            self.sel.modify(w.sock, selectors.EVENT_READ | (selectors.EVENT_WRITE if w.outbuf else 0), w)

    def _read_ws(self, w):
        try:
            data = w.sock.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._drop_ws(w)
            return
        if not w.upgraded:
            w.inbuf += data
            sep = w.inbuf.find(b"\r\n\r\n")
            if sep < 0:
                if len(w.inbuf) > MAX_HTTP_HEADER:
                    self._send_ws(w, _http_error(431, "Request Header Fields Too Large"), close_after=True)
                return
            raw_hdr = w.inbuf[:sep]
            rest = w.inbuf[sep + 4:]
            w.inbuf = b""
            accept, err = parse_ws_upgrade(raw_hdr, self.token, self.allowed_origin)
            if err is not None:
                self._send_ws(w, _http_error(*err), close_after=True)
                return
            resp = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode("ascii")
            w.upgraded = True
            if self.active_ws is not None and self.active_ws is not w:
                prev = self.active_ws
                self.active_ws = None
                self._drop_ws(prev)
            self.active_ws = w
            self._send_ws(w, resp)
            if not rest:
                return
            data = rest
            if w.sock.fileno() not in self.ws_conns:
                return

        try:
            frames = w.decoder.feed(data)
        except ValueError:
            self._send_ws(w, encode_ws_frame(0x8, struct.pack("!H", 1002)), close_after=True)
            return
        for opcode, payload in frames:
            if opcode == 0x8:
                self._send_ws(w, encode_ws_frame(0x8, payload[:2] if len(payload) >= 2 else b""), close_after=True)
                return
            if opcode == 0x9:
                self._send_ws(w, encode_ws_frame(0xA, payload))
            elif opcode == 0x1:
                try:
                    msg = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    continue
                self.on_browser(msg)

    def run(self):
        while True:
            for key, ev in self.sel.select():
                tag = key.data
                if tag == "accept":
                    self._accept()
                elif tag == "ws_accept":
                    self._accept_ws()
                elif isinstance(tag, WSConn):
                    if ev & selectors.EVENT_WRITE:
                        self._flush_ws(tag)
                    if ev & selectors.EVENT_READ and tag.sock.fileno() in self.ws_conns:
                        self._read_ws(tag)
                else:
                    if ev & selectors.EVENT_WRITE:
                        self._flush(tag)
                    if ev & selectors.EVENT_READ and tag.sock.fileno() in self.clients:
                        self._read_client(tag)


def load_token(token_file):
    try:
        fd = os.open(token_file, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise ValueError(f"cannot read token file {token_file}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"token file {token_file} must be a regular file")
        if stat.S_IMODE(st.st_mode) & 0o077 != 0:
            raise ValueError(f"token file {token_file} must not be group/world accessible")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            token = fh.read().strip()
    finally:
        if fd != -1:
            os.close(fd)
    if len(token) < HEX_TOKEN_MIN_LEN:
        raise ValueError(f"token must be at least {HEX_TOKEN_MIN_LEN} characters")
    return token


def main(argv=None):
    ap = argparse.ArgumentParser(description="Loopback WebSocket bridge for MacShell Tab Mixer (Ladybird).")
    ap.add_argument("--port", type=int, default=int(os.environ.get("MACSHELL_LADYBIRD_WS_PORT") or DEFAULT_PORT),
                    help=f"127.0.0.1 WebSocket port (default {DEFAULT_PORT})")
    ap.add_argument("--token-file", default=os.environ.get("MACSHELL_LADYBIRD_TOKEN_FILE") or "",
                    help="Path to mode-0600 file containing the shared secret token")
    ap.add_argument("--sock", default="",
                    help="Override Unix socket path (default $XDG_RUNTIME_DIR/macshell-helium-audio.sock)")
    ap.add_argument("--allowed-origin", default=os.environ.get("MACSHELL_LADYBIRD_ALLOWED_ORIGIN") or "",
                    help="Optional exact moz-extension://<uuid> origin to allow")
    ap.add_argument("--ready-file", default="",
                    help="Optional path to write JSON {port, sock} once listening")
    args = ap.parse_args(argv)

    if not (0 <= args.port <= 65535):
        print(f"ladybird-audio-bridge: invalid port {args.port}", file=sys.stderr)
        return 2
    if not args.token_file:
        print("ladybird-audio-bridge: --token-file is required", file=sys.stderr)
        return 2
    try:
        token = load_token(args.token_file)
    except ValueError as exc:
        print(f"ladybird-audio-bridge: {exc}", file=sys.stderr)
        return 2

    sock_path = args.sock or core.socket_path()
    if not sock_path:
        print("ladybird-audio-bridge: XDG_RUNTIME_DIR is not set", file=sys.stderr)
        return 1

    allowed_origin = args.allowed_origin or None
    if allowed_origin and not allowed_origin.startswith(ALLOWED_ORIGIN_PREFIX):
        print(f"ladybird-audio-bridge: --allowed-origin must start with {ALLOWED_ORIGIN_PREFIX}", file=sys.stderr)
        return 2

    def stop(*_):
        raise SystemExit(0)
    for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(s, stop)

    bridge = LadybirdBridge(sock_path, "127.0.0.1", args.port, token, allowed_origin=allowed_origin)
    try:
        bridge.listen()
        bridge.listen_ws()
        if args.ready_file:
            tmp = args.ready_file + ".tmp"
            fd = -1
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fd = -1
                    os.fchmod(fh.fileno(), 0o600)
                    json.dump({"port": bridge.ws_port, "sock": bridge.path}, fh)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, args.ready_file)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            finally:
                if fd != -1:
                    os.close(fd)
        return bridge.run()
    except BrokenPipeError:
        return 0
    finally:
        for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(s, signal.SIG_IGN)
        bridge.cleanup()


if __name__ == "__main__":
    sys.exit(main())
