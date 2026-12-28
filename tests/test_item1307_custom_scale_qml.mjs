// Item 1307 review: offscreen-QML regression test for the Displays custom-scale focus leak.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const root = new URL("..", import.meta.url).pathname;
const runner = ["/usr/lib/qt6/bin/qmltestrunner", "/usr/bin/qmltestrunner"].find(existsSync);
if (!runner) {
    console.log("skipped: qmltestrunner not installed");
} else {
    const dir = mkdtempSync(join(tmpdir(), "item1307-customscale-"));
    try {
        for (const f of ["SettingsPaneDisplays.qml", "SettingsControls.qml", "SPopUp.qml", "GlassSlider.qml", "DisplayLayout.js"])
            cpSync(join(root, "MacShell", f), join(dir, f));
        const qmlDir = join(root, "shared");
        const dest = join(dir, "shared");
        mkdirSync(dest);
        for (const entry of readdirSync(qmlDir, { withFileTypes: true })) {
            if (entry.isFile() && /\.(qml|js|qsb|frag)$/.test(entry.name))
                cpSync(join(qmlDir, entry.name), join(dest, entry.name));
        }
        cpSync(join(qmlDir, "lang"), join(dest, "lang"), { recursive: true });

        writeFileSync(join(dir, "tst_customscale.qml"), `import QtQuick
import QtTest 1.0

Item {
    id: win
    width: 900; height: 2600

    QtObject {
        id: palObj
        property bool dark: false
        property color card: "#f5f5f7"
        property color cardBorder: "#d0d0d5"
        property color ctrl: "#ffffff"
        property color ctrlSel: "#ffffff"
        property color hover: "#e8e8ed"
        property color text: "#111111"
        property color text2: "#666666"
        property color text3: "#999999"
        property color track: "#dddddd"
        property color switchOff: "#dddddd"
        property color button: "#ffffff"
        property color buttonPressed: "#e4e4e7"
        property color buttonBorder: "#cccccc"
        property color field: "#f0f0f0"
        property color accent: "#ffd60a"
        property color danger: "#cc0014"
        property color ok: "#19722f"
        property color warn: "#9a5200"
        property color info: "#0066cc"
        property string fam: "DejaVu Sans"
        property var frame: win
        property var dock: dockObj
        property var win: winObj
    }
    QtObject {
        id: winObj
        property bool escapeCancel: false
    }
    QtObject {
        id: barObj
        property bool barEnabled: true
        property string barAutoHide: "never"
        property bool nightOn: false
        property real brightness: 0.5
        property int nightTemp: 4000
        property color menuBorderColor: "#8a9ab5"
    }
    QtObject {
        id: dockObj
        property color accent: palObj.accent
        property var bar: barObj
        property bool settingsGlass: false
        property url glassShaderUrl: ""
        property real glassLiquid: 1
        property real glassRim: 0.1125
        property real glassGrain: 0.03
        property real glassOpacity: 0.1
        property string glassState: "ok"
        property var monList: [
            { name: "DP-1", description: "Main", width: 1920, height: 1080, refreshRate: 60, scale: 1, transform: 0, vrr: false, disabled: false, availableModes: ["1920x1080@60.00Hz", "1280x720@59.94Hz"] },
            { name: "DP-2", description: "Second", width: 1280, height: 720, refreshRate: 60, scale: 1, transform: 0, vrr: false, disabled: false, availableModes: ["1280x720@59.94Hz"] }
        ]
        property string monitor: "DP-1"
        property string monitorPrimary: "DP-1"
        property var pendingLayout: null
        property string pendingLabel: ""
        property int revertLeft: 0
        property bool dockEnabled: true
        property string hideMode: "never"
        property var displaysBackend: null
        function monitorLayout() {
            return {
                "DP-1": { enabled: true, mode: "1920x1080@60.00", position: "0x0", scale: 1, transform: 0, vrr: 0 },
                "DP-2": { enabled: true, mode: "1280x720@59.94", position: "1920x0", scale: 1, transform: 0, vrr: 0 }
            }
        }
        function refreshMons() {}
        function allProfiles() { return [] }
        function activeDisplayProfile() { return "" }
        function findProfile(id) { return null }
        function applyDisplayProfile(id) {}
        function renameDisplayProfile(id, n) {}
        function deleteDisplayProfile(id) {}
        function stageArrangement() {}
        function barState() { return {} }
        function dockState() { return {} }
        function revertDisplayChanges() {}
        function keepDisplayChanges() {}
        property string primarySet: ""
        function setPrimary(n) { primarySet = n }
        function fontForWeight(w, f) { return f }
    }
    QtObject {
        id: ctxObj
        property var dock: dockObj
        property var settingsPal: palObj
    }
    SettingsPaneDisplays {
        id: pane
        ctx: ctxObj
        width: 800
    }

    function walk(item, fn) {
        if (!item) return;
        fn(item);
        var kids = item.children || [];
        for (var i = 0; i < kids.length; i++) walk(kids[i], fn);
    }
    function find(pred) {
        var out = null;
        walk(win, function(o) { if (!out && pred(o)) out = o; });
        return out;
    }
    function scaleField() { return find(function(o) { return o.placeholder === "1.30"; }); }
    function scalePopup() {
        return find(function(o) { return o.model !== undefined && o.model && o.model.length === 6 && String(o.model[5]).indexOf("Custom") === 0; });
    }
    function textInputOf(field) {
        var out = null;
        walk(field, function(o) { if (!out && o.text !== undefined && o.cursorPosition !== undefined) out = o; });
        return out;
    }
    function entry(name) { return pane.entryOf(name); }

    TestCase {
        name: "CustomScale"
        when: windowShown

        function test_monitor_switch_discards_uncommitted_text() {
            pane.initDraft();
            var pop = scalePopup(), field = scaleField();
            verify(pop !== null);
            verify(field !== null);
            pop.picked(pop.model.length - 1);
            compare(field.visible, true);
            var input = textInputOf(field);
            verify(input !== null);
            verify(input.activeFocus === true, "custom field focused");
            input.text = "1.7";
            pane.selected = "DP-2";
            compare(field.visible, false, "field hidden after monitor switch");
            compare(input.activeFocus, false, "hidden field releases focus");
            palObj.frame.forceActiveFocus();
            compare(entry("DP-1").scale, 1, "old monitor unchanged");
            compare(entry("DP-2").scale, 1, "new monitor not silently given discarded scale");
        }

        function test_preset_choice_wins_over_uncommitted_custom_text() {
            pane.initDraft();
            pane.selected = "DP-1";
            var pop = scalePopup(), field = scaleField();
            var preset = Number(pop.model[1]);
            pop.picked(pop.model.length - 1);
            var input = textInputOf(field);
            verify(input.activeFocus === true);
            input.text = "1.7";
            pop.picked(1);
            compare(field.visible, false);
            compare(input.activeFocus, false, "preset choice releases custom focus");
            compare(entry("DP-1").scale, preset, "preset stored");
            palObj.frame.forceActiveFocus();
            compare(entry("DP-1").scale, preset, "uncommitted text must not overwrite preset");
            pane.selected = "DP-2";
            palObj.frame.forceActiveFocus();
            compare(entry("DP-1").scale, preset);
        }

        function test_escape_clears_validation_error() {
            pane.initDraft();
            pane.selected = "DP-1";
            var pop = scalePopup(), field = scaleField();
            pop.picked(pop.model.length - 1);
            var input = textInputOf(field);
            input.forceActiveFocus();
            input.text = "nope";
            keyClick(Qt.Key_Return);
            var row = null;
            walk(win, function(o) { if (!row && o.customScaleInvalid === true) row = o; });
            verify(row !== null, "invalid row state set after bad input");
            keyClick(Qt.Key_Escape);
            compare(row.customScaleInvalid, false, "Escape resets error state");
            compare(entry("DP-1").scale, 1, "Escape does not apply invalid value");
        }

        // QA BUG-13: switching a display off in the draft hides it only from the Main display picker
        function test_disabled_display_stays_selectable_and_leaves_main_picker() {
            pane.initDraft();
            pane.selected = "DP-2";
            var row = find(function(o) { return o.title === "Second" && o.subtitle !== undefined; });
            verify(row !== null, "row of the selected display");
            var sw = null;
            walk(row, function(o) { if (!sw && o.checked !== undefined && o.toggled !== undefined) sw = o; });
            verify(sw !== null, "on/off switch");
            mouseClick(sw);
            compare(entry("DP-2").enabled, false, "the switch turns the display off");
            compare(entry("DP-1").enabled, true);
            dockObj.monList = dockObj.monList.slice();
            compare(pane.selectedMonitor.name, "DP-2", "still selected, so the switch can turn it back on");
            compare(pane.allRects().length, 2, "still in the arrangement");
            var box = find(function(o) { return o.monRect !== undefined && o.modelData && o.modelData.name === "DP-2"; });
            verify(box !== null && box.visible, "arrangement box still there");
            var offs = 0;
            walk(box, function(o) { if (o.visible && typeof o.text === "string" && /(^|\\W)Off$/.test(o.text)) offs++; });
            compare(offs, 1, "box is marked Off exactly once");
            var picker = function(names) { return find(function(o) { return o.segWidth !== undefined && o.model && Array.from(o.model).join() === names; }); };
            verify(picker("DP-1") !== null, "Main display picker offers only the active display");
            verify(picker("DP-1,DP-2") === null);
            mouseClick(sw);
            compare(entry("DP-2").enabled, true, "the switch turns it back on");
            verify(picker("DP-1,DP-2") !== null, "back in the picker once it is on again");
        }

        function test_main_display_picker_sets_the_display_it_shows() {
            var two = dockObj.monList;
            dockObj.monList = two.concat([Object.assign({}, two[1], { name: "DP-3", description: "Third" })]);
            pane.initDraft();
            pane.setEntry("DP-1", { enabled: false });
            var seg = find(function(o) { return o.segWidth !== undefined && o.model && Array.from(o.model).join() === "DP-2,DP-3"; });
            verify(seg !== null, "switched-off first display is not offered");
            compare(seg.current, 0);
            dockObj.monitorPrimary = "DP-3";
            compare(seg.current, 1, "highlights the current main display");
            seg.picked(0);
            compare(dockObj.primarySet, "DP-2", "index maps to the shown list, not to all displays");
            dockObj.monitorPrimary = "DP-1";
            dockObj.monList = two;
            pane.initDraft();
        }
    }
}
`);

        const env = { ...process.env, QT_QPA_PLATFORM: "offscreen", QT_ASSUME_STDERR_HAS_CONSOLE: "1", LC_ALL: "C.UTF-8" };   // the lookups below use the English labels
        delete env.WAYLAND_DISPLAY;
        delete env.DISPLAY;
        delete env.HYPRLAND_INSTANCE_SIGNATURE;
        const r = spawnSync(runner, ["-input", join(dir, "tst_customscale.qml"), "-o", "-,txt"], { env, encoding: "utf8" });
        const out = `${r.stdout || ""}\n${r.stderr || ""}`;
        assert.equal(r.status, 0, `custom scale offscreen QML test failed:\n${out}`);
        for (const name of ["test_monitor_switch_discards_uncommitted_text", "test_preset_choice_wins_over_uncommitted_custom_text", "test_escape_clears_validation_error", "test_disabled_display_stays_selectable_and_leaves_main_picker", "test_main_display_picker_sets_the_display_it_shows"])
            assert.match(out, new RegExp(`PASS\\s+.*::${name}\\(\\)`), `${name} did not pass:\n${out}`);
        console.log("ok item1307 custom scale QML");
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
}
