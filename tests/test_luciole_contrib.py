import hashlib, os, re, shutil, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "contrib/luciole/macshell-luciole"


@unittest.skipUnless(shutil.which("xdg-mime"), "xdg-mime missing")
class LucioleRoundTrip(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t, True)
        bin_ = self.t / "bin"; bin_.mkdir()
        self.fake_build()
        self.env = {"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(self.t), "XDG_CONFIG_HOME": str(self.t / "c"),
                    "XDG_DATA_HOME": str(self.t / "d"), "XDG_STATE_HOME": str(self.t / "s"),
                    "XDG_CURRENT_DESKTOP": "Hyprland", "XDG_DATA_DIRS": str(self.t / "none")}
        portal = self.t / "c/xdg-desktop-portal"; portal.mkdir(parents=True)
        (portal / "hyprland-portals.conf").write_text("[preferred]\norg.freedesktop.impl.portal.FileChooser=kde\n")
        (self.t / "c/luciole").mkdir()
        (self.t / "c/luciole/config.toml").write_text("mine = 1\n")

    def fake_build(self):
        """A finished build in the place the tool keeps it, so install does not compile anything."""
        b = self.t / "d/macshell/luciole"
        (b / "bin").mkdir(parents=True); (b / "bin/luciole").write_text("#!/bin/sh\nexit 0\n"); (b / "bin/luciole").chmod(0o755)
        sh = b / "share"
        for rel, text in {"applications/dev.noctalia.luciole.desktop": "[Desktop Entry]\nExec=luciole %F\n",
                          "applications/dev.noctalia.luciole-chooser.desktop": "[Desktop Entry]\nExec=luciole --file-chooser-service\n",
                          "dbus-1/services/org.freedesktop.impl.portal.desktop.luciole.service": "[D-BUS Service]\n",
                          "icons/hicolor/scalable/apps/dev.noctalia.luciole.svg": "<svg/>\n",
                          "xdg-desktop-portal/portals/luciole.portal": "[portal]\n"}.items():
            (sh / rel).parent.mkdir(parents=True, exist_ok=True); (sh / rel).write_text(text)
        commit = re.search(r'^luciole_commit="(\w+)"', TOOL.read_text(), re.M).group(1)
        series = hashlib.sha256(b"".join(p.read_bytes() for p in sorted((TOOL.parent / "patches").glob("*.patch")))).hexdigest()
        (b / ".macshell-build").write_text(f"{commit} {series}\n")

    def run_tool(self, *a):
        return subprocess.run(["bash", str(TOOL), *a], env=self.env, capture_output=True, text=True)

    def snapshot(self):
        return {str(p.relative_to(self.t)): p.read_bytes() for p in (self.t / "c").rglob("*") if p.is_file()}

    def data_files(self):
        return sorted(str(p.relative_to(self.t / "d")) for p in (self.t / "d").rglob("*") if p.is_file() and not str(p).startswith(str(self.t / "d/macshell")))

    def test_install_remove_restores_everything(self):
        before = self.snapshot()
        r = self.run_tool("install"); self.assertEqual(r.returncode, 0, r.stderr)
        mid = self.snapshot()
        self.assertIn(b"FileChooser=luciole;kde", mid["c/xdg-desktop-portal/hyprland-portals.conf"])
        self.assertNotEqual(mid["c/luciole/config.toml"], before["c/luciole/config.toml"])
        self.assertEqual(self.run_tool("install").returncode, 0)  # idempotent
        self.assertEqual(self.snapshot(), mid)
        self.assertEqual(self.run_tool("remove").returncode, 0)
        after = self.snapshot()
        self.assertEqual(after, before)
        self.assertFalse((self.t / "s/macshell/luciole").exists())
        self.assertFalse((self.t / "d/macshell/luciole").exists())  # the build goes too
        self.assertEqual(self.data_files(), [])

    def test_remove_restores_mimeapps_list_byte_for_byte(self):
        mime = self.t / "c/mimeapps.list"
        mime.write_bytes(b"[Default Applications]\ninode/directory=org.kde.dolphin.desktop\ntext/plain=kate.desktop\n\n[Added Associations]\nx/y=z.desktop;\n")
        before = mime.read_bytes()
        self.assertEqual(self.run_tool("install").returncode, 0)
        self.assertIn(b"inode/directory=dev.noctalia.luciole.desktop", mime.read_bytes())
        self.assertEqual(self.run_tool("remove").returncode, 0)
        self.assertEqual(mime.read_bytes(), before)

    def test_second_install_in_another_desktop_keeps_each_portal_backup(self):
        before = self.snapshot()
        self.assertEqual(self.run_tool("install").returncode, 0)
        self.env["XDG_CURRENT_DESKTOP"] = "KDE"
        self.assertEqual(self.run_tool("install").returncode, 0)
        self.assertEqual(self.run_tool("remove").returncode, 0)
        self.assertEqual(self.snapshot(), before)

    def test_install_points_launcher_and_services_at_the_build(self):
        self.assertEqual(self.run_tool("install").returncode, 0)
        built = self.t / "d/macshell/luciole/bin/luciole"
        self.assertIn(f"Exec={built} %F", (self.t / "d/applications/dev.noctalia.luciole.desktop").read_text())
        self.assertIn(f"Exec={built} --file-manager-service",
                      (self.t / "d/dbus-1/services/org.freedesktop.FileManager1.service").read_text())
        self.assertTrue((self.t / "d/xdg-desktop-portal/portals/luciole.portal").exists())

    def test_the_launchers_icon_is_on_the_icon_search_path(self):
        icon = self.t / "d/icons/hicolor/scalable/apps/dev.noctalia.luciole.svg"
        self.assertEqual(self.run_tool("install").returncode, 0)
        self.assertEqual(icon.read_text(), "<svg/>\n")
        self.assertEqual(self.run_tool("remove").returncode, 0)
        self.assertFalse(icon.exists())

    def test_users_own_icon_is_kept(self):
        icon = self.t / "d/icons/hicolor/scalable/apps/dev.noctalia.luciole.svg"
        icon.parent.mkdir(parents=True); icon.write_text("mine")
        for action in ("install", "install", "remove"):
            self.assertEqual(self.run_tool(action).returncode, 0)
            self.assertEqual(icon.read_text(), "mine")

    def test_users_own_launcher_is_kept(self):
        own = self.t / "d/applications/dev.noctalia.luciole.desktop"
        own.parent.mkdir(parents=True); own.write_text("mine\n")
        self.assertEqual(self.run_tool("install").returncode, 0)
        self.assertEqual(own.read_text(), "mine\n")
        self.assertEqual(self.run_tool("remove").returncode, 0)
        self.assertEqual(own.read_text(), "mine\n")

    def test_stock_build_that_rejects_the_config_changes_nothing(self):
        (self.t / "d/macshell/luciole/bin/luciole").write_text("#!/bin/sh\n[ \"$2\" = validate ] && exit 1\nexit 0\n")
        before = self.snapshot()
        r = self.run_tool("install"); self.assertNotEqual(r.returncode, 0)
        self.assertIn("not valid", r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.data_files(), [])

    def test_install_without_build_tools_fails_cleanly(self):
        shutil.rmtree(self.t / "d/macshell")
        empty = self.t / "nobin"; empty.mkdir()
        for tool in ("bash", "env", "cat", "grep", "dirname", "mkdir", "sha256sum", "cut"):
            (empty / tool).symlink_to(shutil.which(tool))
        self.env["PATH"] = str(empty)
        r = self.run_tool("install"); self.assertNotEqual(r.returncode, 0)
        self.assertIn("is missing", r.stderr)
        self.assertEqual(self.snapshot().get("c/luciole/config.toml"), b"mine = 1\n")


class TagScripts(unittest.TestCase):
    def test_toggle_and_clear(self):
        scripts = TOOL.parent / "scripts"
        with tempfile.TemporaryDirectory(dir=os.environ.get("XATTR_TMP")) as t:
            f = Path(t) / "a b.txt"; f.write_text("x")
            if subprocess.run(["setfattr", "-n", "user.xdg.tags", "-v", "x", str(f)]).returncode != 0:
                self.skipTest("filesystem without user xattrs")
            def tags(): return subprocess.run(["getfattr", "--only-values", "-n", "user.xdg.tags", str(f)], capture_output=True, text=True).stdout
            def run(name): subprocess.run(["sh", str(scripts / name), str(f)], check=True)
            run("Tag Clear")
            run("Tag Red"); self.assertEqual(tags(), "Red")
            run("Tag Blue"); self.assertEqual(tags(), "Red,Blue")
            run("Tag Red"); self.assertEqual(tags(), "Blue")
            run("Tag Blue"); self.assertEqual(tags(), "")
            run("Tag Green"); run("Tag Clear"); self.assertEqual(tags(), "")


class ConfigKeys(unittest.TestCase):
    def test_glass_key_is_set_and_defined_by_the_patches(self):
        self.assertRegex((TOOL.parent / "config.toml").read_text(), r"(?m)^sidebar_glass = true")
        self.assertIn('"sidebar_glass"', "".join(p.read_text() for p in (TOOL.parent / "patches").glob("*.patch")))


@unittest.skipUnless(os.environ.get("LUCIOLE_SRC"), "set LUCIOLE_SRC to a Luciole checkout with tag v1.0.0")
class PatchSeries(unittest.TestCase):
    def test_patches_apply_to_v1_0_0(self):
        commit = re.search(r'^luciole_commit="(\w+)"', TOOL.read_text(), re.M).group(1)
        with tempfile.TemporaryDirectory() as t:
            def git(*a): return subprocess.run(["git", "-C", f"{t}/src", "-c", "user.name=t", "-c", "user.email=t@t", *a], capture_output=True, text=True)
            subprocess.run(["git", "clone", "-q", "--no-checkout", os.environ["LUCIOLE_SRC"], f"{t}/src"], check=True)
            self.assertEqual(git("checkout", "-q", "--detach", commit).returncode, 0)
            r = git("am", "-q", *map(str, sorted((TOOL.parent / "patches").glob("*.patch"))))
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
