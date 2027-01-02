"""Item 1337: helper hardening regressions for brightness, Discord and earbuds helpers."""
import importlib.machinery
import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
BRIGHT = ASSETS / "brightness.sh"


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


discord = load("item1337_discord", ASSETS / "mac-discord-ctl")
earbuds = load("item1337_earbuds", ASSETS / "mac-earbuds-ctl")


class BrightnessTimeoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.run_dir = self.dir / "run"
        self.run_dir.mkdir()
        self.log = self.dir / "ddc.log"
        self.stub("brightnessctl", "#!/bin/sh\nexit 1\n")
        self.stub("ddcutil", '#!/bin/sh\nprintf "%s\\n" "$*" >> "$LOG"\nsleep 5\n')
        self.cache = self.run_dir / "macshell-ddc-displays"

    def stub(self, name, body):
        p = self.bin / name
        p.write_text(body)
        p.chmod(0o755)

    def env(self):
        return {
            "HOME": str(self.dir),
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "LOG": str(self.log),
            "MACSHELL_DDC_TIMEOUT": "0.3",
        }

    def run_bright(self, *args):
        started = time.monotonic()
        r = subprocess.run(["/bin/sh", str(BRIGHT), *args], env=self.env(),
                           capture_output=True, text=True, timeout=3)
        return r, time.monotonic() - started

    def test_hanging_ddcutil_is_bounded_for_get_and_set(self):
        r, elapsed = self.run_bright("get")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "none 50"), r.stderr)
        self.assertLess(elapsed, 2.0, "ddcutil detect hung the brightness helper")

        self.cache.write_text("1\n")
        r, elapsed = self.run_bright("get")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "none 50"), r.stderr)
        self.assertLess(elapsed, 2.0, "ddcutil getvcp hung the brightness helper")
        self.assertFalse(self.cache.exists(), "a timed-out DDC read must drop the display cache")

        self.cache.write_text("1\n")
        r, elapsed = self.run_bright("set", "50")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertLess(elapsed, 2.0, "ddcutil setvcp hung the brightness setter")
        self.assertFalse(self.cache.exists(), "a timed-out setvcp must drop the display cache")


class DiscordHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.state = self.dir / "cache" / "macshell-discord-state.json"
        self.state.parent.mkdir()
        patcher = mock.patch.object(discord, "STATE_FILE", str(self.state))
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_cmd(self, wpctl="Volume: 0.50"):
        def run(args, timeout=2.5):
            if args[0] == "wpctl":
                return wpctl
            if args[0] in ("hyprctl", "pw-dump"):
                return "[]"
            return ""
        return run

    def test_wrong_state_types_do_not_crash_status_or_keep_bad_undo_state(self):
        for raw in ("[]", "null", '"text"'):
            self.state.write_text(raw)
            with mock.patch.object(discord, "run_cmd", side_effect=self.fake_cmd()), \
                    mock.patch.object(discord, "_proc_discord_running", return_value=False):
                out = discord.get_status()
            self.assertFalse(out["deafened"], raw)
            self.assertEqual(out["voiceVolume"], 1.0, raw)

        self.state.write_text('{"voiceVolume": {"bad": 1}}')
        with mock.patch.object(discord, "run_cmd", side_effect=self.fake_cmd()), \
                mock.patch.object(discord, "_proc_discord_running", return_value=False):
            out = discord.get_status()
        self.assertEqual(out["voiceVolume"], 1.0)

        self.state.write_text('{"deafened": true, "muteBeforeDeafen": "broken"}')
        self.assertNotIn("muteBeforeDeafen", discord.load_saved_state())
        self.state.write_text('{"muteBeforeDeafen": {"source": true, "streams": ["bad"]}}')
        saved = discord.load_saved_state()
        self.assertEqual(saved["muteBeforeDeafen"]["streams"], {})

    def test_nonfinite_volumes_never_produce_invalid_json(self):
        self.state.write_text('{"voiceVolume": "Infinity"}')
        with mock.patch.object(discord, "run_cmd", side_effect=self.fake_cmd("Volume: nan")), \
                mock.patch.object(discord, "_proc_discord_running", return_value=False):
            out = discord.get_status()
        self.assertTrue(math.isfinite(out["micVolume"]), out)
        self.assertTrue(math.isfinite(out["voiceVolume"]), out)
        json.dumps(out, allow_nan=False)

        raw = json.dumps([{
            "type": "PipeWire:Interface:Node",
            "id": 1,
            "info": {
                "state": "running",
                "props": {"media.class": "Stream/Output/Audio", "application.name": "vesktop",
                          "media.name": "Voice"},
                "params": {"Props": [{"channelVolumes": [float("inf")]}]},
            },
        }])
        _, out_streams = discord._parse_pw_state(raw)
        self.assertEqual(len(out_streams), 1)
        self.assertTrue(math.isfinite(out_streams[0]["volume"]), out_streams)
        json.dumps(out_streams, allow_nan=False)


class EarbudsHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.state = self.dir / "earbuds-state.json"
        self.drivers = self.dir / "earbuds.d"
        self.drivers.mkdir()

    def test_corrupt_state_values_fall_back_to_safe_defaults(self):
        self.state.write_text(json.dumps({
            "selectedMac": 123,
            "cachedName": ["bad"],
            "rfcommChannel": "bogus",
            "noiseControl": 4,
            "eqPreset": None,
            "spatial360": "yes",
            "touchLock": 1,
            "lowLatency": "false",
            "batteryL": 80,
            "custom": "keep",
        }))
        with mock.patch.object(earbuds, "STATE_PATH", str(self.state)):
            st = earbuds.load_state()
        self.assertEqual(st["selectedMac"], "")
        self.assertEqual(st["cachedName"], "Wireless Buds")
        self.assertEqual(st["rfcommChannel"], 27)
        self.assertEqual(st["noiseControl"], "anc")
        self.assertEqual(st["eqPreset"], "Dynamic")
        self.assertIs(st["spatial360"], False)
        self.assertIs(st["touchLock"], False)
        self.assertIs(st["lowLatency"], False)
        self.assertEqual(st["batteryL"], 80)
        self.assertEqual(st["custom"], "keep")

        self.state.write_text(json.dumps({"rfcommChannel": 99, "selectedMac": "AA:BB", "cachedName": "Buds"}))
        with mock.patch.object(earbuds, "STATE_PATH", str(self.state)):
            st = earbuds.load_state()
        self.assertEqual((st["rfcommChannel"], st["selectedMac"], st["cachedName"]),
                         (27, "AA:BB", "Buds"))

    def test_malformed_custom_driver_regex_is_skipped(self):
        (self.drivers / "10-bad.sh").write_text(
            'DRIVER_ID="bad"\nDRIVER_BRAND="Bad"\nMATCH_REGEX="["\n'
            "SUPPORTED_MODES='[\"anc\"]'\nSUPPORTED_EQ='[\"Normal\"]'\n")
        (self.drivers / "20-good.sh").write_text(
            'DRIVER_ID="good"\nDRIVER_BRAND="Good"\nMATCH_REGEX="Buds"\n'
            "SUPPORTED_MODES='[\"anc\", \"ambient\"]'\nSUPPORTED_EQ='[\"Soft\"]'\n")
        with mock.patch.object(earbuds, "DRIVERS_DIR", str(self.drivers)):
            drivers = earbuds.load_drivers()
            ids = [d["id"] for d in drivers]
            self.assertNotIn("bad", ids)
            self.assertIn("good", ids)
            self.assertEqual(earbuds.match_driver("Galaxy Buds", drivers)["id"], "good")
            self.assertEqual(earbuds.match_driver("Other", drivers)["id"], "generic-bt")


if __name__ == "__main__":
    unittest.main()
