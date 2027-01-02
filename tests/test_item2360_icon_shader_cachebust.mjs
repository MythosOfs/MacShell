// Item 2360: Qt caches a compiled ShaderEffect by its URL across a Quickshell config hot reload. When the Dock icon
// shaders changed their uniform layout (vec2 -> float itemSize) during a nightly update, the reloaded Dock kept the
// old cached shader under the same URL and every icon vanished. The icon shader URLs carry a content revision so a
// changed shader always gets a fresh URL; this test keeps that revision in sync with the shader sources.
//   node tests/test_item2360_icon_shader_cachebust.mjs
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const root = new URL("../MacShell/", import.meta.url);
const dock = readFileSync(new URL("MacDock.qml", root), "utf8");
const clip = readFileSync(new URL("iconclip.frag", root), "utf8");
const rim = readFileSync(new URL("iconrim.frag", root), "utf8");

const expected = createHash("sha256").update(clip + rim).digest("hex").slice(0, 12);
const urls = [...dock.matchAll(/Qt\.resolvedUrl\("icon(?:clip|rim)\.frag\.qsb(?:\?v=([0-9a-f]{12}))?"\)/g)];
assert.equal(urls.filter((m) => m[0].includes("iconclip")).length, 2, "both iconclip ShaderEffects must stay wired");
assert.equal(urls.filter((m) => m[0].includes("iconrim")).length, 1, "the iconrim ShaderEffect must stay wired");
for (const m of urls) {
    assert.equal(m[1], expected,
        "icon shader URLs must carry ?v=<sha256(iconclip.frag + iconrim.frag)[:12]>; bump it whenever those shaders change");
}
