"""Idle resource behaviour of the shell's helpers: daemons exit when idle, watchers and timers only run when needed."""
import ast
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "MacShell"
ASSETS = SHELL / "assets"
MACBAR = (SHELL / "MacBar.qml").read_text(encoding="utf-8")
SPOT = (SHELL / "SpotlightContent.qml").read_text(encoding="utf-8")
# cold MacBar actions run in lazy backends (barCtx is the bar)
HUB_BACKEND = (SHELL / "MacBarHubBackend.qml").read_text(encoding="utf-8")
SPOT_BACKEND = (SHELL / "MacBarSpotlightBackend.qml").read_text(encoding="utf-8")
BRIDGE = ASSETS / "appmenu-bridge.py"


def qml_string(name):
    """The value of `readonly property string <name>: "..." + "..."` in MacBar.qml (JS string literals concatenated)."""
    m = re.search(r"readonly property string " + name + r":((?:\s*\+?\s*\"(?:[^\"\\]|\\.)*\")+)", MACBAR)
    return "".join(json.loads(p) for p in re.findall(r"\"(?:[^\"\\]|\\.)*\"", m.group(1)))


def qml_function(src, name):
    start = src.index("function " + name + "(")
    i = src.index("{", start)
    depth = 0
    for j in range(i, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[start:j + 1]
    raise AssertionError(name)


def isolated_env(tmp, **extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MACSHELL_", "HYPRLAND_", "XDG_", "WAYLAND_"))}
    env.update(HOME=str(tmp), XDG_CACHE_HOME=str(tmp / "cache"), XDG_CONFIG_HOME=str(tmp / "config"),
               XDG_DATA_HOME=str(tmp / "data"), XDG_RUNTIME_DIR=str(tmp / "run"))
    env.update(extra)
    return env


class ProvidersDaemonIdleExit(unittest.TestCase):
    """`spotlight-providers.py serve` goes away on its own when nobody asks it anything."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dx1w3-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "run").mkdir(mode=0o700)
        self.sock = self.tmp / "s" / "sp.sock"

    def serve(self, idle):
        env = isolated_env(self.tmp, MACSHELL_SPOTLIGHT_DAEMON_SOCKET=str(self.sock), MACSHELL_SPOTLIGHT_DAEMON_IDLE=idle)
        proc = subprocess.Popen([sys.executable, "-S", "-I", "-B", str(ASSETS / "spotlight-providers.py"), "serve"],
                                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait(), proc.stderr.close()))
        return proc

    def assert_clean_exit(self, proc, started):
        rc = proc.wait(timeout=20 if STRICT_TIMING else 60)
        self.assertEqual(rc, 0, proc.stderr.read().decode(errors="replace")[-400:])
        self.assertLess(time.monotonic() - started, 15 if STRICT_TIMING else 45)
        self.assertFalse(self.sock.exists(), "socket left behind")
        # only the persistent bind lock may stay; no `<sock>.t<pid>` temp socket or other debris
        self.assertEqual(sorted(p.name for p in self.sock.parent.iterdir()), ["sp.sock.bind.lock"])

    def test_default_idle_is_60s_and_env_overrides_it(self):
        sys.path.insert(0, str(ASSETS))
        self.addCleanup(sys.path.remove, str(ASSETS))
        spec = importlib.util.spec_from_file_location("dx1w3_providers_core", ASSETS / "spotlight_providers_core.py")
        core = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(core)
        keys = ("MACSHELL_SPOTLIGHT_DAEMON_IDLE", "MACSHELL_SPOTLIGHT_IDLE", "MACSHELL_SEARCH_DAEMON_IDLE", "MACSHELL_DAEMON_IDLE")
        saved = {k: os.environ.pop(k) for k in keys if k in os.environ}
        self.addCleanup(os.environ.update, saved)
        self.assertEqual(core._daemon_idle(), 60.0)
        os.environ["MACSHELL_SPOTLIGHT_DAEMON_IDLE"] = "0.2"
        try:
            self.assertEqual(core._daemon_idle(), 0.2)
        finally:
            del os.environ["MACSHELL_SPOTLIGHT_DAEMON_IDLE"]

    def test_exits_cleanly_when_idle(self):
        started = time.monotonic()
        self.assert_clean_exit(self.serve("0.2"), started)

    def test_exits_when_idle_even_with_a_client_connected(self):
        started = time.monotonic()
        proc = self.serve("0.2")
        for _ in range(200 if STRICT_TIMING else 1000):
            if self.sock.exists() or proc.poll() is not None:
                break
            time.sleep(0.02)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            try:
                c.connect(str(self.sock))
            except OSError:
                pass              # already gone: idle exit won the race, which is what is under test anyway
            self.assert_clean_exit(proc, started)


class AppMenuBridgeIdleImports(unittest.TestCase):
    def test_parses(self):
        ast.parse(BRIDGE.read_text(encoding="utf-8"), str(BRIDGE))

    def test_module_import_pulls_in_no_gi_and_no_compression_libraries(self):
        code = ("import importlib.util, sys\n"
                f"s = importlib.util.spec_from_file_location('b', {str(BRIDGE)!r}); m = importlib.util.module_from_spec(s)\n"
                "s.loader.exec_module(m)\n"
                "print(' '.join(n for n in ('gi', 'shutil', 'bz2', 'lzma') if n in sys.modules))\n")
        out = subprocess.run([sys.executable, "-I", "-B", "-c", code], capture_output=True, text=True, timeout=30, check=True)
        self.assertEqual(out.stdout.strip(), "")
        top = [n for n in ast.parse(BRIDGE.read_text(encoding="utf-8")).body if isinstance(n, (ast.Import, ast.ImportFrom))]
        self.assertNotIn("shutil", {a.name for n in top for a in n.names})

    def test_find_program_matches_shutil_which(self):
        spec = importlib.util.spec_from_file_location("dx1w3_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        self.assertEqual(bridge.find_program("sh"), shutil.which("sh"))
        self.assertEqual(bridge.find_program("dx1w3-no-such-program"), "")

    def test_find_program_never_looks_in_the_working_directory(self):
        spec = importlib.util.spec_from_file_location("dx1w3_bridge", BRIDGE)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)
        with tempfile.TemporaryDirectory() as d:
            prog = Path(d) / "dx1w3-cwd-prog"
            prog.write_text("#!/bin/sh\n")
            prog.chmod(0o755)
            cwd = os.getcwd()
            os.chdir(d)
            self.addCleanup(os.chdir, cwd)
            for path in ("", ":", f"/nonexistent{os.pathsep}"):
                with self.subTest(PATH=path), mock.patch.dict(os.environ, {"PATH": path}):
                    self.assertEqual(bridge.find_program(prog.name), "")
            with mock.patch.dict(os.environ, {"PATH": ""}):
                self.assertIsNone(shutil.which(prog.name))

    def test_cli_without_watch_prints_usage(self):
        out = subprocess.run([sys.executable, "-I", "-B", str(BRIDGE)], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 1)
        self.assertEqual(json.loads(out.stdout), {"type": "error", "error": "usage: appmenu-bridge.py watch"})

    def test_watch_owns_registrar_and_answers_queries(self):
        dbus_run = shutil.which("dbus-run-session")
        if not dbus_run:
            self.skipTest("dbus-run-session not available")
        proc = subprocess.Popen([dbus_run, "--", sys.executable, "-I", "-B", str(BRIDGE), "watch"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        timer = threading.Timer(30, proc.kill)
        timer.start()
        self.addCleanup(timer.cancel)
        # stdin EOF ends the bridge, so the query goes out only after the registrar is owned
        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready", "registrar": True})
        out, err = proc.communicate('{"cmd":"query","pid":4242}\n', timeout=30)
        self.assertEqual(proc.returncode, 0, err[-400:])
        lines = [json.loads(l) for l in out.splitlines() if l.strip()]
        self.assertIn({"type": "menu", "pid": 4242, "menus": [], "service": "", "path": ""}, lines)


class ClipboardSingleWatcher(unittest.TestCase):
    def test_one_wl_paste_watcher(self):
        self.assertNotIn("copyWatchCmd", MACBAR)
        self.assertNotRegex(MACBAR, r"clipWatchText|clipWatchImg|id: copyWatch\b")
        self.assertNotIn('--type \\"$0\\" --watch', MACBAR)
        self.assertEqual(MACBAR.count("root.clipWatchCmd"), 1)
        self.assertEqual(len(re.findall(r"wl-paste --watch", qml_string("clipWatchCmd"))), 2)   # setpriv + fallback
        code = "\n".join(l for l in MACBAR.splitlines() if not l.lstrip().startswith("//"))
        self.assertEqual(len(re.findall(r"wl-paste --watch", code)), 2)

    def run_watcher(self, store):
        """Fake wl-paste: --watch fires the handler for mixed text+image offers, single-kind offers, a charset type and a clear."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            log = d / "log"
            log.write_text("")
            types = d / "types"
            (d / "wl-paste").write_text(
                "#!/bin/sh\ncase \"$*\" in\n"
                " *--watch*) shift; n=0; for st in data data data data data data clear; do n=$((n+1));\n"
                "   case $n in\n"
                "     1) printf 'text/plain\\nimage/png\\n' > '" + str(types) + "'; printf TXT | CLIPBOARD_STATE=$st \"$@\";;\n"
                "     2) printf 'image/png\\ntext/html\\n' > '" + str(types) + "'; printf IMG | CLIPBOARD_STATE=$st \"$@\";;\n"
                "     3) printf 'image/jpeg\\n' > '" + str(types) + "'; printf JPEG | CLIPBOARD_STATE=$st \"$@\";;\n"
                "     4) printf 'text/plain\\n' > '" + str(types) + "'; printf TXT | CLIPBOARD_STATE=$st \"$@\";;\n"
                "     5) printf 'text/plain;charset=utf-8\\ntext/plain\\ntext/html\\n' > '" + str(types) + "'; printf TXT | CLIPBOARD_STATE=$st \"$@\";;\n"
                "     6) printf 'text/html\\n' > '" + str(types) + "'; printf HTML | CLIPBOARD_STATE=$st \"$@\";;\n"
                "     7) : > '" + str(types) + "'; : | CLIPBOARD_STATE=$st \"$@\";;\n"
                "   esac; done;;\n"
                " *--list-types*) cat '" + str(types) + "' 2>/dev/null;;\n"
                " *'--type text/html'*) printf HTML;;\n"
                " *'--type text'*) printf TXT;;\n"
                " *'--type image'*) printf IMG;;\nesac\n")
            (d / "wl-paste").chmod(0o755)
            env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}"}
            cmd = store.replace("LOG", str(log))
            out = subprocess.run(["sh", "-c", qml_string("clipWatchCmd"), "sh", cmd], env=env,
                                 capture_output=True, text=True, timeout=20)
            return out.stdout, log.read_text()

    def test_stores_each_offer_once_with_exported_type_and_passes_clear_once(self):
        # wl-paste 2.3.0 sets CLIPBOARD_STATE only; printenv checks the store process sees the exported type.
        toast, stored = self.run_watcher('printf "%s|%s|%s\\n" "$(cat)" "$CLIPBOARD_STATE" "$(printenv CLIPBOARD_TYPE)" >> "LOG"')
        self.assertEqual(toast, "text/plain\nimage/png\nimage/jpeg\ntext/plain\ntext/plain;charset=utf-8\ntext/html\n\n")
        self.assertEqual(stored, "TXT|data|text/plain\nIMG|data|image/png\nHTML|data|text/html\nIMG|data|image/png\n"
                                 "JPEG|data|image/jpeg\nTXT|data|text/plain\nTXT|data|text/plain;charset=utf-8\nHTML|data|text/html\n|clear|\n")

    def test_toast_only_without_store_command(self):
        toast, stored = self.run_watcher("")
        self.assertEqual(toast, "text/plain\nimage/png\nimage/jpeg\ntext/plain\ntext/plain;charset=utf-8\ntext/html\n\n")
        self.assertEqual(stored, "")

    def run_probe(self, d):
        """The clipProbe script against fake wl-paste/cliphist, scanning the real /proc for wl-paste processes."""
        block = MACBAR[MACBAR.index("id: clipProbe"):]
        block = block[block.index("command: ["):block.index("stdout:")]
        code = "\n".join(l for l in block.splitlines() if not l.lstrip().startswith("//"))
        lits = [json.loads(p) for p in re.findall(r"\"(?:[^\"\\]|\\.)*\"", code)]
        self.assertEqual(lits[:2], ["sh", "-c"])
        env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}", "HOME": str(d)}
        return subprocess.run(["sh", "-c", "".join(lits[2:])], env=env, capture_output=True, text=True,
                              timeout=20).stdout.strip()

    def wait_cmdline(self, pid, needle):
        deadline = time.monotonic() + (10 if STRICT_TIMING else 30)
        while time.monotonic() < deadline:
            try:
                if needle in Path(f"/proc/{pid}/cmdline").read_bytes():
                    return
            except FileNotFoundError:
                pass
            time.sleep(0.02)
        self.fail(f"pid {pid} never showed {needle!r}")

    def test_probe_ignores_our_own_watcher_but_sees_a_foreign_cliphist_one(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "wl-paste").write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
            (d / "cliphist").write_text("#!/bin/sh\n")
            for n in ("wl-paste", "cliphist"):
                (d / n).chmod(0o755)
            env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}"}
            # history switched off and on again: our watcher (with the store command) still runs while the probe looks
            own = subprocess.Popen(["sh", "-c", qml_string("clipWatchCmd"), "sh", qml_string("clipStoreCmd")], env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(own.wait)
            self.addCleanup(own.kill)
            self.wait_cmdline(own.pid, b"cliphist store")
            self.assertEqual(self.run_probe(d), "ok")
            # a cliphist watcher started by someone else (its parent is not the shell) still counts as external
            out = subprocess.run(["sh", "-c", f"'{d}/wl-paste' --watch cliphist store >/dev/null 2>&1 & echo $!"],
                                 capture_output=True, text=True, timeout=10)
            foreign = int(out.stdout)
            self.addCleanup(lambda: subprocess.run(["kill", str(foreign)], stderr=subprocess.DEVNULL))
            self.wait_cmdline(foreign, b"cliphist")
            self.assertEqual(self.run_probe(d), "external")
            subprocess.run(["kill", str(foreign)], stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + (10 if STRICT_TIMING else 30)
            while Path(f"/proc/{foreign}").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(Path(f"/proc/{foreign}").exists(), "foreign watcher did not exit")
            self.assertEqual(self.run_probe(d), "ok")   # a watcher that is already gone

    def test_store_follows_history_setting_and_probe(self):
        sync = qml_function(MACBAR, "clipWatchSync")
        self.assertIn('clipHistory && clipState === "ok" ? clipStoreCmd : ""', sync)
        self.assertIn("if (!barEnabled || !settingsReady) { clipWatch.running = false; return; }", sync)
        self.assertIn("clipWatchSync()", qml_function(MACBAR, "clipStart"))


class MacBarIdleGates(unittest.TestCase):
    def test_brightness_poll_needs_a_backlight_device(self):
        self.assertRegex(MACBAR, r'running: root\.barEnabled && !root\.gaming && root\.brightMode === "bl" && root\.brightDev !== ""; onTriggered: root\.refreshBrightness\(\)')

    def test_no_update_check_at_start_up(self):
        # the only callers are Settings (delayed, while its window is shown) and its button: nothing fetches at login
        self.assertEqual(MACBAR.count("checkForUpdates("), 2)   # the forwarder: its name and its call
        for f in SHELL.glob("*.qml"):
            if f.name not in ("MacBar.qml", "MacBarUpdateBackend.qml", "SettingsWindow.qml", "SettingsPaneGeneral.qml"):
                self.assertNotIn("checkForUpdates(", f.read_text(encoding="utf-8"), f.name)

    def test_airplane_follows_rfkill(self):
        self.assertNotRegex(MACBAR, r"airplane:\s*!wifiOn\s*&&\s*!btOn")
        self.assertIn("readonly property bool airplane: rfRadios > 0 && (airplaneOpt >= 0 ? airplaneOpt === 1 : rfBlocked === rfRadios)", MACBAR)
        self.assertIn("/sys/class/rfkill/rfkill*/soft", MACBAR)
        for fn in ("toggleWifi", "toggleBt"):
            self.assertIn("barCtx.airplaneOpt = -1;", qml_function(HUB_BACKEND, fn))

    def test_default_control_center_packs_full_rows(self):
        cat = {m[0]: (int(m[1]), int(m[2])) for m in re.findall(r'\{ id: "(\w+)",.*?w: (\d), h: (\d)', MACBAR)}
        ids = json.loads(re.search(r"readonly property var ccDefault: (\[.*?\])", MACBAR).group(1))
        sizes = json.loads(re.search(r"readonly property var ccDefaultSizes: (\[.*?\])", MACBAR).group(1))
        self.assertIn("property var ccSizes: " + json.dumps(sizes).replace('","', '", "'), MACBAR)
        self.assertIn("barCtx.ccSizes = barCtx.ccDefaultSizes.slice();", qml_function(HUB_BACKEND, "resetSettings"))
        for s in sizes:
            i, w, h = s.split(":")
            cat[i] = (int(w), int(h))
        occ = set()
        for i in ids:                                   # ccLayout's first-fit pass over a 4-column grid
            w, h = cat[i]
            r = 0
            while True:
                c = next((c for c in range(5 - w) if all((y, x) not in occ for y in range(r, r + h) for x in range(c, c + w))), None)
                if c is not None:
                    occ.update((y, x) for y in range(r, r + h) for x in range(c, c + w))
                    break
                r += 1
        rows = max(y for y, _ in occ) + 1
        self.assertEqual(len(occ), rows * 4, "the default Control Center layout has a hole")


    def test_default_cc_grid_stays_full_for_fresh_and_minimal_settings(self):
        cat = {m[0]: (int(m[1]), int(m[2])) for m in re.findall(r'\{ id: "(\w+)",.*?w: (\d), h: (\d)', MACBAR)}
        ids = json.loads(re.search(r"readonly property var ccDefault: (\[.*?\])", MACBAR).group(1))
        sizes = json.loads(re.search(r"readonly property var ccDefaultSizes: (\[.*?\])", MACBAR).group(1))
        init = json.loads(re.search(r"property var ccControls: (\[.*?\])", MACBAR).group(1))
        self.assertEqual(init, ids, "ccControls initial value matches ccDefault")
        self.assertIn("gaming", init)
        self.assertIn("mirroring", init)
        self.assertIn("cg.indexOf(\"gaming\") < 0", MACBAR)
        def catalog(active_sizes):
            c = dict(cat)
            for s in active_sizes:
                i, w, h = s.split(":")
                c[i] = (int(w), int(h))
            return c
        def pack(control_ids, active_sizes):
            c = catalog(active_sizes)
            occ = set()
            for i in control_ids:
                w, h = c[i]
                r = 0
                while True:
                    col = next((col for col in range(5 - w) if all((y, x) not in occ for y in range(r, r + h) for x in range(col, col + w))), None)
                    if col is not None:
                        occ.update((y, x) for y in range(r, r + h) for x in range(col, col + w))
                        break
                    r += 1
            rows = max(y for y, _ in occ) + 1
            self.assertEqual(len(occ), rows * 4, f"Control Center layout has a hole: {control_ids}")
            self.assertEqual(len(occ) % 4, 0)
            return rows
        for settings in ({}, {"wallpaper": "/tmp/x.jpg"}):
            controls = settings.get("ccControls", init)[:]
            active_sizes = settings.get("ccSizes", sizes)[:]
            # fresh settings / failed bar settings keep the initial controls; migrations only add missing ids
            if not settings.get("ccMigGame", False) and "gaming" not in controls:
                controls.insert(controls.index("record") + 1 if "record" in controls else len(controls), "gaming")
            if not settings.get("ccMigRec", False) and "record" not in controls:
                controls.insert(controls.index("focus") + 1 if "focus" in controls else len(controls), "record")
            if not settings.get("ccMigTv", False) and "tv" not in controls:
                controls.insert(controls.index("gaming") + 1 if "gaming" in controls else len(controls), "tv")
            self.assertEqual(controls.count("gaming"), 1, settings)
            self.assertEqual(controls.count("mirroring"), 1, settings)
            self.assertGreaterEqual(pack(controls, active_sizes), 1)

    def test_control_center_reset_restores_default_sizes_without_holes(self):
        panel = (SHELL / "ControlCenterPanel.qml").read_text(encoding="utf-8")
        self.assertIn("barCtx.ccSizes = barCtx.ccDefaultSizes.slice()", panel)
        self.assertNotIn("barCtx.ccSizes = []", panel)
        cat = {m[0]: (int(m[1]), int(m[2])) for m in re.findall(r'\{ id: "(\w+)",.*?w: (\d), h: (\d)', MACBAR)}
        ids = json.loads(re.search(r"readonly property var ccDefault: (\[.*?\])", MACBAR).group(1))
        sizes = json.loads(re.search(r"readonly property var ccDefaultSizes: (\[.*?\])", MACBAR).group(1))
        for s in sizes:
            i, w, h = s.split(":")
            cat[i] = (int(w), int(h))
        occ = set()
        for i in ids:
            w, h = cat[i]
            r = 0
            while True:
                col = next((col for col in range(5 - w) if all((y, x) not in occ for y in range(r, r + h) for x in range(col, col + w))), None)
                if col is not None:
                    occ.update((y, x) for y in range(r, r + h) for x in range(col, col + w))
                    break
                r += 1
        rows = max(y for y, _ in occ) + 1
        self.assertEqual(len(occ), rows * 4, "reset Control Center layout has a hole")

    def test_spotlight_clients_idle_only_while_closed(self):
        self.assertIn("onTriggered: if (!root.spotContent.panelOpen) root.stopSpotlightSearchClients()", MACBAR)
        pre = qml_function(SPOT_BACKEND, "prewarmSpotlightSearch")
        self.assertIn("barCtx.lazyIds.fileSearchProc.running = true;", pre)
        opened = qml_function(SPOT, "onPanelOpened")
        self.assertIn("sc.panelOpen = true;", opened)
        self.assertIn("clientIdleTimer.stop();", opened)
        self.assertIn("providerProc.running = true;", opened)
        self.assertIn("prewarmSpotlightSearch()", opened)
        self.assertNotIn("semProc", opened)              # the semantic client starts only for a `~ ` query
        self.assertIn("onPanelOpened();", qml_function(SPOT, "ensureConfig"))
        self.assertIn("sc.panelOpen = false;", qml_function(SPOT, "onPanelClosed"))
        idle = SPOT[SPOT.index("id: clientIdleTimer"):SPOT.index("id: semDebounce")]
        self.assertIn("if (sc.panelOpen) return;", idle)


class GlassAndDesktop(unittest.TestCase):
    def test_second_blur_pass_only_live_when_used(self):
        lg = (SHELL / "LGlass.qml").read_text(encoding="utf-8")
        block = lg[lg.index("id: bblur2\n"):]
        self.assertRegex(block[:600], r"live: g\.liveBackdrop && lg\.bn > 1\.0")

    def test_empty_desktop_keeps_its_menu_and_an_empty_backdrop(self):
        dk = (SHELL / "Desktop.qml").read_text(encoding="utf-8")
        # one delegate per screen whether or not the icons are on: right-click on an empty desktop still opens the menu.
        # The delegate is only a Loader; its window must stay unloaded until something needs it.
        self.assertRegex(dk, r"Variants \{\s*model: Quickshell\.screens\s*Loader \{\s*id: winL\s*required property var modelData\s*"
                             r"active: root\.items\.length > 0 \|\| root\.anySheetOpen \|\| root\.desktopMenuOpen \|\| root\.dragActive\n")
        self.assertIn("readonly property bool enabled: dock ? dock.desktopIcons : true", dk)
        bd = dk[dk.index("id: desktopGlassBackdrop"):dk.index("// ── the one pointer handler")]
        self.assertRegex(bd, r"source: w\.glassNeeded && ")              # no wallpaper texture until a menu or sheet shows
        ov = (SHELL / "DesktopContextOverlay.qml").read_text(encoding="utf-8")
        ov = ov[ov.index("id: ctxGlassBackdrop"):ov.index("DockGlassPanel {")]
        self.assertIn("live: !!ov.app.dock && ov.app.dock.glassLive && ov.ctx.open", ov)
        self.assertIn("paused: !ov.glassNeeded", ov)


if __name__ == "__main__":
    unittest.main()
