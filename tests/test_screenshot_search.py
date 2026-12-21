import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "MacShell" / "assets" / "screenshot-search.py"
SHOT_BACKEND = Path(__file__).resolve().parents[1] / "MacShell" / "MacBarScreenshotBackend.qml"


def extract_shot_finish_script():
    text = SHOT_BACKEND.read_text(encoding="utf-8")
    marker = "readonly property string shotFinishScript: ["
    start = text.index(marker) + len(marker) - 1
    end = text.index('].join("\\n")', start) + 1
    return "\n".join(json.loads(text[start:end]))


@unittest.skipUnless(shutil.which("magick"), "requires ImageMagick")
class ScreenshotSearchTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.desktop = self.home / "Desktop"
        self.desktop.mkdir()
        self.folder = self.home / "Pictures" / "Screenshots"
        self.folder.mkdir(parents=True)
        self.env = {**os.environ, "HOME": str(self.home),
                    "XDG_CONFIG_HOME": str(self.home / ".config"),
                    "XDG_CACHE_HOME": str(self.home / ".cache"),
                    "MACSHELL_SCREENSHOT_VISION_PORT": "0"}

    def run_tool(self, *args, port="0", extra_env=None):
        env = {**self.env, "MACSHELL_SCREENSHOT_VISION_PORT": port}
        if extra_env:
            env.update(extra_env)
        result = subprocess.check_output([sys.executable, str(SCRIPT), *args],
                                         env=env, text=True, timeout=120)
        return json.loads(result)

    def paths(self, query):
        return [Path(hit["path"]) for hit in self.run_tool("search", "--", query)]

    def write_text_capture(self, path, text):
        subprocess.run(["magick", "-size", "1000x240", "xc:white", "-font", "DejaVu-Sans",
                        "-pointsize", "52", "-fill", "black", "-gravity", "center",
                        "-annotate", "+0+0", text, str(path)], check=True)

    def serve_vision(self, replies, received, prompts=None):
        class VisionHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.assert_request()
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                content_parts = payload["messages"][0]["content"]
                if prompts is not None:
                    prompts.append(content_parts[0]["text"])
                image = content_parts[1]["image_url"]["url"]
                received.append(base64.b64decode(image.split(",", 1)[1]))
                code, content = next(replies)
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"choices": [{"message": {
                    "content": json.dumps(content)}}]}).encode())

            def assert_request(self):
                if self.path != "/v1/chat/completions":
                    raise ValueError(self.path)

            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), VisionHandler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return str(server.server_port)

    def test_oversized_capture_cannot_block_the_next_image(self):
        good = self.folder / "diagram.png"
        large = self.folder / "large.png"
        self.write_text_capture(good, "Safe capture")
        subprocess.run(["magick", "-size", "5120x2880", "xc:steelblue", str(large)], check=True)
        received = []
        port = self.serve_vision(iter([(400, {}), (200, {"title": "Queued compass",
            "description": "A diagram", "tags": ["compass"]})]), received)
        self.run_tool("index", port=port)
        self.assertEqual(self.paths("#compass"), [good])
        self.assertEqual(len(received), 2)
        dimensions = subprocess.check_output(["magick", "identify", "-format", "%w,%h", "-"],
                                             input=received[0]).decode()
        self.assertLessEqual(max(map(int, dimensions.split(","))), 1440)

    def test_new_capture_gets_a_unique_title_without_touching_existing_files(self):
        old = self.desktop / "Screenshot-2026-11-22_16-10-00.png"
        new = self.desktop / "Screenshot-2026-11-22_16-20-00.png"
        occupied = self.desktop / "Screenshot-2026-11-22_16-20-00 -- clear-dashboard.png"
        self.write_text_capture(old, "Old capture")
        self.write_text_capture(occupied, "Existing filename")
        original_occupied = occupied.read_bytes()
        self.write_text_capture(new, "New capture")
        before = time.time_ns() // 1_000_000
        for path, offset in ((old, -2000), (new, 2000)):
            stamp = (before + offset) * 1_000_000
            os.utime(path, ns=(stamp, stamp))
        original_image = new.read_bytes()
        label = {"title": "../Clear Dashboard 9274", "description": "A dashboard", "tags": ["dashboard"]}
        received = []
        port = self.serve_vision(iter([(200, label)] * 3), received)
        self.run_tool("index", "--rename-since-ms", str(before), port=port)
        renamed = self.desktop / "Screenshot-2026-11-22_16-20-00 -- clear-dashboard-2.png"
        self.assertFalse(new.exists())
        self.assertTrue(old.is_file())
        self.assertEqual(occupied.read_bytes(), original_occupied)
        self.assertEqual(renamed.read_bytes(), original_image)
        self.assertIn(renamed, self.paths("#dashboard"))
        self.run_tool("index", "--rename-since-ms", str(before), port=port)
        self.assertIn(renamed, self.paths("#dashboard"))
        self.assertEqual(len(received), 3)

    def test_capture_name_starts_with_the_visible_app(self):
        captures = [self.desktop / f"Screenshot-2026-12-06_19-0{n}-00.png" for n in range(3)]
        before = time.time_ns() // 1_000_000
        for path in captures:
            self.write_text_capture(path, path.name)
            stamp = (before + 2000) * 1_000_000
            os.utime(path, ns=(stamp, stamp))
        labels = [{"app": "GitHub", "title": "Error page"}, {"app": "GitHub", "title": "GitHub error page"},
                  {"app": "", "title": "Foggy trees"}]
        port = self.serve_vision(iter((200, {**label, "description": "A capture", "tags": ["capture"]})
                                      for label in labels), [])
        self.run_tool("index", "--rename-since-ms", str(before), port=port)
        names = sorted(path.name.split(" -- ")[1] for path in self.desktop.iterdir())
        self.assertEqual(names, ["foggy-trees.png", "github-error-page.png", "github-error-page.png"])

    def _xattrs_supported(self):
        probe = self.home / ".xattr-probe"
        probe.write_bytes(b"")
        try:
            os.setxattr(probe, "user.macshell.window_class", b"probe")
            return True
        except OSError:
            return False
        finally:
            probe.unlink(missing_ok=True)

    def test_window_xattrs_drive_app_and_browser_website_prefixes(self):
        if not self._xattrs_supported():
            self.skipTest("filesystem does not support user xattrs")
        cases = [
            ("helium", "Breaking news / X — Helium", {"app": "WrongApp", "title": "dark timeline"}, "twitter-dark-timeline.png"),
            ("firefox", "Pull requests · MythosOfs/MacShell · GitHub — Mozilla Firefox",
             {"app": "Firefox", "title": "open pull requests"}, "github-open-pull-requests.png"),
            ("brave-browser", "Why GitHub changed everything - YouTube - Brave",
             {"app": "GitHub", "title": "video player"}, "youtube-video-player.png"),
            ("chromium", "Server Status | Hetzner — Chromium",
             {"app": "Chrome", "title": "status table"}, "hetzner-status-table.png"),
            ("helium", "", {"app": "WrongApp", "title": "blank page"}, "helium-blank-page.png"),
            ("com.discord.libdiscord", "Friends - Discord",
             {"app": "Slack", "title": "friends list"}, "discord-friends-list.png"),
        ]
        before = time.time_ns() // 1_000_000
        # Newest files are processed first (ORDER BY modified DESC), so stamp in reverse order.
        for idx, (win_class, win_title, _, _) in enumerate(cases):
            shot = self.desktop / f"Screenshot-2026-12-06_20-0{idx}-00.png"
            self.write_text_capture(shot, f"Case {idx}")
            if win_class:
                os.setxattr(shot, "user.macshell.window_class", win_class.encode("utf-8"))
            if win_title:
                os.setxattr(shot, "user.macshell.window_title", win_title.encode("utf-8"))
            stamp = (before + (len(cases) - idx) * 2000) * 1_000_000
            os.utime(shot, ns=(stamp, stamp))
        prompts = []
        port = self.serve_vision(
            iter((200, {**reply, "description": "A screenshot", "tags": ["shot"]}) for _, _, reply, _ in cases),
            [],
            prompts=prompts,
        )
        self.run_tool("index", "--rename-since-ms", str(before), port=port)
        got = {path.name.split(" -- ")[0]: path.name.split(" -- ")[1] for path in self.desktop.iterdir()}
        for idx, (_, _, _, expected) in enumerate(cases):
            self.assertEqual(got[f"Screenshot-2026-12-06_20-0{idx}-00"], expected)
        self.assertEqual(len(prompts), len(cases))
        for prompt in prompts:
            self.assertNotIn('"app":', prompt)

    def test_window_xattrs_unknown_class_empty_title_and_missing_fallback(self):
        if not self._xattrs_supported():
            self.skipTest("filesystem does not support user xattrs")
        cases = [
            ("org.acme.MysteryTool", "", {"app": "Ignored", "title": "settings panel"}, "mysterytool-settings-panel.png", False),
            ("custom-tool-2.10", "", {"app": "Ignored", "title": "export dialog"}, "custom-tool-export-dialog.png", False),
            ("", "", {"app": "GitHub", "title": "error page"}, "github-error-page.png", True),
            (None, None, {"app": "", "title": "foggy hills"}, "foggy-hills.png", True),
        ]
        before = time.time_ns() // 1_000_000
        for idx, (win_class, win_title, _, _, _) in enumerate(cases):
            shot = self.desktop / f"Screenshot-2026-12-06_20-1{idx}-00.png"
            self.write_text_capture(shot, f"Fallback {idx}")
            if win_class is not None:
                os.setxattr(shot, "user.macshell.window_class", win_class.encode("utf-8"))
            if win_title is not None:
                os.setxattr(shot, "user.macshell.window_title", win_title.encode("utf-8"))
            stamp = (before + (len(cases) - idx) * 2000) * 1_000_000
            os.utime(shot, ns=(stamp, stamp))
        prompts = []
        port = self.serve_vision(
            iter((200, {**reply, "description": "A capture", "tags": ["capture"]}) for _, _, reply, _, _ in cases),
            [],
            prompts=prompts,
        )
        self.run_tool("index", "--rename-since-ms", str(before), port=port)
        got = {path.name.split(" -- ")[0]: path.name.split(" -- ")[1] for path in self.desktop.iterdir()}
        for idx, (_, _, _, expected, expect_app_prompt) in enumerate(cases):
            self.assertEqual(got[f"Screenshot-2026-12-06_20-1{idx}-00"], expected)
            if expect_app_prompt:
                self.assertIn('"app":', prompts[idx])
            else:
                self.assertNotIn('"app":', prompts[idx])

    def test_filesystem_without_xattr_support_still_indexes_and_tags_safely(self):
        site_dir = self.home / "no_xattr_site"
        site_dir.mkdir()
        (site_dir / "sitecustomize.py").write_text(
            "import errno, os\n"
            "def _unsupported(*args, **kwargs):\n"
            "    raise OSError(errno.EOPNOTSUPP, 'Operation not supported')\n"
            "os.getxattr = _unsupported\n"
            "os.setxattr = _unsupported\n",
            encoding="utf-8",
        )
        fake_bin = self.home / "fake_bin"
        fake_bin.mkdir()
        hyprctl = fake_bin / "hyprctl"
        hyprctl.write_text(
            "#!/bin/sh\n"
            "printf '{\"address\":\"0x1\",\"class\":\"helium\",\"title\":\"GitHub - Helium\"}\\n'\n",
            encoding="utf-8",
        )
        hyprctl.chmod(0o755)

        shot = self.desktop / "Screenshot-2026-12-06_20-20-00.png"
        self.write_text_capture(shot, "No xattr fs")
        before = time.time_ns() // 1_000_000
        stamp = (before + 2000) * 1_000_000
        os.utime(shot, ns=(stamp, stamp))
        extra_env = {
            "PYTHONPATH": str(site_dir),
            "PATH": f"{fake_bin}:{self.env['PATH']}",
        }
        # Tagging must exit 0 and not corrupt the image when setxattr raises EOPNOTSUPP.
        tag_res = subprocess.run(
            [sys.executable, str(SCRIPT), "tag", "--", str(shot), "screen"],
            env={**self.env, **extra_env}, capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(tag_res.returncode, 0, tag_res.stderr)

        port = self.serve_vision(
            iter([(200, {"app": "GitHub", "title": "error page", "description": "A page", "tags": ["page"]})]),
            [],
        )
        self.run_tool("index", "--rename-since-ms", str(before), port=port, extra_env=extra_env)
        renamed = self.desktop / "Screenshot-2026-12-06_20-20-00 -- github-error-page.png"
        self.assertTrue(renamed.is_file())

    def test_tag_subcommand_resolves_region_window_and_screen_modes(self):
        if not self._xattrs_supported():
            self.skipTest("filesystem does not support user xattrs")
        fake_bin = self.home / "hypr_bin"
        fake_bin.mkdir()
        hyprctl = fake_bin / "hyprctl"
        hyprctl.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            "cmd = sys.argv[-1]\n"
            "if cmd == 'monitors':\n"
            "    print(json.dumps([\n"
            "        {'name': 'DP-1', 'x': 0, 'y': 0, 'width': 2560, 'height': 1440, 'scale': 1,\n"
            "         'activeWorkspace': {'id': 1}, 'specialWorkspace': {'id': 0}},\n"
            "        {'name': 'DP-2', 'x': 2560, 'y': 0, 'width': 2560, 'height': 1440, 'scale': 1,\n"
            "         'activeWorkspace': {'id': 2}, 'specialWorkspace': {'id': 0}},\n"
            "    ]))\n"
            "elif cmd == 'clients':\n"
            "    print(json.dumps([\n"
            "        {'address': '0x1', 'mapped': True, 'hidden': False, 'visible': True, 'floating': False,\n"
            "         'focusHistoryID': 2, 'workspace': {'id': 2}, 'at': [2560, 0], 'size': [2560, 1440],\n"
            "         'class': 'kitty', 'title': 'shell'},\n"
            "        {'address': '0x2', 'mapped': True, 'hidden': False, 'visible': True, 'floating': True,\n"
            "         'focusHistoryID': 1, 'workspace': {'id': 2}, 'at': [2800, 100], 'size': [1200, 900],\n"
            "         'class': 'helium', 'title': 'Home / X — Helium'},\n"
            "        {'address': '0x3', 'mapped': True, 'hidden': False, 'visible': True, 'floating': True,\n"
            "         'focusHistoryID': 0, 'workspace': {'id': 9}, 'at': [2800, 100], 'size': [1200, 900],\n"
            "         'class': 'wrong-ws', 'title': 'Inactive WS'},\n"
            "    ]))\n"
            "elif cmd == 'activewindow':\n"
            "    print(json.dumps({'address': '0x9', 'class': 'orca', 'title': 'Orca'}))\n",
            encoding="utf-8",
        )
        hyprctl.chmod(0o755)
        env = {**self.env, "PATH": f"{fake_bin}:{self.env['PATH']}"}

        region_shot = self.desktop / "Screenshot-2026-12-06_20-30-00.png"
        window_shot = self.desktop / "Screenshot-2026-12-06_20-31-00.png"
        screen_shot = self.desktop / "Screenshot-2026-12-06_20-32-00.png"
        for shot in (region_shot, window_shot, screen_shot):
            shot.write_bytes(b"png")

        # Region midpoint on DP-2 at local (600, 400) -> global (3160, 400): floating helium beats tiled kitty & inactive ws 9
        subprocess.run([sys.executable, str(SCRIPT), "tag", "--", str(region_shot), "region", "DP-2", "600", "400"],
                       env=env, check=True, timeout=30)
        self.assertEqual(os.getxattr(region_shot, "user.macshell.window_class"), b"helium")
        self.assertEqual(os.getxattr(region_shot, "user.macshell.window_title").decode("utf-8"), "Home / X — Helium")

        # Window mode refreshes live title via address
        subprocess.run([sys.executable, str(SCRIPT), "tag", "--", str(window_shot), "window", "0x2", "helium", "Stale"],
                       env=env, check=True, timeout=30)
        self.assertEqual(os.getxattr(window_shot, "user.macshell.window_class"), b"helium")
        self.assertEqual(os.getxattr(window_shot, "user.macshell.window_title").decode("utf-8"), "Home / X — Helium")

        # Screen mode uses activewindow
        subprocess.run([sys.executable, str(SCRIPT), "tag", "--", str(screen_shot), "screen"],
                       env=env, check=True, timeout=30)
        self.assertEqual(os.getxattr(screen_shot, "user.macshell.window_class"), b"orca")
        self.assertEqual(os.getxattr(screen_shot, "user.macshell.window_title"), b"Orca")

    @unittest.skipUnless(shutil.which("tesseract"), "requires Tesseract and English language data")
    def test_finds_text_in_original_and_reindexes_changed_file(self):
        shot = self.desktop / "Screenshot-2026-11-22_16-25-00.png"
        self.write_text_capture(shot, "Rare Quartz Token 7425")
        shutil.copyfile(shot, self.desktop / "personal-photo.png")
        (self.folder / "linked.png").symlink_to(shot)
        self.assertEqual(self.paths("quartz 7425"), [])
        self.run_tool("index")
        self.assertEqual(self.paths("quartz 7425"), [shot])
        self.assertEqual(self.paths(""), [shot])
        self.write_text_capture(shot, "Marine Compass 9331")
        self.run_tool("index")
        self.assertEqual(self.paths("quartz 7425"), [])
        self.assertEqual(self.paths("compass 9331"), [shot])
        shot.unlink()
        self.assertEqual(self.paths("compass 9331"), [])
        self.run_tool("index")
        self.assertEqual(self.paths(""), [])

    def test_finds_new_capture_in_a_configured_folder(self):
        custom = self.home / "My Captures"
        custom.mkdir()
        self.run_tool("index", "--folder", str(custom))
        shot = custom / "window-picker.png"
        self.write_text_capture(shot, "Window picker")
        self.run_tool("index", "--folder", str(custom))
        self.assertEqual(self.paths("window"), [shot])
        self.run_tool("index")
        self.assertEqual(self.paths("window"), [])

    @unittest.skipUnless(os.environ.get("MACSHELL_TEST_VISION_PORT"), "requires a local vision server")
    def test_finds_visual_content_in_an_image_without_text(self):
        shot = self.folder / "mystery.png"
        subprocess.run(["magick", "-size", "800x500", "xc:white", "-stroke", "#086aff",
                        "-strokewidth", "20", "-fill", "none", "-draw",
                        "polyline 72,410 175,270 280,348 455,180 610,230 730,75",
                        "-stroke", "black", "-strokewidth", "4", "-draw",
                        "polyline 55,65 55,430 750,430", str(shot)], check=True)
        self.run_tool("index")
        self.assertEqual(self.paths("blauer graph"), [])
        self.run_tool("index", port=os.environ["MACSHELL_TEST_VISION_PORT"])
        self.assertEqual(self.paths("blauer graph"), [shot])
        hit, = self.run_tool("search", "blauer graph")
        self.assertTrue(hit["title"] and hit["description"] and hit["tags"])
        self.assertEqual(self.paths("#" + hit["tags"][0].split()[0]), [shot])


class ShotFinishScriptTest(unittest.TestCase):
    PAYLOAD = b"\x89PNG\r\n\x1a\nfake-capture-bytes"

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.clip = self.root / "clipboard.png"
        self.notify = self.root / "notify.log"
        self.real_mv = shutil.which("mv") or "/usr/bin/mv"

        self.stub("wl-copy", f'cat > "{self.clip}"')
        self.stub("notify-send", f'printf "%s\\n" "$*" >> "{self.notify}"')
        self.stub("xdg-user-dir", f'printf "%s\\n" "{self.home / "Desktop"}"')
        self.stub("hyprctl", 'printf \'{"address":"0x1","class":"helium","title":"Home / X — Helium"}\\n\'')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def _xattrs_supported(self):
        probe = self.root / ".xattr-probe"
        probe.write_bytes(b"")
        try:
            os.setxattr(probe, "user.macshell.window_class", b"probe")
            return True
        except OSError:
            return False
        finally:
            probe.unlink(missing_ok=True)

    def run_shot(self, dest_dir, tmp_path, *, save="1", clip="1", notify="1",
                 geom="@", desktop="0", ss="", wm="", wa="", wb="", wc=""):
        script = extract_shot_finish_script()
        env = {
            **os.environ,
            "HOME": str(self.home),
            "PATH": f"{self.bin}:{os.environ['PATH']}",
        }
        return subprocess.run(
            ["sh", "-c", script, "sh", str(dest_dir), save, clip, notify,
             str(tmp_path), geom, desktop, ss, wm, wa, wb, wc],
            env=env, capture_output=True, text=True, timeout=30, check=False,
        )

    def saved_path(self, stdout):
        for line in stdout.splitlines():
            if line.startswith("SAVED:"):
                return Path(line.split("SAVED:", 1)[1])
        return None

    def test_second_mv_failure_preserves_staged_capture_and_reports_real_path(self):
        dest = self.home / "Shots"
        dest.mkdir()
        tmp = self.root / "macshot-out-1.png"
        tmp.write_bytes(self.PAYLOAD)
        counter = self.root / "mv-count"
        self.stub(
            "mv",
            f'c=0; [ -f "{counter}" ] && read -r c < "{counter}"\n'
            f'c=$((c + 1)); printf "%s\\n" "$c" > "{counter}"\n'
            f'[ "$c" -eq 2 ] && exit 1\n'
            f'exec "{self.real_mv}" "$@"',
        )

        res = self.run_shot(dest, tmp, ss=str(SCRIPT), wm="screen")
        remaining = [p for p in dest.iterdir() if p.is_file()]
        self.assertTrue(remaining or tmp.is_file(), "capture was deleted when second mv failed")
        saved = self.saved_path(res.stdout)
        self.assertIsNotNone(saved, f"missing SAVED: line (rc={res.returncode}, out={res.stdout!r}, err={res.stderr!r})")
        self.assertTrue(saved.is_file(), f"reported SAVED path does not exist: {saved}")
        self.assertEqual(saved.parent, dest)
        self.assertEqual(saved.read_bytes(), self.PAYLOAD)
        self.assertEqual(self.clip.read_bytes(), self.PAYLOAD)
        self.assertIn(str(saved), self.notify.read_text(encoding="utf-8"))
        if self._xattrs_supported():
            self.assertEqual(os.getxattr(saved, "user.macshell.window_class"), b"helium")

    def test_first_mv_failure_via_wrapper_preserves_tmp_capture_and_reports_real_path(self):
        dest = self.home / "Shots"
        dest.mkdir()
        tmp = self.root / "macshot-out-2.png"
        tmp.write_bytes(self.PAYLOAD)
        self.stub("mv", "exit 1")

        res = self.run_shot(dest, tmp)
        saved = self.saved_path(res.stdout)
        self.assertEqual(saved, tmp, f"expected SAVED:{tmp} (rc={res.returncode}, out={res.stdout!r}, err={res.stderr!r})")
        self.assertTrue(tmp.is_file())
        self.assertEqual(tmp.read_bytes(), self.PAYLOAD)
        self.assertEqual(self.clip.read_bytes(), self.PAYLOAD)

    def test_readonly_destination_preserves_tmp_capture_and_reports_real_path(self):
        dest = self.home / "ReadOnlyShots"
        dest.mkdir()
        dest.chmod(0o555)
        self.addCleanup(lambda: dest.chmod(0o755))
        tmp = self.root / "macshot-out-ro.png"
        tmp.write_bytes(self.PAYLOAD)

        res = self.run_shot(dest, tmp)
        saved = self.saved_path(res.stdout)
        self.assertEqual(saved, tmp, f"expected SAVED:{tmp} (rc={res.returncode}, out={res.stdout!r}, err={res.stderr!r})")
        self.assertTrue(tmp.is_file())
        self.assertEqual(tmp.read_bytes(), self.PAYLOAD)
        self.assertEqual(self.clip.read_bytes(), self.PAYLOAD)

    def test_mkdir_failure_preserves_tmp_capture_and_reports_real_path(self):
        blocker = self.home / "NotADir"
        blocker.write_text("file blocking mkdir", encoding="utf-8")
        dest = blocker / "sub"
        tmp = self.root / "macshot-out-3.png"
        tmp.write_bytes(self.PAYLOAD)

        res = self.run_shot(dest, tmp)
        saved = self.saved_path(res.stdout)
        self.assertEqual(saved, tmp, f"expected SAVED:{tmp} (rc={res.returncode}, out={res.stdout!r}, err={res.stderr!r})")
        self.assertTrue(tmp.is_file())
        self.assertEqual(tmp.read_bytes(), self.PAYLOAD)

    def test_second_mv_failure_with_existing_target_reports_stage_not_old_target(self):
        dest = self.home / "Shots"
        dest.mkdir()
        self.stub("date", 'printf "2026-12-06_20-00-00\\n"')
        existing = dest / "Screenshot-2026-12-06_20-00-00.png"
        existing.write_bytes(b"OLD_CAPTURE")
        tmp = self.root / "macshot-out-4.png"
        tmp.write_bytes(self.PAYLOAD)
        counter = self.root / "mv-count-4"
        self.stub(
            "mv",
            f'c=0; [ -f "{counter}" ] && read -r c < "{counter}"\n'
            f'c=$((c + 1)); printf "%s\\n" "$c" > "{counter}"\n'
            f'[ "$c" -eq 2 ] && exit 1\n'
            f'exec "{self.real_mv}" "$@"',
        )

        res = self.run_shot(dest, tmp)
        saved = self.saved_path(res.stdout)
        self.assertIsNotNone(saved, f"missing SAVED: line (rc={res.returncode}, out={res.stdout!r})")
        self.assertNotEqual(saved, existing)
        self.assertTrue(saved.is_file())
        self.assertEqual(saved.read_bytes(), self.PAYLOAD)
        self.assertEqual(existing.read_bytes(), b"OLD_CAPTURE")

    def test_save_happy_path_moves_tags_and_removes_stage(self):
        dest = self.home / "Shots"
        tmp = self.root / "macshot-out-ok.png"
        tmp.write_bytes(self.PAYLOAD)

        res = self.run_shot(dest, tmp, ss=str(SCRIPT), wm="screen")
        self.assertEqual(res.returncode, 0, res.stderr)
        saved = self.saved_path(res.stdout)
        self.assertIsNotNone(saved)
        self.assertEqual(saved.parent, dest)
        self.assertTrue(saved.name.startswith("Screenshot-"))
        self.assertTrue(saved.name.endswith(".png"))
        self.assertEqual(saved.read_bytes(), self.PAYLOAD)
        self.assertFalse(tmp.exists())
        self.assertEqual(list(dest.glob(".macshot-*.part")), [])
        self.assertEqual(self.clip.read_bytes(), self.PAYLOAD)
        if self._xattrs_supported():
            self.assertEqual(os.getxattr(saved, "user.macshell.window_class"), b"helium")

    def test_clipboard_only_removes_tmp_only_when_copy_succeeds(self):
        tmp_ok = self.root / "macshot-clip-ok.png"
        tmp_ok.write_bytes(self.PAYLOAD)
        res_ok = self.run_shot(self.home / "Unused", tmp_ok, save="0", clip="1")
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        self.assertIsNone(self.saved_path(res_ok.stdout))
        self.assertFalse(tmp_ok.exists())
        self.assertEqual(self.clip.read_bytes(), self.PAYLOAD)

        self.stub("wl-copy", "exit 1")
        tmp_fail = self.root / "macshot-clip-fail.png"
        tmp_fail.write_bytes(self.PAYLOAD)
        res_fail = self.run_shot(self.home / "Unused", tmp_fail, save="0", clip="1")
        self.assertEqual(self.saved_path(res_fail.stdout), tmp_fail)
        self.assertTrue(tmp_fail.is_file())
        self.assertEqual(tmp_fail.read_bytes(), self.PAYLOAD)


class IndexGateDesktopTest(unittest.TestCase):
    """MAC-035: the index gate looks at the same Desktop folder as the indexer (~/Desktop without user-dirs.dirs)."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        (self.home / "Desktop").mkdir()
        self.env = {**os.environ, "HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"),
                    "XDG_CACHE_HOME": str(self.home / ".cache")}

    def signature(self):
        code = ("import importlib.util, sys\n"
                "spec = importlib.util.spec_from_file_location('gate', sys.argv[1])\n"
                "gate = importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)\n"
                "print(gate.signature(sys.argv[2], ''))\n")
        gate = SCRIPT.with_name("screenshot-index-check.py")
        return subprocess.check_output([sys.executable, "-I", "-B", "-c", code, str(gate), str(self.home)],
                                       env=self.env, text=True, timeout=30)

    def test_desktop_fallback_without_user_dirs(self):
        before = self.signature()
        shot = self.home / "Desktop" / "Screenshot-2026-12-09.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n")
        after = self.signature()
        self.assertNotEqual(before, after)
        self.assertIn(str(shot), after)

    def test_desktop_entry_pointing_at_home_means_desktop(self):
        cfg = self.home / ".config"
        cfg.mkdir()
        (cfg / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/"\n')
        shot = self.home / "Desktop" / "screenshot-a.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.assertIn(str(shot), self.signature())

    def test_configured_desktop_is_used(self):
        cfg = self.home / ".config"
        cfg.mkdir()
        (self.home / "Schreibtisch").mkdir()
        (cfg / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Schreibtisch"\n')
        shot = self.home / "Schreibtisch" / "Screenshot-b.png"
        shot.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.assertIn(str(shot), self.signature())


class PickWindowFullscreenBitmaskTest(unittest.TestCase):
    def test_fullscreen_and_maximized_bitmask_3_beats_floating_window(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("screenshot_search", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        monitors = [{"name": "DP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0,
                     "transform": 0, "activeWorkspace": {"id": 1}}]
        clients = [
            {"class": "floating-app", "title": "Float", "mapped": True, "hidden": False,
             "workspace": {"id": 1}, "at": [0, 0], "size": [1920, 1080],
             "pinned": False, "fullscreen": 0, "floating": True, "focusHistoryID": 0},
            {"class": "fs-max-app", "title": "FullscreenAndMaximized", "mapped": True, "hidden": False,
             "workspace": {"id": 1}, "at": [0, 0], "size": [1920, 1080],
             "pinned": False, "fullscreen": 3, "floating": False, "focusHistoryID": 1},
        ]
        cls, title = mod.pick_window_at(500, 500, monitors, clients, monitor_name="DP-1")
        self.assertEqual((cls, title), ("fs-max-app", "FullscreenAndMaximized"))


if __name__ == "__main__":
    unittest.main()
