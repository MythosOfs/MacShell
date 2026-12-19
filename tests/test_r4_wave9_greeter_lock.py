"""R4-Wave 9 (Item 552): MacGreeter/list.sh (R4-BUG-030), MacLock/canvas_fetcher.py (R4-BUG-031),
and MacLock/spotify-canvas.py atomic temp writes (R4-BUG-026).
"""
from __future__ import annotations

import concurrent.futures
import http.server
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
LIST_SH = ROOT / "MacGreeter" / "list.sh"
CANVAS_FETCHER = ROOT / "MacLock" / "canvas_fetcher.py"
SPOTIFY_CANVAS = ROOT / "MacLock" / "spotify-canvas.py"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class GreeterListFallbackTest(unittest.TestCase):
    """R4-BUG-030: broken/empty/unreadable profile.json must fall back to default entry, never drop user."""

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.base = Path(self.td.name)
        self.root = self.base / "greeter"
        (self.root / "users").mkdir(parents=True)
        (self.root / "state").mkdir(parents=True)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        # Stub stat so synthetic user folders owned by the test runner pass the owner check.
        stat_stub = self.bin / "stat"
        stat_stub.write_text(
            "#!/bin/sh\n"
            "for last; do :; done\n"
            "basename \"$last\"\n",
            encoding="utf-8",
        )
        stat_stub.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}"}

    def run_list(self) -> dict:
        r = subprocess.run(
            ["sh", str(LIST_SH), str(self.root)],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_corrupt_empty_and_non_object_profiles_keep_all_users(self) -> None:
        good = self.root / "users" / "zzgood"
        good.mkdir()
        (good / "profile.json").write_text(json.dumps({"name": "Good User"}), encoding="utf-8")

        bad = self.root / "users" / "zzcorrupt"
        bad.mkdir()
        (bad / "profile.json").write_text("{not valid json", encoding="utf-8")

        empty = self.root / "users" / "zzempty"
        empty.mkdir()
        (empty / "profile.json").write_text("", encoding="utf-8")

        arr = self.root / "users" / "zzarray"
        arr.mkdir()
        (arr / "profile.json").write_text("[1,2,3]", encoding="utf-8")

        users = {u["user"]: u for u in self.run_list()["users"]}
        self.assertEqual(users["zzgood"]["name"], "Good User")
        self.assertEqual(users["zzcorrupt"]["name"], "zzcorrupt")
        self.assertEqual(users["zzempty"]["name"], "zzempty")
        self.assertEqual(users["zzarray"]["name"], "zzarray")

    def test_symlink_user_dir_is_still_ignored(self) -> None:
        target = self.base / "elsewhere"
        target.mkdir()
        (target / "profile.json").write_text(json.dumps({"name": "Linked"}), encoding="utf-8")
        (self.root / "users" / "zzlink").symlink_to(target, target_is_directory=True)
        users = {u["user"] for u in self.run_list()["users"]}
        self.assertNotIn("zzlink", users)


class TruncatedHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", "1000")
        self.end_headers()
        self.wfile.write(b"0123456789")
        self.wfile.flush()
        self.close_connection = True

    def log_message(self, format, *args):  # noqa: A002
        pass


class CanvasFetcherHttpExceptionTest(unittest.TestCase):
    """R4-BUG-031: http.client.HTTPException (IncompleteRead) emits ok:false JSON with rc=0."""

    def test_incomplete_read_returns_ok_false_json(self) -> None:
        server = http.server.HTTPServer(("127.0.0.1", 0), TruncatedHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            wrapper = (
                "import http.client, importlib.util, urllib.request\n"
                f"spec = importlib.util.spec_from_file_location('cf', {str(CANVAS_FETCHER)!r})\n"
                "cf = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(cf)\n"
                "def fake_read(url, limit, timeout=5):\n"
                f"    with urllib.request.urlopen('http://127.0.0.1:{port}/img', timeout=5) as resp:\n"
                "        return resp.read(limit + 1)\n"
                "cf.read_url = fake_read\n"
                "import sys\n"
                "sys.argv = ['canvas_fetcher.py', '--mode', 'applemusic', 'Title', 'Artist', 'Album', 'https://is1-ssl.mzstatic.com/art.jpg', '', 'no']\n"
                "cf.main()\n"
            )
            with tempfile.TemporaryDirectory() as td:
                env = {**os.environ, "XDG_CACHE_HOME": td, "PYTHONDONTWRITEBYTECODE": "1"}
                r = subprocess.run(
                    [sys.executable, "-I", "-B", "-c", wrapper],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(r.returncode, 0, r.stderr)
                lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
                self.assertGreaterEqual(len(lines), 1, f"missing JSON output; stderr={r.stderr}")
                payload = json.loads(lines[-1])
                self.assertIs(payload.get("ok"), False, payload)
                self.assertEqual(payload.get("videoPath"), "")
                self.assertEqual(payload.get("source"), "")
        finally:
            server.shutdown()
            server.server_close()


class SpotifyCanvasAtomicWriteTest(unittest.TestCase):
    """R4-BUG-026: concurrent writes use NamedTemporaryFile + os.replace (never fixed .tmp)."""

    def test_no_fixed_dot_tmp_name(self) -> None:
        src = SPOTIFY_CANVAS.read_text(encoding="utf-8")
        self.assertNotIn('+ ".tmp"', src)
        self.assertIn("NamedTemporaryFile", src)
        self.assertIn("os.replace", src)

    def test_parallel_writes_always_yield_complete_variant(self) -> None:
        mod = load_module("r4w9_spotify_canvas", SPOTIFY_CANVAS)
        variant_a = b"A" * 65536
        variant_b = b"B" * 65536
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "track.mp4"
            for _ in range(20):
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    fa = pool.submit(mod._atomic_write_bytes, str(target), variant_a)
                    fb = pool.submit(mod._atomic_write_bytes, str(target), variant_b)
                    fa.result()
                    fb.result()
                data = target.read_bytes()
                self.assertIn(data, (variant_a, variant_b), "destination file was corrupted or mixed")
            leftovers = [p.name for p in Path(td).iterdir() if p.name != "track.mp4"]
            self.assertEqual(leftovers, [], f"temp files leaked: {leftovers}")


if __name__ == "__main__":
    unittest.main()
