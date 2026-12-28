// Hillclimb Wave 10 (Item 546): ClockApp ring queue (BUG-158), PolkitAuth single sudo call (BUG-104),
// unprivileged restart-shell (BUG-169). The real QML function bodies run here against mocks of the objects they touch.
// The process-group sandbox (BUG-101), the kill-0 gate, the atomic save (BUG-029) and the ring paint rate (PERF-116)
// live in test_hillclimb_wave10_clock_polkit.py.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

// Body of the brace block that opens at the first "{" after `marker`.
function blockAfter(src, marker) {
    const at = src.indexOf(marker);
    assert.notEqual(at, -1, `missing ${marker}`);
    const open = src.indexOf("{", at + marker.length - 1);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open + 1, i);
    }
    throw new Error(`unbalanced block after ${marker}`);
}
function fnArgs(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing function ${name}`);
    return src.slice(at + `function ${name}(`.length, src.indexOf(")", at)).split(",").map((s) => s.trim()).filter(Boolean);
}
// Binds a QML function body to ctx: free names (properties, ids, other functions) resolve on ctx, like QML scope.
function bindFn(ctx, src, name) {
    const body = blockAfter(src, `function ${name}(`);
    ctx[name] = new Function("ctx", `return function (${fnArgs(src, name).join(",")}) { with (ctx) { ${body} } };`)(ctx);
}
function bindHandler(ctx, body, args) {
    return new Function("ctx", `return function (${args.join(",")}) { with (ctx) { ${body} } };`)(ctx);
}
// Quickshell Process: running = false sends SIGTERM, running = true starts it (or restarts it once the old one exited).
function fakeProcess() {
    return {
        command: [], starts: 0, terms: 0, _r: false,
        get running() { return this._r; },
        set running(v) { if (v) { this.starts++; this._r = true; } else { if (this._r) this.terms++; this._r = false; } },
    };
}
const fakeTimer = () => ({ restarts: 0, stops: 0, restart() { this.restarts++; }, stop() { this.stops++; } });

// ── BUG-158: two concurrent rings queue by source; each is stopped on its own ──
{
    const src = read("MacShell/ClockApp.qml");
    const ctx = {
        ringing: null, ringQueue: [], snoozes: [], saves: 0, soundDir: "/snd",
        ringProc: fakeProcess(), ringLimit: fakeTimer(),
        save() { this.saves++; },
    };
    for (const f of ["ring", "setRings", "stopRing", "snooze"]) bindFn(ctx, src, f);

    ctx.ring({ key: "timer", kind: "timer", label: "Tea", time: "05:00" });
    assert.equal(ctx.ringing.key, "timer");
    assert.equal(ctx.ringProc.starts, 1);
    assert.equal(ctx.ringProc.command.at(-1), "/snd/timer.wav");

    // an alarm while the timer still rings: queued, the banner and the sound stay on the timer
    ctx.ring({ key: "alarm:a1", kind: "alarm", label: "Wake", time: "07:00" });
    assert.equal(ctx.ringQueue.length, 2, "the second ring must queue, not overwrite");
    assert.equal(ctx.ringing.key, "timer", "the ring on the banner must not be replaced");
    assert.equal(ctx.ringProc.starts, 1, "a queued ring must not restart the sound");
    assert.equal(ctx.ringProc.terms, 0);

    // the same source ringing again replaces its own entry
    ctx.ring({ key: "alarm:a1", kind: "alarm", label: "Wake", time: "07:00" });
    assert.equal(ctx.ringQueue.length, 2, "one entry per source key");

    // Stop ends only the timer; the alarm takes the banner with its own sound and its own 5-minute limit
    const limitBefore = ctx.ringLimit.restarts;
    ctx.stopRing();
    assert.equal(ctx.ringing.key, "alarm:a1", "stopping the first ring must leave the second ringing");
    assert.equal(ctx.ringProc.command.at(-1), "/snd/alarm.wav");
    assert.equal(ctx.ringProc.terms, 1);
    assert.equal(ctx.ringProc.starts, 2);
    assert.ok(ctx.ringProc.running);
    assert.equal(ctx.ringLimit.restarts, limitBefore + 1);

    // Snooze keeps the source key, so the snoozed alarm re-rings as the same entry
    ctx.snooze();
    assert.equal(ctx.snoozes.length, 1);
    assert.equal(ctx.snoozes[0].key, "alarm:a1");
    assert.equal(ctx.ringing, null);
    assert.deepEqual(ctx.ringQueue, []);
    assert.equal(ctx.ringProc.running, false, "the sound must stop with the last ring");
    assert.ok(ctx.ringLimit.stops >= 1);
    ctx.stopRing();                                    // nothing ringing: a no-op
    assert.equal(ctx.ringProc.terms, 2);

    // two alarms of the same kind: stopping the first keeps the sound (no restart), the banner moves on
    ctx.ring({ key: "alarm:a1", kind: "alarm", label: "One", time: "07:00" });
    ctx.ring({ key: "alarm:a2", kind: "alarm", label: "Two", time: "07:00" });
    const s0 = ctx.ringProc.starts;
    ctx.stopRing();
    assert.equal(ctx.ringing.label, "Two");
    assert.equal(ctx.ringProc.starts, s0, "same sound: the loop keeps playing");

    // every ring source in check() carries a key
    const check = blockAfter(src, "function check(");
    for (const m of check.matchAll(/ring\(\{([^}]*)\}\)/g)) assert.match(m[1], /\bkey:/, `ring() without a source key: ${m[0]}`);
}

// ── BUG-104: one sudo call; a failing command is not a wrong password ──
{
    const pk = read("MacShell/PolkitAuth.qml");
    const ctx = {
        busy: false, backoff: false, commandBlocked: false, errorText: "", authSeq: 7,
        pendingArgv: ["systemctl", "restart", "greetd"],
        authProc: { running: false, command: [], stdinEnabled: false, pw: "", runSeq: 0, failedSeq: -1, failedCode: 0, hasCommand: false, failedExec: false },
        authTimeout: fakeTimer(),
        allowedCommands: { systemctl: true },
        I18n: { tr: (s) => s },
        failures: 0, closed: 0, resets: 0,
        noteActivity() {}, noteAuthFailure() { this.failures++; }, resetAttempts() { this.resets++; }, close() { this.closed++; },
    };
    ctx.root = ctx;
    for (const f of ["commandBase", "commandAllowed", "submitPassword", "classifySudoError", "authRejected"]) bindFn(ctx, pk, f);

    ctx.submitPassword("s3cret pw");
    assert.deepEqual(ctx.authProc.command, ["/usr/bin/sudo", "-k", "-S", "--", "systemctl", "restart", "greetd"],
        "password check and command must be one sudo call");
    assert.ok(!ctx.authProc.command.some((a) => a.includes("s3cret")), "the password must never reach argv");
    assert.equal(ctx.authProc.pw, "s3cret pw");
    assert.equal(ctx.authProc.stdinEnabled, true);
    assert.equal(ctx.authProc.running, true);

    // the onExited handler of the auth process, run with the exact stderr sudo 1.9 prints (captured in a container)
    const authBlock = pk.slice(pk.indexOf("id: authProc"));
    const exitedBody = blockAfter(authBlock, "onExited: (code, status) => {");
    const p = ctx.authProc;
    const pctx = Object.assign(Object.create(ctx), { root: ctx });
    // authProc's own properties resolve first inside its handler, then root's
    const scope = new Proxy({}, {
        has: (_, k) => k in p || k in pctx,
        get: (_, k) => (k in p ? p[k] : pctx[k]),
        set: (_, k, v) => { if (k in p) p[k] = v; else ctx[k] = v; return true; },
    });
    const onExited = bindHandler(scope, exitedBody, ["code", "status"]);
    const run = (code, stderr, hasCommand = true) => {
        Object.assign(p, { runSeq: ctx.authSeq, hasCommand, running: false });
        scope.authErr = { text: stderr };
        ctx.busy = true; ctx.errorText = ""; ctx.failures = 0; ctx.closed = 0; ctx.resets = 0;
        onExited(code, 0);
    };
    run(0, "[sudo] password for tester: ");
    assert.equal(ctx.closed, 1, "correct password + command rc 0 closes the prompt");
    assert.equal(ctx.resets, 1);
    assert.equal(ctx.busy, false);

    run(1, "[sudo] password for tester: Sorry, try again.\n[sudo] password for tester: \nsudo: no password was provided\nsudo: 1 incorrect password attempt\n");
    assert.equal(ctx.failures, 1, "a wrong password trips the brute-force brake");
    assert.match(ctx.errorText, /Incorrect password/);
    assert.equal(ctx.closed, 0);

    run(1, "[sudo] password for tester: ");
    assert.equal(ctx.failures, 0, "a command that ran and failed is not a password failure");
    assert.match(ctx.errorText, /Command failed \(exit 1\)/);

    run(1, "[sudo] password for tester: sudo: nosuchbin: command not found\n");
    assert.equal(ctx.failures, 0);
    assert.match(ctx.errorText, /command not found/);

    run(1, "[sudo] password for tester: tester is not in the sudoers file.\n");
    assert.equal(ctx.failures, 1);
    assert.match(ctx.errorText, /not authorized/);

    run(1, "[sudo] password for tester: Sorry, try again.\nsudo: 1 incorrect password attempt\n", false);
    assert.equal(ctx.failures, 1, "without a command every failure is the password check");

    // the 30 s limit ends only the password phase: sudo alone = still authenticating, sudo + child = command runs
    const probeBody = blockAfter(pk.slice(pk.indexOf("id: phaseProbe")), "onExited: (code, status) => {");
    const probe = (out) => {
        Object.assign(p, { running: true, runSeq: ctx.authSeq, pw: "" });
        ctx.busy = true; ctx.errorText = "";
        const sc = Object.assign(Object.create(ctx), { runSeq: ctx.authSeq, probeOut: { text: out }, root: ctx });
        bindHandler(sc, probeBody, ["code", "status"])(0, 0);
        return { killed: !p.running, error: ctx.errorText };
    };
    assert.deepEqual(probe("sudo\n"), { killed: true, error: "Authentication timed out." });
    assert.deepEqual(probe("sudo\npacman\n"), { killed: false, error: "" }, "a running privileged command must never be killed");
    assert.deepEqual(probe("pacman\n"), { killed: false, error: "" }, "sudo exec'd the command in place");
    assert.deepEqual(probe(""), { killed: false, error: "" }, "ps failed: never kill blindly");
}

// ── BUG-169: restart-shell is not a sudo action ──
{
    const pk = read("MacShell/PolkitAuth.qml");
    const m = /readonly property var allowedActions:\s*\(\{([\s\S]*?)\}\)\n/.exec(pk);
    assert.ok(m, "allowedActions table not found");
    const actions = new Function("I18n", `return ({${m[1]}});`)({ tr: (s) => s });
    for (const [id, a] of Object.entries(actions)) {
        if (a.argv) assert.ok(!a.argv.includes("--user"), `${id}: root's systemctl --user never reaches the user's manager`);
    }
    assert.equal(actions["restart-shell"].argv, undefined, "restart-shell must not run under sudo");

    const ctx = {
        allowedActions: actions, I18n: { tr: (s) => s }, authSeq: 0, reloads: [], prompts: [], closes: 0,
        Quickshell: { reload(hard) { ctx.reloads.push(hard); } },
        close() { this.closes++; }, prompt(msg, cmd, action) { this.prompts.push([msg, cmd, action]); },
        abortAuth() {}, maybeDecay() {},
    };
    bindFn(ctx, pk, "promptAction");
    ctx.promptAction("restart-shell", "");
    assert.deepEqual(ctx.reloads, [true], "restart-shell reloads the shell itself");
    assert.deepEqual(ctx.prompts, [], "no password prompt for an unprivileged restart");
    ctx.promptAction("restart-greetd", "");
    assert.deepEqual(ctx.prompts[0][1], ["systemctl", "restart", "greetd"]);
}

console.log("ok: wave 10 ClockApp ring queue + PolkitAuth single sudo call + unprivileged restart-shell");
