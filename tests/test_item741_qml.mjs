// Item 741: data loss and wrong final state in the shell's QML code (audit items 730 and 731).
// Every block runs the shipped function bodies against fakes that keep the outside effect (file, recorder, radio).
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { qmlSource } from "./qml_source.mjs";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
const hub = read("MacBarHubBackend.qml"), bar = read("MacBar.qml"), wm = read("WindowMgmt.qml");
const desk = read("Desktop.qml"), wt = read("WritingTools.qml"), spot = read("MacBarSpotlightBackend.qml");

function block(src, open) {                    // text from `open` (index of a "{") to its closing brace
    let i = open + 1;
    for (let d = 1; d > 0; i++) d += src[i] === "{" ? 1 : src[i] === "}" ? -1 : 0;
    return src.slice(open, i);
}
function fn(src, name) {
    const m = new RegExp(`function ${name}\\(([^)]*)\\)[^{]*\\{`).exec(src);
    assert.ok(m, `function ${name} is missing`);
    return { params: m[1].split(",").map((s) => s.trim().split(":")[0]).filter(Boolean), body: block(src, m.index + m[0].length - 1) };
}
// Functions of one QML object that see each other and the object's properties by bare name, as in QML.
function scope(src, names, env) {
    const s = new Proxy(env, { has: (t, k) => typeof k === "string" && (k in t || !(k in globalThis)) });
    env.root ??= env;
    for (const n of names) {
        const { params, body } = fn(src, n);
        env[n] = new Function("__s", `with (__s) { return function (${params.join(",")}) ${body}; }`)(s);
    }
    env.__run = (code) => new Function("__s", `with (__s) { ${code} }`)(s);
    return env;
}
function objectOf(src, id) {                   // the QML object that declares `id: <id>`
    const at = src.search(new RegExp(`\\bid: ${id}\\b`));
    assert.ok(at >= 0, `id ${id} is missing`);
    return block(src, src.lastIndexOf("{", at));
}
function handler(obj, name) {                  // [params, code] of `onX: ...`
    const m = new RegExp(`${name}:\\s*(?:function\\s*)?(?:\\(([^)]*)\\)\\s*(?:=>)?\\s*|(\\w+)\\s*=>\\s*)?`).exec(obj);
    assert.ok(m, `${name} is missing`);
    const start = m.index + m[0].length;
    const code = obj[start] === "{" ? block(obj, start) : obj.slice(start, obj.slice(start).search(/\n|\s*\}/) + start);
    return [(m[1] ?? m[2] ?? "").split(",").map((s) => s.trim()).filter(Boolean), code];
}
const failures = [];
function check(name, run) { try { run(); } catch (e) { failures.push(`${name}: ${e.message}`); } }   // report every finding, not only the first
const tmp = mkdtempSync(join(tmpdir(), "macshell-i741-"));

try {
    // ── MS-1 / MS-4: screen recording: the stop timer of one recording never ends the next one ──
    check("MS-1/MS-4 recording", () => {
        const rig = () => {
            let now = 100000;
            const saved = [], timers = {};
            const timer = (id) => timers[id] = { due: 0, restart() { this.due = now + this.interval; }, stop() { this.due = 0; } };
            const procObj = objectOf(hub, "recordProc"), killObj = objectOf(hub, "recKill"), startObj = objectOf(hub, "recStartDelay");
            timer("recKill").interval = Number(/interval: (\d+)/.exec(killObj)[1]);
            timer("recStartDelay").interval = Number(/interval: (\d+)/.exec(startObj)[1]);
            const root = { recording: false, recRun: false, recGuardUntil: 0, recordFile: "", recSecs: 0, recQueued: false, recordScript: "r.sh" };
            const recorder = { file: "", get running() { return this.file !== ""; } };
            const env = {
                root, barCtx: root, ...timers, recordProc: recorder,
                Date: Object.assign(function () { return { t: now }; }, { now: () => now }),
                Qt: { formatDateTime: (d) => String(d.t) },
                I18n: { tr: (s) => s },
                Quickshell: { env: () => "/home/u", execDetached(c) { const f = c.find((a) => String(a).endsWith(".mp4")); if (f) saved.push(f); } },
            };
            root.lazyIds = { recordProc: recorder };
            scope(hub, ["toggleRecording"], env);
            root.toggleRecording = env.toggleRecording;
            const exit = () => {
                recorder.file = "";
                const [, code] = handler(procObj, "onExited");
                scope("", [], { ...env, code: 0, __proto__: null }).__run(code);
            };
            const sync = () => {
                if (root.recRun && !recorder.running) recorder.file = root.recordFile;
                else if (!root.recRun && recorder.running) exit();          // SIGTERM: this recording ends here
            };
            return {
                root, recorder, saved, toggle: env.toggleRecording, exit: () => { exit(); sync(); },
                pass(ms) {
                    for (const end = now + ms; now < end;) {
                        now += 100;
                        for (const [id, o] of [["recKill", killObj], ["recStartDelay", startObj]]) {
                            if (!timers[id].due || now < timers[id].due) continue;
                            timers[id].due = 0;
                            env.__run(handler(o, "onTriggered")[1]);
                        }
                        sync();
                    }
                },
            };
        };
        // stop, the recorder finishes after 0.2 s, a new recording starts 2 s later and must run past the 10 s mark
        let r = rig();
        r.toggle(); r.pass(2000);
        const first = r.recorder.file;
        assert.ok(first);
        r.toggle(); r.pass(200); r.exit(); r.pass(2000);
        r.toggle(); r.pass(15000);
        assert.ok(r.recorder.running && r.root.recording, "MS-1: the old stop timer ended the new recording");
        assert.notEqual(r.recorder.file, first);
        assert.deepEqual(r.saved, [first]);

        // a new start while the old recorder still writes its file: the old file is reported, then the new one records
        r = rig();
        r.toggle(); r.pass(2000);
        const a = r.recorder.file;
        r.toggle(); r.pass(2000);                                            // still finishing
        r.toggle(); r.pass(2000);
        assert.equal(r.root.recordFile, a, "MS-4: the finishing recording lost its file name");
        r.exit(); r.pass(3000);
        assert.deepEqual(r.saved, [a], "MS-4: the finished file is reported, not the one that never started");
        assert.ok(r.recorder.running && r.recorder.file !== a, "MS-4: the requested recording never started");
        r.pass(20000);
        assert.ok(r.recorder.running, "MS-4: the queued recording was ended by the old stop timer");

        // a second click takes the queued start back
        r = rig();
        r.toggle(); r.pass(2000); r.toggle(); r.pass(2000); r.toggle(); r.pass(2000); r.toggle(); r.exit(); r.pass(3000);
        assert.ok(!r.recorder.running && !r.root.recording);

        // a recorder that hangs on stop is still ended after 10 s
        r = rig();
        r.toggle(); r.pass(2000); r.toggle(); r.pass(10500);
        assert.ok(!r.recorder.running);
    });

    // ── MS-2 / MS-3: Quick Note: long notes are saved, the Spotlight note lands in the note that is shown ──
    const noteRig = (disk = {}) => {
        const home = mkdtempSync(join(tmp, "home-"));
        const notePath = join(home, ".config/macshell/quick-note.md"), oldPath = join(home, ".config/macbar/quicknote.txt");
        for (const [p, t] of [[notePath, disk.note], [oldPath, disk.old]])
            if (t !== undefined) { mkdirSync(join(p, ".."), { recursive: true }); writeFileSync(p, t); }
        const notices = [];
        const Quickshell = { execDetached(cmd) {
            if (cmd[0] === "notify-send") { notices.push(cmd); return; }
            spawnSync(cmd[0], cmd.slice(1), { env: { ...process.env, HOME: home } });      // E2BIG like execve
        } };
        const fileFor = (path, id) => ({
            path, denyWrite: false, reload() { env.load(id); },
            text() { return this.data ?? ""; },
            setText(t) {
                if (this.denyWrite) { env.fire(id, "onSaveFailed", 2); return; }
                mkdirSync(join(path, ".."), { recursive: true });
                writeFileSync(path, t);
                this.data = t;
                env.fire(id, "onSaved");
            },
        });
        const env = {
            Quickshell, FileViewError: { FileNotFound: 1, PermissionDenied: 2 }, I18n: { tr: (s) => s }, home,
            quickNoteText: "", quickNoteLoaded: false, quickNoteOpen: false, quickNoteError: "", quickNotePending: [], quickNoteModeSet: false,
            quickNoteScreen: null, focusedScreen: () => null,
            quickNoteSaveT: { running: false, restart() { this.running = true; }, stop() { this.running = false; } },
        };
        env.quickNoteFile = fileFor(notePath, "quickNoteFile");
        if (/id: oldNoteFile\b/.test(wm)) env.oldNoteFile = fileFor(oldPath, "oldNoteFile");
        env.fire = (id, name, arg) => {
            const obj = objectOf(wm, id);
            if (!obj.includes(name + ":")) return;
            const [params, code] = handler(obj, name);
            env.__run(`var ${params[0] || "__x"} = ${JSON.stringify(arg ?? null)}; ${code}`.replace(/\btext\(\)/g, `${id}.text()`));
        };
        env.load = (id, error) => {
            const f = env[id];
            if (!f) return;
            if (!error && existsSync(f.path)) { f.data = readFileSync(f.path, "utf8"); env.fire(id, "onLoaded"); }
            else env.fire(id, "onLoadFailed", error || 1);
        };
        const names = [...wm.matchAll(/^    function (\w*[qQ]uickNote\w*)\(/gm)].map((m) => m[1]);
        scope(wm, names, env);
        env.notices = notices;
        env.onDisk = () => existsSync(notePath) ? readFileSync(notePath, "utf8") : null;
        env.oldPath = oldPath;
        env.type = (t) => { env.quickNoteText = t; env.quickNoteSaveT.restart(); };
        return env;
    };
    check("MS-2 long note", () => {
        const long = "ä".repeat(150000) + " %s $(id) \"end\"";
        const n = noteRig({ note: "short" });
        n.load("quickNoteFile");
        n.type(long);
        n.flushQuickNote();
        assert.ok(n.onDisk() === long, "MS-2: a note above 128 KiB was not saved");

        // a failed save is shown and reported, the text stays, and the next save works again
        n.quickNoteFile.denyWrite = true;
        n.type("important");
        n.flushQuickNote();
        assert.notEqual(n.quickNoteError, "", "MS-2: a failed save must be visible");
        assert.equal(n.notices.length, 1, "MS-2: a failed save must also be reported when the note is already closed");
        assert.equal(n.quickNoteText, "important");
        n.quickNoteFile.denyWrite = false;
        n.saveQuickNoteNow();
        assert.equal(n.quickNoteError, "");
        assert.equal(n.onDisk(), "important");
    });
    check("MS-2 unreadable note", () => {   // a note that exists but cannot be read is never overwritten
        const n = noteRig({ note: "precious" });
        n.load("quickNoteFile", 2);
        n.type("x");
        n.flushQuickNote();
        assert.equal(n.onDisk(), "precious", "MS-2: an unreadable note was overwritten");
        assert.notEqual(n.quickNoteError, "");
    });
    const spotlightNote = (n, text, item) => {
        const src = /qa\.kind === "note"[\s\S]*?run: (\(function \(txt\)[\s\S]*?\}\)\(qa\.text\))/.exec(spot)[1];
        const openAnd = { wm: item, addQuickNote: (t) => n.appendQuickNote(t) };
        new Function("qa", "Quickshell", "barCtx", `return ${src}`)({ text }, {
            execDetached: (c) => n.root.Quickshell.execDetached(c) }, { hub: openAnd })();
    };
    check("MS-3 Spotlight note", () => {
        const n = noteRig({ note: "first line" });
        n.load("quickNoteFile");
        spotlightNote(n, "buy milk", n);
        n.flushQuickNote();
        assert.equal(n.onDisk(), "first line\nbuy milk\n", "MS-3: the Spotlight note is not in the Quick Note");
        assert.equal(n.quickNoteText, n.onDisk());
        assert.ok(n.quickNoteOpen);
        spotlightNote(n, "and bread", n);
        assert.equal(n.onDisk(), "first line\nbuy milk\nand bread\n");

        // before the note has been read, and right after login when the module does not exist yet
        const m = noteRig({ note: "kept\n" });
        spotlightNote(m, "early", null);
        assert.equal(m.onDisk(), "kept\n");
        m.load("quickNoteFile");
        assert.equal(m.onDisk(), "kept\nearly\n", "MS-3: a note added before the file was read is lost");
    });
    check("MS-3 old note file", () => {   // notes that earlier versions put into the file nobody reads come back once
        const n = noteRig({ note: "mine", old: "\nold one\n\nold two\n" });
        n.load("oldNoteFile");
        n.load("quickNoteFile");
        assert.equal(n.onDisk(), "mine\nold one\n\nold two\n", "MS-3: notes in the old file stay invisible");
        assert.ok(!existsSync(n.oldPath), "the old file is set aside");
        assert.equal(readFileSync(n.oldPath + ".imported", "utf8"), "\nold one\n\nold two\n");
    });

    // ── MS2-1: Writing Tools never offers a shortened text as a replacement ──
    check("MS2-1 Writing Tools", () => {
        const rig = (text) => {
            const sent = [];
            const env = {
                sourceText: text, instruction: "", mode: "proofread", activeId: 0, reqSeq: 0, busy: false, resultText: "", streamText: "",
                errorText: "", statusText: "", open: true, selectionId: 7, selectionSource: "", clearStream() {}, flushStream() {},
                rewriteTimeout: { restart() {}, stop() {} }, selectionTimeout: { stop() {} }, focusInstruction() {},
                I18n: { tr: (x) => x }, sendClient(o) { sent.push(o); }, client: { running: true },
            };
            const max = /readonly property int maxText: (\d+)/.exec(wt);
            if (max) { env.maxText = Number(max[1]); env.tooLongText = "too long"; }
            return Object.assign(scope(wt, ["startRewrite", "applyMode", "handleLine"], env), { sent });
        };
        const long = rig("x".repeat(9000));
        long.startRewrite();
        for (const m of long.sent) assert.equal(m.text.length, 9000, "MS2-1: the request holds a shortened text");
        assert.deepEqual(long.sent, []);
        assert.ok(!long.busy && long.errorText !== "", "MS2-1: the user must see why nothing happens");

        const whole = rig("x".repeat(8000));
        whole.startRewrite();
        assert.equal(whole.sent[0].text.length, 8000);

        const cut = rig("");
        cut.handleLine(JSON.stringify({ type: "selection", id: 7, text: "", error: "too-long", source: "primary" }));
        assert.ok(cut.sent.length === 0 && cut.errorText !== "" && !/Select text/.test(cut.errorText));
    });

    // ── MS-5: quick double toggles: one command at a time, the last wish is applied last ──
    check("MS-5 toggles", () => {
        const cases = [
            ["toggleWifi", "wifiToggleProc", [], (c) => /\b(on|off|block|unblock)\b/.exec(c.join(" "))?.[1]],
            ["toggleBt", "btToggleProc", [], (c) => /power (on|off)/.exec(c.join(" "))?.[1]],
            ["toggleAirplane", "airplaneToggleProc", [], (c) => c.join(" ")],
            ["toggleConnection", "connToggleProc", [{ name: "vpn", active: false }], (c) => c.find((x) => x === "up" || x === "down")],
        ];
        const hanging = [];
        for (const [name, proc, args, state] of cases) {
            const run = (times) => {
                const detached = [], done = [];
                const p = { running: false, command: [], seq: 0, connName: "", queue: [] };
                const timer = { restart() {}, stop() {} };
                const env = {
                    wifiOpt: -1, btOpt: -1, wifiOptSeq: 0, btOptSeq: 0, airplaneOptSeq: 0, wifiActual: false, btActual: false, airplaneOpt: -1,
                    settleWifi() {}, settleBt() {}, addWifiDone() {}, addBtDone() {},
                    connPending: [], connections: [], NetworkBackendType: { None: 0 }, refreshConnections() {}, omValues: (x) => x || [], osdQuiet() {},
                    Quickshell: { execDetached: (c) => detached.push(c) }, Bluetooth: {}, Networking: { backend: 0 },
                };
                for (const t of ["wifiOptTimer", "btOptTimer", "connPendingTimer", "connectionRefresh", "rfkillReadT"]) env[t] = timer;
                Object.defineProperty(env, "wifiOn", { get() { return this.wifiOpt === 1; }, configurable: true });
                Object.defineProperty(env, "btOn", { get() { return this.btOpt === 1; }, configurable: true });
                Object.defineProperty(env, "airplane", { get() { return this.wifiOpt === 0 && this.btOpt === 0; } });
                env[proc] = p;
                env.lazyIds = env; env.barCtx = env;
                const helpers = [name, ...["connPendingEntry"].filter((h) => hub.includes(`function ${h}(`))];
                scope(hub, helpers, env);
                if (bar.includes("function runLatest(")) scope(bar, ["runLatest", "runNext"].filter((h) => bar.includes(`function ${h}(`)), env);
                for (let i = 0; i < times; i++) env[name](...args);
                for (let i = 0; p.running && i < 10; i++) {
                    done.push(p.command);
                    p.running = false;
                    const [params, code] = handler(objectOf(bar, proc), "onExited");
                    p.__proto__ = env;
                    env.__run(`with (${proc}) { var ${params[0] || "__c"} = 0; ${code} }`);
                    const next = /onRunningChanged: (.*)/.exec(objectOf(bar, proc));
                    if (next) env.__run(next[1]);
                }
                return { done, detached, last: state(done[done.length - 1]), first: state(done[0]) };
            };
            const once = run(1), twice = run(2), thrice = run(3);
            hanging.push(...twice.done);
            assert.ok(once.last, `${name}: no target state found`);
            assert.deepEqual(twice.detached, [], `MS-5: ${name} runs a second command beside the first`);
            assert.notEqual(twice.last, once.last, `MS-5: ${name}: the second wish got lost`);
            assert.equal(thrice.last, once.last, `MS-5: ${name}: the last wish must win`);
        }
        // a command that hangs (no bluetoothd, a VPN that does not answer) must end, or the wishes after it never run
        assert.deepEqual(hanging.filter((c) => c[0] === "nmcli" && c.includes("connection") && !/^-w \d+$/.test(c.slice(1, 3).join(" "))), [], "MS-5: nmcli waits 90 s");
        const bin = mkdtempSync(join(tmp, "hang-"));
        writeFileSync(join(bin, "rfkill"), "#!/bin/sh\n", { mode: 0o755 });
        writeFileSync(join(bin, "bluetoothctl"), "#!/bin/sh\nexec sleep 30\n", { mode: 0o755 });
        const bt = hanging.filter((c) => c.join(" ").includes("bluetoothctl")).map((c) => c[2]);
        assert.ok(bt.length >= 3, "power on, power off and leaving airplane mode");
        const all = spawnSync("sh", ["-c", bt.map((c) => `(${c}) & `).join("") + "wait"],
            { timeout: 12000, env: { ...process.env, PATH: `${bin}:${process.env.PATH}` } });
        assert.equal(all.error, undefined, "MS-5: a hanging bluetoothctl blocks every later switch");
        assert.doesNotMatch(fn(hub, "chooseAudio").body, /execDetached/, "MS-5: two set-default commands may finish in the wrong order");
    });

    // ── MS-6: desktop icon places: two writes in a row leave the newer one, also above 128 KiB ──
    check("MS-6 desktop places", () => {
        const dir = mkdtempSync(join(tmp, "desk-")), late = [];
        const files = {};
        const mk = (id) => files[id] = { path: "", setText(t) { writeFileSync(this.path, t); } };
        const env = { places: {}, home: dir, positionKey: (s, n) => s + "/" + n, Quickshell: { execDetached: (c) => late.push(c) } };
        mkdirSync(join(dir, ".config/macshell"), { recursive: true });
        for (const [id, f] of [["placeFile", "desktop"], ["glyphFile", "desktop-glyphs"], ["emojiFile", "desktop-emojis"], ["colorFile", "desktop-colors"]])
            (env[id] = mk(id)).path = join(dir, `.config/macshell/${f}.json`);
        scope(desk, ["setPlaces", "savePlaces", ...(desk.includes("function writeJsonAtomic(") ? ["writeJsonAtomic"] : [])], env);
        const many = Object.fromEntries(Array.from({ length: 4000 }, (_, i) => ["file-" + i + "-" + "n".repeat(20), { x: i, y: i }]));
        env.setPlaces("DP-1", many);
        env.setPlaces("DP-1", { "file-0": { x: 7, y: 7 } });
        for (const c of late.reverse()) spawnSync(c[0], c.slice(1));         // the scheduler may run them in any order
        const p = env.placeFile.path;
        assert.ok(existsSync(p), "MS-6: a large layout was never written");
        assert.deepEqual(JSON.parse(readFileSync(p, "utf8"))["DP-1/file-0"], { x: 7, y: 7 }, "MS-6: the older write won");
        assert.match(objectOf(desk, "placeFile"), /blockWrites: true/);
    });
    // ── Quick Note "Clear": writing to the text field would cut its binding, and a later Spotlight note would get lost ──
    check("Quick Note clear", () => assert.doesNotMatch(qmlSource("WindowMgmt.qml"), /qnEdit\.text\s*=[^=]/));
    assert.ok(qmlSource("MacBar.qml").includes("toggleRecording"));
} finally {
    rmSync(tmp, { recursive: true, force: true });
}
assert.deepEqual(failures, []);
console.log("item 741 QML tests passed");
