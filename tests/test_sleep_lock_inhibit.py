"""MAC-010: enable-sleep-lock.sh must also set `inhibit_sleep = 3` (idempotently).

Runs the real script against a throwaway XDG_CONFIG_HOME (hypridle/pkill stubbed out)
and checks the rewritten hypridle.conf: exactly one inhibit_sleep = 3 in general,
the before_sleep_cmd hook present once, unrelated lines preserved, re-runs stable.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "MacLock" / "enable-sleep-lock.sh"
LOCK_CMD_SUFFIX = "MacLock/lock-via-ipc.sh"


class SleepLockInhibitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.base = Path(self.td.name)
        self.home = self.base / "home"
        self.xdg = self.home / ".config"
        (self.xdg / "hypr").mkdir(parents=True)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        for name in ("hypridle", "pkill"):
            p = self.bin / name
            p.write_text("#!/bin/sh\nexit 0\n")
            p.chmod(0o755)
        self.conf = self.xdg / "hypr" / "hypridle.conf"

    def run_script(self) -> str:
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "XDG_CONFIG_HOME": str(self.xdg)}
        r = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return self.conf.read_text(encoding="utf-8")

    def stub_systemctl(self) -> Path:
        log = self.base / "systemctl.log"
        p = self.bin / "systemctl"
        p.write_text("#!/bin/sh\n" f'echo "$*" >> "{log}"\n' "exit 0\n", encoding="utf-8")
        p.chmod(0o755)
        return log

    def general_block(self, text: str) -> str:
        lines = text.splitlines()
        start = next(i for i, l in enumerate(lines) if l.strip().startswith("general"))
        depth = 0
        for i in range(start, len(lines)):
            depth += lines[i].count("{") - lines[i].count("}")
            if i > start and depth <= 0:
                return "\n".join(lines[start:i + 1])
        return "\n".join(lines[start:])

    def test_creates_config_with_inhibit_sleep_3_and_hook(self) -> None:
        text = self.run_script()
        block = self.general_block(text)
        self.assertEqual(block.count("inhibit_sleep"), 1, text)
        self.assertRegex(block, r"inhibit_sleep\s*=\s*3\b")
        self.assertEqual(text.count(LOCK_CMD_SUFFIX), 1, text)
        self.assertIn("before_sleep_cmd", block)
        self.assertIn('sh "', block, "the hook path must be quoted")

    def test_an_unquoted_lock_hook_is_recognised_and_not_duplicated(self) -> None:
        self.conf.write_text(
            "general {\n"
            "    inhibit_sleep = 3\n"
            f"    before_sleep_cmd = sh {self.xdg}/quickshell/{LOCK_CMD_SUFFIX}\n"
            "}\n",
            encoding="utf-8",
        )
        first = self.run_script()
        self.assertEqual(first.count(LOCK_CMD_SUFFIX), 1, first)
        self.assertEqual(first, self.run_script())

    def test_idempotent_and_preserves_existing_settings(self) -> None:
        self.conf.write_text(
            "general {\n"
            "    timeout = 600\n"
            "}\n"
            "listener {\n"
            "    timeout = 300\n"
            "    command = echo hi\n"
            "}\n",
            encoding="utf-8",
        )
        first = self.run_script()
        second = self.run_script()
        self.assertEqual(first, second, "second run must not change the file")
        block = self.general_block(first)
        self.assertEqual(block.count("inhibit_sleep = 3"), 1, first)
        self.assertIn("timeout = 600", first)
        self.assertIn("command = echo hi", first)
        self.assertEqual(first.count(LOCK_CMD_SUFFIX), 1, first)

    def test_existing_wrong_inhibit_value_is_corrected_not_duplicated(self) -> None:
        self.conf.write_text(
            "general {\n"
            "    inhibit_sleep = 2\n"
            "    before_sleep_cmd = some-other-lock\n"
            "}\n",
            encoding="utf-8",
        )
        text = self.run_script()
        block = self.general_block(text)
        self.assertEqual(block.count("inhibit_sleep"), 1, text)
        self.assertRegex(block, r"inhibit_sleep\s*=\s*3\b")
        self.assertIn("some-other-lock", block)          # existing hook kept, lock appended
        self.assertEqual(text.count(LOCK_CMD_SUFFIX), 1, text)
        again = self.run_script()
        self.assertEqual(text, again)

    def test_already_correct_config_is_untouched(self) -> None:
        lock = f'sh {self.xdg}/quickshell/{LOCK_CMD_SUFFIX}'
        self.conf.write_text(
            "general {\n"
            "    inhibit_sleep = 3\n"
            f"    before_sleep_cmd = {lock}\n"
            "}\n",
            encoding="utf-8",
        )
        before = self.conf.read_text(encoding="utf-8")
        text = self.run_script()
        self.assertEqual(text, before)

    def test_changed_config_restarts_a_managed_hypridle(self) -> None:
        # a running hypridle only uses the new hook after it re-reads its config
        log = self.stub_systemctl()
        self.run_script()  # writes a fresh config (changed)
        self.assertIn("--user try-restart hypridle.service", log.read_text(encoding="utf-8"))

    def test_unchanged_config_does_not_restart_hypridle(self) -> None:
        log = self.stub_systemctl()
        lock = f'sh "{self.xdg}/quickshell/{LOCK_CMD_SUFFIX}"'
        self.conf.write_text(
            "general {\n"
            "    inhibit_sleep = 3\n"
            f"    before_sleep_cmd = {lock}\n"
            "}\n",
            encoding="utf-8",
        )
        self.run_script()
        self.assertFalse(log.exists() and "try-restart" in log.read_text(encoding="utf-8"))

    def test_a_commented_lock_hook_does_not_skip_the_sleep_lock_setup(self) -> None:
        # a `# lock-via-ipc.sh` comment used to count as "already configured", leaving the config unchanged
        self.conf.write_text(
            "general {\n"
            "    # before_sleep_cmd = sh /old/lock-via-ipc.sh\n"
            "    timeout = 600\n"
            "}\n",
            encoding="utf-8",
        )
        text = self.run_script()
        code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        self.assertEqual(code.count(LOCK_CMD_SUFFIX), 1, text)
        self.assertRegex(self.general_block(code), r"before_sleep_cmd\s*=.*" + LOCK_CMD_SUFFIX)
        self.assertIn("# before_sleep_cmd = sh /old/lock-via-ipc.sh", text, "the comment must be kept")
        self.assertIn("inhibit_sleep = 3", self.general_block(code))

    def test_backup_is_private_and_never_written_through_a_symlink(self) -> None:
        backup = Path(str(self.conf) + ".macshell-backup")
        target = self.base / "target.conf"
        target.write_text("do not touch\n", encoding="utf-8")
        self.conf.write_text("general {\n    timeout = 600\n}\n", encoding="utf-8")
        backup.symlink_to(target)
        self.run_script()
        self.assertEqual(target.read_text(encoding="utf-8"), "do not touch\n",
                         "the backup write followed a planted symlink")
        self.assertTrue(backup.is_symlink())

    def test_backup_file_is_created_with_owner_only_permissions(self) -> None:
        self.conf.write_text("general {\n    timeout = 600\n}\n", encoding="utf-8")
        self.run_script()
        backup = Path(str(self.conf) + ".macshell-backup")
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600, oct(backup.stat().st_mode & 0o777))

    def test_a_started_hypridle_is_detached_through_setsid(self) -> None:
        log = self.base / "setsid.log"
        systemctl = self.bin / "systemctl"
        systemctl.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        systemctl.chmod(0o755)
        setsid = self.bin / "setsid"
        setsid.write_text(
            "#!/bin/sh\n" f'printf "%s\\n" "$*" >> "{log}"\n' 'exec "$@"\n', encoding="utf-8"
        )
        setsid.chmod(0o755)
        for name in ("hypridle", "pgrep"):
            p = self.bin / name
            p.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            p.chmod(0o755)
        self.run_script()  # writes a fresh config, so hypridle is started
        deadline = time.monotonic() + (2.0 if STRICT_TIMING else 15.0)
        while time.monotonic() < deadline and not (log.exists() and log.read_text(encoding="utf-8").strip()):
            time.sleep(0.02)
        self.assertTrue(log.exists(), "hypridle was not started through setsid")
        self.assertIn("hypridle", log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
