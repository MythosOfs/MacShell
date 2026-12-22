// MacBar's lazy backends are first asked for inside bindings (barCustomLogoUrl, audioOutputs, ccPlan, ...). Activating a
// Loader emits itemChanged synchronously (with or without a source yet), so a binding that read `item` before activating the
// Loader sees its own dependency change mid-evaluation and Qt reports a binding loop. The shipped lazyBackend() runs here
// against a Loader mock that records exactly that: a dependency read followed by its change within one evaluation.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const src = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");
const dockSrc = readFileSync(new URL("../MacShell/MacDock.qml", import.meta.url), "utf8");

function fnSource(name, text = src, file = "MacBar.qml") {
    const start = text.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} not found in ${file}`);
    let i = text.indexOf("{", start), depth = 0;
    for (; i < text.length; i++) {
        if (text[i] === "{") depth++;
        else if (text[i] === "}" && --depth === 0) break;
    }
    return text.slice(start, i + 1);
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

function lazyHost(text, file, fnNames) {
    const initial = /property var lazyStarted:\s*([^\n]+)/.exec(text)?.[1]?.trim();
    const ctx = vm.createContext({});
    const fns = ["lazyBackend", ...fnNames].map((n) => fnSource(n, text, file));
    vm.runInContext(`var root = this; var lazyStarted = ${initial ?? "undefined"}; ${fns.join("\n")};
        root.lazyBackend = lazyBackend; ${fnNames.map((n) => `root.${n} = ${n};`).join(" ")}`, ctx);
    return ctx;
}

function bar() {
    return lazyHost(src, "MacBar.qml", []);
}

function dock() {
    return lazyHost(dockSrc, "MacDock.qml", ["dockBackend", "ensureDisplaysBackend"]);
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


for (const [fnName, loaderId] of [["dockBackend", "dockBackendL"], ["ensureDisplaysBackend", "displaysLoader"]]) {
    test(`MacDock ${fnName}: first use from a binding before setSource activates before reading item`, () => {
        const ctx = dock();
        const ld = loader(false);
        ctx[loaderId] = ld;
        assert.equal(inBinding(ld, () => ctx[fnName]()), null);
        assert.equal(ld.loops, 0);
        assert.equal(ld._active, true, "the Loader is activated so setSource() loads it right away");
    });

    test(`MacDock ${fnName}: first use from a binding after setSource loads in place`, () => {
        const ctx = dock();
        const ld = loader(true);
        ctx[loaderId] = ld;
        assert.deepEqual(inBinding(ld, () => ctx[fnName]()), { backend: true });
        assert.equal(ld.loops, 0);
    });

    test(`MacDock ${fnName}: later calls keep the item dependency`, () => {
        const ctx = dock();
        const ld = loader(true);
        ctx[loaderId] = ld;
        ctx[fnName]();
        assert.deepEqual(inBinding(ld, () => ctx[fnName]()), { backend: true });
        assert.ok(ld.reads > 0, "bindings still depend on item, so they re-run when it appears");
        assert.equal(ld.loops, 0);
    });
}

function stripComments(text) {
    let out = "";
    for (let i = 0; i < text.length; i++) {
        const c = text[i], n = text[i + 1];
        if (c === "/" && n === "/") {
            while (i < text.length && text[i] !== "\n") { out += " "; i++; }
            if (i < text.length) out += "\n";
        } else if (c === "/" && n === "*") {
            out += "  ";
            i += 2;
            while (i < text.length && !(text[i] === "*" && text[i + 1] === "/")) {
                out += text[i] === "\n" ? "\n" : " ";
                i++;
            }
            if (i < text.length) { out += "  "; i++; }
        } else if (c === '"' || c === "'" || c === "`") {
            const q = c;
            out += c;
            for (i++; i < text.length; i++) {
                out += text[i];
                if (text[i] === "\\") { out += text[++i] ?? ""; continue; }
                if (text[i] === q) break;
            }
        } else {
            out += c;
        }
    }
    return out;
}

function matchBrace(text, open) {
    let depth = 0;
    for (let i = open; i < text.length; i++) {
        const c = text[i];
        if (c === '"' || c === "'" || c === "`") {
            const q = c;
            for (i++; i < text.length; i++) {
                if (text[i] === "\\") { i++; continue; }
                if (text[i] === q) break;
            }
            continue;
        }
        if (c === "{") depth++;
        else if (c === "}" && --depth === 0) return i;
    }
    throw new Error("unbalanced brace");
}

function blocks(text, re) {
    const out = [];
    for (const m of text.matchAll(re)) {
        const open = text.indexOf("{", m.index);
        out.push({ start: m.index, open, end: matchBrace(text, open) });
    }
    return out;
}

test("every lazy Backend Loader is activated through lazyBackend before item/active is read", () => {
    const dir = new URL("../MacShell/", import.meta.url);
    const files = readdirSync(dir).filter((f) => f.endsWith(".qml")).sort();
    let checked = 0;
    for (const file of files) {
        const text = stripComments(readFileSync(new URL(file, dir), "utf8"));
        const loaders = blocks(text, /\bLoader\s*\{/g).filter((b) => {
            const body = text.slice(b.start, b.end + 1);
            return /\bactive\s*:\s*false\b/.test(body) && /setSource\s*\([^)]*"[^"]*Backend\.qml"/.test(body);
        });
        if (!loaders.length) continue;
        const lazy = fnSource("lazyBackend", text, file);
        assert.match(text, /property var lazyStarted\s*:/, `${file}: lazyStarted backing store missing`);
        const activatedAt = lazy.indexOf("ld.active = true");
        assert.ok(activatedAt >= 0, `${file}: lazyBackend must set ld.active = true`);
        assert.doesNotMatch(
            lazy.slice(0, activatedAt),
            /ld\s*\.\s*(?:item|active)\b/,
            `${file}: lazyBackend reads item/active before activating the Loader`,
        );
        assert.match(lazy.slice(activatedAt), /return\s+ld\.item\b/, `${file}: lazyBackend must return item after activation`);
        const fns = blocks(text, /\bfunction\s+\w+\s*\(/g).map((b) => ({ ...b, body: text.slice(b.start, b.end + 1) }));
        for (const loader of loaders) {
            const id = /\bid\s*:\s*(\w+)/.exec(text.slice(loader.start, loader.end + 1))?.[1];
            assert.ok(id, `${file}: lazy backend Loader without id`);
            checked++;
            let throughLazy = 0;
            for (const m of text.matchAll(new RegExp(`\\b${id}\\b`, "g"))) {
                if (m.index >= loader.start && m.index <= loader.end) continue;
                const fn = fns.filter((b) => m.index > b.open && m.index < b.end)
                    .sort((a, b) => (a.end - a.start) - (b.end - b.start))[0];
                const after = text.slice(m.index, m.index + id.length + 12);
                if (fn) {
                    const callRe = new RegExp(`\\blazyBackend\\s*\\(\\s*${id}\\s*\\)`);
                    assert.match(fn.body, callRe, `${file}:${text.slice(0, m.index).split("\n").length}: ${id} activation path must call lazyBackend(${id})`);
                    assert.doesNotMatch(fn.body, new RegExp(`\\b${id}\\s*\\.\\s*(?:item|active)\\b`), `${file}: ${id} is read directly in a function instead of via lazyBackend`);
                    throughLazy++;
                } else {
                    const isLazyCall = /^\s*\)/.test(after) && new RegExp(`lazyBackend\\s*\\(\\s*$`).test(text.slice(0, m.index));
                    const isPassiveItem = new RegExp(`^${id}\\s*\\.\\s*item\\b`).test(after);
                    assert.ok(
                        isLazyCall || isPassiveItem,
                        `${file}:${text.slice(0, m.index).split("\n").length}: ${id} may only be passed to lazyBackend() or read passively as .item`,
                    );
                    assert.doesNotMatch(after, new RegExp(`^${id}\\s*\\.\\s*active\\b`), `${file}: ${id}.active read outside lazyBackend`);
                }
            }
            assert.ok(throughLazy > 0, `${file}: ${id} has no lazyBackend(${id}) accessor`);
        }
    }
    assert.ok(checked >= 10, `expected to check the lazy Backend Loaders across MacShell, saw ${checked}`);
});
