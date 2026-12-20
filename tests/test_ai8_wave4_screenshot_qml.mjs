import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = readFileSync(join(root, "MacShell/ScreenshotSearch.qml"), "utf8");

function qmlFunction(text, name) {
    const start = text.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} missing`);
    let depth = 0;
    for (let i = text.indexOf("{", start); i < text.length; i++) {
        if (text[i] === "{") depth++;
        else if (text[i] === "}" && --depth === 0) return text.slice(start, i + 1);
    }
    assert.fail(`${name} has no end`);
}

function arrowHandler(text, id, handlerName) {
    const idIdx = text.indexOf(`id: ${id}`);
    assert.ok(idIdx >= 0, `id: ${id} missing`);
    const re = new RegExp(`${handlerName}:\\s*\\([^)]*\\)\\s*=>\\s*\\{`);
    const m = re.exec(text.slice(idIdx));
    assert.ok(m, `${handlerName} arrow handler missing after id: ${id}`);
    const open = idIdx + m.index + m[0].length - 1;
    let depth = 0;
    for (let i = open; i < text.length; i++) {
        if (text[i] === "{") depth++;
        else if (text[i] === "}" && --depth === 0) return text.slice(open + 1, i);
    }
    assert.fail(`${handlerName} has no end`);
}

test("lookup.onExited resets pushActive, restores watchWanted and bounded push retry", () => {
    const body = arrowHandler(src, "lookup", "onExited");
    assert.match(body, /root\.pushActive\s*=\s*false/);
    assert.match(body, /root\.watchWanted\s*=\s*true/);
    assert.match(body, /pushRetry\.restart\(\)/);
    assert.match(src, /id:\s*pushRetry[\s\S]{0,220}interval:\s*5000/);
    assert.match(src, /id:\s*pushRetry[\s\S]{0,260}armPushWatch\(\)/);

    const makeRoot = (overrides = {}) => ({
        enabled: true, paused: false, request: "", pending: false,
        clientReady: true, pendingRequest: "q", pushActive: true,
        watchWanted: false, pushRetryCount: 0, forRequest: "",
        pendingRequestBefore: "",
        refreshCalls: 0,
        refresh() { this.refreshCalls++; },
        ...overrides,
    });
    const run = new Function("root", "pushRetry", "forRequest", "code", "status", body);

    let retries = 0;
    let stops = 0;
    const pushRetry = { restart() { retries++; }, stop() { stops++; } };
    const r1 = makeRoot();
    run(r1, pushRetry, "", 1, 0);
    assert.equal(r1.pushActive, false);
    assert.equal(r1.watchWanted, true);
    assert.equal(r1.pushRetryCount, 1);
    assert.equal(retries, 1);
    assert.equal(r1.clientReady, false);
    assert.equal(r1.pendingRequest, "");

    run(r1, pushRetry, "", 1, 0);
    run(r1, pushRetry, "", 1, 0);
    assert.equal(r1.pushRetryCount, 3);
    assert.equal(retries, 3);
    run(r1, pushRetry, "", 1, 0);
    assert.equal(r1.pushRetryCount, 3, "push retry attempts must stay bounded");
    assert.equal(retries, 3, "bounded retries must stop restarting");

    const paused = makeRoot({ paused: true });
    run(paused, pushRetry, "", 1, 0);
    assert.equal(paused.pushActive, false);
    assert.equal(paused.watchWanted, false);
    assert.equal(paused.pushRetryCount, 0);

    const disabled = makeRoot({ enabled: false, watchWanted: false });
    run(disabled, pushRetry, "", 1, 0);
    assert.equal(disabled.pushActive, false);
    assert.equal(disabled.watchWanted, false);
    assert.equal(disabled.pushRetryCount, 0);
});

test("indexed pending batch refreshes results without clearing hits", () => {
    const body = qmlFunction(src, "handleClientLine");
    const calls = { restart: 0 };
    const rootObj = {
        enabled: true, paused: false, request: "flow", activeReqId: 2,
        indexFailed: true, pending: false, hits: [{ path: "/old.png" }],
        failed: false, failedFor: "", clientReady: true, pendingRequest: "",
        pendingWatch: false, watchWanted: false, pushActive: true,
        handleClientLine: null,
    };
    const debounce = { restart() { calls.restart++; }, stop() {} };
    const lookup = { forRequest: "flow" };
    const fn = new Function("root", "debounce", "lookup", `return (${body});`)(rootObj, debounce, lookup);

    fn(JSON.stringify({ type: "indexed", ok: true, result: { pending: true } }));
    assert.equal(rootObj.indexFailed, false);
    assert.equal(calls.restart, 1, "pending batch must refresh results");
    assert.deepEqual(rootObj.hits, [{ path: "/old.png" }]);
    assert.equal(rootObj.pending, false);

    fn(JSON.stringify({ type: "indexed", ok: true, result: { pending: false } }));
    assert.equal(calls.restart, 2);

    fn(JSON.stringify({ type: "indexed", ok: false, error: "boom" }));
    assert.equal(rootObj.indexFailed, true);
    assert.equal(calls.restart, 3);
});
