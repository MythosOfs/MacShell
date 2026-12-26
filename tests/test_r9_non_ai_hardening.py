"""Regression tests for the non-AI daemon, bridge and installer hardening wave.

Each test pins one of the hardening fixes: signal handling in the menu/iPhone daemons,
symlink-safe state locks and PID files, the Discord shortcut allowlist, detached child
reaping, the Helium socket ownership checks and the shellcheck-clean shell callers.
"""
import importlib.machinery
import importlib.util
import os
import pathlib
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
APPMENU = ROOT / "MacShell" / "assets" / "appmenu-bridge.py"
DISCORD = ROOT / "MacShell" / "assets" / "mac-discord-ctl"
IPHONE_HID = ROOT / "MacShell" / "assets" / "mac-iphone-hid"
GREETER = ROOT / "MacGreeter" / "macshell-greeter"
NET_SH = ROOT / "MacGreeter" / "net.sh"
EARBUDS = ROOT / "MacShell" / "assets" / "mac-earbuds-ctl"
GENIE = ROOT / "contrib" / "genie" / "macshell-genie"
HELIUM = ROOT / "contrib" / "helium-tab-mixer" / "helium-audio-bridge.py"
INSTALL = ROOT / "install.sh"
MANAGE = ROOT / "contrib" / "quickshell-capture-fix" / "manage"

sys.dont_write_bytecode = True


def load_module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


discord = load_module("mac_discord_ctl_r9a4", DISCORD)
earbuds = load_module("mac_earbuds_ctl_r9a4", EARBUDS)
genie = load_module("macshell_genie_r9a4", GENIE)
helium = load_module("helium_audio_bridge_r9a4", HELIUM)


class AppmenuSignalTests(unittest.TestCase):
    def test_sigterm_quits_the_loop_and_is_ignored_during_cleanup(self):
        src = APPMENU.read_text(encoding="utf-8")
        self.assertIn("GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM", src)
        self.assertLess(src.index("unix_signal_add"), src.index("loop.run()"))
        finally_pos = src.index("finally:", src.index("loop.run()"))
        ignore_pos = src.index("signal.signal(signal.SIGTERM, signal.SIG_IGN)", finally_pos)
        self.assertLess(ignore_pos, src.index("Gio.bus_unown_name(own_id)", finally_pos))
        self.assertLess(ignore_pos, src.index("owner_pool.shutdown", finally_pos))


class IphoneHidSignalTests(unittest.TestCase):
    def test_cleanup_ignores_a_second_sigterm_before_bluez_teardown(self):
        src = IPHONE_HID.read_text(encoding="utf-8")
        run_pos = src.index("def run(self):")
        finally_pos = src.index("finally:", src.index("self.loop.run()", run_pos))
        ignore_pos = src.index("signal.signal(signal.SIGTERM, signal.SIG_IGN)", finally_pos)
        self.assertLess(ignore_pos, src.index("self.gatt.UnregisterApplication", finally_pos))
        self.assertLess(ignore_pos, src.index("os.unlink(self.state_path)", finally_pos))


class GreeterNetTests(unittest.TestCase):
    """The greeter status line must not trigger an active 802.11 scan, and must keep its exact output."""

    def _run(self, wifi_out, radio_out):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        bindir = tmp / "bin"
        bindir.mkdir()
        calls = tmp / "nmcli.calls"
        nmcli = bindir / "nmcli"
        nmcli.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$*\" >> {calls}\n"
            "case \"$*\" in\n"
            f"  *\"dev wifi\"*) printf '%b' \"{wifi_out}\" ;;\n"
            f"  *\"radio wifi\"*) printf '%s\\n' \"{radio_out}\" ;;\n"
            "  *TYPE,STATE*) printf 'ethernet:connected\\n' ;;\n"
            "esac\n", encoding="utf-8")
        nmcli.chmod(0o755)
        env = {"PATH": f"{bindir}:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"}
        proc = subprocess.run(["sh", str(NET_SH)], env=env, capture_output=True, text=True, timeout=30)
        return proc, calls

    def test_the_wifi_query_disables_the_active_rescan(self):
        proc, calls = self._run(r"yes:67\nno:33", "enabled")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.splitlines(), ["67", "eth"])
        wifi_calls = [line for line in calls.read_text(encoding="utf-8").splitlines() if "dev wifi" in line]
        self.assertEqual(len(wifi_calls), 1, "the status line still forks nmcli more than once")
        self.assertIn("--rescan no", wifi_calls[0])

    def test_a_disabled_radio_still_reports_minus_one(self):
        proc, _ = self._run("", "disabled")
        self.assertEqual(proc.stdout.splitlines(), ["-1", "eth"])


class GreeterLogGuardTests(unittest.TestCase):
    """macshell-greeter must never write through a planted log symlink and must cap the log at 64 KiB."""

    def _run(self, prepare):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        sys_dir = tmp / "sys"
        sys_dir.mkdir()
        (sys_dir / "hyprland.lua.in").write_text("cfg @SYS@ @KB_LAYOUT@ @KB_VARIANT@\n", encoding="utf-8")
        state = tmp / "state"
        (state / "state").mkdir(parents=True)
        prepare(tmp, state)
        script = GREETER.read_text(encoding="utf-8")
        script = script.replace("SYS=/usr/local/share/macshell-greeter", f"SYS={sys_dir}")
        script = script.replace("STATE=/var/lib/macshell-greeter", f"STATE={state}")
        runner = tmp / "macshell-greeter"
        runner.write_text(script, encoding="utf-8")
        runner.chmod(0o755)
        bindir = tmp / "bin"
        bindir.mkdir()
        hypr = bindir / "Hyprland"
        hypr.write_text("#!/bin/sh\n[ \"$1\" = --version ] && { echo 'Hyprland v0.56.1'; exit 0; }\n"
                        "echo hyprland-started\n", encoding="utf-8")
        hypr.chmod(0o755)
        runtime = tmp / "runtime"
        runtime.mkdir()
        env = {"PATH": f"{bindir}:/usr/bin:/bin", "XDG_RUNTIME_DIR": str(runtime),
               "LANG": "C", "LC_ALL": "C", "HOME": str(tmp)}
        proc = subprocess.run(["sh", str(runner)], env=env, capture_output=True, text=True, timeout=60)
        return proc, state / "state" / "hyprland.log"

    def test_a_symlinked_log_is_removed_without_touching_its_target(self):
        target = []

        def prepare(tmp, state):
            target_file = tmp / "foreign.log"
            target_file.write_text("keep\n", encoding="utf-8")
            target.append(target_file)
            os.symlink(target_file, state / "state" / "hyprland.log")

        proc, log = self._run(prepare)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(target[0].read_text(encoding="utf-8"), "keep\n", "the symlink target was written through")
        self.assertFalse(log.is_symlink())
        self.assertIn("hyprland-started", log.read_text(encoding="utf-8"))
        self.assertEqual(stat.S_IMODE(os.stat(log).st_mode) & 0o077, 0, "the log must not be group/world readable")

    def test_an_oversized_log_is_capped_at_64_kib(self):
        def prepare(tmp, state):
            (state / "state" / "hyprland.log").write_bytes(b"x\n" * 120000)

        proc, log = self._run(prepare)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = log.read_bytes()
        self.assertLessEqual(len(data), 65536 + 64, "the cap must run before the new Hyprland output is appended")
        self.assertTrue(data.endswith(b"hyprland-started\n"))
        self.assertEqual(stat.S_IMODE(os.stat(log).st_mode) & 0o077, 0)


class DiscordStateLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = self.tmp / "cache" / "macshell-discord-state.json"
        patcher = mock.patch.object(discord, "STATE_FILE", str(self.state))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_lock_file_is_0600_and_parent_is_0700(self):
        with discord._state_lock():
            st = os.stat(str(self.state) + ".lock")
            self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.state.parent).st_mode), 0o700)

    def test_symlinked_lock_is_refused(self):
        self.state.parent.mkdir(mode=0o700)
        target = self.tmp / "foreign"
        target.write_text("", encoding="utf-8")
        os.symlink(target, str(self.state) + ".lock")
        with self.assertRaises(OSError):
            with discord._state_lock():
                pass

    def test_shortcut_allowlist_rejects_lua_interpolation(self):
        calls = []
        with mock.patch.object(discord, "discord_address", return_value="0xabc123"), \
                mock.patch.object(discord, "run_cmd", side_effect=lambda args, **kw: calls.append(args) or ""):
            for bad in ('M" }); os.execute("x', "M D", "M-D", "", None, "M\n"):
                self.assertFalse(discord.send_discord_shortcut(bad))
            self.assertEqual(calls, [])
            self.assertTrue(discord.send_discord_shortcut("M"))
        self.assertEqual(len(calls), 1)
        self.assertIn('key = "M"', calls[0][2])

    def test_spawned_children_are_tracked_and_reaped(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        discord._detached_procs.clear()
        self.addCleanup(discord._detached_procs.clear)
        with mock.patch.object(discord.subprocess, "Popen", return_value=proc) as popen:
            self.assertIsNone(discord._spawn_detached(["discord"]))
        self.assertIn(proc, discord._detached_procs)
        popen.assert_called_once()
        proc.poll.return_value = 0
        discord._reap_detached()
        self.assertEqual(discord._detached_procs, [])


class EarbudsHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_bound_socket_inode_is_read_with_lstat(self):
        src = EARBUDS.read_text(encoding="utf-8")
        self.assertIn("os.lstat(UNIX_SOCK_PATH).st_ino", src)
        self.assertNotIn("os.stat(UNIX_SOCK_PATH)", src)

    def test_spatial_pid_symlink_is_not_unlinked(self):
        pid_path = self.tmp / "spatial.pid"
        target = self.tmp / "host-file"
        target.write_text("1", encoding="utf-8")
        os.symlink(target, pid_path)
        with mock.patch.object(earbuds, "SPATIAL_PID_FILE", str(pid_path)), \
                mock.patch.object(earbuds, "is_spatial_running", return_value=True), \
                mock.patch.object(earbuds, "spatial_pid", return_value=None), \
                mock.patch.object(earbuds, "command_exists", return_value=False):
            earbuds.set_spatial_360(False)
        self.assertTrue(pid_path.is_symlink())
        self.assertTrue(target.exists())

    def test_detached_children_are_tracked_and_reaped(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        earbuds._detached_procs.clear()
        self.addCleanup(earbuds._detached_procs.clear)
        with mock.patch.object(earbuds.subprocess, "Popen", return_value=proc) as popen:
            earbuds._spawn_detached(["sh", "-c", "true"])
        self.assertIn(proc, earbuds._detached_procs)
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        proc.poll.return_value = 1
        earbuds._reap_detached()
        self.assertEqual(earbuds._detached_procs, [])

    def test_samsung_spp_send_runs_in_the_detached_child_and_leaves_no_zombie(self):
        """The grandchild must really send, and the long-lived caller must reap the intermediate child."""
        if not hasattr(socket, "AF_BLUETOOTH"):
            self.skipTest("python built without AF_BLUETOOTH")
        real_socket = socket.socket
        marker = self.tmp / "sent"
        expected = (earbuds.build_samsung_spp_packet(0x88, bytes([0x01, 0x01, 0x22]))
                    + earbuds.build_samsung_spp_packet(0x60, b"\x01\x02\x03"))

        class FakeBt:
            def settimeout(self, _timeout):
                pass

            def connect(self, _address):
                pass

            def sendall(self, data):
                with open(marker, "ab") as fh:
                    fh.write(data)

            def close(self):
                pass

        def fake_socket(family=socket.AF_INET, type=socket.SOCK_STREAM, proto=0, *args, **kwargs):
            if family == socket.AF_BLUETOOTH:
                return FakeBt()
            return real_socket(family, type, proto, *args, **kwargs)

        with mock.patch.object(earbuds, "bt_hardware_ready", return_value=True), \
                mock.patch.object(earbuds.socket, "socket", new=fake_socket):
            earbuds.send_samsung_spp_async("AA:BB:CC:DD:EE:FF", 0x60, b"\x01\x02\x03")

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if marker.exists() and len(marker.read_bytes()) >= len(expected):
                break
            time.sleep(0.01)
        self.assertTrue(marker.exists(), "the detached child exited before it sent a packet")
        self.assertEqual(marker.read_bytes(), expected, "handshake and command packet were not transmitted")

        def zombie_children():
            zombies = []
            for entry in pathlib.Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    fields = (entry / "stat").read_text(encoding="utf-8", errors="replace").rsplit(")", 1)[1].split()
                except OSError:
                    continue
                if len(fields) > 1 and fields[0] == "Z" and int(fields[1]) == os.getpid():
                    zombies.append(entry.name)
            return zombies

        # only a short window: the send already happened, so a zombie would be visible right away
        deadline = time.monotonic() + 0.5
        zombies = zombie_children()
        while not zombies and time.monotonic() < deadline:
            time.sleep(0.02)
            zombies = zombie_children()
        self.assertEqual(zombies, [], "send_samsung_spp_async left a zombie in its caller")

    def test_ui_requests_are_answered_during_the_rfcomm_probe_sweep(self):
        """Nine dead channels at 1.2 s each used to freeze the UI socket for the whole sweep."""
        sock_path = self.tmp / "earbuds.sock"
        state_path = self.tmp / "earbuds-state.json"
        real_socket = socket.socket
        probe_started = threading.Event()
        stop = threading.Event()

        class FakeBt:
            def settimeout(self, _timeout):
                pass

            def connect(self, _address):
                probe_started.set()
                if stop.wait(0.3):
                    raise SystemExit(0)
                raise OSError("no link")

            def close(self):
                pass

        def fake_socket(family=socket.AF_INET, type=socket.SOCK_STREAM, proto=0, *args, **kwargs):
            if family == getattr(socket, "AF_BLUETOOTH", object()):
                return FakeBt()
            return real_socket(family, type, proto, *args, **kwargs)

        patcher = mock.patch.multiple(
            earbuds,
            STATE_PATH=str(state_path),
            UNIX_SOCK_PATH=str(sock_path),
            get_bt_audio_devices=mock.Mock(return_value=[{"connected": True, "name": "Galaxy Buds2",
                                                          "mac": "AA:BB:CC:DD:EE:FF"}]))

        def finish():
            stop.set()
            thread.join(5)

        with patcher, mock.patch.object(earbuds.socket, "socket", new=fake_socket), \
                mock.patch.object(earbuds.signal, "signal"):
            thread = threading.Thread(target=earbuds.run_daemon, daemon=True)
            thread.start()
            self.addCleanup(lambda: (stop.set(), thread.join(5)))
            self.assertTrue(probe_started.wait(5), "the daemon never started probing")
            client = real_socket(socket.AF_UNIX, socket.SOCK_STREAM)
            began = time.monotonic()
            try:
                client.settimeout(5)
                client.connect(str(sock_path))
                client.sendall(b"{\"action\": \"status\"}\n")
                ack = client.recv(16)
            finally:
                client.close()
            elapsed = time.monotonic() - began
            finish()
        self.assertEqual(ack.strip(), b"ERR")
        self.assertLess(elapsed, 2.0, "the UI request waited for the whole RFCOMM sweep")
        if STRICT_TIMING:
            self.assertLess(elapsed, 1.0, "the UI request waited for the whole RFCOMM sweep")
        self.assertFalse(thread.is_alive())


class GenieStateLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.runtime = self.tmp / "runtime"
        patcher = mock.patch.object(genie, "STATE", self.runtime / "macshell-genie.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_lock_is_owner_only_and_parent_is_0700(self):
        with genie.state_lock():
            lock = genie.STATE.with_suffix(".lock")
            self.assertEqual(stat.S_IMODE(os.stat(lock).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.runtime).st_mode), 0o700)

    def test_symlinked_lock_is_refused(self):
        self.runtime.mkdir()
        target = self.tmp / "foreign"
        target.write_text("", encoding="utf-8")
        os.symlink(target, genie.STATE.with_suffix(".lock"))
        with self.assertRaises(OSError):
            with genie.state_lock():
                pass


class HeliumSocketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _bound_socket(self, path):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
        self.addCleanup(srv.close)

    def test_symlinked_socket_path_is_refused(self):
        target = self.tmp / "target"
        target.write_text("", encoding="utf-8")
        path = self.tmp / "helium.sock"
        os.symlink(target, path)
        bridge = helium.Bridge(str(path), 0, 1)
        self.addCleanup(bridge.sel.close)
        with self.assertRaises(SystemExit):
            bridge.listen()
        self.assertTrue(path.is_symlink())

    def test_socket_owned_by_another_uid_is_refused(self):
        path = self.tmp / "helium.sock"
        self._bound_socket(path)
        bridge = helium.Bridge(str(path), 0, 1)
        self.addCleanup(bridge.sel.close)
        with mock.patch.object(helium.os, "getuid", return_value=os.getuid() + 1):
            with self.assertRaises(SystemExit):
                bridge.listen()
        self.assertTrue(path.exists())

    def test_own_stale_socket_is_replaced_and_removed_by_cleanup(self):
        path = self.tmp / "helium.sock"
        self._bound_socket(path)
        bridge = helium.Bridge(str(path), 0, 1)
        bridge.listen()
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode) & 0o777, 0o600)
        bridge.cleanup()
        self.assertFalse(path.exists())


class ShellcheckTests(unittest.TestCase):
    def test_shellcheck_warning_free_for_installer_and_manage(self):
        if shutil.which("shellcheck") is None:
            self.skipTest("shellcheck not installed")
        for script in (INSTALL, MANAGE):
            result = subprocess.run(["shellcheck", "-S", "warning", str(script)],
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_installer_destructive_calls_are_guarded(self):
        src = INSTALL.read_text(encoding="utf-8")
        self.assertIn('cp -Rf "$src/CMakeLists.txt"', src)
        self.assertIn('rm -rf "${stage:?}/sys/$f"', src)
        self.assertIn("local log before=0 _ up=0", src)
        self.assertIn("for _ in $(seq 1 50); do", src)


class ManageLockTests(unittest.TestCase):
    def test_symlinked_build_lock_is_refused_before_exec(self):
        home = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home, True)
        state = home / ".local" / "state" / "quickshell-capture-fix"
        state.mkdir(parents=True)
        target = home / "foreign"
        target.write_text("", encoding="utf-8")
        os.symlink(target, state / "build.lock")

        bin_dir = home / "bin"
        bin_dir.mkdir()
        stock = bin_dir / "quickshell"
        stock.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        stock.chmod(0o755)
        pacman = bin_dir / "pacman"
        pacman.write_text("#!/bin/sh\necho 'quickshell 1.0-1'\n", encoding="utf-8")
        pacman.chmod(0o755)

        env = dict(os.environ, HOME=str(home), PATH=f"{bin_dir}:{os.environ.get('PATH', '')}")
        result = subprocess.run(["bash", str(MANAGE), "refresh"], capture_output=True, text=True,
                                timeout=60, env=env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("symlinked build lock", result.stderr)
        self.assertTrue((state / "build.lock").is_symlink())


if __name__ == "__main__":
    unittest.main()
