"""Item 552 · R4-Wave 4: install.sh safe_dest hardening (R4-BUG-010) and atomic swap_tree (R4-BUG-011).

Every test uses a throwaway HOME / config tree with sentinel files. Nothing touches the real desktop,
~/.config/quickshell or any running shell.
"""

import getpass
import hashlib
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "install.sh"
BASE_PATH = "/usr/local/bin:/usr/bin:/bin"


def sh_quote(path):
    return "'" + str(path).replace("'", "'\\''") + "'"


def run(cmd, env, timeout=120):
    return subprocess.run(cmd, env=env, cwd=str(env.get("TEST_CWD") or ROOT),
                          capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          timeout=timeout)


def digests(home):
    names = ("KEEP_ME", ".config/KEEP_CFG", ".config/quickshell/KEEP_QS")
    result = {}
    for name in names:
        path = home / name
        result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


class InstallSafetyTest(unittest.TestCase):
    def sandbox(self):
        holder = tempfile.TemporaryDirectory(prefix="macshell-r4w4-")
        self.addCleanup(holder.cleanup)
        root = Path(holder.name)
        home = root / "home"
        stub_dir = root / "stub"
        tmp = root / "tmp"
        for d in (home, home / ".config" / "quickshell", stub_dir, tmp):
            d.mkdir(parents=True, exist_ok=True)
        # Sentinel files that rsync --delete would wipe if a bypass reached sync_files.
        (home / "KEEP_ME").write_text("home sentinel\n", encoding="utf-8")
        (home / ".config" / "KEEP_CFG").write_text("config sentinel\n", encoding="utf-8")
        (home / ".config" / "quickshell" / "KEEP_QS").write_text("quickshell sentinel\n", encoding="utf-8")
        env = {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local/share"),
            "XDG_STATE_HOME": str(home / ".local/state"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_RUNTIME_DIR": str(root / "runtime"),
            "TMPDIR": str(tmp),
            "PATH": BASE_PATH,
            "LANG": "C",
            "LC_ALL": "C",
            "TERM": "dumb",
            "TEST_CWD": str(root),
        }
        return root, home, stub_dir, tmp, env

    def run_safe_dest(self, env, value):
        harness = Path(env["TMPDIR"]) / "safe-dest-harness.sh"
        harness.write_text(
            "export MACSHELL_INSTALL_LIB_ONLY=1\n"
            "set --\n"
            f"source {sh_quote(INSTALL)}\n"
            "set +e\n"
            f"safe_dest {sh_quote(value)} MACSHELL_DEST\n"
            "rc=$?\nprintf 'RC=%s\\n' \"$rc\"\nexit \"$rc\"\n",
            encoding="utf-8",
        )
        return run(["bash", str(harness)], env)

    def bypass_inputs(self, home):
        return [
            str(home) + "//",
            str(home) + "/.",
            str(home / ".config") + "//",
            "//",
            "/usr//",
            str(home) + "/../" + getpass.getuser(),
            str(home / ".config/quickshell") + "//",
            str(home / ".config/quickshell") + "/.",
        ]

    def test_safe_dest_rejects_every_slash_dot_and_dotdot_bypass(self):
        _root, home, _stub, _tmp, env = self.sandbox()
        before = digests(home)
        for value in self.bypass_inputs(home):
            with self.subTest(value=value):
                proc = self.run_safe_dest(env, value)
                self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn("RC=1", proc.stdout, proc.stdout + proc.stderr)
                self.assertNotIn("RC=0", proc.stdout, proc.stdout + proc.stderr)
                self.assertEqual(digests(home), before, f"sentinel changed for {value}")

    def test_install_sh_end_to_end_rejects_bypass_and_keeps_sentinels(self):
        _root, home, _stub, _tmp, env = self.sandbox()
        before = digests(home)
        for value in self.bypass_inputs(home):
            with self.subTest(value=value):
                cmd_env = dict(env, MACSHELL_DEST=value)
                proc = run(["bash", str(INSTALL), "-y", "--no-deps", "--no-services", "--no-start",
                            "--no-verify", "--no-gui", "--no-lock", "--local", "--from-dir", str(ROOT)],
                           cmd_env, timeout=60)
                self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertEqual(digests(home), before, f"sentinel changed for {value}")
                self.assertFalse((home / ".config" / "quickshell" / "MacShell").exists())
                self.assertEqual((home / "KEEP_ME").read_text(encoding="utf-8"), "home sentinel\n")
                self.assertEqual((home / ".config" / "KEEP_CFG").read_text(encoding="utf-8"), "config sentinel\n")
                self.assertEqual((home / ".config" / "quickshell" / "KEEP_QS").read_text(encoding="utf-8"),
                                 "quickshell sentinel\n")

    def test_valid_quickshell_target_with_double_slash_is_accepted_and_normalized(self):
        _root, home, _stub, _tmp, env = self.sandbox()
        wanted = home / ".config" / "quickshell" / "macshell"
        proc = self.run_safe_dest(env, str(wanted) + "//")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("RC=0", proc.stdout, proc.stdout + proc.stderr)
        lines = [line for line in proc.stdout.splitlines() if not line.startswith("RC=")]
        self.assertEqual(lines, [str(wanted)], proc.stdout + proc.stderr)

    def test_swap_tree_never_leaves_a_missing_destination_under_a_reader(self):
        _root, home, _stub, _tmp, env = self.sandbox()
        dest = home / ".config" / "quickshell" / "macshell"
        dest.mkdir(parents=True)
        (dest / "shell.qml").write_text("old\n", encoding="utf-8")
        src = Path(env["TMPDIR"]) / "src"
        src.mkdir()
        harness = Path(env["TMPDIR"]) / "swap-loop.sh"
        harness.write_text(
            "export MACSHELL_INSTALL_LIB_ONLY=1\n"
            "set --\n"
            f"source {sh_quote(INSTALL)}\n"
            "set +e\n"
            f"DEST={sh_quote(str(dest))}\n"
            f"SRC={sh_quote(str(src))}\n"
            "have() { case \"$1\" in rsync) return 1 ;; *) command -v \"$1\" >/dev/null 2>&1 ;; esac; }\n"
            "for i in $(seq 1 80); do\n"
            "  printf 'generation-%s\\n' \"$i\" > \"$SRC/shell.qml\"\n"
            "  sync_files \"$SRC\" \"$DEST\" \"$NAME\" || exit 1\n"
            "done\n"
            "printf 'final='; cat \"$DEST/shell.qml\"\n",
            encoding="utf-8",
        )
        gaps = []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                if not os.path.isdir(dest):
                    gaps.append(time.monotonic())
                time.sleep(0.0002)

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        try:
            proc = run(["bash", str(harness)], env, timeout=120)
        finally:
            stop.set()
            thread.join(timeout=5)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("final=generation-80", proc.stdout)
        self.assertEqual(gaps, [], f"destination disappeared {len(gaps)} time(s)")
        leftovers = list(dest.parent.glob("*.macshell-old.*")) + list(dest.parent.glob("*.new.*"))
        self.assertEqual(leftovers, [])

    def test_source_uses_exchange_with_two_step_fallback(self):
        text = INSTALL.read_text(encoding="utf-8")
        start = text.index("swap_tree() {")
        body = text[start:text.index("\n}\n", start) + 3]
        self.assertIn("mv --exchange", body)
        self.assertIn('mv -T "$stage" "$dest"', body)
        self.assertIn("realpath -m --", text[text.index("safe_dest() {"):text.index("dir_path() {")])


if __name__ == "__main__":
    unittest.main()
