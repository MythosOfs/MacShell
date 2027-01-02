// Item 2348 (R13 P3): negative volume/brightness clamp in the fast path, and the Spotlight row width binding has no cycle.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const fastSrc = read("MacShell/ShellAiFastPath.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const { parse } = new Function(`${fastSrc}\nreturn { parse };`)();
const panel = read("MacShell/SpotlightPanel.qml");

// 1) FastPath negative percentages clamp; relative commands stay relative.
assert.deepEqual(parse("lautstärke -5"), { tool: "set_volume", args: { percent: 0 } });
assert.deepEqual(parse("lautstärke -50"), { tool: "set_volume", args: { percent: 0 } });
assert.deepEqual(parse("lautstärke -10 %"), { tool: "set_volume", args: { percent: 0 } });
assert.deepEqual(parse("helligkeit -5"), { tool: "set_brightness", args: { percent: 1 } });
assert.deepEqual(parse("Helllicht -5"), null);
assert.deepEqual(parse("helligkeit -10 prozent"), { tool: "set_brightness", args: { percent: 1 } });
assert.equal(parse("lautstärke -1000"), null);
assert.equal(parse("helligkeit -1000"), null);
assert.deepEqual(parse("lautstärke -"), { tool: "adjust_volume", args: { delta: -10 } });
assert.deepEqual(parse("leiser"), { tool: "adjust_volume", args: { delta: -10 } });
assert.deepEqual(parse("helligkeit dunkler"), { tool: "adjust_brightness", args: { delta: -10 } });

// 2) SpotlightPanel rowMain/rowSub widths: natural widths come from TextMetrics, not from each other's Text.
const mainIdx = panel.indexOf("id: rowMain");
const subIdx = panel.indexOf("id: rowSub");
assert.ok(mainIdx > 0 && subIdx > mainIdx, "rowMain/rowSub missing");
const block = panel.slice(mainIdx, panel.indexOf("MouseArea", subIdx));
const mainWidth = block.match(/id: rowMain[\s\S]*?\n\s*width:([\s\S]*?)\n\s*elide:/)[1].replace(/\/\/.*$/, "").trim();
const subWidth = block.match(/id: rowSub[\s\S]*?\n\s*width:([\s\S]*?)\n\s*elide:/)[1].replace(/\/\/.*$/, "").trim();
assert.ok(!/implicitWidth/.test(mainWidth + subWidth), "Text implicitWidth re-introduces the binding loop");
assert.match(block, /TextMetrics \{ id: rowMainNatural; font: rowMain\.font; text: rowMain\.text \}/);
assert.match(block, /TextMetrics \{ id: rowSubNatural; font: rowSub\.font; text: rowSub\.text \}/);
assert.ok(!/rowMain\.width/.test(block.match(/TextMetrics \{ id: rowMainNatural[^\n]*/)[0]));
assert.match(panel, /Math\.min\(rowSubNatural\.advanceWidth, Math\.max\(parent\.width \* 0\.28, parent\.width - 50 - 16 - 12 - rowMainNatural\.advanceWidth\)\)/);

// Evaluate the extracted width expressions for representative rows.
const evalWidth = (expr, scope) => new Function("scope", `with (scope) { return (${expr}); }`)(scope);
const W = 600;
function widths(twoLine, titleNatural, subNatural) {
    const scope = { rr: { twoLine }, parent: { width: W }, rowMainNatural: { advanceWidth: titleNatural }, rowSubNatural: { advanceWidth: subNatural }, rowSub: {} };
    const sub = evalWidth(subWidth, scope);
    scope.rowSub.width = sub;
    const main = evalWidth(mainWidth, scope);
    return { main, sub };
}
const hint = widths(false, 180, 50);
assert.deepEqual(hint, { main: W - 50 - 16 - 50 - 12, sub: 50 });
const longTitle = widths(false, 500, 300);
assert.ok(Math.abs(longTitle.sub - W * 0.28) < 1e-9);
assert.ok(Math.abs(longTitle.main - (W - 50 - 16 - W * 0.28 - 12)) < 1e-9);
const twoLine = widths(true, 500, 300);
assert.deepEqual(twoLine, { main: W - 66, sub: W - 66 });
assert.ok(hint.main > 0 && hint.sub > 0 && longTitle.main > 0 && longTitle.sub > 0);

console.log("item2348 r13 p3 fixes ok");
