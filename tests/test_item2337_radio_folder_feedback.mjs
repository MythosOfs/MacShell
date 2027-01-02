// Shell AI Wi-Fi/Bluetooth feedback settles on the real command result and folder misses share one language.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const spot = read("MacShell/SpotlightContent.qml");
const barSrc = read("MacShell/MacBar.qml");
const hubSrc = read("MacShell/MacBarHubBackend.qml");
const panel = read("MacShell/SpotlightAgentPanel.qml");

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
function bind(scope, src, names) {
    for (const n of names) scope[n] = new Function("scope", `with (scope) { return (${qmlFunction(src, n)}); }`)(scope);
    return scope;
}
const listModel = () => ({ rows: [], get count() { return this.rows.length; }, get(i) { return this.rows[i]; }, append(r) { this.rows.push({ ...r }); },
    set(i, r) { Object.assign(this.rows[i], r); }, setProperty(i, k, v) { this.rows[i][k] = v; }, remove(i) { this.rows.splice(i, 1); }, clear() { this.rows = []; } });

function makeSpot(overrides = {}) {
    const chat = listModel(), toggles = [];
    const bar = Object.assign({
        wifiActual: false, btActual: false, wifiOn: true, btOn: true,
        toggleWifi: (want, cb) => toggles.push(["wifi", want, cb]),
        toggleBt: (want, cb) => toggles.push(["bt", want, cb]),
    }, overrides);
    const s = {
        bar, toggles, chat, askQ: "", ran: [], feedback: "", reControlChars: /[\x00-\x1f\x7f]/g, I18n: { tr: x => x },
        Quickshell: { execDetached() {} }, folderOpenQueue: [], folderOpenCurrent: null, folderOpenResolved: "",
        standardFolderProc: { running: false, command: [] },
    };
    s.sc = s;
    return bind(s, spot, ["runAction", "finishRadioToggle", "msgRunActions", "finishOpenFolder", "requestOpenFolder", "startNextFolderOpen"]);
}

// Wi-Fi: pending is neutral, success updates the chat row, and stale optimistic state never reports a false check.
{
    const s = makeSpot();
    s.askQ = "wifi an";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const pending = s.runAction({ tool: "set_wifi", args: { on: true } });
    assert.equal(pending, "… Turning Wi-Fi On…");
    assert.ok(!pending.startsWith("✓ ") && !pending.startsWith("✕ "));
    assert.equal(s.toggles.length, 1);
    assert.deepEqual([s.toggles[0][0], s.toggles[0][1], typeof s.toggles[0][2]], ["wifi", true, "function"]);
    s.ran = [pending];
    s.chat.setProperty(0, "tools", pending);
    s.toggles[0][2](true, 0);
    assert.equal(s.chat.rows[0].tools, "✓ Wi-Fi On");
    assert.equal(s.feedback, "✓ Wi-Fi On");
}
{
    const s = makeSpot({ wifiOn: true, wifiActual: false });
    s.askQ = "wifi an";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const first = s.runAction({ tool: "set_wifi", args: { on: true } });
    s.ran = [first];
    s.chat.setProperty(0, "tools", first);
    s.toggles[0][2](false, 1);
    assert.equal(s.chat.rows[0].tools, "Could not turn Wi-Fi on.");
    assert.ok(!s.chat.rows[0].tools.includes("✓"));

    // Second command in the stale optimistic window: wifiOn is still true, wifiActual false -> must run again, not ✓.
    s.chat.rows[0] = { q: s.askQ, id: 1, answer: "", tools: "", status: "running" };
    s.ran = [];
    const second = s.runAction({ tool: "set_wifi", args: { on: true } });
    assert.equal(second, "… Turning Wi-Fi On…");
    assert.equal(s.toggles.length, 2);
    assert.deepEqual([s.toggles[1][0], s.toggles[1][1]], ["wifi", true]);
    s.ran = [second];
    s.chat.setProperty(0, "tools", second);
    s.toggles[1][2](false, 127);
    assert.equal(s.chat.rows[0].tools, "Wi-Fi could not be switched: nmcli is missing.");
}
{
    const s = makeSpot({ wifiActual: true, wifiOn: true });
    assert.equal(s.runAction({ tool: "set_wifi", args: { on: true } }), "✓ Wi-Fi On");
    assert.equal(s.toggles.length, 0, "confirmed state needs no command");
}

// Bluetooth: success, failure and missing backend.
{
    const s = makeSpot({ btOn: true, btActual: false });
    s.askQ = "bluetooth an";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const pending = s.runAction({ tool: "set_bluetooth", args: { on: true } });
    assert.equal(pending, "… Turning Bluetooth On…");
    assert.deepEqual([s.toggles[0][0], s.toggles[0][1]], ["bt", true]);
    s.ran = [pending];
    s.chat.setProperty(0, "tools", pending);
    s.toggles[0][2](true, 0);
    assert.equal(s.chat.rows[0].tools, "✓ Bluetooth On");
    assert.equal(s.feedback, "✓ Bluetooth On");
}
{
    const s = makeSpot({ btOn: true, btActual: false });
    s.askQ = "bluetooth an";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const pending = s.runAction({ tool: "set_bluetooth", args: { on: true } });
    s.ran = [pending];
    s.chat.setProperty(0, "tools", pending);
    s.toggles[0][2](false, 127);
    assert.equal(s.chat.rows[0].tools, "Bluetooth could not be switched: bluetoothctl is missing.");
    s.chat.rows[0] = { q: s.askQ, id: 1, answer: "", tools: "", status: "running" };
    const again = s.runAction({ tool: "set_bluetooth", args: { on: true } });
    assert.equal(again, "… Turning Bluetooth On…");
    assert.equal(s.toggles.length, 2);
}
{
    const s = makeSpot({ btActual: false, btOn: false });
    assert.equal(s.runAction({ tool: "set_bluetooth", args: { on: false } }), "✓ Bluetooth Off");
    assert.equal(s.toggles.length, 0);
}
{
    const s = makeSpot();
    s.askQ = "wifi an";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const pending = s.runAction({ tool: "set_wifi", args: { on: true } });
    s.ran = [pending];
    s.chat.setProperty(0, "tools", pending);
    s.chat.clear();
    s.chat.append({ q: "neue frage", id: 2, answer: "", tools: "", status: "done" });
    s.askQ = "neue frage";
    assert.doesNotThrow(() => s.toggles[0][2](true, 0));
    assert.equal(s.chat.rows[0].tools, "", "a stale callback leaves a newer row alone");
}
// An older turn still settles when the user asked another question meanwhile.
{
    const s = makeSpot();
    s.askQ = "bluetooth an";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const pending = s.runAction({ tool: "set_bluetooth", args: { on: true } });
    s.ran = [pending];
    s.chat.setProperty(0, "tools", pending);
    s.chat.append({ q: "neue frage", id: 2, answer: "", tools: "", status: "running" });
    s.askQ = "neue frage";
    s.toggles[0][2](true, 0);
    assert.equal(s.chat.rows[0].tools, "✓ Bluetooth On");
    assert.equal(s.chat.rows[1].tools, "");
}
// Opposite wish already running: confirmed actual state must not short-circuit the new wish.
{
    const s = makeSpot({ btActual: true, btOn: false });
    s.askQ = "bluetooth an";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const pending = s.runAction({ tool: "set_bluetooth", args: { on: true } });
    assert.equal(pending, "… Turning Bluetooth On…");
    assert.equal(s.toggles.length, 1);
    assert.deepEqual([s.toggles[0][0], s.toggles[0][1]], ["bt", true]);
    const w = makeSpot({ wifiActual: false, wifiOn: true });
    w.askQ = "wifi aus";
    w.chat.append({ q: w.askQ, id: 1, answer: "", tools: "", status: "running" });
    assert.equal(w.runAction({ tool: "set_wifi", args: { on: false } }), "… Turning Wi-Fi Off…");
    assert.equal(w.toggles.length, 1);
}

// Missing folders: server search path and standard-folder fast path produce the same localized error.
{
    const trMap = { "Folder not found": "Ordner nicht gefunden", "Folder": "Ordner", "Opened folder": "Ordner geöffnet" };
    const s = makeSpot();
    s.I18n = { tr: x => trMap[x] || x };
    const serverMissing = s.msgRunActions({ folderResults: [{ query: "musik", folders: [] }], answer: "", actions: [] });
    assert.equal(serverMissing, "Ordner nicht gefunden “musik”");
    assert.ok(!serverMissing.includes("Kein Ordner"));

    s.chat = listModel();
    s.askQ = "öffne meinen musik ordner";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "done" });
    s.ran = [];
    s.feedback = "";
    s.folderOpenCurrent = { name: "musik", fk: "MUSIC", fallback: "Music", turn: 1, ask: s.askQ };
    s.folderOpenQueue = [];
    s.finishOpenFolder(1, "");
    assert.equal(s.feedback, serverMissing);
    assert.equal(s.chat.rows[0].tools, serverMissing);
    // Result for an older turn lands on that turn's row, not the newer last row.
    s.askQ = "neu";
    s.chat.append({ q: s.askQ, id: 2, answer: "", tools: "", status: "running" });
    s.ran = ["older result"];
    s.feedback = "older result";
    s.folderOpenCurrent = { name: "musik", fk: "MUSIC", fallback: "Music", turn: 1, ask: s.askQ };
    s.folderOpenQueue = [];
    s.finishOpenFolder(1, "");
    assert.equal(s.chat.rows[0].tools, serverMissing + "\n" + serverMissing);
    assert.equal(s.chat.rows[1].tools, "", "newer turn must stay untouched");
    assert.equal(s.feedback, "older result", "newer turn feedback must stay untouched");
    s.chat.remove(1);

    const found = { folderResults: [{ query: "musik", folders: ["/home/u/Musik"] }], answer: "", actions: [] };
    s.msgRunActions(found);
    assert.equal(found.answer, "Ordner “musik”:\n• /home/u/Musik");

    // Multiple folder searches in one reply keep every result.
    const both = { folderResults: [{ query: "projekte", folders: ["/home/u/Projekte"] }, { query: "musik", folders: ["/home/u/Musik"] }], answer: "", actions: [] };
    s.msgRunActions(both);
    assert.equal(both.answer, "Ordner “projekte”:\n• /home/u/Projekte\nOrdner “musik”:\n• /home/u/Musik");
    const twoMissing = s.msgRunActions({ folderResults: [{ query: "eins", folders: [] }, { query: "zwei", folders: [] }], answer: "", actions: [] });
    assert.equal(twoMissing, "Ordner nicht gefunden “eins” · Ordner nicht gefunden “zwei”");
}

// Hub registers the Shell AI callback on the real seq; MacBar settles it with the process exit code.
{
    const env = {
        wifiOpt: -1, btOpt: -1, wifiOptSeq: 0, btOptSeq: 0, airplaneOptSeq: 0, airplaneOpt: -1,
        wifiDone: [], btDone: [],
        addWifiDone(seq, cb) { this.wifiDone.push([seq, cb]); },
        addBtDone(seq, cb) { this.btDone.push([seq, cb]); },
        wifiOptTimer: { restart() {}, stop() {} }, btOptTimer: { restart() {}, stop() {} },
        Networking: { backend: 0, wifiEnabled: false }, NetworkBackendType: { None: 0 },
        wifiToggleProc: { seq: 0, command: [], running: false }, btToggleProc: { seq: 0, command: [], running: false },
        runLatest(p, key, start) { start(); },
    };
    env.lazyIds = env; env.barCtx = env;
    for (const k of ["toggleWifi", "toggleBt"]) env[k] = new Function("scope", `with (scope) { return (${qmlFunction(hubSrc, k)}); }`)(env);
    const cb = () => {};
    env.toggleWifi(true, cb);
    assert.deepEqual(env.wifiDone, [[1, cb]]);
    assert.equal(env.wifiToggleProc.command[0], "sh");
    assert.equal(env.wifiToggleProc.command[1], "-c");
    assert.match(env.wifiToggleProc.command[2], /timeout 5 nmcli radio wifi on/);
    env.toggleBt(false, cb);
    assert.deepEqual(env.btDone, [[1, cb]]);
    assert.match(env.btToggleProc.command.join(" "), /bluetoothctl power off/);

    const root = { wifiDoneCbs: [], btDoneCbs: [] };
    bind(root, barSrc, ["takeDone", "settleDone", "addWifiDone", "takeWifiDone", "settleWifi", "settleWifiActual", "settleWifiTimeout", "cancelWifi", "addBtDone", "takeBtDone", "settleBt", "cancelBt"]);
    const got = [];
    root.addWifiDone(1, (ok, code) => got.push(["w1", ok, code]));
    root.addWifiDone(2, (ok, code) => got.push(["w2", ok, code]));
    root.settleWifi(1, false, 127);
    assert.deepEqual(got, [["w1", false, 127]]);
    root.settleWifi(2, true, 0);
    assert.deepEqual(got[1], ["w2", true, 0]);
    assert.equal(root.wifiDoneCbs.length, 0);
}
// Real latest-wins queue: a replaced wish is cancelled instead of inheriting the newer exit code.
{
    const env = {
        btOpt: -1, btOptSeq: 0, btDoneCbs: [], btPowerFailed: false, btError: "", airplaneOptSeq: 0, airplaneOpt: -1,
        btOptTimer: { restart() {}, stop() {} }, NetworkBackendType: { None: 0 }, Networking: { backend: 0, wifiEnabled: false },
        btToggleProc: { running: false, queue: [], command: [], seq: 0 },
    };
    env.lazyIds = env; env.barCtx = env;
    bind(env, barSrc, ["runLatest", "runNext", "takeDone", "settleDone", "addBtDone", "takeBtDone", "settleBt", "cancelBt"]);
    env.toggleBt = new Function("scope", `with (scope) { return (${qmlFunction(hubSrc, "toggleBt")}); }`)(env);
    const seen = [];
    env.toggleBt(true, (ok, code) => seen.push(["1", ok, code]));
    env.toggleBt(false, (ok, code) => seen.push(["2", ok, code]));
    env.toggleBt(true, (ok, code) => seen.push(["3", ok, code]));
    assert.deepEqual(seen, [["2", false, -2]]);
    const exit = (code) => {
        const p = env.btToggleProc, seq = p.seq;
        p.running = false;
        env.settleBt(seq, code === 0, code);
        env.runNext(p);
    };
    exit(0);
    assert.deepEqual(seen, [["2", false, -2], ["1", true, 0]]);
    assert.equal(env.btToggleProc.running, true);
    assert.equal(env.btToggleProc.seq, 3);
    exit(0);
    assert.deepEqual(seen, [["2", false, -2], ["1", true, 0], ["3", true, 0]]);
}
{
    const env = {
        wifiOpt: -1, wifiOptSeq: 0, wifiDoneCbs: [], wifiOptTimer: { restart() {}, stop() {} },
        airplaneOptSeq: 0, airplaneOpt: -1, NetworkBackendType: { None: 0 }, Networking: { backend: 1, wifiEnabled: false },
    };
    env.lazyIds = env; env.barCtx = env;
    bind(env, barSrc, ["takeDone", "settleDone", "addWifiDone", "takeWifiDone", "settleWifi", "settleWifiActual", "settleWifiTimeout", "cancelWifi"]);
    env.toggleWifi = new Function("scope", `with (scope) { return (${qmlFunction(hubSrc, "toggleWifi")}); }`)(env);
    const got = [];
    env.toggleWifi(true, (ok, code) => got.push(["on", ok, code]));
    env.toggleWifi(false, (ok, code) => got.push(["off", ok, code]));
    env.settleWifiActual(true);
    assert.deepEqual(got, [["on", true, 0]]);
    env.settleWifiTimeout();
    assert.deepEqual(got, [["on", true, 0], ["off", false, -1]]);
    const cancelled = [];
    env.toggleWifi(true, (ok, code) => cancelled.push([ok, code]));
    env.cancelWifi(env.wifiOptSeq);
    assert.deepEqual(cancelled, [[false, -2]]);
}
// Cancelled queued wish is neutral, not an error cross.
{
    const s = makeSpot({ btOn: true, btActual: false });
    s.askQ = "bluetooth an";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const pending = s.runAction({ tool: "set_bluetooth", args: { on: true } });
    s.ran = [pending];
    s.chat.setProperty(0, "tools", pending);
    s.toggles[0][2](false, -2);
    assert.equal(s.chat.rows[0].tools, "– Cancelled");
    assert.ok(!s.chat.rows[0].tools.startsWith("✓ "));
}

assert.match(panel, /readonly property bool pending: modelData\.indexOf\("… "\) === 0 \|\| modelData\.indexOf\("– "\) === 0/);
assert.match(panel, /kind: tool\.pending \? "clock"/);
console.log("test_item2337_radio_folder_feedback: ok");
