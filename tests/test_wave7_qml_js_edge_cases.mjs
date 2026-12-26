import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

function qmlFunction(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing function ${name}`);
    const argsEnd = src.indexOf(")", at);
    const params = src.slice(at + `function ${name}(`.length, argsEnd).trim();
    const open = src.indexOf("{", argsEnd);
    let depth = 0, i = open;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    assert.ok(i < src.length, `unbalanced function ${name}`);
    return { params, body: src.slice(open + 1, i) };
}

function qmlFunctionWith(src, name, ctx) {
    const { params, body } = qmlFunction(src, name);
    return new Function("ctx", `return function (${params}) { with (ctx) { ${body} } };`)(ctx);
}

const tests = [];
function test(name, fn) { tests.push([name, fn]); }

// 3. LiveWallRegistry: non-finite priority values must not win decoder elections
test("LiveWallRegistry: non-finite priority values fall back to 0 during election", () => {
    const src = read("MacShell/LiveWallRegistry.js").replace(/^\s*\.pragma\s+library\s*/m, "");
    const R = new Function(`${src}\nreturn { register, unregister, activeDecoderCount };`)();
    const item = (priority, preferred) => ({ active: true, unloaded: false, paused: false, priority, preferred: !!preferred, ownsDecoder: false });

    const a = item(NaN, false), b = item(0, true);
    R.register(a, "bar\u0000nan.mp4");
    R.register(b, "bar\u0000nan.mp4");
    assert.equal(b.ownsDecoder, true, "finite preferred item must beat NaN-priority item");
    assert.equal(a.ownsDecoder, false);
    assert.equal(R.activeDecoderCount("bar", "nan.mp4"), 1);

    const c = item(Infinity, false), d = item(1, false);
    R.register(c, "dock\u0000inf.mp4");
    R.register(d, "dock\u0000inf.mp4");
    assert.equal(d.ownsDecoder, true, "finite item must beat Infinity-priority item");
    assert.equal(c.ownsDecoder, false);

    const e = item(-1, false), f = item(0, false);
    R.register(e, "widgets\u0000neg.mp4");
    R.register(f, "widgets\u0000neg.mp4");
    assert.equal(f.ownsDecoder, true, "negative finite priority ranks below default 0");
});

// 2. DockDisplaysBackend.connectedNames: malformed monitor entries must not crash display sync
test("DockDisplaysBackend.connectedNames: null entries and non-array monitor lists are ignored", () => {
    const src = read("MacShell/DockDisplaysBackend.qml");
    const ctx = {
        monList: [null, { name: "FALLBACK" }, { name: "DP-1" }, {}, { name: "HDMI-A-1" }],
    };
    const connectedNames = qmlFunctionWith(src, "connectedNames", ctx);
    assert.equal(connectedNames(), "DP-1 HDMI-A-1");
    ctx.monList = { length: 1, 0: { name: "DP-1" } };
    assert.equal(connectedNames(), "");
    ctx.monList = [];
    assert.equal(connectedNames(), "");
});

// 3. WallpaperPickerWindow.jumpTo: zero scroll range must not divide 0/0 into NaN
test("WallpaperPickerWindow.jumpTo: zero scroll range and non-finite input stay finite", () => {
    const src = read("MacShell/WallpaperPickerWindow.qml");
    const ctx = {
        wpTrack: { maxY: 0 },
        wpGrid: { originY: 0, contentHeight: 100, height: 100, contentY: -1 },
    };
    const jumpTo = qmlFunctionWith(src, "jumpTo", ctx);
    jumpTo(0);
    assert.ok(Number.isFinite(ctx.wpGrid.contentY), "contentY must stay finite when there is no scroll range");
    assert.equal(ctx.wpGrid.contentY, 0);
    jumpTo(NaN);
    assert.equal(ctx.wpGrid.contentY, 0);
    ctx.wpTrack.maxY = 100;
    ctx.wpGrid = { originY: 0, contentHeight: 300, height: 100, contentY: 0 };
    jumpTo(50);
    assert.equal(ctx.wpGrid.contentY, 100);
    jumpTo(200);
    assert.equal(ctx.wpGrid.contentY, 200);
    jumpTo(-10);
    assert.equal(ctx.wpGrid.contentY, 0);
});

// 4. EcosystemApps.closeTimeMachine: closing invalidates and stops in-flight listing processes
test("EcosystemApps.closeTimeMachine: closing stops listing processes and invalidates their tokens", () => {
    const src = read("MacShell/EcosystemApps.qml");
    const ctx = {
        timeMachineOpen: true,
        tmListToken: 4,
        tmDirToken: 7,
        tmListProc: { name: "list" },
        tmDirProc: { name: "dir" },
        stopped: [],
        stopProc(job) { this.stopped.push(job); },
    };
    ctx.closeTimeMachine = qmlFunctionWith(src, "closeTimeMachine", ctx);
    ctx.closeTimeMachine();
    assert.equal(ctx.timeMachineOpen, false);
    assert.equal(ctx.tmListToken, 5, "pending list callback must be invalidated");
    assert.equal(ctx.tmDirToken, 8, "pending dir callback must be invalidated");
    assert.deepEqual(ctx.stopped, [{ name: "list" }, { name: "dir" }]);
    assert.equal(ctx.tmListProc, null);
    assert.equal(ctx.tmDirProc, null);
});

// 5. MacDockBackend.reorderPinned: pinned ids colliding with Object.prototype must not be dropped
test("MacDockBackend.reorderPinned: prototype-key pinned ids survive reorder", () => {
    const src = read("MacShell/MacDockBackend.qml");
    let stored = "";
    const ctx = {
        dockCtx: {
            items: [{ kind: "app", pinned: true, key: "other", entry: { id: "other.desktop" } }],
            pinned: ["other.desktop", "constructor.desktop", "toString.desktop"],
            lazyIds: { store: { setText(t) { stored = t; } } },
            scheduleRebuild() {},
        },
    };
    ctx.reorderPinned = qmlFunctionWith(src, "reorderPinned", ctx);
    ctx.reorderPinned(0, 0);
    assert.deepEqual(ctx.dockCtx.pinned, ["other.desktop", "constructor.desktop", "toString.desktop"]);
    assert.deepEqual(JSON.parse(stored), ["other.desktop", "constructor.desktop", "toString.desktop"]);
});

let failed = 0;
for (const [name, fn] of tests) {
    try {
        fn();
        console.log(`PASS ${name}`);
    } catch (err) {
        failed++;
        console.log(`FAIL ${name}: ${err && err.message ? err.message : err}`);
    }
}
if (failed) process.exitCode = 1;
else console.log(`ok: wave7 qml/js edge cases (${tests.length})`);
