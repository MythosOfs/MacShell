// Static gate: untrusted text (clipboard, filenames, window titles, app names, media metadata, notifications,
// transcriptions) must never be parsed as rich text. Every Text with a dynamic `text:` binding must set
// `textFormat: Text.PlainText` (a ternary with a RichText branch is only allowed when PlainText is the fallback).
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";

const root = new URL("../", import.meta.url);
const files = readdirSync(new URL("../MacShell", import.meta.url))
    .filter(f => f.endsWith(".qml"))
    .map(f => `MacShell/${f}`);
files.push("shared/MorphText.qml");

function blocks(src, type) {
    const out = [];
    const re = new RegExp(`(?<![\\w.])${type}\\s*\\{`, "g");
    for (let m; (m = re.exec(src));) {
        const i = src.indexOf("{", m.index);
        let d = 0, j = i;
        for (; j < src.length; j++) {
            if (src[j] === "{") d++;
            else if (src[j] === "}" && --d === 0) break;
        }
        out.push({ start: m.index, body: src.slice(i, j + 1) });
    }
    return out;
}

function dynamicText(body) {
    const m = body.match(/(?<![\w.])text\s*:/);
    if (!m) return false;
    const rest = body.slice(m.index + m[0].length).trimStart();
    if (rest.startsWith('"')) {
        const q = rest.match(/^"(?:[^"\\]|\\.)*"/);
        if (q && /^[\s;}\n\r]/.test(rest.slice(q[0].length))) return false;
    }
    return true;
}

let checked = 0;
const bad = [];
for (const rel of files) {
    const src = readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
    for (const b of blocks(src, "Text")) {
        if (!dynamicText(b.body)) continue;
        checked++;
        if (!/textFormat\s*:[^;\n]*Text\.PlainText/.test(b.body))
            bad.push(`${rel}:${src.slice(0, b.start).split("\n").length}`);
    }
    for (const type of ["TextArea", "TextEdit"]) {
        for (const b of blocks(src, type)) {
            if (!dynamicText(b.body)) continue;
            checked++;
            if (!/textFormat\s*:[^;\n]*TextEdit\.PlainText/.test(b.body))
                bad.push(`${rel}:${src.slice(0, b.start).split("\n").length} (${type})`);
        }
    }
}
assert.deepEqual(bad, [], `dynamic text without PlainText:\n${bad.join("\n")}`);

const morph = readFileSync(new URL("../shared/MorphText.qml", import.meta.url), "utf8");
assert.equal((morph.match(/textFormat:\s*Text\.PlainText/g) || []).length, 2,
    "MorphText must render both its crisp and blurred Text as PlainText");

const spot = readFileSync(new URL("../MacShell/SpotlightPanel.qml", import.meta.url), "utf8");
for (const binding of ['text: clipGhost.en ? clipGhost.en.text : ""',
    'text: cr.modelData ? cr.modelData.title : ""', 'text: cr.modelData ? cr.modelData.sub : ""']) {
    const i = spot.indexOf(binding);
    assert.ok(i >= 0, `missing Spotlight binding: ${binding}`);
    const near = spot.slice(Math.max(0, i - 400), i);
    assert.match(near, /textFormat:\s*Text\.PlainText/, `Spotlight binding must be PlainText: ${binding}`);
}

console.log(`ok - r8 untrusted text (${checked} dynamic text bindings, 0 without PlainText)`);
