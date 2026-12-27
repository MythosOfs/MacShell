import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from strict_timing import STRICT_TIMING

SCRIPT = Path(__file__).resolve().parents[1] / "MacShell" / "assets" / "mac-discord-ctl"
DELAY = 0.05

PW_DUMP = [
    {"id": 41, "type": "PipeWire:Interface:Node", "info": {
        "state": "running",
        "props": {"media.class": "Stream/Input/Audio", "application.name": "Vesktop", "media.name": "Mic"},
        "params": {"Props": [{"mute": True}, {"channelVolumes": [0.125]}]}}},
    {"id": 42, "type": "PipeWire:Interface:Node", "info": {
        "state": "running",
        "props": {"media.class": "Stream/Output/Audio", "application.name": "Vesktop", "media.name": "Voice"},
        "params": {"Props": [{"mute": False}, {"channelVolumes": [0.512]}]}}},
]


class Env:
    def __init__(self, tmp, hypr="[]", pgrep_rc=1, pw="[]", wpctl_out="Volume: 0.70 [MUTED]", wpctl_rc=0, delay=DELAY):
        self.tmp = Path(tmp)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        (self.tmp / "hypr.json").write_text(hypr)
        (self.tmp / "pw.json").write_text(pw)
        self.stub("hyprctl", f'cat "{self.tmp}/hypr.json"', delay)
        self.stub("pgrep", f"[ {pgrep_rc} -eq 0 ] && echo 123; exit {pgrep_rc}", delay)
        self.stub("pw-dump", f'cat "{self.tmp}/pw.json"', delay)
        self.stub("wpctl", f"echo '{wpctl_out}'; exit {wpctl_rc}", delay)

    def stub(self, name, body, delay):
        p = self.bin / name
        p.write_text(f'#!/bin/sh\necho {name} >> "{self.log}"\nsleep {delay}\n{body}\n')
        p.chmod(0o755)

    def calls(self):
        return self.log.read_text().split() if self.log.exists() else []

    def run(self, *args):
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "XDG_CACHE_HOME": str(self.tmp / "cache"), "HOME": str(self.tmp)}
        t = time.monotonic()
        r = subprocess.run([sys.executable, "-I", "-B", "-W", "error::ResourceWarning", str(SCRIPT), *args],
                           env=env, capture_output=True, text=True, timeout=20)
        return r, time.monotonic() - t


class DiscordCtlParallel(unittest.TestCase):
    def setUp(self):
        warnings.simplefilter("error", ResourceWarning)
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)

    def test_not_running_skips_pipewire(self):
        env = Env(self._td.name)
        r, _ = env.run("status")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr, "")
        self.assertEqual(json.loads(r.stdout), {
            "running": False, "inCall": False, "channel": "Offline", "muted": True, "deafened": False,
            "micVolume": 0.7, "voiceVolume": 1.0, "inStreams": [], "outStreams": []})
        self.assertNotIn("pw-dump", env.calls())

    def test_running_parity_and_parallelism(self):
        clients = json.dumps([{"class": "vesktop", "title": "General | Server - Vesktop", "address": "0xab"}])
        env = Env(self._td.name, hypr=clients, pgrep_rc=0, pw=json.dumps(PW_DUMP), wpctl_out="Volume: 0.40")
        r, elapsed = env.run("status")
        self.assertEqual(r.returncode, 0)
        out = json.loads(r.stdout)
        self.assertEqual(out["running"], True)
        self.assertEqual(out["inCall"], True)
        self.assertEqual(out["channel"], "General \u00b7 Server")
        self.assertEqual(out["muted"], True)
        self.assertEqual(out["deafened"], False)
        self.assertEqual(out["micVolume"], 0.4)
        self.assertEqual(out["voiceVolume"], 0.8)
        self.assertEqual(out["inStreams"], [{"id": 41, "name": "Mic", "muted": True, "volume": 0.5, "state": "running"}])
        self.assertEqual(out["outStreams"][0]["id"], 42)
        self.assertEqual(sorted(env.calls()), ["hyprctl", "pgrep", "pw-dump", "wpctl"])
        # serial would need 4 * DELAY plus interpreter start-up
        if STRICT_TIMING:
            self.assertLess(elapsed - self._startup(), 4 * DELAY - 0.03)

    def _startup(self):
        t = time.monotonic()
        subprocess.run([sys.executable, "-I", "-B", "-c", "import json,subprocess,concurrent.futures"], check=True)
        return time.monotonic() - t

    def test_failing_stubs_resilient_no_zombies(self):
        env = Env(self._td.name, hypr="not json", pgrep_rc=0, pw="garbage", wpctl_out="", wpctl_rc=3)
        r, _ = env.run("status")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr, "")
        out = json.loads(r.stdout)
        self.assertEqual((out["running"], out["inCall"], out["channel"]), (True, False, "Standby"))
        self.assertEqual(out["micVolume"], 1.0)
        zombies = subprocess.run(["ps", "-o", "stat=", "--ppid", str(os.getpid())], capture_output=True, text=True).stdout
        self.assertNotIn("Z", zombies)

    def test_timeout_resilience(self):
        env = Env(self._td.name, delay=3)
        r, elapsed = env.run("status")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["channel"], "Offline")
        if STRICT_TIMING:
            self.assertLess(elapsed, 2.5)


if __name__ == "__main__":
    unittest.main()
