from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import pathlib
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
spec = importlib.util.spec_from_file_location("ai_core_cfg_safety", ASSETS / "ai_core.py")
ai_core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ai_core)


def update(path, key="k", value=1):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        result = ai_core.locked_update_json(path, lambda raw: raw.__setitem__(key, value))
    return result, err.getvalue()


class CorruptConfigBackupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "config.json")

    def backups(self):
        return sorted(n for n in os.listdir(self._tmp.name) if n.startswith("config.json.corrupt-"))

    def test_truncated_json_is_saved_byte_exact(self):
        original = b'{"api_key": "abc", "model": "x'
        pathlib.Path(self.path).write_bytes(original)
        result, err = update(self.path)
        self.assertEqual(result, {"k": 1})
        names = self.backups()
        self.assertEqual(len(names), 1)
        backup = os.path.join(self._tmp.name, names[0])
        self.assertEqual(pathlib.Path(backup).read_bytes(), original)
        self.assertEqual(stat.S_IMODE(os.stat(backup).st_mode), 0o600)
        self.assertIn(self.path, err)
        self.assertNotIn("abc", err)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_json_array_is_saved(self):
        pathlib.Path(self.path).write_bytes(b"[1, 2]")
        result, err = update(self.path)
        self.assertEqual(result, {"k": 1})
        names = self.backups()
        self.assertEqual(len(names), 1)
        self.assertEqual(pathlib.Path(self._tmp.name, names[0]).read_bytes(), b"[1, 2]")
        self.assertIn("not an object", err)

    def test_retention_keeps_newest_three(self):
        for i in range(5):
            pathlib.Path(self.path).write_bytes(b"broken-%d" % i)
            update(self.path)
        names = self.backups()
        self.assertEqual(len(names), 3)
        contents = [pathlib.Path(self._tmp.name, n).read_bytes() for n in names]
        self.assertEqual(contents, [b"broken-2", b"broken-3", b"broken-4"])

    def test_missing_empty_and_valid_files_leave_no_backup(self):
        result, err = update(self.path)
        self.assertEqual(result, {"k": 1})
        self.assertEqual(err, "")
        update(self.path, "k2", 2)
        pathlib.Path(self.path).write_bytes(b"")
        result, err = update(self.path)
        self.assertEqual(result, {"k": 1})
        self.assertEqual(err, "")
        self.assertEqual(self.backups(), [])

    def test_symlink_at_backup_target_is_not_followed(self):
        victim = os.path.join(self._tmp.name, "victim")
        pathlib.Path(victim).write_bytes(b"keep")
        pinned = 1_700_000_000_123_456_789
        stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(pinned // 10**9)) + f"-{pinned % 10**9:09d}"
        os.symlink(victim, f"{self.path}.corrupt-{stamp}")
        pathlib.Path(self.path).write_bytes(b"{")
        with mock.patch.object(ai_core.time, "time_ns", return_value=pinned):
            update(self.path)
        self.assertEqual(pathlib.Path(victim).read_bytes(), b"keep")
        saved = [n for n in self.backups() if not os.path.islink(os.path.join(self._tmp.name, n))]
        self.assertEqual(len(saved), 1)
        self.assertEqual(pathlib.Path(self._tmp.name, saved[0]).read_bytes(), b"{")

    def test_symlinked_config_is_not_copied(self):
        secret = os.path.join(self._tmp.name, "secret")
        pathlib.Path(secret).write_bytes(b"top-secret")
        os.symlink(secret, self.path)
        result, err = update(self.path)
        self.assertEqual(result, {"k": 1})
        self.assertEqual(pathlib.Path(secret).read_bytes(), b"top-secret")
        for n in self.backups():
            self.assertNotIn(b"top-secret", pathlib.Path(self._tmp.name, n).read_bytes())
        self.assertNotIn("top-secret", err)

    def test_fifo_config_does_not_hang(self):
        os.mkfifo(self.path)
        result, _err = update(self.path)
        self.assertEqual(result, {"k": 1})

    def test_identical_timestamps_keep_newest_three(self):
        pinned = 1_700_000_000_123_456_789
        with mock.patch.object(ai_core.time, "time_ns", return_value=pinned):
            for i in range(14):
                pathlib.Path(self.path).write_bytes(b"broken-%d" % i)
                update(self.path)
        names = self.backups()
        self.assertEqual(len(names), 3)
        contents = [pathlib.Path(self._tmp.name, n).read_bytes() for n in names]
        self.assertEqual(contents, [b"broken-11", b"broken-12", b"broken-13"])

    def test_foreign_files_are_neither_pruned_nor_counted(self):
        foreign = os.path.join(self._tmp.name, "config.json.corrupt-x")
        pathlib.Path(foreign).write_bytes(b"mine")
        for i in range(5):
            pathlib.Path(self.path).write_bytes(b"broken-%d" % i)
            update(self.path)
        self.assertEqual(pathlib.Path(foreign).read_bytes(), b"mine")
        own = [n for n in self.backups() if n != "config.json.corrupt-x"]
        self.assertEqual(len(own), 3)

    def test_unwritable_backup_does_not_block_update(self):
        pathlib.Path(self.path).write_bytes(b"{")
        with mock.patch.object(ai_core.os, "link", side_effect=PermissionError("no")):
            result, err = update(self.path)
        self.assertEqual(result, {"k": 1})
        self.assertIn("could not save a backup", err)
        self.assertEqual([n for n in os.listdir(self._tmp.name) if n.endswith(".tmp")], [])


class AppmenuBridgeSignalTests(unittest.TestCase):
    def test_watch_start_is_silent_on_stderr(self):
        dbus = shutil.which("dbus-run-session")
        self.assertIsNotNone(dbus, "dbus-run-session is required for this test")
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "stderr"), "w+", encoding="utf-8") as err, subprocess.Popen(
                [dbus, "--", sys.executable, "-B", "-W", "always",
                 str(ASSETS / "appmenu-bridge.py"), "watch"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True, cwd=tmp,
                env={**os.environ, "HOME": tmp}, start_new_session=True,
            ) as proc:
                killer = threading.Timer(30, os.killpg, (proc.pid, signal.SIGKILL))
                killer.start()
                try:
                    ready = proc.stdout.readline()      # EOF on stdin ends the bridge, so close it only after this
                    proc.communicate()
                finally:
                    killer.cancel()
                err.seek(0)
                stderr = err.read()
        self.assertEqual(proc.returncode, 0, stderr)
        self.assertIn('"ready"', ready)
        self.assertNotIn("PyGIDeprecationWarning", stderr)
        self.assertNotIn("unix_signal_add", stderr)


if __name__ == "__main__":
    unittest.main()
