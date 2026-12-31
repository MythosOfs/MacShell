// Spotlight / Launcher keyboard flow and legibility, driven from outside: the shipped SpotlightPanel.qml is loaded
// offscreen together with the shipped key handling of MacBarScreen.qml, gets real key and pointer events, and is judged
// by what a user would see (is the selected row on screen, which text has which colour, what does Return start).
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const runner = ["/usr/lib/qt6/bin/qmltestrunner", "/usr/lib64/qt6/bin/qmltestrunner", "/usr/bin/qmltestrunner6"].find(existsSync);
if (!runner) {
    console.log("skipped: qmltestrunner (qt6-declarative) not installed");
    process.exit(0);
}

// the state block as shipped: its Spotlight functions come from the lazily loaded MacBarSpotlightKeys.qml
const bar = readFileSync(join(ROOT, "MacShell/MacBarScreen.qml"), "utf8").replace(/\n *Loader \{ id: popKeysL;[^\n]*/, "").replaceAll("screenRoot.barRef", "ui.barRef");
const from = bar.indexOf('property string spMode: "home"');
const last = bar.indexOf("function spToggleSection(name)", from);
const to = bar.indexOf("\n", last);
assert.ok(from > 0 && last > from && to > last, "Spotlight state block of MacBarScreen.qml not found");
const pal = readFileSync(join(ROOT, "MacShell/MacBar.qml"), "utf8");
const palFrom = pal.indexOf("id: panelPal");
const palBody = pal.slice(palFrom + "id: panelPal".length, pal.indexOf("\n    }", palFrom));

const UI = `import QtQuick
import Quickshell
import "shared/I18n.js" as I18n
import "Spotlight.js" as Spotlight
import "MenuBar.js" as MenuBar
Item {
    id: ui
    required property var barRef
    property string pop: ""
    property string armed: ""
    property var spotWinL: null
    QtObject { id: barScreenshotSearch; property string request: "" }
    ${bar.slice(from, to)}
}
`;

const PAL = `import QtQuick
QtObject {
    required property var root
    ${palBody}
}
`;

const TEST = `import QtQuick
import QtTest
Item {
    id: win
    width: 1280; height: 900
    property int frames: 0
    Connections { target: win.Window.window; function onFrameSwapped() { win.frames++; } }

    QtObject {
        id: bar
        property bool panelDarkMode: false
        property bool panelTextWhite: panelDarkMode
        property bool reduceMotion: true
        property bool increaseContrast: false
        property color accent: "#0A84FF"
        property color menuBorderColor: "#20000000"
        property string fontFamily: "sans-serif"
        property string boldFontFamily: "sans-serif"
        property string emojiFont: "sans-serif"
        property real barPopupScale: 1
        property bool liquidActive: false
        property string glassShaderUrl: ""
        property string glassState: ""
        property bool glassDebug: false
        property real glassIntensity: 1
        property real glassOpacity: 0.4
        property real glassLiquid: 1
        property real glassRim: 1
        property real glassGrain: 0
        property var spPreviewData: null
        property string spPreviewPath: ""
        property string clipState: "ok"
        property bool clipHistory: true
        property bool clipLoading: false
        property bool clipAutoPaste: false
        property var clipEntries: []
        property var emojiRecent: []
        property var rows: []
        property var launched: []
        property var apps: []
        property var appSections: [{ name: "Suggestions", apps: apps.slice(0, 5) }, { name: "Utilities", apps: apps }, { name: "Development", apps: apps }]
        property var appCatNames: ["Utilities", "Development"]
        property var spotContent: QtObject {
            property string streamFirstLine: ""
            property string streamBodyText: ""
            property var voiceState: null
            property bool asking: false
            property bool confirming: false
            function onPanelClosed() {}
            function maybePrewarm(q) {}
            function request(q) {}
            function voiceItems() { return []; }
        }
        function mixp(light, dark) { return panelDarkMode ? dark : light; }
        function rtTint() { return 0.4; }
        function fontForWeight(w, f) { return f; }
        function iconSrc() { return ""; }
        function spHotWord(t) { var m = /^(apps|clip|emoji) (.*)$/.exec(t); return m ? { mode: m[1], rest: m[2] } : null; }
        function requestSpotPreview() {}
        function loaderItem() { return { panel: panel }; }
        function homeQueryEffects() {}
        function isScreenshotQuery() { return false; }
        function stopSpotlightSearchClients() {}
        function clipRefresh() {}
        function loadRecents() {}
        function emojiEnsure() {}
        function updateFileSearch() {}
        function scopedItems(q) { return rows; }
        function homeItems(q) { return rows; }
        function actionItems(q) { return rows; }
        function clipFiltered(q) { return clipEntries; }
        function emojiItems() { return []; }
        function searchApps(q) { return apps.filter(function (a) { return a.name.toLowerCase().indexOf(q.trim().toLowerCase()) >= 0; }); }
        function appSearchSection(q) { var r = searchApps(q); return r.length > 0 ? [{ name: "Top Hits", apps: r }] : []; }
        function launchApp(e) { launched = launched.concat([e.name]); }
    }
    UiState { id: ui; barRef: bar }
    PanelPal { id: pal; root: bar }
    Item { id: backdrop; anchors.fill: parent }
    QtObject { id: spotWin; property bool openish: false }
    QtObject { id: backdropCtx; property Item item: backdrop }
    SpotlightPanel {
        id: panel
        anchors.fill: parent
        barCtx: bar; uiCtx: ui; panelPalCtx: pal; palCtx: pal; spotBackdropCtx: backdropCtx; spotWinCtx: spotWin
    }

    TestCase {
        name: "Spotlight"
        when: windowShown

        // wait(), then until the window has drawn: only a frame lays the panel out. On a busy host wait() alone can end
        // before the first one.
        function settle(ms) {
            wait(ms);
            var goal = win.frames + 3;
            for (var end = Date.now() + 30000; win.frames < goal && Date.now() < end;) { win.Window.window.update(); wait(5); }
            verify(win.frames >= goal, "the window draws");
        }
        function walk(it, pred, out) {
            for (var i = 0; i < it.children.length; i++) {
                var c = it.children[i];
                if (pred(c)) out.push(c);
                walk(c, pred, out);
            }
            return out;
        }
        function texts(t) { return walk(panel, function (c) { return c.text === t && c.color !== undefined && c.visible; }, []); }
        function text(t) { var r = texts(t); verify(r.length > 0, "text on screen: " + t); return r[0]; }
        // part of the item that no clipping ancestor cuts off, 0..1
        function shownPart(it) {
            var h = it.height;
            var a = 0, b = h;
            for (var p = it.parent; p && p !== panel; p = p.parent) {
                if (!p.clip) continue;
                var y = it.mapToItem(p, 0, 0).y;
                a = Math.max(a, -y); b = Math.min(b, p.height - y);
            }
            return Math.max(0, b - a) / h;
        }
        function lin(c) { return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
        function lum(c) { return 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b); }
        function over(top, under) {
            return Qt.rgba(top.r * top.a + under.r * (1 - top.a), top.g * top.a + under.g * (1 - top.a), top.b * top.a + under.b * (1 - top.a), 1);
        }
        function contrast(ink, ground) {
            var a = lum(over(ink, ground)), b = lum(ground);
            return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        }
        // frosted panes as measured in headless screenshots over a red / violet / blue backdrop
        function panes() {
            return bar.panelDarkMode ? [Qt.rgba(126/255, 44/255, 45/255, 1), Qt.rgba(96/255, 69/255, 98/255, 1), Qt.rgba(44/255, 95/255, 135/255, 1)]
                                     : [Qt.rgba(240/255, 154/255, 154/255, 1), Qt.rgba(208/255, 181/255, 209/255, 1), Qt.rgba(147/255, 199/255, 236/255, 1)];
        }
        // the action list has its own, denser pane
        function actionPane() { return [bar.panelDarkMode ? Qt.rgba(32/255, 49/255, 69/255, 1) : Qt.rgba(212/255, 228/255, 245/255, 1)]; }
        function readable(t, grounds) {
            (grounds || panes()).forEach(function (g) {
                var c = contrast(text(t).color, g);
                verify(c >= 4.5, (bar.panelDarkMode ? "dark" : "light") + ": \\"" + t + "\\" has contrast " + c.toFixed(2) + ":1 on " + g);
            });
        }
        function mkRows(prefix, n) {
            var out = [];
            for (var i = 0; i < n; i++) out.push({ title: prefix + i, sub: "", glyph: "search", run: function () {} });
            return out;
        }
        function type(s) { for (var i = 0; i < s.length; i++) keyClick(s[i]); }
        function moveTo(it, dx) { var p = it.mapToItem(win, it.width / 2 + (dx || 0), it.height / 2); mouseMove(win, p.x, p.y); settle(40); }

        function init() {
            mouseMove(win, 2, 2);
            bar.panelDarkMode = false; bar.rows = []; bar.launched = []; bar.clipEntries = [];
            var a = [];
            for (var i = 0; i < 40; i++) a.push({ id: "app" + i, name: (i % 2 ? "Beta" : "Alpha") + i, icon: "" });
            bar.apps = a;
            ui.pop = "spot"; ui.spSetMode("home");
            settle(120);
        }
        function cleanup() { ui.pop = ""; settle(30); }
        function openApps() { type("apps "); settle(150); compare(ui.spMode, "apps"); }

@@TESTS@@
    }
}
`;

// name → QML body; each must fail on its own when its defect comes back
const cases = {
    // wheel down, then type on: the new top hit (which Return would open) has to be on screen
    new_query_shows_the_top_hit: `
            bar.rows = mkRows("old", 24);
            type("t"); settle(60);
            var first = text("old0");
            verify(shownPart(first) > 0.9);
            for (var p = first; p && p.contentY === undefined; p = p.parent) {}
            p.contentY = 500; settle(40);
            verify(shownPart(first) < 0.1, "scrolled away");
            bar.rows = mkRows("new", 24);
            type("e"); settle(60);
            verify(shownPart(text("new0")) > 0.9, "the selected top hit is scrolled out of view");`,
    arrows_keep_the_selection_visible: `
            bar.rows = mkRows("row", 24);
            type("t"); settle(60);
            for (var i = 0; i < 23; i++) keyClick(Qt.Key_Down);
            settle(40); compare(ui.spSel, 23); verify(shownPart(text("row23")) > 0.9);
            keyClick(Qt.Key_Down); settle(40);
            compare(ui.spSel, 0); verify(shownPart(text("row0")) > 0.9, "wraps to the top");`,
    // the action list opens under a resting pointer: Return must still run the first action, not whatever lies below
    resting_pointer_keeps_the_first_action: `
            bar.rows = [{ title: "note.txt", sub: "/tmp/note.txt", path: "/tmp/note.txt", filePath: "/tmp/note.txt", glyph: "doc", run: function () {} }];
            type("n"); settle(60);
            ui.spOpenActions(); settle(60);
            var p = text("Move to Trash").mapToItem(win, 20, 6);
            ui.spCloseActions(); settle(60);
            mouseMove(win, p.x, p.y); settle(60);
            ui.spOpenActions(); settle(120);
            // Qt reports the resting pointer some frames after the list appeared; a move before that would be the report
            tryVerify(function () { return !isNaN(panel.pointerX); }, 30000, "the list saw the resting pointer");
            compare(ui.spActionSel, 0, "the pointer never moved");
            mouseMove(win, p.x + 9, p.y); settle(60);
            compare(ui.spActionSel, 4, "a real move selects the action under the pointer");`,
    hovered_action_stays_readable: `
            bar.rows = [{ title: "note.txt", sub: "/tmp/note.txt", path: "/tmp/note.txt", filePath: "/tmp/note.txt", glyph: "doc", run: function () {} }];
            type("n"); settle(60);
            ui.spOpenActions(); settle(60);
            var t = text("Copy Path");
            moveTo(t); moveTo(t, 9);
            keyClick(Qt.Key_Down); settle(60);
            verify(ui.spActionSel !== 2, "arrows moved the selection off the hovered row");
            for (var d = 0; d < 2; d++) {
                bar.panelDarkMode = d === 1;
                readable("Copy Path", actionPane()); readable("Move to Trash", actionPane());
            }`,
    apps_return_target_is_marked: `
            openApps(); type("beta"); settle(80);
            var cell = text("Beta1").parent, other = text("Beta3").parent;
            function fill(c) { return walk(c, function (x) { return x.radius === 16; }, [])[0].color; }
            verify(fill(cell).a > 0.05, "the app that Return launches is not marked");
            verify(fill(other).a < 0.01);
            keyClick(Qt.Key_Return); settle(30);
            compare(bar.launched[0], "Beta1");`,
    arrows_walk_the_app_grid: `
            openApps();
            keyClick(Qt.Key_Right); keyClick(Qt.Key_Down); settle(40);       // Suggestions (5 apps) -> second app of Utilities
            keyClick(Qt.Key_Left); keyClick(Qt.Key_Left); settle(40);        // back over the section edge: last suggestion
            keyClick(Qt.Key_Return); settle(30);
            compare(bar.launched[0], "Alpha4");
            ui.pop = "spot"; ui.spSetMode("home"); settle(80); openApps(); type("a"); settle(80);
            for (var i = 0; i < 7; i++) keyClick(Qt.Key_Down);
            settle(40);
            var last = text("Beta35");
            verify(last.color.r === 1 && last.color.g === 1, "the arrows moved the mark");
            verify(shownPart(last) > 0.9, "the marked app is scrolled into view");
            keyClick(Qt.Key_Down); settle(40);
            verify(shownPart(text("Alpha0")) > 0.9, "wraps to the top");
            keyClick(Qt.Key_Return); settle(30);
            compare(bar.launched[1], "Alpha0");`,
    // a typo in the query can still be reached with Left; the hits are walked from the end of the text
    left_right_still_edit_the_app_query: `
            openApps(); type("beta"); settle(80);
            keyClick(Qt.Key_Left); keyClick(Qt.Key_Left); type("x"); settle(60);
            compare(ui.spQuery, "bexta", "Left moves the text cursor");
            keyClick(Qt.Key_Backspace); keyClick(Qt.Key_Right); keyClick(Qt.Key_Right); settle(60);
            compare(ui.spQuery, "beta");
            keyClick(Qt.Key_Right); keyClick(Qt.Key_Right); keyClick(Qt.Key_Left); settle(40);
            keyClick(Qt.Key_Return, Qt.ShiftModifier); settle(30);
            compare(bar.launched[0], "Beta3", "Return with Shift launches the marked app too");
            ui.pop = "spot"; ui.spSetMode("home"); settle(80); openApps(); type("zz"); keyClick(Qt.Key_Left); type("y"); settle(40);
            compare(ui.spQuery, "zyz", "without hits the arrows stay with the field");`,
    apps_list_returns_to_the_top: `
            openApps();
            ui.spToggleSection("Utilities"); settle(40);
            for (var f = text("Suggestions"); f && f.contentY === undefined; f = f.parent) {}
            f.contentY = 400; settle(40);
            keyClick(Qt.Key_Right, Qt.ControlModifier); settle(80);
            compare(ui.spAppCat, "Utilities");
            verify(shownPart(text("Alpha0")) > 0.9, "Ctrl+Right leaves the new category scrolled");
            f.contentY = 400; settle(40);
            type("alpha"); settle(80);
            verify(shownPart(text("Alpha0")) > 0.9, "typing leaves the top hit scrolled out of view");`,
    click_on_the_glass_keeps_spotlight_open: `
            ui.spSetMode("clip"); settle(120);
            var h = text("Clipboard"), p = h.mapToItem(win, h.width / 2, h.height / 2);
            mouseClick(win, p.x, p.y); settle(30);
            compare(ui.pop, "spot", "a click on the panel title closed Spotlight");
            type("b"); compare(ui.spQuery, "b", "the field keeps the keyboard");
            mouseClick(win, 5, 5); settle(30);
            compare(ui.pop, "", "a click outside still closes it");`,
    long_card_stays_inside_the_pane: `
            var body = "";
            for (var i = 0; i < 120; i++) body += "word" + i + " and more ";
            bar.rows = [{ title: "Answer", sub: "", glyph: "search", card: { kind: "dict", title: "Answer card", subtitle: "Dictionary", body: body }, run: function () {} }];
            type("d"); settle(80);
            var t = text(body), pane = t.parent.parent;
            verify(t.mapToItem(pane, 0, t.height).y <= pane.height + 1 || shownPart(t) < 0.999, "the card text runs out of the panel");`,
    placeholders_and_hints_are_readable: `
            for (var d = 0; d < 2; d++) {
                bar.panelDarkMode = d === 1; bar.rows = [];
                ui.spSetMode("home"); settle(60);
                readable("Search, or just type a sentence");
                bar.rows = mkRows("terminal", 1); type("te"); settle(60);
                readable("\\u2014 terminal0");
                ui.spSetMode("apps"); settle(60); readable("Applications"); readable("Show More");
                type("zzqq"); settle(60); readable("No Results");
                ui.spSetMode("emoji"); settle(60); readable("Return to copy");
            }`,
    preview_card_is_readable: `
            bar.rows = [{ title: "Answer", sub: "", glyph: "search", card: { kind: "dict", title: "Answer card", subtitle: "Dictionary", body: "short body" }, run: function () {} }];
            type("d"); settle(80);
            for (var d = 0; d < 2; d++) { bar.panelDarkMode = d === 1; readable("Dictionary"); readable("short body"); }`,
    clipboard_and_emoji_fields_say_search: `
            ui.spSetMode("clip"); settle(60); readable("Search");
            type("x"); settle(30); compare(texts("Search").length, 0);
            ui.spSetMode("emoji"); settle(60); readable("Search");`,
};

const dir = mkdtempSync(join(tmpdir(), "spotlight-ui-polish-"));
try {
    const app = join(dir, "MacShell");
    cpSync(join(ROOT, "MacShell"), app, { recursive: true, filter: (s) => !/\/(assets|shared)$/.test(s) });
    cpSync(join(ROOT, "shared"), join(app, "shared"), { recursive: true, filter: (s) => !/\/assets$/.test(s) });
    mkdirSync(join(dir, "imports/Quickshell"), { recursive: true });
    writeFileSync(join(dir, "imports/Quickshell/qmldir"), "module Quickshell\nsingleton Quickshell 1.0 Quickshell.qml\n");
    writeFileSync(join(dir, "imports/Quickshell/Quickshell.qml"), "pragma Singleton\nimport QtQuick\nQtObject { function execDetached(argv) {} }\n");
    writeFileSync(join(app, "UiState.qml"), UI);
    writeFileSync(join(app, "PanelPal.qml"), PAL);
    writeFileSync(join(app, "tst_spotlight.qml"), TEST.replace("@@TESTS@@", () =>
        Object.entries(cases).map(([name, body]) => `        function test_${name}() {${body}\n        }`).join("\n")));
    const env = { ...process.env, QT_QPA_PLATFORM: "offscreen", QT_QUICK_BACKEND: "software", QT_FORCE_STDERR_LOGGING: "1", LANG: "C.UTF-8", LC_ALL: "C.UTF-8" };
    for (const k of ["WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"]) delete env[k];
    const r = spawnSync(runner, ["-import", join(dir, "imports"), "-input", join(app, "tst_spotlight.qml")], { encoding: "utf8", env, timeout: 90000 });
    const log = `${r.stdout}\n${r.stderr}`;
    if (process.env.SPOTLIGHT_UI_LOG) writeFileSync(process.env.SPOTLIGHT_UI_LOG, log);
    const failed = [];
    for (const name of Object.keys(cases)) {
        if (new RegExp(`^PASS\\s+: .*::test_${name}\\(`, "m").test(log)) continue;
        const why = log.match(new RegExp(`^FAIL!\\s+: .*::test_${name}\\([^\\n]*\\n?[^\\n]*\\n?[^\\n]*`, "m"));
        failed.push(why ? why[0] : `${name}: did not run`);
    }
    assert.deepEqual(failed, [], `${failed.join("\n")}\n${failed.some((f) => f.endsWith("did not run")) ? log.slice(-3000) : ""}`);
    assert.doesNotMatch(log, /Binding loop|TypeError|ReferenceError/, "clean QML log");
} finally {
    rmSync(dir, { recursive: true, force: true });
}

console.log(`spotlight ui polish: ${Object.keys(cases).length} behaviours ok`);
