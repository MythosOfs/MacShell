"""Item 388: the pure parts of MacShell/assets/mac-iphone-hid: HID report encoding, the event -> report Forwarder
(escape combo, motion coalescing, release), Capture's grab/ungrab rules with fake devices, the watchdog, preflight."""
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "MacShell" / "assets" / "mac-iphone-hid"
_loader = importlib.machinery.SourceFileLoader("mac_iphone_hid", str(SCRIPT))
_spec = importlib.util.spec_from_loader("mac_iphone_hid", _loader)
hid = importlib.util.module_from_spec(_spec)
_loader.exec_module(hid)

EV_SYN, EV_KEY, EV_REL = hid.EV_SYN, hid.EV_KEY, hid.EV_REL
KEY_LEFTCTRL, KEY_LEFTALT, KEY_RIGHTALT, KEY_ESC, KEY_A, KEY_B = 29, 56, 100, 1, 30, 48
KEY_LEFTSHIFT, KEY_ENTER, KEY_F1 = 42, 28, 59


class Reports(unittest.TestCase):
    def test_mouse_report_bytes(self):
        self.assertEqual(hid.mouse_report(), bytes(5))
        self.assertEqual(hid.mouse_report(0x01, 5, -3, 1, -1), bytes([0x01, 5, 0xFD, 1, 0xFF]))
        # values beyond int8 clamp to +-127, extra button bits are dropped
        self.assertEqual(hid.mouse_report(0xFF, 500, -500, 0, 0), bytes([0x1F, 0x7F, 0x81, 0, 0]))

    def test_keyboard_report_bytes(self):
        self.assertEqual(hid.keyboard_report(), bytes(8))
        self.assertEqual(hid.keyboard_report(0x02, [0x04, 0x05]), bytes([0x02, 0, 0x04, 0x05, 0, 0, 0, 0]))
        # more than 6 keys: ErrorRollOver in every slot, modifiers kept
        self.assertEqual(hid.keyboard_report(0x01, list(range(4, 11))), bytes([0x01, 0] + [0x01] * 6))

    def test_keymap(self):
        self.assertEqual(hid.KEYMAP[KEY_A], 0x04)            # a
        self.assertEqual(hid.KEYMAP[44], 0x1D)               # z
        self.assertEqual(hid.KEYMAP[2], 0x1E)                # 1
        self.assertEqual(hid.KEYMAP[11], 0x27)               # 0
        self.assertEqual(hid.KEYMAP[KEY_ENTER], 0x28)
        self.assertEqual(hid.KEYMAP[KEY_ESC], 0x29)
        self.assertEqual(hid.KEYMAP[57], 0x2C)               # space
        self.assertEqual(hid.KEYMAP[58], 0x39)               # caps lock
        self.assertEqual(hid.KEYMAP[KEY_F1], 0x3A)
        self.assertEqual(hid.KEYMAP[88], 0x45)               # F12
        self.assertEqual(hid.KEYMAP[106], 0x4F)              # right
        self.assertEqual(hid.KEYMAP[103], 0x52)              # up
        self.assertEqual(hid.KEYMAP[86], 0x64)               # 102nd (ISO <>)
        self.assertEqual(hid.KEYMAP[183], 0x68)              # F13
        self.assertEqual(len(set(hid.KEYMAP.values())), len(hid.KEYMAP), "no two keys share a usage")
        self.assertFalse(set(hid.KEYMAP) & set(hid.MODIFIERS), "modifiers go to the modifier byte only")

    def test_report_map_declares_both_report_ids(self):
        rm = hid.REPORT_MAP
        self.assertIn(bytes([0x85, hid.MOUSE_ID]), rm)
        self.assertIn(bytes([0x85, hid.KEYBOARD_ID]), rm)
        self.assertEqual(rm.count(0xC0), 3, "mouse application + physical, keyboard application")


class Fwd:
    """A Forwarder with recorded reports and a manual scheduler."""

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


class Forwarding(unittest.TestCase):
    def test_keys_and_modifiers(self):
        f = Fwd()
        f.feed((EV_KEY, KEY_LEFTSHIFT, 1), (EV_KEY, KEY_A, 1), (EV_KEY, KEY_B, 1), (EV_KEY, KEY_A, 2),
               (EV_KEY, KEY_A, 0), (EV_KEY, KEY_LEFTSHIFT, 0), (EV_KEY, KEY_B, 0))
        self.assertEqual(f.keys, [
            bytes([0x02, 0, 0, 0, 0, 0, 0, 0]),
            bytes([0x02, 0, 0x04, 0, 0, 0, 0, 0]),
            bytes([0x02, 0, 0x04, 0x05, 0, 0, 0, 0]),       # autorepeat (value 2) sends nothing
            bytes([0x02, 0, 0x05, 0, 0, 0, 0, 0]),
            bytes([0x00, 0, 0x05, 0, 0, 0, 0, 0]),
            bytes(8),
        ])

    def test_unknown_key_sends_nothing(self):
        f = Fwd()
        f.feed((EV_KEY, 0x2FF, 1), (EV_KEY, 0x2FF, 0))
        self.assertEqual(f.keys, [])

    def test_ctrl_alt_esc_escapes_and_is_not_forwarded(self):
        for alt in (KEY_LEFTALT, KEY_RIGHTALT):
            f = Fwd()
            f.feed((EV_KEY, KEY_LEFTCTRL, 1), (EV_KEY, alt, 1), (EV_KEY, KEY_ESC, 1))
            self.assertEqual(f.escapes, 1)
            self.assertNotIn(0x29, b"".join(r[2:] for r in f.keys), "Esc must not reach the iPhone")
        f = Fwd()
        f.feed((EV_KEY, KEY_ESC, 1), (EV_KEY, KEY_ESC, 0))   # plain Esc is a normal key
        self.assertEqual(f.escapes, 0)
        self.assertEqual(f.keys[0][2], 0x29)

    def test_motion_is_coalesced_until_the_timer(self):
        f = Fwd()
        for _ in range(10):
            f.feed((EV_REL, hid.REL_X, 3), (EV_REL, hid.REL_Y, -2), (EV_SYN, 0, 0))
        self.assertEqual(f.mouse, [], "no report per event")
        self.assertEqual(len(f.timers), 1, "one pending flush")
        f.run_timers()
        self.assertEqual(f.mouse, [hid.mouse_report(0, 30, -20)])

    def test_large_motion_is_split_and_capped(self):
        f = Fwd()
        f.feed((EV_REL, hid.REL_X, 300), (EV_SYN, 0, 0))
        f.run_timers()
        self.assertEqual(f.mouse, [hid.mouse_report(0, 127), hid.mouse_report(0, 127), hid.mouse_report(0, 46)])
        f = Fwd()
        f.feed((EV_REL, hid.REL_X, 100000), (EV_SYN, 0, 0))
        f.run_timers()
        self.assertEqual(len(f.mouse), 4, "at most 4 reports per flush")
        self.assertEqual(len(f.timers), 1, "the rest waits for the next flush")
        while f.timers:
            f.run_timers()
        self.assertEqual(sum(r[1] for r in f.mouse), hid.Forwarder.MAX_PENDING, "a huge jump is capped")

    def test_wheel_and_pan(self):
        f = Fwd()
        f.feed((EV_REL, hid.REL_WHEEL, -1), (EV_REL, hid.REL_HWHEEL, 2), (EV_SYN, 0, 0))
        f.run_timers()
        self.assertEqual(f.mouse, [hid.mouse_report(0, 0, 0, -1, 2)])

    def test_button_change_is_sent_at_once_with_pending_motion(self):
        f = Fwd()
        f.feed((EV_REL, hid.REL_X, 4), (EV_SYN, 0, 0))
        f.feed((EV_KEY, hid.BTN_LEFT, 1), (EV_SYN, 0, 0))
        self.assertEqual(f.mouse, [hid.mouse_report(0x01, 4)])
        f.feed((EV_KEY, 0x111, 1), (EV_KEY, hid.BTN_LEFT, 0), (EV_SYN, 0, 0))
        self.assertEqual(f.mouse[-1], hid.mouse_report(0x02))
        self.assertEqual(f.keys, [], "mouse buttons never become key reports")

    def test_release_all_sends_empty_reports(self):
        f = Fwd()
        f.feed((EV_KEY, KEY_LEFTCTRL, 1), (EV_KEY, KEY_A, 1), (EV_KEY, hid.BTN_LEFT, 1), (EV_SYN, 0, 0))
        f.fw.release_all()
        self.assertEqual((f.keys[-1], f.mouse[-1]), (bytes(8), bytes(5)))
        f.feed((EV_KEY, KEY_B, 1))
        self.assertEqual(f.keys[-1], bytes([0, 0, 0x05, 0, 0, 0, 0, 0]), "nothing stays held after a release")


class FakeDev:
    def __init__(self, fd, held=(), grab_error=False):
        self.fd, self.held, self.grab_error = fd, list(held), grab_error
        self.grabbed = self.closed = False
        self.events = []

    def active_keys(self):
        return self.held

    def grab(self):
        if self.grab_error:
            raise OSError(16, "busy")
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False

    def close(self):
        self.closed = True

    def read(self):
        evs, self.events = self.events, []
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

        def watch(fd, fn):
            self.watches[fd] = fn
            return fd
        self.cap = hid.Capture(lambda: devs, self.f.fw, lambda ms, fn: self.timers.append(fn), watch,
                               lambda h: self.watches.pop(h), change, self.notes.append)

    def tick(self):
        """Runs every timer once; repeating ones (return True) stay queued."""
        self.timers = [fn for fn in self.timers if fn()]


class Capturing(unittest.TestCase):
    def test_grab_forward_and_give_back(self):
        kb, mouse = FakeDev(3), FakeDev(4)
        rig = CaptureRig([kb, mouse])
        rig.cap.take()
        self.assertTrue(kb.grabbed and mouse.grabbed and rig.cap.active)
        kb.events = [Ev(EV_KEY, KEY_A, 1)]
        rig.watches[3]()
        self.assertEqual(rig.f.keys[-1][2], 0x04)
        rig.cap.give_back()
        self.assertFalse(kb.grabbed or mouse.grabbed or rig.cap.active)
        self.assertTrue(kb.closed and mouse.closed)
        self.assertEqual(rig.f.keys[-1], bytes(8), "everything released on the iPhone first")
        self.assertEqual(rig.watches, {})
        self.assertIn("back on this PC", rig.notes[-1])

    def test_waits_for_held_keys_before_grabbing(self):
        kb = FakeDev(3, held=[28])        # Enter still down from launching the command
        rig = CaptureRig([kb])
        rig.cap.take()
        self.assertFalse(kb.grabbed)
        rig.tick()
        self.assertFalse(kb.grabbed)
        kb.held = []
        rig.tick()
        self.assertTrue(kb.grabbed)

    def test_gives_up_when_keys_stay_held(self):
        kb = FakeDev(3, held=[28])
        rig = CaptureRig([kb])
        rig.cap.take()
        for _ in range(hid.Capture.WAIT_TRIES + 1):
            rig.tick()
        self.assertFalse(kb.grabbed)
        self.assertTrue(kb.closed)
        self.assertFalse(rig.cap.busy)
        self.assertIn("Let go", rig.notes[-1])

    def test_ungrab_waits_for_the_escape_keys_to_be_released(self):
        kb = FakeDev(3)
        rig = CaptureRig([kb])
        rig.cap.take()
        kb.held = [KEY_LEFTCTRL, KEY_LEFTALT, KEY_ESC]
        rig.cap.give_back()
        self.assertTrue(kb.grabbed, "still grabbed while the combo is held, so the PC never sees half of it")
        self.assertFalse(rig.cap.active, "but nothing is forwarded any more")
        kb.held = []
        rig.tick()
        self.assertFalse(kb.grabbed)

    def test_ungrab_happens_even_if_a_key_stays_stuck(self):
        kb = FakeDev(3)
        rig = CaptureRig([kb])
        rig.cap.take()
        kb.held = [KEY_A]
        rig.cap.give_back()
        for _ in range(hid.Capture.RELEASE_TRIES + 1):
            rig.tick()
        self.assertFalse(kb.grabbed)

    def test_escape_combo_through_capture(self):
        kb = FakeDev(3)
        rig = CaptureRig([kb])
        rig.f.fw.on_escape = rig.cap.give_back
        rig.cap.take()
        kb.events = [Ev(EV_KEY, KEY_LEFTCTRL, 1), Ev(EV_KEY, KEY_LEFTALT, 1), Ev(EV_KEY, KEY_ESC, 1)]
        rig.watches[3]()
        self.assertFalse(kb.grabbed)

    def test_device_held_by_someone_else_is_skipped(self):
        kb, busy = FakeDev(3), FakeDev(4, grab_error=True)
        rig = CaptureRig([kb, busy])
        rig.cap.take()
        self.assertTrue(kb.grabbed)
        self.assertTrue(busy.closed)
        self.assertEqual(rig.cap.devices, [kb])

    def test_nothing_to_grab(self):
        rig = CaptureRig([FakeDev(3, grab_error=True)])
        rig.cap.take()
        self.assertFalse(rig.cap.active)
        self.assertIn("another program", rig.notes[-1])
        rig = CaptureRig([])
        rig.cap.take()
        self.assertIn("input group", rig.notes[-1])

    def test_unplugged_device_ungrabs(self):
        kb = FakeDev(3)
        rig = CaptureRig([kb])
        rig.cap.take()

        def gone():
            raise OSError(19, "No such device")
        kb.read = gone
        self.assertFalse(rig.watches[3]())
        self.assertFalse(kb.grabbed or rig.cap.active)

    def test_device_filters(self):
        self.assertTrue(hid.is_keyboard({EV_KEY: [KEY_ESC, KEY_A, 2]}))
        self.assertFalse(hid.is_keyboard({EV_KEY: [hid.BTN_LEFT, 114, 115]}))      # a volume-key device
        self.assertTrue(hid.is_mouse({EV_KEY: [hid.BTN_LEFT], EV_REL: [0, 1, 8]}))
        self.assertFalse(hid.is_mouse({EV_KEY: [hid.BTN_LEFT], EV_REL: [8]}))


class Watchdogging(unittest.TestCase):
    def test_ungrabs_when_the_loop_stalls(self):
        kb = FakeDev(3)
        rig = CaptureRig([kb])
        rig.cap.take()
        now = [100.0]
        wd = hid.Watchdog(rig.cap, limit=3.0, clock=lambda: now[0])
        now[0] += 2.0
        self.assertFalse(wd.check())
        self.assertTrue(kb.grabbed)
        now[0] += 2.0
        self.assertTrue(wd.check())
        self.assertFalse(kb.grabbed or rig.cap.active)

    def test_idle_without_grab(self):
        rig = CaptureRig([FakeDev(3)])
        now = [0.0]
        wd = hid.Watchdog(rig.cap, clock=lambda: now[0])
        now[0] = 100.0
        self.assertFalse(wd.check())


def adapter(powered=True, roles=("central", "peripheral"), le=True):
    ifaces = {"org.bluez.Adapter1": {"Powered": powered, **({"Roles": list(roles)} if roles is not None else {})}}
    if le:
        ifaces["org.bluez.GattManager1"] = {}
        ifaces["org.bluez.LEAdvertisingManager1"] = {}
    return ifaces


class Preflight(unittest.TestCase):
    def test_adapter_needs(self):
        self.assertEqual(hid.adapter_needs({}), ["adapter"])
        self.assertEqual(hid.adapter_needs({"/org/bluez/hci0": adapter()}), [])
        self.assertEqual(hid.adapter_needs({"/org/bluez/hci0": adapter(powered=False)}), ["powered"])
        self.assertEqual(hid.adapter_needs({"/org/bluez/hci0": adapter(roles=["central"])}), ["peripheral"])
        self.assertEqual(hid.adapter_needs({"/org/bluez/hci0": adapter(roles=None)}), [], "older BlueZ: no Roles")
        self.assertEqual(hid.adapter_needs({"/org/bluez/hci0": adapter(le=False)}), ["le"])
        # the best adapter counts
        self.assertEqual(hid.adapter_needs({"/org/bluez/hci0": adapter(le=False, powered=False),
                                            "/org/bluez/hci1": adapter()}), [])

    def test_preflight_codes(self):
        readable = [str(SCRIPT)]
        ok = hid.preflight(get_objects=lambda: {"/org/bluez/hci0": adapter()}, version=lambda: (5, 88),
                           input_paths=readable)
        base = [n for n, mod in (("python-dbus", hid.dbus), ("python-gobject", hid.GLib), ("python-evdev", hid.evdev))
                if mod is None]
        self.assertEqual(ok, base)
        self.assertEqual(hid.preflight(get_objects=lambda: {"/org/bluez/hci0": adapter()}, version=lambda: (5, 55),
                                       input_paths=readable), base + ["bluez-old"])
        self.assertEqual(hid.preflight(get_objects=lambda: {"/org/bluez/hci0": adapter()}, version=lambda: None,
                                       input_paths=["/nonexistent/event0"]), base + ["input"])

        def no_bus():
            raise RuntimeError("org.bluez not on the bus")
        self.assertEqual(hid.preflight(get_objects=no_bus, version=lambda: (5, 88), input_paths=readable),
                         base + ["bluetoothd"])


if __name__ == "__main__":
    unittest.main()
