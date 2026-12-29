"""mac-preview + mac-text integration: install.sh in a throw-away HOME, a failing build and the opt-in xdg-mime
defaults. Nothing touches the real HOME."""

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import mac_apps

ROOT = Path(__file__).resolve().parents[1]
INSTALL_ARGS = ["--from-dir", str(ROOT), "--local", "--no-deps", "--no-services", "--no-autostart", "--no-start",
                "--no-auto-update", "--no-gui", "-y"]


def tree_hash(base):
    h = hashlib.sha256()
    for p in sorted(Path(base).rglob("*")):
        if "backups" in p.relative_to(base).parts:
            continue
        if p.is_file() and not p.is_symlink() and p.name not in ("intent.cache", "mimeinfo.cache", "state.env"):
            h.update(str(p.relative_to(base)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


@unittest.skipIf(mac_apps.missing(mac_apps.BUILD_TOOLS), "no build tools")
class MacAppsInstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="macapps."))
        cls.home = cls.tmp / "home"
        cls.fake = cls.tmp / "fake"
        cls.home.mkdir()
        cls.fake.mkdir()
        (cls.tmp / "empty").mkdir()
        cls.mime_log = cls.tmp / "xdg-mime.log"
        cls.build_log = cls.tmp / "cmake.log"
        # xdg-mime records that it was called; cmake hands out the programs built once from this checkout
        (cls.fake / "xdg-mime").write_text('#!/bin/sh\necho "$*" >> "$MIME_LOG"\n')
        (cls.fake / "cmake").write_text('#!/bin/sh\necho "$*" >> "$BUILD_LOG"\n[ -z "$FAIL_BUILD" ] || exit 1\n'
                                        f'[ "$1" != --build ] || cp "{mac_apps.binaries()}/mac-preview" "{mac_apps.binaries()}/mac-text" "$2/"\n')
        for f in ("xdg-mime", "cmake"):
            (cls.fake / f).chmod(0o755)
        cls.env = {"HOME": str(cls.home), "PATH": f"{cls.fake}:/usr/bin:/bin", "TERM": "dumb",
                   "BUILD_LOG": str(cls.build_log), "MIME_LOG": str(cls.mime_log), "LC_ALL": "C.UTF-8"}
        cls.first = cls.install()
        cls.snapshot = tree_hash(cls.home / ".local" / "share")
        cls.builds = cls.build_log.read_text().count("--build")
        cls.second = cls.install()
        cls.builds2 = cls.build_log.read_text().count("--build")
        cls.snapshot2 = tree_hash(cls.home / ".local" / "share")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def install(cls, *extra, env=None):
        return subprocess.run(["bash", str(ROOT / "install.sh"), *INSTALL_ARGS, *extra], env=env or cls.env,
                              capture_output=True, text=True, timeout=300, cwd=cls.tmp, stdin=subprocess.DEVNULL)

    def share(self, *p):
        return self.home / ".local" / "share" / Path(*p)

    def test_programs_desktop_entries_and_icons(self):
        self.assertEqual(self.first.returncode, 0, self.first.stdout + self.first.stderr)
        for cmd in ("mac-preview", "mac-text"):
            link = self.home / ".local" / "bin" / cmd
            self.assertEqual(link.resolve(), self.share("macshell", "bin", cmd).resolve())
            self.assertEqual(link.read_bytes(), (mac_apps.binaries() / cmd).read_bytes())
            r = subprocess.run([str(link), "--help"], env=self.env, capture_output=True, text=True, timeout=20)
            self.assertEqual((r.returncode, r.stdout.split()[:2]), (0, ["usage:", cmd]))
        for d in ("macshell-preview", "macshell-text"):
            desk = self.share("applications", f"{d}.desktop")
            self.assertTrue(desk.is_file())
            self.assertTrue(self.share("icons", "hicolor", "scalable", "apps", f"{d}.svg").is_file())
        if shutil.which("desktop-file-validate"):
            for f in (ROOT / "applications").glob("*.desktop"):
                r = subprocess.run(["desktop-file-validate", str(f)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stdout + r.stderr, "", f.name)

    def test_desktop_entries_match_spec(self):
        prev = (ROOT / "applications" / "macshell-preview.desktop").read_text()
        text = (ROOT / "applications" / "macshell-text.desktop").read_text()
        self.assertIn("Exec=mac-preview %F", prev)
        self.assertIn("Icon=macshell-preview", prev)
        self.assertIn("Categories=Graphics;Viewer;", prev)
        self.assertIn("image/png;", prev)
        self.assertIn("Exec=mac-text %F", text)
        self.assertIn("Categories=Utility;TextEditor;", text)
        self.assertIn("text/markdown;", text)

    def test_icons_are_self_contained_svg(self):
        import xml.dom.minidom
        for f in (ROOT / "icons").glob("macshell-*.svg"):
            xml.dom.minidom.parse(str(f))
            self.assertNotRegex(f.read_text(), r'(href|src)\s*=\s*"(?!#)|url\((?!#)')

    def test_second_run_is_idempotent(self):
        self.assertEqual(self.second.returncode, 0, self.second.stdout + self.second.stderr)
        self.assertEqual(self.snapshot, self.snapshot2)
        self.assertEqual((self.builds, self.builds2), (1, 1), "an unchanged source is not built again")

    def test_no_default_apps_without_opt_in(self):
        self.assertFalse(self.mime_log.exists(), "xdg-mime was called without --set-default-apps")
        self.assertFalse((self.home / ".config" / "mimeapps.list").exists())

    def test_set_default_apps_opt_in(self):
        if not shutil.which("xdg-mime"):
            self.skipTest("xdg-mime not installed")
        home = self.tmp / "home2"
        home.mkdir()
        real_mime = self.tmp / "only-cmake"
        real_mime.mkdir()
        (real_mime / "cmake").symlink_to(self.fake / "cmake")
        env = dict(self.env, HOME=str(home), PATH=f"{real_mime}:/usr/bin:/bin")
        r = self.install("--set-default-apps", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        mime = (home / ".config" / "mimeapps.list").read_text()
        self.assertIn("image/png=macshell-preview.desktop", mime)
        self.assertIn("image/webp=macshell-preview.desktop", mime)
        self.assertIn("text/plain=macshell-text.desktop", mime)
        self.assertIn("application/json=macshell-text.desktop", mime)
        self.assertIn("application/vnd.flatpak.ref=macshell-app-installer.desktop", mime)
        starter = home / ".local/bin/mac-app-installer"
        self.assertTrue(os.access(starter, os.X_OK), "the app installer's starter leads nowhere")
        self.assertTrue((starter.resolve().parent / "shared" / "I18n.js").is_file())
        self.assertIn("qt6-imageformats", r.stdout)

    def test_window_rules_in_generated_lua(self):
        home = self.tmp / "home4"
        (home / ".config" / "hypr").mkdir(parents=True)
        (home / ".config" / "hypr" / "hyprland.lua").write_text("-- user config\n")
        args = [a for a in INSTALL_ARGS if a != "--no-autostart"]
        r = subprocess.run(["bash", str(ROOT / "install.sh"), *args], env=dict(self.env, HOME=str(home)),
                           capture_output=True, text=True, timeout=300, cwd=self.tmp, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lua = home / ".config" / "hypr" / "macshell.lua"
        txt = lua.read_text(encoding="utf-8")
        self.assertIn('name = "macshell-preview"', txt)
        self.assertIn('name = "macshell-text"', txt)
        for name in ("macshell-preview", "macshell-text"):      # tiled, also when --float-all is on
            rule = next(ln for ln in txt.splitlines() if f'name = "{name}"' in ln)
            self.assertIn("float = false", rule)
        for exe in ("lua", "luajit"):
            if shutil.which(exe):
                r = subprocess.run([exe, "-e", "assert(loadfile(os.getenv('LUA_FILE')))"], capture_output=True, text=True,
                                   env={"LUA_FILE": str(lua)})
                self.assertEqual(r.returncode, 0, r.stderr)
                break

    def test_failed_build_says_so_and_keeps_what_is_installed(self):
        home = self.tmp / "home5"
        old = home / ".local/share/macshell/MacText/shell.qml"          # an installation from before the native programs
        old.parent.mkdir(parents=True)
        old.write_text("// old\n")
        r = self.install(env=dict(self.env, HOME=str(home), FAIL_BUILD="1"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("could not be built", r.stdout + r.stderr)
        self.assertTrue(old.is_file())
        self.assertFalse((home / ".local/share/macshell/bin/mac-text").exists())
        self.assertEqual(list((home / ".cache").glob("macshell-apps.*")), [])
        r = self.install(env=dict(self.env, HOME=str(home)))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.access(home / ".local/bin/mac-text", os.X_OK))
        self.assertFalse(old.parent.exists(), "the Quickshell version stays behind")

    def test_uninstall_removes_the_apps(self):
        home = self.tmp / "home3"
        home.mkdir()
        env = dict(self.env, HOME=str(home))
        self.assertEqual(self.install(env=env).returncode, 0)
        r = subprocess.run(["bash", str(ROOT / "install.sh"), "--uninstall", "-y"], env=env, capture_output=True,
                           text=True, timeout=120, cwd=self.tmp, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for rel in (".local/bin/mac-preview", ".local/bin/mac-text", ".local/share/macshell/bin/mac-preview",
                    ".local/share/macshell/bin/mac-text", ".local/share/macshell/mac-apps.stamp", ".local/share/applications/macshell-text.desktop",
                    ".local/bin/mac-app-installer", ".local/share/applications/macshell-app-installer.desktop",
                    ".local/share/icons/hicolor/scalable/apps/macshell-preview.svg"):
            self.assertFalse((home / rel).exists() or (home / rel).is_symlink(), rel)


if __name__ == "__main__":
    unittest.main()
