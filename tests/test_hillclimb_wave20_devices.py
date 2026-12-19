"""Wave 20 device daemons: atomic state writes, BlueZ agent policy, capture cancel, earbuds state merge,
Discord mic/deafen state handling and the single-resolution mic volume path."""
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ASSETS = Path(__file__).resolve().parent.parent / "MacShell" / "assets"
EV_SYN, EV_KEY, EV_REL = 0, 1, 2
KEY_A, KEY_ENTER = 30, 28


def load(name):
    path = ASSETS / name
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


hid = load("mac-iphone-hid")
earbuds = load("mac-earbuds-ctl")
discord = load("mac-discord-ctl")


class AtomicStateTests(unittest.TestCase):
    def test_earbuds_save_state_is_atomic_and_fsyncs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "earbuds-state.json")
            with mock.patch.object(earbuds, "STATE_PATH", path), \
                    mock.patch.object(earbuds.os, "fsync", wraps=os.fsync) as fsync:
                earbuds.save_state({"eqPreset": "Soft", "noiseControl": "anc"})
                self.assertEqual(fsync.call_count, 1)
            self.assertEqual(json.loads(Path(path).read_text()), {"eqPreset": "Soft", "noiseControl": "anc"})
            self.assertEqual(os.listdir(tmp), ["earbuds-state.json"], "no fixed temp file left behind")

    def test_iphone_write_state_is_atomic_and_fsyncs(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = object.__new__(hid.Bridge)
            bridge.state_path = os.path.join(tmp, "state")
            bridge.app = SimpleNamespace(linked=True)
            bridge.capture = SimpleNamespace(active=True)
            bridge.pairing = True
            bridge.ready = True
            bridge.passkey = "123456"
            with mock.patch.object(hid.os, "fsync", wraps=os.fsync) as fsync:
                bridge.write_state()
                self.assertEqual(fsync.call_count, 1)
            self.assertEqual(Path(bridge.state_path).read_text().splitlines(),
                             ["link=connected", "capture=1", "pairing=1", "ready=1", "passkey=123456"])
            self.assertEqual(os.listdir(tmp), ["state"])


class BluezAgentTests(unittest.TestCase):
    def test_agent_rejects_authorization_and_confirmation(self):
        if hid.dbus is None:
            self.skipTest("python-dbus missing")
        _, _, Agent = hid.build_dbus_objects()
        bridge = SimpleNamespace(pairing=True, show_passkey=mock.Mock())
        agent = object.__new__(Agent)
        agent.bridge = bridge
        with self.assertRaises(Exception):
            agent.RequestAuthorization("/org/bluez/hci0/dev_AA")
        with self.assertRaises(Exception):
            agent.RequestConfirmation("/org/bluez/hci0/dev_AA", 123456)
        self.assertEqual(bridge.show_passkey.call_count, 0)

    def test_trust_only_the_passkey_device(self):
        if hid.dbus is None:
            self.skipTest("python-dbus missing")
        bridge = object.__new__(hid.Bridge)
        bridge.adapter = "/org/bluez/hci0"
        bridge.pairing = True
        bridge.passkey = ""
        bridge.passkey_device = ""
        bridge.app = SimpleNamespace(linked=False)
        bridge.bus = SimpleNamespace(get_object=lambda *a: object())
        shown, ended, notes = [], [], []
        bridge.show_passkey = lambda code, device=None: (
            setattr(bridge, "passkey", code),
            setattr(bridge, "passkey_device", str(device) if code and device else ""),
            shown.append((code, device)))
        bridge.end_pairing = lambda: (ended.append(True), setattr(bridge, "pairing", False))[0]
        props = mock.Mock()
        with mock.patch.object(hid.dbus, "Interface", return_value=props), \
                mock.patch.object(hid, "notify", side_effect=notes.append):
            # no passkey was shown yet: a just-works pairing of another device must not be trusted
            bridge.device_changed("org.bluez.Device1", {"Paired": True}, [], path="/org/bluez/hci0/dev_BB")
            props.Set.assert_not_called()
            self.assertTrue(bridge.pairing)
            # passkey shown for AA; BB pairing event is still ignored
            bridge.show_passkey("654321", "/org/bluez/hci0/dev_AA")
            bridge.device_changed("org.bluez.Device1", {"Paired": True}, [], path="/org/bluez/hci0/dev_BB")
            props.Set.assert_not_called()
            # AA's Paired event is trusted once
            bridge.device_changed("org.bluez.Device1", {"Paired": True}, [], path="/org/bluez/hci0/dev_AA")
            props.Set.assert_called_once_with("org.bluez.Device1", "Trusted", True,
                                              reply_handler=mock.ANY, error_handler=mock.ANY)
            self.assertEqual(ended, [True])
            self.assertEqual(bridge.passkey_device, "")


class FakeDev:
    def __init__(self, fd, held=()):
        self.fd, self.held = fd, list(held)
        self.grabbed = self.closed = False

    def active_keys(self):
        return self.held

    def grab(self):
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False

    def close(self):
        self.closed = True


class CaptureCancelTests(unittest.TestCase):
    def rig(self, devs):
        timers = []
        watches = {}
        notes = []
        fw = SimpleNamespace(feed=lambda *a: None, release_all=lambda: None)
        timer_scheduler = lambda ms, fn: timers.append(fn)
        watch = lambda fd, fn: watches.setdefault(fd, fn) or fd
        cap = hid.Capture(lambda: devs, fw, timer_scheduler, watch, lambda h: watches.pop(h, None),
                          lambda: None, notes.append)
        return cap, timers, notes

    def tick(self, timers):
        timers[:] = [fn for fn in timers if fn()]

    def test_give_back_cancels_take_waiting_for_key_release(self):
        dev = FakeDev(3, held=[KEY_ENTER])
        cap, timers, _ = self.rig([dev])
        cap.take()
        self.assertTrue(cap.busy)
        self.assertFalse(dev.grabbed)
        cap.give_back()
        dev.held = []
        self.tick(timers)
        self.assertFalse(dev.grabbed, "cancelled take must never grab after give_back")
        self.assertTrue(dev.closed)
        self.assertFalse(cap.active)
        self.assertFalse(cap.busy)


class EarbudsStateTests(unittest.TestCase):
    def test_daemon_merge_keeps_concurrent_cli_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "earbuds-state.json")
            with mock.patch.object(earbuds, "STATE_PATH", path):
                earbuds.save_state(dict(earbuds.DEFAULT_STATE))
                cli = earbuds.load_state()
                cli["eqPreset"] = "Soft"
                cli["touchLock"] = True
                earbuds.save_state(cli)
                # daemon had loaded the old state earlier, then merges only what it changed
                earbuds.save_state_merged({"noiseControl": "ambient"})
                final = earbuds.load_state()
                self.assertEqual(final["noiseControl"], "ambient")
                self.assertEqual(final["eqPreset"], "Soft")
                self.assertTrue(final["touchLock"])


class DiscordStubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_file = os.path.join(self.tmp.name, "state.json")
        self.calls = []
        self.responses = {}
        patches = [
            mock.patch.object(discord, "STATE_FILE", self.state_file),
            mock.patch.object(discord, "run_cmd", side_effect=self.run_cmd),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        shortcut = mock.patch.object(discord, "send_discord_shortcut")
        self.shortcut = shortcut.start()
        self.addCleanup(shortcut.stop)

    def run_cmd(self, args, timeout=2.5):
        self.calls.append(list(args))
        if args[0] == "wpctl":
            key = " ".join(args[:2])
            val = self.responses.get(key, "")
            return val(args) if callable(val) else val
        if args[0] == "pw-dump":
            return self.responses.get("pw-dump", "")
        if args[0] == "hyprctl":
            return self.responses.get("hyprctl", "")
        if args[0] == "pgrep":
            return self.responses.get("pgrep", "")
        return ""

    def wpctl_calls(self):
        return [c for c in self.calls if c and c[0] == "wpctl"]

    def test_undeafen_restores_default_source_state(self):
        streams = ([{"id": 11, "name": "Mic", "muted": False, "volume": 0.5, "state": "running"}],
                   [{"id": 12, "name": "Out", "muted": False, "volume": 1.0, "state": "running"}])
        mic = {"out": "Volume: 0.50"}

        def vol(args):
            return mic["out"]

        with mock.patch.object(discord, "get_pw_state", side_effect=lambda: streams):
            self.responses["wpctl get-volume"] = vol
            discord.toggle_deaf("1")
            self.assertEqual(mic["out"], "Volume: 0.50")
            self.assertIn(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"], self.wpctl_calls())
            self.calls.clear()
            discord.toggle_deaf("0")
            self.assertIn(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0"], self.wpctl_calls())
            self.assertIn(["wpctl", "set-mute", "11", "0"], self.wpctl_calls())
            saved = discord.load_saved_state()
            self.assertNotIn("muteBeforeDeafen", saved)
            self.assertFalse(saved.get("muted"))

    def test_undeafen_restores_previously_muted_source(self):
        discord.save_state({"deafened": False, "muted": True})
        streams = ([{"id": 11, "name": "Mic", "muted": True, "volume": 0.5, "state": "running"}], [])
        self.responses["wpctl get-volume"] = "Volume: 0.50 [MUTED]"
        with mock.patch.object(discord, "get_pw_state", side_effect=lambda: streams):
            discord.toggle_deaf("1")
            self.calls.clear()
            discord.toggle_deaf("0")
            self.assertIn(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"], self.wpctl_calls())
            self.assertIn(["wpctl", "set-mute", "11", "1"], self.wpctl_calls())

    def test_ui_premutated_mute_still_sends_shortcut(self):
        discord.save_state({"deafened": False, "muted": False})
        # MacBar sets micSource and Discord input nodes to muted before spawning toggle-mute 1.
        self.responses["wpctl get-volume"] = "Volume: 0.50 [MUTED]"
        streams = ([{"id": 11, "name": "Mic", "muted": True, "volume": 0.5, "state": "running"}], [])
        pw_state = mock.Mock(return_value=streams)
        with mock.patch.object(discord, "get_pw_state", pw_state):
            discord.toggle_mute("1")
        self.assertEqual(pw_state.call_count, 1, "one pw-dump per toggle")
        self.assertEqual(self.shortcut.call_count, 1, "UI mute must still reach Discord")
        self.assertTrue(discord.load_saved_state()["muted"])
        # UI unmute pre-mutates PipeWire back to unmuted before spawning toggle-mute 0.
        self.calls.clear()
        self.responses["wpctl get-volume"] = "Volume: 0.50"
        streams = ([{"id": 11, "name": "Mic", "muted": False, "volume": 0.5, "state": "running"}], [])
        with mock.patch.object(discord, "get_pw_state", side_effect=lambda: streams):
            discord.toggle_mute("0")
        self.assertEqual(self.shortcut.call_count, 2, "UI unmute must still reach Discord")
        self.assertFalse(discord.load_saved_state()["muted"])

    def test_ui_premutated_deafen_restores_unmuted_source(self):
        discord.save_state({"deafened": False, "muted": False})
        # MacBar mutes the default source and output nodes before spawning toggle-deaf 1.
        self.responses["wpctl get-volume"] = "Volume: 0.50 [MUTED]"
        streams = ([{"id": 11, "name": "Mic", "muted": False, "volume": 0.5, "state": "running"}],
                   [{"id": 12, "name": "Out", "muted": True, "volume": 1.0, "state": "running"}])
        with mock.patch.object(discord, "get_pw_state", side_effect=lambda: streams):
            discord.toggle_deaf("1")
        self.assertIn(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"], self.wpctl_calls())
        self.calls.clear()
        # MacBar does not restore micSource on undeafen; the daemon must restore the pre-deafen state.
        streams = ([{"id": 11, "name": "Mic", "muted": True, "volume": 0.5, "state": "running"}],
                   [{"id": 12, "name": "Out", "muted": False, "volume": 1.0, "state": "running"}])
        with mock.patch.object(discord, "get_pw_state", side_effect=lambda: streams):
            discord.toggle_deaf("0")
        self.assertIn(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0"], self.wpctl_calls())
        self.assertIn(["wpctl", "set-mute", "11", "0"], self.wpctl_calls())
        saved = discord.load_saved_state()
        self.assertNotIn("muteBeforeDeafen", saved)
        self.assertFalse(saved.get("muted"))

    def test_explicit_mute_shortcut_uses_live_state_not_cached_state(self):
        discord.save_state({"deafened": False, "muted": False})
        self.responses["wpctl get-volume"] = "Volume: 0.50 [MUTED]"
        with mock.patch.object(discord, "get_pw_state", return_value=([], [])):
            discord.toggle_mute("0")   # target equals cached muted but differs from live (Discord re-muted)
        self.assertEqual(self.shortcut.call_count, 1)
        self.assertEqual(discord.load_saved_state()["muted"], False)
        discord.save_state({"deafened": False, "muted": False})
        self.responses["wpctl get-volume"] = "Volume: 0.50"
        with mock.patch.object(discord, "get_pw_state", return_value=([], [])):
            discord.toggle_mute("1")
            discord.toggle_mute("1")
        # live unmuted: first explicit 1 differs -> shortcut; second still differs in this stub -> shortcut
        self.assertEqual(self.shortcut.call_count, 3)

    def test_set_mic_vol_resolves_streams_once(self):
        pw = [{
            "type": "PipeWire:Interface:Node",
            "id": 55,
            "info": {
                "state": "running",
                "props": {
                    "media.class": "Stream/Input/Audio",
                    "application.name": "vesktop",
                    "application.process.binary": "vesktop",
                    "node.name": "vesktop",
                    "media.name": "Voice Mic",
                },
                "params": {"Props": [{"mute": False, "channelVolumes": [1.0]}]},
            },
        }]
        self.responses["pw-dump"] = json.dumps(pw)
        self.responses["hyprctl"] = json.dumps([{"class": "vesktop", "title": "Discord | Call"}])
        self.responses["pgrep"] = "123"
        self.responses["wpctl get-volume"] = "Volume: 0.75"
        status = discord.set_mic_vol("0.42")
        wp = self.wpctl_calls()
        self.assertEqual(len([c for c in self.calls if c[0] == "pw-dump"]), 1, "one pw-dump per slider step")
        self.assertEqual(wp, [
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"],
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SOURCE@", "0.42"],
            ["wpctl", "set-volume", "55", "0.42"],
        ])
        self.assertEqual(status["micVolume"], 0.42)
        self.assertEqual(status["inStreams"][0]["id"], 55)
        self.assertEqual(status["inStreams"][0]["volume"], 0.42)


if __name__ == "__main__":
    unittest.main()
