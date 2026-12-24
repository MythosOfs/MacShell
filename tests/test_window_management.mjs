// Tests Roadmap Section 1 (Window Management & Multitasking) logic, wiring, and RAM/CPU optimization guards.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { loadSources } from "../scripts/gen-settings-index.mjs";
import { qmlSource } from "./qml_source.mjs";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const wmJsSrc = read("../MacShell/WindowMgmt.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const wmQml = read("../MacShell/WindowMgmt.qml");
const mcQml = read("../MacShell/MissionControl.qml");
const shellQml = read("../MacShell/ShellMain.qml");
const decorQml = read("../MacShell/WindowDecor.qml");
const barQml = qmlSource("MacBar.qml") + "\n" + read("../MacShell/MacBarScreen.qml");
const dockQml = qmlSource("MacDock.qml") + "\n" + read("../MacShell/DockBackdrop.qml") + "\n" + read("../MacShell/DockGlass.qml");
const settingsQml = Object.values(loadSources()).join("\n");
const desktopQml = read("../MacShell/Desktop.qml");
const glassCapQml = read("../MacShell/GlassCapture.qml");
const gateJsSrc = read("../MacShell/CaptureGate.js").replace(/^\s*\.pragma\s+library\s*/m, "");

function loadJs(src) {
    const ctx = vm.createContext({ Math, Number, String, Array, Object, Date });
    vm.runInContext(src, ctx);
    return ctx;
}
const plain = (v) => JSON.parse(JSON.stringify(v));

const WM = loadJs(wmJsSrc);
const Gate = loadJs(gateJsSrc);

// 1. Tiling geometry calculations (halves, quarters, thirds, fill, center, insets, multi-monitor)
{
    const mon = { id: 1, name: "DP-1", x: 0, y: 0, width: 1920, height: 1080, scale: 1, reserved: [0, 28, 0, 0] };
    const opts = { topInset: 28, bottomInset: 80, leftInset: 0, gap: 8 };

    const fill = WM.computeTileRect("fill", mon, opts);
    assert.deepEqual(plain(fill), { x: 8, y: 36, width: 1904, height: 956 });

    const left = WM.computeTileRect("left", mon, opts);
    const right = WM.computeTileRect("right", mon, opts);
    assert.equal(left.x, 8);
    assert.equal(right.x, left.x + left.width + 8);
    assert.equal(left.width + right.width + 8, fill.width);
    assert.equal(left.height, fill.height);
    assert.equal(right.height, fill.height);

    const tl = WM.computeTileRect("top-left", mon, opts);
    const tr = WM.computeTileRect("top-right", mon, opts);
    const bl = WM.computeTileRect("bottom-left", mon, opts);
    const br = WM.computeTileRect("bottom-right", mon, opts);
    assert.equal(tl.width + tr.width + 8, fill.width);
    assert.equal(tl.height + bl.height + 8, fill.height);
    assert.equal(br.x, tr.x);
    assert.equal(br.y, bl.y);
    assert.equal(br.x + br.width, fill.x + fill.width);
    assert.equal(br.y + br.height, fill.y + fill.height);

    const t1 = WM.computeTileRect("left-third", mon, opts);
    const t2 = WM.computeTileRect("center-third", mon, opts);
    const t3 = WM.computeTileRect("right-third", mon, opts);
    assert.equal(t1.width + t2.width + t3.width + 16, fill.width);

    const centered = WM.computeTileRect("center", mon, { ...opts, winW: 800, winH: 500 });
    assert.equal(centered.width, 800);
    assert.equal(centered.height, 500);
    assert.equal(centered.x, Math.round(8 + (fill.width - 800) / 2));

    // Secondary monitor with offset and fractional scale
    const mon2 = { id: 2, name: "HDMI-A-1", x: 1920, y: 0, width: 3840, height: 2160, scale: 2, reserved: [0, 28, 0, 0] };
    const fill2 = WM.computeTileRect("fill", mon2, { topInset: 28, bottomInset: 0, gap: 10 });
    assert.equal(fill2.x, 1930);
    assert.equal(fill2.width, 1900);
    assert.equal(fill2.height, 1032);
}

// 2. Edge & corner snap zone detection
{
    const mon = { id: 1, name: "DP-1", x: 0, y: 0, width: 1920, height: 1080, scale: 1, reserved: [0, 28, 0, 0] };
    const opts = { topInset: 28 };
    assert.equal(WM.detectSnapZone(5, 500, mon, opts), "left");
    assert.equal(WM.detectSnapZone(1915, 500, mon, opts), "right");
    assert.equal(WM.detectSnapZone(960, 32, mon, opts), "fill");
    assert.equal(WM.detectSnapZone(960, 1075, mon, opts), "bottom");
    assert.equal(WM.detectSnapZone(8, 36, mon, opts), "top-left");
    assert.equal(WM.detectSnapZone(1912, 36, mon, opts), "top-right");
    assert.equal(WM.detectSnapZone(8, 1070, mon, opts), "bottom-left");
    assert.equal(WM.detectSnapZone(1912, 1070, mon, opts), "bottom-right");
    assert.equal(WM.detectSnapZone(960, 540, mon, opts), "");
}

// 3. Mission Control & App Exposé layout engine (non-overlapping, within bounds for 1..15 windows)
{
    for (const count of [1, 2, 3, 4, 5, 7, 10, 15]) {
        const wins = Array.from({ length: count }, (_, i) => ({
            addr: `0x${(i + 1).toString(16)}`,
            w: i % 2 === 0 ? 1280 : 700,
            h: i % 2 === 0 ? 720 : 900,
        }));
        const areaW = 1920;
        const areaH = 900;
        const cards = WM.layoutWindowCards(wins, areaW, areaH, { padX: 40, padY: 20, gapX: 20, gapY: 24, labelH: 30 });
        assert.equal(cards.length, count, `Expected ${count} cards`);
        for (let i = 0; i < cards.length; i++) {
            const a = cards[i];
            assert.ok(a.x >= 0 && a.y >= 0, `Card ${i} in bounds`);
            assert.ok(a.x + a.width <= areaW + 1, `Card ${i} fits width`);
            assert.ok(a.y + a.height <= areaH + 1, `Card ${i} fits height`);
            for (let j = i + 1; j < cards.length; j++) {
                const b = cards[j];
                const overlapX = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
                const overlapY = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
                assert.ok(overlapX <= 0 || overlapY <= 0, `Cards ${i} and ${j} must not overlap for count=${count}`);
            }
        }
    }
}

// 4. Spaces bar & free workspace ID allocation
{
    const mon = { id: 1, name: "DP-1", x: 0, y: 0, width: 1920, height: 1080, scale: 1 };
    const clients = [
        { address: "0x1", class: "kitty", title: "Term", mapped: true, hidden: false, monitor: 1, workspace: { id: 1, name: "1" }, at: [0, 28], size: [960, 1000], focusHistoryID: 0 },
        { address: "0x2", class: "firefox", title: "Web", mapped: true, hidden: false, monitor: 1, workspace: { id: 3, name: "3" }, at: [100, 100], size: [1200, 800], focusHistoryID: 1 },
        { address: "0x3", class: "org.quickshell", title: "macshell Settings", mapped: true, hidden: false, monitor: 1, workspace: { id: 1, name: "1" }, at: [10, 10], size: [800, 600], focusHistoryID: 2 },
        { address: "0x4", class: "code", title: "Min", mapped: true, hidden: false, monitor: 1, workspace: { id: -98, name: "special:minimized" }, at: [0, 0], size: [800, 600], focusHistoryID: 3 },
    ];
    const spaces = WM.buildSpaces(clients, mon, 1, [4]);
    assert.deepEqual(plain(spaces).map((s) => s.id), [1, 3, 4]);
    assert.equal(spaces[0].windows.length, 1); // shell window excluded
    assert.equal(spaces[1].windows.length, 1);
    assert.equal(spaces[2].windows.length, 0);
    assert.equal(WM.nextFreeWorkspaceId(spaces), 2);
}

// 5. Stage Manager grouping & manual merge overrides
{
    const clients = [
        { address: "0x10", class: "kitty", title: "Term 1", mapped: true, hidden: false, monitor: 1, workspace: { id: 1, name: "1" }, size: [900, 600], focusHistoryID: 0 },
        { address: "0x11", class: "kitty", title: "Term 2", mapped: true, hidden: false, monitor: 1, workspace: { id: 1, name: "1" }, size: [900, 600], focusHistoryID: 2 },
        { address: "0x20", class: "firefox", title: "Browser", mapped: true, hidden: false, monitor: 1, workspace: { id: -97, name: "special:stage" }, size: [1200, 800], focusHistoryID: 1 },
        { address: "0x30", class: "code", title: "Editor", mapped: true, hidden: false, monitor: 1, workspace: { id: -97, name: "special:stage" }, size: [1200, 800], focusHistoryID: 3 },
    ];
    const st1 = WM.buildStages(clients, 1, 1, {});
    assert.equal(st1.active.appClass, "kitty");
    assert.equal(st1.active.windows.length, 2);
    assert.deepEqual(plain(st1.inactive).map((s) => s.appClass), ["firefox", "code"]);

    // MS5-7: a parked window belongs to the workspace it was parked on; without an entry (crash) it stays reachable everywhere
    const stageApps = (ws, mon, origins) => plain(WM.buildStages(clients, mon, ws, {}, origins).inactive).map((s) => s.appClass);
    assert.deepEqual(stageApps(1, 1, { "0x20": { ws: 2, mon: 1 } }), ["code"]);
    assert.deepEqual(stageApps(2, 1, { "0x20": { ws: 2, mon: 1 }, "0x30": { ws: 1, mon: 1 } }), ["firefox"]);
    assert.deepEqual(stageApps(2, 1, {}), ["firefox", "code"]);
    // workspace 2 moved to another monitor: its parked windows come along instead of vanishing from both strips
    assert.deepEqual(stageApps(2, 7, { "0x20": { ws: 2, mon: 1 } }), ["firefox"]);

    // Merge firefox into kitty's stage via override
    const st2 = WM.buildStages(clients, 1, 1, { "0x10": "app:kitty", "0x11": "app:kitty", "0x20": "app:kitty" });
    assert.equal(st2.active.windows.length, 3);
    assert.deepEqual(plain(st2.inactive).map((s) => s.appClass), ["code"]);

    // MAC-053: moving/resizing a window keeps the fingerprint, stage-relevant changes do not
    const fp = (cs) => WM.stagesFingerprint({ "DP-1": WM.buildStages(cs, 1, 1, {}) });
    const base = fp(clients);
    const moved = clients.map((c) => (c.address === "0x10" ? { ...c, at: [500, 300], size: [700, 400] } : c));
    assert.equal(fp(moved), base);
    assert.notEqual(fp(clients.map((c) => (c.address === "0x20" ? { ...c, title: "Other" } : c))), base);
    assert.notEqual(fp(clients.map((c) => (c.address === "0x11" ? { ...c, focusHistoryID: -1 } : c))), base);
    assert.notEqual(fp(clients.map((c) => (c.address === "0x30" ? { ...c, workspace: { id: 1, name: "1" } } : c))), base);
    assert.notEqual(fp(clients.slice(1)), base);
    assert.match(wmQml, /var fp = WM\.stagesFingerprint\(byScr\);\s*if \(fp === stageFp\) return;\s*stageFp = fp;\s*stageByScreen = byScr;/);
}

// 6. Reveal Desktop target collection
{
    const clients = [
        { address: "0xa1", class: "kitty", mapped: true, hidden: false, monitor: 1, workspace: { id: 1, name: "1" }, focusHistoryID: 1 },
        { address: "0xa2", class: "firefox", mapped: true, hidden: false, monitor: 1, workspace: { id: 1, name: "1" }, focusHistoryID: 0 },
        { address: "0xa3", class: "org.quickshell", mapped: true, hidden: false, monitor: 1, workspace: { id: 1, name: "1" }, focusHistoryID: 2 },
        { address: "0xa4", class: "code", mapped: true, hidden: false, monitor: 1, workspace: { id: 2, name: "2" }, focusHistoryID: 3 },
    ];
    const targets = WM.collectRevealTargets(clients, 1, 1);
    assert.deepEqual(plain(targets).map((t) => t.addr), ["0xa2", "0xa1"]);
}

// 6b. usableOpts: dock reserves only in hideMode "never", on the edge named by dockPosition, with dock.margin
{
    const mon = { id: 1, name: "DP-1" };
    const base = { barEnabled: true, barH: 28, dockEnabled: true, hideMode: "never", margin: 6, bgHeight: 72, tileGap: 8 };
    const bottom = WM.usableOpts(mon, { ...base, dockPosition: "bottom" });
    assert.equal(bottom.bottomInset, 86);
    assert.equal(bottom.rightInset, 0);
    const left = WM.usableOpts(mon, { ...base, dockPosition: "left" });
    assert.equal(left.bottomInset, 0);
    assert.equal(left.leftInset, 86);
    const right = WM.usableOpts(mon, { ...base, dockPosition: "right" });
    assert.equal(right.bottomInset, 0);
    assert.equal(right.rightInset, 86);
    // auto-hiding dock (smart / always) reserves nothing
    for (const hm of ["smart", "always"]) {
        const o = WM.usableOpts(mon, { ...base, hideMode: hm, dockPosition: "bottom" });
        assert.equal(o.bottomInset, 0, `hideMode ${hm} must not reserve`);
    }
    // dock pinned to another monitor does not reserve on this one
    const other = WM.usableOpts(mon, { ...base, dockPosition: "bottom", dockMonitor: "HDMI-A-1" });
    assert.equal(other.bottomInset, 0);
}

// 6c. focusRank: focusHistoryID 0 (focused) sorts first, not last
{
    const order = [{ focusHistoryID: 3 }, { focusHistoryID: 0 }, { focusHistoryID: 1 }, {}]
        .map((c) => ({ c, r: WM.focusRank(c) }))
        .sort((a, b) => a.r - b.r)
        .map((x) => x.c.focusHistoryID);
    assert.deepEqual(plain(order), [0, 1, 3, null]);
    assert.equal(WM.focusRank({}), 999);
    assert.equal(WM.focusRank({ focusHistoryID: 0 }), 0);
    assert.match(wmQml, /candidates\.sort\(function \(a, b\) \{ return WM\.focusRank\(a\) - WM\.focusRank\(b\); \}\);/);
}

// 7. CaptureGate event-driven storm listener (zero polling timer needed)
{
    let calls = 0;
    const fn = () => { calls++; };
    Gate.registerFailListener(fn);
    for (let i = 0; i < 5; i++) Gate.noteFail();
    assert.equal(calls, 5);
    assert.equal(Gate.recentFails(2000), 5);
    Gate.unregisterFailListener(fn);
    Gate.noteFail();
    assert.equal(calls, 5);
}

// 8. Wiring & RAM/CPU regression guards across QML files
{
    // Roadmap Section 1 wiring
    // modules load by URL with the shared hub as initial property; Mission Control only on its first call
    assert.match(shellQml, /component Module: Loader \{\s*active: false\s*\}/);
    assert.match(shellQml, /Module\s*\{\s*id:\s*wmL;\s*Component\.onCompleted:\s*wmL\.setSource\(Qt\.resolvedUrl\("WindowMgmt\.qml"\),\s*\{\s*hub:\s*sharedHub\s*\}\)\s*\}/);
    assert.match(shellQml, /Module\s*\{\s*id:\s*mcL;\s*Component\.onCompleted:\s*mcL\.setSource\(Qt\.resolvedUrl\("MissionControl\.qml"\),\s*\{\s*hub:\s*sharedHub\s*\}\)\s*\}/);
    assert.match(shellQml, /target:\s*"missioncontrol"/);
    assert.match(shellQml, /target:\s*"expose"/);
    assert.match(shellQml, /target:\s*"stagemanager"/);
    assert.match(shellQml, /target:\s*"tile"/);
    assert.match(shellQml, /target:\s*"desktop"/);
    assert.match(shellQml, /target:\s*"quicknote"/);
    assert.match(decorQml, /tilePop/);
    assert.match(decorQml, /updateDragSnap/);
    assert.match(decorQml, /commitDragSnap/);
    assert.match(barQml, /Move & Resize: Left Half/);
    assert.match(barQml, /Mission Control/);
    assert.match(barQml, /Stage Manager/);
    assert.match(dockQml, /Show All Windows/);
    assert.match(settingsQml, /Hot Corners/);
    assert.match(settingsQml, /Click wallpaper to reveal desktop/);
    assert.match(desktopQml, /handleWallpaperClick/);
    assert.match(wmQml, /Component\.onDestruction:\s*\{[\s\S]*restoreDesktop\(\)[\s\S]*restoreAllStaged\(\)/);

    // RAM & CPU optimization guards
    // loaded while open and through the close animation only; the spring runs only while it moves
    assert.match(mcQml, /Loader\s*\{\s*id:\s*overlayLoader\s*active:\s*root\.shown/);
    assert.match(mcQml, /readonly property bool shown:\s*open \|\| progress > 0/);
    assert.match(mcQml, /FrameAnimation\s*\{\s*running:\s*root\.shown && \(root\.progress !== root\.target \|\| root\.progressVel !== 0\)/);
    assert.match(wmQml, /Loader\s*\{\s*active:\s*root\.snapPreviewActive/);
    assert.match(wmQml, /Loader\s*\{\s*active:\s*root\.desktopRevealed/);
    assert.match(wmQml, /Loader\s*\{\s*active:\s*root\.quickNoteOpen/);
    assert.match(desktopQml, /if \(text === root\.lastScanText\) return;/);
    assert.match(desktopQml, /inotifywait/);
    assert.match(desktopQml, /running:\s*root\.enabled && root\.deskPoll/);
    assert.match(glassCapQml, /sourceItem:\s*\(on && glassCap\.glassOn\) \? cap : null/);
    assert.match(glassCapQml, /textureSize:\s*Qt\.size\(/);
    assert.match(shellQml, /CaptureGate\.registerFailListener/);
    assert.doesNotMatch(shellQml, /interval:\s*250;\s*repeat:\s*true;\s*running:\s*true/);
    assert.match(barQml, /running:\s*root\.barEnabled && !root\.gaming && root\.brightMode === "bl"/);
    assert.match(barQml, /property\s+bool\s+active:\s*barRef\.liquidActive && ui\.snapFresh && ui\.pop === ""/);
    assert.doesNotMatch(barQml, /running:\s*barRef\.liquidActive && ui\.snapFresh && ui\.pop === ""/);
    // the Dock glass FBOs never run while tucked or with a menu open, and hold their last frame at static idle
    assert.match(dockQml, /id:\s*flatSrc\s*visible:\s*false\s*sourceItem:\s*null\s*live:\s*false/);
    assert.match(dockQml, /readonly property bool fboLive:\s*!ui\.tucked && !ui\.menuOpen\s*&&/);
    assert.match(dockQml, /id:\s*bsrc[^}]*live:\s*dg\.fboLive/);
    assert.match(dockQml, /id:\s*bblur\s[^}]*live:\s*dg\.fboLive/);
    assert.match(dockQml, /id:\s*bblur2\s[^}]*live:\s*dg\.bn > 1\.0 && dg\.fboLive/);
    assert.match(dockQml, /id:\s*fillTex[\s\S]*sourceItem:\s*needed \? fillFx : null/);
    assert.match(dockQml, /id:\s*iconTex[\s\S]*sourceItem:\s*needed \? iconFx : null/);
}

// Mission Control on several screens: each screen shows its OWN active workspace (3 monitors, WS 1/2/3);
// a workspace picked on one screen must not leak to the others (the old shared selectedWs emptied the side screens).
{
    const active = { "DP-1": 1, "DP-2": 2, "DP-3": 3 };
    const shown = (picked) => Object.keys(active).map((n) => WM.missionWorkspace(picked, n, active[n]));
    assert.deepEqual(shown({}), [1, 2, 3]);
    assert.deepEqual(shown({ "DP-2": 5 }), [1, 5, 3]);
    // the wiring (pick per screen, capture off after close) is checked black-box in tests/e2e/mission-control.sh
}

// Mission Control open/close morph: one critically damped spring, the same curve at every refresh rate, no overshoot,
// and SUPER+Up mid-way reverses from where it is instead of snapping.
{
    const run = (hz, steps, x0 = 0, v0 = 0, target = 1) => {
        let s = { x: x0, v: v0 }, t = 0, out = [];
        for (let i = 0; i < steps; i++) { s = WM.springStep(s.x, s.v, target, 1 / hz); t += 1 / hz; out.push({ t, x: s.x, v: s.v }); }
        return out;
    };
    for (const hz of [60, 144, 170, 360]) {
        const tr = run(hz, Math.round(hz * 1.0));
        let prev = 0;
        for (const f of tr) { assert.ok(f.x >= prev && f.x <= 1, `${hz} Hz monotonic, no overshoot`); prev = f.x; }
        const at = (p) => tr.find((f) => f.x >= p).t;
        assert.ok(at(0.99) > 0.25 && at(0.99) < 0.35, `${hz} Hz: 99 % at ${at(0.99)}`);
        assert.ok(at(0.999) > 0.35 && at(0.999) < 0.47, `${hz} Hz: 99.9 % at ${at(0.999)}`);
        const rest = tr.find((f) => f.x === 1 && f.v === 0);
        assert.ok(rest && rest.t < 0.6, `${hz} Hz rests exactly on the target`);
    }
    // frame-rate independent: 144 and 360 Hz agree at the same time
    const a = run(144, 36), b = run(360, 90);
    assert.ok(Math.abs(a[35].x - b[89].x) < 1e-9);
    // interrupt: opening for 0.12 s, then closed again -> continuous (no jump), never past either end, rests at 0
    const open = run(144, Math.round(0.12 * 144));
    const mid = open[open.length - 1];
    assert.ok(mid.x > 0.3 && mid.x < 0.95 && mid.v > 0);
    const back = run(144, 144, mid.x, mid.v, 0);
    assert.ok(Math.abs(back[0].x - mid.x) < 0.05, "first reversed frame continues from where it was");
    assert.ok(back.every((f) => f.x >= 0 && f.x <= 1));
    assert.ok(back[back.length - 1].x === 0 && back[back.length - 1].v === 0);
    // and reopened mid-close: rests at 1
    const re = run(144, 144, back[20].x, back[20].v, 1);
    assert.ok(re[re.length - 1].x === 1);
    // opening uses the softer omega 17 (macOS 27 smoother Mission Control): still monotonic, 99 % at ~0.39 s, rests on 1
    {
        let s = { x: 0, v: 0 }, t = 0, prev = 0, t99 = 0;
        for (let i = 0; i < 144; i++) { s = WM.springStep(s.x, s.v, 1, 1 / 144, 17); t += 1 / 144; assert.ok(s.x >= prev && s.x <= 1); prev = s.x; if (!t99 && s.x >= 0.99) t99 = t; }
        assert.ok(t99 > 0.35 && t99 < 0.45, `omega 17: 99 % at ${t99}`);
        assert.ok(s.x === 1 && s.v === 0);
    }
    // a stalled frame (dt clamped to 50 ms by the caller) still lands exactly
    assert.equal(WM.springStep(0.5, 0, 1, 0.05).x < 1, true);
    // closing (omega 55, rest within 2 %) is at rest within 8 frames (0.14 s) of a full-open start, never undershoots 0 and never reopens
    {
        let s = { x: 1, v: 0 }, t = 0, prev = 1;
        while (s.x !== 0 && t < 0.5) { s = WM.springStep(s.x, s.v, 0, 1 / 60, 55, 0.02); t += 1 / 60; assert.ok(s.x >= 0 && s.x <= prev); prev = s.x; }
        assert.ok(s.x === 0 && s.v === 0 && t <= 0.14, `close rested after ${t}`);
        // the default rest threshold is unchanged for callers that pass no epsilon
        let d = { x: 1, v: 0 }, td = 0;
        while (d.x !== 0 && td < 2) { d = WM.springStep(d.x, d.v, 0, 1 / 60, 55); td += 1 / 60; }
        assert.ok(td > t, "the strict default keeps a longer tail than the close threshold");
    }
    // both overlays wire the quick close (Mission Control spring step, Control Center spring response and rest epsilon)
    {
        const mc = readFileSync(new URL("../MacShell/MissionControl.qml", import.meta.url), "utf8");
        const cc = readFileSync(new URL("../MacShell/ControlCenterPanel.qml", import.meta.url), "utf8");
        assert.match(mc, /root\.target > 0 \? 17 : 55, root\.target > 0 \? 0 : 0\.02\)/);
        assert.match(cc, /response: cc\.opening \? 0\.32 : 0\.1; epsilon: cc\.opening \? 0\.001 : 0\.02;/);
        assert.match(cc, /visible: opacity > 0\.05/);
    }
}

// open/close state (interrupt, close while a window closes) is checked black-box in tests/e2e/mission-control.sh

// Mission Control close: a card lands opaque on its window's old place only from a read begun after every event that may have moved it.
// Matrix: fullscreen / close / move on the focused (DP-2) and another output (DP-1), standing open just before close ("pre") or mid-flight,
// checked before the IPC answer, after a racing read begun before the event, and after a fresh read. Mirrors MissionControl.qml's wiring.
{
    const mons = [{ id: 1, name: "DP-1", x: 0, y: 0 }, { id: 2, name: "DP-2", x: 2560, y: 0 }];
    const cl = (addr, ws, at, size, fs = 0) => ({ address: addr, workspace: { id: ws, name: String(ws) }, at, size, fullscreen: fs });
    const before = [cl("0xa", 1, [10, 46], [1265, 1376]), cl("0xb", 1, [1285, 46], [1265, 1376]),
        cl("0xd", 2, [2570, 46], [1269, 1376]), cl("0xc", 2, [3849, 46], [1253, 688]), cl("0xe", 2, [3849, 744], [1253, 678])];
    const monOf = (c) => mons[c.workspace.id === 1 ? 0 : 1];
    const cards = before.map((c) => ({ addr: WM.normAddr(c.address), wsId: c.workspace.id, wsName: c.workspace.name,
        rx: c.at[0] - monOf(c).x, ry: c.at[1] - monOf(c).y, w: c.size[0], h: c.size[1] }));
    const edit = (f) => { const cs = plain(before); f(cs); return cs.filter((c) => c.address); };
    const by = (cs, a) => cs.find((c) => c.address === a);
    const cells = {
        "fs-focused": { ev: [["fullscreen", "1"]], after: edit((cs) => Object.assign(by(cs, "0xd"), { at: [2560, 0], size: [2560, 1440], fullscreen: 1 })), hit: "cde" },
        "fs-other": { ev: [["fullscreen", "1"]], after: edit((cs) => Object.assign(by(cs, "0xa"), { at: [0, 0], size: [2560, 1440], fullscreen: 1 })), hit: "ab" },
        "close-focused": { ev: [["closewindow", "e"]], after: edit((cs) => { by(cs, "0xe").address = ""; by(cs, "0xc").size = [1253, 1376]; }), hit: "ce", keep: "ab" },
        "close-other": { ev: [["closewindow", "b"]], after: edit((cs) => { by(cs, "0xb").address = ""; by(cs, "0xa").size = [2540, 1376]; }), hit: "ab", keep: "cde" },
        "move-focused": { ev: [["movewindow", "e,4"], ["movewindowv2", "e,4,4"]], after: edit((cs) => { by(cs, "0xe").workspace = { id: 4, name: "4" }; by(cs, "0xc").size = [1253, 1376]; }), hit: "ce" },
        "move-other": { ev: [["movewindow", "b,3"], ["movewindowv2", "b,3,3"]], after: edit((cs) => { by(cs, "0xb").workspace = { id: 3, name: "3" }; by(cs, "0xa").size = [2540, 1376]; }), hit: "ab" },
    };
    const sim = () => {
        const st = { evSeq: 0, geoSeq: 0, dirty: {}, stale: {}, geo: before, armed: true, open: true, p: 1 };
        const wsNameOf = (a) => { const c = st.geo.find((x) => WM.normAddr(x.address) === WM.normAddr(a)); return c ? c.workspace.name : ""; };
        return {
            st,
            event(name, data) {     // Connections.onRawEvent
                const sc = WM.mcEventScopes(name, data, wsNameOf);
                st.evSeq++;
                if (sc.length) st.dirty = WM.mcMark(st.dirty, sc, st.evSeq);
                if (!st.armed || (st.open && st.p >= 1)) return;
                if (sc.length) st.stale = WM.mcMark(st.stale, sc, true);
            },
            read() { return st.evSeq; },     // geoRead(): the read remembers the event number it began at
            answer(seq, geo) { st.geoSeq = seq; st.geo = geo; },
            close() { st.open = false; st.p = 0.9; st.stale = Object.assign({}, st.stale, WM.mcStaleSince(st.dirty, st.geoSeq)); },
            lands(card) {     // home && !stale && pic && !moved
                const l = st.geo.find((x) => WM.normAddr(x.address) === card.addr), mon = l && monOf(l);
                const fs = l && st.geo.find((x) => x.fullscreen > 0 && x.workspace.id === l.workspace.id);
                return !WM.mcIsStale(st.stale, card.wsName) && !WM.mcMoved(card, l, mon, fs ? fs.address : "");
            },
        };
    };
    const fails = [];
    for (const [name, cell] of Object.entries(cells)) for (const phase of ["pre", "early", "late"]) {
        const s = sim(), check = (when, cardsToCheck, want) => {
            for (const card of cards) if (cardsToCheck.includes(card.addr.slice(2)) && s.lands(card) !== want) fails.push(`${name}/${phase}/${when}: ${card.addr} ${want ? "fades" : "lands opaque on its old place"}`);
        };
        s.answer(s.read(), before);     // the overview stands on a read of the old layout
        let racing;
        if (phase === "pre") { racing = s.read(); for (const e of cell.ev) s.event(...e); s.close(); s.read(); }
        else { s.close(); racing = s.read(); s.st.p = phase === "early" ? 0.48 : 0.02; for (const e of cell.ev) s.event(...e); }
        check("before the answer", cell.hit, false);
        s.answer(racing, before);     // begun before the event: still shows the old layout
        check("racing read", cell.hit, false);
        s.answer(s.read(), cell.after);
        check("fresh read", cell.hit, false);
        if (cell.keep) check("fresh read", cell.keep, true);     // a scoped event leaves the other workspaces landing
    }
    assert.deepEqual(fails, []);
    // the QML wires exactly these: event -> dirty/stale, read start -> its event number, close -> unverified scopes stale, card -> no opaque landing
    assert.match(mcQml, /var sc = WM\.mcEventScopes\(en, data, root\.wsNameOf\);\s*root\.evSeq\+\+;\s*if \(sc\.length\) root\.dirtyWs = WM\.mcMark\(root\.dirtyWs, sc, root\.evSeq\);/);
    assert.match(mcQml, /if \(sc\.length\) root\.staleWs = WM\.mcMark\(root\.staleWs, sc, true\);/);
    assert.match(mcQml, /function geoRead\(\) \{\s*geoQ\.push\(evSeq\);\s*if \(geoBatchBroken\) geoProcLegacy\.running = true;\s*else geoProc\.running = true;\s*\}/);
    assert.equal((mcQml.match(/var s = root\.geoQ\.shift\(\);/g) || []).length, 2, "both geoProc and geoProcLegacy shift geoQ");
    assert.match(mcQml, /if \(s !== undefined\) root\.geoSeq = s;/);
    assert.match(mcQml, /staleWs = Object\.assign\(\{\}, staleWs, WM\.mcStaleSince\(dirtyWs, geoSeq\)\);/);
    assert.match(mcQml, /return !root\.geo \|\| WM\.mcMoved\(c, l, mon, l && l\.workspace \? liveFs\[l\.workspace\.id\] : ""\);/);
    assert.match(mcQml, /readonly property real solid: home && !stale \? fade : 0/);
    assert.equal((mcQml.match(/geoProc\.running = true/g) || []).length, 1, "every read goes through geoRead()");
    assert.equal((mcQml.match(/geoProcLegacy\.running = true/g) || []).length, 1, "every legacy read goes through geoRead()");
}

console.log("ok");
