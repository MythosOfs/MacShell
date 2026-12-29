import hashlib
import io
import json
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

    def test_pause_code_is_the_same_as_in_the_installer(self):
        # both scripts are installed alone, so neither can source the other
        def block(path):
            text = path.read_text()
            return text[text.index("# ── pause a running shell"):text.index("# ── end of the shared text")]
        self.assertEqual(block(SCRIPT), block(SCRIPT.parents[1] / "install.sh"))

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


# Stub curl for the update channels. $STUB_HEAD is the newest commit of the branch ("" = the API does not answer),
# $STUB_RELEASE the latest release tag ("" = no release). Every URL asked for is appended to $STUB_LOG.
CHANNEL_CURL_STUB = """#!/bin/sh
out=""; prev=""; url=""
for a in "$@"; do
    if [ "$prev" = "-o" ]; then out="$a"; fi
    prev="$a"; url="$a"
done
printf '%s\\n' "$url" >> "$STUB_LOG"
case "$url" in
    */commits/main) [ -n "$STUB_HEAD" ] || exit 22; printf '%s' "$STUB_HEAD" ;;
    */releases/latest) [ -n "$STUB_RELEASE" ] || exit 22; printf '{"tag_name": "%s"}\\n' "$STUB_RELEASE" ;;
    */MacShell/VERSION) printf '0.5.3\\n' ;;
    */archive/*.tar.gz) cp "$STUB_TARBALL" "$out" ;;
    *) exit 22 ;;
esac
"""

OLD_COMMIT = "c34ec15" + "a" * 33
NEW_COMMIT = "f8f9425" + "b" * 33


class MacShellUpdateChannelTest(unittest.TestCase):
    """Item 967: channel_pref=main follows the commits of the branch, not the version number (which rarely changes)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        (self.tmp / "bin").mkdir()
        self.script = self.tmp / "bin" / "macshell-update"
        shutil.copy(SCRIPT, self.script)
        self.dest = self.tmp / "config" / "quickshell" / "MacShell"
        self.dest.mkdir(parents=True)
        (self.dest / "VERSION").write_text("0.5.3\n")
        self.state = self.tmp / "data" / "macshell" / "state.env"
        self.state.parent.mkdir(parents=True)
        (self.tmp / "stub").mkdir()
        curl = self.tmp / "stub" / "curl"
        curl.write_text(CHANNEL_CURL_STUB)
        curl.chmod(0o755)
        self.log = self.tmp / "urls"
        self.log.touch()
        # the downloaded install.sh only records its arguments
        self.install_args = self.tmp / "install-args"
        install = f"#!/bin/sh\necho \"$@\" > '{self.install_args}'\n".encode()
        with tarfile.open(self.tmp / "archive.tar.gz", "w:gz") as tf:
            info = tarfile.TarInfo("MacShell-x/install.sh")
            info.size = len(install)
            tf.addfile(info, io.BytesIO(install))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("MACSHELL_") and k != "GITHUB_TOKEN"}
        self.env.update(PATH=f"{self.tmp / 'stub'}:{os.environ['PATH']}", HOME=str(self.tmp / "home"),
                        XDG_CONFIG_HOME=str(self.tmp / "config"), XDG_DATA_HOME=str(self.tmp / "data"),
                        STUB_LOG=str(self.log), STUB_TARBALL=str(self.tmp / "archive.tar.gz"))

    def run_script(self, *args, installed=OLD_COMMIT, pref="main", head=NEW_COMMIT, release="", **env):
        lines = ["repo=example/MacShell", "branch=main", "installed_version=0.5.3"]
        if pref is not None:
            lines.append(f"channel_pref={pref}")
        if installed is not None:
            lines.append(f"installed={installed}")
        self.state.write_text("\n".join(lines) + "\n")
        return subprocess.run(["bash", str(self.script), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              env={**self.env, "STUB_HEAD": head, "STUB_RELEASE": release, **env})

    def test_main_offers_a_newer_commit_with_the_same_version(self):
        r = self.run_script("check")
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertIn("c34ec15 -> f8f9425", r.stdout)

    def test_main_check_json_names_both_commits_and_downloads_nothing(self):
        r = self.run_script("check", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLessEqual({"status": "available", "installed": "c34ec15", "latest": "f8f9425", "type": "branch",
                              "url": f"https://github.com/example/MacShell/commit/{NEW_COMMIT}"}.items(),
                             json.loads(r.stdout).items())
        self.assertNotIn("/archive/", self.log.read_text())
        self.assertFalse(self.install_args.exists())

    def test_main_ignores_releases(self):
        r = self.run_script("check", release="v0.5.3")
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)

    def test_main_is_up_to_date_at_the_branch_head(self):
        # install.sh records a 40 digit id, "--ref c34ec15" an abbreviated one
        for installed in (NEW_COMMIT, NEW_COMMIT[:7]):
            with self.subTest(installed=installed):
                r = self.run_script("check", installed=installed)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("up to date (f8f9425)", r.stdout)
                r = self.run_script("update", "--yes", installed=installed)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("Already up to date (f8f9425)", r.stdout)
        self.assertFalse(self.install_args.exists())

    def test_main_update_installs_the_branch_head(self):
        r = self.run_script("update", "--yes")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"/archive/{NEW_COMMIT}.tar.gz", self.log.read_text())
        self.assertIn(f"--resolved-id {NEW_COMMIT} --resolved-type branch", self.install_args.read_text())

    def test_main_without_a_known_commit_offers_the_update(self):
        for installed in (None, "", "unknown", "local", "0.5.3", "v0.5.3"):
            with self.subTest(installed=installed):
                r = self.run_script("check", installed=installed)
                self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
                self.assertIn("Installed version unknown; latest is f8f9425", r.stdout)

    def test_main_reports_an_error_when_the_commit_cannot_be_read(self):
        # the version number would still be readable here: falling back to it is the bug
        for head in ("", "<html>rate limit exceeded, try again later</html>"):
            with self.subTest(head=head):
                r = self.run_script("check", head=head)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assertIn("Could not reach GitHub", r.stdout)
                self.assertEqual(json.loads(self.run_script("check", "--json", head=head).stdout)["status"], "error")
                r = self.run_script("update", "--yes", head=head)
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse(self.install_args.exists())

    def test_channel_from_the_environment_wins_like_in_install_sh(self):
        self.assertEqual(self.run_script("check", pref="release", MACSHELL_CHANNEL="main").returncode, 10)
        self.assertEqual(self.run_script("check", MACSHELL_CHANNEL="release").returncode, 0)

    def test_other_channels_still_compare_versions(self):
        for pref in ("release", "stable", "", None):
            with self.subTest(pref=pref):
                r = self.run_script("check", pref=pref, release="v0.5.3")
                self.assertEqual((r.returncode, r.stdout), (0, "MacShell is up to date (0.5.3)\n"))
                r = self.run_script("check", pref=pref)                         # no release: VERSION on the branch
                self.assertEqual((r.returncode, r.stdout), (0, "MacShell is up to date (0.5.3)\n"))
                r = self.run_script("check", pref=pref, release="v0.6.0")
                self.assertEqual((r.returncode, r.stdout), (10, "Update available: 0.5.3 -> v0.6.0\n"))
        self.assertNotIn("/commits/", self.log.read_text())


if __name__ == "__main__":
    unittest.main()
