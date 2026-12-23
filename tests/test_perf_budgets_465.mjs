// Item 465 performance budgets: keeps the measured wins from regressing.
//   node tests/test_perf_budgets_465.mjs
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const shell = read("MacShell/ShellMain.qml");
const bar = read("MacShell/MacBar.qml");
const settings = Object.values(loadSources()).join("\n");

// The monitor/client probe runs in one process. It used to be a shell plus two hyprctl
// spawns (three processes per poll) on the fallback path and on every coverage check.
assert.match(shell, /id: geoProc\s*\n\s*command: \["hyprctl", "--batch", "j\/monitors; j\/clients"\]/,
    "shell.qml geoProc must use one hyprctl --batch process");
assert.match(bar, /id: coverProbe\s*\n\s*command: \["hyprctl", "--batch", "j\/monitors; j\/clients"\]/,
    "MacBar.qml coverProbe must use one hyprctl --batch process");
// A failed batch parse must fall back to the old, always-valid probe instead of dropping the result.
assert.match(shell, /id: geoProcLegacy/, "shell.qml needs a legacy probe fallback");
assert.match(bar, /id: coverProbeLegacy/, "MacBar.qml needs a legacy probe fallback");

// Behavioral test of the real splitter: the separator's whitespace differs between hyprctl
// versions (Hyprland 0.57.0 emits "]\n\n\n["), and window titles may contain "] [" or quotes.
const batchSrc = read("shared/BatchSplit.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const split = new Function(`${batchSrc}\nreturn split;`)();
const eq = (got, want, msg) => assert.deepEqual(got, want, msg);
eq(split("[]\n[]"), [[], []], "empty arrays with one newline");
eq(split("[]\n\n\n[]"), [[], []], "empty arrays with the 0.57.0 three-newline separator");
eq(split('[{"name":"a"}]\n\n\n[{"title":"b"}]'), [[{ name: "a" }], [{ title: "b" }]], "real 0.57.0 shape");
eq(split('[{"title":"x] [y"}]\n\n\n[{"title":"z"}]'), [[{ title: "x] [y" }], [{ title: "z" }]], "brackets inside a title");
eq(split('[{"title":"a\\"] [b"}]\n\n[{"n":1}]'), [[{ title: 'a"] [b' }], [{ n: 1 }]], "escaped quote inside a title");
eq(split('  [1]\n[2]  '), [[1], [2]], "leading/trailing whitespace");
assert.equal(split("[1]"), null, "one array is not a batch");
assert.equal(split("not json"), null, "garbage");
assert.equal(split('[1]\n[oops]'), null, "second half invalid");
for (const [name, src] of [["shell.qml", shell], ["MacBar.qml", bar]]) {
    assert.match(src, /BatchSplit\.split\(text\)/, `${name} must use the shared splitter`);
    assert.doesNotMatch(src, /indexOf\("]\\n\["\)/, `${name} must not look for a literal separator`);
}

// Animated previews decode at their display size (scaled for HiDPI), not at the source video resolution.
const animated = [...settings.matchAll(/AnimatedImage\s*\{/g)];
assert.ok(animated.length > 0, "expected animated previews in SettingsWindow");
for (const m of animated) {
    const open = m.index + m[0].length - 1;
    let depth = 0, end = open;
    for (; end < settings.length; end++) {
        if (settings[end] === "{") depth++;
        else if (settings[end] === "}" && --depth === 0) break;
    }
    const block = settings.slice(open, end + 1);
    assert.match(block, /sourceSize\.width:\s*Math\.ceil\(\d+ \* Math\.max\(1, Screen\.devicePixelRatio\)\)/,
        "every AnimatedImage must cap its decode size with sourceSize, scaled by devicePixelRatio");
}

// Idle wakeup budget: a repeating Timer without a `running:` gate must be slow (>= 1 s)
// or stop itself from inside its handler. Otherwise it ticks forever from component creation.
function qmlFiles(dir, out = []) {
    for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) qmlFiles(p, out);
        else if (p.endsWith(".qml")) out.push(p);
    }
    return out;
}
for (const file of [...qmlFiles(fileURLToPath(new URL("../MacShell", import.meta.url))),
                    ...qmlFiles(fileURLToPath(new URL("../shared", import.meta.url))),
                    ...qmlFiles(fileURLToPath(new URL("../MacLock", import.meta.url)))]) {
    const src = readFileSync(file, "utf8");
    for (const m of src.matchAll(/\bTimer\s*\{/g)) {
        const open = m.index + m[0].length - 1;
        let depth = 0, end = open;
        for (; end < src.length; end++) {
            if (src[end] === "{") depth++;
            else if (src[end] === "}" && --depth === 0) break;
        }
        const block = src.slice(open, end + 1);
        if (!/repeat:\s*true/.test(block) || /running:/.test(block)) continue;
        const iv = block.match(/interval:\s*(\d+)/);
        if (iv && Number(iv[1]) < 1000) assert.match(block, /\bstop\(\)/,
            `${file}: a sub-second repeating Timer without a running gate must stop itself`);
    }
}
