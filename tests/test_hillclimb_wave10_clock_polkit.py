"""Hillclimb Wave 10 (Item 546): Clock ring loop and PolkitAuth, run for real.

- BUG-101: the exact ring loop from ClockApp.qml runs in an isolated setsid session next to a sibling process. SIGTERM
  to the loop (what Process.running = false sends) must end the loop and its pw-play and nothing else. The old
  trap (kill with pid 0, the whole group) runs through the same harness as a control and must kill the sibling.
- Repo gate: no tracked file may signal process group 0.
- BUG-029: the Clock save goes through FileView.setText with atomicWrites; the Quickshell contract is checked offscreen.
- PERF-116: the timer Ring, used exactly as on the Timers tab, paints once per second instead of at vsync.
BUG-104 against real sudo lives in tests/container_polkit_sudo.py (needs podman, run by hand).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
CLOCK = ROOT / "MacShell" / "ClockApp.qml"
# The literal is split so this file does not trip its own gate.
OLD_RING = "trap 'kill " + "0' TERM INT; while :; do pw-play --volume=0.9 \"$1\" & wait $!; sleep 0.25; done"
KILL_GROUP = re.compile(r"kill(\s+-(?:s\s+)?\w+)*\s+(--\s+)?0(?![\w.])|os\.kill\(\s*0\s*,|killpg\(\s*0\b")


def ring_loop_script() -> str:
    m = re.search(r'ringProc\.command = \["sh", "-c", ("(?:[^"\\]|\\.)*")', CLOCK.read_text(encoding="utf-8"))
    assert m, "ring loop command not found in ClockApp.qml"
    return json.loads(m.group(1))


def alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):     # the second: gone between open and read
        return False


def budget(strict: float) -> float:
    return strict if STRICT_TIMING else max(strict * 5.0, 30.0)


def wait_until(cond, timeout=None) -> bool:
    if timeout is None:
        timeout = budget(5.0)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class RingLoopSandboxTest(unittest.TestCase):
    """BUG-101: stopping a ring must not signal the process group the loop shares with qs (and Hyprland)."""

    def run_sandbox(self, loop: str, player: str, player_timeout=2):
        """Start parent stand-in (the session leader, like greetd's worker) + sibling + the ring loop, all in one new
        session and process group, then SIGTERM only the loop. Returns which processes are still alive."""
        player_timeout = budget(player_timeout)
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "bin").mkdir()
            pw = d / "bin" / "pw-play"
            pw.write_text(f"#!/bin/sh\necho $$ >> '{d}/players'\n{player}\n", encoding="utf-8")
            pw.chmod(0o755)
            parent = subprocess.Popen(
                ["sh", "-c", 'sleep 30 & echo $! > "$D/sibling"; sh -c "$LOOP" sh "$D/x.wav" & echo $! > "$D/loop"; wait'],
                env={"PATH": f"{d}/bin:/usr/bin:/bin", "D": str(d), "LOOP": loop},
                start_new_session=True,
            )
            try:
                self.assertTrue(wait_until(lambda: (d / "players").exists() and (d / "loop").exists() and (d / "sibling").exists()),
                                "sandbox did not start")
                loop_pid = int((d / "loop").read_text())
                sibling = int((d / "sibling").read_text())
                self.assertEqual(os.getpgid(loop_pid), parent.pid, "the loop must share the stand-in's process group")

                def player_pids():
                    try:
                        return [int(x) for x in (d / "players").read_text().split()]
                    except (OSError, ValueError):
                        return []

                if "exec sleep" in player:
                    self.assertTrue(wait_until(lambda: bool(player_pids()) and alive(player_pids()[0]), budget(2)),
                                    "player did not start")
                else:
                    self.assertTrue(wait_until(lambda: bool(player_pids()) and not any(alive(x) for x in player_pids()), budget(2)),
                                    "instant player did not finish")
                os.kill(loop_pid, signal.SIGTERM)    # QProcess::terminate
                loop_gone = wait_until(lambda: not alive(loop_pid), budget(3))
                if loop == OLD_RING:
                    wait_until(lambda: not alive(sibling) and parent.poll() is not None, budget(2))
                else:
                    wait_until(lambda: not any(alive(x) for x in player_pids()), player_timeout)
                players = player_pids()
                return {
                    "loop_gone": loop_gone,
                    "sibling": alive(sibling),
                    "parent": parent.poll() is None,
                    "players": [p for p in players if alive(p)],
                }
            finally:
                try:
                    os.killpg(parent.pid, signal.SIGKILL)   # only the sandbox session's own group
                except ProcessLookupError:
                    pass
                parent.wait(budget(5))

    def test_stop_while_playing_kills_only_loop_and_player(self):
        r = self.run_sandbox(ring_loop_script(), "exec sleep 30")
        self.assertEqual(r, {"loop_gone": True, "sibling": True, "parent": True, "players": []})

    def test_stop_between_plays_kills_only_loop(self):
        r = self.run_sandbox(ring_loop_script(), "exit 0")
        self.assertEqual(r, {"loop_gone": True, "sibling": True, "parent": True, "players": []})

    def test_hung_player_dies_after_stop(self):
        # Item 1227: a pw-play that ignores SIGTERM used to stay forever
        r = self.run_sandbox(ring_loop_script(), "trap '' TERM; exec sleep 30", player_timeout=5)
        self.assertEqual(r, {"loop_gone": True, "sibling": True, "parent": True, "players": []})

    def test_hung_player_is_replaced_while_ringing(self):
        script = ring_loop_script()
        self.assertIn("timeout -k 2 10 pw-play", script)
        with tempfile.TemporaryDirectory() as d:
            pw = Path(d) / "pw-play"
            pw.write_text(f"#!/bin/sh\necho $$ >> '{d}/players'\ntrap '' TERM\nexec sleep 30\n", encoding="utf-8")
            pw.chmod(0o755)
            loop = subprocess.Popen(["sh", "-c", script.replace("-k 2 10", "-k 0.2 0.5"), "sh", "x.wav"],
                                    env={"PATH": f"{d}:/usr/bin:/bin"}, start_new_session=True)
            try:
                pids = lambda: [int(x) for x in (Path(d) / "players").read_text().split()] if (Path(d) / "players").exists() else []
                self.assertTrue(wait_until(lambda: len(pids()) >= 2), "a hung play must not silence the ring")
                self.assertFalse(alive(pids()[0]))
            finally:
                loop.terminate()
                loop.wait(budget(5))
                self.assertTrue(wait_until(lambda: not any(alive(p) for p in pids())))

    def test_loop_ends_when_its_parent_is_gone(self):
        with tempfile.TemporaryDirectory() as d:
            pw = Path(d) / "pw-play"
            pw.write_text(f"#!/bin/sh\n: > '{d}/played'\n", encoding="utf-8")
            pw.chmod(0o755)
            parent = subprocess.Popen(["sh", "-c", 'sh -c "$LOOP" sh x.wav & echo $!; wait'], stdout=subprocess.PIPE, text=True,
                                      env={"PATH": f"{d}:/usr/bin:/bin", "LOOP": ring_loop_script()}, start_new_session=True)
            loop = int(parent.stdout.readline())
            try:
                self.assertTrue(wait_until((Path(d) / "played").exists))     # the loop is up and knows its parent
                self.assertTrue(alive(loop))
                parent.kill()       # qs crashed: no SIGTERM for the loop
                parent.wait(budget(5))
                self.assertTrue(wait_until(lambda: not alive(loop), budget(3)), "the ring must not outlive qs")
            finally:
                parent.stdout.close()
                if alive(loop):
                    os.kill(loop, signal.SIGKILL)

    def test_control_old_kill_group_loop_kills_the_sibling(self):
        # Proves the harness sees the bug: the old trap takes the whole group down, parent stand-in included.
        r = self.run_sandbox(OLD_RING, "exec sleep 30")
        self.assertFalse(r["sibling"])
        self.assertFalse(r["parent"])


# Explicit top-level entries (folders + files) scanned instead of spawning `git ls-files` (which forced tree root "." in
# the input-hash cache). A new root entry fails the coverage assertion below until it is added here.
SCAN_TOP_LEVEL = (
    ".gitignore",
    ".path-lint.json",
    "AGENTS.md",
    "ARCHITECTURE.md",
    "BELEGE.md",
    "DESIGN_PRINCIPLES.md",
    "LICENSE",
    "MISTAKES.md",
    "PREREG.md",
    "PROJECT_GOALS.md",
    "README.md",
    "REPORT.md",
    "ROADMAP.md",
    "applications",
    "apps",
    "compat",
    "contrib",
    "docs",
    "hypr-macshell",
    "icons",
    "install.sh",
    "MacGreeter",
    "MacInstaller",
    "MacLock",
    "MacShell",
    "scripts",
    "shared",
    "tests",
    "tools",
)


def _iter_scanned_files():
    for name in SCAN_TOP_LEVEL:
        p = ROOT / name
        if p.is_file():
            yield p
        elif p.is_dir():
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames[:] = sorted(d for d in dirnames if d not in (".git", "__pycache__"))
                for fn in sorted(filenames):
                    if fn.endswith((".pyc", ".pyo")):
                        continue
                    yield Path(dirpath) / fn


class KillZeroGateTest(unittest.TestCase):
    def test_no_tracked_file_signals_process_group_zero(self):
        actual_top = set(os.listdir(ROOT)) - {".git"}
        self.assertEqual(
            actual_top,
            set(SCAN_TOP_LEVEL),
            "new root entry: add it to SCAN_TOP_LEVEL so the kill-0 gate scans it",
        )
        hits = []
        for p in _iter_scanned_files():
            if not p.is_file() or p.stat().st_size > 2_000_000:
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            rel = p.relative_to(ROOT)
            for n, line in enumerate(text.splitlines(), 1):
                if KILL_GROUP.search(line):
                    hits.append(f"{rel}:{n}: {line.strip()[:120]}")
        self.assertEqual(hits, [], "pid 0 signals the caller's whole process group (under greetd: Hyprland too)")

    def test_gate_pattern_catches_group_kills_and_spares_kill_dash_zero(self):
        for bad in ("trap 'kill " + "0' TERM", "kill -TERM " + "0", "kill -s TERM -- " + "0", "os.kill(" + "0, 15)"):
            self.assertRegex(bad, KILL_GROUP)
        for ok in ('kill -0 "$pid"', "kill $!", "kill -- -$pg", "kill 0x1f"):
            self.assertNotRegex(ok, KILL_GROUP)


class ClockAtomicSaveTest(unittest.TestCase):
    """BUG-029: no fixed clock.json.tmp; FileView.setText with atomicWrites writes a unique temp file + rename."""

    def test_clock_save_uses_atomic_fileview(self):
        src = CLOCK.read_text(encoding="utf-8")
        self.assertNotIn("clock.json.tmp", src)
        store = src[src.index("id: store"):src.index("function saveNow()")]
        self.assertIn("atomicWrites: true", store)
        save = src[src.index("function saveNow()"):src.index("// ── alarms ──")]
        self.assertIn("store.setText(", save)
        self.assertNotIn("execDetached", save)

    def test_quickshell_fileview_atomic_contract(self):
        # Back-to-back writes (more than the 150 ms debounce ever lets through) into a missing directory:
        # the last write wins, no temp file stays behind, nothing fails.
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "cfg" / "macshell" / "clock.json"
            (Path(d) / "shell.qml").write_text(f"""import QtQuick
import Quickshell
import Quickshell.Io
Scope {{
    FileView {{ id: fv; path: "{out}"; printErrors: false; atomicWrites: true
        onSaveFailed: e => console.log("SAVE_FAILED", e) }}
    Timer {{ interval: 200; running: true; onTriggered: {{ for (var i = 0; i < 200; i++) fv.setText(JSON.stringify({{ n: i, pad: "x".repeat(20000) }}) + "\\n"); }} }}
    Timer {{ interval: 500; running: true; onTriggered: Qt.quit() }}
}}
""", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")}
            env["QT_QPA_PLATFORM"] = "offscreen"
            r = subprocess.run(["qs", "-p", str(Path(d) / "shell.qml")], cwd=d, env=env, capture_output=True, text=True, timeout=30)
            self.assertNotIn("SAVE_FAILED", r.stdout + r.stderr)
            self.assertEqual(json.loads(out.read_text())["n"], 199)
            self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["clock.json"])


def qml_runtime():
    # qt6-declarative, which check.sh already requires for qmllint
    for c in (shutil.which("qml6"), "/usr/lib/qt6/bin/qml", shutil.which("qml")):
        if c and os.access(c, os.X_OK):
            return c
    raise AssertionError("Qt qml runtime (qt6-declarative) not found")


class TimerRingPaintRateTest(unittest.TestCase):
    """PERF-116: the orange timer Ring as used on the Timers tab, with the timer running, fed one value per second."""

    def test_ring_paints_once_per_value(self):
        src = CLOCK.read_text(encoding="utf-8")
        start = src.index("component Ring: Canvas {")
        depth, i = 0, src.index("{", start)
        while True:
            depth += {"{": 1, "}": -1}.get(src[i], 0)
            if depth == 0:
                break
            i += 1
        component = src[start:i + 1]
        use = re.search(r"Ring \{ anchors\.fill: parent; frac: ringWrap\.frac;[^\n]*\}", src).group(0)
        use = (use.replace("ringWrap.frac", "h.frac").replace("root.orange", '"orange"')
               .replace('root.timer.state === "running"', "true"))   # the timer runs
        use = use[:-1] + "; onPainted: { h.paints++; h.last = frac; } }"
        with tempfile.TemporaryDirectory() as d:
            qml = Path(d) / "ring.qml"
            qml.write_text(f"""import QtQuick
Window {{
    id: h
    visible: true; width: 300; height: 300
    property real frac: 1
    property int paints: 0
    property real last: -1
    property int step: 0
    {component}
    Item {{ anchors.fill: parent
        {use} }}
    Timer {{ interval: 250; repeat: true; running: true
        onTriggered: {{ h.step++; if (h.step <= 3) h.frac = 1 - h.step / 300;
            else {{ console.log("RESULT " + JSON.stringify({{ paints: h.paints, last: h.last, frac: h.frac }})); Qt.quit(); }} }} }}
}}
""", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")}
            env["QT_QPA_PLATFORM"] = "offscreen"
            env["QT_FORCE_STDERR_LOGGING"] = "1"   # without a tty Qt logs to the journal
            r = subprocess.run([qml_runtime(), str(qml)], env=env, capture_output=True, text=True, timeout=30)
            m = re.search(r"RESULT (\{.*\})", r.stdout + r.stderr)
            self.assertTrue(m, (r.stdout + r.stderr)[-2000:])
            res = json.loads(m.group(1))
            # first paints + one per new value (3); the old 1000 ms tween painted a frame per vsync here
            self.assertLessEqual(res["paints"], 6, res)
            self.assertGreaterEqual(res["paints"], 2, res)
            self.assertAlmostEqual(res["last"], res["frac"], places=6, msg="the ring shows remaining/total of this second")


if __name__ == "__main__":
    unittest.main()
