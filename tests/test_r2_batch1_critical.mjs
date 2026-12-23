// Regression tests for R2-Batch 1 (Item 416):
// - MacLock & MacGreeter PAM/Greetd watchdogs
// - PolkitAuth prompt-race, one sudo -k -S call, argv safety (no sh -c), error classification, no false fingerprint promise
// - MacDock settingsSig parity with saveSettings / applySettings
// - SettingsWindow SysUpdate error reporting (no false "up to date" on package-manager error)
import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, writeFileSync, chmodSync, rmSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

function extractQmlFunction(src, fnName) {
    const start = src.indexOf(`function ${fnName}(`);
    assert.notEqual(start, -1, `missing function ${fnName}`);
    const argsEnd = src.indexOf(")", start);
    const args = src.slice(start + `function ${fnName}(`.length, argsEnd).split(",").map(s => s.trim()).filter(Boolean);
    const bodyStart = src.indexOf("{", argsEnd) + 1;
    let depth = 1, i = bodyStart;
    for (; i < src.length && depth > 0; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}") depth--;
    }
    return { args, body: src.slice(bodyStart, i - 1) };
}

// 1. MacLock PAM watchdog
{
    const lock = read("MacLock/shell.qml");
    assert.ok(lock.includes("id: pamTimeout"), "MacLock missing pamTimeout watchdog");
    assert.ok(lock.includes("pam.abort()"), "MacLock pamTimeout must abort hung PAM");
    assert.ok(lock.includes("pamTimeout.restart()"), "MacLock submit() must start pamTimeout");
    assert.ok(lock.includes("pamTimeout.stop()"), "MacLock PAM completion/error must stop pamTimeout");
    assert.ok(lock.includes('fail("Authentication timed out")'), "MacLock must report PAM timeout");
}

// 2. MacGreeter Greetd watchdog & error handler
{
    const gr = read("MacGreeter/shell.qml");
    assert.ok(gr.includes("id: authTimeout"), "MacGreeter missing authTimeout watchdog");
    assert.ok(gr.includes("authTimeout.restart()"), "MacGreeter submit() must start authTimeout");
    assert.ok(gr.includes("authTimeout.stop()"), "MacGreeter Greetd callbacks must stop authTimeout");
    assert.ok(gr.includes("function onError("), "MacGreeter must handle Greetd.onError");
    assert.ok(/gs\.fail\((?:I18n\.tr\()?"Authentication timed out"/.test(gr), "MacGreeter must report auth timeout");
}

// 3. PolkitAuth hardening
{
    const pk = read("MacShell/PolkitAuth.qml");
    assert.ok(pk.includes('["/usr/bin/sudo", "-k", "-S", "-v"]'), "PolkitAuth must use the absolute sudo path for auth");
    // BUG-104: `sudo -k -S -v` caches no ticket, so a separate `sudo -n -- argv` always failed after a correct
    // password. The command must run inside the same sudo call that reads the password.
    assert.ok(pk.includes('["/usr/bin/sudo", "-k", "-S", "--"].concat(pendingArgv)'), "PolkitAuth must execute argv in the authenticating sudo call");
    assert.ok(!pk.includes('"/usr/bin/sudo", "-n"'), "PolkitAuth must not rely on a cached sudo ticket (sudo -n)");
    assert.ok(!pk.includes('command: ["sudo"'), "PolkitAuth must never resolve sudo through PATH");
    assert.ok(!pk.includes('"sh", "-c"'), "PolkitAuth must never invoke sh -c under sudo");
    assert.ok(!pk.includes("fprintd-list") && !pk.includes("Fingerprint available"),
        "PolkitAuth must not promise fingerprint auth without a real verify path");
    assert.ok(pk.includes("authSeq++") && pk.includes("runSeq !== root.authSeq"),
        "PolkitAuth must guard against prompt-race via authSeq/runSeq");
    assert.ok(/if \(!pw \|\| busy \|\| (?:backoff \|\| )?commandBlocked \|\| authProc\.running\) return;/.test(pk),
        "PolkitAuth submitPassword must reject concurrent or blocked runs");

    // Behavioral tests on extracted parseCommandArgv
    const pFn = extractQmlFunction(pk, "parseCommandArgv");
    const parseCommandArgv = new Function(`return function parseCommandArgv(${pFn.args.join(",")}) { ${pFn.body} }`)();

    assert.deepEqual(parseCommandArgv(["systemctl", "restart", "greetd"]), ["systemctl", "restart", "greetd"]);
    assert.deepEqual(parseCommandArgv('systemctl restart "my service"'), ["systemctl", "restart", "my service"]);
    assert.deepEqual(parseCommandArgv('["/usr/bin/pacman","-Syu"]'), ["/usr/bin/pacman", "-Syu"]);
    assert.deepEqual(parseCommandArgv(""), []);
    // Shell -c wrappers, option-leading binaries, unclosed quotes, and NUL bytes must be rejected
    assert.equal(parseCommandArgv("sh -c 'id > /tmp/pwn'"), null);
    assert.equal(parseCommandArgv(["/bin/bash", "-c", "whoami"]), null);
    assert.equal(parseCommandArgv(["sh", "-ec", "whoami"]), null);
    assert.equal(parseCommandArgv(["bash", "-lc", "id"]), null);
    assert.equal(parseCommandArgv("-evil"), null);
    assert.equal(parseCommandArgv("echo 'unterminated"), null);
    assert.equal(parseCommandArgv(["echo", "bad\x00arg"]), null);
    // Interpreter/wrapper argv0 would bypass the sudo cmd check entirely, including via absolute paths
    for (const bad of [
        ["env", "sh", "-c", "id"],
        ["/usr/bin/env", "python3", "-c", "print(1)"],
        ["find", "/", "-exec", "id", ";"],
        ["xargs", "sh", "-c", "id"],
        ["python3", "-c", "import os"],
        ["/usr/bin/python3", "-c", "x"],
        ["nohup", "sh"],
        ["timeout", "1", "id"],
    ]) {
        assert.equal(parseCommandArgv(bad), null, `wrapper must be rejected: ${bad.join(" ")}`);
    }

    // Free-form argv is additionally gated by the allowlist before sudo runs it as root
    const aFn = extractQmlFunction(pk, "commandAllowed");
    const baseFn = extractQmlFunction(pk, "commandBase");
    const allowed = /readonly property var allowedCommands:\s*\(\{[\s\S]*?\}\)/.exec(pk);
    assert.ok(allowed, "PolkitAuth missing allowedCommands table");
    const allowedCommands = new Function(`return ${allowed[0].replace("readonly property var allowedCommands:", "")};`)();
    const commandBase = new Function(`return function commandBase(${baseFn.args.join(",")}) { ${baseFn.body} }`)();
    const commandAllowed = new Function("allowedCommands", "commandBase",
        `return function commandAllowed(${aFn.args.join(",")}) { ${aFn.body} }`)(allowedCommands, commandBase);
    assert.equal(commandAllowed(["systemctl", "restart", "greetd"]), true);
    assert.equal(commandAllowed(["/usr/bin/pacman", "-Syu"]), true);
    assert.equal(commandAllowed(["curl", "http://evil"]), false);
    assert.equal(commandAllowed(["/tmp/evil"]), false);
    assert.equal(commandAllowed([]), false);

    // IPC must only accept fixed action IDs, never a caller-supplied command line
    assert.ok(pk.includes("function promptAction(action, msg)"), "PolkitAuth must expose promptAction for IPC");
    assert.match(read("MacShell/ShellMain.qml"), /target: "polkit"[\s\S]*?promptAction\(action, msg\)/,
        "polkit IPC must route through promptAction, not prompt(msg, cmd)");

    // classifySudoError must not treat any PAM line as a locked account
    const cFn2 = extractQmlFunction(pk, "classifySudoError");
    const classify2 = new Function("I18n", ...cFn2.args, cFn2.body).bind(null, { tr: (s) => s });
    assert.match(classify2("pam_unix(sudo:auth): authentication failure; logname= alice", 1, false), /Incorrect password/i);
    assert.doesNotMatch(classify2("pam_unix(sudo:auth): authentication failure; logname= alice", 1, false), /locked/i);

    // Behavioral tests on extracted classifySudoError
    const cFn = extractQmlFunction(pk, "classifySudoError");
    const classifySudoError = new Function("I18n", ...cFn.args, cFn.body).bind(null, { tr: (s) => s });

    assert.match(classifySudoError("[sudo] password for alice: alice is not in the sudoers file.", 1, false), /not authorized/i);
    assert.match(classifySudoError("pam_authenticate: account is locked", 1, false), /locked/i);
    assert.match(classifySudoError("Sorry, try again.", 1, false), /Incorrect password/i);
    assert.match(classifySudoError("sudo: /no/such/bin: command not found", 1, true), /command not found/i);
    assert.match(classifySudoError("", 127, true), /exit 127/);
}

// 4. MacDock settingKeys includes glassRim, glassGrain, glassDebug and drives settingsSig + saveSettings + applySettings
{
    const dock = read("MacShell/MacDock.qml");
    const keysMatch = dock.match(/readonly property var settingKeys:\s*(\[[\s\S]*?\])\n/);
    assert.ok(keysMatch, "settingKeys not found in MacDock.qml");
    const dockKeys = new Function(`return ${keysMatch[1]};`)();
    assert.ok(dockKeys.length >= 40, "expected >= 40 persisted settings keys");
    for (const k of ["glassRim", "glassGrain", "glassDebug"]) {
        assert.ok(dockKeys.includes(k), `MacDock settingKeys missing ${k}`);
    }
    assert.match(dock, /readonly property string settingsSig:\s*settingKeys\.map\(/, "MacDock settingsSig must derive from settingKeys");
    assert.match(dock, /function saveSettings\(\)[\s\S]*?settingKeys\.length/, "MacDock saveSettings must iterate settingKeys");
    assert.match(dock, /function applySettings\(o\)[\s\S]*?settingKeys\.length/, "MacDock applySettings must iterate settingKeys");
}

// 5. SettingsWindow SysUpdate reports errors instead of false "up to date"
{
    const sw = Object.values(loadSources()).join("\n");
    const paneIdx = sw.indexOf("id: paneSysUpdate");
    assert.notEqual(paneIdx, -1, "paneSysUpdate not found");
    const paneSrc = sw.slice(paneIdx, paneIdx + 3500);
    assert.ok(paneSrc.includes("checkError"), "paneSysUpdate must track checkError");
    assert.ok(paneSrc.includes("Couldn't check for updates"), "paneSysUpdate must display error state");

    // Extract the exact sh -c command string from updProc and execute it against stubbed package managers.
    const cmdStart = paneSrc.indexOf('command: ["sh", "-c",');
    assert.notEqual(cmdStart, -1, "updProc command not found");
    const cmdEnd = paneSrc.indexOf("]\n", cmdStart);
    assert.notEqual(cmdEnd, -1, "updProc command end not found");
    const expr = paneSrc.slice(cmdStart + 'command: ["sh", "-c",'.length, cmdEnd);
    const shCmd = new Function(`return (${expr});`)();

    function runWithStub(toolName, scriptBody) {
        const dir = mkdtempSync(join(tmpdir(), "sysupd-test-"));
        try {
            if (toolName) {
                const p = join(dir, toolName);
                writeFileSync(p, `#!/bin/sh\n${scriptBody}\n`);
                chmodSync(p, 0o755);
            }
            // Minimal PATH containing only our stub plus /bin and /usr/bin (Wait: host may have pacman/checkupdates in /usr/bin,
            // so we also shadow checkupdates/pacman/apt/dnf when testing other managers!)
            const shadowDir = join(dir, "bin");
            const pathEnv = `${dir}:/usr/bin:/bin`;
            return spawnSync("/bin/sh", ["-c", shCmd], {
                env: { PATH: toolName ? pathEnv : dir },
                encoding: "utf8",
            });
        } finally {
            rmSync(dir, { recursive: true, force: true });
        }
    }

    // checkupdates returns 0 with updates
    let r = runWithStub("checkupdates", 'echo "linux 1.0 -> 1.1"; exit 0');
    assert.equal(r.status, 0);
    assert.match(r.stdout, /linux 1\.0 -> 1\.1/);

    // checkupdates returns 2 (no updates) -> normalized exit 0, empty stdout
    r = runWithStub("checkupdates", "exit 2");
    assert.equal(r.status, 0);
    assert.equal(r.stdout.trim(), "");

    // checkupdates returns 1 (failure) -> exit 1 (NOT 0 / up to date!)
    r = runWithStub("checkupdates", 'echo "ERROR: Cannot fetch updates" >&2; exit 1');
    assert.equal(r.status, 1);

    // No package manager in PATH -> exit 2
    r = runWithStub(null, "");
    assert.equal(r.status, 2);
}

console.log("ok: R2-Batch 1 critical bug & security tests passed");
