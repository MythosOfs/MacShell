"""R5-Wave 5 (Item 557): MacLock + MacGreeter + MacInstaller GPU-FBO, idle-animation and
lock/root-safety regressions."""
from __future__ import annotations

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
    """Point 5: root-side staging tree must reject symlinks before cp/chmod."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = read(GREETER_APPLY)

    def test_symlink_guard_runs_before_copy(self) -> None:
        guard = self.src.index('find "$stage/sys" -type l')
        copy = self.src.index('cp -a "$stage/sys/."')
        self.assertLess(guard, copy, "symlink guard must run before copying the staging tree")
        self.assertIn('[ -L "$stage/sys" ]', self.src)

    def test_apply_rejects_symlink_in_staging_sys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            stage = base / "stage"
            sysdir = stage / "sys"
            sysdir.mkdir(parents=True)
            (sysdir / "shell.qml").write_text("// qml\n", encoding="utf-8")
            victim = base / "victim"
            victim.write_text("secret\n", encoding="utf-8")
            (sysdir / "evil").symlink_to(victim)
            (stage / "macshell-greeter").write_text("#!/bin/sh\n", encoding="utf-8")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            for name, body in {
                "id": "#!/bin/sh\necho 0\n",
                "Hyprland": "#!/bin/sh\nexit 0\n",
                "qs": "#!/bin/sh\nexit 0\n",
                "jq": "#!/bin/sh\nexit 0\n",
            }.items():
                exe = bin_dir / name
                exe.write_text(body, encoding="utf-8")
                exe.chmod(0o755)
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(base)}
            r = subprocess.run(
                ["sh", str(GREETER_APPLY), "install", str(stage), "leon"],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("symlink", r.stderr.lower())
            self.assertEqual(victim.read_text(encoding="utf-8"), "secret\n")


class GreeterSyncHardeningTest(unittest.TestCase):
    """Point 6: 0711 immediately, regular-file checks, no chmod through symlinks."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.src = read(GREETER_SYNC)

    def test_dir_locked_down_before_any_copy(self) -> None:
        chmod = self.src.index('chmod 711 "$D"')
        first_copy = self.src.index('cp -f ')
        self.assertLess(chmod, first_copy, "0711 must be applied before anything is copied into $D")

    def test_copies_require_regular_non_symlink_sources(self) -> None:
        for var in ('"$p"', '"$v"', '"$a"'):
            esc = re.escape(var)
            self.assertRegex(self.src, rf'\[\s*-f\s+{esc}\s*\]\s*&&\s*\[\s*! -L\s+{esc}\s*\]')

    def test_never_chmods_symlinks_in_destination(self) -> None:
        self.assertNotRegex(self.src, r'chmod\s+644\s+"\$D"/\*')
        self.assertIn('find "$D" -mindepth 1 -maxdepth 1 -type f -exec chmod 644', self.src)

    def test_sync_rejects_symlink_avatar_and_does_not_chmod_symlink_targets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "greeter"
            (root / "users").mkdir(parents=True)
            home = base / "home"
            home.mkdir()
            cfg = home / ".config" / "macbar"
            cfg.mkdir(parents=True)
            (cfg / "settings.json").write_text(
                '{"wallpaperPath": "/nonexistent/wall.png", "use24h": true}', encoding="utf-8"
            )
            victim = base / "victim"
            victim.write_text("private\n", encoding="utf-8")
            victim.chmod(0o600)
            (home / ".face").symlink_to(victim)
            bin_dir = base / "bin"
            bin_dir.mkdir()
            id_stub = bin_dir / "id"
            id_stub.write_text("#!/bin/sh\n[ \"${1:-}\" = -un ] && echo r5wave5testuser || /usr/bin/id \"$@\"\n", encoding="utf-8")
            id_stub.chmod(0o755)
            stat_stub = bin_dir / "stat"
            stat_stub.write_text("#!/bin/sh\nfor last; do :; done\ncase \"$*\" in *-c*%U*) echo r5wave5testuser;; *) /usr/bin/stat \"$@\";; esac\n", encoding="utf-8")
            stat_stub.chmod(0o755)
            # unique user name: no /var/lib/AccountsService/icons entry can interfere
            d_dir = root / "users" / "r5wave5testuser"
            d_dir.mkdir(parents=True)
            d_dir.chmod(0o755)
            (d_dir / "linked").symlink_to(victim)
            env = {
                **os.environ,
                "MACSHELL_GREETER_ROOT": str(root),
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "PATH": f"{bin_dir}:/usr/bin:/bin",
            }
            r = subprocess.run(
                ["sh", str(GREETER_SYNC), "--quiet"],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse((d_dir / "avatar").exists(), "symlinked ~/.face must not be copied")
            self.assertEqual(stat.S_IMODE(d_dir.stat().st_mode), 0o711)
            self.assertEqual(
                stat.S_IMODE(victim.stat().st_mode),
                0o600,
                "destination symlink target must never be chmodded",
            )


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
