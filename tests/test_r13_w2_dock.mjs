// Item 882 (R13 W2 C, Dock): the folder view reaches the Dock, a drop on a %f app opens every file, a folder stack says
// how many entries it leaves out and never starts a foreign .desktop blindly, the Dock can be pinned to any monitor.
//   node tests/test_r13_w2_dock.mjs
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
const dock = read("MacDock.qml"), backend = read("MacDockBackend.qml"), pop = read("DockStackPopover.qml"), pane = read("SettingsPaneDock.qml");
const DockLogic = vm.createContext({});
vm.runInContext(read("DockLogic.js").replace(/^\s*\.pragma.*$/gm, ""), DockLogic);
const plain = (v) => JSON.parse(JSON.stringify(v));

// the {...} block that follows `needle`
function block(src, needle) {
    const at = src.indexOf(needle);
    assert.notEqual(at, -1, `missing: ${needle}`);
    const open = src.indexOf("{", at + needle.length);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    assert.fail(`unbalanced: ${needle}`);
}
const run = (ctx, body, params = "") => new Function("ctx", `return function (${params}) { with (ctx) ${body} };`)(ctx);
const value = (ctx, expr) => new Function("ctx", `with (ctx) { return (${expr}); }`)(ctx);
const line = (src, re) => { const m = re.exec(src); assert.ok(m, `missing: ${re}`); return m[1]; };

test("changing a folder's view or name changes the Dock signature, so the new item list is taken over", () => {
    const expr = line(dock, /sig\.push\((.*)\);/);
    const sig = (it) => value({ it }, expr);
    const folder = { kind: "app", key: "folder:/d", icon: "folder", running: false, folderPath: "/d", folderView: "fan", name: "d" };
    const sigs = [folder, { ...folder, folderView: "grid" }, { ...folder, folderView: "list" }, { ...folder, name: "e" }].map(sig);
    assert.equal(new Set(sigs).size, 4);
    assert.equal(sig({ kind: "app", key: "a", running: true, icon: "i", name: "A" }), "app:a:true:i", "apps keep their signature");
});

test("files dropped on an app: one start per file for %f and %u, a single start for %F and without a code", () => {
    const starts = (command) => {
        const out = [];
        const ctx = { DockLogic, DesktopEntries: { byId: () => ({ command }) }, Quickshell: { execDetached: (a) => out.push(plain(a)) } };
        run(ctx, block(backend, "function openFilesWithApp(item, paths)"), "item, paths")({ appId: "app" }, ["/a b", "/c"]);
        return out;
    };
    assert.deepEqual(starts(["app", "%f"]), [["app", "/a b"], ["app", "/c"]]);
    assert.deepEqual(starts(["app", "--x", "%u"]), [["app", "--x", "/a b"], ["app", "--x", "/c"]]);
    assert.deepEqual(starts(["app", "%F"]), [["app", "/a b", "/c"]]);
    assert.deepEqual(starts(["app"]), [["app", "/a b", "/c"]]);
});

// the shipped listing command, run on a real folder, read by the shipped handler
function listing(dir, requested = dir) {
    const targetPath = dir;
    const command = value({ targetPath }, line(dock.slice(dock.indexOf("id: stackListProc")), /command: (.*)/));
    const text = execFileSync(command[0], command.slice(1), { encoding: "utf8" });
    const root = { stackRequestPath: requested, stackItems: [], stackTotal: 0, stackLoading: true };
    run({ root, text, DockLogic }, block(dock.slice(dock.indexOf("id: stackListProc")), "onStreamFinished:"))();
    return root;
}
function shown(root, view) {
    const ctx = { app: root, isFan: view === "fan", isGrid: view === "grid", Math };
    return value(ctx, line(pop, /property int moreCount: (.*)/));
}

test("a folder stack counts the entries it does not show, without hidden files", () => {
    const tmp = mkdtempSync(join(tmpdir(), "dock w2 "));
    try {
        const dir = join(tmp, "big"), few = join(tmp, "few: 3"), empty = join(tmp, "empty");
        for (const d of [dir, few, empty]) mkdirSync(d);
        for (let i = 0; i < 50; i++) writeFileSync(join(dir, i === 7 ? "line\nbreak" : `f ${i}`), "");
        for (let i = 0; i < 40; i++) writeFileSync(join(dir, `.hidden${i}`), "");   // newer than the visible files
        for (let i = 0; i < 3; i++) writeFileSync(join(few, `f${i}`), "");

        const big = listing(dir);
        assert.equal(big.stackTotal, 50);
        assert.equal(big.stackItems.length, 36, "hidden files take no place in the list");
        assert.equal(big.stackLoading, false);
        assert.deepEqual(["fan", "grid", "list"].map((v) => shown(big, v)), [42, 26, 14]);

        const small = listing(few);
        assert.equal(small.stackItems.length, 3);
        assert.equal(small.stackItems[0].path.startsWith(few + "/f"), true);
        assert.deepEqual(["fan", "grid", "list"].map((v) => shown(small, v)), [0, 0, 0]);

        for (const d of [empty, join(tmp, "missing")]) {
            const r = listing(d);
            assert.deepEqual([r.stackTotal, r.stackItems.length, r.stackLoading], [0, 0, false], d);
        }
        assert.equal(listing(dir, few).stackLoading, true, "a displaced run is ignored");
    } finally { rmSync(tmp, { recursive: true, force: true }); }
});

test("everything opened from a folder stack goes through open-path.sh", () => {
    assert.doesNotMatch(pop, /xdg-open/);
    assert.match(line(pop, /openPathScript: (.*)/), /assets\/open-path\.sh/);
    const out = [];
    const ctx = { openPathScript: "/s/open-path.sh", Quickshell: { execDetached: (a) => out.push(a) }, app: { closeFolderStack: () => out.push("closed") } };
    run(ctx, block(pop, "function openPath(p)"), "p")("/d/x.desktop");
    assert.deepEqual(out, [["bash", "/s/open-path.sh", "/d/x.desktop"], "closed"]);
});

test("Show Dock on: every monitor by name, a disconnected pin stays visible, one monitor keeps the short choice", () => {
    const choices = (names, lost = "") => plain(DockLogic.dockMonitorChoices(names.map((name) => ({ name })), lost));
    assert.deepEqual(choices(["DP-1", "HDMI-A-1"]), { values: ["", "DP-1", "HDMI-A-1"], labels: ["All Displays", "DP-1", "HDMI-A-1"] });
    assert.deepEqual(choices(["DP-1"]), { values: ["", "DP-1"], labels: ["All Displays", "Primary Only"] });
    assert.deepEqual(choices(["DP-1"], "DP-2"), { values: ["", "DP-1", "DP-2"], labels: ["All Displays", "DP-1", "DP-2"] });
    assert.deepEqual(choices([]).values, [""]);

    const card = pane.slice(pane.indexOf('I18n.tr("Show Dock on")'));
    const lostPin = (monitor, names) => value({ root: { monitor }, Quickshell: { screens: names.map((name) => ({ name })) } }, line(card, /string lostPin: (.*)/));
    assert.equal(lostPin("", ["DP-1"]), "");
    assert.equal(lostPin("DP-1", ["DP-1"]), "");
    assert.equal(lostPin("DP-2", ["DP-1"]), "DP-2");
});

// the shipped bounce functions on a fake window list; keyOf stands in for the desktop database
function launcher(entries, classes, keys = {}) {
    const ctx = {
        DockLogic, Date, launching: {}, launchWant: new Map(), pruneTimer: { restart() {} },
        ToplevelManager: { toplevels: { values: classes.map((appId) => ({ appId })) } },
        appOf: (tl) => tl.appId, keyOf: (id) => keys[id] || id.toLowerCase(), lookup: (id) => entries[id] || null,
    };
    for (const [name, params] of [["notifyLaunching", "appId"], ["launchOpen", "key"], ["startBounce", "key, entry"]])
        ctx[name] = run(ctx, block(dock, `function ${name}(${params})`), params);
    return ctx;
}
const game = { command: ["steam", "steam://rungameid/460790"], startupClass: "" };

test("an app that already has a window does not bounce, one without does", () => {
    const l = launcher({}, ["firefox"]);
    l.notifyLaunching("Firefox.desktop");
    l.notifyLaunching("gimp");
    assert.deepEqual(Object.keys(l.launching), ["gimp"]);
});

test("a Steam game's bounce waits for steam_app_<id>, not for Steam or another game", () => {
    for (const command of [game.command, ["xdg-open", "steam://rungameid/460790"], ["steam", "-applaunch", "460790"]]) {
        const l = launcher({ Game: { command } }, ["steam", "steam_app_1"]);
        l.notifyLaunching("Game");
        assert.ok(l.launching.game, command.join(" "));
        assert.equal(l.launchOpen("game"), false);
        l.ToplevelManager.toplevels.values.push({ appId: "steam_app_460790" });
        assert.equal(l.launchOpen("game"), true);
    }
    const running = launcher({ Game: game }, ["steam_app_460790"]);
    running.notifyLaunching("Game");
    assert.deepEqual(Object.keys(running.launching), []);
});

test("StartupWMClass ends the bounce even when the window resolves to another entry", () => {
    const l = launcher({ "eden": { command: ["eden"], startupClass: "Orchid" } }, [], { orchid: "orchid" });
    l.notifyLaunching("eden");
    assert.equal(l.launchOpen("eden"), false);
    l.ToplevelManager.toplevels.values.push({ appId: "orchid" });
    assert.equal(l.launchOpen("eden"), true);
    const orca = launcher({}, ["orca-ide"], { "orca-ide": "orca" });
    orca.notifyLaunching("orca");
    assert.deepEqual(Object.keys(orca.launching), []);
});
