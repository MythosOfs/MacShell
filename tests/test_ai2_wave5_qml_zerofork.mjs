// Item 548 AI2-Wave 5: QML Zero-Fork (AI2-PERF-001), Streaming-Coalescing (AI2-PERF-003),
// @screen streaming (AI2-PERF-009), WritingTools stuck-spinner/cancel (AI2-BUG-010),
// semProc/ScreenshotSearch guards (AI2-BUG-018), and ?warum prewarm (AI2-BUG-020).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const spot = read("MacShell/SpotlightContent.qml");
const panel = read("MacShell/SpotlightPanel.qml");
const shot = read("MacShell/ScreenshotSearch.qml");
const wt = read("MacShell/WritingTools.qml");

function qmlFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} missing`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}

// ── 1. AI2-PERF-001: Persistent NDJSON client wiring & tight debounce ──
{
    assert.match(spot, /id:\s*providerProc[\s\S]*?command:\s*\["python3",\s*"-S",\s*"-B",\s*"-I",\s*sc\.providerScript,\s*"client"\]/);
    assert.match(spot, /id:\s*providerProc[\s\S]*?stdinEnabled:\s*true/);
    assert.match(spot, /id:\s*semProc[\s\S]*?sc\.semanticScript,\s*"client"/);
    assert.match(spot, /exitCode === 2[\s\S]*?sc\.semUseClient = false/);
    assert.match(spot, /function onPanelClosed\(\)/);
    assert.match(panel, /barCtx\.spotContent\.onPanelClosed\(\)/);

    const pDeb = spot.match(/id:\s*debounce\s*\n\s*interval:\s*(\d+)/);
    const sDeb = spot.match(/id:\s*semDebounce\s*\n\s*interval:\s*(\d+)/);
    const shDeb = shot.match(/id:\s*debounce\s*\n\s*interval:\s*(\d+)/);
    assert.ok(pDeb && Number(pDeb[1]) <= 30, `provider debounce should be <= 30 ms, got ${pDeb && pDeb[1]}`);
    assert.ok(sDeb && Number(sDeb[1]) <= 30, `semantic debounce should be <= 30 ms, got ${sDeb && sDeb[1]}`);
    assert.ok(shDeb && Number(shDeb[1]) <= 30, `screenshot debounce should be <= 30 ms, got ${shDeb && shDeb[1]}`);

    assert.match(shot, /id:\s*lookup[\s\S]*?command:\s*\["python3",\s*"-S",\s*"-I",\s*"-B",\s*root\.script,\s*"client"\]/);
    assert.match(shot, /id:\s*lookup[\s\S]*?stdinEnabled:\s*true/);
    assert.match(shot, /id:\s*clientIdleTimer/);
}

// ── 2. AI2-PERF-003: Streaming-Coalescing & spResults decoupling (SpotlightContent + SpotlightPanel + WritingTools) ──
{
    assert.match(spot, /id:\s*streamFlushTimer[\s\S]*?interval:\s*33/);
    assert.match(spot, /property string streamBodyText:/);
    assert.match(spot, /property string streamFirstLine:/);
    const askItemsSrc = qmlFunction(spot, "askItems");
    const askItemsCode = askItemsSrc.replace(/\/\/[^\n]*/g, "");
    assert.ok(!askItemsCode.includes("streamTick"), "askItems must NOT read streamTick (would rebuild spResults 175/s)");
    assert.ok(!askItemsCode.includes("streamBodyText"), "askItems must NOT read streamBodyText directly");
    assert.ok(!askItemsCode.includes("streamBody()"), "askItems must NOT join streamChunks per evaluation");
    assert.ok(askItemsCode.includes("live: streaming"), "AI card must mark live streaming state for SpotlightPanel");

    assert.match(panel, /readonly property bool isLiveAi:/);
    assert.match(panel, /barCtx\.spotContent\.streamBodyText/);
    assert.match(panel, /barCtx\.spotContent\.streamFirstLine/);

    // WritingTools: coalesced O(n) streamChunks + 33 ms flush timer, NO O(n²) streamText +=
    assert.ok(!wt.includes("streamText +="), "WritingTools must not do O(n²) streamText += per token");
    assert.match(wt, /id:\s*streamFlushTimer[\s\S]*?interval:\s*33/);
    assert.match(wt, /function flushStream\(\)/);
    assert.match(wt, /function appendStream\(/);

    // Behavioral simulation of WritingTools coalescing: 175 tokens coalesce into 1 immediate flush + 1 timer/done flush
    const st = {
        streamChunks: [], streamDirty: false, streamText: "",
        timerRunning: false, timerStarts: 0, timerStops: 0, textSets: 0,
    };
    const streamFlushTimer = {
        get running() { return st.timerRunning; },
        start() { st.timerRunning = true; st.timerStarts++; },
        stop() { st.timerRunning = false; st.timerStops++; },
    };
    const flushFn = new Function("st", "streamFlushTimer", `
        return function flushStream() {
            streamFlushTimer.stop();
            if (!st.streamDirty) return;
            st.streamDirty = false;
            st.streamText = st.streamChunks.join("");
            st.textSets++;
        };
    `)(st, streamFlushTimer);
    const appendSrc = qmlFunction(wt, "appendStream");
    const appendFn = new Function("st", "streamFlushTimer", "flushStream",
        `return (${appendSrc.replace(/\b(streamChunks|streamDirty|streamText)\b/g, "st.$1")});`
    )(st, streamFlushTimer, flushFn);

    for (let i = 0; i < 175; i++) appendFn(`w${i} `);
    assert.equal(st.textSets, 1, "only the first token flushes synchronously; remaining 174 coalesce behind timer");
    assert.equal(st.timerStarts, 1, "coalescing timer armed once during burst");
    assert.equal(st.timerRunning, true);
    flushFn(); // timer or synchronous `done` flush
    assert.equal(st.textSets, 2);
    assert.equal(st.streamText, Array.from({ length: 175 }, (_, i) => `w${i} `).join(""));
}

// ── 3. AI2-PERF-009: stream: true for @screen in SpotlightContent.qml ──
{
    const askSrc = qmlFunction(spot, "ask");
    assert.match(askSrc, /stream:\s*true/, "ask() must send stream: true for all modes including @screen");
    assert.ok(!askSrc.includes('stream: mode !== "screen"'), "old @screen non-streaming guard must be gone");
}

// ── 4. AI2-BUG-010: WritingTools empty custom mode cancels active rewrite + rewriteTimeout kills stuck spinner ──
{
    assert.match(wt, /id:\s*rewriteTimeout[\s\S]*?interval:\s*190000/);
    const applySrc = qmlFunction(wt, "applyMode");
    const handleSrc = qmlFunction(wt, "handleLine");
    const state = {
        mode: "concise", errorText: "", statusText: "", instruction: "",
        busy: true, activeId: 7, reqSeq: 7, selectionId: 1, selectionSource: "",
        sourceText: "Hello", resultText: "", streamText: "partial",
        sent: [], focused: 0, cleared: 0, timeoutStops: 0, flushed: 0,
    };
    const rootProxy = new Proxy(state, {
        get(t, k) { return t[k]; },
        set(t, k, v) { t[k] = v; return true; },
    });
    const client = { running: true };
    const rewriteTimeout = { stop() { state.timeoutStops++; }, restart() {} };
    const clearStream = () => { state.cleared++; state.streamText = ""; };
    const flushStream = () => { state.flushed++; };
    const appendStream = (d) => { state.streamText += String(d || ""); };
    const sendClient = (obj) => { state.sent.push(obj); };
    const focusInstruction = () => { state.focused++; };
    const startRewrite = () => { throw new Error("should not startRewrite on empty custom"); };
    const I18n = { tr: (x) => x };

    const applyMode = new Function(
        "s", "client", "rewriteTimeout", "clearStream", "sendClient", "focusInstruction", "startRewrite", "I18n",
        `return (${applySrc.replace(/\b(mode|errorText|statusText|instruction|busy|activeId|reqSeq)\b/g, "s.$1")});`
    )(state, client, rewriteTimeout, clearStream, sendClient, focusInstruction, startRewrite, I18n);

    applyMode("custom");
    assert.equal(state.busy, false, "busy cleared on empty custom mode");
    assert.equal(state.activeId, 0, "activeId reset to 0 so late deltas/done are ignored");
    assert.equal(state.timeoutStops, 1, "rewriteTimeout stopped");
    assert.equal(state.cleared, 1, "stream cleared");
    assert.equal(state.focused, 1, "instruction field focused");
    assert.equal(state.sent.length, 1);
    assert.equal(state.sent[0].op, "cancel", "cancel sent to running client");

    // Late delta / done for old id 7 must be dropped now that activeId === 0!
    const handleLine = new Function(
        "s", "root", "rewriteTimeout", "flushStream", "appendStream", "applyMode", "I18n",
        `return (${handleSrc.replace(/\b(clientReady|selectionSource|sourceText|errorText|busy|activeId|mode|resultText|streamText)\b/g, "s.$1")});`
    )(state, rootProxy, rewriteTimeout, flushStream, appendStream, applyMode, I18n);

    handleLine(JSON.stringify({ type: "delta", id: 7, delta: "stale token" }));
    handleLine(JSON.stringify({ type: "done", id: 7, ok: true, text: "stale final" }));
    assert.equal(state.streamText, "", "late delta for cancelled rewrite must not overwrite streamText");
    assert.equal(state.resultText, "", "late done for cancelled rewrite must not overwrite resultText");
}

// ── 5. AI2-BUG-018: semProc crash guard & ScreenshotSearch immediate latest-query-wins ──
{
    const reqSemSrc = qmlFunction(spot, "requestSemantic");
    const s = { semQuery: "", semFailed: false, semFailedFor: "", semHits: [], semRows: [], semResultsFor: "", restarts: 0 };
    const semDebounce = { restart() { s.restarts++; }, stop() {} };
    const requestSemantic = new Function("s", "semDebounce",
        `return (${reqSemSrc.replace(/\b(semQuery|semFailed|semFailedFor|semHits|semRows|semResultsFor)\b/g, "s.$1")});`
    )(s, semDebounce);

    requestSemantic("shader cache", true);
    assert.equal(s.restarts, 1);
    s.semFailedFor = "shader cache";
    requestSemantic("shader cache", true);
    assert.equal(s.restarts, 1, "binding re-eval must NOT retry crashed semantic query");
    requestSemantic("shader cache", false);
    assert.equal(s.restarts, 2, "explicit non-binding retry re-runs crashed semantic query");

    const shotHandleSrc = qmlFunction(shot, "handleClientLine");
    assert.match(shotHandleSrc, /if\s*\(lookup\.forRequest !== root\.request\)[\s\S]*?root\.sendQuery\(root\.request\)/,
        "ScreenshotSearch must dispatch newer query immediately without re-debouncing");
}

// ── 6. AI2-BUG-020: isPrewarmTrigger matches "?warum" without space ──
{
    const prewarmSrc = qmlFunction(spot, "isPrewarmTrigger");
    const make = (aiEnabled) => new Function("sc", `return (${prewarmSrc});`)({ aiEnabled });
    const on = make(true);
    const off = make(false);
    assert.equal(on("?warum"), true, "?warum (no space) must trigger prewarm");
    assert.equal(on("? warum"), true, "? warum (with space) must trigger prewarm");
    assert.equal(on("? "), true, "? followed by space must trigger prewarm");
    assert.equal(on("?"), false, "bare ? alone should wait for space or word");
    assert.equal(on("ask docker"), true);
    assert.equal(on("@screen"), true);
    assert.equal(on("@sel"), true);
    assert.equal(off("?warum"), false, "must stay false when aiEnabled is off");
}

console.log("test_ai2_wave5_qml_zerofork: ok");
