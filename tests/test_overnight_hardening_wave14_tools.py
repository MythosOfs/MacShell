"""Wave 14 hardening for untouched non-QML tools in MacShell."""
from __future__ import annotations

import getpass
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
LIST_SH = ROOT / "MacGreeter" / "list.sh"
SYNC = ROOT / "MacGreeter" / "macshell-greeter-sync"
MANAGE = ROOT / "contrib" / "quickshell-capture-fix" / "manage"
INSTRUMENT = ROOT / "scripts" / "gate" / "instrument.py"
BACKEND = ROOT / "scripts" / "gate" / "backend.py"
BUILD_DEPTRACE = ROOT / "scripts" / "build-deptrace.sh"


def write_exe(path: pathlib.Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(0o755)


class GreeterDashRootTest(unittest.TestCase):
    def test_list_sh_handles_a_dash_prefixed_relative_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            user = getpass.getuser()
            root = base / "-groot"
            (root / "users" / user).mkdir(parents=True)
            (root / "state").mkdir(parents=True)
            (root / "users" / user / "profile.json").write_text(
                json.dumps({"name": "Dash User"}), encoding="utf-8"
            )
            (root / "state" / "last-user").write_text("saved-user\n", encoding="utf-8")
            (root / "state" / "last-session").write_text("saved-session\n", encoding="utf-8")
            r = subprocess.run(
                ["sh", str(LIST_SH), "-groot"], cwd=base, capture_output=True, text=True, timeout=15
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stderr, "")
            data = json.loads(r.stdout)
            self.assertEqual(data["lastUser"], "saved-user")
            self.assertEqual(data["lastSession"], "saved-session")
            users = {u["user"]: u for u in data["users"]}
            self.assertEqual(users.get(user, {}).get("name"), "Dash User")

    def test_sync_handles_a_dash_prefixed_relative_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            home = base / "home"
            home.mkdir()
            bins = base / "bin"
            bins.mkdir()
            write_exe(bins / "id", "echo fakeuser")
            write_exe(
                bins / "stat",
                'case "$*" in *%U*) echo fakeuser;; *) exec /usr/bin/stat "$@";; esac',
            )
            (base / "-groot" / "users").mkdir(parents=True)
            env = {
                "PATH": str(bins) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(home),
                "MACSHELL_GREETER_ROOT": "-groot",
                "XDG_CONFIG_HOME": str(home / ".config"),
                "LANG": "C",
                "LC_ALL": "C",
            }
            r = subprocess.run(
                ["sh", str(SYNC), "--quiet"], cwd=base, env=env, capture_output=True, text=True, timeout=15
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            user_dir = base / "-groot" / "users" / "fakeuser"
            self.assertTrue((user_dir / "profile.json").is_file(), r.stderr)
            self.assertFalse((user_dir / "profile.json.new").exists())
            self.assertEqual(r.stderr, "")


class ManageSymlinkLogTest(unittest.TestCase):
    def test_symlinked_build_log_is_refused_without_truncating_target(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            home = base / "home"
            home.mkdir()
            bins = base / "bin"
            bins.mkdir()
            contrib = base / "contrib"
            contrib.mkdir()
            shutil.copy2(MANAGE, contrib / "manage")
            (contrib / "quickshell-capture-fix.patch").write_text("dummy\n", encoding="utf-8")
            write_exe(bins / "quickshell", "exit 0")
            write_exe(
                bins / "pacman",
                'echo "quickshell 1.0-1"\n'
                'echo "qt6-base 6.8.0-1"\n'
                'echo "qt6-declarative 6.8.0-1"\n'
                'echo "qt6-wayland 6.8.0-1"',
            )
            write_exe(bins / "git", "exit 1")
            state = home / ".local" / "state" / "quickshell-capture-fix"
            state.mkdir(parents=True)
            victim = base / "victim.txt"
            victim.write_text("KEEP-ME\n", encoding="utf-8")
            (state / "last-build.log").symlink_to(victim)
            env = {
                "HOME": str(home),
                "PATH": str(bins) + os.pathsep + "/usr/bin:/bin",
                "LANG": "C",
                "LC_ALL": "C",
            }
            r = subprocess.run(
                ["bash", str(contrib / "manage"), "refresh"],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP-ME\n")
            self.assertIn("symlink", r.stderr.lower())


class InstrumentWriteErrorTest(unittest.TestCase):
    def test_read_only_destination_is_a_clean_error_not_a_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "DockGlass.qml"
            original = "Timer { id: fboBurst; interval: 1 }\n"
            path.write_text(original, encoding="utf-8")
            path.chmod(0o444)
            r = subprocess.run(
                [sys.executable, "-I", "-B", str(INSTRUMENT), str(path)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("DockGlass.qml", r.stderr)
            self.assertEqual(path.read_text(encoding="utf-8"), original)


class BackendCliTest(unittest.TestCase):
    def test_missing_tree_argument_is_a_clean_usage_error(self) -> None:
        r = subprocess.run(
            [sys.executable, "-I", "-B", str(BACKEND)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("usage", r.stderr.lower())


class BuildDeptraceSymlinkCacheTest(unittest.TestCase):
    def test_symlinked_cached_shim_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            scripts = tmp / "root" / "scripts"
            (scripts / "deptrace").mkdir(parents=True)
            script = scripts / "build-deptrace.sh"
            shutil.copy2(BUILD_DEPTRACE, script)
            (scripts / "deptrace" / "deptrace.c").write_text("int x;\n", encoding="utf-8")
            bins = tmp / "bin"
            bins.mkdir()
            write_exe(
                bins / "gcc",
                'if [ "${1:-}" = "--version" ]; then echo "gcc (fake) 1.0"; exit 0; fi\n'
                'out="" prev=""\n'
                'for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done\n'
                'printf "fake-so\\n" > "$out"',
            )
            cache = tmp / "cache"
            env = {
                "PATH": str(bins) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(tmp),
                "MACSHELL_CACHE_DIR": str(cache),
                "LANG": "C",
                "LC_ALL": "C",
            }
            first = subprocess.run(
                ["bash", str(script)], env=env, capture_output=True, text=True, timeout=15
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            out_so = pathlib.Path(first.stdout.strip())
            self.assertTrue(out_so.is_file())
            out_so.unlink()
            victim = tmp / "victim.so"
            victim.write_text("VICTIM\n", encoding="utf-8")
            out_so.symlink_to(victim)
            second = subprocess.run(
                ["bash", str(script)], env=env, capture_output=True, text=True, timeout=15
            )
            self.assertNotEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertIn("symlink", second.stderr.lower())
            self.assertEqual(victim.read_text(encoding="utf-8"), "VICTIM\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
