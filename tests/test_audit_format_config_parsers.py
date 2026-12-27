import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ShellAiParsing(unittest.TestCase):
    def setUp(self):
        self.mod = load_module("audit_shell_ai_core", "shell_ai_core.py")

    def test_invalid_json_string_is_not_a_valid_zero_arg_action(self):
        self.assertIsNone(self.mod.validate_action("list_reminders", "not json"))
        self.assertIsNone(self.mod.validate_action("list_reminders", "{broken"))
        self.assertEqual(self.mod.validate_action("list_reminders", ""), {"tool": "list_reminders", "args": {}})
        self.assertEqual(self.mod.validate_action("list_reminders", "{}"), {"tool": "list_reminders", "args": {}})

    def test_wire_rejects_empty_comma_fields(self):
        for bad in (
            "set_volume percent=50,",
            "set_volume ,percent=50",
            "set_volume percent=50,,percent=60",
            'start_timer minutes=5, label="Tee",',
        ):
            with self.assertRaises(self.mod.WireError, msg=bad):
                self.mod.parse_wire(bad)


class RuntimeConfigValidation(unittest.TestCase):
    def setUp(self):
        self.mod = load_module("audit_ai_runtime", "ai_runtime.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = pathlib.Path(self.tmp.name) / "ai-runtime.json"
        self.old = {k: os.environ.get(k) for k in (
            "MACSHELL_AI_CONFIG", "MACSHELL_AI_IMAGE_MAX_TOKENS", "MACSHELL_AI_TEXT_THREADS",
        )}
        for k in self.old:
            os.environ.pop(k, None)
        os.environ["MACSHELL_AI_CONFIG"] = str(self.cfg)
        self.mod._SETTINGS = None

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def write_and_reset(self, data):
        self.cfg.write_text(json.dumps(data), encoding="utf-8")
        self.mod._SETTINGS = None

    def test_integer_settings_reject_bool_and_fractional_values(self):
        self.write_and_reset({"imageMaxTokens": True})
        self.assertEqual(self.mod.image_max_tokens(), 256)
        self.write_and_reset({"imageMaxTokens": 192.5})
        self.assertEqual(self.mod.image_max_tokens(), 256)
        self.write_and_reset({"imageMaxTokens": 512})
        self.assertEqual(self.mod.image_max_tokens(), 512)


class EndpointValidation(unittest.TestCase):
    def setUp(self):
        self.mod = load_module("audit_ai_core", "ai_core.py")

    def test_explicit_port_zero_is_rejected(self):
        for url in ("http://127.0.0.1:0", "http://localhost:0/v1", "http://[::1]:0"):
            self.assertIsNone(self.mod.endpoint_ok(url), url)
        self.assertEqual(self.mod.endpoint_ok("http://127.0.0.1"), ("127.0.0.1", 80))
        self.assertEqual(self.mod.endpoint_ok("http://127.0.0.1:8080"), ("127.0.0.1", 8080))


if __name__ == "__main__":
    unittest.main()
