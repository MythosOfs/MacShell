"""Regression tests for the Wave 5 security hardening and daemon lifecycle fixes."""
import http.server
import importlib.machinery
import importlib.util
import os
import pathlib
import shutil
import signal
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
THREAD_JOIN_TIMEOUT_S = 3.0 if STRICT_TIMING else 10.0
DAEMON_READY_TIMEOUT_S = 3.0 if STRICT_TIMING else 15.0
HTTP_TIMEOUT_S = 3 if STRICT_TIMING else 15
sys.dont_write_bytecode = True

CANVAS = ROOT / "MacLock" / "canvas_fetcher.py"
EXTRA_WIDGETS = ROOT / "MacShell" / "ExtraWidgets.qml"
OPEN_FOLDER = ROOT / "MacShell" / "assets" / "open-folder.sh"
IPHONE_HID = ROOT / "MacShell" / "assets" / "mac-iphone-hid"
EARBUDS = ROOT / "MacShell" / "assets" / "mac-earbuds-ctl"
HELIUM_BRIDGE = ROOT / "contrib" / "helium-tab-mixer" / "helium-audio-bridge.py"
LADYBIRD_BRIDGE = ROOT / "contrib" / "helium-tab-mixer" / "ladybird-audio-bridge.py"


def load_module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


earbuds = load_module("mac_earbuds_ctl_r8w5", EARBUDS)


def write_exe(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class CanvasRedirectTests(unittest.TestCase):
    def test_redirect_to_http_loopback_and_foreign_host_is_blocked_before_followup(self):
        hits = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                if self.path == "/start-http":
                    target = f"http://127.0.0.1:{self.server.server_port}/target"
                    self.send_response(302)
                    self.send_header("Location", target)
                    self.end_headers()
                elif self.path == "/start-foreign":
                    self.send_response(302)
                    self.send_header("Location", "https://evil.example/target")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"target reached")

            def log_message(self, *_args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(thread.join, 3)

        old_opener = getattr(urllib.request, "_opener", None)
        self.addCleanup(setattr, urllib.request, "_opener", old_opener)
        mod = load_module("canvas_fetcher_r8w5", CANVAS)
        self.assertIn(mod._AllowedRedirectHandler, [type(h) for h in urllib.request._opener.handlers])

        port = server.server_port
        for path in ("/start-http", "/start-foreign"):
            with self.subTest(path=path):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=HTTP_TIMEOUT_S)
                self.assertEqual(ctx.exception.code, 302)
                self.assertIn("redirect", str(ctx.exception.reason).lower())
                ctx.exception.close()

        self.assertEqual(hits, ["/start-http", "/start-foreign"])
        self.assertNotIn("/target", hits)


class ExtraWidgetsSecurityTests(unittest.TestCase):
    def test_stock_command_filters_symbols_and_uses_globoff(self):
        text = EXTRA_WIDGETS.read_text(encoding="utf-8")
        self.assertIn("curl -g -s --max-time 8", text)
        self.assertIn(
            'root.stockSymbols.filter(function(s) { return /^[A-Za-z0-9.^=-]{1,16}$/.test(String(s)); })',
            text,
        )


class _FakeRfcommSocket:
    def __init__(self, read_fd):
        self._read_fd = read_fd

    def fileno(self):
        return self._read_fd

    def settimeout(self, _timeout):
        pass

    def setblocking(self, _flag):
        pass

    def connect(self, _addr):
        pass

    def sendall(self, _data):
        pass

    def recv(self, _size):
        return b""

    def close(self):
        pass


class _StopDaemon(BaseException):
    pass


class EarbudsLifecycleTests(unittest.TestCase):
    def _start_daemon(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sock_path = os.path.join(tmp.name, "earbuds.sock")
        state_path = os.path.join(tmp.name, "earbuds-state.json")
        stop_event = threading.Event()
        ready_event = threading.Event()
        errors = []
        signal_calls = []

        pipe_r, pipe_w = os.pipe()
        self.addCleanup(lambda: os.close(pipe_r))
        self.addCleanup(lambda: os.close(pipe_w))
        fake_rfcomm = _FakeRfcommSocket(pipe_r)
        real_socket = socket.socket
        real_select = select.select

        def socket_factory(family=-1, type=-1, proto=-1, fileno=None):
            if family == getattr(socket, "AF_BLUETOOTH", 31):
                return fake_rfcomm
            return real_socket(family, type, proto, fileno)

        def controlled_select(rlist, wlist, xlist, timeout=None):
            ready_event.set()
            if stop_event.is_set():
                raise _StopDaemon()
            result = real_select(rlist, wlist, xlist, min(timeout or 0.1, 0.05))
            if stop_event.is_set():
                raise _StopDaemon()
            return result

        def run():
            try:
                earbuds.run_daemon()
            except _StopDaemon:
                pass
            except BaseException as exc:
                errors.append(exc)

        patches = [
            mock.patch.object(earbuds, "RUNTIME_DIR", tmp.name),
            mock.patch.object(earbuds, "UNIX_SOCK_PATH", sock_path),
            mock.patch.object(earbuds, "STATE_PATH", state_path),
            mock.patch.object(earbuds, "get_bt_audio_devices", return_value=[]),
            mock.patch.object(earbuds.socket, "AF_BLUETOOTH", 31, create=True),
            mock.patch.object(earbuds.socket, "BTPROTO_RFCOMM", 3, create=True),
            mock.patch.object(earbuds.socket, "socket", side_effect=socket_factory),
            mock.patch.object(earbuds.select, "select", side_effect=controlled_select),
            mock.patch.object(earbuds.signal, "signal",
                              side_effect=lambda signum, handler: signal_calls.append((signum, handler))),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.assertTrue(ready_event.wait(timeout=DAEMON_READY_TIMEOUT_S), "daemon did not reach select loop")
        self.assertTrue(os.path.exists(sock_path), "daemon did not bind its socket")
        return tmp.name, sock_path, stop_event, errors, thread, signal_calls

    def test_cleanup_ignores_signals_and_lstat_refuses_symlink_removal(self):
        tmp, sock_path, stop_event, errors, thread, signal_calls = self._start_daemon()
        moved = os.path.join(tmp, "moved.sock")
        os.rename(sock_path, moved)
        os.symlink(moved, sock_path)

        stop_event.set()
        thread.join(timeout=THREAD_JOIN_TIMEOUT_S)
        self.assertFalse(thread.is_alive(), "daemon thread did not stop")
        self.assertEqual(errors, [])
        self.assertTrue(os.path.islink(sock_path), "cleanup removed a symlinked socket path")
        self.assertTrue(os.path.exists(moved), "cleanup removed the real socket target")
        self.assertIn((signal.SIGTERM, signal.SIG_IGN), signal_calls)
        self.assertIn((signal.SIGINT, signal.SIG_IGN), signal_calls)


class IphoneHidNotifyReapingTests(unittest.TestCase):
    def test_notify_reaps_exited_children_before_next_spawn(self):
        mod = load_module("mac_iphone_hid_r8w5", IPHONE_HID)
        spawned = []

        class FakeProc:
            def __init__(self, cmd, **_kwargs):
                self.cmd = cmd
                self.returncode = None
                self.polls = 0
                spawned.append(self)

            def poll(self):
                self.polls += 1
                return self.returncode

        with mock.patch.object(mod.subprocess, "Popen", FakeProc):
            mod.notify("first")
            first = spawned[0]
            self.assertEqual(first.cmd, ["notify-send", "-a", "macbar", "iPhone Control", "first"])
            first.returncode = 0
            mod.notify("second")
            self.assertEqual(first.polls, 1)
            self.assertEqual(mod._notify_procs, [spawned[1]])
            spawned[1].returncode = 0
            mod._reap_notify_procs()
            self.assertEqual(mod._notify_procs, [])
            self.assertEqual(spawned[1].polls, 1)


class AudioBridgeFinallyTests(unittest.TestCase):
    def test_bridges_ignore_signals_before_cleanup(self):
        for path in (HELIUM_BRIDGE, LADYBIRD_BRIDGE):
            with self.subTest(path=path.name):
                source = path.read_text(encoding="utf-8")
                cleanup_at = source.rfind("bridge.cleanup()")
                self.assertGreater(cleanup_at, 0)
                finally_at = source.rfind("finally:", 0, cleanup_at)
                self.assertGreater(finally_at, 0)
                segment = source[finally_at:cleanup_at]
                for sig in ("signal.SIGTERM", "signal.SIGINT", "signal.SIGHUP"):
                    self.assertIn(sig, segment)
                self.assertIn("signal.SIG_IGN", segment)
                self.assertIn("for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):", segment)
                self.assertIn("signal.signal(s, signal.SIG_IGN)", segment)


class OpenFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="r8w5-open-folder-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.data_home = self.tmp / "data-home"
        self.empty_data = self.tmp / "empty-data"
        self.bin = self.tmp / "bin"
        self.logs = self.tmp / "logs"
        for d in (self.home, self.data_home, self.empty_data, self.bin, self.logs):
            d.mkdir(parents=True)
        for name in ("grep", "head", "basename"):
            src = shutil.which(name)
            self.assertIsNotNone(src, f"test host lacks {name}")
            os.symlink(src, self.bin / name)
        self.write_tool("xdg-mime", '#!/bin/sh\nexit 0\n')
        self.write_tool("xdg-open", """#!/bin/sh
printf 'xdg-open %s\\n' "$*" >> "$LOG/xdg-open.log"
exit 0
""")

    def write_tool(self, name, body):
        write_exe(self.bin / name, body)

    def env(self, data_dirs):
        return {
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.data_home),
            "XDG_DATA_DIRS": str(data_dirs),
            "PATH": str(self.bin),
            "LOG": str(self.logs),
        }

    def run_script(self, arg, data_dirs, cwd=None):
        return subprocess.run(["/bin/bash", str(OPEN_FOLDER), arg], env=self.env(data_dirs),
                              cwd=str(cwd or self.tmp), capture_output=True, text=True, timeout=15)

    def add_desktop(self, data_dir, name):
        apps = data_dir / "applications"
        apps.mkdir(parents=True, exist_ok=True)
        path = apps / name
        path.write_text("[Desktop Entry]\nType=Application\nName=Fm\nExec=true\nCategories=FileManager;\n",
                        encoding="utf-8")
        return path

    def assert_runs_without_dash_option(self, payload, dash_folder, suffix):
        self.assertNotIn(" -- ", payload, "launchers must not receive an unsupported -- separator")
        self.assertFalse(payload.endswith(" -flag"), f"dash folder leaked as option: {payload}")
        self.assertTrue(payload.endswith(f" {dash_folder}"), f"folder must be normalized, got: {payload}")

    def test_dash_folder_gio_launch_uses_normalized_absolute_path(self):
        dash_folder = self.tmp / "-flag"
        dash_folder.mkdir()
        desktop = self.add_desktop(self.data_home, "fm.desktop")
        self.write_tool("xdg-mime", "#!/bin/sh\nprintf 'fm.desktop\\n'\n")
        self.write_tool("gio", """#!/bin/sh
printf 'gio %s\\n' "$*" >> "$LOG/gio.log"
exit 0
""")
        r = self.run_script("-flag", self.empty_data)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = (self.logs / "gio.log").read_text(encoding="utf-8").strip()
        self.assertEqual(log, f"gio launch {desktop} {dash_folder}")
        self.assert_runs_without_dash_option(log, dash_folder, "gio")

    def test_dash_folder_gtk_launch_fallback_uses_normalized_absolute_path(self):
        dash_folder = self.tmp / "-flag"
        dash_folder.mkdir()
        self.add_desktop(self.data_home, "fm.desktop")
        self.write_tool("xdg-mime", "#!/bin/sh\nprintf 'fm.desktop\\n'\n")
        self.write_tool("gio", "#!/bin/sh\nexit 1\n")
        self.write_tool("gtk-launch", """#!/bin/sh
printf 'gtk-launch %s\\n' "$*" >> "$LOG/gtk-launch.log"
exit 0
""")
        r = self.run_script("-flag", self.empty_data)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = (self.logs / "gtk-launch.log").read_text(encoding="utf-8").strip()
        self.assertEqual(log, f"gtk-launch fm {dash_folder}")
        self.assert_runs_without_dash_option(log, dash_folder, "gtk-launch")

    def test_dash_folder_setsid_and_xdg_open_use_normalized_absolute_path(self):
        dash_folder = self.tmp / "-flag"
        dash_folder.mkdir()
        self.write_tool("setsid", """#!/bin/sh
printf 'setsid %s\\n' "$*" >> "$LOG/setsid.log"
exit 0
""")
        self.write_tool("nautilus", "#!/bin/sh\nexit 0\n")
        r = self.run_script("-flag", self.empty_data)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = (self.logs / "setsid.log").read_text(encoding="utf-8").strip()
        self.assertEqual(log, f"setsid -f nautilus {dash_folder}")
        self.assert_runs_without_dash_option(log, dash_folder, "setsid")

        (self.bin / "nautilus").unlink()
        r = self.run_script("-flag", self.empty_data)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = (self.logs / "xdg-open.log").read_text(encoding="utf-8").strip()
        self.assertEqual(log, f"xdg-open {dash_folder}")
        self.assert_runs_without_dash_option(log, dash_folder, "xdg-open")

    def test_xdg_data_dirs_globs_are_not_expanded(self):
        (self.tmp / "folder").mkdir()
        decoy = self.tmp / "globA" / "share"
        self.add_desktop(decoy, "evil.desktop")
        self.write_tool("xdg-mime", "#!/bin/sh\nprintf 'evil.desktop\\n'\n")
        self.write_tool("gio", """#!/bin/sh
printf 'gio %s\\n' "$*" >> "$LOG/gio.log"
exit 0
""")
        data_dirs = f"{self.tmp}/glob*/share:{self.empty_data}"
        r = self.run_script("folder", data_dirs)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.logs / "gio.log").exists(),
                         "glob characters in XDG_DATA_DIRS must not expand to another directory")
        self.assertEqual((self.logs / "xdg-open.log").read_text(encoding="utf-8").strip(),
                         f"xdg-open {self.tmp / 'folder'}")

    def test_literal_glob_directory_in_xdg_data_dirs_is_still_usable(self):
        (self.tmp / "-flag").mkdir()
        literal_dir = self.tmp / "star*dir"
        desktop = self.add_desktop(literal_dir, "fm.desktop")
        self.write_tool("xdg-mime", "#!/bin/sh\nprintf 'fm.desktop\\n'\n")
        self.write_tool("gio", """#!/bin/sh
printf 'gio %s\\n' "$*" >> "$LOG/gio.log"
exit 0
""")
        r = self.run_script("-flag", literal_dir)
        self.assertEqual(r.returncode, 0, r.stderr)
        dash_folder = self.tmp / "-flag"
        self.assertEqual((self.logs / "gio.log").read_text(encoding="utf-8").strip(),
                         f"gio launch {desktop} {dash_folder}")


if __name__ == "__main__":
    unittest.main()
