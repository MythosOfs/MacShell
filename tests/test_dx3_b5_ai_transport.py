"""DX3-B5: AI transport hardening (prewarm ack when disabled, bounded daemon stop, event-based child reap)."""
from __future__ import annotations

import importlib.util
import os
import pathlib
import signal
import subprocess
import sys
import time
import unittest
import unittest.mock

from py_helpers import import_from
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
sys.dont_write_bytecode = True
ai_core = import_from(ASSETS, "ai_core")


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


notif = _load("notif_ai_core_dx3b5", "notif_ai_core.py")
providers = _load("spotlight_providers_core_dx3b5", "spotlight_providers_core.py")


class _Client:
    def __init__(self):
        self.lines = []

    def write(self, obj):
        self.lines.append(obj)

    def open(self, *args, **kwargs):
        self.lines.append({"opened": True})


def _zombies() -> int:
    out = subprocess.run(["ps", "--ppid", str(os.getpid()), "-o", "stat="], capture_output=True, text=True).stdout
    return sum(1 for line in out.split() if line.startswith("Z"))


class PrewarmDisabledAck(unittest.TestCase):
    def test_disabled_prewarm_answers_json_ack(self):
        client = _Client()
        with unittest.mock.patch.object(notif, "config", return_value={"notifAiEnabled": False}):
            notif._client_request({"op": "prewarm", "id": 7}, client)
        self.assertEqual(client.lines, [{"type": "prewarm", "id": 7, "ok": False, "error": "disabled"}])

    def test_enabled_prewarm_opens_stream_without_direct_answer(self):
        client = _Client()
        with unittest.mock.patch.object(notif, "config", return_value={"notifAiEnabled": True}):
            notif._client_request({"op": "prewarm", "id": 3}, client)
        self.assertEqual(client.lines, [{"opened": True}])


class StoppedChild(unittest.TestCase):
    def test_terminate_group_of_stopped_children_is_bounded_and_zombie_free(self):
        for i in range(20):
            script = "trap '' TERM; sleep 60 & wait" if i == 0 else "sleep 60 & wait"
            proc = subprocess.Popen(["sh", "-c", script], start_new_session=True)
            time.sleep(0.02)
            os.killpg(proc.pid, signal.SIGSTOP)
            t0 = time.monotonic()
            ai_core.terminate_group(proc)
            elapsed = time.monotonic() - t0
            self.assertLessEqual(elapsed, 10.0)
            if STRICT_TIMING:
                self.assertLessEqual(elapsed, 3.0)
            self.assertIsNotNone(proc.poll())
        self.assertEqual(_zombies(), 0)

    def test_terminate_group_ignores_none_and_exited(self):
        ai_core.terminate_group(None)
        proc = subprocess.Popen(["true"])
        proc.wait()
        ai_core.terminate_group(proc)


class ReapChild(unittest.TestCase):
    def test_reap_exited_and_stopped_children_without_zombies(self):
        for cmd in (["true"], ["sleep", "60"]):
            proc = subprocess.Popen(cmd, start_new_session=True)
            if cmd[0] == "sleep":
                os.killpg(proc.pid, signal.SIGSTOP)
            t0 = time.monotonic()
            providers._reap_child(proc.pid, grace=0.1)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 5.0)
            if STRICT_TIMING:
                self.assertLess(elapsed, 1.0)
            proc.returncode = 0
        self.assertEqual(_zombies(), 0)

    def test_reap_waits_on_event_not_sleep_poll(self):
        proc = subprocess.Popen(["sleep", "0.3"], start_new_session=True)
        with unittest.mock.patch.object(providers.time, "sleep", side_effect=AssertionError("sleep poll")):
            providers._reap_child(proc.pid, grace=2.0)
        proc.returncode = 0
        self.assertEqual(_zombies(), 0)

    def test_reap_unknown_pid_returns(self):
        providers._reap_child(2 ** 22 - 3, grace=0.05)


if __name__ == "__main__":
    unittest.main()
