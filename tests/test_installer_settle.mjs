// Installer Stop/Restart: `qs kill` waits until the shell's files have settled after an install or update reloaded it
// (a kill right after a reload crashes the packaged Quickshell 0.3.2).   node tests/test_installer_settle.mjs
import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, writeFileSync } from "node:fs";
import { spawn } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";

const qml = readFileSync(new URL("../MacInstaller/shell.qml", import.meta.url), "utf8");

function extract(source, name) { // `function name(args) { ... }` by brace depth
    const at = source.indexOf(`function ${name}(`);
    assert.ok(at >= 0, `${name} not found in MacInstaller/shell.qml`);
    const open = source.indexOf("{", at);
    let end = open + 1;
    for (let depth = 1; depth > 0; end++) depth += source[end] === "{" ? 1 : source[end] === "}" ? -1 : 0;
    return source.slice(at, end);
}
const q = new Function(`return ${extract(qml, "q")}`)();
const settleCmd = new Function("q", `return ${extract(qml, "settleCmd")}`)(q);

// both shell-quitting actions wait first
for (const fn of ["stopShell", "restartShell"]) {
    const body = extract(qml, fn);
    assert.match(body, /shellSettle \+ .*qs kill/, `${fn} must wait for the files to settle before qs kill`);
}

// still running after `ms`? (true = it waits)
function waits(dir, ms) {
    return new Promise(resolve => {
        const p = spawn("sh", ["-c", settleCmd(dir) + "exit 0"], { stdio: "ignore" });
        const t = setTimeout(() => { p.kill("SIGKILL"); resolve(true); }, ms);
        p.on("exit", () => { clearTimeout(t); resolve(false); });
    });
}

const fresh = mkdtempSync(join(tmpdir(), "settle-"));
writeFileSync(join(fresh, "shell.qml"), "x");   // what install.sh's final touch does
assert.equal(await waits(fresh, 2000), true, "a just-changed config must hold the kill back");
assert.equal(await waits(join(fresh, "missing"), 2000), false, "no config folder must not block the kill");
console.log("ok - installer settle");
