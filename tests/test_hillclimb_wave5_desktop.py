"""Headless regressions for MacShell/Desktop.qml (Item 546, wave 5): real qs on a private headless sway.

BUG-007  every .desktop on the Desktop gets its own Icon=, read by one batched grep per changed scan
BUG-012  an untrusted .desktop is never launched blindly: open-path.sh asks first and a refusal runs nothing
E2E-BUG-001  the Desktop's inotifywait dies with qs instead of being left as an orphan
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import signal
import tempfile
import time
import unittest
from urllib.parse import unquote

import test_desktop_watch as tdw
from strict_timing import STRICT_TIMING

MACSHELL_URI = tdw.MACSHELL_DIR.as_uri()


def _qml(extra: str) -> str:
    return f"""
import QtQuick
import Quickshell
import "{MACSHELL_URI}" as MS

ShellRoot {{
    MS.Desktop {{
        id: desk
        onRawItemsChanged: console.log("ITEMS:" + JSON.stringify(rawItems.map(x => x.name)))
        onDeskWatchReadyChanged: console.log("WATCH_READY:" + deskWatchReady)
{extra}
    }}
}}
"""


def _stub(bindir: pathlib.Path, name: str, body: str) -> None:
    p = bindir / name
    p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    p.chmod(0o755)


def _alive(pid: int) -> bool:
    try:
        st = pathlib.Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return st[st.rfind(")") + 2] != "Z"


class DesktopWave5HeadlessTests(unittest.TestCase):
    _run_harness = tdw.DesktopWatchTests._run_harness

    def setUp(self) -> None:
        # no silent skip: these regressions only mean something on a real qs
        self.assertTrue(tdw.HAS_HEADLESS_STACK, "needs qs, sway, inotifywait and xdg-user-dir for the headless harness")

    def _home(self) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path]:
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-wave5-"))
        self.addCleanup(shutil.rmtree, td, True)
        home, bindir = td / "home", td / "bin"
        cfg, desk = home / ".config", home / "Desktop"
        cfg.mkdir(parents=True)
        desk.mkdir(parents=True)
        bindir.mkdir()
        (cfg / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Desktop"\n', encoding="utf-8")
        return home, cfg, desk, bindir

    def test_bug007_each_desktop_file_gets_its_own_icon_from_one_batched_grep(self) -> None:
        home, cfg, desk, bindir = self._home()
        log = bindir.parent / "grep.log"
        real_grep = shutil.which("grep")
        assert real_grep
        # count the icon reads: one grep call (with every .desktop as an argument) per changed scan
        _stub(bindir, "grep", f'case " $* " in *" ^Icon= "*) printf "%s\\n" "$#" >> "{log}";; esac\nexec "{real_grep}" "$@"')
        icons = bindir.parent / "icons"
        icons.mkdir()

        def app(name: str, icon: str | None) -> None:
            lines = ["[Desktop Entry]", "Type=Application", f"Name={name}", "Exec=true"]
            if icon is not None:
                lines.insert(3, f"Icon={icon}")
            (desk / name).write_text("\n".join(lines) + "\n", encoding="utf-8")

        names = ["alpha.desktop", "beta.desktop", "a:b.desktop", "gamma delta.desktop", "zeta.desktop"]
        for n in names:
            app(n, str(icons / (n + ".png")))
        app("noicon.desktop", None)
        (desk / "readme.txt").write_text("x\n", encoding="utf-8")

        extra = """        onAppIconNamesChanged: {
            var m = {};
            for (var i = 0; i < rawItems.length; i++) if (rawItems[i].isApp) m[rawItems[i].name] = String(appIcon(rawItems[i].path));
            console.log("ICONS:" + JSON.stringify(m));
        }"""
        qs = self._run_harness(_qml(extra), home, cfg, {"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}"})
        lines: list[str] = []

        def icons_line(expect: list[str]):
            def pred(ln: str) -> bool:
                i = ln.find("ICONS:")
                if i < 0:
                    return False
                try:
                    m = json.loads(ln[i + 6:].strip())
                except json.JSONDecodeError:
                    return False
                return all(n in m and unquote(m[n]) == "file://" + str(icons / (n + ".png")) for n in expect)
            return pred

        self.assertTrue(tdw._read_lines_until(qs, icons_line(names), 15.0 if STRICT_TIMING else 45.0, lines), "icons never resolved:\n" + "\n".join(lines[-30:]))
        last = json.loads([ln for ln in lines if "ICONS:" in ln][-1].split("ICONS:", 1)[1])
        for n in names:
            self.assertEqual(unquote(last[n]), "file://" + str(icons / (n + ".png")), f"{n} got another file's icon: {last}")
        self.assertNotIn(".png", last["noicon.desktop"], f"a file without Icon= borrowed one: {last}")
        calls = log.read_text().split()
        self.assertEqual(calls[0], str(4 + len(names) + 1), f"first icon read was not one batched grep over all 6 launchers: {calls}")

        # files appearing while a read may still run: each new launcher still gets exactly its own icon
        more = [f"late{i}.desktop" for i in range(5)]
        for n in more:
            app(n, str(icons / (n + ".png")))
        self.assertTrue(tdw._read_lines_until(qs, icons_line(names + more), 15.0 if STRICT_TIMING else 45.0, lines), "late icons never resolved:\n" + "\n".join(lines[-30:]))
        last = json.loads([ln for ln in lines if "ICONS:" in ln][-1].split("ICONS:", 1)[1])
        for n in names + more:
            self.assertEqual(unquote(last[n]), "file://" + str(icons / (n + ".png")), f"{n} got another file's icon: {last}")
        # never one grep per icon: every call reads all launchers known at that scan
        self.assertTrue(all(int(c) >= 4 + len(names) + 1 for c in log.read_text().split()), log.read_text())

    def test_bug012_untrusted_desktop_file_asks_first_and_runs_nothing_when_refused(self) -> None:
        home, cfg, desk, bindir = self._home()
        logs = bindir.parent
        marker = logs / "EXEC_RAN"
        (desk / "evil.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName=evil\nExec=touch {marker}\n", encoding="utf-8")
        (desk / "evil.desktop").chmod(0o755)
        ok_marker = logs / "OK_RAN"
        (desk / "ok.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName=ok\nExec=touch {ok_marker}\n", encoding="utf-8")
        # the user refuses evil.desktop and accepts ok.desktop
        _stub(bindir, "zenity", f'printf "%s\\n" "$*" >> "{logs}/zenity.log"; case "$*" in *ok.desktop*) exit 0;; esac; exit 1')
        _stub(bindir, "notify-send", f'printf "%s\\n" "$*" >> "{logs}/notify.log"')
        for launcher in ("gio", "dex", "gtk-launch", "xdg-open"):
            _stub(bindir, launcher, f'printf "%s\\n" "$*" >> "{logs}/{launcher}.log"')

        extra = """        property bool opened: false
        onItemsChanged: if (items.length === 2 && !opened) { opened = true; openItem(items[0]); openItem(items[1]); console.log("OPENED"); }"""
        qs = self._run_harness(_qml(extra), home, cfg, {"PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}"})
        lines: list[str] = []
        self.assertTrue(tdw._read_lines_until(qs, lambda ln: "OPENED" in ln, 10.0 if STRICT_TIMING else 30.0, lines), "\n".join(lines[-20:]))
        notify = logs / "notify.log"
        deadline = time.monotonic() + (8 if STRICT_TIMING else 24)
        while time.monotonic() < deadline and not notify.exists():
            time.sleep(0.05)
        self.assertTrue(notify.exists(), "no 'Launcher blocked' notice after a refused prompt")
        self.assertIn("Launcher blocked", notify.read_text())
        zen = (logs / "zenity.log").read_text()
        self.assertIn(str(desk / "evil.desktop"), zen, "the user was not asked before running an untrusted launcher")
        time.sleep(0.3 if STRICT_TIMING else 1.0)
        self.assertFalse(marker.exists(), "Exec= ran although the prompt was refused")
        # the accepted one goes to gio launch (the stub only logs); the refused one reached no launcher at all
        deadline = time.monotonic() + (5 if STRICT_TIMING else 15)
        while time.monotonic() < deadline and not (logs / "gio.log").exists():
            time.sleep(0.05)
        self.assertEqual((logs / "gio.log").read_text().splitlines(), [f"launch -- {desk / 'ok.desktop'}"])
        self.assertIn(str(desk / "ok.desktop"), (logs / "zenity.log").read_text())
        for launcher in ("dex", "gtk-launch", "xdg-open"):
            self.assertFalse((logs / f"{launcher}.log").exists(), f"{launcher} ran a launcher directly")
        self.assertFalse(ok_marker.exists(), "Exec= ran outside gio launch")

    def test_e2e_bug001_desktop_inotifywait_dies_with_qs(self) -> None:
        home, cfg, desk, bindir = self._home()
        qs = self._run_harness(_qml(""), home, cfg)
        lines: list[str] = []
        self.assertTrue(tdw._read_lines_until(qs, lambda ln: "WATCH_READY:true" in ln, 10.0 if STRICT_TIMING else 30.0, lines), "\n".join(lines[-20:]))
        pids: list[int] = []
        deadline = time.monotonic() + (5 if STRICT_TIMING else 15)
        while time.monotonic() < deadline and not pids:
            for entry in pathlib.Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    st = (entry / "stat").read_text()
                    argv = (entry / "cmdline").read_bytes().split(b"\0")
                except OSError:
                    continue
                if int(st[st.rfind(")") + 2:].split()[1]) == qs.pid and pathlib.Path(argv[0].decode()).name == "inotifywait" \
                        and argv[-2].decode() == str(desk):
                    pids.append(int(entry.name))
            time.sleep(0.05)
        self.assertEqual(len(pids), 1, f"expected the Desktop inotifywait as a direct qs child, got {pids}")
        pid = pids[0]
        self.addCleanup(lambda: _alive(pid) and os.kill(pid, signal.SIGKILL))
        os.kill(qs.pid, signal.SIGKILL)
        qs.wait(timeout=5 if STRICT_TIMING else 15)
        deadline = time.monotonic() + (3 if STRICT_TIMING else 9)
        while time.monotonic() < deadline and _alive(pid):
            time.sleep(0.05)
        self.assertFalse(_alive(pid), f"inotifywait {pid} outlived qs (orphaned watcher on {desk})")


if __name__ == "__main__":
    unittest.main()
