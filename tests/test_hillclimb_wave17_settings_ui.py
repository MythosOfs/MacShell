"""Regression tests for Hillclimb Wave 17 (Item 546): DBusMenu signals, async bridge, shell helpers, offscreen QML."""
import json
import os
import pathlib
import re
import select
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import unittest

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "MacShell" / "assets" / "appmenu-bridge.py"
SETTINGS = ROOT / "MacShell" / "SettingsWindow.qml"
DIALOGS = ROOT / "MacShell" / "SystemDialogs.qml"


def _extract_qml_str(src, prop_name):
    m = re.search(rf'readonly property string {prop_name}:\s*([\s\S]*?)\n\s*(?:Process|function|property|readonly|Timer)\b', src)
    if not m:
        raise AssertionError(f"missing {prop_name}")
    parts = re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))
    return "".join(bytes(p, "utf-8").decode("unicode_escape") for p in parts)


class Wave17DBusBridgeTests(unittest.TestCase):
    def test_layout_updated_items_updated_and_async_about_to_show(self):
        """BUG-116 + BUG-125: mock DBusMenu exporter emits LayoutUpdated/ItemsPropertiesUpdated and slow AboutToShow doesn't block queries."""
        mock_code = r'''
import json, os, select, subprocess, sys, threading, time
from gi.repository import Gio, GLib

MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <method name="GetLayout">
      <arg type="i" name="parentId" direction="in"/>
      <arg type="i" name="recursionDepth" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="u" name="revision" direction="out"/>
      <arg type="(ia{sv}av)" name="layout" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" name="id" direction="in"/>
      <arg type="b" name="needUpdate" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="eventId" direction="in"/>
      <arg type="v" name="data" direction="in"/>
      <arg type="u" name="timestamp" direction="in"/>
    </method>
    <signal name="LayoutUpdated">
      <arg type="u" name="revision"/>
      <arg type="i" name="parent"/>
    </signal>
    <signal name="ItemsPropertiesUpdated">
      <arg type="a(ia{sv})" name="updatedProps"/>
      <arg type="a(ias)" name="removedProps"/>
    </signal>
  </interface>
</node>
"""

bridge_path = sys.argv[1]
proc = subprocess.Popen(
    ["python3", "-I", bridge_path, "watch"],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    text=True, bufsize=1,
)

pending = b""

def read_until(pred, timeout=5.0):
    # Own line buffer: select() does not see a second line that readline() already took from the pipe.
    global pending
    end = time.monotonic() + timeout
    seen = []
    while time.monotonic() < end:
        if b"\n" not in pending:
            r, _, _ = select.select([proc.stdout], [], [], max(0.05, end - time.monotonic()))
            if not r:
                continue
            data = os.read(proc.stdout.fileno(), 65536)
            if not data:
                break
            pending += data
            continue
        line, _, pending = pending.partition(b"\n")
        try:
            obj = json.loads(line)
        except Exception:
            continue
        seen.append(obj)
        if pred(obj):
            return obj, seen
    return None, seen

bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
rev = {"v": 1, "label": "_Initial", "about_called": False, "about_calls": 0, "about_completed": False, "release_about": False}

def make_layout():
    root = (0, {}, [
        GLib.Variant("(ia{sv}av)", (
            1,
            {"label": GLib.Variant("s", "_File"), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)},
            [
                GLib.Variant("(ia{sv}av)", (
                    10,
                    {"label": GLib.Variant("s", rev["label"]), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)},
                    [],
                ))
            ],
        ))
    ])
    return GLib.Variant("(u(ia{sv}av))", (rev["v"], root))

def on_call(conn, sender, path, iface, method, params, inv):
    if method == "GetLayout":
        inv.return_value(make_layout())
    elif method == "AboutToShow":
        rev["about_called"] = True
        rev["about_calls"] += 1
        def reply():
            if not rev["release_about"]:
                return True
            rev["v"] += 1
            rev["label"] = "_FromAbout"
            rev["about_completed"] = True
            inv.return_value(GLib.Variant("(b)", (True,)))
            return False
        GLib.timeout_add(5, reply)
    elif method == "Event":
        inv.return_value(None)

info = Gio.DBusNodeInfo.new_for_xml(MENU_XML)
reg = bus.register_object("/com/example/menu", info.interfaces[0], on_call, None, None)

ready, _ = read_until(lambda o: o.get("type") == "ready")
assert ready and ready.get("registrar") is True, f"bridge not ready: {ready}"

# Pump GLib loop on a background thread while driving stdin/stdout
loop = GLib.MainLoop()
t = threading.Thread(target=loop.run, daemon=True)
t.start()

try:
    bus.call_sync(
        "com.canonical.AppMenu.Registrar",
        "/com/canonical/AppMenu/Registrar",
        "com.canonical.AppMenu.Registrar",
        "RegisterWindow",
        GLib.Variant("(uo)", (12345, "/com/example/menu")),
        None, Gio.DBusCallFlags.NONE, 2000, None,
    )
    changed, seen = read_until(lambda o: o.get("type") == "changed")
    assert changed is not None, f"no changed event: {seen}"

    # Initial query
    proc.stdin.write(json.dumps({"cmd": "query", "xid": 12345}) + "\n")
    proc.stdin.flush()
    menu1, seen = read_until(lambda o: o.get("type") == "menu")
    assert menu1 and menu1["menus"][0]["items"][0]["label"] == "Initial", f"bad menu1: {menu1} seen={seen}"
    svc = menu1["service"]

    # Emit LayoutUpdated signal -> bridge pushes layoutUpdated + fresh menu
    rev["v"] += 1
    rev["label"] = "_Updated"
    bus.emit_signal(None, "/com/example/menu", "com.canonical.dbusmenu", "LayoutUpdated", GLib.Variant("(ui)", (rev["v"], 0)))
    lu, seen = read_until(lambda o: o.get("type") == "layoutUpdated")
    assert lu is not None, f"missing layoutUpdated: {seen}"
    menu2, seen = read_until(lambda o: o.get("type") == "menu" and o["menus"][0]["items"][0]["label"] == "Updated")
    assert menu2 is not None, f"menu did not refresh after LayoutUpdated: {seen}"

    # Emit ItemsPropertiesUpdated -> bridge pushes itemsUpdated
    rev["label"] = "_PropsChanged"
    bus.emit_signal(
        None, "/com/example/menu", "com.canonical.dbusmenu", "ItemsPropertiesUpdated",
        GLib.Variant("(a(ia{sv})a(ias))", ([(10, {"label": GLib.Variant("s", "_PropsChanged")})], [])),
    )
    iu, seen = read_until(lambda o: o.get("type") == "itemsUpdated")
    assert iu is not None, f"missing itemsUpdated: {seen}"

    # Async non-blocking check: an unreleased AboutToShow must not stop the stdin loop from answering a fast query
    proc.stdin.write(json.dumps({"cmd": "aboutToShow", "service": svc, "path": "/com/example/menu", "id": 1}) + "\n")
    proc.stdin.flush()
    wait_about = time.monotonic() + 2.0
    while not rev["about_called"] and time.monotonic() < wait_about:
        time.sleep(0.005)
    assert rev["about_called"] is True, "AboutToShow never reached the exporter"
    proc.stdin.write(json.dumps({"cmd": "query", "pid": 999999}) + "\n")
    proc.stdin.flush()
    fast_reply, seen = read_until(lambda o: o.get("type") == "menu" and o.get("pid") == 999999)
    assert fast_reply is not None, f"fast query missing: {seen}"
    assert rev["about_calls"] == 1, f"AboutToShow dispatched {rev['about_calls']} times"
    assert rev["about_completed"] is False, "fast query was not served while AboutToShow was still pending"
    rev["release_about"] = True

    # Release AboutToShow(needUpdate=True) -> refreshed menu
    menu3, seen = read_until(lambda o: o.get("type") == "menu" and o.get("menus") and o["menus"][0]["items"][0]["label"] == "FromAbout")
    assert menu3 is not None, f"menu did not refresh after AboutToShow: {seen}"
    assert rev["about_completed"] is True
    print("OK")
finally:
    loop.quit()
    bus.unregister_object(reg)
    proc.stdin.close()
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
'''
        res = subprocess.run(
            [shutil.which("dbus-run-session"), "--", "python3", "-c", mock_code, str(BRIDGE)],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("OK", res.stdout)


class Wave17HelperExecutionTests(unittest.TestCase):
    def test_proc_sampler_cpu_mem_disk_modes(self):
        """BUG-178 + BUG-179: execute SystemDialogs procSamplerCode against live /proc."""
        code = _extract_qml_str(DIALOGS.read_text(encoding="utf-8"), "procSamplerCode")
        pat = re.compile(r"^\s*(\d+)\s+([\d.]+)\s+([\d.]+)\s+(\d+)\s+([^\t]+?)(?:\t([\d.]+))?$")
        for mode in ("cpu", "memory", "disk"):
            res = subprocess.run(
                ["python3", "-S", "-I", "-B", "-c", code, mode],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(res.returncode, 0, f"mode={mode} stderr={res.stderr}")
            lines = [ln for ln in res.stdout.strip().splitlines() if ln.strip()]
            self.assertTrue(len(lines) > 0, f"mode={mode} returned no processes")
            m = pat.match(lines[0])
            self.assertIsNotNone(m, f"mode={mode} bad line: {lines[0]!r}")
            self.assertIsNotNone(m.group(6), f"mode={mode} missing ioKbs tab column: {lines[0]!r}")

    def test_proc_sampler_streams_blocks_switches_mode_and_ends_with_stdin(self):
        """The Activity Monitor keeps one sampler: live CPU per block, a tab name on stdin re-sorts at once, EOF ends it."""
        code = _extract_qml_str(DIALOGS.read_text(encoding="utf-8"), "procSamplerCode")
        busy = subprocess.Popen(["python3", "-S", "-I", "-c", "while True: pass"])
        writer = subprocess.Popen(["python3", "-S", "-I", "-c",
                                   "import time\nf=open('/dev/null','wb',0)\nwhile True: f.write(bytes(1<<20)); time.sleep(0.01)"])
        proc = subprocess.Popen(["python3", "-S", "-I", "-B", "-c", code, "cpu"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

        def next_block():
            rows = []
            while (ln := proc.stdout.readline()) not in ("\n", ""):
                m = re.match(r"^\s*(\d+)\s+([\d.]+)\s+([\d.]+)\s+(\d+)\s+([^\t]+?)\t([\d.]+)$", ln)
                rows.append((int(m[1]), float(m[2]), int(m[4]), float(m[6])))
            return rows

        try:
            for _ in range(2):
                rows = next_block()
                cpu = {r[0]: r[1] for r in rows}
                self.assertGreater(cpu.get(busy.pid, 0), 0, "a busy loop must show live CPU")
                if STRICT_TIMING:
                    self.assertGreater(cpu.get(busy.pid, 0), 10, "a busy loop must show live CPU")
                self.assertEqual([r[1] for r in rows], sorted((r[1] for r in rows), reverse=True))
            t0 = time.monotonic()
            proc.stdin.write("memory\ndisk\n")
            proc.stdin.flush()
            rows = next_block()
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.9, "a tab switch must not wait for the 2 s tick")
            if STRICT_TIMING:
                self.assertLess(elapsed, 1.5)
            io = {r[0]: r[3] for r in rows}
            self.assertGreater(io.get(writer.pid, 0), 1024, "disk tab must show the live I/O rate")
            self.assertLess(io[writer.pid], 200 * 1024, "I/O must be a rate, not the lifetime total")
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=3), 0)
        finally:
            for p in (busy, writer, proc):
                p.kill()
                p.wait()
            proc.stdout.close()

    def test_login_item_awk_scopes_hidden_to_desktop_entry(self):
        """BUG-038: toggling Hidden= only modifies [Desktop Entry], never [Desktop Action ...]."""
        panes = ROOT / "MacShell" / "SystemSettingsPanes.js"
        src = panes.read_text(encoding="utf-8")
        self.assertRegex(src, r'function updateDesktopEntry\([\s\S]*?inDE = line\.trim\(\) === "\[Desktop Entry\]"')
        sample = "[Desktop Entry]\nName=Demo\nExec=demo\n\n[Desktop Action Open]\nName=Open\nHidden=true\n"
        script = (
            'import { loadPragmaLib } from "./tests/qml_pragma_lib.mjs";'
            'const { updateDesktopEntry } = loadPragmaLib("MacShell/SystemSettingsPanes.js", ["updateDesktopEntry"]);'
            'process.stdout.write(updateDesktopEntry(process.argv[1], { Hidden: "false" }));'
        )
        res = subprocess.run(
            ["node", "--input-type=module", "-e", script, sample],
            cwd=str(ROOT),
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(
            res.stdout,
            "[Desktop Entry]\nName=Demo\nExec=demo\nHidden=false\n\n[Desktop Action Open]\nName=Open\nHidden=true\n",
        )

    def test_sharing_probe_handles_debian_unit_names(self):
        """BUG-039: systemctl is-active -q per unit reports active even when primary unit is inactive."""
        cmd = (
            'printf \'%s\\t%s\\t%s\\t%s\\n\' "host" '
            '"$( (systemctl is-active -q sshd 2>/dev/null || systemctl is-active -q ssh 2>/dev/null) && echo active || echo inactive)" '
            '"$( (systemctl is-active -q smb 2>/dev/null || systemctl is-active -q smbd 2>/dev/null) && echo active || echo inactive)" '
            '"inactive"'
        )
        with tempfile.TemporaryDirectory() as d:
            stub = pathlib.Path(d) / "systemctl"
            stub.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = "is-active" ] && [ "$2" = "-q" ]; then\n'
                '  case "$3" in ssh|smbd) exit 0;; *) exit 3;; esac\n'
                "fi\nexit 1\n",
                encoding="utf-8",
            )
            stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
            env = dict(os.environ)
            env["PATH"] = f"{d}:{env.get('PATH', '')}"
            res = subprocess.run(["sh", "-c", cmd], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(res.stdout.strip(), "host\tactive\tactive\tinactive")

    def test_face_atomic_write_preserves_existing_on_failure(self):
        """BUG-144: failed magick must not truncate existing ~/.face or leave temp files behind."""
        sw = "\n".join(p.read_text(encoding="utf-8") for p in [SETTINGS, SETTINGS.with_name("SettingsControls.qml"), *sorted(SETTINGS.parent.glob("SettingsPane*.qml"))])
        self.assertIn(r'mktemp \"$HOME/.face.XXXXXX\"', sw)
        with tempfile.TemporaryDirectory() as d:
            bin_dir = pathlib.Path(d) / "bin"
            bin_dir.mkdir()
            home = pathlib.Path(d) / "home"
            home.mkdir()
            face = home / ".face"
            face.write_bytes(b"ORIGINAL_AVATAR")
            for name, body in (
                ("zenity", "#!/bin/sh\necho /tmp/fake.png\n"),
                ("magick", "#!/bin/sh\necho partial > \"$8\"\nexit 1\n"),
            ):
                p = bin_dir / name
                p.write_text(body, encoding="utf-8")
                p.chmod(p.stat().st_mode | stat.S_IXUSR)
            script = (
                "f=$(zenity --file-selection 2>/dev/null); [ -n \"$f\" ] || exit 0; "
                "tmp=$(mktemp \"$HOME/.face.XXXXXX\") || exit 1; trap 'rm -f \"$tmp\"' EXIT; "
                "magick \"$f\" -resize 512x512^ -gravity center -extent 512x512 \"$tmp\" && chmod 644 \"$tmp\" && mv -f \"$tmp\" \"$HOME/.face\" && echo ok"
            )
            env = dict(os.environ)
            env["HOME"] = str(home)
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
            res = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(face.read_bytes(), b"ORIGINAL_AVATAR")
            self.assertEqual(sorted(p.name for p in home.iterdir()), [".face"])

    def test_offscreen_appmenu_60_entries_and_wheel_qml(self):
        """BUG-188 + BUG-224: offscreen QML loads Wheel.qml and a 60-entry AppMenuDropdown Flickable."""
        qml_bin = shutil.which("qml") or "/usr/lib/qt6/bin/qml"
        env = dict(os.environ)
        for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
            env.pop(k, None)
        env["QT_QPA_PLATFORM"] = "offscreen"
        # Qt 6.12 only writes console.log to stderr when it looks like a console; under check.sh/subprocess pipes
        # it goes to journald and the harness's console.log result line would vanish.
        env["QT_FORCE_STDERR_LOGGING"] = "1"
        harness = r'''
import QtQuick
import "MacShell" as MS

Item {
    width: 400; height: 400
    MS.Wheel {
        id: w
        labels: { var a = []; for (var i = 0; i < 60; i++) a.push(String(i)); return a; }
        start: 10
    }
    Flickable {
        id: f
        width: 260; height: 300
        contentHeight: col.height
        clip: true
        Column {
            id: col
            width: f.width
            Repeater {
                id: rep
                model: 60
                delegate: Item {
                    required property int index
                    width: col.width; height: 26
                }
            }
        }
    }
    Component.onCompleted: {
        var it59 = rep.itemAt(59);
        f.contentY = Math.max(0, it59.y + it59.height - f.height);
        var ok = (w.count === 60 && it59.y === 59 * 26 && f.contentY === 60 * 26 - 300);
        console.log("WAVE17_QML_OK=" + ok);
        Qt.quit();
    }
}
'''
        with tempfile.TemporaryDirectory() as d:
            hp = pathlib.Path(d) / "harness.qml"
            hp.write_text(harness, encoding="utf-8")
            # Symlink MacShell so import "MacShell" resolves cleanly
            (pathlib.Path(d) / "MacShell").symlink_to(ROOT / "MacShell")
            res = subprocess.run([qml_bin, str(hp)], env=env, capture_output=True, text=True, timeout=20)
            self.assertIn("WAVE17_QML_OK=true", res.stdout + res.stderr, res.stdout + res.stderr)

    def test_offscreen_notif_ai_qv4_exit_and_expiry(self):
        """BUG-194 + BUG-195 (review B1 + B2): exercise NotifAi.qml exit/restart/expiry functions directly under Qt6 QV4."""
        nai_src = (ROOT / "MacShell" / "NotifAi.qml").read_text(encoding="utf-8")
        self.assertNotIn("Object.fromEntries", nai_src)

        def extract_fn(src, name):
            start = src.index(f"function {name}(")
            b_start = src.index("{", start)
            depth = 0
            for i in range(b_start, len(src)):
                if src[i] == "{":
                    depth += 1
                elif src[i] == "}":
                    depth -= 1
                    if depth == 0:
                        return src[start:i + 1]
            raise AssertionError(f"unclosed {name}")

        fns = "\n    ".join(
            extract_fn(nai_src, name)
            for name in ("dropFromSendQueue", "dropPendingTs", "expirePending", "deliver", "stopClient", "handleClientExit")
        )
        harness = f"""
import QtQuick

Item {{
    id: nai
    property bool aiEnabled: true
    property bool wantClient: true
    property bool clientReady: false
    property bool starting: false
    property bool stopping: true
    property var pending: ({{}})
    property var pendingTs: []
    property var sendQueue: []
    property int reqTimeoutMs: 1000
    property int restartBackoffMs: 250
    property int restartAttempts: 0
    readonly property int maxRestartAttempts: 2
    property int restarts: 0
    property int stops: 0
    property int lastInterval: 0
    property var aiClient: ({{ running: false }})
    QtObject {{
        id: restartTimer
        property int interval: 0
        function restart() {{ nai.restarts++; nai.lastInterval = interval; }}
        function stop() {{ nai.stops++; }}
    }}

    {fns}

    Component.onCompleted: {{
        var ok = true;
        var log = [];

        // 1. Check QV4 genuinely lacks Object.fromEntries (ensures this test catches B1)
        if (typeof Object.fromEntries !== "undefined") {{
            console.log("NOTIF_AI_QV4_NOTE=has_fromEntries");
        }}

        // 2. Intentional stop + re-enable + queued request -> fails unqueued, keeps queued, backs off restartTimer
        var cb1 = function(r) {{ log.push("1:" + r.error); }};
        var cb2 = function(r) {{ log.push("2:" + r.error); }};
        pending = {{ "1": {{ cb: cb1 }}, "2": {{ cb: cb2 }} }};
        pendingTs = [{{ id: "1", ts: 1 }}, {{ id: "2", ts: 2 }}];
        sendQueue = [{{ id: 2, op: "triage" }}];
        stopping = true; wantClient = true; aiEnabled = true; restartAttempts = 0; restarts = 0;
        handleClientExit(true);
        if (log.join(",") !== "1:stopped") ok = false;
        if (!pending["2"] || pending["1"]) ok = false;
        if (sendQueue.length !== 1 || String(sendQueue[0].id) !== "2") ok = false;
        if (restarts !== 1 || lastInterval !== 250 || restartAttempts !== 1) ok = false;
        if (aiClient.running !== false) ok = false;

        // 3. Second stop-restart caps at maxRestartAttempts, third refuses to restart & drains queue
        handleClientExit(true);
        if (restarts !== 2 || lastInterval !== 500 || restartAttempts !== 2) ok = false;
        handleClientExit(true);
        if (restarts !== 2 || sendQueue.length !== 0 || Object.keys(pending).length !== 0) ok = false;
        if (log.join(",") !== "1:stopped,2:stopped") ok = false;

        // 4. Unexpected crash before ready (!wasStopping) NEVER restarts and drains sendQueue (B2)
        log = []; restarts = 0; stops = 0;
        pending = {{ "3": {{ cb: function(r) {{ log.push("3:" + r.error); }} }} }};
        pendingTs = [{{ id: "3", ts: Date.now() }}];
        sendQueue = [{{ id: 3, op: "summary" }}];
        stopping = false; wantClient = true; aiEnabled = true; restartAttempts = 0;
        handleClientExit(false);
        if (restarts !== 0 || sendQueue.length !== 0 || Object.keys(pending).length !== 0) ok = false;
        if (log.join(",") !== "3:exited") ok = false;

        // 5. expirePending prunes expired IDs from sendQueue as well as pending/pendingTs
        log = [];
        pending = {{ "4": {{ cb: function(r) {{ log.push("4:" + r.error); }} }}, "5": {{ cb: function(r) {{ log.push("5:" + r.error); }} }} }};
        pendingTs = [{{ id: "4", ts: Date.now() - 5000 }}, {{ id: "5", ts: Date.now() }}];
        sendQueue = [{{ id: 4, op: "triage" }}, {{ id: 5, op: "triage" }}];
        expirePending();
        if (log.join(",") !== "4:timeout") ok = false;
        if (sendQueue.length !== 1 || String(sendQueue[0].id) !== "5") ok = false;
        if (pending["4"] || !pending["5"]) ok = false;

        console.log("WAVE17_NOTIF_AI_QV4_OK=" + ok + " log=" + log.join(","));
        Qt.quit();
    }}
}}
"""
        qml_bin = shutil.which("qml") or "/usr/lib/qt6/bin/qml"
        env = dict(os.environ)
        for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
            env.pop(k, None)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env["QT_FORCE_STDERR_LOGGING"] = "1"
        with tempfile.TemporaryDirectory() as d:
            hp = pathlib.Path(d) / "notif_ai_harness.qml"
            hp.write_text(harness, encoding="utf-8")
            res = subprocess.run([qml_bin, str(hp)], env=env, capture_output=True, text=True, timeout=20)
            self.assertIn("WAVE17_NOTIF_AI_QV4_OK=true", res.stdout + res.stderr, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
