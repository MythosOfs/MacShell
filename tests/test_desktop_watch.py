"""Headless regression test for MacShell/Desktop.qml XDG desktop folder watching."""
from __future__ import annotations

import json
import os
import pathlib
import select
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
import weakref

ROOT = pathlib.Path(__file__).resolve().parents[1]
MACSHELL_DIR = ROOT / "MacShell"


def _find_qs() -> str | None:
    env_qs = os.environ.get("MACSHELL_QS", "").strip()
    if env_qs and os.access(env_qs, os.X_OK):
        return env_qs
    manage = pathlib.Path.home() / ".local/share/quickshell-capture-fix/manage"
    if manage.is_file() and os.access(manage, os.X_OK):
        r = subprocess.run([str(manage), "select"], capture_output=True, text=True, timeout=5)
        cand = r.stdout.strip()
        if r.returncode == 0 and cand and os.access(cand, os.X_OK):
            return cand
    return shutil.which("qs")


def _child_inotifywait(parent_pid: int) -> dict[int, list[str]]:
    """pid -> argv of the inotifywait children."""
    cmds: dict[int, list[str]] = {}
    proc_root = pathlib.Path("/proc")
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            rparen = stat.rfind(")")
            if rparen < 0:
                continue
            ppid = int(stat[rparen + 2 :].split()[1])
            if ppid != parent_pid:
                continue
            argv = [x for x in (entry / "cmdline").read_bytes().split(b"\0") if x]
            if not argv:
                continue
            decoded = [a.decode("utf-8", errors="replace") for a in argv]
            if pathlib.Path(decoded[0]).name == "inotifywait":
                cmds[int(entry.name)] = decoded
        except OSError:
            continue
    return cmds


def _child_inotifywait_cmds(parent_pid: int) -> list[list[str]]:
    return list(_child_inotifywait(parent_pid).values())


def _watching(parent_pid: int, folder: pathlib.Path) -> bool:
    """The only inotifywait child names `folder` and holds its watch. The process exists some time before that, and
    a file created in between is never reported."""
    children = _child_inotifywait(parent_pid)
    if len(children) != 1:
        return False
    [(pid, argv)] = children.items()
    try:
        held = any("inotify wd:" in info.read_text() for info in pathlib.Path(f"/proc/{pid}/fdinfo").iterdir())
    except OSError:
        return False
    return held and argv[-1] == str(folder)


# Ends a wait for something that never comes. No test measures speed with it: how long a start or an event takes is up to
# the host's load. A shell that ends closes its pipe, which ends _read_lines_until at once.
HANG = 60.0


# Lines already read from a process's pipe but not yet handed to a predicate. One os.read can return several
# lines; the ones after a match belong to the next _read_lines_until call, not the bin.
_unread: weakref.WeakKeyDictionary[subprocess.Popen[str], str] = weakref.WeakKeyDictionary()


def _wait_until(pred, timeout: float, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(interval)
    return bool(pred())


def _read_lines_until(
    proc: subprocess.Popen[str],
    predicate,
    timeout: float,
    collected: list[str],
) -> bool:
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    deadline = time.monotonic() + timeout
    buf = _unread.pop(proc, "")
    while True:
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            collected.append(line)
            if predicate(line):
                _unread[proc] = buf
                return True
        if time.monotonic() >= deadline:
            break
        remaining = max(0.0, deadline - time.monotonic())
        ready, _, _ = select.select([fd], [], [], min(0.1, remaining))
        if ready:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            buf += chunk.decode("utf-8", errors="replace")
        elif proc.poll() is not None:
            break
    if buf:
        collected.append(buf)
        if predicate(buf):
            return True
    return False


QS_BIN = _find_qs()
HAS_HEADLESS_STACK = bool(
    QS_BIN and shutil.which("sway") and shutil.which("inotifywait") and shutil.which("xdg-user-dir")
)


@unittest.skipUnless(HAS_HEADLESS_STACK, "requires qs, sway, inotifywait, and xdg-user-dir")
class DesktopWatchTests(unittest.TestCase):
    def _run_harness(self, qml_body: str, home: pathlib.Path, cfg: pathlib.Path, extra_env: dict[str, str] | None = None):
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-deskwatch-"))
        self.addCleanup(shutil.rmtree, td, True)
        run_dir = td / "run"
        run_dir.mkdir(mode=0o700)
        sway_cfg = td / "sway.conf"
        sway_cfg.write_text("output HEADLESS-1 mode 1280x720\n", encoding="utf-8")

        base_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(cfg),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(home / ".local/state"),
            "XDG_RUNTIME_DIR": str(run_dir),
        }
        if extra_env:
            base_env.update(extra_env)

        sway_env = dict(base_env)
        sway_env.update({
            "WLR_BACKENDS": "headless",
            "WLR_RENDERER": "pixman",
            "WLR_LIBINPUT_NO_DEVICES": "1",
            "SWAYSOCK": str(run_dir / "sway.sock"),
        })
        sway = subprocess.Popen(
            ["sway", "-c", str(sway_cfg)],
            env=sway_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

        def _stop_proc(p: subprocess.Popen) -> None:
            try:
                if p.poll() is None:
                    try:
                        os.killpg(p.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        return
                    try:
                        p.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(p.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        p.wait(timeout=3)
            finally:
                if p.stdout is not None:
                    p.stdout.close()

        self.addCleanup(_stop_proc, sway)

        sock = None
        def _find_sock() -> bool:
            nonlocal sock
            socks = [
                x.name
                for x in run_dir.iterdir()
                if x.name.startswith("wayland-") and not x.name.endswith(".lock")
            ]
            if socks:
                sock = socks[0]
                return True
            return False

        _wait_until(lambda: _find_sock() or sway.poll() is not None, timeout=HANG)
        self.assertIsNotNone(sock, "headless sway did not create a Wayland socket")

        qml = td / "shell.qml"
        qml.write_text(qml_body, encoding="utf-8")

        qs_env = dict(base_env)
        qs_env.update({
            "WAYLAND_DISPLAY": sock,
            "QT_QPA_PLATFORM": "wayland",
            "QT_QUICK_BACKEND": "software",
        })
        assert QS_BIN is not None
        qs = subprocess.Popen(
            [QS_BIN, "-p", str(qml)],
            env=qs_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self.addCleanup(_stop_proc, qs)
        return qs

    @staticmethod
    def _on_file(path: pathlib.Path, action: str) -> str:
        """QML that runs `action` once the test has created `path`: the harness goes on when the test has looked, not
        after a time in which a busy host may not have run the test at all."""
        return f"""Process {{
        running: true
        command: ["sh", "-c", "until [ -e \\"$1\\" ]; do sleep 0.02; done", "sh", {json.dumps(str(path))}]
        onExited: {{ {action} }}
    }}"""

    def test_watches_xdg_desktop_dir_and_detects_new_file(self) -> None:
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-deskhome-"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "home"
        cfg = home / ".config"
        xdg_desk = home / "Schreibtisch"
        fallback_desk = home / "Desktop"
        cfg.mkdir(parents=True)
        xdg_desk.mkdir(parents=True)
        (cfg / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Schreibtisch"\n', encoding="utf-8")
        (xdg_desk / "initial.txt").write_text("initial\n", encoding="utf-8")

        qml = f"""
import QtQuick
import Quickshell
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    MS.Desktop {{
        id: desk
        onRawItemsChanged: console.log("ITEMS:" + JSON.stringify(rawItems.map(x => x.name)))
        onDeskWatchReadyChanged: console.log("WATCH_READY:" + deskWatchReady + " DIR:" + dir)
    }}
}}
"""
        qs = self._run_harness(qml, home, cfg)
        lines: list[str] = []

        saw_ready = _read_lines_until(
            qs,
            lambda line: "WATCH_READY:true" in line,
            timeout=HANG,
            collected=lines,
        )
        self.assertTrue(saw_ready, "Desktop never became watch-ready:\n" + "\n".join(lines))

        # Wait briefly for inotifywait to spawn once deskWatchReady flips true.
        cmds: list[list[str]] = []
        def _got_inotify() -> bool:
            nonlocal cmds
            cmds = _child_inotifywait_cmds(qs.pid)
            return bool(cmds)
        _wait_until(_got_inotify, timeout=HANG, interval=0.02)

        self.assertEqual(
            len(cmds),
            1,
            f"expected exactly 1 inotifywait child, got {cmds}\nlogs:\n" + "\n".join(lines),
        )
        self.assertEqual(
            cmds[0][-1],
            str(xdg_desk),
            f"inotifywait watched wrong dir: {cmds[0]} (expected {xdg_desk})",
        )
        self.assertFalse(
            fallback_desk.exists(),
            f"fallback dir {fallback_desk} should not be created when XDG desktop dir is {xdg_desk}",
        )

        # Ensure initial listing loaded.
        def _has_name(name: str) -> bool:
            for ln in lines:
                idx = ln.find("ITEMS:")
                if idx >= 0:
                    try:
                        if name in json.loads(ln[idx + 6 :].strip()):
                            return True
                    except json.JSONDecodeError:
                        pass
            return False

        if not _has_name("initial.txt"):
            _read_lines_until(
                qs,
                lambda ln: "ITEMS:" in ln and "initial.txt" in ln,
                timeout=HANG,
                collected=lines,
            )
        self.assertTrue(
            _has_name("initial.txt"),
            "initial.txt did not appear in rawItems:\n" + "\n".join(lines),
        )

        # Now create a brand-new file in ~/Schreibtisch and verify the watcher updates rawItems.
        self.assertTrue(_wait_until(lambda: _watching(qs.pid, xdg_desk), HANG), "inotifywait set no watch")
        (xdg_desk / "new-item.txt").write_text("hello\n", encoding="utf-8")
        saw_new = _read_lines_until(
            qs,
            lambda ln: "ITEMS:" in ln and "new-item.txt" in ln,
            timeout=HANG,
            collected=lines,
        )
        self.assertTrue(
            saw_new and _has_name("new-item.txt"),
            "new-item.txt created in XDG desktop dir did not appear in rawItems:\n" + "\n".join(lines),
        )

    def test_restarts_watcher_when_xdg_desktop_changes(self) -> None:
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-deskdirchange-"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "home"
        cfg = home / ".config"
        dir_a = home / "Schreibtisch"
        dir_b = home / "Buro"
        cfg.mkdir(parents=True)
        dir_a.mkdir(parents=True)
        dir_b.mkdir(parents=True)
        (cfg / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Schreibtisch"\n', encoding="utf-8")
        (dir_a / "from-a.txt").write_text("a\n", encoding="utf-8")
        (dir_b / "from-b.txt").write_text("b\n", encoding="utf-8")

        qml = f"""
import QtQuick
import Quickshell
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    MS.Desktop {{
        id: desk
        onRawItemsChanged: console.log("ITEMS:" + JSON.stringify(rawItems.map(x => x.name)))
        onDeskWatchReadyChanged: console.log("WATCH_READY:" + deskWatchReady + " DIR:" + dir)
    }}
    Timer {{
        id: switchDir
        interval: 300
        running: desk.deskWatchReady
        onTriggered: {{
            desk.xdgDesktop = {json.dumps(str(dir_b))};
            console.log("SWITCHED_DIR:" + desk.dir);
        }}
    }}
}}
"""
        qs = self._run_harness(qml, home, cfg)
        lines: list[str] = []

        saw_switch = _read_lines_until(
            qs,
            lambda ln: "SWITCHED_DIR:" in ln,
            timeout=HANG,
            collected=lines,
        )
        self.assertTrue(saw_switch, "did not reach SWITCHED_DIR:\n" + "\n".join(lines))

        cmds: list[list[str]] = []
        def _switched_inotify() -> bool:
            nonlocal cmds
            cmds = _child_inotifywait_cmds(qs.pid)
            return len(cmds) == 1 and cmds[0][-1] == str(dir_b)
        _wait_until(_switched_inotify, timeout=HANG, interval=0.02)

        self.assertEqual(len(cmds), 1, f"expected 1 inotifywait after dir change, got {cmds}")
        self.assertEqual(
            cmds[0][-1],
            str(dir_b),
            f"inotifywait did not restart onto new dir {dir_b}: {cmds[0]}",
        )

        self.assertTrue(_wait_until(lambda: _watching(qs.pid, dir_b), HANG), "inotifywait set no watch")
        (dir_b / "added-in-b.txt").write_text("b2\n", encoding="utf-8")
        saw_b2 = _read_lines_until(
            qs,
            lambda ln: "ITEMS:" in ln and "added-in-b.txt" in ln,
            timeout=HANG,
            collected=lines,
        )
        self.assertTrue(
            saw_b2,
            "added-in-b.txt did not appear after dir change:\n" + "\n".join(lines),
        )

    def test_turning_desktop_icons_off_live_clears_them_and_stops_watching(self) -> None:
        """desktopIcons true -> false -> true in one run: no ghost icons, no scan while off, the files are back afterwards."""
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-desktoggle-"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "home"
        cfg = home / ".config"
        xdg_desk = home / "Schreibtisch"
        cfg.mkdir(parents=True)
        xdg_desk.mkdir(parents=True)
        (cfg / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Schreibtisch"\n', encoding="utf-8")
        (xdg_desk / "one.txt").write_text("1\n", encoding="utf-8")

        qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    QtObject {{ id: fakeDock; property bool desktopIcons: true }}
    QtObject {{ id: fakeHub; property var dock: fakeDock }}
    MS.Desktop {{
        id: desk
        hub: fakeHub
        onRawItemsChanged: {{
            console.log("ITEMS:" + JSON.stringify(rawItems.map(x => x.name)));
            if (step === 0 && rawItems.length === 1) {{ step = 1; off.start(); }}
        }}
        property int step: 0
        property int seqOff: 0
    }}
    // the switch goes off while a scan is running: its late result must be dropped
    Timer {{ id: off; interval: 300; onTriggered: {{
        desk.lastScanText = "";
        desk.scan();
        fakeDock.desktopIcons = false;
        desk.seqOff = desk.scanSeq;
        console.log("OFF:" + desk.items.length + " bind=" + desk.emptyBindWanted);
    }} }}
    {self._on_file(td / "looked", "still.start();")}
    Timer {{ id: still; interval: 1500; onTriggered: {{
        console.log("STILL:" + desk.items.length + " scans=" + (desk.scanSeq - desk.seqOff));
        fakeDock.desktopIcons = true;
        console.log("ON");
    }} }}
}}
"""
        qs = self._run_harness(qml, home, cfg)
        lines: list[str] = []
        self.assertTrue(_read_lines_until(qs, lambda ln: "OFF:" in ln, HANG, lines), "\n".join(lines))
        self.assertIn("OFF:0 bind=true", lines[-1])
        self.assertTrue(_wait_until(lambda: not _child_inotifywait_cmds(qs.pid), HANG), "the watcher outlived the switch")
        (xdg_desk / "two.txt").write_text("2\n", encoding="utf-8")
        (td / "looked").touch()
        self.assertTrue(_read_lines_until(qs, lambda ln: "STILL:" in ln, HANG, lines), "\n".join(lines))
        self.assertIn("STILL:0 scans=0", lines[-1])
        self.assertTrue(
            _read_lines_until(qs, lambda ln: "ITEMS:" in ln and "one.txt" in ln and "two.txt" in ln, HANG, lines),
            "the icons did not come back:\n" + "\n".join(lines),
        )

    def test_desktop_init_follows_desktop_icons(self) -> None:
        """Item 297 R4-6: with desktopIcons off neither xdg-user-dir nor the folder SVGs run; turning it on initializes."""
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-deskgate-"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "home"
        cfg = home / ".config"
        xdg_desk = home / "Schreibtisch"
        cfg.mkdir(parents=True)
        xdg_desk.mkdir(parents=True)
        (cfg / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Schreibtisch"\n', encoding="utf-8")

        qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    QtObject {{ id: fakeDock; property bool desktopIcons: false }}
    QtObject {{ id: fakeHub; property var dock: fakeDock }}
    MS.Desktop {{
        id: desk
        hub: fakeHub
        onXdgDesktopChanged: console.log("XDG:" + xdgDesktop)
        onFolderIconsReadyChanged: console.log("FOLDER:" + folderIconsReady)
    }}
    {self._on_file(td / "looked", 'console.log("TOGGLE"); fakeDock.desktopIcons = true')}
    Timer {{ interval: 400; running: true; onTriggered: console.log("EARLY:xdg=[" + desk.xdgDesktop + "] folder=" + desk.folderIconsReady) }}
}}
"""
        qs = self._run_harness(qml, home, cfg)
        lines: list[str] = []
        svg_dir = home / ".cache" / "macshell" / "desktop-folders"

        saw_early = _read_lines_until(qs, lambda ln: "EARLY:" in ln, timeout=HANG, collected=lines)
        self.assertTrue(saw_early, "no EARLY line:\n" + "\n".join(lines))
        early = next(ln for ln in lines if "EARLY:" in ln)
        self.assertIn("xdg=[]", early, f"xdg-user-dir ran while desktopIcons was false: {early}")
        self.assertIn("folder=false", early, f"folder SVGs ran while desktopIcons was false: {early}")
        self.assertFalse(svg_dir.exists() and any(svg_dir.iterdir()), "folder SVGs exist before desktopIcons was enabled")
        (td / "looked").touch()

        saw_toggle = _read_lines_until(qs, lambda ln: "TOGGLE" in ln, timeout=HANG, collected=lines)
        self.assertTrue(saw_toggle, "no TOGGLE line:\n" + "\n".join(lines))
        saw_folder = _read_lines_until(qs, lambda ln: "FOLDER:true" in ln, timeout=HANG, collected=lines)
        self.assertTrue(saw_folder, "folder SVGs did not run after desktopIcons was enabled:\n" + "\n".join(lines))
        def is_xdg(ln):
            return "XDG:" + str(xdg_desk) in ln
        # either of the two may finish first
        saw_xdg = any(map(is_xdg, lines)) or _read_lines_until(qs, is_xdg, timeout=HANG, collected=lines)
        self.assertTrue(saw_xdg, "xdg-user-dir did not run after desktopIcons was enabled:\n" + "\n".join(lines))

        svgs = sorted(p.name for p in svg_dir.iterdir()) if svg_dir.is_dir() else []
        self.assertEqual(len(svgs), 8, f"expected the 8 folder SVGs, got {svgs}")

    def test_watcher_comes_back_after_desktop_folder_is_deleted(self) -> None:
        """MAC-031: inotifywait ends with the deleted folder; after the backoff the folder is recreated and watched again."""
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-deskgone-"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "home"
        cfg = home / ".config"
        xdg_desk = home / "Schreibtisch"
        cfg.mkdir(parents=True)
        xdg_desk.mkdir(parents=True)
        (cfg / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Schreibtisch"\n', encoding="utf-8")

        qml = f"""
import QtQuick
import Quickshell
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    MS.Desktop {{
        id: desk
        onRawItemsChanged: console.log("ITEMS:" + JSON.stringify(rawItems.map(x => x.name)))
        onDeskWatchReadyChanged: console.log("WATCH_READY:" + deskWatchReady)
    }}
}}
"""
        qs = self._run_harness(qml, home, cfg, extra_env={"MACSHELL_WATCHER_RETRY_MS": "250"})
        lines: list[str] = []
        self.assertTrue(_read_lines_until(qs, lambda ln: "WATCH_READY:true" in ln, timeout=HANG, collected=lines),
                        "Desktop never became watch-ready:\n" + "\n".join(lines))
        self.assertTrue(_wait_until(lambda: _watching(qs.pid, xdg_desk), HANG), "no initial inotifywait")
        first = set(_child_inotifywait(qs.pid))

        shutil.rmtree(xdg_desk)
        # by pid, because the 250 ms without a watcher can pass while this process gets no CPU
        self.assertTrue(_wait_until(lambda: not first & set(_child_inotifywait(qs.pid)), HANG),
                        "inotifywait should end with its folder")
        self.assertTrue(_wait_until(lambda: _watching(qs.pid, xdg_desk), HANG),
                        "watcher did not come back after the backoff:\n" + "\n".join(lines))
        self.assertTrue(xdg_desk.is_dir(), "Desktop folder was not recreated")

        (xdg_desk / "after-restart.txt").write_text("x\n", encoding="utf-8")
        self.assertTrue(
            _read_lines_until(qs, lambda ln: "ITEMS:" in ln and "after-restart.txt" in ln, timeout=HANG, collected=lines),
            "new file after the restart did not show up:\n" + "\n".join(lines),
        )

    def test_watcher_retry_backs_off_and_stops_when_inactive(self) -> None:
        """MAC-031: a watcher that keeps dying restarts with a growing delay, and not at all once it is switched off."""
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-retry-"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "home"
        cfg = home / ".config"
        cfg.mkdir(parents=True)

        qml = f"""
import QtQuick
import Quickshell
import Quickshell.Io
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    property bool on: true
    property int exits: 0
    Process {{
        id: dying
        running: retry.active && retry.wanted
        command: ["true"]
        onStarted: console.log("START:" + Date.now())
        onExited: {{
            retry.exited();
            console.log("DELAY:" + retry.interval);
            exits++;
            if (exits === 3) Qt.callLater(turnOff);
        }}
    }}
    MS.WatcherRetry {{ id: retry; active: on }}
    function turnOff() {{ on = false; console.log("OFF:running=" + retry.running + ":wanted=" + retry.wanted) }}
}}
"""
        qs = self._run_harness(qml, home, cfg, extra_env={"MACSHELL_WATCHER_RETRY_MS": "250"})
        lines: list[str] = []
        self.assertTrue(_read_lines_until(qs, lambda ln: "OFF:" in ln, timeout=HANG, collected=lines),
                        "no OFF line:\n" + "\n".join(lines))
        off = next(ln for ln in lines if "OFF:" in ln)
        # switching off must drop the pending 1000 ms restart instead of letting it fire
        self.assertIn("OFF:running=false:wanted=true", off, "\n".join(lines))
        _read_lines_until(qs, lambda ln: False, timeout=1.2, collected=lines)
        starts = [int(ln.split("START:")[1]) for ln in lines if "START:" in ln]
        # t=0, +250 ms (the un-timed first exit resets), +500 ms (doubled after a quick exit); then OFF stops the next 1000 ms
        self.assertEqual(len(starts), 3, "\n".join(lines))
        self.assertEqual([int(ln.split("DELAY:")[1]) for ln in lines if "DELAY:" in ln], [250, 500, 1000])
        # and it does wait that long; how much longer is up to the host
        gaps = [b - a for a, b in zip(starts, starts[1:])]
        self.assertTrue(gaps[0] >= 200 and gaps[1] >= 400, f"gaps {gaps}")

    def test_invalid_saved_maps_fall_back_to_empty(self) -> None:
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-deskinvalid-"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "home"
        cfg = home / ".config"
        xdg_desk = home / "Schreibtisch"
        cfg.mkdir(parents=True)
        xdg_desk.mkdir(parents=True)
        (cfg / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Schreibtisch"\n', encoding="utf-8")
        state = home / ".config" / "macshell"
        state.mkdir(parents=True)
        for name in ("desktop.json", "desktop-colors.json", "desktop-glyphs.json", "desktop-emojis.json"):
            (state / name).write_text("null\n", encoding="utf-8")

        qml = f"""
import QtQuick
import Quickshell
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    MS.Desktop {{ id: desk }}
    Timer {{
        interval: 700; running: true
        onTriggered: {{
            var maps = [desk.places, desk.folderColors, desk.folderGlyphs, desk.folderEmoji];
            console.log("MAPS:" + maps.map(function (m) {{ return !!m && typeof m === "object" && !Array.isArray(m); }}).join(","));
            console.log("ICON:" + desk.iconSourceFor({{ kind: "File", isDir: false, isApp: false, path: "/nonexistent" }}));
        }}
    }}
}}
"""
        qs = self._run_harness(qml, home, cfg)
        lines: list[str] = []
        self.assertTrue(_read_lines_until(qs, lambda ln: "ICON:" in ln, timeout=HANG, collected=lines),
                        "desktop did not report saved maps:\n" + "\n".join(lines))
        self.assertIn("MAPS:true,true,true,true", "\n".join(lines))
        self.assertNotIn("TypeError", "\n".join(lines))

    def test_missing_icon_uses_fallback(self) -> None:
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-deskicon-"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "home"
        cfg = home / ".config"
        cfg.mkdir(parents=True)

        qml = f"""
import QtQuick
import Quickshell
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    function fallback(icon) {{
        for (var i = 0; i < icon.children.length; i++)
            if (icon.children[i].objectName === "fallbackIcon") return String(icon.children[i].source);
        return "no fallback image";
    }}
    MS.DesktopIcon {{
        id: good
        iconUrl: "{(MACSHELL_DIR / "assets").as_uri()}/apps-dock.svg"
        item: ({{ name: "y.png", path: "/y.png", isDir: false, isApp: false, kind: "Image" }})
    }}
    MS.DesktopIcon {{
        id: bad
        iconUrl: "file:///nonexistent/macshell-missing-icon.png"
        item: ({{ name: "x.png", path: "/x.png", isDir: false, isApp: false, kind: "Image" }})
    }}
    MS.DesktopIcon {{
        id: empty
        iconUrl: ""
        item: ({{ name: "folder", path: "/folder", isDir: true, isApp: false, kind: "Folder" }})
    }}
    Timer {{
        property int n: 0
        interval: 50; repeat: true; running: true
        // images load in a thread: report once the missing one has failed, not before 700 ms and after 10 s in any case
        onTriggered: if (++n >= 14 && (bad.iconFailed || n >= 200)) {{ stop(); console.log("ICONS:" + JSON.stringify({{
            failed: bad.iconFailed,
            bad: fallback(bad),
            good: fallback(good),
            badGlyph: bad.fallbackGlyph,
            empty: fallback(empty),
            emptyGlyph: empty.fallbackGlyph
        }})); }}
    }}
}}
"""
        qs = self._run_harness(qml, home, cfg)
        lines: list[str] = []
        self.assertTrue(_read_lines_until(qs, lambda ln: "ICONS:" in ln, timeout=HANG, collected=lines),
                        "icons did not report:\n" + "\n".join(lines))
        raw = next(ln for ln in lines if "ICONS:" in ln).split("ICONS:", 1)[1]
        out = json.loads(raw)
        self.assertTrue(out["failed"], out)
        self.assertIn("image-x-generic", out["bad"], out)
        self.assertEqual(out["good"], "", out)
        self.assertEqual(out["badGlyph"], "image-x-generic", out)
        self.assertEqual(out["emptyGlyph"], "folder", out)
        self.assertIn("folder", out["empty"], out)

    def test_watcher_retry_default_ladder_without_env(self) -> None:
        """MAC-031: without the env override the retry ladder is exactly 5000 -> 10000 -> ... -> 300000 ms."""
        td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-retry-default-"))
        self.addCleanup(shutil.rmtree, td, True)
        home = td / "home"
        cfg = home / ".config"
        cfg.mkdir(parents=True)

        qml = f"""
import QtQuick
import Quickshell
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    MS.WatcherRetry {{ id: retry }}
    Timer {{
        interval: 50
        running: true
        onTriggered: {{
            console.log("CFG:" + retry.baseDelayMs + ":" + retry.quickExitMs + ":" + retry.maxDelayMs);
            retry.active = true;
            var ladder = [];
            for (var i = 0; i < 8; i++) {{
                retry.restartedAt = Date.now();
                retry.wanted = true;
                retry.exited();
                ladder.push(retry.interval);
            }}
            retry.stop();
            console.log("LADDER:" + ladder.join(","));
            retry.restartedAt = Date.now() - 60000;
            retry.wanted = true;
            retry.exited();
            retry.stop();
            console.log("RESET:" + retry.interval + ":" + retry.backoff);
        }}
    }}
}}
"""
        qs = self._run_harness(qml, home, cfg)
        lines: list[str] = []
        self.assertTrue(_read_lines_until(qs, lambda ln: "RESET:" in ln, timeout=HANG, collected=lines),
                        "retry ladder never ran:\n" + "\n".join(lines))
        self.assertIn("CFG:5000:30000:300000", "\n".join(lines))
        self.assertIn("LADDER:10000,20000,40000,80000,160000,300000,300000,300000", "\n".join(lines))
        self.assertIn("RESET:5000:5000", "\n".join(lines))

    def test_watcher_retry_env_can_only_shorten_the_delay(self) -> None:
        """MAC-031: MACSHELL_WATCHER_RETRY_MS never lengthens the delay and never allows a tight respawn loop."""
        qml = f"""
import QtQuick
import Quickshell
import "{MACSHELL_DIR.as_uri()}" as MS

ShellRoot {{
    MS.WatcherRetry {{ id: retry }}
    Timer {{ interval: 50; running: true; onTriggered: console.log("BASE:" + retry.baseDelayMs) }}
}}
"""
        for value in ("60000", "10"):
            with self.subTest(value=value):
                td = pathlib.Path(tempfile.mkdtemp(prefix="macshell-retry-env-"))
                self.addCleanup(shutil.rmtree, td, True)
                cfg = td / "home" / ".config"
                cfg.mkdir(parents=True)
                qs = self._run_harness(qml, td / "home", cfg, extra_env={"MACSHELL_WATCHER_RETRY_MS": value})
                lines: list[str] = []
                self.assertTrue(_read_lines_until(qs, lambda ln: "BASE:" in ln, timeout=HANG, collected=lines),
                                "no output:\n" + "\n".join(lines))
                self.assertRegex("\n".join(lines), r"BASE:5000\b")


if __name__ == "__main__":
    unittest.main()
