"""Model of Mission Control's capture-drain state machine, pinned to the real MissionControl.qml.

R6 bug (Branch mc-followups, vor dem Fix): openWithDrainGrace() stopped drainT while a reopen waited
out the capture grace. A close arriving in that window cancels the pending reopen (close() stops
reopenT) — and with drainT already stopped, nothing ever cleared captureDrain again: the overlay
stayed loaded, invisible (its surfaces are unmapped while it drains), until the next open.

The model walks the real transitions with the real constants, extracted from MissionControl.qml, so a
silent change of any of them is caught here (same pattern as the LauncherReadinessModelTest).
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QML = ROOT / "MacShell" / "MissionControl.qml"


def fn_body(qml: str, name: str, args: str) -> str:
    m = re.search(rf"function {name}\({args}\) \{{\n(.*?)\n    \}}", qml, re.S)
    if m is None:
        raise AssertionError(f"MissionControl.qml: function {name}() not found where expected")
    return m.group(1)


class Mc:
    """The drain-relevant slice of MissionControl.qml: captureDrain, drainT, reopenT, shown, open."""

    def __init__(self, drain_ms: int, grace_ms: int, defer_stops_drain: bool):
        self.drain_ms = drain_ms
        self.grace_ms = grace_ms
        self.stops = defer_stops_drain
        self.open = False
        self.progress = 0.0
        self.capture_drain = False
        self.drain_start = None
        self.drain_end = None
        self.reopen_at = None
        self.unloaded_at = None     # first moment the overlay's Loader went inactive (shown false, no input since)

    def shown(self) -> bool:
        return self.open or self.progress > 0 or self.capture_drain

    def start_drain(self, t: int) -> None:
        self.capture_drain = True
        self.drain_start = t
        self.drain_end = t + self.drain_ms     # startDrain() restarts drainT

    def open_(self, t: int) -> str:
        # openMission/openExpose: openWithDrainGrace first
        if self.capture_drain and t - self.drain_start < self.grace_ms:
            self.reopen_at = self.drain_start + self.grace_ms    # reopenT.interval = rem, rem = grace - age
            if self.stops:
                self.drain_end = None     # the R6 bug: nothing ever clears captureDrain again
            return "deferred"
        # endDrain() unloads (drainT stopped, captureDrain false), then the fresh open reloads
        if self.capture_drain:
            self.capture_drain = False
            self.drain_end = None
            self.unloaded_at = t
        self.open = True
        self.progress = 0.0
        return "open"

    def close(self, t: int) -> None:
        self.reopen_at = None     # close() stops reopenT and drops reopenAfter
        if self.shown() and not self.capture_drain and self.progress <= 0:
            self.start_drain(t)    # a close before the flight ever started drains right here
        self.open = False

    def flight_lands(self, t: int) -> None:
        # the close flight reaches 0: the FrameAnimation's startDrain()
        self.progress = 0.0
        self.start_drain(t)

    def run_until(self, t_end: int) -> None:
        # timers fire in time order; a close that canceled the reopen leaves only drainT (or nothing, pre-fix)
        while True:
            pending = [x for x in (self.reopen_at, self.drain_end) if x is not None]
            if not pending or min(pending) > t_end:
                return
            t = min(pending)
            if self.reopen_at == t:
                self.reopen_at = None
                self.open_(t)
            else:
                self.drain_end = None
                self.capture_drain = False
                if not self.shown() and self.unloaded_at is None:
                    self.unloaded_at = t


class MissionControlDrainModelTest(unittest.TestCase):
    def _source(self) -> dict:
        qml = QML.read_text()
        drain = re.search(r"Timer \{ id: drainT; interval: (\d+); onTriggered: root\.captureDrain = false \}", qml)
        self.assertIsNotNone(drain, "MissionControl.qml: drainT timer not found where expected")
        grace_body = fn_body(qml, "openWithDrainGrace", "key, f")
        grace = re.search(r"var rem = (\d+) - \(Date\.now\(\) - drainStartT\)", grace_body)
        self.assertIsNotNone(grace, "MissionControl.qml: openWithDrainGrace() grace not found")
        close_body = fn_body(qml, "close", "")
        return {
            "drain_ms": int(drain.group(1)),
            "grace_ms": int(grace.group(1)),
            "defer_stops_drain": "drainT.stop()" in grace_body,
            "close_body": close_body,
        }

    def _mc(self, src: dict) -> Mc:
        return Mc(src["drain_ms"], src["grace_ms"], src["defer_stops_drain"])

    @staticmethod
    def _settled_close(mc: Mc, t: int, flight_ms: int) -> int:
        """open, settled, close: the flight home ends the drain starts. Returns the drain start."""
        mc.open_(0)
        mc.progress = 1.0
        mc.close(t)
        mc.flight_lands(t + flight_ms)
        return mc.drain_start

    def test_source_pins(self):
        src = self._source()
        # a close cancels a reopen still waiting out the grace
        self.assertIn("reopenT.stop()", src["close_body"], "close() must cancel a pending grace reopen")
        self.assertIn("reopenAfter = null", src["close_body"])
        # a close before the flight ever started drains instead of unloading at once
        self.assertRegex(src["close_body"], r"progress <= 0 && progressVel === 0\) startDrain\(\)")
        # the drain outlasts the grace it exists to protect (the delegates are destroyed only after it)
        self.assertGreaterEqual(src["drain_ms"], src["grace_ms"])

    def test_defer_must_not_stop_the_drain_timer(self):
        # R6: openWithDrainGrace() stopping drainT left captureDrain stuck true after a close in the grace
        # wait — the overlay loaded and invisible until the next open. The behavioral tests below prove it.
        src = self._source()
        self.assertFalse(src["defer_stops_drain"],
                         "openWithDrainGrace() must not stop drainT: a close in the grace wait cancels the "
                         "reopen, and with drainT stopped nothing ever clears captureDrain")

    def test_close_in_the_grace_wait_unloads_anyway(self):
        src = self._source()
        for flight in (0, 173, 600):
            for d in (0, 1, 99, 249):
                for c in (1, 50, 200):
                    if d + c >= src["grace_ms"]:
                        continue     # the reopen would have fired first; that is the scene below
                    with self.subTest(flight=flight, defer=d, close=c):
                        mc = self._mc(src)
                        t0 = self._settled_close(mc, 100, flight)
                        self.assertEqual(mc.open_(t0 + d), "deferred")
                        mc.close(t0 + d + c)      # cancels the reopen while it waits
                        mc.run_until(t0 + src["drain_ms"] + 1)
                        self.assertFalse(mc.capture_drain, "captureDrain stuck true after a close in the grace wait")
                        self.assertIsNone(mc.reopen_at)
                        self.assertIsNotNone(mc.unloaded_at, "the overlay never unloaded")
                        self.assertLessEqual(mc.unloaded_at, t0 + src["drain_ms"] + 1)

    def test_early_reopen_keeps_the_capture_grace(self):
        # point 3 of the r5 review, unchanged by the R6 fix: the delegates are not unloaded sooner
        # than the capture grace after the drain began
        src = self._source()
        for d in (0, 1, 99, 249):
            with self.subTest(defer=d):
                mc = self._mc(src)
                t0 = self._settled_close(mc, 100, 250)
                self.assertEqual(mc.open_(t0 + d), "deferred")
                mc.run_until(t0 + src["grace_ms"])
                self.assertFalse(mc.capture_drain)
                self.assertIsNotNone(mc.unloaded_at)
                self.assertGreaterEqual(mc.unloaded_at - t0, src["grace_ms"])
                self.assertTrue(mc.open, "the deferred reopen opened")

    def test_reopen_past_the_grace_opens_at_once(self):
        src = self._source()
        mc = self._mc(src)
        t0 = self._settled_close(mc, 100, 250)
        self.assertEqual(mc.open_(t0 + src["grace_ms"] + 7), "open")
        self.assertFalse(mc.capture_drain)
        self.assertEqual(mc.unloaded_at, t0 + src["grace_ms"] + 7)


if __name__ == "__main__":
    unittest.main()
