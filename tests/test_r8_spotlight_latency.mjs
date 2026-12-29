// R8 P2: Spotlight typing / search-settle guards. The provider query must be debounced (no python roundtrip per
// keystroke), the result panel must not animate its height, and result rows must not replay a stagger entrance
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

// item 1781 (settle goal 30 ms): the panel takes its final height in the frame the hits arrive in, nothing animates towards it
const res = panel.slice(panel.indexOf("id: resPanel"), panel.indexOf("id: resFlick"));
assert.match(res, /\n\s*height: resPanel\.listTop \+ /, "the results height must follow the hits directly");
assert.doesNotMatch(res, /Spring \{|Behavior on height/, "the results height must not be animated");

assert.doesNotMatch(panel, /spotRoot\.vis/, "spotRoot has no vis property; the entrance condition must use spot.vis");
assert.match(panel, /property real vis: 0/, "spot.vis property missing");
assert.match(panel, /if \(!barCtx\.reduceMotion && spot\.vis < 0\.99 && resPanel\.opacity < 0\.5\) \{ rr\.opacity = 0; rr\.enterY = 4; rowEnter\.start\(\); \}/,
    "row entrance animation must run while the Spotlight panel is still opening, not on every search result update");
assert.match(res, /Behavior on opacity \{ enabled: resPanel\.items\.length === 0; NumberAnimation \{ duration: barCtx\.reduceMotion \? 0 : 90 \} \}/,
    "arriving hits must not fade in; only leaving fades, in <= 90 ms");

assert.match(macbar, /property var _iconSrcCache: new Map\(\)/, "Spotlight app icon lookup must be cached");
assert.match(macbar, /var hit = _iconSrcCache\.get\(name\);/);
assert.match(macbar, /if \(p === ""\) return fb;/, "fallback icon must not be cached (newly installed icons appear without restart)");

console.log("ok - r8 spotlight latency guards");
