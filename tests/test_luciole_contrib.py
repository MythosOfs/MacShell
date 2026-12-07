import os, shutil, subprocess, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "contrib/luciole/macshell-luciole"


@unittest.skipUnless(shutil.which("xdg-mime"), "xdg-mime missing")
class LucioleRoundTrip(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t, True)
        bin_ = self.t / "bin"; bin_.mkdir()
        (bin_ / "luciole").write_text("#!/bin/sh\nexit 0\n"); (bin_ / "luciole").chmod(0o755)
        self.env = {"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(self.t), "XDG_CONFIG_HOME": str(self.t / "c"),
                    "XDG_DATA_HOME": str(self.t / "d"), "XDG_STATE_HOME": str(self.t / "s"),
                    "XDG_CURRENT_DESKTOP": "Hyprland", "XDG_DATA_DIRS": str(self.t / "none")}
        portal = self.t / "c/xdg-desktop-portal"; portal.mkdir(parents=True)
        (portal / "hyprland-portals.conf").write_text("[preferred]\norg.freedesktop.impl.portal.FileChooser=kde\n")
        (self.t / "c/luciole").mkdir()
        (self.t / "c/luciole/config.toml").write_text("mine = 1\n")

    def run_tool(self, *a):
        return subprocess.run(["bash", str(TOOL), *a], env=self.env, capture_output=True, text=True)

    def snapshot(self):
        return {str(p.relative_to(self.t)): p.read_bytes() for p in (self.t / "c").rglob("*") if p.is_file()}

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
        self.assertNotIn(b"inode/directory", after.pop("c/mimeapps.list", b""))  # an empty header may stay
        self.assertEqual(after, before)
        self.assertFalse((self.t / "s/macshell/luciole").exists())

    def test_install_without_luciole_fails_cleanly(self):
        self.env["PATH"] = "/usr/bin:/bin"
        if shutil.which("luciole", path=self.env["PATH"]): self.skipTest("luciole is installed")
        r = self.run_tool("install"); self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.snapshot().get("c/luciole/config.toml"), b"mine = 1\n")


if __name__ == "__main__":
    unittest.main()
