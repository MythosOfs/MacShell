// Installer Stop/Restart: `qs kill` waits until the shell's files have settled after an install or update reloaded it
// (a kill right after a reload crashes the packaged Quickshell 0.3.2).   node tests/test_installer_settle.mjs
import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, writeFileSync } from "node:fs";
import { spawn } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";

const STRICT_TIMING = process.env.MACSHELL_STRICT_TIMING === "1";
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

// Does the command enter its wait loop? (true = it waits instead of exiting right away)
function waits(dir, timeout = STRICT_TIMING ? 1000 : 10000) {
    return new Promise(resolve => {
        let done = false, sawWait = false;
        const p = spawn("sh", ["-c", settleCmd(dir) + "exit 0"], { stdio: "ignore", detached: true });
        const childPids = () => {
            try { return readFileSync(`/proc/${p.pid}/task/${p.pid}/children`, "utf8").trim().split(/\s+/).filter(Boolean); }
            catch { return []; }
        };
        const isSleep = (pid) => {
            try { return readFileSync(`/proc/${pid}/cmdline`, "utf8").split("\0")[0].endsWith("sleep"); }
            catch { return false; }
        };
        const killGroup = () => { try { process.kill(-p.pid, "SIGKILL"); } catch {} };
        const finish = (val) => {
            if (done) return;
            done = true;
            clearTimeout(timer);
            clearInterval(poll);
            resolve(val);
        };
        const poll = setInterval(() => {
            if (done) return;
            if (childPids().some(isSleep)) { sawWait = true; killGroup(); }
        }, 1);
        const timer = setTimeout(() => { killGroup(); finish(false); }, timeout);
        p.on("exit", () => finish(sawWait));
    });
}

const fresh = mkdtempSync(join(tmpdir(), "settle-"));
writeFileSync(join(fresh, "shell.qml"), "x");   // what install.sh's final touch does
assert.equal(await waits(fresh), true, "a just-changed config must hold the kill back");
assert.equal(await waits(join(fresh, "missing")), false, "no config folder must not block the kill");
console.log("ok - installer settle");
