// Item 550 AI3-Wave 6 (AI3-BUG-009): MacBar.qml txInflightCmds map, parallel command correlation,
// 15 s stale-entry sweep, and targeted push-event suppression (only stale `recording` during `stop`).
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { qmlSource } from "./qml_source.mjs";

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const bar = qmlSource("MacBar.qml");

function extractBlock(src, marker) {
    const a = src.indexOf(marker);
    assert.ok(a >= 0, `marker not found: ${marker}`);
    const i = src.indexOf("{", a);
    assert.ok(i >= 0, `opening brace not found after: ${marker}`);
    let depth = 0, inStr = null, esc = false, lineC = false, blockC = false;
    for (let j = i; j < src.length; j++) {
        const ch = src[j], nx = src[j + 1];
        if (lineC) { if (ch === "\n") lineC = false; continue; }
        if (blockC) { if (ch === "*" && nx === "/") { blockC = false; j++; } continue; }
        if (inStr) { if (esc) esc = false; else if (ch === "\\") esc = true; else if (ch === inStr) inStr = null; continue; }
        if (ch === "/" && nx === "/") { lineC = true; j++; continue; }
        if (ch === "/" && nx === "*") { blockC = true; j++; continue; }
        if (ch === '"' || ch === "'" || ch === "`") { inStr = ch; continue; }
        if (ch === "{") depth++;
        else if (ch === "}" && --depth === 0) return src.slice(i, j + 1);
    }
    throw new Error(`unbalanced block for ${marker}`);
}

function extractFnSrc(src, name) {
    const marker = `function ${name}(`;
    const a = src.indexOf(marker);
    assert.ok(a >= 0, `function not found: ${name}`);
    const closeParen = src.indexOf(")", a);
    return src.slice(a, closeParen + 1) + " " + extractBlock(src.slice(a), marker);
}

function makeHarness(initialNow = 100000) {
    let nowMs = initialNow;
    const FakeDate = { now: () => nowMs };
    const txClientProc = {
        _running: true,
        writes: [],
        get running() { return this._running; },
        set running(v) { this._running = !!v; },
        write(s) { this.writes.push(s); },
    };
    const makeTimer = () => ({
        running: false,
        interval: 0,
        restart() { this.running = true; },
        stop() { this.running = false; },
    });
    const ctx = {
        Date: FakeDate, Math, Number, String, JSON, Array, Object,
        txClientProc,
        txClientIdleTimer: makeTimer(),
        txClientRestartTimer: makeTimer(),
        txClientFallback: false,
        txClientReady: true,
        txClientGotLine: true,
        txClientStopping: false,
        txSubscribed: true,
        txSubReqId: 900,
        txClientReqSeq: 0,
        txInflightCmds: {},
        txIgnoreRecordingUntilMs: 0,
        txClientFailCount: 0,
        txClientQueue: [],
        txState: "idle",
        txSecs: 0,
        txTranscript: "",
        txSummary: "",
        txFile: "",
        txError: "",
        txAvailable: true,
        txSummaryAvailable: true,
        txModel: "",
        txDir: "",
        txDaemonRunning: true,
        txPopOpen: true,
        txSource: "mic",
        txMode: "note",
        txLanguage: "auto",
        txAutoPaste: false,
        txNano: false,
        txRefresh() {},
        txRun() { return true; },
        txStartArgs() { return ["start"]; },
    };
    Object.defineProperty(ctx, "txRecording", { get() { return ctx.txState === "recording"; } });
    Object.defineProperty(ctx, "txBusy", { get() { return ctx.txState === "transcribing" || ctx.txState === "summarizing"; } });
    ctx.root = ctx;

    const names = [
        "txApplyStatus", "txClientQueuePush", "txClientWriteObj", "txClientSend",
        "txAskState", "txClientEnsureSubscribed", "txClientStopIdle", "txHandleClientLine",
        "txHandleClientExit", "txStart", "txStop", "txSummarize",
    ];
    const code = names.map((n) => extractFnSrc(bar, n)).join("\n") + "\n({ " + names.join(", ") + " })";
    const fns = vm.runInNewContext(code, ctx);
    for (const [k, v] of Object.entries(fns)) ctx[k] = v;

    return {
        ctx,
        proc: txClientProc,
        setNow(t) { nowMs = t; },
        advance(dt) { nowMs += dt; },
    };
}

// ── 1. Structural invariants in MacShell/MacBar.qml ──
{
    assert.match(bar, /property var txInflightCmds:\s*\(\{\}\)/, "txInflightCmds map property must exist");
    assert.doesNotMatch(bar, /\btxInflightCmdId\b/, "scalar txInflightCmdId must be removed");
    assert.doesNotMatch(bar, /\btxInflightCmd\b/, "scalar txInflightCmd must be removed");
    const lineFn = extractFnSrc(bar, "txHandleClientLine");
    assert.match(lineFn, /hasInflightCmd\("stop"\)/, "event suppression must check hasInflightCmd(\"stop\")");
    assert.match(lineFn, /15000/, "15 s stale-entry sweep must be present");
    assert.doesNotMatch(bar, /\bObject\.fromEntries\b/, "Qt6 QML forbids Object.fromEntries");
    assert.doesNotMatch(bar, /\bProcess\.NormalExit\b/, "Quickshell QML forbids Process.NormalExit");
}

// ── 2. Parallel start + summary commands do NOT overwrite each other and correlate by id ──
{
    const { ctx } = makeHarness(100000);
    ctx.txState = "recording";
    const startId = ctx.txClientSend({ cmd: "start" });
    ctx.txState = "summarizing";
    const sumId = ctx.txClientSend({ cmd: "summary" });

    assert.equal(Object.keys(ctx.txInflightCmds).length, 2, "both start and summary tracked concurrently");
    assert.equal(ctx.txInflightCmds[String(startId)].cmd, "start");
    assert.equal(ctx.txInflightCmds[String(sumId)].cmd, "summary");

    // First command's done arrives while second is still in flight: correlated & removed without discarding its payload
    ctx.txHandleClientLine(JSON.stringify({
        type: "done", id: startId, ok: true, state: "recording", transcript: "Captured speech",
    }));
    assert.equal(ctx.txInflightCmds[String(startId)], undefined, "finished start id removed from map");
    assert.equal(ctx.txInflightCmds[String(sumId)].cmd, "summary", "in-flight summary remains in map");
    assert.equal(ctx.txTranscript, "Captured speech", "non-state payload from earlier done is preserved");
    assert.equal(ctx.txState, "summarizing", "earlier start done must not clobber newer summarizing state");

    // Second command's done arrives and finishes cleanly
    ctx.txHandleClientLine(JSON.stringify({
        type: "done", id: sumId, ok: true, state: "idle", summary: "Concise recap",
    }));
    assert.deepEqual(Object.keys(ctx.txInflightCmds), [], "map empty after both commands complete");
    assert.equal(ctx.txSummary, "Concise recap");
    assert.equal(ctx.txState, "idle");
}

// ── 3. Parallel summary (older) + start (newer): summary result is NOT dropped when start is inflight ──
{
    const { ctx } = makeHarness(200000);
    ctx.txState = "summarizing";
    const sumId = ctx.txClientSend({ cmd: "summary" });
    ctx.txState = "recording";
    const startId = ctx.txClientSend({ cmd: "start" });

    assert.equal(Object.keys(ctx.txInflightCmds).length, 2);
    ctx.txHandleClientLine(JSON.stringify({
        type: "done", id: sumId, ok: true, state: "idle", summary: "Summary from earlier cmd",
    }));
    assert.equal(ctx.txSummary, "Summary from earlier cmd", "summary done must not be dropped when start is also inflight");
    assert.equal(ctx.txState, "recording", "summary idle state must not clobber newer inflight start");
    assert.deepEqual(Object.keys(ctx.txInflightCmds), [String(startId)]);

    ctx.txHandleClientLine(JSON.stringify({ type: "done", id: startId, ok: true, state: "recording", seconds: 1 }));
    assert.deepEqual(Object.keys(ctx.txInflightCmds), []);
    assert.equal(ctx.txState, "recording");
    assert.equal(ctx.txSecs, 1);
}

// ── 4. Push events & live partials are NEVER suppressed during start or summary ──
{
    const { ctx } = makeHarness(300000);
    // 4a. During slow `start`: live partials flow immediately
    ctx.txState = "recording";
    const startId = ctx.txClientSend({ cmd: "start" });
    assert.equal(ctx.txInflightCmds[String(startId)].cmd, "start");

    ctx.txHandleClientLine(JSON.stringify({
        type: "event", state: "recording", seconds: 2, transcript: "Live partial during start",
    }));
    assert.equal(ctx.txState, "recording");
    assert.equal(ctx.txSecs, 2);
    assert.equal(ctx.txTranscript, "Live partial during start", "live partial must pass while start is inflight");

    ctx.txHandleClientLine(JSON.stringify({ type: "done", id: startId, ok: true, state: "recording", seconds: 2 }));

    // 4b. During slow `summary`: push events flow immediately
    ctx.txState = "summarizing";
    const sumId = ctx.txClientSend({ cmd: "summary" });
    assert.equal(ctx.txInflightCmds[String(sumId)].cmd, "summary");

    ctx.txHandleClientLine(JSON.stringify({
        type: "event", state: "summarizing", summary: "Streaming summary update",
    }));
    assert.equal(ctx.txSummary, "Streaming summary update", "push events must pass while summary is inflight");
}

// ── 5. Selective suppression during `stop`: only stale `recording` state filtered; partials & completion pass ──
{
    const { ctx } = makeHarness(400000);
    ctx.txState = "recording";
    ctx.txTranscript = "Hello";
    ctx.txStop();
    assert.equal(ctx.txState, "transcribing");
    const stopKeys = Object.keys(ctx.txInflightCmds);
    assert.equal(stopKeys.length, 1);
    assert.equal(ctx.txInflightCmds[stopKeys[0]].cmd, "stop");

    // Stale `recording` heartbeat event while stop is in flight -> state stays transcribing
    ctx.txHandleClientLine(JSON.stringify({
        type: "event", state: "recording", seconds: 9,
    }));
    assert.equal(ctx.txState, "transcribing", "stale recording event suppressed while stop is inflight");

    // Late live partial attached to a pre-stop recording event -> never drops transcript, never reverts state
    ctx.txHandleClientLine(JSON.stringify({
        type: "event", state: "recording", seconds: 10, transcript: "Hello final partial",
    }));
    assert.equal(ctx.txState, "transcribing", "state stays transcribing during inflight stop");
    assert.equal(ctx.txTranscript, "Hello final partial", "live partial transcript preserved even during stop");

    // Non-recording completion event passes right through even if stop done hasn't arrived yet
    ctx.txHandleClientLine(JSON.stringify({
        type: "event", state: "idle", transcript: "Hello final partial done", file: "/tmp/final.md",
    }));
    assert.equal(ctx.txState, "idle", "non-recording push event must not be suppressed");
    assert.equal(ctx.txTranscript, "Hello final partial done");
    assert.equal(ctx.txFile, "/tmp/final.md");
}

// ── 6. 15 s stale sweep prevents memory leaks and permanently stuck stop suppression ──
{
    const { ctx, advance } = makeHarness(500000);
    ctx.txState = "recording";
    ctx.txStop();
    const lostStopId = Object.keys(ctx.txInflightCmds)[0];
    assert.ok(lostStopId, "stop tracked in txInflightCmds");

    // 14 s later: still active (not stale yet)
    advance(14000);
    ctx.txHandleClientLine(JSON.stringify({ type: "event", state: "recording", seconds: 4 }));
    assert.equal(ctx.txState, "transcribing", "stop still active at 14 s (< 15 s)");
    assert.ok(ctx.txInflightCmds[lostStopId], "entry still present before 15 s");

    // Past 15 s: swept automatically on next line or send -> no leak, suppression lifted
    advance(1500);
    ctx.txHandleClientLine(JSON.stringify({ type: "event", state: "recording", seconds: 16, transcript: "Fresh session" }));
    assert.deepEqual(Object.keys(ctx.txInflightCmds), [], "stale entry >= 15 s swept cleanly");
    assert.equal(ctx.txState, "recording", "stale stop no longer suppresses events after 15 s sweep");
    assert.equal(ctx.txTranscript, "Fresh session");

    // Also swept on txClientSend so abandoned entries never accumulate
    const oldId = ctx.txClientSend({ cmd: "start" });
    advance(16000);
    const freshId = ctx.txClientSend({ cmd: "summary" });
    assert.equal(ctx.txInflightCmds[String(oldId)], undefined, "txClientSend sweeps entries >= 15 s");
    assert.equal(ctx.txInflightCmds[String(freshId)].cmd, "summary");

    // Client exit clears map completely
    ctx.txHandleClientExit(0, 0);
    assert.deepEqual(Object.keys(ctx.txInflightCmds), [], "txHandleClientExit clears txInflightCmds");
}

console.log("test_ai3_wave6_macbar_tx: ok");
