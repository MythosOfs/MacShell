// macOS 27 Spotlight (Item 370): scope chips route the query to one result kind; pill / panel / chip wiring stays in place.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

const bar = ["MacBar", "MacBarScreen", "SpotlightPanel", "SpChipRow"].map((f) => f.startsWith("MacBar") ? qmlSource(`${f}.qml`) : readFileSync(new URL(`../MacShell/${f}.qml`, import.meta.url), "utf8")).join("\n");

// cut a QML JS function out of MacBar.qml by brace matching, so the test runs the shipped code
function qmlFunction(name) {
    const start = bar.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `${name} missing`);
    let i = bar.indexOf("{", start), depth = 0;
    for (; i < bar.length; i++) {
        if (bar[i] === "{") depth++;
        else if (bar[i] === "}" && --depth === 0) break;
    }
    return bar.slice(start, i + 1);
}

const calls = [];
const stub = {
    homeItems: q => { calls.push(["home", q]); return [{ title: "home:" + q }]; },
    appItems: (q, n) => { calls.push(["apps", q, n]); return q === "zz" ? [] : [{ title: "app:" + q }]; },
    settingsItems: (q, n) => { calls.push(["settings", q, n]); return [{ title: "set:" + q }]; },
    actionItems: q => { calls.push(["actions", q]); return []; },
};
const scopedItems = new Function("I18n", "stub",
    `with (stub) { return (${qmlFunction("scopedItems")}); }`)({ tr: s => s }, stub);

assert.deepEqual(scopedItems("scre", "all"), [{ title: "home:scre" }]);
assert.deepEqual(scopedItems("scre", "apps"), [{ title: "app:scre" }]);
assert.deepEqual(calls.at(-1), ["apps", "scre", 12]);
assert.deepEqual(scopedItems("wifi", "settings"), [{ title: "set:wifi" }]);
assert.deepEqual(scopedItems("notes", "files"), [{ title: "home:file notes" }], "Files chip searches files");
assert.deepEqual(scopedItems("file notes", "apps"), [{ title: "home:file notes" }], "typed file prefix wins over a chip");
const empty = scopedItems("zz", "apps");
assert.equal(empty.length, 1);
assert.equal(empty[0].hint, true, "empty scope keeps a hint row so panel and chips stay up");
assert.equal(scopedItems("zz", "actions")[0].title, "No Results");

// Hot words (Item 370, Leon e6187): "<word> " at the start of the home field switches mode, the rest stays as filter
const spHotWord = new Function(`return (${qmlFunction("spHotWord")});`)();
for (const [text, mode, rest] of [
    ["apps ", "apps", ""], ["app ", "apps", ""], ["apps fire", "apps", "fire"], ["APPS Fire", "apps", "Fire"], ["App  x", "apps", "x"],
    ["files ", "files", ""], ["file notes", "files", "notes"], ["FILE ", "files", ""],
    ["actions ", "actions", ""], ["action lock", "actions", "lock"], ["Actions ", "actions", ""],
    ["clip ", "clip", ""], ["clipboard ", "clip", ""], ["Clip pass", "clip", "pass"], ["CLIPBOARD url", "clip", "url"],
    ["emoji ", "emoji", ""], ["emojis ", "emoji", ""], ["Emoji heart", "emoji", "heart"],
]) assert.deepEqual(spHotWord(text), { mode, rest }, `hot word ${JSON.stringify(text)}`);
// no trigger without the space, inside longer words, or mid-query
for (const text of ["", "apps", "app", "apple", "apple ", "application", "application ", "applications ", "appstore ", "filesystem ",
    "filet ", "actionable ", "clipb ", "clips ", "clipper ", "emojii ", "find notes", "my apps ", " apps "])
    assert.equal(spHotWord(text), null, `no hot word in ${JSON.stringify(text)}`);

// hot-word wiring: switch on the home field only, filter moves into the mode's field, Backspace on empty / Esc go back
for (const [needle, what] of [
    ['var hw = uiCtx.spMode === "home" ? barCtx.spHotWord(text) : null;', "hot word only from the home search"],
    ["uiCtx.spSetMode(hw.mode);\n                                                spot.curInput.text = hw.rest;", "rest of the text stays as filter"],
    ['k === Qt.Key_Backspace && spMode !== "home" && spQuery === "") { spSetMode("home");', "Backspace on an empty mode field goes home"],
    ['else if (spMode !== "home") spSetMode("home");', "Esc leaves a mode"],
    ['spMode === "files" ? barRef.homeItems("file " + spQuery)', "Files mode = the file search"],
    ["id: spTag", "mode tag in the pill for Files / Actions"],
    ['I18n.tr(spTag.visible ? "Search" : "Search, or just type a sentence")', "plain placeholder"],
]) assert.ok(bar.includes(needle), `${what} missing (${needle})`);
// the five round quick-mode buttons are gone, the pill spans the centred 640 px box (no hidden right-hand width)
assert.ok(!bar.includes('{ k: "appstore", id: "apps"'), "round quick-mode buttons are back");
assert.ok(!bar.includes("5 * (spot.pillH"), "pill still leaves room for the round buttons");
assert.ok(bar.includes("width: spot.width; height: spot.pillH"), "pill row is not the full centred width");

// UI wiring (Item 370 P1-1 / P2-1)
for (const [needle, what] of [
    ["spScopeEff", "effective scope state"],
    ["barRef.scopedItems(spQuery, spScope)", "results follow the scope chip"],
    ["function spChipStep(d)", "Ctrl+Left/Right chip stepping"],
    ["id: spComp", "inline completion chip"],
    ["id: spHitIcon", "top hit icon in the pill"],
    ["y: spRow.height + 20", "detached result panel 20 px under the pill"],
    ["property var chips: []", "chip row component"],
    ["appsPanel.catChips", "Applications category chips"],
    ["barCtx.appSections.filter(function (s) { return s.name === uiCtx.spAppCat; })", "category chip filters the sections"],
]) assert.ok(bar.includes(needle), `${what} missing (${needle})`);

console.log("spotlight 27 ok");
