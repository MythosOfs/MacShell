// MAC-019: Screen Sharing must never start wayvnc on 0.0.0.0 without authentication.   node tests/test_wayvnc_auth_guard.mjs
import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, mkdirSync, writeFileSync, chmodSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const qml = Object.values(loadSources()).join("\n");

// Pulls `function name(args) { ... }` out of QML by brace depth (same approach as test_input_safety.mjs).
function extract(source, name) {
    const at = source.indexOf(`function ${name}(`);
    assert.ok(at >= 0, `${name} not found in SettingsWindow.qml`);
    const open = source.indexOf("{", at);
    let end = open + 1;
    for (let depth = 1; depth > 0; end++) depth += source[end] === "{" ? 1 : source[end] === "}" ? -1 : 0;
    return new Function(`return ${source.slice(at, end)}`)();
}

const wayvncStartCmd = extract(qml, "wayvncStartCmd");
assert.equal(typeof wayvncStartCmd, "function", "wayvncStartCmd must be a function");

// Invariant: the only place that launches `wayvnc 0.0.0.0` is the guarded helper.
const launches = qml.match(/wayvnc 0\.0\.0\.0/g) || [];
assert.equal(launches.length, 1, "SettingsWindow.qml must start `wayvnc 0.0.0.0` from exactly one guarded site");
const helper = qml.slice(qml.indexOf("function wayvncStartCmd("), qml.indexOf("function wayvncStartCmd(") + 1200);
assert.match(helper, /enable_auth/, "the wayvnc launch must be gated on enable_auth");
assert.match(helper, /XDG_CONFIG_HOME/, "the guard must read the wayvnc config location");
assert.match(helper, /notify-send/, "blocked starts must notify the user");

// Behaviour: run the generated shell command against stub binaries and a throwaway config.
function run(command) {
    const dir = mkdtempSync(join(tmpdir(), "wayvnc-guard-"));
    const bins = join(dir, "bin");
    const cfgDir = join(dir, "config", "wayvnc");
    mkdirSync(bins);
    mkdirSync(cfgDir, { recursive: true });
    const calls = join(dir, "calls");
    writeFileSync(calls, "");
    const stub = (name, body) => {
        const p = join(bins, name);
        writeFileSync(p, `#!/bin/sh\n${body}\n`);
        chmodSync(p, 0o755);
    };
    stub("wayvnc", `echo "wayvnc $*" >> "${calls}"`);
    stub("notify-send", `echo "notify $*" >> "${calls}"`);
    return { dir, bins, cfgDir, calls, stub };
}

function executeWith(config) {
    const env = run();
    if (config !== null) writeFileSync(join(env.cfgDir, "config"), config);
    const r = spawnSync("sh", ["-c", wayvncStartCmd()], {
        env: { PATH: `${env.bins}:/usr/bin:/bin`, HOME: join(env.dir, "home"), XDG_CONFIG_HOME: join(env.dir, "config") },
        encoding: "utf8",
        timeout: 10000,
    });
    assert.equal(r.status, 0, `guard exited non-zero: ${r.stderr}`);
    return { calls: readFileSync(env.calls, "utf8"), out: r.stdout, err: r.stderr };
}

// Missing config: must block and explain the required auth setup.
let res = executeWith(null);
assert.ok(!res.calls.includes("wayvnc 0.0.0.0"), "started wayvnc without any config");
assert.match(res.calls, /notify .*enable_auth=true/, "missing config must notify about enable_auth=true");
assert.match(res.calls, /username/, "missing config notice must mention username");
assert.match(res.calls, /password/, "missing config notice must mention password");

// Auth explicitly disabled: must block.
res = executeWith("enable_auth=false\n");
assert.ok(!res.calls.includes("wayvnc 0.0.0.0"), "started wayvnc with enable_auth=false");

// Commented-out enable_auth must not count.
res = executeWith("# enable_auth=true\n");
assert.ok(!res.calls.includes("wayvnc 0.0.0.0"), "a commented enable_auth must not enable the server");

// Auth enabled (tolerating surrounding whitespace): must allow the authenticated server.
res = executeWith("[base]\nenable_auth = true\nusername=user\npassword=secret\n");
assert.ok(res.calls.includes("wayvnc 0.0.0.0"), "enable_auth=true must allow wayvnc to start");
assert.ok(!res.calls.includes("notify"), "no auth notice expected when auth is configured");

console.log("test_wayvnc_auth_guard: OK");
