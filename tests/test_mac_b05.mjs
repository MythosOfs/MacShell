// MAC-B05 (MAC-021..024): widget settings survive a broken settings.json, widget slots and click regions are per
// monitor and not capped at 8, markup Save & Copy keeps the original screenshot. Runs the real QML function bodies
// against a fake two-monitor setup.
//   node tests/test_mac_b05.mjs
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
const widgetsQml = read("MacWidgets.qml");
const desktopQml = read("Desktop.qml");
const captureQml = read("CaptureSuite.qml");

// first balanced { ... } block after `needle` (braces included)
function block(src, needle, from = 0) {
    const at = src.indexOf(needle, from);
    assert.notEqual(at, -1, `missing: ${needle}`);
    const open = src.indexOf("{", at + needle.length);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    assert.fail(`unbalanced block after: ${needle}`);
}
function qmlFunction(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing function ${name}`);
    const params = src.slice(at + `function ${name}(`.length, src.indexOf(")", at));
    return { params, body: block(src, ")", at) };
}
// binds a QML function body to a scope object, the way QML resolves unqualified names against the component
function bind(ctx, src, name) {
    const { params, body } = qmlFunction(src, name);
    ctx[name] = new Function("ctx", `return function (${params}) { with (ctx) ${body} };`)(ctx);
}
function loadPragmaLib(rel, names) {
    const src = read(rel).replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${names.join(", ")} };`)();
}
const DesktopWidgets = loadPragmaLib("DesktopWidgets.js", ["widgetMatchesScreen"]);

function listModel() {
    const rows = [];
    return {
        rows,
        get count() { return rows.length; },
        get: (i) => rows[i],
        append: (o) => rows.push({ ...o }),
        remove: (i) => rows.splice(i, 1),
        clear: () => rows.splice(0),
        setProperty: (i, k, v) => { rows[i][k] = v; },
    };
}

// a MacWidgets scope with the real grid / slot / rect functions
function widgets(screens) {
    const ctx = {
        Quickshell: { screens },
        DesktopWidgets,
        wmodel: listModel(),
        widgetScale: 1,
        parkedPos: -100000,
        rev: 0,
        saves: 0,
        typeNames: {},
        scheduleSave() { this.saves++; },
        refreshSoon() {},
    };
    ctx.root = ctx;
    // the grid's readonly properties, evaluated live like QML bindings
    for (const m of widgetsQml.matchAll(/readonly property (?:int|string) (grid\w+|primaryScreenName):\s*(.+)$/gm)) {
        const getter = new Function("ctx", `with (ctx) return (${m[2]});`);
        Object.defineProperty(ctx, m[1], { get: () => getter(ctx) });
    }
    for (const fn of ["dims", "spans", "screenSize", "gridInfo", "recount", "overlaps", "validSlot", "firstFreeSlot",
                      "nearestFreeSlot", "gridSlots", "normalizePositions", "addWidget", "setScreen", "moveWidget",
                      "fitsAt", "sizeForDrag", "setSizeInPlace", "isInteractive", "interactiveRects", "isGlassStyle"])
        bind(ctx, widgetsQml, fn);
    return ctx;
}
const BIG = { name: "DP-1", width: 2560, height: 1440 };
const SMALL = { name: "HDMI-1", width: 1280, height: 720 };
const inside = (ctx, w, scr) => {
    const d = ctx.dims(w.wsize);
    return w.wx >= 0 && w.wy >= 0 && w.wx + d[0] <= scr.width && w.wy + d[1] <= scr.height;
};
const byId = (ctx, id) => ctx.wmodel.rows.find((r) => r.wid === id);

// ── MAC-023: grid, free-slot search and collisions use the widget's own monitor ──
{
    const ctx = widgets([BIG, SMALL]);
    assert.deepEqual(ctx.screenSize("HDMI-1"), [1280, 720]);
    assert.deepEqual(ctx.screenSize(""), [2560, 1440], "empty screen name is the primary screen");
    assert.deepEqual(ctx.screenSize("gone"), [2560, 1440], "unknown screen falls back to the primary screen");

    // a Large widget on the small monitor, then dragged far to the right (a position only the big monitor has)
    assert.ok(ctx.addWidget("weather", "liquid", "large", "", "HDMI-1"));
    const w = ctx.wmodel.rows[0];
    assert.ok(inside(ctx, w, SMALL), `added widget lies outside HDMI-1: ${w.wx},${w.wy}`);
    ctx.moveWidget(w.wid, 2200, 1000);
    assert.ok(inside(ctx, w, SMALL), `dragged widget snapped outside HDMI-1: ${w.wx},${w.wy}`);

    // a widget on HDMI-1 does not block the same slot on DP-1
    const p = ctx.firstFreeSlot("small", "", "DP-1");
    ctx.wmodel.append({ wid: "b", wtype: "clock", wstyle: "liquid", wsize: "small", wmode: "auto", wsrc: "", wscreen: "HDMI-1", wx: p[0], wy: p[1] });
    assert.deepEqual(ctx.firstFreeSlot("small", "", "DP-1"), p, "a widget on another monitor blocked a free slot");
    assert.equal(ctx.overlaps(p[0], p[1], ctx.dims("small"), "", "DP-1"), false);
    assert.equal(ctx.overlaps(p[0], p[1], ctx.dims("small"), "", "HDMI-1"), true);
    assert.ok(ctx.fitsAt(p[0], p[1], "small", "", "DP-1"));
    // the edit-mode grid of DP-1 still shows that slot as free
    assert.ok(ctx.gridSlots(BIG.width, BIG.height, "DP-1").some((s) => s.x === p[0] && s.y === p[1]));

    // ⇄ to the small monitor re-snaps onto its grid
    ctx.wmodel.append({ wid: "c", wtype: "clock", wstyle: "liquid", wsize: "small", wmode: "auto", wsrc: "", wscreen: "", wx: 2300, wy: 1200 });
    ctx.setScreen("c", "HDMI-1");
    assert.equal(byId(ctx, "c").wscreen, "HDMI-1");
    assert.ok(inside(ctx, byId(ctx, "c"), SMALL), "⇄ left the widget outside the smaller monitor");

    // the corner-knob resize checks the widget's own monitor: Large does not fit at the small monitor's bottom-right
    const s = ctx.firstFreeSlot("small", "", "HDMI-1");
    ctx.wmodel.append({ wid: "d", wtype: "clock", wstyle: "liquid", wsize: "small", wmode: "auto", wsrc: "", wscreen: "HDMI-1", wx: 1280 - 21 - 185, wy: s[1] });
    assert.equal(ctx.sizeForDrag("d", 1280 - 21 - 185, s[1], 2, 2, "small"), "small");

    // normalizePositions keeps every widget on its monitor
    ctx.normalizePositions();
    for (const r of ctx.wmodel.rows)
        assert.ok(inside(ctx, r, r.wscreen === "HDMI-1" ? SMALL : BIG), `normalize moved ${r.wid} off its monitor`);
}

// ── MAC-024: click regions for every interactive widget, only on its own monitor ──
{
    const ctx = widgets([BIG, SMALL]);
    for (let i = 0; i < 9; i++)
        ctx.wmodel.append({ wid: "n" + i, wtype: "notes", wstyle: "liquid", wsize: "small", wmode: "auto", wsrc: "", wscreen: "", wx: 21 + i * 207, wy: 56 });
    ctx.wmodel.append({ wid: "far", wtype: "player", wstyle: "liquid", wsize: "small", wmode: "auto", wsrc: "", wscreen: "HDMI-1", wx: 100, wy: 300 });
    ctx.wmodel.append({ wid: "clk", wtype: "clock", wstyle: "liquid", wsize: "small", wmode: "auto", wsrc: "", wscreen: "", wx: 100, wy: 500 });
    const onBig = ctx.interactiveRects("DP-1");
    assert.equal(onBig.length, 9, "the ninth interactive widget has no click region");
    assert.deepEqual(onBig[8], { x: 21 + 8 * 207, y: 56, width: 185, height: 185 });
    assert.ok(!onBig.some((r) => r.x === 100 && r.y === 300), "a widget on HDMI-1 made a click region on DP-1");
    assert.deepEqual(ctx.interactiveRects("HDMI-1"), [{ x: 100, y: 300, width: 185, height: 185 }]);

    // both layer masks are built from that list, not from a fixed set of 8 items
    assert.doesNotMatch(widgetsQml, /\bhit[0-9]\b|function pr\(|playerRects/);
    assert.doesNotMatch(desktopQml, /\bpr[0-9]\b|playerRect|\.pr\(/);
    assert.match(widgetsQml, /regions: hitRegions\.instances/);
    assert.match(widgetsQml, /id: hitRegions[\s\S]{0,200}root\.interactiveRects\(win\.scrName\)/);
    assert.match(desktopQml, /regions: widgetHoles\.instances/);
    assert.match(desktopQml, /id: widgetHoles[\s\S]{0,300}interactiveRects\(w\.scrName\)[\s\S]{0,300}intersection: Intersection\.Subtract/);
}

// ── MAC-021: a settings.json that does not parse is kept (plus a .bak), never overwritten by the defaults ──
{
    const onLoaded = block(widgetsQml, "onLoaded:", widgetsQml.indexOf("id: store"));
    function load(content) {
        const dir = mkdtempSync(join(tmpdir(), "mac-b05-"));
        const file = join(dir, "settings.json");
        writeFileSync(file, content);
        const calls = { applied: 0, saves: 0, warned: 0, refreshed: 0 };
        const root = {
            ready: false,
            applySettings: () => { calls.applied++; },
            scheduleSave: () => { calls.saves++; },
            refresh: () => { calls.refreshed++; },
        };
        const Quickshell = { execDetached: (argv) => { calls.exec = argv; spawnSync(argv[0], argv.slice(1)); } };
        const scope = { root, Quickshell, store: { path: file }, path: file, text: () => content, JSON,
                        console: { warn: () => { calls.warned++; }, log() {} } };
        new Function("scope", `with (scope) ${onLoaded}`)(scope);
        const after = readFileSync(file, "utf8");
        let bak = null;
        try { bak = readFileSync(file + ".bak", "utf8"); } catch (e) { }
        rmSync(dir, { recursive: true });
        return { calls, root, after, bak };
    }
    const broken = '{ "widgets": [ { "type": "clock", ';
    const b = load(broken);
    assert.equal(b.calls.saves, 0, "a broken settings.json schedules a save of the defaults");
    assert.equal(b.after, broken, "settings.json changed");
    assert.equal(b.bak, broken, "no byte-identical settings.json.bak");
    assert.equal(b.calls.warned, 1);
    assert.equal(b.root.ready, true, "user changes must still be saved afterwards");

    const valid = JSON.stringify({ tempUnit: "C", widgets: [] });
    const v = load(valid);
    assert.equal(v.calls.applied, 1);
    assert.equal(v.calls.saves, 0, "loading a valid file rewrites it");
    assert.equal(v.bak, null, "a valid file gets a .bak");
    assert.equal(v.root.ready, true);
    // after loading, real changes save through scheduleSave (gated on ready only)
    assert.match(widgetsQml, /function scheduleSave\(\) \{ if \(ready\) saveTimer\.restart\(\); \}/);
}

// ── MAC-022: markup Save & Copy writes <name>-markup.png from the picture's rectangle and checks the write ──
{
    const ctx = {};
    bind(ctx, captureQml, "markupOutPath");
    assert.equal(ctx.markupOutPath("/home/u/Pictures/Screenshot 1.png"), "/home/u/Pictures/Screenshot 1-markup.png");
    assert.equal(ctx.markupOutPath("/home/u/shots.d/capture"), "/home/u/shots.d/capture-markup.png");
    assert.equal(ctx.markupOutPath("/tmp/a.jpg"), "/tmp/a-markup.png");

    const save = block(captureQml, "onClicked:", captureQml.indexOf('I18n.tr("Save & Copy")'));
    function click(saveOk) {
        const calls = { exec: [], closed: 0, grabbed: null, saved: null };
        const scope = {
            root: { markupPath: "/shots/s.png", markupOutPath: ctx.markupOutPath, closeMarkup: () => { calls.closed++; } },
            mkShot: { grabToImage: (cb) => { calls.grabbed = "mkShot"; cb({ saveToFile: (p) => { calls.saved = p; return saveOk; } }); return true; } },
            mkStage: { grabToImage: () => { calls.grabbed = "mkStage"; return true; } },
            Quickshell: { execDetached: (argv) => calls.exec.push(argv) },
        };
        new Function("scope", "I18n", `with (scope) ${save}`)(scope, { tr: (s) => s });
        return calls;
    }
    const ok = click(true);
    assert.equal(ok.grabbed, "mkShot", "Save & Copy grabs the whole stage, margins included");
    assert.equal(ok.saved, "/shots/s-markup.png", "Save & Copy overwrites the original screenshot");
    assert.equal(ok.closed, 1);
    assert.ok(ok.exec.some((a) => a.includes("/shots/s-markup.png") && a.join(" ").includes("wl-copy")));
    const fail = click(false);
    assert.equal(fail.closed, 0, "a failed save closes the editor and loses the drawing");
    assert.ok(!fail.exec.some((a) => a.join(" ").includes("wl-copy")), "a failed save still copies");
    assert.ok(fail.exec.some((a) => a.join(" ").includes("Markup Not Saved")));

    // mkShot is exactly the picture: it holds mkImg and the drawing canvas and takes the picture's size
    const shot = block(captureQml, "Item", captureQml.lastIndexOf("Item {", captureQml.indexOf("id: mkShot")));
    assert.match(shot, /width: mkImg\.width; height: mkImg\.height/);
    assert.match(shot, /id: mkImg/);
    assert.match(shot, /id: mkCanvas/);
}

console.log("test_mac_b05: ok");
