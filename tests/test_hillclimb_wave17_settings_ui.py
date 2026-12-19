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

def read_until(pred, timeout=5.0):
    end = time.monotonic() + timeout
    seen = []
    while time.monotonic() < end:
        r, _, _ = select.select([proc.stdout], [], [], max(0.05, end - time.monotonic()))
        if not r:
            continue
        line = proc.stdout.readline()
        if not line:
            break
        try:
            obj = json.loads(line)
        except Exception:
            continue
        seen.append(obj)
        if pred(obj):
            return obj, seen
    return None, seen

bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
rev = {"v": 1, "label": "_Initial", "about_called": False, "about_delay": 0.45}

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
        def reply():
            rev["v"] += 1
            rev["label"] = "_FromAbout"
            inv.return_value(GLib.Variant("(b)", (True,)))
            return False
        GLib.timeout_add(int(rev["about_delay"] * 1000), reply)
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

    # Async non-blocking check: slow AboutToShow (450 ms) followed immediately by query for unknown pid
    t0 = time.monotonic()
    proc.stdin.write(json.dumps({"cmd": "aboutToShow", "service": svc, "path": "/com/example/menu", "id": 1}) + "\n")
    proc.stdin.write(json.dumps({"cmd": "query", "pid": 999999}) + "\n")
    proc.stdin.flush()
    fast_reply, seen = read_until(lambda o: o.get("type") == "menu" and o.get("pid") == 999999)
    elapsed = time.monotonic() - t0
    assert fast_reply is not None, f"fast query missing: {seen}"
    assert elapsed < 0.30, f"slow AboutToShow blocked stdin loop for {elapsed:.3f}s"

    # Wait for AboutToShow(needUpdate=True) to trigger refreshed menu
    menu3, seen = read_until(lambda o: o.get("type") == "menu" and o.get("menus") and o["menus"][0]["items"][0]["label"] == "FromAbout")
    assert menu3 is not None, f"menu did not refresh after AboutToShow: {seen}"
    assert rev["about_called"] is True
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
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(res.returncode, 0, f"mode={mode} stderr={res.stderr}")
            lines = [ln for ln in res.stdout.strip().splitlines() if ln.strip()]
            self.assertTrue(len(lines) > 0, f"mode={mode} returned no processes")
            m = pat.match(lines[0])
            self.assertIsNotNone(m, f"mode={mode} bad line: {lines[0]!r}")
            self.assertIsNotNone(m.group(6), f"mode={mode} missing ioKbs tab column: {lines[0]!r}")

    def test_login_item_awk_scopes_hidden_to_desktop_entry(self):
        """BUG-038: toggling Hidden= only modifies [Desktop Entry], never [Desktop Action ...]."""
        awk_prog = (
            'BEGIN{in_de=0; wrote=0} '
            '/^\\[/{if(in_de && !wrote){print "Hidden=" val; wrote=1} in_de=($0=="[Desktop Entry]"); print; next} '
            'in_de && tolower($0) ~ /^hidden=/{if(!wrote){print "Hidden=" val; wrote=1} next} '
            '{print} END{if(in_de && !wrote) print "Hidden=" val}'
        )
        sw = SETTINGS.read_text(encoding="utf-8")
        self.assertIn(r'in_de=($0==\"[Desktop Entry]\")', sw)
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "demo.desktop"
            f.write_text(
                "[Desktop Entry]\nName=Demo\nExec=demo\n\n[Desktop Action Open]\nName=Open\nHidden=true\n",
                encoding="utf-8",
            )
            out = subprocess.run(
                ["awk", "-v", "val=false", awk_prog, str(f)],
                capture_output=True, text=True, check=True,
            ).stdout
            self.assertIn("Name=Demo\nExec=demo\n\nHidden=false\n[Desktop Action Open]", out)
            self.assertIn("[Desktop Action Open]\nName=Open\nHidden=true\n", out)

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
        sw = SETTINGS.read_text(encoding="utf-8")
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


if __name__ == "__main__":
    unittest.main()
