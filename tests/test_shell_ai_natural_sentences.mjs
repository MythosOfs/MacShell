// Item 2180: natural sentences without "?"/"ask" trigger Shell AI; FastPath fixes; exact app hits stay #1.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const fastSrc = read("MacShell/ShellAiFastPath.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const { parse, isNaturalSentence } = new Function(`${fastSrc}\nreturn { parse, isNaturalSentence };`)();
const searchSrc = read("MacShell/SearchCore.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const SearchCore = new Function(`${searchSrc}\nreturn { buildAppIndex, searchApps };`)();

// ── Die 20 deutschen Alltagssätze aus Item 2178 (ohne ?/ask-Präfix) ──
const SENTENCES = [
    "mach mal leiser",
    "mach bitte nicht stören an",
    "öffne meine downloads",
    "stell bluetooth aus",
    "mach mal dunkler",
    "mach mal heller",
    "such nach der rechnung von gestern",
    "starte mal den browser",
    "mach nen 10 minuten timer",
    "wie spät ist es in tokyo",
    "mach das fenster groß",
    "mach die musik aus",
    "schick mir die rechnung per mail",
    "stell die lautstärke auf 30",
    "mach bitte den dunkelmodus an",
    "öpnne mal firefox",
    "kannst du mal gucken was in meinen downloads liegt",
    "mach kurz pause mit der musik",
    "wie wird das wetter morgen",
    "sei bitte leise",
];
for (const q of SENTENCES) {
    assert.equal(isNaturalSentence(q), true, `natural sentence must trigger Shell AI: ${q}`);
    assert.ok(q.split(/\s+/).length >= 2, "test sentences are multi-word");
}
// "?"/"ask" remain explicit prefixes, not natural-trigger duplicates.
assert.equal(isNaturalSentence("? mach mal leiser"), false);
assert.equal(isNaturalSentence("ask was ist das"), false);
assert.equal(isNaturalSentence("https://example.com/a b"), false);
assert.equal(isNaturalSentence("file rechnung januar"), false);

// ── Deterministic FastPath results for the key sentences ──
const deterministic = [
    ["mach mal leiser", { tool: "adjust_volume", args: { delta: -10 } }],
    ["mach bitte nicht stören an", { tool: "set_dnd", args: { on: true } }],
    ["öffne meine downloads", { tool: "open_folder", args: { name: "downloads" } }],
    ["mach meinen downloads ordner auf", { tool: "open_folder", args: { name: "downloads" } }],
    ["öffne Fotos", { tool: "open_app", args: { name: "Fotos" } }],
    ["stell bluetooth aus", { tool: "set_bluetooth", args: { on: false } }],
    ["mach mal dunkler", { tool: "adjust_brightness", args: { delta: -10 } }],
    ["mach mal heller", { tool: "adjust_brightness", args: { delta: 10 } }],
    ["starte mal den browser", { tool: "open_app", args: { name: "Browser" } }],
    ["mach nen 10 minuten timer", { tool: "start_timer", args: { minutes: 10 } }],
    ["mach das fenster groß", { tool: "arrange_window", args: { layout: "maximize" } }],
    ["mach die musik aus", { tool: "media_control", args: { action: "pause" } }],
    ["mach kurz pause mit der musik", { tool: "media_control", args: { action: "pause" } }],
    ["stell die lautstärke auf 30", { tool: "set_volume", args: { percent: 30 } }],
    ["mach bitte den dunkelmodus an", { tool: "set_appearance", args: { mode: "dark" } }],
    ["sei bitte leise", { tool: "set_volume", args: { percent: 10 } }],
];
for (const [q, expected] of deterministic) {
    assert.deepEqual(parse(q), expected, `fast-path action for: ${q}`);
}
// Relative brightness must never become absolute 10 % brightness; explicit mode stays appearance.
assert.notEqual(parse("mach mal heller")?.tool, "set_brightness");
assert.equal(parse("mach mal dunkler")?.tool, "adjust_brightness");
assert.equal(parse("mach mal dunkelmodus an")?.tool, "set_appearance");

// #18 must never fast-path to an invented timer.
assert.notEqual(parse("mach kurz pause mit der musik")?.tool, "start_timer");
// Model/chat-bound sentences stay null in FastPath (they go to the router/chat).
for (const q of ["such nach der rechnung von gestern", "wie spät ist es in tokyo", "schick mir die rechnung per mail",
                 "öpnne mal firefox", "kannst du mal gucken was in meinen downloads liegt", "wie wird das wetter morgen"]) {
    assert.equal(parse(q), null, `must go to model/router: ${q}`);
}

// ── Named folder search: the client does not hijack it as an app; daemon handles the directory search ──
assert.equal(parse("bilder"), null, "single-word bilder stays normal spotlight search");
for (const q of ["Papierkorb", "Mülleimer", "Trash", "den Papierkorb"])
    assert.equal(parse(q), null, `single-word/search trash stays normal spotlight: ${q}`);
assert.equal(isNaturalSentence("bilder"), false, "single-word bilder must not trigger Shell AI");
assert.deepEqual(parse("öffne bilder"), { tool: "open_folder", args: { name: "pictures" } });
assert.deepEqual(parse("mach bilder auf"), { tool: "open_folder", args: { name: "pictures" } });
for (const q of ["such den ordner projekte", "wo ist der ordner fotos", "öffne den ordner projekte"]) {
    assert.equal(isNaturalSentence(q), true, `folder search must trigger Shell AI: ${q}`);
    assert.equal(parse(q), null, `named folder search must reach the backend: ${q}`);
}

// ── Exact app names keep their app hit at #1; single words are not natural sentences ──
const appIndex = SearchCore.buildAppIndex([
    { id: "firefox", name: "Firefox", genericName: "Web Browser", keywords: ["browser"] },
    { id: "helium", name: "Helium", genericName: "Web Browser", keywords: ["browser"] },
    { id: "kitty", name: "kitty", genericName: "Terminal", keywords: ["terminal"] },
    { id: "settings", name: "Settings", genericName: "System Settings", keywords: ["einstellungen"] },
    { id: "vscode", name: "Visual Studio Code", genericName: "Code Editor", keywords: ["editor"] },
]);
for (const name of ["firefox", "helium", "kitty", "settings"]) {
    assert.equal(isNaturalSentence(name), false, `exact single-word app search stays normal search: ${name}`);
    const hits = SearchCore.searchApps(appIndex, name, {});
    assert.ok(hits.length > 0, `app hit exists for ${name}`);
    assert.equal(hits[0].name.toLowerCase(), name, `app hit stays #1 for ${name}`);
}
// Multi-word exact app name is still ranked #1 (backend keeps it before the Shell AI row).
assert.equal(isNaturalSentence("visual studio code"), true);
assert.equal(SearchCore.searchApps(appIndex, "visual studio code", {})[0].name, "Visual Studio Code");

// ── QML wiring: natural trigger, prewarm, folder tool, UX text, visible error feedback ──
const spot = read("MacShell/SpotlightContent.qml");
const backend = read("MacShell/MacBarSpotlightBackend.qml");
assert.ok(spot.includes("!sc.isExplicitAsk(s)"), "semanticWanted must keep semantic search for natural sentences");
for (const needle of [
    "FastPath.isNaturalSentence(q)", "function isNaturalAsk", "function isExplicitAsk",
    "case \"open_folder\":", "case \"adjust_volume\":", "case \"adjust_brightness\":",
    "No tool for that", "That action could not run", "Shell AI could not answer", "msg.openFolder",
]) assert.ok(spot.includes(needle), `SpotlightContent.qml missing: ${needle}`);
for (const needle of ["naturalAsk", "Web · Return to open", "isNaturalAsk"]) {
    assert.ok(backend.includes(needle), `MacBarSpotlightBackend.qml missing: ${needle}`);
}
assert.ok(read("MacShell/SpotlightPanel.qml").includes("Search, or just type a sentence"), "placeholder must not say Search or Ask");
assert.ok(read("MacShell/SettingsPaneMenuBar.qml").includes("Type a normal sentence in Spotlight"), "settings text must explain natural sentences");

// ── Behavioural homeItems() flow: natural sentences are additive (Quick Keys/app hits stay, web row stays) ──
function extractFn(src, name) {
    const i = src.indexOf(`function ${name}(`);
    assert.ok(i >= 0, `missing function ${name}`);
    const j = src.indexOf("{", i);
    let depth = 0;
    for (let k = j; k < src.length; k++) {
        if (src[k] === "{") depth++;
        else if (src[k] === "}" && --depth === 0) return src.slice(i, k + 1);
    }
    throw new Error(`unterminated ${name}`);
}
const spotlightJs = read("MacShell/Spotlight.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const SP = new Function(`${spotlightJs}\nreturn { parseCalculator, parseQuickAction, parseQuicklink, findSnippet, parseDurationMs, evalMath };`)();
function homeRows(q, apps = []) {
    let lookedUp = "";
    const barCtx = {
        isScreenshotQuery: () => false,
        spotContent: { isExplicitAsk: () => false, isNaturalAsk: isNaturalSentence, askItems: x => [{ title: "Shell AI: " + x, ai: true }], items: () => [] },
        appItems: () => apps, fxRates: null, spotlightQuicklinks: [], spotlightSnippets: [],
        hub: { addQuickNote: () => {} }, fileSearchUseClient: false, lookupWord: w => { lookedUp = w; },
        actionItems: () => [], windowItems: () => [], settingsItems: () => [], recentItems: () => [], fileItems: () => [],
    };
    const scope = {
        barCtx, I18n: { tr: t => t }, Quickshell: { execDetached: () => {} }, Spotlight: SP,
        Qt: { locale: () => ({ decimalPoint: "." }) }, console,
        actionItems: () => [], windowItems: () => [], settingsItems: () => [], recentItems: () => [], fileItems: () => [],
    };
    scope.sc = barCtx.spotContent;
    scope.webAskRow = new Function("scope", `with (scope) { return (${extractFn(backend, "webAskRow")}); }`)(scope);
    const homeItems = new Function("scope", `with (scope) { return (${extractFn(backend, "homeItems")}); }`)(scope);
    const homeQueryEffects = new Function("scope", `with (scope) { return (${extractFn(backend, "homeQueryEffects")}); }`)(scope);
    return { rows: homeItems(q), homeQueryEffects, lookedUp: () => lookedUp };
}
{
    // Quick Key "note …" keeps row #1; Shell AI and web stay reachable.
    const { rows } = homeRows("note buy milk");
    assert.equal(rows[0].title, "Add Note: buy milk", "Quick Key note must stay #1");
    assert.ok(rows.some(r => r.ai), "Shell AI row must be offered");
    assert.ok(rows[rows.length - 1].title.startsWith("Ask “"), "web row must remain the last row");
}
{
    // Natural sentence without exact hits: Shell AI first, web row last.
    const { rows } = homeRows("mach mal leiser");
    assert.match(rows[0].title, /^Shell AI: mach mal leiser/, "natural sentence offers Shell AI first");
    assert.ok(rows[rows.length - 1].title.startsWith("Ask “"), "web row reachable");
}
{
    // Existing app hit stays #1, Shell AI is appended, web remains last.
    const { rows } = homeRows("visual studio", [{ title: "Visual Studio Code" }]);
    assert.equal(rows[0].title, "Visual Studio Code", "app hit stays #1");
    assert.ok(rows.some(r => r.ai), "Shell AI row additive");
    assert.ok(rows[rows.length - 1].title.startsWith("Ask “"), "web row last");
}
{
    // While SpotlightContent is still a loading stub (only isAsk, no isExplicitAsk/isNaturalAsk), homeItems must not throw.
    const backendStub = backend;
    const barCtx = {
        isScreenshotQuery: () => false,
        spotContent: { isAsk: () => false, askItems: () => [], items: () => [] },
        appItems: () => [], fxRates: null, spotlightQuicklinks: [], spotlightSnippets: [],
        actionItems: () => [], windowItems: () => [], settingsItems: () => [],
    };
    const scope = {
        barCtx, I18n: { tr: t => t }, Quickshell: { execDetached: () => {} }, Spotlight: SP,
        Qt: { locale: () => ({ decimalPoint: "." }) }, console,
        actionItems: () => [], windowItems: () => [], settingsItems: () => [], recentItems: () => [], fileItems: () => [],
    };
    scope.webAskRow = new Function("scope", `with (scope) { return (${extractFn(backendStub, "webAskRow")}); }`)(scope);
    const homeItems = new Function("scope", `with (scope) { return (${extractFn(backendStub, "homeItems")}); }`)(scope);
    assert.doesNotThrow(() => homeItems("firefox"));
    assert.ok(homeItems("firefox").some(r => r.title.startsWith("Ask “")), "normal search stays usable while SpotlightContent loads");
}
{
    // Dictionary side effect still runs for natural sentences, explicit "?" still skips it.
    const natural = homeRows("define photosynthesis");
    natural.homeQueryEffects("define photosynthesis");
    assert.equal(natural.lookedUp(), "photosynthesis");
    const explicit = homeRows("? define photosynthesis");
    explicit.homeQueryEffects("? define photosynthesis");
    assert.equal(explicit.lookedUp(), "");
}

console.log("shell ai natural sentences ok");
