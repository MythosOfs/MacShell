// Item 550 AI3-Wave 5: SpotlightContent.qml & WritingTools.qml client lifecycle,
// pre-ready crash fallback, signal ordering, mid-stream reset, and lazy offscreen PanelWindow.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");
const spot = read("MacShell/SpotlightContent.qml");
const wt = read("MacShell/WritingTools.qml");
const wtWin = read("MacShell/WritingToolsWindow.qml");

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

function blockHandler(src, id, handlerPrefix) {
    const idIdx = src.indexOf(`id: ${id}`);
    assert.ok(idIdx >= 0, `id: ${id} missing`);
    const hIdx = src.indexOf(handlerPrefix, idIdx);
    assert.ok(hIdx >= 0, `${handlerPrefix} missing after id: ${id}`);
    let i = src.indexOf("{", hIdx), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(src.indexOf("{", hIdx) + 1, i);
}

function arrowHandler(src, id, handlerName) {
    const idIdx = src.indexOf(`id: ${id}`);
    assert.ok(idIdx >= 0, `id: ${id} missing`);
    const re = new RegExp(`${handlerName}:\\s*\\([^)]*\\)\\s*=>\\s*\\{`);
    const m = re.exec(src.slice(idIdx));
    assert.ok(m, `${handlerName} arrow handler missing after id: ${id}`);
    const open = idIdx + m.index + m[0].length - 1;
    let i = open, depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(open + 1, i);
}

// ── 1. keep-warm onPanelClosed, pre-ready client stop in clientIdleTimer, stopping guards ──
{
    const closeSrc = qmlFunction(spot, "onPanelClosed");
    assert.doesNotMatch(closeSrc, /providerClientReady\s*\)/, "onPanelClosed must stop providerProc even before ready");
    assert.doesNotMatch(closeSrc, /semClientReady\s*\)/, "onPanelClosed must stop semProc even before ready");
    assert.match(spot, /property bool providerStopping:\s*false/);
    assert.match(spot, /property bool semStopping:\s*false/);

    const idleSrc = blockHandler(spot, "clientIdleTimer", "onTriggered:");
    assert.doesNotMatch(idleSrc, /providerClientReady\s*\)/, "clientIdleTimer must stop providerProc even before ready");
    assert.doesNotMatch(idleSrc, /semClientReady\s*\)/, "clientIdleTimer must stop semProc even before ready");

    const provExitSrc = arrowHandler(spot, "providerProc", "onExited");
    const semExitSrc = arrowHandler(spot, "semProc", "onExited");
    const handleProvSrc = qmlFunction(spot, "handleProviderLine");
    const handleSemSrc = qmlFunction(spot, "handleSemanticLine");

    const makeHarness = () => {
        const sent = [];
        const sc = {
            query: "orchid", runFor: "orchid", resultsFor: "", failedFor: "",
            providerFailed: false, providerClientReady: false, providerStopping: false,
            providerReqSeq: 3, providerActiveReqId: 3, providerPendingQuery: "orchid",
            semQuery: "steuer", semFor: "steuer", semResultsFor: "", semFailedFor: "",
            semFailed: false, semUseClient: true, semClientReady: false, semStopping: false,
            semClientFailCount: 0, semReqSeq: 2, semActiveReqId: 2, semPendingQuery: "steuer", semGotLine: false,
            sendProviderQuery: (q) => sent.push(["provider", q]),
            sendSemanticQuery: (q) => sent.push(["semantic", q]),
            applyProviderHits: () => {},
            applySemanticHits: () => {},
        };
        const providerProc = { running: true };
        const semProc = { running: true };
        let debStops = 0, debRestarts = 0, semDebStops = 0, semDebRestarts = 0, idleStops = 0, idleRestarts = 0;
        const debounce = { stop: () => debStops++, restart: () => debRestarts++ };
        const semDebounce = { stop: () => semDebStops++, restart: () => semDebRestarts++ };
        const clientIdleTimer = { stop: () => idleStops++, restart: () => idleRestarts++ };

        const onPanelClosed = new Function("sc", "providerProc", "semProc", "debounce", "semDebounce", "clientIdleTimer",
            `return (${closeSrc});`)(sc, providerProc, semProc, debounce, semDebounce, clientIdleTimer);
        const onIdleTriggered = new Function("sc", "providerProc", "semProc", idleSrc)
            .bind(null, sc, providerProc, semProc);
        const onProviderExited = new Function("sc", "debounce", "exitCode", "exitStatus", provExitSrc);
        const onSemanticExited = new Function("sc", "semDebounce", "exitCode", "exitStatus", semExitSrc);
        const handleProviderLine = new Function("sc", `return (${handleProvSrc});`)(sc);
        const handleSemanticLine = new Function("sc", `return (${handleSemSrc});`)(sc);
        return {
            sc, providerProc, semProc, sent,
            stats: () => ({ debStops, debRestarts, semDebStops, semDebRestarts, idleStops, idleRestarts }),
            onPanelClosed, onIdleTriggered,
            onProviderExited: (c, s) => onProviderExited(sc, debounce, c, s),
            onSemanticExited: (c, s) => onSemanticExited(sc, semDebounce, c, s),
            handleProviderLine, handleSemanticLine,
        };
    };

    // onPanelClosed keeps both clients warm, invalidates in-flight requests and restarts the idle timer
    const h1 = makeHarness();
    h1.onPanelClosed();
    assert.equal(h1.providerProc.running, true, "providerProc stays warm after close");
    assert.equal(h1.semProc.running, true, "semProc stays warm after close");
    assert.equal(h1.sc.providerStopping, false);
    assert.equal(h1.sc.semStopping, false);
    assert.equal(h1.sc.providerPendingQuery, "");
    assert.equal(h1.sc.semPendingQuery, "");
    assert.equal(h1.sc.semQuery, "", "close clears semantic query");
    assert.equal(h1.sc.providerActiveReqId, 4, "close invalidates in-flight provider request");
    assert.equal(h1.sc.semActiveReqId, 3, "close invalidates in-flight semantic request");
    assert.equal(h1.stats().debStops, 1);
    assert.equal(h1.stats().semDebStops, 1);
    assert.equal(h1.stats().debRestarts, 0);
    assert.equal(h1.stats().semDebRestarts, 0);
    assert.equal(h1.stats().idleStops, 0);
    assert.equal(h1.stats().idleRestarts, 1, "close restarts the 30s client idle timer");
    h1.handleProviderLine(JSON.stringify({ id: 3, ok: true, result: [{ kind: "bookmark", title: "stale", sub: "", action: {} }] }));
    h1.handleSemanticLine(JSON.stringify({ id: 2, ok: true, result: [{ kind: "note", title: "stale", path: "/tmp/a.md" }] }));
    assert.deepEqual(h1.sent, [], "results for invalidated request ids must be ignored");
    h1.sc.query = "";
    h1.handleProviderLine(JSON.stringify({ type: "ready" }));
    h1.handleSemanticLine(JSON.stringify({ type: "ready" }));
    assert.equal(h1.sc.providerClientReady, true);
    assert.equal(h1.sc.semClientReady, true);
    assert.deepEqual(h1.sent, [], "late ready must not fire stale queries after close");

    // clientIdleTimer stops both pre-ready processes and exit guards suppress crash accounting
    const h2 = makeHarness();
    h2.onIdleTriggered();
    assert.equal(h2.providerProc.running, false, "idle timer stops pre-ready providerProc");
    assert.equal(h2.semProc.running, false, "idle timer stops pre-ready semProc");
    assert.equal(h2.sc.providerStopping, true);
    assert.equal(h2.sc.semStopping, true);
    h2.onProviderExited(15, 0);
    h2.onSemanticExited(15, 0);
    assert.equal(h2.sc.providerStopping, false, "providerStopping reset on exit");
    assert.equal(h2.sc.semStopping, false, "semStopping reset on exit");
    assert.equal(h2.sc.failedFor, "", "controlled provider stop must not record failedFor");
    assert.equal(h2.sc.semFailedFor, "", "controlled sem stop must not record semFailedFor");
    assert.equal(h2.sc.semClientFailCount, 0, "controlled sem stop must not count as crash");
    assert.equal(h2.stats().debRestarts, 0, "controlled stop must not respawn provider");
    assert.equal(h2.stats().semDebRestarts, 0, "controlled stop must not respawn sem");
}

// ── 2. AI3-BUG-007: semProc pre-ready crash counter -> CLI fallback (>= 2), reset on ready ──
{
    assert.match(spot, /property int semClientFailCount:\s*0/);
    const semExitSrc = arrowHandler(spot, "semProc", "onExited");
    const handleSemSrc = qmlFunction(spot, "handleSemanticLine");

    const sc = {
        semQuery: "steuer", semFor: "steuer", semResultsFor: "", semFailedFor: "",
        semFailed: false, semUseClient: true, semClientReady: false, semStopping: false,
        semClientFailCount: 0, semPendingQuery: "", semGotLine: false,
        sendSemanticQuery: () => {},
        applySemanticHits: () => {},
    };
    let semRestarts = 0;
    const semDebounce = { restart: () => semRestarts++ };
    const onExited = new Function("sc", "semDebounce", "exitCode", "exitStatus", semExitSrc);
    const handleLine = new Function("sc", `return (${handleSemSrc});`)(sc);

    // Crash #1 (exitCode 1, pre-ready): counter -> 1, still client mode
    onExited(sc, semDebounce, 1, 0);
    assert.equal(sc.semClientFailCount, 1);
    assert.equal(sc.semUseClient, true);
    assert.equal(sc.semFailedFor, "steuer");

    // Ready resets counter to 0
    handleLine(JSON.stringify({ type: "ready" }));
    assert.equal(sc.semClientReady, true);
    assert.equal(sc.semClientFailCount, 0);

    // Post-ready crash does not increment pre-ready counter or disable client mode
    onExited(sc, semDebounce, 1, 0);
    assert.equal(sc.semClientFailCount, 0);
    assert.equal(sc.semUseClient, true);

    // Controlled stop does not increment counter
    sc.semStopping = true;
    onExited(sc, semDebounce, 15, 0);
    assert.equal(sc.semClientFailCount, 0);
    assert.equal(sc.semStopping, false);

    // Two consecutive pre-ready crashes (exitCode 1) -> CLI fallback
    sc.semGotLine = true;
    onExited(sc, semDebounce, 1, 0);
    assert.equal(sc.semClientFailCount, 1);
    assert.equal(sc.semUseClient, true);
    const before = semRestarts;
    onExited(sc, semDebounce, 1, 0);
    assert.equal(sc.semClientFailCount, 2);
    assert.equal(sc.semUseClient, false, "2 pre-ready exitCode=1 crashes must fall back to CLI");
    assert.equal(semRestarts, before + 1, "CLI fallback must re-dispatch pending query");

    // Immediate exitCode=2 with no output still switches immediately
    sc.semUseClient = true;
    sc.semClientFailCount = 0;
    sc.semGotLine = false;
    onExited(sc, semDebounce, 2, 0);
    assert.equal(sc.semUseClient, false, "exitCode=2 without ready/line still falls back immediately");
    assert.equal(sc.semClientFailCount, 0);
}

// ── 3. AI3-BUG-008: resultsFor/semResultsFor assigned BEFORE rows/semRows ──
{
    const provEvents = [];
    let _rf = "old", _rows = [];
    const scProv = {
        hits: [],
        kindLabel: { bookmark: "Bookmark" },
        kindGlyph: { bookmark: "link" },
        failedFor: "old",
        actionRun: () => () => {},
        get resultsFor() { return _rf; },
        set resultsFor(v) { provEvents.push(["resultsFor", v]); _rf = v; },
        get rows() { return _rows; },
        set rows(v) { provEvents.push(["rows", _rf, v.length]); _rows = v; },
    };
    const applyProviderHits = new Function("sc", "I18n", `return (${qmlFunction(spot, "applyProviderHits")});`)(
        scProv, { tr: (x) => x },
    );
    applyProviderHits([{ kind: "bookmark", title: "Docs", sub: "", action: {} }], "newq");
    assert.deepEqual(provEvents, [["resultsFor", "newq"], ["rows", "newq", 1]],
        "resultsFor must be updated before rowsChanged fires");

    const semEvents = [];
    let _srf = "old", _srows = [];
    const scSem = {
        semHits: [],
        semFailedFor: "old",
        semanticRun: () => () => {},
        get semResultsFor() { return _srf; },
        set semResultsFor(v) { semEvents.push(["semResultsFor", v]); _srf = v; },
        get semRows() { return _srows; },
        set semRows(v) { semEvents.push(["semRows", _srf, v.length]); _srows = v; },
    };
    const applySemanticHits = new Function("sc", "I18n", `return (${qmlFunction(spot, "applySemanticHits")});`)(
        scSem, { tr: (x) => x },
    );
    applySemanticHits([{ kind: "note", title: "Tax 2026", sub: "", path: "/tmp/a.md" }], "steuer");
    assert.deepEqual(semEvents, [["semResultsFor", "steuer"], ["semRows", "steuer", 1]],
        "semResultsFor must be updated before semRowsChanged fires");
}

// ── 4. AI3-BUG-004: WritingTools.qml handleLine processes {"type":"reset"} without duplication ──
{
    const st = {
        clientReady: true, selectionId: 1, selectionSource: "", sourceText: "Input",
        resultText: "", streamText: "", streamChunks: [], streamDirty: false,
        errorText: "", busy: true, activeId: 7, mode: "concise",
        timerRunning: false,
    };
    const rootProxy = new Proxy(st, { get: (t, k) => t[k], set: (t, k, v) => { t[k] = v; return true; } });
    const streamFlushTimer = {
        get running() { return st.timerRunning; },
        start() { st.timerRunning = true; },
        stop() { st.timerRunning = false; },
    };
    const rewriteTimeout = { stop() {}, restart() {} };
    const clearStream = new Function("st", "streamFlushTimer",
        `return (${qmlFunction(wt, "clearStream").replace(/\b(streamChunks|streamDirty|streamText)\b/g, "st.$1")});`)(st, streamFlushTimer);
    const flushStream = new Function("st", "streamFlushTimer",
        `return (${qmlFunction(wt, "flushStream").replace(/\b(streamChunks|streamDirty|streamText)\b/g, "st.$1")});`)(st, streamFlushTimer);
    const appendStream = new Function("st", "streamFlushTimer", "flushStream",
        `return (${qmlFunction(wt, "appendStream").replace(/\b(streamChunks|streamDirty|streamText)\b/g, "st.$1")});`)(st, streamFlushTimer, flushStream);
    const handleLine = new Function(
        "st", "root", "rewriteTimeout", "clearStream", "flushStream", "appendStream", "applyMode", "I18n",
        `return (${qmlFunction(wt, "handleLine").replace(/\b(clientReady|selectionSource|sourceText|errorText|busy|activeId|mode|resultText|streamText)\b/g, "st.$1")});`
    )(st, rootProxy, rewriteTimeout, clearStream, flushStream, appendStream, () => {}, { tr: (x) => x });

    handleLine(JSON.stringify({ type: "delta", id: 7, delta: "GPU " }));
    handleLine(JSON.stringify({ type: "delta", id: 7, delta: "partial" }));
    assert.equal(st.streamText, "GPU ", "the first delta is shown at once");
    assert.deepEqual(st.streamChunks, ["partial"], "later deltas collect until the flush timer fires");
    assert.equal(st.timerRunning, true);

    flushStream();
    assert.equal(st.streamText, "GPU partial", "flushStream appends the collected deltas");
    assert.deepEqual(st.streamChunks, [], "flushStream must empty the preview buffer");
    assert.equal(st.streamDirty, false, "flushStream must clear streamDirty");

    // Stale reset from another request id must be ignored
    handleLine(JSON.stringify({ type: "reset", id: 6 }));
    assert.equal(st.streamText, "GPU partial", "stale reset id must not clear active stream");
    assert.deepEqual(st.streamChunks, [], "a stale reset must not refill the preview buffer");

    // Active reset clears preview buffer and disarms timer before CPU fallback streams
    handleLine(JSON.stringify({ type: "reset", id: 7 }));
    assert.equal(st.streamText, "", "reset must clear streamText");
    assert.deepEqual(st.streamChunks, [], "reset must clear streamChunks");
    assert.equal(st.streamDirty, false, "reset must clear streamDirty");
    assert.equal(st.timerRunning, false, "reset must stop streamFlushTimer");

    handleLine(JSON.stringify({ type: "delta", id: 7, delta: "CPU " }));
    handleLine(JSON.stringify({ type: "delta", id: 7, delta: "fallback" }));
    handleLine(JSON.stringify({ type: "done", id: 7, ok: true }));
    assert.equal(st.busy, false);
    assert.equal(st.streamText, "CPU fallback", "no duplicated text after mid-stream reset");
    assert.equal(st.resultText, "CPU fallback", "done fallback text matches clean retry stream");
}

// ── 5. AI3-PERF-007: WritingTools lazy WritingToolsWindow.qml + headless qs -p offscreen load ──
{
    assert.doesNotMatch(wt, /\bPanelWindow\b/, "WritingTools.qml must not parse PanelWindow eagerly");
    assert.doesNotMatch(wt, /import Quickshell\.Wayland/, "WritingTools.qml must not import Quickshell.Wayland eagerly");
    assert.match(wt, /active:\s*root\.open\s*\|\|\s*keepT\.running/);
    assert.match(wt, /source:\s*Qt\.resolvedUrl\("WritingToolsWindow\.qml"\)/);
    // AI7-Wave 7: match the real code — strip // comments first, accept the typed-cast and the plain form.
    const wtNoComments = wt.replace(/\/\/[^\n]*/g, "");
    // the window gets `wt` through an untyped helper: an `as WritingToolsWindow` cast would compile the window at startup
    assert.match(wtNoComments, /^\s*onLoaded:\s*root\.attachWindow\(item\)/m);
    assert.match(wtNoComments, /function attachWindow\(win\)\s*\{\s*win\.wt\s*=\s*root;/);
    assert.doesNotMatch(wtNoComments, /\bas\s+WritingToolsWindow\b/);
    assert.match(wtWin, /\bPanelWindow\b/);
    assert.match(wtWin, /screen:\s*root\.openScreen/);
    assert.ok(!wt.includes("Object.fromEntries") && !wtWin.includes("Object.fromEntries"), "no Object.fromEntries in Qt6 QML");
    assert.ok(!wt.includes("Process.NormalExit") && !wtWin.includes("Process.NormalExit"), "no Process.NormalExit in Quickshell QML");

    const qsCheck = spawnSync("which", ["qs"], { encoding: "utf8" });
    if (qsCheck.status === 0) {
        const td = mkdtempSync(join(tmpdir(), "ai3-w5-wt-"));
        try {
            const home = join(td, "h");
            const cfg = join(td, "c");
            const run = join(td, "r");
            mkdirSync(join(home, ".cache"), { recursive: true });
            mkdirSync(join(home, ".local/state"), { recursive: true });
            mkdirSync(cfg, { recursive: true });
            mkdirSync(run, { recursive: true, mode: 0o700 });
            for (const f of ["WritingTools.qml", "WritingToolsWindow.qml", "WritingTools.js", "ScreenGlass.qml", "SafeCapture.qml", "CaptureGate.js"]) {
                cpSync(join(ROOT, "MacShell", f), join(td, f));
            }
            cpSync(join(ROOT, "MacShell/shared"), join(td, "shared"), { recursive: true, dereference: true });
            writeFileSync(join(td, "shell.qml"), [
                "import QtQuick",
                "import Quickshell",
                "ShellRoot {",
                "    WritingTools { id: wt }",
                "    Timer {",
                "        interval: 200; running: true; repeat: false",
                "        onTriggered: { console.log('WT_LOADED:' + JSON.stringify({ open: wt.open, modes: wt.modes.length })); Qt.quit(); }",
                "    }",
                "}",
            ].join("\n"));

            const env = { ...process.env };
            delete env.WAYLAND_DISPLAY;
            delete env.DISPLAY;
            delete env.HYPRLAND_INSTANCE_SIGNATURE;
            delete env.SWAYSOCK;
            Object.assign(env, {
                HOME: home,
                XDG_CONFIG_HOME: cfg,
                XDG_CACHE_HOME: join(home, ".cache"),
                XDG_STATE_HOME: join(home, ".local/state"),
                XDG_RUNTIME_DIR: run,
                QT_QPA_PLATFORM: "offscreen",
                QT_QUICK_BACKEND: "software",
                QT_FORCE_STDERR_LOGGING: "1",
            });
            const res = spawnSync("qs", ["-p", td], { env, encoding: "utf8", timeout: 15000 });
            const out = `${res.stdout || ""}\n${res.stderr || ""}`;
            assert.equal(res.status, 0, `headless qs -p failed (rc=${res.status}):\n${out}`);
            assert.match(out, /WT_LOADED:\{"open":false,"modes":7\}/, `missing WT_LOADED marker:\n${out}`);
            assert.doesNotMatch(out, /No PanelWindow backend loaded|ERROR:|qmlscanner|TypeError|ReferenceError/,
                `unexpected QML/PanelWindow errors:\n${out}`);
        } finally {
            rmSync(td, { recursive: true, force: true });
        }
    }
}

console.log("test_ai3_wave5_qml_clients: ok");
