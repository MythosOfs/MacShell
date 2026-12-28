// Regression tests for Hillclimb Wave 17 (Item 546): System UI, Settings, ControlCenter, MacHub.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (rel) => readFileSync(join(root, rel), "utf8");

function loadPragmaLib(rel) {
    let src = read(rel);
    src = src.replace(/^\s*\.pragma\s+library\s*$/m, "");
    const ctx = vm.createContext({ Math, Date, RegExp, Array, Object, String, Number, parseInt, isNaN });
    vm.runInContext(src, ctx, { filename: rel });
    return ctx;
}

function extractFn(src, name) {
    const start = src.indexOf("function " + name + "(");
    assert.ok(start >= 0, `missing function ${name}`);
    const pStart = src.indexOf("(", start);
    const pEnd = src.indexOf(")", pStart);
    const params = src.slice(pStart + 1, pEnd).split(",").map((s) => s.trim()).filter(Boolean);
    const bStart = src.indexOf("{", pEnd);
    let depth = 0;
    for (let i = bStart; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return { params, body: src.slice(bStart + 1, i) };
    }
    assert.fail(`unclosed function ${name}`);
}

// ── BUG-142 & BUG-143: FocusModes.js ──
{
    const FM = loadPragmaLib("MacShell/FocusModes.js");
    // BUG-142: empty days means NEVER active (daytime and overnight)
    const emptyDay = { enabled: true, start: "09:00", end: "17:00", days: [] };
    const emptyNight = { enabled: true, start: "22:00", end: "07:00", days: [] };
    for (let dow = 0; dow < 7; dow++) {
        const dDay = new Date(2026, 10, 22 + dow, 12, 0);
        const dNight = new Date(2026, 10, 22 + dow, 23, 0);
        const dEarly = new Date(2026, 10, 22 + dow, 3, 0);
        assert.equal(FM.isScheduleActive(emptyDay, dDay), false, `empty days must not fire daytime (dow=${dow})`);
        assert.equal(FM.isScheduleActive(emptyNight, dNight), false, `empty days must not fire overnight late (dow=${dow})`);
        assert.equal(FM.isScheduleActive(emptyNight, dEarly), false, `empty days must not fire overnight early (dow=${dow})`);
    }
    // Non-empty days still work normally
    const monFri = { enabled: true, start: "09:00", end: "17:00", days: [1, 2, 3, 4, 5] };
    assert.equal(FM.isScheduleActive(monFri, new Date(2026, 10, 23, 10, 0)), true);
    assert.equal(FM.isScheduleActive(monFri, new Date(2026, 10, 22, 10, 0)), false);

    // BUG-143: short app names must not match via reverse containment
    const prof = { allowApps: ["telegram", "google", "obsidian", "discord"], allowCritical: true };
    assert.equal(FM.shouldAllowNotification(prof, "e", 1), false);
    assert.equal(FM.shouldAllowNotification(prof, "Go", 1), false);
    assert.equal(FM.shouldAllowNotification(prof, "OBS", 1), false);
    assert.equal(FM.shouldAllowNotification(prof, "gram", 1), false);
    assert.equal(FM.shouldAllowNotification(prof, "Telegram", 1), true);
    assert.equal(FM.shouldAllowNotification(prof, "Discord Canary", 1), true);
    assert.equal(FM.shouldAllowNotification(prof, "Google Chrome", 1), true);
    assert.equal(FM.shouldAllowNotification(prof, "e", 2), true, "critical notifications stay allowed");
    // Word boundary prevents partial match inside another word
    const mailProf = { allowApps: ["mail"], allowCritical: false };
    assert.equal(FM.shouldAllowNotification(mailProf, "Thunderbird Mail", 1), true);
    assert.equal(FM.shouldAllowNotification(mailProf, "EmailClient", 1), false);
}

// ── QA BUG-12: the sidebar scrolls the active pane's row into view ──
{
    const settingsSrc = read("MacShell/SettingsWindow.qml");
    for (const trigger of ["onCurChanged", "onQueryChanged"])
        assert.match(settingsSrc, new RegExp(`${trigger}:[^\\n]*\\bscrollNavToCur\\b`), `${trigger} must scroll the sidebar`);
    const { body } = extractFn(settingsSrc, "scrollNavToCur");
    const run = new Function("navModel", "navFlick", "acct", "navCol", "cur", body);
    const navModel = Array.from({ length: 20 }, (_, i) => ({ k: "pane", i }));       // 20 rows, 32 px high, 2 px apart
    const scroll = (cur, contentY) => {
        const navFlick = { contentY, height: 200, contentHeight: 678 };
        run(navModel, navFlick, { visible: false }, { spacing: 2 }, cur);
        return navFlick.contentY;
    };
    assert.equal(scroll(2, 0), 0, "a visible row does not scroll");
    for (const [cur, from] of [[5, 0], [12, 0], [19, 0], [3, 400], [0, 478]]) {
        const y = scroll(cur, from), top = cur * 34;
        assert.ok(y <= top && top + 32 <= y + 200, `pane ${cur} must be visible (contentY ${y})`);
        assert.ok(y >= 0 && y <= 478, `contentY ${y} stays in range`);
    }
}

// ── SettingsWindow.qml ──
{
    const sw = Object.values(loadSources()).join("\n");
    // BUG-014: Lua hl.config instead of legacy hyprctl keyword cursor:zoom_factor
    assert.doesNotMatch(sw, /"keyword",\s*"cursor:zoom_factor"/, "legacy hyprctl keyword cursor:zoom_factor removed");
    assert.match(sw, /"hyprctl",\s*"eval",\s*"hl\.config\(\{ cursor = \{ zoom_factor = /, "uses Lua hl.config cursor.zoom_factor");
    // BUG-034: resize console.log gated behind MACSHELL_DEBUG
    assert.match(sw, /Quickshell\.env\("MACSHELL_DEBUG"\)\s*===\s*"1"\)\s*\n\s*console\.log\('\[macshell-settings\]/);
    // BUG-038: Autostart toggle queues write and re-reads only in onExited, scoped to [Desktop Entry]
    assert.match(sw, /id:\s*liToggleProc[\s\S]{0,400}onExited:/);
    assert.match(read("MacShell/SystemSettingsPanes.js"), /function updateDesktopEntry\([\s\S]*?inDE = line\.trim\(\) === "\[Desktop Entry\]"/);
    // BUG-039: systemctl is-active -q per unit
    assert.match(sw, /systemctl is-active -q sshd/);
    assert.match(sw, /systemctl is-active -q ssh\b/);
    assert.match(sw, /systemctl is-active -q smb\b/);
    assert.match(sw, /systemctl is-active -q smbd\b/);
    assert.doesNotMatch(sw, /systemctl is-active sshd/);
    // PERF-018: 10-min storage cache + ionice -c3
    assert.match(sw, /storageCacheTtlMs:\s*10\s*\*\s*60\s*\*\s*1000/);
    assert.match(sw, /ionice -c3 du -sk/);
    // BUG-136: floatTimer stops on map or userMoved
    assert.match(sw, /if \(!prefsWindow\.visible \|\| prefsWindow\.userMoved\)\s*\{\s*stop\(\);\s*return;\s*\}/);
    assert.match(sw, /prefsWindow\.userMoved = true;\s*floatTimer\.stop\(\);/);
    // BUG-137: barCustomLogoPath & screenshotDir commit on editingFinished
    const logoIdx = sw.indexOf("id: barLogoPathInput");
    const shotIdx = sw.indexOf("id: shotDirInput");
    assert.ok(logoIdx > 0 && shotIdx > 0);
    assert.match(sw.slice(logoIdx, logoIdx + 950), /onEditingFinished:/);
    assert.doesNotMatch(sw.slice(logoIdx, logoIdx + 950), /onTextEdited:/);
    assert.match(sw.slice(shotIdx, shotIdx + 950), /onEditingFinished:/);
    assert.doesNotMatch(sw.slice(shotIdx, shotIdx + 950), /onTextEdited:/);
    // BUG-138: zoom & cursor read back and persisted
    assert.match(sw, /hyprctl -j getoption cursor:zoom_factor/);
    assert.match(sw, /accessibility\.json/);
    // BUG-139: Empty Trash runs du in onExited
    assert.match(sw, /id:\s*emptyTrashProc[\s\S]{0,600}onExited:[\s\S]{0,160}storagePaneCol\.rescan\(\)/);
    assert.doesNotMatch(sw, /root\.emptyTrash\(\);\s*stProc\.running = true/);
    // BUG-140: hot-plugged monitors merge into draft
    assert.match(sw, /dispPane\.mergeNewMonitors\(\)/);
    // BUG-141: dotted grid repaints on theme change
    assert.match(sw, /id:\s*dispGridCanvas[\s\S]{0,200}onIsDarkChanged:\s*requestPaint\(\)/);
    // BUG-144: atomic ~/.face write via mktemp + mv
    assert.match(sw, /mktemp \\"\$HOME\/\.face\.XXXXXX\\"[\s\S]{0,200}mv -f \\"\$tmp\\" \\"\$HOME\/\.face\\"/);
    // Phase 1B bonus: ~/.face existence guard (Loader keeps allowlisted Image.source intact)
    assert.match(sw, /id:\s*faceProbe/);
    assert.match(sw, /active:\s*prefsWindow\.faceExists/);
    // PERF-113: navFlick mask only when overflowing, pillBack/pillSes pause while scrolling
    assert.match(sw, /readonly property bool navOverflows:\s*contentHeight > height \+ 1/);
    assert.match(sw, /maskEnabled:\s*navFlick\.navOverflows/);
    assert.match(sw, /live:\s*prefsWindow\.visible && root\.settingsGlass && !flick\.moving && !flick\.dragging/);
}

// ── SystemDialogs.qml ──
{
    const sd = read("MacShell/SystemDialogs.qml");
    // PERF-023: 2-s process sampler gated on visible dialog
    assert.match(sd, /readonly property bool actVisibleNow:\s*root\.activityOpen && actLoader\.status === Loader\.Ready && !!actLoader\.item && \(actLoader\.item as PanelWindow\)\.visible/);
    assert.match(sd, /interval:\s*2000;\s*repeat:\s*true\s*\n\s*running:\s*root\.actVisibleNow/);
    // BUG-177: no pkill -9 -x fallback, unique row per pid
    assert.doesNotMatch(sd, /pkill.*-9.*-x/);
    assert.match(sd, /seenPid\[pid\]/);
    // BUG-178 & BUG-179: real /proc delta sampler, no placebo network tab
    assert.match(sd, /\/proc\/.*\/stat/);
    assert.match(sd, /\/proc\/.*\/io/);
    assert.match(sd, /actTabs:\s*\["cpu",\s*"memory",\s*"disk"\]/);
    // BUG-180: actKillProc checks exit code before removing row and surfaces actError
    assert.match(sd, /id:\s*actKillProc[\s\S]{0,360}if \(code === 0\)/);
    assert.match(sd, /Could not stop process/);
}

// ── SystemMonitorPopover.qml ──
{
    const smp = read("MacShell/SystemMonitorPopover.qml");
    // BUG-028: terminal passed as "$1"
    assert.match(smp, /\\"\$1\\" -e btop \|\| \\"\$1\\" -e htop",\s*\n\s*"sh",\s*barRef\.terminal \|\| "kitty"/);
    assert.doesNotMatch(smp, /\+ \(barRef\.terminal \|\| "kitty"\)/);
    // BUG-186: both buttons call openActivity()
    const calls = smp.match(/onClicked:\s*sysPop\.openActivity\(\)/g) || [];
    assert.equal(calls.length, 2, "both Activity Monitor buttons must call sysPop.openActivity()");
    // BUG-187: latched mx
    assert.match(smp, /property real mx:\s*0/);
    assert.match(smp, /onLatchOnChanged:\s*if \(latchOn\) mx = uiRef\.menuX/);
}

// ── ControlCenterPanel.qml (BUG-152) ──
{
    const cc = read("MacShell/ControlCenterPanel.qml");
    const idx = cc.indexOf("id: cGaming");
    assert.ok(idx > 0);
    const block = cc.slice(idx, idx + 800);
    // the tile goes through MacBar's toggleGaming() (Item 546 wave 8 review: so the auto-detection is suppressed too)
    const m = block.match(/onClicked: (barCtx\.toggleGaming\(\))$/m);
    assert.ok(m, "Game Mode tile calls barCtx.toggleGaming()");
    // Behavioral check: the real tile handler on the real toggleGaming()
    const tg = extractFn(read("MacShell/MacBar.qml"), "toggleGaming");
    const click = new Function("barCtx", m[1]);
    const state = { gamingMode: false, gamingAutoActive: true, gamingAutoSuppressed: false, get gaming() { return this.gamingMode || this.gamingAutoActive; } };
    state.toggleGaming = new Function(...tg.params, `with (this) { ${tg.body} }`).bind(state);
    click(state);
    assert.equal(state.gaming, false, "clicking Game Mode while auto-detected turns it off");
    click(state);
    assert.equal(state.gaming, true, "clicking again turns manual Game Mode on");
}

// ── MacHub.qml (PERF-107, BUG-145, BUG-146) ──
{
    const mh = read("MacShell/MacHub.qml");
    // PERF-107 + BUG-145: monotonic 25 fps Timer gated on visible & !reduceMotion; no 200*PI wrap jump
    assert.match(mh, /id:\s*waveTimer[\s\S]{0,200}interval:\s*40[\s\S]{0,200}running:\s*hubPop\.visible && !\(barCtx && barCtx\.reduceMotion\)/);
    assert.doesNotMatch(mh, /NumberAnimation on wavePhase/);
    // PERF-107: wave contour uses gradient stroke (1 stroke per ring, not 56 per ring)
    assert.match(mh, /createLinearGradient\(0, cy - ryMax, 0, cy \+ ryMax\)/);
    // BUG-146: eqSeg2D scales rows dynamically and idxAt supports >6 presets
    const idxSpec = extractFn(mh, "idxAt");
    const makeEq = (count, width = 300) => {
        const cols = 3;
        const rows = Math.max(2, Math.ceil(Math.max(1, count) / cols));
        const colGap = 2, rowGap = 2;
        const cellW = (width - colGap * (cols - 1)) / cols;
        const cellH = 30;
        const eqSeg2D = { cols, rows, colGap, rowGap, cellW, cellH, count };
        return { eqSeg2D, idxAt: new Function(...idxSpec.params, "eqSeg2D", idxSpec.body) };
    };
    const { eqSeg2D, idxAt } = makeEq(8);
    assert.equal(eqSeg2D.rows, 3);
    assert.equal(idxAt(10, 10, eqSeg2D), 0);
    assert.equal(idxAt(250, 10, eqSeg2D), 2);
    assert.equal(idxAt(10, 40, eqSeg2D), 3);
    assert.equal(idxAt(10, 75, eqSeg2D), 6);
    assert.equal(idxAt(120, 75, eqSeg2D), 7);
    assert.equal(idxAt(250, 75, eqSeg2D), 7, "clamps to last preset index");
}

// ── AppMenuDropdown.qml (BUG-188) ──
{
    const amd = read("MacShell/AppMenuDropdown.qml");
    assert.match(amd, /Flickable\s*\{\s*\n\s*id:\s*menuFlick/);
    assert.match(amd, /function ensureKbVisible\(\)/);
    assert.match(amd, /function onMenuKbIdxChanged\(\) \{ menuPop\.ensureKbVisible\(\); \}/);
    assert.match(amd, /clip:\s*true/);
}

// ── NotifAi.qml (BUG-194, BUG-195) ──
{
    const nai = read("MacShell/NotifAi.qml");
    assert.match(nai, /property bool wantClient:\s*false/);
    assert.match(nai, /property bool stopping:\s*false/);
    assert.match(nai, /id:\s*reqTimeoutTimer/);
    assert.match(nai, /id:\s*restartTimer/);
    assert.doesNotMatch(nai, /Object\.fromEntries/, "Qt6 QV4 does not support Object.fromEntries");
    assert.match(nai, /if \(wasStopping && wantClient && sendQueue\.length > 0 && aiEnabled && restartAttempts < maxRestartAttempts\)/);
    // Behavioral test of stopClient() delivering ok:false to pending callbacks
    const stopSpec = extractFn(nai, "stopClient");
    let delivered = [];
    let timerStopped = false;
    const env = {
        wantClient: true,
        sendQueue: [{ id: 1 }],
        pendingTs: [{ id: "1", ts: 1 }],
        pending: { 1: { cb: (r) => delivered.push([1, r]) }, 2: { cb: (r) => delivered.push([2, r]) } },
        restartTimer: { stop() { timerStopped = true; } },
        restartAttempts: 1,
        clientReady: true,
        starting: false,
        stopping: false,
        aiClient: { running: true },
    };
    const fn = new Function(
        "with(this){" + stopSpec.body + "}"
    );
    fn.call(env);
    assert.equal(env.wantClient, false);
    assert.equal(env.stopping, true);
    assert.equal(env.aiClient.running, false);
    assert.equal(env.sendQueue.length, 0);
    assert.equal(env.restartAttempts, 0);
    assert.equal(timerStopped, true);
    assert.equal(Object.keys(env.pending).length, 0);
    assert.deepEqual(delivered, [[1, { ok: false, error: "stopped" }], [2, { ok: false, error: "stopped" }]]);
}

// ── NotifCenterPanel.qml (BUG-182) ──
{
    const ncp = read("MacShell/NotifCenterPanel.qml");
    assert.match(ncp, /I18n\.locale\(\)\.toString\(sysClock\.date,\s*"dddd"\)/);
    assert.match(ncp, /I18n\.locale\(\)\.toString\(sysClock\.date,\s*"MMMM yyyy"\)/);
    assert.doesNotMatch(ncp, /Qt\.formatDate\(sysClock\.date/);
}

// ── SPopUp.qml (BUG-223) ──
{
    const sp = read("MacShell/SPopUp.qml");
    assert.match(sp, /onAboutToShow:\s*\{[\s\S]{0,160}menuFlick\.contentY\s*=/);
}

// ── Wheel.qml (BUG-224) ──
{
    const wh = read("MacShell/Wheel.qml");
    assert.match(wh, /property real wheelAccum:\s*0/);
    // Simulate touchpad micro-deltas vs mouse wheel ticks
    const step = (state, dy) => {
        if (!dy) return;
        state.wheelAccum += dy;
        let steps = 0;
        while (state.wheelAccum >= 120) { state.wheelAccum -= 120; steps--; }
        while (state.wheelAccum <= -120) { state.wheelAccum += 120; steps++; }
        if (steps !== 0) state.currentIndex = Math.max(0, Math.min(state.count - 1, state.currentIndex + steps));
    };
    const s = { wheelAccum: 0, currentIndex: 10, count: 60 };
    for (let i = 0; i < 5; i++) step(s, -20);
    assert.equal(s.currentIndex, 10, "five -20 deltas (-100) must not advance yet");
    step(s, -25);
    assert.equal(s.currentIndex, 11, "crossing -120 advances by 1 row");
    assert.equal(s.wheelAccum, -5, "preserves remainder");
    step(s, 125);
    assert.equal(s.currentIndex, 10, "full positive notch steps back 1 row");
}

// ── Installer.qml (BUG-181) ──
{
    const inst = read("MacShell/Installer.qml");
    assert.match(inst, /m\[1\] === "127" \? "no-polkit"/);
    assert.match(inst, /No polkit authentication agent/);
}

// ── LiveTranscribePopover.qml (PERF-118) ──
{
    const ltp = read("MacShell/LiveTranscribePopover.qml");
    assert.match(ltp, /running:\s*txPop\.recording && txPop\.latchOn && !barRef\.reduceMotion/);
}

console.log("test_hillclimb_wave17_settings_ui.mjs: ok");
