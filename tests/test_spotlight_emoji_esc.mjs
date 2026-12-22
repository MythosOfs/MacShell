// Super+. opens the emoji panel directly: Esc closes the overlay instead of dropping into the plain Spotlight.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync(new URL("../MacShell/MacBarScreen.qml", import.meta.url), "utf8");
function block(head) {
    const start = src.indexOf(head);
    assert.ok(start >= 0, `${head} missing`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}

// run the shipped state machine against a minimal ui / bar mock
function spotlight() {
    const barRef = { spotWant: "home", emojiRecent: [], emojiEnsure() {}, clipRefresh() {}, loadRecents() {},
        stopSpotlightSearchClients() {}, spotContent: { asking: false, request() {}, ensureConfig() {} } };
    const ui = { spMode: "home", spQuery: "", spSel: 0, spScope: "all", spAppCat: "", spExpanded: {}, armed: "",
        clipMenu: false, spActionOpen: false, spDirect: false, spReqCalm: false, emCat: 0, _pop: "", spotPanel: () => null };
    const env = { ui, barRef, win: { modelData: { name: "DP-1" } }, Hyprland: { focusedMonitor: null },
        Quickshell: { screens: [1] }, Qt: { Key_Escape: 1 } };
    const run = code => new Function("env", `with (env) with (env.ui) { ${code} }`)(env);
    for (const name of ["spSetMode", "spResetClosed", "spEscape", "spCloseActions"])
        ui[name] = run(`return (${block(`function ${name}(`)});`);
    const onSpotPop = block('if (pop === "spot") {\n                            barRef.spotContent');
    Object.defineProperty(ui, "pop", { get: () => ui._pop, set: v => { ui._pop = v; run(onSpotPop); } });
    ui.openPop = name => { ui.pop = name; };
    const request = run(`return (${block("function onSpotRequestChanged(").replace("function onSpotRequestChanged", "function")});`);
    return { ui, key: want => { barRef.spotWant = want; request(); } };
}

// direct open, Esc: closed at once, the panel stays on emoji while it fades out (no flash of the plain search)
for (const prepare of [() => {}, ui => { ui.spQuery = "heart"; }]) {
    const { ui, key } = spotlight();
    key("emoji");
    assert.equal(ui.spMode, "emoji");
    prepare(ui);
    ui.spEscape();
    assert.equal(ui.pop, "", "one Esc closes");
    assert.equal(ui.spMode, "emoji", "never switches to the plain Spotlight on the way out");
    // next normal open is the plain search, and Super+. afterwards is direct again (with or without the closed reset)
    key("home");
    assert.deepEqual([ui.pop, ui.spMode, ui.spDirect], ["spot", "home", false]);
    ui.spEscape();
    ui.spResetClosed();
    key("emoji");
    ui.spEscape();
    assert.equal(ui.pop, "");
}

// an open action panel is closed first
{
    const { ui, key } = spotlight();
    key("emoji");
    ui.spActionOpen = true;
    ui.spEscape();
    assert.deepEqual([ui.pop, ui.spActionOpen], ["spot", false]);
    ui.spEscape();
    assert.equal(ui.pop, "");
}

// switched to emoji from inside the plain Spotlight (hot word or Super+. while open): Esc goes back first
for (const enter of [({ ui }) => ui.spSetMode("emoji"), ({ key }) => key("emoji")]) {
    const s = spotlight();
    s.key("home");
    enter(s);
    s.ui.spEscape();
    assert.deepEqual([s.ui.pop, s.ui.spMode], ["spot", "home"]);
    s.ui.spEscape();
    assert.equal(s.ui.pop, "");
}

// leaving a direct emoji panel on purpose (Backspace / another shortcut) makes it an ordinary Spotlight session
{
    const { ui, key } = spotlight();
    key("emoji");
    ui.spSetMode("home");
    ui.spSetMode("emoji");
    ui.spEscape();
    assert.deepEqual([ui.pop, ui.spMode], ["spot", "home"]);
}
console.log("ok - spotlight emoji Esc");
