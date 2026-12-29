"""sysmon_reader.py: one-shot CLI stays intact and --stream serves many samples from one process."""
import importlib.util
import io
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
from contextlib import redirect_stdout
from unittest import mock
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "sysmon_reader.py"


def load_sysmon():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("sysmon_reader_persistent", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_line(proc, timeout=10.0):
    # needs an unbuffered pipe (bufsize=0): select() does not see a second line that a buffered readline() already took
    ready, _, _ = select.select([proc.stdout], [], [], timeout)
    if not ready:
        return ""
    return proc.stdout.readline().decode()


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
            proc = subprocess.Popen(["python3", "-I", "-B", str(SCRIPT), "--stream", "0.1"],
                                    env=self._env(d), stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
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
                      f"{60 / 0.1:.0f} spawns/min before -> 1 on open, 0 while open", file=sys.stderr)
            finally:
                proc.send_signal(signal.SIGTERM)
            rc = proc.wait(timeout=10)
            proc.stdout.close()
            proc.stderr.close()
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
            code = (
                "import contextlib, io, json, runpy, sys, time\n"
                "path, raw = sys.argv[1], sys.argv[2]\n"
                "class StopStream(BaseException): pass\n"
                "sleeps = []\n"
                "def fake_sleep(v):\n"
                "    sleeps.append(v)\n"
                "    if v >= 1 and sleeps.count(v) >= 2: raise StopStream()\n"
                "time.sleep = fake_sleep\n"
                "sys.argv = ['sysmon_reader.py', '--stream', raw]\n"
                "out = io.StringIO()\n"
                "try:\n"
                "    with contextlib.redirect_stdout(out):\n"
                "        runpy.run_path(path, run_name='__main__')\n"
                "except StopStream:\n"
                "    pass\n"
                "lines = [json.loads(x) for x in out.getvalue().splitlines()]\n"
                "print(json.dumps({'sleeps': sleeps, 'lines': lines}))\n"
            )
            with tempfile.TemporaryDirectory() as d:
                r = subprocess.run(["python3", "-I", "-B", "-c", code, str(SCRIPT), raw],
                                   env=self._env(d), capture_output=True, text=True, timeout=10)
                self.assertEqual(r.returncode, 0, r.stderr)
                res = json.loads(r.stdout)
                samples = res["lines"]
                self.assertEqual(len(samples), 2, res)
                self.assertEqual([x for x in res["sleeps"] if x >= 1], [val, val], res)
                self.assertEqual(set(samples[0]), set(samples[1]))
                self.assertIn("cpu", samples[1])

    def test_stream_interval_is_honoured(self):
        with tempfile.TemporaryDirectory() as d:
            proc = subprocess.Popen(["python3", "-I", "-B", str(SCRIPT), "--stream", "0.4"],
                                    env=self._env(d), stdout=subprocess.PIPE, bufsize=0)
            try:
                stamps = []
                for _ in range(3):
                    line = read_line(proc)
                    self.assertTrue(line)
                    stamps.append(time.time())
                gaps = [b - a for a, b in zip(stamps, stamps[1:])]
                for gap in gaps:
                    self.assertGreaterEqual(gap, 0.25 if STRICT_TIMING else 0.05, gaps)
            finally:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=10)
                proc.stdout.close()




class SysmonHardeningTests(unittest.TestCase):
    def test_proc_stat_includes_steal_field(self):
        mod = load_sysmon()

        class FakeFile:
            def __init__(self, text):
                self.lines = text.splitlines(keepends=True)

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def readline(self):
                return self.lines.pop(0) if self.lines else ""

            def read(self):
                return ""

            def __iter__(self):
                return iter(self.lines)

        def fake_open(path, *args, **kwargs):
            if path == "/proc/stat":
                return FakeFile("cpu  100 0 100 500 50 0 0 100 0 0\n")
            raise OSError(path)

        with mock.patch("builtins.open", side_effect=fake_open):
            _ts, idle, total, _net, _gpu = mod.get_current_counters(clock=lambda: 1.0)
        # idle = idle(500) + iowait(50); total must also include steal(100): 100+100+500+50+100 = 850
        self.assertEqual(idle, 550)
        self.assertEqual(total, 850)

    def test_stream_rejects_inf_and_nan_interval(self):
        for bad in ("inf", "-inf", "nan"):
            with tempfile.TemporaryDirectory() as d:
                r = subprocess.run(
                    ["python3", "-I", "-B", str(SCRIPT), "--stream", bad],
                    env=self._env(d), capture_output=True, text=True, timeout=5,
                )
            self.assertEqual(r.returncode, 2, f"{bad}: {r.stderr}")
            self.assertIn("finite", r.stderr)

    def test_stream_caches_discovered_gpu_and_temperature_paths(self):
        mod = load_sysmon()
        with tempfile.TemporaryDirectory() as d:
            card = pathlib.Path(d) / "card0"
            (card / "device").mkdir(parents=True)
            (card / "device" / "gpu_busy_percent").write_text("37", encoding="utf-8")
            zone = pathlib.Path(d) / "thermal_zone0"
            zone.mkdir()
            (zone / "temp").write_text("45000", encoding="utf-8")
            mapping = {
                ("/sys/class/drm", "card"): [str(card)],
                ("/sys/class/thermal", "thermal_zone"): [str(zone)],
                ("/sys/class/hwmon", "hwmon"): [],
            }
            lookups = []

            def fake_entries(directory, prefix):
                lookups.append((directory, prefix))
                return list(mapping.get((directory, prefix), []))

            calls = {"sleep": 0}

            class StopStream(BaseException):
                pass

            def fake_sleep(_interval):
                calls["sleep"] += 1
                if calls["sleep"] >= 4:
                    raise StopStream()

            out = io.StringIO()
            with mock.patch.object(mod, "_entries", side_effect=fake_entries), \
                    mock.patch.object(mod.time, "sleep", side_effect=fake_sleep), \
                    redirect_stdout(out):
                with self.assertRaises(StopStream):
                    mod.stream(0.1)
            samples = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(samples), 3)
        for sample in samples:
            self.assertEqual(sample["gpu"], 37)
            self.assertEqual(sample["temp"], 45)
        drm = [x for x in lookups if x == ("/sys/class/drm", "card")]
        thermal = [x for x in lookups if x == ("/sys/class/thermal", "thermal_zone")]
        self.assertEqual(len(drm), 1, f"gpu_busy path rediscovered on every sample: {lookups}")
        self.assertEqual(len(thermal), 1, f"thermal paths rediscovered on every sample: {lookups}")

    def _env(self, runtime):
        env = dict(os.environ)
        env["XDG_RUNTIME_DIR"] = str(runtime)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

if __name__ == "__main__":
    unittest.main()
