// Behaviour test: Desktop.qml layerBlocksPoint runs on real-shaped `hyprctl layers -j` output.
// Empty desktop (only the level-0 awww-daemon wallpaper + macwidgets) must open the menu; top/bottom/overlay layers must block.
//   node tests/test_qa_w1_layer_hit.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync(new URL("../MacShell/Desktop.qml", import.meta.url), "utf8");
const start = src.indexOf("function layerBlocksPoint(");
let depth = 0, i = src.indexOf("{", start);
const bodyStart = i;
for (; ; i++) { if (src[i] === "{") depth++; else if (src[i] === "}" && --depth === 0) break; }
const fn = new Function(`return ${src.slice(start, i + 1)}`)();

const layer = (namespace, x, y, w, h) => ({ address: "0x1", x, y, w, h, namespace, pid: 1 });
const layers = {
    "DP-1": { levels: {
        "0": [layer("awww-daemon", 0, 0, 1920, 1080)],
        "1": [layer("macwidgets", 0, 0, 1920, 1080), layer("macdock-left", 0, 400, 80, 300)],
        "2": [layer("macbar", 0, 0, 1920, 30)],
        "3": [layer("notif-popup", 1500, 50, 400, 120)],
    } },
};
const hit = (x, y) => fn(layers, "DP-1", x, y, x, y);

assert.equal(hit(900, 500), false, "empty desktop (wallpaper + macwidgets only) must open the menu");
assert.equal(hit(900, 10), true, "top-level bar blocks");
assert.equal(hit(1600, 80), true, "overlay notification blocks");
assert.equal(hit(30, 500), true, "bottom-level non-wallpaper layer blocks");
for (const ns of ["hyprpaper", "swww-daemon", "macwall"]) {
    const l = { "DP-1": { levels: { "1": [layer(ns, 0, 0, 1920, 1080)] } } };
    assert.equal(fn(l, "DP-1", 900, 500, 900, 500), false, ns + " wallpaper never blocks");
}
assert.equal(fn({}, "DP-1", 1, 1, 1, 1), false, "no layer data");
// a normal window is covered by the clients loop in handleEmptyHit (not part of the layer test)
assert.match(src, /c\.at \|\| c\.position/);
console.log("ok");
