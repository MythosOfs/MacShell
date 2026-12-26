// Displays and Focus settings: the last display stays on, the draft counts, typed text is not lost.
//   node tests/test_r13_w2_displays.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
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
function lib(file) {
    const c = vm.createContext({});
    vm.runInContext(read(file).replace(/^\.pragma library/m, ""), c);
    return c;
}
const plain = (v) => JSON.parse(JSON.stringify(v));
const D = lib("DisplayLayout.js"), F = lib("FocusModes.js");
const mon = (name, over) => ({ name, x: 0, y: 0, width: 1920, height: 1080, refreshRate: 60, scale: 1, transform: 0, vrr: false, disabled: false,
    availableModes: ["1920x1080@60.00Hz", "1280x720@59.94Hz"], ...over });
const off = (name) => mon(name, { width: 0, height: 0, disabled: true });
const on = (over) => ({ enabled: true, mode: "1920x1080@60.00", position: "0x0", scale: 1, transform: 0, vrr: 0, ...over });

function backend(monList, displays = {}) {
    const src = read("DockDisplaysBackend.qml");
    const c = vm.createContext({
        DisplayLayout: D, monList, displays: { primary: "", modes: {}, profiles: [], activeProfile: "", ...displays }, sent: [], monitorPrimary: "",
        pendingLayout: null, pendingBar: null, pendingDock: null, pendingPrevLayout: null, pendingPrevBar: null, pendingPrevDock: null,
        pendingLabel: "", pendingProfile: null, revertLeft: 0, savedModesPending: false, monRefreshPending: false, knownNames: "", refreshes: 0,
        dock: { dockEnabled: true, hideMode: "never", monitor: "" }, bar: { barEnabled: true, barAutoHide: "never" },
        revertTimer: { restart() {}, stop() {} }, monRefreshSoon: { restart() {} }, refreshMons() { c.refreshes++; }, saveDisplays() { c.saved = plain(c.displays); },
        Quickshell: { execDetached(argv) { c.sent.push(argv[2]); } },
    });
    vm.runInContext(fns(read("MacDock.qml"), ["normalizeModeEntry"]) + fns(src, ["connectedNames", "applySavedModes", "barState", "dockState", "monitorLayout",
        "applyLayout", "applyChrome", "stageArrangement", "keepDisplayChanges", "revertDisplayChanges", "builtinProfiles", "allProfiles", "findProfile",
        "applyDisplayProfile", "saveCurrentAsProfile"]) + "\nfunction listed(text) {" + braced(src, src.indexOf("onStreamFinished:")) + "}", c);
    c.arrive = (l) => c.listed(JSON.stringify(l));
    return c;
}
const turnsOff = (code, name) => new RegExp(`output = "${name}", disabled = true`).test(code);
const turnsOn = (code, name) => new RegExp(`output = "${name}", (disabled = false, )?mode = `).test(code);

test("saved rules never switch the last connected display off", () => {
    const c = backend([mon("eDP-1")], { modes: { "eDP-1": on({ enabled: false }), "DP-3": on() } });
    c.applySavedModes();
    assert.ok(!turnsOff(c.sent[0], "eDP-1") && turnsOn(c.sent[0], "eDP-1"), c.sent[0]);
});

test("a display that is off is switched on explicitly, or Hyprland keeps its earlier disabled rule; Revert does so too", () => {
    const c = backend([mon("DP-1"), mon("DP-2")]);
    c.stageArrangement({ "DP-1": on(), "DP-2": on({ enabled: false }) });
    c.monList = [mon("DP-1"), off("DP-2")];
    c.revertDisplayChanges();
    assert.match(c.sent[1], /output = "DP-2", disabled = false, mode = /);
    assert.doesNotMatch(c.sent[1], /output = "DP-1", disabled/);
});

test("a profile without its display and an all-off layout keep the primary display, and Keep saves what is on", () => {
    const hdmiOnly = { id: "custom-tv", name: "TV", monitors: { "HDMI-A-1": on(), "eDP-1": on({ enabled: false }) } };
    const c = backend([mon("eDP-1")], { profiles: [hdmiOnly] });
    c.applyDisplayProfile("custom-tv");
    assert.ok(turnsOn(c.sent[0], "eDP-1"), c.sent[0]);
    const all = backend([mon("DP-1"), mon("DP-2")], { primary: "DP-2" });
    all.monitorPrimary = "DP-2";
    all.stageArrangement({ "DP-1": on({ enabled: false }), "DP-2": on({ enabled: false }) });
    assert.ok(turnsOff(all.sent[0], "DP-1") && turnsOn(all.sent[0], "DP-2"), all.sent[0]);
    all.keepDisplayChanges();
    assert.equal(all.saved.modes["DP-2"].enabled, true);
    assert.equal(all.saved.modes["DP-1"].enabled, false);
});

test("one of two displays off is left exactly as it is; Hyprland's FALLBACK output does not count as a display", () => {
    const layout = { "DP-1": on(), "DP-2": on({ enabled: false }) };
    assert.equal(D.keepOneActive(layout, [mon("DP-1"), mon("DP-2")], "DP-2"), layout);
    const kept = D.keepOneActive({ "eDP-1": on({ enabled: false }) }, [mon("FALLBACK"), off("eDP-1")], "");
    assert.equal(kept["eDP-1"].enabled, true);
    const noModes = D.keepOneActive({ "eDP-1": { enabled: false, mode: "" } }, [{ ...off("eDP-1"), availableModes: [] }], "");
    assert.match(D.buildEval(kept), /eDP-1.*1920x1080@60/);
    assert.match(D.buildEval(noModes), /mode = "preferred"/);
});

test("saved rules wait until a display is listed, then run once", () => {
    const c = backend([], { modes: { "DP-1": on({ scale: 1.25 }) } });
    c.applySavedModes();
    c.arrive([]);
    c.arrive([mon("FALLBACK")]);
    assert.deepEqual(plain(c.sent), []);
    c.arrive([mon("DP-1")]);
    assert.match(c.sent[0], /scale = 1.25/);
    c.arrive([mon("DP-1", { scale: 1.25 })]);
    assert.equal(c.sent.length, 1);
});

test("pulling the last active display brings the switched-off one back, plugging it in restores the saved state", () => {
    const c = backend([], { modes: { "DP-3": on(), "eDP-1": on({ enabled: false }) } });
    c.applySavedModes();
    c.arrive([mon("DP-3"), mon("eDP-1")]);
    assert.ok(turnsOff(c.sent.at(-1), "eDP-1"));
    c.arrive([mon("DP-3"), off("eDP-1")]);
    assert.equal(c.sent.length, 1, "switching off is not unplugging");
    c.arrive([off("eDP-1")]);
    assert.ok(turnsOn(c.sent.at(-1), "eDP-1"), c.sent.at(-1));
    c.arrive([mon("DP-3"), mon("eDP-1")]);
    assert.ok(turnsOff(c.sent.at(-1), "eDP-1"), c.sent.at(-1));
});

test("Revert does not leave the discarded profile behind as the active one, Keep stores it", () => {
    const c = backend([mon("DP-1"), mon("DP-2", { x: 1920 })], { activeProfile: "work" });
    c.applyDisplayProfile("gaming");
    c.revertDisplayChanges();
    assert.equal(c.displays.activeProfile, "work");
    c.applyDisplayProfile("gaming");
    c.keepDisplayChanges();
    assert.equal(c.saved.activeProfile, "gaming");
});

function pane(monList) {
    const src = read("SettingsPaneDisplays.qml");
    const root = { monList, pendingLayout: null };
    const c = vm.createContext({ DisplayLayout: D, root, draft: {}, edited: [], draftReady: false, selected: "" });
    vm.runInContext(fns(read("DockDisplaysBackend.qml"), ["monitorLayout"]).replace("monList", "root.monList")
        + fns(src, ["defaultSelected", "posOf", "entryOf", "setEntry", "rectOf", "allRects", "initDraft", "rectOf2", "draftLayout"]), c);
    root.monitorLayout = c.monitorLayout;
    c.initDraft();
    return c;
}

test("the canvas uses the drafted resolution, and an overlap is named before Apply", () => {
    const list = [mon("DP-1"), mon("DP-2", { x: 1920 })];
    const c = pane(list);
    assert.equal(D.draftOverlap(list, c.draft), null);
    c.setEntry("DP-1", { mode: "1280x720@59.94" });
    assert.deepEqual([c.allRects()[0].w, c.allRects()[0].h], [1280, 720]);
    c.setEntry("DP-2", { position: "1280x0" });
    assert.equal(D.draftOverlap(list, c.draft), null, "right next to the smaller picture");
    c.setEntry("DP-2", { position: "1000x0" });
    assert.deepEqual(plain(D.draftOverlap(list, c.draft)), ["DP-1", "DP-2"]);
    c.setEntry("DP-2", { enabled: false });
    assert.equal(D.draftOverlap(list, c.draft), null);
});

test("saving a profile with an open draft stores the draft", () => {
    const list = [mon("DP-1")], c = backend(list), p = pane(list);
    p.setEntry("DP-1", { scale: 1.5 });
    const id = c.saveCurrentAsProfile("Desk", p.draftLayout());
    assert.equal(c.saved.profiles[0].monitors["DP-1"].scale, 1.5);
    assert.equal(c.saved.activeProfile, "", "a draft that is not applied is not active");
    assert.equal(c.saveCurrentAsProfile("Live"), "custom-live");
    assert.equal(c.saved.profiles.find((x) => x.id === id).name, "Desk");
    assert.equal(c.saved.profiles.at(-1).monitors["DP-1"].scale, 1);
});

test("the largest scale follows the resolution, HDR shows what the output does", () => {
    assert.equal(D.maxScaleOf("1920x1080@60.00"), 2);
    assert.equal(D.maxScaleOf("3840x2160@60.00"), 4);
    assert.equal(D.maxScale(1080, 1920), 2);
    assert.equal(D.maxScaleOf("1280x720@60.00"), 2);
    assert.deepEqual(["srgb", "wide", "hdr", "hdredid", undefined].map((p) => D.hdrState({ colorManagementPreset: p })), ["off", "off", "on", "on", ""]);
});

function focusPane() {
    const src = read("SettingsPaneFocusNotif.qml");
    const c = vm.createContext({ FocusModes: F, openEdits: {}, openId: "", timeRejected: false, prefsWindow: { escapeCancel: false }, calls: [] });
    c.root = { bar: { focusProfiles: F.defaultProfiles(), updateFocusProfile(id, patch) {
        c.calls.push([id, plain(patch)]);
        c.root.bar.focusProfiles = F.updateProfile(c.root.bar.focusProfiles, id, patch);
        c.curProf = F.findProfile(c.root.bar.focusProfiles, c.curProf.id);
    } } };
    c.curProf = F.findProfile(c.root.bar.focusProfiles, "work");
    vm.runInContext(fns(src, ["savedText", "typed", "dropOnEscape", "commitEdits"]) + "\nfunction switched() {" + braced(src, src.indexOf("onSelectedIdChanged:")) + "}", c);
    c.select = (id) => { c.curProf = F.findProfile(c.root.bar.focusProfiles, id); c.switched(); };
    return c;
}

test("typed Focus text goes to the profile it was typed in, exactly once", () => {
    const c = focusPane();
    c.typed("allowApps", "slack, zoom");
    c.select("sleep");
    c.commitEdits({});
    assert.deepEqual(c.calls, [["work", { allowApps: ["slack", "zoom"] }]]);
});

test("a switch, day or Clear saves the open text along with its own change", () => {
    const c = focusPane();
    c.typed("start", "08:15");
    c.typed("wallpaper", "/a.png");
    c.commitEdits({ schedule: { days: [1] } });
    c.typed("wallpaper", "/b.png");
    c.commitEdits({ wallpaper: "" });
    assert.deepEqual(c.calls, [["work", { wallpaper: "/a.png", schedule: { start: "08:15", days: [1] } }], ["work", { wallpaper: "" }]]);
});

test("an invalid time is refused with a notice, Escape drops the text", () => {
    const c = focusPane();
    c.typed("end", "25:00");
    c.commitEdits({});
    assert.equal(c.timeRejected, true);
    c.typed("end", "18:00");
    assert.equal(c.timeRejected, false);
    c.prefsWindow.escapeCancel = true;
    assert.equal(c.dropOnEscape(), true);
    c.commitEdits({});
    assert.deepEqual(c.calls, []);
});
