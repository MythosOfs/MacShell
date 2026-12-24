"""mac-earbuds-ctl: a command only counts (and is only saved) once it reached the earbuds, Samsung packets go to Samsung
earbuds only, and Gaming Mode's PipeWire quantum follows the connection.   python3 -m unittest tests/test_r13_c1_earbuds.py"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "MacShell" / "assets" / "mac-earbuds-ctl"
sys.dont_write_bytecode = True
_loader = importlib.machinery.SourceFileLoader("mac_earbuds_ctl_r13", str(SCRIPT))
earbuds = importlib.util.module_from_spec(importlib.util.spec_from_loader(_loader.name, _loader))
_loader.exec_module(earbuds)

GALAXY = {"mac": "AA:BB:CC:DD:EE:FF", "name": "Galaxy Buds2 Pro", "connected": True, "paired": True, "battery": 85}
SONY = {"mac": "11:22:33:44:55:66", "name": "WH-1000XM5", "connected": True, "paired": True, "battery": 60}

# keeps the value like PipeWire does, in the file next to it
PW_FAKE = """#!/bin/sh
f="$(dirname "$0")/quantum"
if [ $# -ge 5 ]; then echo "$5" > "$f"; echo "$5" >> "$f.log"; fi
echo "Found \\"settings\\" metadata 33"
echo "update: id:0 key:'clock.force-quantum' value:'$(cat "$f")' type:''"
"""


class EarbudsCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        fake = self.dir / "pw-metadata"
        fake.write_text(PW_FAKE)
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        self.quantum("0")
        self.devices = []
        self.packets = []
        self.link = True

        class Bt:
            def settimeout(self, _t):
                pass

            def connect(bt, addr):
                if not self.link:
                    raise OSError("no link")
                bt.mac = addr[0]

            def sendall(bt, data):
                with open(self.dir / "packets", "a", encoding="utf-8") as f:
                    f.write(f"{bt.mac} {data.hex()}\n")

            def close(self):
                pass

        for p in (
            mock.patch.object(earbuds, "STATE_PATH", str(self.dir / "state.json")),
            mock.patch.object(earbuds, "RUNTIME_DIR", tmp.name),
            mock.patch.object(earbuds, "UNIX_SOCK_PATH", str(self.dir / "none.sock")),
            mock.patch.object(earbuds, "DRIVERS_DIR", str(self.dir / "none.d")),
            mock.patch.object(earbuds, "CONFIG_HOME", tmp.name),
            mock.patch.object(earbuds, "bt_hardware_ready", return_value=True),
            mock.patch.object(earbuds, "get_bt_audio_devices", side_effect=lambda: self.devices),
            mock.patch.object(earbuds.socket, "AF_BLUETOOTH", 31, create=True),
            mock.patch.object(earbuds.socket, "BTPROTO_RFCOMM", 3, create=True),
            mock.patch.object(earbuds.socket, "socket", side_effect=lambda *_a: Bt()),
            mock.patch.dict(os.environ, {"PATH": f"{tmp.name}:/usr/bin:/bin"}),
        ):
            p.start()
            self.addCleanup(p.stop)

    def quantum(self, value=None):
        f = self.dir / "quantum"
        if value is not None:
            f.write_text(value + "\n")
        return f.read_text().strip()

    def sent(self):
        f = self.dir / "packets"
        return f.read_text().splitlines() if f.exists() else []

    def cli(self, *args):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["mac-earbuds-ctl", *args]), contextlib.redirect_stdout(out):
            earbuds.main()
        return json.loads(out.getvalue())


class CommandResultTests(EarbudsCase):
    COMMANDS = (("set-mode", "ambient"), ("set-eq", "Soft"), ("toggle-touch", "1"), ("toggle-touch",), ("toggle-latency", "1"), ("toggle-latency",))

    def test_without_a_device_nothing_is_ok_and_nothing_is_saved(self):
        for devices, link in (([], True), ([dict(GALAXY, connected=False)], True)):
            self.devices, self.link = devices, link
            for cmd in self.COMMANDS:
                before = earbuds.load_state()
                self.assertIs(self.cli(*cmd)["ok"], False, (devices, cmd))
                self.assertEqual(earbuds.load_state(), before, (devices, cmd))
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.quantum(), "0")

    def test_no_link_to_the_earbuds_is_a_failure(self):
        self.devices, self.link = [GALAXY], False
        for cmd in (("set-mode", "ambient"), ("set-eq", "Soft"), ("toggle-touch", "1")):
            before = earbuds.load_state()
            self.assertIs(self.cli(*cmd)["ok"], False, cmd)
            self.assertEqual(earbuds.load_state(), before, cmd)

    def test_reaching_the_earbuds_saves(self):
        self.devices = [GALAXY]
        self.assertEqual(self.cli("set-mode", "ambient"), {"ok": True, "noiseControl": "ambient"})
        self.assertEqual(self.cli("set-eq", "Soft"), {"ok": True, "eqPreset": "Soft"})
        self.assertEqual(self.cli("toggle-touch"), {"ok": True, "touchLock": True})
        st = earbuds.load_state()
        self.assertEqual((st["noiseControl"], st["eqPreset"], st["touchLock"]), ("ambient", "Soft", True))
        want = earbuds.build_samsung_spp_packet(0x78, b"\x02").hex()
        self.assertIn(f"{GALAXY['mac']} {want}", self.sent())

    def test_unknown_values_are_refused(self):
        self.devices = [GALAXY]
        for cmd in (("set-mode", "turbo"), ("set-eq", "Vaporwave")):
            self.assertIs(self.cli(*cmd)["ok"], False, cmd)
        self.assertEqual(self.sent(), [])

    def test_other_brands_get_no_samsung_packet(self):
        # the Galaxy Buds were used last and are out of reach: neither pair may get the command
        earbuds.save_state_merged({"selectedMac": GALAXY["mac"]})
        self.devices = [SONY, dict(GALAXY, connected=False)]
        for cmd in (("set-mode", "ambient"), ("set-eq", "Soft"), ("toggle-touch", "1")):
            self.assertIs(self.cli(*cmd)["ok"], False, cmd)
        # Gaming Mode is a PipeWire setting too: it works with any headphones, but without the packet
        self.assertIs(self.cli("toggle-latency", "1")["ok"], True)
        self.assertEqual(self.quantum(), "256")
        self.assertEqual(self.sent(), [])


class GamingModeQuantumTests(EarbudsCase):
    def test_follows_the_connection_and_survives_a_pipewire_restart(self):
        self.devices = [GALAXY]
        self.assertEqual(self.cli("toggle-latency", "1"), {"ok": True, "lowLatency": True})
        self.assertEqual(self.quantum(), "256")
        self.devices = [dict(GALAXY, connected=False)]
        self.cli("status")
        self.assertEqual(self.quantum(), "0", "speakers must not keep the small quantum")
        self.assertIs(earbuds.load_state()["lowLatency"], True, "the wish stays")
        self.devices = [GALAXY]
        self.cli("status")
        self.assertEqual(self.quantum(), "256")
        self.quantum("0")     # PipeWire restarted
        self.cli("status")
        self.assertEqual(self.quantum(), "256")
        self.assertEqual(self.cli("toggle-latency", "0"), {"ok": True, "lowLatency": False})
        self.assertEqual(self.quantum(), "0")

    def test_a_status_poll_leaves_everything_else_alone(self):
        log = self.dir / "quantum.log"
        self.quantum("256")     # set by something else, Gaming Mode is off
        for self.devices in ([GALAXY], []):
            self.cli("status")
        earbuds.save_state_merged({"lowLatency": True})
        self.devices = [GALAXY]
        self.cli("status")
        self.quantum("1024")     # somebody forced another value
        for self.devices in ([GALAXY], []):
            self.cli("status")
        self.assertFalse(log.exists(), "no write without a change to make")

    def test_a_failed_bluez_query_is_no_disconnect(self):
        earbuds.save_state_merged({"lowLatency": True})
        self.quantum("256")
        self.devices = None
        self.assertIs(self.cli("status")["connected"], False)
        self.assertEqual(self.quantum(), "256")


class BlueZQueryTests(unittest.TestCase):
    def test_no_answer_is_told_apart_from_no_devices(self):
        with mock.patch.object(earbuds, "bt_hardware_ready", return_value=True):
            for raw, want in (("", None), ("garbage", None), ('{"data":[{}]}', [])):
                with mock.patch.object(earbuds, "run_cmd", return_value=raw):
                    self.assertEqual(earbuds.get_bt_audio_devices(), want, raw)


if __name__ == "__main__":
    unittest.main()
