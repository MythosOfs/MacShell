"""Item 1344: regression tests for remaining helper script bugs under MacShell/assets."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"


def write_exe(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def run_kill_group(cmd, *, env, timeout, input=None, **kwargs):
    if input is not None:
        kwargs['stdin'] = subprocess.PIPE
    proc = subprocess.Popen(cmd, env=env, start_new_session=True, **kwargs)
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = proc.communicate()
        raise AssertionError(f"command hung for {timeout}s: {cmd}\nstdout={out!r}\nstderr={err!r}")
    return proc.returncode, out, err


class SteamVpnStateFileTests(unittest.TestCase):
    def test_symlinked_state_file_loads_and_fifo_does_not_hang(self):
        with self.subTest(case="symlink to regular file"):
            tmp = Path(tempfile.mkdtemp(prefix="i1344-vpn-link-"))
            self.addCleanup(shutil.rmtree, tmp, True)
            home = tmp / "home"
            store = home / ".config" / "macshell" / "steam-vpn.json"
            store.parent.mkdir(parents=True)
            target = tmp / "dotfiles-steam-vpn.json"
            target.write_text(json.dumps({"games": {"730": "Counter-Strike 2"}}), encoding="utf-8")
            store.symlink_to(target)
            env = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "PATH": "/usr/bin:/bin"}
            rc, out, err = run_kill_group(
                [sys.executable, "-I", "-S", "-B", str(ASSETS / "steam-vpn.py"), "list"],
                env=env, timeout=3, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            self.assertEqual([(g["appid"], g["name"], g["enabled"]) for g in data["games"]],
                             [("730", "Counter-Strike 2", True)])
        with self.subTest(case="fifo does not block"):
            tmp = Path(tempfile.mkdtemp(prefix="i1344-vpn-fifo-"))
            self.addCleanup(shutil.rmtree, tmp, True)
            home = tmp / "home"
            store = home / ".config" / "macshell" / "steam-vpn.json"
            store.parent.mkdir(parents=True)
            os.mkfifo(store)
            env = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "PATH": "/usr/bin:/bin"}
            rc, out, err = run_kill_group(
                [sys.executable, "-I", "-S", "-B", str(ASSETS / "steam-vpn.py"), "list"],
                env=env, timeout=3, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            self.assertEqual((data["error"], data["games"]), ("no-steam", []))

    def test_fifo_state_file_does_not_hang_listing(self):
        tmp = Path(tempfile.mkdtemp(prefix="i1344-vpn-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        home = tmp / "home"
        store = home / ".config" / "macshell" / "steam-vpn.json"
        store.parent.mkdir(parents=True)
        os.mkfifo(store)
        env = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "PATH": "/usr/bin:/bin"}
        rc, out, err = run_kill_group(
            [sys.executable, "-I", "-S", "-B", str(ASSETS / "steam-vpn.py"), "list"],
            env=env, timeout=3, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual((data["error"], data["games"]), ("no-steam", []))


class OpenPathRelativeAppImageTests(unittest.TestCase):
    def test_relative_appimage_is_executed_after_chdir(self):
        tmp = Path(tempfile.mkdtemp(prefix="i1344-open-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        home = tmp / "home"
        app = home / "Applications" / "sub dir" / "Übung.AppImage"
        app.parent.mkdir(parents=True)
        app.write_text("#!/bin/sh\n", encoding="utf-8")
        app.chmod(0o755)
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        log = tmp / "setsid.log"
        write_exe(bin_dir / "setsid", """#!/bin/sh
last=""
for a in "$@"; do last=$a; done
if [ -e "$last" ]; then printf 'ok|%s\\n' "$last" >> "$LOG"; else printf 'missing|%s\\n' "$last" >> "$LOG"; fi
exit 0
""")
        env = {"HOME": str(home), "XDG_DATA_HOME": str(home / ".local/share"),
               "XDG_DATA_DIRS": "/usr/share", "PATH": f"{bin_dir}:/usr/bin:/bin", "LOG": str(log)}
        rc, _out, err = run_kill_group(
            ["bash", str(ASSETS / "open-path.sh"), "Applications/sub dir/Übung.AppImage"],
            env=env, timeout=5, cwd=str(home), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(rc, 0, err)
        self.assertTrue(log.read_text(encoding="utf-8").startswith("ok|"), log.read_text() if log.exists() else "")


class AppMenuBadCommandTests(unittest.TestCase):
    def test_bad_stdin_commands_do_not_wedge_the_bridge(self):
        dbus_run = shutil.which("dbus-run-session")
        if not dbus_run:
            self.skipTest("dbus-run-session not available")
        payload = (
            '[]\n'
            'null\n'
            '{"cmd":"query","pid":Infinity}\n'
            '{"cmd":"query","pid":true}\n'
            '{"cmd":"query","pid":4242}\n'
        )
        tmp = Path(tempfile.mkdtemp(prefix="i1344-appmenu-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        run_dir = tmp / "run"
        run_dir.mkdir(mode=0o700)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp),
               "XDG_RUNTIME_DIR": str(run_dir), "XDG_CONFIG_HOME": str(tmp / ".config"),
               "XDG_CACHE_HOME": str(tmp / ".cache")}
        rc, out, err = run_kill_group(
            [dbus_run, "--", sys.executable, "-I", str(ASSETS / "appmenu-bridge.py"), "watch"],
            env=env, timeout=5, input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(rc, 0, err)
        self.assertNotIn("Traceback", err)
        rows = [json.loads(line) for line in out.splitlines() if line.strip()]
        menus = [row for row in rows if row.get("type") == "menu"]
        self.assertTrue(any(m.get("pid") == 4242 for m in menus), rows)
        self.assertFalse(any(m.get("pid") == 1 for m in menus), rows)


class ControlScriptStateFileTests(unittest.TestCase):
    def test_fifo_pidfile_does_not_hang_status(self):
        for script_name, subdir, pid_name in (
            ("iphone-hid-ctl.sh", "macshell-iphone-hid", "bridge.pid"),
            ("uxplay-ctl.sh", "macshell-uxplay", "uxplay.pid"),
        ):
            with self.subTest(script=script_name):
                tmp = Path(tempfile.mkdtemp(prefix="i1344-ctl-"))
                self.addCleanup(shutil.rmtree, tmp, True)
                assets = tmp / "assets"
                assets.mkdir()
                ctl = assets / script_name
                shutil.copy(ASSETS / script_name, ctl)
                if script_name == "iphone-hid-ctl.sh":
                    write_exe(assets / "mac-iphone-hid", "import sys\nsys.exit(0)\n")
                run_dir = tmp / "run"
                run_dir.mkdir(mode=0o700)
                state_dir = run_dir / subdir
                state_dir.mkdir(mode=0o700)
                os.mkfifo(state_dir / pid_name)
                env = {"HOME": str(tmp), "XDG_RUNTIME_DIR": str(run_dir), "PATH": "/usr/bin:/bin",
                       "MACSHELL_LOCK_TIMEOUT": "0.2"}
                rc, out, err = run_kill_group(
                    ["bash", str(ctl), "status"], env=env, timeout=3,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                self.assertEqual(rc, 0, err)
                self.assertIn(out.strip(), ("stopped", "missing", "need=python\nunavailable"))


class RecordSubprocessTimeoutTests(unittest.TestCase):
    def test_hanging_wf_recorder_help_does_not_hang_recording_start(self):
        tmp = Path(tempfile.mkdtemp(prefix="i1344-rec-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        home = tmp / "home"
        home.mkdir()
        run_dir = tmp / "run"
        run_dir.mkdir(mode=0o700)
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        log = tmp / "wf.log"
        write_exe(bin_dir / "wf-recorder", """#!/bin/sh
case "$*" in
  *--help*) exec sleep 10 ;;
esac
printf '%s\\n' "$*" >> "$LOG"
exit 0
""")
        env = {"HOME": str(home), "XDG_RUNTIME_DIR": str(run_dir), "XDG_STATE_HOME": str(tmp / "state"),
               "PATH": f"{bin_dir}:/usr/bin:/bin", "LOG": str(log)}
        started = time.monotonic()
        rc, _out, err = run_kill_group(
            ["sh", str(ASSETS / "record.sh"), str(tmp / "out.mp4"), "", "", "0"],
            env=env, timeout=6, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("-f", log.read_text(encoding="utf-8"))
        self.assertLess(time.monotonic() - started, 5.5)


if __name__ == "__main__":
    unittest.main()
