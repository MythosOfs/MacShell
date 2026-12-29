"""Item 1878: the backend of the app installer window (MacInstaller/app-installer.py), driven from outside like the window does.

Everything runs in a throwaway HOME with its own Flatpak folders. Flatpak installs come from a repository built here
(file:// or a server on 127.0.0.1, no network), AppImages are built here too, and `app-manager` is a stand-in that writes the same registry.
Needs flatpak and squashfs-tools (both are in scripts/check-container).
"""

import base64
import gzip
import http.server
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "MacInstaller" / "app-installer.py"
APP = "org.example.Probe"
ARCH = os.uname().machine

STORE = f"""<components><component type="desktop"><id>{APP}</id><name>Probe Store</name><name xml:lang="de">Sonde aus dem Laden</name>
<summary>Tests</summary><icon type="cached" height="128" width="128">{APP}.png</icon><releases><release version="4.2" timestamp="1"/></releases></component></components>"""

APP_MANAGER = r'''#!/usr/bin/env python3
import json, os, shutil, sys
home, path = os.environ["HOME"], sys.argv[2]
if os.path.exists(home + "/am-fails"):
    sys.exit(open(home + "/am-fails").read())
data = home + "/.local/share"
os.makedirs(home + "/Applications", exist_ok=True); os.makedirs(data + "/applications", exist_ok=True); os.makedirs(data + "/app-manager", exist_ok=True)
reg = data + "/app-manager/installations.json"
known = json.load(open(reg)) if os.path.exists(reg) else {"installations": []}
at = home + "/Applications/Probe"
sums = str(os.path.getsize(path))
shutil.move(path, at)
open(data + "/applications/probe.desktop", "w").write("[Desktop Entry]\nType=Application\nName=Probe\nName[de]=Sonde\nExec=" + at + "\nIcon=probe\n")
icon = data + "/icons/probe.png"
os.makedirs(data + "/icons", exist_ok=True); open(icon, "w").write("png")
known["installations"] = [{"name": "Probe", "original_name": "Probe", "source_path": path, "installed_path": at, "icon_path": icon,
    "desktop_file": data + "/applications/probe.desktop", "version": "2.0", "source_checksum": sums, "installed_at": 1, "updated_at": os.times().elapsed}]
json.dump(known, open(reg, "w"))
'''


class Source(http.server.SimpleHTTPRequestHandler):
    """The repository over HTTP. fault(path) gives an HTTP status, "stall" (no answer until the test ends) or None."""

    def __init__(self, fault, over, *args, **kwargs):
        self.fault, self.over = fault, over
        super().__init__(*args, **kwargs)

    def do_GET(self):
        wrong = self.fault(self.path)
        if wrong == "stall":
            self.over.wait(60)
        elif wrong:
            self.send_error(wrong)
        else:
            super().do_GET()

    def log_message(self, *_):
        pass


class AppInstaller(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = Path(tempfile.mkdtemp(prefix="app-installer-repo-"))
        cls.addClassCleanup(shutil.rmtree, cls.shared, ignore_errors=True)
        cls.repo = cls.shared / "repo"

        def build(name, metadata, files, *extra):
            d = cls.shared / name
            for path, text in files.items():
                (d / path).parent.mkdir(parents=True, exist_ok=True)
                (d / path).write_bytes(text if isinstance(text, bytes) else text.encode())
            (d / "metadata").write_text(metadata)
            return subprocess.run(["flatpak", "build-export", "--disable-sandbox", *extra, str(cls.repo), str(d), "stable"],
                                  env=cls.environment(cls.shared), capture_output=True, text=True, check=True)
        build("runtime", f"[Runtime]\nname=org.example.Platform\nruntime=org.example.Platform/{ARCH}/stable\n", {"files/lib/x": "x" * 5000}, "--runtime", "--files=files")
        desktop = f"[Desktop Entry]\nType=Application\nName=Probe\nName[de]=Sonde\nExec=probe\nIcon={APP}\n"
        build("app", f"[Application]\nname={APP}\nruntime=org.example.Platform/{ARCH}/stable\ncommand=probe\n\n"
                     "[Context]\nshared=network;\nsockets=wayland;pulseaudio;\nfilesystems=home;xdg-music:ro;\n",
              {"files/bin/probe": "#!/bin/sh\n", "files/share/app-info/icons/flatpak/128x128/" + APP + ".png": b"\x89PNG" + b"0" * 200,
               f"files/share/app-info/xmls/{APP}.xml.gz": gzip.compress(STORE.encode()), f"export/share/applications/{APP}.desktop": desktop})
        subprocess.run(["flatpak", "build-update-repo", str(cls.repo)], env=cls.environment(cls.shared), capture_output=True, check=True)

    @staticmethod
    def environment(home):
        (home / "run").mkdir(mode=0o700, exist_ok=True)
        (home / "bin").mkdir(exist_ok=True)
        return {"HOME": str(home), "PATH": f"{home}/bin:/usr/bin:/bin", "LANG": "de_DE.UTF-8", "LANGUAGE": "de", "XDG_RUNTIME_DIR": str(home / "run"),
                "XDG_DATA_HOME": str(home / ".local/share"), "FLATPAK_USER_DIR": str(home / "fp"), "FLATPAK_SYSTEM_DIR": str(home / "fps"),
                "FLATPAK_CONFIG_DIR": str(home / "etc"), "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/nonexistent", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent"}

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="app-installer-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.env = self.environment(self.home)
        (self.home / "bin/qs").write_text('#!/bin/sh\nfor a; do echo "$a"; done >>"$HOME/qs.log"\n')
        (self.home / "bin/qs").chmod(0o755)
        self.ref = self.home / "probe.flatpakref"
        self.ref.write_text(f"[Flatpak Ref]\nName={APP}\nBranch=stable\nUrl=file://{self.repo}\nIsRuntime=false\nSuggestRemoteName=example\n")

    def serve(self, fault=lambda path: None):
        """Points the ref file to a server that has this fault."""
        over = threading.Event()
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Source, fault, over, directory=str(self.repo)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(over.set)
        self.ref.write_text(re.sub(r"(?m)^Url=.*$", f"Url=http://127.0.0.1:{server.server_port}", self.ref.read_text()))

    def talk(self, path, *answers):
        """Sends each answer when its message arrives ("": says nothing), then ends stdin on the last message.
        {type: message}, in order; a "meta" after the preview is listed as "details"."""
        waiting = dict(answers)
        p = subprocess.Popen([sys.executable, "-I", str(HELPER), str(path)], env=self.env, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(p.stderr.close)
        seen = {}
        hung = threading.Timer(60, p.kill)      # a helper that waits for ever fails the test instead of blocking it
        hung.start()
        try:
            for line in p.stdout:
                m = json.loads(line)
                if m["type"] == "meta" and "preview" in seen:
                    m["type"] = "details"
                seen[m["type"]] = m
                if m["type"] in waiting:
                    word = waiting.pop(m["type"])
                    word = word() if callable(word) else word
                    if word is None:
                        p.stdin.close()
                    elif word:
                        p.stdin.write(word + "\n")
                        p.stdin.flush()
                elif m["type"] in ("done", "installed", "cancelled", "error", "started", "source", "preview") and not p.stdin.closed:
                    p.stdin.close()
            p.wait(30)
        finally:
            hung.cancel()
            p.kill()
            p.wait()
            p.stdout.close()
            if not p.stdin.closed:
                p.stdin.close()
        self.assertEqual(p.returncode, 0, (seen, p.stderr.read()))
        self.assertEqual(os.listdir(self.home / "run"), [], "the work folder stays behind")
        return seen

    def wait_until(self, condition):
        end = time.monotonic() + 30
        while not condition():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.02)

    def remotes(self):
        return subprocess.run(["flatpak", "--user", "remotes", "--columns=name"], env=self.env, capture_output=True, text=True, check=True).stdout.split()

    def installed(self):
        return subprocess.run(["flatpak", "--user", "list", "--columns=application"], env=self.env, capture_output=True, text=True, check=True).stdout.split()

    def leftovers(self):
        """Files of a source that was not kept: in Flatpak's repository (half loaded ones too) and in the cache folder."""
        places = [*(self.home / "fp/repo/objects").rglob("*"), *(self.home / "fp/repo/tmp").glob("staging*/**/*"), *(self.home / ".cache").glob("macshell*")]
        return [str(p) for p in places if p.is_file() or p.parent.name == ".cache"]

    # ── Flatpak ──

    def test_flatpakref_installs_and_is_listed(self):
        seen = self.talk(self.ref, ("source", "ok"), ("preview", "install"))
        self.assertEqual(seen["meta"]["id"], APP)
        self.assertEqual([p["code"] for p in seen["preview"]["permissions"]], ["home", "folders", "network", "audio"])
        self.assertEqual(seen["preview"]["extra"], 1)
        self.assertTrue(seen["preview"]["newSource"])
        self.assertEqual(seen["progress"]["fraction"], 1.0)
        self.assertEqual(seen["done"]["name"], "Sonde")
        self.assertTrue(os.path.isfile(seen["done"]["desktop"]))
        again = self.talk(self.ref)
        self.assertEqual(list(again), ["meta", "installed"])
        self.assertEqual(again["installed"]["name"], "Sonde")

    def test_name_before_the_source_is_known(self):
        plain = self.ref.read_text()
        for title, name in (("Sonde Pro", "Sonde Pro"), (f"{APP} from flathub", APP.rsplit(".", 1)[-1].capitalize())):
            with self.subTest(title=title):
                self.ref.write_text(plain + f"Title={title}\n")
                self.assertEqual(self.talk(self.ref, ("source", "cancel"))["meta"]["name"], name)

    def test_nothing_stays_after_no_at_any_question(self):
        for answers in ([("source", "cancel")], [("source", None)], [("source", "ok"), ("preview", "cancel")], [("source", "ok"), ("preview", None)]):
            with self.subTest(answers=answers):
                seen = self.talk(self.ref, *answers)
                self.assertIn("cancelled", seen)
                self.assertNotIn("done", seen)
                self.assertEqual((self.remotes(), self.installed()), ([], []))

    def test_no_is_final_when_the_runtime_names_the_source_too(self):
        repo = self.home / "example.flatpakrepo"
        repo.write_text(f"[Flatpak Repo]\nTitle=Example\nUrl=file://{self.repo}\n")
        with self.ref.open("a") as f:
            f.write(f"RuntimeRepo=file://{repo}\n")
        seen = self.talk(self.ref, ("source", "cancel"))
        self.assertIn("cancelled", seen)
        self.assertEqual(self.remotes(), [])
        self.assertIn("done", self.talk(self.ref, ("source", "ok"), ("preview", "install")))

    def test_cancel_while_installing_removes_the_new_source(self):
        for stop in ("cancel", None):
            with self.subTest(stop=stop):
                seen = self.talk(self.ref, ("source", "ok"), ("preview", "install"), ("progress", stop))
                self.assertIn("cancelled", seen)
                self.assertEqual((self.remotes(), self.installed()), ([], []))

    def test_known_source_is_not_asked_about_and_survives_a_cancel(self):
        subprocess.run(["flatpak", "--user", "remote-add", "--no-gpg-verify", "mine", f"file://{self.repo}"], env=self.env, check=True, capture_output=True)
        seen = self.talk(self.ref, ("preview", "cancel"))
        self.assertNotIn("source", seen)
        self.assertFalse(seen["preview"]["newSource"])
        self.assertEqual(self.remotes(), ["mine"])

    def test_bundle(self):
        bundle = self.home / "probe.flatpak"
        subprocess.run(["flatpak", "--user", "remote-add", "--no-gpg-verify", "mine", f"file://{self.repo}"], env=self.env, check=True, capture_output=True)
        subprocess.run(["flatpak", "build-bundle", str(self.repo), str(bundle), APP, "stable"], env=self.env, check=True, capture_output=True)
        self.assertIn("cancelled", self.talk(bundle, ("preview", "cancel")))
        self.assertEqual((self.remotes(), self.installed()), (["mine"], []))
        self.assertIn("done", self.talk(bundle, ("preview", "install")))
        self.assertIn(APP, self.installed())

    def test_broken_and_missing_files(self):
        for name, content, code in (("a.flatpakref", b"<html>404</html>", "broken"), ("b.flatpak", b"\0" * 900, "broken"), ("c.AppImage", b"no ELF", "broken"),
                                    ("d.flatpakref", None, "missing")):
            with self.subTest(name=name):
                if content is not None:
                    (self.home / name).write_bytes(content)
                self.assertEqual(self.talk(self.home / name)["error"]["code"], code)

    def test_new_source_tells_icon_and_version_after_the_yes(self):
        for name, serve in (("file", None), ("http", self.serve)):
            with self.subTest(source=name):
                if serve:
                    serve()
                seen = self.talk(self.ref, ("source", "ok"), ("preview", ""), ("details", "cancel"))
                self.assertEqual((seen["meta"].get("icon"), seen["meta"].get("version"), seen["preview"]["details"]), (None, None, True))
                self.assertEqual((seen["details"]["name"], seen["details"]["version"], seen["details"]["id"]), ("Sonde aus dem Laden", "4.2", APP))
                self.assertTrue(seen["details"]["icon"].endswith("/icon.png"))
                self.assertIn("cancelled", seen)
                self.assertEqual(self.remotes(), [])
                self.assertEqual(self.leftovers(), [])
        self.assertIn("done", self.talk(self.ref, ("source", "ok"), ("preview", ""), ("details", "install")))

    def test_slow_or_broken_store_data_holds_nothing_up(self):
        commit = (self.repo / "refs/heads/appstream2" / ARCH).read_text().strip()
        asked = []

        def in_the_middle(path):
            if asked or commit[2:] in path:
                asked.append(path)
            return "stall" if len(asked) > 4 else None
        self.serve(in_the_middle)
        self.assertIn("cancelled", self.talk(self.ref, ("source", "ok"), ("preview", lambda: self.wait_until(lambda: len(asked) > 4) or "cancel")))
        self.assertEqual((self.remotes(), self.leftovers()), ([], []))
        self.serve(lambda path: "stall" if commit[2:] in path else None)
        for answer, end in (("cancel", "cancelled"), (None, "cancelled"), ("install", "done")):
            with self.subTest(answer=answer):
                start = time.monotonic()
                seen = self.talk(self.ref, ("source", "ok"), ("preview", answer))
                self.assertTrue(seen["preview"]["details"])
                self.assertIn(end, seen)
                self.assertNotIn("details", seen)
                # a hang bound: the server is silent for 60 s, and libflatpak needs 30 s to notice a cancel then
                self.assertLess(time.monotonic() - start, 25, "waited for the store data")
        subprocess.run(["flatpak", "--user", "uninstall", "-y", "--all"], env=self.env, check=True, capture_output=True)
        subprocess.run(["flatpak", "--user", "remote-delete", "--force", "example"], env=self.env, check=True, capture_output=True)
        self.serve(lambda path: 503 if commit[2:] in path else None)
        seen = self.talk(self.ref, ("source", "ok"), ("preview", ""), ("details", "install"))
        self.assertNotIn("version", seen["details"])
        self.assertIn("done", seen)

    def test_source_errors_are_told_apart(self):
        key = self.home / "gpg"
        key.mkdir(mode=0o700)
        gpg = ["gpg", "--homedir", str(key), "--batch", "--passphrase", ""]
        subprocess.run([*gpg, "--quick-gen-key", "probe", "ed25519", "sign", "never"], env=self.env, check=True, capture_output=True)
        public = base64.b64encode(subprocess.run([*gpg, "--export"], env=self.env, check=True, capture_output=True).stdout).decode()
        subprocess.run(["gpgconf", "--homedir", str(key), "--kill", "all"], env=self.env, check=False, capture_output=True)
        shutil.rmtree(self.home / "run/gnupg", ignore_errors=True)
        plain = self.ref.read_text()

        def ref(*change, more=""):
            self.ref.write_text(plain.replace(*change) + more)
        for name, prepare, code in (
                ("refused", lambda: ref(f"file://{self.repo}", "http://127.0.0.1:9"), "offline"),
                ("server error", lambda: self.serve(lambda path: 503), "busy"),
                ("no repository", lambda: self.serve(lambda path: 404), "gone"),
                ("no such app", lambda: ref("Branch=stable", "Branch=weg"), "gone"),
                ("folder is gone", lambda: ref(str(self.repo), "/nonexistent/repo"), "gone"),
                ("not signed", lambda: ref("", "", more=f"GPGKey={public}\n"), "untrusted"),
                ("breaks off", lambda: self.serve(lambda path: 503 if "/objects/" in path else None), "busy")):
            with self.subTest(name=name):
                ref("", "")
                prepare()
                seen = self.talk(self.ref, ("source", "ok"), ("preview", "install"))
                self.assertEqual(seen["error"]["code"], code, seen["error"])
                self.assertTrue(seen["error"]["detail"])
                self.assertEqual((self.remotes(), self.installed()), ([], []))

    def test_every_error_has_its_own_text(self):
        helper, window = HELPER.read_text(), (HELPER.parent / "AppInstaller.qml").read_text()
        german = (ROOT / "shared/lang/de.js").read_text()
        codes = set(re.findall(r'Failure\("([\w-]+)"', helper)) | set(re.findall(r'(?m)^    \("([\w-]+)", r"', helper))
        self.assertGreaterEqual(len(codes), 13)
        for code in codes:
            with self.subTest(code=code):
                text = re.search(rf'case "{code}": return I18n\.tr\("([^"]+)"\)', window)
                self.assertTrue(text)
                self.assertIn(f'"{text[1]}": "', german)

    # ── AppImage ──

    def appimage(self, name="Probe.AppImage", version="X-AppImage-Version=2.0\n", entry=True, kind=2, pad=b""):
        """A type 2 AppImage without a runtime: an ELF header with one section table, then the squashfs."""
        d = Path(tempfile.mkdtemp(dir=self.home))
        if entry:
            (d / "usr").mkdir()
            (d / "usr/probe.desktop").write_text(f"[Desktop Entry]\nType=Application\nName=Probe\nName[de]=Sonde\nComment=Testet\nIcon=probe\n{version}")
            (d / "probe.desktop").symlink_to("usr/probe.desktop")
        (d / "probe.png").write_bytes(b"\x89PNG" + b"0" * 200)
        (d / ".DirIcon").symlink_to("probe.png")
        (d / "AppRun").write_text("#!/bin/sh\n")
        img = self.home / "img.squashfs"
        img.unlink(missing_ok=True)
        subprocess.run(["mksquashfs", str(d), str(img), "-quiet", "-no-progress", "-mkfs-time", "0", "-all-time", "0"], check=True, capture_output=True)
        strings, update = b"\0.shstrtab\0.upd_info\0", b"zsync|https://example.org/x.zsync"
        head = b"\x7fELF\x02\x01\x01\0AI" + bytes([kind]) + b"\0" * 5 + struct.pack("<HHIQQQIHHHHHH", 2, 62, 1, 0, 0, 256, 0, 64, 0, 0, 64, 3, 1)
        body = head.ljust(64, b"\0") + strings.ljust(64, b"\0") + update.ljust(128, b"\0")

        def section(at, kind_, offset, size):
            return struct.pack("<IIQQQQIIQQ", at, kind_, 0, 0, offset, size, 0, 0, 1, 0)
        table = section(0, 0, 0, 0) + section(1, 3, 64, len(strings)) + section(11, 1, 128, len(update))
        out = self.home / name
        out.write_bytes(body + table + img.read_bytes() + pad)
        shutil.rmtree(d)
        return out

    def with_app_manager(self):
        tool = self.home / "bin" / "app-manager"
        tool.write_text(APP_MANAGER)
        tool.chmod(0o755)

    def test_appimage_installs_and_updates(self):
        self.with_app_manager()
        seen = self.talk(self.appimage(), ("preview", "install"))
        self.assertEqual((seen["meta"]["name"], seen["meta"]["summary"], seen["meta"]["version"]), ("Sonde", "Testet", "2.0"))
        self.assertEqual((self.home / "qs.log").read_text().split(), ["-c", "MacShell", "ipc", "call", "spotlight", "icon", "probe", seen["done"]["icon"]],
                         "the running MacShell is told where the new icon is")
        self.assertTrue(seen["meta"]["icon"].endswith("probe.png"))
        self.assertEqual((seen["preview"]["updates"], seen["preview"]["installable"], seen["preview"]["replaces"]), (True, True, None))
        self.assertEqual(seen["done"]["name"], "Sonde")
        self.assertTrue(os.path.isfile(seen["done"]["desktop"]))
        self.assertEqual(self.talk(self.appimage("copy.AppImage"))["installed"]["again"], True)
        self.assertEqual(self.talk(self.appimage("copy.AppImage"), ("installed", "install"))["done"]["name"], "Sonde")
        self.assertEqual(self.talk(self.home / "Applications" / "Probe")["installed"]["again"], False)
        newer = self.appimage("new.AppImage", version="X-AppImage-Version=3.0\n", pad=b"\0" * 4096)
        self.assertEqual(self.talk(newer, ("preview", "install"))["preview"]["replaces"], {"version": "2.0"})

    def test_appimage_without_version_app_info_or_app_manager(self):
        (self.home / "bin/unsquashfs").symlink_to("/usr/bin/unsquashfs")
        path, self.env["PATH"] = self.env["PATH"], f"{self.home}/bin"      # a PATH without app-manager
        seen = self.talk(self.appimage(version=""))
        self.env["PATH"] = path
        self.assertEqual((seen["meta"]["version"], seen["preview"]["installable"], seen["preview"]["hasEntry"]), ("", False, True))
        self.with_app_manager()
        seen = self.talk(self.appimage("Bare Thing.AppImage", entry=False))
        self.assertEqual((seen["meta"]["name"], seen["preview"]["installable"], seen["preview"]["hasEntry"]), ("Bare Thing", False, False))

    def test_appimage_failures_are_told(self):
        self.with_app_manager()
        cut = self.appimage("cut.AppImage")
        cut.write_bytes(cut.read_bytes()[:-3900])
        self.assertEqual(self.talk(cut)["error"]["code"], "truncated")
        self.assertEqual(self.talk(self.appimage("old.AppImage", kind=1))["error"]["code"], "type1")
        # the lines AppManager 4.0.2 printed with a full disk, a locked folder and a broken file
        for line, code in (("Install failed: Fehler beim Zusammenfügen der Datei: Auf dem Gerät ist kein Speicherplatz mehr verfügbar", "space"),
                           ("Install failed: Error splicing file: No space left on device", "space"),
                           ("Install failed: Fehler beim Verschieben der Datei /x/T.AppImage: Keine Berechtigung", "permission"),
                           ("Install failed: No .desktop file found in AppImage root", "failed")):
            with self.subTest(line=line):
                (self.home / "am-fails").write_text(line)
                seen = self.talk(self.appimage(), ("preview", "install"))
                self.assertEqual((seen["error"]["code"], seen["error"]["detail"]), (code, line))

    def test_preview_never_runs_or_changes_the_file(self):
        path = self.appimage()
        before = path.stat()
        self.assertIn("cancelled", self.talk(path, ("preview", "cancel")))
        after = path.stat()
        self.assertEqual((before.st_mtime_ns, before.st_mode), (after.st_mtime_ns, after.st_mode))
        self.assertFalse(after.st_mode & stat.S_IXUSR)

    def test_spotlight_opens_a_downloaded_appimage_in_the_window(self):
        """open-path.sh: from Downloads the installer window decides, from the application folder the app starts."""
        log = self.home / "log"
        tool = self.home / "bin" / "mac-app-installer"
        tool.write_text(f'#!/bin/sh\necho "window $1" >> "{log}"\n')
        tool.chmod(0o755)
        for folder, expected in (("Downloads", "window"), ("Applications", "app")):
            path = self.home / folder / "Mein Probe.AppImage"
            path.parent.mkdir()
            path.write_text(f'#!/bin/sh\necho "app $0" >> "{log}"\n')
            log.unlink(missing_ok=True)
            subprocess.run(["bash", str(ROOT / "MacShell/assets/open-path.sh"), str(path)], env=self.env, check=True, timeout=20)
            end = time.monotonic() + 10
            while not (log.exists() and log.read_text().endswith("\n")) and time.monotonic() < end:
                time.sleep(0.02)
            self.assertEqual(log.read_text(), f"{expected} {path}\n")


if __name__ == "__main__":
    unittest.main()
