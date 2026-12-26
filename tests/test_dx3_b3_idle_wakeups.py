"""Event-driven idle checks for mac-iphone-hid's watchdog and mac-earbuds-ctl's BlueZ listener."""
import importlib.machinery
import importlib.util
import os
import pathlib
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
IPHONE_HID = ASSETS / "mac-iphone-hid"
EARBUDS = ASSETS / "mac-earbuds-ctl"

WATCHDOG_START_WAIT_S = 1.0 if STRICT_TIMING else 10.0
WATCHDOG_JOIN_TIMEOUT_S = 1.0 if STRICT_TIMING else 5.0
WATCHDOG_FIRE_WAIT_S = 1.0 if STRICT_TIMING else 10.0


def load_module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


hid = load_module("mac_iphone_hid_dx3b3", IPHONE_HID)
earbuds = load_module("mac_earbuds_ctl_dx3b3", EARBUDS)


class _StopDaemon(BaseException):
    pass


class _CountingEvent(threading.Event):
    def __init__(self):
        super().__init__()
        self.waits = []

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return super().wait(timeout)


class WatchdogIdleTests(unittest.TestCase):
    def _fake_time(self):
        proxy = mock.Mock(wraps=time)
        proxy.sleep.side_effect = AssertionError("idle watchdog must not call time.sleep")
        return proxy

    def test_idle_watchdog_blocks_indefinitely_without_periodic_wakeups(self):
        class Capture:
            devices = []

            def emergency_ungrab(self):
                raise AssertionError("must not ungrab while idle")

        wd = hid.Watchdog(Capture(), limit=3.0, clock=time.monotonic)
        counter = _CountingEvent()
        wd.event = counter
        with mock.patch.object(hid, "time", self._fake_time()):
            wd.start()
            try:
                deadline = time.monotonic() + WATCHDOG_START_WAIT_S
                while not counter.waits and time.monotonic() < deadline:
                    time.sleep(0.005)
                time.sleep(0.1)
                self.assertTrue(wd.is_alive())
                self.assertEqual(counter.waits, [None], "idle watchdog must sleep unbounded in event.wait()")
            finally:
                wd.stop()
                wd.join(timeout=WATCHDOG_JOIN_TIMEOUT_S)
        self.assertFalse(wd.is_alive())

    def test_active_grab_still_fires_the_heartbeat_timeout(self):
        class Capture:
            def __init__(self):
                self.devices = [object()]
                self.ungrabbed = threading.Event()

            def emergency_ungrab(self):
                self.devices = []
                self.ungrabbed.set()

        capture = Capture()
        wd = hid.Watchdog(capture, limit=0.12, clock=time.monotonic)
        counter = _CountingEvent()
        wd.event = counter
        with mock.patch.object(hid, "time", self._fake_time()):
            wd.start()
            try:
                self.assertTrue(capture.ungrabbed.wait(timeout=WATCHDOG_FIRE_WAIT_S), "watchdog did not fire for an active grab")
                self.assertTrue(wd.fired)
                self.assertTrue(counter.waits and counter.waits[0] is not None)
                self.assertLessEqual(counter.waits[0], 0.12 + 1e-6, "watchdog slept past its heartbeat limit")
                if STRICT_TIMING:
                    self.assertGreater(counter.waits[0], 0.0)
                    self.assertLessEqual(counter.waits[0], 0.12)
            finally:
                wd.stop()
                wd.join(timeout=WATCHDOG_JOIN_TIMEOUT_S)
        self.assertFalse(wd.is_alive())

    def test_grab_start_and_stop_wake_the_watchdog_immediately(self):
        class Dev:
            fd = 7

            def active_keys(self):
                return False

            def grab(self):
                pass

            def ungrab(self):
                pass

            def close(self):
                pass

        class Forwarder:
            def release_all(self):
                pass

        dev = Dev()
        cap = hid.Capture(lambda: [dev], Forwarder(), lambda _ms, _fn: None, lambda _fd, _fn: object(),
                          lambda _handle: None, lambda: None, lambda _msg: None)
        wd = hid.Watchdog(cap, clock=time.monotonic)
        cap.wake = wd.wake
        wd.event.clear()
        cap.take()
        self.assertEqual(cap.devices, [dev])
        self.assertTrue(wd.event.is_set(), "grab start did not wake the watchdog")
        wd.event.clear()
        cap.give_back(now=True)
        self.assertEqual(cap.devices, [])
        self.assertTrue(wd.event.is_set(), "grab stop did not wake the watchdog")


class BridgeBeatWakeTests(unittest.TestCase):
    def test_beat_does_not_wake_an_idle_watchdog(self):
        class Capture:
            devices = []
            give_back_calls = []

            def give_back(self, now=False):
                self.give_back_calls.append(now)

        class Watchdog:
            fired = False
            wakes = 0

            def wake(self):
                self.wakes += 1

        bridge = hid.Bridge.__new__(hid.Bridge)
        bridge.capture = Capture()
        bridge.watchdog = Watchdog()
        with mock.patch.object(hid, "_reap_notify_procs"):
            bridge.beat()
            self.assertEqual(bridge.watchdog.wakes, 0, "idle 250 ms beat must not wake the watchdog thread")

            bridge.capture.devices = [object()]
            bridge.beat()
            self.assertEqual(bridge.watchdog.wakes, 1, "active grab must keep the heartbeat timeout refreshed")

            bridge.capture.devices = []
            bridge.watchdog.fired = True
            bridge.beat()
            self.assertEqual(bridge.watchdog.wakes, 2, "a fired watchdog must be woken to finish the release")
            self.assertFalse(bridge.watchdog.fired)
            self.assertEqual(bridge.capture.give_back_calls, [True])


class _FakeStdout:
    def __init__(self, fd):
        self._fd = fd
        self.closed = False

    def fileno(self):
        return self._fd

    def close(self):
        self.closed = True


class _FakeProc:
    def __init__(self, stdout):
        self.stdout = stdout
        self.rc = None
        self.terminate_calls = 0
        self.kill_calls = 0
        self.wait_calls = []

    def poll(self):
        return self.rc

    def terminate(self):
        self.terminate_calls += 1
        self.rc = 0

    def kill(self):
        self.kill_calls += 1
        self.rc = -9

    def wait(self, timeout=None):
        self.wait_calls.append(timeout)
        return self.rc if self.rc is not None else 0


class BlueZMonitorTests(unittest.TestCase):
    def test_monitor_reads_events_and_reaps_its_child_on_close(self):
        rfd, wfd = os.pipe()
        stdout = _FakeStdout(rfd)
        proc = _FakeProc(stdout)
        spawned = []

        def fake_popen(args, **kwargs):
            spawned.append((args, kwargs))
            return proc

        monitor = earbuds.BlueZMonitor(popen=fake_popen)
        try:
            with mock.patch.object(earbuds, "command_exists", return_value=True):
                self.assertTrue(monitor.start())
            self.assertEqual(len(spawned), 1)
            args, kwargs = spawned[0]
            self.assertEqual(args, earbuds.BlueZMonitor.CMD)
            self.assertIn("monitor", args)
            self.assertEqual(args[-1], "org.bluez")
            self.assertIs(kwargs["stdout"], subprocess.PIPE)
            self.assertEqual(monitor.fileno(), rfd)

            os.write(wfd, b"Type=signal Interface=org.bluez.Device1\n")
            self.assertTrue(monitor.drain(), "monitor did not report the BlueZ signal")
            self.assertFalse(monitor.drain())
        finally:
            monitor.close()
            os.close(wfd)
        self.assertIsNone(monitor.proc)
        self.assertEqual(proc.terminate_calls, 1)
        self.assertTrue(proc.wait_calls)
        self.assertTrue(stdout.closed)


class BlueZDaemonEventTests(unittest.TestCase):
    def test_event_debounce_and_clean_exit_without_periodic_forks(self):
        created = []
        monitor_fd = 4242

        class FakeMonitor:
            def __init__(self):
                self.proc = None
                self.pending = False
                self.closed = False
                self.starts = 0
                created.append(self)

            def start(self):
                self.starts += 1
                return True

            def fileno(self):
                return monitor_fd

            def drain(self):
                if self.pending:
                    self.pending = False
                    return True
                return False

            def close(self):
                self.closed = True

        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "earbuds.sock")
            state_path = os.path.join(tmp, "earbuds-state.json")
            clock = {"t": 1000.0}
            polls = []
            waits = []
            injected = {"done": False}
            errors = []

            def fake_devices():
                polls.append(clock["t"])
                return []

            def fake_select(rlist, wlist, xlist, timeout=None):
                waits.append(timeout)
                step = timeout if timeout else 0.1
                target = clock["t"] + step
                if monitor_fd in rlist and not injected["done"] and clock["t"] < 1005.0 <= target:
                    clock["t"] = 1005.0
                    injected["done"] = True
                    created[0].pending = True
                    return [monitor_fd], [], []
                clock["t"] = target
                if clock["t"] > 1080.0:
                    raise _StopDaemon()
                return [], [], []

            def run():
                try:
                    earbuds.run_daemon()
                except _StopDaemon:
                    pass
                except BaseException as exc:        # noqa: BLE001
                    errors.append(exc)

            with mock.patch.object(earbuds, "RUNTIME_DIR", tmp), \
                    mock.patch.object(earbuds, "UNIX_SOCK_PATH", sock_path), \
                    mock.patch.object(earbuds, "STATE_PATH", state_path), \
                    mock.patch.object(earbuds, "BlueZMonitor", FakeMonitor), \
                    mock.patch.object(earbuds, "get_bt_audio_devices", side_effect=fake_devices), \
                    mock.patch.object(earbuds.socket, "AF_BLUETOOTH", 31, create=True), \
                    mock.patch.object(earbuds.select, "select", side_effect=fake_select), \
                    mock.patch.object(earbuds.time, "monotonic", lambda: clock["t"]), \
                    mock.patch.object(earbuds.signal, "signal"):
                thread = threading.Thread(target=run, daemon=True)
                thread.start()
                thread.join(timeout=10.0)

            self.assertFalse(thread.is_alive(), "daemon loop did not return")
            self.assertEqual(errors, [])
            self.assertEqual(len(created), 1, "BlueZ monitor must be started once per daemon")
            self.assertEqual(created[0].starts, 1)
            self.assertTrue(created[0].closed, "BlueZ monitor child was not cleaned up on exit")

            self.assertEqual(polls[0], 1000.0)
            self.assertEqual(waits[0], 60.0, "idle wait must be the 60 s fallback window")
            self.assertAlmostEqual(polls[1], 1005.25, places=2,
                                   msg=f"BlueZ event was not reconciled after the debounce: {polls}")
            self.assertAlmostEqual(waits[1], 0.25, places=2, msg=f"event debounce wait missing: {waits}")
            self.assertAlmostEqual(polls[2], 1065.25, places=2,
                                   msg=f"fallback reconcile did not resume at 60 s: {polls}")


if __name__ == "__main__":
    unittest.main()
