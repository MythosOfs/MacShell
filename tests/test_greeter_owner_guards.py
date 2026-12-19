"""MAC-009: greeter sync/list must not follow symlinks or foreign-owned user folders.

Run with the real shell scripts against a tmp greeter root:
- list.sh only offers directories whose owner (stat -c %U) matches the folder name and that are not symlinks.
- macshell-greeter-sync refuses a symlinked or foreign-owned users/<you>/ folder and writes nothing there.
"""
from __future__ import annotations

import getpass
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST_SH = ROOT / "MacGreeter" / "list.sh"
SYNC = ROOT / "MacGreeter" / "macshell-greeter-sync"
ME = getpass.getuser()


def run_list(root_arg: Path) -> dict:
    r = subprocess.run(["sh", str(LIST_SH), str(root_arg)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def write_profile(user_dir: Path, name: str) -> None:
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / "profile.json").write_text(json.dumps({"name": name}), encoding="utf-8")


class ListOwnerGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name) / "greeter"
        (self.root / "users").mkdir(parents=True)
        (self.root / "state").mkdir(parents=True)

    def test_own_real_dir_is_listed(self) -> None:
        write_profile(self.root / "users" / ME, "Me Myself")
        users = {u.get("user"): u for u in run_list(self.root)["users"]}
        self.assertEqual(users.get(ME, {}).get("name"), "Me Myself")

    def test_foreign_owned_dir_is_ignored(self) -> None:
        # folder named for somebody else but owned by the test user: owner != name
        write_profile(self.root / "users" / "zzforeignuser", "Foreign")
        users = run_list(self.root)["users"]
        self.assertNotIn("zzforeignuser", {u.get("user") for u in users})

    def test_symlink_dir_is_ignored(self) -> None:
        target = Path(self.td.name) / "elsewhere"
        write_profile(target, "Linked")
        (self.root / "users" / "zzlinkuser").symlink_to(target, target_is_directory=True)
        users = run_list(self.root)["users"]
        self.assertNotIn("zzlinkuser", {u.get("user") for u in users})


class SyncOwnerGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.base = Path(self.td.name)
        self.groot = self.base / "greeter"
        (self.groot / "users").mkdir(parents=True)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.home = self.base / "home"
        self.home.mkdir()

    def stub(self, name: str, body: str) -> None:
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + body + "\n")
        p.chmod(0o755)

    def env(self, extra: dict | None = None) -> dict:
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "MACSHELL_GREETER_ROOT": str(self.groot),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
        }
        env.update(extra or {})
        return env

    def test_sync_refuses_symlink_user_dir(self) -> None:
        target = self.base / "target"
        target.mkdir()
        (self.groot / "users" / ME).symlink_to(target, target_is_directory=True)
        r = subprocess.run(["sh", str(SYNC)], env=self.env(), capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((target / "profile.json").exists(), "sync wrote through the symlink")

    def test_sync_refuses_foreign_owned_user_dir(self) -> None:
        # id/stat stubbed: the (real) tmp folder pretends to belong to fakeuser, sync runs as fakeuser
        self.stub("id", 'echo fakeuser')
        self.stub("stat", 'echo someoneelse')
        user_dir = self.groot / "users" / "fakeuser"
        user_dir.mkdir()
        r = subprocess.run(["sh", str(SYNC)], env=self.env(), capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((user_dir / "profile.json").exists(), "sync wrote into a foreign-owned folder")

    def test_sync_writes_own_user_dir(self) -> None:
        self.stub("id", 'echo fakeuser')
        self.stub("stat", 'echo fakeuser')
        # no hyprctl in this env is fine: an empty keyboard layout is skipped by the script
        r = subprocess.run(["sh", str(SYNC)], env=self.env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        profile = self.groot / "users" / "fakeuser" / "profile.json"
        self.assertTrue(profile.exists(), r.stdout + r.stderr)
        data = json.loads(profile.read_text())
        self.assertEqual(data.get("name"), "fakeuser")

    def test_sync_locks_down_user_dir(self) -> None:
        # no other user may list or write inside someone's greeter folder; the greeter account only
        # needs to traverse (0711) and read the individual 0644 files.
        self.stub("id", 'echo fakeuser')
        self.stub("stat", 'echo fakeuser')
        r = subprocess.run(["sh", str(SYNC)], env=self.env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        mode = (self.groot / "users" / "fakeuser").stat().st_mode & 0o777
        self.assertEqual(mode, 0o711, oct(mode))

    # ── R6-Wave 2: image sources are resolved and validated before they are copied ──
    def stub_stat(self, file_owner: str) -> None:
        """stat -c %U: the user folder belongs to us, the picture file to `file_owner`; %s is real."""
        self.stub(
            "stat",
            'case "$*" in *%U*) case "$*" in *picture.png*) echo '
            + file_owner
            + ';; *) echo fakeuser;; esac;; *) exec /usr/bin/stat "$@";; esac',
        )

    def write_settings(self, wallpaper: str) -> None:
        cfg = self.home / ".config" / "macbar"
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "settings.json").write_text(json.dumps({"wallpaperPath": wallpaper}), encoding="utf-8")

    def run_sync(self, extra: dict | None = None):
        return subprocess.run(
            ["sh", str(SYNC), "--quiet"], env=self.env(extra), capture_output=True, text=True, timeout=30
        )

    def test_sync_accepts_a_user_owned_dotfile_symlink(self) -> None:
        self.stub("id", 'echo fakeuser')
        self.stub_stat("fakeuser")
        dotfiles = self.home / "dotfiles"
        dotfiles.mkdir()
        picture = dotfiles / "picture.png"
        picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        (self.home / ".face").symlink_to(picture)
        wall = dotfiles / "wall.png"
        wall.write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 16)
        self.write_settings(str(self.home / "wall-link.png"))
        (self.home / "wall-link.png").symlink_to(wall)
        r = self.run_sync()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        d = self.groot / "users" / "fakeuser"
        self.assertEqual((d / "avatar").read_bytes(), picture.read_bytes())
        self.assertEqual((d / "wallpaper.png").read_bytes(), wall.read_bytes())
        self.assertFalse((d / "avatar").is_symlink())
        self.assertEqual(picture.stat().st_mode & 0o777, 0o644, "the source must not be touched")

    def test_sync_rejects_a_foreign_owned_picture(self) -> None:
        # a dotfile symlink that points at a file another account owns must never be copied
        self.stub("id", 'echo fakeuser')
        self.stub_stat("someoneelse")
        picture = self.home / "picture.png"
        picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
        (self.home / ".face").symlink_to(picture)
        self.write_settings("/nonexistent/wall.png")
        r = self.run_sync()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.groot / "users" / "fakeuser" / "avatar").exists())

    def test_sync_rejects_non_image_and_proc_symlinks(self) -> None:
        self.stub("id", 'echo fakeuser')
        self.stub_stat("fakeuser")
        d = self.groot / "users" / "fakeuser"
        notes = self.home / "notes.txt"
        notes.write_text("secret\n", encoding="utf-8")
        (self.home / ".face").symlink_to(notes)
        self.write_settings("/proc/self/environ")
        r = self.run_sync()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((d / "avatar").exists(), "a non-image file must not become the avatar")
        self.assertEqual([p.name for p in d.iterdir() if p.name.startswith("wallpaper.")], [])

    def stub_root_owned(self, *names: str) -> None:
        """stat -c %U: the given file names look root-owned (system wallpapers); the user folder stays ours."""
        patterns = "|".join(f"*{name}*" for name in names)
        self.stub(
            "stat",
            f'case "$*" in *%U*) case "$*" in {patterns}) echo root;; *) echo fakeuser;; esac;; '
            '*) exec /usr/bin/stat "$@";; esac',
        )

    def test_sync_accepts_a_root_owned_system_wallpaper(self) -> None:
        # /usr/share/backgrounds/... or /usr/share/pixmaps/... are root-owned; the old (and MacLock's) lookup
        # accepted them, so the hardened lookup must too - sync runs unprivileged and only reads the file.
        self.stub("id", 'echo fakeuser')
        self.stub_root_owned("system-wall")
        system_wall = self.home / "system-wall.png"
        system_wall.write_bytes(b"\x89PNG\r\n\x1a\n" + b"W" * 16)
        self.write_settings(str(system_wall))
        r = self.run_sync()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        copied = self.groot / "users" / "fakeuser" / "wallpaper.png"
        self.assertEqual(copied.read_bytes(), system_wall.read_bytes())

    def test_sync_accepts_a_real_root_owned_pixmap(self) -> None:
        real = Path("/usr/share/pixmaps/archlinux-logo.png")
        if not real.is_file() or real.stat().st_uid != 0:
            self.skipTest("no root-owned /usr/share/pixmaps image on this machine")
        self.stub("id", 'echo fakeuser')
        self.stub_stat("fakeuser")
        self.write_settings(str(real))
        r = self.run_sync()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        copied = self.groot / "users" / "fakeuser" / "wallpaper.png"
        self.assertTrue(copied.exists(), "a root-owned system wallpaper must still be synced")
        self.assertEqual(copied.read_bytes(), real.read_bytes())
        self.assertEqual(real.stat().st_mode & 0o777, 0o644, "the system file must not be modified")

    def test_sync_rejects_root_owned_non_image_files(self) -> None:
        # root-owned is fine for pictures, never for /etc/shadow-style data that has no picture extension
        for name in ("shadow", "passwd", "shadow-"):
            with self.subTest(name=name):
                with tempfile.TemporaryDirectory() as td:
                    tmp_home = Path(td) / "home"
                    tmp_home.mkdir()
                    self.stub("id", 'echo fakeuser')
                    self.stub_root_owned(name)
                    fake = tmp_home / name
                    fake.write_text("root:x:0:0\n", encoding="utf-8")
                    cfg = tmp_home / ".config" / "macbar"
                    cfg.mkdir(parents=True)
                    (cfg / "settings.json").write_text(
                        json.dumps({"wallpaperPath": str(fake)}), encoding="utf-8"
                    )
                    env = self.env({"HOME": str(tmp_home), "XDG_CONFIG_HOME": str(tmp_home / ".config")})
                    r = subprocess.run(
                        ["sh", str(SYNC), "--quiet"], env=env, capture_output=True, text=True, timeout=30
                    )
                    self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                    d = self.groot / "users" / "fakeuser"
                    self.assertFalse(d.exists() and any(
                        p.name.startswith("wallpaper.") for p in d.iterdir()
                    ), f"{name} was copied as a wallpaper")

    def test_sync_rejects_an_oversized_image(self) -> None:
        self.stub("id", 'echo fakeuser')
        self.stub_stat("fakeuser")
        big = self.home / "dotfiles"
        big.mkdir()
        picture = big / "huge.png"
        with open(picture, "wb") as fh:
            fh.truncate(67108865)  # 64 MiB + 1, sparse
        (self.home / ".face").symlink_to(picture)
        self.write_settings("/nonexistent/wall.png")
        r = self.run_sync()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.groot / "users" / "fakeuser" / "avatar").exists())


if __name__ == "__main__":
    unittest.main()
