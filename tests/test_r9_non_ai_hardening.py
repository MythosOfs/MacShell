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
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
APPMENU = ROOT / "MacShell" / "assets" / "appmenu-bridge.py"
DISCORD = ROOT / "MacShell" / "assets" / "mac-discord-ctl"
IPHONE_HID = ROOT / "MacShell" / "assets" / "mac-iphone-hid"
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
