// Invariant & behavioral test for settings persistence in MacBar.qml and MacDock.qml.
// Prevents two recurring weeds:
//   1. Drift between settingsSig, saveSettings(), and applySettings() (Item 416: MacDock missed glassRim/glassGrain/glassDebug).
//   2. Blind String(root[k]) signatures returning "[object Object]" for plain objects and fixed-length arrays of objects
//      (ccUsage workaround comment at MacBar.qml, plus focusProfiles / wallpaperSpaces / spotlightActions silently not saving).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

function extractSettingKeys(src, file) {
    const marker = "readonly property var settingKeys:";
    const at = src.indexOf(marker);
    assert.notEqual(at, -1, `${file}: must define single-source-of-truth 'readonly property var settingKeys: [...]'`);
    const start = src.indexOf("[", at);
    assert.notEqual(start, -1, `${file}: settingKeys must be an array literal`);
    // Bracket-balanced scan (string-aware) instead of a lazy regex that stops at the first `]\n`.
    let depth = 0, quote = null, esc = false, end = -1;
    for (let i = start; i < src.length; i++) {
        const c = src[i];
        if (quote) {
            if (esc) esc = false;
            else if (c === "\\") esc = true;
            else if (c === quote) quote = null;
            continue;
        }
        if (c === '"' || c === "'" || c === "`") { quote = c; continue; }
        if (c === "[") depth++;
        else if (c === "]" && --depth === 0) { end = i; break; }
    }
    assert.ok(end > start, `${file}: unbalanced settingKeys array literal`);
    const keys = new Function(`return ${src.slice(start, end + 1)};`)();
    assert.ok(Array.isArray(keys) && keys.length > 0, `${file}: settingKeys must be a non-empty array`);
    return keys;
}

function loadSettingsSig() {
    const src = read("MacShell/SettingsSig.js").replace(/^\s*\.pragma\s+library\s*/m, "");
    const ctx = vm.createContext({ JSON, Array, String, Object });
    vm.runInContext(src, ctx, { filename: "MacShell/SettingsSig.js" });
    return ctx;
}

function liftSettingsSigEvaluator(src, file, SettingsSig) {
    const m = src.match(/readonly property string settingsSig:\s*([^\n]+)/);
    assert.ok(m, `${file}: missing settingsSig binding`);
    const expr = m[1].trim();
    assert.match(
        expr,
        /^settingKeys\.map\(/,
        `${file}: settingsSig must derive directly from settingKeys (no manual duplicated key list): got ${expr}`
    );
    assert.doesNotMatch(
        expr,
        /\bString\(root\[k\]\)/,
        `${file}: settingsSig must not use String(root[k]) (misses plain objects and fixed-length arrays of objects); use SettingsSig.value(root[k])`
    );
    return new Function("root", "settingKeys", "SettingsSig", `return (${expr});`);
}

for (const file of ["MacShell/MacBar.qml", "MacShell/MacDock.qml"]) {
    const src = read(file);
    const keys = extractSettingKeys(src, file);

    // Every persisted key must be unique and declared as a property on the component.
    const seen = new Set();
    const declared = new Set([...src.matchAll(/^\s*(?:readonly\s+)?property\s+\w+\s+([A-Za-z0-9_]+)\s*:/gm)].map((m) => m[1]));
    for (const k of keys) {
        assert.ok(!seen.has(k), `${file}: duplicate key '${k}' in settingKeys`);
        seen.add(k);
        assert.ok(declared.has(k), `${file}: settingKeys entry '${k}' has no declared property`);
    }

    // saveSettings() must iterate settingKeys rather than maintaining a separate manual object literal.
    const saveMatch = src.match(/function saveSettings\(\)\s*\{([\s\S]*?)\n    \}/);
    assert.ok(saveMatch, `${file}: missing saveSettings()`);
    assert.match(
        saveMatch[1],
        /for\s*\([^)]*settingKeys\.length/,
        `${file}: saveSettings() must iterate settingKeys instead of duplicating the key list`
    );
    // A signature change that serialises to the same JSON must not rewrite the file.
    assert.match(
        saveMatch[1],
        /if \(s === lastSavedSettings\) return;/,
        `${file}: saveSettings() must skip no-op writes (diff-gated setText)`
    );

    // applySettings() must apply from settingKeys (directly or via keysToApply parameter).
    const applyMatch = src.match(/function applySettings\(([^)]*)\)\s*\{([\s\S]*?)\n    \}/);
    assert.ok(applyMatch, `${file}: missing applySettings()`);
    const usesParam = applyMatch[1].includes("keysToApply") && applyMatch[2].includes("keysToApply");
    const usesSettingKeys = applyMatch[2].includes("settingKeys");
    assert.ok(
        usesParam || usesSettingKeys,
        `${file}: applySettings() must iterate settingKeys (or keysToApply), not a duplicated local keys array`
    );
}

// Evaluate real SettingsSig.js + real QML settingsSig expressions across all value shapes.
const SettingsSig = loadSettingsSig();
const evalBarSig = liftSettingsSigEvaluator(read("MacShell/MacBar.qml"), "MacShell/MacBar.qml", SettingsSig);
const evalDockSig = liftSettingsSigEvaluator(read("MacShell/MacDock.qml"), "MacShell/MacDock.qml", SettingsSig);

// 1. Plain objects (ccUsage, appUsage, wallpaperSpaces) must change settingsSig on value edits.
{
    const keys = ["ccUsage", "appUsage", "wallpaperSpaces"];
    const base = { ccUsage: { wifi: 1 }, appUsage: { firefox: 2 }, wallpaperSpaces: { "1": "/a.jpg" } };
    const s0 = evalBarSig(base, keys, SettingsSig);
    const s1 = evalBarSig({ ...base, ccUsage: { wifi: 2 } }, keys, SettingsSig);
    const s2 = evalBarSig({ ...base, appUsage: { firefox: 3 } }, keys, SettingsSig);
    const s3 = evalBarSig({ ...base, wallpaperSpaces: { "1": "/b.jpg" } }, keys, SettingsSig);
    assert.notEqual(s0, s1, "ccUsage change must change MacBar settingsSig");
    assert.notEqual(s0, s2, "appUsage change must change MacBar settingsSig");
    assert.notEqual(s0, s3, "wallpaperSpaces change must change MacBar settingsSig");
}

// 2. Fixed-length arrays of objects (focusProfiles, spotlightActions, dockFolders, recentApps) must change settingsSig.
{
    const barKeys = ["focusProfiles", "spotlightActions"];
    const b0 = evalBarSig(
        { focusProfiles: [{ id: "dnd", name: "DND", wallpaper: "" }], spotlightActions: [{ title: "A", cmd: "x" }] },
        barKeys,
        SettingsSig
    );
    const b1 = evalBarSig(
        { focusProfiles: [{ id: "dnd", name: "DND", wallpaper: "/w.png" }], spotlightActions: [{ title: "A", cmd: "x" }] },
        barKeys,
        SettingsSig
    );
    const b2 = evalBarSig(
        { focusProfiles: [{ id: "dnd", name: "DND", wallpaper: "" }], spotlightActions: [{ title: "A", cmd: "y" }] },
        barKeys,
        SettingsSig
    );
    assert.notEqual(b0, b1, "focusProfiles edit with unchanged array length must change MacBar settingsSig");
    assert.notEqual(b0, b2, "spotlightActions edit with unchanged array length must change MacBar settingsSig");

    const dockKeys = ["dockFolders", "recentApps", "accent"];
    const qtColor = (hex) => ({ toString() { return hex; } }); // QML color value type: typeof === "object", String(c) === "#..."
    const d0 = evalDockSig(
        { dockFolders: [{ path: "/a", view: "fan" }], recentApps: [{ id: "kitty" }], accent: qtColor("#0a84ff") },
        dockKeys,
        SettingsSig
    );
    const d1 = evalDockSig(
        { dockFolders: [{ path: "/a", view: "grid" }], recentApps: [{ id: "kitty" }], accent: qtColor("#0a84ff") },
        dockKeys,
        SettingsSig
    );
    const d2 = evalDockSig(
        { dockFolders: [{ path: "/a", view: "fan" }], recentApps: [{ id: "kitty" }], accent: qtColor("#ff3b30") },
        dockKeys,
        SettingsSig
    );
    assert.notEqual(d0, d1, "dockFolders edit must change MacDock settingsSig");
    assert.notEqual(d0, d2, "Qt color (accent) change must change MacDock settingsSig");
}

// 3. No manual saveTimer.restart() workaround needed after ccUsage / appUsage writes in MacBar.qml.
{
    const bar = read("MacShell/MacBar.qml");
    assert.doesNotMatch(bar, /ccUsage = u;[^\n]*\n\s*saveTimer\.restart\(\);/, "ccNoteUse no longer needs manual saveTimer.restart() workaround");
    assert.doesNotMatch(bar, /appUsage = u;[^\n]*\n\s*saveTimer\.restart\(\);/, "launchApp no longer needs manual saveTimer.restart() workaround");
}

console.log("test_settings_persistence: ok");
