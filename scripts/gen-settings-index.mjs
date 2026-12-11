#!/usr/bin/env node
// Builds the settings search index in MacShell/SettingsNav.js from MacShell/SettingsWindow.qml: every literal row title
// (`title: I18n.tr("…")`, with its literal subtitle) and section header (`SLabel { header: true; text: I18n.tr("…") }`) of
// each pane, so Settings' sidebar search can find and jump to single settings.
// Usage: node scripts/gen-settings-index.mjs [--check]   (--check: exit 1 if SettingsNav.js is stale, write nothing)
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const lit = String.raw`I18n\.tr\("((?:[^"\\]|\\.)*)"\)`;
const unq = s => JSON.parse(`"${s}"`);

export function buildIndex(qml) {
    // pane id -> component id, from the content Loader's map ({ wifi: paneWifi, ... })
    const map = /sourceComponent: \(\{([\s\S]*?)\}\)\[prefsWindow\.panes/.exec(qml);
    if (!map) throw new Error("pane map not found in SettingsWindow.qml");
    const paneOf = [...map[1].matchAll(/(\w+):\s*(pane\w+)/g)].map(m => [m[1], m[2]]);
    // top-level components: "    Component {" + "        id: paneX" up to the closing "    }"
    const comps = {};
    for (const m of qml.matchAll(/^    Component \{\n        id: (pane\w+)\n([\s\S]*?)^    \}$/gm)) comps[m[1]] = m[2];
    const rowsOf = (cid, seen = new Set()) => {
        if (seen.has(cid) || !comps[cid]) return [];
        seen.add(cid);
        const body = comps[cid], out = [];
        const lines = body.split("\n");
        // a whole literal value: followed by ";", "}" or the end of the line (not "+ …" or "? …")
        const titleRe = new RegExp(String.raw`(?<![\w.])title: ${lit}\s*(?:;|\}|$)`);
        const subRe = new RegExp(String.raw`(?<![\w.])subtitle: ${lit}\s*(?:;|\}|$)`);
        for (let i = 0; i < lines.length; i++) {
            const ln = lines[i];
            let m = titleRe.exec(ln);
            if (m) {
                const e = { t: unq(m[1]) };
                // literal subtitle on the same line or within the next lines of the same row
                const same = subRe.exec(ln);
                if (same) e.s = unq(same[1]);
                else for (let j = i + 1; j < Math.min(i + 4, lines.length); j++) {
                    const s = subRe.exec(lines[j]);
                    if (s) { e.s = unq(s[1]); break; }
                    if (/(?<![\w.])title:|\{\s*$/.test(lines[j])) break;
                }
                out.push(e);
                continue;
            }
            m = new RegExp(String.raw`SLabel \{.*header: true.*text: ${lit}`).exec(ln);
            if (m) { out.push({ t: unq(m[1]) }); continue; }
            m = /sourceComponent: (pane\w+)/.exec(ln);
            if (m) out.push(...rowsOf(m[1], seen));
        }
        return out;
    };
    const index = [];
    for (const [pid, cid] of paneOf) {
        const seen = new Set();
        for (const e of rowsOf(cid)) {
            if (seen.has(e.t)) continue;
            seen.add(e.t);
            index.push({ p: pid, ...e });
        }
    }
    return index;
}

export function renderBlock(index) {
    return "var INDEX = [\n" + index.map(e => "    " + JSON.stringify(e)).join(",\n") + "\n];\n";
}

const BEGIN = "// BEGIN GENERATED INDEX (node scripts/gen-settings-index.mjs; do not edit by hand)\n";
const END = "// END GENERATED INDEX";

export function regenerate(navSrc, qml) {
    const a = navSrc.indexOf(BEGIN), b = navSrc.indexOf(END);
    if (a < 0 || b < a) throw new Error("generated-index markers missing in SettingsNav.js");
    return navSrc.slice(0, a + BEGIN.length) + renderBlock(buildIndex(qml)) + navSrc.slice(b);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const qmlPath = new URL("../MacShell/SettingsWindow.qml", import.meta.url);
    const navPath = new URL("../MacShell/SettingsNav.js", import.meta.url);
    const nav = readFileSync(navPath, "utf8");
    const next = regenerate(nav, readFileSync(qmlPath, "utf8"));
    if (process.argv.includes("--check")) {
        if (next !== nav) { console.error("MacShell/SettingsNav.js index is stale: run node scripts/gen-settings-index.mjs"); process.exit(1); }
    } else if (next !== nav) writeFileSync(navPath, next);
}
