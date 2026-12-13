// Property test for MacShell/GGlass.qml framePos().
//
// Item 447 counterexample #1/#2: `gx === null` during teardown threw
//   TypeError: Cannot read property 'frame' of null
// and the ancestor walk silently summed coordinates up to the scene root when `gx.frame` was not actually an
// ancestor of the slab. This runs the REAL framePos() body against generated ancestor chains (>= 500 sequences)
// and checks it is total and only walks while the frame really is an ancestor.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const qml = readFileSync(new URL("../MacShell/GGlass.qml", import.meta.url), "utf8");

function extractFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `${name} missing`);
    const open = src.indexOf("{", start);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(start, i + 1);
    }
    assert.fail("unbalanced braces");
}

const framePosSrc = extractFunction(qml, "framePos");
// eslint-disable-next-line no-new-func
const makeFramePos = new Function("gg", "Qt", `${framePosSrc}; return framePos;`);

const Qt = { point: (x, y) => ({ x, y }) };

// Deterministic PRNG so a failure is reproducible.
function mulberry32(a) {
    return function () {
        a |= 0; a = (a + 0x6D2B79F5) | 0;
        let t = Math.imul(a ^ (a >>> 15), 1 | a);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

// The real framePos() walks while `it !== frame`, summing x/y; a non-ancestor frame never stops the walk.
function sumTo(leaf, frame) {
    let x = 0, y = 0, it = leaf;
    while (it && it !== frame) { x += it.x; y += it.y; it = it.parent; }
    return it === frame ? { x, y } : { x: 0, y: 0 };
}

function buildCase(rnd, index) {
    const depth = Math.floor(rnd() * 9);
    const nodes = [];
    let parent = null;
    for (let i = 0; i < depth; i++) {
        const n = { x: Math.round((rnd() - 0.5) * 400), y: Math.round((rnd() - 0.5) * 400), parent };
        nodes.push(n);
        parent = n;
    }
    const leaf = { x: Math.round((rnd() - 0.5) * 50), y: Math.round((rnd() - 0.5) * 50), parent };

    const mode = Math.floor(rnd() * 5);
    let gx = null;
    let expected = { x: 0, y: 0 };
    if (mode === 0) {
        gx = null;                                   // teardown: gx gone
    } else if (mode === 1) {
        gx = { frame: null };                        // ctx present, frame already gone
    } else if (mode === 2) {
        // frame is a real ancestor: expected = sum of x/y from leaf up to (excluding) the frame node
        const frame = nodes.length ? nodes[Math.floor(rnd() * nodes.length)] : leaf;
        gx = { frame };
        expected = sumTo(leaf, frame);
    } else if (mode === 3) {
        // frame is in a DIFFERENT tree: not an ancestor -> must not sum to the root
        const foreign = { x: 12345, y: 54321, parent: null };
        gx = { frame: foreign };
        expected = { x: 0, y: 0 };
    } else {
        // frame is the slab itself: the slab sits at the origin of its own frame
        gx = { frame: leaf };
        expected = { x: 0, y: 0 };
    }

    const gg = Object.assign(leaf, { g: gx ? gx : { frame: null } });
    return { index, gg, expected };
}

let cases = 0;
const rnd = mulberry32(4471);
for (let i = 0; i < 700; i++) {
    const c = buildCase(rnd, i);
    const framePos = makeFramePos(c.gg, Qt);
    let got;
    assert.doesNotThrow(() => { got = framePos(); }, `case ${i}: framePos threw on null/foreign context`);
    assert.equal(got.x, c.expected.x, `case ${i}: x mismatch (${JSON.stringify(got)} vs ${JSON.stringify(c.expected)})`);
    assert.equal(got.y, c.expected.y, `case ${i}: y mismatch (${JSON.stringify(got)} vs ${JSON.stringify(c.expected)})`);
    cases++;
}
assert.ok(cases >= 500, "must exercise at least 500 generated sequences");
console.log(`ok - GGlass.framePos: ${cases} generated sequences (null gx, null frame, ancestor, foreign, self)`);
