// Hillclimb Wave 12 (Item 546): MacLock regression tests for
// BUG-105 (resume/wallclock clock), BUG-201 (daemon double probes), BUG-202 (translated fail messages),
// BUG-203 (cover swap only on Ready), BUG-204 (type-ahead during PAM), BUG-048 (lyrics opt-in),
// LockScreen part of BUG-226 (i18n literals) and PERF-023 (83/50/250 ms timers gated while hidden/leaving).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const shell = read("MacLock/shell.qml");
const screen = read("MacLock/LockScreen.qml");

function extractFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.notEqual(start, -1, `missing function ${name}`);
    const argsEnd = src.indexOf(")", start);
    const bodyStart = src.indexOf("{", argsEnd);
    let depth = 0;
    for (let i = bodyStart; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(start, i + 1);
    }
    assert.fail(`unbalanced function ${name}`);
}

function extractTimer(src, id) {
    const start = src.indexOf(`id: ${id}`);
    assert.notEqual(start, -1, `missing timer ${id}`);
    // include the enclosing Timer block start
    const timerStart = src.lastIndexOf("Timer", start);
    const open = src.indexOf("{", start);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(timerStart, i + 1);
    }
    assert.fail(`unbalanced timer ${id}`);
}

// ── BUG-105: wallclock minute sync survives suspend/resume and NTP jumps ──
{
    const timer = extractTimer(shell, "clockTimer");
    assert.match(timer, /interval: 1000\b/, "clock timer ticks every second so resume is noticed quickly");
    assert.match(timer, /repeat: true/);
    assert.match(timer, /onTriggered: lockState\.refreshClock\(\)/);
    assert.doesNotMatch(shell, /clockTimer\.interval\s*=\s*60000/, "must not re-arm blindly across suspend");

    const fnSrc = extractFunction(shell, "refreshClock");
    let clock = new Date("2026-12-19T10:00:05Z").getTime();
    const FakeDate = class extends Date {
        constructor(v) { super(v === undefined ? clock : v); }
        static now() { return clock; }
    };
    const state = { clockMinute: -1, now: null };
    const refreshClock = new Function("Date", "state", `with (state) { return function() { return (${fnSrc}).call(state); }; }`)(FakeDate, state);
    const clockAt = () => refreshClock();
    // first tick initializes to the current wall-clock minute
    clockAt(clock);
    const createdAt = state.now;
    assert.equal(state.now.getMinutes(), 0);
    // same minute: no allocation/work
    clock += 20_000;
    clockAt(clock);
    assert.equal(state.now, createdAt, "same minute must not re-assign Date()");
    // simulated suspend: monotonic Qt timer fires one second after resume, but wall clock jumped 90 s
    clock += 90_000;
    clockAt(clock);
    assert.notEqual(state.now, createdAt, "wallclock jump must update immediately on the next tick");
    assert.equal(state.now.getMinutes(), 1);
    // backwards NTP drift across a minute boundary
    clock -= 120_000;
    clockAt(clock);
    assert.equal(state.now.getMinutes(), 59);
    assert.match(shell, /onSecureChanged:[\s\S]{0,220}lockState\.refreshClock\(\)/,
        "granting the session lock refreshes the clock immediately after resume");
}

// ── BUG-201: daemon start-up probes are not duplicated by requestLock() ──
{
    for (const id of ["wallProbe", "userProbe", "soundProbe"]) {
        const at = shell.indexOf(`id: ${id}`);
        assert.notEqual(at, -1, `missing process ${id}`);
        const block = shell.slice(at, at + 260);
        assert.match(block, /running: !root\.daemonMode/, `${id} must stay idle at daemon start-up`);
    }
}

// ── BUG-202: fail() translates its message through I18n ──
{
    const failFn = extractFunction(shell, "fail");
    assert.match(failFn, /message = I18n\.tr\(msg\)/, "fail messages must be translated before display");
    assert.doesNotMatch(failFn, /message = msg;/, "raw fail message must not reach the UI");
    const ru = new Function(read("shared/lang/ru.js").replace(/^\.pragma library/m, "") + ";return strings;")();
    for (const key of ["Incorrect password", "Authentication timed out", "Authentication error", "Trying again in a moment…"])
        assert.ok(key in ru, `missing translation key ${key}`);
}

// ── BUG-203: a failed cover URL never replaces the valid cover ──
{
    const fnSrc = extractFunction(screen, "coverTry");
    const Image = { Loading: 2, Ready: 1, Error: 3 };
    const make = () => {
        const anim = { restarts: 0, restart() { this.restarts++; } };
        return {
            coverPending: true,
            coverIdx: 0,
            coverSeed: 0,
            coverA: { source: "file:///old.jpg", status: Image.Ready },
            coverB: { source: "file:///new.jpg", status: Image.Loading },
            coverWait: { running: true, stopped: 0, stop() { this.stopped++; this.running = false; } },
            coverAnim: anim,
            bgAnim: { restarts: 0, restart() { this.restarts++; } },
        };
    };
    const run = (ls) => new Function("ls", "Image", `with (ls) { return function() { return (${fnSrc}).call(ls); }; }`)(ls, Image);
    // still loading -> no swap
    let ls = make();
    run(ls)();
    assert.equal(ls.coverIdx, 0);
    assert.equal(ls.coverPending, true);
    assert.equal(ls.coverAnim.restarts, 0);
    // bad URL -> discard the pending source, keep old cover and index untouched
    ls = make();
    ls.coverB.status = Image.Error;
    run(ls)();
    assert.equal(ls.coverIdx, 0, "Image.Error must not swap in the empty cover");
    assert.equal(ls.coverPending, false);
    assert.equal(ls.coverB.source, "", "failed pending source is cleared");
    assert.equal(ls.coverWait.running, false);
    assert.equal(ls.coverAnim.restarts, 0);
    assert.equal(ls.coverA.source, "file:///old.jpg");
    // ready -> swap
    ls = make();
    ls.coverB.status = Image.Ready;
    run(ls)();
    assert.equal(ls.coverIdx, 1);
    assert.equal(ls.coverPending, false);
    assert.equal(ls.coverAnim.restarts, 1);
    assert.equal(ls.bgAnim.restarts, 1);
}

// ── BUG-204: typing during slow PAM is buffered and survives the failed attempt ──
{
    const typeFn = extractFunction(shell, "typePass");
    const backFn = extractFunction(shell, "backspacePass");
    const failFn = extractFunction(shell, "fail");
    const state = {
        busy: true, pass: "first", queuedPass: "", message: "old", fails: 1, cooldown: false,
        authSeq: 1, I18n: { tr: (s) => `T:${s}` },
        cooldownTimer: { interval: 0, restart() {} }, msgTimer: { restart() {} },
    };
    const I18n = state.I18n;
    const bindFn = (src, name) => new Function("state", "I18n",
        `with (state) { return function(...args) { return (${extractFunction(src, name)}).apply(state, args); }; }`)(state, I18n);
    const typePass = bindFn(shell, "typePass");
    const backspacePass = bindFn(shell, "backspacePass");
    const fail = bindFn(shell, "fail");
    typePass("sec");
    typePass("ond");
    backspacePass(false);
    typePass("!");
    assert.equal(state.pass, "first", "current attempt is not corrupted while busy");
    assert.equal(state.queuedPass, "secon!");
    fail("Incorrect password");
    assert.equal(state.pass, "secon!", "keys typed during PAM become the next attempt");
    assert.equal(state.queuedPass, "");
    assert.equal(state.message, "T:Incorrect password");
    // non-busy typing still edits pass directly
    state.busy = false;
    typePass("x");
    backspacePass(true);
    assert.equal(state.pass, "");
    const keysAt = screen.indexOf("Keys.onPressed: event => {");
    assert.ok(keysAt >= 0, "Keys.onPressed handler missing");
    let depth = 0, keysEnd = -1;
    for (let i = screen.indexOf("{", keysAt); i < screen.length; i++) {
        if (screen[i] === "{") depth++;
        else if (screen[i] === "}" && --depth === 0) { keysEnd = i + 1; break; }
    }
    const keysBody = screen.slice(keysAt, keysEnd);
    assert.match(keysBody, /if \(ls\.st\.busy\)[\s\S]*?ls\.st\.typePass\(event\.text\)[\s\S]*?ls\.st\.backspacePass\(/,
        "LockScreen must buffer typing while busy (Escape still cancels)");
}

// ── BUG-048: online lyrics are opt-in; no subprocess without the setting ──
{
    assert.match(shell, /property bool lyricsOnline: false/, "lyrics network opt-in defaults to off");
    assert.match(shell, /lockState\.lyricsOnline = data\.lyricsOnline === true/);
    const fetchLyrics = extractFunction(screen, "fetchLyrics");
    assert.match(fetchLyrics, /if \(ls\.st\.lyricsOnline !== true\)[\s\S]*?lyrStatus = "disabled"[\s\S]*?return;/,
        "fetchLyrics must bail out before spawning the network script when not opted in");
    const gateAt = fetchLyrics.indexOf("lyricsOnline !== true");
    const spawnAt = fetchLyrics.indexOf("lyrProc.running = true");
    assert.ok(gateAt >= 0 && spawnAt > gateAt, "opt-in check comes before the lyrics process starts");
    const readme = read("MacLock/README.md");
    assert.match(readme, /Online lyrics are opt-in/);
    assert.match(readme, /music\.163\.com/);
    assert.match(readme, /lrclib\.net/);
}

// ── BUG-226 (LockScreen part): user-visible literals go through I18n.tr ──
{
    for (const s of [
        'I18n.tr("Stopwatch")', 'I18n.tr("Timer")', 'I18n.tr("Alarm")', 'I18n.tr("Done")',
        'I18n.tr("now")', 'I18n.tr("m ago")', 'I18n.tr(parent.modelData)',
        'I18n.tr("Lyrics are unavailable right now")', 'I18n.tr("No lyrics for this song")',
        'I18n.tr("Online lyrics are off")',
    ]) assert.ok(screen.includes(s), `LockScreen missing ${s}`);
    assert.doesNotMatch(screen, /text:\s*parent\.modelData;/, "ringing button labels must be translated");
    assert.doesNotMatch(screen, /\?\s*"Lyrics are unavailable right now"\s*:\s*"No lyrics for this song"/,
        "lyrics status labels must be translated");
}

// ── PERF-023: 83/50/250 ms timers only run while visible and (where relevant) animating ──
{
    assert.match(screen, /readonly property bool onScreen: ls\.visible && ls\.isPrimary && ls\.shown && !ls\.leaving/);
    const t83 = screen.slice(screen.indexOf("interval: 83") - 60, screen.indexOf("interval: 83") + 400);
    assert.match(t83, /running: ls\.onScreen && \(wallVideo\.active \|\| canvasBgLoader\.active\) && ls\.glassChainActive && !ls\.leaving/,
        "83 ms glass refresh timer gated on onScreen + active video + glass chain + not leaving");

    // R6-WAVE4: pointer light no longer polls clock.mapToItem at 12.5 Hz while the cursor is idle
    assert.match(screen, /HoverHandler\s*\{\s*id:\s*lightHover[\s\S]{0,220}?onPointChanged:\s*ls\.updateLight\(\)/,
        "lightHover must react to onPointChanged instead of a periodic timer");
    assert.doesNotMatch(screen, /interval:\s*80;\s*repeat:\s*true;\s*running:\s*lightHover/,
        "no 80 ms lightHover timer may remain (idle wakeup over the clock)");
    const lightFn = extractFunction(screen, "updateLight");
    assert.match(lightFn, /clock\.mapToItem\(ls,/,
        "updateLight must compute the clock position from the cached handler point on change only");
    assert.match(screen, /interval: 250; repeat: true; running: ls\.onScreen && ls\.liveKind !== ""/,
        "250 ms live timer must stop while hidden/leaving");
    assert.match(screen, /running: \(ls\.lyricsMode \|\| ls\.lyrT > 0\.01\) && ls\.posPlaying && ls\.onScreen && ls\.lyrStatus === "synced"/,
        "50 ms lyric position timer gated on onScreen and synced lyrics");
}

console.log("ok - hillclimb wave12 MacLock regressions (BUG-048/105/201-204/226, PERF-023)");
