"""Item 1311: atomic install/update steps, stale symlink/plugin detection and rollback preflight.

All tests run in throwaway temp directories with their own HOME/XDG dirs; nothing touches the real desktop,
~/.config/quickshell or a running shell.
"""

import os
import shutil
import subprocess
import tarfile
import tempfile
import io
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "install.sh"
UPDATE = ROOT / "MacShell" / "macshell-update"
SYNC_SHARED = ROOT / "scripts" / "sync-shared.sh"
BASE_PATH = "/usr/local/bin:/usr/bin:/bin"


def sh_quote(path):
    return "'" + str(path).replace("'", "'\\''") + "'"


def write_exec(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)

# Minimal rsync subset for deterministic tests: -a copies, --delete removes non-excluded extras, --exclude patterns
# follow rsync's top-level (/name) vs any-component (*.bak*) matching.
RSYNC_STUB = r"""#!/usr/bin/env python3
import fnmatch
import os
import shutil
import sys

delete = False
excludes = []
paths = []
for arg in sys.argv[1:]:
    if arg == "--delete":
        delete = True
    elif arg.startswith("--exclude="):
        excludes.append(arg.split("=", 1)[1])
    elif arg.startswith("-"):
        continue
    else:
        paths.append(arg)
src, dst = paths[-2], paths[-1]


def excluded(rel):
    parts = [p for p in rel.split("/") if p]
    for pat in excludes:
        if pat.startswith("/"):
            if parts and fnmatch.fnmatch(parts[0], pat[1:]):
                return True
        elif any(fnmatch.fnmatch(part, pat) for part in parts):
            return True
    return False


os.makedirs(dst, exist_ok=True)
seen = set()
for base, dirs, files in os.walk(src):
    rel_base = os.path.relpath(base, src)
    if rel_base == ".":
        rel_base = ""
    dirs[:] = [d for d in dirs if not excluded(os.path.join(rel_base, d))]
    for name in dirs:
        rel = os.path.join(rel_base, name)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        seen.add(rel)
    for name in files:
        rel = os.path.join(rel_base, name)
        if excluded(rel):
            continue
        os.makedirs(os.path.dirname(os.path.join(dst, rel)) or dst, exist_ok=True)
        shutil.copy2(os.path.join(src, rel), os.path.join(dst, rel))
        seen.add(rel)

if delete:
    for base, dirs, files in os.walk(dst, topdown=False):
        rel_base = os.path.relpath(base, dst)
        if rel_base == ".":
            rel_base = ""
        for name in files:
            rel = os.path.join(rel_base, name)
            if rel not in seen and not excluded(rel):
                os.unlink(os.path.join(dst, rel))
        for name in dirs:
            rel = os.path.join(rel_base, name)
            path = os.path.join(dst, rel)
            if rel not in seen and not excluded(rel):
                try:
                    os.rmdir(path)
                except OSError:
                    pass
"""


class TempSandbox(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="macshell-item1311-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.stubs = self.tmp / "stubs"
        self.home.mkdir()
        self.stubs.mkdir()
        self.env = {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_RUNTIME_DIR": str(self.tmp / "runtime"),
            "TMPDIR": str(self.tmp / "tmp"),
            "PATH": f"{self.stubs}:{BASE_PATH}",
            "LANG": "C",
            "LC_ALL": "C",
            "TERM": "dumb",
        }
        (self.tmp / "tmp").mkdir()
        for key in ("MACSHELL_DEST", "MACLOCK_DEST", "MACSHELL_CHANNEL", "MACSHELL_REPO", "MACSHELL_BRANCH"):
            self.env.pop(key, None)

    def run_lib(self, body, stubs=None, extra_env=None):
        for name, content in (stubs or {}).items():
            write_exec(self.stubs / name, content)
        work = self.tmp / "work"
        work.mkdir(exist_ok=True)
        harness = self.tmp / "harness.sh"
        harness.write_text(
            "export MACSHELL_INSTALL_LIB_ONLY=1\n"
            "set --\n"
            f"source {sh_quote(INSTALL)}\n"
            "set +e\n"
            'SB="$PWD"\n' + body + "\n",
            encoding="utf-8",
        )
        return subprocess.run(
            ["bash", str(harness)],
            env={**self.env, **(extra_env or {})},
            cwd=str(work),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )


class InstallAtomicityTest(TempSandbox):
    def test_sync_files_failed_rsync_keeps_live_tree_and_cleans_stage(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST"; printf 'old\n' > "$DEST/shell.qml"
SRC="$SB/src"; mkdir -p "$SRC"; printf 'new\n' > "$SRC/shell.qml"
sync_files "$SRC" "$DEST" "$NAME"; rc=$?
echo "rc=$rc"
echo "shell=$(cat "$DEST/shell.qml")"
echo "leftovers=$(find "$SB" -maxdepth 1 \( -name '*.new.*' -o -name '*.macshell-old.*' \) | wc -l)"
''',
            stubs={
                "rsync": '#!/bin/sh\nfor a in "$@"; do last="$a"; done\nprintf "partial\\n" > "$last/shell.qml"\nexit 1\n'
            },
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=1", r.stdout)
        self.assertIn("shell=old", r.stdout)
        self.assertIn("leftovers=0", r.stdout)

    def test_sync_files_rsync_success_swaps_and_preserves_excluded_shared(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST/shared"; printf 'old-long\n' > "$DEST/shell.qml"; printf 'live-old\n' > "$DEST/shared/mod.qml"
SRC="$SB/src"; mkdir -p "$SRC"; printf 'new\n' > "$SRC/shell.qml"; printf 'gone\n' > "$DEST/old.qml"
sync_files "$SRC" "$DEST" "$NAME" shared; rc=$?
echo "rc=$rc"
echo "shell=$(cat "$DEST/shell.qml")"
echo "shared=$(cat "$DEST/shared/mod.qml")"
echo "old=$(cat "$DEST/old.qml" 2>/dev/null || echo gone)"
echo "leftovers=$(find "$SB" -maxdepth 1 \( -name '*.new.*' -o -name '*.macshell-old.*' \) | wc -l)"
''',
            stubs={"rsync": RSYNC_STUB},
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=0", r.stdout)
        self.assertIn("shell=new", r.stdout)
        self.assertIn("shared=live", r.stdout)
        self.assertIn("old=gone", r.stdout)
        self.assertIn("leftovers=0", r.stdout)

    def test_sync_files_rsync_updates_live_root_in_place(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST"; printf 'old-long\n' > "$DEST/shell.qml"; printf 'old\n' > "$DEST/old.qml"
SRC="$SB/src"; mkdir -p "$SRC"; printf 'new\n' > "$SRC/shell.qml"
before=$(stat -c %i "$DEST")
sync_files "$SRC" "$DEST" "$NAME"; rc=$?
after=$(stat -c %i "$DEST")
echo "rc=$rc"
echo "inode_unchanged=$([ "$before" = "$after" ] && echo yes || echo no)"
echo "shell=$(cat "$DEST/shell.qml")"
echo "old=$(cat "$DEST/old.qml" 2>/dev/null || echo gone)"
''',
            stubs={"rsync": RSYNC_STUB},
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=0", r.stdout)
        self.assertIn("inode_unchanged=yes", r.stdout)
        self.assertIn("shell=new", r.stdout)
        self.assertIn("old=gone", r.stdout)

    def test_sync_shared_rsync_updates_live_root_in_place(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST/shared"; printf 'old-long\n' > "$DEST/shared/mod.qml"
SRC="$SB/src/MacShell"; mkdir -p "$SRC" "$SB/src/shared"; printf 'new\n' > "$SB/src/shared/mod.qml"
before=$(stat -c %i "$DEST/shared")
sync_shared "$SRC" "$DEST"; rc=$?
after=$(stat -c %i "$DEST/shared")
echo "rc=$rc"
echo "inode_unchanged=$([ "$before" = "$after" ] && echo yes || echo no)"
echo "mod=$(cat "$DEST/shared/mod.qml")"
''',
            stubs={"rsync": RSYNC_STUB},
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=0", r.stdout)
        self.assertIn("inode_unchanged=yes", r.stdout)
        self.assertIn("mod=new", r.stdout)

    def test_sync_files_rsync_preserves_user_bak_and_pycache_files(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST/nested" "$DEST/__pycache__"
printf 'old-long\n' > "$DEST/shell.qml"; printf 'gone\n' > "$DEST/old.qml"
printf 'bak\n' > "$DEST/shell.qml.bak-mine"
printf 'nested-bak\n' > "$DEST/nested/keep.bak"
printf 'bytecode\n' > "$DEST/__pycache__/mod.pyc"
printf 'old-pyc\n' > "$DEST/old.pyc"
SRC="$SB/src"; mkdir -p "$SRC"; printf 'new\n' > "$SRC/shell.qml"
sync_files "$SRC" "$DEST" "$NAME"; rc=$?
echo "rc=$rc"
echo "shell=$(cat "$DEST/shell.qml")"
echo "old=$(cat "$DEST/old.qml" 2>/dev/null || echo gone)"
echo "bak=$(cat "$DEST/shell.qml.bak-mine" 2>/dev/null || echo missing)"
echo "nested=$(cat "$DEST/nested/keep.bak" 2>/dev/null || echo missing)"
echo "pycache=$(cat "$DEST/__pycache__/mod.pyc" 2>/dev/null || echo missing)"
echo "pyc=$(cat "$DEST/old.pyc" 2>/dev/null || echo missing)"
''',
            stubs={"rsync": RSYNC_STUB},
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=0", r.stdout)
        self.assertIn("shell=new", r.stdout)
        self.assertIn("old=gone", r.stdout)
        self.assertIn("bak=bak", r.stdout)
        self.assertIn("nested=nested-bak", r.stdout)
        self.assertIn("pycache=bytecode", r.stdout)
        self.assertIn("pyc=old-pyc", r.stdout)

    def test_backup_current_never_leaves_a_partial_backup(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST"; printf 'old\n' > "$DEST/shell.qml"
BACKUP_DIR="$SB/backups"; BACKUP_TS="run1"
cp() { return 1; }
backup_current "$DEST" "$NAME"; rc=$?
echo "rc=$rc"
echo "entries=$(find "$BACKUP_DIR/$BACKUP_TS" -mindepth 1 2>/dev/null | wc -l)"
echo "dest=$(cat "$DEST/shell.qml")"
'''
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=1", r.stdout)
        self.assertIn("entries=0", r.stdout)
        self.assertIn("dest=old", r.stdout)

    def test_restore_component_failed_rsync_keeps_live_tree(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST"; printf 'new-long\n' > "$DEST/shell.qml"
BACKUP_DIR="$SB/backups"; BACKUP_TS="run1"
mkdir -p "$BACKUP_DIR/$BACKUP_TS/$NAME"; printf 'old\n' > "$BACKUP_DIR/$BACKUP_TS/$NAME/shell.qml"
restore_component "$DEST" "$NAME"; rc=$?
echo "rc=$rc"
echo "dest=$(cat "$DEST/shell.qml")"
echo "leftovers=$(find "$SB" -maxdepth 1 -name '*.restore.*' | wc -l)"
''',
            stubs={"rsync": "#!/bin/sh\nexit 1\n"},
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=1", r.stdout)
        self.assertIn("dest=new-long", r.stdout)
        self.assertIn("leftovers=0", r.stdout)

    def test_restore_component_rsync_restores_in_place(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST"; printf 'new-long\n' > "$DEST/shell.qml"; printf 'extra\n' > "$DEST/extra.qml"
BACKUP_DIR="$SB/backups"; BACKUP_TS="run1"
mkdir -p "$BACKUP_DIR/$BACKUP_TS/$NAME"; printf 'old\n' > "$BACKUP_DIR/$BACKUP_TS/$NAME/shell.qml"
before=$(stat -c %i "$DEST")
restore_component "$DEST" "$NAME"; rc=$?
after=$(stat -c %i "$DEST")
echo "rc=$rc"
echo "inode_unchanged=$([ "$before" = "$after" ] && echo yes || echo no)"
echo "dest=$(cat "$DEST/shell.qml")"
echo "extra=$(cat "$DEST/extra.qml" 2>/dev/null || echo gone)"
echo "leftovers=$(find "$SB" -maxdepth 1 -name '*.restore.*' | wc -l)"
''',
            stubs={"rsync": RSYNC_STUB},
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=0", r.stdout)
        self.assertIn("inode_unchanged=yes", r.stdout)
        self.assertIn("dest=old", r.stdout)
        self.assertIn("extra=gone", r.stdout)
        self.assertIn("leftovers=0", r.stdout)

    def test_failed_restore_copy_keeps_live_tree(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST"; printf 'new\n' > "$DEST/shell.qml"
BACKUP_DIR="$SB/backups"; BACKUP_TS="run1"
mkdir -p "$BACKUP_DIR/$BACKUP_TS/$NAME"; printf 'old\n' > "$BACKUP_DIR/$BACKUP_TS/$NAME/shell.qml"
cp() { return 1; }
restore_component "$DEST" "$NAME"; rc=$?
echo "rc=$rc"
echo "dest=$(cat "$DEST/shell.qml")"
echo "leftovers=$(find "$SB" -maxdepth 1 -name '*.restore.*' | wc -l)"
'''
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=1", r.stdout)
        self.assertIn("dest=new", r.stdout)
        self.assertIn("leftovers=0", r.stdout)

    def test_write_state_keeps_old_file_when_rename_fails(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST"; printf '1.0\n' > "$DEST/VERSION"
STATE_DIR="$SB/state"; mkdir -p "$STATE_DIR"; printf 'installed=old\n' > "$STATE_DIR/state.env"
REPO=example/MacShell BRANCH=main CHANNEL=release RESOLVED_TYPE=branch RESOLVED_ID=abc123 RESOLVED_VER=1.0
LOCK_DEST="$SB/lock" LOCK_ROOT="" SKIP_FLOAT=0 TERM_GLASS=0 GLASS_PLUGIN=0
mv() { return 1; }
write_state; rc=$?
echo "rc=$rc"
echo "state=$(cat "$STATE_DIR/state.env")"
echo "leftovers=$(find "$STATE_DIR" -maxdepth 1 -name '.state.env.*' | wc -l)"
''',
            extra_env={"MACSHELL_INSTALL_LIB_ONLY": "1"},
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=1", r.stdout)
        self.assertIn("state=installed=old", r.stdout)
        self.assertIn("leftovers=0", r.stdout)

    def test_write_state_replaces_atomically_on_success(self):
        r = self.run_lib(
            r'''
DEST="$SB/dest"; mkdir -p "$DEST"; printf '1.0\n' > "$DEST/VERSION"
STATE_DIR="$SB/state"; mkdir -p "$STATE_DIR"; printf 'installed=old\n' > "$STATE_DIR/state.env"
REPO=example/MacShell BRANCH=main CHANNEL=main RESOLVED_TYPE=branch RESOLVED_ID=abc123 RESOLVED_VER=1.0
LOCK_DEST="$SB/lock" LOCK_ROOT="" SKIP_FLOAT=0 TERM_GLASS=0 GLASS_PLUGIN=0
write_state; rc=$?
echo "rc=$rc"
grep -q '^installed=abc123$' "$STATE_DIR/state.env" && echo state=new
echo "leftovers=$(find "$STATE_DIR" -maxdepth 1 -name '.state.env.*' | wc -l)"
'''
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rc=0", r.stdout)
        self.assertIn("state=new", r.stdout)
        self.assertIn("leftovers=0", r.stdout)


class DoctorHardeningTest(TempSandbox):
    def test_doctor_flags_broken_shared_stale_symlinks_and_unloaded_plugin(self):
        config = self.home / ".config"
        dest = config / "quickshell" / "MacShell"
        lock = config / "quickshell" / "MacLock"
        (dest / "shared").mkdir(parents=True)
        (dest / "shell.qml").write_text("// shell\n", encoding="utf-8")
        (dest / "shared" / "I18n.js").write_text("// i18n\n", encoding="utf-8")
        (dest / "shared" / "GlassSlab.qml").write_text("// slab\n", encoding="utf-8")
        lock.mkdir(parents=True)
        (lock / "shell.qml").write_text("// lock\n", encoding="utf-8")
        os.symlink("../missing", lock / "shared")
        (config / "hypr").mkdir(parents=True)
        (config / "hypr" / "hyprland.lua").write_text(
            'hl.exec_cmd("sh ' + str(self.home / ".local/bin/macshell-start") + '")\n', encoding="utf-8"
        )
        state_dir = self.home / ".local/share/macshell"
        state_dir.mkdir(parents=True)
        (state_dir / "state.env").write_text("glass_plugin=on\ninstalled=abc\n", encoding="utf-8")
        bin_dir = state_dir / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "macshell-start").write_text("#!/bin/sh\n", encoding="utf-8")
        (bin_dir / "macshell-update").write_text("#!/bin/sh\n", encoding="utf-8")
        (bin_dir / "macshell-start").chmod(0o755)
        (bin_dir / "macshell-update").chmod(0o755)
        write_exec(
            bin_dir / "macshell-glass-plugin",
            "#!/bin/sh\n[ \"$1\" = check ] && exit 0\nexit 1\n",
        )
        link_dir = self.home / ".local/bin"
        link_dir.mkdir(parents=True)
        os.symlink("/nonexistent/macshell-start", link_dir / "macshell-start")
        old_update = self.tmp / "old-macshell-update"
        old_update.write_text("#!/bin/sh\n", encoding="utf-8")
        os.symlink(old_update, link_dir / "macshell-update")
        write_exec(self.stubs / "Hyprland", "#!/bin/sh\necho 'Hyprland 0.57.0'\n")
        write_exec(
            self.stubs / "hyprctl",
            '#!/bin/sh\nif [ "$1" = version ]; then echo "Hyprland 0.57.0"; exit 0; fi\n'
            'if [ "$1" = plugin ] && [ "$2" = list ]; then exit 0; fi\nexit 1\n',
        )
        write_exec(self.stubs / "curl", "#!/bin/sh\nexit 22\n")
        write_exec(self.stubs / "systemctl", "#!/bin/sh\nexit 1\n")
        write_exec(self.stubs / "pgrep", "#!/bin/sh\nexit 1\n")
        env = {
            **self.env,
            "MACSHELL_DEST": str(dest),
            "MACLOCK_DEST": str(lock),
        }
        r = subprocess.run(
            ["bash", str(INSTALL), "--doctor"],
            env=env,
            cwd=str(self.tmp),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 1, out)
        self.assertIn("shared module missing or broken", out)
        self.assertIn(str(lock / "shared"), out)
        self.assertIn("stale symlink", out)
        self.assertIn("macshell-start", out)
        self.assertIn("macshell-update", out)
        self.assertIn("glass plugin is built for this Hyprland", out)
        self.assertIn("glass plugin is built but not loaded", out)


class UpdateHardeningTest(TempSandbox):
    def _script(self):
        script = self.tmp / "bin" / "macshell-update"
        script.parent.mkdir(exist_ok=True)
        shutil.copy(UPDATE, script)
        return script

    def test_missing_option_values_are_rejected_with_exit_2(self):
        script = self._script()
        for args, needle in (
            (["update", "--yes", "--sha256"], "--sha256 needs a"),
            (["update", "--yes", "--ref"], "--ref needs a value"),
        ):
            with self.subTest(args=args):
                r = subprocess.run(
                    ["bash", str(script), *args], env=self.env,
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(needle, r.stderr)

    def test_rollback_refuses_incomplete_maclock_backup_before_touching_anything(self):
        script = self._script()
        quick = self.home / ".config" / "quickshell"
        dest, lock = quick / "MacShell", quick / "MacLock"
        dest.mkdir(parents=True)
        lock.mkdir(parents=True)
        (dest / "VERSION").write_text("new-shell\n", encoding="utf-8")
        (dest / "shell.qml").write_text("// new\n", encoding="utf-8")
        (lock / "VERSION").write_text("new-lock\n", encoding="utf-8")
        (lock / "shell.qml").write_text("// new\n", encoding="utf-8")
        backup = self.home / ".local/share/macshell/backups/20261201-120000"
        (backup / "MacShell").mkdir(parents=True)
        (backup / "MacShell" / "VERSION").write_text("old-shell\n", encoding="utf-8")
        (backup / "MacShell" / "shell.qml").write_text("// old\n", encoding="utf-8")
        (backup / "MacLock").mkdir(parents=True)
        (backup / "MacLock" / "VERSION").write_text("old-lock\n", encoding="utf-8")
        (self.home / ".local/share/macshell/state.env").write_text(
            f"dest={dest}\nlock_dest={lock}\ninstalled=abc\n", encoding="utf-8"
        )
        r = subprocess.run(
            ["bash", str(script), "rollback", "--yes"], env=self.env,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("incomplete", r.stderr)
        self.assertEqual((dest / "VERSION").read_text(encoding="utf-8"), "new-shell\n")
        self.assertEqual((lock / "VERSION").read_text(encoding="utf-8"), "new-lock\n")

    def test_update_passes_the_channel_override_to_install_sh(self):
        script = self._script()
        old_commit = "c34ec15" + "a" * 33
        new_commit = "f8f9425" + "b" * 33
        recorded = self.tmp / "recorded-channel"
        archive = self.tmp / "archive.tar.gz"
        install = (
            "#!/bin/sh\n"
            f'printf "%s" "$MACSHELL_CHANNEL" > {sh_quote(recorded)}\n'
            "exit 0\n"
        ).encode()
        with tarfile.open(archive, "w:gz") as tf:
            info = tarfile.TarInfo("MacShell-x/install.sh")
            info.size = len(install)
            tf.addfile(info, io.BytesIO(install))
        state = self.home / ".local/share/macshell/state.env"
        state.parent.mkdir(parents=True)
        state.write_text(
            f"repo=example/MacShell\nbranch=main\nchannel_pref=release\ninstalled={old_commit}\n",
            encoding="utf-8",
        )
        write_exec(
            self.stubs / "curl",
            '#!/bin/sh\nout=""; prev=""; url=""\n'
            'for a in "$@"; do\n'
            '  if [ "$prev" = "-o" ]; then out="$a"; fi\n'
            '  prev="$a"; url="$a"\n'
            'done\n'
            f'case "$url" in\n'
            f'  */commits/main) printf "%s" "{new_commit}" ;;\n'
            f'  */archive/*.tar.gz) cp "{archive}" "$out" ;;\n'
            '  *) exit 22 ;;\n'
            'esac\n',
        )
        r = subprocess.run(
            ["bash", str(script), "update", "--yes"],
            env={**self.env, "MACSHELL_CHANNEL": "main"},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(recorded.read_text(encoding="utf-8"), "main")


class SyncSharedHardeningTest(unittest.TestCase):
    def _make_repo(self):
        holder = tempfile.TemporaryDirectory(prefix="macshell-item1311-sync-")
        self.addCleanup(holder.cleanup)
        root = Path(holder.name)
        script_text = SYNC_SHARED.read_text(encoding="utf-8")
        block = script_text.split("shared_files=(", 1)[1].split("\n)", 1)[0]
        for name in (line.strip() for line in block.splitlines() if line.strip()):
            target = root / "shared" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x\n", encoding="utf-8")
        (root / "tools/shell-ai-tiny").mkdir(parents=True)
        (root / "tools/shell-ai-tiny/shell_ai.gbnf").write_text("grammar\n", encoding="utf-8")
        (root / "MacShell/assets").mkdir(parents=True)
        (root / "MacShell/assets/shell-ai.gbnf").write_text("grammar\n", encoding="utf-8")
        for config in ("MacShell", "MacLock", "MacInstaller"):
            (root / config).mkdir(parents=True, exist_ok=True)
        (root / "scripts").mkdir()
        target_script = root / "scripts" / "sync-shared.sh"
        shutil.copy(SYNC_SHARED, target_script)
        return root, target_script

    def test_apply_refuses_to_replace_a_real_shared_directory(self):
        root, script = self._make_repo()
        real_dir = root / "MacLock" / "shared"
        real_dir.mkdir()
        (real_dir / "keep.txt").write_text("mine\n", encoding="utf-8")
        os.symlink("../wrong", root / "MacShell" / "shared")
        r = subprocess.run(["bash", str(script), "--apply"], cwd=str(root),
                           capture_output=True, text=True, timeout=30)
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("refusing to replace", out)
        self.assertFalse(real_dir.is_symlink())
        self.assertFalse((real_dir / "shared").exists())
        self.assertEqual((real_dir / "keep.txt").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(os.readlink(root / "MacShell" / "shared"), "../shared")

    def test_apply_repairs_a_wrong_symlink_and_check_passes(self):
        root, script = self._make_repo()
        os.symlink("../wrong", root / "MacShell" / "shared")
        r = subprocess.run(["bash", str(script), "--apply"], cwd=str(root),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for config in ("MacShell", "MacLock", "MacInstaller"):
            link = root / config / "shared"
            self.assertTrue(link.is_symlink())
            self.assertEqual(os.readlink(link), "../shared")
        r = subprocess.run(["bash", str(script), "--check"], cwd=str(root),
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_check_flags_a_broken_shared_symlink(self):
        root, script = self._make_repo()
        shutil.rmtree(root / "shared")
        os.symlink("../shared", root / "MacShell" / "shared")
        r = subprocess.run(["bash", str(script), "--check"], cwd=str(root),
                           capture_output=True, text=True, timeout=30)
        out = r.stdout + r.stderr
        self.assertNotEqual(r.returncode, 0, out)
        self.assertIn("broken symlink", out)


if __name__ == "__main__":
    unittest.main()
