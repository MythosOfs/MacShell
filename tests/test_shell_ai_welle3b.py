"""Item 2185 Welle 3b: tiny router prompt, natural cues, legacy phase2d gate."""
import importlib.util
import json
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_host = _load("shell_ai_welle3b", "MacShell/assets/shell-ai.py")
core = _host._core()


class PromptToolsTest(unittest.TestCase):
    def test_prompt_names_all_seven_new_tools(self):
        for tool in ("close_window", "arrange_window", "switch_workspace", "move_to_workspace",
                     "media_control", "set_wifi", "set_bluetooth"):
            self.assertIn(tool, core.TINY_SYSTEM_PROMPT)


class NaturalCueTest(unittest.TestCase):
    def test_targeted_cues_pass_strict_guard(self):
        cases = [
            ("mach darkmode aus", {"tool": "set_appearance", "args": {"mode": "light"}}),
            ("mach den dunkelmodus aus", {"tool": "set_appearance", "args": {"mode": "light"}}),
            ("dunkler modus", {"tool": "set_appearance", "args": {"mode": "dark"}}),
            ("mach musik an", {"tool": "media_control", "args": {"action": "play"}}),
            ("deactivate wifi", {"tool": "set_wifi", "args": {"on": False}}),
            ("disable bluetooth", {"tool": "set_bluetooth", "args": {"on": False}}),
            ("zeig mir den ordner fotos", {"tool": "search_folders", "args": {"query": "fotos", "open": True}}),
        ]
        for q, action in cases:
            self.assertTrue(core.slots_verbatim(q, [action]), f"guard rejected {action} for {q!r}")

    def test_guard_stays_strict_for_invented_slots(self):
        self.assertFalse(core.slots_verbatim("mach heller", [{"tool": "set_appearance", "args": {"mode": "dark"}}]))
        self.assertFalse(core.slots_verbatim("mach musik an", [{"tool": "media_control", "args": {"action": "pause"}}]))
        self.assertFalse(core.slots_verbatim("zeig mir den ordner fotos", [{"tool": "search_folders", "args": {"query": "fotos", "open": False}}]))
        self.assertFalse(core.slots_verbatim("stell wifi an", [{"tool": "set_wifi", "args": {"on": False}}]))


class RouterGateTest(unittest.TestCase):
    def _gate(self, model_path, question="schließ firefox"):
        fake = {"load_config": lambda: {"aiTinyModel": model_path}}
        with mock.patch.object(core, "resolve_tiny_model", lambda configured="": model_path), \
             mock.patch.object(core, "_h", lambda name: fake[name] if name in fake else getattr(core, name)):
            return core.router_untrained(question)

    def test_legacy_phase2d_stays_gated(self):
        self.assertTrue(self._gate("/tmp/models/shell-ai-tiny/phase2d_orpo-Q4_K_M.gguf"))

    def test_welle3_model_unlocks_new_tools(self):
        self.assertFalse(self._gate("/tmp/models/shell-ai-tiny/welle3b-Q4_K_M.gguf"))
        self.assertFalse(self._gate("/tmp/models/shell-ai-tiny/welle3-Q4_K_M.gguf"))

    def test_plain_questions_are_never_gated(self):
        self.assertFalse(self._gate("/tmp/models/shell-ai-tiny/phase2d_orpo-Q4_K_M.gguf", "wie spät ist es"))


if __name__ == "__main__":
    unittest.main()
