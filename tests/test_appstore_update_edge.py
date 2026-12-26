import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from macbar_rt import ROOT, Sandbox

CHECK_UPDATE = ROOT / "MacShell" / "assets" / "check-update.sh"

CURL_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_LOG"
case "$*" in
    *releases/latest*) printf 'https://github.com/0-ss/MacShell/releases/tag/%s\\n' "$STUB_TAG" ;;
    *health*) exit 0 ;;
    *) exit 22 ;;
esac
exit 0
"""

STATE_CURL_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_LOG"
case "$*" in
    *example/MacShell/releases/latest*) printf 'https://github.com/example/MacShell/releases/tag/%s\\n' "$STUB_TAG" ;;
    *example/MacShell/commits/dev*) printf '{"sha":"%s","commit":{}}\\n' "$STUB_SHA" ;;
    *raw.githubusercontent.com/example/MacShell/dev/MacShell/VERSION*) printf '0.5.3\\n' ;;
    *raw.githubusercontent.com/example/MacShell/dev/VERSION*) printf '0.5.3\\n' ;;
    *) exit 22 ;;
esac
exit 0
"""


class CheckUpdateEdgeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "MacShell"
        assets = self.root / "assets"
        assets.mkdir(parents=True)
        self.script = assets / "check-update.sh"
        shutil.copy2(CHECK_UPDATE, self.script)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "urls"
        self.log.touch()
        self.state = self.tmp / "data" / "macshell" / "state.env"
        self.state.parent.mkdir(parents=True)
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.tmp / "home"),
            "XDG_DATA_HOME": str(self.tmp / "data"),
            "STUB_LOG": str(self.log),
        }
        for key in ("MACSHELL_REPO", "MACSHELL_BRANCH", "MACSHELL_CHANNEL"):
            self.env.pop(key, None)

    def stub_curl(self, body):
        path = self.bin / "curl"
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)

    def run_check(self, **extra):
        r = subprocess.run(["/bin/sh", str(self.script)], env={**self.env, **extra},
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip())

    def test_uppercase_v_release_tag_is_accepted(self):
        (self.root / "VERSION").write_text("0.5.3\n", encoding="utf-8")
        self.stub_curl(CURL_STUB)
        data = self.run_check(STUB_TAG="V0.6.0")
        self.assertEqual(data["status"], "available", data)
        self.assertEqual(data["latest"], "0.6.0")
        self.assertEqual(data["current"], "0.5.3")

    def test_repo_and_branch_come_from_state_env(self):
        (self.root / "VERSION").write_text("0.5.3\n", encoding="utf-8")
        self.state.write_text("repo=example/MacShell\nbranch=dev\ninstalled_version=0.5.3\n", encoding="utf-8")
        self.stub_curl(STATE_CURL_STUB)
        data = self.run_check(STUB_TAG="not-a-version", STUB_SHA="b" * 40)
        self.assertEqual(data["status"], "uptodate", data)
        urls = self.log.read_text(encoding="utf-8")
        self.assertIn("github.com/example/MacShell/releases/latest", urls)
        self.assertIn("raw.githubusercontent.com/example/MacShell/dev/", urls)

    def test_main_channel_compares_branch_commit(self):
        (self.root / "VERSION").write_text("0.5.3\n", encoding="utf-8")
        old = "a" * 40
        new = "b" * 40
        self.state.write_text(
            f"repo=example/MacShell\nbranch=dev\nchannel_pref=main\ninstalled={old}\ninstalled_version=0.5.3\n",
            encoding="utf-8")
        self.stub_curl(STATE_CURL_STUB)
        data = self.run_check(STUB_SHA=new)
        self.assertEqual(data["status"], "available", data)
        self.assertEqual(data["latest"], new[:7])
        self.assertEqual(data["current"], old[:7])
        self.assertEqual(data["url"], f"https://github.com/example/MacShell/commit/{new}")
        self.assertNotIn("releases/latest", self.log.read_text(encoding="utf-8"))

    def test_main_channel_at_branch_head_is_uptodate(self):
        (self.root / "VERSION").write_text("0.5.3\n", encoding="utf-8")
        head = "c" * 40
        self.state.write_text(
            f"repo=example/MacShell\nbranch=dev\nchannel_pref=main\ninstalled={head}\ninstalled_version=0.5.3\n",
            encoding="utf-8")
        self.stub_curl(STATE_CURL_STUB)
        data = self.run_check(STUB_SHA=head)
        self.assertEqual(data["status"], "uptodate", data)
        self.assertEqual(data["latest"], head[:7])


def with_window_alias(path):
    text, n = re.subn(r"^    id: root\n", "    id: root\n    property alias testWin: win\n",
                      path.read_text(encoding="utf-8"), flags=re.M)
    assert n == 1, path
    return text


MAIN_BUTTON = """
QtObject { id: ui
    function find(o) {
        if (o.main === true && o.clicked) return o;
        for (var i = 0; i < o.children.length; i++) { var hit = find(o.children[i]); if (hit) return hit; }
        return null;
    }
}
"""


class InstallerPlanEdgeTest(unittest.TestCase):
    def run_js(self, plan_script, js):
        box = Sandbox(self)
        qml = box.dir / "cfg/MacShell/Installer.qml"
        qml.write_text(with_window_alias(qml), encoding="utf-8")
        tool = box.home / ".local/share/macshell/bin/macshell-install"
        tool.parent.mkdir(parents=True)
        tool.write_text(plan_script, encoding="utf-8")
        tool.chmod(0o755)
        box.stub("pkexec", "echo fake")
        return box, box.bar("""var go = () => ui.find(inst.testWin.contentItem);
            inst.open(); %s""" % js, items="Installer { id: inst }" + MAIN_BUTTON, timeout=30)

    def test_duplicate_packages_are_installed_once_and_unknown_is_not_installed(self):
        plan = '{"pacman":true,"have":[],"repo":["grim","grim","slurp"],"aur":[],"skipped":[],"upgrades":[]}'
        script = "#!/bin/sh\nprintf '%s\\n' '" + plan + "'\n"
        box, out = self.run_js(script, """
            when(() => !inst.planning, () => {
                var before = { unknown: inst.stateOf("ghost"), repo: inst.plan.repo };
                inst.step = 2; go().clicked();
                when(() => !inst.running, () => done({ before: before, calls: "x" }));
            });""")
        self.assertEqual(out["before"]["repo"], ["grim", "slurp"])
        self.assertEqual(out["before"]["unknown"], "")
        self.assertEqual(box.calls("pkexec"), ["pkexec pacman -S --needed --noconfirm -- grim slurp"])

    def test_incomplete_plan_with_null_arrays_does_not_crash(self):
        plan = '{"pacman":true,"repo":["grim"],"have":null,"aur":null,"skipped":null,"upgrades":null}'
        script = "#!/bin/sh\nprintf '%s\\n' '" + plan + "'\n"
        box, out = self.run_js(script, """
            when(() => !inst.planning, () => {
                done({ state: inst.stateOf("grim"), ghost: inst.stateOf("ghost"),
                       have: inst.plan.have, skipped: inst.plan.skipped });
            });""")
        self.assertEqual(out, {"state": "install", "ghost": "", "have": [], "skipped": []})

    def test_hanging_plan_helper_times_out_without_permanent_spinner(self):
        script = "#!/bin/sh\nsleep 30\n"
        box, out = self.run_js(script, """
            if (inst.planTimeoutMs !== undefined) inst.planTimeoutMs = 200;
            when(() => !inst.planning, () => done({ planning: inst.planning, plan: inst.plan }), 40);""")
        self.assertEqual(out, {"planning": False, "plan": None})


if __name__ == "__main__":
    unittest.main()
