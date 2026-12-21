"""MacPreview + MacText integration: install.sh in a throw-away HOME, the launchers against a fake qs,
the opt-in xdg-mime defaults and the Hyprland selector escaping of MacText. Nothing touches the real HOME."""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NASTY = ['plain.png', 'with space.png', 'quo"te\'s.png', 'dollar $HOME `id` $(id).png', 'ümläut ß 日本.png',
         '-dash.png', 'back\\slash;rm -rf x.png']
INSTALL_ARGS = ["--from-dir", str(ROOT), "--local", "--no-deps", "--no-services", "--no-autostart", "--no-start",
                "--no-auto-update", "--no-gui", "-y"]


def tree_hash(base):
    h = hashlib.sha256()
    for p in sorted(Path(base).rglob("*")):
        if "backups" in p.relative_to(base).parts:
            continue
        if p.is_file() and not p.is_symlink() and p.name not in ("intent.cache", "mimeinfo.cache", "state.env"):
            h.update(str(p.relative_to(base)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


class MacAppsInstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="macapps."))
        cls.home = cls.tmp / "home"
        cls.fake = cls.tmp / "fake"
        cls.home.mkdir()
        cls.fake.mkdir()
        (cls.tmp / "empty").mkdir()
        cls.log = cls.tmp / "qs.log"
        cls.mime_log = cls.tmp / "xdg-mime.log"
        # fake qs records the env var and the arguments it got; fake xdg-mime records that it was called
        (cls.fake / "qs").write_text(
            '#!/bin/sh\nprintf "%s|%s|%s\\n" "$*" "${MACPREVIEW_FILE-unset}" "${MACTEXT_FILE-unset}" >> "$QS_LOG"\n')
        (cls.fake / "xdg-mime").write_text('#!/bin/sh\necho "$*" >> "$MIME_LOG"\n')
        for f in ("qs", "xdg-mime"):
            (cls.fake / f).chmod(0o755)
        cls.env = {"HOME": str(cls.home), "PATH": f"{cls.fake}:/usr/bin:/bin", "TERM": "dumb",
                   "QS_LOG": str(cls.log), "MIME_LOG": str(cls.mime_log), "LC_ALL": "C.UTF-8"}
        cls.first = cls.install()
        cls.snapshot = tree_hash(cls.home / ".local" / "share")
        cls.second = cls.install()
        cls.snapshot2 = tree_hash(cls.home / ".local" / "share")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def install(cls, *extra, env=None):
        return subprocess.run(["bash", str(ROOT / "install.sh"), *INSTALL_ARGS, *extra], env=env or cls.env,
                              capture_output=True, text=True, timeout=300, cwd=cls.tmp, stdin=subprocess.DEVNULL)

    def share(self, *p):
        return self.home / ".local" / "share" / Path(*p)

    def test_install_succeeds_and_copies_apps_with_real_shared(self):
        self.assertEqual(self.first.returncode, 0, self.first.stdout + self.first.stderr)
        for app in ("MacPreview", "MacText"):
            d = self.share("macshell", app)
            self.assertTrue((d / "shell.qml").is_file(), app)
            self.assertTrue((d / "shared").is_dir() and not (d / "shared").is_symlink(), f"{app}/shared must be a real copy")
            self.assertTrue((d / "shared" / "I18n.js").is_file())
            for link in d.rglob("*"):
                if link.is_symlink():
                    self.assertTrue(link.exists(), f"broken symlink {link}")

    def test_launchers_desktop_entries_and_icons(self):
        for cmd in ("mac-preview", "mac-text"):
            p = self.home / ".local" / "bin" / cmd
            self.assertTrue(os.access(p, os.X_OK), cmd)
            self.assertEqual(subprocess.run(["sh", "-n", str(p)]).returncode, 0)
            self.assertTrue(p.read_text().startswith("#!/bin/sh"))
        for d in ("macshell-preview", "macshell-text"):
            desk = self.share("applications", f"{d}.desktop")
            self.assertTrue(desk.is_file())
            self.assertTrue(self.share("icons", "hicolor", "scalable", "apps", f"{d}.svg").is_file())
        if shutil.which("desktop-file-validate"):
            for f in (ROOT / "applications").glob("*.desktop"):
                r = subprocess.run(["desktop-file-validate", str(f)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(r.stdout + r.stderr, "", f.name)

    def test_desktop_entries_match_spec(self):
        prev = (ROOT / "applications" / "macshell-preview.desktop").read_text()
        text = (ROOT / "applications" / "macshell-text.desktop").read_text()
        self.assertIn("Exec=mac-preview %F", prev)
        self.assertIn("Icon=macshell-preview", prev)
        self.assertIn("Categories=Graphics;Viewer;", prev)
        self.assertIn("image/png;", prev)
        self.assertIn("Exec=mac-text %F", text)
        self.assertIn("Categories=Utility;TextEditor;", text)
        self.assertIn("text/markdown;", text)

    def test_icons_are_self_contained_svg(self):
        import xml.dom.minidom
        for f in (ROOT / "icons").glob("macshell-*.svg"):
            xml.dom.minidom.parse(str(f))
            self.assertNotRegex(f.read_text(), r'(href|src)\s*=\s*"(?!#)|url\((?!#)')

    def test_second_run_is_idempotent(self):
        self.assertEqual(self.second.returncode, 0, self.second.stdout + self.second.stderr)
        self.assertEqual(self.snapshot, self.snapshot2)

    def test_no_default_apps_without_opt_in(self):
        self.assertFalse(self.mime_log.exists(), "xdg-mime was called without --set-default-apps")
        self.assertFalse((self.home / ".config" / "mimeapps.list").exists())

    def test_set_default_apps_opt_in(self):
        if not shutil.which("xdg-mime"):
            self.skipTest("xdg-mime not installed")
        home = self.tmp / "home2"
        home.mkdir()
        env = dict(self.env, HOME=str(home), PATH="/usr/bin:/bin")
        r = self.install("--set-default-apps", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        mime = (home / ".config" / "mimeapps.list").read_text()
        self.assertIn("image/png=macshell-preview.desktop", mime)
        self.assertIn("image/webp=macshell-preview.desktop", mime)
        self.assertIn("text/plain=macshell-text.desktop", mime)
        self.assertIn("application/json=macshell-text.desktop", mime)
        self.assertIn("qt6-imageformats", r.stdout)

    def test_window_rules_in_generated_lua(self):
        home = self.tmp / "home4"
        (home / ".config" / "hypr").mkdir(parents=True)
        (home / ".config" / "hypr" / "hyprland.lua").write_text("-- user config\n")
        args = [a for a in INSTALL_ARGS if a != "--no-autostart"]
        r = subprocess.run(["bash", str(ROOT / "install.sh"), *args], env=dict(self.env, HOME=str(home)),
                           capture_output=True, text=True, timeout=300, cwd=self.tmp, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lua = home / ".config" / "hypr" / "macshell.lua"
        txt = lua.read_text(encoding="utf-8")
        self.assertIn('name = "macshell-preview"', txt)
        self.assertIn('name = "macshell-text"', txt)
        for exe in ("lua", "luajit"):
            if shutil.which(exe):
                r = subprocess.run([exe, "-e", "assert(loadfile(os.getenv('LUA_FILE')))"], capture_output=True, text=True,
                                   env={"LUA_FILE": str(lua)})
                self.assertEqual(r.returncode, 0, r.stderr)
                break

    # ---- launchers against the fake qs ----
    def run_launcher(self, cmd, *args):
        self.log.unlink(missing_ok=True)
        r = subprocess.run([str(self.home / ".local" / "bin" / cmd), *args], env=self.env, capture_output=True,
                           text=True, timeout=30)
        for _ in range(50):  # extra windows start in the background
            n = len(self.log.read_text().splitlines()) if self.log.exists() else 0
            if n >= max(1, len(args)):
                break
            time.sleep(0.05)
        lines = self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []
        return r, lines

    def test_launcher_passes_nasty_file_names_verbatim(self):
        for cmd, var, idx in (("mac-preview", "MACPREVIEW_FILE", 1), ("mac-text", "MACTEXT_FILE", 2)):
            app = self.share("macshell", "MacPreview" if cmd == "mac-preview" else "MacText")
            for name in NASTY:
                r, lines = self.run_launcher(cmd, f"/tmp/{name}")
                self.assertEqual(r.returncode, 0, (cmd, name, r.stderr))
                self.assertEqual(lines, [f"-p {app}|" + "|".join(
                    (f"/tmp/{name}" if i == idx else "unset") for i in (1, 2))], (cmd, name))
            # no file: the variable is not set (even when the caller has one exported)
            self.env[var] = "stale"
            try:
                r, lines = self.run_launcher(cmd)
            finally:
                del self.env[var]
            self.assertEqual(r.returncode, 0)
            self.assertEqual(lines, [f"-p {app}|unset|unset"], cmd)

    def test_launcher_multiple_files_open_one_window_each(self):
        r, lines = self.run_launcher("mac-preview", "/tmp/a b.png", "/tmp/c.png")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(sorted(l.split("|")[1] for l in lines), ["/tmp/a b.png", "/tmp/c.png"])

    def test_launcher_help_and_missing_qs(self):
        for cmd in ("mac-preview", "mac-text"):
            r, lines = self.run_launcher(cmd, "--help")
            self.assertEqual(r.returncode, 0)
            self.assertIn("usage", r.stdout)
            self.assertEqual(lines, [])
            env = dict(self.env, PATH=str(self.tmp / "empty"))
            r = subprocess.run([str(self.home / ".local" / "bin" / cmd), "x"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 127)

    def test_uninstall_removes_the_apps(self):
        home = self.tmp / "home3"
        home.mkdir()
        env = dict(self.env, HOME=str(home))
        self.assertEqual(self.install(env=env).returncode, 0)
        r = subprocess.run(["bash", str(ROOT / "install.sh"), "--uninstall", "-y"], env=env, capture_output=True,
                           text=True, timeout=120, cwd=self.tmp, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for rel in (".local/bin/mac-preview", ".local/bin/mac-text", ".local/share/macshell/MacPreview",
                    ".local/share/macshell/MacText", ".local/share/applications/macshell-text.desktop",
                    ".local/share/icons/hicolor/scalable/apps/macshell-preview.svg"):
            self.assertFalse((home / rel).exists() or (home / rel).is_symlink(), rel)


class MacTextSelectorTests(unittest.TestCase):
    """The title selector goes into a Lua string inside `hyprctl dispatch`: no title may break out of it."""

    @staticmethod
    def selector(title):
        src = (ROOT / "MacText" / "shell.qml").read_text(encoding="utf-8")
        m = re.search(r"function titleSelector\(title\) \{.*?\n    \}\n", src, re.S)
        assert m, "titleSelector missing"
        js = m.group(0) + "\nprocess.stdout.write(titleSelector(JSON.parse(process.argv[1])));"
        import json
        return subprocess.run(["node", "-e", js, json.dumps(title)], capture_output=True, text=True, check=True).stdout

    def test_hostile_title_stays_inside_the_lua_string_and_regex(self):
        if not shutil.which("node"):
            self.skipTest("node not installed")
        titles = ['foo "bar" (1)+[x].txt — MacText', '• a\\b" .. os.execute("id") .. "$.txt — MacText',
                  "line\nbreak.txt — MacText", "(unclosed [ — MacText"]
        for title in titles:
            sel = self.selector(title)
            self.assertTrue(sel.startswith('window = "title:^(') and sel.endswith(')$"'), sel)
            body = sel[len('window = "title:^('):-len(')$"')]
            # every quote in the Lua string body is escaped, every backslash pairs up
            self.assertNotRegex(re.sub(r"\\.", "", body, flags=re.S), r'"', sel)
            # Lua unescape -> the regex Hyprland receives must match exactly the title
            self.assertIsNotNone(re.fullmatch(self._lua_to_re(body), title, re.S), (title, sel))
            self.assertIsNone(re.fullmatch(self._lua_to_re(body), title + "x", re.S))

    @staticmethod
    def _lua_to_re(body):
        out, i = "", 0
        while i < len(body):
            c = body[i]
            if c == "\\" and i + 1 < len(body):
                n = body[i + 1]
                out += {"n": "\n", "r": "\r"}.get(n, n)
                i += 2
            else:
                out += c
                i += 1
        return out


if __name__ == "__main__":
    unittest.main()
