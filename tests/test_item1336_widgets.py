"""Item 1336: the desktop widgets follow their own monitor, stay silent while covered and stay readable on light cards.

Black box: the real MacWidgets.qml runs in an offscreen Quickshell with two monitors, a fake hub (coverage, Game Mode,
clock app) and a fake `curl` that logs every request. The harness drives the hub and reports what the widgets show.
Only the layer-shell window is left out (there is no PanelWindow without a Wayland compositor); the harness makes the
WidgetVisual items that the window would hold.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MACSHELL = ROOT / "MacShell"

SHELL = """import QtQuick
import Quickshell
import "%(url)s" as M
ShellRoot {
    id: sh
    property var out: ({})
    QtObject {
        id: clk
        property real nowMs: Date.now()
        property var timer: ({ state: "running", total: 600000, endAt: Date.now() + 300000, left: 0, label: "" })
        property var sw: ({ running: true, startAt: Date.now() - 5000, acc: 0 })
        readonly property bool timerActive: true
        readonly property bool swActive: true
        property var alarms: []
        function timerLeft() { return Math.max(0, timer.endAt - nowMs); }
        function swElapsed() { return nowMs - sw.startAt; }
        function fmtDur(ms) { return "T" + Math.ceil(ms / 1000); }
        function fmtSw(ms) { return "S" + Math.floor(ms / 1000); }
        function fmtHM(h, m) { return h + ":" + m; }
        function ampm(h) { return ""; }
    }
    Timer { interval: 200; repeat: true; running: true; onTriggered: clk.nowMs = Date.now() }
    QtObject {
        id: barO
        property bool gaming: %(gaming)s
        property var screenCovered: (%(covered)s)
        property var player: null
        property string glassVideo: ""
        property string material: "liquid"
        function playSound(a, b) {}
    }
    QtObject {
        id: dockO
        property bool glassLive: false
        property bool darkMode: %(dark)s
        property bool darkGlass: %(dark)s
        property string wallpaperPath: ""
        property string fontFamily: "Open Runde"
        property color accent: "#0A84FF"
    }
    QtObject {
        id: hubO
        property var bar: barO
        property var dock: dockO
        property var clock: clk
        property var wallpaperMap: ({})
        property bool darkMode: %(dark)s
        signal hyprRawEvent(string name, string data)
    }
    M.MacWidgets { id: mw; hub: hubO }
    Item { id: stage; width: 400; height: 400 }
    Component { id: vis; M.WidgetVisual { host: mw; width: 180; height: 180 } }
    function visual(type, screen, mode, size) {
        return vis.createObject(stage, { wtype: type, wstyle: "normal", wsize: size || "small", wmode: mode || "dark", sname: screen });
    }
    function walk(it, fn) {
        if (!it) return null;
        if (fn(it)) return it;
        var ch = it.children || [];
        for (var i = 0; i < ch.length; i++) { var r = walk(ch[i], fn); if (r) return r; }
        return null;
    }
    function clock(it) { return walk(it, function (x) { return typeof x.applyNow === "function"; }); }
    function lum(c) {
        function f(v) { return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
        return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
    }
    // contrast of a colour on the darkest light card / the brightest dark card
    function contrast(c, dark) {
        var b = Qt.color(dark ? "#3A3A3D" : "#EFEFF3"), m = function (k) { return c[k] * c.a + b[k] * (1 - c.a); };
        var x = lum(Qt.rgba(m("r"), m("g"), m("b"), 1)), y = lum(b);
        return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
    }
    function text(it, re) { var t = walk(it, function (x) { return typeof x.text === "string" && re.test(x.text); }); return t; }
    function after(ms, fn) { var t = Qt.createQmlObject("import QtQuick; Timer { running: true }", sh); t.interval = ms; t.triggered.connect(fn); }
    function done() { console.log("RESULT " + JSON.stringify(out)); Qt.quit(); }
    Component.onCompleted: after(1200, function () { %(js)s })
}
"""

CURL = """#!/bin/sh
echo "$*" >> "$CURL_LOG"
case "$*" in
  *ipwho.is*) echo '{"latitude": 52.5, "longitude": 13.4, "city": "Testville"}';;
  *open-meteo*) echo 'not json yet'; exit 0;;
  *finance*) echo '{"chart":{"result":[{"meta":{"shortName":"X","regularMarketPrice":2,"chartPreviousClose":1},"indicators":{"quote":[{"close":[1,2]}]}}]}}';;
esac
"""


def run_shell(js: str, widgets=(), covered="{}", gaming=False, dark=True, timeout: int = 40, zone="Europe/Berlin", reminders=None) -> dict:
    """Run the harness; returns what `js` put into `out`, plus the logged requests as `curl`."""
    qs = shutil.which("qs")
    if not qs:
        raise AssertionError("quickshell (qs) binary not found")
    with tempfile.TemporaryDirectory(prefix="item1336-") as td:
        t = Path(td)
        for d in ("home/.config/macwidgets", "bin", "run"):
            (t / d).mkdir(parents=True)
        (t / "run").chmod(0o700)
        (t / "bin/curl").write_text(CURL)
        (t / "bin/curl").chmod(0o755)
        (t / "bin/readlink").write_text('#!/bin/sh\necho "/usr/share/zoneinfo/$FAKE_ZONE"\n')
        (t / "bin/readlink").chmod(0o755)
        (t / "curl.log").touch()
        (t / "home/.config/macwidgets/settings.json").write_text(json.dumps({"widgets": [
            {"id": f"w{i}", "type": ty, "style": "normal", "size": "small", "screen": scr, "x": 30 + 200 * i, "y": 60}
            for i, (ty, scr) in enumerate(widgets)]}))
        if reminders:
            (t / "home/.config/macwidgets/reminders.md").write_text(reminders)
        (t / "screens.json").write_text(json.dumps({"screens": [
            {"name": n, "x": x, "y": 0, "width": 1920, "height": 1080, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}
            for n, x in (("DP-1", 0), ("DP-2", 1920))]}))
        (t / "ms").mkdir()
        for entry in MACSHELL.iterdir():
            if entry.name != "MacWidgets.qml":
                (t / "ms" / entry.name).symlink_to(entry)
        src = (MACSHELL / "MacWidgets.qml").read_text()
        a, b = src.index("the desktop layer (multi-monitor)"), src.index("    IpcHandler {\n        target: \"widgets\"")
        (t / "ms/MacWidgets.qml").write_text(src[:a] + "\n" + src[b:])
        (t / "shell.qml").write_text(SHELL % {
            "url": "ms", "js": js, "covered": covered,
            "gaming": "true" if gaming else "false", "dark": "true" if dark else "false"})
        env = {k: v for k, v in os.environ.items()
               if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "DBUS_SESSION_BUS_ADDRESS")}
        # the checks look for the English texts, whatever language the host speaks
        env.update(LANG="C.UTF-8", LC_ALL="C.UTF-8", QT_QPA_PLATFORM=f"offscreen:configfile={t}/screens.json", QT_FORCE_STDERR_LOGGING="1", HOME=f"{t}/home",
                   XDG_CONFIG_HOME=f"{t}/home/.config", XDG_CACHE_HOME=f"{t}/home/.cache", XDG_RUNTIME_DIR=f"{t}/run",
                   PATH=f"{t}/bin:{env['PATH']}", CURL_LOG=f"{t}/curl.log", TZ="UTC", FAKE_ZONE=zone)
        try:
            r = subprocess.run([qs, "-p", str(t / "shell.qml")], env=env, capture_output=True, text=True, timeout=timeout)
            log = r.stdout + r.stderr
        except subprocess.TimeoutExpired as e:
            log = "".join((x or b"").decode(errors="replace") for x in (e.stdout, e.stderr))
        m = re.search(r"RESULT (\{.*\})", log)
        if not m:
            raise AssertionError("no result from the harness:\n" + log[-3000:])
        return dict(json.loads(m.group(1)), curl=(t / "curl.log").read_text().splitlines(), log=log)


class OwnMonitor(unittest.TestCase):
    def test_clock_follows_its_own_monitor(self):
        r = run_shell("""
            var a = clock(visual("clock", "DP-1")), b = clock(visual("clock", "DP-2"));
            barO.screenCovered = { "DP-1": true };
            var a0 = +a.now, b0 = +b.now;
            after(2300, function () {
                out.coveredRan = +a.now - a0; out.visibleRan = +b.now - b0;
                barO.screenCovered = {};
                out.lagAfterUncover = Date.now() - a.now;
                barO.gaming = true;
                var g = +b.now;
                after(1300, function () { out.gamingRan = +b.now - g; barO.gaming = false; out.lagAfterGame = Date.now() - b.now; done(); });
            });""")
        self.assertGreater(r["visibleRan"], 900, "the clock on the visible monitor 2 must keep running")
        self.assertEqual(r["coveredRan"], 0, "the clock on the covered monitor 1 must stand still")
        self.assertLess(r["lagAfterUncover"], 200, "it must be right again as soon as it is uncovered")
        self.assertEqual(r["gamingRan"], 0, "Game Mode stops every clock")
        self.assertLess(r["lagAfterGame"], 200)

    def test_timer_and_stopwatch_card_follows_its_own_monitor(self):
        r = run_shell("""
            var a = visual("alarms", "DP-1", "dark", "large"), b = visual("alarms", "DP-2", "dark", "large");
            var t = function (v, re) { return Number(text(v, re).text.slice(1)); }, T = /^T\\d/, S = /^S\\d/;
            barO.screenCovered = { "DP-1": true };
            var a0 = [t(a, T), t(a, S)], b0 = [t(b, T), t(b, S)];
            after(2300, function () {
                out.covered = [t(a, T) - a0[0], t(a, S) - a0[1]]; out.visible = [t(b, T) - b0[0], t(b, S) - b0[1]];
                barO.screenCovered = {};
                out.caughtUp = [t(a, T) - t(b, T), t(a, S) - t(b, S)];
                done();
            });""")
        self.assertEqual(r["covered"], [0, 0], "covered card: no text updates")
        self.assertLessEqual(r["visible"][0], -2)
        self.assertGreaterEqual(r["visible"][1], 2)
        self.assertEqual(r["caughtUp"], [0, 0], "right again as soon as it is uncovered")


class NetworkPolls(unittest.TestCase):
    WIDGETS = [("weather", "DP-2"), ("stocks", "DP-2")]

    def test_covered_widgets_do_not_fetch(self):
        r = run_shell("after(2500, done);", self.WIDGETS, covered='{ "DP-2": true }')
        self.assertEqual(r["curl"], [], "nobody can see the widgets: no requests")

    def test_uncovering_fetches_once_and_at_once(self):
        r = run_shell("barO.screenCovered = { \"DP-1\": true }; after(2500, function () { barO.gaming = true; after(300, function () {"
                      " barO.gaming = false; after(1000, done); }); });", self.WIDGETS, covered='{ "DP-2": true }')
        for what, n in (("ipwho.is", 1), ("api.open-meteo.com", 1), ("chart/AAPL", 1)):
            self.assertEqual(sum(what in c for c in r["curl"]), n, (what, r["curl"]))

    def test_menu_bar_weather_still_loads_while_the_widget_is_covered(self):
        r = run_shell("mw.wxWanted = true; after(2000, done);", [("weather", "DP-1")], covered='{ "DP-1": true }')
        self.assertTrue(any("open-meteo" in c for c in r["curl"]), r["curl"])

    def test_short_covers_do_not_push_the_refresh_back(self):
        r = run_shell("""
            var n = 0, t = Qt.createQmlObject('import "file:MS"; WidgetRefreshTimer { period: 1500 }'.replace("file:MS", Qt.resolvedUrl("ms")), sh);
            t.due.connect(function () { n++; });
            t.active = true;
            var flap = Qt.createQmlObject("import QtQuick; Timer { interval: 200; repeat: true; running: true }", sh);
            flap.triggered.connect(function () { t.active = !t.active; });
            after(3900, function () {
                flap.stop(); out.flapping = n; t.active = false; n = 0;
                after(1800, function () { out.covered = n; t.active = true; after(100, function () { out.uncovered = n; done(); }); });
            });""")
        self.assertIn(r["flapping"], (2, 3))
        self.assertEqual((r["covered"], r["uncovered"]), (0, 1))


class FirstRun(unittest.TestCase):
    def test_notes_and_reminders_both_get_their_examples(self):
        r = run_shell("""after(2500, function () {
                          out.notes = mw.extra.notesText.length; out.reminders = mw.extra.reminders.length; done();
                      });""", [("notes", "DP-1"), ("reminders", "DP-1")])
        self.assertGreater(r["notes"], 0)
        self.assertEqual(r["reminders"], 3)


class LightCards(unittest.TestCase):
    def test_text_is_readable_on_light_and_dark_cards(self):
        r = run_shell("""
            after(1500, function () {
                ["light", "dark"].forEach(function (mode) {
                    var d = mode === "dark", c = function (type, re, size) { return contrast(text(visual(type, "DP-1", mode, size), re).color, d); };
                    out[mode] = { reminders: c("reminders", /^Reminders$/), remove: c("reminders", /^\u00D7$/), notes: c("notes", /^Notes$/),
                                  stopwatch: c("alarms", /^Stopwatch$/, "large"), stocks: c("stocks", /^\\+100/) };
                });
                done();
            });""", [("stocks", "DP-1")], reminders="# Reminders\n- [ ] Call mum\n")
        for what, ratio in r["light"].items():
            self.assertGreaterEqual(ratio, 4.5, f"light card: {what} {r['light']}")
        for what, ratio in r["dark"].items():
            self.assertGreaterEqual(ratio, 4.5, f"dark card: {what} {r['dark']}")

    def test_lyrics_pause_dots_are_visible_on_a_light_card(self):
        r = run_shell("""
            var p = Qt.createQmlObject('import QtQuick; import "' + Qt.resolvedUrl("ms") + '"; PlayerWidget { style: "light"; size: "large"; hasPlayer: true;'
                + 'title: "x"; lyricsOn: true; lyricsSynced: true; position: 3; length: 60; lyrics: [{ t: 0, text: "" }, { t: 30, text: "la" }] }', stage);
            after(500, function () {
                var dot = walk(p, function (x) { return x.radius > 0 && x.width === x.height && x.parent && x.parent.children.length === 4
                    && x.parent.children[0].width === x.width && x.parent.children[2].width === x.width && x.width < 20 && x.opacity === 0.95; });
                out.dot = contrast(dot.color, false); done();
            });""", dark=False)
        self.assertGreaterEqual(r["dot"], 3, "white dots on a light card cannot be seen")


class GlassSurface(unittest.TestCase):
    def test_glass_reaches_every_edge_of_the_card(self):
        # the shader draws its card inside a 10 px margin on all four sides, so its item must be that much larger than the card
        r = run_shell("""
            var c = Qt.createQmlObject('import QtQuick; import "' + Qt.resolvedUrl("ms") + '"; CardWidget { style: "liquid"; size: "small"; wallUrl: "x"; glassReady: true; glassSource: Item {} }', stage);
            after(500, function () {
                var e = walk(c, function (x) { return x.fragmentShader !== undefined && x.glassSize !== undefined; }), a = e.mapToItem(c, 0, 0);
                out.margins = [-a.x, -a.y, a.x + e.width - c.width, a.y + e.height - c.height].map(Math.round); done();
            });""")
        self.assertEqual(r["margins"], [10, 10, 10, 10])


class ClockLabel(unittest.TestCase):
    def test_label_is_the_city_of_this_macs_time_zone(self):
        for zone, label in (("Europe/Berlin", "BER"), ("America/New_York", "NYC"), ("Etc/UTC", "UTC")):
            with self.subTest(zone=zone):
                r = run_shell("out.city = text(visual('clock', 'DP-1'), /^[A-Z]{3}$/).text; done();", [("clock", "DP-1")], zone=zone)
                self.assertEqual(r["city"], label)


if __name__ == "__main__":
    unittest.main()
