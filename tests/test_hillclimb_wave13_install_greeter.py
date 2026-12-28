"""Item 546 · Hillclimb wave 13: install.sh, macshell-update, MacInstaller, MacGreeter and hypr-macshell.

Every test runs inside its own sandbox (TMPDIR, a fake HOME and PATH stubs for systemctl/qs/hyprctl/mpvpaper/nc).
Nothing here touches the real greetd / quickshell / hypridle configuration or a running shell.

Covered: BUG-042, 043, 044, 106, 107, 108, 132, 133, 209, 210, 211, 212, 213, 214, 215, 216, 225 and
PERF-120, PERF-121.
"""

import hashlib
import io
import os
import shutil
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "install.sh"
UPDATE = ROOT / "MacShell" / "macshell-update"
GREETER_APPLY = ROOT / "MacGreeter" / "macshell-greeter-apply"
GREETER_SYNC = ROOT / "MacGreeter" / "macshell-greeter-sync"
GREETER_QML = ROOT / "MacGreeter" / "shell.qml"
INSTALLER_QML = ROOT / "MacInstaller" / "shell.qml"
WALLSUP = ROOT / "hypr-macshell" / "scripts" / "macshell-wallsupervisor.sh"
WALLPAUSE = ROOT / "hypr-macshell" / "scripts" / "macshell-wallpause.sh"
SETWALL = ROOT / "hypr-macshell" / "scripts" / "macshell-setwall.sh"
SOUNDS = ROOT / "hypr-macshell" / "scripts" / "macshell-make-sounds.py"
EMOJI_CONF = ROOT / "hypr-macshell" / "75-apple-emoji.conf"

BASE_PATH = "/usr/local/bin:/usr/bin:/bin"


def sh_quote(path):
    return "'" + str(path).replace("'", "'\\''") + "'"


def stub(directory, name, body):
    path = Path(directory) / name
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def run(cmd, env, cwd=None, timeout=180):
    return subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=timeout)


def func_text(path, name):
    """Return the shell source of `name() { ... }` (single-line or with the closing brace at column 0)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if not line.startswith(name + "() {"):
            continue
        if line.rstrip().endswith("}"):
            return line
        body = [line]
        for follow in lines[index + 1:]:
            body.append(follow)
            if follow == "}":
                return "\n".join(body)
    raise AssertionError(f"{name}() not found in {path}")


def wait_until(pred, timeout=5.0, interval=0.02):
    if not STRICT_TIMING:
        timeout *= 3.0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(interval)
    return bool(pred())


class Sandbox(unittest.TestCase):
    """A throwaway HOME, TMPDIR and PATH stub folder for one test."""

    SPAWNS_DAEMONS = False

    def sandbox(self, track_procs=None):
        holder = tempfile.TemporaryDirectory(prefix="macshell-wave13-")
        self.addCleanup(holder.cleanup)
        root = Path(holder.name)
        home = root / "home"
        stub_dir = root / "stub"
        tmp = root / "tmp"
        for d in (home, stub_dir, tmp):
            d.mkdir()
        if self.SPAWNS_DAEMONS if track_procs is None else track_procs:
            self.addCleanup(self._kill_leftovers, root)
        return root, home, stub_dir, tmp

    def _kill_leftovers(self, root):
        subprocess.run(["pkill", "-f", str(root)], capture_output=True)

    def env(self, root, home, stub_dir, tmp, extra=None, path=None):
        env = {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local/share"),
            "XDG_STATE_HOME": str(home / ".local/state"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_RUNTIME_DIR": str(root / "runtime"),
            "TMPDIR": str(tmp),
            "PATH": path or f"{stub_dir}:{BASE_PATH}",
            "LANG": "C",
            "LC_ALL": "C",
            "TERM": "dumb",
            # the production waits (0.5 s verify poll, 5 s wallpaper poll) would make this file run for half a minute
            "MACSHELL_VERIFY_STEP_S": "0.05",
            "MACSHELL_WALLSUP_POLL_S": "0.05",
        }
        env.update(extra or {})
        return env


class InstallLibTest(Sandbox):
    """Runs install.sh functions for real: MACSHELL_INSTALL_LIB_ONLY stops it after the definitions."""

    def run_lib(self, body, stubs=None, extra_env=None):
        root, home, stub_dir, tmp = self.sandbox()
        for name, content in (stubs or {}).items():
            stub(stub_dir, name, content)
        harness = root / "harness.sh"
        harness.write_text(
            "export MACSHELL_INSTALL_LIB_ONLY=1\n"
            "set --\n"
            f"source {sh_quote(INSTALL)}\n"
            "set +e\n" + body + "\n",
            encoding="utf-8")
        env = self.env(root, home, stub_dir, tmp, extra_env)
        proc = run(["bash", str(harness)], env, cwd=str(root))
        return proc, root


class UpdateVergleicheTest(InstallLibTest):
    """BUG-132: `ver_ge` must treat a pre-release as older than its release."""

    TABLE = [
        ("1.0.0", "1.0.0-rc1", True),
        ("1.0.0-rc1", "1.0.0", False),
        ("1.0.10", "1.0.9", True),
        ("1.0.9", "1.0.10", False),
        ("2.0", "2.0.1", False),
        ("2.0.1", "2.0", True),
        ("1.0.0", "1.0.0", True),
        ("v1.2.3", "1.2.3", True),
        ("1.0.0-rc2", "1.0.0-rc1", True),
        ("1.0.0-1", "1.0.0-rc1", False),
        # more pre-release identifiers win, build metadata never decides
        ("1.0.0-alpha.1", "1.0.0-alpha", True),
        ("1.0.0-alpha", "1.0.0-alpha.1", False),
        ("1.0.0-rc.1", "1.0.0-rc.1+build1", True),
    ]

    def _table_harness(self, prefix):
        lines = []
        for a, b, want in self.TABLE:
            lines.append(f'if {prefix}ver_ge "{a}" "{b}"; then got=0; else got=1; fi')
            lines.append(f'[ "$got" = "{0 if want else 1}" ] || echo "FAIL {a} {b} want={want} got=$got"')
        return "\n".join(lines)

    def test_install_sh_ver_ge_table(self):
        proc, _ = self.run_lib(self._table_harness(""))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("FAIL", proc.stdout, proc.stdout)
        self.assertIn('a=$(norm_ver "$1")', INSTALL.read_text(encoding="utf-8"))

    def test_macshell_update_ver_ge_table(self):
        root, home, stub_dir, tmp = self.sandbox()
        harness = root / "verge.sh"
        harness.write_text(
            "set +e\n"
            + func_text(UPDATE, "norm") + "\n"
            + func_text(UPDATE, "is_ver") + "\n"
            + func_text(UPDATE, "ver_ge") + "\n"
            + self._table_harness("") + "\n",
            encoding="utf-8")
        proc = run(["bash", str(harness)], self.env(root, home, stub_dir, tmp))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("FAIL", proc.stdout, proc.stdout)
        self.assertNotIn("| sort -V |", UPDATE.read_text(encoding="utf-8"))

    def test_is_ver_accepts_a_pre_release_like_macshell_update(self):
        proc, _ = self.run_lib(
            'for v in 1.0.0 v1.0.0 1.0.0-rc1 1.0.0-rc.1+build1; do\n'
            '  if is_ver "$v"; then echo "ok=$v"; else echo "bad=$v"; fi\n'
            'done\n'
            'for v in "" local 1.0.0-; do\n'
            '  if is_ver "$v"; then echo "unexpected=$v"; fi\n'
            'done')
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for v in ("1.0.0", "v1.0.0", "1.0.0-rc1", "1.0.0-rc.1+build1"):
            self.assertIn(f"ok={v}", proc.stdout)
        self.assertNotIn("unexpected=", proc.stdout)

    def test_rc_to_final_is_offered_as_an_update(self):
        """The real updater must not answer "up to date" for 1.0.0-rc1 -> 1.0.0."""
        root, home, stub_dir, tmp = self.sandbox()
        stub(stub_dir, "curl", '#!/bin/sh\nfor url; do :; done\n'
                               'case "$url" in */MacShell/VERSION) printf "1.0.0\\n" ;; *) exit 22 ;; esac\n')
        bindir = root / "bin"
        bindir.mkdir()
        script = bindir / "macshell-update"
        shutil.copy(UPDATE, script)
        dest = root / "config" / "quickshell" / "MacShell"
        dest.mkdir(parents=True)
        (dest / "VERSION").write_text("1.0.0-rc1\n", encoding="utf-8")
        env = self.env(root, home, stub_dir, tmp,
                       extra={"XDG_CONFIG_HOME": str(root / "config"), "XDG_DATA_HOME": str(root / "data")})
        proc = run(["bash", str(script), "check", "--json"], env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn('"installed":"1.0.0-rc1"', proc.stdout)
        self.assertIn('"status":"available"', proc.stdout)
        self.assertNotIn('"status":"uptodate"', proc.stdout)


class ArchiveLinkEscapeTest(Sandbox):
    """BUG-133: the link check must run against the path that is really written."""

    REF = "a" * 40

    def _run_update(self, extra=None):
        root, home, stub_dir, tmp = self.sandbox()
        archive = root / "archive.tar.gz"
        buffer = io.BytesIO()
        payload = b"#!/bin/sh\nexit 0\n"
        with tarfile.open(fileobj=buffer, mode="w:gz") as tf:
            for name, data in ((f"MacShell-{self.REF}/install.sh", payload),
                               (f"MacShell-{self.REF}/VERSION", b"9.9.9\n")):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            for member in extra or []:
                tf.addfile(member)
        archive.write_bytes(buffer.getvalue())
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        bindir = root / "bin"
        bindir.mkdir()
        script = bindir / "macshell-update"
        shutil.copy(UPDATE, script)
        dest = root / "dest"
        dest.mkdir()
        # honours -o (the updater downloads into a file), so nothing binary ends up in the captured stdout
        stub(stub_dir, "curl", '''#!/bin/sh
out=""; url=""
while [ $# -gt 0 ]; do
    case "$1" in
        -o) out="$2"; shift 2 ;;
        --max-time|-H) shift 2 ;;
        -*) shift ;;
        *) url="$1"; shift ;;
    esac
done
case "$url" in
    */archive/*.tar.gz) if [ -n "$out" ]; then cp "$STUB_TARBALL" "$out"; else cat "$STUB_TARBALL"; fi ;;
    */MacShell/VERSION) printf "9.9.9\\n" ;;
    *) exit 22 ;;
esac
''')
        env = self.env(root, home, stub_dir, tmp,
                       extra={"STUB_TARBALL": str(archive), "MACSHELL_DEST": str(dest),
                              "MACSHELL_SHA256": digest})
        proc = run(["bash", str(script), "update", "--ref", self.REF, "--yes"], env)
        return proc, root, dest

    def test_link_that_escapes_after_the_top_level_is_stripped_is_rejected(self):
        link = tarfile.TarInfo(f"MacShell-{self.REF}/l")
        link.type = tarfile.SYMTYPE
        link.linkname = "../x"
        proc, root, dest = self._run_update([link])
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("link escapes", proc.stderr.lower())
        self.assertFalse((root / "x").exists())

    def test_link_inside_the_tree_is_still_accepted(self):
        link = tarfile.TarInfo(f"MacShell-{self.REF}/shared-link")
        link.type = tarfile.SYMTYPE
        link.linkname = "VERSION"
        proc, root, dest = self._run_update([link])
        self.assertNotIn("link escapes", proc.stderr.lower())


class SyncFilesWithoutRsyncTest(InstallLibTest):
    """BUG-044 / BUG-213: never empty the live config in place; stage and swap it in."""

    HARNESS = r'''
DEST="$SB/dest"; mkdir -p "$DEST"
printf 'old\n' > "$DEST/old.qml"
printf 'keep-me\n' > "$DEST/shell.qml"
SRC="$SB/src"; mkdir -p "$SRC"
printf 'new\n' > "$SRC/shell.qml"
printf 'added\n' > "$SRC/new.qml"
mkdir -p "$SB/shared" && printf 'shared-new\n' > "$SB/shared/mod.qml"
have() { case "$1" in rsync) return 1 ;; *) command -v "$1" >/dev/null 2>&1 ;; esac; }
sync_files "$SRC" "$DEST" "$NAME"; echo "sync_files=$?"
mkdir -p "$SB/other"
sync_shared "$SRC" "$SB/other"; echo "sync_shared=$?"
printf 'shell=%s\n' "$(cat "$DEST/shell.qml")"
printf 'new=%s\n' "$(cat "$DEST/new.qml" 2>/dev/null)"
printf 'old=%s\n' "$(cat "$DEST/old.qml" 2>/dev/null || echo gone)"
printf 'shared=%s\n' "$(cat "$SB/other/shared/mod.qml" 2>/dev/null)"
printf 'leftovers=%s\n' "$(find "$SB" -maxdepth 1 -name '*.macshell-old.*' -o -maxdepth 1 -name '*.new.*' | wc -l)"
'''

    def test_no_rsync_swap_replaces_the_tree_atomically(self):
        proc, _ = self.run_lib('SB="$PWD"\n' + self.HARNESS, extra_env={"PWD_OVERRIDE": "1"})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("sync_files=0", proc.stdout)
        self.assertIn("sync_shared=0", proc.stdout)
        self.assertIn("shell=new", proc.stdout)
        self.assertIn("new=added", proc.stdout)
        self.assertIn("old=gone", proc.stdout)
        self.assertIn("shared=shared-new", proc.stdout)
        self.assertIn("leftovers=0", proc.stdout)

    def test_a_trailing_slash_on_the_destination_works(self):
        """MACSHELL_DEST=".../MacShell/" must not stage inside the folder it is about to swap."""
        body = r'''
DEST="$SB/dest/"; mkdir -p "$DEST"
printf 'old\n' > "$DEST/shell.qml"
SRC="$SB/src"; mkdir -p "$SRC"; printf 'new\n' > "$SRC/shell.qml"
HAVE_RSYNC=1
have() { case "$1" in rsync) return 1 ;; *) command -v "$1" >/dev/null 2>&1 ;; esac; }
sync_files "$SRC" "$DEST" "$NAME"; echo "sync_files=$?"
printf 'shell=%s\n' "$(cat "$SB/dest/shell.qml")"
printf 'inside=%s\n' "$(find "$SB/dest" -maxdepth 1 -name '.macshell-old.*' -o -maxdepth 1 -name '*.macshell-old.*' | wc -l)"
'''
        proc, _ = self.run_lib('SB="$PWD"\n' + body)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("sync_files=0", proc.stdout)
        self.assertIn("shell=new", proc.stdout)
        self.assertIn("inside=0", proc.stdout)

    def test_the_live_shared_folder_survives_the_no_rsync_swap(self):
        """shared/ is synced separately: it must not vanish between sync_files and sync_shared (BUG-044)."""
        body = r'''
DEST="$SB/dest"; mkdir -p "$DEST/shared"
printf 'shared-live\n' > "$DEST/shared/mod.qml"
printf 'old\n' > "$DEST/shell.qml"
SRC="$SB/src"; mkdir -p "$SRC"; printf 'new\n' > "$SRC/shell.qml"
have() { case "$1" in rsync) return 1 ;; *) command -v "$1" >/dev/null 2>&1 ;; esac; }
sync_files "$SRC" "$DEST" "$NAME"
printf 'shared_after_sync=%s\n' "$(cat "$DEST/shared/mod.qml" 2>/dev/null || echo missing)"
'''
        proc, _ = self.run_lib('SB="$PWD"\n' + body)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("shared_after_sync=shared-live", proc.stdout)
        source = INSTALL.read_text(encoding="utf-8")
        body = source[source.index("sync_files() {"):source.index("sync_shared() {")]
        self.assertIn('$dest/shared', body)

    def test_no_in_place_delete_in_sync_files(self):
        source = INSTALL.read_text(encoding="utf-8")
        start = source.index("sync_files() {")
        body = source[start:source.index("sync_shared() {", start)]
        self.assertNotIn('find "$dest" -mindepth 1 -delete', body)
        self.assertIn("swap_tree", body)
        # the staged tree is swapped in with one rename, so a watcher never sees a missing folder
        self.assertIn("swap_tree", func_text(INSTALL, "swap_tree"))
        shared = source[source.index("sync_shared() {"):]
        shared = shared[:shared.index("\n}\n") + 3]
        self.assertNotIn('rm -rf "$dest/shared"', shared)
        self.assertIn("--delay-updates", shared)


class StartAndVerifyTest(InstallLibTest):
    """BUG-108: a reload that failed in the log must never count as a successful update."""

    SPAWNS_DAEMONS = True

    def _harness(self, start_body, prelude=""):
        root, home, stub_dir, tmp = self.sandbox()
        state = home / ".local/state/macshell"
        state.mkdir(parents=True)
        log = state / "MacShell.log"
        log.write_text("old generation\n", encoding="utf-8")
        bindir = root / "bin"
        bindir.mkdir()
        (bindir / "macshell-start").write_text(start_body, encoding="utf-8")
        (bindir / "macshell-start").chmod(0o755)
        # no `exec sleep`: shell_running looks for "qs -c MacShell" in the command line, and with exec only a real
        # MacShell on the host would match
        stub(stub_dir, "qs", f"#!/bin/sh\nprintf '%s\\n' \"$$\" >> {sh_quote(root / 'qs.pids')}\n"
                             "sleep 30 &\ntrap 'kill $!; exit' TERM\nwait\n")
        harness = root / "harness.sh"
        harness.write_text(
            "export MACSHELL_INSTALL_LIB_ONLY=1\n"
            "set --\n"
            f"source {sh_quote(INSTALL)}\n"
            "set +e\n"
            f'LINK_DIR={sh_quote(bindir)}\n'
            "NO_VERIFY=0\n"
            + prelude +
            "if start_and_verify; then echo RESULT=0; else echo RESULT=1; fi\n",
            encoding="utf-8")
        env = self.env(root, home, stub_dir, tmp,
                       extra={"STUB_START_LOG": str(log), "STUB_QS": str(stub_dir / "qs"),
                              "STUB_ROOT": str(root)})
        began = time.monotonic()
        proc = run(["bash", str(harness)], env)
        return proc, time.monotonic() - began

    def test_failed_reload_is_not_verified(self):
        proc, elapsed = self._harness(
            "#!/bin/sh\n"
            'printf \'ReferenceError: canOnlyBeUsedInMain is not defined\\n\' >> "$STUB_START_LOG"\n'
            "exit 0\n")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("RESULT=1", proc.stdout, proc.stdout)
        self.assertIn("did not load the new files", (proc.stdout + proc.stderr).replace("\u00a0", " "))
        self.assertLess(elapsed, 45, "a load error must be reported at once, not after the full wait")
        if STRICT_TIMING:
            self.assertLess(elapsed, 25)

    def test_a_reload_error_before_macshell_start_is_caught(self):
        """The live shell reloads and logs its error BEFORE macshell-start runs: the offset must be taken earlier."""
        proc, elapsed = self._harness(
            "#!/bin/sh\nexit 0\n",
            prelude=("verify_log_mark\n"
                     + r'''printf 'Failed to load configuration: no such file qrc:/shell.qml\n' >> "$STUB_START_LOG"'''
                     + "\n"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("RESULT=1", proc.stdout, proc.stdout)
        self.assertLess(elapsed, 45, "the error was already in the log: it must not need the full wait")
        if STRICT_TIMING:
            self.assertLess(elapsed, 25)

    def test_a_rotated_log_is_read_from_the_start(self):
        """macshell-start moves the log aside at 1 MiB: the old offset is then larger than the new file."""
        proc, _ = self._harness(
            "#!/bin/sh\nexit 0\n",
            prelude=("head -c 5000 /dev/zero | tr '\\0' 'x' >> \"$STUB_START_LOG\"\n"
                     "verify_log_mark\n"
                     "# rotation: the file is replaced by a small new one\n"
                     ": > \"$STUB_START_LOG\"\n"
                     + r'''printf 'ReferenceError: rotated is not defined\n' >> "$STUB_START_LOG"'''
                     + "\n"))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("RESULT=1", proc.stdout, proc.stdout)

    def test_an_old_error_before_the_mark_is_ignored(self):
        proc, _ = self._harness(
            "#!/bin/sh\n"
            '"$STUB_QS" -c MacShell >/dev/null 2>&1 &\n'
            "exit 0\n",
            prelude="verify_log_mark\n")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("RESULT=0", proc.stdout, proc.stdout)

    def test_a_running_shell_without_errors_is_verified(self):
        proc, _ = self._harness(
            "#!/bin/sh\n"
            '"$STUB_QS" -c MacShell >/dev/null 2>&1 &\n'
            "exit 0\n")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("RESULT=0", proc.stdout, proc.stdout)


class UninstallSleepHookTest(InstallLibTest):
    """BUG-211: uninstall must take MacLock out of hypridle.conf again."""

    def test_hook_and_inhibit_are_removed_and_the_rest_is_kept(self):
        body = r'''
HYPR_DIR="$SB/hypr"; mkdir -p "$HYPR_DIR"
cat > "$HYPR_DIR/hypridle.conf" <<'CONF'
general {
    lock_cmd = pidof hyprlock || hyprlock
    before_sleep_cmd = sh "/home/leon/.config/quickshell/MacLock/lock-via-ipc.sh"
    inhibit_sleep = 3
    listener {
        timeout = 300
        on-timeout = hyprlock
    }
}
CONF
remove_sleep_lock_hook
printf 'rc=%s\n' "$?"
cat "$HYPR_DIR/hypridle.conf"
'''
        proc, _ = self.run_lib('SB="$PWD"\n' + body)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("rc=0", proc.stdout)
        conf = proc.stdout.split("rc=0", 1)[1]
        self.assertNotIn("MacLock/lock-via-ipc", conf)
        self.assertNotIn("inhibit_sleep", conf)
        self.assertIn("lock_cmd", conf)
        self.assertIn("on-timeout = hyprlock", conf)

    def test_a_shared_hook_keeps_its_other_command(self):
        """enable-sleep-lock.sh appends with '; ': the user's own hook must survive verbatim."""
        body = r'''
HYPR_DIR="$SB/hypr"; mkdir -p "$HYPR_DIR"
cat > "$HYPR_DIR/hypridle.conf" <<'CONF'
general {
    before_sleep_cmd = loginctl lock-session; sh "/home/leon/.config/quickshell/MacLock/lock-via-ipc.sh"
    inhibit_sleep = 3
}
CONF
remove_sleep_lock_hook
cat "$HYPR_DIR/hypridle.conf"
'''
        proc, _ = self.run_lib('SB="$PWD"\n' + body)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("before_sleep_cmd = loginctl lock-session", proc.stdout)
        self.assertNotIn("MacLock/lock-via-ipc", proc.stdout)
        self.assertNotIn("inhibit_sleep", proc.stdout)

    def test_a_quoted_semicolon_is_not_treated_as_a_separator(self):
        body = r'''
HYPR_DIR="$SB/hypr"; mkdir -p "$HYPR_DIR"
cat > "$HYPR_DIR/hypridle.conf" <<'CONF'
general {
    before_sleep_cmd = sh -c "loginctl lock-session; true"; sh "/home/leon/.config/quickshell/MacLock/lock-via-ipc.sh"
}
CONF
remove_sleep_lock_hook
cat "$HYPR_DIR/hypridle.conf"
'''
        proc, _ = self.run_lib('SB="$PWD"\n' + body)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn('before_sleep_cmd = sh -c "loginctl lock-session; true"', proc.stdout)
        self.assertNotIn("MacLock/lock-via-ipc", proc.stdout)

    def test_the_real_hook_format_from_enable_sleep_lock(self):
        """The separator and the '=' must match what MacLock/enable-sleep-lock.sh writes."""
        source = (ROOT / "MacLock" / "enable-sleep-lock.sh").read_text(encoding="utf-8")
        self.assertIn('combined = f"{existing}; {lock_cmd}"', source)
        body = r'''
HYPR_DIR="$SB/hypr"; mkdir -p "$HYPR_DIR"
printf 'general {\n    before_sleep_cmd = loginctl lock-session; sh "%s"\n}\n' "$LOCK" > "$HYPR_DIR/hypridle.conf"
remove_sleep_lock_hook
cat "$HYPR_DIR/hypridle.conf"
'''
        proc, root = self.run_lib('SB="$PWD"; LOCK="$SB/.config/quickshell/MacLock/lock-via-ipc.sh"\n' + body)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("MacLock/lock-via-ipc", proc.stdout)
        self.assertIn("before_sleep_cmd = loginctl lock-session", proc.stdout)

    def test_uninstall_calls_the_hook_removal(self):
        source = INSTALL.read_text(encoding="utf-8")
        body = source[source.index("do_uninstall() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("remove_sleep_lock_hook", body)


class RollbackRestoresEverythingTest(InstallLibTest):
    """BUG-212: a rolled back update must not leave the helper tree and the bin tools on the new version."""

    def test_helper_tree_and_bin_tools_are_restored(self):
        body = r'''
DEST="$SB/dest"; HYPR_MAC_DIR="$SB/hypr"; BIN_DIR="$SB/bin"
LOCK_DEST=""; GREETER_DEST=""; LOCK_ROOT=""; GREETER_ROOT=""
BACKUP_DIR="$SB/backups"; BACKUP_TS="run1"
mkdir -p "$DEST" "$HYPR_MAC_DIR/scripts" "$BIN_DIR"
for f in "$DEST/VERSION" "$HYPR_MAC_DIR/scripts/macshell-setwall.sh" "$BIN_DIR/macshell-start"; do printf 'new\n' > "$f"; done
mkdir -p "$BACKUP_DIR/$BACKUP_TS/$NAME" "$BACKUP_DIR/$BACKUP_TS/hypr-macshell/scripts" "$BACKUP_DIR/$BACKUP_TS/bin"
for f in "$BACKUP_DIR/$BACKUP_TS/$NAME/VERSION" "$BACKUP_DIR/$BACKUP_TS/hypr-macshell/scripts/macshell-setwall.sh" "$BACKUP_DIR/$BACKUP_TS/bin/macshell-start"; do printf 'old\n' > "$f"; done
update_rollback
printf 'shell=%s\n' "$(cat "$DEST/VERSION")"
printf 'hypr=%s\n' "$(cat "$HYPR_MAC_DIR/scripts/macshell-setwall.sh")"
printf 'start=%s\n' "$(cat "$BIN_DIR/macshell-start")"
'''
        proc, _ = self.run_lib('SB="$PWD"\n' + body)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("shell=old", proc.stdout)
        self.assertIn("hypr=old", proc.stdout)
        self.assertIn("start=old", proc.stdout)


class GreeterApplyRemoveTest(Sandbox):
    """BUG-106: `remove` must leave greetd enabled and the previous session manager in place."""

    def _sandboxed_apply(self):
        root, home, stub_dir, tmp = self.sandbox()
        paths = {
            "SYS": root / "usr-local-share-macshell-greeter",
            "BIN": root / "usr-local-bin" / "macshell-greeter",
            "APPLY": root / "usr-local-bin" / "macshell-greeter-apply",
            "VAR": root / "var-lib-macshell-greeter",
            "CFG": root / "etc-greetd" / "config.toml",
        }
        (paths["BIN"].parent).mkdir(parents=True)
        text = GREETER_APPLY.read_text(encoding="utf-8")
        for name, value in paths.items():
            originals = {
                "SYS": "SYS=/usr/local/share/macshell-greeter",
                "BIN": "BIN=/usr/local/bin/macshell-greeter",
                "APPLY": "APPLY=/usr/local/bin/macshell-greeter-apply",
                "VAR": "VAR=/var/lib/macshell-greeter",
                "CFG": "CFG=/etc/greetd/config.toml",
            }
            self.assertIn(originals[name], text)
            text = text.replace(originals[name], f"{name}={value}")
        # the display-manager symlink is read directly: point it into the sandbox too
        dm_dir = root / "systemd"
        dm_dir.mkdir()
        for unit in ("sddm.service", "greetd.service"):
            (dm_dir / unit).write_text("[Unit]\n", encoding="utf-8")
        dm = dm_dir / "display-manager.service"
        dm.symlink_to(dm_dir / "sddm.service")
        self.assertIn("/etc/systemd/system/display-manager.service", text)
        text = text.replace("/etc/systemd/system/display-manager.service", str(dm))
        script = root / "macshell-greeter-apply"
        script.write_text(text, encoding="utf-8")
        calls = root / "systemctl.log"
        stub(stub_dir, "id", '#!/bin/sh\nif [ "$1" = "-u" ]; then echo 0; else exec /usr/bin/id "$@"; fi\n')
        stub(stub_dir, "systemctl", f'#!/bin/sh\nprintf "%s\\n" "$*" >> {sh_quote(calls)}\n'
                                    'case "$1" in get-default) echo graphical.target ;; esac\nexit 0\n')
        stub(stub_dir, "greetd", "#!/bin/sh\nexit 0\n")
        stub(stub_dir, "pacman", "#!/bin/sh\nexit 0\n")
        stub(stub_dir, "useradd", "#!/bin/sh\nexit 0\n")
        stub(stub_dir, "chown", "#!/bin/sh\nexit 0\n")
        stub(stub_dir, "qs", "#!/bin/sh\nexit 0\n")
        stub(stub_dir, "Hyprland", "#!/bin/sh\nexit 0\n")
        stub(stub_dir, "install", '#!/bin/sh\nlast=""; prev=""\n'
                                  'for a in "$@"; do prev="$last"; last="$a"; done\n'
                                  'for a in "$@"; do [ "$a" = "-d" ] && { mkdir -p "$last"; exit 0; }; done\n'
                                  'if [ -n "$prev" ]; then mkdir -p "$(dirname "$last")"; cp -f "$prev" "$last"; fi\nexit 0\n')
        env = self.env(root, home, stub_dir, tmp)
        return script, paths, calls, env, dm

    def _stage(self, root):
        stage = root / "stage"
        (stage / "sys").mkdir(parents=True)
        (stage / "sys" / "shell.qml").write_text("// greeter\n", encoding="utf-8")
        (stage / "sys" / "run-greeter.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (stage / "macshell-greeter").write_text("#!/bin/sh\n", encoding="utf-8")
        return stage

    def test_a_reinstall_keeps_the_saved_previous_display_manager(self):
        """The second `install` (an update) sees greetd as display-manager: that must not overwrite sddm.service."""
        script, paths, calls, env, dm = self._sandboxed_apply()
        stage = self._stage(script.parent)
        first = run(["sh", str(script), "install", str(stage), "leon"], env)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertEqual((paths["VAR"] / "previous-dm").read_text(encoding="utf-8").strip(), "sddm.service")
        # from now on greetd is the display manager (that is what a re-install sees)
        dm.unlink()
        dm.symlink_to(dm.parent / "greetd.service")
        second = run(["sh", str(script), "install", str(stage), "leon"], env)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual((paths["VAR"] / "previous-dm").read_text(encoding="utf-8").strip(), "sddm.service",
                         "the real previous display manager was overwritten with greetd")
        # and removing the login screen restores sddm again
        third = run(["sh", str(script), "remove"], env)
        self.assertEqual(third.returncode, 0, third.stdout + third.stderr)
        log = calls.read_text(encoding="utf-8")
        self.assertIn("enable --force sddm.service", log)
        self.assertNotIn("disable greetd.service", log)

    def test_remove_keeps_greetd_enabled_for_a_greetd_before(self):
        script, paths, calls, env, _dm = self._sandboxed_apply()
        paths["VAR"].mkdir(parents=True)
        (paths["VAR"] / "previous-dm").write_text("greetd.service\n", encoding="utf-8")
        paths["CFG"].parent.mkdir(parents=True)
        paths["CFG"].write_text('# written by macshell-install --login-screen\n[default_session]\n'
                                'command = "/usr/local/bin/macshell-greeter"\nuser = "greeter"\n', encoding="utf-8")
        (paths["CFG"].parent / "config.toml.macshell-backup").write_text(
            '[terminal]\nvt = 1\n\n[default_session]\ncommand = "tuigreet --cmd Hyprland"\n', encoding="utf-8")
        paths["SYS"].mkdir()
        (paths["SYS"] / "shell.qml").write_text("// greeter\n", encoding="utf-8")

        proc = run(["sh", str(script), "remove"], env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        log = calls.read_text(encoding="utf-8")
        self.assertIn("enable --force greetd.service", log)
        self.assertNotIn("disable greetd.service", log,
                         "disabling greetd left the machine without a graphical login")
        self.assertIn("tuigreet", paths["CFG"].read_text(encoding="utf-8"))
        self.assertFalse(paths["SYS"].exists())

    def test_remove_written_config_falls_back_to_the_text_login_and_keeps_greetd(self):
        script, paths, calls, env, _dm = self._sandboxed_apply()
        paths["VAR"].mkdir(parents=True)
        paths["CFG"].parent.mkdir(parents=True)
        paths["CFG"].write_text('[default_session]\ncommand = "/usr/local/bin/macshell-greeter"\n'
                                'user = "greeter"\n', encoding="utf-8")
        proc = run(["sh", str(script), "remove"], env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        log = calls.read_text(encoding="utf-8")
        self.assertIn("enable --force greetd.service", log)
        self.assertNotIn("disable greetd.service", log)
        self.assertIn("agreety", paths["CFG"].read_text(encoding="utf-8"))

    def test_config_is_written_atomically(self):
        source = GREETER_APPLY.read_text(encoding="utf-8")
        self.assertIn('"$CFG.macshell-new"', source)
        self.assertNotIn('cat > "$CFG" <<TOML', source)


class StopShellTest(Sandbox):
    """BUG-107: the stop command must not kill the shell that runs it."""

    def test_plain_pattern_kills_its_own_shell(self):
        root, home, stub_dir, tmp = self.sandbox()
        proc = run(["sh", "-c", "sleep 0.1; pkill -f 'zzq546marker'; echo survived"],
                   self.env(root, home, stub_dir, tmp))
        self.assertIn(proc.returncode, (-15, 143),
                      "the old pattern kills its own sh (rc 143) before qs kill runs")
        self.assertNotIn("survived", proc.stdout)

    def test_bracket_pattern_survives(self):
        root, home, stub_dir, tmp = self.sandbox()
        proc = run(["sh", "-c", "sleep 0.1; pkill -f '[z]zq546marker'; echo survived"],
                   self.env(root, home, stub_dir, tmp))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("survived", proc.stdout)

    def test_installer_uses_the_bracket_form_and_kills_the_shell_first(self):
        source = INSTALLER_QML.read_text(encoding="utf-8")
        self.assertIn("pkill -f '[m]acshell-start'", source)
        self.assertNotIn("shellSettle + \"pkill -f 'macshell-start'", source)
        stop = source[source.index("function stopShell()"):]
        stop = stop[:stop.index("function restartShell()")]
        self.assertLess(stop.index("qs kill -c MacShell"), stop.index("pkill -f '[m]acshell-start'"))


class GreeterStateWriteTest(Sandbox):
    """BUG-042: last-user / last-session are written with mkdir and a rename, never half-written."""

    SNIPPET = ('d="$1/state"; mkdir -p "$d" 2>/dev/null || exit 0; [ -w "$d" ] || exit 0; '
               'printf %s "$2" > "$d/.last-user.$$" && mv -f "$d/.last-user.$$" "$d/last-user" || :; '
               'printf %s "$3" > "$d/.last-session.$$" && mv -f "$d/.last-session.$$" "$d/last-session" || exit 0')

    def test_the_qml_command_creates_the_folder_and_renames_the_files(self):
        qml = GREETER_QML.read_text(encoding="utf-8").replace('\\"', '"')
        for part in ('mkdir -p "$d"', '.last-user.$$', 'mv -f "$d/.last-user.$$" "$d/last-user"',
                     'mv -f "$d/.last-session.$$" "$d/last-session"'):
            self.assertIn(part, qml)
        self.assertNotIn('printf %s "$2" > "$d/last-user";', qml)

    def test_the_command_works_on_a_missing_state_folder(self):
        root, home, stub_dir, tmp = self.sandbox()
        state_root = root / "greeter-root"
        state_root.mkdir()
        proc = run(["sh", "-c", self.SNIPPET, "sh", str(state_root), "alice", "Hyprland"],
                   self.env(root, home, stub_dir, tmp))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((state_root / "state" / "last-user").read_text(encoding="utf-8"), "alice")
        self.assertEqual((state_root / "state" / "last-session").read_text(encoding="utf-8"), "Hyprland")
        leftovers = [p.name for p in (state_root / "state").iterdir() if p.name.startswith(".last-")]
        self.assertEqual(leftovers, [])


class OpenTerminalTest(Sandbox):
    """BUG-043: the command reaches the terminal without a nested `bash -c` string."""

    def test_the_command_is_handed_over_as_a_file(self):
        source = INSTALLER_QML.read_text(encoding="utf-8")
        body = source[source.index("function openTerminal("):]
        body = body[:body.index("function openPath(")]
        self.assertIn("mktemp", body)
        self.assertIn('chmod 700', body)
        self.assertIn('-e sh \\"$f\\"', body)
        self.assertNotIn('bash -c \\"$c\\"', body)

    def test_nothing_is_interpolated_into_the_wrapper(self):
        source = INSTALLER_QML.read_text(encoding="utf-8")
        body = source[source.index("function openTerminal("):]
        body = body[:body.index("function openPath(")].replace('\\"', '"')
        # the wrapper only ever passes "$1" on; the command itself (which goes into the temp file) is never
        # concatenated into the wrapper string
        wrapper = body[body.index("Quickshell.execDetached(["):body.index('"sh", body]')]
        self.assertIn('"$1"', wrapper)
        self.assertNotIn('cmd', wrapper)

    def test_the_temp_script_deletes_itself(self):
        source = INSTALLER_QML.read_text(encoding="utf-8").replace('\\"', '"')
        self.assertIn("trap 'rm -f \"$0\"' EXIT", source)


class LoginAfterFailureTest(Sandbox):
    """BUG-210: a failed install must not set up the login screen afterwards, and MacLock is found where it is."""

    def test_login_after_is_reset_on_failure(self):
        source = INSTALLER_QML.read_text(encoding="utf-8")
        self.assertIn("if (code !== 0) root.loginAfter = false;", source)

    def test_lock_now_uses_the_resolved_lock_folder(self):
        source = INSTALLER_QML.read_text(encoding="utf-8")
        self.assertIn('readonly property string lockDir: Quickshell.env("MACLOCK_DEST")', source)
        self.assertIn("root.q(root.lockDir + \"/lock-via-ipc.sh\")", source)
        self.assertNotIn('root.home + "/.config/quickshell/MacLock/lock-via-ipc.sh"', source)


class LoginStatusPollingTest(Sandbox):
    """PERF-120: the login pane polled `install.sh --login-status` every 4 s; the status text must not change."""

    def test_poll_interval_is_at_least_thirty_seconds(self):
        source = INSTALLER_QML.read_text(encoding="utf-8")
        window = source[source.index("id: loginWaitStop") - 200:]
        window = window[:1200]
        self.assertIn("root.runLoginStatus()", window)
        self.assertNotIn("interval: 4000", window)
        self.assertIn("interval: 30000", window)

    def test_login_status_still_prints_one_json_line(self):
        root, home, stub_dir, tmp = self.sandbox()
        stub(stub_dir, "systemctl", "#!/bin/sh\nexit 0\n")
        env = self.env(root, home, stub_dir, tmp)
        proc = run(["bash", str(INSTALL), "--login-status"], env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        line = [l for l in proc.stdout.splitlines() if l.startswith("{")]
        self.assertEqual(len(line), 1, proc.stdout)
        for key in ('"installed":', '"enabled":', '"synced":', '"previous":'):
            self.assertIn(key, line[0])


class GreeterSyncTest(Sandbox):
    """BUG-209: the synced clock look must carry lockClockScope."""

    def test_clock_scope_is_synced(self):
        root, home, stub_dir, tmp = self.sandbox()
        stub(stub_dir, "hyprctl", '#!/bin/sh\n[ "$1" = getoption ] && printf \'{"str":"de"}\\n\' && exit 0\nexit 0\n')
        stub(stub_dir, "awww", "#!/bin/sh\nexit 1\n")
        config = home / ".config"
        (config / "macbar").mkdir(parents=True)
        (config / "macbar" / "settings.json").write_text(
            '{"lockClockScope":"never","lockClockFont":"Inter","lockClockDate":"long","use24h":true}\n',
            encoding="utf-8")
        greeter_root = root / "greeter-root"
        (greeter_root / "users").mkdir(parents=True)
        env = self.env(root, home, stub_dir, tmp, extra={"MACSHELL_GREETER_ROOT": str(greeter_root)})
        proc = run(["sh", str(GREETER_SYNC)], env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        user = os.environ.get("USER") or subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        profile = greeter_root / "users" / user / "profile.json"
        self.assertTrue(profile.is_file(), proc.stdout + proc.stderr)
        text = profile.read_text(encoding="utf-8")
        self.assertIn('"s": "never"', text)


class SoundsTest(Sandbox):
    """BUG-214: macshell-make-sounds.py honours its argument and never rewrites existing sounds."""

    def test_writes_to_the_given_folder_only(self):
        root, home, stub_dir, tmp = self.sandbox()
        out = root / "sounds"
        proc = run(["python3", str(SOUNDS), str(out)], self.env(root, home, stub_dir, tmp))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        wavs = sorted(p.name for p in out.glob("*.wav"))
        self.assertTrue(wavs, "no UI sounds were written")
        self.assertFalse((home / ".local/share/sounds/macshell").exists(),
                         "the hardcoded folder was written instead of the argument")

    def test_existing_sounds_are_not_replaced_unless_forced(self):
        root, home, stub_dir, tmp = self.sandbox()
        out = root / "sounds"
        env = self.env(root, home, stub_dir, tmp)
        self.assertEqual(run(["python3", str(SOUNDS), str(out)], env).returncode, 0)
        custom = out / "pop.wav"
        custom.write_bytes(b"custom")
        self.assertEqual(run(["python3", str(SOUNDS), str(out)], env).returncode, 0)
        self.assertEqual(custom.read_bytes(), b"custom", "a custom sound was overwritten")
        self.assertEqual(run(["python3", str(SOUNDS), str(out), "--force"], env).returncode, 0)
        self.assertNotEqual(custom.read_bytes(), b"custom", "--force must rebuild the sounds")

    def test_out_is_not_hardcoded(self):
        source = SOUNDS.read_text(encoding="utf-8")
        self.assertIn("sys.argv", source)
        self.assertIn("XDG_DATA_HOME", source)
        self.assertEqual(source.count('OUT = os.path.expanduser("~/.local/share/sounds/macshell")'), 0)


class WallpauseIpcTest(Sandbox):
    """BUG-215: pause/resume must not depend on a netcat that supports `-U -N`."""

    def test_pause_reaches_mpv_with_socat_and_nc_missing(self):
        root, home, stub_dir, tmp = self.sandbox()
        runtime = root / "runtime"
        runtime.mkdir(exist_ok=True)
        sock_path = runtime / "macshell-mpv-eDP-1.sock"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(sock_path))
        server.listen(1)
        self.addCleanup(server.close)
        received = []
        done = threading.Event()

        def serve():
            try:
                conn, _ = server.accept()
                with conn:
                    data = b""
                    while True:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                received.append(data)
            finally:
                done.set()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        # a PATH with the tools the script needs, but without socat and without any netcat
        tools = root / "tools"
        tools.mkdir()
        for name in ("sh", "cat", "mkdir", "timeout", "pkill", "printf", "sleep", "python3"):
            real = shutil.which(name)
            if real:
                (tools / name).symlink_to(real)
        env = self.env(root, home, stub_dir, tmp, path=str(tools))
        proc = run(["sh", str(WALLPAUSE), "eDP-1", "pause"], env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(done.wait(5), "the IPC command never reached the socket")
        self.assertIn(b'"pause",true', received[0])
        self.assertEqual((runtime / "macshell-mpv-eDP-1.paused").read_text(encoding="utf-8").strip(), "true")

    def test_the_supervisor_pauses_through_the_same_helper(self):
        source = WALLSUP.read_text(encoding="utf-8")
        self.assertIn("ipc_send()", source)
        self.assertIn('ipc_send "$run/macshell-mpv-$out.sock"', source)
        # netcat is only the last resort: socat and python3 are tried first
        self.assertLess(source.index("if command -v socat"), source.index("timeout 1 nc -U -N"))


class SetwallKillScopeTest(Sandbox):
    """BUG-216: stopping our players must not kill the user's own mpvpaper instances."""

    SPAWNS_DAEMONS = True

    def test_only_the_supervisor_group_is_stopped(self):
        root, home, stub_dir, tmp = self.sandbox()
        binary = root / "mpvpaper"
        shutil.copy("/bin/sleep", binary)
        binary.chmod(0o755)
        own = subprocess.Popen(["setsid", str(binary), "30"])
        self.addCleanup(self._terminate, own)
        user = subprocess.Popen([str(binary), "30"])
        self.addCleanup(self._terminate, user)
        # Wait until setsid has exec'd our own mpvpaper (its pgid becomes its pid).
        wait_until(lambda: own.poll() is None and os.getpgid(own.pid) == own.pid, timeout=2.0)
        cache = root / "cache"
        cache.mkdir()
        supfile = cache / "wallsup.pid"
        supfile.write_text(f"{own.pid}\n", encoding="utf-8")
        harness = root / "harness.sh"
        harness.write_text(
            "set +e\n"
            f"supfile={sh_quote(supfile)}\n"
            + func_text(SETWALL, "stop_video") + "\n"
            "stop_video\n", encoding="utf-8")
        proc = run(["sh", str(harness)], self.env(root, home, stub_dir, tmp))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        wait_until(lambda: own.poll() is not None, timeout=3.0)
        self.assertIsNotNone(own.poll(), "our own mpvpaper was left running")
        self.assertIsNone(user.poll(), "a mpvpaper the user started was killed")
        # the old blanket kill is gone (it only survives in the comment that explains why)
        source = SETWALL.read_text(encoding="utf-8")
        self.assertNotIn("\npkill -x mpvpaper", source)
        self.assertNotIn("pkill -x mpvpaper 2>/dev/null\n", source)

    @staticmethod
    def _terminate(proc):
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


class WallSupervisorEventTest(Sandbox):
    """PERF-121: follow Hyprland's socket2 instead of forking `hyprctl | jq` every 2 s."""

    SPAWNS_DAEMONS = True

    def _setup(self, restricted=False, sockets=1):
        root, home, stub_dir, tmp = self.sandbox()
        path = None
        if restricted:
            path = self._tool_path(root, stub_dir)
        runtime = root / "runtime"
        instance = runtime / "hypr" / "wave13"
        instance.mkdir(parents=True)
        socket_path = instance / ".socket2.sock"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(socket_path))
        server.listen(sockets)
        server.settimeout(10)
        self.addCleanup(server.close)
        counter = root / "hyprctl.count"
        stub(stub_dir, "hyprctl", f'#!/bin/sh\nprintf "x\\n" >> {sh_quote(counter)}\n'
                                  'printf \'[{"name":"eDP-1"}]\\n\'\n')
        stub(stub_dir, "mpvpaper", "#!/bin/sh\nwhile :; do sleep 0.2; done\n")
        cache = root / "cache"
        cache.mkdir()
        state = root / "state-file"
        state.write_text("src.mp4\n", encoding="utf-8")
        run_dir = root / "run-dir"
        run_dir.mkdir()
        env = self.env(root, home, stub_dir, tmp,
                       extra={"HYPRLAND_INSTANCE_SIGNATURE": "wave13", "XDG_RUNTIME_DIR": str(runtime)},
                       path=path)
        self.paths = {"root": root, "counter": counter, "state": state, "run": run_dir,
                      "log": cache / "wallsup.log", "supfile": cache / "wallsup.pid", "socket": socket_path}
        return env, server

    def _start(self, env):
        proc = subprocess.Popen(
            ["sh", str(WALLSUP), "src.mp4", "play.mp4", str(self.paths["state"]), "no-audio",
             str(self.paths["supfile"]), str(self.paths["run"]), str(self.paths["log"]), "eDP-1"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        self.addCleanup(self._stop, proc)
        return proc

    def _count(self):
        counter = self.paths["counter"]
        return len(counter.read_text(encoding="utf-8").split()) if counter.exists() else 0

    def _wait(self, wanted, timeout=10.0):
        wait_until(lambda: self._count() >= wanted, timeout=timeout, interval=0.02)
        return self._count()

    def _tool_path(self, root, stub_dir):
        """A PATH with the script's tools and the stubs, but without socat or python3."""
        tools = root / "tools"
        tools.mkdir()
        for name in ("sh", "cat", "rm", "sleep", "date", "tr", "mkfifo", "pgrep", "pkill", "jq",
                     "timeout", "id", "wc", "grep", "sed", "awk", "printf", "dirname", "basename",
                     "head", "cut", "chmod", "mv", "cp", "ls", "touch", "uname", "stat"):
            real = shutil.which(name)
            if real:
                (tools / name).symlink_to(real)
        path = f"{stub_dir}:{tools}"
        self.assertIsNone(shutil.which("socat", path=path))
        self.assertIsNone(shutil.which("python3", path=path))
        return path

    def test_idle_costs_no_forks_and_hotplug_is_handled(self):
        env, server = self._setup()
        self._start(env)
        conn, _ = server.accept()
        self.addCleanup(conn.close)
        self.assertEqual(self._wait(1), 1, "the first monitor list was not read")
        time.sleep(1.0)
        self.assertEqual(self._count(), 1, "the supervisor still polls `hyprctl -j monitors` while nothing happens")

        began = time.monotonic()
        conn.sendall(b"monitoradded>>HDMI-A-1\n")
        self.assertEqual(self._wait(2, 3 if STRICT_TIMING else 10), 2, "a hotplug event did not trigger a new monitor list")
        elapsed = time.monotonic() - began
        self.assertLess(elapsed, 5.0, "hotplug was not handled promptly")
        if STRICT_TIMING:
            self.assertLess(elapsed, 1.0, "hotplug was not handled within a second")

    def test_the_players_do_not_inherit_the_event_fifo(self):
        """FD 3 must be closed for mpvpaper, or every player keeps the event fifo open."""
        env, server = self._setup()
        self._start(env)
        conn, _ = server.accept()
        self.addCleanup(conn.close)
        self.assertEqual(self._wait(1), 1)
        conn.sendall(b"monitoradded>>HDMI-A-1\n")
        self.assertEqual(self._wait(2, 3), 2)
        fifo = self.paths["run"] / "macshell-wall-events.fifo"
        deadline = time.monotonic() + (5 if STRICT_TIMING else 20)
        leaked = []
        while time.monotonic() < deadline:
            leaked = []
            for pid_dir in Path("/proc").iterdir():
                if not pid_dir.name.isdigit():
                    continue
                try:
                    cmdline = (pid_dir / "cmdline").read_bytes().replace(b"\x00", b" ")
                except OSError:
                    continue
                if b"mpvpaper" not in cmdline or str(self.paths["root"]).encode() not in cmdline:
                    continue
                try:
                    targets = [os.readlink(fd) for fd in (pid_dir / "fd").iterdir()]
                except OSError:
                    continue
                if str(fifo) in targets:
                    leaked.append(pid_dir.name)
            if not leaked:
                break
            time.sleep(0.02)
        self.assertEqual(leaked, [], "mpvpaper inherited the event fifo")

    def test_without_socat_and_python3_it_falls_back_to_polling(self):
        env, _server = self._setup(restricted=True)
        self._start(env)
        self.assertEqual(self._wait(1), 1, "the first monitor list was not read")
        # the polling fallback runs every 5 s: it must still notice (no endless block on the fifo)
        self.assertGreaterEqual(self._wait(2, 12), 2, "the supervisor hung instead of polling")

    def test_leaving_the_loop_stops_the_socket_reader(self):
        env, server = self._setup()
        proc = self._start(env)
        conn, _ = server.accept()
        self.addCleanup(conn.close)
        self.assertEqual(self._wait(1), 1)
        self.paths["state"].write_text("another-video.mp4\n", encoding="utf-8")
        conn.sendall(b"monitorremoved>>eDP-1\n")     # an event wakes the blocked read, then the loop sees the change
        wait_until(lambda: proc.poll() is not None, timeout=10.0, interval=0.02)
        self.assertIsNotNone(proc.poll(), "the supervisor did not stop after the wallpaper changed")
        sock = str(self.paths["socket"]).encode()
        deadline = time.monotonic() + (5 if STRICT_TIMING else 20)
        leftovers = []
        while time.monotonic() < deadline:
            leftovers = []
            for pid_dir in Path("/proc").iterdir():
                if not pid_dir.name.isdigit():
                    continue
                try:
                    cmdline = (pid_dir / "cmdline").read_bytes()
                except OSError:
                    continue
                if sock in cmdline:
                    leftovers.append(pid_dir.name)
            if not leftovers:
                break
            time.sleep(0.02)
        self.assertEqual(leftovers, [], "socat/python3 kept running (and holding the socket) after the exit")

    @staticmethod
    def _stop(proc):
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), 15)
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


class EmojiFontRuleTest(Sandbox):
    """BUG-225: only the emoji family is bound to Apple's emoji font."""

    def test_text_families_are_not_strong_bound_to_the_emoji_font(self):
        source = EMOJI_CONF.read_text(encoding="utf-8")
        for family in ("sans-serif", "serif", "monospace"):
            self.assertNotIn(f"<family>{family}</family>", source)
        self.assertIn('<alias binding="strong"><family>emoji</family>', source)

    def test_the_rule_still_prefers_apple_emoji_for_emoji(self):
        source = EMOJI_CONF.read_text(encoding="utf-8")
        self.assertIn("Apple Color Emoji", source)
        self.assertIn("Noto Color Emoji", source)


if __name__ == "__main__":
    unittest.main()
