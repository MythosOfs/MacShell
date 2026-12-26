// Wave 5 edge-case hardening regressions for untouched QML/JS modules.
//   node tests/test_wave5_edge_hardening.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

function block(src, needle) {
    const at = src.indexOf(needle);
    assert.notEqual(at, -1, `missing: ${needle}`);
    const open = src.indexOf("{", at + needle.length - 1);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    throw new Error(`unbalanced block: ${needle}`);
}

function fnArgs(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing function ${name}`);
    return src.slice(at + `function ${name}(`.length, src.indexOf(")", at))
        .split(",").map((s) => s.trim()).filter(Boolean);
}

function bindFn(ctx, src, name) {
    const args = fnArgs(src, name).join(",");
    const body = block(src, `function ${name}(`);
    ctx[name] = new Function("ctx", `return function (${args}) { with (ctx) ${body} };`)(ctx);
}

test("BackdropPool.sync: a client without a workspace is skipped", () => {
    const src = read("MacShell/BackdropPool.qml");
    const items = [];
    const wm = {
        get count() { return items.length; },
        get(i) { return items[i]; },
        append(o) { items.push({ ...o, gone: false }); },
        setProperty(i, k, v) { items[i][k] = v; },
        set(i, o) { items[i] = { ...o }; },
        remove(i) { items.splice(i, 1); },
    };
    const ctx = {
        name: "DP-1",
        screenW: 1920,
        screenH: 1080,
        syncCount: 0,
        stale: false,
        wm,
        sweep: { restart() {} },
        readDepth: () => 0,
        glassClients: [
            { mapped: true, hidden: false, monitor: 1, workspace: null, address: "0x1", at: [10, 10], size: [100, 100], focusHistoryID: 0 },
            { mapped: true, hidden: false, monitor: 1, address: "0x2", at: [20, 20], size: [120, 100], focusHistoryID: 1, workspace: { id: 1 } },
        ],
        monData: [{ id: 1, name: "DP-1", x: 0, y: 0, activeWorkspace: { id: 1 } }],
    };
    ctx.barRef = ctx;
    bindFn(ctx, src, "sync");
    assert.doesNotThrow(() => ctx.sync(), "BackdropPool.sync must tolerate a null workspace");
    assert.equal(ctx.wm.count, 1, "only the client with a workspace is listed");
    assert.equal(ctx.wm.get(0).addr, "0x2");
});

test("SteamVpnExceptions.apply: malformed games are rejected", () => {
    const src = read("MacShell/SteamVpnExceptions.qml");
    const ctx = {
        queue: [],
        proc: { command: ["python3", "helper", "list"] },
        loaded: false,
        error: "",
        detail: "",
        switchFailed: false,
        games: [],
        info: {},
        usable: true,
    };
    bindFn(ctx, src, "apply");
    for (const bad of ['{"games":[null]}', '{"games":[{"appid":"10"}]}', '{"games":["x"]}']) {
        ctx.loaded = false;
        ctx.error = "";
        assert.doesNotThrow(() => ctx.apply(bad), `malformed helper output must not throw: ${bad}`);
        assert.equal(ctx.error, "helper", `malformed helper output rejected: ${bad}`);
    }
    ctx.error = "";
    ctx.switchFailed = false;
    ctx.apply('{"games":[{"appid":"10","name":"Game","enabled":true,"installed":true,"restart":false}],"error":"","detail":""}');
    assert.equal(ctx.error, "");
    assert.equal(ctx.switchFailed, false);
    assert.equal(ctx.games.length, 1);
    assert.equal(ctx.info["10"].name, "Game");
});

test("NotifBody.agoText: missing or non-finite timestamps render as now", () => {
    const src = read("MacShell/NotifBody.qml");
    const needle = "readonly property string agoText:";
    const at = src.indexOf(needle);
    assert.notEqual(at, -1, "agoText binding not found");
    const expr = block(src, needle).slice(1, -1);
    const render = (nb) => new Function("nb", "I18n", `with (nb) { ${expr} }`)(nb, { tr: s => s });
    assert.equal(render({ nowMs: 0, stamp: 0 }), "now");
    assert.equal(render({ nowMs: 300000, stamp: 0 }), "5m ago");
    assert.equal(render({ nowMs: 7200000, stamp: 0 }), "2h ago");
    for (const nb of [
        { nowMs: NaN, stamp: 1000 },
        { nowMs: 1000, stamp: undefined },
        { nowMs: Infinity, stamp: 1000 },
        { nowMs: "bad", stamp: 1000 },
    ]) {
        assert.equal(render(nb), "now", `agoText for ${JSON.stringify(nb)}`);
    }
});

test("Spring.step: non-finite dt, response or damping cannot poison value/velocity", () => {
    const src = read("MacShell/Spring.qml");
    const ctx = {
        target: 1, value: 0, velocity: 0,
        response: 0.30, damping: 1.0, epsilon: 0.001,
        fa: { stop() {}, start() {} },
    };
    bindFn(ctx, src, "step");
    for (const [label, mutate, dt] of [
        ["dt=NaN", () => {}, NaN],
        ["response=NaN", () => { ctx.response = NaN; }, 0.016],
        ["response=Infinity", () => { ctx.response = Infinity; }, 0.016],
        ["damping=Infinity", () => { ctx.damping = Infinity; }, 0.016],
        ["damping=NaN", () => { ctx.damping = NaN; }, 0.016],
    ]) {
        ctx.target = 1; ctx.value = 0; ctx.velocity = 0;
        ctx.response = 0.30; ctx.damping = 1.0;
        mutate();
        ctx.step(dt);
        assert.ok(Number.isFinite(ctx.value), `${label}: value stays finite, got ${ctx.value}`);
        assert.ok(Number.isFinite(ctx.velocity), `${label}: velocity stays finite, got ${ctx.velocity}`);
        assert.ok(ctx.value >= 0 && ctx.value <= 1, `${label}: value stays in range, got ${ctx.value}`);
    }
});

test("SettingsPaneMenuBar tray apps: Object.prototype ids are listed and deduplicated", () => {
    const src = read("MacShell/SettingsPaneMenuBar.qml");
    const ctx = {
        prefsWindow: { omValues: (m) => (m ? m.values : []) },
        SystemTray: {
            items: {
                values: [
                    { id: "constructor", title: "Ctor" },
                    { id: "__proto__", title: "Proto" },
                    { id: "toString", title: "String" },
                    { id: "kitty", title: "Kitty" },
                    { id: "kitty", title: "Kitty Duplicate" },
                ],
            },
        },
        root: { bar: { trayBlocked: ["constructor", "foo"] } },
    };
    const apps = new Function("ctx", `with (ctx) ${block(src, "readonly property var apps:")}`)(ctx);
    assert.deepEqual(apps.map((a) => a.id), ["constructor", "__proto__", "toString", "kitty", "foo"]);
    assert.equal(apps[0].label, "Ctor");
    assert.equal(apps[4].label, "foo");
});
