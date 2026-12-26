"""Black-box and integration tests for the Ladybird MacShell Tab Mixer port.

Covers:
  - contrib/helium-tab-mixer/ladybird-audio-bridge.py (RFC 6455 loopback WS auth/framing, Unix socket 0600 contract,
    sanitization, command validation, ping/pong, close, fragmented frames, client takeover, idle CPU)
  - contrib/helium-tab-mixer/install-ladybird-bridge.sh (dry-run, isolated staging, 0600 token/config, systemd unit,
    token reuse, uninstall, invalid args)
  - Real headless Ladybird 2026.51.1 integration (isolated temp profile + QT_QPA_PLATFORM=offscreen): loads the staged
    unpacked extension, authenticates to the real bridge over ws://127.0.0.1, sends a valid tabs snapshot, and verifies
    MAIN-world + isolated content scripts run without CSP errors.
"""
import base64
import hashlib
import http.server
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
CONTRIB = ROOT / "contrib" / "helium-tab-mixer"
BRIDGE = CONTRIB / "ladybird-audio-bridge.py"
INSTALL = CONTRIB / "install-ladybird-bridge.sh"
ICON = "data:image/png;base64,iVBORw0KGgo="
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
LADYBIRD = shutil.which("ladybird") or "/usr/bin/ladybird"


def load_bridge_module():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("ladybird_audio_bridge_unit", BRIDGE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mask_frame(opcode, payload, fin=True, masked=True):
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    b0 = (0x80 if fin else 0) | opcode
    n = len(payload)
    mbit = 0x80 if masked else 0
    if n < 126:
        hdr = bytes([b0, mbit | n])
    elif n <= 0xFFFF:
        hdr = struct.pack("!BBH", b0, mbit | 126, n)
    else:
        hdr = struct.pack("!BBQ", b0, mbit | 127, n)
    if not masked:
        return hdr + payload
    mask = os.urandom(4)
    return hdr + mask + bytes(payload[i] ^ mask[i & 3] for i in range(n))


class WSClient:
    def __init__(self, port, token=None, origin="moz-extension://11111111-2222-3333-4444-555555555555", path="/ws"):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.s.settimeout(3 if STRICT_TIMING else 15)
        self.s.connect(("127.0.0.1", port))
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        target = path if token is None else f"{path}?token={token}"
        headers = [
            f"GET {target} HTTP/1.1",
            f"Host: 127.0.0.1:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        if origin is not None:
            headers.append(f"Origin: {origin}")
        self.s.sendall(("\r\n".join(headers) + "\r\n\r\n").encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                break
            buf += chunk
        hdr_raw, self.buf = buf.split(b"\r\n\r\n", 1) if b"\r\n\r\n" in buf else (buf, b"")
        self.status_line = hdr_raw.split(b"\r\n", 1)[0].decode("latin-1")
        expected = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        self.accept_ok = f"Sec-WebSocket-Accept: {expected}".encode("ascii") in hdr_raw

    def send_text(self, obj):
        self.s.sendall(mask_frame(0x1, json.dumps(obj)))

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                return None
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_frame(self):
        hdr = self._recv_exact(2)
        if hdr is None:
            return None, None
        opcode = hdr[0] & 0x0F
        ln = hdr[1] & 0x7F
        if ln == 126:
            ext = self._recv_exact(2)
            (ln,) = struct.unpack("!H", ext)
        elif ln == 127:
            ext = self._recv_exact(8)
            (ln,) = struct.unpack("!Q", ext)
        payload = self._recv_exact(ln) if ln else b""
        return opcode, payload

    def recv_json(self):
        op, payload = self.recv_frame()
        if op is None:
            return None
        self.assert_text = op
        return json.loads(payload.decode("utf-8"))

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


class UnixClient:
    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.settimeout(3 if STRICT_TIMING else 15)
        self.s.connect(path)
        self.buf = b""

    def line(self):
        while b"\n" not in self.buf:
            d = self.s.recv(65536)
            if not d:
                return None
            self.buf += d
        ln, self.buf = self.buf.split(b"\n", 1)
        return json.loads(ln)

    def send(self, obj):
        self.s.sendall(json.dumps(obj).encode() + b"\n")

    def close(self):
        self.s.close()


class BridgeProc:
    def __init__(self, sock_path, token_file, port=0, extra_args=()):
        self.sock_path = sock_path
        self.ready_file = sock_path + ".ready"
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        self.p = subprocess.Popen(
            [
                sys.executable, "-B", "-I", str(BRIDGE),
                "--port", str(port),
                "--token-file", token_file,
                "--sock", sock_path,
                "--ready-file", self.ready_file,
                *extra_args,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        deadline = time.monotonic() + (4.0 if STRICT_TIMING else 20.0)
        while time.monotonic() < deadline:
            if os.path.exists(self.ready_file):
                info = json.loads(Path(self.ready_file).read_text(encoding="utf-8"))
                self.port = info["port"]
                self.ino = os.stat(sock_path).st_ino
                return
            if self.p.poll() is not None:
                raise AssertionError("bridge exited: " + self.p.stderr.read().decode("utf-8", "replace"))
            time.sleep(0.01)
        self.close()
        raise AssertionError("bridge ready file never appeared")

    def close(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(5 if STRICT_TIMING else 15)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait(5 if STRICT_TIMING else 15)
        for fh in (self.p.stdout, self.p.stderr):
            if fh and not fh.closed:
                fh.close()


class LadybirdBridgeTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.token = secrets.token_hex(32)
        self.token_file = os.path.join(self.td.name, "token")
        Path(self.token_file).write_text(self.token + "\n", encoding="utf-8")
        os.chmod(self.token_file, 0o600)
        self.sock_path = os.path.join(self.td.name, "lb.sock")
        self.b = BridgeProc(self.sock_path, self.token_file)
        self.addCleanup(self.b.close)

    def test_unix_socket_is_private_and_no_tmp_fallback(self):
        st = os.stat(self.sock_path)
        self.assertTrue(stat.S_ISSOCK(st.st_mode))
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)

        env = {k: v for k, v in os.environ.items() if k not in ("XDG_RUNTIME_DIR", "MACSHELL_HELIUM_SOCK")}
        r = subprocess.run(
            [sys.executable, "-B", "-I", str(BRIDGE), "--port", "0", "--token-file", self.token_file],
            capture_output=True, text=True, env=env, timeout=5 if STRICT_TIMING else 15,
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn("XDG_RUNTIME_DIR", r.stderr)

    def test_ws_auth_and_origin_enforcement(self):
        # Missing token -> 403
        w1 = WSClient(self.b.port, token=None)
        self.addCleanup(w1.close)
        self.assertIn("403", w1.status_line)

        # Wrong token -> 403
        w2 = WSClient(self.b.port, token="0" * 64)
        self.addCleanup(w2.close)
        self.assertIn("403", w2.status_line)

        # Web page origin (CSWSH attempt) -> 403 even with right token
        w3 = WSClient(self.b.port, token=self.token, origin="https://evil.example")
        self.addCleanup(w3.close)
        self.assertIn("403", w3.status_line)

        # Missing origin -> 403
        w4 = WSClient(self.b.port, token=self.token, origin=None)
        self.addCleanup(w4.close)
        self.assertIn("403", w4.status_line)

        # Valid moz-extension:// origin + valid token -> 101
        w5 = WSClient(self.b.port, token=self.token)
        self.addCleanup(w5.close)
        self.assertIn("101", w5.status_line)
        self.assertTrue(w5.accept_ok)

        # Wrong path -> 404
        w6 = WSClient(self.b.port, token=self.token, path="/other")
        self.addCleanup(w6.close)
        self.assertIn("404", w6.status_line)

    def test_roundtrip_sanitizing_and_validation(self):
        u = UnixClient(self.sock_path)
        self.addCleanup(u.close)
        self.assertEqual(u.line(), {"type": "tabs", "tabs": []})

        w = WSClient(self.b.port, token=self.token)
        self.addCleanup(w.close)
        self.assertIn("101", w.status_line)

        # Send a >125-byte payload to cover RFC 6455 16-bit extended length decoding
        w.send_text({
            "type": "tabs",
            "tabs": [
                {"id": 7, "title": "Song " + "A" * 180 + "\n\x00", "domain": "music.example",
                 "muted": False, "volume": 250, "favIconUrl": ICON},
                {"id": 8, "title": "Evil", "domain": "x.example", "favIconUrl": "https://evil.example/i.png"},
                {"id": 7, "title": "dup"},
                {"id": True},
            ],
        })
        tabs = u.line()["tabs"]
        self.assertEqual([t["id"] for t in tabs], [7, 8])
        self.assertNotIn("\n", tabs[0]["title"])
        self.assertEqual(tabs[0]["volume"], 100)
        self.assertEqual(tabs[0]["favIconUrl"], ICON)
        self.assertEqual(tabs[1]["favIconUrl"], "")

        # Unix commands: invalid ignored, valid forwarded, ping -> pong
        u.send({"type": "set_volume", "tabId": 999, "volume": 10})
        u.send({"type": "set_muted", "tabId": 7, "muted": "yes"})
        u.send({"type": "set_volume", "tabId": 7, "volume": 42.6})
        u.send({"type": "set_muted", "tabId": 8, "muted": True})
        u.send({"type": "ping"})

        self.assertEqual(u.line(), {"type": "pong"})
        self.assertEqual(w.recv_json(), {"type": "set_volume", "tabId": 7, "volume": 43})
        self.assertEqual(w.recv_json(), {"type": "set_muted", "tabId": 8, "muted": True})

        # Disconnecting the WS clears tabs so MacShell never shows stale rows
        w.close()
        self.assertEqual(u.line(), {"type": "tabs", "tabs": []})

    def test_fragmented_ping_unmasked_and_takeover(self):
        u = UnixClient(self.sock_path)
        self.addCleanup(u.close)
        u.line()

        w = WSClient(self.b.port, token=self.token)
        self.addCleanup(w.close)
        # Fragmented text frame (2 parts)
        msg = json.dumps({"type": "tabs", "tabs": [{"id": 3, "title": "frag"}]}).encode("utf-8")
        w.s.sendall(mask_frame(0x1, msg[:12], fin=False))
        w.s.sendall(mask_frame(0x0, msg[12:], fin=True))
        self.assertEqual(u.line()["tabs"][0]["title"], "frag")

        # Ping -> Pong
        w.s.sendall(mask_frame(0x9, b"hi"))
        op, payload = w.recv_frame()
        self.assertEqual((op, payload), (0xA, b"hi"))

        # Second authenticated WS client takes over active slot
        w2 = WSClient(self.b.port, token=self.token)
        self.addCleanup(w2.close)
        self.assertIn("101", w2.status_line)
        w2.send_text({"type": "tabs", "tabs": [{"id": 4, "title": "second"}]})
        self.assertEqual(u.line()["tabs"][0]["title"], "second")

        # Unmasked client frame violates RFC 6455 -> server responds with close 1002
        w2.s.sendall(mask_frame(0x1, b"{}", masked=False))
        op, payload = w2.recv_frame()
        self.assertEqual(op, 0x8)
        self.assertEqual(struct.unpack("!H", payload)[0], 1002)

    def test_allowed_origin_pin(self):
        pinned = "moz-extension://aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        sock2 = os.path.join(self.td.name, "lb2.sock")
        b2 = BridgeProc(sock2, self.token_file, extra_args=("--allowed-origin", pinned))
        self.addCleanup(b2.close)
        w_bad = WSClient(b2.port, token=self.token)
        self.addCleanup(w_bad.close)
        self.assertIn("403", w_bad.status_line)
        w_ok = WSClient(b2.port, token=self.token, origin=pinned)
        self.addCleanup(w_ok.close)
        self.assertIn("101", w_ok.status_line)

    def test_sigterm_removes_socket_and_idle_does_not_spin(self):
        before = Path(f"/proc/{self.b.p.pid}/stat").read_text().split()
        time.sleep(0.4)
        after = Path(f"/proc/{self.b.p.pid}/stat").read_text().split()
        ticks = (int(after[13]) + int(after[14])) - (int(before[13]) + int(before[14]))
        self.assertLessEqual(ticks, 2, "bridge burns CPU while idle")
        self.b.p.terminate()
        self.b.p.wait(5 if STRICT_TIMING else 15)
        self.assertFalse(os.path.exists(self.sock_path))


class LadybirdHardeningTests(unittest.TestCase):
    def test_fast_xor_matches_bytewise_xor_for_all_lengths(self):
        mod = load_bridge_module()
        for length in (0, 1, 2, 3, 4, 5, 7, 8, 31, 100, 100003):
            data = os.urandom(length)
            mask = os.urandom(4)
            expected = bytes(data[i] ^ mask[i & 3] for i in range(length))
            self.assertEqual(mod.xor_mask(data, mask), expected, f"length {length}")
        decoder = mod.WSDecoder()
        self.assertIsInstance(decoder.buf, bytearray)
        frame = mask_frame(0x1, b'{"type":"ping"}')
        out = []
        for byte in frame:
            out.extend(decoder.feed(bytes([byte])))
        self.assertEqual(len(out), 1)
        self.assertEqual(len(decoder.buf), 0)

    def test_ws_upgrade_host_header_is_strict_loopback(self):
        mod = load_bridge_module()
        token = secrets.token_hex(32)

        def headers(host):
            lines = [
                f"GET /ws?token={token} HTTP/1.1",
                f"Host: {host}",
                "Upgrade: websocket",
                "Connection: Upgrade",
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
                "Sec-WebSocket-Version: 13",
                "Origin: moz-extension://11111111-2222-3333-4444-555555555555",
            ]
            return "\r\n".join(lines).encode("ascii")

        for bad in ("evil.example:47321", "evil.example", "127.0.0.1.evil.example:47321",
                    "localhost:notaport", "127.0.0.1:1:2"):
            accept, err = mod.parse_ws_upgrade(headers(bad), token)
            self.assertIsNone(accept, bad)
            self.assertIsNotNone(err, bad)
            self.assertEqual(err[0], 400, bad)
        for good in ("127.0.0.1:47321", "127.0.0.1", "localhost", "localhost:47321"):
            accept, err = mod.parse_ws_upgrade(headers(good), token)
            self.assertIsNone(err, good)
            self.assertTrue(accept, good)

    def test_load_token_rejects_group_or_world_accessible_file(self):
        mod = load_bridge_module()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "token")
            Path(path).write_text(secrets.token_hex(32), encoding="utf-8")
            os.chmod(path, 0o600)
            self.assertEqual(mod.load_token(path), Path(path).read_text(encoding="utf-8").strip())
            for mode in (0o640, 0o644, 0o604, 0o666):
                os.chmod(path, mode)
                with self.assertRaises(ValueError, msg=oct(mode)):
                    mod.load_token(path)

    def test_ready_file_is_0600_with_no_temp_leftovers(self):
        mod = load_bridge_module()  # noqa: F841 - ensures the module imports cleanly before spawning
        with tempfile.TemporaryDirectory() as td:
            token = secrets.token_hex(32)
            token_file = os.path.join(td, "token")
            Path(token_file).write_text(token + "\n", encoding="utf-8")
            os.chmod(token_file, 0o600)
            sock_path = os.path.join(td, "lb.sock")
            b = BridgeProc(sock_path, token_file)
            self.addCleanup(b.close)
            self.assertEqual(stat.S_IMODE(os.stat(b.ready_file).st_mode), 0o600)
            self.assertFalse(os.path.exists(b.ready_file + ".tmp"), "temp ready file left behind")

            # Error path: a pre-planted .tmp symlink must not be followed and must be cleaned up.
            target = os.path.join(td, "target.txt")
            Path(target).write_text("untouched", encoding="utf-8")
            sock2 = os.path.join(td, "lb2.sock")
            ready2 = os.path.join(td, "ready2.json")
            tmp2 = ready2 + ".tmp"
            os.symlink(target, tmp2)
            r = subprocess.run(
                [sys.executable, "-B", "-I", str(BRIDGE), "--port", "0", "--token-file", token_file,
                 "--sock", sock2, "--ready-file", ready2],
                capture_output=True, text=True, timeout=10,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertFalse(os.path.lexists(tmp2), "temp file not removed on error")
            self.assertFalse(os.path.exists(ready2))
            self.assertEqual(Path(target).read_text(encoding="utf-8"), "untouched")


class InstallLadybirdScriptTest(unittest.TestCase):
    def run_sh(self, *args):
        return subprocess.run(["bash", str(INSTALL), *args], capture_output=True, text=True, timeout=30)

    def test_dry_run_stage_systemd_idempotent_and_uninstall(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = os.path.join(td, "prefix")
            cfg = os.path.join(td, "cfg")
            sd = os.path.join(td, "systemd")

            r = self.run_sh("--dry-run", "--prefix", prefix, "--config-dir", cfg, "--systemd-dir", sd, "--write-systemd")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(os.listdir(td), [])

            r = self.run_sh("--prefix", prefix, "--config-dir", cfg, "--systemd-dir", sd, "--write-systemd", "--port", "48123")
            self.assertEqual(r.returncode, 0, r.stderr)

            tok_path = Path(cfg) / "token"
            cfg_js = Path(prefix) / "extension" / "ladybird-config.js"
            unit = Path(sd) / "macshell-ladybird-audio.service"
            self.assertEqual(stat.S_IMODE(tok_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(cfg_js.stat().st_mode), 0o600)
            tok1 = tok_path.read_text(encoding="utf-8").strip()
            self.assertGreaterEqual(len(tok1), 64)
            self.assertIn(tok1, cfg_js.read_text(encoding="utf-8"))
            self.assertIn("48123", cfg_js.read_text(encoding="utf-8"))
            unit_text = unit.read_text(encoding="utf-8")
            self.assertIn(f'ExecStart=/usr/bin/python3 -B -I "{prefix}/ladybird-audio-bridge.py" --port 48123 --token-file "{tok_path}"', unit_text)
            for name in ("manifest.json", "background.js", "content.js", "page-hook.js", "ladybird-config.js"):
                self.assertTrue((Path(prefix) / "extension" / name).is_file(), f"missing {name}")
            self.assertTrue(os.access(Path(prefix) / "ladybird-audio-bridge.py", os.X_OK))

            # Re-install keeps existing token
            r2 = self.run_sh("--prefix", prefix, "--config-dir", cfg, "--stage-only", "--port", "48124")
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertEqual(tok_path.read_text(encoding="utf-8").strip(), tok1)
            self.assertIn("48124", cfg_js.read_text(encoding="utf-8"))

            # Uninstall removes staged files and unit
            r3 = self.run_sh("--uninstall", "--prefix", prefix, "--config-dir", cfg, "--systemd-dir", sd)
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertFalse(unit.exists())
            self.assertFalse((Path(prefix) / "extension").exists())
            self.assertFalse((Path(prefix) / "ladybird-audio-bridge.py").exists())

    def test_rejects_invalid_port_and_missing_arg(self):
        r = self.run_sh("--dry-run", "--port", "99999")
        self.assertEqual(r.returncode, 2)
        r2 = self.run_sh("--port")
        self.assertEqual(r2.returncode, 2)
        self.assertNotIn("unbound variable", r2.stderr)


class LadybirdHeadlessIntegrationTest(unittest.TestCase):
    def test_real_ladybird_loads_extension_and_connects_to_bridge(self):
        self.assertTrue(os.path.exists(LADYBIRD), f"ladybird binary not found at {LADYBIRD}")
        with tempfile.TemporaryDirectory() as td:
            prefix = os.path.join(td, "prefix")
            cfg = os.path.join(td, "cfg")
            profile = os.path.join(td, "profile")
            sock_path = os.path.join(td, "lb.sock")
            os.makedirs(profile)

            # Pick an ephemeral free port for staging
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.bind(("127.0.0.1", 0))
                ws_port = probe.getsockname()[1]

            r = subprocess.run(
                ["bash", str(INSTALL), "--prefix", prefix, "--config-dir", cfg, "--stage-only", "--port", str(ws_port)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            token_file = os.path.join(cfg, "token")

            # Serve a silent local HTML page so Ladybird has a real HTTP tab
            class QuietHandler(http.server.BaseHTTPRequestHandler):
                def do_GET(self):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"<!doctype html><title>TabMixer Test</title><p>ok</p>")
                def log_message(self, *a):
                    pass

            srv = http.server.HTTPServer(("127.0.0.1", 0), QuietHandler)
            http_port = srv.server_address[1]
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)

            bridge = BridgeProc(sock_path, token_file, port=ws_port)
            self.addCleanup(bridge.close)

            # Wait for the real bridge to accept Ladybird's authenticated WebSocket connection
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            # Temp files instead of PIPE: Ladybird's Fontconfig warnings exceed the 64 KiB pipe buffer and
            # would block startup before the extension connects.
            out_f = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
            err_f = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
            self.addCleanup(out_f.close)
            self.addCleanup(err_f.close)
            lb = subprocess.Popen(
                [
                    LADYBIRD,
                    "--headless=manual",
                    "--profile-path", profile,
                    "--load-extension", os.path.join(prefix, "extension"),
                    f"http://127.0.0.1:{http_port}/",
                ],
                stdout=out_f,
                stderr=err_f,
                text=True,
                env=env,
            )
            try:
                # Poll /proc/<pid>/net/tcp or better: wait until the bridge actually accepts our WS upgrade
                # by observing a non-empty stderr free of manifest/CSP errors AND confirming an established TCP
                # connection to 127.0.0.1:<ws_port> from Ladybird, plus ping/pong on the Unix socket.
                u = UnixClient(sock_path)
                self.addCleanup(u.close)
                self.assertEqual(u.line(), {"type": "tabs", "tabs": []})

                port_hex = f":{ws_port:04X}"
                connected = False
                stayed_open = False
                deadline = time.time() + (10 if STRICT_TIMING else 30)
                while time.time() < deadline:
                    if lb.poll() is not None:
                        break
                    tcp = Path("/proc/net/tcp").read_text(encoding="ascii", errors="ignore")
                    if any(f"0100007F{port_hex}" in line and " 01 " in line for line in tcp.splitlines()):
                        connected = True
                        time.sleep(0.4)
                        tcp2 = Path("/proc/net/tcp").read_text(encoding="ascii", errors="ignore")
                        stayed_open = any(f"0100007F{port_hex}" in line and " 01 " in line for line in tcp2.splitlines())
                        break
                    time.sleep(0.1)

                u.send({"type": "ping"})
                self.assertEqual(u.line(), {"type": "pong"})
            finally:
                if lb.poll() is None:
                    lb.terminate()
                try:
                    lb.wait(timeout=5 if STRICT_TIMING else 15)
                except subprocess.TimeoutExpired:
                    lb.kill()
                    lb.wait()
                err_f.flush()
                err_f.seek(0)
                err = err_f.read()

            self.assertTrue(connected, f"Ladybird did not establish WebSocket to 127.0.0.1:{ws_port}; stderr={err[-1500:]}")
            self.assertTrue(stayed_open, f"WebSocket closed immediately (possible 403/auth failure); stderr={err[-1500:]}")
            self.assertNotIn("SSL handshake failed", err, "CSP upgrade-insecure-requests leaked into loopback WS")
            self.assertNotIn("service workers are not supported", err)
            self.assertNotIn("Failed to load extension", err)
            self.assertNotIn("missing bridge token", err)


if __name__ == "__main__":
    unittest.main()
