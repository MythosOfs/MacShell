"""Targeted regressions for DX3-B4 fork reduction in recent-files.sh, mac-discord-ctl and appmenu-bridge.py."""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parent.parent
RECENT_TIMEOUT_S = 20 if STRICT_TIMING else 60
PARALLEL_DELAY_S = "0.4" if STRICT_TIMING else "1.0"
ASSETS = ROOT / "MacShell" / "assets"
RECENT = ASSETS / "recent-files.sh"
DISCORD = ASSETS / "mac-discord-ctl"
BRIDGE = ASSETS / "appmenu-bridge.py"


def load_module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class RecentFilesTests(unittest.TestCase):
    def test_user_dirs_file_is_read_once_without_xdg_user_dir_forks(self):
        with tempfile.TemporaryDirectory(prefix="dx3b4-rec-") as td:
            tmp = pathlib.Path(td)
            home = tmp / "home"
            home.mkdir()
            custom = home / "My Docs"
            custom.mkdir()
            target = custom / "note.txt"
            target.write_text("x", encoding="utf-8")
            cfg = tmp / "cfg"
            cfg.mkdir()
            (cfg / "user-dirs.dirs").write_text(
                'XDG_DOCUMENTS_DIR="$HOME/My Docs"\n'
                'XDG_DOWNLOAD_DIR="$HOME/O\'Brien \\"Stuff\\""\n',
                encoding="utf-8",
            )
            quoted = home / "O'Brien \"Stuff\""
            quoted.mkdir()
            (quoted / "quote.txt").write_text("x", encoding="utf-8")
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            xdg_log = tmp / "xdg.log"
            xdg = bin_dir / "xdg-user-dir"
            xdg.write_text(f'#!/bin/sh\necho "$1" >> "{xdg_log}"\n', encoding="utf-8")
            xdg.chmod(0o755)
            env = {
                "PATH": f"{bin_dir}:/usr/bin:/bin",
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(cfg),
                "XDG_DATA_HOME": str(tmp / "data"),
                "TZ": "UTC",
            }
            r = subprocess.run(["bash", str(RECENT), "40"], env=env, capture_output=True, text=True, timeout=RECENT_TIMEOUT_S)
            self.assertEqual(r.returncode, 0, r.stderr)
            paths = [line.split("\t", 2)[2] for line in r.stdout.splitlines() if line.count("\t") == 2]
            self.assertIn(str(target), paths)
            self.assertIn(str(quoted / "quote.txt"), paths)
            self.assertFalse(xdg_log.exists(), "xdg-user-dir must not be forked per key")

    def test_xbel_paths_with_spaces_quotes_and_percent_escapes(self):
        with tempfile.TemporaryDirectory(prefix="dx3b4-xbel-") as td:
            home = pathlib.Path(td)
            outside = home / "outside"
            outside.mkdir()
            files = [outside / "Tom & Jerry.txt", outside / "quote ' and \"x\".txt", outside / "a b%c.txt"]
            for p in files:
                p.write_text("x", encoding="utf-8")
            data = home / "data"
            data.mkdir()
            rows = "".join(
                f'<bookmark href="file://{str(p).replace("&", "&amp;").replace(chr(34), "&quot;").replace("%", "%25").replace(" ", "%20")}"'
                f' visited="2026-01-02T03:04:05Z">\n'
                for p in files
            )
            (data / "recently-used.xbel").write_text("<xbel>\n" + rows + "</xbel>\n", encoding="utf-8")
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(home),
                "XDG_DATA_HOME": str(data),
                "TZ": "UTC",
            }
            r = subprocess.run(["bash", str(RECENT), "40"], env=env, capture_output=True, text=True, timeout=RECENT_TIMEOUT_S)
            self.assertEqual(r.returncode, 0, r.stderr)
            paths = [line.split("\t", 2)[2] for line in r.stdout.splitlines() if line.count("\t") == 2]
            for p in files:
                self.assertIn(str(p), paths)


class AppMenuOwnerPidTests(unittest.TestCase):
    def setUp(self):
        self.bridge = load_module("appmenu_bridge_dx3b4", BRIDGE)

    def test_sender_pid_on_x11_skips_xprop_fork(self):
        pid = os.getpid()
        with mock.patch.object(self.bridge, "_pid_is_x11_client", return_value=True), \
             mock.patch.object(self.bridge, "find_program") as find_program, \
             mock.patch.object(self.bridge.subprocess, "run") as run:
            self.assertEqual(self.bridge.window_owner_pid(0x1234, sender_pid=pid), pid)
            find_program.assert_not_called()
            run.assert_not_called()

    def test_falls_back_to_xprop_without_usable_dbus_pid(self):
        fake = mock.Mock(stdout="_NET_WM_PID(CARDINAL) = 4242\n")
        with mock.patch.object(self.bridge, "_pid_is_x11_client", return_value=False), \
             mock.patch.object(self.bridge, "find_program", return_value="/usr/bin/xprop"), \
             mock.patch.object(self.bridge.subprocess, "run", return_value=fake) as run:
            self.assertEqual(self.bridge.window_owner_pid(0x1234, sender_pid=0), 4242)
            self.assertTrue(run.called)


class DiscordParallelTests(unittest.TestCase):
    def setUp(self):
        self.discord = load_module("mac_discord_ctl_dx3b4", DISCORD)
        self._td = tempfile.TemporaryDirectory(prefix="dx3b4-disc-")
        self.addCleanup(self._td.cleanup)
        self.tmp = pathlib.Path(self._td.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        (self.tmp / "hypr.json").write_text("[]", encoding="utf-8")
        (self.tmp / "pw.json").write_text("[]", encoding="utf-8")

    def stub(self, name, body):
        p = self.bin / name
        p.write_text(f'#!/bin/sh\n{body}\n', encoding="utf-8")
        p.chmod(0o755)

    def make_stubs(self, hypr_rc=0, pgrep_rc=1, sleep=0):
        self.stub("hyprctl", f'echo "start hyprctl $(date +%s%N)" >> "{self.log}"\n'
                   f'cat "{self.tmp}/hypr.json"\necho "end hyprctl $(date +%s%N)" >> "{self.log}"')
        self.stub("pw-dump", f'echo "start pw-dump $(date +%s%N)" >> "{self.log}"\n'
                   f'cat "{self.tmp}/pw.json"\necho "end pw-dump $(date +%s%N)" >> "{self.log}"')
        self.stub("pgrep", f'echo pgrep >> "{self.log}"\n[ {pgrep_rc} -eq 0 ] && echo 123\nexit {pgrep_rc}')
        self.stub("wpctl", f'echo wpctl >> "{self.log}"\necho "Volume: 0.40"')

    def _env(self):
        return {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.tmp),
            "XDG_CACHE_HOME": str(self.tmp / "cache"),
        }

    def test_offline_skips_pw_dump(self):
        self.make_stubs(hypr_rc=0, pgrep_rc=1)
        with mock.patch.dict(os.environ, self._env(), clear=False), \
             mock.patch.object(self.discord, "_proc_discord_running", return_value=False):
            st = self.discord.get_status()
        self.assertEqual(st["channel"], "Offline")
        self.assertNotIn("pw-dump", self.log.read_text(encoding="utf-8"))

    def test_online_starts_hyprctl_and_pw_dump_in_parallel(self):
        clients = json.dumps([{"class": "vesktop", "title": "General | Server - Vesktop", "address": "0xab"}])
        (self.tmp / "hypr.json").write_text(clients, encoding="utf-8")
        self.make_stubs(pgrep_rc=0)
        self.stub("hyprctl", f'echo "start hyprctl $(date +%s%N)" >> "{self.log}"\n'
                   f'cat "{self.tmp}/hypr.json"\nsleep {PARALLEL_DELAY_S}\necho "end hyprctl $(date +%s%N)" >> "{self.log}"')
        self.stub("pw-dump", f'echo "start pw-dump $(date +%s%N)" >> "{self.log}"\n'
                   f'cat "{self.tmp}/pw.json"\nsleep {PARALLEL_DELAY_S}\necho "end pw-dump $(date +%s%N)" >> "{self.log}"')
        with mock.patch.dict(os.environ, self._env(), clear=False), \
             mock.patch.object(self.discord, "_proc_discord_running", return_value=True):
            st = self.discord.get_status()
        self.assertTrue(st["running"])
        events = {}
        for line in self.log.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[0] in ("start", "end"):
                events[(parts[0], parts[1])] = int(parts[2])
        self.assertIn(("start", "pw-dump"), events)
        self.assertLess(events[("start", "pw-dump")], events[("end", "hyprctl")],
                        "pw-dump must start while hyprctl is still running")

    def test_pgrep_detection_also_starts_pw_dump_in_parallel(self):
        clients = json.dumps([{"class": "vesktop", "title": "General | Server - Vesktop", "address": "0xab"}])
        (self.tmp / "hypr.json").write_text(clients, encoding="utf-8")
        self.make_stubs(pgrep_rc=0)
        self.stub("hyprctl", f'echo "start hyprctl $(date +%s%N)" >> "{self.log}"\n'
                   f'cat "{self.tmp}/hypr.json"\nsleep {PARALLEL_DELAY_S}\necho "end hyprctl $(date +%s%N)" >> "{self.log}"')
        self.stub("pw-dump", f'echo "start pw-dump $(date +%s%N)" >> "{self.log}"\n'
                   f'cat "{self.tmp}/pw.json"\nsleep {PARALLEL_DELAY_S}\necho "end pw-dump $(date +%s%N)" >> "{self.log}"')
        with mock.patch.dict(os.environ, self._env(), clear=False), \
             mock.patch.object(self.discord, "_proc_discord_running", return_value=False):
            st = self.discord.get_status()
        self.assertTrue(st["running"])
        events = {}
        for line in self.log.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[0] in ("start", "end"):
                events[(parts[0], parts[1])] = int(parts[2])
        self.assertIn(("start", "pw-dump"), events)
        self.assertLess(events[("start", "pw-dump")], events[("end", "hyprctl")])


if __name__ == "__main__":
    unittest.main()
