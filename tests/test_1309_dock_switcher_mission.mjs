// Item 1309: Dock, window switcher and Mission Control polish — icon resolution for running/special apps, Dock
// surface coordinates on vertical/right and three-monitor layouts, and App Exposé matching desktop-entry ids.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { test } from "node:test";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
const dock = read("MacDock.qml");
const overlay = read("DockDragOverlay.qml");
const switcher = read("MacBarSwitcherBackend.qml");
const mission = read("MissionControl.qml");

function loadPragmaLib(relPath, exportsList) {
    const src = read(relPath).replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}
function fnSource(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.ok(at >= 0, `${name} missing`);
    let i = src.indexOf("{", at);
    let depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(at, i + 1);
    }
    throw new Error(`unbalanced ${name}`);
}
function loadFn(src, name, ctx) {
    vm.createContext(ctx);
    vm.runInContext(fnSource(src, name), ctx);
    return ctx[name];
}

test("Dock surface offsets cover bottom, left and right docks below the bar on all three monitors", () => {
    const DL = loadPragmaLib("DockLogic.js", ["dockSurfaceOffset", "monitorToSurface", "surfaceToMonitor", "dockSurfaceRect"]);
    const mons = [
        { name: "DP-3", x: 0, y: 0, width: 2560, height: 1440 },
        { name: "DP-1", x: 2560, y: 0, width: 2560, height: 1440 },
        { name: "DP-2", x: 5120, y: 0, width: 2560, height: 1440 },
    ];
    assert.deepEqual(DL.dockSurfaceOffset(mons[0], 2560, 184, "bottom", 0), { x: 0, y: 1256 });
    assert.deepEqual(DL.dockSurfaceOffset(mons[1], 200, 1412, "left", 28), { x: 0, y: 28 });
    assert.deepEqual(DL.dockSurfaceOffset(mons[2], 200, 1412, "right", 28), { x: 2360, y: 28 });
    assert.deepEqual(DL.dockSurfaceOffset(mons[2], 484, 1412, "RIGHT", 28), { x: 2076, y: 28 });

    // Monitor-local drop point → surface-local UI point: the old code forgot the bar top for vertical docks.
    assert.deepEqual(DL.monitorToSurface(mons[2], 2500, 100, 200, 1412, "right", 28), { x: 140, y: 72 });
    assert.deepEqual(DL.monitorToSurface(mons[0], 1000, 1400, 2560, 184, "bottom", 0), { x: 1000, y: 144 });
    assert.deepEqual(DL.surfaceToMonitor(mons[2], 140, 72, 200, 1412, "right", 28), { x: 2500, y: 100 });
    assert.deepEqual(DL.surfaceToMonitor(mons[0], 1000, 144, 2560, 184, "bottom", 0), { x: 1000, y: 1400 });
    for (const m of mons) {
        const p = DL.monitorToSurface(m, 123, 45, 200, 1412, "right", 28);
        assert.deepEqual(DL.surfaceToMonitor(m, p.x, p.y, 200, 1412, "right", 28), { x: 123, y: 45 });
    }

    // Static wiring: drop hit-testing and the Trash fly-to target use the shared conversions, and the full-screen drag
    // overlay offsets a right-dock ghost by its surface origin instead of drawing it at the monitor's left edge.
    assert.match(dock, /DockLogic\.monitorToSurface\(win\.modelData, sx, sy, win\.width, win\.height, root\.dockPosition, root\.marginTopOf\(win\)\)/);
    assert.match(dock, /DockLogic\.surfaceToMonitor\(win\.modelData, p\.x, p\.y, win\.width, win\.height, root\.dockPosition, root\.marginTopOf\(win\)\)/);
    assert.match(dock, /var org = DockLogic\.dockSurfaceRect\(win\.modelData, win\.width, win\.height, root\.dockPosition, root\.marginTopOf\(win\)\);\s*\n\s*return \{ x: Math\.round\(org\.x \+ tearX - tearW \/ 2\),/);
    assert.match(overlay, /readonly property real offX: root\.dockPosition === "right" \? tearWin\.width - win\.width : 0/);
    assert.match(overlay, /x: offX \+ ui\.tearX - width \/ 2/);
});

test("Dock icon resolution handles file URIs, case-sensitive Flatpak icon fallbacks and MacShell's own windows", () => {
    const theme = new Set(["org.gnome.calculator", "application-x-executable", "folder"]);
    const iconSrc = loadFn(dock, "iconSrc", {
        root: { bar: { freshIcons: { "strata-desktop": "/home/u/.local/share/icons/strata-desktop.png" } } },
        Quickshell: {
            iconPath(name, arg) {
                const found = theme.has(name);
                if (typeof arg === "string") return found ? `img:${name}` : `img:${arg}`;
                return found ? `img:${name}` : "";
            },
        },
        FileUrl: { fromPath: (p) => p && p.charAt(0) === "/" ? `file://${encodeURI(p)}` : "" },
    });
    assert.equal(iconSrc("file:///usr/share/icons/app.png"), "file:///usr/share/icons/app.png");
    assert.equal(iconSrc("/usr/share/icons/app.png"), "file:///usr/share/icons/app.png");
    // Flatpak installs reverse-DNS icons with their original case; a lowercase theme entry must still be found.
    assert.equal(iconSrc("org.gnome.Calculator"), "img:org.gnome.calculator");
    // an icon lying loose in ~/.local/share/icons is no theme icon; the Bar knows its file
    assert.equal(iconSrc("strata-desktop"), "file:///home/u/.local/share/icons/strata-desktop.png");
    assert.equal(iconSrc("no-such-icon"), "img:application-x-executable");
    assert.equal(iconSrc(""), "img:application-x-executable");

    const appOf = loadFn(dock, "appOf", {});
    assert.equal(appOf({ appId: "org.quickshell", title: "Clock" }), "macshell-clock");
    assert.equal(appOf({ appId: "org.quickshell", title: "App Store" }), "macshell-appstore");
    assert.equal(appOf({ appId: "org.quickshell", title: "About This Linux" }), "org.quickshell");
    assert.equal(appOf({ appId: "org.mozilla.firefox", title: "Mozilla Firefox" }), "org.mozilla.firefox");

    const lookup = loadFn(dock, "lookup", {
        DesktopEntries: { byId: () => null, heuristicLookup: () => null },
        I18n: { tr: (s) => s },
        logoPath: "/usr/share/macshell/macshell-logo.png",
    });
    assert.deepEqual({ ...lookup("macshell-clock") }, { id: "macshell-clock", name: "Clock", icon: "/usr/share/macshell/macshell-logo.png" });
    assert.deepEqual({ ...lookup("macshell-appstore") }, { id: "macshell-appstore", name: "App Store", icon: "/usr/share/macshell/macshell-logo.png" });
    assert.equal(lookup("unknown.app"), null);

    // Running apps without a desktop entry keep the original app id for the icon lookup (no lowercasing upfront).
    assert.ok(dock.includes("icon: own ? logoPath : (e2 ? e2.icon : extras[x].appId),"), "running app icon fallback must keep case");
    assert.ok(dock.includes("icon: own3 ? logoPath : (e3 ? e3.icon : appOf(tl)),"), "window tile icon fallback must keep case");
    assert.ok(!dock.includes("extras[x].appId.toLowerCase()"), "no lowercased running-app icon fallback");
    assert.ok(!dock.includes("tl.appId.toLowerCase()"), "no lowercased window-tile icon fallback");
});

test("Icons lying loose in the user's icon folder are read by name, .png first, and never from another folder", () => {
    const read1 = (files, bar = { freshIcons: {} }) => {
        const ctx = { barCtx: bar, looseIconDir: "/home/u/.local/share/icons", looseIcons: {}, looseIconModel: { count: files.length, get: (i, role) => (role === "filePath" ? files[i] : undefined) } };
        loadFn(read("MacBarSpotlightBackend.qml"), "readLooseIcons", ctx)();
        const first = { ...bar.freshIcons };
        ctx.looseIconModel.count = 0;       // the files are gone again
        ctx.readLooseIcons();
        return [first, { ...bar.freshIcons }];
    };
    const d = "/home/u/.local/share/icons/";
    assert.deepEqual(read1([d + "dev.orchid.orchid.png", d + "b.xpm", d + "b.svg", d + "b.png", d + "c.xpm", d + "c.svg"]),
        [{ "dev.orchid.orchid": d + "dev.orchid.orchid.png", b: d + "b.png", c: d + "c.svg" }, {}]);
    // without the icon folder the model lists the working directory
    assert.deepEqual(read1(["/home/u/secret.png", "/home/u/.local/share/other/x.png"]), [{}, {}]);
    // what the app installer told the bar stays and wins
    assert.deepEqual(read1([d + "a.png", d + "b.png"], { freshIcons: { a: "/x/a.svg" } }), [{ a: "/x/a.svg", b: d + "b.png" }, { a: "/x/a.svg" }]);
});

test("Window switcher resolves MacShell's own windows and desktop entries instead of showing raw app ids", () => {
    const entries = {
        "org.gnome.Calculator": { id: "org.gnome.Calculator", name: "Calculator", icon: "org.gnome.Calculator" },
        "macshell-clock": { id: "macshell-clock", name: "Clock", icon: "macshell-clock-icon" },
    };
    const tls = [
        { appId: "org.quickshell", title: "Clock" },
        { appId: "org.quickshell", title: "App Store" },
        { appId: "org.quickshell", title: "macshell Settings" },
        { appId: "org.quickshell", title: "About This Linux" },
        { appId: "org.gnome.Calculator", title: "Calculator" },
        { appId: "org.example.Unknown", title: "Mystery" },
    ];
    const ctx = {
        ToplevelManager: { toplevels: { values: tls } },
        I18n: { tr: (s) => s },
        barCtx: {
            activeTl: null,
            swMru: [],
            logoPath: "/usr/share/macshell/macshell-logo.png",
            lookup(id) { return entries[id] || entries[String(id).toLowerCase()] || null; },
        },
    };
    const swBuild = loadFn(switcher, "swBuild", ctx);
    const wins = Array.from(swBuild(), (w) => ({ ...w }));
    assert.deepEqual(wins.map((w) => w.name), ["Clock", "App Store", "System Settings", "About This Linux", "Calculator", "org.example.Unknown"]);
    assert.deepEqual(wins.map((w) => w.icon), [
        "macshell-clock-icon", "/usr/share/macshell/macshell-logo.png", "preferences-system",
        "/usr/share/macshell/macshell-logo.png", "org.gnome.Calculator", "",
    ]);
    assert.equal(wins[0].appId, "macshell-clock");
    assert.equal(wins[1].appId, "macshell-appstore");
    assert.equal(wins[2].appId, "systemsettings");
});

test("Window switcher keeps MacShell's logo and title even when org.quickshell.desktop exists", () => {
    const tls = [
        { appId: "org.quickshell", title: "About This Linux" },
        { appId: "org.quickshell", title: "Clock" },
    ];
    const ctx = {
        ToplevelManager: { toplevels: { values: tls } },
        I18n: { tr: (s) => s },
        barCtx: {
            activeTl: null,
            swMru: [],
            logoPath: "/usr/share/macshell/macshell-logo.png",
            lookup(id) {
                if (id === "org.quickshell") return { id: "org.quickshell", name: "Quickshell", icon: "org.quickshell" };
                return null;
            },
        },
    };
    const wins = Array.from(loadFn(switcher, "swBuild", ctx)(), (w) => ({ ...w }));
    assert.equal(wins[0].name, "About This Linux", "plain MacShell window must not be renamed to Quickshell");
    assert.equal(wins[0].icon, "/usr/share/macshell/macshell-logo.png", "plain MacShell window must keep the MacShell logo");
    assert.equal(wins[1].name, "Clock", "Clock keeps its own title when its desktop entry is missing");
    assert.equal(wins[1].icon, "/usr/share/macshell/macshell-logo.png", "Clock falls back to the MacShell logo");
});

test("App Exposé matches windows through their desktop entry when window class and app id differ", () => {
    const entries = {
        "eden": { id: "eden", name: "Eden" },
        "orchid": { id: "eden", name: "Eden" },
        "firefox": { id: "firefox", name: "Firefox" },
        "org.mozilla.firefox": { id: "firefox", name: "Firefox" },
    };
    const state = {
        exposeAppKey: "eden",
        dock: { lookup(id) { return entries[String(id).toLowerCase().replace(/\.desktop$/, "")] || null; } },
    };
    const matches = loadFn(mission, "exposeClassMatches", { root: state });
    assert.equal(matches("Orchid", ""), true, "StartupWMClass / WM class resolves to the desktop entry");
    assert.equal(matches("", "orchid"), true, "initialClass also resolves");
    assert.equal(matches("other", ""), false);

    state.exposeAppKey = "firefox";
    assert.equal(matches("org.mozilla.firefox", ""), true, "class resolves to the same desktop entry");
    assert.equal(matches("other", ""), false);

    state.exposeAppKey = "firefox.desktop";
    assert.equal(matches("org.mozilla.firefox", ""), true, "a .desktop suffix on the requested app id is ignored");

    state.exposeAppKey = "unknown";
    assert.equal(matches("unknown", ""), true, "exact class still matches without a desktop entry");
    assert.equal(matches("other", ""), false);

    // Both the card list and the minimized strip use the shared matcher.
    assert.match(mission, /if \(root\.mode === "expose"\) \{\s*\n\s*if \(!root\.exposeClassMatches\(cls, c\.initialClass \|\| ""\)\) continue;/);
    assert.match(mission, /if \(!root\.exposeClassMatches\(cls, c\.initialClass \|\| ""\)\) continue;\s*\n\s*out\.push\(\{/);
    assert.doesNotMatch(mission, /matchCls !== root\.exposeAppKey/);
});
