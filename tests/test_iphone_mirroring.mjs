// Item 374: iPhone Mirroring (uxplay) wiring in MacBar.qml / SettingsWindow.qml: opt-in default, settings persistence,
// the helper calls behind the switch, failure feedback, and the Spotlight action.   node tests/test_iphone_mirroring.mjs
import assert from "node:assert/strict";
import { readFileSync, existsSync, statSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";
import { qmlSource, spotlightBody } from "./qml_source.mjs";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const bar = qmlSource("MacBar.qml", "root.");
const settings = Object.values(loadSources()).join("\n");

function block(src, marker, open = "{", close = "}") {
    const at = src.indexOf(marker);
    assert.ok(at >= 0, `missing: ${marker}`);
    const start = src.indexOf(open, at);
    for (let i = start, d = 0; i < src.length; i++) {
        if (src[i] === open) d++;
        else if (src[i] === close && --d === 0) return src.slice(start, i + 1);
    }
    throw new Error(`unclosed: ${marker}`);
}
// A QML function evaluated against a plain object standing in for the component's scope.
function fn(src, name, scope) {
    const at = src.indexOf(`function ${name}(`);
    assert.ok(at >= 0, `missing function ${name}`);
    const body = block(src.slice(at), "{");
    const text = src.slice(at, src.indexOf(body, at) + body.length);
    scope.root ??= scope;
    return new Function("scope", `with (scope) { return (${text}); }`)(scope);
}

// Opt-in: off by default and both keys persist in macbar/settings.json.
assert.match(bar, /property bool iphoneMirroring: false\b/);
assert.match(bar, /property string iphoneMirroringName: ""/);
const keys = new Function(`return ${block(bar, "readonly property var settingKeys:", "[", "]")}`)();
assert.ok(keys.includes("iphoneMirroring") && keys.includes("iphoneMirroringName"));

// Persistence round trip through the real saveSettings / applySettings.
{
    let saved = "";
    const src = { iphoneMirroring: true, iphoneMirroringName: "Leon's Mac", accent: "#0a84ff" };
    const scope = { settingKeys: ["iphoneMirroring", "iphoneMirroringName"], root: src, lastSavedSettings: "", settingsBlocked: false, saveWaiting: false, store: { setText: (t) => { saved = t; } } };
    fn(bar, "saveSettings", scope)();
    const back = { iphoneMirroring: false, iphoneMirroringName: "" };
    const applyScope = { root: back };
    Object.defineProperty(back, "setSettingKey", { value: fn(bar, "setSettingKey", applyScope), enumerable: false });
    fn(bar, "applySettings", applyScope)(JSON.parse(saved), scope.settingKeys);
    assert.deepEqual(back, { iphoneMirroring: true, iphoneMirroringName: "Leon's Mac" });
}

// The helper exists, is executable, and the switch drives it: start with the name when on, stop when off.
const script = new URL("../MacShell/assets/uxplay-ctl.sh", import.meta.url);
assert.ok(existsSync(script) && (statSync(script).mode & 0o111), "assets/uxplay-ctl.sh must be executable");
function backend(state) {
    const proc = { running: false, command: [] };
    const scope = { ...state, mirrorScript: "/x/uxplay-ctl.sh", mirrorProc: proc, mirrorNext: null, mirrorOp: "", mirrorAnnounce: false };
    scope.mirrorRun = fn(bar, "mirrorRun", scope);
    scope.mirrorApply = fn(bar, "mirrorApply", scope);
    return { scope, proc };
}
{
    const { scope, proc } = backend({ iphoneMirroring: true, iphoneMirroringName: "Phone" });
    scope.mirrorApply(false, true);
    assert.deepEqual(proc.command.slice(3), ["/x/uxplay-ctl.sh", "start", "Phone"]);
    assert.equal(proc.command[0], "sh");
    assert.equal(scope.mirrorOp, "start");
    // busy: the latest request waits instead of running two helpers at once
    scope.iphoneMirroring = false;
    scope.mirrorApply(false, true);
    assert.deepEqual(scope.mirrorNext, ["stop"]);
    proc.running = false;
    scope.mirrorRun(scope.mirrorNext);
    assert.deepEqual(proc.command.slice(4), ["stop"]);
}
{
    // the Sharing pane's refresh must not replace a queued stop (switch off, receiver still running)
    const { scope, proc } = backend({ iphoneMirroring: false, iphoneMirroringName: "" });
    scope.mirrorRefresh = fn(bar, "mirrorRefresh", scope);
    proc.running = true;
    scope.mirrorApply(false, true);
    scope.mirrorRefresh();
    assert.deepEqual(scope.mirrorNext, ["stop"]);
}
{
    const { scope, proc } = backend({ iphoneMirroring: true, iphoneMirroringName: "" });
    scope.mirrorApply(true, true);
    assert.deepEqual(proc.command.slice(4), ["restart", ""]);
}
// Name changes restart a running receiver; the switch alone starts/stops; nothing runs before settings load.
assert.match(bar, /onIphoneMirroringChanged: if \(settingsReady\) mirrorApply\(false, true\)/);
assert.match(bar, /onIphoneMirroringNameChanged: if \(settingsReady && iphoneMirroring\) mirrorApply\(true, true\)/);
assert.match(bar, /onSettingsReadyChanged: \{[^}]*if \(iphoneMirroring\) mirrorApply\(false, false\);/);

// Result handling: a failed start turns the switch back off and tells the user why.
const finished = block(bar.slice(bar.indexOf("id: mirrorProc")), "onStreamFinished:").slice(1, -1);
function onResult(text, state) {
    const notes = [];
    const root = { mirrorState: "", mirrorAnnounce: true, iphoneMirroringName: "", ...state };
    new Function("text", "root", "Quickshell", "I18n", `with (root) {${finished}}`)(text, root, { execDetached: (a) => notes.push(a) }, { tr: (s) => s });
    return { root, notes };
}
{
    const r = onResult("uxplay is not installed\nmissing\n", { mirrorOp: "start", iphoneMirroring: true });
    assert.equal(r.root.mirrorState, "missing");
    assert.equal(r.root.iphoneMirroring, false);
    assert.match(r.notes[0].at(-1), /pacman -S uxplay/);
}
{
    const r = onResult("uxplay exited: zeroconf failed\nstopped\n", { mirrorOp: "start", iphoneMirroring: true });
    assert.equal(r.root.iphoneMirroring, false);
    assert.match(r.notes[0].at(-1), /zeroconf failed/);
}
{
    const r = onResult("running\n", { mirrorOp: "start", iphoneMirroring: true, iphoneMirroringName: "Phone" });
    assert.equal(r.root.iphoneMirroring, true);
    assert.match(r.notes[0].at(-1), /Screen Mirroring › Phone/);
    const quiet = onResult("running\n", { mirrorOp: "start", iphoneMirroring: true, mirrorAnnounce: false });
    assert.equal(quiet.notes.length, 0, "auto-start at login stays silent");
    const status = onResult("stopped\n", { mirrorOp: "status", iphoneMirroring: false });
    assert.equal(status.root.mirrorState, "stopped");
    assert.equal(status.notes.length, 0);
}

// Spotlight: "iPhone Mirroring" / "AirPlay" / "UxPlay" find the toggle, which shows and flips the state.
const actionBody = spotlightBody(bar, "actionItems");
function spot(q, state) {
    const calls = [];
    const openSettings = (id) => calls.push(`settings:${id}`);
    const root = { ...state, openSettings, toggleIphoneMirroring: () => calls.push("toggle") };
    const items = new Function("q", "root", "openSettings", "sh", "I18n", "prefixOnly", actionBody)(
        q, root, openSettings, () => {}, { tr: (s) => s }, false);
    return { item: items.find((i) => i.title === "iPhone Mirroring"), first: items[0], calls };
}
for (const q of ["iphone mirroring", "iPhone", "airplay", "AirPlay Mirroring", "uxplay"]) {
    const r = spot(q, { iphoneMirroring: false, mirrorState: "" });
    assert.ok(r.item, `Spotlight "${q}" must find iPhone Mirroring`);
}
{
    const off = spot("iphone mirroring", { iphoneMirroring: false, mirrorState: "stopped" });
    assert.equal(off.first.title, "iPhone Mirroring");
    assert.match(off.item.sub, /^Off/);
    assert.equal(off.item.glyph, "airplay");
    off.item.run();
    assert.deepEqual(off.calls, ["toggle"]);
    const on = spot("airplay", { iphoneMirroring: true, mirrorState: "running" });
    assert.match(on.item.sub, /^On/);
    const missing = spot("uxplay", { iphoneMirroring: false, mirrorState: "missing" });
    assert.match(missing.item.sub, /not installed/);
    missing.item.run();
    assert.deepEqual(missing.calls, ["settings:sharing"]);
}

// Settings › Sharing: the switch flips the bar setting, is disabled without uxplay, and the pane refreshes the state.
const pane = block(settings, "id: paneSharing");
assert.match(pane, /root\.bar\.mirrorRefresh\(\)/);
assert.match(pane, /title: I18n\.tr\("iPhone Mirroring \(AirPlay \/ UxPlay\)"\)/);
assert.match(pane, /enabled: mirrorRow\.st !== "missing"/);
assert.match(pane, /onToggled: v => \{ if \(root\.bar\) root\.bar\.iphoneMirroring = v; \}/);
assert.match(pane, /root\.bar\.iphoneMirroringName = text\.trim\(\)/);

console.log("ok - iPhone Mirroring wiring");
