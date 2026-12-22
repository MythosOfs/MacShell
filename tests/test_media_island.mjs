// Now-playing island: player choice, bar layout, playlist and link parsing, timer gates, translations.   node tests/test_media_island.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (f) => readFileSync(new URL(`../${f}`, import.meta.url), "utf8");
const lib = (f, names) => new Function(`${read(f).replace(/^\s*\.pragma\s+library\s*/m, "")}\nreturn { ${names} };`)();
const M = lib("MacShell/MenuBar.js", "mediaPlayers, pickPlayer, playerPickFor, islandLayout, mediaTime, mediaLength, webUrl, normalizeQuickPlaylists, parsePlaylists, DEFAULT_QUICK_PLAYLISTS");

// ── which player ──
const PAUSED = 2;
const pl = (name, state) => ({ dbusName: `org.mpris.MediaPlayer2.${name}`, isPlaying: state === "play", playbackState: { play: 1, pause: PAUSED, stop: 0 }[state] });
const helium = pl("chromium.instance1", "pause"), spotify = pl("spotify", "play"), mpv = pl("mpv", "stop"), ctld = pl("playerctld", "play");
const pick = (ps, p) => M.pickPlayer(ps, p, PAUSED, { name: "" })?.dbusName.split(".")[3] ?? null;
assert.equal(pick([], null), null);
assert.equal(pick([mpv, helium], null), "chromium", "paused before stopped");
assert.equal(pick([mpv, helium, spotify], null), "spotify", "playing before paused");
const chosen = M.playerPickFor([helium, spotify], helium.dbusName);
assert.equal(pick([helium, spotify], chosen), "chromium", "a picked paused player stays although another one plays");
assert.equal(pick([helium, spotify, pl("vlc", "play")], chosen), "spotify", "a player that starts later ends the pick");
assert.equal(pick([pl("chromium.instance1", "stop"), spotify], chosen), "spotify", "a stopped pick is dropped");
assert.equal(pick([spotify], chosen), "spotify", "a pick that quit is dropped");
const pausedSpotify = pl("spotify", "pause"), last = spotify.dbusName;
assert.equal(M.pickPlayer([helium, pausedSpotify], null, PAUSED, { name: last }), pausedSpotify, "paused: the one that was shown stays");
assert.equal(M.pickPlayer([helium, pl("vlc", "play"), pausedSpotify], null, PAUSED, { name: last }).dbusName.split(".")[3], "vlc", "playing before the last one");
assert.equal(pick([pl("vlc", "play"), pausedSpotify], M.playerPickFor([pl("vlc", "play"), spotify], last)), "spotify", "the pause button keeps its player");
// Every sequence of five steps with three players: the shown one changes only when another player starts, one is picked, or it
// stops itself, or it is paused from outside while another one plays. The island's own pause button never changes it.
const names = ["a", "b", "c"], steps = ["play", "pause", "stop", "pick"].flatMap((op) => names.map((n) => [op, n])).concat([["button", ""]]);
function walk(state, pick, last, shown, path) {
    if (path.length === 5) return;
    for (const [op, who] of steps) {
        const now = { ...state }, l = { ...last };
        let p = pick && { name: pick.name, playing: pick.playing };
        const list = () => names.map((n) => pl(n, now[n])), bus = (n) => `org.mpris.MediaPlayer2.${n}`;
        const show = () => M.pickPlayer(list(), p, PAUSED, l).dbusName.split(".")[3];
        if (op === "button" ? now[shown] === "stop" : op === "pick" ? now[who] === "stop" : now[who] === op) continue;
        if (op === "pick" || op === "button") { p = M.playerPickFor(list(), bus(who || shown)); show(); }
        if (op === "button") now[shown] = now[shown] === "play" ? "pause" : "play";
        else if (op !== "pick") now[who] = op;
        const next = show(), at = [...path, `${op} ${who}`];
        if (op === "pick") assert.equal(next, who, at.join(", "));
        else if (next !== shown) assert.ok(op === "play" || now[shown] === "stop" || (op === "pause" && who === shown && now[next] === "play"), `${at.join(", ")}: ${shown} -> ${next}`);
        walk(now, p, l, next, at);
    }
}
walk({ a: "stop", b: "stop", c: "stop" }, null, { name: "" }, "a", []);
assert.deepEqual(M.mediaPlayers([ctld, spotify]), [spotify], "playerctld only mirrors another player");
assert.deepEqual(M.mediaPlayers([ctld]), [ctld]);

// ── where it goes ──
for (const s of [0.8, 1, 1.5]) for (const barW of [1280, 1920, 2560, 3840]) for (const left of [120, 400, 700]) for (const right of [200, 480]) for (const ws of [0, 26, 180]) {
    const end = barW - right, wsW = ws * s, r = M.islandLayout(barW, left, end, wsW, s), at = JSON.stringify({ s, barW, left, right, ws, r });
    if (r.w === 0) { assert.equal(r.wsShift, 0, at); continue; }
    const wsX = barW / 2 + r.wsShift - wsW / 2;
    assert.ok(r.w >= 190 * s && r.w <= 300 * s, at);
    assert.ok(r.x + r.w <= end && r.x >= left, `clear of the menus and the status items ${at}`);
    if (ws) assert.ok(wsX >= left && wsX + wsW < r.x, `workspaces fit between the menus and the island ${at}`);
}
assert.equal(M.islandLayout(2560, 300, 2100, 26, 1).x, 1130, "centred when there is room");
assert.equal(M.islandLayout(1280, 620, 900, 180, 1).w, 0, "no room: hidden, workspaces stay");

// ── times ──
assert.deepEqual([0, 59.9, 187, 3729, -4, NaN].map(M.mediaTime), ["0:00", "0:59", "3:07", "1:02:09", "0:00", "0:00"]);
assert.deepEqual([243, 0, -1, 9223372036854, undefined].map(M.mediaLength), [243, 0, 0, 0, 0], "live streams have no length");

// ── quick playlists: only web links reach xdg-open ──
assert.equal(M.webUrl(" music.youtube.com/playlist?list=LM "), "https://music.youtube.com/playlist?list=LM");
assert.equal(M.webUrl("HTTP://localhost:8080/x"), "HTTP://localhost:8080/x");
for (const bad of ["", "file:///etc/passwd", "javascript:alert(1)://x", "--help", "https://", "https://a b", "ssh://host", null]) {
    const u = M.webUrl(bad);
    assert.ok(u === "" || u.startsWith("https://"), `${bad} -> ${u}`);
}
assert.equal(M.webUrl("file:///etc/passwd"), "");
assert.deepEqual(M.normalizeQuickPlaylists(undefined), M.DEFAULT_QUICK_PLAYLISTS);
assert.deepEqual(M.normalizeQuickPlaylists([]), [], "an emptied list stays empty");
assert.deepEqual(M.normalizeQuickPlaylists([{ name: " Mix ", url: "example.com/a" }, { name: "x", url: "file:///x" }, null, 7]), [{ name: "Mix", url: "https://example.com/a" }]);

// ── org.mpris.MediaPlayer2.Playlists through busctl; browsers answer with an error and no output ──
assert.deepEqual(M.parsePlaylists('{"type":"a(oss)","data":[[["/pl/1","Focus",""],["/pl/2","",""],["/pl/ --x","Bad",""]]]}'), [{ id: "/pl/1", name: "Focus" }]);
for (const none of ["", "{}", "null", '{"data":[]}', "Call failed: No such interface"]) assert.deepEqual(M.parsePlaylists(none), [], none);

// ── no timer runs unless something plays ──
const timers = (f) => [...read(f).matchAll(/Timer \{[\s\S]*?running:\s*([\s\S]*?)(?:;|\n\s*onTriggered)/g)].map((m) => new Function("c", `with (c) { return !!(${m[1]}); }`));
const [eq, ...eqRest] = timers("MacShell/BarMediaIsland.qml"), [pos, ...posRest] = timers("MacShell/MediaIslandPopover.qml");
assert.equal(eqRest.length + posRest.length, 0, "one timer each");
const bar = (o) => ({ isl: { playing: true, shown: true }, win: { visible: true, barShown: true, modelData: { name: "DP-1" } }, barRef: { reduceMotion: false, gaming: false, screenFullscreen: {} }, ...o });
assert.equal(eq(bar()), true);
assert.equal(eq(bar({ isl: { playing: false, shown: true } })), false, "paused");
assert.equal(eq(bar({ isl: { playing: true, shown: false } })), false, "hidden");
assert.equal(eq(bar({ win: { visible: true, barShown: false, modelData: { name: "DP-1" } } })), false, "auto-hidden bar");
for (const o of [{ reduceMotion: true }, { gaming: true }, { screenFullscreen: { "DP-1": true } }]) assert.equal(eq(bar({ barRef: { ...bar().barRef, ...o } })), false, JSON.stringify(o));
assert.equal(pos({ med: { latchOn: true, playing: true, len: 243 } }), true);
for (const o of [{ latchOn: false }, { playing: false }, { len: 0 }]) assert.equal(pos({ med: { latchOn: true, playing: true, len: 243, ...o } }), false, JSON.stringify(o));

// ── every text of the island exists in German, Spanish and Russian ──
const texts = new Set(["MacShell/BarMediaIsland.qml", "MacShell/MediaIslandPopover.qml"].flatMap((f) => [...read(f).matchAll(/I18n\.tr\("([^"]+)"\)/g)].map((m) => m[1])));
for (const t of ["Now Playing island", "Playlist links", "Quick Playlists"]) texts.add(t);
for (const l of ["de", "es", "ru"]) {
    const src = read(`shared/lang/${l}.js`);
    for (const t of texts) assert.ok(src.includes(`${JSON.stringify(t)}:`), `${l}: ${t}`);
}
console.log("ok media island");
