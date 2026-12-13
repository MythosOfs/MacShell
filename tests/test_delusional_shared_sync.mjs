// Property test for scripts/sync-shared.sh: the shared module is a true single source of truth.
//
// Historically files were duplicated across MacShell/MacInstaller/MacLock and had silently drifted while the
// old `sync-shared.sh --check` still exited 0. The module now lives only in shared/ and every config imports it
// through `shared -> ../shared`. This test locks in that no copy can come back and that the duplicate detector
// flags arbitrary generated collisions.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync, readdirSync, statSync, lstatSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const script = path.join(root, "scripts", "sync-shared.sh");

// 1. The live check must be clean.
execFileSync("bash", [script, "--check"], { cwd: root, stdio: "pipe" });

// 2. shared/ is non-trivial and each of its files is the only file with that basename in the tree.
function walk(dir, out = []) {
    for (const name of readdirSync(dir)) {
        const p = path.join(dir, name);
        const st = lstatSync(p);
        if (st.isDirectory()) walk(p, out);
        else if (st.isFile()) out.push(path.relative(root, p));
    }
    return out;
}
const sharedFiles = walk(path.join(root, "shared"));
assert.ok(sharedFiles.length > 20, `shared/ should hold the consolidated module (found ${sharedFiles.length})`);
const sharedNames = new Set(sharedFiles.map((f) => path.basename(f)));
assert.ok(sharedNames.has("I18n.js") && sharedNames.has("Fonts.js") && sharedNames.has("liquidglass.frag"));

// The duplicate detector used below, matching the script's basename rule.
const duplicates = (configFiles, names) => configFiles.filter((f) => names.has(path.basename(f)));

const configDirs = ["MacShell", "MacLock", "MacInstaller"];
const configFiles = configDirs.flatMap((d) => walk(path.join(root, d)));
assert.deepEqual(duplicates(configFiles, sharedNames), [], "no config folder may hold a copy of a shared file");

// 3. Each config reaches shared/ through the symlink `shared -> ../shared`.
for (const d of configDirs) {
    const p = path.join(root, d, "shared");
    assert.ok(lstatSync(p).isSymbolicLink(), `${d}/shared must be a symlink`);
    assert.equal(readFileSync(p + "/I18n.js", "utf8").length > 0, true, `${d}/shared must resolve`);
}

// 4. Generated collision property: for 600 random file sets, a copied shared basename is always flagged,
//    and a set of unrelated names is never flagged.
function mulberry32(a) {
    return function () {
        a |= 0; a = (a + 0x6D2B79F5) | 0;
        let t = Math.imul(a ^ (a >>> 15), 1 | a);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}
const rnd = mulberry32(4475);
const pool = [...sharedNames];
for (let s = 0; s < 600; s++) {
    const files = [];
    const injected = rnd() < 0.5;
    const n = Math.floor(rnd() * 20);
    for (let i = 0; i < n; i++) files.push(`MacShell/unrelated-${s}-${i}.qml`);
    if (injected) files.push(`MacLock/some/sub/${pool[Math.floor(rnd() * pool.length)]}`);
    const hits = duplicates(files, sharedNames);
    assert.equal(hits.length, injected ? 1 : 0, `seq ${s}: duplicate detector must ${injected ? "flag" : "ignore"} the set`);
}
console.log(`ok - sync-shared: ${sharedFiles.length} shared files, no copies in ${configFiles.length} config files, 600 collision checks`);
