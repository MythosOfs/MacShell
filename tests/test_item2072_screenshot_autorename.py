"""Item 2072: automatic screenshot renaming after the default folder moved to <Pictures>/Screenshots."""
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "MacShell" / "assets" / "screenshot-search.py"
BAR = ROOT / "MacShell" / "MacBar.qml"


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def png_bytes():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\xff"))
            + chunk(b"IEND", b""))


class AutorenameRegressionTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.pictures = self.home / "Bilder"
        self.desktop = self.home / "Schreibtisch"
        self.desktop.mkdir(parents=True)
        (self.home / ".config").mkdir()
        (self.home / ".config" / "user-dirs.dirs").write_text(
            'XDG_PICTURES_DIR="$HOME/Bilder"\nXDG_DESKTOP_DIR="$HOME/Schreibtisch"\n', encoding="utf-8")
        self.stub("xdg-user-dir", f'case "$1" in DESKTOP) printf "%s\\n" "{self.desktop}";; '
                                  f'PICTURES) printf "%s\\n" "{self.pictures}";; esac')
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_CACHE_HOME": str(self.root / "cache"),
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "MACSHELL_SCREENSHOT_VISION_PORT": "0",
        }

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)

    def run_tool(self, *args, port="0"):
        env = {**self.env, "MACSHELL_SCREENSHOT_VISION_PORT": port}
        out = subprocess.check_output([sys.executable, str(SCRIPT), *args],
                                      env=env, text=True, timeout=120)
        return json.loads(out)

    def make_capture(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png_bytes())

    def serve_vision(self, label):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                body = json.dumps({"choices": [{"message": {
                    "content": json.dumps(label)}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        return server.server_address[1]

    def test_cold_systemd_socket_with_unreadable_proc_fd_is_owned(self):
        code = (
            "import ctypes, socket, sys, time\n"
            "ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)\n"
            "s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(1)\n"
            "print(s.getsockname()[1], flush=True)\n"
            "time.sleep(20)\n"
        )
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (proc.kill(), proc.wait(), proc.stdout.close()))
        port = int(proc.stdout.readline())
        mod = load_tool("item2072_hidden_fd")
        core = mod._core()
        core._PORT_OWNER_CACHE.clear()
        self.assertTrue(core._port_owned_by_current_uid(port))

    def test_listener_presence_does_not_connect_or_wake_service(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        listener.setblocking(False)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        mod = load_tool("item2072_passive")
        core = mod._core()
        self.assertTrue(core._listener_present(port))
        with self.assertRaises(BlockingIOError):
            listener.accept()

    def test_xdg_default_screenshots_folder_is_created_and_renamed(self):
        shots = self.pictures / "Screenshots"
        capture = shots / "Screenshot-2026-12-30_20-00-00.png"
        self.make_capture(capture)
        since = time.time_ns() // 1_000_000 - 2000
        port = self.serve_vision({
            "app": "MacShell",
            "title": "Screenshot Settings Autorename",
            "description": "Settings panel for automatic screenshot names",
            "tags": ["settings", "screenshot"],
        })
        result = self.run_tool("index", "--rename-since-ms", str(since), port=str(port))
        renamed = shots / "Screenshot-2026-12-30_20-00-00 -- macshell-settings-autorename.png"
        self.assertEqual(result["vision"], "on")
        self.assertGreaterEqual(result["described"], 1)
        self.assertFalse(capture.exists())
        self.assertTrue(renamed.is_file(), list(shots.iterdir()))
        hits = self.run_tool("search", "--", "settings autorename")
        self.assertIn(renamed, [Path(hit["path"]) for hit in hits])

    def test_missing_xdg_screenshots_folder_is_watched_for_new_captures(self):
        self.assertFalse((self.pictures / "Screenshots").exists())
        code = (
            "import importlib.util, json, sys\n"
            "spec = importlib.util.spec_from_file_location('ss', sys.argv[1])\n"
            "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)\n"
            "core = mod._core()\n"
            "state = core._make_inotify_state('probe', '')\n"
            "try:\n"
            "    print(json.dumps({'exists': core.default_screenshot_folder().is_dir(),\n"
            "                      'watches': sorted(state['watches'].values())}))\n"
            "finally:\n"
            "    core._close_all_inotify_states()\n"
        )
        out = subprocess.check_output([sys.executable, "-c", code, str(SCRIPT)],
                                      env=self.env, text=True, timeout=30)
        data = json.loads(out)
        self.assertTrue(data["exists"])
        self.assertIn(str((self.pictures / "Screenshots").resolve()), data["watches"])

    def test_unreachable_vision_keeps_timestamp_name_and_indexes_ocr(self):
        shots = self.pictures / "Screenshots"
        capture = shots / "Screenshot-2026-12-30_20-00-01.png"
        self.make_capture(capture)
        since = time.time_ns() // 1_000_000 - 2000
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        result = self.run_tool("index", "--rename-since-ms", str(since), port=str(port))
        self.assertEqual(result["vision"], "unavailable")
        self.assertTrue(capture.is_file())
        self.assertEqual(sorted(p.name for p in shots.iterdir()), [capture.name])

    def test_capture_slug_quality_and_collision(self):
        mod = load_tool("item2072_slug")
        core = mod._core()
        self.assertEqual(
            core.capture_slug("Screenshot Screenshot 2026-12-30 20:00:00 Offline Search Index"),
            "offline-search-index")
        self.assertEqual(core.capture_slug("Übung: naïve café & 42 Dinge"),
                         "übung-naïve-café-dinge")
        long_slug = core.capture_slug(
            "MacShell screenshot settings panel for keyboard shortcut customization options")
        self.assertLessEqual(len(long_slug), 48)
        self.assertFalse(long_slug.endswith("-"))
        self.assertNotIn("--", long_slug)
        self.assertTrue(long_slug.startswith("macshell-settings-panel-for-keyboard"))

        shots = self.pictures / "Screenshots"
        capture = shots / "Screenshot-2026-12-30_20-00-02.png"
        self.make_capture(capture)
        since = time.time_ns() // 1_000_000 - 2000
        port = self.serve_vision({
            "app": "GitHub", "title": "Collision Page",
            "description": "A page", "tags": ["page"]})
        occupied = shots / "Screenshot-2026-12-30_20-00-02 -- github-collision-page.png"
        shots.mkdir(parents=True, exist_ok=True)
        occupied.write_bytes(b"EXISTING")
        self.run_tool("index", "--rename-since-ms", str(since), port=str(port))
        self.assertTrue(occupied.is_file())
        self.assertEqual(occupied.read_bytes(), b"EXISTING")
        self.assertTrue((shots / "Screenshot-2026-12-30_20-00-02 -- github-collision-page-2.png").is_file())

    def test_autorename_runs_without_search_and_resets_future_since(self):
        text = BAR.read_text(encoding="utf-8")
        self.assertRegex(text, r"root\.screenshotSearchEnabled \|\| root\.screenshotAutoRename")
        start = text.index("function updateScreenshotRenameSince()")
        end = text.index("\n    }", start) + len("\n    }")
        function = text[start:end]
        js = (
            "const vm = require('vm');\n"
            "const ctx = vm.createContext({ Date: { now: () => 5000 } });\n"
            "vm.runInContext(" + json.dumps(
                "var root = { settingsReady: true, screenshotSearchEnabled: false, "
                "screenshotAutoRename: true, screenshotRenameSince: 0 }; " + function) + ", ctx);\n"
            "vm.runInContext('updateScreenshotRenameSince()', ctx);\n"
            "const stamped = ctx.root.screenshotRenameSince;\n"
            "vm.runInContext('root.screenshotRenameSince = 999999999; updateScreenshotRenameSince()', ctx);\n"
            "const future = ctx.root.screenshotRenameSince;\n"
            "vm.runInContext('root.screenshotRenameSince = 4000; updateScreenshotRenameSince()', ctx);\n"
            "const kept = ctx.root.screenshotRenameSince;\n"
            "console.log(JSON.stringify({ stamped, future, kept }));\n"
        )
        out = subprocess.check_output(["node", "-e", js], text=True, timeout=30)
        data = json.loads(out)
        self.assertEqual(data, {"stamped": 5000, "future": 5000, "kept": 4000})


if __name__ == "__main__":
    unittest.main()
