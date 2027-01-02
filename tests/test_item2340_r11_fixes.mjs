// R11 P1/P2 fixes: missing nmcli settles via sh/timeout with exit 127, nmcli fallback does not short-circuit Wi-Fi off,
// and removing a Control Center tile compacts the grid.
import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, symlinkSync, rmSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const barSrc = read("MacShell/MacBar.qml");
const hubSrc = read("MacShell/MacBarHubBackend.qml");
const spot = read("MacShell/SpotlightContent.qml");

function qmlFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} missing`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}
function lift(src, names, scope) {
    for (const n of names) scope[n] = new Function("scope", `with (scope) { return (${qmlFunction(src, n)}); }`)(scope);
    return scope;
}
const listModel = () => ({ rows: [], get count() { return this.rows.length; }, get(i) { return this.rows[i]; }, append(r) { this.rows.push({ ...r }); },
    set(i, r) { Object.assign(this.rows[i], r); }, setProperty(i, k, v) { this.rows[i][k] = v; }, remove(i) { this.rows.splice(i, 1); }, clear() { this.rows = []; } });

// 1) Missing nmcli: toggle uses a runnable sh/timeout wrapper that exits 127, and the timer settles pending callbacks.
{
    const env = {
        wifiOpt: -1, wifiOptSeq: 0, wifiDoneCbs: [], wifiOptTimer: { restart() {}, stop() {} },
        airplaneOptSeq: 0, airplaneOpt: -1, NetworkBackendType: { None: 0 }, Networking: { backend: 0, wifiEnabled: false },
        wifiToggleProc: { seq: 0, command: [], running: false },
        addWifiDone(seq, cb, want, viaNm) { this.wifiDoneCbs = this.wifiDoneCbs.concat([{ seq, cb, want, viaNm }]); },
        runLatest(p, key, start, cancel) { if (p.running) { if (cancel) cancel(); } else start(); },
    };
    env.lazyIds = env; env.barCtx = env;
    lift(barSrc, ["takeWifiDone", "settleWifi", "settleWifiTimeout", "cancelWifi"], env);
    lift(hubSrc, ["toggleWifi"], env);
    const seen = [];
    env.toggleWifi(true, (ok, code) => seen.push([ok, code]));
    assert.deepEqual(env.wifiToggleProc.command.slice(0, 2), ["sh", "-c"]);
    const cmd = env.wifiToggleProc.command[2];
    assert.match(cmd, /^timeout 5 nmcli radio wifi on$/);
    const bin = mkdtempSync(join(tmpdir(), "item2340-"));
    try {
        const timeout = spawnSync("which", ["timeout"], { encoding: "utf8" }).stdout.trim();
        symlinkSync(timeout, join(bin, "timeout"));
        const r = spawnSync("/bin/sh", ["-c", cmd], { env: { PATH: bin }, encoding: "utf8" });
        assert.equal(r.status, 127, "missing nmcli exits 127");
        env.settleWifi(env.wifiToggleProc.seq, r.status === 0, r.status);
        assert.deepEqual(seen, [[false, 127]]);
    } finally { rmSync(bin, { recursive: true, force: true }); }
    // Failed process start (no onExited): timeout fallback still resolves the pending callback.
    env.wifiToggleProc.running = false;
    env.toggleWifi(false, (ok, code) => seen.push([ok, code]));
    env.settleWifiTimeout();
    assert.deepEqual(seen, [[false, 127], [false, -1]]);
    assert.equal(env.wifiDoneCbs.length, 0, "no callback stays pending");
    assert.match(spot, /bar\.wifiBackend !== false && bar\.wifiActual === wifiWant && bar\.wifiOn === wifiWant/);
    assert.match(barSrc, /readonly property bool wifiBackend: Networking\.backend !== NetworkBackendType\.None/);
}

// 2) nmcli fallback: after "on" without a real NetworkManager backend, "off" must run nmcli instead of a false check.
{
    const s = {
        bar: { wifiBackend: false, wifiActual: false, wifiOn: false, toggleWifi: (want, cb) => s.toggles.push(["wifi", want, typeof cb]) },
        chat: listModel(), askQ: "", ran: [], feedback: "", toggles: [],
        I18n: { tr: x => x }, reControlChars: /[\x00-\x1f\x7f]/g,
    };
    s.sc = s;
    lift(spot, ["runAction"], s);
    s.askQ = "wlan aus";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const out = s.runAction({ tool: "set_wifi", args: { on: false } });
    assert.equal(out, "… Turning Wi-Fi Off…");
    assert.deepEqual(s.toggles, [["wifi", false, "function"]]);

    const confirmed = {
        bar: { wifiBackend: true, wifiActual: true, wifiOn: true, toggleWifi: () => { throw new Error("must not toggle"); } },
        chat: listModel(), askQ: "", ran: [], feedback: "", toggles: [], I18n: { tr: x => x }, reControlChars: /[\x00-\x1f\x7f]/g,
    };
    confirmed.sc = confirmed;
    lift(spot, ["runAction"], confirmed);
    assert.equal(confirmed.runAction({ tool: "set_wifi", args: { on: true } }), "✓ Wi-Fi On");
}

// 3) Control Center remove compacts the grid (no 2-column hole left in ccPos).
{
    const catalog = {
        a: { id: "a", w: 2, h: 1 }, b: { id: "b", w: 2, h: 1 }, c: { id: "c", w: 2, h: 1 }, d: { id: "d", w: 1, h: 1 },
    };
    const env = {
        ccPos: [], ccControls: ["a", "b", "c", "d"], ccMaxRows: 8, ccCellH: 66, ccGap: 6, ccSliderGap: 10,
        ccDef: id => catalog[id] || null,
    };
    lift(hubSrc, ["ccLayout", "ccFreeze", "ccRemove"], env);
    env.barCtx = env;
    env.ccRemove("a");
    assert.deepEqual(env.ccControls, ["b", "c", "d"]);
    assert.equal(env.ccPos.length, 3, "positions are persisted");
    const plan = env.ccLayout(env.ccControls, 0);
    const occ = new Set();
    for (const it of plan.items) for (let r = it.row; r < it.row + it.h; r++) for (let c = it.col; c < it.col + it.w; c++) occ.add(`${r}:${c}`);
    for (let r = 0; r < plan.rows - 1; r++) for (let c = 0; c < 4; c++) assert.ok(occ.has(`${r}:${c}`), `gap at ${r}:${c}`);
    assert.deepEqual(env.ccPos, ["b:0:0", "c:2:0", "d:0:1"]);
}
console.log("test_item2340_r11_fixes: ok");
