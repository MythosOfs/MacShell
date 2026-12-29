"""Black-box tests for MacShell/assets/spotlight-providers.py: run the CLI against fake Helium/Hyprland/MPRIS data."""
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "assets" / "spotlight-providers.py"

CLIENTS = [
    {"address": "0x55aa01", "mapped": True, "title": "Orchid release checklist", "class": "kitty", "workspace": {"id": 3}},
    {"address": "$(touch /tmp/x)", "mapped": True, "title": "Orchid evil", "class": "kitty", "workspace": {"id": 1}},
    {"address": "0x55aa02", "mapped": False, "title": "Orchid hidden", "class": "kitty", "workspace": {"id": 1}},
]


class ProviderCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        self.home, self.cfg, self.bin = t / "home", t / "cfg", t / "bin"
        prof = self.cfg / "net.imput.helium" / "Default"
        for d in (self.home / "Notes", prof, self.bin):
            d.mkdir(parents=True)
        (prof / "Bookmarks").write_text(json.dumps({"roots": {"bookmark_bar": {"type": "folder", "children": [
            {"type": "url", "name": "Orchid – GitHub", "url": "https://github.com/MythosOfs/Orchid"},
            {"type": "url", "name": "Orchid evil", "url": "javascript:alert(1)"},
            {"type": "url", "name": "Orchid local", "url": "file:///etc/passwd"},
        ]}}}), encoding="utf-8")
        self.history = prof / "History"
        con = sqlite3.connect(self.history)
        con.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER,"
                    " typed_count INTEGER, last_visit_time INTEGER, hidden INTEGER)")
        con.execute("INSERT INTO urls VALUES (1, 'https://orchid.example/docs', 'Orchid Docs', 9, 0, 1, 0)")
        con.execute("INSERT INTO urls VALUES (2, 'chrome://settings', 'Orchid settings', 9, 0, 1, 0)")
        con.commit()
        con.close()
        (self.home / "Notes" / "ideas.md").write_text("# Ideas\nShip the Orchid shader cache.\n", encoding="utf-8")
        self.fake("hyprctl", "printf '%s' '" + json.dumps(CLIENTS) + "'")
        self.fake("playerctl", r"printf 'spotify\tPlaying\tOrchid Theme\tThe Gardeners\tspotify\n'"
                                r"; printf 'bad\tPlaying\tOrchid Bad\tX\tbad;rm\n'")

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, name, body):
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        p.chmod(0o755)

    def run_cli(self, query, **env):
        t0 = time.monotonic()
        out = subprocess.run([sys.executable, "-I", str(SCRIPT), "search", query], env=self.env(**env), capture_output=True,
                             text=True, timeout=10, check=True).stdout
        return json.loads(out), time.monotonic() - t0

    def env(self, **env):
        rg = os.path.dirname(shutil.which("rg") or "/usr/bin/rg")
        return {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.cfg), "PATH": f"{self.bin}:{rg}:/usr/bin:/bin",
                "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(self.home / "Notes"), **env}

    def ask(self, query):
        """What the providers find when each may finish. `search` gives them 150 ms and drops the slower ones by design,
        so on a busy host its answer says how fast they were, not what they know."""
        req = json.dumps({"id": 1, "op": "search", "query": query, "budget": 5.0}) + "\n"
        t0 = time.monotonic()
        out = subprocess.run([sys.executable, "-I", str(SCRIPT), "client"], env=self.env(), input=req, capture_output=True,
                             text=True, timeout=30, check=True).stdout
        reply = json.loads(out.splitlines()[-1])
        self.assertTrue(reply["ok"], reply)
        return reply["result"], time.monotonic() - t0

    def kinds(self, hits):
        return {h["kind"] for h in hits}

    def test_all_kinds_answer_with_safe_actions(self):
        hits, _ = self.ask("orchid")
        expected = {"window", "media", "bookmark", "history"} | ({"content"} if shutil.which("rg") else set())
        self.assertEqual(self.kinds(hits) & expected, expected)
        for h in hits:
            a = h["action"]
            if a["type"] == "url":
                self.assertRegex(a["url"], r"^https?://")
            if a["type"] == "window":
                self.assertEqual(a["address"], "0x55aa01")      # bad address and unmapped window dropped
            if a["type"] == "media":
                self.assertEqual(a["player"], "spotify")         # player instance with ; dropped
        titles = {h["title"] for h in hits}
        self.assertNotIn("Orchid evil", titles)
        self.assertNotIn("Orchid local", titles)
        self.assertNotIn("Orchid settings", titles)

    def test_history_answers_while_helium_holds_an_exclusive_lock(self):
        lock = sqlite3.connect(self.history)
        lock.execute("PRAGMA locking_mode=EXCLUSIVE")
        lock.execute("BEGIN EXCLUSIVE")
        lock.execute("UPDATE urls SET visit_count = visit_count + 1")
        try:
            hits, took = self.ask("orchid docs")
        finally:
            lock.rollback()
            lock.close()
        self.assertIn("history", self.kinds(hits))
        if STRICT_TIMING:
            self.assertLess(took, 1.5)
        self.assertEqual(sorted(p.name for p in self.history.parent.iterdir()), ["Bookmarks", "History"])  # no journal/WAL

    def test_a_hanging_provider_does_not_block_the_search(self):
        self.ask("orchid")      # the daemon has read the bookmarks: they need no time of their own in the short budget
        self.fake("hyprctl", "exec sleep 30")
        hits, took = self.run_cli("orchid")
        if STRICT_TIMING:
            self.assertLess(took, 1.5)
        self.assertNotIn("window", self.kinds(hits))
        self.assertIn("bookmark", self.kinds(hits))

    def test_home_and_root_are_never_scanned(self):
        (self.home / "top.md").write_text("Orchid in home\n", encoding="utf-8")
        hits, _ = self.run_cli("orchid", MACSHELL_SPOTLIGHT_CONTENT_DIRS=f"{self.home}:/:~")
        self.assertNotIn("content", self.kinds(hits))

    def test_empty_query_returns_nothing(self):
        hits, _ = self.run_cli("   ")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
