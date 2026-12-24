// Golden + benchmark tests for the cached Spotlight/help/clipboard search helpers (SearchCore.js).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}

const SC = loadPragmaLib("MacShell/SearchCore.js", ["buildAppIndex", "searchApps", "clipLower", "filterClip"]);
const MB = loadPragmaLib("MacShell/MenuBar.js", ["flattenMenuItems"]);

// ── reference implementations: the code as it was before the cache ──
function oldSearchApps(list, q, appUsage) {
    q = (q || "").trim().toLowerCase();
    if (q === "") return [];
    var hits = [];
    for (var i = 0; i < list.length; i++) {
        var e = list[i], n = e.name.toLowerCase(), sc = 0;
        if (n === q) sc = 100;
        else if (n.indexOf(q) === 0) sc = 80;
        else if (n.indexOf(" " + q) >= 0) sc = 60;
        else if (n.indexOf(q) >= 0) sc = 40;
        else if ((e.genericName || "").toLowerCase().indexOf(q) >= 0) sc = 25;
        else if ((e.comment || "").toLowerCase().indexOf(q) >= 0) sc = 10;
        else {
            var kw = e.keywords || [];
            for (var k = 0; k < kw.length; k++) if (String(kw[k]).toLowerCase().indexOf(q) >= 0) { sc = 15; break; }
        }
        if (sc > 0) hits.push({ e: e, s: sc + Math.min(appUsage[e.id] || 0, 20) });
    }
    hits.sort(function (a, b) { return b.s - a.s; });
    return hits.map(function (h) { return h.e; });
}

function oldClipFiltered(src, q, limit, runner) {
    q = (q || "").trim().toLowerCase();
    var out = [];
    for (var i = 0; i < src.length && out.length < limit; i++) {
        var en = src[i];
        if (q !== "" && en.text.toLowerCase().indexOf(q) < 0 && en.label.toLowerCase().indexOf(q) < 0) continue;
        var it = {};
        for (var k in en) it[k] = en[k];
        it.confirm = false;
        it.run = runner(en);
        out.push(it);
    }
    return out;
}

// ── fixtures ──
const apps = [
    { id: "firefox.desktop", name: "Firefox", genericName: "Web Browser", comment: "Browse the Web", keywords: ["Internet", "Browser"] },
    { id: "files.desktop", name: "Files", genericName: "File Manager", comment: "Browse files", keywords: ["folder"] },
    { id: "terminal.desktop", name: "Terminal", genericName: "Terminal Emulator", comment: "Run commands", keywords: ["Shell", "Console"] },
    { id: "gimp.desktop", name: "GIMP", genericName: "Image Editor", comment: "Edit images", keywords: ["Photo"] },
    { id: "code.desktop", name: "Code", genericName: "Code Editor", comment: "Write code", keywords: ["IDE", "Editor"] },
    { id: "spotify.desktop", name: "Spotify", genericName: "Music Player", comment: "Stream music", keywords: ["Audio"] },
    { id: "settings.desktop", name: "Settings", genericName: "System Settings", comment: "Configure the system", keywords: [] },
    { id: "discord.desktop", name: "Discord", genericName: "Chat", comment: "Talk with friends", keywords: ["Messenger"] }
];
const usage = { "firefox.desktop": 7, "terminal.desktop": 3, "files.desktop": 25 };
const queries = ["", "f", "fi", "fire", "FIREFOX", "  code  ", "editor", "browse", "music", "shell", "zzz", "e", "a"];

// ── golden: searchApps ──
const index = SC.buildAppIndex(apps);
for (const q of queries) {
    assert.deepEqual(
        SC.searchApps(index, q, usage).map(e => e.id),
        oldSearchApps(apps, q, usage).map(e => e.id),
        `searchApps mismatch for ${JSON.stringify(q)}`);
}

// ── bucket ranking: broad queries matching more than the sort threshold stay identical to a stable sort ──
const manyApps = [];
for (let i = 0; i < 400; i++) manyApps.push({ id: i, name: ["Viewer", "Video", "Vim", "Code", "Files"][i % 5] + " " + i,
    genericName: "App " + i, comment: "v thing " + i, keywords: ["v", "k" + i] });
const manyIndex = SC.buildAppIndex(manyApps);
const manyUsage = {}; for (let i = 0; i < 400; i += 7) manyUsage[i] = (i % 20) + 1;
for (const q of ["v", "vi", "view", "code", "app", "k1"]) {
    assert.deepEqual(
        SC.searchApps(manyIndex, q, manyUsage).map(e => e.id),
        oldSearchApps(manyApps, q, manyUsage).map(e => e.id),
        `bucket ranking mismatch for ${JSON.stringify(q)}`);
}

// ── cache invalidation: a rebuilt index must never show a stale lowercase name ──
let live = apps.slice();
let liveIndex = SC.buildAppIndex(live);
assert.equal(SC.searchApps(liveIndex, "zzznew", {}).length, 0);
live = live.concat([{ id: "new.desktop", name: "ZzzNew", genericName: "", comment: "", keywords: [] }]);
liveIndex = SC.buildAppIndex(live);
assert.deepEqual(SC.searchApps(liveIndex, "zzznew", {}).map(e => e.id), ["new.desktop"]);

// ── golden: clipFiltered ──
function clipEntries() {
    return [
        { id: "1", text: "https://Example.com/Path", kind: "url", label: "URL \u2022 Example.com", host: "Example.com", thumb: "", color: "", sub: "URL \u2022 Example.com \u2022 Copied 10:00" },
        { id: "2", text: "#AABBCC", kind: "color", label: "Color", host: "", thumb: "", color: "#AABBCC", sub: "Color" },
        { id: "3", text: "Hello World", kind: "text", label: "Text", host: "", thumb: "", color: "", sub: "Text" },
        { id: "4", text: "[[ binary data 1.2 MB image/png 800x600 ]]", kind: "image", label: "Image \u2022 PNG \u2022 1.2 MB", host: "", thumb: "file:///x.img", color: "", sub: "Image \u2022 PNG" }
    ].map(en => Object.assign(en, SC.clipLower(en.text, en.label)));
}
const runner = en => function () { return en.id; };
for (const q of ["", "EX", "example", "color", "world", "png", "nomatch"]) {
    const src = clipEntries();
    const oldSrc = clipEntries();
    const got = SC.filterClip(src, q, 150, runner);
    const want = oldClipFiltered(oldSrc, q, 150, runner);
    assert.deepEqual(got.map(e => [e.id, e.text, e.label, e.confirm, e.run()]),
                     want.map(e => [e.id, e.text, e.label, e.confirm, e.run()]),
                     `clipFiltered mismatch for ${JSON.stringify(q)}`);
    for (const e of got) {
        assert.equal(e._text, undefined, "internal lowercase field leaked");
        assert.equal(e._label, undefined, "internal lowercase field leaked");
    }
    // the returned entry is a copy: mutating it must not touch the source entry
    if (got.length > 0) {
        got[0].title = "mutated";
        assert.notEqual(src[0].title, "mutated");
    }
}
// clipLower keeps the exact old case-insensitive match semantics
assert.deepEqual(SC.clipLower("ÄBC", "Label"), { _text: "äbc", _label: "label" });

// ── help search pool: flattenMenuItems stays a pure function of the pool ──
const pool = [
    { label: "File", items: [{ kind: "item", label: "New Window" }, { kind: "sep" }, { kind: "item", label: "Save", children: [{ kind: "item", label: "Save As" }] }] },
    { label: "Help", items: [{ kind: "item", label: "Hyprland Wiki" }, { kind: "item", label: "Quickshell Documentation" }] }
];
const helpHits = MB.flattenMenuItems(pool, "h", 14);
assert.deepEqual(MB.flattenMenuItems(pool, "h", 14), helpHits, "flattenMenuItems must be deterministic");
assert.ok(helpHits.some(h => String(h.item && h.item.label).toLowerCase().includes("h")));

// ── wiring: helpSearchHits uses the cached pool property, not a rebuild per keystroke ──
const bar = ["MacBar.qml", "MacBarScreen.qml"].map((f) => f === "MacBar.qml" ? qmlSource(f) : readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8")).join("\n");
assert.ok(/readonly property var helpPool: \{[^}]*pop !== "help"[^}]*dbusMenuTick[^}]*allMenuSearchPool\(\)/s.test(bar),
    "helpPool must be gated on the open Help menu and pin the dbus menu revision");
assert.ok(bar.includes("MenuBar.flattenMenuItems(helpPool, helpQuery, 14)"),
    "helpSearchHits must read the cached helpPool");
assert.ok(!bar.includes("menuSearchPool"), "the eager root-level menuSearchPool binding must be gone");
assert.ok(bar.includes("SearchCore.buildAppIndex(appList)"), "appSearchIndex must be a binding on appList");
assert.ok(bar.includes("SearchCore.filterClip(clipEntries, q, 150, clipRunner)"), "clipFiltered must use the cached helper");

// ── microbenchmark: median of 7 runs, old vs new ──
function median(xs) { const s = xs.slice().sort((a, b) => a - b); return s[Math.floor(s.length / 2)]; }
function bench(fn, runs) {
    const times = [];
    for (let r = 0; r < runs; r++) {
        const t0 = performance.now();
        for (let i = 0; i < 20; i++) fn();
        times.push(performance.now() - t0);
    }
    return median(times);
}
const bigApps = [];
for (let i = 0; i < 400; i++) bigApps.push({ id: `app${i}.desktop`, name: `Application Number ${i} Something Long`, genericName: "Generic Tool", comment: "A comment about this application", keywords: ["alpha", "beta", "gamma"] });
const bigIndex = SC.buildAppIndex(bigApps);
const benchQueries = ["a", "app", "numb", "gamma", "tool", "zz", "application number"];
const oldAppMs = bench(() => { for (const q of benchQueries) oldSearchApps(bigApps, q, usage); }, 7);
const newAppMs = bench(() => { for (const q of benchQueries) SC.searchApps(bigIndex, q, usage); }, 7);
const clipSrc = [];
for (let i = 0; i < 150; i++) {
    const en = { id: String(i), text: `entry number ${i} with some longer text payload`, kind: "text", label: "Text", host: "", thumb: "", color: "" };
    const low = SC.clipLower(en.text, en.label);
    en._text = low._text; en._label = low._label;
    clipSrc.push(en);
}
const oldClipSrc = clipSrc.map(e => ({ ...e, text: e.text, label: e.label }));
const oldClipMs = bench(() => { for (const q of ["e", "entry", "number 1", "payload", "zz"]) oldClipFiltered(oldClipSrc, q, 150, runner); }, 7);
const newClipMs = bench(() => { for (const q of ["e", "entry", "number 1", "payload", "zz"]) SC.filterClip(clipSrc, q, 150, runner); }, 7);

console.log(`bench searchApps  old ${oldAppMs.toFixed(3)} ms  new ${newAppMs.toFixed(3)} ms`);
console.log(`bench clipFilter  old ${oldClipMs.toFixed(3)} ms  new ${newClipMs.toFixed(3)} ms`);

console.log("ok");
