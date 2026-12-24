import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { qmlSource } from "./qml_source.mjs";

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const bar = ["MacBar.qml", "MacBarScreen.qml"].map((f) => f === "MacBar.qml" ? qmlSource(f, "root.") : fs.readFileSync(path.join(ROOT, "MacShell", f), "utf8")).join("\n");
const txPop = fs.readFileSync(path.join(ROOT, "MacShell/LiveTranscribePopover.qml"), "utf8");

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

function makeTimer(name, log) {
    return {
        name,
        running: false,
        interval: 0,
        restarts: 0,
        stops: 0,
        restart() { this.running = true; this.restarts++; log.push(`${name}.restart(${this.interval})`); },
        stop() { this.running = false; this.stops++; log.push(`${name}.stop`); },
    };
}

function makeProc(name, log) {
    const p = {
        name,
        _running: false,
        starts: 0,
        stops: 0,
        writes: [],
        forPath: "",
        failWrite: false,
        get running() { return this._running; },
        set running(v) {
            const b = !!v;
            if (b && !this._running) { this.starts++; log.push(`${name}.start`); }
            if (!b && this._running) { this.stops++; log.push(`${name}.stop`); }
            this._running = b;
        },
        write(s) {
            if (this.failWrite) throw new Error("broken pipe");
            this.writes.push(s);
            log.push(`${name}.write`);
        },
    };
    return p;
}

function bindFns(names, ctx) {
    const code = names.map((n) => extractFnSrc(bar, n)).join("\n") + "\n({ " + names.join(", ") + " })";
    const fns = vm.runInNewContext(code, ctx);
    for (const [k, v] of Object.entries(fns)) ctx[k] = v;
    return fns;
}

// ── 1. AI2-BUG-005 + AI2-PERF-001: Live-Transcribe persistent push client ──
{
    const log = [];
    const txClientProc = makeProc("txClientProc", log);
    const txClientIdleTimer = makeTimer("txClientIdleTimer", log);
    const txClientRestartTimer = makeTimer("txClientRestartTimer", log);
    const txFallbackRecoverTimer = makeTimer("txFallbackRecoverTimer", log);
    const txProcess = makeProc("txProcess", log);

    const ctx = {
        Date, Math, Number, String, JSON, Array, Object,
        txClientProc, txClientIdleTimer, txClientRestartTimer, txFallbackRecoverTimer, txProcess,
        txClientFallback: false,
        txClientReady: false,
        txClientGotLine: false,
        txClientStopping: false,
        txSubscribed: false,
        txSubReqId: 0,
        txClientReqSeq: 0,
        txInflightCmdId: 0,
        txInflightCmd: "",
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
        txDaemonRunning: false,
        txPopOpen: false,
        txSource: "mic",
        txMode: "note",
        txLanguage: "auto",
        txAutoPaste: false,
        txNano: false,
        txRefreshes: 0,
        txRuns: [],
        txRefresh() { ctx.txRefreshes++; },
        txRun(args) { ctx.txRuns.push(args); return true; },
        txStartArgs() { return ["start"]; },
    };
    Object.defineProperty(ctx, "txRecording", { get() { return ctx.txState === "recording"; } });
    Object.defineProperty(ctx, "txBusy", { get() { return ctx.txState === "transcribing" || ctx.txState === "summarizing"; } });
    ctx.root = ctx;

    bindFns([
        "txApplyStatus", "txClientQueuePush", "txClientWriteObj", "txClientSend",
        "txAskState", "txClientEnsureSubscribed", "txClientStopIdle", "txOnPopOpenChanged",
        "txHandleClientLine", "txHandleClientExit", "txStart", "txStop", "txSummarize",
    ], ctx);

    // 1a. Instant refresh when popover opens (0 ms wait, starts persistent client once, sends status)
    ctx.txPopOpen = true;
    ctx.txOnPopOpenChanged();
    assert.equal(txClientProc.starts, 1, "opening popover starts persistent client once");
    assert.equal(ctx.txClientQueue.length, 1);
    assert.equal(ctx.txClientQueue[0].cmd, "status");

    // 1b. Never drops start/stop while status is queued before ready
    ctx.txStart();
    assert.equal(ctx.txState, "recording");
    ctx.txStop();
    assert.equal(ctx.txState, "transcribing");
    assert.deepEqual(ctx.txClientQueue.map((x) => x.cmd), ["status", "start", "stop"],
        "start and stop must NEVER be dropped while status is pending");

    // Ready flushes all 3 queued commands in FIFO order with 0 extra spawns
    ctx.txHandleClientLine(JSON.stringify({ type: "ready" }));
    assert.equal(txClientProc.starts, 1, "zero extra spawns on flush");
    assert.equal(txClientProc.writes.length, 3);
    const sent = txClientProc.writes.map((s) => JSON.parse(s));
    assert.deepEqual(sent.map((x) => x.cmd), ["status", "start", "stop"]);

    // Stale `status` and `start` done replies must NOT clobber optimistic `transcribing` state from `stop`
    ctx.txHandleClientLine(JSON.stringify({ type: "done", id: sent[0].id, ok: true, running: false, state: "idle" }));
    assert.equal(ctx.txState, "transcribing", "stale status must not revert transcribing");
    ctx.txHandleClientLine(JSON.stringify({ type: "done", id: sent[1].id, ok: true, state: "recording" }));
    assert.equal(ctx.txState, "transcribing", "stale start must not revert transcribing");

    // Authoritative `stop` reply arrives and subscribes for push completion event
    ctx.txHandleClientLine(JSON.stringify({ type: "done", id: sent[2].id, ok: true, state: "transcribing" }));
    assert.equal(ctx.txState, "transcribing");
    assert.equal(ctx.txSubscribed, true, "client subscribes for push events when transcribing");
    assert.equal(txClientProc.writes.length, 4);
    assert.equal(JSON.parse(txClientProc.writes[3]).cmd, "subscribe");

    // Pre-stop buffered recording event arriving right after stop must NOT flicker back to recording
    ctx.txHandleClientLine(JSON.stringify({ type: "event", id: ctx.txSubReqId, ok: true, state: "recording", seconds: 3 }));
    assert.equal(ctx.txState, "transcribing", "buffered pre-stop recording event ignored");

    // Final completion push event transitions cleanly to idle with transcript + file (0 extra forks!)
    ctx.txHandleClientLine(JSON.stringify({
        type: "event", id: ctx.txSubReqId, ok: true, state: "idle",
        transcript: "Hello world from Wave 6", file: "/tmp/tx.md",
    }));
    assert.equal(ctx.txState, "idle");
    assert.equal(ctx.txTranscript, "Hello world from Wave 6");
    assert.equal(ctx.txFile, "/tmp/tx.md");
    assert.equal(txClientProc.starts, 1, "still only 1 persistent client spawn");

    // 1c. Live partial transcript pushed during recording
    ctx.txStart();
    const startId = JSON.parse(txClientProc.writes.at(-1)).id;
    ctx.txHandleClientLine(JSON.stringify({ type: "done", id: startId, ok: true, state: "recording", seconds: 0 }));
    ctx.txHandleClientLine(JSON.stringify({ type: "event", id: ctx.txSubReqId, ok: true, state: "recording", seconds: 2, transcript: "Testing live partial" }));
    assert.equal(ctx.txState, "recording");
    assert.equal(ctx.txSecs, 2);
    assert.equal(ctx.txTranscript, "Testing live partial");

    // Stop clicked while already ready & subscribed: never dropped even if a status was sent right before
    ctx.txClientSend({ cmd: "status" });
    ctx.txStop();
    assert.equal(ctx.txState, "transcribing");
    assert.equal(JSON.parse(txClientProc.writes.at(-1)).cmd, "stop");

    // 1d. Crash / non-zero exit while transcribing keeps the state until a status answers + backoff (no 0 ms loop!)
    ctx.txHandleClientExit(1, 0);
    assert.equal(ctx.txState, "transcribing");
    assert.equal(txClientRestartTimer.interval, 500, "first backoff is 500 ms (never 0 ms)");
    assert.equal(txClientRestartTimer.running, true);

    // 1e. Same while summarizing, backoff doubles and caps
    ctx.txState = "summarizing";
    ctx.txError = "";
    ctx.txHandleClientExit(137, 1);
    assert.equal(ctx.txState, "summarizing");
    assert.equal(txClientRestartTimer.interval, 1000, "second backoff doubles to 1000 ms");

    // Repeated crashes stop retrying at failCount >= 5 (no infinite restart loop)
    txClientRestartTimer.running = false;
    ctx.txClientFailCount = 4;
    ctx.txState = "recording";
    ctx.txHandleClientExit(1, 0);
    assert.equal(ctx.txState, "recording", "a lost client does not claim the recording ended");
    assert.deepEqual([ctx.txClientFallback, ctx.txRefreshes], [true, 1], "the one-shot helper takes over and asks for the state");
    ctx.txClientFallback = false;
    ctx.txRefreshes = 0;
    assert.equal(txClientRestartTimer.running, false, "no infinite restart loop after cap");

    // 1f. Subscribe stream failure while summarizing recovers cleanly even if client stays alive
    ctx.txClientFailCount = 0;
    ctx.txState = "summarizing";
    ctx.txError = "";
    ctx.txSubscribed = true;
    ctx.txSubReqId = 99;
    ctx.txHandleClientLine(JSON.stringify({ type: "done", id: 99, ok: false, error: "no-daemon", subscribe: true }));
    assert.equal(ctx.txState, "summarizing");
    assert.equal(txClientRestartTimer.running, true, "a lost stream asks for the state");
    ctx.txHandleClientLine(JSON.stringify({ type: "done", id: 100, ok: false, error: "no-daemon" }));
    assert.equal(ctx.txState, "idle", "no daemon: nothing is running");
    assert.equal(ctx.txDaemonRunning, false);

    // 1g. Clean idle stop on popover close does NOT error or restart
    ctx.txPopOpen = false;
    ctx.txState = "idle";
    ctx.txError = "";
    ctx.txClientQueue = [];
    txClientProc._running = true;
    txClientRestartTimer.running = false;
    ctx.txOnPopOpenChanged();
    assert.equal(txClientIdleTimer.running, true, "closing popover while idle starts idle timer");
    ctx.txClientStopIdle();
    assert.equal(txClientProc.running, false);
    ctx.txHandleClientExit(0, 0);
    assert.equal(ctx.txError, "", "intentional idle stop sets no error");
    assert.equal(txClientRestartTimer.running, false, "intentional idle stop does not restart");

    // 1h. Legacy fallback when client subcommand exits 2 before ready
    ctx.txClientFallback = false;
    ctx.txClientReady = false;
    ctx.txClientGotLine = false;
    ctx.txClientStopping = false;
    ctx.txHandleClientExit(2, 0);
    assert.equal(ctx.txClientFallback, true, "exit 2 before ready falls back to legacy CLI");
    assert.equal(ctx.txRefreshes, 1);

    // Structural checks on MacBar.qml & LiveTranscribePopover.qml
    assert.match(bar, /running:\s*root\.txClientFallback && \(root\.txRecording \|\| root\.txBusy\)/,
        "1000 ms poll timer must stay off in persistent client mode");
    assert.match(bar, /interval:\s*1400;\s*running:\s*root\.txClientFallback && \(root\.txRecording \|\| root\.txBusy \|\| root\.txPopOpen\)/,
        "1400 ms poll timer must stay off in persistent client mode");
    assert.match(txPop, /Listening\\u2026 live transcript will appear here\./,
        "LiveTranscribePopover shows live listening copy while recording");
    assert.match(txPop, /onImplicitHeightChanged:\s*\{[\s\S]*?txScroll\.contentY = txScroll\.contentHeight - txScroll\.height/,
        "LiveTranscribePopover auto-scrolls live partials into view");
    assert.match(txPop, /Component\.onDestruction:\s*if \(barRef && latchOn\) barRef\.txPopOpen = false/);
}

// ── 2. AI2-PERF-001: fileSearchProc persistent NDJSON client + request-ID matching + backoff ──
{
    const log = [];
    const fileSearchProc = makeProc("fileSearchProc", log);
    const fileSearchFallbackProc = makeProc("fileSearchFallbackProc", log);
    const fileDebounce = makeTimer("fileDebounce", log);
    const fileSearchRetryTimer = makeTimer("fileSearchRetryTimer", log);
    const spotSearchIdleTimer = makeTimer("spotSearchIdleTimer", log);
    const spPreviewRetryTimer = makeTimer("spPreviewRetryTimer", log);

    const ctx = {
        Date, Math, Number, String, JSON, Array,
        fileSearchProc, fileSearchFallbackProc, fileDebounce, fileSearchRetryTimer,
        spotSearchIdleTimer, spPreviewRetryTimer,
        fileQuery: "",
        fileSearchFor: "",
        fileHits: [],
        fileSearchPending: false,
        fileSearchUseClient: true,
        fileSearchClientReady: false,
        fileSearchGotLine: false,
        fileSearchStopping: false,
        fileSearchReqSeq: 0,
        fileSearchActiveReqId: 0,
        fileSearchPendingQuery: "",
        fileSearchFailCount: 0,
        fileSearchFailedFor: "",
        spPreviewPath: "",
        spPreviewData: null,
        spPreviewUseClient: true,
        spPreviewClientReady: false,
        spPreviewGotLine: false,
        spPreviewStopping: false,
        spPreviewInFlight: false,
        spPreviewReqSeq: 0,
        spPreviewActiveReqId: 0,
        spPreviewPendingPath: "",
        spPreviewFailCount: 0,
        spPreviewFailedPath: "",
        Spotlight: {
            fileKindFromPath(p) { return /\.png$/i.test(p) ? "image" : "text"; },
        },
    };
    ctx.root = ctx;

    bindFns([
        "sendFileSearchQuery", "dispatchFileSearch", "applyFileSearchHits", "handleFileSearchLine",
        "sendSpotPreview", "handleSpotPreviewLine", "requestSpotPreview", "stopSpotlightSearchClients",
    ], ctx);

    // 2a. First search starts persistent client once, ready sends query
    ctx.fileQuery = "road";
    ctx.dispatchFileSearch();
    assert.equal(fileSearchProc.starts, 1);
    ctx.handleFileSearchLine(JSON.stringify({ type: "ready" }));
    assert.equal(fileSearchProc.writes.length, 1);
    const req1 = JSON.parse(fileSearchProc.writes[0]);
    assert.equal(req1.op, "search");
    assert.equal(req1.query, "road");

    // 2b. Second keystroke reuses persistent process (0 forks!) and bumps reqId
    ctx.fileQuery = "roadmap";
    ctx.dispatchFileSearch();
    assert.equal(fileSearchProc.starts, 1, "warm keystroke causes 0 forks");
    assert.equal(fileSearchProc.writes.length, 2);
    const req2 = JSON.parse(fileSearchProc.writes[1]);
    assert.ok(req2.id > req1.id);
    assert.equal(req2.query, "roadmap");

    // Stale reply for req1 must be dropped!
    ctx.handleFileSearchLine(JSON.stringify({ id: req1.id, ok: true, result: [{ path: "/stale.txt" }] }));
    assert.deepEqual(ctx.fileHits, [], "stale search reply with older request id must be ignored");
    assert.equal(ctx.fileSearchPending, true);

    // Partial answers: an empty one keeps the search open, hits show at once, the complete answer replaces them
    ctx.fileHits = [{ path: "/previous.md" }];
    ctx.handleFileSearchLine(JSON.stringify({ id: req2.id, ok: true, partial: true, result: [] }));
    assert.deepEqual(ctx.fileHits, [{ path: "/previous.md" }]);
    assert.equal(ctx.fileSearchPending, true);
    ctx.handleFileSearchLine(JSON.stringify({ id: req2.id, ok: true, partial: true, result: [{ path: "/early.md" }] }));
    assert.deepEqual(ctx.fileHits, [{ path: "/early.md" }]);
    assert.equal(ctx.fileSearchPending, true);

    // Current reply for req2 is applied
    ctx.handleFileSearchLine(JSON.stringify({ id: req2.id, ok: true, result: [{ path: "/roadmap.md" }] }));
    assert.deepEqual(ctx.fileHits, [{ path: "/roadmap.md" }]);
    assert.equal(ctx.fileSearchPending, false);

    // 20 rapid warm keystrokes -> still 1 total spawn
    for (let i = 0; i < 20; i++) {
        ctx.fileQuery = "q" + i;
        ctx.dispatchFileSearch();
    }
    assert.equal(fileSearchProc.starts, 1, "20 warm keystrokes = 0 additional forks");

    // 2c. shared persistent client preview + request-ID matching + zero forks
    const previewStartWrites = fileSearchProc.writes.length;
    ctx.requestSpotPreview("/tmp/alpha.txt");
    assert.equal(fileSearchProc.starts, 1, "preview reuses the persistent search client");
    assert.equal(ctx.spPreviewInFlight, true);
    assert.equal(fileSearchProc.writes.length, previewStartWrites + 1);
    const pReq1 = JSON.parse(fileSearchProc.writes.at(-1));
    assert.equal(pReq1.op, "preview");
    assert.equal(pReq1.path, "/tmp/alpha.txt");

    // Selection moves to beta.txt before alpha reply arrives
    ctx.requestSpotPreview("/tmp/beta.txt");
    assert.equal(fileSearchProc.starts, 1, "warm preview selection causes 0 forks");
    assert.equal(fileSearchProc.writes.length, previewStartWrites + 2);
    const pReq2 = JSON.parse(fileSearchProc.writes.at(-1));
    assert.ok(pReq2.id > pReq1.id);

    // Stale reply for alpha (pReq1) is ignored!
    ctx.handleSpotPreviewLine(JSON.stringify({ id: pReq1.id, ok: true, result: { ok: true, kind: "text", text: "ALPHA" } }));
    assert.equal(ctx.spPreviewData, null, "stale preview reply must be ignored");
    assert.equal(ctx.spPreviewInFlight, true);

    // Matching reply for beta (pReq2) is applied and clears spPreviewInFlight (stops watchdog)
    ctx.handleSpotPreviewLine(JSON.stringify({ id: pReq2.id, ok: true, result: { ok: true, kind: "text", text: "BETA" } }));
    assert.equal(ctx.spPreviewData.text, "BETA");
    assert.equal(ctx.spPreviewInFlight, false, "watchdog stops once preview reply lands");

    // Image path does not write to preview process
    const prevWrites = fileSearchProc.writes.length;
    ctx.requestSpotPreview("/tmp/photo.png");
    assert.equal(fileSearchProc.writes.length, prevWrites);
    assert.equal(ctx.spPreviewData.kind, "image");

    // 2d. Spotlight close cleanly stops the shared persistent client with stopping=true
    ctx.stopSpotlightSearchClients();
    assert.equal(fileSearchProc.running, false);
    assert.equal(ctx.fileSearchStopping, true);
    assert.equal(ctx.spPreviewStopping, true);
    assert.equal(ctx.spPreviewInFlight, false);
}

// ── 3. Static safety checks on MacBar.qml & LiveTranscribePopover.qml ──
{
    assert.doesNotMatch(bar, /\bObject\.fromEntries\b/, "MacBar.qml must not use Object.fromEntries");
    assert.doesNotMatch(txPop, /\bObject\.fromEntries\b/, "LiveTranscribePopover.qml must not use Object.fromEntries");
    assert.doesNotMatch(bar, /\bProcess\.NormalExit\b/, "MacBar.qml must not reference undefined Process.NormalExit");
    assert.doesNotMatch(txPop, /\bProcess\.NormalExit\b/, "LiveTranscribePopover.qml must not reference undefined Process.NormalExit");
    assert.match(extractBlock(bar, "function spResetClosed("), /(?:root|barRef)\.stopSpotlightSearchClients\(\)/,
        "spResetClosed must stop persistent spotlight-search clients cleanly on close");
    const wdIdx = bar.indexOf("id: spPreviewWatchdog");
    assert.ok(wdIdx >= 0);
    const wdBlock = extractBlock(bar.slice(bar.lastIndexOf("Timer", wdIdx)), "Timer");
    assert.match(wdBlock, /running:\s*fileSearchProc\.running && root\.spPreviewInFlight/,
        "spPreviewWatchdog must only run while the shared client is running and a preview request is in flight");
}

console.log("test_ai2_wave6_macbar_zerofork.mjs: ok");
