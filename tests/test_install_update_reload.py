#!/usr/bin/env python3
"""`install.sh --update` next to a running shell: Quickshell must only ever read the finished new version.

Quickshell reloads as soon as one watched file changes. An update that adds a QML type therefore reloaded in the middle of
the copy ("WidgetRefreshTimer is not a type"), and the installer rolled the good version back (Item 1924). Runs the real
install.sh and the real qs on a throw-away headless compositor with its own HOME, runtime dir and bus; nothing of the
running session is read, signalled or written. A slow `rsync` in PATH stretches the copy, so the race is lost every time.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_shell_config_load_smoke import _kill_tree, config_env, run_session, start_compositor

ROOT = Path(__file__).resolve().parents[1]
WAIT_S = 30.0
SHELL = 'import QtQuick\nimport Quickshell\nShellRoot { AView {} }\n'
VIEW = ('import QtQuick\nimport Quickshell\nimport Quickshell.Io\nimport "shared"\nScope {\n    %s\n'
        '    IpcHandler { target: "probe"; function version(): string { return "%s"; } }\n}\n')
TYPE = "import QtQuick\nQtObject {}\n"
# copies everything but the new types into a live folder first, waits, then does the real copy
SLOW_RSYNC = """#!/bin/sh
for last; do :; done
case "$last" in
    */quickshell/MacShell/|*/quickshell/MacShell/shared/)
        : > "$SLOW_MARK"
        %(rsync)s -a --ignore-times --delay-updates --exclude='/*New.qml' --exclude='/.*' "$(for a; do [ "$a" = "$last" ] || src=$a; done; printf %%s "$src")" "$last"
        sleep "${SLOW_S:-1}" ;;
esac
exec %(rsync)s "$@"
"""


def wait_for(cond, timeout=WAIT_S) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def proc_state(pid: int) -> str:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return "gone"
    return stat[stat.rfind(")") + 2]


def write_version(src: Path, version: str) -> None:
    shutil.rmtree(src, ignore_errors=True)
    (src / "MacShell").mkdir(parents=True)
    (src / "shared").mkdir()
    shutil.copy(ROOT / "install.sh", src / "install.sh")
    (src / "MacShell/shell.qml").write_text(SHELL)
    (src / "shared/Base.qml").write_text(TYPE)
    body = "Base {}"
    if version != "old":
        body = "ZNew {}\n    SharedNew {}"
        (src / "MacShell/ZNew.qml").write_text(TYPE)
        (src / "shared/SharedNew.qml").write_text(TYPE)
    if version == "broken":
        body += "\n    NoSuchType {}"
    (src / "MacShell/AView.qml").write_text(VIEW % (body, version))


class Lab:
    def __init__(self, lab: Path):
        self.lab, self.src = lab, lab / "src"
        self.dest = lab / "cfg/quickshell/MacShell"
        self.log = lab / "home/.local/state/macshell/MacShell.log"
        self.mark = lab / "copying"
        (lab / "bin").mkdir()
        slow = lab / "bin/rsync"
        slow.write_text(SLOW_RSYNC % {"rsync": shutil.which("rsync")})
        slow.chmod(0o755)
        self.env = config_env(lab) | {"PATH": f"{lab}/bin:{os.environ['PATH']}", "SLOW_MARK": str(self.mark),
                                      "MACSHELL_VERIFY_STEP_S": "0.2", "QS_NO_RELOAD_POPUP": "1",
                                      "LC_ALL": "C.UTF-8",  # Qt prints a warning into the ipc answer otherwise
                                      "XDG_STATE_HOME": str(lab / "home/.local/state")}
        self.qs = None

    def start_old(self) -> None:
        write_version(self.src, "old")
        shutil.rmtree(self.dest, ignore_errors=True)
        shutil.copytree(self.src / "MacShell", self.dest)
        shutil.copytree(self.src / "shared", self.dest / "shared")
        self.mark.unlink(missing_ok=True)
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "wb") as out:
            self.qs = subprocess.Popen(["qs", "--no-detailed-logs", "-c", "MacShell"], stdout=out, stderr=out,
                                       stdin=subprocess.DEVNULL, env=self.env, start_new_session=True)
        assert wait_for(lambda: self.version() == "old"), self.log.read_text(errors="replace")

    def stop(self) -> None:
        if self.qs:
            _kill_tree(self.qs, grace=3.0)
            self.qs = None

    def version(self) -> str:
        try:
            return subprocess.run(["qs", "-c", "MacShell", "ipc", "call", "probe", "version"], env=self.env,
                                  capture_output=True, text=True, timeout=5).stdout.strip()
        except subprocess.TimeoutExpired:
            return "no answer"

    def update(self, **extra) -> subprocess.Popen:
        return subprocess.Popen(["bash", str(self.src / "install.sh"), "--update", "--yes", "--no-deps",
                                 "--from-dir", str(self.src)], env=self.env | extra, stdin=subprocess.DEVNULL,
                                stdout=open(self.lab / "install.log", "wb"), stderr=subprocess.STDOUT,
                                start_new_session=True)

    def report(self) -> str:
        return (self.lab / "install.log").read_text(errors="replace")[-3000:] + "\n--- qs ---\n" + self.log.read_text(errors="replace")[-3000:]


def new_types_load(lab: Lab) -> None:
    write_version(lab.src, "new")
    # same command line, other HOME: somebody else's shell must never be paused
    other = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(300)", "/x/qs", "-c", "MacShell"],
                             env=lab.env | {"XDG_CONFIG_HOME": str(lab.lab / "other")}, start_new_session=True)
    try:
        inst, states = lab.update(), set()
        assert wait_for(lambda: states.add(proc_state(other.pid)) or inst.poll() is not None, 120), "installer hangs"
    finally:
        other.kill()
        other.wait()
    log = lab.log.read_text(errors="replace")
    assert "is not a type" not in log, "reloaded a half-copied version"
    assert inst.returncode == 0, f"installer exit {inst.returncode}"
    assert lab.version() == "new", "new version is not running"
    assert log.count("Configuration Loaded") == 2, "expected exactly one reload"
    assert "T" not in states, "paused a shell that runs another config"


def broken_version_rolls_back(lab: Lab) -> None:
    write_version(lab.src, "broken")
    inst = lab.update()
    assert inst.wait(120) != 0, "a broken version counts as installed"
    assert not (lab.dest / "ZNew.qml").exists(), "files were not rolled back"
    assert proc_state(lab.qs.pid) not in ("T", "gone"), "old shell is not running"
    assert wait_for(lambda: lab.version() == "old"), "old version does not answer"


def killed_installer_leaves_no_frozen_shell(lab: Lab) -> None:
    write_version(lab.src, "new")
    inst = lab.update(SLOW_S="20")
    assert wait_for(lab.mark.exists), "copy did not start"
    time.sleep(0.5)
    os.killpg(inst.pid, signal.SIGKILL)
    inst.wait()
    assert wait_for(lambda: proc_state(lab.qs.pid) not in ("T", "gone"), 10), "shell stays frozen"


CASES = (new_types_load, broken_version_rolls_back, killed_installer_leaves_no_frozen_shell)


def inside(root: Path) -> int:
    for d in ("rt", "home", "cfg/quickshell"):
        (root / d).mkdir(parents=True)
    os.chmod(root / "rt", 0o700)
    comp = start_compositor(root)
    lab, failed = Lab(root), 0
    try:
        for case in CASES:
            try:
                lab.start_old()
                case(lab)
                print(f"ok   {case.__name__}", flush=True)
            except (AssertionError, subprocess.TimeoutExpired) as e:
                failed += 1
                print(f"FAIL {case.__name__}: {e}\n{lab.report() if (root / 'install.log').exists() else ''}", flush=True)
            finally:
                lab.stop()
    finally:
        _kill_tree(comp, grace=5.0)
    return 1 if failed else 0


class InstallUpdateReload(unittest.TestCase):
    def test_update_next_to_a_running_shell(self):
        missing = [t for t in ("qs", "mutter", "dbus-run-session", "rsync") if not shutil.which(t)]
        if missing:
            self.skipTest("missing " + ", ".join(missing))
        with tempfile.TemporaryDirectory(prefix="msh-update.") as tmp:
            out, err, rc, timed_out = run_session(
                [shutil.which("dbus-run-session"), "--", sys.executable, "-B", str(Path(__file__).resolve()), "--lab", tmp],
                timeout=400.0)
        self.assertFalse(timed_out, out + err)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(out.count("ok   "), len(CASES), out)


if __name__ == "__main__":
    if "--lab" in sys.argv:
        sys.exit(inside(Path(sys.argv[sys.argv.index("--lab") + 1])))
    unittest.main()
