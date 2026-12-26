// Edge-case regressions for pure JS helpers, checked from outside (input -> output).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

function lib(file) {
    const ctx = vm.createContext({});
    vm.runInContext(readFileSync(new URL("../MacShell/" + file, import.meta.url), "utf8").replace(/^\s*\.pragma\s+library\s*$/m, ""), ctx);
    return ctx;
}
const plain = (v) => JSON.parse(JSON.stringify(v));

test("writing diff compares Cyrillic, Greek and decomposed accents word by word", () => {
    const WT = lib("WritingTools.js");
    for (const [a, b] of [["привет", "привёл"], ["καλημέρα", "καλησπέρα"], ["cafe\u0301", "cafe\u0300"]]) {
        assert.deepEqual(plain(WT.diff(a, b)), [{ kind: "del", text: a }, { kind: "add", text: b }]);
    }
});

test("writing diff never splits an emoji surrogate pair", () => {
    const WT = lib("WritingTools.js");
    assert.deepEqual(plain(WT.diff("ok 😀", "ok 😁")),
        [{ kind: "same", text: "ok " }, { kind: "del", text: "😀" }, { kind: "add", text: "😁" }]);
});

test("app names and replies that collide with Object.prototype keys are ordinary strings", () => {
    const DW = lib("DesktopWidgets.js"), NA = lib("NotifAi.js"), FM = lib("FocusModes.js");
    for (const name of ["constructor", "__proto__", "toString"]) {
        const grouped = DW.groupNotifications([{ nid: 1, app: name }, { nid: 2, app: name }], {});
        assert.equal(grouped.extraCounts[1].total, 2, name);
        assert.equal(NA.groups([{ nid: 1, app: name }])[0].items.length, 1, name);
        assert.deepEqual(plain(NA.chips([name])), [name]);
        assert.deepEqual(plain(FM.parseAllowAppsText(name)), [name]);
    }
});

test("a saved TV-mode snapshot with null or empty numbers is rejected, exit restores defaults", () => {
    const TV = lib("TvMode.js");
    const good = { barHeight: 40, uiScaleAuto: false, uiScaleManual: 1.2, dockIconSize: 64 };
    for (const key of ["barHeight", "uiScaleManual", "dockIconSize"]) {
        for (const bad of [null, ""]) {
            const restored = TV.exit({ ...good, [key]: bad });
            assert.deepEqual([restored.barHeight, restored.uiScaleManual, restored.dockIconSize], [28, 1, 52], key);
        }
    }
    assert.equal(TV.exit(good).barHeight, 40);
});

test("a shortened smart reply does not end in half an emoji", () => {
    const NA = lib("NotifAi.js");
    const [chip] = NA.chips(["x".repeat(87) + "😀".repeat(5)]);
    assert.equal(chip, "x".repeat(87) + "…");
});
