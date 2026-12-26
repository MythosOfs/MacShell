import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const load = (p, names) => new Function(`${read(p).replace(/^\s*\.pragma\s+library\s*/m, "")}
return { ${names.join(", ")} };`)();

const OK = load("MacShell/OsdKinds.js", ["capsFromDevices"]);
assert.equal(OK.capsFromDevices(JSON.stringify({ keyboards: [null, { main: true, capsLock: true }] })), true);
assert.equal(OK.capsFromDevices(JSON.stringify({ keyboards: [null] })), null);

const CG = load("MacShell/CaptureGate.js", ["slotDelay"]);
const realNow = Date.now;
try {
    let now = 100000;
    Date.now = () => now;
    assert.equal(CG.slotDelay(), 0);
    now = 100010;
    assert.equal(CG.slotDelay(), 35);
    now = 90000;
    assert.equal(CG.slotDelay(), 0, "a clock step backwards must not stall captures behind the old slot");
    now = 90001;
    assert.equal(CG.slotDelay(), 44);
} finally {
    Date.now = realNow;
}

console.log("test_wave3_edge_cases.mjs: ok");
