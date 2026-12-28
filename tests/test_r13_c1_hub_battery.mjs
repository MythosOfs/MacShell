// Hub: an earbud without a reading shows "–" and an empty ring, never 100 %.   node --test tests/test_r13_c1_hub_battery.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const src = readFileSync(new URL("../MacShell/MacHub.qml", import.meta.url), "utf8");
function braced(at) {
    let i = src.indexOf("{", at) + 1;
    for (let depth = 1; depth > 0; i++) depth += src[i] === "{" ? 1 : src[i] === "}" ? -1 : 0;
    return src.slice(src.indexOf("{", at) + 1, i - 1);
}
const pick = (from, re) => { const m = re.exec(src.slice(src.indexOf(from))); assert.ok(m, `${re} missing after ${from}`); return m[1]; };

function pod(battery, connected) {
    const arcs = [];
    const c = vm.createContext({ I18n: { tr: (s) => s }, Math, Number, width: 50, height: 50, rPhase: 0, modelData: { side: -1, shortTag: "L", fullTag: "Left" },
        rCol: {}, rCol2: {}, ccPalCtx: { dark: true }, Qt: { rgba: (...v) => v }, requestPaint() {},
        barCtx: { earbudsState: { battery, connected } },
        getContext: () => ({ reset() {}, beginPath() {}, stroke() {}, createLinearGradient: () => ({ addColorStop() {} }),
            arc(x, y, r, from, to) { arcs.push({ share: (to - from) / (Math.PI * 2), style: this.strokeStyle }); } }) });
    c.podNode = c;
    c.val = vm.runInContext(`(() => {${braced(src.indexOf("readonly property var val: { var b = barCtx.earbudsState.battery"))}})()`, c);
    c.hasVal = vm.runInContext(pick("id: podNode", /readonly property bool hasVal: (.+)/), c);
    c.pct = c.rPct = vm.runInContext(pick("id: podNode", /readonly property real pct: (.+)/), c);
    for (const [, name, expr] of src.slice(src.indexOf("id: podRingCanvas"), src.indexOf("id: podBadgeLbl")).matchAll(/property bool (\w+): (.+)/g))
        c[name] = vm.runInContext(expr, c);
    vm.runInContext(braced(src.indexOf("onPaint:", src.indexOf("id: podRingCanvas"))), c);
    const text = vm.runInContext(pick("id: podBadgeLbl", /\n\s+text: ([\s\S]+?)\n\s+color:/), c);
    return { text, track: arcs[0], rest: arcs.slice(1) };
}

test("MS5-3: connected without a reading", () => {
    for (const battery of [{ left: null }, {}, null]) {
        const p = pod(battery, true);
        assert.equal(p.text, "L \u00b7 \u2013");
        assert.deepEqual(p.rest, [], "only the grey track");
    }
});
test("MS5-3: a reading, zero included, is drawn as before", () => {
    const p = pod({ left: 80 }, true);
    assert.equal(p.text, "L \u00b7 80%");
    assert.ok(Math.abs(p.rest[0].share - 0.8) < 1e-9);
    assert.equal(p.rest[0].style, "#30D158");
    assert.equal(pod({ left: 0 }, true).text, "L \u00b7 0%");
});
test("MS5-3: not connected keeps the shimmer and the name", () => {
    const p = pod({ left: null }, false);
    assert.equal(p.text, "Left");
    assert.equal(p.rest.length, 1);
});
