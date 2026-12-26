// Display "Apply" keeps the Dock/Menu Bar modes and the live layout; an unreadable Dock settings.json is backed up
// before the first save.   node tests/test_r13_c1_displays.mjs
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8").replaceAll(" as Process)", ")");   // a QML cast, no JavaScript
function braced(src, at) {
    let i = src.indexOf("{", at) + 1;
    for (let depth = 1; depth > 0; i++) depth += src[i] === "{" ? 1 : src[i] === "}" ? -1 : 0;
    return src.slice(src.indexOf("{", at) + 1, i - 1);
}
function fns(src, names) {
    return names.map((n) => {
        const at = src.indexOf(`function ${n}(`);
        assert.ok(at >= 0, `${n} missing`);
        return src.slice(at, src.indexOf("{", src.indexOf(")", at))) + "{" + braced(src, src.indexOf(")", at)) + "}";
    }).join("\n");
}
const layoutJs = vm.createContext({});
vm.runInContext(read("DisplayLayout.js").replace(/^\.pragma library/m, ""), layoutJs);

const mon = (over) => ({ name: "DP-1", x: 0, y: 0, width: 2560, height: 1440, refreshRate: 60, scale: 1, transform: 0, vrr: false,
    disabled: false, availableModes: ["2560x1440@60.00Hz", "2560x1440@144.00Hz"], ...over });

function backend(hideMode, barAutoHide) {
    const c = vm.createContext({
        DisplayLayout: layoutJs, monList: [mon()], pendingLayout: null, pendingBar: null, pendingDock: null,
        pendingPrevLayout: null, pendingPrevBar: null, pendingPrevDock: null, pendingLabel: "", revertLeft: 0,
        dock: { dockEnabled: true, hideMode }, bar: { barEnabled: true, barAutoHide },
        revertTimer: { restart() {}, stop() {} }, applyLayout(l) { c.applied = l; },
    });
    vm.runInContext(fns(read("DockDisplaysBackend.qml"), ["barState", "dockState", "monitorLayout", "applyChrome", "stageArrangement",
        "revertDisplayChanges"]), c);
    return c;
}

test("R13b-4: Apply and Revert leave every Dock and Menu Bar mode alone", () => {
    for (const hide of ["never", "smart", "always"]) for (const bar of ["never", "fullscreen", "always"]) {
        const c = backend(hide, bar);
        const modes = () => [c.dock.hideMode, c.bar.barAutoHide];
        c.stageArrangement(c.monitorLayout(), c.barState(), c.dockState(), "x");
        assert.deepEqual(modes(), [hide, bar], "apply");
        c.revertDisplayChanges();
        assert.deepEqual(modes(), [hide, bar], "revert");
        // a profile that only knows "hides or not": flips the mode when it differs, and Revert restores the original
        for (const autoHide of [true, false]) {
            c.stageArrangement(c.monitorLayout(), { enabled: true, autoHide }, { enabled: true, autoHide }, "profile");
            assert.equal(c.dock.hideMode !== "never", autoHide);
            assert.equal(c.bar.barAutoHide !== "never", autoHide);
            if (autoHide && hide !== "never") assert.equal(c.dock.hideMode, hide);
            c.revertDisplayChanges();
            assert.deepEqual(modes(), [hide, bar], "revert of a profile");
        }
    }
});

function pane(monList) {
    const src = read("SettingsPaneDisplays.qml");
    const root = { monList, pendingLayout: null, barState: () => ({}), dockState: () => ({}), stageArrangement(l) { root.sent = l; } };
    const c = vm.createContext({ DisplayLayout: layoutJs, I18n: { tr: (s) => s }, root, draft: {}, edited: [], draftReady: false, selected: "" });
    c.dispPane = c;
    vm.runInContext(fns(read("DockDisplaysBackend.qml"), ["monitorLayout"]).replace("monList", "root.monList"), c);
    root.monitorLayout = c.monitorLayout;
    const at = src.indexOf("Connections {");
    vm.runInContext(fns(src, ["defaultSelected", "mergeNewMonitors", "posOf", "entryOf", "setEntry", "initDraft", "rectOf2", "draftLayout", "applyDraft"])
        + "\n" + braced(src, at).replace(/target:.*/, ""), c);
    c.live = (l) => { root.monList = l; c.onMonListChanged(); };
    c.pending = (l) => { root.pendingLayout = l; if (c.onPendingLayoutChanged) c.onPendingLayoutChanged(); };
    c.apply = () => { c.applyDraft(); return JSON.parse(JSON.stringify(root.sent)); };
    c.initDraft();
    return c;
}

test("R13c-6: profile then Apply sends the profile's layout, not the old draft", () => {
    const c = pane([mon()]);
    c.setEntry("DP-1", { scale: 2 });
    c.pending({ "DP-1": {} });
    c.live([mon({ refreshRate: 144, scale: 1.5 })]);
    const sent = c.apply()["DP-1"];
    assert.equal(sent.scale, 1.5);
    assert.match(sent.mode, /@144/);
});

test("R13c-6: Revert then Apply keeps the live layout; unedited entries always follow it", () => {
    const c = pane([mon(), mon({ name: "DP-2", x: 2560 })]);
    c.setEntry("DP-1", { scale: 1.25 });
    c.pending(c.apply());
    c.live([mon({ scale: 1.25 }), mon({ name: "DP-2", x: 2560 })]);
    c.pending(null);
    c.live([mon(), mon({ name: "DP-2", x: 2560 })]);
    assert.equal(c.apply()["DP-1"].scale, 1);
    // an edit that was not applied yet survives a refresh, the other monitor follows the live state
    c.setEntry("DP-1", { scale: 2 });
    c.live([mon(), mon({ name: "DP-2", x: 2560, refreshRate: 144 })]);
    const sent = c.apply();
    assert.equal(sent["DP-1"].scale, 2);
    assert.match(sent["DP-2"].mode, /@144/);
});

test("R13c-6: a switched-off monitor keeps its free place next to the others", () => {
    const off = mon({ name: "DP-2", disabled: true });
    const c = pane([mon(), off]);
    assert.equal(c.draft["DP-2"].position, "2560x0");
    c.live([mon({ refreshRate: 144 }), off]);
    assert.equal(c.draft["DP-2"].position, "2560x0");
    const both = pane([mon(), mon({ name: "DP-2", x: 2560 })]);
    both.live([mon(), off]);
    assert.equal(both.draft["DP-2"].enabled, false);
    assert.equal(both.draft["DP-2"].position, "2560x0");
});

test("R13b-5: an unreadable Dock settings.json is kept byte for byte and never overwritten without a copy", () => {
    const src = read("MacDock.qml");
    const store = braced(src, src.lastIndexOf("FileView {", src.indexOf("id: settingsStore")));
    const proc = read("SettingsBackup.qml");
    const dir = mkdtempSync(join(tmpdir(), "r13-dock-"));
    try {
        const file = join(dir, "settings.json");
        const load = (text) => {
            writeFileSync(file, text);
            const writes = [];
            const c = vm.createContext({ console: { warn() {} }, text: () => text, iconSize: 48, settingKeys: ["iconSize"], lastSavedSettings: "", settingsReady: false,
                settingsBlocked: false, saveWaiting: false, dockStyle: "blur", settingsStore: { path: file, setText: (s) => writes.push(s) }, settingsBackupL: { item: null, set active(on) { if (on) this.item = { running: false }; } },
                saveTimer: { restart() { c.saveSettings(); } }, applySettings(o) { if (o.iconSize) c.iconSize = o.iconSize; } });
            c.root = c;
            Object.assign(c, vm.runInContext("(" + src.match(/settingsBackupL\.setSource\(Qt\.resolvedUrl\("SettingsBackup\.qml"\), (\{.*?\})\)/)[1] + ")", c));
            vm.runInContext(fns(src, ["saveSettings", "protectSettings"]) + "\nfunction loaded() {" + braced(store, store.indexOf("onLoaded:")) + "}", c);
            c.loaded();
            return { c, writes };
        };
        const broken = '{ "iconSize": 64, }\n';
        const { c, writes } = load(broken);
        assert.equal(c.settingsReady, true, "the Dock still starts");
        assert.equal(c.settingsBackupL.item?.running, true);
        assert.equal(c.store.path, file);
        c.saveSettings();
        assert.deepEqual(writes, [], "no save before the copy exists");
        const argv = vm.runInContext(proc.match(/command: (\[[\s\S]*?\])\n/)[1], c);
        const exited = (code) => vm.runInContext(`(function (code) {${braced(proc, proc.indexOf("onExited:"))}})`, c)(code);
        exited(1);
        assert.deepEqual(writes, [], "a failed copy keeps the original");
        execFileSync(argv[0], [...argv].slice(1));
        execFileSync(argv[0], [...argv].slice(1));
        const copies = readdirSync(dir).filter((f) => f.startsWith("settings.json.corrupt-"));
        assert.equal(copies.length, 1, "the same content is copied once");
        assert.equal(readFileSync(join(dir, copies[0]), "utf8"), broken);
        exited(0);
        assert.equal(writes.length, 1, "saving works again");
        for (const text of ['{"iconSize": 64}', "", " \n"]) assert.equal(load(text).c.settingsBackupL.item, null, JSON.stringify(text));
        assert.equal(load("null").c.settingsBackupL.item?.running, true, "valid JSON that is no settings object");
    } finally { rmSync(dir, { recursive: true }); }
});
