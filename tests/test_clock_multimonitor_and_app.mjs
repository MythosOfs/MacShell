// ClockWidget multi-monitor cover and ClockApp edge cases run offscreen with the real QML files.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync, chmodSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

function transformPanels(src) {
    const out = [];
    let panelIndent = null;
    for (const line of src.split("\n")) {
        const m = /^(\s*)(?:sourceComponent:\s*)?PanelWindow\s*\{/.exec(line);
        if (m) {
            panelIndent = m[1].length;
            out.push(line.replace(/PanelWindow\s*\{/, "FloatingWindow {"));
            continue;
        }
        if (panelIndent !== null) {
            const ind = line.length - line.trimStart().length;
            if (line.trim() !== "" && ind <= panelIndent) panelIndent = null;
            else if (ind === panelIndent + 4 && /^\s*(anchors\b|exclusionMode\s*:|WlrLayershell\.|Binding\s*\{[^}]*property:\s*"margins\.)/.test(line)) continue;
        }
        out.push(line);
    }
    return out.join("\n") + "\n";
}

function sandbox(prefix) {
    const td = mkdtempSync(join(tmpdir(), prefix));
    const home = join(td, "h"), cfg = join(td, "c"), cache = join(home, ".cache"), state = join(home, ".local/state"), run = join(td, "r"), proj = join(td, "p");
    for (const d of [home, cfg, cache, state, run, proj]) mkdirSync(d, { recursive: true });
    chmodSync(run, 0o700);
    cpSync(join(ROOT, "MacShell"), proj, { recursive: true });
    const env = { ...process.env };
    for (const k of ["WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK"]) delete env[k];
    Object.assign(env, {
        HOME: home, XDG_CONFIG_HOME: cfg, XDG_CACHE_HOME: cache, XDG_STATE_HOME: state, XDG_RUNTIME_DIR: run,
        QT_QPA_PLATFORM: "offscreen", QT_QUICK_BACKEND: "software", QT_FORCE_STDERR_LOGGING: "1",
        QSG_RHI_BACKEND: "opengl", TMPDIR: "/tmp", MACSHELL_E2E: "0", MACSHELL_RENDERED_SCROLL: "0",
    });
    return { td, home, cfg, cache, state, run, proj, env };
}

function runQs(box, marker, timeout = 15000, envExtra = {}) {
    const res = spawnSync("qs", ["-p", box.proj], { env: { ...box.env, ...envExtra }, encoding: "utf8", timeout });
    const out = `${res.stdout || ""}\n${res.stderr || ""}`;
    const m = new RegExp(`${marker}:(\\{.*\\})`).exec(out);
    assert.ok(m, `missing ${marker} (rc=${res.status}):\n${out.slice(-3000)}`);
    const bad = out.split("\n").map((l) => l.trim()).filter((l) =>
        l && !l.includes("built against Qt") && !l.includes("Running Quickshell") &&
        /(Unable to assign|ReferenceError|TypeError|ERROR:|CRITICAL:|Binding loop|QML )/.test(l));
    assert.deepEqual(bad, [], `QML errors during ${marker}:\n${bad.join("\n")}`);
    return JSON.parse(m[1]);
}

const WIDGET_HOST = `import QtQuick
QtObject {
    property real widgetScale: 1
    property string fontFamily: "Open Runde"
    property string boldFontFamily: "Open Runde Semibold"
    property color tintAccent: "#0A84FF"
    property bool reduceTransparency: false
    property bool darkGlass: true
    property string glassShaderOut: ""
    property string glassState: "idle"
    property string liveWallVideo: ""
    property string clockCity: ""
    function coveredOn(n) { return hub.bar.gaming === true || hub.bar.screenCovered[n] === true; }
    property bool editing: false
    property real glassOpacity: 0.42
    property real glassBlur: 5
    property real glassLiquid: 1
    property real glassRim: 0.45
    property color borderTint: "#8A9AB5"
    property real glassGrain: 0.03
    property var hub: ({ bar: { gaming: false, screenCovered: ({}) } })
    function effectiveStyle(t, s, r) { return s; }
    function wallpaperFor(n) { return ""; }
    function fileUrl(p) { return p ? "file://" + p : ""; }
}`;

function widgetScenario(name, hostProps, sname, editing = false) {
    const box = sandbox(`clockwm-${name}-`);
    try {
        writeFileSync(join(box.proj, "HostMock.qml"), WIDGET_HOST);
        writeFileSync(join(box.proj, "shell.qml"), `import QtQuick
import Quickshell
ShellRoot {
    id: root
    HostMock { id: h1; editing: ${editing}; ${hostProps} }
    WidgetVisual { id: v1; host: h1; wtype: "clock"; wstyle: "dark"; wsize: "small"; sname: "${sname}" }
    property int tries: 0
    function findClock(it) {
        if (!it) return null;
        try { if (it.occluded !== undefined && it.desktopCovered !== undefined) return it; } catch (e) {}
        var lists = [];
        try { if (it.children) lists.push(it.children); } catch (e) {}
        try { if (it.resources) lists.push(it.resources); } catch (e) {}
        try { if (it.item) lists.push([it.item]); } catch (e) {}
        for (var i = 0; i < lists.length; i++) for (var j = 0; j < lists[i].length; j++) {
            var r = root.findClock(lists[i][j]);
            if (r) return r;
        }
        return null;
    }
    Timer {
        interval: 40; repeat: true; running: true
        onTriggered: {
            var c = root.findClock(v1);
            if (!c && ++root.tries < 50) return;
            if (!c) { console.log("WIDGET_RESULT:" + JSON.stringify({ error: "no clock" })); Qt.quit(); return; }
            console.log("WIDGET_RESULT:" + JSON.stringify({ occluded: c.occluded, desktopCovered: c.desktopCovered, visible: c.visible }));
            Qt.quit();
        }
    }
}
`);
        return runQs(box, "WIDGET_RESULT");
    } finally {
        rmSync(box.td, { recursive: true, force: true });
    }
}

test("ClockWidget: a covered monitor 1 does not freeze a visible clock on monitor 2", () => {
    const r = widgetScenario("mon2", `hub: ({ bar: { gaming: false, screenCovered: ({ "DP-1": true }) } })`, "DP-2");
    assert.equal(r.desktopCovered, false, "own screen DP-2 is not covered");
    assert.equal(r.occluded, false, "monitor 2 clock must keep ticking while monitor 1 is covered");
});

test("ClockWidget: own screen cover and Game Mode still pause the clock", () => {
    const own = widgetScenario("own", `hub: ({ bar: { gaming: false, screenCovered: ({ "DP-1": true }) } })`, "DP-1");
    assert.equal(own.occluded, true, "a covered own screen pauses the clock");
    const game = widgetScenario("game", `hub: ({ bar: { gaming: true, screenCovered: ({ "DP-1": false }) } })`, "DP-2");
    assert.equal(game.desktopCovered, true, "Game Mode pauses the clock on every screen");
    assert.equal(game.occluded, true);
    const editing = widgetScenario("edit", `hub: ({ bar: { gaming: true, screenCovered: ({}) } })`, "DP-2", true);
    assert.equal(editing.occluded, false, "editing shows the clock despite occlusion");
});

function clockAppRun(body, { clockJson, tz } = {}) {
    const box = sandbox("clockapp-");
    try {
        const cfgDir = join(box.home, ".config/macshell");
        mkdirSync(cfgDir, { recursive: true });
        if (clockJson !== undefined) writeFileSync(join(cfgDir, "clock.json"), JSON.stringify(clockJson));
        let app = transformPanels(read("MacShell/ClockApp.qml"));
        app = app.replace("\n    id: root\n", "\n    id: root\n    property var ids: ({})\n", 1);
        app = app.replace(/\n(?=\s*id: banner\b)/, "\n");
        app = app.replace(/(\n\s*id: banner\n)/, "$1        Component.onCompleted: root.ids.banner = banner\n");
        app = app.replace(/(\n\s*id: win\n)/, "$1        Component.onCompleted: { root.ids.win = win; root.ids.sAlarm = sAlarm; }\n");
        writeFileSync(join(box.proj, "ClockApp.qml"), app);
        writeFileSync(join(box.proj, "shell.qml"), `import QtQuick
import QtTest
import Quickshell
ShellRoot {
    id: t
    settings.watchFiles: false
    ClockApp {
        id: app
        hub: QtObject {
            property var dock: null
            property var bar: QtObject { property bool use24h: false; property color menuBorderColor: "#8A9AB5" }
        }
    }
    TestEvent { id: ev }
    Component { id: timer; Timer { property var fn; running: true; onTriggered: { fn(); destroy(); } } }
    function after(ms, fn) { timer.createObject(t, { interval: ms, fn: fn }); }
    function when(cond, fn, tries) {
        var n = tries === undefined ? 300 : tries;
        if (cond()) fn();
        else if (n <= 0) done({ stuck: String(cond) });
        else after(20, () => when(cond, fn, n - 1));
    }
    function done(o) { console.log("RESULT:" + JSON.stringify(o)); Qt.quit(); }
    function run() { ${body} }
    Component.onCompleted: after(30, run)
}
`);
        return runQs(box, "RESULT", 15000, tz ? { TZ: tz } : {});
    } finally {
        rmSync(box.td, { recursive: true, force: true });
    }
}

test("ClockApp: malformed clock.json values are normalized and cannot wedge the timer or crash the stopwatch", () => {
    const r = clockAppRun(`
        when(() => app.loaded, () => {
            var o = {
                alarms: app.alarms.map(a => a && a.id),
                cities: app.cities.map(c => c && c.name),
                timerState: app.timer && app.timer.state,
                timerOk: !!app.timer && Number.isFinite(app.timer.total) && app.timer.total > 0 &&
                         Number.isFinite(app.timer.left) && app.timer.left >= 0,
                swLaps: Array.isArray(app.sw && app.sw.laps),
                swAcc: app.sw && app.sw.acc,
                recents: app.recents,
                snoozes: Array.isArray(app.snoozes) ? app.snoozes.length : -1,
            };
            app.startTimer(NaN, "bad");
            o.timerAfterNaN = app.timer.state;
            app.swStop();
            app.swStop();
            app.swLap();
            o.swAccAfter = app.sw.acc;
            o.swLapsAfter = app.sw.laps.length;
            done(o);
        });`,
        { clockJson: {
            alarms: [null, { id: "bad", h: "x", m: 0, label: "bad", on: true, days: [] }, { id: "ok", h: 7, m: 30, label: "wake", on: true, days: [1, 2] }],
            cities: [null, { name: "Bad" }, { name: "Berlin", tz: "Europe/Berlin" }],
            timer: { state: "running", total: "oops", endAt: "never", left: null, label: 42 },
            sw: { running: false, startAt: 0, acc: "bad" },
            recents: [null, "x", -5, 60000],
            snoozes: "bad",
        } });
    assert.deepEqual(r.alarms, ["ok"]);
    assert.deepEqual(r.cities, ["Berlin"]);
    assert.equal(r.timerState, "idle");
    assert.equal(r.timerOk, true);
    assert.equal(r.swLaps, true);
    assert.equal(r.swAcc, 0);
    assert.deepEqual(r.recents, [60000]);
    assert.equal(r.snoozes, 0);
    assert.equal(r.timerAfterNaN, "idle", "startTimer(NaN) must not start a corrupted timer");
    assert.equal(r.swAccAfter, 0, "stopping a stopped stopwatch must not add epoch milliseconds");
    assert.equal(r.swLapsAfter, 0, "lapping a stopped stopwatch must not record a lap");
});

test("ClockApp: stopwatch double Stop, double Start and Lap while stopped keep the elapsed time sane", () => {
    const r = clockAppRun(`
        when(() => app.loaded, () => {
            var o = {};
            app.swStop();
            app.swLap();
            o.idleAcc = app.sw.acc;
            o.idleLaps = app.sw.laps.length;
            app.swStart();
            var startAt = app.sw.startAt;
            after(30, () => {
                app.swStart();
                o.startKept = app.sw.startAt === startAt;
                after(20, () => {
                    app.swStop();
                    var first = app.sw.acc;
                    app.swStop();
                    o.positive = first > 0;
                    o.stoppedAgain = app.sw.acc === first;
                    done(o);
                });
            });
        });`,
        { clockJson: {} });
    assert.equal(r.idleAcc, 0);
    assert.equal(r.idleLaps, 0);
    assert.equal(r.startKept, true, "pressing Start while running must not reset the start time");
    assert.equal(r.positive, true);
    assert.equal(r.stoppedAgain, true, "a second Stop must not corrupt acc with Date.now()");
});

test("ClockApp: adding an alarm in 12-hour mode defaults AM/PM to the current local time", () => {
    const now = new Date();
    let delta = ((15 - now.getUTCHours()) + 24) % 24;
    if (delta > 14) delta -= 24;
    const offset = -delta;
    const tz = `UTC${offset >= 0 ? "+" : ""}${offset}`;
    const r = clockAppRun(`
        when(() => app.loaded && app.ids.sAlarm, () => {
            var sheet = app.ids.sAlarm.createObject(null, {});
            var wheels = [];
            function walk(o) {
                if (!o) return;
                try { if (o.labels && o.labels.length && o.value !== undefined) wheels.push(o); } catch (e) {}
                var lists = [];
                try { if (o.children) lists.push(o.children); } catch (e) {}
                try { if (o.resources) lists.push(o.resources); } catch (e) {}
                for (var i = 0; i < lists.length; i++) for (var j = 0; j < lists[i].length; j++) walk(lists[i][j]);
            }
            walk(sheet);
            var pT = null, hT = null;
            for (var i = 0; i < wheels.length; i++) {
                if (wheels[i].labels.length === 2 && wheels[i].labels[0] === "AM") pT = wheels[i];
                if (wheels[i].labels.length === 12) hT = wheels[i];
            }
            var o = {
                nowHour: new Date().getHours(),
                pm: sheet.pm,
                pT: pT ? pT.value : -1,
                hT: hT ? hT.value : -1,
                savedHour: (pT && hT) ? (hT.value + (pT.value === 1 ? 12 : 0)) : -1,
            };
            sheet.destroy();                // gone before the shell quits: a wheel still filling its delegates then logs an error
            after(20, () => done(o));
        });`, { clockJson: {}, tz });
    assert.equal(r.nowHour, 15, `TZ ${tz} must put the test in the afternoon`);
    assert.equal(r.pm, true, "new alarm sheet must preselect PM when it is afternoon");
    assert.equal(r.savedHour, 15, "saving the untouched default alarm must keep the current hour");
});
