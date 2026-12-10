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

// MAC-042: only connected devices mac-earbuds-ctl could count as audio feed the gate
{
    const src = readFileSync(new URL("../MacShell/BluetoothModel.js", import.meta.url), "utf8").replace(/^\s*\.pragma\s+library\s*/m, "");
    const audioCount = new Function(`${src}\nreturn connectedAudioCount;`)();
    const mouse = { name: "MX Master 3", icon: "input-mouse", connected: true };
    const kbd = { name: "Keychron K2", icon: "input-keyboard", connected: true };
    const gate = devs => earbuds(false, true, audioCount(devs), false);
    assert.equal(gate([mouse]), false);                                                       // only a BT mouse connected
    assert.equal(gate([mouse, kbd]), false);                                                  // mouse + keyboard
    assert.equal(gate([mouse, { name: "Buds", icon: "audio-headset", connected: false }]), false); // earbuds paired, not connected
    assert.equal(gate([mouse, { name: "Speaker", icon: "audio-card", connected: true }]), true);   // audio icon
    assert.equal(gate([{ name: "My Phones", icon: "audio-headphones", connected: true }]), true);
    assert.equal(gate([{ name: "Sony WH-1000XM5", icon: "phone", connected: true }]), true);   // name matches AUDIO_NAME_RE
    assert.equal(gate([{ name: "X", deviceName: "AirPods Pro", icon: "phone", connected: true }]), true);
    assert.equal(gate([{ name: "Unknown", icon: "", connected: true }]), true);             // no icon: keep polling (UUID match)
    // the JS pattern must stay in sync with the script's AUDIO_NAME_RE
    const py = readFileSync(new URL("../MacShell/assets/mac-earbuds-ctl", import.meta.url), "utf8");
    const pyRe = py.match(/AUDIO_NAME_RE = re\.compile\(\s*r"([^"]+)"/)[1];
    assert.ok(src.includes(`/${pyRe}/i`), "AUDIO_NAME_RE in BluetoothModel.js differs from mac-earbuds-ctl");
    const bar = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");
    assert.match(bar, /shouldPollEarbuds\(popOpen, root\.btOn, root\.btConnectedAudio,/, "earbuds gate must use the audio count");
}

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

// ── MAC-PERF-B01 (MAC-041, 043..046): fewer spawns and rebuilds while idle
{
    const bar = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");
    const lock = readFileSync(new URL("../MacLock/shell.qml", import.meta.url), "utf8");
    // MAC-041: one looping nvidia-smi (first GPU), not one per 2 s tick; restarts after exit while still wanted
    const nv = bar.slice(bar.indexOf("id: nvidiaProc"), bar.indexOf("id: nvidiaRestart") + 200);
    assert.match(nv, /"--id=0", "--loop-ms=2000"/, "nvidia-smi must loop itself");
    assert.match(nv, /SplitParser/, "nvidia-smi lines must be streamed");
    assert.match(nv, /onExited: if \(root\.nvidiaWanted\) nvidiaRestart\.restart\(\)/, "nvidia-smi must restart after it exits");
    assert.match(bar, /nvidiaWanted: barEnabled && barWidgetEnabled\("cpuRam"\) && !!_sysResSrc && _sysResSrc\.gpu === "NVIDIA"/);
    const readFn = fn("MacBar.qml", "readSysRes").toString();
    assert.doesNotMatch(readFn, /nvidiaProc\.running = true/, "the 2 s tick must not start nvidia-smi");
    // MAC-043: the calendar grid depends on the day, not on every clock tick
    assert.match(bar, /calDay: Qt\.formatDate\(clock\.date, "yyyyMMdd"\)/);
    assert.match(bar, /calData: \{ calDay; return calCells\(\); \}/);
    assert.doesNotMatch(bar, /calData: \{ clock\.date;/);
    // MAC-044: emoji catalog not loaded in the startup burst; on Spotlight open, Emoji panel, or 15 s later
    assert.doesNotMatch(bar, /onSettingsReadyChanged: \{[^}]*emojiEnsure/, "emoji catalog must not load at settingsReady");
    assert.match(bar, /else \{ spotEver = true; root\.emojiEnsure\(\); \}/, "first Spotlight open must load the catalog");
    assert.match(bar, /if \(m === "emoji"\) \{ root\.emojiEnsure\(\);/, "Emoji panel must load the catalog");
    assert.match(bar, /interval: 15000; running: root\.settingsReady && !root\.emojiTried; onTriggered: root\.emojiEnsure\(\)/);
    // MAC-045: backlight percent rounded exactly like brightnessctl -m (float math + roundf); goldens from its C formula
    const pct = fn("MacBar.qml", "backlightPct");
    for (const [c, m, r] of [[0, 255, 0], [255, 255, 100], [128, 255, 50], [1, 7, 14], [25440, 96000, 26], [50400, 96000, 52],
                             [31800, 120000, 26], [70200, 120000, 58], [937, 1515, 62]]) assert.equal(pct(c, m), r, `${c}/${m}`);
    for (const [c, m] of [[NaN, 100], [5, NaN], [5, 0], [-1, 100]]) assert.equal(pct(c, m), -1);
    const refresh = fn("MacBar.qml", "refreshBrightness").toString();
    assert.match(refresh, /brightMode === "bl" && brightDev !== ""[\s\S]*blCurFile\.reload\(\)/, "bl must be read in-process");
    assert.match(refresh, /brightDev = "";[\s\S]*brightProc\.running = true/, "unreadable sysfs must fall back to the script");
    const sh = readFileSync(new URL("../MacShell/assets/brightness.sh", import.meta.url), "utf8");
    assert.match(sh, /echo "bl \$\{p:-50\} \$\(printf '%s' "\$l" \| cut -d, -f1\)"/, "get must name the backlight device");
    // MAC-046: MacLock caps poll only while engaged, plus once at start and on engage
    assert.match(lock, /interval: 700; repeat: true; running: lockState\.engaged; triggeredOnStart: true/);
    assert.match(lock, /Component\.onCompleted: \{ pickPrimary\(\); lockState\.checkCaps\(\); \}/);
    assert.match(lock, /function poke\(\) \{\s*if \(!engaged\) checkCaps\(\);/);
}
console.log("ok");
