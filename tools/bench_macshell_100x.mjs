// Microbenchmarks for the MacShell hot paths (item 483). Loads the QML JS modules from one
// tree root (or two, measured interleaved so CPU state cannot fake a difference), runs
// realistic fixed workloads and prints per-metric milliseconds as JSON.
// usage: node tools/bench_macshell_100x.mjs <tree-root> [<tree-root>] [--repeat N]
import { readFileSync } from "node:fs";
import { join } from "node:path";

const args = process.argv.slice(2);
let REPEAT = 1;
const ROOTS = [];
for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (a === "--repeat") {
        const raw = i + 1 < args.length ? args[++i] : "";
        REPEAT = /^\d+$/.test(raw) ? Number(raw) : NaN;
        if (!Number.isSafeInteger(REPEAT) || REPEAT < 1) {
            process.stderr.write("bench_macshell_100x: --repeat needs a positive integer\n");
            process.exit(2);
        }
    } else if (a === "--") {
        ROOTS.push(...args.slice(i + 1));
        break;
    } else if (a.startsWith("--")) {
        process.stderr.write(`bench_macshell_100x: unknown option: ${a}\n`);
        process.exit(2);
    } else {
        ROOTS.push(a);
    }
}
if (ROOTS.length === 0) ROOTS.push(".");
if (ROOTS.length > 2) {
    process.stderr.write("bench_macshell_100x: expected one or two tree roots\n");
    process.exit(2);
}

function build(root) {
    const read = (rel) => readFileSync(join(root, rel), "utf8");
    function load(rel, exportsList) {
        const src = read(rel).replace(/^\s*\.pragma\s+library\s*/m, "");
        return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
    }
    const SC = load("MacShell/SearchCore.js", ["buildAppIndex", "searchApps", "clipLower", "filterClip"]);
    const Nav = load("MacShell/SettingsNav.js", ["INDEX", "sidebarModel"]);
    const WM = load("MacShell/WindowMgmt.js", ["layoutWindowCards", "buildStages", "buildSpaces", "computeTileRect", "detectSnapZone"]);
    const MB = load("MacShell/MenuBar.js", ["flattenMenuItems", "computeScreenCoverage", "parseWifiStatus"]);
    const SP = load("MacShell/Spotlight.js", ["parseSearchJson", "parseQuickAction", "parseCurrencyQuery", "fileKindFromPath"]);

    const apps = [];
    for (let i = 0; i < 800; i++) {
        apps.push({ id: i, name: ["Firefox", "Terminal", "Code", "Files", "Music", "Viewer"][i % 6] + " " + i,
            genericName: "App " + i, comment: "does thing " + i, keywords: ["web", "dev", "media", "k" + i] });
    }
    const appIndex = SC.buildAppIndex(apps);
    const queries = ["fir", "term", "code", "mu", "v", "zzz"];

    const clips = [];
    for (let i = 0; i < 500; i++) {
        const en = { id: i, text: "clipboard entry number " + i + " with some payload", kind: "text", title: "t" + i, label: "label " + i, host: "", thumb: "", color: "", sub: "" };
        Object.assign(en, SC.clipLower(en.text, en.label));
        clips.push(en);
    }

    const dock = read("MacShell/MacDock.qml");
    const lit = /readonly property var settingsPanes: (\[[\s\S]*?\n    \])/.exec(dock)[1];
    const panes = new Function(`return ${lit};`)();
    const tr = (s) => s;

    const wins = [];
    for (let i = 0; i < 60; i++) wins.push({ title: "W" + i, w: 1200 + i * 10, h: 800, class: "app" + i });
    const clients = [];
    for (let i = 0; i < 300; i++) clients.push({ address: "0x" + (0x1000 + i).toString(16), workspace: { id: (i % 6) + 1, name: "ws" + (i % 6 + 1) }, class: "c" + (i % 20), title: "t" + i, x: i * 10, y: i * 5, size: [800, 600], floating: false, monitor: i % 2 });
    const mon = { name: "DP-1", x: 0, y: 0, width: 2560, height: 1440, reserved: [0, 0, 0, 0] };
    const monitors = [{ name: "DP-1", x: 0, y: 0, width: 2560, height: 1440, reserved: [0, 32, 0, 0] }];

    const menus = [];
    for (let i = 0; i < 200; i++) menus.push({ title: "Menu " + i, items: [{ label: "Item " + i }, { label: "Other " + i, submenu: [] }] });
    const big = JSON.stringify(Array.from({ length: 2000 }, (_, i) => ({ path: "/home/u/file" + i + ".txt", name: "file" + i })));

    return {
        "calibration.spin": () => { let x = 0; for (let i = 1; i <= 4000000; i++) x = (x + i * i) % 1000003; if (x < 0) throw new Error("unreachable"); },
        "search.apps_800x6": () => { for (let r = 0; r < 100; r++) for (const q of queries) SC.searchApps(appIndex, q, {}); },
        "search.clipboard_500": () => { for (let r = 0; r < 500; r++) SC.filterClip(clips, "entry", 20, (e) => () => e); },
        "settings.sidebar_wifi_x1000": () => { for (let i = 0; i < 5000; i++) Nav.sidebarModel(panes, Nav.INDEX, "wifi", tr, 4); },
        "settings.sidebar_s_x500": () => { for (let i = 0; i < 3000; i++) Nav.sidebarModel(panes, Nav.INDEX, "s", tr, 4); },
        "settings.sidebar_clear_x500": () => { for (let i = 0; i < 15000; i++) Nav.sidebarModel(panes, Nav.INDEX, "", tr, 4); },
        "windows.layout_cards_60_x500": () => { for (let i = 0; i < 10000; i++) WM.layoutWindowCards(wins, 2560, 1440, {}); },
        "windows.build_stages_300_x300": () => { for (let i = 0; i < 60000; i++) WM.buildStages(clients, i % 2, 1, {}); },
        "windows.build_spaces_300_x1000": () => { for (let i = 0; i < 20000; i++) WM.buildSpaces(clients, mon, 1, [1, 2, 3, 4, 5, 6]); },
        "windows.tile_rect_x5000": () => { for (let i = 0; i < 100000; i++) WM.computeTileRect(["left", "right", "top-left", "center"][i % 4], mon, { gap: 8 }); },
        "windows.snap_zone_x5000": () => { for (let i = 0; i < 100000; i++) WM.detectSnapZone(i % 2560, i % 1440, mon, {}); },
        "menubar.flatten_200_x2000": () => { for (let i = 0; i < 100000; i++) MB.flattenMenuItems(menus, "", 100); },
        "menubar.coverage_300_x2000": () => { for (let i = 0; i < 20000; i++) MB.computeScreenCoverage(monitors, clients); },
        "spotlight.parse_json_2000_x300": () => { for (let i = 0; i < 300; i++) SP.parseSearchJson(big); },
        "spotlight.quick_action_x5000": () => {
            for (let i = 0; i < 30000; i++) {
                SP.parseQuickAction(["timer 5 min tea", "100 USD to EUR", "note hello", "focus work", "define glass"][i % 5]);
                SP.parseCurrencyQuery("100 usd to eur", null);
            }
        },
    };
}

function timeMs(fn) {
    const t = process.hrtime.bigint();
    fn();
    return Number(process.hrtime.bigint() - t) / 1e6;
}

function round(x) { return Math.round(x * 1000) / 1000; }

if (ROOTS.length === 1) {
    const bench = build(ROOTS[0]);
    const out = {};
    for (const [name, fn] of Object.entries(bench)) {
        fn();
        let best = Infinity;
        for (let i = 0; i < REPEAT; i++) best = Math.min(best, timeMs(fn));
        out[name] = round(best);
    }
    process.stdout.write(JSON.stringify(out, null, 2) + "\n");
} else {
    // Paired: warm both, then alternate A/B so the CPU state affects both sides equally.
    const A = build(ROOTS[0]), B = build(ROOTS[1]);
    const names = Object.keys(A);
    const outA = {}, outB = {};
    for (const name of names) {
        const fa = A[name], fb = B[name];
        fa(); fb();
        let ba = Infinity, bb = Infinity;
        for (let i = 0; i < REPEAT; i++) {
            ba = Math.min(ba, timeMs(fa));
            bb = Math.min(bb, timeMs(fb));
        }
        outA[name] = round(ba); outB[name] = round(bb);
    }
    process.stdout.write(JSON.stringify({ a: outA, b: outB }, null, 2) + "\n");
}
