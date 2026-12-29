// Desktop behaviour on the functions and scripts as they are in the QML files, files only in a temporary HOME:
// stacks stand for the files they hold, broken links can be trashed, a rename keeps place / colour / symbol / emoji,
// the pinned Dock's footprint follows it to its fallback monitor, stacks survive a restart, red text is readable.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, lstatSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
const qml = read("Desktop.qml"), ctxQml = read("DesktopContextOverlay.qml");
const DesktopWidgets = vm.createContext({});
vm.runInContext(read("DesktopWidgets.js").replace(/^\s*\.pragma\s+library\s*$/m, ""), DesktopWidgets);

function block(src, head) {
    const start = src.indexOf(head);
    assert.ok(start >= 0, `${head} not found`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}
const fns = (...names) => names.map((n) => block(qml, `function ${n}(`)).join("\n");
const plain = (v) => JSON.parse(JSON.stringify(v));

const td = mkdtempSync(join(tmpdir(), "macshell-r13-desk-"));
try {
    const home = join(td, "home"), desk = join(home, "Desktop"), bin = join(td, "bin"), trash = join(home, ".local/share/Trash");
    mkdirSync(desk, { recursive: true });
    mkdirSync(bin);
    writeFileSync(join(bin, "gio"), "#!/bin/sh\nexit 1\n", { mode: 0o755 });      // the script's own trash code runs, never the real one
    const exec = (argv) => {
        const r = spawnSync(argv[0], argv.slice(1), { cwd: td, env: { HOME: home, PATH: `${bin}:/usr/bin:/bin` }, encoding: "utf8" });
        assert.equal(r.status, 0, r.stderr);
    };
    const fill = () => {
        rmSync(desk, { recursive: true, force: true });
        rmSync(trash, { recursive: true, force: true });
        mkdirSync(join(desk, "Projects"), { recursive: true });
        for (const n of ["one pic.png", "two.png", "note.txt"]) writeFileSync(join(desk, n), n);
        const file = (name, extra) => ({ name, path: join(desk, name), isDir: false, isApp: false, mtime: 1, ...extra });
        return DesktopWidgets.buildDesktopStacks([file("Projects", { isDir: true }), file("one pic.png"), file("two.png"), file("note.txt")], true, "kind", 2);
    };
    const names = (d) => readdirSync(d).sort();

    // one desktop window's drag and drop / menu, wired to the real scripts
    const desktop = (items) => {
        const c = vm.createContext({
            DesktopWidgets, items, dragDX: 5, dragDY: 5, dropPath: "", dragActive: true, opened: [], stackOpened: null, places: null, flown: [],
            layoutMap: Object.fromEntries([...items].map((it, i) => [it.name, { x: 100 * i, y: 0 }])), modelData: { name: "DP-1" }, scrName: "DP-1", width: 2560, height: 1440,
            Quickshell: { execDetached: exec }, rescan: { restart() {} }, trashHiddenClear: { restart() {} }, encodeURIComponent, String,
            trashHidden: {}, selection: {}, overTrash: false, appKey: "", dropped: null, updateTrashArmOff() {},
        });
        vm.runInContext(`${fns("combine", "moveMany", "trashInfoPath", "trashMany", "isTrashHidden", "isSelected", "selectedItems", "clearSelection", "iconAt", "finishDrag", "buildModel", "run")}
            var selectionCount = 0, w = this, root = this, item = undefined, dctx = this, app = this, clickX = 0, clickY = 0, cellW = 96, cellH = 104, dir = ${JSON.stringify(desk)};
            var dock = { trashHit: function () { return overTrash; }, appDropHit: function () { return appKey; }, dropFilesOnApp: function (k, p) { dropped = p; } };
            function flyToTrash(l) { flown = l; }
            function openItem(it) { opened.push(it.path); }
            function openStack(it, s) { stackOpened = [it.name, s]; }
            function nearestFreePlace(n, s, x, y) { return { x: x, y: y }; }
            function setPlaces(s, p) { places = p; }
            function select() { selection = {}; for (var i = 0; i < arguments.length; i++) selection[arguments[i].path] = true; selectionCount = arguments.length; }`, c);
        return c;
    };
    const by = (items, n) => [...items].find((i) => i.name === n);
    const over = (c, it) => c.finishDrag(c.layoutMap[it.name].x + 40, 40);

    // ── a stack in the Trash: every file it holds, from the menu and from a drag ──
    for (const how of ["menu", "drag"]) {
        const items = fill(), c = desktop(items), images = by(items, "Images");
        assert.equal(images.stackCount, 2);
        c.select(images);
        if (how === "menu") { c.item = images; c.run("trash"); } else { c.overTrash = true; c.finishDrag(0, 0); }
        assert.deepEqual(names(desk), ["Projects", "note.txt"], how);
        assert.deepEqual(names(join(trash, "files")), ["one pic.png", "two.png"], how);
        assert.match(readFileSync(join(trash, "info/one pic.png.trashinfo"), "utf8"), /Path=.*\/Desktop\/one%20pic\.png\n/);
        assert.ok(c.isTrashHidden(images), "the stack's icon comes back while its files are gone");
        assert.ok(!c.isTrashHidden(by(items, "note.txt")));
    }
    // ── a stack dropped on a folder, on a Dock app and on a file ──
    {
        const items = fill(), c = desktop(items);
        c.select(by(items, "Images")); over(c, by(items, "Projects"));
        assert.deepEqual(names(join(desk, "Projects")), ["one pic.png", "two.png"]);
        assert.deepEqual(names(desk), ["Projects", "note.txt"]);
    }
    {
        const items = fill(), c = desktop(items);
        c.select(by(items, "Images")); c.appKey = "viewer"; c.finishDrag(0, 0);
        assert.deepEqual(plain(c.dropped), [join(desk, "one pic.png"), join(desk, "two.png")]);
    }
    {
        const items = fill(), c = desktop(items);
        c.select(by(items, "Images")); over(c, by(items, "note.txt"));
        assert.deepEqual(names(join(desk, "New Folder")), ["note.txt", "one pic.png", "two.png"], "the other file moved without the stack");
        assert.deepEqual(names(desk), ["New Folder", "Projects"]);
    }
    {   // two plain files still make a folder, also with a name that looks like an option
        const items = fill(), c = desktop(items);
        writeFileSync(join(desk, "-n"), "");
        c.combine([join(desk, "-n")], join(desk, "note.txt"));
        assert.deepEqual(names(join(desk, "New Folder")), ["-n", "note.txt"]);
        assert.ok(items.length);
    }
    // ── a stack is no drop target: the dropped file just moves there on the desktop, and is not announced as a drop ──
    {
        const items = fill(), c = desktop(items);
        c.select(by(items, "note.txt")); over(c, by(items, "Images"));
        assert.deepEqual(names(desk), ["Projects", "note.txt", "one pic.png", "two.png"]);
        assert.ok(c.places["note.txt"]);
        const expr = qml.match(/w\.dropPath = (.*);/)[1];
        const dropPath = (t) => vm.runInNewContext(expr, { t, root: { isSelected: () => false, selectionCount: 1 } });
        assert.equal(dropPath(by(items, "Images")), "");
        assert.equal(dropPath(by(items, "Projects")), join(desk, "Projects"));
    }
    // ── the menu of a stack, alone or in a mixed selection, has only what works on it ──
    {
        const items = fill(), c = desktop(items), rows = (it) => plain(c.buildModel(it)).filter((r) => r.k).map((r) => r.k);
        const images = by(items, "Images"), folder = by(items, "Projects");
        c.select(images);
        assert.deepEqual(rows(images), ["open", "trash"]);
        c.select(images, folder);
        assert.deepEqual(rows(folder), ["open", "trash"]);
        c.item = folder; c.run("open");
        assert.deepEqual(plain(c.opened), [folder.path], "a stack was opened as if it were a folder");
        assert.deepEqual(plain(c.stackOpened), ["Images", "DP-1"]);
        c.select(folder);
        assert.ok(["rename", "copy", "share", "glyph", "emoji"].every((k) => rows(folder).includes(k)));
    }
    // ── the empty desktop's menu: rows about icons and folders only while the icons are shown ──
    {
        const c = desktop(fill()), rows = (it) => plain(c.buildModel(it)).map((r) => r.k || r.t);
        c.enabled = true;
        assert.deepEqual(rows(null), ["newfolder", "link", "sep", "stacks", "stackmode", "sep", "settings", "wallpaper"]);
        c.enabled = false;
        assert.deepEqual(rows(null), ["settings", "wallpaper"]);
        assert.deepEqual(rows({ widget: true }), ["widgets"]);
    }
    // ── a link whose target is gone can be trashed, also when gio claims success without moving it ──
    for (const gio of [1, 0]) {
        const items = fill(), c = desktop(items), link = join(desk, "gone link");
        writeFileSync(join(bin, "gio"), `#!/bin/sh\nexit ${gio}\n`, { mode: 0o755 });
        symlinkSync(join(td, "nowhere"), link);
        c.trashMany([link, join(desk, "never existed")]);
        assert.ok(!names(desk).includes("gone link"), `gio exit ${gio}: the broken link is still there`);
        assert.ok(lstatSync(join(trash, "files/gone link")).isSymbolicLink());
        assert.deepEqual(names(join(trash, "files")), ["gone link"]);
        assert.ok(existsSync(join(trash, "info/gone link.trashinfo")));
    }
} finally {
    rmSync(td, { recursive: true, force: true });
}

// ── rename: place on every monitor, colour, symbol and emoji move along; leftovers of an older "New" do not win ──
{
    const files = {}, file = (n) => ({ setText: (t) => { files[n] = JSON.parse(t); } });
    const c = vm.createContext({
        places: { "DP-1::Old": { x: 1, y: 2 }, "HDMI-1::Old": { x: 3, y: 4 }, Old: { x: 5, y: 6 }, "DP-1::New": { x: 9, y: 9 }, "DP-1::a::Old": { x: 7, y: 7 }, "DP-1::Older": { x: 8, y: 8 } },
        folderColors: { "/d/Old": "red", "/d/New": "blue", "/d/Other": "green" }, folderGlyphs: { "/d/Old": "code" }, folderEmoji: { "/d/Old": "🎄", "/d/Other": "x" },
        placeFile: file("places"), colorFile: file("colors"), glyphFile: file("glyphs"), emojiFile: file("emoji"),
        rawItems: [{ name: "Old", path: "/d/Old", isDir: true }, { name: "Other", path: "/d/Other", isDir: true }],
    });
    vm.runInContext(fns("savePlaces", "itemRenamed"), c);
    // through the rename process itself: code 0 migrates, a refused rename touches nothing
    const proc = vm.createContext({
        ov: { app: { itemRenamed: c.itemRenamed, rescanSoon() {} } }, renameSheet: { open: true, error: "" }, I18n: { tr: (s) => s }, Qt: { callLater() {} },
        script: "", command: null, running: false,
    });
    vm.runInContext(`var renameProc = this, src = "", dst = ""; ${block(ctxQml, "function start(src, dst)")}
        var onExited = ${block(ctxQml.slice(ctxQml.indexOf("id: renameProc")), "(code, status) =>")};`, proc);
    proc.start("/d/Old", "/d/New");
    proc.onExited(3, 0);
    assert.deepEqual(files, {}, "a refused rename changed the saved data");
    proc.onExited(0, 0);
    assert.deepEqual(files.places, { "DP-1::New": { x: 1, y: 2 }, "HDMI-1::New": { x: 3, y: 4 }, New: { x: 5, y: 6 }, "DP-1::a::Old": { x: 7, y: 7 }, "DP-1::Older": { x: 8, y: 8 } });
    assert.deepEqual(files.colors, { "/d/New": "red", "/d/Other": "green" });
    assert.deepEqual(files.glyphs, { "/d/New": "code" });
    assert.deepEqual(files.emoji, { "/d/New": "🎄", "/d/Other": "x" });
    assert.deepEqual(plain(c.rawItems), [{ name: "New", path: "/d/New", isDir: true }, { name: "Other", path: "/d/Other", isDir: true }]);
    assert.equal(proc.renameSheet.open, false);
    // an item without saved data: no file is rewritten (one of them may just have been unreadable)
    for (const n in files) delete files[n];
    c.itemRenamed("/d/Plain", "/d/Plainer");
    assert.deepEqual(files, {}, "a rename wrote maps that do not contain the item");
    // nor does it inherit what is left of an earlier item with the new name
    c.places = { "DP-1::Gone": { x: 1, y: 1 } };
    c.folderColors = { "/d/Gone": "red" };
    c.itemRenamed("/d/Plain", "/d/Gone");
    assert.deepEqual([files.places, files.colors], [{}, {}]);
}

// ── the Dock's footprint is on the monitor it is on, not on the unplugged one it is pinned to ──
{
    const c = vm.createContext({ Math, dock: { dockEnabled: true, monitor: "DP-1", effectiveMonitor: "HDMI-A-1", bgWidth: 800, bgHeight: 88 } });
    vm.runInContext(fns("dockRect"), c);
    assert.ok(c.dockRect("HDMI-A-1", 1920, 1080));
    assert.equal(c.dockRect("DP-1", 1920, 1080), null);
    c.dock.monitor = c.dock.effectiveMonitor = "";
    assert.ok(c.dockRect("DP-1", 1920, 1080) && c.dockRect("HDMI-A-1", 1920, 1080), "an unpinned Dock is on every monitor");
}

// ── "Use Stacks" and the grouping come back after a restart; a damaged file means the defaults ──
{
    let saved = "";
    const start = () => {
        const c = vm.createContext({ useStacks: false, stackGroupBy: "kind", activeStack: {}, stackFile: { setText: (t) => { saved = t; } } });
        vm.runInContext(fns("loadStacks", "setStacks"), c);
        c.loadStacks(saved);
        return c;
    };
    start().setStacks(true, "date");
    const c = start();
    assert.deepEqual([c.useStacks, c.stackGroupBy], [true, "date"]);
    for (saved of ["", "{", "null", '{"useStacks":"yes","groupBy":"size"}']) assert.deepEqual([start().useStacks, start().stackGroupBy], [false, "kind"], saved);
}

// ── red text: at least 4.5:1 on the light glass, also on the tinted "Remove Emoji" button ──
{
    const rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
    const lum = (c) => c.map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
    const ratio = (a, b) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };
    const danger = rgb(qml.match(/dangerLight: "(#[0-9A-Fa-f]{6})"/)[1]), sheet = rgb("#F5F5F7");
    for (const tint of [0, 0.14, 0.26])
        assert.ok(ratio(danger, sheet.map((v, i) => v * (1 - tint) + [255, 69, 59][i] * tint)) >= 4.5, `contrast on tint ${tint}`);
    // each place that shows red text picks it in light mode and keeps its dark colour
    const exprs = [...ctxQml.matchAll(/color: (ov\.app\.darkMode \? "#FF[^\n]*)/g), ...qml.matchAll(/color: (root\.darkMode \? "#FF6A5F"[^\n]*)/g), ...ctxQml.matchAll(/danger \? \((menu\.dark[^)]*)\)/g)].map((m) => m[1]);
    assert.equal(exprs.length, 4);
    for (const e of exprs) {
        const on = (dark) => { const app = { darkMode: dark, dangerLight: "light" }; return vm.runInNewContext(e, { ov: { app }, root: app, menu: { dark } }); };
        assert.equal(on(false), "light");
        assert.match(on(true), /^#FF(453A|6A5F)$/);
    }
}
console.log("ok");
