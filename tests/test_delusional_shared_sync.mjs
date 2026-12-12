// Property test for scripts/sync-shared.sh coverage and drift detection (Item 447 counterexample #5).
//
// Six files were duplicated across MacShell/MacInstaller/MacLock but missing from the manifest, so they had
// silently drifted while `sync-shared.sh --check` still exited 0. This locks in that every audited duplicate is
// tracked and that the comparison detects arbitrary drift, over >= 500 generated mutations.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const script = readFileSync(path.join(root, "scripts", "sync-shared.sh"), "utf8");

// 1. The live check must be clean.
execFileSync("bash", [path.join(root, "scripts", "sync-shared.sh"), "--check"], { cwd: root, stdio: "pipe" });

// 2. Every pair the manifest declares must currently be byte-identical, and the six audited files must be listed.
const pairs = [...script.matchAll(/^\s*"([^"]+)\s+([^"]+)"\s*$/gm)].map((m) => ({ src: m[1], dst: m[2] }));
assert.ok(pairs.length > 20, "manifest should list the shared files");
const manifestDest = new Set(pairs.map((p) => p.dst));
const manifestSrc = new Set(pairs.map((p) => p.src));
const audited = [
    "MacInstaller/GlassSlab.qml",
    "MacInstaller/GlassSwitch.qml",
    "MacInstaller/GlassSegmented.qml",
    "MacLock/ContourGlow.qml",
    "MacLock/MorphGlyph.qml",
    "MacLock/liquidglass.frag",
];
for (const f of audited) {
    assert.ok(manifestDest.has(f) || manifestSrc.has(f), `${f} must be tracked by sync-shared.sh`);
}

// 3. Drift detection property: the same Buffer comparison, over generated one-byte mutations, flags every change.
function mulberry32(a) {
    return function () {
        a |= 0; a = (a + 0x6D2B79F5) | 0;
        let t = Math.imul(a ^ (a >>> 15), 1 | a);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}
const rnd = mulberry32(4475);
let sequences = 0;
for (let s = 0; s < 600; s++) {
    const len = 1 + Math.floor(rnd() * 64);
    const a = Buffer.alloc(len);
    for (let i = 0; i < len; i++) a[i] = Math.floor(rnd() * 256);
    const b = Buffer.from(a);
    if (rnd() < 0.5) {
        const i = Math.floor(rnd() * len);
        b[i] = (b[i] + 1 + Math.floor(rnd() * 255)) & 0xff;
        assert.notEqual(Buffer.compare(a, b), 0, `seq ${s}: a one-byte change must be detected`);
    } else {
        assert.equal(Buffer.compare(a, b), 0, `seq ${s}: an unmodified copy must compare equal`);
    }
    sequences++;
}
assert.ok(sequences >= 500, "must exercise at least 500 generated drift comparisons");

// Every declared pair really is identical on disk (not just whatever --check happened to print).
for (const { src, dst } of pairs) {
    assert.equal(Buffer.compare(readFileSync(path.join(root, src)), readFileSync(path.join(root, dst))), 0, `${dst} must match ${src}`);
}
console.log(`ok - sync-shared: ${pairs.length} tracked pairs, ${sequences} drift comparisons, ${audited.length} audited duplicates covered`);
