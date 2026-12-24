// Item 842 (R13 C2): play/pause keeps its player in the Control Center and the desktop widget, live streams show no
// bogus length, a broken settings.json is kept, earbuds commands run in order and refused ones are taken back.
//   node tests/test_r13_c2.mjs
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8").replaceAll(" as Process)", ")");   // a QML cast, no JavaScript
const bar = read("MacBar.qml"), backupQml = read("SettingsBackup.qml"), cc = read("ControlCenterPanel.qml"), hub = read("MacBarHubBackend.qml"), visual = read("WidgetVisual.qml"), widget = read("PlayerWidget.qml");
const MenuBar = vm.createContext({});
vm.runInContext(read("MenuBar.js").replace(/^\s*\.(pragma|import).*$/gm, ""), MenuBar);

// the {...} block that follows `needle`
function block(src, needle, from = 0) {
    const at = src.indexOf(needle, from);
    assert.notEqual(at, -1, `missing: ${needle}`);
    const open = src.indexOf("{", at + needle.length);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    assert.fail(`unbalanced: ${needle}`);
}
const run = (ctx, body, params = "") => new Function("ctx", `return function (${params}) { with (ctx) ${body} };`)(ctx);
const value = (ctx, expr) => new Function("ctx", `with (ctx) { return (${expr}); }`)(ctx);
// the expression bound to `prop` (one line) in `src`, after `from`
function binding(src, prop, from = "") {
    const start = from ? src.indexOf(from) : 0;
    assert.notEqual(start, -1, `missing: ${from}`);
    const m = new RegExp(`(?:^|[\\s;{])${prop}: (.*)`).exec(src.slice(start));
    assert.ok(m, `missing: ${prop}`);
    return m[1].replace(/\s+\/\/.*$/, "");
}
function fn(ctx, src, name) {
    const m = new RegExp(`function ${name}\\(([^)]*)\\)`).exec(src);
    assert.ok(m, `missing function ${name}`);
    ctx[name] = run(ctx, block(src, m[0]), m[1]);
}

// ── R13d-15: two players play, two clicks pause and resume the first ──
const PLAYING = 1, PAUSED = 2;
function mpris(name) {
    return { dbusName: "org.mpris.MediaPlayer2." + name, playbackState: PLAYING, canTogglePlaying: true, toggles: 0,
             get isPlaying() { return this.playbackState === PLAYING; },
             togglePlaying() { this.toggles++; this.playbackState = this.isPlaying ? PAUSED : PLAYING; } };
}
function menuBar(players) {
    const last = { name: "" };
    const ctx = { MenuBar, players, playerPick: null, get player() { return MenuBar.pickPlayer(players, this.playerPick, PAUSED, last); } };
    fn(ctx, bar, "toggleIslandPlayer");
    return ctx;
}
function clicks(players, click) {
    const states = [];
    for (let i = 0; i < 2; i++) { click(); states.push(players.map((p) => p.isPlaying)); }
    return states;
}
const EXPECTED = [[false, true], [true, true]];

test("R13d-15: Control Center", () => {
    const players = [mpris("spotify"), mpris("firefox")], barCtx = menuBar(players);
    const handler = block(cc, "onClicked:", cc.indexOf('pbtn.modelData === "prev"') - 200);
    const ctx = { barCtx, pbtn: { modelData: "play" }, np: { get pl() { return barCtx.player; } } };
    assert.deepEqual(clicks(players, run(ctx, handler)), EXPECTED);
    assert.equal(players[1].toggles, 0);
});

test("R13d-15: desktop widget, with a bar and without one", () => {
    const handler = block(visual, "onTogglePlaying:");
    const players = [mpris("spotify"), mpris("firefox")], b = menuBar(players);
    assert.deepEqual(clicks(players, run({ host: { hub: { bar: b }, get player() { return b.player; } } }, handler)), EXPECTED);
    assert.equal(players[1].toggles, 0);

    for (const h of [null, { bar: null }]) {
        const p = mpris("mpv");
        run({ host: { hub: h, player: p } }, handler)();
        assert.equal(p.toggles, 1);
    }
    const fixed = Object.assign(mpris("radio"), { canTogglePlaying: false });
    run({ host: { hub: null, player: fixed } }, handler)();
    run({ host: { hub: { bar: b }, player: null } }, handler)();
    assert.equal(fixed.toggles + players[0].toggles, 2);
});

// ── R13d-16: live streams ──
const STREAM = 9223372036854;         // what a browser reports for a live stream, in seconds
function ccTexts(length, position) {
    const pl = { lengthSupported: true, positionSupported: true, length, position };
    const np = { MenuBar, pl };
    for (const p of ["len", "hasLen", "frac"]) np[p] = value(np, binding(cc, `readonly property real ${p}`.replace("real hasLen", "bool hasLen")));
    const at = cc.indexOf("id: progTrack"), texts = [...cc.slice(at).matchAll(/\n\s*text: (np\.hasLen .*)/g)].slice(0, 2);
    return { bar: value({ np }, binding(cc, "visible", "id: progTrack")), frac: np.frac, texts: texts.map((m) => value({ np, MenuBar }, m[1])) };
}
function widgetTexts(length, position) {
    const host = { player: { lengthSupported: true, length } };
    const w = { hasPlayer: true, isSmall: false, shownPos: position, length: value({ host, MenuBar }, binding(visual, "length", "PlayerWidget {")) };
    w.noLength = value(w, binding(widget, "readonly property bool noLength"));
    return { bar: value({ w, opacity: 1 }, binding(widget, "visible", "id: bar\n")), left: value({ w, MenuBar }, binding(widget, "text", "id: timeL")),
             right: value({ w, opacity: 1 }, binding(widget, "visible", "id: timeR")) && value({ w, MenuBar }, binding(widget, "text", "id: timeR")) };
}

test("R13d-16: a stream has no progress bar and no remaining time", () => {
    for (const length of [STREAM, 0]) {
        assert.deepEqual(ccTexts(length, 65), { bar: false, frac: 0, texts: ["-:--", "--:--"] });
        assert.deepEqual(widgetTexts(length, 65), { bar: false, left: "1:05", right: "--:--" });
    }
});

test("R13d-16: long tracks count in hours, elapsed and remaining always add up", () => {
    assert.deepEqual(ccTexts(4500, 0), { bar: true, frac: 0, texts: ["0:00", "-1:15:00"] });
    assert.deepEqual(widgetTexts(4500, 0), { bar: true, left: "0:00", right: "\u22121:15:00" });
    assert.deepEqual(ccTexts(200, 59.6).texts, ["0:59", "-2:21"]);
    assert.equal(widgetTexts(200, 59.6).right, "\u22122:21");
});

// ── R13b-5: settings.json ──
const FileViewError = { FileNotFound: 1, PermissionDenied: 2 };
// loads `content` (string) or fails with `error`; the bar then changes a setting, the backup ends with `backupCode`, it changes another
function settings(content, error, backupCode) {
    const log = [], view = bar.slice(bar.indexOf("id: store\n"));
    const ctx = { FileViewError, FileView: {}, settingKeys: ["a"], a: 1, console: { warn() { } }, text: () => content ?? "",
                  settingsBlocked: false, saveWaiting: false, storeWriteBusy: false, savingSettings: false, lastSavedSettings: "", storeWritePending: false,
                  settingsBackupL: { active: false, item: { set running(v) { if (v) log.push("backup"); } } }, saveTimer: { restart() { log.push("retry"); ctx.saveSettings(); } },
                  storeWriteGuardT: { restart() { } }, store: { setText() { log.push("write"); } }, mergeSettings() { log.push("merge"); } };
    ctx.root = ctx;
    Object.assign(ctx, value(ctx, /settingsBackupL\.setSource\(Qt\.resolvedUrl\("SettingsBackup\.qml"\), (\{.*?\})\)/.exec(bar)[1]));
    for (const f of ["protectSettings", "saveSettings"]) fn(ctx, bar, f);
    if (error === undefined) run(ctx, block(view, "onLoaded:"))();
    else run(ctx, block(view, "onLoadFailed:"), "error")(error);
    ctx.saveSettings();
    if (log.includes("backup")) run(ctx, block(backupQml, "onExited: code =>"), "code")(backupCode);
    return log.filter((l) => l !== "retry");
}

test("R13b-5: an unreadable settings.json is copied before the first write", () => {
    for (const bad of ['{"barHeight": 3', "null", "7"]) assert.deepEqual(settings(bad, undefined, 0), ["backup", "merge", "write"], bad);
    assert.deepEqual(settings(undefined, FileViewError.PermissionDenied, 0), ["backup", "merge", "write"]);
});
test("R13b-5: without a copy nothing is written", () => {
    assert.deepEqual(settings("{broken", undefined, 1), ["backup", "merge"]);
    assert.deepEqual(settings(undefined, FileViewError.PermissionDenied, 1), ["backup", "merge"]);
});
test("R13b-5: a good, empty or missing file is saved right away", () => {
    for (const ok of ['{"a": 2}', "", "\n"]) assert.deepEqual(settings(ok), ["merge", "write"], JSON.stringify(ok));
    assert.deepEqual(settings(undefined, FileViewError.FileNotFound), ["merge", "write"]);
});
test("R13b-5: the backup command keeps the bytes, once per content, and fails for a missing file", () => {
    const dir = mkdtempSync(join(tmpdir(), "c2-")), path = join(dir, "settings.json");
    try {
        const argv = value({ store: { path } }, /command: (\[.*\])/.exec(backupQml)[1]);
        const backup = () => execFileSync(argv[0], argv.slice(1), { stdio: "ignore" });
        writeFileSync(path, "{broken");
        backup(); backup();
        const copies = readdirSync(dir).filter((f) => f.startsWith("settings.json.corrupt-"));
        assert.equal(copies.length, 1);
        assert.equal(readFileSync(join(dir, copies[0]), "utf8"), "{broken");
        rmSync(path);
        assert.throws(backup);
    } finally { rmSync(dir, { recursive: true }); }
});

// ── earbuds ──
function earbuds(state) {
    const log = [], barCtx = { earbudsState: state, lastEarbudsActMs: 0, earbudsCtlScript: "ctl" };
    fn(barCtx, bar, "runLatest"); fn(barCtx, bar, "runNext");
    const ctx = { barCtx, now: 1000, Date: { now: () => ctx.now }, hubSyncT: { n: 0, restart() { this.n++; } }, Quickshell: { execDetached: (c) => log.push(c.slice(2).join(" ")) } };
    const proc = (id, extra) => {
        const p = { on: false, get running() { return this.on; }, set running(v) {
            if (v === this.on) return;
            this.on = v;
            if (v && this.command) log.push(this.command.slice(2).join(" "));
            run({ ...ctx, hubSyncT: ctx.hubSyncT, running: v, Date: ctx.Date, set startedMs(t) { p.startedMs = t; } }, "{" + changed[id] + "}")();
        }, ...extra };
        return p;
    };
    const at = (id) => hub.indexOf(`id: ${id}`);
    const changed = { hubEarbudsProc: /onRunningChanged: (.*)/.exec(hub.slice(at("hubEarbudsProc")))[1], hubEarbudsCmdProc: block(hub, "onRunningChanged:", at("hubEarbudsCmdProc")) };
    ctx.hubEarbudsProc = proc("hubEarbudsProc", { startedMs: 0 });
    Object.defineProperty(ctx, "hubEarbudsCmdProc", { value: null, writable: true, enumerable: true });
    ctx.hubEarbudsCmdProc = proc("hubEarbudsCmdProc", { queue: [], setting: "", command: null });
    ctx.earbudsSettings = value({}, binding(hub, "readonly property var earbudsSettings"));
    for (const f of ["setEarbudsState", "refreshEarbuds", "earbudsAction"]) fn(ctx, hub, f);
    const finish = (id) => (answer) => {
        ctx.now += 100;
        run({ ...ctx, text: typeof answer === "string" ? answer : JSON.stringify(answer) }, block(hub, "onStreamFinished:", at(id)))();
        ctx[id].running = false;
    };
    return { ctx, log, state: () => barCtx.earbudsState, command: finish("hubEarbudsCmdProc"), status: finish("hubEarbudsProc") };
}

test("hub: a refused command puts the tile back, an accepted or unreadable answer does not", () => {
    const e = earbuds({ connected: true, noiseControl: "off", spatial360: false });
    e.ctx.earbudsAction("toggle-360");
    assert.equal(e.state().spatial360, true);
    e.command({ ok: false, spatial360: false });
    assert.equal(e.state().spatial360, false);
    for (const answer of [{ ok: true, noiseControl: "anc" }, "Traceback"]) {
        e.ctx.earbudsAction("set-mode", "anc");
        e.command(answer);
        assert.equal(e.state().noiseControl, "anc");
    }
    assert.equal(e.state().connected, true);
});

test("hub: commands run one after another, the newest wish per setting wins over an older refusal", () => {
    const e = earbuds({ noiseControl: "off", touchLock: false });
    e.ctx.earbudsAction("set-mode", "anc");
    e.ctx.earbudsAction("set-mode", "ambient");
    e.ctx.earbudsAction("toggle-touch");
    e.ctx.earbudsAction("set-mode", "adaptive");
    assert.deepEqual(e.log, ["set-mode anc"]);
    e.command({ ok: false, noiseControl: "off" });
    assert.equal(e.state().noiseControl, "adaptive");
    e.command({ ok: true, touchLock: true });
    e.command({ ok: true, noiseControl: "adaptive" });
    assert.deepEqual(e.log, ["set-mode anc", "toggle-touch 1", "set-mode adaptive"]);
});

test("hub: a status read that overlaps a command is thrown away and read again", () => {
    const e = earbuds({ noiseControl: "off" });
    e.ctx.refreshEarbuds();
    e.ctx.earbudsAction("set-mode", "anc");
    e.status({ noiseControl: "off" });
    assert.equal(e.state().noiseControl, "anc");
    e.ctx.refreshEarbuds();
    assert.equal(e.ctx.hubEarbudsProc.running, false, "no status read while a command runs");
    e.command({ ok: true, noiseControl: "anc" });
    assert.ok(e.ctx.hubSyncT.n > 0);
    e.ctx.now += 1;
    e.ctx.refreshEarbuds();
    e.status({ noiseControl: "ambient" });
    assert.equal(e.state().noiseControl, "ambient");
});

test("earbuds: a disconnect is read in Gaming Mode too, nothing is read with the Hub off", () => {
    for (const [over, reads] of [[{}, 1], [{ gaming: true }, 1], [{ showAudioHub: false }, 0], [{ barEnabled: false }, 0]]) {
        let n = 0;
        const ctx = { hubOpenCount: 0, barEnabled: true, showAudioHub: true, gaming: false, btOn: true, btConnectedAudio: false, earbudsState: { connected: true }, earbudsEvT: { restart() { n++; } }, ...over };
        ctx.root = ctx;
        fn(ctx, bar, "shouldPollEarbuds"); fn(ctx, bar, "earbudsEvent");
        ctx.earbudsEvent();
        assert.equal(n, reads, JSON.stringify(over));
    }
});
