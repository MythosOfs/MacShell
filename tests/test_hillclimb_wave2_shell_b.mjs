// Item 546 Hillclimb Wave 2 (shell.qml) — Part B: PERF-005 tlFor index equivalence (N=10/30/60) and N=10/30 speedup.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const STRICT_TIMING = process.env.MACSHELL_STRICT_TIMING === "1";

const shell = readFileSync(new URL("../MacShell/ShellMain.qml", import.meta.url), "utf8");

function block(src, from) {
    const open = src.indexOf("{", from);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open + 1, i);
    }
    throw new Error("unclosed block");
}
function extractFn(name, nth = 0) {
    const marker = `function ${name}(`;
    let at = -1;
    for (let k = 0; k <= nth; k++) { at = shell.indexOf(marker, at + 1); assert.ok(at >= 0, `missing ${marker} #${k}`); }
    const pEnd = shell.indexOf(")", at + marker.length);
    const params = shell.slice(at + marker.length, pEnd).split(",").map((p) => p.trim().split(":")[0].trim()).filter(Boolean);
    return { params, body: block(shell, pEnd) };
}
function bind(s, name, extra = {}, nth = 0) {
    const { params, body } = extractFn(name, nth);
    const names = Object.keys(extra);
    const f = new Function(...params, "s", ...names, `with (s) {${body}}`);
    return (...args) => f(...params.map((_, i) => args[i]), s, ...names.map((n) => extra[n]));
}

let now = 1_000_000;
const clock = { now: () => now };
globalThis.Date = new Proxy(Date, { get: (t, k) => (k === "now" ? clock.now : Reflect.get(t, k)) });

// the pre-Item-546 tlFor body, verbatim; run through the same `with (s)` binding as the new one so the timing compares like with like
const oldBody = `
            var a = String(addr || "").replace(/^0x/i, "").trim().toLowerCase();
            if (!a || closingWins[a] === true) return null;
            var ts = Hyprland.toplevels.values;
            for (var i = 0; i < ts.length; i++) {
                if (String(ts[i].address || "").replace(/^0x/i, "").trim().toLowerCase() !== a) continue;
                var st = tlState, now = Date.now();
                if (st.ready[a] === undefined) {
                    st.ready[a] = Math.max(now + 220, st.last + 90);
                    st.last = st.ready[a];
                }
                if (st.ready[a] > now) {
                    if (st.next === 0 || st.ready[a] < st.next) { st.next = st.ready[a]; Qt.callLater(tlArm); }
                    return null;
                }
                return ts[i].wayland;
            }
            return null;`;
const oldFn = new Function("addr", "s", `with (s) {${oldBody}}`);
const oldCtx = new Map();
function tlForOld(addr, Hyprland, tlState, closingWins, Qt, tlArm) {
    let ctx = oldCtx.get(tlState);
    if (!ctx) oldCtx.set(tlState, ctx = { Hyprland, tlState, closingWins, Qt, tlArm });
    return oldFn(addr, ctx);
}
const mkHypr = (list) => ({ toplevels: { get values() { return list.slice(); } } });
const mkWorld = (n, seed) => {
    let x = seed;
    const rnd = () => (x = (x * 1103515245 + 12345) % 2147483648) / 2147483648;
    const list = [];
    for (let i = 0; i < n; i++) {
        const hex = (0x5000 + i * 7).toString(16);
        const address = rnd() < 0.3 ? "0x" + hex.toUpperCase() : rnd() < 0.5 ? "0x" + hex : " " + hex + " ";
        list.push({ address, wayland: { id: hex } });
    }
    list.push({ address: "", wayland: { id: "blank" } }, { address: list[0].address, wayland: { id: "dup" } });
    const closing = {}; if (n > 2) closing[(0x5000 + 7).toString(16)] = true;
    const probes = list.map((t) => t.address).concat(["", "0x", "constructor", "__proto__", "0xdeadbeef", "toString"]);
    return { list, closing, probes };
};
const mkNew = (H, st, cw, tick) => {
    const s = { Hyprland: H, tlState: st, closingWins: cw, tlTick: tick.v, tlGen: tick.g, Qt: { callLater() {} }, tlArm() {} };
    s.tlIndex = bind(s, "tlIndex");
    const tlFor = bind(s, "tlFor");
    return { tlFor, sync() { s.tlTick = tick.v; s.tlGen = tick.g; } };
};

test("PERF-005: tlFor through the per-tick address index equals the linear scan and invalidates on list change", () => {
    for (const n of [10, 30, 60]) {
        const { list, closing, probes } = mkWorld(n, n);
        const H = mkHypr(list);
        const stOld = { ready: {}, last: 0, next: 0 }, stNew = { ready: {}, last: 0, next: 0 };
        const tick = { v: 0, g: 0 };
        const nw = mkNew(H, stNew, closing, tick);
        for (let round = 0; round < 4; round++) {
            for (const p of probes) {
                const a = tlForOld(p, H, stOld, closing, { callLater() {} }, () => {});
                const b = nw.tlFor(p);
                assert.equal(b, a, `N=${n} round ${round} addr ${JSON.stringify(p)}`);
            }
            assert.deepEqual(stNew.ready, stOld.ready, `N=${n}: same admission bookkeeping`);
            assert.equal(stNew.last, stOld.last);
            now += 150; tick.v++; nw.sync();
        }
        // the list changes (valuesChanged -> tlGen): a removed window disappears at once, a new one appears
        const gone = list.splice(3, 1)[0];
        list.push({ address: "0xFEED", wayland: { id: "feed" } });
        tick.g++; nw.sync();
        now += 400;
        for (const p of probes.concat(["0xfeed", gone.address]))
            assert.equal(nw.tlFor(p), tlForOld(p, H, stOld, closing, { callLater() {} }, () => {}), `N=${n} after list change: ${p}`);
    }
    // the index is invalidated by the toplevel model itself, not just by the tick
    assert.match(shell, /Connections \{ target: Hyprland\.toplevels; function onValuesChanged\(\) \{ sharedHub\.tlGen\+\+; \} \}/);
});

test("PERF-005: tlFor index speedup at N=10 and N=30", () => {
    const median = (a) => a.slice().sort((x, y) => x - y)[a.length >> 1];
    const res = {};
    for (const n of [10, 30]) {
        const { list, closing } = mkWorld(n, 7);
        const H = mkHypr(list), addrs = list.map((t) => t.address);
        const stO = { ready: {}, last: 0, next: 0 }, stN = { ready: {}, last: 0, next: 0 };
        const tick = { v: 0, g: 0 }, nw = mkNew(H, stN, closing, tick);
        now += 10_000;
        const ticks = 60, runs = 5, tOld = [], tNew = [];
        for (let r = 0; r < runs; r++) {
            let t0 = performance.now();
            for (let k = 0; k < ticks; k++) for (let c = 0; c < 3; c++) for (const a of addrs) tlForOld(a, H, stO, closing, { callLater() {} }, () => {});
            tOld.push((performance.now() - t0) / ticks);
            t0 = performance.now();
            for (let k = 0; k < ticks; k++) { tick.v++; nw.sync(); for (let c = 0; c < 3; c++) for (const a of addrs) nw.tlFor(a); }
            tNew.push((performance.now() - t0) / ticks);
        }
        res[n] = { old_us_per_tick: +(median(tOld) * 1000).toFixed(1), new_us_per_tick: +(median(tNew) * 1000).toFixed(1),
            speedup: +(median(tOld) / median(tNew)).toFixed(1) };
    }
    console.log("tlFor per tick (3 consumers x N=10/30 windows):", JSON.stringify(res));
    assert.ok(res[30].new_us_per_tick < 20000, `tlFor index stalled at N=30: ${JSON.stringify(res)}`);
    if (STRICT_TIMING) {
        assert.ok(res[30].speedup > 2, `tlFor index must be clearly faster at N=30: ${JSON.stringify(res)}`);
        assert.ok(res[30].speedup > res[10].speedup, "the gain must grow with N (N=30 > N=10)");
    }
});
