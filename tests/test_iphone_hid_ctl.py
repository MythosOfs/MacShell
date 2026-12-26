"""Item 388: MacShell/assets/iphone-hid-ctl.sh against a mocked mac-iphone-hid (start, stop, status, preflight needs,
signals, a bridge that dies or hangs on start, pid reuse, busy lock)."""
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING

CTL = Path(__file__).resolve().parent.parent / "MacShell" / "assets" / "iphone-hid-ctl.sh"

# Stands in for the bridge: `preflight` prints $MOCK_NEED, `run DIR NAME` writes the state file and logs the signals
# it gets. MOCK_FAIL: dies on start; MOCK_HANG: never says ready=1.
MOCK = r"""import os, signal, sys, time
calls = os.environ["MOCK_CALLS"]
def log(s):
    with open(calls, "a") as f:
        f.write(s + "\n")
if sys.argv[1] == "preflight":
    for n in os.environ.get("MOCK_NEED", "").split():
        print("need=" + n)
    sys.exit(0)
log("run " + " ".join(sys.argv[2:]))
if os.environ.get("MOCK_FAIL"):
    print("no LE advertising manager", file=sys.stderr)
    sys.exit(1)
state = os.path.join(sys.argv[2], "state")
capture = ["0"]
def write():
    ready = "" if os.environ.get("MOCK_HANG") else "ready=1\n"
    with open(state + ".tmp", "w") as f:
        f.write("link=connected\ncapture=%s\npairing=0\n%s" % (capture[0], ready))
    os.replace(state + ".tmp", state)
def on(sig, frame):
    log("signal " + signal.Signals(sig).name)
    if sig == signal.SIGUSR1: capture[0] = "1"
    if sig == signal.SIGUSR2: capture[0] = "0"
    if sig == signal.SIGTERM: log("stopped"); sys.exit(0)
    write()
for s in (signal.SIGUSR1, signal.SIGUSR2, signal.SIGHUP, signal.SIGTERM):
    signal.signal(s, on)
write()
while True:
    time.sleep(0.05)
"""


class IphoneHidCtl(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        # the script finds the bridge next to itself, so the copy runs the mock
        self.assets = root / "assets"
        self.assets.mkdir()
        self.ctl_path = self.assets / "iphone-hid-ctl.sh"
        shutil.copy(CTL, self.ctl_path)
        (self.assets / "mac-iphone-hid").write_text(MOCK)
        self.bin = root / "bin"
        self.bin.mkdir()
        for tool in ("bash", "sh", "cat", "id", "mkdir", "flock", "seq", "sleep", "rm", "tr", "cut", "tail", "setsid",
                     "grep", "python3", "dirname"):
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.run_dir = root / "run"
        self.run_dir.mkdir()
        self.calls = root / "calls"
        self.calls.write_text("")
        self.env = {"PATH": str(self.bin), "XDG_RUNTIME_DIR": str(self.run_dir), "MOCK_CALLS": str(self.calls),
                    "HOME": str(root), "MACSHELL_LOCK_TIMEOUT": "0.2"}
        self.dir = self.run_dir / "macshell-iphone-hid"
        self.pidf = self.dir / "bridge.pid"

    def tearDown(self):
        self.ctl("stop")
        self.tmp.cleanup()

    def ctl(self, *args, **env):
        r = subprocess.run([shutil.which("bash"), str(self.ctl_path), *args], env={**self.env, **env},
                           capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout.strip().splitlines(), r.stderr.strip()

    def alive(self, pid):
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except FileNotFoundError:
            return False
        return state != "Z"

    def wait_gone(self, pid):
        deadline = time.time() + (5 if STRICT_TIMING else 30)
        while self.alive(pid) and time.time() < deadline:
            time.sleep(0.05)
        return not self.alive(pid)

    def test_status_reports_missing_requirements_as_unavailable(self):
        self.assertEqual(self.ctl("status")[:2], (0, ["stopped"]))
        self.assertEqual(self.ctl("status", MOCK_NEED="input peripheral")[:2],
                         (0, ["need=input", "need=peripheral", "unavailable"]))

    def test_status_without_python(self):
        (self.bin / "python3").unlink()
        self.assertEqual(self.ctl("status")[:2], (0, ["need=python", "unavailable"]))
        rc, out, err = self.ctl("start")
        self.assertEqual((rc, out[-1]), (1, "unavailable"))
        self.assertIn("python3", err)

    def test_start_signals_stop_lifecycle(self):
        self.assertEqual(self.ctl("start", "Leon's PC")[:2], (0, ["link=connected", "capture=0", "pairing=0", "running"]))
        pid = int(self.pidf.read_text())
        self.assertEqual(os.getsid(pid), pid, "own session, so the shell going away cannot take it down")
        self.assertEqual(self.calls.read_text().splitlines(), [f"run {self.dir} Leon's PC"])
        # a second start keeps the one bridge
        self.assertEqual(self.ctl("start", "Other")[0], 0)
        self.assertEqual(int(self.pidf.read_text()), pid)
        # capture / release / pair are signals; the status that follows shows the bridge's answer
        rc, out, _ = self.ctl("capture")
        self.assertEqual((rc, out), (0, ["link=connected", "capture=1", "pairing=0", "running"]))
        self.assertEqual(self.ctl("release")[1][1], "capture=0")
        self.assertEqual(self.ctl("pair")[0], 0)
        self.assertEqual(self.ctl("stop")[:2], (0, ["stopped"]))
        self.assertTrue(self.wait_gone(pid), "the bridge must be gone, not left running or as a zombie")
        self.assertEqual(self.calls.read_text().splitlines()[1:],
                         ["signal SIGUSR1", "signal SIGUSR2", "signal SIGHUP", "signal SIGTERM", "stopped"])
        self.assertFalse(self.pidf.exists())
        self.assertFalse((self.dir / "state").exists())

    def test_signals_without_bridge_fail_cleanly(self):
        for cmd in ("capture", "release", "pair"):
            rc, out, err = self.ctl(cmd)
            self.assertEqual((rc, out), (1, ["stopped"]), cmd)
            self.assertIn("not running", err)

    def test_empty_name_falls_back_to_hostname_and_control_chars_are_dropped(self):
        self.ctl("start", "")
        host = Path("/proc/sys/kernel/hostname").read_text().strip()
        self.assertEqual(self.calls.read_text().splitlines(), [f"run {self.dir} {host}"])
        self.ctl("stop")
        self.ctl("start", "a\x1b[31mb")
        self.assertIn(f"run {self.dir} a[31mb", self.calls.read_text())

    def test_bridge_dying_on_start_reports_its_error(self):
        rc, out, err = self.ctl("start", "P", MOCK_FAIL="1")
        self.assertEqual((rc, out), (1, ["stopped"]))
        self.assertIn("no LE advertising manager", err)
        self.assertFalse(self.pidf.exists())

    def test_bridge_that_never_gets_ready_is_stopped(self):
        rc, out, err = self.ctl("start", "P", MOCK_HANG="1")
        self.assertEqual((rc, out), (1, ["stopped"]))
        self.assertIn("did not answer", err)
        self.assertEqual(self.calls.read_text().splitlines()[-1], "stopped")

    def test_stop_and_signals_never_hit_a_process_that_reused_the_pid(self):
        other = subprocess.Popen(["sleep", "30"])
        try:
            self.dir.mkdir()
            self.pidf.write_text(f"{other.pid}\n")
            self.assertEqual(self.ctl("status")[1], ["stopped"])
            self.ctl("capture")
            self.ctl("stop")
            self.assertIsNone(other.poll(), "an unrelated process must survive")
        finally:
            other.send_signal(signal.SIGKILL)
            other.wait()

    def test_busy_lock_still_reports_the_state(self):
        self.dir.mkdir()
        holder = subprocess.Popen([shutil.which("flock"), str(self.dir / "lock"), "sleep", "30"], start_new_session=True)
        try:
            deadline = time.time() + (0.3 if STRICT_TIMING else 30)
            while time.time() < deadline and subprocess.run(
                    [shutil.which("flock"), "-n", str(self.dir / "lock"), "true"], capture_output=True).returncode == 0:
                time.sleep(0.02)
            self.assertNotEqual(subprocess.run(
                [shutil.which("flock"), "-n", str(self.dir / "lock"), "true"], capture_output=True).returncode, 0,
                "flock holder never took the lock")
            rc, out, err = self.ctl("stop")
            self.assertEqual((rc, out), (1, ["stopped"]))
            self.assertIn("busy", err)
        finally:
            os.killpg(holder.pid, signal.SIGKILL)
            holder.wait()

    def test_decimal_lock_timeout_parses_under_a_comma_locale(self):
        """flock reads -w with the locale's decimal separator: 0.2 must not become exit 64 under de_DE."""
        if "de_DE" not in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout:
            self.skipTest("de_DE locale not installed")
        rc, _out, err = self.ctl("stop", LC_ALL="de_DE.UTF-8")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("busy", err)

    def test_unknown_command(self):
        self.assertEqual(self.ctl("frobnicate")[0], 2)


if __name__ == "__main__":
    unittest.main()
