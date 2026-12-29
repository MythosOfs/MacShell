"""Item 1104: install.sh ships Qt bytecode (.qmlc/.jsc) next to MacShell's QML/JS, stamped with the source's mtime.

qmlcachegen is replaced by a stand-in that writes the real header layout, so these tests need no Qt; one runs the real tool. Everything runs in a
throwaway HOME with stubs for the programs that could reach the session.
"""

import os
import struct
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import e2e_interactive_hyprland as e2e  # noqa: E402

INSTALL = ROOT / "install.sh"

# usage as install.sh calls it: --only-bytecode -o OUT SRC; "BROKEN" in the source = compile error after a partial write
FAKE_TOOL = """#!/usr/bin/env python3
import struct, sys
out, src = sys.argv[3], sys.argv[4]
text = open(src, encoding="utf-8").read()
with open(out, "wb") as h:
    h.write(b"qv4cdata")
    if "BROKEN" in text:
        sys.exit(1)
    h.write(struct.pack("<iiq", 80, 0x060b00, 0) + text.encode())
"""
SESSION_TOOLS = ("systemctl", "hyprctl", "qs", "quickshell", "notify-send", "pkill", "sudo", "curl", "gsettings",
                 "xdg-mime", "xdg-settings", "dbus-update-activation-environment", "fc-cache")


REAL = object()      # install(tool=REAL): the qmlcachegen that the installer finds by itself


def write(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)


def stamp(cache):
    return struct.unpack_from("<q", cache.read_bytes(), 16)[0]


class PrecompileTest(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="macshell-qmlc-")
        self.addCleanup(holder.cleanup)
        # a space, a quote and shell characters in every path
        self.sb = Path(holder.name) / "it's a $HOME; dir"
        self.src = self.sb / "src"
        self.home = self.sb / "home"
        self.dest = self.home / ".config/quickshell/MacShell"
        self.stubs = self.sb / "stubs"
        self.tmp = self.sb / "tmp"
        for d in (self.home, self.stubs, self.tmp):
            d.mkdir(parents=True)
        for name in SESSION_TOOLS:
            write(self.stubs / name, "#!/bin/sh\nexit 1\n", 0o755)
        self.tool = self.sb / "qml cachegen"
        write(self.tool, FAKE_TOOL, 0o755)
        write(self.src / "MacShell/shell.qml", "import QtQuick\nItem {}\n")
        write(self.src / "MacShell/My Bar.qml", "import QtQuick\nItem { id: bar }\n", 0o640)
        write(self.src / "MacShell/Logic.js", ".pragma library\n")
        write(self.src / "MacShell/sub/Deep.qml", "import QtQuick\nItem { id: deep }\n")
        write(self.src / "shared/Theme.qml", "import QtQuick\nItem { id: theme }\n")
        (self.src / "MacShell/shared").symlink_to("../shared")

    def install(self, tool=None, no_rsync=False, script=INSTALL):
        env = {"HOME": str(self.home), "PATH": f"{self.stubs}:/usr/local/bin:/usr/bin:/bin", "TMPDIR": str(self.tmp),
               "XDG_RUNTIME_DIR": str(self.sb / "run"), "LANG": "C", "TERM": "dumb",
               "MACSHELL_QMLCACHEGEN": str(self.tool if tool is None else tool)}
        cmd = ["bash", str(script), "--from-dir", str(self.src), "--yes", "--no-deps", "--no-gui", "--no-start",
               "--no-services", "--no-autostart", "--no-rules", "--no-lock"]
        if tool is REAL:
            del env["MACSHELL_QMLCACHEGEN"]
        if no_rsync:
            # the same script on a computer without rsync
            patched = self.sb / "install-no-rsync.sh"
            text = INSTALL.read_text(encoding="utf-8")
            self.assertIn("have rsync", text)
            write(patched, text.replace("have rsync", "false"))
            cmd[1] = str(patched)
        proc = subprocess.run(cmd, env=env, cwd=str(self.sb), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=120, start_new_session=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual([p.name for p in self.tmp.iterdir()], [], "temporary files left behind")
        return proc.stdout + proc.stderr

    def caches(self, root=None):
        root = root or self.dest
        return sorted(str(p.relative_to(root)) for ext in ("*.qmlc", "*.jsc") for p in root.rglob(ext))

    def assert_stamped(self):
        self.assertEqual(self.caches(), ["Logic.jsc", "My Bar.qmlc", "shared/Theme.qmlc", "sub/Deep.qmlc"])
        for name in self.caches():
            cache = self.dest / name
            source = cache.with_name(cache.name[:-1])
            self.assertEqual(stamp(cache), source.stat().st_mtime_ns // 1_000_000, name)
            self.assertGreater(stamp(cache), 0, name)
            self.assertEqual(cache.stat().st_mode, source.stat().st_mode, name)
            self.assertTrue(cache.read_bytes().endswith(source.read_bytes()), name)

    def test_bytecode_carries_the_mtime_of_the_installed_source(self):
        os.utime(self.src / "MacShell/Logic.js", ns=(1_700_000_000_987_654_321,) * 2)
        os.utime(self.src / "MacShell/sub/Deep.qml", (0, 0))   # 0 in the header would switch Qt's check off
        self.assertIn("4 QML/JS files precompiled", self.install())
        self.assert_stamped()
        self.assertEqual(self.caches(self.src), [], "the source tree must stay clean")

    def test_without_rsync_the_stamps_still_match(self):
        self.install(no_rsync=True)
        self.assert_stamped()

    def test_update_over_an_installation_with_sub_second_mtimes(self):
        # a checkout's mtimes have fractions; rsync alone takes "same size, same second" for unchanged and keeps them
        files = [p for p in self.src.rglob("*") if p.is_file()]
        for f in files:
            os.utime(f, ns=(1_700_000_000_987_654_321,) * 2)
        self.install(tool="")
        self.assertNotEqual((self.dest / "My Bar.qml").stat().st_mtime_ns % 1_000_000_000, 0)
        self.install()
        self.assert_stamped()

    def test_update_replaces_and_removes_old_bytecode(self):
        self.install()
        (self.src / "MacShell/My Bar.qml").rename(self.src / "MacShell/Bar.qml")
        (self.src / "shared/Theme.qml").unlink()
        write(self.src / "MacShell/Logic.js", ".pragma library\nvar changed = 1;\n")
        self.install()
        self.assertEqual(self.caches(), ["Bar.qmlc", "Logic.jsc", "sub/Deep.qmlc"])
        self.assertIn(b"changed", (self.dest / "Logic.jsc").read_bytes())

    def test_missing_tool_installs_plain_source_and_drops_old_bytecode(self):
        self.install()
        for no_rsync in (False, True):
            self.assertIn("qmlcachegen was not found", self.install(tool="/nonexistent/qmlcachegen", no_rsync=no_rsync))
            self.assertEqual(self.caches(), [])
            self.assertTrue((self.dest / "My Bar.qml").is_file())
            self.assertTrue((self.dest / "shared/Theme.qml").is_file())

    def test_a_file_that_does_not_compile_ships_without_bytecode(self):
        write(self.src / "MacShell/My Bar.qml", "BROKEN {\n")
        self.assertIn("3 of 4 QML/JS files precompiled", self.install())
        self.assertEqual(self.caches(), ["Logic.jsc", "shared/Theme.qmlc", "sub/Deep.qmlc"])
        self.assertEqual((self.dest / "My Bar.qml").read_text(), "BROKEN {\n")

    def test_bytecode_with_an_unknown_header_is_not_shipped(self):
        write(self.tool, FAKE_TOOL.replace("0x060b00, 0)", "0x060b00, 7)"), 0o755)
        self.assertIn("0 of 4 QML/JS files precompiled", self.install())
        self.assertEqual(self.caches(), [])

    def test_the_real_tool_compiles_and_gets_stamped(self):
        tool = e2e.find_qmlcachegen(INSTALL)
        if not tool:
            self.skipTest("no qmlcachegen (qt6-declarative) on this computer")
        write(self.src / "MacShell/My Bar.qml", "import QtQuick\nItem { function answer() { return 'forty-two'; } }\n")
        write(self.src / "MacShell/Broken.qml", "import QtQuick\nItem { function ( }\n")
        self.assertIn("4 of 5 QML/JS files precompiled", self.install(tool=REAL))
        self.assertEqual(self.caches(), ["Logic.jsc", "My Bar.qmlc", "shared/Theme.qmlc", "sub/Deep.qmlc"])
        for name in self.caches():
            cache = self.dest / name
            self.assertEqual(cache.read_bytes()[:8], b"qv4cdata", name)
            self.assertEqual(stamp(cache), cache.with_name(cache.name[:-1]).stat().st_mtime_ns // 1_000_000, name)
        self.assertIn("forty-two".encode("utf-16-le"), (self.dest / "My Bar.qmlc").read_bytes())
        print(f"compiled with {tool}", file=sys.stderr)

    def test_the_e2e_harness_uses_the_installers_search(self):
        tree = self.sb / "tree"
        write(tree / "MacShell/A.qml", "import QtQuick\nItem {}\n")
        known = "for q in /usr/lib/qt6/qmlcachegen "
        text = INSTALL.read_text(encoding="utf-8")
        self.assertIn(known, text)
        # a distribution folder that only this installer knows
        installer = self.sb / "install.sh"
        write(installer, text.replace(known, f"for q in '{str(self.tool).replace(chr(39), chr(39) + chr(92) + chr(39) * 2)}' "))
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop("MACSHELL_QMLCACHEGEN", None)
            self.assertEqual(e2e.find_qmlcachegen(installer), str(self.tool))
            e2e.precompile_like_installer(installer, tree)
            self.assertTrue((tree / "MacShell/A.qmlc").read_bytes().endswith(b"Item {}\n"), "not built by the installer's tool")
            os.environ["MACSHELL_QMLCACHEGEN"] = ""      # the installer's off switch
            self.assertEqual(e2e.find_qmlcachegen(installer), "")


if __name__ == "__main__":
    unittest.main()
