// Item 791: Spotlight copy/paste order, clipboard hits, search states and calculator numbers, run on the shipped code.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const DIR = process.env.MACSHELL_DIR || fileURLToPath(new URL("../MacShell/", import.meta.url));
const read = (f) => readFileSync(join(DIR, f), "utf8");
const backend = read("MacBarSpotlightBackend.qml");
const content = read("SpotlightContent.qml");

function block(src, start) {
    let i = src.indexOf("{", src.indexOf(")", start) > 0 && src.startsWith("function", start) ? src.indexOf(")", start) : start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}
const fnText = (src, name) => {
    const at = src.indexOf(`function ${name}(`);
    return at < 0 ? "" : block(src, at);
};
function handler(src, id, name) {
    const obj = src.slice(src.indexOf(`id: ${id}`));
    const at = obj.indexOf(`${name}:`) + name.length + 1;
    const line = obj.slice(at, obj.indexOf("\n", at)).trim();
    return line.endsWith("{") ? block(obj, at) : line.replace(/\s*\}$/, "");
}
const tests = [];
const test = (name, run) => tests.push([name, run]);

// ── copy then paste ──
function clipboardWorld() {
    const w = { pasted: [], notes: [], runs: [], later: [], pasteFn: null };
    const names = ["clipPick", "emojiPick", "pasteSoon", "copyThenPaste", "copyStart", "copyDone", "pasteIfReady"];
    const bar = {
        clipAutoPaste: true, activeAppId: "kate", emojiRecent: [], pasteFn: null,
        keys: () => () => w.pasted.push(w.runs.filter((r) => r.done).map((r) => r.tag).at(-1)),
        sh: (c) => w.runs.push({ argv: ["sh", "-c", c] }),
    };
    const timer = { running: false, restart() { this.running = true; }, stop() { this.running = false; } };
    const proc = { command: [], set running(v) { if (v) w.runs.push({ argv: this.command.slice() }); } };
    const qs = { execDetached: (a) => (a[0] === "notify-send" ? w.notes : w.runs).push(a[0] === "notify-send" ? a : { argv: a }) };
    const api = new Function("barCtx", "pasteTimer", "copyProc", "Quickshell", "Qt", "I18n", "appKind",
        `var copyNext = null, copyBusy = false;
         ${names.map((n) => fnText(backend, n)).join("\n")}
         return { clipPick, emojiPick, tick: function () { ${handler(backend, "pasteTimer", "onTriggered")} },
                  exit: typeof copyDone === "function" ? copyDone : function () {} };`)(
        bar, timer, proc, qs, { callLater: (f) => w.later.push(f) }, { tr: (s) => s }, () => "");
    return Object.assign(w, api, {
        fire() { timer.running = false; api.tick(); },
        finish(tag, ok = true) { Object.assign(w.runs.find((r) => !r.done), { done: true, tag }); api.exit(ok); w.later.splice(0).forEach((f) => f()); },
    });
}
test("a slow copy is pasted only once it is on the clipboard", () => {
    const w = clipboardWorld();
    w.clipPick({ id: "7" }, true);
    w.fire();
    assert.deepEqual(w.pasted, [], "pasted while the copy was still running");
    w.finish("7");
    assert.deepEqual(w.pasted, ["7"]);
});
test("a fast copy still waits for the focus delay", () => {
    const w = clipboardWorld();
    w.emojiPick(["😀"], true);
    w.finish("emoji");
    assert.deepEqual(w.pasted, []);
    w.fire();
    assert.deepEqual(w.pasted, ["emoji"]);
});
test("the last pick wins and is pasted once", () => {
    const w = clipboardWorld();
    w.clipPick({ id: "1" }, true);
    w.clipPick({ id: "2" }, true);
    w.clipPick({ id: "3" }, true);
    w.fire();
    w.finish("1");
    assert.deepEqual(w.pasted, []);
    w.finish("3");
    assert.deepEqual(w.pasted, ["3"]);
    assert.equal(w.runs.length, 2);
    assert.equal(w.runs[1].argv.at(-1), "3");
});
test("a failed copy is reported and pastes nothing", () => {
    const w = clipboardWorld();
    w.clipPick({ id: "9" }, true);
    w.finish("9", false);
    w.fire();
    assert.deepEqual(w.pasted, []);
    assert.equal(w.notes.length, 1);
});

// ── the clipboard command itself, with stub programs ──
function runClip(id) {
    const w = clipboardWorld();
    w.clipPick({ id }, false);
    const dir = mkdtempSync(join(tmpdir(), "r13a-"));
    try {
        const entry = "Zeile eins ä\n" + "x".repeat(480) + "\nEnde\n";
        writeFileSync(join(dir, "entry"), entry);
        writeFileSync(join(dir, "clipboard"), "vorher");
        const stub = (name, body) => { writeFileSync(join(dir, name), `#!/bin/sh\n${body}\n`); chmodSync(join(dir, name), 0o755); };
        stub("cliphist", `[ "$2" = 42 ] && exec cat "${dir}/entry"; echo "not found" >&2; exit 1`);
        stub("wl-copy", `cat > "${dir}/clipboard"`);
        const [cmd, ...args] = w.runs[0].argv;
        const r = spawnSync(cmd, args, { env: { PATH: `${dir}:${process.env.PATH}`, XDG_RUNTIME_DIR: dir } });
        return { status: r.status, clipboard: readFileSync(join(dir, "clipboard"), "utf8"), entry,
                 left: readdirSync(dir).filter((f) => f.startsWith("tmp.")) };
    } finally { rmSync(dir, { recursive: true, force: true }); }
}
test("a picked clipboard entry arrives byte for byte", () => {
    const r = runClip("42");
    assert.equal(r.status, 0);
    assert.equal(r.clipboard, r.entry);
    assert.deepEqual(r.left, []);
});
test("a deleted clipboard entry leaves the clipboard alone", () => {
    const r = runClip("999999999");
    assert.notEqual(r.status, 0);
    assert.equal(r.clipboard, "vorher");
    assert.deepEqual(r.left, []);
});
test("a semantic clipboard hit copies the whole entry", () => {
    const picks = [], exec = [];
    const run = new Function("sc", "Quickshell", `return (${fnText(content, "semanticRun")});`)(
        { bar: { clipPick: (en, paste) => picks.push([String(en.id), paste]) } }, { execDetached: (a) => exec.push(a) });
    run({ id: "clip:42", kind: "clipboard", title: "gekürzt…" })();
    assert.deepEqual([picks, exec], [[["42", false]], []]);
    run({ id: "note:1", kind: "note", title: "Titel" })();
    assert.deepEqual(exec, [["wl-copy", "--", "Titel"]]);
});

// ── semantic scope states ──
function semanticRow(state) {
    const spotContent = Object.assign({ semResultsFor: "", semFailedFor: "", semanticItems: () => [] }, state);
    return new Function("barCtx", "I18n", `return (${fnText(backend, "scopedItems")});`)({ spotContent }, { tr: (s) => s })("alte rechnung", "semantic")[0].title;
}
test("the semantic scope ends its search message", () => {
    assert.equal(semanticRow({}), "Searching semantically…");
    assert.equal(semanticRow({ semResultsFor: "alte rech" }), "Searching semantically…");
    assert.equal(semanticRow({ semResultsFor: "alte rechnung" }), "No Results");
    assert.equal(semanticRow({ semFailedFor: "alte rechnung" }), "Semantic search unavailable");
});

test("the semantic client is retried a minute after its fallback", () => {
    const query = (state, running, now) => {
        const sc = Object.assign({ semQuery: "rechnung", semUseClient: false, semClientFailCount: 2, semFallbackMs: 100000 }, state);
        new Function("sc", "clientIdleTimer", "semProc", "Date", `(${fnText(content, "dispatchSemanticQuery")})()`)(
            sc, { restart() {} }, { running }, { now: () => now });
        return [sc.semUseClient, sc.semClientFailCount];
    };
    assert.deepEqual(query({}, false, 130000), [false, 2]);
    assert.deepEqual(query({}, true, 170000), [false, 2]);
    assert.deepEqual(query({}, false, 170000), [true, 0]);
});

// ── Shell AI: a question right after a timeout ──
test("a question asked while the timed-out client is still ending gets answered", () => {
    const sent = [], later = [];
    let alive = true;
    const sc = { asking: true, activeReqId: 1, askQ: "alt", clientReady: true, clientStopping: false, pendingClientMsgs: [],
                 crashCooldownUntil: 0, crashBackoffMs: 500, clearStream() {} };
    // like Quickshell's Process: `running` stays true until the process has really exited
    const aiClient = { get running() { return alive; }, set running(v) { if (v) alive = true; }, write: (s) => sent.push(JSON.parse(s)) };
    const world = new Proxy({ sc, aiClient, askTimeout: { stop() {} }, I18n: { tr: (s) => s }, Qt: { callLater: (f) => later.push(f) },
                              Date, JSON, String, Number }, {
        has: () => true,
        get: (t, k) => (k === Symbol.unscopables ? undefined : k in t ? t[k] : k in sc ? sc[k] : globalThis[k]),
        set: (t, k, v) => { sc[k] = v; return true; },
    });
    const fns = ["sendClient", "queueClientMsg", "flushClientMsgs", "handleClientLine", "stopClient"].filter((n) => fnText(content, n));
    for (const n of fns) sc[n] = new Function("world", `with (world) { return (${fnText(content, n)}); }`)(world);
    new Function("world", `with (world) { (function () ${handler(content, "askTimeout", "onTriggered")})(); }`)(world);
    assert.equal(sc.reply.ok, false);
    sc.asking = true; sc.activeReqId = 2;
    sc.sendClient({ op: "ask", id: 2, q: "neu" });
    assert.deepEqual(sent, [], "written to the process that is being stopped");
    alive = false;
    new Function("world", `with (world) { return (${handler(content, "aiClient", "onExited").trim()}); }`)(world)(15);
    later.splice(0).forEach((f) => f());
    assert.equal(alive, true, "client restarted");
    assert.equal(sc.asking, true, "the new question is still open");
    sc.handleClientLine('{"type":"ready"}');
    assert.deepEqual(sent.map((m) => m.id), [2]);
});

test("\"remind …\" says that it only saves a note", () => {
    const at = backend.indexOf('qa.kind === "remind"');
    const row = backend.slice(at, backend.indexOf('qa.kind === "focus"', at));
    assert.ok(row.includes('I18n.tr("Save as Note")') && row.includes("reminders.txt"));
    assert.ok(!/Create Reminder|Reminder Saved/.test(row));
    const de = new Function(`${readFileSync(new URL("../shared/lang/de.js", import.meta.url), "utf8").replace(".pragma library", "")}\nreturn strings;`)();
    assert.equal(de["Save as Note"], "Als Notiz speichern");
});

let failed = 0;
for (const [name, run] of tests) {
    try { run(); console.log(`ok   ${name}`); }
    catch (e) { failed++; console.log(`FAIL ${name}: ${String(e.message).split("\n")[0]}`); }
}
process.exit(failed ? 1 : 0);
