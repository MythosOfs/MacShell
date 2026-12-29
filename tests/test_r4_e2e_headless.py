"""R4-Wave 9 (Item 552): Permanent 0-GPU headless `qs -p` E2E suite (Tests A, A2, B, C).

Runs strictly offscreen with software Qt Quick backend, isolated HOME/XDG/runtime dirs,
and guaranteed PID cleanup on exit. No live Wayland session, compositor, or GPU is touched.
"""
from __future__ import annotations

import atexit
import concurrent.futures
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
import unittest

from strict_timing import STRICT_TIMING
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HAS_QS = shutil.which("qs") is not None

_TRACKED_PIDS: set[int] = set()
_PID_LOCK = threading.Lock()


def _kill_pid(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.02)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


@atexit.register
def _cleanup_all_pids() -> None:
    with _PID_LOCK:
        pids = list(_TRACKED_PIDS)
        _TRACKED_PIDS.clear()
    for pid in pids:
        _kill_pid(pid)


def _track_proc(proc: subprocess.Popen) -> None:
    with _PID_LOCK:
        _TRACKED_PIDS.add(proc.pid)


def _untrack_pid(pid: int) -> None:
    with _PID_LOCK:
        _TRACKED_PIDS.discard(pid)


def _stop_proc(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.5)
    finally:
        _untrack_pid(proc.pid)


def _base_env(home: Path, cfg: Path, cache: Path, state: Path, run: Path, extra: dict | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK"):
        env.pop(k, None)
    env.update({
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(cfg),
        "XDG_CACHE_HOME": str(cache),
        "XDG_STATE_HOME": str(state),
        "XDG_RUNTIME_DIR": str(run),
        "QT_QPA_PLATFORM": "offscreen",
        "QT_QUICK_BACKEND": "software",
        "QT_FORCE_STDERR_LOGGING": "1",
        "QSG_RHI_BACKEND": "opengl",
        "TMPDIR": "/tmp",
        "MACSHELL_E2E": "0",
        "MACSHELL_RENDERED_SCROLL": "0",
    })
    if extra:
        env.update(extra)
    return env


def _make_sandbox(prefix: str) -> tuple[tempfile.TemporaryDirectory, Path, Path, Path, Path, Path, Path]:
    td = tempfile.TemporaryDirectory(prefix=prefix)
    base = Path(td.name)
    home = base / "h"
    cfg = base / "c"
    cache = home / ".cache"
    state = home / ".local" / "state"
    run = base / "r"
    proj = base / "p"
    for d in (home, cfg, cache, state, proj):
        d.mkdir(parents=True, exist_ok=True)
    run.mkdir(parents=True, exist_ok=True)
    os.chmod(run, 0o700)
    return td, home, cfg, cache, state, run, proj


def transform_panels(src: str) -> str:
    """Test-only rewrite (R4-BUG-032): offscreen Qt has no wlr-layer-shell backend for PanelWindow."""
    out: list[str] = []
    panel_indent: int | None = None
    for line in src.splitlines():
        m = re.match(r"^(\s*)(?:sourceComponent:\s*)?PanelWindow\s*\{", line)
        if m:
            panel_indent = len(m.group(1))
            out.append(re.sub(r"PanelWindow\s*\{", "FloatingWindow {", line))
            continue
        if panel_indent is not None:
            ind = len(line) - len(line.lstrip())
            if line.strip() != "" and ind <= panel_indent:
                panel_indent = None
            elif ind == panel_indent + 4 and re.match(
                r"^\s*(anchors\b|exclusionMode\s*:|WlrLayershell\.|Binding\s*\{[^}]*property:\s*\"margins\.)",
                line,
            ):
                continue
        out.append(line)
    return "\n".join(out) + "\n"


def _copy_tree(src: Path, dst: Path, keep_suffixes: tuple[str, ...] | None = None,
               keep_rel: tuple[str, ...] = (), skip: tuple[str, ...] = ()) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    keep_files = set(keep_rel)
    skip_files = set(skip)

    def copy_dir(sdir: Path, ddir: Path) -> None:
        ddir.mkdir(parents=True, exist_ok=True)
        with os.scandir(sdir) as entries:
            for entry in entries:
                rel = (sdir / entry.name).relative_to(src).as_posix()
                if rel in skip_files:
                    continue
                src_path = Path(entry.path)
                dst_path = ddir / entry.name
                if entry.is_symlink():
                    dst_path.symlink_to((src_path.parent / os.readlink(src_path)).resolve())
                elif entry.is_dir(follow_symlinks=False):
                    copy_dir(src_path, dst_path)
                elif keep_suffixes is None or src_path.suffix in keep_suffixes or rel in keep_files:
                    shutil.copy2(src_path, dst_path, follow_symlinks=False)

    copy_dir(src, dst)


def _filter_qml_warnings(output: str) -> list[str]:
    bad: list[str] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line:
            continue
        # Environment banner: Quickshell built against Qt 6.x.y, running 6.x.z.
        if "built against Qt" in line or "Running Quickshell" in line:
            continue
        if any(tok in line for tok in ("Unable to assign", "ReferenceError", "TypeError", "ERROR:", "WARN:", "CRITICAL:", "Binding loop", "QML ")):
            if "built against Qt" not in line and "Module 'Quickshell" not in line:
                bad.append(line)
    return bad


def _proc_rss_kb(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


def _ipc_call(proj: Path, env: dict[str, str], *args: str, timeout: float = 2.0) -> str:
    r = subprocess.run(
        ["qs", "-p", str(proj), "ipc", "call", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return r.stdout.strip()


def _wait_ipc_state(proj: Path, env: dict[str, str], want: str, timeout: float = 5.0) -> str:
    end = time.monotonic() + timeout
    last = ""
    while time.monotonic() < end:
        last = _ipc_call(proj, env, "lockscreen", "state")
        if last == want:
            return last
        time.sleep(0.08)
    return last


def _wait_pid_gone(pid: int, timeout: float = 2.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            st = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0]
            if st == "Z":
                return True
        except OSError:
            return True
        time.sleep(0.03)
    return False


class MacLockHeadlessE2E(unittest.TestCase):
    """Tests A and A2 from Item 552 round 4 audit."""

    def setUp(self) -> None:
        self.assertTrue(HAS_QS, "qs (Quickshell) not installed")

    def test_a_maclock_ipc_state_machine(self) -> None:
        """A: ready -> lock -> busy -> (lockConfirmT timeout) -> ready -> relock -> busy in < 6 s."""
        t0 = time.monotonic()
        td, home, cfg, cache, state, run, proj = _make_sandbox("r4e2e-a-")
        self.addCleanup(td.cleanup)
        _copy_tree(ROOT / "MacLock", proj, keep_suffixes=(".qml", ".js", ".py", ".sh", ".frag", ".qsb", ".lua"))
        shell_qml = proj / "shell.qml"
        shell_qml.write_text(transform_panels(shell_qml.read_text(encoding="utf-8")), encoding="utf-8")
        env = _base_env(home, cfg, cache, state, run, {"MACLOCK_DAEMON": "1"})

        proc = subprocess.Popen(
            ["qs", "-p", str(proj)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        _track_proc(proc)
        try:
            self.assertEqual(_wait_ipc_state(proj, env, "ready", 2.5), "ready")
            _ipc_call(proj, env, "lockscreen", "lock")
            self.assertEqual(_wait_ipc_state(proj, env, "busy", 1.0), "busy")
            # Offscreen ext-session-lock is unavailable; lockConfirmT releases back to ready.
            self.assertEqual(_wait_ipc_state(proj, env, "ready", 4.5), "ready")
            _ipc_call(proj, env, "lockscreen", "lock")
            self.assertEqual(_wait_ipc_state(proj, env, "busy", 1.0), "busy")
        finally:
            _stop_proc(proc)
            if proc.stderr:
                proc.stderr.close()

        self.assertTrue(_wait_pid_gone(proc.pid), "MacLock daemon did not exit cleanly")
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 30.0, f"Test A took {elapsed:.2f}s (limit 30.0s)")
        if STRICT_TIMING:
            self.assertLess(elapsed, 6.0, f"Test A took {elapsed:.2f}s (limit 6.0s)")

    def test_a2_lock_via_ipc_concurrency_storm(self) -> None:
        """A2: 6 parallel lock-via-ipc.sh calls start exactly 1 daemon and leave 0 processes after cleanup."""
        t0 = time.monotonic()
        td, home, cfg, cache, state, run, proj = _make_sandbox("r4e2e-a2-")
        self.addCleanup(td.cleanup)
        _copy_tree(ROOT / "MacLock", proj, keep_suffixes=(".qml", ".js", ".py", ".sh", ".frag", ".qsb", ".lua"))
        shell_qml = proj / "shell.qml"
        shell_qml.write_text(transform_panels(shell_qml.read_text(encoding="utf-8")), encoding="utf-8")

        shim_dir = Path(td.name) / "bin"
        shim_dir.mkdir()
        pids_file = Path(td.name) / "daemon.pids"
        real_qs = shutil.which("qs")
        assert real_qs
        shim = shim_dir / "qs"
        shim.write_text(
            "#!/bin/sh\n"
            f'REAL_QS="{real_qs}"\n'
            f'PROJ="{proj}"\n'
            f'PIDF="{pids_file}"\n'
            'if [ "${1:-}" = "-c" ] && [ "${2:-}" = "MacLock" ]; then\n'
            '  shift 2\n'
            '  if [ "$#" -eq 0 ]; then\n'
            '    echo "$$" >> "$PIDF"\n'
            '    exec "$REAL_QS" -p "$PROJ"\n'
            '  fi\n'
            '  exec "$REAL_QS" -p "$PROJ" "$@"\n'
            'fi\n'
            'exec "$REAL_QS" "$@"\n',
            encoding="utf-8",
        )
        shim.chmod(0o755)
        env = _base_env(home, cfg, cache, state, run, {"PATH": f"{shim_dir}:{os.environ['PATH']}"})
        script = proj / "lock-via-ipc.sh"

        def run_once() -> subprocess.CompletedProcess:
            return subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True, timeout=6)

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(lambda _: run_once(), range(6)))
            for r in results:
                self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(pids_file.exists(), "no daemon pid recorded")
            pids = [int(x) for x in pids_file.read_text(encoding="utf-8").split() if x.strip()]
            self.assertEqual(len(set(pids)), 1, f"expected exactly 1 daemon, got {pids}")
        finally:
            if pids_file.exists():
                for x in pids_file.read_text(encoding="utf-8").split():
                    if x.strip().isdigit():
                        pid = int(x.strip())
                        _kill_pid(pid)
                        self.assertTrue(_wait_pid_gone(pid), f"daemon pid {pid} survived cleanup")

        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 30.0, f"Test A2 took {elapsed:.2f}s (limit 30.0s)")
        if STRICT_TIMING:
            self.assertLess(elapsed, 6.0, f"Test A2 took {elapsed:.2f}s (limit 6.0s)")


class MacShellHeadlessE2E(unittest.TestCase):
    """Tests B and C from Item 552 round 4 audit."""

    def setUp(self) -> None:
        self.assertTrue(HAS_QS, "qs (Quickshell) not installed")

    def test_b_qml_runtime_probe_100x_open_close(self) -> None:
        """B: ClockApp + QuickLook + AboutApp + CaptureSuite, 100x QuickLook/AboutApp open/close -> 0 QML warnings."""
        t0 = time.monotonic()
        td, home, cfg, cache, state, run, proj = _make_sandbox("r4e2e-b-")
        self.addCleanup(td.cleanup)
        _copy_tree(ROOT / "MacShell", proj, keep_suffixes=(".qml", ".js", ".frag", ".qsb"),
                   keep_rel=("assets/about-info.sh", "assets/image-dims.py", "assets/spotlight-search.py",
                             "assets/spotlight_search_core.py", "assets/spotlight-providers.py",
                             "assets/spotlight_providers_core.py", "assets/spotlight_index_core.py",
                             "assets/_launcher_boot.py"),
                   skip=("MacBar.qml", "shell.qml"))
        for qml in ("ClockApp.qml", "QuickLook.qml", "AboutApp.qml", "CaptureSuite.qml", "WindowDecor.qml"):
            p = proj / qml
            p.write_text(transform_panels(p.read_text(encoding="utf-8")), encoding="utf-8")

        (cfg / "macbar").mkdir(parents=True, exist_ok=True)
        (cfg / "macshell").mkdir(parents=True, exist_ok=True)

        harness = (
            "import QtQuick\n"
            "import Quickshell\n"
            "ShellRoot {\n"
            "    settings.watchFiles: false\n"
            "    QtObject {\n"
            "        id: mockDock\n"
            "        property bool darkMode: true\n"
            "        property string fontFamily: 'sans-serif'\n"
            "        property color accent: '#0A84FF'\n"
            "        property bool settingsGlass: false\n"
            "        property string glassState: 'disabled'\n"
            "        property string glassShaderUrl: ''\n"
            "        property real glassLiquid: 1.0\n"
            "        property real glassRim: 0.45\n"
            "        property real glassGrain: 0.03\n"
            "        property real glassOpacity: 0.42\n"
            "        function startGlass() {}\n"
            "    }\n"
            "    QtObject {\n"
            "        id: mockBar\n"
            "        function trimVram() {}\n"
            "        property bool darkMode: true\n"
            "        property bool use24h: true\n"
            "        property real uiScale: 1.0\n"
            "        property bool reduceMotion: true\n"
            "        property string terminal: 'kitty'\n"
            "        property color menuBorderColor: '#8A9AB5'\n"
            "        property bool showBorders: false\n"
            "        property bool increaseContrast: false\n"
            "        property url glassShaderUrl: ''\n"
            "        property real glassOpacity: 0.42\n"
            "        property real glassIntensity: 1.0\n"
            "        property real glassLiquid: 1.0\n"
            "        property real glassRim: 0.45\n"
            "        property real glassGrain: 0.015\n"
            "        property string glassState: 'disabled'\n"
            "        function playSound() {}\n"
            "    }\n"
            "    QtObject {\n"
            "        id: mockHub\n"
            "        property var dock: mockDock\n"
            "        property var bar: mockBar\n"
            "        property string boldFontFamily: 'sans-serif'\n"
            "        property var decorClients: []\n"
            "        property var monData: []\n"
            "        property bool decorWantsGeo: false\n"
            "    }\n"
            "    ClockApp { id: clk; hub: mockHub }\n"
            "    QuickLook { id: ql; hub: mockHub }\n"
            "    AboutApp { id: abt; hub: mockHub }\n"
            "    CaptureSuite { id: cap; hub: mockHub }\n"
            "    Timer {\n"
            "        interval: 80; running: true\n"
            "        onTriggered: {\n"
            "            for (var i = 0; i < 100; i++) {\n"
            "                ql.previewData = { kind: 'text', name: 'x.txt', path: '/tmp/x.txt' };\n"
            "                ql.open = true;\n"
            "                ql.open = false;\n"
            "                abt.open();\n"
            "                abt.close();\n"
            "            }\n"
            "            Qt.quit();\n"
            "        }\n"
            "    }\n"
            "}\n"
        )
        (proj / "shell.qml").write_text(harness, encoding="utf-8")
        env = _base_env(home, cfg, cache, state, run)
        r = subprocess.run(["qs", "-p", str(proj)], env=env, capture_output=True, text=True, timeout=6)
        combined = r.stdout + "\n" + r.stderr
        self.assertEqual(r.returncode, 0, combined)
        warnings = _filter_qml_warnings(combined)
        self.assertEqual(warnings, [], f"unexpected QML warnings:\n" + "\n".join(warnings))
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 30.0, f"Test B took {elapsed:.2f}s (limit 30.0s)")
        if STRICT_TIMING:
            self.assertLess(elapsed, 5.0, f"Test B took {elapsed:.2f}s (limit 5.0s)")

    def test_c_windowmgmt_missioncontrol_fake_hyprland_ipc(self) -> None:
        """C: 300x (openwindow, openwindowv2, closewindow) storm -> 0 storm hyprctl calls, RSS delta < 16 MB, 0 warnings."""
        t0 = time.monotonic()
        td, home, cfg, cache, state, run, proj = _make_sandbox("r4e2e-c-")
        self.addCleanup(td.cleanup)
        _copy_tree(ROOT / "MacShell", proj, keep_suffixes=(".qml", ".js", ".frag", ".qsb"),
                   keep_rel=("assets/about-info.sh", "assets/image-dims.py", "assets/spotlight-search.py",
                             "assets/spotlight_search_core.py", "assets/spotlight-providers.py",
                             "assets/spotlight_providers_core.py", "assets/spotlight_index_core.py",
                             "assets/_launcher_boot.py"),
                   skip=("MacBar.qml", "shell.qml"))
        for qml in ("WindowMgmt.qml", "MissionControl.qml"):
            p = proj / qml
            p.write_text(transform_panels(p.read_text(encoding="utf-8")), encoding="utf-8")

        sig = "r4e2e-fake-sig"
        hypr_dir = run / "hypr" / sig
        hypr_dir.mkdir(parents=True, exist_ok=True)
        sock1_path = hypr_dir / ".socket.sock"
        sock2_path = hypr_dir / ".socket2.sock"

        stop_evt = threading.Event()
        storm_started = threading.Event()
        delivered = [0]
        startup_reqs: list[str] = []
        storm_reqs: list[str] = []
        req_lock = threading.Lock()

        mon_json = json.dumps([
            {"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1080,
             "scale": 1.0, "transform": 0, "reserved": [0, 28, 0, 0],
             "activeWorkspace": {"id": 1, "name": "1"}, "specialWorkspace": {"id": 0, "name": ""}},
        ])
        ws_json = json.dumps([{"id": 1, "name": "1", "monitor": "eDP-1", "monitorID": 0, "windows": 0}])
        clients_json = json.dumps([])

        s1 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s1.bind(str(sock1_path))
        s2.bind(str(sock2_path))
        s1.listen(16)
        s2.listen(4)
        s1.settimeout(0.1)
        s2.settimeout(0.1)

        def serve_sock1() -> None:
            while not stop_evt.is_set():
                try:
                    conn, _ = s1.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with conn:
                    conn.settimeout(0.5)
                    try:
                        cmd = conn.recv(4096).decode("utf-8", "replace")
                    except OSError:
                        continue
                    with req_lock:
                        (storm_reqs if storm_started.is_set() else startup_reqs).append(cmd)
                    if "monitors" in cmd:
                        body = mon_json
                    elif "workspaces" in cmd:
                        body = ws_json
                    elif "clients" in cmd:
                        body = clients_json
                    elif "version" in cmd:
                        body = json.dumps({"branch": "fake", "commit": "0000"})
                    else:
                        body = "ok"
                    try:
                        conn.sendall(body.encode("utf-8"))
                    except OSError:
                        pass

        rss_before = [0]
        rss_after = [0]
        proc_pid = [0]
        hyprctl_log = Path(td.name) / "hyprctl.log"
        startup_hyprctl_count = [0]

        def serve_sock2() -> None:
            while not stop_evt.is_set():
                try:
                    conn, _ = s2.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with conn:
                    # Wait briefly for QML load and startup requests to settle, then snapshot RSS and storm.
                    time.sleep(0.35)
                    if proc_pid[0]:
                        rss_before[0] = _proc_rss_kb(proc_pid[0])
                    if hyprctl_log.exists():
                        startup_hyprctl_count[0] = len(hyprctl_log.read_text(encoding="utf-8").splitlines())
                    storm_started.set()
                    for i in range(300):
                        addr = f"deadbeef{i:04x}"
                        batch = (
                            f"openwindow>>{addr},1,foot,Win{i}\n"
                            f"openwindowv2>>{addr},1,foot,Win{i}\n"
                            f"closewindow>>{addr}\n"
                        ).encode("utf-8")
                        try:
                            conn.sendall(batch)
                            delivered[0] += 3
                        except OSError:
                            return
                    while not stop_evt.is_set():
                        time.sleep(0.05)

        t1 = threading.Thread(target=serve_sock1, daemon=True)
        t2 = threading.Thread(target=serve_sock2, daemon=True)
        t1.start()
        t2.start()

        bin_dir = Path(td.name) / "bin"
        bin_dir.mkdir()
        fake_hyprctl = bin_dir / "hyprctl"
        fake_hyprctl.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$*" >> "{hyprctl_log}"\n'
            'case "$*" in\n'
            '  *monitors*) printf "%s" ' + json.dumps(mon_json) + ' ;;\n'
            '  *clients*) printf "[]" ;;\n'
            '  *) printf "ok" ;;\n'
            'esac\n',
            encoding="utf-8",
        )
        fake_hyprctl.chmod(0o755)

        harness = (
            "import QtQuick\n"
            "import Quickshell\n"
            "import Quickshell.Hyprland\n"
            "ShellRoot {\n"
            "    settings.watchFiles: false\n"
            "    signal hyprRawEvent(string name, string data)\n"
            "    QtObject {\n"
            "        id: mockDock\n"
            "        property bool darkMode: true\n"
            "        property string fontFamily: 'sans-serif'\n"
            "        property color accent: '#0A84FF'\n"
            "    }\n"
            "    QtObject {\n"
            "        id: mockBar\n"
            "        property bool darkMode: true\n"
            "        property bool reduceMotion: true\n"
            "        property real uiScale: 1.0\n"
            "    }\n"
            "    QtObject {\n"
            "        id: mockHub\n"
            "        property var dock: mockDock\n"
            "        property var bar: mockBar\n"
            "        property var wm: wmObj\n"
            "        property var monData: []\n"
            "        property var glassClients: []\n"
            "        property bool wmWantsGeo: false\n"
            "        signal hyprRawEvent(string name, string data)\n"
            "        function refreshGeo() {}\n"
            "    }\n"
            "    Connections {\n"
            "        target: Hyprland\n"
            "        function onRawEvent(ev) { mockHub.hyprRawEvent(ev.name, ev.data); }\n"
            "    }\n"
            "    WindowMgmt { id: wmObj; hub: mockHub }\n"
            "    MissionControl { id: mcObj; hub: mockHub }\n"
            "    Timer { interval: parseInt(Quickshell.env('MACSHELL_E2E_LIFETIME_MS') || '1200'); running: true; onTriggered: Qt.quit() }\n"
            "}\n"
        )
        (proj / "shell.qml").write_text(harness, encoding="utf-8")
        env = _base_env(home, cfg, cache, state, run, {
            "HYPRLAND_INSTANCE_SIGNATURE": sig,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "MACSHELL_E2E_LIFETIME_MS": "1200",
        })
        proc = subprocess.Popen(
            ["qs", "-p", str(proj)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _track_proc(proc)
        proc_pid[0] = proc.pid
        stdout = ""
        stderr = ""
        try:
            # Sample RSS near the end before quitting (after the storm has settled).
            while proc.poll() is None and (time.monotonic() - t0) < 3.5:
                r_now = _proc_rss_kb(proc.pid)
                if r_now:
                    rss_after[0] = r_now
                time.sleep(0.05)
            if proc.poll() is None:
                proc.terminate()
            stdout, stderr = proc.communicate(timeout=2.0)
        finally:
            stop_evt.set()
            s1.close()
            s2.close()
            _stop_proc(proc)

        combined = stdout + "\n" + stderr
        self.assertEqual(proc.returncode, 0, combined)
        self.assertEqual(delivered[0], 900, f"expected 900 storm events delivered, got {delivered[0]}")
        all_hyprctl = hyprctl_log.read_text(encoding="utf-8").splitlines() if hyprctl_log.exists() else []
        storm_hyprctl = all_hyprctl[startup_hyprctl_count[0]:]
        self.assertEqual(storm_hyprctl, [], f"unexpected hyprctl calls in idle storm: {storm_hyprctl}")
        self.assertEqual(storm_reqs, [], f"unexpected Hyprland IPC requests during idle storm: {storm_reqs}")
        rss_delta_mb = (rss_after[0] - rss_before[0]) / 1024.0 if (rss_before[0] and rss_after[0]) else 0.0
        self.assertLess(rss_delta_mb, 16.0, f"RSS grew by {rss_delta_mb:.2f} MB (limit 16 MB)")
        warnings = _filter_qml_warnings(combined)
        self.assertEqual(warnings, [], f"unexpected QML warnings:\n" + "\n".join(warnings))
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 30.0, f"Test C took {elapsed:.2f}s (limit 30.0s)")
        if STRICT_TIMING:
            self.assertLess(elapsed, 4.0, f"Test C took {elapsed:.2f}s (limit 4.0s)")


if __name__ == "__main__":
    unittest.main()
