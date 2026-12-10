// macOS 27 Spotlight (Item 370): scope chips route the query to one result kind; pill / panel / chip wiring stays in place.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const bar = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");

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

// UI wiring (Item 370 P1-1 / P2-1)
for (const [needle, what] of [
    ["spScopeEff", "effective scope state"],
    ["root.scopedItems(spQuery, spScope)", "results follow the scope chip"],
    ["function spChipStep(d)", "Ctrl+Left/Right chip stepping"],
    ["id: spComp", "inline completion chip"],
    ["id: spHitIcon", "top hit icon in the pill"],
    ["y: spRow.height + 20", "detached result panel 20 px under the pill"],
    ["component SpChipRow", "chip row component"],
    ["appsPanel.catChips", "Applications category chips"],
    ["root.appSections.filter(function (s) { return s.name === ui.spAppCat; })", "category chip filters the sections"],
]) assert.ok(bar.includes(needle), `${what} missing (${needle})`);

console.log("spotlight 27 ok");
