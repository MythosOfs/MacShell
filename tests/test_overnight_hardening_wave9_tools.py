"""Wave 9 audit fixes for previously untouched files under tools/, MacGreeter/ and hypr-macshell/.

All cases are isolated: local loopback sockets, temporary directories, stubbed binaries and a
sandboxed copy of the root installer script. No live desktop, compositor or session state is touched.
"""
from __future__ import annotations

import http.client
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from py_helpers import import_from

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools" / "shell-ai-tiny"
benchmark_cpu = import_from(TOOLS, "benchmark_cpu")
generate_data = import_from(TOOLS, "generate_data")

WALLPAPER = ROOT / "hypr-macshell" / "scripts" / "macshell-wallpaper.sh"
GREETER_APPLY = ROOT / "MacGreeter" / "macshell-greeter-apply"


class BenchmarkTimeoutTest(unittest.TestCase):
    def test_chat_timeout_applies_to_an_established_keepalive_connection(self):
        class SlowHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                time.sleep(0.35)
                body = b'{"choices":[{"message":{"content":"chat"}}]}'
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        conn.connect()
        self.addCleanup(conn.close)
        with self.assertRaises(TimeoutError):
            benchmark_cpu.chat(conn, "hallo", 8, timeout=0.1)


class WallpaperOptionInjectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.bin = self.base / "bin"
        self.work = self.base / "work"
        for d in (self.home, self.bin, self.work):
            d.mkdir(parents=True)
        self.calls = self.base / "awww.calls"
        self.stub("jq", 'case "$*" in *macdock/settings.json*) printf "%s\\n" "-h" ;; esac')
        self.stub("pgrep", "exit 0")
        self.stub("awww", f'printf "%s\\n" "$*" >> "{self.calls}"\nexit 0')
        script = self.home / ".config" / "hypr-macshell" / "scripts" / "macshell-setwall.sh"
        script.parent.mkdir(parents=True)
        script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        script.chmod(0o755)
        (self.work / "-h").write_text("image\n", encoding="utf-8")

    def stub(self, name, body):
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        p.chmod(0o755)

    def test_relative_wallpaper_path_beginning_with_dash_is_not_an_option(self):
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "LANG": "C", "LC_ALL": "C"}
        r = subprocess.run(["sh", str(WALLPAPER)], cwd=self.work, env=env,
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        img_calls = [line.split() for line in self.calls.read_text(encoding="utf-8").splitlines()
                     if line.startswith("img ")]
        self.assertEqual(len(img_calls), 1, self.calls.read_text(encoding="utf-8"))
        image = img_calls[0][1]
        self.assertFalse(image.startswith("-"), f"wallpaper path passed as an option: {img_calls[0]}")
        self.assertEqual((self.work / image).resolve(), (self.work / "-h").resolve())


class GreeterApplyFailureTest(unittest.TestCase):
    def _sandbox(self, fail_target: str = "", chown_body: str = "exit 0"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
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
        dm_dir.mkdir()
        for unit in ("sddm.service", "greetd.service"):
            (dm_dir / unit).write_text("[Unit]\n", encoding="utf-8")
        dm = dm_dir / "display-manager.service"
        dm.symlink_to(dm_dir / "sddm.service")
        self.assertIn("/etc/systemd/system/display-manager.service", text)
        text = text.replace("/etc/systemd/system/display-manager.service", str(dm))
        if fail_target == "APPLY":
            fail_target = str(paths["APPLY"])
        script = base / "macshell-greeter-apply"
        script.write_text(text, encoding="utf-8")
        script.chmod(0o755)
        stub_dir = base / "stub-bin"
        stub_dir.mkdir()
        paths["BIN"].parent.mkdir(parents=True)

        def stub(name, body):
            p = stub_dir / name
            p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
            p.chmod(0o755)

        stub("id", 'if [ "$1" = "-u" ]; then echo 0; else exit 0; fi')
        stub("systemctl", 'case "$1" in get-default) echo graphical.target ;; esac\nexit 0')
        for name in ("greetd", "pacman", "useradd", "qs", "Hyprland"):
            stub(name, "exit 0")
        stub("chown", chown_body)
        stub("install", 'last=""; prev=""\n'
                        'for a in "$@"; do prev="$last"; last="$a"; done\n'
                        'for a in "$@"; do [ "$a" = "-d" ] && { mkdir -p "$last"; exit 0; }; done\n'
                        f'if [ "$last" = "{fail_target}" ] || [ "$last" = "{fail_target}.macshell-new" ]; then exit 7; fi\n'
                        'if [ -n "$prev" ]; then mkdir -p "$(dirname "$last")"; cp -f "$prev" "$last"; fi\n'
                        'exit 0')
        env = {"PATH": f"{stub_dir}:/usr/bin:/bin", "HOME": str(base), "LANG": "C", "LC_ALL": "C"}
        return base, script, paths, env

    def _stage(self, base: Path):
        stage = base / "stage"
        (stage / "sys").mkdir(parents=True)
        (stage / "sys" / "shell.qml").write_text("// greeter\n", encoding="utf-8")
        (stage / "sys" / "run-greeter.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (stage / "macshell-greeter").write_text("#!/bin/sh\necho new-greeter\n", encoding="utf-8")
        return stage

    def test_failed_launcher_install_keeps_the_previous_launcher(self):
        base, script, paths, env = self._sandbox(fail_target="APPLY")
        paths["BIN"].write_text("#!/bin/sh\necho old-greeter\n", encoding="utf-8")
        stage = self._stage(base)
        r = subprocess.run(["sh", str(script), "install", str(stage), "leon"], env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(paths["BIN"].read_text(encoding="utf-8"), "#!/bin/sh\necho old-greeter\n",
                         "a failed APPLY install destroyed the previous greeter launcher")
        self.assertFalse(paths["SYS"].exists())

    def test_chown_failure_leaves_no_sys_new_directory(self):
        base, script, paths, env = self._sandbox(chown_body="exit 1")
        stage = self._stage(base)
        r = subprocess.run(["sh", str(script), "install", str(stage), "leon"], env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((base / "usr-local-share-macshell-greeter.new").exists(),
                         "the staged SYS.new tree leaked after a failed chown")
        self.assertFalse(paths["SYS"].exists())


class GenerateDataOutputDirsTest(unittest.TestCase):
    def test_nested_output_directories_are_created(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            out = base / "nested" / "train" / "seed.jsonl"
            prompts = base / "nested" / "prompts" / "teacher.jsonl"
            rc = generate_data.main(["generate_data.py", "--out", str(out),
                                     "--teacher-prompts", str(prompts)])
            self.assertEqual(rc, 0)
            self.assertTrue(out.is_file() and out.stat().st_size > 0)
            self.assertTrue(prompts.is_file() and prompts.stat().st_size > 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
