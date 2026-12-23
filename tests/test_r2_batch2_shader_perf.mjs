// Regression tests for Item 417 (MacShell R2-Batch 2 — Shader 24-Tap LUT & VRAM/Perf).
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");

// Extract a brace-balanced block starting at the first `{` at or after `start`. A plain
// indexOf("}") would stop at the first closing brace and silently hide the rest of a loop body.
function extractBraced(src, start) {
    const open = src.indexOf("{", start);
    assert.ok(open >= 0, "missing opening brace");
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    assert.fail("unbalanced braces");
}

// 1. Shader 24-tap LUT equivalence + no per-tap transcendentals in blurredDisp
for (const rel of [
    "shared/liquidglass.frag",
    "MacShell/dockglass.frag",
]) {
    const src = read(rel);
    assert.match(src, /const\s+vec3\s+TAP_LUT\[TAPS\]/, `${rel}: must define TAP_LUT`);
    const fnStart = src.indexOf("blurredDisp(");
    assert.ok(fnStart >= 0, `${rel}: blurredDisp missing`);
    const loopStart = src.indexOf("for (int i = 0; i < TAPS", fnStart);
    assert.ok(loopStart >= 0, `${rel}: TAPS loop missing`);
    const loopBody = extractBraced(src, loopStart);
    assert.ok(loopBody.length > 0, `${rel}: TAPS loop body must be non-empty`);
    assert.doesNotMatch(loopBody, /\b(sin|cos|sqrt|exp)\s*\(/, `${rel}: loop must not call transcendentals`);
    assert.match(src.slice(fnStart, loopStart), /abs\(disperse\)\s*<\s*1e-4/, `${rel}: mono branch must short-circuit zero dispersion`);

    // Verify LUT numeric accuracy against the original Vogel-disk formula
    const lutStart = src.indexOf("const vec3 TAP_LUT[TAPS]");
    const lutBlock = src.slice(lutStart, src.indexOf(");", lutStart));
    const matches = [...lutBlock.matchAll(/vec3\(([+-]?\d+\.\d+),\s*([+-]?\d+\.\d+),\s*([+-]?\d+\.\d+)\)/g)];
    assert.equal(matches.length, 24, `${rel}: TAP_LUT must have 24 entries`);
    const GOLDEN = 2.39996323;
    const rawW = [];
    for (let i = 0; i < 24; i++) {
        const fi = i + 0.5;
        const r = Math.sqrt(fi / 24);
        rawW.push(Math.exp(-2.2 * r * r));
    }
    const wsum = rawW.reduce((a, b) => a + b, 0);
    let sumLutW = 0;
    for (let i = 0; i < 24; i++) {
        const fi = i + 0.5;
        const r = Math.sqrt(fi / 24);
        const a = fi * GOLDEN;
        const bx = Math.cos(a) * r;
        const by = Math.sin(a) * r;
        const wn = rawW[i] / wsum;
        const lx = Number(matches[i][1]);
        const ly = Number(matches[i][2]);
        const lw = Number(matches[i][3]);
        assert.ok(Math.abs(lx - bx) < 1e-6, `${rel}: TAP_LUT[${i}].x drift`);
        assert.ok(Math.abs(ly - by) < 1e-6, `${rel}: TAP_LUT[${i}].y drift`);
        assert.ok(Math.abs(lw - wn) < 1e-6, `${rel}: TAP_LUT[${i}].z drift`);
        sumLutW += lw;
    }
    assert.ok(Math.abs(sumLutW - 1.0) < 1e-5, `${rel}: normalized weights must sum to 1`);
}

// 2. LiveWall decoder deduplication wiring
{
    const lw = read("MacShell/LiveWall.qml");
    assert.match(lw, /import "LiveWallRegistry\.js" as LiveWallRegistry/);
    assert.match(lw, /active:\s*lw\.active\s*&&\s*!lw\.unloaded\s*&&\s*lw\.ownsDecoder/);
    assert.match(lw, /property int unloadAfterMs:\s*5000/);

    const bar = read("MacShell/MacBar.qml");
    const backdrop = read("MacShell/Backdrop.qml");
    assert.doesNotMatch(bar, /id:\s*proxyWall/, "MacBar must share barLiveWall instead of duplicating proxyWall");
    assert.match(backdrop, /id:\s*barLiveWall[\s\S]*?keepVisible:\s*true[\s\S]*?paused:\s*!bd\.hostShown\s*\|\|/);
    assert.match(backdrop, /sharedWall:\s*barLiveWall/);

    const wc = read("MacShell/WallCrop.qml");
    assert.match(wc, /visible:\s*wall\s*!==\s*null\s*&&\s*wall\.active\s*&&\s*wall\.ownsDecoder\s*&&\s*!wall\.unloaded/);

    const dock = read("MacShell/DockBackdrop.qml");
    assert.match(dock, /LiveWall\s*\{[\s\S]*?role:\s*"dock"[\s\S]*?paused:\s*ui\.tucked\s*\|\|/);
}

// 3. MacLock FBO chain gating on primary + active state
{
    const ls = read("MacLock/LockScreen.qml");
    assert.match(ls, /readonly property bool glassChainActive:\s*ls\.isPrimary\s*&&\s*ls\.shown/);
    assert.match(ls, /id:\s*sceneTex[\s\S]*?sourceItem:\s*ls\.glassChainActive\s*\?\s*scene\s*:\s*null/);
    assert.match(ls, /id:\s*glassTex[\s\S]*?sourceItem:\s*ls\.glassChainActive\s*\?\s*sceneBlurFx\s*:\s*null[\s\S]*?textureSize:\s*sceneTex\.textureSize/);
    assert.match(ls, /id:\s*timeGlassLoader[\s\S]*?active:\s*ls\.isPrimary\s*&&\s*ls\.bigT\s*>\s*0/);
    assert.match(ls, /id:\s*covOldSrc[\s\S]*?sourceItem:\s*\(ls\.isPrimary\s*&&\s*(?:ls\.shown\s*&&\s*)?ls\.coverProg\s*<\s*1\)\s*\?\s*ls\.coverOld\s*:\s*null[\s\S]*?live:\s*ls\.isPrimary\s*&&\s*(?:ls\.shown\s*&&\s*)?ls\.coverProg\s*<\s*1/);
}

// 4. MacShell/ShellMain.qml ipcBroken re-probing with exponential backoff
{
    const sh = read("MacShell/ShellMain.qml");
    assert.match(sh, /property int ipcFailCount:\s*0/);
    assert.match(sh, /readonly property int ipcRetryMs:\s*Math\.min\(60000,\s*2000\s*\*\s*Math\.pow\(2,/);
    assert.match(sh, /id:\s*ipcProbeT[\s\S]*?interval:\s*sharedHub\.ipcRetryMs[\s\S]*?onTriggered:\s*sharedHub\.ipcBroken\s*=\s*false/);
    assert.match(sh, /onIpcOkChanged:\s*if\s*\(ipcOk\)\s*ipcFailCount\s*=\s*0/);
    // Verify backoff progression math directly
    const retryMs = (fails) => Math.min(60000, 2000 * Math.pow(2, Math.min(Math.max(0, fails - 1), 5)));
    assert.deepEqual([1, 2, 3, 4, 5, 6, 7].map(retryMs), [2000, 4000, 8000, 16000, 32000, 60000, 60000]);
}

// 5. MacShell/Desktop.qml widgetRects() populates secondary monitors properly
{
    const dk = read("MacShell/Desktop.qml");
    const dwSrc = read("MacShell/DesktopWidgets.js").replace(/^\s*\.pragma\s+library\s*$/m, "");
    const start = dk.indexOf("    function widgetRects(");
    assert.ok(start >= 0);
    let i = dk.indexOf("{", start), depth = 0;
    for (; i < dk.length; i++) {
        if (dk[i] === "{") depth++;
        else if (dk[i] === "}" && --depth === 0) break;
    }
    const fnSrc = dk.slice(start, i + 1);
    const dwCtx = vm.createContext({});
    vm.runInContext(dwSrc, dwCtx);
    const widgets = [
        { wx: 10, wy: 20, wsize: "s", wscreen: "" },         // legacy primary
        { wx: 30, wy: 40, wsize: "m", wscreen: "DP-1" },     // explicit primary
        { wx: 50, wy: 60, wsize: "l", wscreen: "HDMI-A-1" }, // secondary monitor
    ];
    const ctx = vm.createContext({
        DesktopWidgets: dwCtx,
        Quickshell: { screens: [{ name: "DP-1" }, { name: "HDMI-A-1" }] },
        hub: {
            widgets: {
                primaryScreenName: "DP-1",
                model: { count: widgets.length, get: (idx) => widgets[idx] },
                dims: (sz) => (sz === "s" ? [170, 170] : sz === "m" ? [360, 170] : [360, 380]),
            },
        },
    });
    vm.runInContext(fnSrc, ctx);
    const primaryRects = ctx.widgetRects("DP-1");
    const secondaryRects = ctx.widgetRects("HDMI-A-1");
    assert.equal(primaryRects.length, 2, "primary monitor must receive legacy + explicit primary widgets");
    assert.equal(secondaryRects.length, 1, "secondary monitor must receive its own widgets");
    assert.deepEqual({ ...secondaryRects[0] }, { x: 50, y: 60, width: 360, height: 380 });
}

console.log("r2-batch2-shader-perf tests passed");
