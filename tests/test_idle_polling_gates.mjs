// Runs the idle-polling gate helpers from MacBar.qml / MacDock.qml.   node tests/test_idle_polling_gates.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function fn(file, name) {
    const qml = readFileSync(new URL(`../MacShell/${file}`, import.meta.url), "utf8");
    const at = qml.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `${name} missing in ${file}`);
    const open = qml.indexOf("{", at);
    let end = open + 1;
    for (let depth = 1; depth > 0; end++) depth += qml[end] === "{" ? 1 : qml[end] === "}" ? -1 : 0;
    return new Function(`return (${qml.slice(at, end)})`)();
}

const dock = fn("MacDock.qml", "shouldRefreshDockForEvent");
for (const n of ["windowtitle", "windowtitlev2", "activewindow", "screencast", "screencastv2"]) assert.equal(dock(n), false, n);
for (const n of ["workspace", "openwindow", "closewindow", "focusedmon", "fullscreen"]) assert.equal(dock(n), true, n);

const discord = fn("MacBar.qml", "shouldPollDiscord");
assert.equal(discord(false, false, false), false);   // idle, also with Discord open but not in a call
assert.equal(discord(false, true, false), true);     // call streams
assert.equal(discord(true, false, false), true);     // Audio Hub popover open
assert.equal(discord(false, false, true), true);     // was in a call: one more poll to see it end

const earbuds = fn("MacBar.qml", "shouldPollEarbuds");
assert.equal(earbuds(false, false, 0, false), false);       // idle
assert.equal(earbuds(false, true, 0, false), false);        // BT on, nothing connected
assert.equal(earbuds(false, false, 2, false), false);       // stale count with BT off
assert.equal(earbuds(false, true, 1, false), true);         // a device is connected
assert.equal(earbuds(true, false, 0, false), true);         // popover open
assert.equal(earbuds(false, false, 0, true), true);         // was connected: one more poll to see it drop

// ── Item 316 / MAC-B04 idle-spawn regression (REPORT.md in macshell-ab-before-after-20261209):
// the 30 s accent timer must NOT periodically spawn the shared wallpaper probe (wpProc in shell.qml:
// tr/sed/head/hyprctl pipes). With awww/swww installed, external wallpaper changes are still picked up
// by a lightweight probeLiveWallpaper() (just an awww/swww query); without awww/swww (hyprpaper/Noctalia)
// it falls back to the full probe so external changes are still noticed (REVIEW-316-R1 B1).
// sampleWallpaperColor() stays spawn-free for an unchanged path, shell.qml re-probes on
// workspace/monitor events (wpKick) and on its 15 s timer while no path is known, and the bar/still
// paths re-probe immediately (startGlass, Component.onCompleted, setwallProc).
{
    const { readFileSync: rf } = await import("node:fs");
    const barSrc = rf(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");
    const shellSrc = rf(new URL("../MacShell/shell.qml", import.meta.url), "utf8");
    const tickAt = barSrc.indexOf("interval: 30000");
    assert.notEqual(tickAt, -1, "30 s accent timer missing");
    const tick = barSrc.slice(tickAt, barSrc.indexOf("\n", tickAt));
    assert.doesNotMatch(tick, /refreshWallpaper/, "idle 30 s tick must not spawn wpProc");
    assert.match(tick, /root\.hub\.probeLiveWallpaper\(\)/, "30 s tick must use the lightweight live-wallpaper probe");
    assert.match(tick, /root\.sampleWallpaperColor\(\)/, "30 s tick must still (re)sample the known path");
    // the lightweight probe itself: no wpProc, only awww/swww, and gated by the startup tool check
    const fnAt = shellSrc.indexOf("function probeLiveWallpaper()");
    assert.notEqual(fnAt, -1, "shell.qml probeLiveWallpaper() missing");
    const probeOpen = shellSrc.indexOf("{", fnAt);
    let probeEnd = probeOpen + 1;
    for (let depth = 1; depth > 0; probeEnd++) depth += shellSrc[probeEnd] === "{" ? 1 : shellSrc[probeEnd] === "}" ? -1 : 0;
    const probe = shellSrc.slice(fnAt, probeEnd);
    assert.match(probe, /wallpaperToolAvailable/, "probeLiveWallpaper must be gated by the startup tool check");
    assert.match(probe, /liveWallpaperProc\.running = true/, "probeLiveWallpaper must start the lightweight probe when awww/swww is present");
    // B1 (REVIEW-316-R1): without awww/swww (hyprpaper/Noctalia) the full probe must still run, or an external
    // hyprpaper change would never surface in the non-liquid idle bar.
    assert.match(probe, /else[\s\S]*wpProc\.running = true/, "probeLiveWallpaper must fall back to the full probe without awww/swww");
    const liveAt = shellSrc.indexOf("id: liveWallpaperProc");
    assert.notEqual(liveAt, -1, "liveWallpaperProc missing");
    const liveProc = shellSrc.slice(liveAt, liveAt + 1200);
    assert.match(liveProc, /awww query/, "live probe must query awww");
    assert.match(liveProc, /swww query/, "live probe must fall back to swww");
    assert.doesNotMatch(liveProc, /hyprctl hyprpaper/, "live probe must not run the full wpProc parse");
    // awww/swww installed but no daemon answering (hyprpaper in use): the empty result falls back to the full probe
    const liveCollector = shellSrc.slice(shellSrc.indexOf("id: liveWallpaperProc"), shellSrc.indexOf("id: geoProc"));
    assert.match(liveCollector, /p === ""[\s\S]*wpProc\.running = true/, "empty live probe must fall back to the full probe");
    assert.match(shellSrc, /wallpaperToolCheck\.running = true/, "startup tool check is never started");
    // detection on events/other paths must survive
    assert.match(shellSrc, /wpKick\.restart\(\)/, "shell.qml no longer re-probes on workspace/monitor events");
    assert.match(barSrc, /id: setwallProc[\s\S]{0,2000}root\.hub\.refreshWallpaper/, "setwallProc no longer re-probes after a still change");
    assert.match(barSrc, /function startGlass\(\) \{[^}]*hub\.refreshWallpaper\(\)/, "startGlass no longer probes at glass start");
}
console.log("ok");
