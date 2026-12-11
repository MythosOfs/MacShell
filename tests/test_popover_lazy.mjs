// Lazy popover trees (Item 299, Batch G): the Spotlight UI (R4-1) and the bar popovers (R3-K1) are built on their first open
// per screen through a Loader with an inline sourceComponent and stay loaded afterwards; nothing outside the Loader reaches
// into a tree by id.
//   node tests/test_popover_lazy.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const bar = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");

// the complete `Loader { ... }` that declares `id: <id>`
function loaderBlock(id) {
    const at = bar.search(new RegExp(`\\bid: ${id}\\b`));
    assert.notEqual(at, -1, `missing Loader ${id}`);
    const open = bar.lastIndexOf("Loader {", at);
    assert.notEqual(open, -1, `${id} is not inside a Loader`);
    let depth = 0;
    for (let i = open; i < bar.length; i++) {
        if (bar[i] === "{") depth++;
        else if (bar[i] === "}" && --depth === 0) return { open, end: i + 1, text: bar.slice(open, i + 1) };
    }
    assert.fail(`unbalanced Loader ${id}`);
}

// ids declared inside a lazy tree must not be dereferenced from outside it (they do not exist before the first open)
function assertSealed(loader, ids) {
    const outside = bar.slice(0, loader.open) + bar.slice(loader.end);
    for (const id of ids) {
        assert.match(loader.text, new RegExp(`\\bid: ${id}\\b`), `${id} is not declared inside the lazy tree`);
        const refs = outside.match(new RegExp(`(?<![\\w."])${id}\\.`, "g")) || [];
        assert.equal(refs.length, 0, `${id} is referenced outside its Loader`);
    }
}

// ── R4-1: Spotlight ──
const spot = loaderBlock("spotUi");
assert.match(spot.text, /active: ui\.pop === "spot" \|\| spotWin\.spotEver/, "Spotlight is not loaded on open / kept afterwards");
assert.match(spot.text, /sourceComponent: Item \{\s*\n\s*id: spotRoot/, "Spotlight tree is not an inline sourceComponent");
assert.doesNotMatch(spot.text, /createObject|setSource|source:\s*["Q]/, "Spotlight must use an inline sourceComponent");
assert.match(bar, /onOpenishChanged: \{[^}]*else spotEver = true;/, "spotEver is not latched on the first open");
// first open: ui.onPopChanged ran before the tree existed, so the tree kicks the search focus itself
assert.match(spot.text, /Component\.onCompleted: if \(ui\.pop === "spot"\) spFocusTimer\.restart\(\)/, "first open loses search focus");
assertSealed(spot, ["spotRoot", "spot", "spInput", "appsInput", "clipInput", "emojiInput", "spFocusTimer", "clipGhost"]);
for (const fn of ["clearSearchInputs", "focusSearch", "searchTextEmpty"]) {
    assert.match(spot.text, new RegExp(`function ${fn}\\(`), `spotRoot.${fn} missing`);
    assert.match(bar.slice(0, spot.open), new RegExp(`spotUi\\.item\\.${fn}\\(`), `${fn} is not called through spotUi.item`);
}

// ── R3-K1: Hub, Volume, Notification Centre, Wi-Fi, Bluetooth, Control Center ──
const POPS = { hubPop: "hub", volPop: "vol", batPop: "bat", notifPop: "notif", wifiPop: "wifi", btPop: "bt", cc: "cc" };
const onPop = bar.match(/var lazyPop = \{([^}]*)\}\[pop\];\s*\n\s*if \(lazyPop\) lazyPop\.active = true;/);
assert.ok(onPop, "ui.onPopChanged does not switch the popover Loaders on");
for (const [pid, name] of Object.entries(POPS)) {
    const l = loaderBlock(`${pid}L`);
    assert.match(onPop[1], new RegExp(`\\b${name}: ${pid}L\\b`), `${pid}L is not activated for "${name}"`);
    assert.ok(new RegExp(`^Loader \\{\\n\\s*id: ${pid}L\\n\\s*z: 10\\n[\\s\\S]*?active: false\\n\\s*sourceComponent: Item \\{\\n\\s*id: ${pid}\\n`).test(l.text),
              `${pid} is not an inline sourceComponent of an initially inactive Loader`);
    assert.doesNotMatch(l.text, /createObject|setSource/);
    assert.doesNotMatch(bar, new RegExp(`${pid}L\\.active = false`), `${pid}L is unloaded again`);
    // flags that start the opening spring / latch the anchor change only once the tree is complete, so the first open animates
    for (const flag of ["opening", "latchOn"]) {
        const m = l.text.match(new RegExp(`readonly property bool ${flag}: (.*)`));
        if (m) assert.equal(m[1], `ui.pop === "${name}" && ${pid}L.status === Loader.Ready`, `${pid}.${flag} is not gated on Ready`);
    }
    assert.match(l.text, /readonly property bool opening:/);
    assertSealed(l, [pid]);
}
// cards built together with the notification centre appear settled (as the eagerly built ones were by the first open)
assert.match(loaderBlock("notifPopL").text, /property bool snapIn: notifPopL\.status !== Loader\.Ready/);
assert.match(loaderBlock("notifPopL").text, /property real chromeM: notifPop\.opening \? 1 : 0/);

console.log("popover lazy: ok");
