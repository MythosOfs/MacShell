"""contrib/quickshell-capture-fix: build selection in manage and the launcher's fallback to the packaged qs."""
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MANAGE = ROOT / "contrib" / "quickshell-capture-fix" / "manage"


def stub(directory, name, body):
    p = directory / name
    p.write_text("#!/bin/bash\n" + body + "\n")
    p.chmod(0o755)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.home = self.dir / "home"
        self.bin = self.dir / "bin"
        self.bin.mkdir(parents=True)
        self.home.mkdir()


class ManageTest(Base):
    def setUp(self):
        super().setUp()
        tool = self.dir / "tool"
        tool.mkdir()
        (tool / "manage").write_bytes(MANAGE.read_bytes())
        (tool / "manage").chmod(0o755)
        (tool / "quickshell-capture-fix.patch").write_text("patch\n")
        self.manage = tool / "manage"
        stub(self.bin, "pacman", 'shift; for p; do [ "$p" = quickshell ] && echo "quickshell 0.3.2-1" || echo "$p ${SIM_QT:-6.12.1}-1"; done')
        # git apply fails for SIM_FAIL=patch; the clone leaves a source dir
        stub(self.bin, "git", 'case "$1" in clone) mkdir -p "${@: -1}";; -C) [ "$3" = apply ] && [ "${SIM_FAIL:-}" = patch ] && exit 1;; esac; exit 0')
        # "cmake --build" fails for SIM_FAIL=build, else leaves a binary that reports its version
        stub(self.bin, "cmake", '[ "$1" = --build ] || exit 0; [ "${SIM_FAIL:-}" = build ] && exit 1\n'
             'mkdir -p "$2/src"; printf "#!/bin/sh\\necho built\\n" > "$2/src/quickshell"; chmod +x "$2/src/quickshell"')
        # packaged qs: --private-check-compat fails when it was built for another Qt (SIM_STOCK_QT=old)
        stub(self.bin, "quickshell", '[ "$1" = --private-check-compat ] && [ "${SIM_STOCK_QT:-}" = old ] && exit 1; exit 0')
        stub(self.bin, "install", 'shift 3; cp "$1" "$2"; chmod 755 "$2"')  # install -s -m 755 SRC DST, no strip

    def run_manage(self, cmd, **env):
        e = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", **env}
        return subprocess.run([str(self.manage), cmd], env=e, capture_output=True, text=True, timeout=60)

    def selected(self, **env):
        r = self.run_manage("select", **env)
        return r.stdout.strip() if r.returncode == 0 else None

    def state(self):
        return self.home / ".local/state/quickshell-capture-fix"

    def test_refresh_publishes_patched_build(self):
        self.assertIsNone(self.selected())
        r = self.run_manage("refresh", XDG_STATE_HOME=str(self.dir / "elsewhere"))
        self.assertEqual(r.returncode, 0, r.stderr)
        qs = self.selected()
        self.assertTrue(qs and qs.startswith(str(self.state())) and os.access(qs, os.X_OK))
        self.assertFalse((Path(qs).parent.parent / "unpatched").exists())
        self.assertEqual([p.name for p in self.state().glob("job.*")], [])

    def test_qt_update_replaces_and_prunes_old_build(self):
        self.run_manage("refresh")
        old = self.selected()
        self.assertIsNone(self.selected(SIM_QT="6.13.0"))
        self.assertEqual(self.run_manage("refresh", SIM_QT="6.13.0").returncode, 0)
        new = self.selected(SIM_QT="6.13.0")
        self.assertTrue(new and new != old)
        self.assertFalse(Path(old).exists())

    def test_failed_patch_with_matching_stock_keeps_stock(self):
        r = self.run_manage("refresh", SIM_FAIL="patch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("keeps using", r.stderr)
        self.assertIsNone(self.selected())

    def test_failed_patch_with_stock_for_other_qt_builds_unpatched(self):
        r = self.run_manage("refresh", SIM_FAIL="patch", SIM_STOCK_QT="old")
        self.assertEqual(r.returncode, 0, r.stderr)
        qs = self.selected()
        self.assertTrue(qs)
        self.assertTrue((Path(qs).parent.parent / "unpatched").exists())

    def test_failed_build_with_stock_for_other_qt_reports_recovery(self):
        r = self.run_manage("refresh", SIM_FAIL="build", SIM_STOCK_QT="old")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("downgrade Qt", r.stderr)
        self.assertIsNone(self.selected())
        self.assertEqual([p.name for p in self.state().glob("job.*")], [])


class LauncherTest(Base):
    """The start script install.sh writes: a custom qs that fails at start falls back to the packaged qs."""

    def setUp(self):
        super().setUp()
        text = (ROOT / "install.sh").read_text()
        body = re.search(r"<<'START'\n(.*?)\nSTART\n", text, re.S).group(1)
        self.launcher = self.dir / "macshell-start"
        self.launcher.write_text(body + "\n")
        local_bin = self.home / ".local/bin"  # the launcher puts this first in PATH
        local_bin.mkdir(parents=True)
        self.calls = self.dir / "calls"
        stub(local_bin, "qs", f'echo "stock $*" >> "{self.calls}"; exit 0')
        for name in ("dbus-update-activation-environment", "notify-send", "macshell-greeter-sync", "awww-daemon"):
            stub(local_bin, name, "exit 0")
        # passes --version, fails to start a shell
        stub(self.bin, "qs-broken", f'[ "$1" = --version ] && {{ echo "Quickshell 0.3.2"; exit 0; }}; echo "broken $*" >> "{self.calls}"; exit 1')
        (self.home / ".config/macshell").mkdir(parents=True)
        (self.home / ".config/macshell/env").write_text(f"MACSHELL_QS={self.bin}/qs-broken\n")
        self.rt = self.dir / "rt"
        self.rt.mkdir()
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(str(self.rt / "wayland-9"))
        self.addCleanup(self.sock.close)

    def test_falls_back_to_packaged_qs(self):
        env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": str(self.rt),
               "WAYLAND_DISPLAY": "wayland-9", "XDG_CONFIG_HOME": str(self.home / ".config"),
               "XDG_STATE_HOME": str(self.home / ".local/state"), "XDG_CACHE_HOME": str(self.home / ".cache")}
        r = subprocess.run(["sh", str(self.launcher), "CapFixTest"], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls.read_text().splitlines(),
                         ["broken -c CapFixTest", "broken -c CapFixTest", "stock -c CapFixTest"])
        log = (self.home / ".local/state/macshell/CapFixTest.log").read_text()
        self.assertIn("qs-broken keeps failing, using the packaged qs", log)


if __name__ == "__main__":
    unittest.main()
