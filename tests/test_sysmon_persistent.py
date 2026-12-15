"""sysmon_reader.py: one-shot CLI stays intact and --stream serves many samples from one process."""
import json
import os
import pathlib
import re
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

    def test_a_foreign_state_file_does_not_stop_the_reader(self):
        """Item 523: a state file with a `time` but nothing else (or not an object) used to end every run in a traceback."""
        for bad in ('{"time": 1}', '"time-string"', '{"time": "x", "idle": 0, "total": 0, "net": 0}', "[]", "{"):
            with tempfile.TemporaryDirectory() as d:
                state = pathlib.Path(d) / "macshell"
                state.mkdir()
                (state / "sysmon.json").write_text(bad, encoding="utf-8")
                out = subprocess.run(["python3", "-I", "-B", str(SCRIPT)], env=self._env(d),
                                     capture_output=True, text=True, timeout=30)
                self.assertEqual(out.returncode, 0, bad + "\n" + out.stderr)
                self.assertTrue(0 <= json.loads(out.stdout)["cpu"] <= 100)
                self.assertIn("idle", json.loads((state / "sysmon.json").read_text(encoding="utf-8")))
                self.assertEqual(os.listdir(state), ["sysmon.json"])

    def test_the_long_lived_reader_loads_no_heavy_modules(self):
        """The stream process stays resident with the widget; glob/shutil/tempfile/pathlib were 2 MB of it."""
        code = ("import importlib.util as u, sys; s = u.spec_from_file_location('sm', sys.argv[1]); "
                "m = u.module_from_spec(s); s.loader.exec_module(m); m.get_sysmon(); "
                "print(sorted({'glob', 'shutil', 'tempfile', 'pathlib', 'subprocess'} & set(sys.modules)))")
        with tempfile.TemporaryDirectory() as d:
            out = subprocess.run(["python3", "-S", "-I", "-B", "-c", code, str(SCRIPT)], env=self._env(d),
                                 capture_output=True, text=True, timeout=30, check=True).stdout.strip()
        self.assertEqual(out, "[]")

    def test_qml_passes_seconds_to_stream(self):
        """The interval the QML actually passes must be seconds, and the reader must honour it."""
        cases = {"MacShell/SystemDialogs.qml": 2.0, "MacShell/SystemMonitorWidget.qml": 3.0}
        for rel, want in cases.items():
            src = (ROOT / rel).read_text(encoding="utf-8")
            m = re.search(r'"--stream",\s*"([^"]+)"', src)
            self.assertIsNotNone(m, f"{rel}: no --stream argument")
            raw = m.group(1)
            val = float(raw)
            self.assertEqual(val, want, f"{rel}: --stream {raw}")
            # 2000/3000 would mean milliseconds; the reader reads seconds
            self.assertLess(val, 60, f"{rel}: --stream {raw} looks like milliseconds, not seconds")
            with tempfile.TemporaryDirectory() as d:
                proc = subprocess.Popen(["python3", "-I", "-B", str(SCRIPT), "--stream", raw],
                                        env=self._env(d), stdout=subprocess.PIPE, text=True)
                try:
                    first = json.loads(read_line(proc, timeout=val + 8).strip())
                    second = json.loads(read_line(proc, timeout=val + 8).strip())
                finally:
                    proc.send_signal(signal.SIGTERM)
                    proc.wait(timeout=10)
                    proc.stdout.close()
                self.assertEqual(set(first), set(second))
                self.assertIn("cpu", second)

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
