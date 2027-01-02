// Item 1171: Shell AI window/workspace/media/radio actions and the push-to-talk flow, run against mocks (no compositor).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const spot = read("MacShell/SpotlightContent.qml");
const bar = qmlSource("MacBar.qml");
const screen = qmlSource("MacBarScreen.qml");
const main = qmlSource("ShellMain.qml");
const FastPath = new Function(`${read("MacShell/ShellAiFastPath.js").replace(/^\s*\.pragma\s+library\s*/m, "")}\nreturn { parse };`)();
const SearchCore = new Function(`${read("MacShell/SearchCore.js").replace(/^\s*\.pragma\s+library\s*/m, "")}\nreturn { roleRequest };`)();
const listModel = () => ({ rows: [], get count() { return this.rows.length; }, get(i) { return this.rows[i]; }, append(r) { this.rows.push({ ...r }); },
    set(i, r) { Object.assign(this.rows[i], r); }, setProperty(i, k, v) { this.rows[i][k] = v; }, remove(i) { this.rows.splice(i, 1); }, clear() { this.rows = []; } });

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
// The functions see `scope` the way QML functions see the properties of their object.
function bind(scope, src, names) {
    for (const n of names) scope[n] = new Function("scope", `with (scope) { return (${qmlFunction(src, n)}); }`)(scope);
    return scope;
}

function spotlight() {
    const log = [];
    const win = (address, cls, title, ws = 1) => ({ address, title, workspace: { id: ws }, lastIpcObject: { address: "0x" + address, class: cls, title } });
    const player = { canGoNext: true, canGoPrevious: true, isPlaying: true, next: () => log.push("next"), previous: () => log.push("previous") };
    const s = {
        log, player, win,
        Hyprland: { toplevels: { values: [win("a1", "kitty", "firefox docs"), win("b2", "firefox", "News"), win("c3", "mpv", "Film", 2)] },
                    focusedWorkspace: { id: 1 }, dispatch: c => log.push(c) },
        bar: { lastWindowAddr: "0xa1", player, btOn: false, wifiOn: true, btActual: false, wifiActual: true, volume: 0.5,
               toggleBt: () => log.push("bt"), toggleWifi: () => log.push("wifi"),
               toggleIslandPlayer: () => log.push("toggle"), hub: { wm: { tileWindow: (p, a) => log.push(`tile ${p} ${a}`) } } },
        I18n: { tr: t => t }, FastPath, SearchCore, chat: listModel(), ran: [], asked: () => log.push("asked"), reControlChars: /[\x00-\x1f\x7f]/g,
        streamed: "", streamBody() { return this.streamed; }, flushStream() {}, isAsking: false,
        askTimeout: { stop() {}, restart() {}, interval: 0 }, sendClient: m => log.push(m.op), clearStream() {},
        get asking() { return this.isAsking; }, set asking(v) { if (this.isAsking !== v) { this.isAsking = v; if (!v) this.chatEnd(); } },     // onAskingChanged
        askQ: "", askContext: "", askFor: "", reply: null, feedback: "", reqSeq: 0, chatSeq: 0, activeReqId: 0,
        pendingClientMsgs: [], streamBodyText: "", streamChunks: [],
        pendingClose: [], get confirming() { return this.pendingClose.length > 0; },
        question: q => q.replace(/^\?\s*/, ""), contextMode: () => "", aiEnabled: true, streamActive: false, lastPrewarmMs: Date.now(),
        Qt: { callLater: f => f() }, prewarm() {},
    };
    s.sc = s;
    return bind(s, spot, ["clampNum", "windowInfo", "activeWindow", "findWindow", "confirmClose", "runAction", "cancelAsk", "fastAction", "chatBegin", "chatEnd", "chatDrop", "newChat", "msgRunActions", "handleClientLine", "ask", "askItems"]);
}
const act = (s, tool, args = {}) => s.runAction({ tool, args });

// ── closing asks first ──
{
    const s = spotlight();
    s.ask("schließe das Fenster", "");
    assert.deepEqual(s.log.splice(0), ["asked"], "asking closes nothing");
    let [row] = s.askItems("? schließe das Fenster");
    assert.match(row.title, /Close.*firefox docs/);
    row.run();
    assert.deepEqual(s.log, ['hl.dsp.window.close({ window = "address:0xa1" })'], "the second Return closes the named window");
    assert.equal(s.confirming, false);
    [row] = s.askItems("? schließe das Fenster");
    assert.match(row.title, /Closed firefox docs/);
}
{
    const s = spotlight();
    act(s, "close_window", { query: "firefox" });
    assert.deepEqual(s.pendingClose, [{ addr: "0xb2", title: "News" }], "the app name wins over a title that mentions it");
    s.cancelAsk();
    assert.equal(s.confirming, false, "Escape drops the request");
    assert.deepEqual(s.log, []);
    act(s, "close_window", { query: "firefox" });
    s.ask("lautstärke pause bitte irgendwas", "");
    assert.equal(s.confirming, false, "another question drops it too");
}
{
    const s = spotlight();
    act(s, "close_window", { query: "mpv" });
    s.Hyprland.toplevels.values.pop();
    s.confirmClose();
    assert.deepEqual(s.log, [], "a window that is gone is not closed again");
    assert.match(s.feedback, /already closed/);
    assert.match(act(s, "close_window", { query: "gibtsnicht" }), /No open window matches/);
    s.Hyprland.focusedWorkspace = { id: 5 };
    assert.equal(act(s, "close_window"), "No active window", "a window on another workspace is not the active one");
    assert.equal(act(s, "arrange_window", { layout: "left" }), "No active window");
    assert.equal(s.confirming, false);
}

// ── the conversation ──
{
    const s = spotlight(), last = () => s.chat.get(s.chat.count - 1), done = m => s.handleClientLine(JSON.stringify({ type: "done", id: s.activeReqId, ...m }));
    s.ask("mach das lauter und erkläre es", "");
    assert.deepEqual([last().q, last().status], ["mach das lauter und erkläre es", "running"]);
    done({ ok: true, answer: "Klar.\nFertig.", actions: [{ tool: "media_control", args: { action: "next" } }, { tool: "focus_window", args: { query: "gibtsnicht" } }] });
    assert.deepEqual([last().answer, last().tools, last().status], ["Klar.\nFertig.", "✓ Next\nNo open window matches “gibtsnicht”", "done"]);
    s.ask("und jetzt?", "");
    done({ ok: false, answer: "Model missing" });
    assert.deepEqual([last().answer, last().tools, last().status], ["Model missing", "", "error"], "an error keeps its text and no old tool result");
    s.ask("lange Frage", ""); s.streamed = "bis hier";
    s.cancelAsk(); s.streamed = "";
    assert.deepEqual([last().answer, last().status], ["bis hier", "cancelled"], "stopping keeps what was written");
    s.ask("eins", ""); s.ask("zwei", "");
    assert.deepEqual(s.chat.rows.slice(-2).map(r => [r.q, r.status]), [["eins", "cancelled"], ["zwei", "running"]], "a new question ends the running one");
    s.cancelAsk();
    s.ask("schließe das Fenster", "");
    assert.equal(last().status, "confirm");
    s.confirmClose();
    assert.deepEqual([last().status, last().tools], ["done", "✓ Closed firefox docs"]);
    s.ask("schließe das Fenster", ""); s.cancelAsk();
    assert.equal(last().status, "cancelled");
    for (let i = 0; i < 60; i++) s.ask("frage " + i, "");
    assert.equal(s.chat.count, 50, "the history is bounded");
    s.newChat();
    assert.deepEqual([s.chat.count, s.asking, s.reply], [0, false, null]);
}

// ── layouts, workspaces ──
for (const [layout, call] of [
    ["left", "tile left 0xa1"], ["bottom", "tile bottom 0xa1"], ["center", "tile center 0xa1"], ["maximize", "tile fill 0xa1"], ["restore", "tile restore 0xa1"],
    ["fullscreen", 'hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle", window = "address:0xa1" })'],
    ["float", 'hl.dsp.window.float({ action = "toggle", window = "address:0xa1" })'],
]) {
    const s = spotlight();
    assert.match(act(s, "arrange_window", { layout }), /^✓ .*firefox docs/);
    assert.deepEqual(s.log, [call], layout);
}
{
    const s = spotlight();
    act(s, "switch_workspace", { number: 3 });
    act(s, "move_to_workspace", { number: 4 });
    assert.deepEqual(s.log, ['hl.dsp.focus({ workspace = "3" })', 'hl.dsp.window.move({ workspace = "4", follow = false, window = "address:0xa1" })']);
}

// ── media, radios ──
{
    const s = spotlight();
    act(s, "media_control", { action: "next" }); act(s, "media_control", { action: "previous" });
    act(s, "media_control", { action: "play" });        // already playing
    act(s, "media_control", { action: "pause" }); act(s, "media_control", { action: "play_pause" });
    assert.deepEqual(s.log, ["next", "previous", "toggle", "toggle"]);
    s.player.canGoNext = false;
    assert.match(act(s, "media_control", { action: "next" }), /cannot skip/);
    s.bar.player = null;
    assert.match(act(s, "media_control", { action: "pause" }), /Nothing is playing/);
    s.log.length = 0;
    act(s, "set_wifi", { on: true }); act(s, "set_bluetooth", { on: false });
    assert.deepEqual(s.log, [], "already in that state");
    act(s, "set_wifi", { on: false }); act(s, "set_bluetooth", { on: true });
    assert.deepEqual(s.log, ["wifi", "bt"]);
}

// ── arguments the model must not get through ──
{
    const s = spotlight();
    for (const [tool, args] of [
        ["arrange_window", { layout: 'left" })' }], ["arrange_window", { layout: "constructor" }], ["arrange_window", {}],
        ["switch_workspace", { number: "3" }], ["switch_workspace", { number: 0 }], ["switch_workspace", { number: 100 }], ["switch_workspace", { number: 1.5 }],
        ["move_to_workspace", { number: NaN }], ["media_control", { action: "stop" }], ["set_wifi", { on: "false" }], ["set_bluetooth", {}],
    ]) assert.match(act(s, tool, args), /could not run/, `${tool} ${JSON.stringify(args)}`);
    assert.deepEqual(s.log, []);
}

// ── voice ──
function voice({ loaded = true, enabled = true } = {}) {
    const sent = [], proc = { running: false, cancelled: false, again: false, write: t => sent.push(t.trim()) };
    const v = {
        sent, voiceProc: proc, cfgLoaded: loaded, aiEnabled: enabled, loadConfig() { sent.push("loadConfig"); }, cancelAsk() {},
        voiceState: "", voiceText: "", voiceDone: null, voiceStopQueued: false, I18n: { tr: t => t }, askItems: () => ["off card"],
        get voiceBusy() { return ["starting", "listening", "transcribing"].includes(this.voiceState); },
        say(type, more) { this.handleVoiceLine(JSON.stringify({ type, ...more })); },
    };
    v.sc = v;
    return bind(v, spot, ["voiceStart", "voiceBegin", "voiceStop", "voiceCancel", "handleVoiceLine", "voiceItems"]);
}
{
    const v = voice(), got = [];
    v.voiceStart(t => got.push(t));
    assert.equal(v.voiceProc.running, true);
    v.say("listening");
    v.say("partial", { text: "schließe" });
    assert.equal(v.voiceItems()[0].title, "schließe");
    v.voiceItems()[0].run();                            // Return sends
    assert.deepEqual(v.sent, ["stop"]);
    v.say("transcribing");
    v.say("result", { text: "schließe firefox" });
    assert.deepEqual(got, ["schließe firefox"]);
    assert.equal(v.voiceState, "");
}
{
    const v = voice();
    v.voiceStart(() => {});
    v.voiceStop();                                      // key released before the microphone was open
    assert.deepEqual(v.sent, []);
    v.say("listening");
    assert.deepEqual(v.sent, ["stop"]);
}
{
    const v = voice(), got = [];
    v.voiceStart(t => got.push(t));
    v.voiceCancel();
    v.say("listening");
    v.say("result", { text: "zu spät" });
    assert.deepEqual(got, [], "a cancelled recording asks nothing");
    assert.deepEqual(v.sent, ["cancel", "cancel"]);
    v.voiceStart(() => {});
    assert.equal(v.voiceProc.again, true, "a new start waits for the old process to end");
}
{
    const v = voice();
    v.voiceStart(() => {});
    v.say("error", { error: "no microphone" });
    const [row] = v.voiceItems();
    assert.match(row.title, /failed/);
    assert.equal(row.card.body, "no microphone");
}
{
    const v = voice({ enabled: false });
    v.voiceStart(() => {});
    assert.equal(v.voiceProc.running, false, "with Shell AI off the microphone stays off");
    assert.deepEqual(v.voiceItems(), ["off card"]);
    const w = voice({ loaded: false });
    w.voiceStart(() => {});
    assert.equal(w.voiceProc.running, false, "the microphone waits for the settings");
    assert.deepEqual(w.sent, ["loadConfig"]);
}

// ── IPC and key actions: toggle, hold and release ──
{
    const log = [], b = { spotContent: { voiceBusy: false, voiceStop: () => log.push("stop") }, spotOpen: m => log.push(m) };
    bind(b, bar, ["spotVoice"]);
    b.spotVoice("stop"); assert.deepEqual(log, [], "a release without a recording opens nothing");
    b.spotVoice("toggle"); b.spotContent.voiceBusy = true;
    b.spotVoice("start"); b.spotVoice("toggle"); b.spotVoice("stop");
    assert.deepEqual(log, ["voice", "stop", "stop"]);
    for (const fn of ["ask", "voice", "voiceStart", "voiceStop"]) {
        assert.match(bar, new RegExp(`function ${fn}\\(\\): void`));
        assert.ok(main.includes(`"spotlight ${fn}": () => macBar.`), `key action spotlight ${fn}`);
    }
}
// ── the spoken question is asked, unless Spotlight was closed in between ──
{
    const log = [];
    const ui = { pop: "spot", spotPanel: () => panel };
    const u = { ui, get pop() { return ui.pop; }, spotPanel: () => panel, spMode: "home", spScope: "all", spQuery: "", spSetMode() {}, barRef: { spotContent: {
        voiceStart(done) { this.done = done; }, question: q => q.replace(/^\?\s*/, ""), ask: (q, m) => log.push(["ask", q, m]) } } };
    const panel = { setSearch: t => { u.spQuery = t; }, clearSearchInputs: () => { u.spQuery = ""; }, focusSearch() {} };
    bind(u, screen, ["spAsk"]);
    u.spAsk("ask");
    assert.equal(u.spQuery, "? ");
    u.spAsk("voice");
    u.barRef.spotContent.done("wie spät ist es");
    assert.deepEqual(log, [["ask", "wie spät ist es", ""]]);
    assert.equal(u.spQuery, "? wie spät ist es");
    ui.pop = "";
    u.barRef.spotContent.done("zu spät");
    assert.equal(log.length, 1);
}
console.log("shell ai actions and voice ok");
