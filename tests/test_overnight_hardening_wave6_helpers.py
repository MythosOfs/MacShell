"""Wave 6: edge cases of untouched helpers: mac-iphone-hid (escape chord order, D-Bus Boolean
answers, pairing cleanup, stale ungrab timer) and scripts/gate/instrument.py argument/path errors."""
import importlib.machinery
import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
HID = ROOT / "MacShell" / "assets" / "mac-iphone-hid"
INSTRUMENT = ROOT / "scripts" / "gate" / "instrument.py"
_loader = importlib.machinery.SourceFileLoader("mac_iphone_hid_w6", str(HID))
_spec = importlib.util.spec_from_loader("mac_iphone_hid_w6", _loader)
hid = importlib.util.module_from_spec(_spec)
_loader.exec_module(hid)

EV_SYN, EV_KEY, EV_REL = hid.EV_SYN, hid.EV_KEY, hid.EV_REL
KEY_ESC, KEY_A, KEY_LEFTCTRL, KEY_LEFTALT = hid.KEY_ESC, hid.KEY_A, hid.KEY_LEFTCTRL, hid.KEY_LEFTALT


class Fwd:
    def __init__(self):
        self.mouse, self.keys, self.escapes, self.timers = [], [], 0, []

        def esc():
            self.escapes += 1
        self.fw = hid.Forwarder(self.mouse.append, self.keys.append, esc, lambda ms, fn: self.timers.append(fn))

    def feed(self, *events):
        for e in events:
            self.fw.feed(*e)

    def run_timers(self):
        timers, self.timers = self.timers, []
        for fn in timers:
            fn()


class EscapeChordOrder(unittest.TestCase):
    def test_chord_fires_when_modifiers_are_pressed_after_esc(self):
        f = Fwd()
        f.feed((EV_KEY, KEY_ESC, 1), (EV_KEY, KEY_LEFTCTRL, 1), (EV_KEY, KEY_LEFTALT, 1))
        self.assertEqual(f.escapes, 1)
        f.feed((EV_KEY, KEY_LEFTCTRL, 0), (EV_KEY, KEY_LEFTCTRL, 1))
        self.assertEqual(f.escapes, 2, "a released and pressed chord fires once more")


class FakeDev:
    def __init__(self, fd, held=()):
        self.fd, self.held, self.grabbed, self.closed = fd, list(held), False, False

    def active_keys(self):
        return self.held

    def grab(self):
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False

    def close(self):
        self.closed = True

    def read(self):
        evs, self.events = getattr(self, "events", []), []
        return evs


class Ev:
    def __init__(self, t, c, v):
        self.type, self.code, self.value = t, c, v


class CaptureRig:
    def __init__(self, devs):
        self.f = Fwd()
        self.timers, self.watches, self.notes, self.changes = [], {}, [], 0

        def change():
            self.changes += 1
        self.cap = hid.Capture(lambda: devs, self.f.fw, lambda ms, fn: self.timers.append(fn),
                               lambda fd, fn: self.watches.setdefault(fd, fn) or fd,
                               lambda h: self.watches.pop(h, None), change, self.notes.append)

    def tick(self):
        self.timers = [fn for fn in self.timers if fn()]


class StaleUngrabTimer(unittest.TestCase):
    def test_forced_ungrab_does_not_notify_again_when_the_old_timer_fires(self):
        kb = FakeDev(3)
        rig = CaptureRig([kb])
        rig.cap.take()
        kb.held = [KEY_A]
        rig.cap.give_back()
        rig.cap.give_back(now=True)
        changes, notes = rig.changes, list(rig.notes)
        rig.tick()
        self.assertEqual(rig.changes, changes)
        self.assertEqual(rig.notes, notes)

    def test_escape_chord_works_in_a_second_capture_session_after_mouse_use(self):
        kb = FakeDev(3)
        rig = CaptureRig([kb])

        def escape():
            rig.f.escapes += 1
            rig.cap.give_back()
        rig.f.fw.on_escape = escape
        chord = [Ev(EV_KEY, KEY_LEFTCTRL, 1), Ev(EV_KEY, KEY_LEFTALT, 1), Ev(EV_KEY, KEY_ESC, 1)]
        mouse = [Ev(EV_KEY, hid.BTN_LEFT, 1), Ev(EV_SYN, 0, 0),
                 Ev(EV_KEY, hid.BTN_LEFT, 0), Ev(EV_SYN, 0, 0)]
        rig.cap.take()
        kb.events = mouse
        rig.watches[3]()
        kb.events = list(chord)
        rig.watches[3]()
        self.assertEqual(rig.f.escapes, 1)
        self.assertFalse(kb.grabbed)
        rig.cap.take()
        self.assertTrue(kb.grabbed)
        kb.events = mouse
        rig.watches[3]()
        kb.events = list(chord)
        rig.watches[3]()
        self.assertEqual(rig.f.escapes, 2)
        self.assertFalse(kb.grabbed, "the second Ctrl+Alt+Esc must release the new grab")


class PairingCleanup(unittest.TestCase):
    def make_bridge(self):
        b = hid.Bridge.__new__(hid.Bridge)
        b.pair_timer = None
        b.pairing = True
        b.passkey, b.passkey_device = "123456", "/org/bluez/hci0/dev_1"
        b.restore_pairable = True
        b.stopping = False
        b.adv = SimpleNamespace(discoverable=True)
        b.agent = SimpleNamespace(PATH="/org/macshell/iphonehid/agent")
        b.readvertise = lambda: None
        b.write_state = lambda: None
        return b

    def test_pairable_is_restored_even_if_unregistering_the_agent_fails(self):
        b = self.make_bridge()
        base = hid.dbus
        exc = base.DBusException if base is not None else type("DBusException", (Exception,), {})
        sets = []

        class Props:
            def Set(self, iface, key, value):
                sets.append((iface, key, value))

        class Agents:
            def UnregisterAgent(self, path):
                raise exc("agent gone")
        b.adapter_props, b.agents = Props(), Agents()
        shim = SimpleNamespace(DBusException=exc, ObjectPath=lambda p: p,
                               Boolean=getattr(base, "Boolean", bool))
        with mock.patch.object(hid, "dbus", shim):
            hid.Bridge.end_pairing(b)
        self.assertEqual(sets, [("org.bluez.Adapter1", "Pairable", False)])
        self.assertFalse(b.restore_pairable)


class DbusBooleanAnswers(unittest.TestCase):
    def foreign_bool(self, value):
        base = hid.dbus
        if base is not None and hasattr(base, "Boolean"):
            return base.Boolean(value)

        class B:
            def __init__(self, v):
                self.v = v

            def __bool__(self):
                return self.v

            def __eq__(self, other):
                return self.v == other
        return B(value)

    def shim(self, interface):
        base = hid.dbus
        exc = base.DBusException if base is not None else type("DBusException", (Exception,), {})
        return SimpleNamespace(DBusException=exc, ObjectPath=lambda p: p,
                               Boolean=getattr(base, "Boolean", bool), Interface=interface)

    def test_disconnect_with_dbus_boolean_triggers_link_recheck(self):
        false = self.foreign_bool(False)
        self.assertIsNot(false, False)
        calls = []

        class Om:
            def GetManagedObjects(self, reply_handler=None, error_handler=None):
                reply_handler({})

        class Bus:
            def get_object(self, service, path):
                return Om()

        class App:
            linked = True

            def __init__(self):
                self.unlinked = 0

            def unlink(self):
                self.unlinked += 1
                self.linked = False

        b = hid.Bridge.__new__(hid.Bridge)
        b.adapter, b.app, b.bus = "/org/bluez/hci0", App(), Bus()
        b.link_changed = lambda: calls.append(1)
        with mock.patch.object(hid, "dbus", self.shim(lambda obj, name: obj)):
            hid.Bridge.device_changed(b, "org.bluez.Device1", {"Connected": false}, [],
                                      path="/org/bluez/hci0/dev_1")
        self.assertEqual(b.app.unlinked, 1)
        self.assertEqual(calls, [1])

    def test_pairing_with_dbus_boolean_marks_device_trusted(self):
        true = self.foreign_bool(True)
        self.assertIsNot(true, True)
        path = "/org/bluez/hci0/dev_1"
        sets, ends = [], []
        props = SimpleNamespace(Set=lambda *a, **k: sets.append((a, k)))

        class Bus:
            def get_object(self, service, p):
                return props
        b = hid.Bridge.__new__(hid.Bridge)
        b.adapter, b.bus = "/org/bluez/hci0", Bus()
        b.pairing, b.passkey, b.passkey_device = True, "123456", path
        b.show_passkey = lambda *a: None
        b.end_pairing = lambda: ends.append(1)
        with mock.patch.object(hid, "dbus", self.shim(lambda obj, name: obj)), \
                mock.patch.object(hid, "notify", lambda text: None):
            hid.Bridge.device_changed(b, "org.bluez.Device1", {"Paired": true}, [], path=path)
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0][0][:3], ("org.bluez.Device1", "Trusted", True))
        self.assertEqual(ends, [1])


class InstrumentCli(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(INSTRUMENT), *args], capture_output=True, text=True, timeout=15)

    def test_missing_argument_is_a_clean_usage_error(self):
        r = self.run_cli()
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("usage", r.stderr.lower())

    def test_missing_file_is_a_clean_error(self):
        r = self.run_cli(str(ROOT / "nonexistent-DockGlass.qml"))
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("nonexistent-DockGlass.qml", r.stderr)


if __name__ == "__main__":
    unittest.main()
