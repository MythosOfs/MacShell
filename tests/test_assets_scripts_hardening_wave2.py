"""Wave 2 regressions for otherwise untouched Python and shell helpers."""

import importlib.util
import os
import pathlib
import shutil
import subprocess
import tempfile
import time
import unittest
import unittest.mock
from urllib.parse import quote

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
RECENT = ASSETS / "recent-files.sh"
OPEN_FOLDER = ASSETS / "open-folder.sh"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RecentXbelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="wave2-recent-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.data = self.tmp / "data"
        self.outside = self.tmp / "outside"
        for d in (self.home, self.data, self.outside):
            d.mkdir()

    def run_recent(self, xbel):
        (self.data / "recently-used.xbel").write_text("<xbel>\n" + xbel + "</xbel>\n", encoding="utf-8")
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.data),
            "XDG_CONFIG_HOME": str(self.tmp / "config"),
            "TZ": "UTC",
        }
        r = subprocess.run(["bash", str(RECENT), "40"], env=env, cwd=self.tmp,
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return [line.split("\t", 2)[2] for line in r.stdout.splitlines() if line.count("\t") == 2]

    def test_href_attribute_does_not_have_to_come_first(self):
        target = self.outside / "order kept.txt"
        target.write_text("x", encoding="utf-8")
        href = "file://" + quote(str(target))
        paths = self.run_recent(
            f'<bookmark added="2026-01-02T03:04:05Z" modified="2026-01-02T03:04:06Z" href="{href}">\n'
        )
        self.assertIn(str(target), paths)

    def test_localhost_file_uri_maps_to_absolute_path(self):
        target = self.outside / "localhost doc.txt"
        target.write_text("x", encoding="utf-8")
        href = "file://localhost" + quote(str(target))
        paths = self.run_recent(f'<bookmark href="{href}" visited="2026-01-02T03:04:05Z">\n')
        self.assertIn(str(target), paths)


class OpenFolderWhitespaceTests(unittest.TestCase):
    def test_desktop_entry_spaces_around_equals_are_honoured(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="wave2-open-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        home, data_home, empty_data, bin_dir = tmp / "home", tmp / "data", tmp / "empty", tmp / "bin"
        for d in (home, data_home, empty_data, bin_dir):
            d.mkdir()
        apps = data_home / "applications"
        apps.mkdir()
        (apps / "term.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Terminal\nExec=/usr/bin/true %F\n"
            "Terminal = true\nCategories = TerminalEmulator;\n",
            encoding="utf-8",
        )
        for name, body in {
            "xdg-mime": "#!/bin/sh\nprintf 'term.desktop\\n'\n",
            "gio": '#!/bin/sh\necho "gio $*" >> "$LOG/gio.log"\nexit 0\n',
            "gtk-launch": '#!/bin/sh\necho "gtk $*" >> "$LOG/gtk.log"\nexit 0\n',
            "xdg-open": '#!/bin/sh\necho "xdg-open $*" >> "$LOG/xdg.log"\nexit 0\n',
        }.items():
            p = bin_dir / name
            p.write_text(body, encoding="utf-8")
            p.chmod(0o755)
        for name in ("grep", "head", "basename"):
            src = shutil.which(name)
            self.assertIsNotNone(src)
            os.symlink(src, bin_dir / name)
        folder = tmp / "folder"
        folder.mkdir()
        env = {
            "HOME": str(home),
            "XDG_DATA_HOME": str(data_home),
            "XDG_DATA_DIRS": str(empty_data),
            "PATH": str(bin_dir),
            "LOG": str(tmp),
        }
        r = subprocess.run(["/bin/bash", str(OPEN_FOLDER), str(folder)], env=env,
                           capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((tmp / "gio.log").exists(), "terminal desktop handler must not be launched as GUI")
        self.assertFalse((tmp / "gtk.log").exists(), "terminal desktop handler must not be launched as GUI")
        self.assertTrue((tmp / "xdg.log").exists(), "fallback launcher should be used")


class LiveTranscribeEnvTests(unittest.TestCase):
    def test_invalid_client_idle_env_does_not_crash(self):
        script = ASSETS / "live-transcribe.py"
        for value in ("abc", "1e999"):
            with self.subTest(value=value):
                env = dict(os.environ, MACSHELL_CLIENT_IDLE=value)
                r = subprocess.run(["python3", "-S", "-B", str(script), "client"],
                                   input="", env=env, capture_output=True, text=True, timeout=10)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout, '{"type":"ready"}\n')
                self.assertNotIn("Traceback", r.stderr)


class SpotlightBookmarksJsonTests(unittest.TestCase):
    def test_non_object_bookmarks_json_returns_empty(self):
        mod = load_module("spotlight_providers_wave2", ASSETS / "spotlight_providers_core.py")
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="wave2-bookmarks-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        profile = tmp / "profile"
        profile.mkdir()
        for index, body in enumerate(("[]\n", "null\n", '{"roots":[]}\n')):
            bookmarks = profile / "Bookmarks"
            bookmarks.write_text(body, encoding="utf-8")
            os.utime(bookmarks, (1700000000 + index, 1700000000 + index))
            old = mod.__dict__.get("_BOOKMARKS_CACHE")
            if isinstance(old, dict):
                old.clear()
            with self.subTest(body=body.strip()):
                with unittest.mock.patch.dict(os.environ, {"MACSHELL_HELIUM_PROFILE": str(profile)}):
                    self.assertEqual(mod.provide_bookmarks("example", time.monotonic() + 5.0), [])


if __name__ == "__main__":
    unittest.main()
