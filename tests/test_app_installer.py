"""Item 1878: the backend of the app installer window (MacInstaller/app-installer.py), driven from outside like the window does.

Everything runs in a throwaway HOME with its own Flatpak folders. Flatpak installs come from a repository built here
(file://, no network), AppImages are built here too, and `app-manager` is a stand-in that writes the same registry.
Needs flatpak and squashfs-tools (both are in scripts/check-container).
"""

import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "MacInstaller" / "app-installer.py"
APP = "org.example.Probe"
ARCH = os.uname().machine

APP_MANAGER = r'''#!/usr/bin/env python3
import json, os, shutil, sys
home, path = os.environ["HOME"], sys.argv[2]
if os.path.exists(home + "/am-fails"):
    sys.exit("No space left")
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
                (d / path).write_text(text)
            (d / "metadata").write_text(metadata)
            return subprocess.run(["flatpak", "build-export", "--disable-sandbox", *extra, str(cls.repo), str(d), "stable"],
                                  env=cls.environment(cls.shared), capture_output=True, text=True, check=True)
        build("runtime", f"[Runtime]\nname=org.example.Platform\nruntime=org.example.Platform/{ARCH}/stable\n", {"files/lib/x": "x" * 5000}, "--runtime", "--files=files")
        desktop = f"[Desktop Entry]\nType=Application\nName=Probe\nName[de]=Sonde\nExec=probe\nIcon={APP}\n"
        build("app", f"[Application]\nname={APP}\nruntime=org.example.Platform/{ARCH}/stable\ncommand=probe\n\n"
                     "[Context]\nshared=network;\nsockets=wayland;pulseaudio;\nfilesystems=home;xdg-music:ro;\n",
              {"files/bin/probe": "#!/bin/sh\n", f"export/share/applications/{APP}.desktop": desktop})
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

    def talk(self, path, *answers):
        """Sends each answer when its message arrives, then ends stdin on the last message. {type: message}, in order."""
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
                seen[m["type"]] = m
                if m["type"] in waiting:
                    word = waiting.pop(m["type"])
                    if word is None:
                        p.stdin.close()
                    else:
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

    def remotes(self):
        return subprocess.run(["flatpak", "--user", "remotes", "--columns=name"], env=self.env, capture_output=True, text=True, check=True).stdout.split()

    def installed(self):
        return subprocess.run(["flatpak", "--user", "list", "--columns=application"], env=self.env, capture_output=True, text=True, check=True).stdout.split()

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

    def test_unreachable_source_is_an_error_and_leaves_nothing(self):
        self.ref.write_text(self.ref.read_text().replace(str(self.repo), "/nonexistent/repo"))
        seen = self.talk(self.ref, ("source", "ok"))
        self.assertIn(seen["error"]["code"], ("failed", "offline"))
        self.assertTrue(seen["error"]["detail"])
        self.assertEqual(self.remotes(), [])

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
        (self.home / "am-fails").touch()
        seen = self.talk(self.appimage(), ("preview", "install"))
        self.assertEqual((seen["error"]["code"], seen["error"]["detail"]), ("failed", "No space left"))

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
