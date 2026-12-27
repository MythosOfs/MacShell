"""Runs the shipped MacBar.qml with all its backends in quickshell, sealed off from the desktop (bubblewrap: own PID,
network and IPC namespace, empty /run, /tmp and /home), so tests can use real pkill, D-Bus notifications and PipeWire.

Only MacBarScreen.qml (the layer-shell windows) is replaced: Qt's offscreen platform has no PanelWindow.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TIMEOUT = 180

SCREEN = "import QtQuick\nQtObject { " + " ".join(f"property var {p};" for p in (
    "barRef", "barBpal", "barPal", "barPanelPal", "barCcPal", "barClock", "barScreenshotSearch", "barWifiAfter",
    "barNotifHist", "barNotifToasts")) + " }\n"

SHELL = """
import QtQuick
import Quickshell
import Quickshell.Io
ShellRoot {
    id: t
    MacBar { id: bar }
    %s
    function done(o) { console.log("RESULT:" + JSON.stringify(o === undefined ? {} : o)); Qt.quit(); }
    function after(ms, fn) { timer.createObject(t, { interval: ms, fn: fn }); }
    // calls fn as soon as cond() holds; a condition that never holds ends the run as stuck
    function when(cond, fn, tries) {
        var n = tries === undefined ? 400 : tries;
        if (cond()) fn();
        else if (n <= 0) done({ stuck: String(cond) });
        else after(25, () => when(cond, fn, n - 1));
    }
    function sh(cmd, fn) { proc.createObject(t, { command: ["sh", "-c", cmd], fn: fn || (() => {}) }); }
    Component { id: timer; Timer { property var fn; running: true; onTriggered: { fn(); destroy(); } } }
    Component { id: proc; Process { id: p; property var fn; running: true
        stdout: StdioCollector { onStreamFinished: p.fn(text.trim()) } } }
    function run() {
        bar.spotlightBackend();      // ShellMain's module stage 4 loads it
        %s
    }
    Component.onCompleted: when(() => bar.settingsReady, () => after(50, run))
}
"""

BUS = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:path=%s</listen><auth>EXTERNAL</auth><policy context="default">
<allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
"""

PIPEWIRE = """
pipewire >/dev/null 2>&1 &
i=0; until [ -S "$XDG_RUNTIME_DIR/pipewire-0" ] || [ $i -gt 100 ]; do sleep 0.05; i=$((i+1)); done
wireplumber >/dev/null 2>&1 &
pw-cli create-node adapter '{ factory.name=support.null-audio-sink node.name=testmic node.description=testmic media.class=Audio/Source object.linger=true audio.position=[MONO] }' >/dev/null
i=0; until pw-metadata 0 default.audio.source 2>/dev/null | grep -q testmic || [ $i -gt 60 ]; do
    pw-metadata 0 default.audio.source '{"name":"testmic"}' Spa:String:JSON >/dev/null 2>&1; sleep 0.05; i=$((i+1)); done
i=0; until wpctl get-volume @DEFAULT_AUDIO_SOURCE@ 2>/dev/null | grep -q Volume || [ $i -gt 100 ]; do sleep 0.05; i=$((i+1)); done
"""


class Sandbox:
    """One private home + runtime dir; it outlives several runs, so a second run is a shell restart."""

    def __init__(self, case):
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        base.mkdir(parents=True, exist_ok=True)
        td = tempfile.TemporaryDirectory(prefix="macbar-rt.", dir=base, ignore_cleanup_errors=True)
        case.addCleanup(td.cleanup)
        self.dir = Path(td.name)
        self.home, self.runtime, self.bin = self.dir / "home", self.dir / "run", self.dir / "bin"
        for d in (self.home, self.runtime, self.bin):
            d.mkdir(mode=0o700)
        shutil.copytree(ROOT / "MacShell", self.dir / "cfg/MacShell", symlinks=True)
        shutil.copytree(ROOT / "shared", self.dir / "cfg/shared")
        shutil.copytree(ROOT / "hypr-macshell", self.home / ".config/hypr-macshell")
        (self.dir / "cfg/MacShell/MacBarScreen.qml").write_text(SCREEN, encoding="utf-8")
        (self.dir / "bus.conf").write_text(BUS % (self.runtime / "bus"), encoding="utf-8")
        self.calls_file = self.dir / "calls"
        self.platform = "offscreen"
        self.stub("hyprctl", "echo '[]'")

    @property
    def scripts(self):
        return self.home / ".config/hypr-macshell/scripts"

    @property
    def settings_file(self):
        return self.home / ".config/macbar/settings.json"

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.calls_file}"\n{body}\n', encoding="utf-8")
        path.chmod(0o755)

    def calls(self, name=""):
        lines = self.calls_file.read_text(encoding="utf-8").splitlines() if self.calls_file.exists() else []
        return [line for line in lines if line.startswith(name)]

    def settings(self, **values):
        self.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.settings_file.write_text(json.dumps(values), encoding="utf-8")

    def sh(self, script, timeout=DEFAULT_TIMEOUT):
        """Run a shell script inside the sandbox."""
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "XDG_RUNTIME_DIR": str(self.runtime),
               "LANG": "C.UTF-8", "TZ": "UTC", "QT_QPA_PLATFORM": self.platform, "QT_QUICK_BACKEND": "software",
               "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.runtime}/bus"}
        box = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/run", "--tmpfs", "/tmp",
               "--tmpfs", "/home", "--bind", str(self.dir), str(self.dir), "--unshare-pid", "--unshare-net",
               "--unshare-ipc", "--die-with-parent", "--chdir", str(self.dir)]
        # check.sh's deptrace shim re-adds LD_PRELOAD on exec; its path is hidden here and ld.so would complain on stderr.
        return subprocess.run([*box, "env", "-u", "LD_PRELOAD", "sh", "-c", script], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout)

    def bar(self, js, pipewire=False, before="", timeout=DEFAULT_TIMEOUT, items=""):
        """Start the bar, run `js` in it until done({...}) and return that object. `before` runs in the same sandbox,
        `items` are QML objects next to the bar."""
        shell = self.dir / "cfg/MacShell/rt.qml"
        shell.write_text(SHELL % (items, js), encoding="utf-8")
        (self.runtime / "bus").unlink(missing_ok=True)
        run = self.sh(f'dbus-daemon --config-file="{self.dir}/bus.conf" --fork --nopidfile\n'
                      + (PIPEWIRE if pipewire else "") + before
                      + f'\ntimeout {timeout - 5} quickshell -p "{shell}"', timeout)
        self.log = run.stdout + run.stderr
        found = re.search(r"RESULT:(\{.*\})", self.log)
        if not found:
            raise AssertionError("the bar gave no result:\n" + self.log[-4000:])
        out = json.loads(found.group(1))
        if "stuck" in out:
            raise AssertionError(f"never became true: {out['stuck']}\n" + self.log[-4000:])
        return out
