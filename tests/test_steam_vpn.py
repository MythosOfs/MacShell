"""VPN exceptions for single Steam games (MacShell/assets/steam-vpn.py), driven from outside: a fake home with a Steam
library, fake systemctl / busctl / vpn-bypass commands, and real processes that look like a Steam game launch.
Nothing here talks to the real Steam, the real user manager or the real VPN."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "MacShell" / "assets" / "steam-vpn.py"

PANE = ROOT / "MacShell" / "SteamVpnExceptions.qml"
# Runs the pane's own apply() on a list of helper answers [[command, stdout], …] and prints [error, usable] after each
PANE_JS = r"""
const src = require("fs").readFileSync(process.argv[1], "utf8");
const usable = src.match(/property bool usable: (.*)/)[1];
const body = src.match(/function apply\(text\) \{\n([\s\S]*?)\n    \}\n/)[1];
const pane = { queue: [], games: [], info: {}, error: "", detail: "", switchFailed: false, loaded: false, proc: {} };
Object.defineProperty(pane, "usable", { get: new Function("with (this) { return " + usable + " }") });
const apply = new Function("text", "with (this) {" + body + "}");
console.log(JSON.stringify(JSON.parse(process.argv[2]).map(([cmd, text]) => {
    pane.proc.command = ["helper", cmd];
    apply.call(pane, text);
    return [pane.error, pane.usable];
})));
"""

SYSTEMCTL = """#!/bin/sh
echo "$*" >> "$FAKE/systemctl.log"
case "$2" in
  cat) [ ! -e "$FAKE/no-slice" ] ;;
  is-active) [ -e "$FAKE/active" ] ;;
  restart) [ ! -e "$FAKE/broken" ] || { echo "unit is broken" >&2; exit 1; }; touch "$FAKE/active" ;;
  disable) rm -f "$FAKE/active" ;;
esac
"""
BUSCTL = """#!/bin/sh
echo "$*" >> "$FAKE/busctl.log"
"""


def manifest(appid, name, folder):
    return f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n\t"installdir"\t\t"{folder}"\n\t"UserConfig" {{ "language" "german" }}\n}}\n'


class SteamVpn(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home, self.fake, bins = self.tmp / "home", self.tmp / "fake", self.tmp / "bin"
        self.steam = self.home / ".local/share/Steam"
        self.extra = self.tmp / 'ext "SSD"'
        for d in (self.fake, bins, self.steam / "steamapps", self.extra / "steamapps"):
            d.mkdir(parents=True)
        for name, text in (("systemctl", SYSTEMCTL), ("busctl", BUSCTL), ("vpn-bypass", "#!/bin/sh\n"),
                           ("reaper", '#!/bin/sh\nshift 3\n"$@"\n')):
            (bins / name).write_text(text)
            (bins / name).chmod(0o755)
        self.bins = bins
        self.env = {"HOME": str(self.home), "PATH": f"{bins}:/usr/bin:/bin", "FAKE": str(self.fake)}
        self.store = self.home / ".config/macshell/steam-vpn.json"
        self.unit = self.home / ".config/systemd/user/macshell-steam-vpn.service"
        ext = str(self.extra).replace('"', '\\"')
        (self.steam / "steamapps/libraryfolders.vdf").write_text(
            f'"libraryfolders"\n{{\n "0" {{ "path" "{self.steam}" "apps" {{ "10" "1" }} }}\n'
            f' "1" {{ "path" "{ext}" }}\n "2" {{ "path" "/nonexistent/lib" }}\n}}\n')
        self.app(self.steam, 10, "Zeta \\\"Quoted\\\" Übung™", "Zeta")
        self.app(self.extra, 20, "alpha", "alpha")
        self.app(self.extra, 30, "Proton Pulse", "Proton Pulse")
        for i, name in enumerate(("Steamworks Common Redistributables", "Proton 9.0 (Beta)", "Proton Experimental",
                                  "Steam Linux Runtime 3.0 (sniper)")):
            self.app(self.steam, 900 + i, name, f"tool{i}")
        self.app(self.steam, 950, "Some Compat Tool", "compat")
        (self.steam / "steamapps/common/compat").mkdir(parents=True)
        (self.steam / "steamapps/common/compat/toolmanifest.vdf").write_text('"manifest" {}')
        (self.steam / "steamapps/appmanifest_960.acf").write_text('"AppState" { "appid" "960" "name" "cut off')

    def app(self, lib, appid, name, folder):
        (lib / f"steamapps/appmanifest_{appid}.acf").write_text(manifest(appid, name, folder), "utf-8")

    def run_helper(self, *args):
        r = subprocess.run(["python3", "-I", "-S", "-B", str(SCRIPT), *args], env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def calls(self, name):
        p = self.fake / f"{name}.log"
        return p.read_text().splitlines() if p.exists() else []

    @staticmethod
    def names(d):
        return [g["name"] for g in d["games"]]

    @staticmethod
    def enabled(d):
        return [g["appid"] for g in d["games"] if g["enabled"]]

    # ── error line of the settings pane ──
    @unittest.skipUnless(shutil.which("node"), "node missing")
    def test_pane_keeps_a_failed_switch_readable_but_never_gets_stuck(self):
        def answers(*steps):
            texts = [[cmd, "" if err is None else json.dumps({"error": err, "detail": "", "games": []})] for cmd, err in steps]
            r = subprocess.run(["node", "-e", PANE_JS, str(PANE), json.dumps(texts)], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)[-1]
        ok = ("list", "")
        for err in ("service", "unknown-game"):
            self.assertEqual(answers(("set", err), ok, ok), [err, True])
            self.assertEqual(answers(("set", err), ok, ("set", "")), ["", True])
            self.assertEqual(answers(("list", err), ok), ["", True])
            for cmd in ("list", "set"):         # None: the helper died without an answer
                self.assertEqual(answers(("set", err), (cmd, None)), ["helper", False])
                self.assertEqual(answers(("set", err), (cmd, None), ok), ["", True])
        for err in ("no-steam", "no-bypass"):
            self.assertEqual(answers(("set", err)), [err, False])
            self.assertEqual(answers(("set", err), ok), ["", True])

    # ── library ──
    def test_lists_games_of_all_libraries_without_tools(self):
        d = self.run_helper("list")
        self.assertEqual(d["error"], "")
        self.assertEqual(self.names(d), ["alpha", "Proton Pulse", 'Zeta "Quoted" Übung™'])
        self.assertEqual(d["games"][0]["path"], str(self.extra / "steamapps/common/alpha"))
        self.assertFalse(self.store.exists() or self.unit.exists(), "listing writes nothing")

    def test_missing_or_damaged_library_file_still_lists_the_main_library(self):
        lf = self.steam / "steamapps/libraryfolders.vdf"
        for damage in (lambda: lf.write_text('"libraryfolders" { "0" {'), lf.unlink):
            damage()
            self.assertEqual(self.names(self.run_helper("list")), ['Zeta "Quoted" Übung™'])

    def test_no_steam_and_no_bypass_are_reported(self):
        (self.fake / "no-slice").touch()
        self.assertEqual(self.run_helper("list")["error"], "no-bypass")
        d = self.run_helper("set", "10", "on")
        self.assertEqual((d["error"], self.enabled(d)), ("no-bypass", []))
        shutil.rmtree(self.steam)
        self.assertEqual(self.run_helper("list")["error"], "no-steam")

    # ── switch ──
    def test_switch_on_and_off(self):
        launch = self.steam / "userdata/1/config/localconfig.vdf"
        launch.parent.mkdir(parents=True)
        launch.write_text('"UserLocalConfigStore" { "LaunchOptions" "PROTON_ENABLE_HDR=1 mangohud %command%" }')

        def steam_files():
            return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.steam.rglob("*") if p.is_file()}
        before = steam_files()

        d = self.run_helper("set", "10", "on")
        self.assertEqual((d["error"], self.enabled(d)), ("", ["10"]))
        self.assertEqual(self.names(d)[0], 'Zeta "Quoted" Übung™', "exceptions come first")
        self.assertIn(f'"{SCRIPT}" watch', self.unit.read_text())
        self.assertIn("--user restart macshell-steam-vpn.service", self.calls("systemctl"))

        restarts = sum("restart" in c for c in self.calls("systemctl"))
        saved = self.store.read_bytes()
        self.run_helper("set", "10", "on")                      # again: nothing changes
        self.assertEqual(self.store.read_bytes(), saved)
        self.run_helper("set", "20", "on")                      # a second game does not restart the watcher
        self.assertEqual(sum("restart" in c for c in self.calls("systemctl")), restarts)

        self.assertEqual(self.enabled(self.run_helper("set", "10", "off")), ["20"])
        self.assertTrue(self.unit.exists())
        self.assertEqual(self.enabled(self.run_helper("set", "20", "off")), [])
        self.assertFalse(self.unit.exists(), "no exceptions, no service")
        self.assertIn("--user disable --now macshell-steam-vpn.service", self.calls("systemctl"))
        self.assertEqual(steam_files(), before, "Steam's own files, launch options included, are never written")
        self.assertEqual([p.name for p in self.store.parent.iterdir() if p.name.startswith("steam-vpn.json.")], [])

    def test_failed_service_start_takes_the_choice_back(self):
        (self.fake / "broken").touch()
        d = self.run_helper("set", "10", "on")
        self.assertEqual((d["error"], d["detail"], self.enabled(d)), ("service", "unit is broken", []))
        self.assertEqual(json.loads(self.store.read_text()), {"games": {}})

    def test_unknown_game_is_refused_and_removed_game_can_be_switched_off(self):
        self.assertEqual(self.run_helper("set", "777", "on")["error"], "unknown-game")
        self.run_helper("set", "20", "on")
        (self.extra / "steamapps/appmanifest_20.acf").unlink()
        g = self.run_helper("list")["games"][0]
        self.assertEqual((g["name"], g["enabled"], g["installed"]), ("alpha", True, False))
        self.assertEqual(self.enabled(self.run_helper("set", "20", "off")), [])

    def test_damaged_store_means_everything_in_the_vpn(self):
        self.store.parent.mkdir(parents=True)
        for text in ("{", "[]", '{"games": []}', '{"games": {"x": "y"}}'):
            self.store.write_text(text)
            self.assertEqual(self.enabled(self.run_helper("list")), [], text)
        self.assertEqual(self.enabled(self.run_helper("set", "10", "on")), ["10"])

    # ── watcher ──
    def spawn(self, *argv):
        p = subprocess.Popen(argv, env=self.env, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def stop():
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
        self.addCleanup(stop)
        return p

    def launch(self, appid, inner="sleep 60 & sleep 61 & wait"):
        """The process shape Steam creates: a shell with the whole launch line, then `reaper SteamLaunch AppId=N -- game`."""
        return self.spawn("sh", "-c", f"GAME=1 '{self.bins}/reaper' SteamLaunch AppId={appid} -- sh -c '{inner}'; true")

    def moved(self):
        """{appid: moved pids} from the StartTransientUnit calls"""
        out = {}
        for c in self.calls("busctl"):
            words = c.split()
            appid = next(w for w in words if w.startswith("macshell-steam-")).split("-")[2]
            at = words.index("PIDs") + 2
            out.setdefault(appid, set()).update(int(w) for w in words[at + 1:at + 1 + int(words[at])])
            self.assertIn("Slice s vpnbypass.slice", c)
        return out

    @staticmethod
    def tree(pid):
        todo, out = [pid], {}
        while todo:
            p = todo.pop()
            out[p] = Path(f"/proc/{p}/comm").read_text().strip()
            todo += map(int, Path(f"/proc/{p}/task/{p}/children").read_text().split())
        return out

    def wait(self, cond):
        end = time.monotonic() + (15 if STRICT_TIMING else 45)
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.05)
        self.fail("timeout")

    def test_watcher_moves_only_chosen_games_and_never_steam(self):
        (self.bins / "steam").write_text('#!/bin/sh\nsleep "$1"\ntrue\n')
        (self.bins / "steam").chmod(0o755)
        client = self.spawn(str(self.bins / "steam"), "300")
        (self.home / ".steam").mkdir()
        (self.home / ".steam/steam.pid").write_text(f"{client.pid}\n")
        self.store.parent.mkdir(parents=True)
        self.store.write_text('{"games": {"10": "Zeta"}}')
        already = self.launch(10)                               # runs before the watcher: keeps its connection
        self.wait(lambda: len(self.tree(already.pid)) >= 4)
        self.spawn("python3", "-I", "-S", "-B", str(SCRIPT), "watch")
        time.sleep(1.0 if STRICT_TIMING else 5.0)

        other = self.launch(20)
        chosen = self.launch(10, f"{self.bins}/steam 62 & sleep 60 & sleep 0.8; sleep 61")
        self.wait(lambda: "10" in self.moved())
        time.sleep(1.5 if STRICT_TIMING else 5.0)                # the late child (after 0.8 s) is collected as well
        tree = self.tree(chosen.pid)
        steam = {p for p, comm in tree.items() if comm == "steam"}
        self.assertEqual(len(steam), 1)
        steam |= set(self.tree(*steam))                         # what Steam starts stays with it
        moved = self.moved()
        self.assertEqual(set(moved), {"10"})
        self.assertLessEqual(set(tree) - steam, moved["10"])
        self.assertFalse(moved["10"] & (steam | {client.pid} | set(self.tree(already.pid)) | set(self.tree(other.pid))))

        running = {g["appid"]: (g["running"], g["restart"]) for g in self.run_helper("list")["games"]}
        self.assertEqual(running["10"], (True, True), "chosen, but these fake processes never left the VPN")
        self.assertEqual(running["20"], (True, False))
        self.assertEqual(running["30"], (False, False))


if __name__ == "__main__":
    unittest.main()
