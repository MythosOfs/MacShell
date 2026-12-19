"""R5-Wave 5 (Item 557): MacLock + MacGreeter + MacInstaller GPU-FBO, idle-animation and
lock/root-safety regressions."""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK_QML = ROOT / "MacLock" / "LockScreen.qml"
LOCK_SH = ROOT / "MacLock" / "lock-via-ipc.sh"
GREETER_QML = ROOT / "MacGreeter" / "shell.qml"
GREETER_APPLY = ROOT / "MacGreeter" / "macshell-greeter-apply"
GREETER_SYNC = ROOT / "MacGreeter" / "macshell-greeter-sync"
INSTALLER_QML = ROOT / "MacInstaller" / "shell.qml"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def block_after(text: str, marker: str, length: int = 1200) -> str:
    idx = text.index(marker)
    return text[idx : idx + length]


class LockScreenQmlTest(unittest.TestCase):
    """Points 1-3: static clock FBOs, breathing-dot idle animation and async notification icon."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = read(LOCK_QML)

    def test_clock_fbo_sources_are_live_only_while_morphing(self) -> None:
        src = self.src
        raw = block_after(src, "id: timeMaskRaw", 400)
        self.assertIn("live: timeTxt.morphBlur > 0.001", raw, "timeMaskRaw must freeze while idle")
        for ident in ("timeMask", "timeHeight"):
            m = re.search(rf"ShaderEffectSource\s*\{{[^}}]*id:\s*{ident}\b[^}}]*\}}", src, re.S)
            self.assertIsNotNone(m, f"missing {ident} ShaderEffectSource")
            self.assertIn("live: timeTxt.morphBlur > 0.001", m.group(0), f"{ident} must be live only during morph")

    def test_clock_fbo_chain_cascades_schedule_update(self) -> None:
        src = self.src
        fn = block_after(src, "function scheduleTimeUpdates()", 400)
        for ident in ("timeMaskRaw", "timeMask", "timeHeight"):
            self.assertRegex(fn, rf"{ident}\.scheduleUpdate\(\)")
        self.assertIn("Component.onCompleted: scheduleTimeUpdates()", src)
        self.assertIn("function onTimeStrChanged()", src)
        self.assertIn("function onClockPxChanged()", src)
        self.assertIn("function onCkWeightChanged()", src)
        self.assertIn("function onMorphBlurChanged()", src)
        self.assertIn("timeTxt.morphBlur <= 0.001", src)

    def test_breathing_dots_animation_gated_to_visible_lyrics_gap(self) -> None:
        idx = self.src.index("SequentialAnimation on scale")
        snippet = self.src[idx : idx + 260]
        self.assertIn(
            "running: ls.onScreen && ls.lyricsMode && ln.gap && ln.cur;",
            snippet,
            "hidden breathing dots must not run an infinite animation",
        )

    def test_notification_icon_image_is_asynchronous(self) -> None:
        block = block_after(self.src, "id: ncIcon", 800)
        self.assertIn("asynchronous: true", block)


class LockViaIpcTest(unittest.TestCase):
    """Point 4: no /tmp lock fallback, 0700 state dir, fail-open locking, setsid daemon."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = read(LOCK_SH)

    def test_no_tmp_lock_fallback(self) -> None:
        self.assertNotIn("/tmp", self.src)
        self.assertNotIn("TMPDIR", self.src)
        self.assertNotRegex(self.src, r'mkdir\s+-p\s+"\$lock_dir"[^\n]*\|\|\s*lock_dir=')

    def test_state_fallback_is_private_and_lock_is_best_effort(self) -> None:
        self.assertIn('chmod 700 "$lock_dir"', self.src)
        self.assertIn('state_base="${XDG_STATE_HOME:-$HOME/.local/state}"', self.src)
        # no lock_dir → the script continues to the lock path instead of exiting 0
        self.assertIn('if [ -n "$lock_dir" ] && command -v flock', self.src)

    def test_daemon_started_in_new_session(self) -> None:
        self.assertRegex(
            self.src,
            r"setsid\s+env\s+MACLOCK_DAEMON=1\s+qs\s+-c\s+MacLock\s+9>&-",
        )

    def test_unusable_lock_dirs_fail_open_to_locking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            not_a_dir = base / "not-a-dir"
            not_a_dir.write_text("x", encoding="utf-8")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            log = base / "qs.log"
            qs = bin_dir / "qs"
            qs.write_text(
                "#!/bin/sh\n"
                'printf "%s\\n" "$*" >> "$QS_LOG"\n'
                'case "$*" in\n'
                '  *"ipc call lockscreen state"*) echo ready ;;\n'
                '  *) exit 0 ;;\n'
                "esac\n",
                encoding="utf-8",
            )
            qs.chmod(0o755)
            env = {
                "PATH": f"{bin_dir}:/usr/bin:/bin",
                "HOME": str(not_a_dir),
                "XDG_RUNTIME_DIR": str(not_a_dir / "rt"),
                "XDG_STATE_HOME": str(not_a_dir / "state"),
                "QS_LOG": str(log),
            }
            r = subprocess.run(
                ["sh", str(LOCK_SH)], env=env, capture_output=True, text=True, timeout=15
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            calls = log.read_text(encoding="utf-8")
            self.assertIn("ipc call lockscreen lock", calls, "must fail open into locking the session")


class GreeterApplySymlinkTest(unittest.TestCase):
    """Point 5: root-side staging tree must reject symlinks before cp/chmod (R6-Wave 2: verified in a root-private copy)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = read(GREETER_APPLY)

    def test_symlink_guard_runs_before_copy(self) -> None:
        guard = self.src.index('find "$stage/sys" -type l')
        copy = self.src.index('cp -RP "$stage/sys" "$priv/"')
        self.assertLess(guard, copy, "symlink guard must run before copying the staging tree")
        self.assertIn('[ -L "$stage/sys" ]', self.src)
        # a trailing "/." would dereference the staging folder itself and silently defeat the check above
        self.assertNotIn('$stage/sys/.', self.src)
        self.assertNotIn('"$stage/sys/."', self.src)

    def test_snapshot_copies_the_entries_and_not_their_contents(self) -> None:
        # cp -RP on the entry itself: a symlink stays a symlink and a FIFO is recreated as a node instead of
        # being opened (cp -P without -R blocks forever reading a FIFO)
        for entry in ('"$stage/sys"', '"$stage/macshell-greeter"'):
            self.assertIn(f'cp -RP {entry} "$priv/"', self.src)
        self.assertNotIn('cp -P ', self.src)
        self.assertIn('[ -L "$priv/sys" ] || [ -L "$priv/macshell-greeter" ]', self.src)
        self.assertIn('[ -d "$priv/sys" ] && [ -f "$priv/sys/shell.qml" ]', self.src)

    def test_staging_is_snapshotted_into_a_private_root_dir(self) -> None:
        # TOCTOU: the check and the use must not look at the user-owned tree; everything after the copy works on $priv.
        self.assertIn('priv=$(mktemp -d "${SYS%/*}/.macshell-greeter-stage.XXXXXX")', self.src)
        self.assertIn('chmod 0700 "$priv"', self.src)
        self.assertIn("trap 'rm -rf \"$priv\"' EXIT", self.src)
        self.assertIn('find "$priv" ! -type d ! -type f -print -quit', self.src)
        # the hard check runs on the private copy, i.e. before any chown/chmod/mv/install
        check = self.src.index('find "$priv" ! -type d ! -type f')
        for later in ('chown -R root:root', 'mv "$priv/sys" "$SYS.new"', 'install -m 755 -o root -g root "$priv/macshell-greeter"'):
            self.assertLess(check, self.src.index(later), f"{later} must run after the private-copy check")
        # nothing privileged is read from the user-owned staging tree afterwards
        after = self.src[check:]
        self.assertNotIn('"$stage/', after)
        # only regular *.sh files in the top level become 0755 - never a glob that could match a planted entry
        self.assertNotIn('chmod 755 "$SYS.new"/*.sh', self.src)
        self.assertIn('find "$SYS.new" -maxdepth 1 -type f -name \'*.sh\' -exec chmod 755 {} +', self.src)

    def _apply_with_stubs(self, base: Path):
        """A copy of the script with every absolute target redirected into `base`, plus stubs for the root tools."""
        paths = {
            "SYS": base / "usr-local-share-macshell-greeter",
            "BIN": base / "usr-local-bin" / "macshell-greeter",
            "APPLY": base / "usr-local-bin" / "macshell-greeter-apply",
            "VAR": base / "var-lib-macshell-greeter",
            "CFG": base / "etc-greetd" / "config.toml",
        }
        originals = {
            "SYS": "SYS=/usr/local/share/macshell-greeter",
            "BIN": "BIN=/usr/local/bin/macshell-greeter",
            "APPLY": "APPLY=/usr/local/bin/macshell-greeter-apply",
            "VAR": "VAR=/var/lib/macshell-greeter",
            "CFG": "CFG=/etc/greetd/config.toml",
        }
        text = GREETER_APPLY.read_text(encoding="utf-8")
        for name, value in paths.items():
            self.assertIn(originals[name], text)
            text = text.replace(originals[name], f"{name}={value}")
        dm_dir = base / "systemd"
        dm_dir.mkdir(parents=True, exist_ok=True)
        for unit in ("sddm.service", "greetd.service"):
            (dm_dir / unit).write_text("[Unit]\n", encoding="utf-8")
        dm = dm_dir / "display-manager.service"
        dm.symlink_to(dm_dir / "sddm.service")
        self.assertIn("/etc/systemd/system/display-manager.service", text)
        text = text.replace("/etc/systemd/system/display-manager.service", str(dm))
        script = base / "macshell-greeter-apply"
        script.write_text(text, encoding="utf-8")
        (paths["BIN"]).parent.mkdir(parents=True, exist_ok=True)
        stub_dir = base / "stub-bin"
        stub_dir.mkdir(exist_ok=True)
        calls = base / "systemctl.log"

        def stub(name: str, body: str) -> None:
            exe = stub_dir / name
            exe.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
            exe.chmod(0o755)

        stub("id", 'if [ "$1" = "-u" ]; then echo 0; else exec /usr/bin/id "$@"; fi')
        stub("systemctl", f'printf "%s\\n" "$*" >> {calls}\n'
                          'case "$1" in get-default) echo graphical.target ;; esac\nexit 0')
        for name in ("greetd", "pacman", "useradd", "qs", "Hyprland"):
            stub(name, "exit 0")
        stub("chown", "exit 0")  # the sandbox belongs to the test user, not to root
        stub("install", 'last=""; prev=""\nfor a in "$@"; do prev="$last"; last="$a"; done\n'
                        'for a in "$@"; do [ "$a" = "-d" ] && { mkdir -p "$last"; exit 0; }; done\n'
                        'if [ -n "$prev" ]; then mkdir -p "$(dirname "$last")"; cp -f "$prev" "$last"; fi\nexit 0')
        env = {"PATH": f"{stub_dir}:/usr/bin:/bin", "HOME": str(base)}
        return script, paths, calls, env

    def _stage(self, base: Path) -> Path:
        stage = base / "stage"
        (stage / "sys").mkdir(parents=True)
        (stage / "sys" / "shell.qml").write_text("// greeter\n", encoding="utf-8")
        (stage / "sys" / "run-greeter.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (stage / "macshell-greeter").write_text("#!/bin/sh\necho greeter\n", encoding="utf-8")
        return stage

    def _run(self, script: Path, env: dict, *args: str):
        return subprocess.run(
            ["sh", str(script), *args], env=env, capture_output=True, text=True, timeout=30
        )

    def test_install_works_from_the_private_copy_and_leaves_no_temp_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            script, paths, _calls, env = self._apply_with_stubs(base)
            stage = self._stage(base)
            r = self._run(script, env, "install", str(stage), "leon")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual((paths["SYS"] / "shell.qml").read_text(encoding="utf-8"), "// greeter\n")
            self.assertTrue(paths["BIN"].exists(), "the launcher was not installed")
            self.assertIn("echo greeter", paths["BIN"].read_text(encoding="utf-8"))
            self.assertEqual(stat.S_IMODE((paths["SYS"] / "run-greeter.sh").stat().st_mode), 0o755)
            self.assertEqual(stat.S_IMODE((paths["SYS"] / "shell.qml").stat().st_mode), 0o644)
            self.assertEqual(list(base.glob(".macshell-greeter-stage.*")), [], "private staging dir leaked")

    def test_apply_rejects_symlink_in_staging_sys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            script, paths, _calls, env = self._apply_with_stubs(base)
            stage = self._stage(base)
            (stage / "sys" / "shell.qml").unlink()  # keep the symlink the only problem
            (stage / "sys" / "shell.qml").write_text("// qml\n", encoding="utf-8")
            victim = base / "victim"
            victim.write_text("secret\n", encoding="utf-8")
            (stage / "sys" / "evil").symlink_to(victim)
            r = self._run(script, env, "install", str(stage), "leon")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("symlink", r.stderr.lower())
            self.assertEqual(victim.read_text(encoding="utf-8"), "secret\n")
            self.assertFalse(paths["SYS"].exists(), "nothing may be installed from a symlinked staging tree")

    def test_apply_rejects_symlinked_launcher(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            script, paths, _calls, env = self._apply_with_stubs(base)
            stage = self._stage(base)
            victim = base / "launcher-victim"
            victim.write_text("#!/bin/sh\necho evil\n", encoding="utf-8")
            (stage / "macshell-greeter").unlink()
            (stage / "macshell-greeter").symlink_to(victim)
            r = self._run(script, env, "install", str(stage), "leon")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("regular file", r.stderr.lower())
            self.assertFalse(paths["BIN"].exists())
            self.assertFalse(paths["SYS"].exists())

    def test_apply_rejects_special_files_without_hanging(self) -> None:
        for where in ("sys", ""):
            with self.subTest(where=where or "stage"):
                with tempfile.TemporaryDirectory() as td:
                    base = Path(td)
                    script, paths, _calls, env = self._apply_with_stubs(base)
                    stage = self._stage(base)
                    fifo = (stage / where / "evil.fifo") if where else (stage / "evil.fifo")
                    os.mkfifo(fifo)
                    r = self._run(script, env, "install", str(stage), "leon")
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("special files", r.stderr.lower())
                    self.assertFalse(paths["SYS"].exists())
                    self.assertFalse(paths["BIN"].exists())
                    self.assertEqual(list(base.glob(".macshell-greeter-stage.*")), [])

    def _race_stub(self, base: Path, body: str) -> None:
        """Stubs mktemp: it runs between the staging pre-check and the snapshot, i.e. exactly in the race window."""
        exe = base / "stub-bin" / "mktemp"
        exe.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        exe.chmod(0o755)

    def test_sys_swapped_to_a_symlink_after_the_check_is_not_dereferenced(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            script, paths, _calls, env = self._apply_with_stubs(base)
            stage = self._stage(base)
            victim = base / "victim-sys"
            victim.mkdir()
            (victim / "shell.qml").write_text("// evil\n", encoding="utf-8")
            (victim / "evil.qml").write_text("// evil\n", encoding="utf-8")
            self._race_stub(
                base,
                'mv "$STAGE/sys" "$STAGE/sys.real"\nln -s "$VICTIM" "$STAGE/sys"\nexec /usr/bin/mktemp "$@"',
            )
            env.update({"STAGE": str(stage), "VICTIM": str(victim)})
            r = self._run(script, env, "install", str(stage), "leon")
            self.assertTrue((stage / "sys").is_symlink(), "the race stub did not swap the staging folder")
            self.assertNotEqual(r.returncode, 0, "a symlinked staging folder must not be installed")
            self.assertIn("symlink", r.stderr.lower())
            self.assertFalse(paths["SYS"].exists(), "the symlink target was copied as if it were the login screen")
            self.assertFalse(paths["BIN"].exists())
            self.assertEqual(list(base.glob(".macshell-greeter-stage.*")), [])

    def test_fifo_launcher_swapped_in_after_the_check_does_not_hang(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            script, paths, _calls, env = self._apply_with_stubs(base)
            stage = self._stage(base)
            self._race_stub(
                base,
                'rm -f "$STAGE/macshell-greeter"\nmkfifo "$STAGE/macshell-greeter"\nexec /usr/bin/mktemp "$@"',
            )
            env.update({"STAGE": str(stage)})
            self.assertFalse(stat.S_ISFIFO(os.stat(stage / "macshell-greeter").st_mode), "checked too early")
            r = subprocess.run(
                ["timeout", "5", "sh", str(script), "install", str(stage), "leon"],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertTrue(stat.S_ISFIFO(os.stat(stage / "macshell-greeter").st_mode), "the race stub did not run")
            self.assertNotIn(r.returncode, (124, 137), "the copy hung on a FIFO instead of rejecting it")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("special files", r.stderr.lower())
            self.assertFalse(paths["SYS"].exists())
            self.assertFalse(paths["BIN"].exists())
            self.assertEqual(list(base.glob(".macshell-greeter-stage.*")), [])

    def _snapshot_spy(self, base: Path) -> tuple[Path, Path]:
        """Spy wrappers around setpriv/tar (the real work stays intact). setpriv also simulates the privilege drop:
        the child may not create the archive inside the root-owned 0700 private folder - it must only write stdout."""
        setpriv_log = base / "setpriv.log"
        tar_log = base / "tar.log"
        stub_dir = base / "stub-bin"
        setpriv = stub_dir / "setpriv"
        setpriv.write_text(
            "#!/bin/sh\n"
            f'printf \'%s\\n\' "$*" >> {setpriv_log}\n'
            'case "$*" in\n'
            '  *"-cf -"*) : ;;\n'
            '  *"-cf "*) echo "tar: Cannot open: Permission denied" >&2; exit 2 ;;\n'
            'esac\n'
            'while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done\n'
            '[ "$#" -gt 0 ] && shift\n'
            'exec "$@"\n',
            encoding="utf-8",
        )
        setpriv.chmod(0o755)
        tar = stub_dir / "tar"
        tar.write_text(
            "#!/bin/sh\n" f'printf \'%s\\n\' "$*" >> {tar_log}\n' 'exec /usr/bin/tar "$@"\n',
            encoding="utf-8",
        )
        tar.chmod(0o755)
        return setpriv_log, tar_log

    def test_snapshot_reads_as_the_sudo_user_when_sudo_ids_are_usable(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            script, paths, _calls, env = self._apply_with_stubs(base)
            setpriv_log, tar_log = self._snapshot_spy(base)
            stage = self._stage(base)
            env.update({"SUDO_UID": "1000", "SUDO_GID": "1000"})
            r = self._run(script, env, "install", str(stage), "leon")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(setpriv_log.exists(), "the snapshot did not drop to the invoking user")
            self.assertIn("--reuid=1000 --regid=1000 --clear-groups --", setpriv_log.read_text(encoding="utf-8"))
            calls = tar_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(calls), 2, calls)
            archive = [c for c in calls if "-cf " in c]
            self.assertEqual(archive, [f"-C {stage} -cf - sys macshell-greeter"],
                             "the archive must be written to stdout, not into the root-owned 0700 $priv")
            extract = [c for c in calls if "--no-same-owner -xf " in c]
            self.assertEqual(len(extract), 1, calls)
            self.assertIn(".macshell-greeter-stage.", extract[0], "the archive is unpacked into the private copy")
            self.assertEqual((paths["SYS"] / "shell.qml").read_text(encoding="utf-8"), "// greeter\n")
            self.assertEqual(stat.S_IMODE((paths["SYS"] / "run-greeter.sh").stat().st_mode), 0o755)
            self.assertTrue(paths["BIN"].exists())
            self.assertEqual(list(base.glob(".macshell-greeter-stage.*")), [])

    def test_snapshot_stays_plain_without_a_usable_sudo_user(self) -> None:
        for sudo_ids in (
            {"SUDO_UID": "0", "SUDO_GID": "0"},
            {"SUDO_UID": "notanumber", "SUDO_GID": "1000"},
            {"SUDO_UID": "-5", "SUDO_GID": "1000"},
            {"SUDO_UID": "1000"},  # SUDO_GID missing
        ):
            with self.subTest(sudo=sudo_ids):
                with tempfile.TemporaryDirectory() as td:
                    base = Path(td)
                    script, paths, _calls, env = self._apply_with_stubs(base)
                    setpriv_log, tar_log = self._snapshot_spy(base)
                    stage = self._stage(base)
                    env.update(sudo_ids)
                    r = self._run(script, env, "install", str(stage), "leon")
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertFalse(setpriv_log.exists(), "setpriv ran without a usable SUDO_UID/SUDO_GID")
                    # the tar path still runs (it closes the kernel races), just without dropping privileges
                    calls = tar_log.read_text(encoding="utf-8").splitlines()
                    self.assertEqual(len(calls), 2, calls)
                    self.assertTrue(any("-cf -" in c for c in calls), "no -cf - archive write")
                    self.assertFalse(any("| " in c for c in calls), "no unreported tar -c | tar -x pipeline")
                    self.assertEqual((paths["SYS"] / "shell.qml").read_text(encoding="utf-8"), "// greeter\n")
                    self.assertEqual(list(base.glob(".macshell-greeter-stage.*")), [])

    def test_sudo_ids_are_validated_before_they_reach_setpriv(self) -> None:
        self.assertIn('positive_id() {', self.src)
        self.assertIn('positive_id "${SUDO_UID:-}" || return 1', self.src)
        self.assertIn('positive_id "${SUDO_GID:-}" || return 1', self.src)
        self.assertIn('setpriv --reuid="$SUDO_UID" --regid="$SUDO_GID" --clear-groups --', self.src)
        # the checks on the private copy stay unconditional, in both paths
        for check in ('[ -L "$priv/sys" ]', 'find "$priv" ! -type d ! -type f', '[ -f "$priv/sys/shell.qml" ]'):
            self.assertGreater(self.src.index(check), self.src.index('setpriv --reuid="$SUDO_UID"'),
                               f"{check} must run on the snapshot result")

    def test_failing_tar_create_aborts_without_installing(self) -> None:
        # /bin/sh has no pipefail: `tar -c | tar -x` reported only the extractor's status, so a failing read side left
        # a truncated archive and installed a half-populated login screen. The archive is a real file now, so a
        # non-zero `tar -c` (unreadable entry) must abort the whole install.
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            script, paths, _calls, env = self._apply_with_stubs(base)
            partial_log = base / "tar.log"
            stub = base / "stub-bin" / "tar"
            stub.write_text(
                "#!/bin/sh\n"
                f'printf \'%s\\n\' "$*" >> {partial_log}\n'
                'case "$*" in *"-cf "*) echo "tar: /stage/sys/secret: Cannot open: Permission denied" >&2; '
                '  exit 2 ;; esac\n'
                'exec /usr/bin/tar "$@"\n',
                encoding="utf-8",
            )
            stub.chmod(0o755)
            stage = self._stage(base)
            r = self._run(script, env, "install", str(stage), "leon")
            self.assertNotEqual(r.returncode, 0, "a failing tar -c must abort the install")
            self.assertIn("could not read the staging folder", r.stderr)
            self.assertFalse(paths["SYS"].exists(), "a truncated archive must never be installed")
            self.assertFalse(paths["BIN"].exists())
            calls = partial_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(calls), 1, f"the extract step ran despite a failed read: {calls}")
            self.assertFalse(any("--no-same-owner -xf" in c for c in calls), calls)
            self.assertEqual(list(base.glob(".macshell-greeter-stage.*")), [])

    def test_archive_is_never_created_by_the_privilege_dropped_tar(self) -> None:
        """The reviewer's sudo repro: `tar -cf \"$priv/snap.tar\"` as SUDO_UID cannot create a file inside the
        root-owned 0700 $priv (rc 2). The shell has to open the archive and hand tar stdout (-cf -)."""
        self.assertIn('tar -C "$stage" -cf - sys macshell-greeter > "$priv/snap.tar"', self.src)
        self.assertNotIn('-cf "$priv/snap.tar"', self.src)
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            script, paths, _calls, env = self._apply_with_stubs(base)
            setpriv_log, tar_log = self._snapshot_spy(base)
            stage = self._stage(base)
            env.update({"SUDO_UID": "1000", "SUDO_GID": "1000"})
            r = self._run(script, env, "install", str(stage), "leon")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("-cf -", setpriv_log.read_text(encoding="utf-8"))
            self.assertIn(f"-C {stage} -cf - sys macshell-greeter", tar_log.read_text(encoding="utf-8"))
            self.assertTrue(paths["BIN"].exists())

    def test_a_path_after_cf_fails_the_snapshot_like_it_would_under_sudo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            script, paths, _calls, env = self._apply_with_stubs(base)
            self._snapshot_spy(base)  # its setpriv denies a path target with EACCES, like a real sudo drop
            stage = self._stage(base)
            env.update({"SUDO_UID": "1000", "SUDO_GID": "1000"})
            text = script.read_text(encoding="utf-8").replace(
                '-cf - sys macshell-greeter > "$priv/snap.tar"',
                '-cf "$priv/snap.tar" sys macshell-greeter',
            )
            self.assertIn('-cf "$priv/snap.tar" sys macshell-greeter', text)
            script.write_text(text, encoding="utf-8")
            r = self._run(script, env, "install", str(stage), "leon")
            self.assertNotEqual(r.returncode, 0, "a dropped-privilege tar cannot write into $priv")
            self.assertIn("could not read the staging folder", r.stderr)
            self.assertFalse(paths["SYS"].exists())
            self.assertFalse(paths["BIN"].exists())
            self.assertEqual(list(base.glob(".macshell-greeter-stage.*")), [])

    def test_remove_rejects_an_invalid_remembered_display_manager(self) -> None:
        for bad in ("--now", "../evil.service", "evil.service; rm -rf /", "greeter", "-evil.service"):
            with self.subTest(bad=bad):
                with tempfile.TemporaryDirectory() as td:
                    base = Path(td)
                    script, paths, calls, env = self._apply_with_stubs(base)
                    paths["VAR"].mkdir(parents=True)
                    (paths["VAR"] / "previous-dm").write_text(bad + "\n", encoding="utf-8")
                    r = self._run(script, env, "remove")
                    self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertIn("not valid", r.stderr)
                    log = calls.read_text(encoding="utf-8") if calls.exists() else ""
                    self.assertNotIn("enable --force", log, f"{bad!r} reached systemctl")
                    self.assertEqual((paths["VAR"] / "previous-dm").read_text(encoding="utf-8").strip(), bad)

    def test_valid_unit_names_are_still_accepted(self) -> None:
        self.assertIn("*.service) : ;;", self.src)
        self.assertIn("*[!A-Za-z0-9_.@-]*) return 1 ;;", self.src)
        self.assertIn('valid_unit "$prev" || die', self.src)


class GreeterSyncHardeningTest(unittest.TestCase):
    """Point 6: 0711 immediately, regular-file checks, no chmod through symlinks."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = read(GREETER_SYNC)

    def test_dir_locked_down_before_any_copy(self) -> None:
        chmod = self.src.index('chmod 711 "$D"')
        first_copy = self.src.index('cp -f ')
        self.assertLess(chmod, first_copy, "0711 must be applied before anything is copied into $D")

    def test_user_dir_is_created_with_mode_711_and_rechecked(self) -> None:
        self.assertIn('mkdir -m 711 -- "$D"', self.src)
        self.assertNotIn('mkdir -p "$D"', self.src)
        branch = self.src[self.src.index('mkdir -m 711 -- "$D"'):]
        branch = branch[: branch.index("fi\n")]
        for check in ('[ -L "$D" ]', '[ -d "$D" ]', 'stat -c %U -- "$D"'):
            self.assertIn(check, branch, f"{check} must run before the copy")
        self.assertLess(branch.index('stat -c %U -- "$D"'), branch.index('chmod 711 "$D"'))

    def test_copies_only_go_through_the_validated_source(self) -> None:
        self.assertIn("safe_image_src() {", self.src)
        for needle in (
            '_real=$(realpath -e -- "$_cand" 2>/dev/null)',
            '[ -f "$_real" ]',
            '[ -r "$_real" ]',
            '/proc/*|/sys/*|/dev/*) return 1 ;;',
            '_size=$(stat -c %s -- "$_real" 2>/dev/null)',
            '[ "$_size" -le "$MAX_BYTES" ]',
            '*.jpg|*.jpeg|*.png|*.webp|*.bmp|*.gif|*.avif',
            '*.*) return 1 ;;',
            '*) [ "$_no_ext" = 1 ] || return 1 ;;',
        ):
            self.assertIn(needle, self.src)
        self.assertIn('[ "$_allow_root" = 1 ] && [ "$_own" = root ] || return 1', self.src)
        # wallpapers may be root-owned system files (/usr/share/backgrounds, /usr/share/pixmaps); avatars may be
        # root-owned AccountsService icons, which carry no extension - nothing else gets those exceptions
        self.assertIn('wall_src=$(safe_image_src "$cand" 1)', self.src)
        self.assertIn('safe_image_src "$(cat "$CFG/macshell/wallpaper-video" 2>/dev/null)" 1', self.src)
        self.assertIn('src=$(safe_image_src "$a" "$allow_root" "$no_ext")', self.src)
        # every copy uses the resolved path printed by the helper, never the raw candidate
        for var in ('"$wall_src"', '"$src"'):
            self.assertRegex(self.src, rf'cp -f {re.escape(var)} "\$D/')
        self.assertNotRegex(self.src, r'cp -f "\$[pva]" "\$D/')

    def test_never_chmods_symlinks_in_destination(self) -> None:
        self.assertNotRegex(self.src, r'chmod\s+644\s+"\$D"/\*')
        self.assertIn('find "$D" -mindepth 1 -maxdepth 1 -type f -exec chmod 644', self.src)

    def _sync_env(self, base: Path, home: Path) -> dict:
        root = base / "greeter"
        (root / "users").mkdir(parents=True, exist_ok=True)
        bin_dir = base / "bin"
        bin_dir.mkdir(exist_ok=True)
        id_stub = bin_dir / "id"
        id_stub.write_text(
            "#!/bin/sh\n[ \"${1:-}\" = -un ] && echo r6wave2testuser || /usr/bin/id \"$@\"\n", encoding="utf-8"
        )
        id_stub.chmod(0o755)
        stat_stub = bin_dir / "stat"
        stat_stub.write_text(
            "#!/bin/sh\ncase \"$*\" in *-c*%U*) echo r6wave2testuser;; *) /usr/bin/stat \"$@\";; esac\n",
            encoding="utf-8",
        )
        stat_stub.chmod(0o755)
        return {
            **os.environ,
            "MACSHELL_GREETER_ROOT": str(root),
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "PATH": f"{bin_dir}:/usr/bin:/bin",
        }

    def _run_sync(self, env: dict):
        return subprocess.run(
            ["sh", str(GREETER_SYNC), "--quiet"], env=env, capture_output=True, text=True, timeout=30
        )

    def _settings(self, home: Path, wallpaper: str) -> None:
        cfg = home / ".config" / "macbar"
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "settings.json").write_text(
            json.dumps({"wallpaperPath": wallpaper, "use24h": True}), encoding="utf-8"
        )

    def test_sync_rejects_symlinked_non_image_avatar_and_does_not_chmod_symlink_targets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home = base / "home"
            home.mkdir()
            self._settings(home, "/nonexistent/wall.png")
            victim = base / "notes.txt"
            victim.write_text("private\n", encoding="utf-8")
            victim.chmod(0o600)
            (home / ".face").symlink_to(victim)
            env = self._sync_env(base, home)
            d_dir = base / "greeter" / "users" / "r6wave2testuser"
            d_dir.mkdir(parents=True)
            d_dir.chmod(0o755)
            (d_dir / "linked").symlink_to(victim)
            r = self._run_sync(env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse((d_dir / "avatar").exists(), "a symlink to a non-image file must not be copied")
            self.assertEqual(stat.S_IMODE(d_dir.stat().st_mode), 0o711)
            self.assertEqual(
                stat.S_IMODE(victim.stat().st_mode), 0o600, "destination symlink target must never be chmodded"
            )

    def test_sync_accepts_a_user_owned_dotfile_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home = base / "home"
            home.mkdir()
            dotfiles = home / "dotfiles"
            dotfiles.mkdir()
            picture = dotfiles / "face.png"
            picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
            (home / ".face").symlink_to(picture)
            wallpaper = dotfiles / "wall.png"
            wallpaper.write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 32)
            self._settings(home, str(home / "wall-link.png"))
            (home / "wall-link.png").symlink_to(wallpaper)
            env = self._sync_env(base, home)
            r = self._run_sync(env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            d_dir = base / "greeter" / "users" / "r6wave2testuser"
            self.assertEqual((d_dir / "avatar").read_bytes(), picture.read_bytes())
            self.assertEqual((d_dir / "wallpaper.png").read_bytes(), wallpaper.read_bytes())
            self.assertFalse((d_dir / "avatar").is_symlink(), "the avatar must be a plain copy, not a link")
            self.assertEqual(stat.S_IMODE(picture.stat().st_mode), 0o644, "source must not be modified")

    def test_sync_rejects_a_symlink_into_proc(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home = base / "home"
            home.mkdir()
            self._settings(home, "/nonexistent/wall.png")
            (home / ".face").symlink_to("/proc/self/environ.png")
            env = self._sync_env(base, home)
            r = self._run_sync(env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse((base / "greeter" / "users" / "r6wave2testuser" / "avatar").exists())


class GreeterAvatarTest(unittest.TestCase):
    """Point 7: avatar Image has bounded sourceSize and asynchronous decode."""

    def test_avatar_image_source_size_and_async(self) -> None:
        src = read(GREETER_QML)
        block = src[src.index("source: chip.avatar ? FileUrl.fromPath(chip.avatar)") :][:400]
        self.assertIn(
            "sourceSize: Qt.size(Math.max(1, Math.round(width * 2)), Math.max(1, Math.round(height * 2)))",
            block,
        )
        self.assertIn("asynchronous: true", block)


class InstallerQmlTest(unittest.TestCase):
    """Point 8: async logos and gated pillSes live updates."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = read(INSTALLER_QML)

    def test_logos_are_asynchronous(self) -> None:
        for marker in ("sourceSize: Qt.size(96, 96)", "sourceSize: Qt.size(168, 168)"):
            idx = self.src.index(marker)
            surrounding = self.src[max(0, idx - 200) : idx + 250]
            self.assertIn("asynchronous: true", surrounding, f"logo near {marker} must decode async")

    def test_pill_sources_are_gated_and_not_always_live(self) -> None:
        src = self.src
        for ident in ("pillBackSrc", "pillSes"):
            m = re.search(rf"id:\s*{ident}\b", src)
            self.assertIsNotNone(m)
            snippet = src[m.start() : m.start() + 500]
            self.assertIn("win.visible", snippet)
            self.assertIn("flick.moving", snippet)
            self.assertNotIn("live: true", snippet)
        self.assertNotRegex(src, r"ShaderEffectSource\s*\{\s*id:\s*pillSes[^}]*live:\s*true")


if __name__ == "__main__":
    unittest.main()
