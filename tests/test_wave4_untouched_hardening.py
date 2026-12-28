from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from py_helpers import import_from
from strict_timing import STRICT_TIMING

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools" / "shell-ai-tiny"
gbnf = import_from(TOOLS, "gbnf")
wire = import_from(TOOLS, "wire")

GENIE = ROOT / "contrib" / "genie" / "macshell-genie"
BRIDGE = ROOT / "contrib" / "helium-tab-mixer" / "helium-audio-bridge.py"
GREETER = ROOT / "MacGreeter" / "macshell-greeter"


def load_bridge():
    spec = importlib.util.spec_from_file_location("helium_audio_bridge_wave4", BRIDGE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class GbnfEscapeHardeningTest(unittest.TestCase):
    def test_malformed_string_escapes_raise_gbnf_error(self):
        grammars = [
            'root ::= "a\\',
            'root ::= "\\x"',
            'root ::= "\\xZZ"',
            'root ::= [\\x]',
        ]
        for text in grammars:
            with self.subTest(grammar=text):
                with self.assertRaises(gbnf.GbnfError):
                    gbnf.Grammar(text)


class WireSerializeValidationTest(unittest.TestCase):
    def test_serialize_rejects_unknown_args(self):
        expect = {"actions": [{"tool": "set_volume", "args": {"percent": 40, "bogus": 1}}]}
        with self.assertRaises(wire.WireError):
            wire.serialize(expect)

    def test_serialize_rejects_missing_required_args(self):
        expect = {"actions": [{"tool": "set_volume", "args": {}}]}
        with self.assertRaises(wire.WireError):
            wire.serialize(expect)

    def test_serialize_allows_omitted_optional_args(self):
        self.assertEqual(wire.serialize({"actions": [{"tool": "start_timer", "args": {"minutes": 5}}]}),
                         "start_timer minutes=5")
        self.assertEqual(wire.serialize({"actions": [{"tool": "list_reminders", "args": {}}]}),
                         "list_reminders")


class GenieBrokenClientsJsonTest(unittest.TestCase):
    def test_garbled_clients_json_does_not_abort_min(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bin_dir = td / "bin"
            rt_dir = td / "runtime"
            bin_dir.mkdir()
            rt_dir.mkdir(mode=0o700)
            log_file = td / "hyprctl.log"
            stub = bin_dir / "hyprctl"
            stub.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "args = sys.argv[1:]\n"
                "open(os.environ['GENIE_TEST_LOG'], 'a').write(json.dumps(args) + '\\n')\n"
                "if args == ['-j', 'clients']:\n"
                "    print('[{\"address\": \"0xabc\",')\n"
                "elif args == ['-j', 'activewindow']:\n"
                "    print(json.dumps({'address': '0xabc', 'at': [12, 34], 'monitor': None, 'class': 'kitty'}))\n"
                "elif args == ['-j', 'monitors']:\n"
                "    print('[]')\n"
                "elif args[:2] == ['hyprglass', 'minimize']:\n"
                "    print('ok')\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)
            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
            env["XDG_RUNTIME_DIR"] = str(rt_dir)
            env["GENIE_TEST_LOG"] = str(log_file)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            r = subprocess.run([sys.executable, "-B", str(GENIE), "min"], env=env,
                               capture_output=True, text=True, timeout=10 if STRICT_TIMING else 30)
            self.assertEqual(r.returncode, 0, r.stderr)
            state = json.loads((rt_dir / "macshell-genie.json").read_text())
            self.assertEqual(state, {"0xabc": [12, 34]})

    def test_garbled_clients_json_preserves_existing_state_on_restore(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bin_dir = td / "bin"
            rt_dir = td / "runtime"
            bin_dir.mkdir()
            rt_dir.mkdir(mode=0o700)
            log_file = td / "hyprctl.log"
            state_file = rt_dir / "macshell-genie.json"
            state_file.write_text(json.dumps({"0xaaa": [100, 200]}), encoding="utf-8")
            stub = bin_dir / "hyprctl"
            stub.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "args = sys.argv[1:]\n"
                "open(os.environ['GENIE_TEST_LOG'], 'a').write(json.dumps(args) + '\\n')\n"
                "if args == ['-j', 'clients']:\n"
                "    print('[{broken')\n"
                "elif args[:2] == ['hyprglass', 'restore']:\n"
                "    print('err')\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)
            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
            env["XDG_RUNTIME_DIR"] = str(rt_dir)
            env["GENIE_TEST_LOG"] = str(log_file)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            r = subprocess.run([sys.executable, "-B", str(GENIE), "restore"], env=env,
                               capture_output=True, text=True, timeout=10 if STRICT_TIMING else 30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(state_file.read_text()), {"0xaaa": [100, 200]})
            calls = [json.loads(line) for line in log_file.read_text().splitlines()]
            self.assertIn(["hyprglass", "restore", "address:0xaaa", "600"], calls)


class HeliumBridgeUtf8Test(unittest.TestCase):
    def test_lone_surrogates_in_tab_title_and_domain_serialize_as_utf8(self):
        mod = load_bridge()
        tabs = mod.sanitize_tabs([{
            "id": 1,
            "title": "ok\ud800tail",
            "domain": "ex\udffft.example",
            "muted": False,
            "volume": 50,
            "favIconUrl": "",
        }])
        line = mod.Bridge._line({"type": "tabs", "tabs": tabs})
        decoded = json.loads(line.decode("utf-8"))
        for field in ("title", "domain"):
            value = decoded["tabs"][0][field]
            self.assertFalse(any(0xD800 <= ord(ch) <= 0xDFFF for ch in value), repr(value))
        self.assertIn("tail", decoded["tabs"][0]["title"])
        self.assertIn("ex", decoded["tabs"][0]["domain"])


class GreeterVersionTimeoutTest(unittest.TestCase):
    def test_hanging_hyprland_version_does_not_wedge_greeter_start(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bin_dir = td / "bin"
            rt_dir = td / "runtime"
            bin_dir.mkdir()
            rt_dir.mkdir(mode=0o700)
            log_file = td / "hyprland.log"
            fake = bin_dir / "Hyprland"
            fake.write_text(
                "#!/bin/sh\n"
                f"printf '%s\\n' \"$*\" >> {log_file}\n"
                "case \"$1\" in --version) exec sleep 30 ;; esac\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
            env["XDG_RUNTIME_DIR"] = str(rt_dir)
            proc = subprocess.Popen(["sh", str(GREETER)], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
            try:
                proc.wait(timeout=4.0 if STRICT_TIMING else 12.0)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=2.0 if STRICT_TIMING else 6.0)
                self.fail("macshell-greeter hung in Hyprland --version")
            self.assertTrue(log_file.is_file(), "fake Hyprland was never called")
            self.assertIn("--version", log_file.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
