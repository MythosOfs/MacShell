// German interface: every text the UI passes to I18n.tr has an entry in shared/lang/de.js, and Spotlight and the
// settings search find actions and panes by German and English terms with the real dictionary.
//   node tests/test_german_ui.mjs            run the checks
//   node tests/test_german_ui.mjs --missing  only list the missing keys (one JSON string per line)
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

const repo = new URL("../", import.meta.url);
const read = (p) => readFileSync(new URL(p, repo), "utf8");
const evalLib = (p, expr) => new Function(read(p).replace(/^\.pragma library|^\.import .*$/gm, "") + `;return ${expr};`)();
const literal = (s) => new Function(`return ${s};`)();
const STRING = /"(?:[^"\\\n]|\\.)*"/g;

function bracketed(src, marker, open, close) {
    const at = src.indexOf(marker), start = src.indexOf(open, at);
    assert.ok(at >= 0 && start >= 0, `could not find ${marker}`);
    let depth = 0;
    for (let i = start; i < src.length; i++) {
        if (src[i] === '"') { STRING.lastIndex = i; const m = STRING.exec(src); if (m && m.index === i) i += m[0].length - 1; continue; }
        if (src[i] === open) depth++;
        else if (src[i] === close && --depth === 0) return src.slice(start, i + 1);
    }
    throw new Error(`unclosed block for ${marker}`);
}

// ── every key the interface can ask for ──
const keys = new Map();                    // key -> where it comes from
const ownNames = new Set(["English", "Español", "Deutsch"]);     // a language is listed under its own name
function add(where, list, atLeast = 1) {
    assert.ok(list.length >= atLeast, `${where}: expected at least ${atLeast} texts, found ${list.length} (has the source moved?)`);
    for (const k of list) if (/^[^#]*[a-z]/i.test(k) && !ownNames.has(k) && !keys.has(k)) keys.set(k, where);
}
const strings = (s) => (s.match(STRING) || []).map(literal);
const named = (p, re, atLeast) => add(p, [...read(p).matchAll(re)].map((m) => literal(m[1])), atLeast);

for (const dir of ["MacShell", "MacLock", "MacGreeter", "MacInstaller", "shared"])
    for (const f of readdirSync(new URL(dir, repo), { recursive: true })) {
        const p = `${dir}/${f}`;
        if (!/\.(qml|js)$/.test(f) || p.includes("/lang/") || (dir !== "shared" && f.startsWith("shared")) || p === "shared/I18n.js") continue;
        const src = read(p);
        for (const m of src.matchAll(/I18n\.tr\(/g)) {
            // the argument may be one text or a choice between several: tr(on ? "Files" : "Actions")
            const arg = bracketed(src.slice(m.index), "I18n.tr", "(", ")").slice(1, -1)
                .replace(/[!=]==?\s*"(?:[^"\\]|\\.)*"/g, "").replace(/\["[^"]*"\]/g, "");
            if (/"\s*\+/.test(arg)) continue;            // built from parts, listed below
            add(p, strings(arg), 0);
        }
        // segmented controls translate their labels themselves
        if (/^MacShell\/(SettingsPane|ClockApp|MacHub)/.test(p))
            for (const m of src.matchAll(/model: (\[(?:"[^"]*"(?:, )?)+\])/g))
                add(p, literal(m[1]).filter((s) => /[a-z]{2}/i.test(s)), 0);
    }
const nav = evalLib("MacShell/SettingsNav.js", "INDEX");
add("MacShell/SettingsNav.js", nav.flatMap((e) => [e.t, e.s || ""]), 250);
const dock = qmlSource("MacDock.qml");
const settingsPanes = literal(bracketed(dock, "readonly property var settingsPanes:", "[", "]"));
add("MacShell/MacDock.qml settingsPanes", settingsPanes.map((p) => p.name), 25);
for (const list of ["accentChoices", "tintChoices"])
    add(`MacShell/MacDock.qml ${list}`, literal(bracketed(dock, `readonly property var ${list}:`, "[", "]")).map((c) => c.name), 8);
named("MacShell/FocusModes.js", /\bname: ("[^"]*")/g, 5);
named("MacShell/Ecosystem.js", /\bname: ("[^"]*"),\s*color:/g, 7);
named("MacShell/MacWidgets.qml", /\{ t: ("[^"]*"), k: /g, 20);
named("MacShell/OsdKinds.js", /(?:return|\?|:) ("[A-Z][a-z]+ [^"]*")/g, 5);
add("MacShell/Desktop.qml menu", [...bracketed(read("MacShell/Desktop.qml"), "function buildModel(it)", "{", "}")
    .matchAll(/\{ t: ("[A-Z][^"]*")/g)].map((m) => literal(m[1])).concat("Date", "Kind"), 15);
named("MacShell/MacBarGlobalMenuBackend.qml", /barCtx\.m(?:i|c|chk)\(("[^"]*"),/g, 60);
add("MacShell/MacBarGlobalMenuBackend.qml choices", [...read("MacShell/MacBarGlobalMenuBackend.qml")
    .matchAll(/barCtx\.mi\([^"\n]*\? ("[^"]*") : ("[^"]*"),/g)].flatMap((m) => [literal(m[1]), literal(m[2])]), 8);
const bar = read("MacShell/MacBar.qml");
add("MacShell/MacBar.qml app categories", [...strings(bracketed(bar, "readonly property var catOrder:", "[", "]")), "Suggestions"], 9);
named("MacShell/MacBarSpotlightBackend.qml", /\[\{ name: ("Top Hits"), apps:/g, 1);
add("MacShell/DockLogic.js", [...read("MacShell/DockLogic.js").matchAll(/labels: (\["[^"]*"\])\.concat\([^?]*\? (\["[^"]*"\])/g)].flatMap((m) => [...literal(m[1]), ...literal(m[2])]), 2);
const content = read("MacShell/SpotlightContent.qml");
add("MacShell/SpotlightContent.qml kindLabel", Object.values(literal(bracketed(content, "readonly property var kindLabel:", "(", ")"))), 6);
add("MacShell/SpotlightContent.qml layouts", Object.values(literal("(" + bracketed(content, "var layouts =", "{", "}") + ")")), 9);
add("MacShell/SpotlightContent.qml progress", ["Analysing the active window…", "Reading the selection…", "Thinking…"].map((s) => {
    assert.ok(content.includes(`"${s}"`), `progress text moved: ${s}`);
    return `Shell AI · ${s}`;
}));
add("MacShell/ClockApp.qml", strings(bracketed(read("MacShell/ClockApp.qml"), "var n = [\"Sun\"", "[", "]")), 7);
add("Clock buttons", ["Cancel", "Save", "Snooze", "Stop"]);
named("MacShell/SettingsPaneClockLock.qml", /name: ("[^"]*"),\s*fam:/g, 5);
named("MacShell/SettingsPaneSystem.qml", /\brole: ("[^"]*")/g, 2);
named("MacLock/shell.qml", /\bfail\(("[^"]*")\)/g, 4);
named("MacInstaller/shell.qml", /\bsec: \d, name: ("[^"]*")/g, 8);
named("MacInstaller/shell.qml", /\{ name: ("[^"]*"), about: /g, 5);
named("MacInstaller/shell.qml", /, about: ("[^"]*")/g, 5);
named("MacShell/Spotlight.js", /\btr\(("[^"]*")\)/g, 8);
named("MacShell/Spotlight.js", /^\s*(?:if \(.*\) )?add\("[a-z-]+", ("[^"]*"),/gm, 18);
named("MacShell/MenuBar.js", /\btr\(("[^"]*")\)/g, 6);
const clip = read("MacShell/SpotlightPanel.qml");
for (const head of ["readonly property string emptyTitle:", "readonly property string emptySub:"])
    add("MacShell/SpotlightPanel.qml " + head, strings(clip.slice(clip.indexOf(head)).split(/\n\s*(?:readonly property|Column|Row|Text|Item|function|\/\/)/)[0].replace(/[!=]==?\s*"[^"]*"/g, "")).filter((t) => t !== ""), 3);
const hub = read("MacShell/MacHub.qml");
add("MacShell/MacHub.qml equalizer", literal(bracketed(hub, "barCtx.earbudsState.supportedEq ||", "[", "]")).filter((n) => n !== "Clear"), 5);
add("MacShell/MacHub.qml earbuds", [...hub.matchAll(/shortTag: ("[^"]*"), fullTag: ("[^"]*")/g)].flatMap((m) => [literal(m[1]), literal(m[2])]), 6);
add("MacShell/SystemSettingsPanes.js storage", [...bracketed(read("MacShell/SystemSettingsPanes.js"), "var palette =", "{", "}").matchAll(/(\w+): "#/g)].map((m) => m[1]), 7);

const de = evalLib("shared/lang/de.js", "strings");
const missing = [...keys].filter(([k]) => !(k in de));
if (process.argv.includes("--missing")) {
    for (const [k, where] of missing) console.log(JSON.stringify(k) + "\t" + where);
    console.error(`${missing.length} of ${keys.size} missing`);
    process.exit(0);
}

// ── completeness and shape of the dictionary ──
assert.ok(keys.size > 1300, `only ${keys.size} texts collected`);
assert.deepEqual(missing.map(([k, where]) => `${where}: ${k}`), [], `${missing.length} German texts missing`);
const deSrc = read("shared/lang/de.js");
const written = [...deSrc.matchAll(/^\s*("(?:[^"\\]|\\.)*"):/gm)].map((m) => literal(m[1]));
assert.equal(new Set(written).size, written.length, "duplicate key in de.js: " + written.filter((k, i) => written.indexOf(k) !== i));
for (const [k, v] of Object.entries(de)) {
    assert.ok(typeof v === "string" && v.trim() !== "", `empty value for ${JSON.stringify(k)}`);
    // ("5m ago" becomes "5 Min. her", the only texts that add a space)
    // texts are glued to values, so placeholders and the outer spaces and line breaks have to survive
    assert.deepEqual(v.match(/%\d/g) || [], k.match(/%\d/g) || [], `placeholders differ in ${JSON.stringify(k)}`);
    if (!/^[mhd] ago$/.test(k)) assert.equal(/^\s/.test(v), /^\s/.test(k), `leading space differs in ${JSON.stringify(k)}`);
    assert.equal(/\s$/.test(v), /\s$/.test(k), `trailing space differs in ${JSON.stringify(k)}`);
}

// ── Spotlight ──
const barQml = qmlSource("MacBar.qml", "root."), homeQml = qmlSource("MacBar.qml");
const body = (src, head) => bracketed(src, head, "{", "}").slice(1, -1);
const settingsFn = new Function("q", "limit", "hub", "root", "I18n", body(barQml, "function settingsItems(q, limit)"));
const actionFn = new Function("q", "root", "openSettings", "sh", "I18n", "prefixOnly", body(barQml, "function actionItems(q, prefixOnly)"));
const homeFn = new Function("q", "isScreenshotQuery", "screenshotItems", "recentItems", "recentLoading", "fileQuery", "updateFileSearch",
    "fileItems", "fileSearchPending", "appItems", "conversion", "calcValue", "windowItems", "actionItems", "settingsItems", "Quickshell", "I18n",
    body(homeQml, "function homeItems(q)"));
const german = (s) => (s in de ? de[s] : s), english = (s) => s;

function search(q, tr) {
    const ran = [], note = (name) => (arg) => ran.push(arg === undefined ? name : `${name} ${arg}`);
    const hub = { dock: { settingsEnabled: true, settingsPanes } };
    const root = { hub, darkMode: false, openSettings: note("pane"), lockScreen: note("lock"), sleepMachine: note("sleep"), logOut: note("logout"),
                   sh: note("sh"), setAppearance: note("appearance"), shot: note("shot"), toggleRecording: note("record"),
                   toggleIphoneMirroring: note("mirror") };
    const I18n = { tr };
    const home = homeFn(q, () => false, () => [], () => [], false, "", () => {}, () => [], false, () => [], () => null, () => null, () => [],
        (aq, prefixOnly) => actionFn(aq, root, root.openSettings, root.sh, I18n, prefixOnly),
        (sq, lim) => settingsFn(sq, lim, hub, root, I18n), { execDetached: () => {} }, I18n);
    return home.filter((it) => !it.ask).map((it) => {
        ran.length = 0;
        it.run();
        return { title: it.title, does: ran.join(), confirm: it.confirm === true };
    });
}
const top3 = (q, tr) => search(q, tr).slice(0, 3);
const reboot = "sh systemctl reboot", poweroff = "sh systemctl poweroff";

// term -> what one of the first three rows has to do
const germanTerms = {
    dunkel: "appearance dark", dunkelmodus: "appearance dark", ruhezustand: "sleep", neustart: reboot, herunterfahren: poweroff,
    sperren: "lock", bildschirmfoto: "shot sel", tastatur: "pane keyboard", maus: "pane mouse", drucker: "pane printers",
    netzwerk: "pane network", hintergrund: "pane wallpaper", benachrichtigung: "pane notifications",
    // while still typing, and words people use instead of the label
    bildschirm: "pane displays", bildschirme: "pane displays", bildsch: "pane displays",
    herunterf: poweroff, ausschalten: poweroff, "neu starten": reboot, abmelden: "logout", ton: "pane sound", wlan: "pane wifi",
};
for (const [term, does] of Object.entries(germanTerms))
    assert.ok(top3(term, german).some((r) => r.does === does), `"${term}" does not find "${does}": ${JSON.stringify(top3(term, german))}`);

// "Bildschirm" also starts longer words for other things; on its own it means the display, in both languages
for (const tr of [english, german])
    for (const term of ["bild", "bildsch", "bildschirm", "bildschirme"]) {
        const does = search(term, tr).map((r) => r.does);
        assert.equal(does[0], "pane displays", `Return on "${term}" (${tr.name}): ${does}`);
        if (term !== "bildschirme" && tr === german) assert.ok(does.includes("shot sel"), `"${term}" lost the screenshot: ${does}`);
    }
for (const tr of [english, german])
    for (const [term, first] of [["bildschirmf", "shot sel"], ["bildschirmfoto", "shot sel"], ["bildschirmaufnahme", "record"]])
        assert.equal(search(term, tr)[0].does, first, `Return on "${term}" (${tr.name})`);

// English terms work in both languages and lead to the same first row
const englishTerms = {
    sleep: "sleep", restart: reboot, "shut down": poweroff, "log out": "logout", "lock screen": "lock", dark: "appearance dark", sound: "pane sound",
};
for (const tr of [english, german])
    for (const [term, does] of Object.entries(englishTerms))
        assert.equal((top3(term, tr)[0] || {}).does, does, `"${term}" (${tr.name}) no longer comes first`);

// critical actions ask before they run, whichever word found them
for (const [tr, terms] of [[german, ["neustart", "herunterfahren", "ausschalten", "abmelden", "restart", "shut down", "log out"]],
                           [english, ["restart", "shut down", "log out", "neustart", "herunterfahren"]]])
    for (const term of terms) {
        const hits = search(term, tr).filter((r) => [reboot, poweroff, "logout"].includes(r.does));
        assert.ok(hits.length > 0 && hits.every((r) => r.confirm), `"${term}" (${tr.name}) must keep its confirmation`);
    }

// ── search field of System Settings ──
const navLib = evalLib("MacShell/SettingsNav.js", "{ sidebarModel: sidebarModel }");
const paneHits = (q, tr) => navLib.sidebarModel(settingsPanes, nav, q, tr, 4);
for (const [tr, terms] of [[german, Object.keys(germanTerms).filter((t) => t !== "herunterf").concat("sleep", "lock screen", "dark", "sound")],
                           [english, ["sleep", "lock screen", "dark", "sound"]]])
    for (const term of terms) assert.ok(paneHits(term, tr).length > 0, `settings search finds nothing for "${term}" (${tr.name})`);

console.log(`german ui ok (${keys.size} texts)`);
