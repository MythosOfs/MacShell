// R8 P2: Spotlight typing / search-settle guards. The provider query must be debounced (no python roundtrip per
// keystroke), the result panel spring must settle quickly, and result rows must not replay a stagger entrance
// animation on every search (only while the panel is still opening).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const content = read("MacShell/SpotlightContent.qml");
const panel = read("MacShell/SpotlightPanel.qml");
const macbar = read("MacShell/MacBar.qml");

const deb = content.match(/Timer \{\s*id: debounce\s*interval:\s*(\d+)/);
assert.ok(deb, "SpotlightContent provider debounce timer missing");
assert.ok(Number(deb[1]) <= 30, `provider debounce ${deb[1]}ms is too slow for fresh provider hits`);

const spring = panel.match(/id: resHS[\s\S]*?response:\s*([\d.]+);\s*epsilon:\s*([\d.]+)/);
assert.ok(spring, "Spotlight results spring missing");
assert.ok(Number(spring[1]) <= 0.18, `results spring response ${spring[1]}s is too slow`);
assert.ok(Number(spring[2]) >= 0.35, `results spring epsilon ${spring[2]} settles too late`);

assert.doesNotMatch(panel, /spotRoot\.vis/, "spotRoot has no vis property; the entrance condition must use spot.vis");
assert.match(panel, /property real vis: 0/, "spot.vis property missing");
assert.match(panel, /if \(!barCtx\.reduceMotion && spot\.vis < 0\.99 && resPanel\.opacity < 0\.5\) \{ rr\.opacity = 0; rr\.enterY = 4; rowEnter\.start\(\); \}/,
    "row entrance animation must run while the Spotlight panel is still opening, not on every search result update");
assert.match(panel, /Behavior on opacity \{ NumberAnimation \{ duration: barCtx\.reduceMotion \? 0 : 90 \} \}/,
    "results panel fade must settle in <= 90 ms");

assert.match(macbar, /property var _iconSrcCache: new Map\(\)/, "Spotlight app icon lookup must be cached");
assert.match(macbar, /var hit = _iconSrcCache\.get\(name\);/);
assert.match(macbar, /if \(p === ""\) return fb;/, "fallback icon must not be cached (newly installed icons appear without restart)");

console.log("ok - r8 spotlight latency guards");
