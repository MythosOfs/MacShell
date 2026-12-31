// Tests for AI-PERF-002: client-side FastPath for open_app and focus_window + runAction handler parity.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { STRICT_TIMING } from "./strict_timing.mjs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const src = read("MacShell/ShellAiFastPath.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const { parse } = new Function(`${src}\nreturn { parse };`)();

// ── Real runAction() switch handlers from SpotlightContent.qml (read-only check) ──
const qml = read("MacShell/SpotlightContent.qml");
const raStart = qml.indexOf("function runAction(a)");
assert.ok(raStart >= 0, "runAction() must exist in SpotlightContent.qml");
const raTail = qml.slice(raStart + 1);
const raEnd = raTail.search(/\n    function /);
const raBody = raEnd >= 0 ? raTail.slice(0, raEnd) : raTail;
const handlerTools = new Set([...raBody.matchAll(/^\s*case\s+"([a-z_]+)":/gm)].map(m => m[1]));
const EXPECTED_HANDLERS = [
    "set_volume", "adjust_volume", "set_mute", "set_brightness", "adjust_brightness",
    "set_bluetooth", "set_wifi", "set_dnd", "set_appearance", "focus_window", "open_app", "start_timer",
    "close_window", "arrange_window", "switch_workspace", "move_to_workspace", "media_control",
    "open_folder",
];
assert.deepEqual([...handlerTools].sort(), [...EXPECTED_HANDLERS].sort(), "runAction handlers changed");
assert.ok(!handlerTools.has("list_reminders"), "list_reminders has no client-side runAction handler");
assert.ok(!handlerTools.has("search_files"), "search_files has no client-side runAction handler");

// ── Wire schema mirroring tools/shell-ai-tiny/schema.py + shell_ai_core.py ──
const SCHEMA = {
    set_volume: { percent: ["int", 0, 100] },
    set_brightness: { percent: ["int", 1, 100] },
    set_dnd: { on: ["bool"] },
    set_appearance: { mode: ["enum", "dark", "light"] },
    focus_window: { query: ["str", 80] },
    open_app: { name: ["str", 80] },
    search_files: { query: ["str", 80] },
    start_timer: { minutes: ["num", 0.1, 1440], label: ["str?", 60] },
    list_reminders: {},
};

function validate(action) {
    assert.ok(action && typeof action === "object", `action must be an object: ${JSON.stringify(action)}`);
    assert.ok(handlerTools.has(action.tool), `FastPath emitted tool without runAction handler: ${action.tool}`);
    const spec = SCHEMA[action.tool];
    assert.ok(spec, `unknown tool: ${action.tool}`);
    const args = action.args;
    assert.ok(args && typeof args === "object" && !Array.isArray(args), "args must be an object");
    for (const k of Object.keys(args)) assert.ok(k in spec, `unknown arg ${action.tool}.${k}`);
    for (const [k, t] of Object.entries(spec)) {
        const v = args[k];
        if (v === undefined || v === null) {
            assert.ok(t[0].endsWith("?"), `missing required arg ${action.tool}.${k}`);
            continue;
        }
        const kind = t[0].replace(/\?$/, "");
        if (kind === "int" || kind === "num") {
            assert.equal(typeof v, "number");
            assert.ok(Number.isFinite(v) && v >= t[1] && v <= t[2], `${action.tool}.${k} out of range`);
        } else if (kind === "bool") {
            assert.equal(typeof v, "boolean");
        } else if (kind === "enum") {
            assert.ok(t.slice(1).includes(v), `${action.tool}.${k} not in enum`);
        } else {
            assert.equal(typeof v, "string");
            assert.ok(v.length > 0 && v.length <= t[1], `${action.tool}.${k} bad length`);
            assert.ok(!/["\\\x00-\x1f\x7f]/.test(v), `${action.tool}.${k} not GBNF-string clean`);
        }
    }
    // Exact wire line (mirrors shell-ai.gbnf / tools/shell-ai-tiny/wire.py).
    const esc = s => s.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
    switch (action.tool) {
        case "set_volume": return `set_volume percent=${action.args.percent}`;
        case "set_brightness": return `set_brightness percent=${action.args.percent}`;
        case "set_dnd": return `set_dnd on=${action.args.on}`;
        case "set_appearance": return `set_appearance mode=${action.args.mode}`;
        case "focus_window": return `focus_window query="${esc(action.args.query)}"`;
        case "open_app": return `open_app name="${esc(action.args.name)}"`;
        case "search_files": return `search_files query="${esc(action.args.query)}"`;
        case "start_timer": return `start_timer minutes=${action.args.minutes}` + (action.args.label ? `, label="${esc(action.args.label)}"` : "");
        case "list_reminders": return "list_reminders";
    }
}

const WIRE_LINE = /^(?:set_volume percent=(?:[0-9]|[1-9][0-9]|100)|set_brightness percent=(?:[1-9]|[1-9][0-9]|100)|set_dnd on=(?:true|false)|set_appearance mode=(?:dark|light)|focus_window query="(?:[^"\\\x00-\x1f\x7f]|\\["\\])*"|open_app name="(?:[^"\\\x00-\x1f\x7f]|\\["\\])*"|search_files query="(?:[^"\\\x00-\x1f\x7f]|\\["\\])*"|start_timer minutes=[0-9]{1,4}(\.[0-9]{1,3})?(?:, label="(?:[^"\\\x00-\x1f\x7f]|\\["\\])*")?|list_reminders)$/;
function wireOf(q) {
    const a = parse(q);
    assert.ok(a, `expected fast-path hit for: ${q}`);
    const line = validate(a);
    assert.match(line, WIRE_LINE, `wire line violates grammar: ${line}`);
    return line;
}

// ── Golden wire list (client-handled entries from tiny_router.*.wire) ──
assert.equal(wireOf("lautstärke auf 30"), "set_volume percent=30");
assert.equal(wireOf("öffne firefox"), 'open_app name="Firefox"');
assert.equal(wireOf("dark mode an"), "set_appearance mode=dark");
assert.equal(wireOf("fokussiere das terminal"), 'focus_window query="terminal"');
assert.equal(wireOf("mach die helligkeit auf 60"), "set_brightness percent=60");
assert.ok(wireOf("timer 10 minuten für tee").startsWith("start_timer minutes=10"));
assert.equal(parse("was ist die hauptstadt von frankreich"), null);
assert.equal(parse("warum ist der himmel blau"), null);

// list_reminders / search_files MUST NOT short-circuit client-side (no runAction handler);
// they are handled server-side (shell_ai_core.py) so reminders/search actually execute.
const serverSideOnly = [
    "zeig mir die erinnerungen",
    "zeig mir meine erinnerungen",
    "was habe ich mir notiert",
    "liste meine letzten erinnerungen",
    "erinnerungen anzeigen",
    "welche erinnerungen habe ich noch",
    "show my reminders",
    "list reminders",
    "list my reminders",
    "what are my latest reminders",
    "open my reminders list",
    "öffne firefox",
    "suche nach meinen notizen über docker",
    "suche nach docker notizen",
    "find my notes about rust",
    "finde meine rechnung von januar",
    "search my notes for the budget plan",
    "look in my files for the recipe",
];
// (öffne firefox is handled client-side; remove it from the server-only assertion below.)
assert.equal(wireOf("öffne firefox"), 'open_app name="Firefox"');
for (const q of serverSideOnly.filter(x => x !== "öffne firefox")) {
    assert.equal(parse(q), null, `must not client-short-circuit (no runAction handler): ${q}`);
}

// ── Client-handled golden corpus + broad DE/EN coverage ──
const llmOnlyClient = [
    ["öffne firefox", 'open_app name="Firefox"'],
    ["open spotify", 'open_app name="Spotify"'],
    ["starte das terminal", 'open_app name="Terminal"'],
    ["fokussiere firefox", 'focus_window query="firefox"'],
    ["focus discord", 'focus_window query="discord"'],
];
for (const [q, expected] of llmOnlyClient) assert.equal(wireOf(q), expected, `golden client action: ${q}`);

const hits = [
    // open_app
    ["öffne Spotify", "open_app"],
    ["oeffne slack", "open_app"],
    ["starte Visual Studio Code", "open_app"],
    ["öffne den terminal", "open_app"],
    ["öffne das einstellungen fenster", "open_app"],
    ["mach google chrome auf", "open_app"],
    ["mach mal Spotify an", "open_app"],
    ["mach discord an", "open_app"],
    ["open the terminal", "open_app"],
    ["launch visual studio code", "open_app"],
    ["start firefox", "open_app"],
    ["open zoom", "open_app"],
    // focus_window
    ["wechsle zu Firefox", "focus_window"],
    ["wechsel in den browser", "focus_window"],
    ["geh zum Terminal", "focus_window"],
    ["bring slack nach vorne", "focus_window"],
    ["fokussiere das spotify fenster", "focus_window"],
    ["hol das obs studio fenster nach vorn", "focus_window"],
    ["zeig mir das slack fenster", "focus_window"],
    ["mach das thunderbird-fenster aktiv", "focus_window"],
    ["focus mal das slack fenster", "focus_window"],
    ["switch zu terminal", "focus_window"],
    ["switch to the slack window", "focus_window"],
    ["bring chrome to the front", "focus_window"],
    ["jump to visual studio code", "focus_window"],
];
for (const [q, tool] of hits) {
    const a = parse(q);
    assert.ok(a, `expected fast-path hit for: ${q}`);
    assert.equal(a.tool, tool, `wrong tool for: ${q}`);
    wireOf(q);
}

// ── Negative tests: chat/questions/complex/ambiguous MUST go to router (null) ──
const evalRows = read("tools/shell-ai-tiny/eval_set.jsonl").split("\n").filter(l => l.trim()).map(l => JSON.parse(l));
for (const row of evalRows.filter(r => r.category === "chat")) {
    assert.equal(parse(row.input), null, `chat query must not fast-path: ${row.input}`);
}

const negatives = [
    "",
    // Reviewer-reported chat false positives (ASCII as reported + proper umlauts/capitalisation).
    "suche nach einer guten erklaerung fuer docker",
    "suche nach dem wetter morgen",
    "finde den fehler",
    "finde die beste pizzeria",
    "zeig mir das wetter",
    "zeig mir die uhrzeit",
    "suche nach einer guten Erklärung für docker",
    "Suche nach dem Wetter morgen",
    "Finde den Fehler",
    "Finde die beste Pizzeria",
    "Zeig mir das Wetter",
    "Zeig mir die Uhrzeit",
    // Existing conservative constraints
    "Öffne Firefox",
    "Fokussiere Terminal",
    "Suche in meinen Notizen nach Miete",
    "Wie öffne ich Spotify?",
    "Wie fokussiere ich ein Fenster",
    "Was sind meine Erinnerungen",
    "Was ist Dark Mode?",
    "Kannst du Spotify öffnen",
    "Kannst du in meinen Notizen nach Miete suchen",
    "Wo finde ich meine Rechnung",
    "Warum zeigt mir Spotify keine Erinnerungen",
    "Erkläre mir wie ich Firefox öffne",
    "erkläre mir kurz was ein deadlock ist",
    "Zeig mir was das Wetter morgen macht",
    "zeig mir was das wetter morgen macht",
    "zeig mir eine liste von restaurants",
    "zeig mir wie man ein ei kocht",
    "zeig mir intellij idea",
    "zeig mir das wetter fenster",
    "öffne das",
    "open it",
    "open the door",
    "open spotify und schalte bluetooth aus",
    "fokussiere firefox, dann dark mode an",
    "öffne firefox oder starte terminal",
    "suche nach docker und schalte den ton aus",
    "suche nach einer Erklärung, was Docker ist",
    "search the web for cats",
    "search for a good pizza recipe",
    "look at the stars",
    "find the best pizza",
    "finde heraus warum der Drucker nicht geht",
    "starte mal einen screensaver",
    "starte einen download von ubuntu",
    "installiere blender",
    "schließe alles",
    "Mach das Licht an",
    "mach das Licht an",
    "öffne Spotify?",
    "zeig mir meine erinnerungen?",
    "list reminders bitte?",
    "what are my reminders?",
    "fokussiere firefox und öffne spotify",
    // Backslash / DEL control-character filtering
    "öffne firefox\\",
    "fokussiere terminal\x7f",
    "open spotify\x7f",
    "öffne foo\\bar",
    "focus term\\inal",
    "zeig mir das slack fenster\x7f",
];
for (const q of negatives) {
    assert.equal(parse(q), null, `expected LLM fallback (null) for: ${JSON.stringify(q)}`);
}

// ── Latenz-Benchmark: Median µs/call, >10.000× vs. warmem Router (206 ms) ──
const corpus = [
    ...llmOnlyClient.map(x => x[0]),
    ...hits.map(x => x[0]),
    ...negatives.filter(Boolean),
];
for (let i = 0; i < 200; i++) for (const q of corpus) parse(q);
const samples = [];
for (let r = 0; r < 400; r++) {
    const t0 = process.hrtime.bigint();
    for (const q of corpus) parse(q);
    samples.push(Number(process.hrtime.bigint() - t0) / 1000 / corpus.length);
}
samples.sort((a, b) => a - b);
const medianUs = samples[Math.floor(samples.length / 2)];
const p95Us = samples[Math.floor(samples.length * 0.95)];
const routerWarmUs = 206000; // 206 ms conservative warm-router floor from AI-PERF-002
const speedup = routerWarmUs / medianUs;
assert.ok(medianUs < 500, `median ${medianUs.toFixed(3)} µs stalled`);
if (STRICT_TIMING) {
    assert.ok(medianUs < 20.6, `median ${medianUs.toFixed(3)} µs must be < 20.6 µs for >10,000x`);
    assert.ok(speedup > 10000, `speedup ${speedup.toFixed(0)}x must exceed 10,000x`);
}

console.log(`ai wave2 fastpath ok: hits=${hits.length + llmOnlyClient.length} neg=${negatives.length} handlers=${handlerTools.size} median=${medianUs.toFixed(3)}µs p95=${p95Us.toFixed(3)}µs speedup=${Math.round(speedup).toLocaleString("en-US")}x`);
