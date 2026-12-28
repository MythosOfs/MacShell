import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

function extractFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.notEqual(start, -1, `missing function ${name}`);
    const argsEnd = src.indexOf(")", start);
    const args = src.slice(start + `function ${name}(`.length, argsEnd).split(",").map(s => s.trim()).filter(Boolean);
    const bodyStart = src.indexOf("{", argsEnd) + 1;
    let depth = 1, i = bodyStart;
    for (; i < src.length && depth > 0; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}") depth--;
    }
    return { args, body: src.slice(bodyStart, i - 1) };
}

{
    const src = read("MacShell/SettingsNav.js").replace(/^\s*\.pragma\s+library\s*$/m, "");
    const { escapeAction } = new Function(`${src}\nreturn { escapeAction };`)();
    assert.equal(escapeAction({ searchQuery: "   " }), "closeWindow", "whitespace-only search is not a search");
    assert.equal(escapeAction({ searchQuery: "dock" }), "clearSearch");
    assert.equal(escapeAction({ searchQuery: "\t\n" }), "closeWindow");
    assert.equal(escapeAction({ updateDialogOpen: true, searchQuery: "   " }), "closeUpdateDialog");
}

{
    const pk = read("MacShell/PolkitAuth.qml");
    const table = /readonly property var allowedActions:\s*\(\{[\s\S]*?\}\)/.exec(pk);
    assert.ok(table, "PolkitAuth missing allowedActions table");
    const allowedActions = new Function("I18n", `return ${table[0].replace("readonly property var allowedActions:", "")};`)({ tr: (s) => s });
    const fn = extractFunction(pk, "promptAction");
    let prompted = [], refused = [], reloaded = 0;
    const promptAction = new Function(
        "allowedActions", "I18n", "close", "refuse", "prompt", "Quickshell",
        `return function promptAction(${fn.args.join(",")}) { ${fn.body} };`
    )(allowedActions, { tr: s => s }, () => false,
        (msg, action) => refused.push(action),
        (...a) => prompted.push(a),
        { reload: () => { reloaded++; } });

    for (const bad of ["constructor", "toString", "__proto__", "hasOwnProperty", "valueOf"]) {
        promptAction(bad, "payload");
        assert.deepEqual(prompted, [], `prototype key ${bad} must not open a prompt`);
        assert.equal(refused.at(-1), bad);
    }
    assert.equal(reloaded, 0);
    promptAction("restart-greetd", "");
    assert.equal(prompted.length, 1);
    assert.equal(prompted[0][2], "restart-greetd");
    promptAction("restart-shell", "");
    assert.equal(reloaded, 1);
}

{
    const qml = read("MacShell/ScreenshotSearch.qml");
    const fn = extractFunction(qml, "handleClientLine");
    const root = {
        enabled: true, pending: true, hits: [{ name: "old" }], failed: false, failedFor: "",
        activeReqId: 7, request: "shot old", pushActive: false, watchWanted: false,
        pushRetryCount: 0,
        pushRetry: { stop() {} }, watchRetry: { stop() {} }, debounce: { restart() {} },
        indexFailed: false,
        lookup: { forRequest: "shot old" },
        runIndex() {}, sendQuery() {}, sendWatch() {}
    };
    const handle = new Function("root", `return function handleClientLine(${fn.args.join(",")}) { ${fn.body} };`)(root);
    for (const bad of ["null", "42", '"text"', "true"]) {
        root.pending = true; root.hits = [{ name: "old" }]; root.failed = false; root.failedFor = "";
        handle(bad);
        assert.equal(root.pending, false, `non-object JSON ${bad} must clear pending`);
        assert.deepEqual(root.hits, [], `non-object JSON ${bad} must clear old hits`);
        assert.equal(root.failed, true, `non-object JSON ${bad} must set failed`);
        assert.equal(root.failedFor, "shot old");
    }
}

{
    const qml = read("MacShell/AboutApp.qml");
    const fn = extractFunction(qml, "formatUptime");
    const formatUptime = new Function(`return function formatUptime(${fn.args.join(",")}) { ${fn.body} };`)();
    for (const bad of [Infinity, -Infinity, NaN, -30, undefined]) {
        assert.equal(formatUptime(bad), "0m", `bad uptime ${String(bad)}`);
    }
    assert.equal(formatUptime(0), "0m");
    assert.equal(formatUptime(90061), "1d 1h 1m");
    assert.equal(formatUptime(3599), "59m");
}

{
    const qml = read("MacShell/BarLiveActivities.qml");
    const fn = extractFunction(qml, "swing");
    const makeSwing = (beat, beatMs) => new Function("beat", "beatMs",
        `return function swing(${fn.args.join(",")}) { ${fn.body} };`)(beat, beatMs);
    let swing = makeSwing(0, 175);
    for (const bad of [0, -100, NaN, Infinity]) {
        const v = swing(bad, 0.25);
        assert.ok(Number.isFinite(v) && v >= 0 && v <= 1, `swing(${bad}) gave ${v}`);
    }
    for (const phase of [-1.25, -0.25, 0, 0.25, 1.25]) {
        const v = makeSwing(3, 175)(800, phase);
        assert.ok(Number.isFinite(v) && v >= 0 && v <= 1, `swing phase ${phase} gave ${v}`);
    }
    swing = makeSwing(0, 175);
    assert.equal(swing(1000, 0), 0);
    assert.equal(swing(0, -0.25), 0);
    assert.equal(swing(800, -0.25), 0.5);
}

console.log("test_wave6_qml_hardening.mjs: ok");
