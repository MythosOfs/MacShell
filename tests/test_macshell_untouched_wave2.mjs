// Wave 2 edge-case hardening for untouched MacShell modules: BluetoothModel, Ecosystem,
// SystemSettingsPanes, ShellAiModels, GlassShape.
import assert from "node:assert/strict";
import { loadPragmaLib } from "./qml_pragma_lib.mjs";

const lib = (rel, names) => loadPragmaLib(rel, names);

let failed = 0;
function test(name, fn) {
    try { fn(); console.log(`ok - ${name}`); }
    catch (e) { failed++; console.log(`FAIL - ${name}: ${e.message}`); }
}

test("H1 BluetoothModel: finite/clamped battery and null-safe device lists", () => {
    const BM = lib("MacShell/BluetoothModel.js", ["entries", "connectedCount", "connectedName", "connectedAudioCount"]);
    const iconFor = () => "bluetooth";
    for (const [battery, bat] of [[NaN, ""], [Infinity, ""], [-Infinity, ""], [1.5, "100"], [-0.2, "0"]]) {
        const d = BM.entries([{ address: "AA", name: "Buds", connected: true, batteryAvailable: true, battery }], iconFor)[0];
        assert.equal(d.bat, bat, `battery ${String(battery)}`);
    }
    const withNull = [null, { address: "AA", name: "Buds", connected: true }, undefined];
    assert.equal(BM.entries(withNull, iconFor).length, 1);
    assert.equal(BM.connectedCount(withNull), 1);
    assert.equal(BM.connectedName(withNull), "Buds");
    assert.equal(BM.connectedAudioCount(withNull), 1);
});

test("H2 Ecosystem: tag map ignores inherited keys and handles constructor/__proto__ paths", () => {
    const ECO = lib("MacShell/Ecosystem.js", ["toggleFileTag", "taggedPaths"]);
    const inherited = Object.create({ "/inherited.pdf": ["red"] });
    assert.deepEqual(ECO.taggedPaths(inherited, "red"), []);
    const copied = ECO.toggleFileTag(inherited, "/real.pdf", "blue");
    assert.equal(Object.prototype.hasOwnProperty.call(copied, "/inherited.pdf"), false);
    assert.deepEqual(ECO.taggedPaths(copied, "blue"), ["/real.pdf"]);

    const ctor = ECO.toggleFileTag({}, "constructor", "red");
    assert.deepEqual(ECO.taggedPaths(ctor, "red"), ["constructor"]);

    const proto = JSON.parse('{"__proto__":["red"],"/a.pdf":["red"]}');
    assert.deepEqual(ECO.taggedPaths(proto, "red"), ["/a.pdf", "__proto__"]);
    const added = ECO.toggleFileTag({}, "__proto__", "red");
    assert.deepEqual(ECO.taggedPaths(added, "red"), ["__proto__"]);
    assert.ok(!Array.isArray(Object.getPrototypeOf(added)), "prototype must not be replaced by the path");
    const removed = ECO.toggleFileTag(proto, "__proto__", "red");
    assert.deepEqual(ECO.taggedPaths(removed, "red"), ["/a.pdf"]);
});

test("H3 SystemSettingsPanes: prototype-safe monitor dedupe and desktop entry updates", () => {
    const SP = lib("MacShell/SystemSettingsPanes.js", ["autostartMonitorOptions", "updateDesktopEntry"]);
    const opts = SP.autostartMonitorOptions([
        { name: "constructor", description: "Ctor" },
        { name: "__proto__", description: "Proto" },
        { name: "DP-1", description: "" }
    ], "", "Default", "(disconnected)");
    assert.deepEqual(opts.map((o) => o.name), ["", "constructor", "__proto__", "DP-1"]);

    const ctorKey = SP.updateDesktopEntry("[Desktop Entry]\nName=X\n", { constructor: "value" });
    assert.match(ctorKey, /\nconstructor=value\n/);
    const inheritedUpdates = Object.create({ Exec: "evil" });
    inheritedUpdates.Comment = "ok";
    const out = SP.updateDesktopEntry("[Desktop Entry]\nName=X\n", inheritedUpdates);
    assert.doesNotMatch(out, /\nExec=/);
    assert.match(out, /\nComment=ok\n/);
});

test("H4 ShellAiModels: root and directory-less duplicate model names get a real tag", () => {
    const AM = lib("MacShell/ShellAiModels.js", ["labels"]);
    const m = (path) => ({ path, name: path.split("/").pop().replace(/\.gguf$/, "") });
    assert.deepEqual(AM.labels([m("/M.gguf"), m("/home/a/M.gguf")]), ["M (/)", "M (home)"]);
    assert.deepEqual(AM.labels([m("/M.gguf"), m("/M.gguf")]), ["M (/)", "M (/)"]);
    assert.deepEqual(AM.labels([m("M.gguf"), m("dir/M.gguf")]), ["M (/)", "M (dir)"]);
});

test("H5 GlassShape: tail stays inside a narrow body", () => {
    const GS = lib("MacShell/GlassShape.js", ["outline", "svg"]);
    const cmdsOf = (...a) => {
        const out = [], rec = (k) => (...v) => out.push([k, ...v]);
        GS.outline({ moveTo: rec("M"), lineTo: rec("L"), bezierCurveTo: rec("C"), quadraticCurveTo: rec("Q"), closePath: rec("Z") }, ...a);
        return out;
    };
    const xs = (ox) => {
        const out = [];
        for (const c of cmdsOf(ox, 0, 100, 40, 12, 50, 90, 10, 5)) {
            if (c[0] === "M" || c[0] === "L") out.push(c[1]);
            else if (c[0] === "C") out.push(c[1], c[3], c[5]);
            else if (c[0] === "Q") out.push(c[1], c[3]);
        }
        return out;
    };
    const coords = xs(10);
    assert.ok(coords.every((x) => x >= 10 - 1e-9 && x <= 110 + 1e-9), `x outside body: ${coords.join(", ")}`);
    const cmds = cmdsOf(10, 0, 100, 40, 12, 50, 90, 10, 5);
    const ys = [];
    for (const c of cmds) {
        if (c[0] === "M" || c[0] === "L") ys.push(c[2]);
        else if (c[0] === "C") ys.push(c[2], c[4], c[6]);
        else if (c[0] === "Q") ys.push(c[2], c[4]);
    }
    assert.ok(ys.some((y) => y > 40), "tail still drawn below the body");
    const narrow = GS.svg(0, 0, 100, 40, 12, 50, 90, 10, 5);
    assert.doesNotMatch(narrow, /NaN/);
    // the SVG text carries the same commands and numbers as the outline a Canvas gets, on every call anew
    for (const a of [[0, 0, 100, 40, 12, 50, 90, 10, 5], [1.5, 2, 80, 30, 9, 20, 24, 0, 3]])
        assert.equal(GS.svg(...a), cmdsOf(...a).map(([k, ...v]) => k + v.map((n) => n.toFixed(2)).join(" ") + " ").join(""));
});

if (failed) {
    console.error(`${failed} test(s) failed`);
    process.exit(1);
}
console.log("macshell untouched wave2 ok");
