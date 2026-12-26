"""R4-Wave 6 regression tests for the Python daemons:
- R4-BUG-022: mac-earbuds-ctl single-instance flock + inode-safe socket cleanup
- R4-BUG-023: mac-earbuds-ctl 0% battery + disconnect reset
- R4-BUG-025: appmenu-bridge.py bounded stdin buffer, per-window query seq, UnregisterWindow owner check
- R4-BUG-027: mac-discord-ctl non-finite volume guard + flock around state RMW
"""
import contextlib
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
EARBUDS = ASSETS / "mac-earbuds-ctl"
BRIDGE = ASSETS / "appmenu-bridge.py"
DISCORD = ASSETS / "mac-discord-ctl"


def load_module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


earbuds = load_module("mac_earbuds_ctl_r4w6", EARBUDS)
discord = load_module("mac_discord_ctl_r4w6", DISCORD)


@contextlib.contextmanager
def session_bus():
    if not shutil.which("dbus-daemon"):
        yield None
        return
    out = subprocess.check_output(
        ["dbus-daemon", "--session", "--print-address=1", "--print-pid=1", "--fork"],
        text=True,
    ).splitlines()
    addr = out[0].strip()
    pid = int(out[1].strip())
    try:
        yield addr
    finally:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


class _StopDaemon(BaseException):
    pass


class _FakeRfcomm:
    def __init__(self, read_fd):
        self._read_fd = read_fd
        self.sent = []
        self.closed = False

    def fileno(self):
        return self._read_fd

    def settimeout(self, _timeout):
        pass

    def setblocking(self, _flag):
        pass

    def connect(self, _addr):
        pass

    def sendall(self, data):
        self.sent.append(bytes(data))

    def recv(self, size):
        try:
            return os.read(self._read_fd, size)
        except OSError:
            return b""

    def close(self):
        self.closed = True


class EarbudsSingleInstanceTests(unittest.TestCase):
    def test_second_daemon_exits_nonzero_and_preserves_first_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = os.path.join(tmp, "rt")
            cfg = os.path.join(tmp, "cfg")
            empty_bin = os.path.join(tmp, "bin")
            os.makedirs(rt)
            os.makedirs(cfg)
            os.makedirs(empty_bin)
            env = {
                "PATH": empty_bin,
                "HOME": tmp,
                "XDG_RUNTIME_DIR": rt,
                "XDG_CONFIG_HOME": cfg,
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            sock_path = os.path.join(rt, "macshell-earbuds.sock")
            lock_path = os.path.join(rt, "mac-earbuds.lock")
            p1 = subprocess.Popen(
                [sys.executable, "-I", "-B", str(EARBUDS), "daemon"],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            def cleanup_p1():
                if p1.poll() is None:
                    p1.kill()
                    p1.wait(timeout=2 if STRICT_TIMING else 8)
                for stream in (p1.stdout, p1.stderr):
                    try:
                        stream.close()
                    except Exception:
                        pass

            self.addCleanup(cleanup_p1)

            deadline = time.monotonic() + (5.0 if STRICT_TIMING else 20.0)
            while time.monotonic() < deadline and not os.path.exists(sock_path):
                self.assertIsNone(p1.poll(), "first daemon exited before binding its socket")
                time.sleep(0.02)
            self.assertTrue(os.path.exists(sock_path), "first daemon did not bind socket")
            self.assertTrue(os.path.exists(lock_path), "daemon lock file missing")
            inode = os.stat(sock_path).st_ino

            p2 = subprocess.run(
                [sys.executable, "-I", "-B", str(EARBUDS), "daemon"],
                env=env, capture_output=True, text=True, timeout=5.0 if STRICT_TIMING else 20.0,
            )
            self.assertNotEqual(p2.returncode, 0, "second daemon must exit non-zero")
            self.assertIsNone(p1.poll(), "first daemon must keep running")
            self.assertTrue(os.path.exists(sock_path), "second daemon removed the first socket")
            self.assertEqual(os.stat(sock_path).st_ino, inode, "first daemon socket was replaced")

            p1.terminate()
            p1.wait(timeout=5.0 if STRICT_TIMING else 20.0)
            self.assertFalse(os.path.exists(sock_path), "socket not removed when owner daemon exits")


class _NoBlueZMonitor:
    proc = None

    def start(self):
        return True

    def fileno(self):
        return None

    def drain(self):
        return False

    def close(self):
        pass


class EarbudsBatteryTests(unittest.TestCase):
    def test_zero_battery_is_not_replaced_by_fallback(self):
        bat = earbuds.get_earbuds_battery(57, {"batteryL": 0, "batteryR": 0, "batteryCase": 0})
        self.assertEqual(bat["left"], 0)
        self.assertEqual(bat["right"], 0)
        self.assertEqual(bat["case"], 0)

    def test_connect_disconnect_resets_battery_to_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "earbuds.sock")
            state_path = os.path.join(tmp, "earbuds-state.json")
            stop_event = threading.Event()
            ready_event = threading.Event()
            errors = []
            pipe_r, pipe_w = os.pipe()
            closed = {"w": False}

            def close_w():
                if not closed["w"]:
                    closed["w"] = True
                    os.close(pipe_w)

            self.addCleanup(lambda: os.close(pipe_r))
            self.addCleanup(close_w)

            fake_rfcomm = _FakeRfcomm(pipe_r)
            real_socket = socket.socket
            real_select = select.select
            opened_unix = []
            bt_calls = [0]
            fake_bt = [{
                "mac": "AA:BB:CC:DD:EE:FF",
                "name": "Galaxy Buds2 Pro",
                "connected": True,
                "paired": True,
                "battery": 55,
            }]

            def fake_devices():
                bt_calls[0] += 1
                return fake_bt if bt_calls[0] == 1 else []

            def socket_factory(family=-1, type=-1, proto=-1, fileno=None):
                if family == getattr(socket, "AF_BLUETOOTH", 31):
                    return fake_rfcomm
                sock = real_socket(family, type, proto, fileno)
                if family == socket.AF_UNIX:
                    opened_unix.append(sock)
                return sock

            def controlled_select(rlist, wlist, xlist, timeout=None):
                ready_event.set()
                if stop_event.is_set():
                    raise _StopDaemon()
                res = real_select(rlist, wlist, xlist, min(timeout or 0.1, 0.05))
                if stop_event.is_set():
                    raise _StopDaemon()
                return res

            def run():
                try:
                    earbuds.run_daemon()
                except _StopDaemon:
                    pass
                except BaseException as exc:
                    errors.append(exc)

            with mock.patch.object(earbuds, "RUNTIME_DIR", tmp), \
                    mock.patch.object(earbuds, "UNIX_SOCK_PATH", sock_path), \
                    mock.patch.object(earbuds, "STATE_PATH", state_path), \
                    mock.patch.object(earbuds, "BlueZMonitor", _NoBlueZMonitor), \
                    mock.patch.object(earbuds, "get_bt_audio_devices", side_effect=fake_devices), \
                    mock.patch.object(earbuds.socket, "AF_BLUETOOTH", 31, create=True), \
                    mock.patch.object(earbuds.socket, "BTPROTO_RFCOMM", 3, create=True), \
                    mock.patch.object(earbuds.socket, "socket", side_effect=socket_factory), \
                    mock.patch.object(earbuds.select, "select", side_effect=controlled_select), \
                    mock.patch.object(earbuds.signal, "signal"):
                t = threading.Thread(target=run, daemon=True)
                t.start()
                self.assertTrue(ready_event.wait(timeout=3.0 if STRICT_TIMING else 12.0), "daemon did not reach listen loop")
                deadline = time.monotonic() + (3.0 if STRICT_TIMING else 12.0)
                while not fake_rfcomm.sent and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(fake_rfcomm.sent, "daemon did not complete RFCOMM handshake")

                try:
                    # Battery status packet with 0% left and right.
                    pkt = earbuds.build_samsung_spp_packet(0x60, bytes([0, 0, 0]))
                    os.write(pipe_w, pkt)

                    def read_state():
                        try:
                            with open(state_path, "r", encoding="utf-8") as f:
                                return json.load(f)
                        except Exception:
                            return {}

                    deadline = time.monotonic() + (3.0 if STRICT_TIMING else 12.0)
                    st = {}
                    while time.monotonic() < deadline:
                        st = read_state()
                        if st.get("batteryL") == 0 and st.get("batteryR") == 0:
                            break
                        time.sleep(0.02)
                    self.assertEqual(st.get("batteryL"), 0, f"0% battery was not persisted: {st}")
                    self.assertEqual(st.get("batteryR"), 0, f"0% battery was not persisted: {st}")

                    # EOF on RFCOMM => disconnect must clear cached battery values.
                    close_w()
                    deadline = time.monotonic() + (3.0 if STRICT_TIMING else 12.0)
                    while time.monotonic() < deadline:
                        st = read_state()
                        if "batteryL" in st and st.get("batteryL") is None and st.get("batteryR") is None:
                            break
                        time.sleep(0.02)
                    self.assertIsNone(st.get("batteryL"), f"batteryL not reset on disconnect: {st}")
                    self.assertIsNone(st.get("batteryR"), f"batteryR not reset on disconnect: {st}")
                finally:
                    stop_event.set()
                    t.join(timeout=3.0 if STRICT_TIMING else 12.0)
                    for sock in opened_unix:
                        sock.close()
            self.assertFalse(t.is_alive(), "daemon thread did not exit cleanly")
            self.assertEqual(errors, [])


def _read_json_line(stream, timeout=5.0):
    """Read one JSON line from a binary pipe without losing buffered follow-up bytes."""
    fd = stream.fileno()
    buf = getattr(stream, "_json_pending", b"")
    end = time.monotonic() + timeout
    while True:
        idx = buf.find(b"\n")
        if idx >= 0:
            line, buf = buf[:idx], buf[idx + 1:]
            stream._json_pending = buf
            try:
                return json.loads(line.decode("utf-8", "replace"))
            except Exception:
                continue
        remaining = end - time.monotonic()
        if remaining <= 0:
            stream._json_pending = buf
            return None
        r, _, _ = select.select([fd], [], [], remaining)
        if not r:
            stream._json_pending = buf
            return None
        chunk = os.read(fd, 4096)
        if not chunk:
            stream._json_pending = b""
            return None
        buf += chunk


class AppMenuBridgeTests(unittest.TestCase):
    def _spawn_bridge(self, extra_env=None):
        dbus_run = shutil.which("dbus-run-session")
        if not dbus_run:
            self.skipTest("dbus-run-session not available")
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if extra_env:
            env.update(extra_env)
        return subprocess.Popen(
            [dbus_run, "--", sys.executable, "-I", "-B", str(BRIDGE), "watch"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env,
        )

    def _rss_kb(self, pid):
        try:
            with open(f"/proc/{pid}/status", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        return int(line.split()[1])
        except OSError:
            return None
        return None

    def test_one_mib_without_newline_keeps_rss_bounded_and_process_alive(self):
        with session_bus() as addr:
            if not addr:
                self.skipTest("dbus-daemon not available")
            env = dict(os.environ)
            env["DBUS_SESSION_BUS_ADDRESS"] = addr
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc = subprocess.Popen(
                [sys.executable, "-I", "-B", str(BRIDGE), "watch"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=env,
            )
            try:
                ready = _read_json_line(proc.stdout, timeout=5.0 if STRICT_TIMING else 20.0)
                self.assertIsNotNone(ready, "bridge did not become ready")
                rss_before = self._rss_kb(proc.pid)
                self.assertIsNotNone(rss_before)
                for _ in range(16):
                    proc.stdin.write(b"a" * 65536)
                    proc.stdin.flush()
                time.sleep(0.35 if STRICT_TIMING else 1.0)
                rss_after = self._rss_kb(proc.pid)
                self.assertIsNotNone(rss_after)
                self.assertLess(
                    rss_after - rss_before, 16 * 1024,
                    f"RSS grew by {rss_after - rss_before} KiB on unterminated input",
                )
                self.assertIsNone(proc.poll(), "bridge exited on unterminated input")
                # The bridge must resynchronize after the discarded overlong line.
                proc.stdin.write(b'\n{"cmd":"query","pid":999999}\n')
                proc.stdin.flush()
                reply = _read_json_line(proc.stdout, timeout=3.0 if STRICT_TIMING else 12.0)
                self.assertIsNotNone(reply, "bridge did not answer after resync")
                self.assertEqual(reply.get("type"), "menu")
                self.assertIsNone(proc.poll(), "bridge died after resync")
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(timeout=5.0 if STRICT_TIMING else 20.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0 if STRICT_TIMING else 8.0)
                for stream in (proc.stdout, proc.stderr):
                    try:
                        stream.close()
                    except Exception:
                        pass

    def test_unregister_from_foreign_sender_is_rejected(self):
        if not shutil.which("dbus-run-session"):
            self.skipTest("dbus-run-session not available")
        res = subprocess.run(
            [shutil.which("dbus-run-session"), "--", sys.executable, "-B",
             str(pathlib.Path(__file__).resolve()), "--unregister-helper"],
            capture_output=True, text=True, timeout=25.0 if STRICT_TIMING else 75.0,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        lines = [ln for ln in res.stdout.strip().splitlines() if ln.strip()]
        self.assertTrue(lines, f"helper produced no output: {res.stdout}")
        data = json.loads(lines[-1])
        self.assertTrue(data["registered_service"], "window was not registered")
        self.assertEqual(data["after_foreign_service"], data["registered_service"],
                         "foreign sender managed to unregister the window")
        self.assertEqual(data["after_owner_service"], "", "owner could not unregister its window")

    def test_parallel_window_queries_do_not_discard_each_other(self):
        if not shutil.which("dbus-run-session"):
            self.skipTest("dbus-run-session not available")
        res = subprocess.run(
            [shutil.which("dbus-run-session"), "--", sys.executable, "-B",
             str(pathlib.Path(__file__).resolve()), "--parallel-helper"],
            capture_output=True, text=True, timeout=25.0 if STRICT_TIMING else 75.0,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        lines = [ln for ln in res.stdout.strip().splitlines() if ln.strip()]
        self.assertTrue(lines, f"helper produced no output: {res.stdout}")
        data = json.loads(lines[-1])
        self.assertEqual(sorted(data["labels"]), ["Win1", "Win2"],
                         f"parallel window query answers were lost: {data}")


class DiscordDaemonTests(unittest.TestCase):
    def _write_fake_bin(self, bin_dir, log_file):
        os.makedirs(bin_dir, exist_ok=True)
        wpctl = pathlib.Path(bin_dir) / "wpctl"
        wpctl.write_text(
            "#!/bin/sh\n"
            'printf "%s\\n" "$*" >> "$FAKE_WPCTL_LOG"\n'
            'if [ "$1" = "get-volume" ]; then echo "Volume: 0.50"; fi\n'
            "exit 0\n",
            encoding="utf-8",
        )
        wpctl.chmod(0o755)
        for name, body in {
            "pw-dump": "#!/bin/sh\necho '[]'\n",
            "hyprctl": "#!/bin/sh\necho '[]'\n",
            "pgrep": "#!/bin/sh\necho ''\n",
        }.items():
            p = pathlib.Path(bin_dir) / name
            p.write_text(body, encoding="utf-8")
            p.chmod(0o755)

    def test_nan_and_inf_volumes_never_reach_wpctl(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = os.path.join(tmp, "bin")
            log_file = os.path.join(tmp, "wpctl.log")
            self._write_fake_bin(bin_dir, log_file)
            env = {
                "PATH": bin_dir,
                "HOME": tmp,
                "XDG_CACHE_HOME": os.path.join(tmp, "cache"),
                "FAKE_WPCTL_LOG": log_file,
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            for cmd, val in (("set-voice-vol", "nan"), ("set-mic-vol", "inf")):
                res = subprocess.run(
                    [sys.executable, "-I", "-B", str(DISCORD), cmd, val],
                    env=env, capture_output=True, text=True, timeout=10.0 if STRICT_TIMING else 40.0,
                )
                self.assertEqual(res.returncode, 0, f"{cmd} {val}: {res.stderr}")
                out = json.loads(res.stdout.strip().splitlines()[-1])
                self.assertFalse(out.get("ok", True), f"{cmd} {val} must be rejected: {out}")
            calls = pathlib.Path(log_file).read_text(encoding="utf-8") if os.path.exists(log_file) else ""
            self.assertNotIn("nan", calls.lower())
            self.assertNotIn("inf", calls.lower())

            # A finite out-of-range value is clamped before reaching wpctl/state.
            res = subprocess.run(
                [sys.executable, "-I", "-B", str(DISCORD), "set-voice-vol", "99"],
                env=env, capture_output=True, text=True, timeout=10.0 if STRICT_TIMING else 40.0,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout.strip().splitlines()[-1])
            self.assertTrue(out["ok"])
            self.assertEqual(out["voiceVolume"], 1.5)

    def test_parallel_state_rmw_keeps_all_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = os.path.join(tmp, "bin")
            log_file = os.path.join(tmp, "wpctl.log")
            self._write_fake_bin(bin_dir, log_file)
            state_file = os.path.join(tmp, "cache", "macshell-discord-state.json")
            env = {
                "PATH": bin_dir,
                "HOME": tmp,
                "XDG_CACHE_HOME": os.path.join(tmp, "cache"),
                "FAKE_WPCTL_LOG": log_file,
                "PYTHONDONTWRITEBYTECODE": "1",
            }

            for i in range(8):
                cache_dir = os.path.dirname(state_file)
                os.makedirs(cache_dir, exist_ok=True)
                with open(state_file, "w", encoding="utf-8") as f:
                    json.dump({"deafened": False, "muted": False}, f)
                val = "0.3" if i % 2 == 0 else "0.7"
                cmds = [
                    ["set-voice-vol", val],
                    ["set-voice-vol", "0.9" if val == "0.3" else "0.1"],
                    ["toggle-mute", "1"],
                    ["toggle-deaf", "1"],
                ]
                procs = [
                    subprocess.Popen(
                        [sys.executable, "-I", "-B", str(DISCORD)] + c,
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    )
                    for c in cmds
                ]
                for c, proc in zip(cmds, procs):
                    out, err = proc.communicate(timeout=15.0 if STRICT_TIMING else 60.0)
                    self.assertEqual(proc.returncode, 0, f"round {i} {c}: {out} {err}")

                with open(state_file, "r", encoding="utf-8") as f:
                    state = json.load(f)
                self.assertTrue(state.get("deafened"), f"round {i}: lost deafened: {state}")
                self.assertTrue(state.get("muted"), f"round {i}: lost muted: {state}")
                self.assertIn(state.get("voiceVolume"), (0.1, 0.3, 0.7, 0.9),
                              f"round {i}: lost voiceVolume: {state}")
                self.assertIn("muteBeforeDeafen", state, f"round {i}: lost muteBeforeDeafen: {state}")


def _appmenu_unregister_helper():
    from gi.repository import Gio, GLib

    proc = subprocess.Popen(
        [sys.executable, "-I", "-B", str(BRIDGE), "watch"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        ready = _read_json_line(proc.stdout, timeout=5.0 if STRICT_TIMING else 20.0)
        assert ready and ready.get("type") == "ready" and ready.get("registrar") is True, ready
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        dest = "com.canonical.AppMenu.Registrar"
        path = "/com/canonical/AppMenu/Registrar"
        iface = "com.canonical.AppMenu.Registrar"
        bus.call_sync(dest, path, iface, "RegisterWindow",
                      GLib.Variant("(uo)", (777, "/menu/owner")),
                      None, Gio.DBusCallFlags.NONE, 3000 if STRICT_TIMING else 10000, None)

        reg = bus.call_sync(dest, path, iface, "GetMenuForWindow",
                            GLib.Variant("(u)", (777,)), GLib.VariantType("(so)"),
                            Gio.DBusCallFlags.NONE, 3000 if STRICT_TIMING else 10000, None).unpack()
        registered_service, registered_path = reg

        # Foreign sender (different unique bus name) tries to unregister the window.
        foreign = subprocess.run(
            ["dbus-send", "--session", "--print-reply",
             "--dest=" + dest, path, iface + ".UnregisterWindow", "uint32:777"],
            capture_output=True, text=True, timeout=10.0 if STRICT_TIMING else 40.0,
        )
        assert foreign.returncode == 0, foreign.stderr
        after_foreign = bus.call_sync(dest, path, iface, "GetMenuForWindow",
                                      GLib.Variant("(u)", (777,)), GLib.VariantType("(so)"),
                                      Gio.DBusCallFlags.NONE, 3000 if STRICT_TIMING else 10000, None).unpack()

        bus.call_sync(dest, path, iface, "UnregisterWindow",
                      GLib.Variant("(u)", (777,)), None, Gio.DBusCallFlags.NONE, 3000 if STRICT_TIMING else 10000, None)
        after_owner = bus.call_sync(dest, path, iface, "GetMenuForWindow",
                                    GLib.Variant("(u)", (777,)), GLib.VariantType("(so)"),
                                    Gio.DBusCallFlags.NONE, 3000 if STRICT_TIMING else 10000, None).unpack()
        print(json.dumps({
            "registered_service": registered_service,
            "registered_path": registered_path,
            "after_foreign_service": after_foreign[0],
            "after_owner_service": after_owner[0],
        }))
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=5.0 if STRICT_TIMING else 20.0)
        except subprocess.TimeoutExpired:
            proc.kill()


def _appmenu_parallel_helper():
    import gi  # noqa: F401
    from gi.repository import Gio, GLib

    MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <method name="GetLayout">
      <arg type="i" name="parentId" direction="in"/>
      <arg type="i" name="recursionDepth" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="u" name="revision" direction="out"/>
      <arg type="(ia{sv}av)" name="layout" direction="out"/>
    </method>
  </interface>
</node>
"""
    proc = subprocess.Popen(
        [sys.executable, "-I", "-B", str(BRIDGE), "watch"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    loop = GLib.MainLoop()
    thread = None
    try:
        ready = _read_json_line(proc.stdout, timeout=5.0 if STRICT_TIMING else 20.0)
        assert ready and ready.get("type") == "ready" and ready.get("registrar") is True, ready
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        info = Gio.DBusNodeInfo.new_for_xml(MENU_XML)

        def make_layout(label):
            root = (0, {}, [
                GLib.Variant("(ia{sv}av)", (
                    1,
                    {
                        "label": GLib.Variant("s", label),
                        "enabled": GLib.Variant("b", True),
                        "visible": GLib.Variant("b", True),
                    },
                    [],
                ))
            ])
            return GLib.Variant("(u(ia{sv}av))", (1, root))

        def on_call(conn, sender, obj_path, iface_name, method, params, inv):
            if method == "GetLayout":
                if obj_path.endswith("/one"):
                    GLib.timeout_add(350, lambda: (inv.return_value(make_layout("_Win1")), False)[1])
                else:
                    inv.return_value(make_layout("_Win2"))
            else:
                inv.return_value(None)

        reg1 = bus.register_object("/menu/one", info.interfaces[0], on_call, None, None)
        reg2 = bus.register_object("/menu/two", info.interfaces[0], on_call, None, None)
        thread = threading.Thread(target=loop.run, daemon=True)
        thread.start()

        dest = "com.canonical.AppMenu.Registrar"
        path = "/com/canonical/AppMenu/Registrar"
        iface = "com.canonical.AppMenu.Registrar"
        bus.call_sync(dest, path, iface, "RegisterWindow",
                      GLib.Variant("(uo)", (111, "/menu/one")),
                      None, Gio.DBusCallFlags.NONE, 3000 if STRICT_TIMING else 10000, None)
        bus.call_sync(dest, path, iface, "RegisterWindow",
                      GLib.Variant("(uo)", (222, "/menu/two")),
                      None, Gio.DBusCallFlags.NONE, 3000 if STRICT_TIMING else 10000, None)

        proc.stdin.write(json.dumps({"cmd": "query", "xid": 111}).encode() + b"\n")
        proc.stdin.write(json.dumps({"cmd": "query", "xid": 222}).encode() + b"\n")
        proc.stdin.flush()

        labels = []
        deadline = time.monotonic() + (5.0 if STRICT_TIMING else 20.0)
        while len(labels) < 2 and time.monotonic() < deadline:
            msg = _read_json_line(proc.stdout, timeout=max(0.1, deadline - time.monotonic()))
            if not msg:
                continue
            if msg.get("type") == "menu" and msg.get("menus"):
                labels.append(msg["menus"][0]["label"])
        print(json.dumps({"labels": labels}))
        bus.unregister_object(reg1)
        bus.unregister_object(reg2)
    finally:
        loop.quit()
        if thread is not None:
            thread.join(timeout=2.0 if STRICT_TIMING else 8.0)
        try:
            proc.stdin.close()
        except Exception:
            pass
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=5.0 if STRICT_TIMING else 20.0)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--unregister-helper":
        _appmenu_unregister_helper()
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "--parallel-helper":
        _appmenu_parallel_helper()
        sys.exit(0)
    unittest.main()
