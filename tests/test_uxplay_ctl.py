"""Item 374: MacShell/assets/uxplay-ctl.sh against a mocked uxplay (start, stop, restart, missing binary, crash, pid reuse)."""
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING

CTL = Path(__file__).resolve().parent.parent / "MacShell" / "assets" / "uxplay-ctl.sh"

# Records its arguments, exits cleanly on SIGTERM. UXPLAY_MOCK_FAIL makes it die at once like a uxplay without avahi.
MOCK = """#!/bin/sh
echo "$*" >> "$MOCK_CALLS"
[ -n "$UXPLAY_MOCK_FAIL" ] && { echo "zeroconf: avahi not running" >&2; exit 1; }
trap 'exit 0' TERM
while :; do sleep 0.05; done
"""


class UxplayCtl(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bin = root / "bin"
        self.bin.mkdir()
        # only the tools the script needs, so the real /usr/bin/uxplay (if installed) stays out of sight
        for tool in ("bash", "sh", "cat", "id", "mkdir", "flock", "seq", "sleep", "rm", "tr", "cut", "tail", "setsid"):
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.run_dir = root / "run"
        self.run_dir.mkdir()
        self.calls = root / "calls"
        self.calls.write_text("")
        self.env = {"PATH": str(self.bin), "XDG_RUNTIME_DIR": str(self.run_dir),
                    "MOCK_CALLS": str(self.calls), "HOME": str(root), "MACSHELL_LOCK_TIMEOUT": "0.2"}
        self.pidf = self.run_dir / "macshell-uxplay" / "uxplay.pid"

    def tearDown(self):
        self.ctl("stop")
        self.tmp.cleanup()

    def install_mock(self):
        p = self.bin / "uxplay"
        p.write_text(MOCK)
        p.chmod(0o755)

    def ctl(self, *args, **env):
        r = subprocess.run([shutil.which("bash"), str(CTL), *args], env={**self.env, **env}, capture_output=True, text=True, timeout=20)
        return r.returncode, r.stdout.strip(), r.stderr.strip()

    def pid(self):
        return int(self.pidf.read_text())

    def alive(self, pid):
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except FileNotFoundError:
            return False
        return state != "Z"

    def test_missing_binary_reports_missing_without_crash(self):
        self.assertEqual(self.ctl("status"), (0, "missing", ""))
        rc, out, err = self.ctl("start", "Phone")
        self.assertEqual((rc, out), (1, "missing"))
        self.assertIn("not installed", err)
        self.assertFalse(self.pidf.exists())

    def test_start_stop_lifecycle(self):
        self.install_mock()
        self.assertEqual(self.ctl("status")[1], "stopped")
        rc, out, _ = self.ctl("start", "Leon's Mac", WAYLAND_DISPLAY="")
        self.assertEqual((rc, out), (0, "running"))
        pid = self.pid()
        self.assertTrue(self.alive(pid))
        self.assertEqual(self.calls.read_text().splitlines(), ["-n Leon's Mac -nh"])
        # own session, so a dying shell cannot take it down and its parent is not the shell
        self.assertEqual(os.getsid(pid), pid)
        # a second start is a no-op: no second receiver
        self.assertEqual(self.ctl("start", "Leon's Mac")[:2], (0, "running"))
        self.assertEqual(self.pid(), pid)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        self.assertEqual(self.ctl("stop")[:2], (0, "stopped"))
        deadline = time.time() + (3 if STRICT_TIMING else 30)
        while self.alive(pid) and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.alive(pid), "uxplay must be gone (not left running or as a zombie)")
        self.assertFalse(self.pidf.exists())

    def test_restart_uses_new_name(self):
        self.install_mock()
        self.ctl("start", "One")
        first = self.pid()
        self.assertEqual(self.ctl("restart", "Two")[:2], (0, "running"))
        self.assertNotEqual(self.pid(), first)
        self.assertEqual([c.split(" -nh")[0] for c in self.calls.read_text().splitlines()], ["-n One", "-n Two"])

    def test_empty_name_falls_back_to_hostname_and_control_chars_are_dropped(self):
        self.install_mock()
        self.ctl("start", "")
        host = Path("/proc/sys/kernel/hostname").read_text().strip()
        self.assertTrue(self.calls.read_text().startswith(f"-n {host} -nh"))
        self.ctl("restart", "a\x1b[31mb")
        self.assertIn("-n a[31mb -nh", self.calls.read_text())

    def test_crash_on_start_reports_error_and_leaves_no_pidfile(self):
        self.install_mock()
        rc, out, err = self.ctl("start", "Phone", UXPLAY_MOCK_FAIL="1")
        self.assertEqual((rc, out), (1, "stopped"))
        self.assertIn("avahi not running", err)
        self.assertFalse(self.pidf.exists())

    def test_stop_never_kills_a_process_that_reused_the_pid(self):
        self.install_mock()
        other = subprocess.Popen(["sleep", "30"])
        try:
            self.pidf.parent.mkdir(parents=True, exist_ok=True)
            self.pidf.write_text(f"{other.pid}\n")
            self.assertEqual(self.ctl("status")[1], "stopped")
            self.ctl("stop")
            self.assertIsNone(other.poll(), "an unrelated process must survive stop")
        finally:
            other.send_signal(signal.SIGKILL)
            other.wait()

    def test_busy_lock_still_reports_the_state(self):
        self.install_mock()
        lock_dir = self.run_dir / "macshell-uxplay"
        lock_dir.mkdir()
        holder = subprocess.Popen([shutil.which("flock"), str(lock_dir / "lock"), "sleep", "30"], start_new_session=True)
        try:
            deadline = time.time() + (0.3 if STRICT_TIMING else 30)
            while time.time() < deadline and subprocess.run(
                    [shutil.which("flock"), "-n", str(lock_dir / "lock"), "true"], capture_output=True).returncode == 0:
                time.sleep(0.02)
            self.assertNotEqual(subprocess.run(
                [shutil.which("flock"), "-n", str(lock_dir / "lock"), "true"], capture_output=True).returncode, 0,
                "flock holder never took the lock")
            rc, out, err = self.ctl("stop")
            self.assertEqual((rc, out), (1, "stopped"))
            self.assertIn("busy", err)
        finally:
            os.killpg(holder.pid, signal.SIGKILL)   # flock and its sleep, which holds the lock fd
            holder.wait()

    def test_decimal_lock_timeout_parses_under_a_comma_locale(self):
        """flock reads -w with the locale's decimal separator: 0.2 must not become exit 64 under de_DE."""
        if "de_DE" not in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout:
            self.skipTest("de_DE locale not installed")
        rc, _out, err = self.ctl("stop", LC_ALL="de_DE.UTF-8")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("busy", err)

    def test_waylandsink_chosen_under_wayland(self):
        self.install_mock()
        gst = self.bin / "gst-inspect-1.0"
        gst.write_text("#!/bin/sh\n[ \"$1\" = waylandsink ]\n")
        gst.chmod(0o755)
        self.ctl("start", "P", WAYLAND_DISPLAY="wayland-1")
        self.assertIn("-vs waylandsink", self.calls.read_text())


if __name__ == "__main__":
    unittest.main()
