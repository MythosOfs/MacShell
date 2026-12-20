"""Item 575 R7-Wave 5: non-AI script hardening and appmenu-bridge PID/timeout validation."""
import importlib.util
import os
import pathlib
import shutil
import stat
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "appmenu_bridge_r7", ROOT / "MacShell" / "assets" / "appmenu-bridge.py"
)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

CTLS = (
    ("iphone-hid-ctl.sh", "macshell-iphone-hid"),
    ("uxplay-ctl.sh", "macshell-uxplay"),
)


class ControlScriptSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        (self.assets / "mac-iphone-hid").write_text(
            "import sys\nif len(sys.argv) > 1 and sys.argv[1] == 'preflight': sys.exit(0)\n"
        )
        self.run_dir = self.root / "run"
        self.run_dir.mkdir(mode=0o700)
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.root),
            "XDG_RUNTIME_DIR": str(self.run_dir),
        }
        self.ctl_paths = {}
        for name, _subdir in CTLS:
            dst = self.assets / name
            shutil.copy(ROOT / "MacShell" / "assets" / name, dst)
            self.ctl_paths[name] = dst

    def tearDown(self):
        self.tmp.cleanup()

    def ctl(self, name, *args):
        return subprocess.run(
            ["bash", str(self.ctl_paths[name]), *args],
            env=self.env, capture_output=True, text=True, timeout=20,
        )

    def test_symlinked_lock_directory_is_rejected(self):
        for name, subdir in CTLS:
            with self.subTest(script=name):
                target = self.root / f"target-{name}"
                target.mkdir(mode=0o755)
                target.chmod(0o755)
                link = self.run_dir / subdir
                if link.exists() or link.is_symlink():
                    link.unlink() if link.is_symlink() else shutil.rmtree(link)
                link.symlink_to(target, target_is_directory=True)
                r = self.ctl(name, "stop")
                self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("unsafe", r.stderr.lower())
                self.assertFalse((target / "lock").exists())
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)
                link.unlink()

    def test_symlinked_lock_file_is_rejected(self):
        for name, subdir in CTLS:
            with self.subTest(script=name):
                d = self.run_dir / subdir
                d.mkdir(mode=0o700)
                victim = self.root / f"victim-{name}"
                victim.write_text("untouched")
                (d / "lock").symlink_to(victim)
                r = self.ctl(name, "stop")
                self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("unsafe", r.stderr.lower())
                self.assertEqual(victim.read_text(), "untouched")
                shutil.rmtree(d)

    def test_lock_directory_is_forced_to_0700(self):
        for name, subdir in CTLS:
            with self.subTest(script=name):
                d = self.run_dir / subdir
                d.mkdir(mode=0o755)
                d.chmod(0o755)
                r = self.ctl(name, "stop")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)
                shutil.rmtree(d)


class AppMenuBridgeHardeningTests(unittest.TestCase):
    def test_valid_pid_rejects_invalid_values(self):
        for bad in (0, -1, True, False, "123", None, 1.0):
            with self.subTest(pid=bad):
                self.assertFalse(bridge.valid_pid(bad))
        for good in (1, 4242):
            with self.subTest(pid=good):
                self.assertTrue(bridge.valid_pid(good))

    def test_window_owner_pid_uses_fixed_argv_and_bounded_timeout(self):
        fake = SimpleNamespace(stdout="_NET_WM_PID(CARDINAL) = 4242\n")
        with mock.patch.object(bridge, "find_program", return_value="/usr/bin/xprop"), \
             mock.patch.object(bridge.subprocess, "run", return_value=fake) as run:
            self.assertEqual(bridge.window_owner_pid(0x1234), 4242)
            args, kwargs = run.call_args
            self.assertIsInstance(args[0], list)
            self.assertFalse(kwargs.get("shell", False))
            self.assertIsNotNone(kwargs.get("timeout"))
            self.assertGreater(kwargs["timeout"], 0)
            self.assertLessEqual(kwargs["timeout"], 5)

    def test_window_owner_pid_handles_timeout(self):
        with mock.patch.object(bridge, "find_program", return_value="/usr/bin/xprop"), \
             mock.patch.object(bridge.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired(["xprop"], 0.3)):
            self.assertEqual(bridge.window_owner_pid(0x1234), 0)


if __name__ == "__main__":
    unittest.main()
