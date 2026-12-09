"""sysmon_reader.py: one-shot CLI stays intact and --stream serves many samples from one process."""
import json
import os
import pathlib
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "sysmon_reader.py"


def read_line(proc, timeout=10.0):
    ready, _, _ = select.select([proc.stdout], [], [], timeout)
    if not ready:
        return ""
    return proc.stdout.readline()


class SysmonPersistentTests(unittest.TestCase):
    def _env(self, runtime):
        env = dict(os.environ)
        env["XDG_RUNTIME_DIR"] = str(runtime)
        return env

    def test_one_shot_cli_still_prints_one_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            out = subprocess.run(["python3", "-I", "-B", str(SCRIPT)], env=self._env(d),
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            data = json.loads(out.stdout.strip())
            for key in ("cpu", "gpu", "ram", "ram_used", "ram_total", "disk",
                        "disk_used", "disk_free", "disk_total", "temp", "net"):
                self.assertIn(key, data)
            self.assertTrue((pathlib.Path(d) / "macshell" / "sysmon.json").exists())

    def test_stream_reuses_one_process_and_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            proc = subprocess.Popen(["python3", "-I", "-B", str(SCRIPT), "--stream", "0.2"],
                                    env=self._env(d), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                samples = []
                for _ in range(5):
                    line = read_line(proc)
                    self.assertTrue(line, "stream stopped early")
                    samples.append(json.loads(line.strip()))
                # one interpreter served every sample: same pid the whole time, no helper children
                self.assertIsNone(proc.poll())
                one_shot_keys = set(samples[0])
                for s in samples:
                    self.assertEqual(set(s), one_shot_keys)
                    for key in ("cpu", "ram", "disk"):
                        self.assertTrue(0 <= s[key] <= 100, key)
                children = subprocess.run(["ps", "-o", "pid=", "--ppid", str(proc.pid)],
                                          capture_output=True, text=True).stdout.split()
                self.assertEqual(children, [], "stream spawned helper processes")
                print(f"\nsysmon stream: 5 samples from pid {proc.pid}; "
                      f"{60 / 0.2:.0f} spawns/min before -> 1 on open, 0 while open", file=sys.stderr)
            finally:
                proc.send_signal(signal.SIGTERM)
            rc = proc.wait(timeout=10)
            proc.stdout.close()
            self.assertIsNotNone(rc)
            with self.assertRaises(ProcessLookupError):
                os.kill(proc.pid, 0)
            leftovers = subprocess.run(["ps", "-o", "pid=", "--ppid", str(proc.pid)],
                                       capture_output=True, text=True).stdout.split()
            self.assertEqual(leftovers, [], "orphan/child left after stop")

    def test_stream_interval_is_honoured(self):
        with tempfile.TemporaryDirectory() as d:
            proc = subprocess.Popen(["python3", "-I", "-B", str(SCRIPT), "--stream", "0.4"],
                                    env=self._env(d), stdout=subprocess.PIPE, text=True)
            try:
                stamps = []
                for _ in range(3):
                    line = read_line(proc)
                    self.assertTrue(line)
                    stamps.append(time.time())
                gaps = [b - a for a, b in zip(stamps, stamps[1:])]
                for gap in gaps:
                    self.assertGreaterEqual(gap, 0.25, gaps)
            finally:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=10)
                proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
