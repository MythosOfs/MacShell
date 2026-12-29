// System Settings navigation (SettingsNav.js): sidebar groups, live search over panes and single settings, history, and the
// generated settings index staying in sync with SettingsWindow.qml and its SettingsPane*.qml pages.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { loadSources, paneFiles, regenerate } from "../scripts/gen-settings-index.mjs";

const read = p => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const navSrc = read("MacShell/SettingsNav.js");
const sources = loadSources();
const qml = sources["SettingsWindow.qml"];
const Nav = new Function(`${navSrc.replace(/^\s*\.pragma\s+library\s*/m, "")}\nreturn { GROUPS, INDEX, sidebarOrder, sidebarModel, score, go, back, forward };`)();

// the panes as the shell defines them (MacDock.qml settingsPanes)
const dock = read("MacShell/MacDock.qml");
const lit = /readonly property var settingsPanes: (\[[\s\S]*?\n    \])/.exec(dock);
assert.ok(lit, "settingsPanes not found in MacDock.qml");
const panes = new Function(`return ${lit[1]};`)();
const ids = panes.map(p => p.id);
const idx = id => ids.indexOf(id);

// 0. every link into Settings names an existing pane: openSettings("…") / openPrefs("…") and "System Settings → …" in texts
const names = panes.map(p => p.name);
const shellDir = new URL("../MacShell/", import.meta.url);
let links = 0;
for (const f of readdirSync(shellDir, { recursive: true }).filter(f => /\.(qml|js|py)$/.test(f))) {
    const text = readFileSync(new URL(f, shellDir), "utf8");
    for (const m of text.matchAll(/open(?:Settings|Prefs)\("([^"]+)"\)/g)) {
        links++;
        assert.ok(ids.includes(m[1]), `${f}: ${m[0]} names no Settings pane`);
    }
    for (const m of text.matchAll(/System Settings (?:→|›|\\u2192) ([^\n]{0,40})/g)) {
        links++;
        assert.ok(names.some(n => m[1].startsWith(n)), `${f}: "${m[0]}" names no Settings pane`);
    }
}
assert.ok(links >= 20, `only ${links} links into Settings found`);

// 1. index is generated from the current SettingsWindow.qml + SettingsPane*.qml
assert.equal(regenerate(navSrc, sources), navSrc, "SettingsNav.js index is stale: run node scripts/gen-settings-index.mjs");

// 2. every pane reachable: once in the sidebar, has a page component, and has searchable rows
const order = Nav.sidebarOrder(panes);
assert.deepEqual(order.map(e => e.i).sort((a, b) => a - b), panes.map((_, i) => i), "each pane exactly once in the sidebar");
const pages = new Map(paneFiles(sources).map(([id, file, cid]) => [id, [file, cid]]));
for (const id of ids) {
    const pg = pages.get(id);
    assert.ok(pg, `pane ${id} has no page in the content Loader`);
    if (pg[1]) assert.ok(sources[pg[0]].includes(`id: ${pg[1]}\n`), `page component ${pg[1]} missing in ${pg[0]}`);
}
// pages whose rows are all dynamic (Control Center modules) are found by their name and keywords only
const noRows = ids.filter(id => !Nav.INDEX.some(e => e.p === id));
assert.deepEqual(noRows, ["controlcenter"], "every other pane has searchable settings");
for (const g of Nav.GROUPS) for (const id of g) assert.ok(ids.includes(id), `GROUPS names unknown pane ${id}`);
// a pane the groups don't know still shows, in a trailing group
const extra = panes.concat([{ id: "zzz", name: "New Pane", keys: "" }]);
assert.equal(Nav.sidebarOrder(extra).at(-1).i, panes.length);

// 3. sidebar: groups in macOS order, a hairline flag where a group starts
const all = Nav.sidebarModel(panes, Nav.INDEX, "", s => s);
assert.equal(all.length, panes.length);
assert.deepEqual(all.slice(0, 3).map(e => ids[e.i]), ["wifi", "bluetooth", "network"]);
assert.equal(all[0].sep, false);
assert.equal(all.filter(e => e.sep).length, Nav.GROUPS.length - 1, "one separator per group boundary");
assert.ok(all.every(e => e.k === "pane"));

// 4. live search: pages and single settings, with the row's pane right before it
const rowsFor = q => Nav.sidebarModel(panes, Nav.INDEX, q, s => s).filter(e => e.k === "row");
const panesFor = q => Nav.sidebarModel(panes, Nav.INDEX, q, s => s).filter(e => e.k === "pane").map(e => ids[e.i]);
assert.deepEqual(rowsFor("night shift").map(e => [ids[e.i], e.t])[0], ["displays", "Night Shift"]);
assert.ok(panesFor("night").includes("displays"), "a row hit brings its pane");
assert.deepEqual(rowsFor("Menu Bar size")[0], { k: "row", i: idx("menubar"), t: "Menu Bar size" }, "exact title ranks first");
assert.ok(panesFor("bluetooth").includes("bluetooth"), "page title hit");
assert.ok(panesFor("ssid").includes("wifi"), "page keyword hit");
assert.ok(rowsFor("blue light").some(e => e.t === "Night Shift"), "subtitle words find a row");
assert.ok(rowsFor("NIGHT").length > 0, "case-insensitive");
assert.deepEqual(Nav.sidebarModel(panes, Nav.INDEX, "qqxxzz", s => s), [], "no hits");
assert.equal(Nav.sidebarModel(panes, Nav.INDEX, "   ", s => s).length, panes.length, "blank query = all panes");
{
    const m = Nav.sidebarModel(panes, Nav.INDEX, "dock", s => s, 4);
    for (let n = 0; n < m.length; n++) if (m[n].k === "row") {
        let k = n; while (m[k].k === "row") k--;
        assert.equal(m[k].i, m[n].i, "row listed under its own pane");
    }
    const perPane = {};
    for (const e of m) if (e.k === "row") perPane[e.i] = (perPane[e.i] || 0) + 1;
    assert.ok(Object.values(perPane).every(c => c <= 4), "at most 4 rows per pane");
}
// translated UI: the translated title is searchable too
const de = { "Night Shift": "Nachtmodus" };
assert.ok(Nav.sidebarModel(panes, Nav.INDEX, "nachtmodus", s => de[s] || s).some(e => e.k === "row" && e.t === "Night Shift"));

// 5. history: go clears forward, back / forward walk it, no-ops at the ends
let s = { cur: 0, back: [], fwd: [] };
s = Nav.go(s, 3); s = Nav.go(s, 5);
assert.deepEqual(s, { cur: 5, back: [0, 3], fwd: [] });
assert.equal(Nav.go(s, 5), s, "same pane: no history entry");
s = Nav.back(s); assert.deepEqual(s, { cur: 3, back: [0], fwd: [5] });
s = Nav.back(s); s = Nav.back(s); assert.deepEqual(s, { cur: 0, back: [], fwd: [5, 3] });
s = Nav.forward(s); assert.deepEqual(s, { cur: 3, back: [0], fwd: [5] });
s = Nav.go(s, 7); assert.deepEqual(s, { cur: 7, back: [0, 3], fwd: [] });
assert.equal(Nav.forward(s), s);

// 6. the window wires it up: search field, jump, shortcuts, < > buttons
for (const needle of ["Nav.sidebarModel(panes, Nav.INDEX, query, I18n.tr", "prefsWindow.openHit(navItem.modelData)",
    "Keys.onReturnPressed: prefsWindow.openFirstHit()", '"Ctrl+F"', '"Alt+Left"', '"Alt+Right"', "prefsWindow.back()", "prefsWindow.forward()"])
    assert.ok(qml.includes(needle), `SettingsWindow.qml lost: ${needle}`);


// 7. the precomputed lowercase index must return exactly what the naive per-keystroke search did
function referenceModel(panes, index, q, tr, rowsPerPane) {
    const order = Nav.sidebarOrder(panes), out = []; let lastG = -1;
    const pane = (e) => { out.push({ k: "pane", i: e.i, g: e.g, sep: lastG >= 0 && e.g !== lastG }); lastG = e.g; };
    if (String(q || "").trim() === "") { for (const e of order) pane(e); return out; }
    const cap = rowsPerPane || 4;
    for (const o of order) {
        const p = panes[o.i], hits = [];
        for (let r = 0; r < index.length; r++) {
            const e = index[r];
            if (e.p !== p.id) continue;
            const sc = Nav.score(q, [e.t, tr(e.t)], e.s ? [e.s, tr(e.s)] : []);
            if (sc > 0) hits.push({ t: e.t, sc, o: r });
        }
        const paneHit = Nav.score(q, [p.name, tr(p.name)], [p.keys || ""]) > 0
            || (p.de || []).some((w) => w === q.trim() || (q.trim().length >= 4 && w.startsWith(q.trim())));
        if (!paneHit && hits.length === 0) continue;
        pane(o);
        hits.sort((a, b) => b.sc - a.sc || a.o - b.o);
        for (let r = 0; r < hits.length && r < cap; r++) out.push({ k: "row", i: o.i, t: hits[r].t });
    }
    return out;
}
const trDe = (s) => ({ "Wi-Fi": "WLAN", "Dock": "Dock", "Sound": "Ton", "Battery": "Akku" }[s] || s);
for (const q of ["", "  ", "w", "wifi", "s", "sound", "dock", "battery", "glass", "zzz", "akku", "ton", "night shift"])
    for (const tr of [(x) => x, trDe])
        assert.deepEqual(Nav.sidebarModel(panes, Nav.INDEX, q, tr, 4), referenceModel(panes, Nav.INDEX, q, tr, 4),
            `sidebarModel differs from the naive algorithm for ${JSON.stringify(q)}`);

console.log(`ok: settings nav (${panes.length} panes, ${Nav.INDEX.length} searchable settings)`);
