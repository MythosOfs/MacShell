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

// ── literal notify-send texts ──
// User-visible notify-send titles/messages must come from I18n.tr or shell argv vars, not literal strings.
// Only pre-existing lines in files touched by active Chief branches (EcosystemApps, MacDock, MacBar) are allowlisted;
// the allowlist is exact, and all other notify-send calls (including MacBarScreenshotBackend.qml) must be translated.
const notifyBaseline = {
    "MacShell/EcosystemApps.qml": [
        "\"notify-send 'AirDrop / Continuity' \\\"$2\\\"\", \"sh\", p, I18n.tr(\"Install LocalSend or pair a device in KDE Connect\")]);",
        "if (id === \"localsend\") Quickshell.execDetached([\"sh\", \"-c\", \"command -v localsend >/dev/null 2>&1 && exec localsend || command -v localsend_app >/dev/null 2>&1 && exec localsend_app || notify-send 'AirDrop' 'Install LocalSend for nearby file drops'\"]);",
        "else if (id === \"scrcpy\") Quickshell.execDetached([\"sh\", \"-c\", \"command -v scrcpy >/dev/null 2>&1 && exec scrcpy --turn-screen-off || notify-send 'Phone Mirroring' 'Install scrcpy to mirror your phone'\"]);",
        "Quickshell.execDetached([\"notify-send\", \"-a\", \"macbar\", \"Time Machine\", I18n.tr(\"Restored to \") + shown]);"
    ],
    "MacShell/MacDock.qml": [
        "\"notify-send 'MacShell' 'No terminal emulator found for the sudo command' 2>/dev/null || true\",",
    ],
    "MacShell/MacBar.qml": [
        "Quickshell.execDetached([\"sh\", \"-c\", \"run=\\\"${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}\\\"; rm -f \\\"$run/macbar-recorder.pid\\\"; if [ -s \\\"$1\\\" ]; then w=$(grep -m1 -e 'recording without' -e 'microphone only' \\\"$run/macbar-recorder.log\\\" 2>/dev/null); notify-send -a macbar 'Screen Recording Saved' \\\"$1${w:+ ($w)}\\\"; \"",
        "+ \"elif ! command -v wf-recorder >/dev/null 2>&1; then notify-send -a macbar 'Screen Recording Failed' 'wf-recorder is not installed'; \"",
        "+ \"else notify-send -a macbar 'Screen Recording Failed' \\\"$(grep -v '^\\\\s*$' \\\"$run/macbar-recorder.log\\\" 2>/dev/null | tail -n 2)\\\"; fi\", \"sh\", finishedFile]);"
    ]
};
const notifyProperNouns = new Set(["AirDrop"]);
function notifySplitArgs(text) {
    const out = [];
    let start = 0, depth = 0, quote = "";
    for (let i = 0; i < text.length; i++) {
        const c = text[i];
        if (quote) { if (c === "\\") i++; else if (c === quote) quote = ""; continue; }
        if (c === '"' || c === "'" || c === "`") { quote = c; continue; }
        if (c === "(" || c === "[" || c === "{") depth++;
        else if (c === ")" || c === "]" || c === "}") depth--;
        else if (c === "," && depth === 0) { out.push(text.slice(start, i)); start = i + 1; }
    }
    out.push(text.slice(start));
    return out;
}
function notifyArrayAt(src, start) {
    let depth = 0, quote = "";
    for (let i = start; i < src.length; i++) {
        const c = src[i];
        if (quote) { if (c === "\\") i++; else if (c === quote) quote = ""; continue; }
        if (c === '"' || c === "'" || c === "`") { quote = c; continue; }
        if (c === "[") depth++;
        else if (c === "]" && --depth === 0) return src.slice(start, i + 1);
    }
    throw new Error("unclosed notify-send array");
}
function notifyMaskCalls(text) {
    let out = "", i = 0;
    while (i < text.length) {
        let marker = "";
        if (text.startsWith("I18n.tr(", i)) marker = "I18n.tr(";
        else if (text[i] === "t" && text[i + 1] === "(" && !/[A-Za-z0-9_$]/.test(text[i - 1] || "")) marker = "t(";
        if (!marker) { out += text[i++]; continue; }
        const open = i + marker.length - 1;
        let depth = 0, quote = "", j = open;
        for (; j < text.length; j++) {
            const c = text[j];
            if (quote) { if (c === "\\") j++; else if (c === quote) quote = ""; continue; }
            if (c === '"' || c === "'" || c === "`") { quote = c; continue; }
            if (c === "(") depth++;
            else if (c === ")" && --depth === 0) { j++; break; }
        }
        out += "@@@";
        i = j;
    }
    return out;
}
function notifyJsStrings(text) {
    const out = [];
    for (let i = 0; i < text.length; i++) {
        const c = text[i];
        if (c === "/" && text[i + 1] === "/") { while (i < text.length && text[i] !== "\n") i++; continue; }
        if (c !== '"' && c !== "'" && c !== "`") continue;
        const start = i, quote = c;
        i++;
        for (; i < text.length; i++) {
            if (text[i] === "\\") { i++; continue; }
            if (text[i] === quote) break;
        }
        const raw = text.slice(start, i + 1);
        let value = raw;
        try { value = new Function(`return ${raw};`)(); } catch (e) { value = raw.slice(1, -1); }
        out.push({ start, end: i + 1, raw, value: String(value) });
    }
    return out;
}
function notifyLiteralHasText(s) {
    return /[A-Za-zÄÖÜäöüß]/.test(s) && !notifyProperNouns.has(s);
}
function notifyCheckExpression(expr, where) {
    let text = notifyMaskCalls(expr);
    text = text.replace(/(===?|!==?)\s*(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)/g, "$1 @@@");
    text = text.replace(/["'](?:\$(?:\{[^}]*\}|\([^)]*\)|[0-9]+|[@*#?]|[A-Za-z_][A-Za-z0-9_]*))["']/g, "@@@");
    text = text.replace(/\$(?:\{[^}]*\}|\([^)]*\)|[0-9]+|[@*#?]|[A-Za-z_][A-Za-z0-9_]*)/g, "@@@");
    for (const tok of notifyJsStrings(text)) {
        if (!notifyLiteralHasText(tok.value)) continue;
        return `${where}: untranslated notify-send literal: ${tok.raw}`;
    }
    return null;
}
function notifyShellTokens(tail) {
    const tokens = [];
    let i = 0;
    while (i < tail.length) {
        while (i < tail.length && /\s/.test(tail[i])) i++;
        if (i >= tail.length) break;
        const c = tail[i];
        if (c === ";" || c === "|" || c === "&" || c === ")" || c === "\n") break;
        if (c === "(") { i++; continue; }
        let raw = "", value = "", quote = "";
        while (i < tail.length) {
            const ch = tail[i];
            if (quote) {
                if (ch === "\\" && quote === '"' && i + 1 < tail.length) { raw += ch + tail[i + 1]; value += tail[i + 1]; i += 2; continue; }
                if (ch === quote) { quote = ""; raw += ch; i++; continue; }
                raw += ch; value += ch; i++; continue;
            }
            if (ch === "'" || ch === '"') { quote = ch; raw += ch; i++; continue; }
            if (ch === "\\" && i + 1 < tail.length) { raw += ch + tail[i + 1]; value += tail[i + 1]; i += 2; continue; }
            if (/\s/.test(ch)) break;
            if (ch === ";" || ch === "|" || ch === "&" || ch === ")" || ch === "(") break;
            raw += ch; value += ch; i++;
        }
        if (raw) tokens.push({ raw, value });
        if (i < tail.length && (tail[i] === ";" || tail[i] === "|" || tail[i] === "&" || tail[i] === ")")) break;
        if (i < tail.length && tail[i] === "(") i++;
    }
    return tokens;
}
function notifyShellSafe(value) {
    if (!notifyLiteralHasText(value)) return true;
    const rest = value.replace(/@@@/g, "").replace(/\$(?:\{[^}]*\}|\([^)]*\)|[0-9]+|[@*#?]|[A-Za-z_][A-Za-z0-9_]*)/g, "");
    return !notifyLiteralHasText(rest);
}
function notifyCheckShellCall(shellText, where) {
    let idx = 0;
    while ((idx = shellText.indexOf("notify-send", idx)) >= 0) {
        const tail = shellText.slice(idx + "notify-send".length);
        const tokens = notifyShellTokens(tail);
        let skipNext = false;
        for (const tok of tokens) {
            if (skipNext) { skipNext = false; continue; }
            if (/^\d*[<>]/.test(tok.raw)) continue;
            if (/^-[A-Za-z]$/.test(tok.value) || /^--[A-Za-z]/.test(tok.value)) {
                if (/^(?:-a|-i|-u|-t|-c|-h|--app-name|--icon|--urgency|--expire-time|--category|--hint)$/.test(tok.value)) skipNext = true;
                continue;
            }
            if (!notifyShellSafe(tok.value)) return `${where}: untranslated notify-send literal: ${tok.raw}`;
        }
        idx += "notify-send".length;
    }
    return null;
}
function notifyFindings(src, file) {
    const findings = [], lines = src.split("\n"), arrayRanges = [];
    for (const m of src.matchAll(/\[\s*(['"`])notify-send\1/g)) {
        const start = m.index, arr = notifyArrayAt(src, start), end = start + arr.length;
        arrayRanges.push([start, end]);
        const line = src.slice(0, start).split("\n").length;
        const arrEndLine = line + arr.split("\n").length - 1;
        const args = notifySplitArgs(arr.slice(1, -1));
        let flagValue = false;
        for (let k = 1; k < args.length; k++) {
            const raw = args[k].trim();
            if (!raw) continue;
            if (flagValue) { flagValue = false; continue; }
            let litVal = null;
            if (/^("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)$/.test(raw)) {
                try { litVal = String(new Function(`return ${raw};`)()); } catch (e) { }
            }
            const flag = litVal !== null ? litVal : raw;
            if (/^-[A-Za-z]$/.test(flag)) {
                if (/^(?:-a|-i|-u|-t|-c|-h)$/.test(flag)) flagValue = true;
                continue;
            }
            const err = notifyCheckExpression(raw, `${file}:${line}`);
            if (err) findings.push({ line, lines: Array.from({ length: arrEndLine - line + 1 }, (_, i) => line + i), msg: err });
        }
    }
    const inArray = (at) => arrayRanges.some(([a, b]) => at >= a && at < b);
    for (const m of src.matchAll(/\bnotify-send\b/g)) {
        if (inArray(m.index)) continue;
        const line = src.slice(0, m.index).split("\n").length;
        const lineText = lines[line - 1];
        if (lineText.trim().startsWith("//") || lineText.includes("systemNotifApps")) continue;
        let endLine = line;
        while (endLine < lines.length) {
            const last = lines[endLine - 1].trimEnd(), next = lines[endLine].trimStart();
            if (last.endsWith("+") || next.startsWith("+")) endLine++;
            else break;
        }
        const windowRaw = lines.slice(line - 1, endLine).join("\n");
        const masked = notifyMaskCalls(windowRaw);
        const toks = notifyJsStrings(masked);
        const tok = toks.find((t) => t.value.includes("notify-send"));
        const involved = Array.from({ length: endLine - line + 1 }, (_, i) => line + i);
        if (!tok) {
            const err = notifyCheckShellCall(masked.slice(masked.indexOf("notify-send")), `${file}:${line}`);
            if (err) findings.push({ line, lines: involved, msg: err });
            continue;
        }
        let shellText = tok.value, cur = tok;
        for (let ti = toks.indexOf(tok) + 1; ti < toks.length; ti++) {
            if (shellText.slice(shellText.indexOf("notify-send")).includes(";")) break;
            const next = toks[ti], gap = masked.slice(cur.end, next.start);
            if (!/^[\s+@]*$/.test(gap)) break;
            if (gap.includes("@@@")) shellText += "@@@";
            shellText += next.value;
            cur = next;
        }
        const err = notifyCheckShellCall(shellText, `${file}:${line}`);
        if (err) findings.push({ line, lines: involved, msg: err });
    }
    return findings;
}
const notifyDirs = ["MacShell", "MacLock", "MacGreeter", "shared"];
const notifyFiles = [];
for (const dir of notifyDirs) {
    const walk = (rel) => {
        for (const entry of readdirSync(new URL(rel, repo), { withFileTypes: true })) {
            const p = `${rel}/${entry.name}`;
            if (entry.isDirectory()) { if (!p.includes("/lang/")) walk(p); }
            else if (entry.name.endsWith(".qml")) notifyFiles.push(p);
        }
    };
    walk(dir);
}
notifyFiles.push("MacInstaller/shell.qml");
for (const file of notifyFiles) {
    const lines = read(file).split("\n");
    const expected = notifyBaseline[file] || [];
    const baseNums = new Set();
    for (const t of expected) {
        const nums = lines.map((l, i) => l.trim() === t ? i + 1 : 0).filter(Boolean);
        assert.equal(nums.length, 1, `${file}: allowlisted notify-send line must appear exactly once: ${t}`);
        baseNums.add(nums[0]);
    }
    const hitBase = new Set();
    for (const f of notifyFindings(read(file), file)) {
        const involved = f.lines && f.lines.length ? f.lines : [f.line];
        if (involved.every((ln) => baseNums.has(ln))) {
            for (const ln of involved) hitBase.add(ln);
            continue;
        }
        assert.fail(f.msg);
    }
    for (const ln of baseNums) assert.ok(hitBase.has(ln), `${file}:${ln}: stale notify-send allowlist line`);
}

// Deterministic self-tests for the notify-send guard: every bypass pattern must be reported.
const notifyBypasses = {
    mixed_tr_shell: `Quickshell.execDetached(["sh", "-c", "notify-send 'Literal Title' \\"$1\\"", "sh", I18n.tr("Translated body")]);`,
    single_quoted_array: `Quickshell.execDetached(['notify-send', 'Literal Title', 'Literal Body']);`,
    multiline_array: `Quickshell.execDetached([\n  "notify-send",\n  "Literal Title",\n  "Literal Body"\n]);`,
    ternary_array: `Quickshell.execDetached(["notify-send", ok ? "Untranslated A" : "Untranslated B", I18n.tr("Body")]);`,
    concat_after_tr: `Quickshell.execDetached(["notify-send", I18n.tr("Title") + " untranslated suffix", I18n.tr("Body")]);`,
    template_array: `Quickshell.execDetached(["notify-send", \`Untranslated Title\`, I18n.tr("Body")]);`,
    multiline_shell: `Quickshell.execDetached(["sh", "-c", "notify-send -a macbar "\n    + "'Title' 'Body'"]);`,
    unquoted_shell: `Quickshell.execDetached(["sh", "-c", "notify-send Error Failed"]);`,
};
for (const [name, src] of Object.entries(notifyBypasses)) {
    assert.ok(notifyFindings(src, `selftest/${name}.qml`).length > 0, `notify-send guard missed bypass: ${name}`);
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
