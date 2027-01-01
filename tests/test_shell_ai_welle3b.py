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
        self.assertFalse(core.slots_verbatim("mach die musik aus", [{"tool": "media_control", "args": {"action": "play_pause"}}]))
        self.assertFalse(core.slots_verbatim("fenster wiederherstellen", [{"tool": "arrange_window", "args": {"layout": "float"}}]))


class WorkspaceGuardTest(unittest.TestCase):
    def test_rejects_numbers_in_math_and_knowledge_questions(self):
        bad = [
            ("rechne 17 mal 23", "switch_workspace", 23),
            ("was ist 23 mal 2", "switch_workspace", 23),
            ("erkläre mir 42", "move_to_workspace", 42),
            ("wie viele tage hat februar 2024", "switch_workspace", 2024),
            ("was ist auf desktop 2?", "switch_workspace", 2),
            ("was ist auf desktop 2", "switch_workspace", 2),
            ("sag mir, was auf desktop 2 läuft", "switch_workspace", 2),
            ("erkläre mir desktop 2", "switch_workspace", 2),
            ("bitte erkläre mir den aufbau von desktop 2", "switch_workspace", 2),
            ("kannst du mir sagen, ob desktop 2 aktiv ist", "switch_workspace", 2),
            ("is desktop 2 active", "switch_workspace", 2),
            ("geh zu desktop 2?", "switch_workspace", 2),
            ("rechne w mal 2.", "switch_workspace", 2),
            ("rechne w mal 2.", "move_to_workspace", 2),
            ("gib mir informationen über desktop 2", "switch_workspace", 2),
            ("berechne die fläche von kreis 2", "switch_workspace", 2),
            ("zeig mir informationen über desktop 2", "switch_workspace", 2),
            ("kannst du mir die fläche von kreis 2 zeigen", "switch_workspace", 2),
            ("kannst du mir die fläche von kreis 2 zeigen", "move_to_workspace", 2),
            ("fläche von kreis 2", "switch_workspace", 2),
            ("fläche von kreis 2", "move_to_workspace", 2),
            ("surface 2 und was kostet sie", "switch_workspace", 2),
            ("surface 2 und was kostet sie", "move_to_workspace", 2),
            ("Surface 2 und 3 Preise", "switch_workspace", 2),
            ("Surface 2 und 3 Preise", "move_to_workspace", 2),
            ("Surface 2 und zeig mir die Preise dafür", "switch_workspace", 2),
            ("Surface 2 und zeig mir die Preise dafür", "move_to_workspace", 2),
            ("Kannst du Desktop zwei und Desktop drei gegenüberstellen", "switch_workspace", 2),
            ("Kannst du Desktop zwei und Desktop drei gegenüberstellen", "move_to_workspace", 2),
            ("Kannst du Desktop zwei und Desktop drei gegenüberstellen", "switch_workspace", 3),
            ("gehört das fenster auf desktop 2", "switch_workspace", 2),
            ("gehört das fenster auf desktop 2", "move_to_workspace", 2),
            ("deaktiviere monitor 2", "switch_workspace", 2),
            ("deaktiviere monitor 2", "move_to_workspace", 2),
            ("öffne das fenster auf desktop 2", "switch_workspace", 2),
            ("öffne das fenster auf desktop 2", "move_to_workspace", 2),
            ("Kannst du mir Bewegungen auf Desktop 2 zeigen", "switch_workspace", 2),
            ("Kannst du mir Bewegungen auf Desktop 2 zeigen", "move_to_workspace", 2),
            ("Zeig mir die Verschiebungen auf Desktop 2", "switch_workspace", 2),
            ("Zeig mir die Verschiebungen auf Desktop 2", "move_to_workspace", 2),
            ("Erkläre mir die Wechselwirkungen auf Desktop 2", "switch_workspace", 2),
            ("Erkläre mir die Wechselwirkungen auf Desktop 2", "move_to_workspace", 2),
            ("Desktop 2 und schick mir die Unterlagen dazu", "switch_workspace", 2),
            ("Desktop 2 und schick mir die Unterlagen dazu", "move_to_workspace", 2),
            ("Surface 2 und sein Prozessor sind schnell", "switch_workspace", 2),
            ("Surface 2 und sein Prozessor sind schnell", "move_to_workspace", 2),
            ("desktop 2 geht", "switch_workspace", 2),
            ("desktop 2 geht", "move_to_workspace", 2),
            ("geht das fenster auf desktop 2", "switch_workspace", 2),
            ("geht das fenster auf desktop 2", "move_to_workspace", 2),
            ("desktop 2 wechselt", "switch_workspace", 2),
            ("desktop 2 wechselt", "move_to_workspace", 2),
            ("Meine Zusammenfassung zu Desktop 2", "switch_workspace", 2),
            ("Meine Zusammenfassung zu Desktop 2", "move_to_workspace", 2),
            ("kannst du mir den aufbau von desktop 2 zeigen", "switch_workspace", 2),
            ("kannst du mir den aufbau von desktop 2 zeigen", "move_to_workspace", 2),
            ("kannst du mir details über desktop 2 zeigen", "switch_workspace", 2),
            ("kannst du mir details über desktop 2 zeigen", "move_to_workspace", 2),
            ("Mach mir eine Liste der Fenster auf Desktop 2", "switch_workspace", 2),
            ("Mach mir eine Liste der Fenster auf Desktop 2", "move_to_workspace", 2),
            ("Schick mir die Liste der Fenster auf Desktop 2", "switch_workspace", 2),
            ("Schick mir die Liste der Fenster auf Desktop 2", "move_to_workspace", 2),
            ("Schick mir die Unterlagen auf Desktop 2", "switch_workspace", 2),
            ("Schick mir die Unterlagen auf Desktop 2", "move_to_workspace", 2),
            ("Desktop 2 und mach mir dazu eine Liste der Fenster", "switch_workspace", 2),
            ("Desktop 2 und mach mir dazu eine Liste der Fenster", "move_to_workspace", 2),
            ("mach mir dazu eine Liste der Fenster und Desktop 2", "switch_workspace", 2),
            ("mach mir dazu eine Liste der Fenster und Desktop 2", "move_to_workspace", 2),
            ("kannst du mir eine analyse auf desktop 2 machen", "switch_workspace", 2),
            ("kannst du mir eine analyse auf desktop 2 machen", "move_to_workspace", 2),
            ("can i switch to workspace 2", "switch_workspace", 2),
            ("can i switch to workspace 2", "move_to_workspace", 2),
            ("could i move this window to workspace 2", "switch_workspace", 2),
            ("could i move this window to workspace 2", "move_to_workspace", 2),
            ("Kannst du mir Switch auf Desktop 2 zeigen", "switch_workspace", 2),
            ("Kannst du mir Switch auf Desktop 2 zeigen", "move_to_workspace", 2),
            ("Kannst du mir Move auf Desktop 2 zeigen", "switch_workspace", 2),
            ("Kannst du mir Move auf Desktop 2 zeigen", "move_to_workspace", 2),
            ("geh zu der Seite 2", "switch_workspace", 2),
            ("geh zu der Seite 2", "move_to_workspace", 2),
            ("auf der Seite 2", "switch_workspace", 2),
            ("auf der Seite 2", "move_to_workspace", 2),
            ("schieb das fenster auf das Kapitel 2", "switch_workspace", 2),
            ("schieb das fenster auf das Kapitel 2", "move_to_workspace", 2),
            ("Desktop 2, ist das Fenster maximiert", "switch_workspace", 2),
            ("Desktop 2, ist das Fenster maximiert", "move_to_workspace", 2),
            ("Deine Übersicht über Desktop 2", "switch_workspace", 2),
            ("Deine Übersicht über Desktop 2", "move_to_workspace", 2),
            ("Mach mir eine Gegenüberstellung von Desktop 2 und Desktop 3", "switch_workspace", 3),
            ("Mach mir eine Gegenüberstellung von Desktop 2 und Desktop 3", "move_to_workspace", 3),
            ("Mach mir eine Zusammenfassung und Desktop 3", "switch_workspace", 3),
            ("Mach mir eine Zusammenfassung und Desktop 3", "move_to_workspace", 3),
            ("Geh auf die Arbeitsfläche zweimal", "switch_workspace", 2),
            ("Geh auf die Arbeitsfläche zweimal", "move_to_workspace", 2),
            ("Schieb das Fenster auf die Arbeitsfläche zweimal", "switch_workspace", 2),
            ("Schieb das Fenster auf die Arbeitsfläche zweimal", "move_to_workspace", 2),
            ("geh zu desktop einmal", "switch_workspace", 1),
            ("geh zu desktop 2mal", "switch_workspace", 2),
            ("mach das fenster auf desktop 2 zu", "switch_workspace", 2),
            ("mach das fenster auf desktop 2 zu", "move_to_workspace", 2),
            ("mach das fenster auf desktop 2 auf", "switch_workspace", 2),
            ("mach das fenster auf desktop 2 auf", "move_to_workspace", 2),
            ("deaktiviere mir den monitor 2", "switch_workspace", 2),
            ("deaktiviere mir den monitor 2", "move_to_workspace", 2),
            ("Desktop 2 und wie viele Fenster hat er?", "switch_workspace", 2),
            ("kannst du mir den monitor 2 deaktivieren", "switch_workspace", 2),
            ("kannst du mir den monitor 2 deaktivieren", "move_to_workspace", 2),
            ("Fläche 2,5 * 4", "switch_workspace", 2),
            ("Fläche 2,5 * 4", "move_to_workspace", 2),
            ("kannst du desktop 2 beschreiben", "switch_workspace", 2),
            ("kannst du desktop 2 beschreiben", "move_to_workspace", 2),
            ("kannst du auf desktop 2 nachsehen, was läuft", "switch_workspace", 2),
            ("kannst du auf desktop 2 nachsehen, was läuft", "move_to_workspace", 2),
            ("kannst du auf desktop 2 und 3 nachsehen", "switch_workspace", 2),
            ("kannst du auf desktop 2 und 3 nachsehen", "move_to_workspace", 2),
            ("kannst du desktop 2 und 3 beschreiben", "switch_workspace", 2),
            ("kannst du desktop 2 und 3 beschreiben", "move_to_workspace", 2),
            ("Erkläre mir die Befehle: geh zu 2 und wechsel auf Desktop 3", "switch_workspace", 3),
            ("Erkläre mir die Befehle: geh zu 2 und wechsel auf Desktop 3", "move_to_workspace", 3),
            ("Erkläre mir die Befehle: geh zu 2 und zeig mir Desktop 3", "switch_workspace", 3),
            ("Erkläre mir die Befehle: geh zu 2 und zeig mir Desktop 3", "move_to_workspace", 3),
            ("kannst du mir die Befehle erklären: geh zu 2 und wechsel auf Desktop 3", "switch_workspace", 3),
            ("kannst du mir die Befehle erklären: geh zu 2 und wechsel auf Desktop 3", "move_to_workspace", 3),
            ('zeig mir die befehle "stell den ton auf 30 und wechsel auf desktop 3 und mach den ton auf 40".', "switch_workspace", 3),
            ('zeig mir die befehle "stell den ton auf 30 und wechsel auf desktop 3 und mach den ton auf 40".', "move_to_workspace", 3),
            ('Zeig mir die Befehle ‚stell den ton auf 30 und wechsel auf desktop 3 und mach den ton auf 40‘.', "switch_workspace", 3),
            ('Zeig mir die Befehle ‚stell den ton auf 30 und wechsel auf desktop 3 und mach den ton auf 40‘.', "move_to_workspace", 3),
            ("Surface 2 und Switch - bitte vergleichen", "switch_workspace", 2),
            ("Surface 2 und Switch bitte vergleichen", "switch_workspace", 2),
            ("Surface 2 und Switch - bitte vergleichen", "move_to_workspace", 2),
            ("Surface 2 und Switch Preise", "switch_workspace", 2),
            ("Surface 2 und Switch Preise", "move_to_workspace", 2),
            ("Zeig mir die Unterschiede zwischen Desktop 2 und Desktop 3", "switch_workspace", 3),
            ("Zeig mir die Unterschiede zwischen Desktop 2 und Desktop 3", "move_to_workspace", 3),
            ("Zeig mir die Unterschiede zwischen Desktop 2 und Desktop 3", "switch_workspace", 2),
            ("Zeig mir die Unterschiede zwischen diesem Desktop und Desktop 3.", "switch_workspace", 3),
            ("Zeig mir die Unterschiede zwischen diesem Desktop und Desktop 3.", "move_to_workspace", 3),
        ]
        for q, tool, number in bad:
            self.assertFalse(core.slots_verbatim(q, [{"tool": tool, "args": {"number": number}}]), (q, tool, number))

    def test_accepts_workspace_and_desktop_phrases(self):
        good = [
            ("auf 2", "switch_workspace", 2),
            ("geh zu arbeitsfläche 3", "switch_workspace", 3),
            ("workspace 4", "switch_workspace", 4),
            ("desktop 2", "switch_workspace", 2),
            ("wechsel auf arbeitsfläche 3", "switch_workspace", 3),
            ("geh mal auf desktop 1", "switch_workspace", 1),
            ("arbeitsfläche 5", "switch_workspace", 5),
            ("switch to workspace 4", "switch_workspace", 4),
            ("schiebe das fenster bitte auf arbeitsfläche 4", "move_to_workspace", 4),
            ("geh zu 2", "switch_workspace", 2),
            ("auf einundzwanzig", "switch_workspace", 21),
            ("desktop einundzwanzig", "switch_workspace", 21),
            ("bitte geh zu 2", "switch_workspace", 2),
            ("geh zu desktop nummer 2", "switch_workspace", 2),
            ("kannst du das fenster auf arbeitsfläche 8 verschieben", "move_to_workspace", 8),
            ("kannst du auf desktop 2 wechseln", "switch_workspace", 2),
            ("kannst du auf schreibtisch 2 wechseln", "switch_workspace", 2),
            ("geh zu arbeitsbereich 3", "switch_workspace", 3),
            ("zeig mir arbeitsfläche 6", "switch_workspace", 6),
            ("take me to workspace 2", "switch_workspace", 2),
            ("mach mal arbeitsfläche 4 auf", "switch_workspace", 4),
            ("send the window to workspace 6", "move_to_workspace", 6),
            ("put this window on workspace 3", "move_to_workspace", 3),
            ("bitte auf workspace 7 wechseln", "switch_workspace", 7),
            ("fenster auf arbeitsfläche 5 schieben", "move_to_workspace", 5),
            ("fenster auf desktop 5 schieben bitte", "move_to_workspace", 5),
            ("geh auf meinen desktop 2", "switch_workspace", 2),
            ("schieb das fenster auf meinen desktop 2", "move_to_workspace", 2),
            ("auf meinen desktop 2", "switch_workspace", 2),
            ("kannst du mir den desktop 2 zeigen", "switch_workspace", 2),
            ("geh zum desktop 2", "switch_workspace", 2),
            ("zeig mir unseren desktop 2", "switch_workspace", 2),
            ("kannst du mir deinen desktop 2 zeigen", "switch_workspace", 2),
            ("kannst du mir das desktop 2 zeigen", "switch_workspace", 2),
            ("schieb bitte das fenster auf desktop 2", "move_to_workspace", 2),
            ("schieb bitte das terminal auf desktop 2", "move_to_workspace", 2),
            ("kannst du bitte das fenster auf desktop 2 schieben", "move_to_workspace", 2),
            ("meinen desktop 2", "switch_workspace", 2),
            ("meinen desktop 2", "move_to_workspace", 2),
            ("springe zu workspace 2", "switch_workspace", 2),
            ("geh kurz zu workspace 2", "switch_workspace", 2),
            ("schieb das aktive fenster auf desktop 2", "move_to_workspace", 2),
            ("schieb dieses fenster auf desktop 2", "move_to_workspace", 2),
            ("das fenster auf desktop 2 schieben", "move_to_workspace", 2),
            ("dieses fenster auf desktop 2 schieben", "move_to_workspace", 2),
            ("can you switch to workspace 2", "switch_workspace", 2),
            ("could you switch to workspace 2", "switch_workspace", 2),
            ("kannst du bitte wechseln zu workspace 2", "switch_workspace", 2),
            ("can you please move this window to workspace 2", "move_to_workspace", 2),
            ("geh zu 2!", "switch_workspace", 2),
            ("geh zu desktop 2, bitte", "switch_workspace", 2),
            ("schieb das thunderbird-fenster auf desktop 2", "move_to_workspace", 2),
            ("geh zu dem desktop 2", "switch_workspace", 2),
            ("fenster auf desktop zwei schieben", "move_to_workspace", 2),
            ("take the window to workspace 2", "move_to_workspace", 2),
            ("fenster auf desktop 2 stellen", "move_to_workspace", 2),
            ("fenster auf desktop 2 bringen", "move_to_workspace", 2),
            ("kannst du das fenster auf desktop 2 setzen", "move_to_workspace", 2),
            ("das aktive fenster auf desktop 2 schieben", "move_to_workspace", 2),
            ("move mal auf workspace 9", "move_to_workspace", 9),
            ("move the focused window to workspace 2", "move_to_workspace", 2),
            ("move the Switch window to workspace 2", "move_to_workspace", 2),
            ("switch this window to workspace 2", "move_to_workspace", 2),
            ("move it to workspace 2", "move_to_workspace", 2),
            ("das fenster auf desktop 2 wechseln", "move_to_workspace", 2),
            ("meinen neuen desktop 2", "switch_workspace", 2),
            ("Ich will auf Desktop 2 wechseln", "switch_workspace", 2),
            ("Ich möchte das Fenster auf Desktop 2 verschieben", "move_to_workspace", 2),
            ("schieb das Terminal auf Desktop 2", "move_to_workspace", 2),
            ("schieb das Terminal bitte auf Desktop 2", "move_to_workspace", 2),
            ("meinen neuen desktop 2", "move_to_workspace", 2),
            ("geh zu desktop mit der nummer 2", "switch_workspace", 2),
            ("geh zu desktop 2 mal", "switch_workspace", 2),
            ("schieb das fenster auf desktop mit der nummer 2", "move_to_workspace", 2),
            ("schieb es auf desktop 2", "move_to_workspace", 2),
            ("es auf desktop 2 schieben", "move_to_workspace", 2),
            ("schieb das fokussierte fenster auf desktop 2", "move_to_workspace", 2),
            ("schieb mir das auf desktop 2", "move_to_workspace", 2),
            ("schick mir das auf desktop 2", "move_to_workspace", 2),
            ("bring mir das auf desktop 2", "move_to_workspace", 2),
            ("schick mir auf das desktop 2", "switch_workspace", 2),
            ("geh zu desktop mit nummer 2", "switch_workspace", 2),
            ("wechsele zu workspace 2", "switch_workspace", 2),
            ("Zeig mir Desktop 2 an", "switch_workspace", 2),
            ("schieb das fenster auf desktop 2, bitte", "move_to_workspace", 2),
            ("go to 2 please", "switch_workspace", 2),
            ("schieb das fenster auf desktop 2!", "move_to_workspace", 2),
        ]
        for q, tool, number in good:
            self.assertTrue(core.slots_verbatim(q, [{"tool": tool, "args": {"number": number}}]), (q, tool, number))

    def test_accepts_multi_action_sentence(self):
        self.assertTrue(core.slots_verbatim("stell den ton auf 30 und schieb das aktive fenster auf desktop 2",
                                            [{"tool": "set_volume", "args": {"percent": 30}},
                                             {"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("schieb das fenster auf desktop 2, dann mach den ton auf 30",
                                            [{"tool": "move_to_workspace", "args": {"number": 2}},
                                             {"tool": "set_volume", "args": {"percent": 30}}]))
        self.assertTrue(core.slots_verbatim("schieb das fenster auf desktop 2 und wechsle auf desktop 3",
                                            [{"tool": "move_to_workspace", "args": {"number": 2}},
                                             {"tool": "switch_workspace", "args": {"number": 3}}]))
        self.assertTrue(core.slots_verbatim("ton auf 30 und geh zu desktop 2",
                                            [{"tool": "set_volume", "args": {"percent": 30}},
                                             {"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("ton auf 30 und schieb das fenster auf desktop 2",
                                            [{"tool": "set_volume", "args": {"percent": 30}},
                                             {"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("schalte bluetooth aus und wechsle auf arbeitsfläche 2",
                                            [{"tool": "set_bluetooth", "args": {"on": False}},
                                             {"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("fenster auf desktop 5 schieben und mach den ton auf 30",
                                            [{"tool": "move_to_workspace", "args": {"number": 5}},
                                             {"tool": "set_volume", "args": {"percent": 30}}]))
        self.assertTrue(core.slots_verbatim("dreh den ton auf 40 und geh zu desktop 2",
                                            [{"tool": "set_volume", "args": {"percent": 40}},
                                             {"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("desktop 2 und stell bluetooth an",
                                            [{"tool": "switch_workspace", "args": {"number": 2}},
                                             {"tool": "set_bluetooth", "args": {"on": True}}]))
        self.assertTrue(core.slots_verbatim("suche nach docker und geh zu desktop 2",
                                            [{"tool": "search_files", "args": {"query": "docker"}},
                                             {"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("die lautstärke auf 30 und geh zu workspace 2",
                                            [{"tool": "set_volume", "args": {"percent": 30}},
                                             {"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("volume 50 und schieb das fenster auf workspace 2",
                                            [{"tool": "set_volume", "args": {"percent": 50}},
                                             {"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("geh zu workspace 2 und stelle die lautstärke auf 30",
                                            [{"tool": "switch_workspace", "args": {"number": 2}},
                                             {"tool": "set_volume", "args": {"percent": 30}}]))
        self.assertTrue(core.slots_verbatim("schieb das fenster auf workspace 2 und volume 50",
                                             [{"tool": "move_to_workspace", "args": {"number": 2}},
                                              {"tool": "set_volume", "args": {"percent": 50}}]))
        self.assertTrue(core.slots_verbatim("schieb das Terminal auf Desktop 2 und stell den Ton auf 30",
                                            [{"tool": "move_to_workspace", "args": {"number": 2}},
                                             {"tool": "set_volume", "args": {"percent": 30}}]))
        self.assertTrue(core.slots_verbatim("geh zu workspace 2 und schieb das fenster auf die linke hälfte",
                                            [{"tool": "switch_workspace", "args": {"number": 2}},
                                             {"tool": "arrange_window", "args": {"layout": "left"}}]))
        self.assertTrue(core.slots_verbatim("geh zu workspace 2 und timer 5 min",
                                            [{"tool": "switch_workspace", "args": {"number": 2}},
                                             {"tool": "start_timer", "args": {"minutes": 5}}]))
        self.assertTrue(core.slots_verbatim("geh zu workspace 2 und bildschirmhelligkeit 80",
                                            [{"tool": "switch_workspace", "args": {"number": 2}},
                                             {"tool": "set_brightness", "args": {"percent": 80}}]))
        self.assertTrue(core.slots_verbatim("leg das fenster auf desktop 2",
                                            [{"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("Desktop 2 und wie viele Fenster hat er?", [
            {"tool": "switch_workspace", "args": {"number": 2}},
            {"tool": "focus_window", "args": {"query": "wie viele Fenster hat er?"}}]))
        self.assertFalse(core.slots_verbatim("move the focused window to workspace 2",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("move the Switch window to workspace 2",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("switch this window to workspace 2",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("geh zu desktop 2 und timer zwei stunden", [
            {"tool": "switch_workspace", "args": {"number": 2}},
            {"tool": "start_timer", "args": {"minutes": 120}}]))
        self.assertTrue(core.slots_verbatim("schieb das fenster auf desktop 2 und timer zwei stunden", [
            {"tool": "move_to_workspace", "args": {"number": 2}},
            {"tool": "start_timer", "args": {"minutes": 120}}]))
        for q in ("geh zu desktop 2 und öffne ein terminal",
                  'geh zu desktop 2 und öffne "Terminal"'):
            self.assertTrue(core.slots_verbatim(q, [
                {"tool": "switch_workspace", "args": {"number": 2}},
                {"tool": "open_app", "args": {"name": "Terminal"}}]), q)
        self.assertFalse(core.slots_verbatim("move it to workspace 2",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("das fenster auf desktop 2 wechseln",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("Ich will auf Desktop 2 wechseln",
                                             [{"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("Ich möchte das Fenster auf Desktop 2 verschieben",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("Zeig mir Desktop 2 an",
                                             [{"tool": "move_to_workspace", "args": {"number": 2}}]))
        for q in ("geh zu desktop 2 und öffne teamspeak 3",
                  'geh zu desktop 2 und öffne "TeamSpeak 3"'):
            self.assertTrue(core.slots_verbatim(q, [
                {"tool": "switch_workspace", "args": {"number": 2}},
                {"tool": "open_app", "args": {"name": "TeamSpeak 3"}}]), q)
        for q, tool in (('geh zu desktop 2 und suche nach "python 3 und docker"', "switch_workspace"),
                        ('schieb das fenster auf desktop 2 und suche nach "python 3 und docker"', "move_to_workspace")):
            self.assertTrue(core.slots_verbatim(q, [
                {"tool": tool, "args": {"number": 2}},
                {"tool": "search_files", "args": {"query": "python 3 und docker"}}]), q)
        self.assertTrue(core.slots_verbatim('geh zu desktop 2 und suche nach "docker compose"',
                                            [{"tool": "switch_workspace", "args": {"number": 2}},
                                             {"tool": "search_files", "args": {"query": "docker compose"}}]))
        cases = [
            ("geh zu desktop 2 und suche nach python 3", "python 3", "switch_workspace"),
            ('geh zu desktop 2 und suche nach "python 3"', "python 3", "switch_workspace"),
            ("geh zu desktop 2 und suche nach git befehle", "git befehle", "switch_workspace"),
            ("geh zu desktop 2 und suche nach was kostet 3?", "was kostet 3?", "switch_workspace"),
            ("suche nach desk und geh zu desktop 2", "desk", "switch_workspace"),
            ("suche nach work und schieb das fenster auf workspace 2", "work", "move_to_workspace"),
            ("suche nach desktop und geh zu desktop 2", "desktop", "switch_workspace"),
            ("suche nach desktop und schieb das fenster auf desktop 2", "desktop", "move_to_workspace"),
        ]
        for q, query, tool in cases:
            self.assertTrue(core.slots_verbatim(q, [
                {"tool": tool, "args": {"number": 2}},
                {"tool": "search_files", "args": {"query": query}}]), q)

    def test_rejects_workspace_number_from_compound_nouns(self):
        q = "geh zu workspace 2 und bildschirmhelligkeit 80"
        for tool in ("switch_workspace", "move_to_workspace"):
            self.assertFalse(core.slots_verbatim(q, [{"tool": tool, "args": {"number": 80}},
                                                     {"tool": "set_brightness", "args": {"percent": 80}}]))
        q2 = "geh zu workspace 2 und monitorauflösung 80"
        for tool in ("switch_workspace", "move_to_workspace"):
            self.assertFalse(core.slots_verbatim(q2, [{"tool": tool, "args": {"number": 80}},
                                                      {"tool": "set_brightness", "args": {"percent": 80}}]))

    def test_rejects_wrong_number_even_with_workspace_cue(self):
        self.assertFalse(core.slots_verbatim("geh zu workspace 2", [{"tool": "switch_workspace", "args": {"number": 3}}]))
        self.assertFalse(core.slots_verbatim("geh zu workspace 2", [{"tool": "move_to_workspace", "args": {"number": 3}}]))

    def test_rejects_wrong_tool_for_switch_verb(self):
        self.assertFalse(core.slots_verbatim("kannst du mir das fenster auf desktop 2 zeigen",
                                             [{"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("kannst du mir das fenster auf desktop 2 zeigen",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        for q in ("zeig es auf desktop 2", "kannst du mir es auf desktop 2 zeigen"):
            for tool in ("switch_workspace", "move_to_workspace"):
                self.assertFalse(core.slots_verbatim(q, [{"tool": tool, "args": {"number": 2}}]), (q, tool))
        self.assertFalse(core.slots_verbatim("take the window to workspace 2",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("fenster auf desktop 2 stellen",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("fenster auf desktop 2 bringen",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("take me to workspace 2",
                                             [{"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("schick mich auf desktop 2",
                                             [{"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("schieb mir das auf desktop 2",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("schick mir das auf desktop 2",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("bring mir das auf desktop 2",
                                             [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("schick mir auf das desktop 2",
                                             [{"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("schieb mich auf desktop 2",
                                             [{"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("schieb mich auf desktop 2",
                                            [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("move me to workspace 2",
                                             [{"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("move me to workspace 2",
                                            [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim("schick mich auf desktop 2",
                                            [{"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim("wechsle auf desktop 3", [{"tool": "move_to_workspace", "args": {"number": 3}}]))
        self.assertTrue(core.slots_verbatim("wechsle auf desktop 3", [{"tool": "switch_workspace", "args": {"number": 3}}]))

    def test_rejects_swapped_workspace_targets(self):
        q = "schieb das fenster auf desktop 2 und wechsle auf desktop 3"
        self.assertFalse(core.slots_verbatim(q, [{"tool": "move_to_workspace", "args": {"number": 3}},
                                                 {"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertTrue(core.slots_verbatim(q, [{"tool": "move_to_workspace", "args": {"number": 2}},
                                                {"tool": "switch_workspace", "args": {"number": 3}}]))
        order = "geh zu desktop 2 und dann wechsle auf desktop 3"
        self.assertFalse(core.slots_verbatim(order, [{"tool": "switch_workspace", "args": {"number": 3}},
                                                     {"tool": "switch_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim(order, [{"tool": "switch_workspace", "args": {"number": 2}},
                                                     {"tool": "switch_workspace", "args": {"number": 2}}]))
        move_order = "schieb das fenster auf desktop 2 und dann schieb das fenster auf desktop 3"
        self.assertTrue(core.slots_verbatim(move_order, [{"tool": "move_to_workspace", "args": {"number": 2}},
                                                         {"tool": "move_to_workspace", "args": {"number": 3}}]))
        self.assertFalse(core.slots_verbatim(move_order, [{"tool": "move_to_workspace", "args": {"number": 3}},
                                                          {"tool": "move_to_workspace", "args": {"number": 2}}]))
        self.assertFalse(core.slots_verbatim(move_order, [{"tool": "move_to_workspace", "args": {"number": 2}},
                                                          {"tool": "move_to_workspace", "args": {"number": 2}}]))


class SearchFastPathMultiWordTest(unittest.TestCase):
    def test_find_notes_keeps_scope_phrase(self):
        self.assertEqual(core.server_fast_path("finde meine notizen zu urlaub"),
                         {"tool": "search_files", "args": {"query": "notizen zu urlaub"}})

    def test_scoped_phrase_keeps_multiword_query(self):
        self.assertEqual(core.server_fast_path("suche nach meinen notizen über docker"),
                         {"tool": "search_files", "args": {"query": "notizen über docker"}})
        self.assertEqual(core.server_fast_path("finde meine notizen zu urlaub in italien"),
                         {"tool": "search_files", "args": {"query": "notizen zu urlaub in italien"}})
        self.assertEqual(core.server_fast_path('finde notizen zu "urlaub in italien"'),
                         {"tool": "search_files", "args": {"query": "notizen zu urlaub in italien"}})
        self.assertEqual(core.server_fast_path("suche nach meinen dokumenten über docker"),
                         {"tool": "search_files", "args": {"query": "dokumenten über docker"}})
        self.assertEqual(core.server_fast_path('finde notizen zu "urlaub und reise"'),
                         {"tool": "search_files", "args": {"query": "notizen zu urlaub und reise"}})
        self.assertIsNone(core.server_fast_path('finde notizen zu "urlaub, reise"'))
        self.assertIsNone(core.server_fast_path("finde notizen zu etwas"))
        self.assertEqual(core.server_fast_path('finde notizen zu "let\'s encrypt"'),
                         {"tool": "search_files", "args": {"query": "notizen zu let's encrypt"}})
        self.assertEqual(core.server_fast_path("finde notizen zu urlaub mit kindern in italien"),
                         {"tool": "search_files", "args": {"query": "notizen zu urlaub mit kindern in italien"}})
        self.assertEqual(core.server_fast_path("finde notizen zu urlaub mit kindern in italien sommer"),
                         {"tool": "search_files", "args": {"query": "notizen zu urlaub mit kindern in italien sommer"}})
        self.assertIsNone(core.server_fast_path("finde notizen zu urlaub mit kindern in italien sommer strand"))
        self.assertEqual(core.server_fast_path('finde notizen zu "Pride And Prejudice"'),
                         {"tool": "search_files", "args": {"query": "notizen zu Pride And Prejudice"}})

    def test_mixed_language_scoped_forms_still_strip_scope(self):
        for q in ("finde notes about docker", "suche files for docker", "finde notizen about docker",
                  "find notizen zu docker", "find mal notizen zu docker", "find nach notizen zu docker"):
            self.assertEqual(core.server_fast_path(q),
                             {"tool": "search_files", "args": {"query": "docker"}}, q)

    def test_scope_query_falls_back_to_topic_on_zero_hits(self):
        seen = []
        def fake_search(query):
            seen.append(query)
            return [{"title": "urlaub.md", "sub": "Note", "action": {"path": "/home/me/Notes/urlaub.md"}}] if query == "urlaub" else []
        d = core.Daemon.__new__(core.Daemon)
        with mock.patch.object(core, "content_search", fake_search):
            res = d.finish({"actions": [{"tool": "search_files", "args": {"query": "notizen zu urlaub"}}], "answer": ""},
                           "finde meine notizen zu urlaub")
        self.assertEqual(seen, ["notizen zu urlaub", "urlaub"])
        self.assertEqual(res["files"], ["/home/me/Notes/urlaub.md"])
        self.assertIn("urlaub.md", res["answer"])
        seen.clear()
        with mock.patch.object(core, "content_search", fake_search):
            res_l = d.finish({"actions": [{"tool": "search_files", "args": {
                "query": "notizen zu let's encrypt"}}], "answer": ""}, 'finde notizen zu "let\'s encrypt"')
        self.assertEqual(seen, ["notizen zu let's encrypt", "let's encrypt"])
        self.assertEqual(res_l["files"], [])
        seen.clear()
        d2 = core.Daemon.__new__(core.Daemon)
        with mock.patch.object(core, "content_search", fake_search):
            d2.finish({"actions": [{"tool": "search_files", "args": {"query": "dokumenten über docker"}}], "answer": ""},
                      "suche nach meinen dokumenten über docker")
        self.assertEqual(seen, ["dokumenten über docker", "docker"])
        seen.clear()
        def direct_search(query):
            seen.append(query)
            return [{"title": "direkt", "sub": "y", "action": {"path": "/y"}}]
        d3 = core.Daemon.__new__(core.Daemon)
        with mock.patch.object(core, "content_search", direct_search):
            res3 = d3.finish({"actions": [{"tool": "search_files", "args": {"query": "notizen zu urlaub"}}], "answer": ""},
                            "finde meine notizen zu urlaub")
        self.assertEqual(seen, ["notizen zu urlaub"])
        self.assertEqual(res3["files"], ["/y"])
        self.assertIn("direkt", res3["answer"])
        for question in ("bitte finde meine notizen zu urlaub", "finde meine notizen zu urlaub bitte",
                         'finde notizen zu "urlaub in italien"'):
            seen.clear()
            d5 = core.Daemon.__new__(core.Daemon)
            with mock.patch.object(core, "content_search", fake_search):
                res5 = d5.finish({"actions": [{"tool": "search_files", "args": {
                    "query": "notizen zu urlaub in italien" if "italien" in question else "notizen zu urlaub"}}],
                    "answer": ""}, question)
            self.assertEqual(seen[-1], "urlaub in italien" if "italien" in question else "urlaub", question)
        for question in ("suche nach 'notizen zu urlaub'", "was sind notizen zu urlaub"):
            seen.clear()
            d4 = core.Daemon.__new__(core.Daemon)
            with mock.patch.object(core, "content_search", fake_search):
                res4 = d4.finish({"actions": [{"tool": "search_files", "args": {"query": "notizen zu urlaub"}}],
                                  "answer": ""}, question)
            self.assertEqual(seen, ["notizen zu urlaub"], question)
            self.assertEqual(res4["files"], [], question)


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
