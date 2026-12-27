"""Closing a window never ends a running administrator command or installer, and "installed" is only claimed when it is so."""
import re
import unittest

from macbar_rt import ROOT, Sandbox
from strict_timing import STRICT_TIMING

SUDO_SLEEP_S = 0.8 if STRICT_TIMING else 1.4
CLOSE_AFTER_ACCEPT_MS = 1400 if STRICT_TIMING else 2100
CLOSE_BEFORE_SETTLE_MS = 2800 if STRICT_TIMING else 4000
FINISH_SETTLE_MS = 2500 if STRICT_TIMING else 3500
PROMPT_AFTER_START_MS = 1400 if STRICT_TIMING else 2100
PROMPT_SETTLE_MS = 2500 if STRICT_TIMING else 3500
CLOSE_EARLY_MS = 200
PKEXEC_SLEEP_S = 0.5 if STRICT_TIMING else 1.0
SHELL_TIMEOUT_S = 150 if STRICT_TIMING else 165

# sudo as far as the dialog can see it: password from stdin, a slow check, then the command as a child that gets TERM too
SUDO = """#!/usr/bin/python3 -I
import signal, subprocess, sys, time
argv = sys.argv[sys.argv.index("--") + 1:]
password = sys.stdin.readline().strip()
time.sleep(%s)
if password != "right":
    sys.exit("Sorry, try again.\\nsudo: 1 incorrect password attempt")
child = subprocess.Popen(argv)
signal.signal(signal.SIGTERM, lambda *_: child.terminate())
sys.exit(child.wait())
""" % SUDO_SLEEP_S
COMMAND = """trap 'echo "command killed" >> "{calls}"; exit 1' TERM
echo "command started" >> "{calls}"
i=0; while [ $i -lt 30 ]; do sleep 0.05; i=$((i+1)); done
echo "command finished" >> "{calls}"
exit {code}"""
MAIN_BUTTON = """
QtObject { id: ui
    function find(o) {
        if (o.main === true && o.clicked) return o;
        for (var i = 0; i < o.children.length; i++) { var hit = find(o.children[i]); if (hit) return hit; }
        return null;
    }
}
"""


def with_window_alias(path):
    """The window is private to its file; the copy under test names it for the driver."""
    text, n = re.subn(r"^    id: root\n", "    id: root\n    property alias testWin: win\n", path.read_text(encoding="utf-8"), flags=re.M)
    assert n == 1, path
    return text


class PolkitCloseTest(unittest.TestCase):
    def dialog(self, js, code=0):
        box = Sandbox(self)
        qml = box.dir / "cfg/MacShell/PolkitAuth.qml"
        text = qml.read_text(encoding="utf-8")
        self.assertEqual(text.count('"/usr/bin/sudo"'), 2)
        text = text.replace('"/usr/bin/sudo"', f'"{box.bin}/sudo"')
        text, cut = re.subn(r"^    Loader \{\n        id: polkitLoader\n.*?^    \}\n", "", text, flags=re.S | re.M)
        self.assertEqual(cut, 1)      # Qt's offscreen platform has no PanelWindow: the dialog runs without its window
        qml.write_text(text, encoding="utf-8")
        (box.bin / "sudo").write_text(SUDO, encoding="utf-8")
        (box.bin / "sudo").chmod(0o755)
        box.stub("systemctl", COMMAND.format(calls=box.calls_file, code=code))
        box.stub("notify-send", "")
        out = box.bar('pk.promptAction("restart-greetd", "");\n' + js, items="PolkitAuth { id: pk }")
        return box, out

    def test_close_after_the_password_was_accepted_lets_the_command_finish(self):
        for code, title in ((0, "Finished"), (3, "Command failed (exit 3)")):
            with self.subTest(code=code):
                box, out = self.dialog("""pk.submitPassword("right");
                    after(%d, () => { pk.close(); var open = pk.open;
                        after(%d, () => done({ open: open, attempts: pk.failedAttempts })); });""" % (
                    CLOSE_AFTER_ACCEPT_MS, FINISH_SETTLE_MS), code)
                self.assertEqual(out, {"open": False, "attempts": 0})
                self.assertEqual(box.calls("command"), ["command started", "command finished"])
                self.assertEqual([c.split("MacShell ")[1] for c in box.calls("notify-send")],
                                 ["Still running in the background systemctl restart greetd", f"{title} systemctl restart greetd"])

    def test_close_before_the_password_was_accepted_still_aborts(self):
        box, out = self.dialog("""pk.submitPassword("right");
            after(%d, () => { pk.close(); after(%d, () => done({ open: pk.open })); });""" % (
            CLOSE_EARLY_MS, CLOSE_BEFORE_SETTLE_MS))
        self.assertEqual(out, {"open": False})
        self.assertEqual(box.calls("command"), [])
        self.assertEqual(box.calls("notify-send"), [])

    def test_another_request_does_not_end_the_running_command(self):
        for action, text in (("update-packages", "Another administrator task is still running."),
                             ("restart-shell", "Another administrator task is still running."),
                             ("no-such-action", "This action is not allowed.")):
            with self.subTest(action=action):
                box, out = self.dialog(f"""pk.submitPassword("right");
                    after({PROMPT_AFTER_START_MS}, () => {{ pk.promptAction("{action}", "");
                        after({PROMPT_SETTLE_MS}, () => done({{ open: pk.open, text: pk.errorText, blocked: pk.commandBlocked }})); }});""")
                self.assertEqual(out, {"open": True, "text": text, "blocked": True})
                self.assertEqual(box.calls("command"), ["command started", "command finished"])

    def test_a_visible_run_closes_on_success_and_a_new_one_works(self):
        box, out = self.dialog("""pk.submitPassword("wrong");
            when(() => !pk.busy, () => { var first = pk.failedAttempts;
                when(() => !pk.backoff, () => { pk.submitPassword("right");
                    when(() => !pk.open, () => done({ first: first, attempts: pk.failedAttempts })); }); });""")
        self.assertEqual(out, {"first": 1, "attempts": 0})
        self.assertEqual(box.calls("command"), ["command started", "command finished"])
        self.assertEqual(box.calls("notify-send"), [])


class DependencyInstallerTest(unittest.TestCase):
    """plans: what the installer's --deps-plan prints, one per call; the last one repeats."""

    def run_js(self, plans, js):
        box = Sandbox(self)
        qml = box.dir / "cfg/MacShell/Installer.qml"
        qml.write_text(with_window_alias(qml), encoding="utf-8")
        tool = box.home / ".local/share/macshell/bin/macshell-install"
        tool.parent.mkdir(parents=True)
        plan_dir = box.dir / "plans"
        plan_dir.mkdir()
        for i, plan in enumerate(plans):
            (plan_dir / str(i)).write_text(plan + "\n", encoding="utf-8")
        tool.write_text(f"""#!/bin/sh
n=$(cat "{plan_dir}/n" 2>/dev/null || echo 0)
cat "{plan_dir}/$n"
[ $n -lt {len(plans) - 1} ] && echo $((n+1)) > "{plan_dir}/n"
exit 0
""", encoding="utf-8")
        tool.chmod(0o755)
        box.stub("pkexec", f"echo working; sleep {PKEXEC_SLEEP_S}")
        return box, box.bar("""var go = () => ui.find(inst.testWin.contentItem);
            inst.open(); when(() => !inst.planning, () => { inst.step = 2; %s });""" % js, items="Installer { id: inst }" + MAIN_BUTTON)

    @staticmethod
    def plan(repo=(), upgrades=(), pacman="true"):
        quoted = lambda xs: "[" + ", ".join(f'"{x}"' for x in xs) + "]"
        return ('{"pacman": %s, "have": [], "repo": %s, "upgrades": %s, "aur": [], "skipped": []}'
                % (pacman, quoted(repo), quoted(upgrades)))

    AFTER_RUN = "go().clicked(); when(() => !inst.running && !inst.planning, () => done({ step: inst.step, button: go().text }));"

    def test_a_system_update_leads_on_to_the_missing_packages(self):
        box, out = self.run_js([self.plan(["grim", "slurp"], ["mesa"]), self.plan(["grim", "slurp"])], self.AFTER_RUN)
        self.assertEqual(out, {"step": 2, "button": "Install"})
        self.assertEqual(box.calls("pkexec"), ["pkexec pacman -Syu --noconfirm"])

    def test_the_summary_follows_when_nothing_is_missing(self):
        box, out = self.run_js([self.plan(["grim"]), self.plan()], self.AFTER_RUN)
        self.assertEqual(out, {"step": 3, "button": "Close"})
        self.assertEqual(box.calls("pkexec"), ["pkexec pacman -S --needed --noconfirm -- grim"])

    def test_an_unknown_state_is_never_a_success(self):
        for name, after in (("unreadable", "not json"), ("no pacman", self.plan(pacman="false"))):
            with self.subTest(name, run=True):
                self.assertEqual(self.run_js([self.plan(["grim"]), after], self.AFTER_RUN)[1], {"step": 2, "button": "Close"})
            with self.subTest(name, run=False):
                _, out = self.run_js([after], "var b = go(), t = b.text; b.clicked(); done({ step: inst.step, button: t });")
                self.assertEqual(out, {"step": 2, "button": "Close"})

    def test_opening_it_again_keeps_the_running_installation(self):
        _, out = self.run_js([self.plan(["grim"]), self.plan()], """go().clicked();
            when(() => inst.log !== "", () => { inst.open(); done({ step: inst.step, log: inst.log }); });""")
        self.assertEqual(out["step"], 2)
        # under scripts/check.sh the sandboxed loader adds its own LD_PRELOAD complaints
        self.assertIn("working\n", out["log"])


class InstallerAppCloseTest(unittest.TestCase):
    def test_closing_waits_for_a_running_installer(self):
        box = Sandbox(self)
        app = box.dir / "cfg/MacInstaller"
        app.mkdir()
        (app / "shared").symlink_to("../shared")
        # the same file under a name that can be used as a type next to the driver
        (app / "App.qml").write_text(with_window_alias(ROOT / "MacInstaller/shell.qml"), encoding="utf-8")
        (app / "rt.qml").write_text("""
import QtQuick
import Quickshell
ShellRoot {
    App { id: app }
    Timer { interval: 700; running: true; onTriggered: {
        app.runMain("update", app.sh(["--slow"]));
        later.start();
    } }
    Timer { id: later; interval: 600; onTriggered: { app.testWin.close(); console.log("BUSY:" + app.busy + ":" + app.testWin.visible); idle.start(); } }
    Timer { id: idle; interval: 50; repeat: true; onTriggered: if (!app.busy) { stop(); console.log("IDLE:" + app.testWin.visible); app.testWin.close(); } }
}
""", encoding="utf-8")
        script = box.dir / "install.sh"
        script.write_text(f"""[ "$1" = --slow ] || exit 0
trap 'echo "cleanup $?" >> "{box.calls_file}"' EXIT
echo "started" >> "{box.calls_file}"
i=0; while [ $i -lt 30 ]; do sleep 0.05; i=$((i+1)); done
echo "finished" >> "{box.calls_file}"
""", encoding="utf-8")
        run = box.sh(f'dbus-daemon --config-file="{box.dir}/bus.conf" --fork --nopidfile\n'
                     f'export MACSHELL_INSTALL_SH="{script}"\ntimeout {SHELL_TIMEOUT_S} quickshell -p "{app}/rt.qml"; echo "EXIT:$?"')
        log = run.stdout + run.stderr
        self.assertEqual([c for c in box.calls() if not c.startswith("hyprctl")], ["started", "finished", "cleanup 0"], log[-3000:])
        self.assertIn("BUSY:true:true", log)
        self.assertIn("IDLE:true", log)
        self.assertIn("EXIT:0", log)      # and an idle window does close (124 = it had to be ended)


if __name__ == "__main__":
    unittest.main()
