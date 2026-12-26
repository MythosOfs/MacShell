// Item 546 Hillclimb Wave 3 (MacBar.qml / MenuBar.js): the pure helpers behind E2E-BUG-003/004, BUG-013/022/030 and the
// Spotlight side effects, the wiring of the queued processes, and the shell scripts run for real against stub tools in a
// private temp dir (screenshot names, recorder clean-up, clipboard lists, glass proxy prune, wallpaper --prepare limit).
//   node tests/test_hillclimb_wave3_macbar.mjs
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdtempSync, mkdirSync, readdirSync, existsSync, copyFileSync, chmodSync, utimesSync, rmSync } from "node:fs";
import { spawnSync, spawn } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { qmlSource } from "./qml_source.mjs";

const STRICT_TIMING = process.env.MACSHELL_STRICT_TIMING === "1";
const timingBudget = (strictMs) => STRICT_TIMING ? strictMs : Math.max(strictMs * 5, 10000);

const mbSrc = readFileSync(new URL("../MacShell/MenuBar.js", import.meta.url), "utf8").replace(/^\s*\.pragma\s+library\s*/m, "");
const MB = new Function(`${mbSrc}\nreturn { normalizeAddr, isFocusReturn, shouldDismissOnHyprEvent, spotHomeQuery, monitorRuleLua,
    luaString, lruGet, lruPut, deviceSinks, POINTER_REFOCUS_DISPATCH };`)();
const bar = ["MacBar.qml", "MacBarScreen.qml"].map((f) => f === "MacBar.qml" ? qmlSource(f) : readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8")).join("\n");
const waitUntil = async (cond, timeout = timingBudget(1000), step = 5) => {
    const end = Date.now() + timeout;
    while (!cond()) {
        if (Date.now() >= end) return false;
        await new Promise((r) => setTimeout(r, step));
    }
    return true;
};
const alivePid = (pid) => { try { return !/^\d+ \(.*\) Z /m.test(readFileSync(`/proc/${pid}/stat`, "utf8")); } catch { return false; } };
// a regex check on (large) QML text that reports the pattern, not the whole file
const has = (text, re, msg) => assert.ok(re.test(text), msg || `missing: ${re}`);

// the QML text between two markers (inclusive start)
function slice(start, end, from = 0) {
    const a = bar.indexOf(start, from);
    assert.ok(a >= 0, `marker not found: ${start}`);
    const b = bar.indexOf(end, a + start.length);
    assert.ok(b >= 0, `end marker not found after: ${start}`);
    return bar.slice(a, b + end.length);
}
// a QML JS expression (string concatenation / array of strings) evaluated as JavaScript
const jsValue = (expr) => new Function(`return (${expr});`)();
// the body of a QML function / handler: from its opening brace to the matching closing brace
function body(marker) {
    const a = bar.indexOf(marker);
    assert.ok(a >= 0, `marker not found: ${marker}`);
    // an object declared by its id ("id: x") is the block the id sits in; a function/handler is the block that follows it
    let i = marker.startsWith("id: ") ? bar.lastIndexOf("{", a) : bar.indexOf("{", a), depth = 0;
    for (let j = i; j < bar.length; j++) {
        if (bar[j] === "{") depth++;
        else if (bar[j] === "}" && --depth === 0) return bar.slice(i, j + 1);
    }
    throw new Error(`unbalanced: ${marker}`);
}

// ── E2E-BUG-004: the focus returning to the window the panel opened over does not close it ──
const origin = "5575cf9300b0";
assert.equal(MB.normalizeAddr(" 0x5575CF9300B0 "), origin);
assert.equal(MB.isFocusReturn("activewindowv2", "0x" + origin, origin), true);
assert.equal(MB.isFocusReturn("activewindowv2", origin.toUpperCase(), "0x" + origin), true);
assert.equal(MB.isFocusReturn("activewindowv2", "deadbeef", origin), false, "another window is a real click away");
assert.equal(MB.isFocusReturn("activewindowv2", "", ""), false, "an empty address never counts as the origin");
assert.equal(MB.isFocusReturn("workspacev2", origin, origin), false);
// the event burst Hyprland sends when Spotlight lets go of the keyboard right after the Control Center opened (probe log)
const dismissed = (events, from) => events.some(([n, d]) => MB.shouldDismissOnHyprEvent(n, d) && !MB.isFocusReturn(n, d, from));
const spotlightLetGo = [["activewindow", ","], ["activewindowv2", ""], ["activewindow", "fw-alpha,Alpha"], ["activewindowv2", origin]];
assert.equal(dismissed(spotlightLetGo, origin), false, "focus back to the origin window keeps the Control Center open");
assert.equal(dismissed([["activewindowv2", "beef01"]], origin), true, "a click into another window still closes it");
assert.equal(dismissed([["workspacev2", "2,2"]], origin), true, "a workspace switch still closes it");
has(bar, /if \(pop !== ""\) popOrigin = barRef\.lastWindowAddr;/, "a panel remembers the window it opened over");
has(bar, /MenuBar\.shouldDismissOnHyprEvent\([^\n]*\)\s*\n\s*&& !MenuBar\.isFocusReturn\([^\n]*ui\.popOrigin\)\) ui\.pop = "";/,
    "the Hyprland dismiss handler skips the focus return");
// a stale configure after the resize steps (the 28 px strip while the Control Center is open) is undone before it renders
{
    const heal = slice("target: win.layerLag === 0 ? ui.Window.window : null", "w.update();");
    has(heal, /function onHeightChanged\(\)/);
    has(heal, /w\.height === win\.wantH\) return;[\s\S]*win\.layerLag = win\.lagFrames;[\s\S]*w\.height = win\.wantH;/, "the wrong size is reverted at once");
    has(body("function onAfterAnimating()"), /w\.update\(\);\s*\/\/ also after the last step/, "the last resize step still renders a frame");
    // a late afterAnimating after the last step used to drive layerLag to -1, which switched the heal above off for good
    has(body("function onAfterAnimating()"), /^\{\s*var w = ui\.Window\.window;\s*if \(win\.layerLag <= 0\) return;/, "the step counter never goes below 0");
}

// ── E2E-BUG-003: after the layer shrinks the cursor is re-placed so Hyprland hands the pointer to the window below ──
assert.equal(MB.POINTER_REFOCUS_DISPATCH, "hl.dsp.cursor.move({ x = hl.get_cursor_pos().x, y = hl.get_cursor_pos().y })");
has(body("onWantHChanged: {"), /if \(wantH < layerH\) pointerRefocus = true;/);
has(body("function onAfterAnimating() {"),
    /win\.layerH = win\.wantH;\s*\n\s*if \(win\.pointerRefocus\) \{ win\.pointerRefocus = false; if \(!ui\.modalOpen\) Hyprland\.dispatch\(MenuBar\.POINTER_REFOCUS_DISPATCH\); \}/);

// ── BUG-003/015: homeItems is a pure function; its lookups run from the query change, once per query ──
const homeItems = body("function homeItems(");
for (const call of ["lookupWord(", "updateFileSearch(", "ensureFxRates("]) assert.ok(!homeItems.includes(call), `homeItems must not call ${call}`);
has(body("onSpQueryChanged:"), /barRef\.homeQueryEffects\(MenuBar\.spotHomeQuery\(spMode, spQuery, spScope\)\)/);
has(bar, /onSpScopeChanged:[^\n]*homeQueryEffects\(MenuBar\.spotHomeQuery\(spMode, spQuery, spScope\)\)/);
assert.equal(MB.spotHomeQuery("files", "kit", "all"), "file kit");
assert.equal(MB.spotHomeQuery("", "kit", "all"), "kit");
assert.equal(MB.spotHomeQuery("", "kit", "files"), "file kit");
assert.equal(MB.spotHomeQuery("", "find x", "apps"), "find x");
assert.equal(MB.spotHomeQuery("", "kit", "apps"), null);
assert.equal(MB.spotHomeQuery("", "  ", "all"), null);
for (const m of ["actions", "clip", "emoji"]) assert.equal(MB.spotHomeQuery(m, "kit", "all"), null);
// BUG-003/006: a finished lookup is not repeated, a stale one never lands, and a pending one restarts for the newest word
has(body("function lookupWord("), /if \(clean === dictQuery && \(dictPending \|\| clean === dictDoneWord\)\) return;/);
const dictExit = body("id: dictProc");
has(dictExit, /onExited[\s\S]*dictDebounce\.restart\(\)/, "dictProc restarts the newest lookup when it exits");
// BUG-025: a failed rate fetch may be retried
has(body("id: fxProc"), /onExited[^\n]*if \(!fxRates\) fxRequested = false/);

// ── BUG-002/005: one screenshot save / one wallpaper apply at a time, later ones queue ──
has(body("id: shotSaveProc"), /onExited: [^\n]*Qt\.callLater\(root\.shotRunNext\)/);
has(body("function shotRunNext("), /if \(shotSaveProc\.running[\s\S]*shotQueue/);
const wpRunCalls = bar.match(/wpApplyProc\.command\s*=/g) || [];
assert.equal(wpRunCalls.length, 1, "wpApplyProc is only ever started through wpRun");
has(body("function wpRun("), /if \(wpApplyProc\.running\) \{ wpApplyPending = cmd; return; \}/);
has(body("id: wpApplyProc"), /var next = root\.wpApplyPending;\s*\n\s*if \(next\) \{ root\.wpApplyPending = null; Qt\.callLater\(root\.wpRun, next\); return; \}/);

// ── BUG-017: hyprsunset restarts once the old one has exited ──
has(body("id: nightProc"), /onExited[^\n]*root\.nightRestart = false/);

// ── BUG-013: mirroring goes through hl.monitor and puts the saved rule back ──
assert.ok(!/"keyword",\s*"monitor"|keyword monitor/.test(bar), "no hyprctl keyword monitor left");
has(body("function mirrorMonitors("), /"hyprctl", "eval", MenuBar\.monitorRuleLua\(/);
has(body("function stopMirroring("), /MenuBar\.monitorRuleLua\(mirrorDest, mirrorPrevMon, ""\)/);
assert.equal(MB.monitorRuleLua("DP-2", null, "DP-1"),
    'hl.monitor({ output = "DP-2", mode = "preferred", position = "auto", scale = 1, mirror = "DP-1" })');
assert.equal(MB.monitorRuleLua("DP-2", { width: 2560, height: 1440, refreshRate: 59.951, x: -2560, y: 0, scale: 1.25, transform: 1 }, ""),
    'hl.monitor({ output = "DP-2", mode = "2560x1440@59.951", position = "-2560x0", scale = 1.25, transform = 1 })');
assert.equal(MB.monitorRuleLua("DP-2", null, ""), 'hl.monitor({ output = "DP-2", mode = "preferred", position = "auto", scale = 1 })');

// ── BUG-030: names go into Lua as string literals that cannot break out ──
has(body("function hlWorkspace("), /MenuBar\.luaString\(/);
const nasty = ['a"b\\c', 'x"); os.execute("touch /tmp/pwn") --', "line\nbreak", "Arbeit é ✓", "]]--[["];
for (const s of nasty) assert.ok(!/[\n\r]/.test(MB.luaString(s)), "a literal stays on one line");
const luaRoundtrip = `io.write(table.concat({${nasty.map((s) => MB.luaString(s)).join(", ")}}, string.char(0)))`;
const luaExpect = nasty.join("\0");
for (const luaBin of ["lua", "luajit"]) {
    const r = spawnSync(luaBin, ["-e", luaRoundtrip], { encoding: "utf8" });
    if (r.error && r.error.code === "ENOENT") continue;
    assert.equal(r.status, 0, `${luaBin}: ${r.stderr}`);
    assert.equal(r.stdout, luaExpect, `${luaBin} roundtrips Lua string literals unchanged`);
}

// ── BUG-022: the tone cache keeps the 64 most recently used areas ──
let cache = [];
for (let i = 0; i < 100; i++) cache = MB.lruPut(cache, { key: "k" + i, v: i }, 64);
assert.equal(cache.length, 64);
assert.equal(cache[0].key, "k36");
assert.equal(MB.lruGet(cache, "k10"), null);
assert.equal(MB.lruGet(cache, "k36").v, 36, "a hit is returned (and is now the most recently used)");
cache = MB.lruPut(cache, { key: "new", v: 0 }, 64);
assert.ok(MB.lruGet(cache, "k36"), "a recently used entry survives the next eviction");
assert.equal(MB.lruGet(cache, "k37"), null, "the least recently used one goes");
cache = MB.lruPut(cache, { key: "new", v: 7 }, 64);
assert.equal(cache.filter((e) => e.key === "new").length, 1, "a key is stored once");
has(bar, /MenuBar\.lruPut\(root\.toneCache, [^\n]*, 64\)/);
has(bar, /function onFocusedWsIdChanged\(\) \{ root\.toneCache = \[\]; \}/, "another Space in front clears the cache");

// ── BUG-023/024: LocalSend / KDE Connect match their exact process names ──
assert.ok(bar.includes('["pkill", "-x", "localsend|localsend_app"]'));
assert.ok(bar.includes("pgrep -x kdeconnectd"));
assert.ok(!/pkill -f[^\n]*(localsend|kdeconnect)/.test(bar));

// ── BUG-027: translated strings with placeholders ──
assert.ok(bar.includes('I18n.tr("Copied %1").arg(tm)'));
assert.ok(bar.includes('I18n.tr("Copied Yesterday, %1").arg(tm)'));
assert.ok(!/I18n\.tr\("Copied "\) \+/.test(bar));

// ── BUG-028: the terminal is an argument, not shell text ──
const help = body("function helpFor(");
has(help, /exec \$1 -e man/);
assert.ok(!/"sh", "-c", [^\n]*\+ *root\.terminal/.test(help), "the terminal name is never pasted into sh -c");

// ── BUG-029 / PERF-019: lock-screen notifications: one writer at a time, newest pending list written next ──
has(body("function lockNotifWrite("), /lockNotifRun\(JSON\.stringify\(out\) \+ "\\n"\);/);
has(body("function lockNotifRun("), /if \(lockNotifProc\.running\) \{ lockNotifPending = text; return; \}/);
has(body("id: lockNotifProc"), /root\.lockNotifPending = ""; Qt\.callLater\(root\.lockNotifRun, next\);/);

// ── BUG-034 / PERF-016 / PERF-008 / PERF-014 / PERF-017 ──
has(bar, /readonly property bool debugLog: !!Quickshell\.env\("MACSHELL_DEBUG"\)/);
assert.ok(!bar.includes("Hyprland.refreshWorkspaces()"), "workspace events are not followed by a redundant refresh");
assert.ok(!/function refreshActive\(\)[^\n]*awProc\.running = true/.test(bar), "focus changes read the IPC, not hyprctl");
has(body("function readActive("), /MenuBar\.ipcActiveWindow\(Hyprland\.toplevels\.values, root\.gameActiveAddr\)/);
has(bar, /PwObjectTracker \{ objects: root\.popCount > 0 \|\| \(root\.showAudioHub && !root\.gaming\) \? omValues\(Pipewire\.nodes\) : \[\] \}/);
has(bar, /running: root\.barEnabled && root\.showAudioHub && !root\.gaming\s*\n\s*&& \(root\.shouldPollDiscord\(/);

// PERF-017 review: with the full node list unbound (Game Mode, or no audio hub, no popover) a Bluetooth headset that
// connects must still get bound, or btSinkScan sees ready === false forever and retries every 1.5 s without switching.
// Every PwObjectTracker's objects expression is evaluated against fake state; a node counts as bound when any tracker
// lists it, then the real btSinkScan body runs on the result.
{
    const trackers = [...bar.matchAll(/PwObjectTracker \{ objects: ([^\n]+) \}/g)].map((m) => m[1]);
    assert.ok(trackers.length >= 4, "PwObjectTracker declarations found");
    const trackerFns = trackers.map((expr) => new Function("s", `with (s) { return (${expr}); }`));
    const evalBound = (state, nodes) => {
        const scope = { ...state, root: state, Pipewire: { nodes: { values: nodes }, linkGroups: { values: [] } }, MenuBar: MB,
            omValues: (m) => (m ? m.values : []) };
        const bound = new Set();
        for (const fn of trackerFns) for (const o of fn(scope) || []) bound.add(o);
        return bound;
    };
    const sb = bar.indexOf("{", bar.indexOf("function btSinkScan(")) + 1;
    let se = sb;
    for (let d = 1; d > 0; se++) d += bar[se] === "{" ? 1 : bar[se] === "}" ? -1 : 0;
    const scan = new Function("root", "nodes", "now", "with (root) {" + bar.slice(sb, se - 1) + "}");
    const props = { alsa: { "device.api": "alsa" }, buds: { "device.api": "bluez5", "api.bluez5.profile": "a2dp-sink" },
        spk: { "device.bus": "bluetooth", "api.bluez5.address": "11:22:33:44:55:66" } };
    // a PipeWire node: name and type from the registry, properties only once a tracker binds it
    const node = (name, kind, p) => ({ name, isSink: kind !== "source", isStream: kind === "stream", ready: false, real: p || {}, properties: {} });
    const bind = (nodes, bound) => nodes.forEach((n) => { n.ready = bound.has(n); n.properties = n.ready ? n.real : {}; });
    for (const state of [{ popCount: 0, showAudioHub: true, gaming: true }, { popCount: 0, showAudioHub: false, gaming: false }]) {
        const alsa = node("alsa_output.pci.analog-stereo", "sink", props.alsa);
        const game = node("game", "stream", {});
        const mic = node("alsa_input.pci.analog-stereo", "source", {});
        const st = { btSinkSeen: {}, btSinkPrimed: false, btSinkProf: {} };
        let nodes = [alsa, game, mic];
        bind(nodes, evalBound(state, nodes));
        assert.equal(game.ready, false, "streams stay unbound while nothing reads them (PERF-017)");
        assert.equal(alsa.ready, true, "outputs are always bound");
        assert.equal(scan(st, nodes, 0).node, null);
        for (const [i, nw] of [node("bluez_output.AA_BB_CC_DD_EE_FF.1", "sink", props.buds), node("bt_speaker", "sink", props.spk)].entries()) {
            nodes = [...nodes, nw];
            bind(nodes, evalBound(state, nodes));
            const r = scan(st, nodes, 20000 * (i + 1));
            assert.equal(r.retry, false, `${nw.name}: no endless retry (${JSON.stringify(state)})`);
            assert.equal(r.node, nw, `${nw.name}: auto-switch picks the new Bluetooth output (${JSON.stringify(state)})`);
        }
    }
    assert.deepEqual(MB.deviceSinks([{ isSink: true, isStream: true }, null, { isSink: false, isStream: false }]), []);
}

// ═════════════ shell scripts, run for real against stubs ═════════════
const tmp = mkdtempSync(join(process.env.TMPDIR || tmpdir(), "wave3-"));
process.on("exit", () => rmSync(tmp, { recursive: true, force: true }));
const binDir = join(tmp, "bin");
mkdirSync(binDir);
function stub(name, script) {
    writeFileSync(join(binDir, name), "#!/bin/sh\n" + script + "\n");
    chmodSync(join(binDir, name), 0o755);
}
const env = (extra = {}) => ({ ...process.env, PATH: `${binDir}:${process.env.PATH}`, HOME: join(tmp, "home"), TMPDIR: join(tmp, "t"), ...extra });
mkdirSync(join(tmp, "home"));
mkdirSync(join(tmp, "t"));
const sh = (script, args = [], extra = {}) => spawnSync("sh", ["-c", script, "sh", ...args], { encoding: "utf8", env: env(extra) });

// BUG-002: two screenshots in the same second get two files
{
    stub("date", 'echo 2026-12-19_10-00-00');
    const shot = jsValue(slice("[", '].join("\\n")', bar.indexOf("readonly property string shotFinishScript:")) .replace(/\.join\("\\n"\)$/, "")).join("\n");
    const out = join(tmp, "shots"), saved = [];
    for (let i = 0; i < 3; i++) {
        const t = join(tmp, `cap${i}.png`);
        writeFileSync(t, "png" + i);
        const r = sh(shot, [out, "1", "0", "0", t, "@", "0", "", "", "", "", ""]);
        assert.equal(r.status, 0, r.stderr);
        saved.push(/SAVED:(.*)/.exec(r.stdout)[1]);
    }
    assert.equal(new Set(saved).size, 3, `distinct names: ${saved}`);
    assert.deepEqual(saved.map((p) => readFileSync(p, "utf8")), ["png0", "png1", "png2"], "no screenshot overwrote another");
}

// BUG-004: the start-up clean-up stops only our own recorder
{
    const m = /command: \["sh", "-c", ("run=[^\n]*macbar-recorder\.pid[^\n]*"\s*\n\s*\+ "[^\n]*?--cleanup; exit 0"), "sh", root\.recordScript\]/.exec(bar);
    assert.ok(m, "recorder clean-up command found");
    const script = jsValue(m[1]);
    const run = join(tmp, "run");
    mkdirSync(run);
    const recordStub = join(tmp, "record.sh");
    writeFileSync(recordStub, `[ "$1" = --cleanup ] && echo cleaned >> "${join(tmp, "cleanup.log")}"\n`);
    const fakeRec = join(tmp, "wf-recorder");
    copyFileSync("/bin/sleep", fakeRec);
    chmodSync(fakeRec, 0o755);
    const cases = [
        { name: "our wf-recorder", proc: () => spawn(fakeRec, ["30"]), killed: true },
        { name: "another process with that pid file", proc: () => spawn("sleep", ["30"]), killed: false },
    ];
    const commOf = (pid) => { try { return readFileSync(`/proc/${pid}/comm`, "utf8").trim(); } catch { return ""; } };
    for (const c of cases) {
        const p = c.proc();
        const exited = new Promise((res) => p.once("exit", res));
        assert.ok(await waitUntil(() => commOf(p.pid) === (c.killed ? "wf-recorder" : "sleep"), timingBudget(500)),
            `${c.name}: process did not start`);
        writeFileSync(join(run, "macbar-recorder.pid"), String(p.pid));
        const r = sh(script, [recordStub], { XDG_RUNTIME_DIR: run });
        assert.equal(r.status, 0, r.stderr);
        if (c.killed) {
            assert.ok(await waitUntil(() => !alivePid(p.pid), timingBudget(500)), `${c.name}: should have been stopped`);
        } else {
            const died = await waitUntil(() => !alivePid(p.pid), 10);
            assert.equal(died, false, `${c.name}: should be left alone`);
        }
        p.kill("SIGKILL");
        await exited;
    }
    writeFileSync(join(run, "macbar-recorder.pid"), "1; rm -rf /");
    assert.equal(sh(script, [recordStub], { XDG_RUNTIME_DIR: run }).status, 0, "a garbage pid file is ignored");
    assert.equal(readFileSync(join(tmp, "cleanup.log"), "utf8").trim().split("\n").length, 3, "record.sh --cleanup runs every time");
}

// BUG-026 / PERF-015: clipboard bookkeeping
const hasFlock = spawnSync("sh", ["-c", "command -v flock"]).status === 0;
{
    const db = join(tmp, "cliphist.db");
    writeFileSync(db, "");
    stub("cliphist", `db="${db}"
case "$1" in
  store) n=$(($(wc -l < "$db") + 1)); { printf '%s\\ttext %s\\n' "$n" "$n"; cat "$db"; } > "$db.new"; mv "$db.new" "$db"; cat >/dev/null ;;
  list) if [ -n "$SLOW" ]; then [ -z "$READY" ] || : > "$READY"; sleep "$SLOW"; fi; cat "$db" ;;
  decode) echo img ;;
esac`);
    const store = jsValue(/readonly property string clipStoreCmd: ("[^\n]*"(?:\s*\n\s*\+ "[^\n]*")*)/.exec(bar)[1]);
    const times = join(tmp, "home", ".cache", "macbar", "clip-times");
    mkdirSync(join(tmp, "home", ".cache", "macbar"), { recursive: true });
    assert.equal(spawnSync("sh", ["-c", `${store}\n${store}`], { env: env() }).status, 0, "two sequential stores succeed");
    let lines = readFileSync(times, "utf8").trim().split("\n");
    assert.deepEqual(lines.map((l) => l.split("\t")[0]), ["1", "2"], "each new entry is stamped once");
    if (hasFlock) {
        // six stores at once (a sync busy-wait on spawn() never sees exits, so let sh fan out)
        const par = spawnSync("sh", ["-c", 'for i in 1 2 3 4; do echo y | sh -c "$1" & done; wait', "sh", store], { env: env() });
        assert.equal(par.status, 0);
        lines = readFileSync(times, "utf8").trim().split("\n");
        assert.ok(lines.every((l) => /^\d+\t[^\t]+$/.test(l)), "parallel stores never interleave a line: " + JSON.stringify(lines));
    }
    const list = jsValue(slice("[", '].join("\\n")', bar.indexOf("readonly property string clipListCmd:")).replace(/\.join\("\\n"\)$/, "")).join("\n");
    const r = sh(list);
    assert.equal(r.status, 0, r.stderr);
    has(r.stdout, /@@TIMES@@/);
    assert.deepEqual(readdirSync(join(tmp, "t")), [], "the temp list is removed");
    assert.ok(!readdirSync(join(tmp, "home", ".cache", "macbar")).some((f) => f.includes(".tmp.")), "no clip-times temp left");
    // killed while cliphist is still listing: the trap still removes the temp file
    const ready = join(tmp, "listing");
    const termP = spawn("sh", ["-c", list], { env: env({ SLOW: "0.01", READY: ready }), stdio: "ignore" });
    const termExited = new Promise((res) => termP.once("exit", (code, signal) => res({ code, signal })));
    assert.ok(await waitUntil(() => existsSync(ready), timingBudget(500), 1), "cliphist was not listing");
    assert.ok(readdirSync(join(tmp, "t")).length > 0, "temp list was not created");
    termP.kill("SIGTERM");
    const termRes = await termExited;
    assert.ok(termRes.signal !== null || termRes.code !== 0, "the listing process did not end on SIGTERM");
    assert.deepEqual(readdirSync(join(tmp, "t")), [], "a terminated list run leaves no temp file");
}

// BUG-029: the lock-notification write goes through its own temp file; parallel writers never leave a torn file or a temp
{
    const cmd = jsValue(/lockNotifProc\.command = \["sh", "-c", ("(?:[^"\\]|\\.)*")/.exec(bar)[1]);
    const f = join(tmp, "home", ".cache", "macshell", "lock-notifs.json");
    rmSync(join(tmp, "home", ".cache", "macshell"), { recursive: true, force: true });
    const one = '[{"id":1,"app":"A' + "x".repeat(20000) + '"}]\n', two = '[{"id":2,"app":"B' + "y".repeat(20000) + '"}]\n';
    const r = spawnSync("sh", ["-c", 'for i in 1 2 3 4 5 6 7 8; do sh -c "$1" sh "$2" & sh -c "$1" sh "$3" & done; wait', "sh", cmd, one, two], { env: env() });
    assert.equal(r.status, 0, r.stderr);
    const got = readFileSync(f, "utf8");
    assert.ok(got === one || got === two, "the file always holds one whole list");
    assert.deepEqual(readdirSync(join(tmp, "home", ".cache", "macshell")), ["lock-notifs.json"], "no temp file is left");
}

// BUG-018: the glass proxy prune never deletes the copy in use
{
    const script = jsValue(slice("[", '].join("\\n")', bar.indexOf("glassProxyBuild.command = [\"sh\", \"-c\", [") + 39).replace(/\.join\("\\n"\)$/, "")).join("\n");
    stub("ffmpeg", 'for a do o="$a"; done; echo mp4 > "$o"');
    stub("nice", 'shift 2; exec "$@"');
    const video = join(tmp, "wall.mp4");
    writeFileSync(video, "v");
    let r = sh(script, [video, "720", "30"]);
    assert.equal(r.status, 0, r.stderr);
    const inUse = /P:(.*)/.exec(r.stdout)[1];
    const gdir = join(tmp, "home", ".cache", "macshell", "glass"), stale = join(gdir, "0123456789abcdef.mp4");
    writeFileSync(stale, "old");
    const old = (Date.now() - 90 * 86400e3) / 1000;
    utimesSync(inUse, old, old);
    utimesSync(stale, old, old);
    r = sh(script, [video, "720", "30"]);
    assert.equal(r.status, 0, r.stderr);
    assert.ok(existsSync(inUse), "the proxy in use survives the prune");
    assert.ok(!existsSync(stale), "a proxy unused for 60 days goes");
}

// PERF-013: still frames for at most two videos are prepared at a time
{
    const wpParse = body("function wpParse(");
    const script = jsValue(/var script = (\[[\s\S]*?\])\.join\("\\n"\);/.exec(wpParse)[1]).join("\n");
    const log = join(tmp, "prepare.log");
    const sw = join(tmp, "home", ".config", "hypr-macshell", "scripts");
    mkdirSync(sw, { recursive: true });
    writeFileSync(join(sw, "macshell-setwall.sh"), `#!/bin/sh\n[ "$1" = --prepare ] || exit 1\necho "S $2" >> "${log}"\nsleep 0.01\necho "E $2" >> "${log}"\n`);
    chmodSync(join(sw, "macshell-setwall.sh"), 0o755);
    stub("setsid", 'exec "$@"');
    const vids = [];
    for (let i = 0; i < 5; i++) { vids.push(join(tmp, `v ${i}.mp4`)); writeFileSync(vids[i], "v" + i); }
    const r = sh(script, vids);
    assert.equal(r.status, 0, r.stderr);
    assert.equal((r.stdout.match(/^T:/gm) || []).length, 5, "every video gets its thumbnail");
    const eventsDone = await waitUntil(() => existsSync(log) && (readFileSync(log, "utf8").match(/^E /gm) || []).length >= 5, timingBudget(2000), 5);
    assert.ok(eventsDone, "every video is prepared");
    const events = readFileSync(log, "utf8").trim().split("\n");
    let running = 0, peak = 0;
    for (const e of events) { running += e.startsWith("S ") ? 1 : -1; peak = Math.max(peak, running); }
    assert.equal(events.filter((e) => e.startsWith("E ")).length, 5, "every video is prepared");
    assert.deepEqual(events.filter((e) => e.startsWith("S ")).map((e) => e.slice(2)).sort(), vids.slice().sort(), "paths with spaces survive");
    assert.ok(peak <= 2, `at most two --prepare jobs at once (peak ${peak})`);
}

console.log("hillclimb wave3 macbar: ok");
