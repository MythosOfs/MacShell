// Item 806 (R13 C1): the desktop player widget follows the menu bar's player, live streams have no length, the
// automatic weather location is looked up again after 6 h, the Stage Manager strip scrolls.
//   node tests/test_r13_c1_widgets.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
const qml = read("MacWidgets.qml"), wmQml = read("WindowMgmt.qml");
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
function fn(ctx, name) {
    const m = new RegExp(`function ${name}\\(([^)]*)\\)`).exec(qml);
    if (m) ctx[name] = run(ctx, block(qml, m[0]), m[1]);
}

const PLAYING = 1, PAUSED = 2;
function mpris(name, on) {
    return { dbusName: "org.mpris.MediaPlayer2." + name, playbackState: on ? PLAYING : PAUSED, get isPlaying() { return this.playbackState === PLAYING; },
             toggles: 0, togglePlaying() { this.toggles++; this.playbackState = this.isPlaying ? PAUSED : PLAYING; } };
}
function widgetPlayer(hub, players) {
    const ctx = { MenuBar, MprisPlaybackState: { Paused: PAUSED }, Mpris: { players: { values: players } }, omValues: (m) => m.values, hub };
    return run(ctx, block(qml, "readonly property var player:"))();
}

test("R13d-15: pausing twice pauses and resumes the first player, the second one is untouched", () => {
    const list = [mpris("spotify", true), mpris("firefox", true)];
    const last = { name: "" };
    const bar = {
        playerPick: null,
        get player() { return MenuBar.pickPlayer(list, this.playerPick, PAUSED, last); },
        toggleIslandPlayer() { this.playerPick = MenuBar.playerPickFor(list, this.player.dbusName); this.player.togglePlaying(); },
    };
    for (const on of [false, true]) {
        assert.equal(widgetPlayer({ bar }, list), list[0]);
        bar.toggleIslandPlayer();
        assert.equal(list[0].isPlaying, on);
        assert.equal(widgetPlayer({ bar }, list), list[0], "the widget keeps showing the player that was clicked");
    }
    assert.deepEqual(list.map((p) => p.toggles), [2, 0]);
});

test("R13d-15: without a bar the widget uses the same rule and skips the playerctld mirror", () => {
    const list = [mpris("playerctld", true), mpris("spotify", true)];
    assert.equal(widgetPlayer(null, list), list[1]);
    assert.equal(widgetPlayer({ bar: null }, []), null);
});

test("R13d-16: an absurd stream length does not reach the lyrics search", () => {
    const key = /readonly property string trackKey: ([\s\S]*?)\n    onTrackKeyChanged/.exec(qml)[1];
    const player = { trackTitle: "Live", trackArtist: "Radio", trackAlbum: "", lengthSupported: true, length: 9223372036854 };
    const len = /readonly property real trackLength: (.*)/.exec(qml)?.[1];
    const ctx = { player, MenuBar, get root() { return this; }, get trackLength() { return new Function("player", "MenuBar", `return (${len});`)(player, MenuBar); }, lyricsWanted: true, lrcProc: { running: false }, trackKey: "", lyricsReqKey: "", lrcTitle: "", lrcArtist: "", lrcAlbum: "", lrcDur: "", lrcPending: false };
    const keyOf = () => new Function("ctx", `with (ctx) { return (${key}); }`)(ctx);
    assert.equal(keyOf(), "Live|Radio||0");
    fn(ctx, "fetchLyrics");
    ctx.fetchLyrics();
    assert.equal(ctx.lrcDur, "0");
    player.length = 4500;
    ctx.lrcProc.running = false;
    ctx.fetchLyrics();
    assert.equal(ctx.lrcDur, "4500");
    assert.equal(keyOf(), "Live|Radio||4500");
});

const H = 3600 * 1000, NOW = 1_800_000_000_000;
const FORECAST = JSON.stringify({ current: { temperature_2m: 3, weather_code: 3, is_day: 1, time: "2026-12-24T10:00" },
    hourly: { time: ["2026-12-24T10:00"], temperature_2m: [3], weather_code: [3], is_day: [1] },
    daily: { time: ["2026-12-24"], temperature_2m_max: [4], temperature_2m_min: [1], weather_code: [3] } });
// starts from a cache file and answers every request until nothing runs any more
function weather(cache, over = {}, locAnswer = '{"latitude":48.1,"longitude":11.6,"city":"Munich"}') {
    const calls = [], proc = (name) => ({ on: false, get running() { return this.on; }, set running(v) { if (v && !this.on) calls.push(name); this.on = v; } });
    const ctx = {
        ready: true, wxNeeded: true, tempUnit: "C", locMode: "auto", cityName: "", debugLog: false, console,
        wxReady: false, wxCity: "—", wxLocated: true, wxLat: 0, wxLon: 0, wxHavePos: false, wxLocAt: 0, wxPlace: "", wxHourly: [], wxDaily: [],
        wxRefreshPending: false, wxGen: 0, wxReqId: 0, wxReqUnit: "", wxFails: 0, wxError: "",
        locProc: proc("loc"), geoProc: proc("geo"), wxProc: proc("wx"), wxRetry: { restart() { calls.push("retry"); }, stop() { } },
        wmo: () => ({ k: "cloud" }), hourLabel: () => "Now", dayLabel: () => "Today",
        Date: { now: () => NOW }, Qt: { callLater: (f) => f() }, saved: null, ...over,
    };
    ctx.root = ctx;
    ctx.wxCache = { setText(t) { ctx.saved = JSON.parse(t); } };
    for (const f of ["startWxFetch", "wxResponseIsStale", "flushWxRefresh", "refresh", "wxFail", "wxSaveCache", "wxLocationStale"]) fn(ctx, f);
    if (cache) run({ ...ctx, root: ctx, text: () => JSON.stringify(cache) }, block(qml, "onLoaded:", qml.indexOf("id: wxCache")))();
    ctx.shownAtStart = ctx.wxCity;
    const answer = (id, text) => {
        run(new Proxy(ctx, { has: (t, k) => k === "text" || k in t, get: (t, k) => (k === "text" ? text : t[k]) }),
            block(qml, "onStreamFinished:", qml.indexOf(`id: ${id}`)))();
        ctx[id].running = false;
        ctx.flushWxRefresh();
    };
    ctx.refresh();
    for (let i = 0; i < 10 && (ctx.locProc.on || ctx.wxProc.on || ctx.geoProc.on); i++) {
        if (ctx.wxProc.on) answer("wxProc", FORECAST);
        else if (ctx.locProc.on) answer("locProc", locAnswer);
        else answer("geoProc", '{"results":[{"latitude":52.5,"longitude":13.4,"name":"Berlin"}]}');
    }
    return { ctx, calls };
}
const cached = (hours, extra) => ({ city: "Berlin", temp: 1, hi: 2, lo: 0, code: 3, day: true, unit: "C", hourly: [], daily: [], lat: 52.5, lon: 13.4,
                                    place: "Berlin", located: true, havePos: true, at: NOW, locAt: NOW - hours * H, ...extra });

test("MS5-5: a location older than 6 h is used at once and looked up exactly once in the background", () => {
    const { ctx, calls } = weather(cached(7));
    assert.equal(ctx.shownAtStart, "Berlin");
    assert.deepEqual(calls, ["wx", "loc", "wx"]);
    assert.equal(ctx.wxCity, "Munich");
    assert.equal(ctx.saved.lat, 48.1);
    assert.equal(ctx.saved.locAt, NOW);
});
test("MS5-5: a one hour old location is not looked up and keeps its age in the cache", () => {
    const { ctx, calls } = weather(cached(1));
    assert.deepEqual(calls, ["wx"]);
    assert.equal(ctx.saved.locAt, NOW - H);
});
test("MS5-5: a cache from before this change has no age and is renewed once", () => {
    assert.deepEqual(weather(cached(0, { locAt: undefined })).calls, ["wx", "loc", "wx"]);
});
test("MS5-5: a failed background lookup keeps the old position, without error or retry loop", () => {
    const { ctx, calls } = weather(cached(7), {}, "");
    assert.deepEqual(calls, ["wx", "loc"]);
    assert.equal(ctx.wxCity, "Berlin");
    assert.equal(ctx.wxError, "");
});
test("MS5-5: a typed city never triggers the IP lookup, a first start without cache does", () => {
    assert.deepEqual(weather(cached(7, { located: false }), { locMode: "city", cityName: "Berlin" }).calls, ["geo", "wx"]);
    assert.deepEqual(weather(null).calls, ["loc", "wx"]);
    assert.deepEqual(weather(null, {}, "").calls, ["loc", "retry"]);
});

test("MS5-7: the strip offers every stage and scrolls instead of cutting off after five", () => {
    const expr = /readonly property var stages: (.*)/.exec(wmQml)[1];
    const stages = new Function("stageData", `return (${expr});`)({ inactive: [1, 2, 3, 4, 5, 6, 7] });
    assert.equal(stages.length, 7);
    const flick = block(wmQml, "Flickable", wmQml.indexOf("id: stripBox"));
    assert.match(flick, /contentHeight: stageCol\.implicitHeight/);
    assert.match(flick, /id: stageCol/);
});
