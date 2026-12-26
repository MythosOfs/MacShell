import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const STRICT_TIMING = process.env.MACSHELL_STRICT_TIMING === "1";
const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

function blockOf(src, start) {
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(src.indexOf("{", start) + 1, i);
}

function qmlFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} missing`);
    return src.slice(start, src.indexOf("{", start)) + "{" + blockOf(src, start) + "}";
}

function makeScope(src, fnNames, env) {
    const fns = fnNames.map(n => qmlFunction(src, n)).join("\n");
    return new Function("env", `with (env) { ${fns}\n return { ${fnNames.join(", ")} }; }`)(env);
}

function timerTrigger(src, id) {
    const idIdx = src.indexOf(`id: ${id}`);
    assert.ok(idIdx >= 0, `timer ${id} missing`);
    const tIdx = src.indexOf("onTriggered:", idIdx);
    assert.ok(tIdx >= 0, `onTriggered for ${id} missing`);
    return blockOf(src, tIdx);
}

function handlerBlock(src, id, name) {
    const idIdx = src.indexOf(`id: ${id}`);
    assert.ok(idIdx >= 0, `id: ${id} missing`);
    const hIdx = src.indexOf(`${name}:`, idIdx);
    assert.ok(hIdx >= 0, `${name} handler for ${id} missing`);
    return blockOf(src, hIdx);
}

function arrowHandler(src, id, name) {
    const idIdx = src.indexOf(`id: ${id}`);
    assert.ok(idIdx >= 0, `id: ${id} missing`);
    const re = new RegExp(`${name}:\\s*\\([^)]*\\)\\s*=>\\s*\\{`);
    const m = re.exec(src.slice(idIdx));
    assert.ok(m, `${name} handler for ${id} missing`);
    const open = idIdx + m.index + m[0].length - 1;
    return blockOf(src, open);
}

const notif = read("MacShell/NotifAi.qml");
const wt = read("MacShell/WritingTools.qml");
const spot = read("MacShell/SpotlightContent.qml");

{
    const calls = [];
    const env = {
        aiEnabled: true, crashCooldownUntil: Date.now() + 10000, aiClient: { running: false },
        stopping: false, clientReady: false, sendQueue: [], maxSendQueue: 32,
        ensureClient() {}, recordPendingTs() {},
        deliver(id, res) { calls.push([id, res]); },
    };
    const { send } = makeScope(notif, ["send"], env);
    const t0 = Date.now();
    send({ id: 7, op: "triage" });
    if (STRICT_TIMING) assert.ok(Date.now() - t0 < 50, "cooldown must fail without waiting");
    assert.deepEqual(calls, [[7, { ok: false, error: "cooldown" }]]);
    assert.equal(env.sendQueue.length, 0, "cooldown must not enqueue the request");
    env.crashCooldownUntil = 0;
    env.aiClient.running = true;
    env.clientReady = true;
    env.aiClient.write = (line) => calls.push(JSON.parse(line));
    env.stopping = false;
    const sent = [];
    env.aiClient.write = (line) => sent.push(JSON.parse(line));
    send({ id: 8, op: "triage" });
    assert.equal(sent.length, 1, "a running client must still receive writes");
}

{
    const sent = [];
    const env = {
        maxText: 8000, tooLongText: "too long", sourceText: "x".repeat(8000), instruction: "y".repeat(10000), mode: "concise",
        activeId: 0, reqSeq: 0, busy: false, resultText: "", errorText: "", statusText: "",
        clearStream() {}, rewriteTimeout: { restart() {}, stop() {} },
        sendClient(o) { sent.push(o); }, focusInstruction() {}, I18n: { tr: x => x },
    };
    const { startRewrite } = makeScope(wt, ["startRewrite"], env);
    startRewrite();
    assert.equal(sent.length, 1);
    assert.equal(sent[0].op, "rewrite");
    assert.equal(sent[0].text.length, 8000, "a text up to the limit is sent whole");
    assert.equal(sent[0].instruction.length, 400, "rewrite instruction must clamp to 400 chars");
    assert.equal(sent[0].stream, true);
    assert.equal(env.activeId, 1);
    assert.equal(env.busy, true);

    // one character more is refused with a visible reason: a clamped request would delete the rest on Replace
    Object.assign(env, { sourceText: "x".repeat(8001), busy: false });
    startRewrite();
    assert.equal(sent.length, 1, "an over-long text must not be sent shortened");
    assert.equal(env.errorText, "too long");
    assert.equal(env.busy, false);

    assert.match(wt, /id:\s*selectionTimeout[\s\S]*?interval:\s*5000/);
    const root = {
        selectionId: 9, busy: true, errorText: "",
    };
    const trigger = new Function("root", "I18n", timerTrigger(wt, "selectionTimeout"));
    trigger(root, { tr: x => x });
    assert.equal(root.selectionId, 0, "selection timeout must clear the pending selection");
    assert.equal(root.busy, false, "selection timeout must clear busy");
    assert.ok(root.errorText.length > 0, "selection timeout must report a readable error");

    const exitBody = handlerBlock(wt, "client", "onExited");
    const exitRoot = {
        activeId: 4, selectionId: 5, clientReady: true, pendingMsgs: [{ op: "rewrite" }],
        busy: false, errorText: "", streamChunks: [],
        flushStream() {}, clearStream() {},
    };
    let stoppedTimeout = 0, stoppedSelection = 0;
    new Function("root", "rewriteTimeout", "selectionTimeout", "I18n", exitBody)(
        exitRoot, { stop() { stoppedTimeout++; } }, { stop() { stoppedSelection++; } }, { tr: x => x });
    assert.equal(exitRoot.activeId, 0, "client exit must reset activeId");
    assert.equal(exitRoot.selectionId, 0, "client exit must reset selectionId");
    assert.equal(stoppedTimeout, 1);
    assert.equal(stoppedSelection, 1);
    assert.equal(exitRoot.pendingMsgs.length, 0);
}

{
    const env = {
        pendingClientMsgs: [
            { op: "prewarm", id: 0 },
            { op: "ask", id: 1, q: "old" },
            { op: "ask", id: 2, q: "older" },
        ],
    };
    const { queueClientMsg } = makeScope(spot, ["queueClientMsg"], env);
    queueClientMsg({ op: "ask", id: 3, q: "newest" });
    assert.equal(env.pendingClientMsgs.length, 2, "asks must deduplicate newest-wins");
    const asks = env.pendingClientMsgs.filter(m => m && m.op === "ask");
    assert.equal(asks.length, 1);
    assert.equal(asks[0].id, 3);
    assert.equal(asks[0].q, "newest");
    assert.ok(env.pendingClientMsgs.some(m => m && m.op === "prewarm"));
}

{
    const sent = [];
    const env = {
        asking: false, askQ: "", askContext: "", reply: null, feedback: "", reqSeq: 0, activeReqId: 0,
        fastAction() { return null; }, chatBegin() {},
        askTimeout: { stop() {}, restart() {}, interval: 0 },
        clearStream() {},
        sendClient(o) { sent.push(o); },
        I18n: { tr: x => x },
    };
    const { ask } = makeScope(spot, ["ask"], env);
    ask("q".repeat(5000), "screen");
    assert.equal(sent.length, 1);
    assert.equal(sent[0].op, "ask");
    assert.equal(sent[0].supersede, true, "ask must request supersede");
    assert.equal(sent[0].stream, true);
    assert.equal(sent[0].q.length, 2000, "ask must clamp q to 2000 chars");
    assert.deepEqual(sent[0].context, { mode: "screen" });
}

{
    const env = {
        aiClient: { running: false }, clientReady: false, crashCooldownUntil: Date.now() + 5000,
        queued: 0,
        queueClientMsg() { env.queued++; },
        sc: null,
    };
    const { sendClient } = makeScope(spot, ["sendClient"], env);
    env.sc = env;
    sendClient({ op: "prewarm", id: 0 });
    assert.equal(env.queued, 0, "crash cooldown must not restart the client");
    assert.equal(env.aiClient.running, false);

    const exitBody = arrowHandler(spot, "aiClient", "onExited");
    const sc = {
        clientReady: true, pendingClientMsgs: [{ op: "ask", id: 1 }], asking: false,
        crashCooldownUntil: 0, crashBackoffMs: 500,
    };
    new Function("sc", "code", "askTimeout", "I18n", exitBody)(
        sc, 1, { stop() {} }, { tr: x => x });
    assert.ok(sc.crashCooldownUntil > Date.now(), "unexpected aiClient exit must arm cooldown");
}

{
    const hot = ["isAsk", "contextMode", "isPrewarmTrigger", "question"];
    assert.match(spot, /readonly property var reContextMode:/);
    assert.match(spot, /readonly property var reAskOn:/);
    assert.match(spot, /readonly property var rePrewarm:/);
    for (const fn of hot) {
        const body = qmlFunction(spot, fn);
        const noStrings = body.replace(/"(?:\\.|[^"\\])*"/g, "\"\"");
        assert.doesNotMatch(noStrings, /\/[^/\n]+\/[gimsuy]*/,
            `${fn} must use the hoisted regex properties, not inline literals`);
    }
}

{
    const noComments = spot.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/[^\n]*/g, "");
    assert.match(noComments, /^\s*property\s+string\s+streamBodyText\s*:/m,
        "streamBodyText must be declared as a real QML property outside comments");
}

console.log("test_ai8_wave6_qml_clients: ok");
