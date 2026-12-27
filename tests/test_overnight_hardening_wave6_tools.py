"""Wave 6 hardening in untouched tools/contrib/hypr-macshell files.

All tests are self-contained and never touch the live desktop: scripts run against temp
HOME/XDG_RUNTIME_DIR with fake binaries first in PATH.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from strict_timing import STRICT_TIMING

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
WAIT_TIMEOUT_S = 8.0 if STRICT_TIMING else 30.0
UNPLUG_TIMEOUT_S = 6.0 if STRICT_TIMING else 30.0
PROCESS_WAIT_S = 2 if STRICT_TIMING else 10
CMD_TIMEOUT_S = 30 if STRICT_TIMING else 90
BENCH_TIMEOUT_S = 60 if STRICT_TIMING else 120
SUPERVISOR = ROOT / "hypr-macshell" / "scripts" / "macshell-wallsupervisor.sh"
INSTALL_LADYBIRD = ROOT / "contrib" / "helium-tab-mixer" / "install-ladybird-bridge.sh"
INSTALL_NATIVE = ROOT / "contrib" / "helium-tab-mixer" / "install-native-host.sh"
BENCH_MJS = ROOT / "tools" / "bench_macshell_100x.mjs"
TINY_DIR = ROOT / "tools" / "shell-ai-tiny"
if str(TINY_DIR) not in sys.path:
    sys.path.insert(0, str(TINY_DIR))

import phase2c_data  # noqa: E402


FAKE_MPVPAPER = """#!/bin/sh
echo "$$ $*" >> "$FAKE_LOG_DIR/mpvpaper.log"
trap 'exit 0' TERM INT
while :; do /bin/sleep 0.2; done
"""
FAKE_HYPRCTL = """#!/bin/sh
case "$*" in
    *monitors*) cat "$FAKE_LOG_DIR/monitors.json" ;;
    getoption*) echo "int: 1" ;;
esac
exit 0
"""


def proc_state(pid: int):
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as f:
            return f.read().rsplit(")", 1)[1].split()[0]
    except OSError:
        return None


def wait_for(cond, timeout: float | None = None) -> bool:
    if timeout is None:
        timeout = WAIT_TIMEOUT_S
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


class SupervisorUnplugCleanupTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="wave6-sup-"))
        self.home = self.tmp / "home"
        self.run_dir = self.tmp / "run"
        self.bin = self.tmp / "bin"
        self.logs = self.tmp / "logs"
        self.cache = self.home / ".cache" / "macshell"
        for d in (self.home, self.run_dir, self.bin, self.logs, self.cache):
            d.mkdir(parents=True)
        self.run_dir.chmod(0o700)
        self.fake("mpvpaper", FAKE_MPVPAPER)
        self.fake("hyprctl", FAKE_HYPRCTL)
        self.write_monitors(["DP-1"])
        self.state = self.home / "wallpaper-video"
        self.state.write_text("/v/a.mp4\n", encoding="utf-8")
        (self.run_dir / "macshell-gaming.state").write_text(
            "blur=1\nshadow=1\nanim=1\nprofile=balanced\n", encoding="utf-8"
        )
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "FAKE_LOG_DIR": str(self.logs),
            "MACSHELL_WALLSUP_POLL_S": "0.05",
            "LC_ALL": "C",
        }
        self.procs: list[subprocess.Popen] = []

    def tearDown(self) -> None:
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGCONT)
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                p.wait(timeout=PROCESS_WAIT_S)
            except Exception:
                pass
        for line in self.player_pids():
            try:
                os.kill(line, signal.SIGCONT)
                os.kill(line, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake(self, name: str, body: str) -> None:
        p = self.bin / name
        p.write_text(body, encoding="utf-8")
        p.chmod(0o755)

    def write_monitors(self, names: list[str]) -> None:
        target = self.logs / "monitors.json"
        tmp = self.logs / "monitors.json.tmp"
        tmp.write_text(json.dumps([{"name": n} for n in names]), encoding="utf-8")
        os.replace(tmp, target)

    def player_pids(self) -> list[int]:
        log = self.logs / "mpvpaper.log"
        if not log.exists():
            return []
        return [int(line.split()[0]) for line in log.read_text().splitlines() if line.strip()]

    def test_unplugged_output_player_is_not_left_stopped(self) -> None:
        p = subprocess.Popen(
            ["sh", str(SUPERVISOR), "/v/a.mp4", "/v/play.mp4", str(self.state), "opts",
             str(self.cache / "wallsup.pid"), str(self.run_dir), str(self.logs / "sup.log"), "DP-1"],
            env=self.env, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.procs.append(p)
        self.assertTrue(wait_for(lambda: len(self.player_pids()) >= 1), "player was never spawned")
        pid = self.player_pids()[0]
        self.assertTrue(wait_for(lambda: proc_state(pid) == "T"), f"player not stopped: {proc_state(pid)}")

        self.write_monitors(["DP-2"])
        self.assertTrue(wait_for(lambda: proc_state(pid) is None, UNPLUG_TIMEOUT_S),
                        f"player of unplugged output survived in state {proc_state(pid)}")


class LadybirdInstallTokenHandlingTest(unittest.TestCase):
    def run_sh(self, *args: str):
        return subprocess.run(["bash", str(INSTALL_LADYBIRD), *args], capture_output=True, text=True, timeout=CMD_TIMEOUT_S)

    def test_directory_token_path_is_rejected_without_chmod_or_temp_leak(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            prefix, cfg = base / "prefix", base / "cfg"
            token_dir = cfg / "token"
            token_dir.mkdir(parents=True)
            token_dir.chmod(0o755)
            r = self.run_sh("--prefix", str(prefix), "--config-dir", str(cfg), "--stage-only")
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(token_dir.stat().st_mode & 0o777, 0o755,
                             "a directory passed as token file must not be chmod'ed")
            ext = prefix / "extension"
            leftovers = list(ext.glob(".ladybird-config.*")) if ext.exists() else []
            self.assertEqual(leftovers, [], f"temp config leaked: {leftovers}")

    def test_unreadable_token_does_not_leave_temp_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            prefix, cfg = base / "prefix", base / "cfg"
            cfg.mkdir(parents=True)
            (cfg / "token").write_bytes(b"\xff\xfe\x00")
            r = self.run_sh("--prefix", str(prefix), "--config-dir", str(cfg), "--stage-only")
            self.assertNotEqual(r.returncode, 0)
            ext = prefix / "extension"
            leftovers = list(ext.glob(".ladybird-config.*")) if ext.exists() else []
            self.assertEqual(leftovers, [], f"temp config leaked: {leftovers}")


class NativeHostUninstallSymlinkTest(unittest.TestCase):
    def test_uninstall_removes_broken_managed_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            browser, prefix = base / "browser", base / "prefix"
            manifest_dir = browser / "NativeMessagingHosts"
            manifest_dir.mkdir(parents=True)
            prefix.mkdir(parents=True)
            manifest = manifest_dir / "dev.macshell.helium_audio.json"
            bridge = prefix / "helium-audio-bridge.py"
            manifest.symlink_to(base / "missing-manifest")
            bridge.symlink_to(base / "missing-bridge")
            r = subprocess.run(
                ["bash", str(INSTALL_NATIVE), "--uninstall", "--browser-dir", str(browser),
                 "--prefix", str(prefix)],
                capture_output=True, text=True, timeout=CMD_TIMEOUT_S,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(os.path.lexists(manifest), "broken manifest symlink was left behind")
            self.assertFalse(os.path.lexists(bridge), "broken bridge symlink was left behind")


class Phase2cLoadRowsTest(unittest.TestCase):
    def test_malformed_and_non_string_rows_are_skipped_not_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "rows.jsonl"
            path.write_text(
                "\n".join([
                    json.dumps({"input": "guten morgen", "output": "chat"}),
                    "not json",
                    "null",
                    "[1, 2]",
                    json.dumps({"input": 123, "output": "chat"}),
                    json.dumps({"input": "hallo", "output": None}),
                    json.dumps({"input": "ok", "output": "list_reminders"}),
                ]) + "\n",
                encoding="utf-8",
            )
            rows = phase2c_data.load_rows(str(path))
            self.assertEqual(rows, [
                {"input": "guten morgen", "output": "chat"},
                {"input": "ok", "output": "list_reminders"},
            ])


class BenchRepeatValidationTest(unittest.TestCase):
    def test_negative_repeat_is_rejected_or_clamped_not_null_metrics(self) -> None:
        if not shutil.which("node"):
            self.skipTest("node not installed")
        r = subprocess.run(
            ["node", str(BENCH_MJS), str(ROOT), "--repeat", "-1"],
            capture_output=True, text=True, timeout=BENCH_TIMEOUT_S,
        )
        if r.returncode == 0:
            data = json.loads(r.stdout)
            self.assertTrue(data)
            for key, value in data.items():
                self.assertIsInstance(value, (int, float), f"{key} is {value!r} for --repeat -1")
        else:
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("repeat", r.stderr.lower())


if __name__ == "__main__":
    unittest.main()
