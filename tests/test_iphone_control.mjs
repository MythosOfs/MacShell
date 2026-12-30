// Item 388: PC -> iPhone Control (Bluetooth LE HID) wiring in MacBar.qml / SettingsWindow.qml / macshell.lua: opt-in
// default, persistence, the helper calls, result handling, Spotlight, IPC and the Settings pane.
//   node tests/test_iphone_control.mjs
import assert from "node:assert/strict";
import { readFileSync, existsSync, statSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";
import { qmlSource, spotlightBody } from "./qml_source.mjs";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const bar = qmlSource("MacBar.qml", "root.");
const settings = Object.values(loadSources()).join("\n");
const lua = read("../MacShell/macshell.lua");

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
function fn(src, name, scope) {
    const at = src.indexOf(`function ${name}(`);
    assert.ok(at >= 0, `missing function ${name}`);
    const body = block(src.slice(at), "{");
    const text = src.slice(at, src.indexOf(body, at) + body.length);
    scope.root ??= scope;
    return new Function("scope", `with (scope) { return (${text}); }`)(scope);
}

// Opt-in: off by default, persisted, and only started at login when it was on.
assert.match(bar, /property bool iphoneControl: false\b/);
const keys = new Function(`return ${block(bar, "readonly property var settingKeys:", "[", "]")}`)();
assert.ok(keys.includes("iphoneControl"));
assert.match(bar, /onSettingsReadyChanged: \{[^}]*if \(iphoneControl\) hidApply\(false\);/);
assert.match(bar, /onIphoneControlChanged: if \(settingsReady\) hidApply\(true\)/);

// Both helpers ship executable.
for (const f of ["iphone-hid-ctl.sh", "mac-iphone-hid"]) {
    const p = new URL(`../MacShell/assets/${f}`, import.meta.url);
    assert.ok(existsSync(p) && (statSync(p).mode & 0o111), `assets/${f} must be executable`);
}

// The switch starts with the device name / stops; one helper at a time, the latest request waits.
function backend(state) {
    const proc = { running: false, command: [] };
    const notes = [];
    const scope = { iphoneMirroringName: "", ...state, hidScript: "/x/iphone-hid-ctl.sh", hidProc: proc, hidNext: null,
                    hidOp: "", hidAnnounce: false,
                    Quickshell: { execDetached: (a) => notes.push(a) }, I18n: { tr: (s) => s } };
    for (const f of ["hidRun", "hidApply", "hidRefresh", "hidSignal", "toggleIphoneControl"]) scope[f] = fn(bar, f, scope);
    return { scope, proc, notes };
}
{
    const { scope, proc } = backend({ iphoneControl: true, iphoneMirroringName: "Leon's PC" });
    scope.hidApply(true);
    assert.deepEqual(proc.command.slice(3), ["/x/iphone-hid-ctl.sh", "start", "Leon's PC"]);
    assert.equal(scope.hidOp, "start");
    assert.equal(scope.hidAnnounce, true);
    scope.iphoneControl = false;
    scope.hidApply(true);
    assert.deepEqual(scope.hidNext, ["stop"]);
    scope.hidRefresh();
    assert.deepEqual(scope.hidNext, ["stop"], "a refresh never replaces a queued stop");
    scope.toggleIphoneControl();
    assert.equal(scope.iphoneControl, true);
}
{
    // capture / release / pair go to the helper only while the feature is on; otherwise the user is told where
    const on = backend({ iphoneControl: true });
    on.scope.hidSignal("capture");
    assert.deepEqual(on.proc.command.slice(4), ["capture"]);
    const off = backend({ iphoneControl: false });
    off.scope.hidSignal("capture");
    assert.equal(off.proc.running, false);
    assert.match(off.notes[0].at(-1), /Sharing first/);
}

// Result handling.
const finished = block(bar.slice(bar.indexOf("id: hidProc")), "onStreamFinished:").slice(1, -1);
function onResult(text, state) {
    const notes = [];
    const root = { hidState: "", hidInfo: {}, hidAnnounce: true, iphoneMirroringName: "", ...state };
    root.hidNeedText = fn(bar, "hidNeedText", { I18n: { tr: (s) => s } });
    new Function("text", "root", "Quickshell", "I18n", `with (root) {${finished}}`)(text, root, { execDetached: (a) => notes.push(a) }, { tr: (s) => s });
    return { root, notes };
}
{
    const r = onResult("need=input\nneed=bluez-old\nunavailable\n", { hidOp: "start", iphoneControl: true });
    assert.equal(r.root.hidState, "unavailable");
    assert.equal(r.root.hidInfo.need, "input", "the first missing requirement is shown");
    assert.equal(r.root.iphoneControl, false, "a failed start turns the switch back off");
    assert.match(r.notes[0].at(-1), /usermod -aG input/);
}
{
    const r = onResult("Traceback: org.bluez.Error.Failed\nstopped\n", { hidOp: "start", iphoneControl: true });
    assert.equal(r.root.iphoneControl, false);
    assert.match(r.notes[0].at(-1), /org\.bluez\.Error\.Failed/);
}
{
    const r = onResult("link=waiting\ncapture=0\npairing=1\npasskey=123456\nrunning\n",
                       { hidOp: "start", iphoneControl: true, iphoneMirroringName: "Leon's PC" });
    assert.equal(r.root.iphoneControl, true);
    assert.deepEqual(r.root.hidInfo, { link: "waiting", capture: "0", pairing: "1", passkey: "123456" });
    assert.match(r.notes[0].at(-1), /Bluetooth › Leon's PC/);
    assert.match(r.notes[0].at(-1), /Ctrl\+Alt\+Esc/);
    const quiet = onResult("running\n", { hidOp: "start", iphoneControl: true, hidAnnounce: false });
    assert.equal(quiet.notes.length, 0, "auto-start at login stays silent");
    const status = onResult("stopped\n", { hidOp: "status", iphoneControl: false });
    assert.equal(status.notes.length, 0);
    const lost = onResult("stopped\n", { hidOp: "capture", iphoneControl: true });
    assert.match(lost.notes[0].at(-1), /not running/, "a capture with a dead bridge says so");
}
{
    // every preflight code of the bridge has its own hint
    const text = fn(bar, "hidNeedText", { I18n: { tr: (s) => s } });
    const codes = ["python", "python-dbus", "python-gobject", "python-evdev", "input", "bluez-old", "bluetoothd",
                   "adapter", "le", "peripheral", "powered"];
    for (const c of codes) assert.notEqual(text(c), "Not available on this computer", c);
    assert.equal(text("???"), "Not available on this computer");
    const bridge = read("../MacShell/assets/mac-iphone-hid");
    for (const c of codes.slice(1)) assert.ok(bridge.includes(`"${c}"`), `bridge emits ${c}`);
}

// Spotlight: a toggle that does not shadow iPhone Mirroring, and "Take Control" while the bridge runs.
const actionBody = spotlightBody(bar, "actionItems");
function spot(q, state) {
    const calls = [];
    const openSettings = (id) => calls.push(`settings:${id}`);
    const root = { iphoneMirroring: false, mirrorState: "", hidState: "", iphoneControl: false, ...state, openSettings,
                   toggleIphoneMirroring: () => calls.push("mirror"), toggleIphoneControl: () => calls.push("toggle"),
                   hidSignal: (c) => calls.push(`signal:${c}`) };
    const items = new Function("q", "root", "openSettings", "sh", "I18n", "prefixOnly", actionBody)(
        q, root, openSettings, () => {}, { tr: (s) => s }, false);
    return { items, item: items.find((i) => i.title === "iPhone Control (Bluetooth)"), calls };
}
for (const q of ["iphone control", "control iphone", "bluetooth keyboard", "assistivetouch"]) {
    assert.ok(spot(q, {}).item, `Spotlight "${q}" must find iPhone Control`);
}
assert.equal(spot("iphone", {}).items[0].title, "iPhone Mirroring", "\"iphone\" still opens Mirroring first");
{
    const off = spot("iphone control", { hidState: "stopped" });
    assert.match(off.item.sub, /^Off/);
    off.item.run();
    assert.deepEqual(off.calls, ["toggle"]);
    const na = spot("iphone control", { hidState: "unavailable" });
    assert.match(na.item.sub, /Not available/);
    na.item.run();
    assert.deepEqual(na.calls, ["settings:sharing"]);
    assert.equal(spot("control iphone", { iphoneControl: true, hidState: "stopped" }).items
        .find((i) => i.title === "Take Control of iPhone"), undefined, "no Take Control while the bridge is down");
    const run = spot("control iphone", { iphoneControl: true, hidState: "running" });
    const take = run.items.find((i) => i.title === "Take Control of iPhone");
    assert.ok(take);
    take.run();
    assert.deepEqual(run.calls, ["signal:capture"]);
}

// IPC + the Super+Ctrl+I bind.
assert.match(bar, /target: "iphone"\s*\n\s*function control\(\): void \{ root\.hidSignal\("capture"\); \}\s*\n\s*function release\(\): void \{ root\.hidSignal\("release"\); \}/);
assert.match(lua, /hl\.bind\("SUPER \+ CTRL \+ I",\s*hl\.dsp\.exec_cmd\(qs \.\. "iphone control"\)\)/);

// Settings › Sharing: switch off by default via the bar, disabled when unavailable, badge, buttons, guide, live refresh.
const pane = block(settings, "id: paneSharing");
assert.match(pane, /root\.bar\.hidRefresh\(\)/);
assert.match(pane, /header: true; text: I18n\.tr\("PC \\u2192 iPhone Control \(Bluetooth HID\)"\)/);
assert.match(pane, /onToggled: v => \{ if \(root\.bar\) root\.bar\.iphoneControl = v; \}/);
assert.match(pane, /enabled: hidRow\.on \|\| hidRow\.st !== "unavailable"/);
assert.match(pane, /root\.bar\.hidNeedText\(info\.need\)/);
assert.match(pane, /text: hidRow\.badge\[0\]/);
assert.match(pane, /root\.bar\.hidSignal\("capture"\)/);
assert.match(pane, /root\.bar\.hidSignal\("pair"\)/);
assert.match(pane, /AssistiveTouch/);
assert.match(pane, /Ctrl\+Alt\+Esc always gives them back/);
assert.match(pane, /running: hidRow\.on && prefsWindow\.visible/);
assert.doesNotMatch(pane, /control from the PC is not supported/);
{
    // the badge follows the bridge state
    const badgeSrc = pane.match(/readonly property var badge: ([\s\S]*?)\n\s*t: pal; title:/)[1];
    const badge = (on, st, info) => new Function("on", "st", "info", "connected", "pal", "I18n", `return ${badgeSrc};`)(
        on, st, info, st === "running" && info.link === "connected", { text2: "gray" }, { tr: (s) => s })[0];
    assert.equal(badge(false, "stopped", {}), "Off");
    assert.equal(badge(false, "unavailable", { need: "input" }), "Not Available");
    assert.equal(badge(true, "stopped", {}), "Starting…");
    assert.equal(badge(true, "running", { link: "waiting", pairing: "1" }), "Waiting for iPhone");
    assert.equal(badge(true, "running", { link: "waiting", passkey: "123456" }), "Pairing");
    assert.equal(badge(true, "running", { link: "connected", capture: "0" }), "Connected");
    assert.equal(badge(true, "running", { link: "connected", capture: "1" }), "Controlling");
}

console.log("ok - iPhone Control wiring");
