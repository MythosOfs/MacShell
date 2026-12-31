// Item 546 Hillclimb Waves 8 / 9 / 22 (MacBar.qml): the QML functions behind PERF-001 (in-process tone routing), PERF-002
// (keyed live-activity model), PERF-103 / BUG-124 (transcribe status socket, queued commands), PERF-114 (event-driven
// audio hub), BUG-189 (DBusMenu submenu chain), BUG-152 (Game Mode suppress), BUG-025 addendum (FX TTL), AI-PERF-011
// (banner first, triage after) run as plain JavaScript against mocks; the wiring that has no pure seam is checked by shape.
// The QML side (ToneProbe golden vs tone.sh, socket client, delegate recreation count) is tests/test_hillclimb_wave8_9_22_macbar.py.
//   node tests/test_hillclimb_wave8_9_22_macbar.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

const read = (p) => readFileSync(new URL(p, import.meta.url), "utf8");
const mbSrc = read("../MacShell/MenuBar.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const MB = new Function(`${mbSrc}\nreturn { buildLiveActivities, fmtShortClock, lruPut };`)();
const naSrc = read("../MacShell/NotifAi.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const NA = new Function(`${naSrc}\nreturn { normalizeLevel, allowsBanner };`)();
const bar = ["MacBar.qml", "MacBarScreen.qml", "BarLiveActivities.qml", "SpotlightWindow.qml"].map((f) => qmlSource(f)).join("\n");
const shell = qmlSource("ShellMain.qml");
const decor = read("../MacShell/WindowDecor.qml");
const has = (text, re, msg) => assert.ok(re.test(text), msg || `missing: ${re}`);

// the block from the first "{" after marker to its matching "}"
const probeQml = read("../MacShell/ToneProbe.qml");
function body(marker, text = bar) {
    const a = text.indexOf(marker);
    assert.ok(a >= 0, `marker not found: ${marker}`);
    let i = marker.startsWith("id: ") ? text.lastIndexOf("{", a) : text.indexOf("{", a), depth = 0;
    for (let j = i; j < text.length; j++) {
        if (text[j] === "{") depth++;
        else if (text[j] === "}" && --depth === 0) return text.slice(i, j + 1);
    }
    throw new Error(`unbalanced: ${marker}`);
}
// a root-level QML function compiled as JavaScript; bare names and root.* resolve on `scope` (scope.root = scope)
function qfn(name, scope) {
    const marker = `function ${name}(`;
    const a = bar.indexOf(marker);
    assert.ok(a >= 0, `function not found: ${name}`);
    const sig = bar.slice(a, bar.indexOf(")", a) + 1);
    scope.root = scope;
    return new Function("scope", `with (scope) { return (${sig} ${body(marker)}); }`)(scope);
}
const Qt = { rect: (x, y, width, height) => ({ x, y, width, height }), callLater: (f) => f() };

// ── PERF-002: keyed ListModel sync ──
{
    class FakeModel {
        constructor() { this.rows = []; this.ops = { insert: 0, remove: 0, move: 0, set: 0 }; }
        get count() { return this.rows.length; }
        get(i) { return this.rows[i]; }
        insert(i, row) { this.ops.insert++; this.rows.splice(i, 0, { ...row }); }
        remove(i) { this.ops.remove++; this.rows.splice(i, 1); }
        move(from, to, n) { this.ops.move++; const r = this.rows.splice(from, n); this.rows.splice(to, 0, ...r); }
        setProperty(i, k, v) { this.ops.set++; this.rows[i][k] = v; }
    }
    const sync = qfn("syncLiveActs", {});
    const m = new FakeModel();
    const opts = (t) => ({ stopwatchRunning: true, clockWinVisible: false, stopwatchMs: t * 1000, recording: true, recSecs: t });
    const ids = (list) => list.map((a) => String(a.id));
    let structural = 0;
    for (let t = 0; t < 30; t++) {
        const list = MB.buildLiveActivities(opts(t));
        const before = { ...m.ops };
        sync(m, list);
        if (t > 0) structural += (m.ops.insert - before.insert) + (m.ops.remove - before.remove) + (m.ops.move - before.move);
        assert.deepEqual(m.rows.map((r) => r.actId), ids(list), `tick ${t}: model order`);
        list.forEach((a, i) => assert.equal(m.rows[i].actText, String(a.text), `tick ${t}: text of ${a.id}`));
    }
    assert.ok(m.count >= 2, "stopwatch + recording pills present");
    assert.equal(structural, 0, "30 ticks of a running stopwatch insert / remove / move no rows (no delegate recreated)");
    // only the changed role is written per tick (stopwatch text + recording text)
    const set0 = m.ops.set;
    sync(m, MB.buildLiveActivities(opts(30)));
    assert.ok(m.ops.set - set0 <= 2, `one setProperty per changed pill, got ${m.ops.set - set0}`);
    const s1 = m.ops.set;
    sync(m, MB.buildLiveActivities(opts(30)));
    assert.equal(m.ops.set, s1, "an identical list writes no role");
    // a pill going away / coming back: removed / inserted at its place, the others keep their rows
    const rowsBefore = m.rows.slice(), ins0 = m.ops.insert;
    sync(m, MB.buildLiveActivities({ ...opts(30), recording: false }));
    assert.equal(m.ops.insert, ins0, "removing one pill inserts nothing");
    assert.ok(m.rows.every((r) => rowsBefore.includes(r)), "the remaining pills keep their rows");
    sync(m, MB.buildLiveActivities(opts(31)));
    assert.deepEqual(m.rows.map((r) => r.actId), ids(MB.buildLiveActivities(opts(31))), "a pill coming back is inserted at its place");
    sync(m, []);
    assert.equal(m.count, 0, "an empty list clears the model");
    // the Repeater draws the ListModel, delegates bind the roles
    const lab = read("../MacShell/BarLiveActivities.qml");
    has(lab, /ListModel\s*\{\s*id:\s*liveActModel\s*\}/);
    has(lab, /onActivitiesChanged:\s*barRef\.syncLiveActs\(liveActModel,\s*activities\)/);
    has(lab, /model:\s*liveActModel/);
    has(lab, /required property string actText/);
}

// ── PERF-001: tone routing to an in-process probe, tone.sh only as the fallback ──
{
    const calls = [];
    const probe = (over = {}) => ({
        ready: true, screen: { x: 1920, y: 0, width: 1920, height: 1080 },
        measure(r, ir, cb) { calls.push({ r, ir, cb }); return true; }, ...over
    });
    const mkScope = (probes) => {
        const s = {
            Qt, MenuBar: { lruPut: MB.lruPut }, toneProbes: probes, toneGen: 1, tonePending: { stale: true }, toneCache: [], toneForks: 0,
            panelTone: 0, panelToneProc: { running: false }, picks: [], forks: [], lastToneForkAt: -1e9, toneFallbackGapMs: 2000,
            pickTone(prev, v, sd, fresh) { s.picks.push({ v, sd, fresh }); return v > 0.5 ? 1 : -1; },
            runPanelTone(req) { s.forks.push(req); s.toneForks++; s.lastToneForkAt = Date.now(); }
        };
        s.fallbackTone = qfn("fallbackTone", s);
        s.measureInProcess = qfn("measureInProcess", s);
        return s;
    };
    // a panel on the right screen, inner rect given in global coordinates
    let s = mkScope([probe({ screen: { x: 0, y: 0, width: 1920, height: 1080 } }), probe()]);
    let req = { args: ["region", 2000, -20, 400, 300], fresh: true, gen: 1, key: "k1" };
    assert.equal(s.measureInProcess(req, Qt.rect(2100, 50, 200, 100)), true);
    assert.equal(calls.length, 1);
    assert.deepEqual(calls[0].r, { x: 80, y: 0, width: 400, height: 280 }, "screen-local, clamped to the screen like grim");
    assert.deepEqual(calls[0].ir, { x: 180, y: 50, width: 200, height: 100 });
    assert.equal(s.tonePending, null, "an older queued tone.sh run is superseded");
    calls[0].cb({ v: 0.8, sd: 0.1 });
    assert.deepEqual(s.picks, [{ v: 0.8, sd: 0.1, fresh: true }]);
    assert.equal(s.panelTone, 1);
    assert.deepEqual(s.toneCache, [{ key: "k1", v: 0.8, sd: 0.1 }], "a fresh measurement is cached like tone.sh's");
    assert.equal(s.toneForks, 0, "0 tone.sh forks while a probe answers");
    // a stale answer (newer area queued) is dropped; a failed grab falls back to tone.sh (queued while one runs)
    s.toneGen = 2;
    calls[0].cb({ v: 0.1, sd: 0 });
    assert.equal(s.picks.length, 1);
    s.toneGen = 1; calls[0].cb(null);
    assert.equal(s.forks.length, 1, "grab failure → tone.sh");
    s.panelToneProc.running = true; calls[0].cb(null);
    assert.equal(s.tonePending, req, "grab failure while tone.sh runs → queued");
    // A matching probe that is merely not ready yet, or is busy/backing off, is handled: keep the last tone, no tone.sh.
    const rightScreen = { x: 0, y: 0, width: 1920, height: 1080 };
    const reqR = { args: ["region", 200, -20, 400, 300], fresh: true, gen: 1, key: "k2" };
    let waiting = mkScope([probe({ screen: rightScreen, ready: false })]);
    let beforeWaiting = waiting.panelTone;
    assert.equal(waiting.measureInProcess(reqR, null), true, "not-ready probe exists: handled, no fallback");
    assert.equal(waiting.toneForks, 0);
    assert.equal(waiting.panelTone, beforeWaiting);
    let benched = mkScope([probe({ screen: rightScreen, measure: () => false })]);
    assert.equal(benched.measureInProcess(reqR, null), true, "probe busy/backoff: handled, no fallback");
    assert.equal(benched.toneForks, 0);
    let disabled = mkScope([probe({ screen: rightScreen, usable: false })]);
    assert.equal(disabled.measureInProcess(reqR, null), false, "owner disabled the probe: real fallback");
    // a disabled bar probe does not mask the Spotlight probe on the same screen
    let two = mkScope([probe({ screen: rightScreen, usable: false }), probe({ screen: rightScreen })]);
    assert.equal(two.measureInProcess(reqR, null), true);
    assert.equal(calls.length, 2);
    // no probe on that screen / no probes → false (caller runs tone.sh)
    assert.equal(mkScope([probe({ screen: rightScreen })]).measureInProcess(req, null), false, "req centre 2200 is outside 0..1920");
    { const outside = mkScope([probe({ screen: rightScreen })]); assert.equal(outside.measureInProcess(req, null), false); assert.equal(outside.toneForks, 0); }
    assert.equal(mkScope([]).measureInProcess(req, null), false);
    // live fallback is rate-limited; a fresh open may still run at once
    let rl = mkScope([]);
    rl.lastToneForkAt = Date.now();
    rl.fallbackTone({ args: req.args, fresh: false, gen: 1, key: "k" });
    assert.equal(rl.toneForks, 0, "live fallback within 2 s is skipped");
    rl.fallbackTone({ args: req.args, fresh: true, gen: 1, key: "k" });
    assert.equal(rl.toneForks, 1, "fresh panel open still falls back immediately");
    // measureArea tries the probe before the rate-limited process fallback; every tone.sh run is counted
    has(body("function measureArea("), /if \(measureInProcess\(req, inner \? Qt\.rect\(args\[5\], args\[6\], args\[7\], args\[8\]\) : null\)\) return;\s*fallbackTone\(req\);/);
    has(body("function fallbackTone("), /toneFallbackGapMs/);
    has(body("function runPanelTone("), /toneForks\+\+/);
    // both glass windows register a probe on their backdrop's texture
    has(read("../MacShell/BarToneProbe.qml"), /active: false\s*source: Qt\.resolvedUrl\("ToneProbe\.qml"\)[\s\S]*?function probe\(\) \{ active = true; return item; \}[\s\S]*?Component\.onCompleted: barRef\.toneProbeAdd\(probeLoader\)\s*Component\.onDestruction: barRef\.toneProbeDrop\(probeLoader\)/);
    const probes = bar.match(/BarToneProbe \{\s*\n(?:\s*readonly property var backdrop: [^\n]+\n)?\s*barRef: [^\n]+\n\s*tex:/g) || [];
    assert.equal(probes.length, 2, "ui + Spotlight ToneProbe");
    has(bar, /readonly property var backdrop: glassBackdrop\.item\n[^\n]*\n\s*tex: backdrop \? backdrop\.texture : null/);
    has(bar, /tex: \(spotBackdrop\.item as Backdrop\) \? \(spotBackdrop\.item as Backdrop\)\.texture : null/);
    has(read("../MacShell/assets/tone.sh"), /grim/, "tone.sh stays as the fallback");
}

// ── PERF-114: event-driven audio hub ──
{
    const timer = bar.slice(bar.indexOf("// PERF-114: the periodic read"), bar.indexOf("function earbudsEvent("));
    assert.doesNotMatch(timer, /triggeredOnStart/);
    has(timer, /interval:\s*3000\s*\n/);
    const expr = timer.match(/running:([\s\S]*?)\n\s*onTriggered/)[1];
    const running = (r) => new Function("root", `return (${expr});`)(r);
    const base = {
        barEnabled: true, showAudioHub: true, gaming: false, hubOpenCount: 0, btOn: true, btConnectedAudio: 1, discordNeedsPoll: false,
        earbudsState: { connected: true },
        shouldPollDiscord: (a, b, c) => !!(a || b || c), shouldPollEarbuds: (a, b, c, d) => !!(a || (b && c > 0) || d)
    };
    assert.equal(running({ ...base }), false, "hub closed, earbuds connected, in a call: no periodic read (was every 15 s)");
    assert.equal(running({ ...base, hubOpenCount: 1 }), true, "hub open with earbuds: their battery is polled");
    assert.equal(running({ ...base, hubOpenCount: 1, btConnectedAudio: 0, earbudsState: {} }), false, "hub open, no earbuds, Discord with a window: events only");
    assert.equal(running({ ...base, btConnectedAudio: 0, earbudsState: {}, discordNeedsPoll: true }), true, "a window-less Discord client is re-read");
    assert.equal(running({ ...base, hubOpenCount: 1, gaming: true }), false);
    has(bar, /readonly property bool discordNeedsPoll: hubOpenCount > 0 && !!discordState\.running && discordTl === null && discordLive\.streams === 0/);
    has(bar, /onDiscordEventKeyChanged: discordEvT\.restart\(\)/);
    has(bar, /onDiscordLiveChanged: applyDiscord\(\)/);
    has(bar, /onBtConnectedAudioChanged: earbudsEvent\(\)/);
    has(bar, /onBtOnChanged: earbudsEvent\(\)/);
    // the merge of the helper's status with the live PipeWire / window facts
    const merge = qfn("discordMerge", {});
    const live = (o) => ({ streams: 0, inCall: false, muted: false, deafened: null, window: false, title: "", ...o });
    let m = merge(null, live({}));
    assert.equal(m.running, false); assert.equal(m.channel, "Offline");
    m = merge({ running: true, inputVolume: 80 }, live({}));
    assert.equal(m.running, true, "a tray-only client keeps the helper's running"); assert.equal(m.channel, "Standby"); assert.equal(m.inputVolume, 80);
    m = merge({ running: false }, live({ window: true, streams: 2, inCall: true, muted: true, deafened: true, title: "Discord | #general | Friends" }));
    assert.deepEqual([m.running, m.inCall, m.muted, m.deafened, m.channel], [true, true, true, true, "#general \u00b7 Friends"]);
    m = merge({ deafened: true }, live({ window: true, title: "Vesktop" }));
    assert.equal(m.deafened, true, "deafened stays the helper's when no output stream says otherwise");
    // applyDiscord writes only on change and respects an action's optimistic state
    const s = { lastDiscordActMs: 0, discordCtlState: null, discordLive: live({}), discordState: {}, discordMerge: merge, writes: 0 };
    const apply = qfn("applyDiscord", s);
    let state = {};
    Object.defineProperty(s, "discordState", { get: () => state, set: (v) => { state = v; s.writes++; } });
    apply(); apply();
    assert.equal(s.writes, 1, "an unchanged merge is not written again");
    s.lastDiscordActMs = Date.now(); s.discordLive = live({ inCall: true });
    apply();
    assert.equal(s.writes, 1, "an action's optimistic state stands for 1.5 s");
}

// ── PERF-103 / BUG-124: transcribe status over the socket, commands queued behind a running helper ──
{
    const s = { txProcess: { running: false, isStatus: false, command: [] }, txPendingArgs: null, transcribeScript: "/x/live-transcribe.py",
                txDaemonRunning: false, txRecording: false, txBusy: false, polls: 0, sockOk: true };
    s.txStatusSock = { poll: () => { s.polls++; return s.sockOk; } };
    const txRun = qfn("txRun", s); s.txRun = txRun;
    const txRefresh = qfn("txRefresh", s);
    // idle, no daemon: the helper reads the status (and starts nothing)
    txRefresh();
    assert.deepEqual(s.txProcess.command.slice(-1), ["status"]); assert.equal(s.txProcess.isStatus, true); assert.equal(s.polls, 0);
    // a start arriving while the status read runs is queued, a status is not
    assert.equal(txRun(["start", "--source", "mic"]), false);
    assert.deepEqual(s.txPendingArgs, ["start", "--source", "mic"]);
    txRun(["status"]);
    assert.deepEqual(s.txPendingArgs, ["start", "--source", "mic"], "a status read does not replace a queued command");
    txRefresh();
    assert.equal(s.polls, 0, "no refresh while a command is queued");
    // recording: one socket request per refresh, no process (60 forks/min → 0)
    s.txProcess.running = false; s.txPendingArgs = null; s.txRecording = true; s.txDaemonRunning = true;
    let forks = 0;
    s.txProcess = new Proxy({ running: false, isStatus: false, command: [] }, { set(t, k, v) { if (k === "running" && v) forks++; t[k] = v; return true; } });
    for (let i = 0; i < 60; i++) txRefresh();
    assert.equal(forks, 0); assert.equal(s.polls, 60);
    // no socket answer (poll false): the helper again
    s.sockOk = false; txRefresh();
    assert.equal(forks, 1);
    has(body("id: txProcess"), /onExited: if \(txPendingArgs\) \{ var a = txPendingArgs; txPendingArgs = null; Qt\.callLater\(function \(\) \{ txRun\(a\); \}\); \}/);
    has(body("id: txProcess"), /if \(txProcess\.isStatus && txPendingArgs\) return;/);
    has(bar, /TxStatusClient \{\s*id: txStatusSock\s*path: txBackend\.txSockPath/);
    has(bar, /onFailed: if \(!txProcess\.running && !txPendingArgs\) txRun\(\["status"\]\)/);
    // the daemon answers {"cmd":"status"} on this socket and the CLI adds running: true (what the client sets too)
    const lt = read("../MacShell/assets/live-transcribe.py");
    has(lt, /SOCKET_NAME = "live-transcribe\.sock"/);
    has(lt, /path = _env_get\(b"MACSHELL_TRANSCRIBE_SOCKET", None\)/);
    has(lt, /if path is None:\s*\n\s*rd = _env_get\(b"XDG_RUNTIME_DIR"\) or _runtime_dir\(\)\s*\n\s*path = rd\.rstrip\("\/"\) \+ "\/macshell\/" \+ SOCKET_NAME/);
    has(bar, /o\.running = true;/);
}

// ── BUG-189: the open submenu chain survives a DBusMenu refresh ──
{
    const remap = qfn("remapMenuStack", {});
    const recent = [{ label: "a.txt" }], view = [{ label: "Zoom" }];
    const oldModel = [{ label: "File", dbusId: 1, children: [{ label: "Open Recent", dbusId: 5, children: recent }] }, { label: "View", dbusId: 2, children: view }];
    const stack = [{ title: "File", items: oldModel[0].children }, { title: "Open Recent", items: recent }];
    const recent2 = [{ label: "a.txt" }, { label: "b.txt" }];
    const newModel = [{ label: "Datei", dbusId: 1, children: [{ label: "Zuletzt", dbusId: 5, children: recent2 }] }, { label: "View", dbusId: 2, children: view }];
    assert.deepEqual(remap(stack, oldModel, newModel), [{ title: "Datei", items: newModel[0].children }, { title: "Zuletzt", items: recent2 }],
        "matched by DBusMenu id (relabelled, refilled)");
    const gone = [{ label: "File", dbusId: 1, children: [{ label: "Close", dbusId: 9 }] }];
    assert.deepEqual(remap(stack, oldModel, gone), [{ title: "File", items: gone[0].children }], "Open Recent is gone: the chain is cut there");
    assert.deepEqual(remap(stack, oldModel, [{ label: "View", dbusId: 2, children: view }]), [], "File is gone: nothing stays open");
    const noIds = (m) => JSON.parse(JSON.stringify(m), (k, v) => (k === "dbusId" ? undefined : v));
    const o2 = noIds(oldModel), n2 = noIds(newModel);
    n2[0].label = "File";
    assert.deepEqual(remap([{ title: "File", items: o2[0].children }], o2, n2), [{ title: "File", items: n2[0].children }], "label match without ids");
    assert.deepEqual(remap([], oldModel, newModel), []);
    // the bridge's live-update events keep the stack only for the same menu; submenus that open get AboutToShow
    has(bar, /msg\.type === "layoutUpdated" \|\| msg\.type === "itemsUpdated"/);
    has(bar, /root\.dbusMenuKeepStack = root\.dbusMenuLiveUpdate && String\(msg\.service \|\| ""\) === root\.dbusMenuService/);
    has(bar, /ui\.menuSubStack = barRef\.dbusMenuKeepStack \? barRef\.remapMenuStack\(ui\.menuSubStack, ui\.menuModel, next\) : \[\];/);
    has(bar, /barRef\.dbusAboutToShow\(parentItems\[i\]\.dbusId\)/);
    has(body("function dbusAboutToShow("), /cmd: "aboutToShow", service: dbusMenuService, path: dbusMenuPath, id: Number\(id\)/);
    has(read("../MacShell/assets/appmenu-bridge.py"), /cmd == "aboutToShow"/, "the bridge implements aboutToShow");
}

// ── BUG-152: Game Mode off while a game is detected stays off for the session ──
{
    const s = { gamingMode: false, gamingAutoActive: true, gamingAutoSuppressed: false };
    Object.defineProperty(s, "gaming", { get: () => s.gamingMode || s.gamingAutoActive });
    const toggle = qfn("toggleGaming", s);
    toggle();
    assert.deepEqual([s.gaming, s.gamingAutoSuppressed], [false, true]);
    toggle();
    assert.deepEqual([s.gaming, s.gamingMode, s.gamingAutoSuppressed], [true, true, false], "on again by hand lifts the suppression");
    toggle();
    assert.deepEqual([s.gaming, s.gamingAutoSuppressed], [false, false], "a manual-only Game Mode does not suppress detection");
    assert.equal((bar.match(/root\.gamingAutoActive = root\.gamingAuto && !root\.gamingAutoSuppressed && MenuBar\.isFullscreenGame/g) || []).length, 1);
    has(bar, /onGamingAutoChanged: \{ gamingAutoSuppressed = false;/);
    has(bar, /case "gaming": barRef\.toggleGaming\(\); return;/);
}
// the Control Center tile and `ipc call gaming toggle|on|off` go through toggleGaming() too: switched off while a game
// is auto-detected, the next detection pass must not turn it back on
{
    const cc = read("../MacShell/ControlCenterPanel.qml");
    const tileSrc = body("id: cGaming", cc), click = tileSrc.match(/onClicked: (.+)$/m);
    assert.ok(click, "Game Mode tile onClicked");
    const tile = new Function("barCtx", click[1].trim() === "{" ? body("onClicked:", tileSrc) : click[1]);
    const a = shell.indexOf('target: "gaming"');
    assert.ok(a >= 0, "gaming IpcHandler");
    const ipcSrc = body("IpcHandler", shell.slice(shell.lastIndexOf("IpcHandler", a)));
    const ipc = {};
    for (const m of ipcSrc.matchAll(/function (\w+)\(\): void \{ (.*) \}$/gm)) ipc[m[1]] = new Function("macBar", m[2]);
    assert.deepEqual(Object.keys(ipc).sort(), ["off", "on", "toggle"]);
    const fresh = () => {
        const s = { gamingMode: false, gamingAuto: true, gamingAutoActive: false, gamingAutoSuppressed: false };
        Object.defineProperty(s, "gaming", { get: () => s.gamingMode || s.gamingAutoActive });
        s.toggleGaming = qfn("toggleGaming", s);
        s.detect = () => { s.gamingAutoActive = s.gamingAuto && !s.gamingAutoSuppressed && true; };  // a fullscreen game
        s.detect();
        return s;
    };
    for (const [name, off] of [["tile", tile], ["ipc toggle", ipc.toggle], ["ipc off", ipc.off]]) {
        const s = fresh();
        assert.equal(s.gaming, true, `${name}: game detected`);
        off(s);
        s.detect();
        assert.deepEqual([s.gaming, s.gamingAutoSuppressed], [false, true], `${name}: stays off over the next detection`);
    }
    for (const [name, on] of [["tile", tile], ["ipc toggle", ipc.toggle], ["ipc on", ipc.on]]) {
        const s = fresh();
        s.toggleGaming();
        s.detect();
        on(s);
        s.detect();
        assert.deepEqual([s.gaming, s.gamingMode, s.gamingAutoSuppressed], [true, true, false], `${name}: on again by hand lifts the suppression`);
    }
    { const s = fresh(); ipc.on(s); assert.deepEqual([s.gaming, s.gamingMode], [true, true], "ipc on while auto-active pins it on"); }
    { const s = fresh(); s.gamingAutoActive = false; ipc.off(s); assert.deepEqual([s.gaming, s.gamingAutoSuppressed], [false, false], "ipc off when already off changes nothing"); }
}

// ── BUG-025 addendum: FX rates refresh after 6 h ──
{
    const s = { fxRates: null, fxRequested: false, fxFetchedMs: 0, fxTtlMs: 6 * 3600e3, fxProc: { running: false }, starts: 0 };
    const proc = s.fxProc;
    Object.defineProperty(proc, "running", { get: () => proc._r || false, set: (v) => { if (v) s.starts++; proc._r = v; } });
    const ensure = qfn("ensureFxRates", s);
    ensure(); assert.equal(s.starts, 1, "first query fetches");
    ensure(); assert.equal(s.starts, 1, "not twice while running");
    proc.running = false;
    s.fxRates = { EUR: 0.9 }; s.fxFetchedMs = Date.now() - 3600e3;
    ensure(); assert.equal(s.starts, 1, "1 h old rates are used");
    s.fxFetchedMs = Date.now() - 7 * 3600e3;
    ensure(); assert.equal(s.starts, 2, "7 h old rates are fetched again");
    proc.running = false;              // that fetch failed (offline): the stale rates stay, the next query retries
    ensure(); assert.equal(s.starts, 3);
    has(bar, /if \(o && o\.rates && o\.rates\.EUR\) \{ fxRates = o\.rates; fxFetchedMs = Date\.now\(\); \}/);
}

// ── AI-PERF-011 / AI-BUG-006: the banner is inserted before the triage answers ──
{
    const log = [];
    let pending = null;
    const s = {
        notifOpen: false, notifRefs: { 7: "n7" }, NotifAiLogic: NA,
        notifAi: { aiEnabled: true, priorityOn: true, triage(rec, cb) { log.push("triage"); pending = cb; } },
        notifToastInsert: (rec, id) => log.push(`insert ${id}`), notifToastRemove: (id) => log.push(`remove ${id}`),
        notifSetTriageLevel: (id, l) => log.push(`level ${id} ${l}`)
    };
    const post = qfn("notifPostToast", s);
    post({ app: "Mail", urgency: 1 }, "n7", 7, true);
    assert.deepEqual(log, ["triage", "insert 7"], "banner shown at once (0 ms), triage queued first");
    pending({ ok: true, level: "low" });
    assert.deepEqual(log.slice(2), ["remove 7", "level 7 low"], "a level without a banner takes it down, then stores the level");
    log.length = 0; post({ app: "Mail", urgency: 1 }, "n7", 7, true); pending({ ok: true, level: "urgent" });
    assert.deepEqual(log, ["triage", "insert 7", "level 7 urgent"]);
    log.length = 0; post({ app: "Mail", urgency: 1 }, "n7", 7, true); pending({ ok: false });
    assert.deepEqual(log, ["triage", "insert 7"], "model unavailable: the banner stays");
    log.length = 0; post({ app: "Mail", urgency: 1 }, "n7", 7, true); s.notifRefs[7] = "other"; pending({ ok: true, level: "low" });
    assert.deepEqual(log, ["triage", "insert 7"], "a replaced notification ignores the old triage");
    log.length = 0; s.notifAi.priorityOn = false; post({ app: "Mail" }, "n7", 7, true);
    assert.deepEqual(log, ["insert 7"]);
}

// ── BUG-109, Spotlight reset, PERF-119 ──
{
    const wd = body("id: spPreviewWatchdog");
    has(wd, /interval: 4000/); has(wd, /running: fileSearchProc\.running && root\.spPreviewInFlight/); has(wd, /fileSearchProc\.running = false;/);
    has(wd, /root\.spPreviewData = \{ ok: false, text: "" \}/);
    has(body("function spResetClosed("), /spotContent\.request\(""\)/);
    // window decorations follow the title-only client list too (no full glass rebuild per title change)
    has(shell, /property var decorClients: \[\]/);
    has(shell, /onGlassClientsChanged: decorClients = glassClients/);
    has(shell, /decorClients = ipcObjects\(ts, "address"\);/);
    has(decor, /readonly property var clients: hub \? \(hub\.decorClients \|\| \[\]\) : \[\]/);
}

// ── a handler set twice on one object ("Property value set multiple times") fails the whole MacBar type at load time, which
// qmllint does not report: every object's direct onXxx: handlers must be unique ──
for (const [name, text] of [["MacBar.qml", qmlSource("MacBar.qml")], ["MacBarScreen.qml", qmlSource("MacBarScreen.qml")], ["shell.qml", shell], ["WindowDecor.qml", decor]]) {
    const stack = [new Map()];
    let line = 1, i = 0, atLineStart = true;
    while (i < text.length) {
        const ch = text[i];
        if (ch === "\n") { line++; atLineStart = true; i++; continue; }
        if (text.startsWith("//", i)) { while (i < text.length && text[i] !== "\n") i++; continue; }
        if (text.startsWith("/*", i)) { const e = text.indexOf("*/", i + 2); line += (text.slice(i, e).match(/\n/g) || []).length; i = e + 2; continue; }
        if (ch === '"' || ch === "'" || ch === "`") {
            for (i++; i < text.length && text[i] !== ch; i++) { if (text[i] === "\\") i++; else if (text[i] === "\n") line++; }
            i++; atLineStart = false; continue;
        }
        if (atLineStart && /\s/.test(ch)) { i++; continue; }
        if (atLineStart) {
            const m = /^(on[A-Z]\w*)\s*:/.exec(text.slice(i, i + 80));
            if (m) {
                const seen = stack[stack.length - 1];
                assert.ok(!seen.has(m[1]), `${name}:${line}: ${m[1]} already set on this object at line ${seen.get(m[1])}`);
                seen.set(m[1], line);
            }
        }
        atLineStart = false;
        if (ch === "{") stack.push(new Map());
        else if (ch === "}") stack.pop();
        i++;
    }
}

// ── PERF-001: ToneProbe's stats run as a generator, one row per step, so a big panel never blocks the GUI thread (a single
// call was ~100-250 ms of V4 for Spotlight / a large menu); the result equals a plain sort()-based reference ──
{
    const toneStats = new Function(`return function* toneStats(d, gw, gh, rect, inner) ${body("function* toneStats(", probeQml)};`)();
    function reference(d, gw, gh, rect, inner) {
        const R = [], G = [], B = [], n = gw * gh;
        for (let o = 0; o < n * 4; o += 4) { R.push(d[o] / 255); G.push(d[o + 1] / 255); B.push(d[o + 2] / 255); }
        const dev = (c) => { const m = c.reduce((a, b) => a + b, 0) / n; return Math.sqrt(Math.max(0, c.reduce((a, b) => a + b * b, 0) / n - m * m)); };
        const median = (c, x0, y0, w, h) => {
            let sum = 0;
            for (let py = 0; py < h; py++)
                for (let px = 0; px < w; px++) {
                    const v = [];
                    for (let dy = -1; dy <= 1; dy++)
                        for (let dx = -1; dx <= 1; dx++)
                            v.push(c[(y0 + Math.min(h - 1, Math.max(0, py + dy))) * gw + x0 + Math.min(w - 1, Math.max(0, px + dx))]);
                    sum += v.sort((a, b) => a - b)[4];
                }
            return sum / (w * h);
        };
        const luma = (x0, y0, w, h) => 0.299 * median(R, x0, y0, w, h) + 0.587 * median(G, x0, y0, w, h) + 0.114 * median(B, x0, y0, w, h);
        let mo = luma(0, 0, gw, gh);
        const cx = Math.trunc((inner.x - rect.x) * gw / rect.width), cy = Math.trunc((inner.y - rect.y) * gh / rect.height);
        const cw = Math.trunc(inner.width * gw / rect.width), ch = Math.trunc(inner.height * gh / rect.height);
        mo = (mo * n - luma(cx, cy, cw, ch) * cw * ch) / (n - cw * ch);
        return { v: mo, sd: 0.299 * dev(R) + 0.587 * dev(G) + 0.114 * dev(B) };
    }
    let seed = 12345;
    const rnd = () => (seed = (seed * 1103515245 + 12345) >>> 0) / 4294967296;
    for (const [gw, gh, ties] of [[22, 37, false], [68, 42, true], [240, 160, false], [272, 168, true]]) {
        const d = Array.from({ length: gw * gh * 4 }, () => (ties ? Math.floor(rnd() * 3) * 120 : Math.floor(rnd() * 256)));
        const rect = Qt.rect(0, 0, gw * 10, gh * 10), inner = Qt.rect(gw * 2.5, gh * 2.5, gw * 5, gh * 5);
        const it = toneStats(d, gw, gh, rect, inner);
        let r, steps = 0;
        while (!(r = it.next()).done) steps++;
        assert.ok(steps >= gh * 4, `${gw}x${gh}: ${steps} steps, expected one per row of every pass`);
        const ref = reference(d, gw, gh, rect, inner);
        assert.ok(Math.abs(r.value.v - ref.v) < 1e-12 && Math.abs(r.value.sd - ref.sd) < 1e-12, `${gw}x${gh}: ${JSON.stringify(r.value)} vs ${JSON.stringify(ref)}`);
    }
    has(probeQml, /function step\(\) \{[\s\S]{0,200}stats\.next\(\)[\s\S]{0,120}Date\.now\(\) - t0 >= 4/, "step() runs the generator in <= 4 ms slices");
    has(probeQml, /tp\.stats = tp\.toneOnce\(c\.getImageData\(/);
    // Item 746: the poll of an open panel computes only when the pixels or the area changed, and then gives toneStats' result
    let runs = 0;
    const counted = function* (...a) { runs++; return yield* toneStats(...a); };
    const makeOnce = new Function("toneStats", "diffOnly", "count", `let last = null; return function* toneOnce(d, j) ${body("function* toneOnce(", probeQml).replace(/\bruns\b/g, "count()")};`);
    const once = makeOnce(counted, false, () => runs);
    const run = (it) => { let r; while (!(r = it.next()).done); return r.value; };
    const px = (v) => { const d = new Uint8ClampedArray(22 * 37 * 4).fill(90); d[1500] = v; return d; };
    const qrect = (...a) => Object.assign(Qt.rect(...a), { toString: () => `QRectF(${a.join(", ")})` });      // as QML prints it
    const area = (x) => ({ gw: 22, gh: 37, rect: qrect(x, 0, 220, 370), inner: qrect(x + 55, 90, 110, 180) });
    for (const [v, x, want] of [[10, 0, 1], [10, 0, 1], [250, 0, 2], [250, 0, 2], [250, 40, 3], [10, 40, 4]]) {
        assert.deepEqual(run(once(px(v), area(x))), run(toneStats(px(v), 22, 37, area(x).rect, area(x).inner)));
        assert.equal(runs, want, `pixel ${v}, area ${x}: ${runs} computations`);
    }
    // an owner that only asks for changes gets a new result per change and never pays for the statistics
    let measured = 0;
    const diff = makeOnce(() => assert.fail("tone statistics computed"), true, () => measured);
    const seen = [10, 10, 250, 250, 10].map((v) => { measured++; return run(diff(px(v), area(0))).v; });
    assert.deepEqual(seen, [1, 1, 3, 3, 5]);
}

console.log("test_hillclimb_wave8_9_22_macbar.mjs: ok");
