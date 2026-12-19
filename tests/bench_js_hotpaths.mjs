// MacShell JS hot-path micro-benchmarks (Item 546). Not a test (scripts/check.sh only runs tests/test_*.mjs).
// Loads the shell's `.pragma library` modules the same way the node tests do and times the functions the shell calls on
// every keystroke / Hyprland event / popover open, on small and large inputs.
// Usage: node tests/bench_js_hotpaths.mjs [--runs 7] [--scale 1]   -> one JSON object on stdout:
//   { "<name>": { "unit": "us/call", "samples": [...per-run µs per call...], "iters": n } | { "error": "..." } }
import { readFileSync } from "node:fs";

const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? Number(args[i + 1]) : d; };
const RUNS = opt("--runs", 7);
const SCALE = opt("--scale", 1);
const read = p => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

// a QML `.pragma library` file as a plain object of its top-level functions and vars
function lib(path, globals = {}) {
    const src = read(path).replace(/^\s*\.(pragma|import)\b.*$/gm, "");
    const names = [...new Set([...src.matchAll(/^(?:function\s+([A-Za-z_$][\w$]*)|var\s+([A-Za-z_$][\w$]*))/gm)].map(m => m[1] || m[2]))];
    const keys = Object.keys(globals);
    return new Function(...keys, `${src}\nreturn { ${names.join(", ")} };`)(...keys.map(k => globals[k]));
}

// deterministic pseudo-random data
let seed = 42;
const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
const pick = a => a[Math.floor(rnd() * a.length)];
const WORDS = ("files firefox terminal settings music photos code editor mail calendar notes preview system monitor disk " +
    "network bluetooth display sound keyboard mouse printer archive image video player browser chat discord steam game " +
    "office writer calc draw wallpaper weather clock maps translate camera screenshot recorder backup update store").split(" ");

const results = {};
function bench(name, fn, iters) {
    iters = Math.max(1, Math.round(iters * SCALE));
    try {
        for (let i = 0; i < Math.min(iters, 50); i++) fn(i);          // warm-up (JIT)
        const samples = [];
        for (let r = 0; r < RUNS; r++) {
            const t0 = process.hrtime.bigint();
            for (let i = 0; i < iters; i++) fn(i);
            samples.push(Number(process.hrtime.bigint() - t0) / 1000 / iters);
        }
        results[name] = { unit: "us/call", iters, samples: samples.map(v => +v.toFixed(3)) };
    } catch (e) {
        results[name] = { error: String(e && e.stack || e).slice(0, 400) };
    }
}

// ── SearchCore (Spotlight apps / clipboard) ──
const SC = lib("MacShell/SearchCore.js");
function apps(n) {
    const out = [];
    for (let i = 0; i < n; i++) {
        const a = pick(WORDS), b = pick(WORDS);
        out.push({ id: `app${i}.desktop`, name: `${a[0].toUpperCase()}${a.slice(1)} ${b} ${i}`, genericName: `${b} tool`,
                   comment: `A ${a} application for ${b}`, keywords: [a, b, "linux"], icon: a, execString: a });
    }
    return out;
}
const appsS = apps(80), appsL = apps(4000);
const usage = { "app3.desktop": 5, "app10.desktop": 12 };
bench("search.buildAppIndex.80", () => SC.buildAppIndex(appsS), 400);
bench("search.buildAppIndex.4000", () => SC.buildAppIndex(appsL), 10);
const idxS = SC.buildAppIndex(appsS), idxL = SC.buildAppIndex(appsL);
const QUERIES = ["f", "fi", "fire", "term", "set", "zz", "code ed", "musik"];
bench("search.searchApps.80", i => SC.searchApps(idxS, QUERIES[i % QUERIES.length], usage), 4000);
bench("search.searchApps.4000", i => SC.searchApps(idxL, QUERIES[i % QUERIES.length], usage), 80);
const clip = [];
for (let i = 0; i < 1000; i++) {
    const en = { id: String(i), text: `${pick(WORDS)} entry number ${i} payload ${pick(WORDS)} ${"x".repeat(i % 80)}`, kind: "text", label: "Text", host: "", thumb: "", color: "" };
    clip.push(Object.assign(en, SC.clipLower(en.text, en.label)));
}
const runner = () => {};
bench("search.filterClip.1000", i => SC.filterClip(clip, ["e", "entry", "number 1", "payload", "zz"][i % 5], 150, runner), 200);

// ── Spotlight.js (calculator / quick actions / result actions: run on every keystroke) ──
const SP = lib("MacShell/Spotlight.js");
const CALC = ["12*(3+4)", "sqrt(2)*pi", "100 usd to eur", "45 km in mi", "15% of 80", "kit", "firefox", "2^10/3", "3 days in hours", ""];
const rates = { USD: 1, EUR: 0.9, GBP: 0.78, JPY: 150 };
bench("spotlight.parseCalculator.mix", i => SP.parseCalculator(CALC[i % CALC.length], rates), 20000);
bench("spotlight.evalMath", i => SP.evalMath(["24*60", "(128+64)/3", "2^10", "1/7+3"][i % 4]), 20000);
bench("spotlight.parseQuickAction", i => SP.parseQuickAction(["t 5m Tea", "kit", "timer 10 s", "firefox"][i % 4]), 20000);
bench("spotlight.convertUnit", i => SP.convertUnit(45 + i % 7, "km", "mi"), 50000);
const searchJson = JSON.stringify(Array.from({ length: 200 }, (_, i) => ({ path: `/home/u/Documents/${pick(WORDS)}-${i}.txt`, name: `${pick(WORDS)}-${i}.txt`, kind: "file", size: i * 100, mtime: 1700000000 + i })));
bench("spotlight.parseSearchJson.200", () => SP.parseSearchJson(searchJson), 300);
const env = { home: "/home/u", term: "kitty", tr: s => s };
bench("spotlight.actionsFor", i => SP.actionsFor(i % 2 ? { filePath: "/tmp/a.txt" } : { appEntry: appsS[i % 80] }, env), 20000);

// ── MenuBar.js ──
const MB = lib("MacShell/MenuBar.js");
const menus = [];
for (let m = 0; m < 10; m++) {
    const items = [];
    for (let k = 0; k < 30; k++) {
        if (k % 10 === 9) items.push({ kind: "separator" });
        else if (k % 10 === 4) items.push({ kind: "submenu", label: `${pick(WORDS)} submenu ${k}`, items: Array.from({ length: 8 }, (_, j) => ({ kind: "item", label: `${pick(WORDS)} sub ${j}`, run: () => {} })) });
        else items.push({ kind: "item", label: `${pick(WORDS)} action ${k}`, shortcut: [["Control", "e"]], run: () => {} });
    }
    menus.push({ label: `Menu${m}`, items });
}
bench("menubar.flattenMenuItems.10x30", i => MB.flattenMenuItems(menus, ["e", "export", "sub", ""][i % 4]), 2000);
if (MB.dismissSurfaceHeight) bench("menubar.dismissSurfaceHeight", i => MB.dismissSurfaceHeight(1440, 28, 900, i % 2 === 0, false, 28), 200000);
if (MB.normalizeRightOrder) bench("menubar.normalizeRightOrder", () => MB.normalizeRightOrder(["clock", "wifi", "bluetooth", "volume", "cc", "x", "wifi"]), 50000);

// ── DockLogic.js ──
const DL = lib("MacShell/DockLogic.js");
const monitors = [0, 1, 2].map(i => ({ id: i, name: `DP-${i + 1}`, x: i * 2560, y: 0, width: 2560, height: 1440, scale: 1, activeWorkspace: { id: i + 1 } }));
const clients = Array.from({ length: 40 }, (_, i) => ({ address: `0x${(i + 16).toString(16)}`, class: pick(WORDS), title: `win ${i}`, mapped: true, hidden: false, floating: i % 3 === 0, fullscreen: i === 7 ? 2 : 0, monitor: i % 3, workspace: { id: (i % 3) + 1, name: String((i % 3) + 1) }, at: [(i % 3) * 2560 + 100 + i * 10, 100 + i * 20], size: [800, 600], focusHistoryID: i, pid: 1000 + i }));
const dockRects = { "DP-1": { x: 700, y: 1340, w: 1160, h: 100 }, "DP-2": { x: 3260, y: 1340, w: 1160, h: 100 }, "DP-3": { x: 5820, y: 1340, w: 1160, h: 100 } };
bench("dock.computeBusyMonitors.3x40", () => DL.computeBusyMonitors(monitors, clients, dockRects), 5000);
const listing = Array.from({ length: 2000 }, (_, i) => `${1700000000 - i}.0\t${i % 7 ? "f" : "d"}\t${pick(WORDS)}-${i}.png`).join("\n");
bench("dock.parseFolderListing.2000", () => DL.parseFolderListing(listing, "/home/u/Downloads"), 100);
bench("dock.updateRecentApps", i => DL.updateRecentApps(["a", "b", "c"], ["k" + (i % 9)], new Set(["a"]), new Set(["b"]), 3), 50000);
bench("dock.parseCursorPos", () => DL.parseCursorPos("1234, 567\n"), 200000);

// ── WindowMgmt.js (Mission Control, Stage Manager, tiling) ──
const WM = lib("MacShell/WindowMgmt.js");
const mon = { id: 1, name: "DP-1", x: 0, y: 0, width: 2560, height: 1440, scale: 1 };
const wins = n => Array.from({ length: n }, (_, i) => ({ address: `0x${i}`, w: 400 + (i * 37) % 900, h: 300 + (i * 53) % 600, width: 400 + (i * 37) % 900, height: 300 + (i * 53) % 600, at: [i * 13, i * 7], size: [400 + (i * 37) % 900, 300 + (i * 53) % 600] }));
const w12 = wins(12), w60 = wins(60);
const cardOpts = { padX: 40, padY: 20, gapX: 20, gapY: 24, labelH: 30 };
bench("wm.layoutWindowCards.12", () => WM.layoutWindowCards(w12, 2400, 1200, cardOpts), 5000);
bench("wm.layoutWindowCards.60", () => WM.layoutWindowCards(w60, 2400, 1200, cardOpts), 300);
const wmClients = Array.from({ length: 60 }, (_, i) => ({ address: `0x${i + 1}`, class: pick(WORDS), title: `w${i}`, mapped: true, hidden: false, monitor: 1, workspace: { id: 1 + (i % 6), name: String(1 + (i % 6)) }, at: [i * 10, 28 + i * 5], size: [960, 700], focusHistoryID: i }));
bench("wm.buildSpaces.60", () => WM.buildSpaces(wmClients, mon, 1, [4]), 3000);
bench("wm.buildStages.60", () => WM.buildStages(wmClients, 1, 1, {}), 3000);
bench("wm.computeTileRect", i => WM.computeTileRect(["left", "right", "top-left", "center", "full"][i % 5], mon, {}), 100000);
bench("wm.detectSnapZone", i => WM.detectSnapZone((i * 37) % 2560, (i * 11) % 1440, mon, {}), 100000);
if (WM.mcEventScopes) bench("wm.mcEventScopes", i => WM.mcEventScopes(["openwindow", "closewindow", "movewindowv2", "activewindowv2", "workspacev2"][i % 5], "0x12,3,kitty,title", n => String(n)), 100000);

// ── DisplayLayout.js ──
const DLay = lib("MacShell/DisplayLayout.js");
const dmon = [{ name: "A", x: 500, y: 0, width: 2560, height: 1440, scale: 1 }, { name: "B", x: 0, y: 0, width: 2560, height: 1440, scale: 1 }, { name: "C", x: 9000, y: 300, width: 1920, height: 1080, scale: 1.25 }];
bench("display.autoArrange.3", () => DLay.autoArrange(dmon), 20000);
const still = [{ name: "A", x: 0, y: 0, w: 1920, h: 1080 }, { name: "C", x: -1920, y: 0, w: 1920, h: 1080 }];
bench("display.snapMove", i => DLay.snapMove({ name: "B", x: 1930 + (i % 40), y: 4, w: 1920, h: 1080 }, still, 14), 50000);

// ── SettingsNav.js (System Settings sidebar search on every keystroke) ──
const NAV = lib("MacShell/SettingsNav.js");
const dockQml = read("MacShell/MacDock.qml");
const lit = /readonly property var settingsPanes: (\[[\s\S]*?\n    \])/.exec(dockQml);
const panes = lit ? new Function(`return ${lit[1]};`)() : [];
const tr = s => s;
bench("settings.sidebarModel.query", i => NAV.sidebarModel(panes, NAV.INDEX, ["", "dock", "wallpaper", "bl", "night shift"][i % 5], tr), 300);

// ── I18n.js (every tr() call in every binding) ──
const langs = {};
for (const l of ["de", "es", "ru"]) langs[l] = lib(`shared/lang/${l}.js`);
const i18nSrc = read("shared/I18n.js").replace(/^\s*\.(pragma|import)\b.*$/gm, "");
const I18N = new Function("Qt", "Ru", "Es", "De", `${i18nSrc}\nreturn { tr, code };`)(
    { uiLanguage: "de", locale: () => ({ name: "de_DE" }) }, langs.ru, langs.es, langs.de);
const keys = Object.keys(langs.de.strings || {}).concat(["Not translated text", "Settings", "Off", "On"]);
bench("i18n.tr.de", i => I18N.tr(keys[i % keys.length]), 500000);

// ── notifications ──
const NA = lib("MacShell/NotifAi.js");
const DW = lib("MacShell/DesktopWidgets.js");
const notifs = Array.from({ length: 300 }, (_, i) => ({ nid: i, app: pick(["Discord", "Slack", "discord", "Mail", "Signal", "Firefox"]), summary: `Message ${i}`, body: `${pick(WORDS)} ${pick(WORDS)} body ${i}`, time: 1700000000 + i }));
bench("notif.NotifAi.groups.300", () => NA.groups(notifs), 2000);
bench("notif.groupNotifications.300", () => DW.groupNotifications(notifs, { discord: true }), 2000);
const FM = lib("MacShell/FocusModes.js");
const prof = FM.defaultProfiles()[0];
bench("focus.shouldAllowNotification", i => FM.shouldAllowNotification(prof, ["Discord", "Mail"][i % 2], i % 3), 200000);

// ── misc ──
const SA = lib("MacShell/ShellAiFastPath.js");
const AIQ = ["turn on wifi", "set a timer for 5 minutes", "please open firefox", "what's the weather", "dark mode off", "volume 40"];
bench("shellai.fastPath.parse", i => SA.parse(AIQ[i % AIQ.length]), 50000);
const WT = lib("MacShell/WritingTools.js");
const para = Array.from({ length: 300 }, () => pick(WORDS)).join(" ");
const para2 = para.replace(/e/g, "3").replace(/files/g, "folders");
bench("writing.diffHtml.300w", () => WT.diffHtml(para, para2), 50);
const GS = lib("MacShell/GlassShape.js");
bench("glass.GlassShape.svg", i => GS.svg(0, 0, 400 + (i % 10), 300, 18, 120, 60, 14, 8), 50000);
const EM = lib("MacShell/EmojiData.js");
bench(`emoji.filter.${EM.list.length}`, i => {
    const q = ["smile", "cat", "heart", "flag", "zz"][i % 5];
    const out = [];
    for (const e of EM.list) if ((e[4] || (e[1] + " " + e[2])).indexOf(q) >= 0) out.push(e);
    return out;
}, 200);

process.stdout.write(JSON.stringify(results));
