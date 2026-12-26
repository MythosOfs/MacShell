#!/usr/bin/env node
// Builds the settings search index in MacShell/SettingsNav.js from MacShell/SettingsWindow.qml and its page files
// MacShell/SettingsPane*.qml: every literal row title (`title: I18n.tr("…")`, with its literal subtitle) and section header
// (`SLabel { header: true; text: I18n.tr("…") }`) of each pane, so Settings' sidebar search can find and jump to single settings.
// Usage: node scripts/gen-settings-index.mjs [--check]   (--check: exit 1 if SettingsNav.js is stale, write nothing)
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const lit = String.raw`I18n\.tr\("((?:[^"\\]|\\.)*)"\)`;
const unq = s => {
    try { return JSON.parse(`"${s}"`); } catch {}
    let out = "";
    for (let i = 0; i < s.length; i++) {
        if (s[i] !== "\\") { out += s[i]; continue; }
        const c = s[++i];
        if (c === "u" && s[i + 1] === "{") {
            const end = s.indexOf("}", i + 2);
            out += String.fromCodePoint(parseInt(s.slice(i + 2, end), 16));
            i = end;
        } else if (c === "u") {
            out += String.fromCharCode(parseInt(s.slice(i + 1, i + 5), 16));
            i += 4;
        } else if (c === "x") {
            out += String.fromCharCode(parseInt(s.slice(i + 1, i + 3), 16));
            i += 2;
        } else if (c === "\n") {
        } else {
            out += { n: "\n", r: "\r", t: "\t", b: "\b", f: "\f", v: "\v", "0": "\0" }[c] ?? c;
        }
    }
    return out;
};

// SettingsWindow.qml, its shared controls SettingsControls.qml and every MacShell/SettingsPane*.qml, as { fileName: source }
export function loadSources(dir = new URL("../MacShell/", import.meta.url)) {
    const names = ["SettingsWindow.qml", "SettingsControls.qml", ...readdirSync(dir).filter(f => /^SettingsPane\w+\.qml$/.test(f)).sort()];
    return Object.fromEntries(names.map(f => [f, readFileSync(new URL(f, dir), "utf8")]));
}

// pane id -> [page file, component id or null for a one-page file], in the order of the content Loader's switch
export function paneFiles(sources) {
    const win = sources["SettingsWindow.qml"];
    const sw = /function show\(\) \{\n\s*switch \(pane\) \{([\s\S]*?)\n\s*\}\n\s*\}/.exec(win || "");
    if (!sw) throw new Error("pane switch not found in SettingsWindow.qml");
    const out = [];
    let pending = [];
    for (const m of sw[1].matchAll(/case "(\w+)":|setSource\(Qt\.resolvedUrl\("(\w+\.qml)"\)/g)) {
        if (m[1]) { pending.push(m[1]); continue; }
        const file = m[2], qml = sources[file];
        if (qml === undefined) throw new Error(`page file ${file} not found`);
        const map = /^    sourceComponent: \(\{([^\n]*)\}\)\[paneId\]$/m.exec(qml);
        for (const pid of pending) {
            const c = map && new RegExp(String.raw`\b${pid}: (pane\w+)`).exec(map[1]);
            if (map && !c) throw new Error(`pane ${pid} missing in ${file}`);
            out.push([pid, file, c ? c[1] : null]);
        }
        pending = [];
    }
    return out;
}

export function buildIndex(sources) {
    const panes = paneFiles(sources);
    // components: "    Component {" + "        id: paneX" up to the closing "    }"; a one-page file is its own page
    const comps = {};
    for (const [, file, cid] of panes) {
        if (cid === null) comps[file] = sources[file];
        else for (const m of sources[file].matchAll(/^    Component \{\n        id: (pane\w+)\n([\s\S]*?)^    \}$/gm)) comps[m[1]] = m[2];
    }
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
    for (const [pid, file, cid] of panes) {
        const seen = new Set();
        for (const e of rowsOf(cid ?? file)) {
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

export function regenerate(navSrc, sources) {
    const a = navSrc.indexOf(BEGIN), b = navSrc.indexOf(END);
    if (a < 0 || b < a) throw new Error("generated-index markers missing in SettingsNav.js");
    return navSrc.slice(0, a + BEGIN.length) + renderBlock(buildIndex(sources)) + navSrc.slice(b);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const navPath = new URL("../MacShell/SettingsNav.js", import.meta.url);
    const nav = readFileSync(navPath, "utf8");
    const next = regenerate(nav, loadSources());
    if (process.argv.includes("--check")) {
        if (next !== nav) { console.error("MacShell/SettingsNav.js index is stale: run node scripts/gen-settings-index.mjs"); process.exit(1); }
    } else if (next !== nav) writeFileSync(navPath, next);
}
