import binascii
from contextlib import closing
import importlib.util
import os
import shutil
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def make_valid_1x1_png() -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", binascii.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def load_module(rel_path: str, name: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


class ScreenshotSearchHttpClientTest(unittest.TestCase):
    def test_index_handles_unreachable_vision_port_without_nameerror(self):
        mod = load_module("MacShell/assets/screenshot-search.py", "screenshot_search_r2b1")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "shots"
            folder.mkdir()
            # Minimal valid 1x1 PNG header/bytes so read_image succeeds.
            img = folder / "Screenshot-2026-12-11_12-00-00.png"
            img.write_bytes(make_valid_1x1_png())
            # Pick a port that is guaranteed not listening.
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            closed_port = s.getsockname()[1]
            s.close()

            # Only the fixture folder: without this the pass also OCRs every screenshot on the developer's real Desktop.
            calls = []
            real_run = mod.subprocess.run

            def spy(cmd, *args, **kwargs):
                calls.append(os.path.basename(cmd[0]))
                return real_run(cmd, *args, **kwargs)

            with closing(sqlite3.connect(":memory:")) as db, \
                    unittest.mock.patch.object(mod, "desktop_folder", return_value=folder), \
                    unittest.mock.patch.object(mod.subprocess, "run", spy):
                res = mod.index(db, str(folder), closed_port, 0)
            self.assertEqual(res["vision"], "unavailable")
            self.assertNotIn("magick", calls, "an image was resized for a vision server that is not there")


class ShellAiRuntimeDirHardeningTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_module("MacShell/assets/shell-ai.py", "shell_ai_r2b1")

    def test_runtime_dir_avoids_tmp_fallback_when_xdg_unset(self):
        old_xdg = os.environ.pop("XDG_RUNTIME_DIR", None)
        old_state = os.environ.get("XDG_STATE_HOME")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                os.environ["XDG_STATE_HOME"] = tmp
                rd = self.mod.runtime_dir()
                self.assertNotEqual(rd, Path(f"/tmp/macshell-{os.getuid()}"))
                expected = {Path(f"/run/user/{os.getuid()}"), Path(tmp) / "macshell" / "run"}
                self.assertIn(rd, expected, f"unexpected runtime_dir fallback: {rd}")
        finally:
            if old_xdg is not None:
                os.environ["XDG_RUNTIME_DIR"] = old_xdg
            if old_state is not None:
                os.environ["XDG_STATE_HOME"] = old_state
            else:
                os.environ.pop("XDG_STATE_HOME", None)

    def test_ensure_runtime_dir_creates_0700_and_tightens_loose_perms(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "run"
            rd = self.mod.ensure_runtime_dir(target)
            self.assertEqual(rd, target)
            self.assertEqual(stat.S_IMODE(os.lstat(rd).st_mode), 0o700)

            os.chmod(rd, 0o755)
            self.mod.ensure_runtime_dir(target)
            self.assertEqual(stat.S_IMODE(os.lstat(rd).st_mode), 0o700)

    def test_ensure_runtime_dir_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            real_dir = Path(tmp) / "real"
            real_dir.mkdir(mode=0o700)
            link = Path(tmp) / "link"
            link.symlink_to(real_dir)
            with self.assertRaises(PermissionError):
                self.mod.ensure_runtime_dir(link)

    def test_open_secure_file_refuses_symlink_without_truncating_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            victim = Path(tmp) / "victim.txt"
            victim.write_text("keep-me")
            lock_link = Path(tmp) / "macshell-shell-ai.lock"
            lock_link.symlink_to(victim)
            with self.assertRaises(OSError):
                self.mod._open_secure_file(lock_link, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            self.assertEqual(victim.read_text(), "keep-me")


class MacShellUpdateSafetyTest(unittest.TestCase):
    SCRIPT = ROOT / "MacShell" / "macshell-update"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        (tmp / "bin").mkdir()
        self.script = tmp / "bin" / "macshell-update"
        shutil.copy(self.SCRIPT, self.script)
        self.dest = tmp / "config" / "quickshell" / "MacShell"
        self.dest.mkdir(parents=True)
        (self.dest / "VERSION").write_text("0.9.0\n")
        (self.dest / "shell.qml").write_text("// current\n")

        self.backup = tmp / "data" / "macshell" / "backups" / "20261211-120000"
        (self.backup / "MacShell").mkdir(parents=True)
        (self.backup / "MacShell" / "VERSION").write_text("0.8.0\n")
        (self.backup / "MacShell" / "shell.qml").write_text("// backup\n")

        self.env = {
            **os.environ,
            "HOME": str(tmp / "home"),
            "XDG_CONFIG_HOME": str(tmp / "config"),
            "XDG_DATA_HOME": str(tmp / "data"),
        }
        (tmp / "home").mkdir()
        self.env.pop("MACSHELL_DEST", None)
        self.env.pop("MACLOCK_DEST", None)

    def test_rollback_refuses_unsafe_home_dest(self):
        env = {**self.env, "MACSHELL_DEST": self.env["HOME"]}
        marker = Path(self.env["HOME"]) / "important.txt"
        marker.write_text("precious")
        r = subprocess.run(["bash", str(self.script), "rollback", "--yes"], env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a safe destination", r.stderr)
        self.assertEqual(marker.read_text(), "precious")

    def test_rollback_refuses_symlink_dest(self):
        tmp = Path(self._tmp.name)
        victim = tmp / "victim_dir"
        victim.mkdir()
        (victim / "keep").write_text("intact")
        link = tmp / "config" / "quickshell" / "MacShellLink"
        link.symlink_to(victim)
        for dest_val in (str(link), str(link) + "/"):
            env = {**self.env, "MACSHELL_DEST": dest_val}
            r = subprocess.run(["bash", str(self.script), "rollback", "--yes"], env=env,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0, f"should reject {dest_val}")
            self.assertIn("symlink", r.stderr)
            self.assertEqual((victim / "keep").read_text(), "intact")

    def test_rollback_succeeds_with_trailing_slash_dest(self):
        env = {**self.env, "MACSHELL_DEST": str(self.dest) + "/"}
        r = subprocess.run(["bash", str(self.script), "rollback", "--yes"], env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.dest / "VERSION").read_text(), "0.8.0\n")

    def test_rollback_refuses_backup_without_shell_qml(self):
        (self.backup / "MacShell" / "shell.qml").unlink()
        r = subprocess.run(["bash", str(self.script), "rollback", "--yes"], env=self.env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((self.dest / "VERSION").read_text(), "0.9.0\n")

    def test_rollback_preserves_current_dest_when_copy_fails(self):
        # Make a file inside backup unreadable so cp -a fails before swapping.
        secret = self.backup / "MacShell" / "unreadable.txt"
        secret.write_text("x")
        secret.chmod(0o000)
        self.addCleanup(lambda: secret.chmod(0o600) if secret.exists() else None)
        if os.geteuid() == 0:
            self.skipTest("root ignores chmod 000")
        r = subprocess.run(["bash", str(self.script), "rollback", "--yes"], env=self.env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((self.dest / "VERSION").read_text(), "0.9.0\n")
        self.assertEqual((self.dest / "shell.qml").read_text(), "// current\n")

    def test_notify_option_is_accepted_not_exit_2(self):
        # With --notify and up-to-date stubbed curl, update must not fail with exit 2 (unknown option).
        tmp = Path(self._tmp.name)
        stub = tmp / "stub"
        stub.mkdir()
        curl = stub / "curl"
        curl.write_text("#!/bin/sh\nfor u; do :; done\ncase \"$u\" in */MacShell/VERSION) echo 0.9.0;; *) exit 22;; esac\n")
        curl.chmod(0o755)
        env = {**self.env, "PATH": f"{stub}:{self.env['PATH']}"}
        r = subprocess.run(["bash", str(self.script), "update", "--yes", "--notify"], env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Already up to date", r.stdout)

    def test_install_sh_quotes_auto_update_execstart(self):
        src = (ROOT / "install.sh").read_text()
        self.assertIn('local upd="\\"$BIN_DIR/macshell-update\\" update --yes --notify"', src)


if __name__ == "__main__":
    unittest.main()
