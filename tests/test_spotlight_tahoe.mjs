// Unit tests for Roadmap #4 (Spotlight Tahoe: Full-Text Search, Quick Look Pane, Quick Keys, Knowledge Cards).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}

const SP = loadPragmaLib("MacShell/Spotlight.js", [
    "FALLBACK_RATES_USD", "parseCurrencyQuery", "parseDurationMs", "parseQuickAction",
    "fileKindFromPath", "isPicture", "parseSearchJson", "parseDictionaryJson"
]);

// Currency conversion
const fx1 = SP.parseCurrencyQuery("100 USD to EUR", { USD: 1.0, EUR: 0.90 });
assert.equal(fx1.from, "USD");
assert.equal(fx1.to, "EUR");
assert.equal(fx1.formatted, "90.00 EUR");
assert.equal(fx1.live, true);

const fx2 = SP.parseCurrencyQuery("50€ in $", null);
assert.equal(fx2.from, "EUR");
assert.equal(fx2.to, "USD");
assert.equal(fx2.live, false);
assert.ok(fx2.result > 50);

assert.equal(SP.parseCurrencyQuery("100 USD to USD", null), null);
assert.equal(SP.parseCurrencyQuery("hello world", null), null);

// Quick Keys & Duration parsing
assert.equal(SP.parseDurationMs("5m"), 300000);
assert.equal(SP.parseDurationMs("1h 30m 10s"), 5410000);
assert.equal(SP.parseDurationMs("10"), 600000);

assert.deepEqual(SP.parseQuickAction("t 5m Tea"), { kind: "timer", ms: 300000, label: "Tea" });
assert.deepEqual(SP.parseQuickAction("note Buy oat milk"), { kind: "note", text: "Buy oat milk" });
assert.deepEqual(SP.parseQuickAction("remind Standup at 10"), { kind: "remind", text: "Standup at 10" });
assert.deepEqual(SP.parseQuickAction("focus work"), { kind: "focus", target: "work" });
assert.deepEqual(SP.parseQuickAction("define serendipity"), { kind: "define", word: "serendipity" });
assert.deepEqual(SP.parseQuickAction("weather"), { kind: "weather" });
assert.deepEqual(SP.parseQuickAction("$aapl"), { kind: "stock", symbol: "AAPL" });
assert.deepEqual(SP.parseQuickAction("stock msft"), { kind: "stock", symbol: "MSFT" });

// File kind & size helpers
assert.equal(SP.fileKindFromPath("/tmp/a.png", false), "image");
assert.equal(SP.fileKindFromPath("/tmp/doc.pdf", false), "pdf");
assert.equal(SP.fileKindFromPath("/tmp/main.py", false), "text");
assert.equal(SP.fileKindFromPath("/tmp/dir", true), "dir");
// A text file with an image extension still looks like an image by name; only the header check decides about Image{}.
assert.equal(SP.fileKindFromPath("/tmp/fake.png", false), "image");
assert.equal(SP.isPicture(" 46 41 4b 45 20 50 4e 47 20 74 65 78 74 0a"), false, "text named fake.png is not a picture");
assert.equal(SP.isPicture(" 89 50 4e 47 0d 0a 1a 0a 00 00 00 0d 49 48 44 52"), true, "real png renamed to .txt is a picture");

// Quick Look hands a file to the Image only when it starts like a picture (Qt logs a decode warning for anything else)
const png = " 89 50 4e 47 0d 0a 1a 0a 00 00 00 0d 49 48 44 52\n";
for (const [name, hex, ok] of [
    ["png", png, true], ["jpeg", " ff d8 ff e0 00 10 4a 46", true], ["gif", " 47 49 46 38 39 61", true], ["bmp", " 42 4d 36 00", true],
    ["webp", " 52 49 46 46 24 00 00 00 57 45 42 50 56 50 38 20", true], ["avif", " 00 00 00 20 66 74 79 70 61 76 69 66 00 00 00 00", true],
    ["svg", " 3c 73 76 67", true], ["svg with BOM and blank line", " ef bb bf 0a 3c 3f 78 6d 6c", true], ["svgz", " 1f 8b 08 00", true],
    ["heic", " 00 00 00 18 66 74 79 70 68 65 69 63 00 00 00 00", true], ["svg with a prefix", " 3c 6e 73 30 3a 73 76 67", true],
    ["svg doctype", " 3c 21 44 4f 43 54 59 50 45 20 73 76 67 20 50 55", true],
    ["web page", " 3c 68 74 6d 6c 3e", false], ["web page with doctype", " 3c 21 64 6f 63 74 79 70 65 20 68 74 6d 6c 3e 0a", false],
    ["film", " 00 00 00 20 66 74 79 70 69 73 6f 6d 00 00 02 00", false],
    ["text", " 6e 6f 74 20 61 20 70 69 63 74 75 72 65\n", false], ["wav", " 52 49 46 46 24 00 00 00 57 41 56 45 66 6d 74 20", false],
    ["empty or unreadable", "", false], ["zeros", " 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00", false]
]) assert.equal(SP.isPicture(hex), ok, name);

// Dictionary JSON parsing
const dict = SP.parseDictionaryJson(JSON.stringify([{
    word: "test",
    phonetic: "/tɛst/",
    meanings: [{ partOfSpeech: "noun", definitions: [{ definition: "A procedure to establish quality." }] }]
}]), "test");
assert.equal(dict.word, "test");
assert.equal(dict.defs[0].pos, "noun");

// Wiring checks in MacBar.qml
const bar = ["MacBar", "SpotlightPanel"].map((f) => f === "MacBar" ? qmlSource("MacBar.qml") : readFileSync(new URL(`../MacShell/${f}.qml`, import.meta.url), "utf8")).join("\n");
assert.ok(bar.includes("spotlight-search.py"), "Full-text spotlight-search.py missing");
assert.ok(bar.includes("spPreviewPane"), "Quick Look split preview pane missing");
assert.ok(bar.includes("spotlightActions"), "Custom Spotlight actions setting missing");
assert.ok(bar.includes("Spotlight.parseCalculator") && bar.includes("Spotlight.parseQuickAction"), "Spotlight Knowledge Cards / Quick Keys missing");
const panel = readFileSync(new URL("../MacShell/SpotlightPanel.qml", import.meta.url), "utf8");
assert.match(panel, /Spotlight\.isPicture\(/, "Spotlight preview must validate image headers with Spotlight.isPicture");
assert.match(panel, /\["od", "-An", "-tx1", "-N16", "--", probePath\]/, "Spotlight preview must read image magic bytes, not decode blindly");
assert.match(panel, /readonly property bool isImage: wantsImage && imageHeaderDone && imageHeaderPath === imagePath && imageHeaderOk/,
    "Image{} may only become visible after the image header probe confirmed a picture");
assert.match(panel, /previewData && previewData\.truncated === true/, "Spotlight preview must show the truncated hint");
assert.match(panel, /property int imageGen: 0/, "M4: preview probes must carry a generation token");
assert.match(panel, /spImageHeaderProc\.pendingPath = p/, "M4: header probe must queue a newer path instead of restarting in the same turn");
assert.match(panel, /spImagePreviewProc\.pendingPath = p/, "M4: preview probe must queue a newer path instead of restarting in the same turn");
assert.match(panel, /spPreviewPane\.startImageHeader\(g, p\)/, "M4: queued header probe restarts from onExited");
assert.match(panel, /spPreviewPane\.startImagePreview\(g, p\)/, "M4: queued preview probe restarts from onExited");
assert.doesNotMatch(panel, /\.running = false/, "M4: never stop and restart a Process in the same turn");
assert.doesNotMatch(panel, /spNativePreviewProbe\.loaded/, "FileView probe must use an explicit bool state, not .loaded");
assert.match(panel, /onLoaded: spPreviewPane\.nativePreviewAvailable = true/);
assert.match(panel, /onLoadFailed: spPreviewPane\.nativePreviewAvailable = false/);
assert.match(panel, /spPreviewPane\.nativePreviewAvailable \? \[spPreviewPane\.nativePreviewPath/, "native helper only when FileView onLoaded confirmed it");
assert.match(panel, /id: peekHeaderProc[\s\S]*?\["od", "-An", "-tx1", "-N16", "--", probePath\]/,
    "shotPeek hover preview must read image magic bytes with od before Image{} loads");
assert.match(panel, /function applyPeekHeader\(gen, hex\)[\s\S]*?Spotlight\.isPicture\(hex\)[\s\S]*?src = want/,
    "shotPeek must load the hover image only when the header probe confirmed a picture");
assert.match(panel, /function dismiss\(\) \{[\s\S]*?probeGen\+\+;/, "shotPeek probes carry a generation token");
assert.match(panel, /source: shotPeek\.src !== "" \? FileUrl\.fromPath\(shotPeek\.src\) : ""/,
    "shotPeek Image{} must stay empty until the header check passed");

console.log("ok");
