// Super+Shift+V / IPC `spotlight clipboard` opens the clipboard panel directly: Esc closes the overlay
// instead of dropping into the plain Spotlight search, just like the directly opened emoji panel.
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

for (const prepare of [() => {}, ui => { ui.spQuery = "alpha"; }]) {
    const { ui, key } = spotlight();
    key("clip");
    assert.equal(ui.spMode, "clip");
    assert.equal(ui.spDirect, true);
    prepare(ui);
    ui.spEscape();
    assert.equal(ui.pop, "", "one Esc closes the directly opened clipboard");
    assert.equal(ui.spMode, "clip", "never falls back to the plain search on the way out");
    key("home");
    assert.deepEqual([ui.pop, ui.spMode, ui.spDirect], ["spot", "home", false]);
    ui.spEscape();
    ui.spResetClosed();
    key("clip");
    ui.spEscape();
    assert.equal(ui.pop, "");
}

{
    const { ui, key } = spotlight();
    key("home");
    ui.spSetMode("clip");
    assert.equal(ui.spDirect, false, "clipboard reached from inside Spotlight goes back to search first");
    ui.spEscape();
    assert.deepEqual([ui.pop, ui.spMode], ["spot", "home"]);
    ui.spEscape();
    assert.equal(ui.pop, "");
}
console.log("ok - spotlight direct clipboard Esc");

