"""Item 2180: 20-sentence Shell AI gate (slots_verbatim guard, folder search, logging, isolated daemon stub)."""
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_host = _load("shell_ai_item2180", "MacShell/assets/shell-ai.py")
core = _host._core()


class SlotGuardTests(unittest.TestCase):
    def test_relative_defaults_and_20_sentence_actions(self):
        good = [
            ("mach mal leiser", {"tool": "adjust_volume", "args": {"delta": -10}}),
            ("mach mal heller", {"tool": "adjust_brightness", "args": {"delta": 10}}),
            ("mach mal dunkler", {"tool": "adjust_brightness", "args": {"delta": -10}}),
            ("mach bitte nicht stören an", {"tool": "set_dnd", "args": {"on": True}}),
            ("mach bitte den dunkelmodus an", {"tool": "set_appearance", "args": {"mode": "dark"}}),
            ("öffne meine downloads", {"tool": "open_folder", "args": {"name": "downloads"}}),
            ("stell die lautstärke auf 30", {"tool": "set_volume", "args": {"percent": 30}}),
            ("mach nen 10 minuten timer", {"tool": "start_timer", "args": {"minutes": 10}}),
            ("mach das fenster groß", {"tool": "arrange_window", "args": {"layout": "maximize"}}),
            ("mach die musik aus", {"tool": "media_control", "args": {"action": "pause"}}),
            ("stell bluetooth aus", {"tool": "set_bluetooth", "args": {"on": False}}),
            ("sei bitte leise", {"tool": "set_volume", "args": {"percent": 10}}),
        ]
        for q, action in good:
            self.assertTrue(core.slots_verbatim(q, [action]), f"guard rejected legitimate {action} for {q!r}")

    def test_invented_number_for_pause_is_rejected(self):
        # #18: "mach kurz pause mit der musik" must NEVER run start_timer minutes=25.
        self.assertFalse(core.slots_verbatim("mach kurz pause mit der musik", [{"tool": "start_timer", "args": {"minutes": 25}}]))

    def test_word_numbers_and_durations(self):
        for q, minutes in [
            ("timer zehn minuten", 10),
            ("timer eine halbe stunde", 30),
            ("timer eine stunde", 60),
            ("timer anderthalb stunden", 90),
            ("timer zwei stunden", 120),
            ("timer einundzwanzig minuten", 21),
        ]:
            self.assertTrue(core.slots_verbatim(q, [{"tool": "start_timer", "args": {"minutes": minutes}}]), q)
        self.assertFalse(core.slots_verbatim("timer zehn minuten", [{"tool": "start_timer", "args": {"minutes": 12}}]))

    def test_bool_and_enum_guard(self):
        self.assertFalse(core.slots_verbatim("mach kurz pause mit der musik", [{"tool": "set_dnd", "args": {"on": True}}]))
        self.assertFalse(core.slots_verbatim("öffne meine downloads", [{"tool": "open_folder", "args": {"name": "pictures"}}]))
        self.assertFalse(core.slots_verbatim("mach mal leiser", [{"tool": "set_appearance", "args": {"mode": "dark"}}]))
        self.assertFalse(core.slots_verbatim("such den ordner projekte", [{"tool": "search_folders", "args": {"query": "rechnungen"}}]))

    def test_schema_exposes_folder_and_relative_tools(self):
        names = {t["function"]["name"] for t in core.openai_tools()}
        for tool in ("adjust_volume", "adjust_brightness", "open_folder", "search_folders"):
            self.assertIn(tool, names)
        self.assertEqual(core.validate_action("open_folder", {"name": "downloads"}), {"tool": "open_folder", "args": {"name": "downloads"}})
        self.assertIsNone(core.validate_action("open_folder", {"name": "etc"}))
        self.assertEqual(core.validate_action("search_folders", {"query": "projekte", "open": True}),
                         {"tool": "search_folders", "args": {"query": "projekte", "open": True}})


class FolderSearchTests(unittest.TestCase):
    def test_search_folders_limits_and_ignore(self):
        with tempfile.TemporaryDirectory() as home:
            for rel in ("Projekte", "Sub/mein projekte ordner", ".cache/projekte", "node_modules/projekte", ".git/projekte"):
                os.makedirs(os.path.join(home, rel), exist_ok=True)
            with mock.patch.dict(os.environ, {"HOME": home}):
                hits = core.search_folders("projekte")
            rels = [os.path.relpath(h, home) for h in hits]
            self.assertIn("Projekte", rels)
            self.assertIn(os.path.join("Sub", "mein projekte ordner"), rels)
            self.assertFalse(any(r.startswith((".cache", "node_modules", ".git")) for r in rels), rels)
            # exact name ranks first
            self.assertEqual(rels[0], "Projekte")

    def test_server_fast_path_folder_sentences(self):
        self.assertEqual(core.server_fast_path("such den ordner projekte"),
                         {"tool": "search_folders", "args": {"query": "projekte"}})
        self.assertEqual(core.server_fast_path("wo ist der ordner fotos"),
                         {"tool": "search_folders", "args": {"query": "fotos"}})
        self.assertEqual(core.server_fast_path("öffne den ordner projekte"),
                         {"tool": "search_folders", "args": {"query": "projekte", "open": True}})

    def test_finish_search_folders_and_zero_hits_feedback(self):
        d = object.__new__(core.Daemon)
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, "Projekte"))
            with mock.patch.dict(os.environ, {"HOME": home}):
                found = d.finish({"actions": [{"tool": "search_folders", "args": {"query": "projekte", "open": True}}], "answer": ""})
                self.assertEqual(found["actions"], [])
                self.assertEqual(found["folderResults"][0]["query"], "projekte")
                self.assertTrue(any(h.endswith("Projekte") for h in found["folderResults"][0]["folders"]))
                self.assertEqual(found["answer"], "")
                self.assertTrue(found["openFolder"].startswith(home + os.sep))
                missing = d.finish({"actions": [{"tool": "search_folders", "args": {"query": "gibtsnicht123"}}], "answer": ""})
                self.assertEqual(missing["folderResults"], [{"query": "gibtsnicht123", "folders": []}])
                self.assertEqual(missing["answer"], "")
                self.assertEqual(missing["folders"], [])
                both = d.finish({"actions": [{"tool": "search_folders", "args": {"query": "projekte"}},
                                              {"tool": "search_folders", "args": {"query": "gibtsnicht123"}}], "answer": ""})
                self.assertEqual([r["query"] for r in both["folderResults"]], ["projekte", "gibtsnicht123"])

    def test_server_fast_path_folder_language_variants(self):
        for q in ["öffne meinen ordner projekte", "mach den ordner projekte auf", "mach mal den ordner projekte auf",
                  "mach meinen projekte ordner auf", "öffne meinen projekte ordner", "mach den projekte ordner auf",
                  "starte den projekte ordner", "zeig mir meinen ordner projekte",
                  "kannst du den ordner projekte öffnen", "kannst du mir den ordner projekte zeigen"]:
            self.assertEqual(core.server_fast_path(q), {"tool": "search_folders", "args": {"query": "projekte", "open": True}}, q)
        for q in ["wo ist mein ordner projekte", "finde meinen ordner projekte", "such meinen projekte ordner",
                  "suche nach meinem ordner projekte"]:
            self.assertEqual(core.server_fast_path(q), {"tool": "search_folders", "args": {"query": "projekte"}}, q)
        self.assertIsNone(core.server_fast_path("mach den ordner projekte zu"))
        self.assertIsNone(core.server_fast_path("mach den ordner projekte"))
        self.assertIsNone(core.server_fast_path("mach mir den ordner projekte"))

    def test_search_folders_umlaut_folding_and_exact_first(self):
        with tempfile.TemporaryDirectory() as home:
            for name in ("Büro", "Buero", "Übungen", "Küche", "Ärzte"):
                os.makedirs(os.path.join(home, name))
            with mock.patch.dict(os.environ, {"HOME": home}):
                rels = lambda q: [os.path.relpath(h, home) for h in core.search_folders(q)]
                self.assertIn("Büro", rels("buero"))
                self.assertIn("Übungen", rels("uebungen"))
                self.assertIn("Küche", rels("kueche"))
                self.assertIn("Ärzte", rels("aerzte"))
                self.assertEqual(rels("Büro")[0], "Büro")
                self.assertEqual(rels("Buero")[0], "Buero")

    def test_bare_file_search_allows_foto_bild_but_blocks_single_word(self):
        self.assertEqual(core.server_fast_path("suche nach urlaub fotos"),
                         {"tool": "search_files", "args": {"query": "urlaub fotos"}})
        self.assertEqual(core.server_fast_path("suche nach urlaub bilder"),
                         {"tool": "search_files", "args": {"query": "urlaub bilder"}})
        self.assertIsNone(core.server_fast_path("suche nach bildern"))
        self.assertIsNone(core.server_fast_path("suche nach fotos"))


class DaemonRoutingStubTests(unittest.TestCase):
    def _daemon(self, wire):
        d = object.__new__(core.Daemon)
        d.router = SimpleNamespace(warmed=False, stop_llama=lambda: None, _is_healthy=lambda: True, _ka=None)
        d._prepare_backend = lambda force_chat=False: (None, ("127.0.0.1", 1, "k"))
        d._answer_chat = lambda question, host, port, key, *a, **k: {"ok": True, "answer": "chat fallback", "actions": [], "action": None}

        def fake_http(host, port, method, path, body, key, timeout):
            return 200, {"choices": [{"message": {"content": wire}}]}
        return d, {"http_json": fake_http, "load_config": lambda: {"aiEnabled": True}}

    def test_rejected_action_logs_structured_event_and_falls_back(self):
        with tempfile.TemporaryDirectory() as cache:
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": cache}):
                d, host = self._daemon("start_timer minutes=25")
                with mock.patch.object(core, "_HOST", host):
                    res = d._answer_tiny("mach kurz pause mit der musik", "127.0.0.1", 1, "k")
            self.assertEqual(res["answer"], "chat fallback")
            self.assertEqual(res.get("actions", []), [])
            log = pathlib.Path(cache) / "macshell" / "shell-ai-diag.log"
            self.assertTrue(log.is_file(), "diagnostic log must be written")
            lines = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines() if l.strip()]
            events = [r["event"] for r in lines]
            self.assertIn("action_rejected", events)
            rej = next(r for r in lines if r["event"] == "action_rejected")
            self.assertEqual(rej["reason"], "slots_verbatim")
            self.assertIn("start_timer.minutes", rej["slots"])
            payload = json.dumps({k: v for k, v in rej.items() if k != "ts"})
            self.assertNotIn("25", payload, "slot value must not be logged")
            self.assertNotIn("pause", payload, "raw private question must not be logged")

    def test_valid_action_still_executes_in_stub_daemon(self):
        d, host = self._daemon("set_volume percent=30")
        with mock.patch.object(core, "_HOST", host):
            res = d._answer_tiny("stell die lautstärke auf 30", "127.0.0.1", 1, "k")
        self.assertEqual(res["actions"], [{"tool": "set_volume", "args": {"percent": 30}}])

    def test_unknown_tool_wire_is_chat_fallback(self):
        with tempfile.TemporaryDirectory() as cache:
            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": cache}):
                d, host = self._daemon("fliegen_to_mars height=100")
                with mock.patch.object(core, "_HOST", host):
                    res = d._answer_tiny("flieg mich zum mars", "127.0.0.1", 1, "k")
            self.assertEqual(res["answer"], "chat fallback")


if __name__ == "__main__":
    unittest.main()
