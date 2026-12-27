import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdtempSync, copyFileSync, rmSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

function block(src, needle) {
    const at = src.indexOf(needle);
    assert.notEqual(at, -1, `missing: ${needle}`);
    const open = src.indexOf("{", at + needle.length - 1);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    throw new Error(`unbalanced block: ${needle}`);
}

function fnArgs(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing function ${name}`);
    return src.slice(at + `function ${name}(`.length, src.indexOf(")", at))
        .split(",").map((s) => s.trim()).filter(Boolean);
}

function bindFn(ctx, src, name) {
    const args = fnArgs(src, name).join(",");
    const body = block(src, `function ${name}(`);
    ctx[name] = new Function("ctx", `return function (${args}) { with (ctx) ${body} };`)(ctx);
}

function bindingExpr(src, needle) {
    const at = src.indexOf(needle);
    assert.notEqual(at, -1, `missing binding: ${needle}`);
    const colon = needle.endsWith(":") ? at + needle.length - 1 : src.indexOf(":", at + needle.length);
    let i = colon + 1;
    while (/\s/.test(src[i])) i++;
    if (src[i] === "{" || src[i] === "(") {
        const open = src[i], close = open === "{" ? "}" : ")";
        let depth = 0;
        for (let j = i; j < src.length; j++) {
            if (src[j] === open) depth++;
            else if (src[j] === close && --depth === 0) return src.slice(i, j + 1);
        }
        throw new Error(`unbalanced expression: ${needle}`);
    }
    const end = src.indexOf("\n", i);
    return src.slice(i, end < 0 ? src.length : end).trim();
}

function evalBinding(expr, ctx) {
    const body = expr.startsWith("{") ? expr : `return (${expr});`;
    return new Function("ctx", `with (ctx) ${body}`)(ctx);
}

// 1. BackdropPool.sync: a glass client without at/size or focusHistoryID must not crash or produce NaN.
{
    const src = read("MacShell/BackdropPool.qml");
    const items = [];
    const wm = {
        get count() { return items.length; },
        get(i) { return items[i]; },
        append(o) { items.push({ ...o, gone: false }); },
        setProperty(i, k, v) { items[i][k] = v; },
        set(i, o) { items[i] = { ...o }; },
        remove(i) { items.splice(i, 1); },
    };
    const ctx = {
        name: "DP-1",
        screenW: 1920,
        screenH: 1080,
        syncCount: 0,
        stale: false,
        wm,
        sweep: { restart() {} },
        readDepth: () => 0,
        glassClients: [
            { mapped: true, hidden: false, monitor: 1, workspace: { id: 1 }, address: "0x1", size: [100, 100], focusHistoryID: 0 },
            { mapped: true, hidden: false, monitor: 1, workspace: { id: 1 }, address: "0x2", at: [20, 20], focusHistoryID: 1 },
            { mapped: true, hidden: false, monitor: 1, workspace: { id: 1 }, address: "0x3", at: [30, 30], size: [120, 100], floating: true },
            { mapped: true, hidden: false, monitor: 1, workspace: { id: 1 }, address: "0x4", at: [40, 40], size: [120, 100], focusHistoryID: 2 },
        ],
        monData: [{ id: 1, name: "DP-1", x: 0, y: 0, activeWorkspace: { id: 1 } }],
    };
    ctx.barRef = ctx;
    bindFn(ctx, src, "sync");
    assert.doesNotThrow(() => ctx.sync(), "BackdropPool.sync must tolerate clients without at/size");
    assert.equal(ctx.wm.count, 2, "only fully valid clients are listed");
    const floating = [...items].find((x) => x.addr === "0x3");
    assert.ok(floating, "valid floating client listed");
    assert.ok(Number.isFinite(floating.wz), `floating client without focusHistoryID has finite z, got ${floating.wz}`);
}

// 2. MacHub equalizer profile: prototype-key preset names must fall back to Dynamic, not Object.prototype members.
{
    const src = read("MacShell/MacHub.qml");
    const profilesSrc = bindingExpr(src, "readonly property var eqProfiles:");
    const eqProfiles = new Function(`return (${profilesSrc});`)();
    const curProfExpr = bindingExpr(src, "readonly property var curProf:");
    const resolve = (presetName) => new Function("eqProfiles", "presetName", `return (${curProfExpr});`)(eqProfiles, presetName);
    for (const bad of ["constructor", "toString", "__proto__", "hasOwnProperty", "valueOf"]) {
        const prof = resolve(bad);
        assert.deepEqual(prof, eqProfiles["Dynamic"], `preset ${bad} must fall back to Dynamic`);
    }
    assert.equal(resolve("Unknown").c1, eqProfiles["Dynamic"].c1);
    assert.deepEqual(resolve("Clear"), eqProfiles["Clear"]);
}

// 3. ExtraWidgets alarms: invalid entries preserved by ClockApp storage must be filtered, missing days defaulted.
{
    const src = read("MacShell/ExtraWidgets.qml");
    const expr = bindingExpr(src, "readonly property var alarmList:");
    const list = evalBinding(expr, {
        ck: {
            alarms: [
                null,
                { id: 1, h: 7, m: 30, label: "Wake", on: true, days: [1, 2] },
                "bad",
                { id: 2, h: 8, m: 0, label: "Later", on: false },
            ],
        },
    });
    assert.ok(Array.isArray(list), "alarmList is an array");
    assert.equal(list.length, 2, "null and non-object alarms are dropped");
    assert.deepEqual(list.map((a) => a.label), ["Wake", "Later"]);
    assert.equal(list[0].days.length, 2);
    assert.ok(Array.isArray(list[1].days), "missing days is normalised to an array");
}

// 4. Wheel: changing start or labels must move/clamp the selected row.
{
    const qmltest = [
        "/usr/lib/qt6/bin/qmltestrunner",
        "/usr/bin/qmltestrunner",
    ].find((p) => existsSync(p));
    assert.ok(qmltest, "qmltestrunner is required for the Wheel runtime check");
    const dir = mkdtempSync(join(tmpdir(), "wave13-wheel-"));
    try {
        copyFileSync(new URL("../MacShell/Wheel.qml", import.meta.url), join(dir, "Wheel.qml"));
        writeFileSync(join(dir, "tst_wheel.qml"), `import QtQuick
import QtTest
Item {
    width: 300; height: 300
    Wheel {
        id: w
        labels: ["0","1","2","3","4","5","6","7","8","9","10","11"]
        start: 5
    }
    TestCase {
        name: "WheelStart"
        when: windowShown
        function test_start_and_labels_changes() {
            compare(w.currentIndex, 5)
            w.start = 10
            compare(w.currentIndex, 10)
            w.start = 1
            compare(w.currentIndex, 1)
            w.start = 10
            w.labels = ["a", "b", "c"]
            compare(w.currentIndex, 2)
        }
    }
}
`);
        const res = spawnSync(qmltest, ["-input", join(dir, "tst_wheel.qml")], {
            env: { ...process.env, QT_QPA_PLATFORM: "offscreen", QT_FORCE_STDERR_LOGGING: "1" },
            encoding: "utf8",
            timeout: 30000,
        });
        assert.equal(res.status, 0, `Wheel runtime test failed:\n${res.stdout || ""}\n${res.stderr || ""}`);
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
}

console.log("test_wave13_qml_hardening: ok");
