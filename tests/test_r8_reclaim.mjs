// R8 P2: window captures behind the glass are dropped once the glass is idle again. A ScreencopyView keeps its last
// buffer textures alive after the source is released, so the capture item must be unloaded after a short linger.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync(new URL("../MacShell/Backdrop.qml", import.meta.url), "utf8");
assert.match(src, /property bool capLinger: false/);
assert.match(src, /onCaptureActiveChanged: \{ if \(captureActive\) \{ capLinger = true; capLingerT\.stop\(\); \} else if \(capLinger\) capLingerT\.restart\(\); \}/);
const timer = src.match(/Timer \{ id: capLingerT; interval: (\d+); onTriggered: \{ gw\.capLinger = false; Qt\.callLater\(function \(\) \{ if \(gw\.Window\.window\) gw\.Window\.window\.update\(\); \}\); \} \}/);
assert.ok(timer, "capture linger timer missing");
assert.ok(Number(timer[1]) >= 500 && Number(timer[1]) <= 2000, `linger ${timer[1]}ms must cover SafeCapture's grace without holding captures long`);
assert.match(src, /Loader \{\s*id: capL\s*[\s\S]*?active: gw\.captureActive \|\| gw\.capLinger\s*[\s\S]*?sourceComponent: capComp/);
assert.match(src, /property var cap: capL\.item/);
assert.match(src, /property string addr: gw\.addr/);

console.log("ok - r8 reclaim drops idle glass captures");
