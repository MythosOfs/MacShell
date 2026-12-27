"""Wave 10 hardening: edge cases in untouched tools and helper scripts.

Every test runs in a private temp HOME/PATH with stubbed binaries; nothing touches the live
desktop, Hyprland, greetd or /var/lib.
"""
from __future__ import annotations

import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
GENIE_LUA = ROOT / "contrib" / "genie" / "genie.lua"
RUN_GREETER = ROOT / "MacGreeter" / "run-greeter.sh"
GAMING = ROOT / "hypr-macshell" / "scripts" / "macshell-gaming.sh"
PHASE2C_FIX = ROOT / "tools" / "shell-ai-tiny" / "phase2c_fix.py"


def write_exe(path: pathlib.Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class GeniePluginGuardTest(unittest.TestCase):
    """genie.lua must not steal Super+M/Shift+M when hyprglass did not load."""

    def _binds(self, plugin_state: str) -> int:
        with tempfile.TemporaryDirectory(prefix="wave10-genie-") as td:
            base = pathlib.Path(td)
            home = base / "home"
            home.mkdir()
            if plugin_state != "missing":
                plugin = home / ".local" / "lib" / "hyprglass.so"
                plugin.parent.mkdir(parents=True)
                plugin.write_text("plugin", encoding="utf-8")
            if plugin_state == "ok":
                load = "function(path) assert(path ~= nil); return true end"
            elif plugin_state == "false":
                load = "function() return false end"
            else:
                load = "function() error('not loaded') end"
            harness = base / "harness.lua"
            harness.write_text(
                "local binds, configs = 0, 0\n"
                "hl = {\n"
                f"  plugin = {{ load = {load} }},\n"
                "  config = function() configs = configs + 1 end,\n"
                "  bind = function() binds = binds + 1 end,\n"
                "  dsp = { exec_cmd = function(cmd) return cmd end },\n"
                "}\n"
                "dofile(arg[1])\n"
                "print(binds .. ' ' .. configs)\n",
                encoding="utf-8",
            )
            env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
            r = subprocess.run(["lua", str(harness), str(GENIE_LUA)], env=env,
                               capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return int(r.stdout.split()[0])

    def test_missing_plugin_does_not_bind_keys(self) -> None:
        self.assertEqual(self._binds("missing"), 0)

    def test_failed_plugin_load_does_not_bind_keys(self) -> None:
        self.assertEqual(self._binds("false"), 0)

    def test_loaded_plugin_binds_minimize_and_restore(self) -> None:
        self.assertEqual(self._binds("ok"), 2)


class RunGreeterHardeningTest(unittest.TestCase):
    def _setup(self, td: pathlib.Path):
        sys_dir = td / "sys"
        sys_dir.mkdir()
        script = sys_dir / "run-greeter.sh"
        script.write_text(RUN_GREETER.read_text(encoding="utf-8"), encoding="utf-8")
        bin_dir = td / "bin"
        bin_dir.mkdir()
        state = td / "state"
        (state / "state").mkdir(parents=True)
        hypr_log = td / "hyprctl.log"
        write_exe(bin_dir / "qs", "#!/bin/sh\nprintf 'greeter-output\\n'\n")
        write_exe(bin_dir / "hyprctl", """#!/bin/sh
printf '%s\\n' "$*" >> "$HYPRCTL_LOG"
case "$2" in
    'hl.dsp.exit()') echo ok; exit 0 ;;
    exit) echo 'Invalid dispatcher'; exit 0 ;;
esac
exit 0
""")
        env = {
            "HOME": str(td / "home"),
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "MACGREETER_STATE": str(state),
            "HYPRCTL_LOG": str(hypr_log),
            "LC_ALL": "C",
        }
        return script, state, hypr_log, env

    def test_lua_exit_is_tried_before_the_legacy_dispatcher(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave10-greeter-") as td:
            script, _state, hypr_log, env = self._setup(pathlib.Path(td))
            r = subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            calls = hypr_log.read_text(encoding="utf-8").splitlines()
            self.assertIn("dispatch hl.dsp.exit()", calls)
            self.assertNotIn("dispatch exit", calls)

    def test_symlinked_greeter_log_is_replaced_and_created_private(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave10-greeter-log-") as td:
            base = pathlib.Path(td)
            script, state, _hypr_log, env = self._setup(base)
            target = base / "foreign.log"
            target.write_text("keep\n", encoding="utf-8")
            log = state / "state" / "greeter.log"
            log.symlink_to(target)
            r = subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(target.read_text(encoding="utf-8"), "keep\n",
                             "the symlink target was written through")
            self.assertFalse(log.is_symlink())
            self.assertIn("greeter-output", log.read_text(encoding="utf-8"))
            self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)


class GamingStateParseTest(unittest.TestCase):
    def test_state_without_trailing_newline_still_restores_profile_and_settings(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave10-gaming-") as td:
            base = pathlib.Path(td)
            home = base / "home"
            home.mkdir()
            bin_dir = base / "bin"
            bin_dir.mkdir()
            rt = base / "rt"
            rt.mkdir()
            calls = base / "power.log"
            write_exe(bin_dir / "hyprctl", """#!/bin/sh
case "$1" in
    eval) echo "ok" ;;
    getoption) echo "int: 1" ;;
esac
exit 0
""")
            write_exe(bin_dir / "powerprofilesctl",
                      f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{calls}"\n'
                      '[ "$1" = set ] && exit 0\n[ "$1" = get ] && echo balanced\nexit 0\n')
            (rt / "macshell-gaming.state").write_text(
                "blur=0\nshadow=0\nanim=0\nprofile=power-saver", encoding="utf-8")
            env = {"HOME": str(home), "PATH": f"{bin_dir}:/usr/bin:/bin",
                   "XDG_RUNTIME_DIR": str(rt), "LC_ALL": "C"}
            r = subprocess.run(["sh", str(GAMING), "off"], env=env,
                               capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(calls.is_file(), "power profile was not restored")
            self.assertIn("set power-saver", calls.read_text(encoding="utf-8"))
            self.assertFalse((rt / "macshell-gaming.state").exists())


class Phase2cFixCliTest(unittest.TestCase):
    def test_stats_out_creates_missing_parent_directories(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave10-phase2c-") as td:
            base = pathlib.Path(td)
            train = base / "base.jsonl"
            train.write_text('{"input":"hallo","output":"chat"}\n', encoding="utf-8")
            out = base / "out" / "train.jsonl"
            stats = base / "missing" / "deep" / "stats.json"
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            r = subprocess.run([
                sys.executable, "-I", "-B", str(PHASE2C_FIX),
                "--base-train", str(train), "--out", str(out), "--stats-out", str(stats),
                "--extra", "0", "--dnd", "0",
                "--repeat-chat", "0", "--repeat-multi", "0", "--repeat-dnd", "0",
            ], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(out.is_file())
            self.assertTrue(stats.is_file(), "stats file was not written into a missing directory")
            self.assertEqual(json.loads(stats.read_text(encoding="utf-8"))["out"], str(out))


if __name__ == "__main__":
    unittest.main()
