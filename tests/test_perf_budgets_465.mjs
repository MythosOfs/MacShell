// Item 465 performance budgets: keeps the measured wins from regressing.
//   node tests/test_perf_budgets_465.mjs
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const shell = read("MacShell/shell.qml");
const bar = read("MacShell/MacBar.qml");
const settings = read("MacShell/SettingsWindow.qml");

// The monitor/client probe runs in one process. It used to be a shell plus two hyprctl
// spawns (three processes per poll) on the fallback path and on every coverage check.
assert.match(shell, /id: geoProc\s*\n\s*command: \["hyprctl", "--batch", "j\/monitors; j\/clients"\]/,
    "shell.qml geoProc must use one hyprctl --batch process");
assert.match(bar, /id: coverProbe\s*\n\s*command: \["hyprctl", "--batch", "j\/monitors; j\/clients"\]/,
    "MacBar.qml coverProbe must use one hyprctl --batch process");
assert.doesNotMatch(shell, /printf '\{"m":'/, "shell.qml must not spawn a shell plus two hyprctl for monitor/client data");
assert.doesNotMatch(bar, /printf '\{"m":'/, "MacBar.qml must not spawn a shell plus two hyprctl for monitor/client data");
// The batch output is two JSON arrays separated by a newline; both parsers must split there.
for (const [name, src] of [["shell.qml", shell], ["MacBar.qml", bar]]) {
    assert.match(src, /text\.indexOf\("]\\n\["\)/, `${name} must split the batch output at "]\\n["`);
}

// Animated previews decode at their display size, not at the source video resolution.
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
    assert.match(block, /sourceSize\.width:\s*\d+/, "every AnimatedImage must cap its decode size with sourceSize");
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
for (const file of [...qmlFiles(new URL("../MacShell", import.meta.url).pathname),
                    ...qmlFiles(new URL("../shared", import.meta.url).pathname),
                    ...qmlFiles(new URL("../MacLock", import.meta.url).pathname)]) {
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
