// MacBar's lazy backends are first asked for inside bindings (barCustomLogoUrl, audioOutputs, ccPlan, ...). Activating a
// Loader emits itemChanged synchronously (with or without a source yet), so a binding that read `item` before activating the
// Loader sees its own dependency change mid-evaluation and Qt reports a binding loop. The shipped lazyBackend() runs here
// against a Loader mock that records exactly that: a dependency read followed by its change within one evaluation.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const src = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");

function fnSource(name) {
    const start = src.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} not found in MacBar.qml`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}

function loader(hasSource) {
    const ld = { reads: 0, loops: 0, evaluating: false, _item: null, _active: false };
    Object.defineProperty(ld, "item", { get() { if (ld.evaluating) ld.reads++; return ld._item; } });
    Object.defineProperty(ld, "active", {
        get() { if (ld.evaluating) ld.reads++; return ld._active; },
        set(v) {
            ld._active = v;
            if (v && hasSource) ld._item = { backend: true };
            if (ld.evaluating && ld.reads > 0) ld.loops++;      // itemChanged / activeChanged reach a binding that already read them
        },
    });
    return ld;
}

function bar() {
    const initial = /property var lazyStarted:\s*([^\n]+)/.exec(src)?.[1]?.trim();
    const ctx = vm.createContext({});
    vm.runInContext(`var root = this; var lazyStarted = ${initial ?? "undefined"}; ${fnSource("lazyBackend")}; root.lazyBackend = lazyBackend;`, ctx);
    return ctx;
}

function inBinding(ld, fn) {
    ld.evaluating = true;
    ld.reads = 0;
    try { return fn(); } finally { ld.evaluating = false; }
}

test("first use from a binding before the Loader has its source: no binding loop", () => {
    const ctx = bar();
    const ld = loader(false);
    assert.equal(inBinding(ld, () => ctx.lazyBackend(ld)), null);
    assert.equal(ld.loops, 0);
    assert.equal(ld._active, true, "the Loader is activated so setSource() loads it right away");
});

test("first use from a binding after setSource: the backend loads in place, no binding loop", () => {
    const ctx = bar();
    const ld = loader(true);
    assert.deepEqual(inBinding(ld, () => ctx.lazyBackend(ld)), { backend: true });
    assert.equal(ld.loops, 0);
});

test("later calls return the loaded backend and keep the item dependency", () => {
    const ctx = bar();
    const ld = loader(true);
    ctx.lazyBackend(ld);
    assert.deepEqual(inBinding(ld, () => ctx.lazyBackend(ld)), { backend: true });
    assert.ok(ld.reads > 0, "bindings still depend on item, so they re-run when it appears");
    assert.equal(ld.loops, 0);
});

test("settings load keeps the screenshot rename start without asking a backend", () => {
    const ctx = vm.createContext({ Date: { now: () => 1234 } });
    vm.runInContext(`var asked = 0; var root = { settingsReady: false, screenshotSearchEnabled: true, screenshotAutoRename: true,
        screenshotRenameSince: 0, lazyBackend() { asked++; return null; } };
        for (const n of ["spotlight", "hub", "screenshot"]) root[n + "Backend"] = () => root.lazyBackend();
        ${fnSource("updateScreenshotRenameSince")}`, ctx);
    vm.runInContext("updateScreenshotRenameSince()", ctx);
    assert.equal(ctx.root.screenshotRenameSince, 0, "nothing is stamped before the settings are read");
    vm.runInContext("root.settingsReady = true; updateScreenshotRenameSince(); updateScreenshotRenameSince()", ctx);
    assert.equal(ctx.root.screenshotRenameSince, 1234);
    vm.runInContext("root.screenshotAutoRename = false; updateScreenshotRenameSince()", ctx);
    assert.equal(ctx.root.screenshotRenameSince, 0);
    assert.equal(ctx.asked, 0, "the startup path must not compile a backend for this");
});

test("Spotlight's backend is prewarmed once the shell modules are staged", () => {
    const m = /Connections \{ target: root\.hub; function onModuleStageChanged\(\) \{ (.*) \} \}/.exec(src);
    assert.ok(m, "no moduleStage prewarm for a backend");
    const ctx = vm.createContext({});
    vm.runInContext(`var started = []; var root = { hub: { moduleStage: 0 } };
        for (const n of ["spotlight", "globalMenu", "hub"]) root[n + "Backend"] = () => started.push(n);
        function stage(s) { root.hub.moduleStage = s; ${m[1]} }`, ctx);
    for (const s of [1, 2, 3]) vm.runInContext(`stage(${s})`, ctx);
    assert.deepEqual([...ctx.started], [], "nothing is compiled while the startup modules still load");
    vm.runInContext("stage(4)", ctx);
    assert.deepEqual([...ctx.started], ["spotlight"]);
});
