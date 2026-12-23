import hashlib
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "MacShell" / "macshell-update"

# Stub curl: the URL is the last argument; MacShell/VERSION answers $STUB_REMOTE_VERSION, everything else fails.
CURL_STUB = """#!/bin/sh
for url; do :; done
case "$url" in
    */MacShell/VERSION) printf '%s\\n' "$STUB_REMOTE_VERSION" ;;
    *) exit 22 ;;
esac
"""


class MacShellUpdateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        # Installed layout: the script sits in bin/ without a VERSION next to it.
        (tmp / "bin").mkdir()
        self.script = tmp / "bin" / "macshell-update"
        shutil.copy(SCRIPT, self.script)
        dest = tmp / "config" / "quickshell" / "MacShell"
        dest.mkdir(parents=True)
        (dest / "VERSION").write_text("0.5.3\n")
        (tmp / "stub").mkdir()
        curl = tmp / "stub" / "curl"
        curl.write_text(CURL_STUB)
        curl.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{tmp / 'stub'}:{os.environ['PATH']}",
            "XDG_CONFIG_HOME": str(tmp / "config"),
            "XDG_DATA_HOME": str(tmp / "data"),
        }
        self.env.pop("MACSHELL_DEST", None)

    def run_script(self, *args, remote="0.5.3"):
        env = {**self.env, "STUB_REMOTE_VERSION": remote}
        return subprocess.run(["bash", str(self.script), *args], env=env, capture_output=True, text=True)

    def test_status_reads_installed_version_from_dest(self):
        r = self.run_script("status")
        self.assertIn("installed : 0.5.3", r.stdout)

    def test_check_uptodate_via_macshell_version(self):
        r = self.run_script("check", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        for part in ('"status":"uptodate"', '"installed":"0.5.3"', '"latest":"0.5.3"'):
            self.assertIn(part, r.stdout)

    def test_check_update_available(self):
        r = self.run_script("check", remote="0.6.0")
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertIn("0.5.3 -> 0.6.0", r.stdout)

    def _rollback_fixture(self):
        """install.sh layout: both components backed up under one timestamp, lock_dest recorded in state.env."""
        tmp = Path(self._tmp.name)
        quick = tmp / "config" / "quickshell"
        lock_dest = quick / "MacLock"
        lock_dest.mkdir(parents=True)
        (lock_dest / "VERSION").write_text("new-lock\n")
        (quick / "MacShell" / "VERSION").write_text("new-shell\n")
        backup = tmp / "data" / "macshell" / "backups" / "20261201-120000"
        for name, ver in (("MacShell", "old-shell"), ("MacLock", "old-lock")):
            (backup / name).mkdir(parents=True)
            (backup / name / "VERSION").write_text(ver + "\n")
            (backup / name / "shell.qml").write_text("// " + name + "\n")
        state = [f"dest={quick / 'MacShell'}", "installed=abc", f"lock_dest={lock_dest}"]
        (tmp / "data" / "macshell" / "state.env").write_text("\n".join(state) + "\n")
        return quick / "MacShell", lock_dest

    def test_rollback_without_yes_and_closed_stdin_cancels(self):
        # MAC-025: the installer GUI runs the script with no stdin; without --yes the prompt reads EOF.
        dest, lock = self._rollback_fixture()
        r = subprocess.run(["bash", str(self.script), "rollback"], env=self.env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Cancelled.", r.stdout)
        self.assertEqual((dest / "VERSION").read_text(), "new-shell\n")

    def test_rollback_yes_restores_shell_and_lock(self):
        # MAC-025 + MAC-026: --yes restores MacShell and MacLock from the same backup.
        dest, lock = self._rollback_fixture()
        r = subprocess.run(["bash", str(self.script), "rollback", "--yes"], env=self.env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((dest / "VERSION").read_text(), "old-shell\n")
        self.assertEqual((lock / "VERSION").read_text(), "old-lock\n")

    def test_rollback_restores_the_keybinds_of_that_version(self):
        # Item 746: an older shell does not know the events the newer keybinds send.
        self._rollback_fixture()
        tmp = Path(self._tmp.name)
        backup = next((tmp / "data" / "macshell" / "backups").iterdir()) / "hyprlua"
        for folder, text in ((backup, "old-keys\n"), (tmp / "config" / "hypr", "new-keys\n")):
            folder.mkdir()
            (folder / "macshell.lua").write_text(text)
        r = subprocess.run(["bash", str(self.script), "rollback", "--yes"], env=self.env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((tmp / "config" / "hypr" / "macshell.lua").read_text(), "old-keys\n")

    def test_rollback_lock_dest_from_state_env(self):
        # MAC-026: a custom MacLock location recorded by install.sh is honoured.
        dest, default_lock = self._rollback_fixture()
        custom = Path(self._tmp.name) / "custom-lock"
        custom.mkdir()
        (custom / "VERSION").write_text("new-lock\n")
        state = Path(self._tmp.name) / "data" / "macshell" / "state.env"
        state.write_text(state.read_text().replace(f"lock_dest={default_lock}", f"lock_dest={custom}"))
        r = subprocess.run(["bash", str(self.script), "rollback", "--yes"], env=self.env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((custom / "VERSION").read_text(), "old-lock\n")
        self.assertEqual((default_lock / "VERSION").read_text(), "new-lock\n")

    def test_installer_gui_rollback_passes_yes(self):
        qml = (SCRIPT.parents[1] / "MacInstaller" / "shell.qml").read_text()
        self.assertIn('"/macshell-update", "rollback", "--yes"]', qml)


UPDATE_CURL_STUB = """#!/bin/sh
out=""; prev=""; url=""
for a in "$@"; do
    if [ "$prev" = "-o" ]; then out="$a"; fi
    prev="$a"; url="$a"
done
case "$url" in
    *.tar.gz)
        if [ -n "$out" ]; then cp "$STUB_TARBALL" "$out"; else cat "$STUB_TARBALL"; fi ;;
    *) exit 22 ;;
esac
"""

REF = "0123456789abcdef0123456789abcdef01234567"


class MacShellUpdateArchiveTest(unittest.TestCase):
    """R3-Batch 1 update integrity: pin when possible, warn + safely validate otherwise."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.marker = self.tmp / "install-ran"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        curl = self.bin / "curl"
        curl.write_text(UPDATE_CURL_STUB)
        curl.chmod(0o755)
        self.script = self.tmp / "macshell-update"
        shutil.copy(SCRIPT, self.script)
        self.dest = self.tmp / "config" / "quickshell" / "MacShell"
        self.dest.mkdir(parents=True)
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "XDG_CONFIG_HOME": str(self.tmp / "config"),
            "XDG_DATA_HOME": str(self.tmp / "data"),
            "HOME": str(self.tmp / "home"),
            "MACSHELL_DEST": str(self.dest),
            "STUB_TARBALL": str(self.tmp / "archive.tar.gz"),
        }
        for key in ("MACSHELL_SHA256", "MACSHELL_TARBALL_SHA256", "MACSHELL_REQUIRE_SHA256", "MACSHELL_ALLOW_UNVERIFIED"):
            self.env.pop(key, None)

    def _write_archive(self, extra=None):
        install = f"#!/bin/sh\necho ran > '{self.marker}'\nexit 0\n".encode()
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for name, data in ((f"MacShell-{REF}/install.sh", install), (f"MacShell-{REF}/VERSION", b"9.9.9\n")):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            for member, fileobj in extra or []:
                tf.addfile(member, fileobj)
        raw = buf.getvalue()
        Path(self.env["STUB_TARBALL"]).write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    def _run(self, *args, extra_env=None):
        env = {**self.env, **(extra_env or {})}
        return subprocess.run(["bash", str(self.script), "update", "--ref", REF, "--yes", *args],
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)

    def test_unpublished_checksum_warns_but_extracts_safely(self):
        self._write_archive()
        r = self._run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("warning: no SHA-256 checksum", r.stderr)
        self.assertTrue(self.marker.is_file(), "install.sh from a validated archive must run")

    def test_path_traversal_is_rejected_before_extraction(self):
        payload = b"owned\n"
        evil = tarfile.TarInfo("../evil.txt")
        evil.size = len(payload)
        evil_payload = io.BytesIO(payload)
        self._write_archive(extra=[(evil, evil_payload)])
        r = self._run()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unsafe path", r.stderr.lower())
        self.assertFalse(self.marker.exists())
        self.assertFalse((self.tmp / "evil.txt").exists())

    def test_absolute_path_is_rejected_before_extraction(self):
        payload = b"owned\n"
        evil = tarfile.TarInfo("/tmp/macshell-evil.txt")
        evil.size = len(payload)
        self._write_archive(extra=[(evil, io.BytesIO(payload))])
        r = self._run()
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.marker.exists())

    def test_escaping_symlink_is_rejected_before_extraction(self):
        link = tarfile.TarInfo(f"MacShell-{REF}/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "../../etc/passwd"
        self._write_archive(extra=[(link, None)])
        r = self._run()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("link escapes", r.stderr.lower())
        self.assertFalse(self.marker.exists())

    def test_checksum_mismatch_aborts_before_extraction(self):
        self._write_archive()
        r = self._run("--sha256", "0" * 64)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Checksum mismatch", r.stderr)
        self.assertFalse(self.marker.exists())

    def test_matching_checksum_verifies_and_extracts(self):
        digest = self._write_archive()
        r = self._run("--sha256", digest)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Verified SHA-256", r.stdout + r.stderr)
        self.assertTrue(self.marker.is_file())

    def test_require_sha256_without_upstream_checksum_fails_closed(self):
        self._write_archive()
        r = self._run("--require-sha256")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no SHA-256 checksum", r.stderr)
        self.assertFalse(self.marker.exists())

    def test_env_require_sha256_also_fails_closed(self):
        self._write_archive()
        r = self._run(extra_env={"MACSHELL_REQUIRE_SHA256": "1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
