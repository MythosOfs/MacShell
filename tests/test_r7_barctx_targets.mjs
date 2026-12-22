// Every `barCtx.member` reference in MacShell QML must be declared on the MacBar root (MacBar.qml).
// Lazily loaded backends call public MacBar properties/functions/signals through barCtx; a typo or a member
// moved into a backend without a host declaration fails at runtime with "TypeError: ... is not a function".
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const DIR = new URL("../MacShell/", import.meta.url).pathname;
const bar = readFileSync(join(DIR, "MacBar.qml"), "utf8");

const members = new Set();
for (const line of bar.split("\n")) {
    let m = /^    (?:(?:readonly|default)\s+)*property\s+[\w.<>]+\s+([A-Za-z_$][\w$]*)/.exec(line);
    if (m) { members.add(m[1]); continue; }
    m = /^    function\s+([A-Za-z_$][\w$]*)/.exec(line);
    if (m) { members.add(m[1]); continue; }
    m = /^    signal\s+([A-Za-z_$][\w$]*)/.exec(line);
    if (m) members.add(m[1]);
}
assert.ok(members.size > 800, `parsed only ${members.size} MacBar members`);

function qmlFiles(dir) {
    const out = [];
    for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) out.push(...qmlFiles(p));
        else if (name.endsWith(".qml")) out.push(p);
    }
    return out;
}

const missing = new Map();
let refs = 0;
for (const path of qmlFiles(DIR)) {
    const src = readFileSync(path, "utf8");
    for (const m of src.matchAll(/\bbarCtx\.([A-Za-z_$][\w$]*)/g)) {
        refs++;
        if (!members.has(m[1])) {
            const rel = path.slice(DIR.length);
            if (!missing.has(m[1])) missing.set(m[1], new Set());
            missing.get(m[1]).add(rel);
        }
    }
}
assert.ok(refs > 1000, `scanned only ${refs} barCtx references`);
assert.deepEqual([...missing].map(([name, files]) => `${name} (${[...files].join(", ")})`), [],
    "barCtx references members that MacBar.qml does not declare");
console.log(`ok - r7 barCtx targets (${refs} refs, ${members.size} MacBar members, 0 missing)`);
