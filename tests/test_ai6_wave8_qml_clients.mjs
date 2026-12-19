// Item 557 AI6-Wave 8: QML/JS AI client hygiene regression tests.
// Covers NotifAi.qml IPC payload caps + crash-loop circuit breaker, ScreenshotSearch daemon-eventing
// fallback gating, and the module-scope regex hoist in ShellAiFastPath.js (10k parse benchmark).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { performance } from "node:perf_hooks";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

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

function makeScope(src, fnNames, env) {
    const fns = fnNames.map(n => qmlFunction(src, n)).join("\n");
    return new Function("env", `with (env) { ${fns}\n return { ${fnNames.join(", ")} }; }`)(env);
}

const notif = read("MacShell/NotifAi.qml");
const shot = read("MacShell/ScreenshotSearch.qml");
const fastPathSrc = read("MacShell/ShellAiFastPath.js").replace(/^\s*\.pragma\s+library\s*/m, "");

// ── 1. NotifAi.qml payload caps: summarize <= 12 items, triage summary <= 300 / body <= 600 chars ──
{
    const sent = [];
    const env = {
        maxSummaryItems: 12,
        maxTriageSummaryChars: 300,
        maxTriageBodyChars: 600,
        request(op, payload, cb) { sent.push({ op, payload, cb }); return 1; },
    };
    const { summarize, triage } = makeScope(notif, ["summarize", "triage"], env);

    const items = Array.from({ length: 25 }, (_, i) => ({ summary: `sum ${i}`, body: `body ${i}` }));
    summarize({ app: "Mail", items }, "de", () => {});
    assert.equal(sent.length, 1);
    assert.equal(sent[0].op, "summary");
    assert.equal(sent[0].payload.items.length, 12, "summarize must cap at 12 items");
    assert.deepEqual(sent[0].payload.items[0], { summary: "sum 0", body: "body 0" });
    assert.deepEqual(sent[0].payload.items[11], { summary: "sum 11", body: "body 11" });

    // Short input stays intact
    summarize({ app: "Chat", items: items.slice(0, 3) }, "", () => {});
    assert.equal(sent[1].payload.items.length, 3);
    assert.equal(sent[1].payload.lang, "");

    const longSummary = "S".repeat(500);
    const longBody = "B".repeat(1200);
    triage({ app: "CapTest", summary: longSummary, body: longBody }, () => {});
    assert.equal(sent[2].op, "triage");
    assert.equal(sent[2].payload.app, "CapTest");
    assert.ok(sent[2].payload.summary.length <= 300, "triage summary must cap at 300 chars");
    assert.equal(sent[2].payload.summary, "S".repeat(300));
    assert.ok(sent[2].payload.body.length <= 600, "triage body must cap at 600 chars");
    assert.equal(sent[2].payload.body, "B".repeat(600));

    // Short triage payload unchanged
    triage({ app: "Small", summary: "kurz", body: "wenig" }, () => {});
    assert.deepEqual(
        { app: sent[3].payload.app, summary: sent[3].payload.summary, body: sent[3].payload.body },
        { app: "Small", summary: "kurz", body: "wenig" },
    );
}

// ── 2. NotifAi.qml crash-loop circuit breaker: unexpected exit keeps counter, exponential backoff + cooldown ──
{
    const env = {
        aiEnabled: true, wantClient: true, clientReady: false, starting: false, stopping: false,
        pending: new Map(), pendingCount: 0, pendingTs: [], sendQueue: [],
        reqSeq: 0, restartBackoffMs: 250, restartAttempts: 0, maxRestartAttempts: 2,
        maxCrashBackoffMs: 30000, crashCooldownUntil: 0,
        aiClient: { running: false },
        flushQueue() {},
        restartTimer: {
            interval: 250, stops: 0, restarts: 0,
            stop() { this.stops++; },
            restart() { this.restarts++; },
        },
    };
    const { handleClientExit, ensureClient, handleLine } =
        makeScope(notif, ["handleClientExit", "ensureClient", "handleLine"], env);

    // First unexpected exit (pre-ready): does NOT reset restartAttempts, arms cooldown, drains queue
    const cb1 = [];
    env.sendQueue = [{ id: 1, op: "triage" }];
    env.pending = new Map([["1", { cb: (r) => cb1.push(r), ts: Date.now() }]]);
    env.pendingCount = 1;
    const before1 = Date.now();
    handleClientExit(false);
    assert.equal(env.restartAttempts, 1, "unexpected exit must not reset restartAttempts to 0");
    assert.equal(env.restartTimer.restarts, 0, "unexpected exit must not immediately re-fork");
    assert.equal(env.sendQueue.length, 0);
    assert.deepEqual(cb1, [{ ok: false, error: "exited" }]);
    const cd1 = env.crashCooldownUntil - before1;
    assert.ok(cd1 >= 200 && cd1 <= 600, `first crash cooldown should be ~250 ms, got ${cd1}`);

    // During cooldown ensureClient refuses to restart the client process
    ensureClient();
    assert.equal(env.aiClient.running, false, "ensureClient must respect crash cooldown");
    assert.equal(env.starting, false);

    // After cooldown expires, a new attempt is allowed (half-open)
    env.crashCooldownUntil = Date.now() - 1;
    ensureClient();
    assert.equal(env.aiClient.running, true, "ensureClient must allow retry after cooldown");
    assert.equal(env.starting, true);

    // Second immediate crash doubles the backoff and still counts attempts
    env.aiClient.running = false;
    const before2 = Date.now();
    handleClientExit(false);
    assert.equal(env.restartAttempts, 2);
    const cd2 = env.crashCooldownUntil - before2;
    assert.ok(cd2 >= 450 && cd2 <= 900, `second crash cooldown should be ~500 ms, got ${cd2}`);
    assert.ok(cd2 > cd1, "backoff must grow exponentially");

    // Third crash keeps growing (4x base)
    env.aiClient.running = false;
    const before3 = Date.now();
    handleClientExit(false);
    assert.equal(env.restartAttempts, 3);
    const cd3 = env.crashCooldownUntil - before3;
    assert.ok(cd3 >= 950 && cd3 <= 1900, `third crash cooldown should be ~1000 ms, got ${cd3}`);
    assert.ok(cd3 > cd2);

    // A successful ready resets the breaker completely
    handleLine(JSON.stringify({ type: "ready" }));
    assert.equal(env.clientReady, true);
    assert.equal(env.restartAttempts, 0, "ready must reset restartAttempts");
    assert.equal(env.crashCooldownUntil, 0, "ready must clear crash cooldown");

    // Explicit stopClient resets attempts/cooldown too
    const stopEnv = {
        wantClient: true, sendQueue: [{ id: 9 }], pendingTs: [{ id: "9", ts: 1 }],
        pending: new Map(), pendingCount: 0, clientReady: true, starting: false, stopping: false,
        aiClient: { running: true }, restartTimer: { stop() {} },
        restartAttempts: 3, crashCooldownUntil: Date.now() + 5000,
    };
    const stopScope = makeScope(notif, ["stopClient"], stopEnv);
    stopScope.stopClient();
    assert.equal(stopEnv.restartAttempts, 0);
    assert.equal(stopEnv.crashCooldownUntil, 0);
    assert.equal(stopEnv.aiClient.running, false);
}

// ── 3. ScreenshotSearch.qml: inotifywait only as fallback when daemon eventing is unavailable ──
{
    assert.match(shot, /property bool daemonEventing:\s*false/);
    assert.match(shot, /property bool daemonProbePending:\s*false/);
    assert.match(shot, /readonly property bool watchActive:[^\n]*!root\.daemonEventing[^\n]*!root\.daemonProbePending/);
    assert.match(shot, /stdout: SplitParser \{ onRead: line => root\.handleDaemonProbe\(line\) \}/);
    assert.match(shot, /if \(root\.daemonEventing\) root\.watchWanted = false/);
    assert.match(shot, /-S "\$p"/, "daemon probe must test the daemon socket");
    // Existing orphan-safe watcher script stays intact as the fallback path
    assert.match(shot, /setpriv --pdeathsig TERM -- inotifywait/);
}

// ── 4. ShellAiFastPath.js: regexes hoisted to module scope + 10k parse() < 20 ms ──
{
    const parseBody = qmlFunction(fastPathSrc, "parse");
    assert.doesNotMatch(parseBody, /\bvar SLOT_ARTICLES\b/, "SLOT_ARTICLES must be hoisted out of parse()");
    assert.doesNotMatch(parseBody, /\bvar SLOT_BAD_START\b/);
    assert.doesNotMatch(parseBody, /\bvar QUESTION_WORDS\b/);
    assert.doesNotMatch(parseBody, /\bvar BLOCKED_APP\b/);
    assert.doesNotMatch(parseBody, /\bvar BLOCKED_WORD\b/);
    for (const name of ["SLOT_ARTICLES", "SLOT_BAD_START", "QUESTION_WORDS", "BLOCKED_APP", "BLOCKED_WORD"]) {
        assert.match(fastPathSrc, new RegExp(`^var ${name} = /`, "m"), `${name} must be module-scoped`);
    }

    const { parse } = new Function(`${fastPathSrc}\nreturn { parse };`)();
    const queries = [
        "Lautstärke auf 40%", "Mach lauter", "stumm", "dark mode", "DND an",
        "Bluetooth an", "WLAN aus", "Timer 5 min", "öffne Firefox",
        "fokussiere Terminal", "Was ist Dark Mode?", "Bluetooth mit AirPods verbinden",
    ];
    // Correctness spot checks
    assert.deepEqual(parse("Lautstärke auf 40%"), { tool: "set_volume", args: { percent: 40 } });
    assert.deepEqual(parse("öffne Firefox"), { tool: "open_app", args: { name: "Firefox" } });
    assert.deepEqual(parse("fokussiere Terminal"), { tool: "focus_window", args: { query: "Terminal" } });
    assert.equal(parse("Was ist Dark Mode?"), null);
    assert.equal(parse("Mach das Licht an"), null);

    // Warm up JIT then measure 10k mixed parse() calls (median of 5 runs to dampen host noise)
    for (let i = 0; i < 2000; i++) parse(queries[i % queries.length]);
    const N = 10000;
    const runs = [];
    for (let r = 0; r < 5; r++) {
        const t0 = performance.now();
        for (let i = 0; i < N; i++) parse(queries[i % queries.length]);
        runs.push(performance.now() - t0);
    }
    runs.sort((a, b) => a - b);
    const elapsed = runs[2];
    console.log(`AI6-WAVE8-FASTPATH: ${N} parse() calls median=${elapsed.toFixed(2)} ms min=${runs[0].toFixed(2)} ms`);
    assert.ok(elapsed < 20.0, `ShellAiFastPath 10k parse() took ${elapsed.toFixed(2)} ms (budget < 20 ms)`);
}

console.log("test_ai6_wave8_qml_clients: ok");
