"""Black-box tests for contrib/helium-tab-mixer/helium-audio-bridge.py: the real script runs as the browser would start
it (native-messaging frames on stdin/stdout) and MacShell's side is a Unix-socket client."""
import importlib.util
import json
import os
import select
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING
from unittest import mock

BRIDGE = Path(__file__).resolve().parents[1] / "contrib" / "helium-tab-mixer" / "helium-audio-bridge.py"
ICON = "data:image/png;base64,iVBORw0KGgo="


def load_bridge():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("helium_audio_bridge_unit", BRIDGE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def frame(obj):
    data = json.dumps(obj).encode()
    return struct.pack("<I", len(data)) + data


class BridgeProc:
    def __init__(self, sock_path, replaces=None):
        """Starts the bridge and waits until it serves sock_path (a socket file with an inode other than `replaces`)."""
        self.path = sock_path
        env = dict(os.environ, MACSHELL_HELIUM_SOCK=sock_path)
        self.p = subprocess.Popen([sys.executable, "-I", str(BRIDGE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env)
        deadline = time.monotonic() + (5 if STRICT_TIMING else 30)
        while time.monotonic() < deadline:
            try:
                if os.stat(sock_path).st_ino != replaces:
                    self.ino = os.stat(sock_path).st_ino
                    with socket.socket(socket.AF_UNIX) as s:
                        s.connect(sock_path)
                    return
            except OSError:
                pass                        # not there yet, or a stale socket nobody listens on
            if self.p.poll() is not None:
                raise AssertionError("bridge exited: " + self.p.stderr.read().decode())
            time.sleep(0.01)
        self.close()
        raise AssertionError("socket never appeared")

    def send(self, obj):
        self.p.stdin.write(frame(obj))
        self.p.stdin.flush()

    def read_frame(self, timeout=None):
        if timeout is None:
            timeout = 2 if STRICT_TIMING else 30
        fd = self.p.stdout.fileno()
        r, _, _ = select.select([fd], [], [], timeout)
        if not r:
            return None
        hdr = os.read(fd, 4)
        if len(hdr) < 4:
            return None
        (n,) = struct.unpack("<I", hdr)
        data = b""
        while len(data) < n:
            data += os.read(fd, n - len(data))
        return json.loads(data)

    def close(self):
        if self.p.stdout.closed:
            return
        if self.p.poll() is None:
            self.p.stdin.close()
            self.p.wait(5 if STRICT_TIMING else 30)
        if not self.p.stdin.closed:
            self.p.stdin.close()
        self.p.stdout.close()
        self.p.stderr.close()


class Client:
    opened = []

    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        Client.opened.append(self.s)
        self.s.connect(path)
        self.s.settimeout(2 if STRICT_TIMING else 30)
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


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "h.sock")
        self.b = BridgeProc(self.path)
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.b.close)
        self.addCleanup(lambda: [s.close() for s in Client.opened] and Client.opened.clear())

    def tabs(self, *tabs):
        self.b.send({"type": "tabs", "tabs": list(tabs)})

    def test_socket_is_private(self):
        st = os.stat(self.path)
        self.assertTrue(stat.S_ISSOCK(st.st_mode))
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)

    def test_new_client_gets_snapshot_and_broadcasts(self):
        c1 = Client(self.path)
        self.assertEqual(c1.line(), {"type": "tabs", "tabs": []})
        self.tabs({"id": 7, "title": "Song", "domain": "music.example", "muted": False, "volume": 80, "favIconUrl": ICON})
        want = [{"id": 7, "title": "Song", "domain": "music.example", "muted": False, "volume": 80, "favIconUrl": ICON}]
        self.assertEqual(c1.line()["tabs"], want)
        c2 = Client(self.path)            # late joiner (Quickshell reconnect) gets the current state at once
        self.assertEqual(c2.line()["tabs"], want)
        self.tabs({"id": 7, "title": "Song 2", "volume": 80})
        self.assertEqual(c1.line()["tabs"][0]["title"], "Song 2")
        self.assertEqual(c2.line()["tabs"][0]["title"], "Song 2")
        c1.close(); c2.close()

    def test_unchanged_snapshot_is_not_rebroadcast(self):
        c = Client(self.path)
        c.line()
        t = {"id": 1, "title": "A"}
        self.tabs(t); self.tabs(t); self.tabs({"id": 1, "title": "B"})
        self.assertEqual(c.line()["tabs"][0]["title"], "A")
        self.assertEqual(c.line()["tabs"][0]["title"], "B")

    def test_sanitizing(self):
        c = Client(self.path)
        c.line()
        self.tabs({"id": 1, "title": "x" * 1000 + "\n\x00", "volume": 250, "muted": "yes", "favIconUrl": "https://evil.example/i.png"},
                  {"id": 1, "title": "dup"}, {"id": "2"}, {"id": True}, {"id": 3, "volume": -4, "favIconUrl": "data:image/svg+xml;base64,AAAA"},
                  {"id": 4, "volume": "loud", "extra": 1})
        tabs = c.line()["tabs"]
        self.assertEqual([t["id"] for t in tabs], [1, 3, 4])
        self.assertEqual(len(tabs[0]["title"]), 300)
        self.assertNotIn("\n", tabs[0]["title"])
        self.assertEqual((tabs[0]["volume"], tabs[0]["muted"], tabs[0]["favIconUrl"]), (100, False, ""))
        self.assertEqual((tabs[1]["volume"], tabs[1]["favIconUrl"]), (0, ""))
        self.assertEqual(tabs[2]["volume"], 100)
        self.assertEqual(set(tabs[2]), {"id", "title", "domain", "muted", "volume", "favIconUrl"})

    def test_commands_are_validated_and_forwarded(self):
        c = Client(self.path)
        c.line()
        self.tabs({"id": 5, "title": "A"})
        self.assertEqual(c.line()["tabs"][0]["id"], 5)
        c.send({"type": "set_volume", "tabId": 99, "volume": 10})      # not in the snapshot
        c.send({"type": "set_volume", "tabId": 5, "volume": "10"})
        c.send({"type": "set_muted", "tabId": 5, "muted": 1})
        c.send({"type": "eval", "tabId": 5})
        c.s.sendall(b"not json\n")
        c.send({"type": "set_volume", "tabId": 5, "volume": 65.4})
        c.send({"type": "set_muted", "tabId": 5, "muted": True})
        c.send({"type": "set_volume", "tabId": 5, "volume": 400})
        self.assertEqual(self.b.read_frame(), {"type": "set_volume", "tabId": 5, "volume": 65})
        self.assertEqual(self.b.read_frame(), {"type": "set_muted", "tabId": 5, "muted": True})
        self.assertEqual(self.b.read_frame(), {"type": "set_volume", "tabId": 5, "volume": 100})
        self.assertIsNone(self.b.read_frame(0.3))
        c.send({"type": "ping"})
        self.assertEqual(c.line(), {"type": "pong"})

    def test_split_frames_and_client_disconnect(self):
        c = Client(self.path)
        c.line()
        data = frame({"type": "tabs", "tabs": [{"id": 9, "title": "split"}]})
        for i in range(len(data)):                                   # one byte at a time
            self.b.p.stdin.write(data[i:i + 1]); self.b.p.stdin.flush()
        self.assertEqual(c.line()["tabs"][0]["title"], "split")
        c.close()                                                    # a vanished client must not break the next broadcast
        c2 = Client(self.path)
        c2.line()
        self.tabs({"id": 9, "title": "after"})
        self.assertEqual(c2.line()["tabs"][0]["title"], "after")

    def test_overlong_command_line_drops_only_that_client(self):
        bad = Client(self.path); bad.line()
        good = Client(self.path); good.line()
        bad.s.sendall(b"x" * 10000)
        try:
            self.assertIsNone(bad.line())
        except ConnectionResetError:
            pass                                                     # dropped with unread data: reset instead of EOF
        self.tabs({"id": 1, "title": "still here"})
        self.assertEqual(good.line()["tabs"][0]["title"], "still here")

    def test_exit_on_stdin_close_removes_socket(self):
        Client(self.path).line()
        self.b.p.stdin.close()
        self.assertEqual(self.b.p.wait(5 if STRICT_TIMING else 30), 0)
        self.assertFalse(os.path.exists(self.path))

    def test_sigterm_removes_socket(self):
        self.b.p.terminate()
        self.b.p.wait(5 if STRICT_TIMING else 30)
        self.assertFalse(os.path.exists(self.path))

    def test_oversized_frame_exits(self):
        self.b.p.stdin.write(struct.pack("<I", 64 * 1024 * 1024)); self.b.p.stdin.flush()
        self.assertEqual(self.b.p.wait(5 if STRICT_TIMING else 30), 1)
        self.assertFalse(os.path.exists(self.path))

    def test_no_cpu_spin_when_idle(self):
        Client(self.path).line()
        before = Path(f"/proc/{self.b.p.pid}/stat").read_text().split()
        time.sleep(0.5)
        after = Path(f"/proc/{self.b.p.pid}/stat").read_text().split()
        ticks = (int(after[13]) + int(after[14])) - (int(before[13]) + int(before[14]))
        self.assertLessEqual(ticks, 2, "bridge burns CPU while idle")


class TakeoverTest(unittest.TestCase):
    def test_stale_socket_replaced_and_newer_bridge_keeps_path(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "h.sock")
            stale = socket.socket(socket.AF_UNIX); stale.bind(path); stale.close()    # left behind by a crash
            a = BridgeProc(path, replaces=os.stat(path).st_ino)
            self.addCleanup(a.close)
            b = BridgeProc(path, replaces=a.ino)                     # a second browser profile takes the path over
            self.addCleanup(b.close)
            a.close()                                                # the older one exits: must not delete b's socket
            self.assertEqual(os.stat(path).st_ino, b.ino)
            c = Client(path); c.line(); c.close()
            b.close()
            self.assertFalse(os.path.exists(path))

    def test_refuses_to_replace_regular_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "h.sock")
            Path(path).write_text("keep me")
            p = subprocess.run([sys.executable, "-I", str(BRIDGE)], input=b"", capture_output=True,
                               env=dict(os.environ, MACSHELL_HELIUM_SOCK=path), timeout=5 if STRICT_TIMING else 30)
            self.assertNotEqual(p.returncode, 0)
            self.assertEqual(Path(path).read_text(), "keep me")

    def test_no_runtime_dir_no_tmp_fallback(self):
        env = {k: v for k, v in os.environ.items() if k not in ("XDG_RUNTIME_DIR", "MACSHELL_HELIUM_SOCK")}
        p = subprocess.run([sys.executable, "-I", str(BRIDGE)], input=b"", capture_output=True, env=env,
                           timeout=5 if STRICT_TIMING else 30)
        self.assertEqual(p.returncode, 1)
        self.assertIn(b"XDG_RUNTIME_DIR", p.stderr)


class InstallScriptTest(unittest.TestCase):
    SCRIPT = BRIDGE.parent / "install-native-host.sh"

    def run_script(self, *args):
        return subprocess.run(["bash", str(self.SCRIPT), *args], capture_output=True, text=True, timeout=30)

    def test_dry_run_writes_nothing_and_real_run_is_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            b, p = os.path.join(d, "browser"), os.path.join(d, "prefix")
            r = self.run_script("--dry-run", "--browser-dir", b, "--prefix", p)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(os.listdir(d), [])
            r = self.run_script("--browser-dir", b, "--prefix", p)
            self.assertEqual(r.returncode, 0, r.stderr)
            m = json.loads(Path(b, "NativeMessagingHosts", "dev.macshell.helium_audio.json").read_text())
            self.assertEqual(m["path"], os.path.join(p, "helium-audio-bridge.py"))
            self.assertEqual(m["type"], "stdio")
            self.assertRegex(m["allowed_origins"][0], r"^chrome-extension://[a-p]{32}/$")
            self.assertTrue(os.access(m["path"], os.X_OK))
            r = self.run_script("--uninstall", "--browser-dir", b, "--prefix", p)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(os.listdir(os.path.join(b, "NativeMessagingHosts")), [])
            self.assertEqual(os.listdir(p), [])

    def test_rejects_bad_extension_id(self):
        with tempfile.TemporaryDirectory() as d:
            r = self.run_script("--dry-run", "--browser-dir", d, "--prefix", d, "--extension-id", "../../x")
            self.assertEqual(r.returncode, 2)




class UnitHardeningTests(unittest.TestCase):
    def test_nonfinite_volumes_are_rejected_or_defaulted(self):
        mod = load_bridge()
        tabs = mod.sanitize_tabs([
            {"id": 1, "volume": float("inf")},
            {"id": 2, "volume": float("nan")},
            {"id": 3, "volume": float("-inf")},
            {"id": 4, "volume": 42.6},
        ])
        self.assertEqual([t["volume"] for t in tabs], [100, 100, 100, 43])
        known = {1}
        for bad in (float("inf"), float("-inf"), float("nan")):
            line = json.dumps({"type": "set_volume", "tabId": 1, "volume": bad})
            self.assertIsNone(mod.parse_command(line, known), bad)
        self.assertEqual(mod.parse_command('{"type":"set_volume","tabId":1,"volume":42.6}', known),
                         {"type": "set_volume", "tabId": 1, "volume": 43})

    def test_browser_outbuf_is_capped_on_a_stalled_pipe(self):
        mod = load_bridge()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.sock")
            fin_r, fin_w = os.pipe()
            fout_r, fout_w = os.pipe()
            self.addCleanup(os.close, fin_r)
            self.addCleanup(os.close, fin_w)
            self.addCleanup(os.close, fout_w)
            self.addCleanup(os.close, fout_r)
            bridge = mod.Bridge(path, fin_r, fout_w)
            os.set_blocking(fout_w, False)
            try:
                while True:
                    try:
                        os.write(fout_w, b"x" * 65536)
                    except BlockingIOError:
                        break
                for i in range(200):
                    bridge.to_browser({"type": "set_volume", "tabId": 1, "volume": i % 100})
                self.assertGreater(len(bridge.browser_outbuf), 0)
                self.assertLessEqual(len(bridge.browser_outbuf), mod.MAX_CLIENT_OUT)
            finally:
                bridge.cleanup()

    def test_zero_progress_writes_abort_instead_of_spinning(self):
        mod = load_bridge()
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.sock")
            fin_r, fin_w = os.pipe()
            fout_r, fout_w = os.pipe()
            self.addCleanup(os.close, fin_r)
            self.addCleanup(os.close, fin_w)
            self.addCleanup(os.close, fout_r)
            self.addCleanup(os.close, fout_w)
            bridge = mod.Bridge(path, fin_r, fout_w)
            try:
                bridge.browser_outbuf = bytearray(b"abc")
                with mock.patch.object(mod.os, "write", return_value=0):
                    bridge._flush_browser()
                self.assertEqual(bytes(bridge.browser_outbuf), b"abc")

                calls = []

                class FakeSock:
                    def send(self, _data):
                        calls.append(1)
                        return 0

                    def fileno(self):
                        return 999999

                client = mod.Client(FakeSock())
                client.outbuf = b"payload"
                bridge._flush(client)
                self.assertEqual(calls, [1], "_flush must stop when send() returns 0")
                self.assertEqual(client.outbuf, b"payload")
            finally:
                bridge.cleanup()

if __name__ == "__main__":
    unittest.main()
