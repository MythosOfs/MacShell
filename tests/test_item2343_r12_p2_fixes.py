"""Item 2343 (R12 P2): German Shell AI setup errors when the UI language is de, English for en."""
import importlib.util
import os
import pathlib
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "assets" / "shell-ai.py"


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


host = _load("shell_ai_item2343", "MacShell/assets/shell-ai.py")
core = host._core()


class ShellAiLanguageTests(unittest.TestCase):
    def _daemon(self, cfg):
        d = core.Daemon.__new__(core.Daemon)
        core.LlamaSlot.__init__(d)
        d.router = core.LlamaSlot()
        return d

    def test_no_model_message_german_vs_english(self):
        cfg = {**host.load_config(), "aiEnabled": True, "aiTinyEnabled": False, "aiEndpoint": "", "aiModel": ""}
        d = self._daemon(cfg)
        with unittest.mock.patch.object(host, "load_config", lambda: cfg), \
                unittest.mock.patch.object(core, "select_auto_model", lambda: ""):
            err_de, backend = d._prepare_backend(lang="de")
            self.assertIsNone(backend)
            self.assertEqual(err_de["error"], "no-model")
            self.assertIn("Kein kleines Modell gesetzt", err_de["answer"])
            self.assertNotIn("No small model", err_de["answer"])
            err_en, _ = d._prepare_backend(lang="en")
            self.assertEqual(err_en["answer"], "No small model is set. Choose a GGUF (1.5–4B) in System Settings → Menu Bar.")
            err_region, _ = d._prepare_backend(lang="de_DE")
            self.assertIn("Kein kleines Modell gesetzt", err_region["answer"])
            err_default, _ = d._prepare_backend()
            self.assertIn("No small model", err_default["answer"])

    def test_endpoint_error_german(self):
        cfg = {**host.load_config(), "aiEnabled": True, "aiEndpoint": "http://example.com:8080"}
        d = self._daemon(cfg)
        with unittest.mock.patch.object(host, "load_config", lambda: cfg):
            err_de, _ = d._prepare_backend(lang="de")
            err_en, _ = d._prepare_backend(lang="en")
        self.assertEqual(err_de["error"], "endpoint")
        self.assertIn("lokalen Endpunkt", err_de["answer"])
        self.assertIn("local endpoint", err_en["answer"])

    def test_answer_threads_language_to_prepare_backend(self):
        cfg = {**host.load_config(), "aiEnabled": True, "aiTinyEnabled": False, "aiEndpoint": "", "aiModel": ""}
        d = self._daemon(cfg)
        with unittest.mock.patch.object(host, "load_config", lambda: cfg), \
                unittest.mock.patch.object(core, "select_auto_model", lambda: ""):
            out = d.answer("mach das licht an", lang="de")
        self.assertEqual(out["error"], "no-model")
        self.assertIn("Kein kleines Modell gesetzt", out["answer"])

    def test_screen_setup_error_german_vs_english(self):
        cfg = {**host.load_config(), "aiEnabled": True, "aiVisionEnabled": True, "aiVisionEndpoint": ""}
        d = self._daemon(cfg)
        d.ensure_vision = lambda model, mmproj: "the vision model did not start in time"
        with unittest.mock.patch.object(host, "load_config", lambda: cfg), \
                unittest.mock.patch.object(core, "capture_screen_b64", lambda: ("aGVsbG8=", {}, None)), \
                unittest.mock.patch.object(core, "resolve_vision_model", lambda m: "/m.gguf"), \
                unittest.mock.patch.object(core, "resolve_vision_mmproj", lambda m: "/mm.bin"):
            de = d.answer_screen("Was sehe ich?", lang="de")
            en = d.answer_screen("What do I see?", lang="en")
        self.assertEqual(de["error"], "server")
        self.assertIn("konnte das Vision-Modell nicht starten", de["answer"])
        self.assertIn("could not start the vision model", en["answer"])

    def test_prepare_for_keeps_legacy_mock_compatible(self):
        d = self._daemon({})
        calls = []
        d._prepare_backend = lambda force_chat=False: calls.append(force_chat) or (None, ("h", 1, "k"))
        self.assertEqual(d._prepare_for(force_chat=True, lang=""), (None, ("h", 1, "k")))
        self.assertEqual(calls, [True])


if __name__ == "__main__":
    unittest.main()
