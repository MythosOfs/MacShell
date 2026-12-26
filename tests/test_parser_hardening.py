import importlib.util
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "sysmon_reader.py"


def load_sysmon():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("sysmon_reader_parser_hardening", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeFile:
    def __init__(self, text=""):
        self.lines = text.splitlines(keepends=True)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def readline(self):
        return self.lines.pop(0) if self.lines else ""

    def __iter__(self):
        return iter(self.lines)


class SysmonParserHardeningTests(unittest.TestCase):
    def test_hw_sensor_appearing_after_empty_probe_is_found(self):
        mod = load_sysmon()
        with tempfile.TemporaryDirectory() as d:
            zone = pathlib.Path(d) / "thermal_zone0"
            zone.mkdir()
            (zone / "temp").write_text("45000\n", encoding="utf-8")
            mapping = {
                ("/sys/class/thermal", "thermal_zone"): [],
                ("/sys/class/hwmon", "hwmon"): [],
            }

            def fake_entries(directory, prefix):
                return list(mapping.get((directory, prefix), []))

            caches = {}
            with mock.patch.object(mod, "_entries", side_effect=fake_entries):
                first = mod._read_temperature(caches)
                self.assertEqual(first, 0)
                mapping[("/sys/class/thermal", "thermal_zone")] = [str(zone)]
                second = mod._read_temperature(caches)
            self.assertEqual(second, 45)

    def test_malformed_or_negative_net_dev_lines_do_not_discard_valid_ones(self):
        mod = load_sysmon()
        netdev = (
            "Inter-|   Receive                                                |  Transmit\n"
            " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed\n"
            " wlan0: abc 0 0 0 0 0 0 0 500 0 0 0 0 0 0 0\n"
            "  eth0: 1000 1 0 0 0 0 0 0 2000 1 0 0 0 0 0 0\n"
            " veth0: -5 0 0 0 0 0 0 0 -7 0 0 0 0 0 0 0\n"
            "    lo: 99999 1 0 0 0 0 0 0 88888 1 0 0 0 0 0 0\n"
        )

        def fake_open(path, *args, **kwargs):
            if path == "/proc/stat":
                return FakeFile("cpu  100 0 100 500 50 0 0 0 0 0\n")
            if path == "/proc/net/dev":
                return FakeFile(netdev)
            raise OSError(path)

        with mock.patch("builtins.open", side_effect=fake_open):
            _ts, _idle, _total, net_bytes, _gpu = mod.get_current_counters(clock=lambda: 1.0)
        self.assertEqual(net_bytes, 3000)


if __name__ == "__main__":
    unittest.main()
