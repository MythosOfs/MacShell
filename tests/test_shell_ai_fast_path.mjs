// Tests for MacShell/ShellAiFastPath.js (deterministic <1 ms fast-path) and SpotlightContent/MacBar wiring.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const src = read("MacShell/ShellAiFastPath.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const { parse } = new Function(`${src}\nreturn { parse };`)();

// ── Unambiguous fast-path hits (DE + EN) ──
const hits = [
    ["Lautstärke auf 40%", { tool: "set_volume", args: { percent: 40 } }],
    ["Stell die Lautstärke auf 0", { tool: "set_volume", args: { percent: 0 } }],
    ["set volume to 85%", { tool: "set_volume", args: { percent: 85 } }],
    ["volume 100", { tool: "set_volume", args: { percent: 100 } }],
    ["bitte lautstärke auf 25 prozent", { tool: "set_volume", args: { percent: 25 } }],

    ["Mach lauter", { tool: "adjust_volume", args: { delta: 10 } }],
    ["etwas leiser", { tool: "adjust_volume", args: { delta: -10 } }],
    ["turn volume up", { tool: "adjust_volume", args: { delta: 10 } }],
    ["volume down", { tool: "adjust_volume", args: { delta: -10 } }],
    ["mach die lautstärke leiser", { tool: "adjust_volume", args: { delta: -10 } }],
    ["mach die lautstärke lauter", { tool: "adjust_volume", args: { delta: 10 } }],
    ["dreh den ton runter", { tool: "adjust_volume", args: { delta: -10 } }],
    ["mach den ton hoch", { tool: "adjust_volume", args: { delta: 10 } }],

    ["stumm", { tool: "set_mute", args: { muted: true } }],
    ["ton aus", { tool: "set_mute", args: { muted: true } }],
    ["mute", { tool: "set_mute", args: { muted: true } }],
    ["unmute", { tool: "set_mute", args: { muted: false } }],
    ["ton an", { tool: "set_mute", args: { muted: false } }],

    ["Helligkeit auf 70%", { tool: "set_brightness", args: { percent: 70 } }],
    ["set screen brightness to 30", { tool: "set_brightness", args: { percent: 30 } }],
    ["mach heller", { tool: "adjust_brightness", args: { delta: 10 } }],
    ["dunkler", { tool: "adjust_brightness", args: { delta: -10 } }],
    ["brightness down", { tool: "adjust_brightness", args: { delta: -10 } }],
    ["mach die helligkeit dunkler", { tool: "adjust_brightness", args: { delta: -10 } }],
    ["mach die helligkeit heller", { tool: "adjust_brightness", args: { delta: 10 } }],
    ["mach die helligkeit runter", { tool: "adjust_brightness", args: { delta: -10 } }],
    ["mach die helligkeit hoch", { tool: "adjust_brightness", args: { delta: 10 } }],
    ["mach den bildschirm dunkler", { tool: "adjust_brightness", args: { delta: -10 } }],

    ["dark mode", { tool: "set_appearance", args: { mode: "dark" } }],
    ["Dunkelmodus an", { tool: "set_appearance", args: { mode: "dark" } }],
    ["wechsle zu dark mode", { tool: "set_appearance", args: { mode: "dark" } }],
    ["dark mode aus", { tool: "set_appearance", args: { mode: "light" } }],
    ["light mode", { tool: "set_appearance", args: { mode: "light" } }],
    ["heller modus", { tool: "set_appearance", args: { mode: "light" } }],
    ["disable dark mode", { tool: "set_appearance", args: { mode: "light" } }],

    ["Nicht stören an", { tool: "set_dnd", args: { on: true } }],
    ["dnd off", { tool: "set_dnd", args: { on: false } }],
    ["turn on do not disturb", { tool: "set_dnd", args: { on: true } }],
    ["deaktiviere nicht stören", { tool: "set_dnd", args: { on: false } }],

    ["Bluetooth an", { tool: "set_bluetooth", args: { on: true } }],
    ["schalte bluetooth aus", { tool: "set_bluetooth", args: { on: false } }],
    ["turn on bluetooth", { tool: "set_bluetooth", args: { on: true } }],
    ["bt off", { tool: "set_bluetooth", args: { on: false } }],

    ["WLAN aus", { tool: "set_wifi", args: { on: false } }],
    ["wifi on", { tool: "set_wifi", args: { on: true } }],
    ["aktiviere wlan", { tool: "set_wifi", args: { on: true } }],
    ["disable wi-fi", { tool: "set_wifi", args: { on: false } }],

    ["Timer 5 min", { tool: "start_timer", args: { minutes: 5 } }],
    ["Stell einen Timer auf 10 Minuten für Tee", { tool: "start_timer", args: { minutes: 10, label: "Tee" } }],
    ["timer 1 stunde und 30 minuten", { tool: "start_timer", args: { minutes: 90 } }],
    ["timer anderthalb stunden", { tool: "start_timer", args: { minutes: 90 } }],
    ["timer halbe stunde", { tool: "start_timer", args: { minutes: 30 } }],
    ["15 min timer Pasta", { tool: "start_timer", args: { minutes: 15, label: "Pasta" } }],
    ["set a timer for 30 seconds", { tool: "start_timer", args: { minutes: 0.5 } }],

    ["Mach das WLAN aus.", { tool: "set_wifi", args: { on: false } }],
    ["turn off the bluetooth", { tool: "set_bluetooth", args: { on: false } }],

    ["Schließe das Fenster.", { tool: "close_window", args: {} }],
    ["close this window", { tool: "close_window", args: {} }],
    ["mach das aktive Fenster zu", { tool: "close_window", args: {} }],
    ["schließe firefox", { tool: "close_window", args: { query: "firefox" } }],
    ["close the Spotify window", { tool: "close_window", args: { query: "Spotify" } }],
    ["Fenster links", { tool: "arrange_window", args: { layout: "left" } }],
    ["Schieb das Fenster auf die rechte Hälfte", { tool: "arrange_window", args: { layout: "right" } }],
    ["tile window to the left half", { tool: "arrange_window", args: { layout: "left" } }],
    ["Fenster maximieren", { tool: "arrange_window", args: { layout: "maximize" } }],
    ["maximize this window", { tool: "arrange_window", args: { layout: "maximize" } }],
    ["Vollbild", { tool: "arrange_window", args: { layout: "fullscreen" } }],
    ["make the window full screen", { tool: "arrange_window", args: { layout: "fullscreen" } }],
    ["toggle floating", { tool: "arrange_window", args: { layout: "float" } }],
    ["zentriere das Fenster", { tool: "arrange_window", args: { layout: "center" } }],
    ["Wechsle zu Workspace 3", { tool: "switch_workspace", args: { number: 3 } }],
    ["mach den workspace 2 auf", { tool: "switch_workspace", args: { number: 2 } }],
    ["mach workspace 2 auf", { tool: "switch_workspace", args: { number: 2 } }],
    ["mach den desktop 2 auf", { tool: "switch_workspace", args: { number: 2 } }],
    ["mach die arbeitsfläche 3 auf", { tool: "switch_workspace", args: { number: 3 } }],
    ["mach den desktop 2 zu", { tool: "close_window", args: { query: "desktop 2" } }],
    ["öffne bilder", { tool: "open_folder", args: { name: "pictures" } }],
    ["mach bilder auf", { tool: "open_folder", args: { name: "pictures" } }],
    ["öffne den papierkorb", { tool: "open_folder", args: { name: "trash" } }],
    ["mach den papierkorb auf", { tool: "open_folder", args: { name: "trash" } }],
    ["öffne mülleimer", { tool: "open_folder", args: { name: "trash" } }],
    ["Geh auf Arbeitsfläche drei.", { tool: "switch_workspace", args: { number: 3 } }],
    ["switch to workspace 10", { tool: "switch_workspace", args: { number: 10 } }],
    ["Verschiebe das Fenster auf Workspace vier", { tool: "move_to_workspace", args: { number: 4 } }],
    ["move this window to workspace 5", { tool: "move_to_workspace", args: { number: 5 } }],
    ["Pause", { tool: "media_control", args: { action: "pause" } }],
    ["pausiere die Musik", { tool: "media_control", args: { action: "pause" } }],
    ["play music", { tool: "media_control", args: { action: "play" } }],
    ["Nächstes Lied bitte", { tool: "media_control", args: { action: "next" } }],
    ["skip this song", { tool: "media_control", args: { action: "next" } }],
    ["previous track", { tool: "media_control", args: { action: "previous" } }],
    ["geh zum nächsten lied", { tool: "media_control", args: { action: "next" } }],
    ["geh zum nächsten song", { tool: "media_control", args: { action: "next" } }],
    ["wechsle zum nächsten lied", { tool: "media_control", args: { action: "next" } }],
    ["geh zum vorherigen lied", { tool: "media_control", args: { action: "previous" } }],
    ["geh zum vorherigen song", { tool: "media_control", args: { action: "previous" } }],
    ["wechsel zum vorherigen lied", { tool: "media_control", args: { action: "previous" } }],
    ["mach das nächste lied an", { tool: "media_control", args: { action: "next" } }],
    ["mach die musik an", { tool: "media_control", args: { action: "play" } }],
    ["Lautstärke auf 200%", { tool: "set_volume", args: { percent: 100 } }],
    ["Helligkeit auf 0%", { tool: "set_brightness", args: { percent: 1 } }],
];

for (const [q, expected] of hits) {
    assert.deepEqual(parse(q), expected, `expected fast-path hit for: ${q}`);
}

// ── Ambiguous, multi-clause, or knowledge queries MUST return null (go to LLM) ──
const misses = [
    "",
    "Was ist Dark Mode?",
    "Wie funktioniert Bluetooth?",
    "Warum ist mein WLAN langsam?",
    "Unterschied zwischen Prozess und Thread",
    "Lautstärke auf 40%?",
    "Bluetooth an?",
    "Timer 5 min?",
    "Lautstärke auf 40% und Dark Mode an",
    "Bluetooth aus dann WLAN an",
    "Timer 5 min und Licht aus",
    "Timer 0 minuten",
    "Timer 5000 minuten",
    "Öffne Firefox",
    "Fokussiere Terminal",
    "Suche in meinen Notizen nach Miete",
    "Wecker auf 7 Uhr",
    "Bluetooth mit AirPods verbinden",
    "WLAN Passwort anzeigen",
    "Erkläre mir was ein Timer ist",
    "Schreibe ein Gedicht über Dark Mode",
    "Kannst du die Lautstärke auf 40 stellen",
    "Ist Bluetooth an",
    "Mach das Licht an",
    "Timer stoppen",
    "Schließe alle Fenster",
    "Schließe das Fenster und öffne Firefox",
    "close all apps",
    "close the door",
    "schließe den tab",
    "Wechsle zu Workspace 0",
    "Workspace 120",
    "Workspace einrichten",
    "Vollbild aus",
    "Spiel Musik von Queen",
    "mach das Fenster kleiner",
];

for (const q of misses) {
    assert.equal(parse(q), null, `expected LLM fallback (null) for: ${q}`);
}

// ── Wiring checks in SpotlightContent.qml and MacBar.qml ──
const scQml = read("MacShell/SpotlightContent.qml");
assert.match(scQml, /import\s+"ShellAiFastPath\.js"\s+as\s+FastPath/);
assert.match(scQml, /FastPath\.parse\(qq\)/);
assert.match(scQml, /command:\s*\["python3",\s*"-S",\s*"-B",\s*"-I",\s*sc\.aiScript,\s*"client"\]/);
assert.match(scQml, /stdinEnabled:\s*true/);
assert.match(scQml, /stdout:\s*SplitParser/);
assert.match(scQml, /msg\.type\s*===\s*"delta"/);
assert.match(scQml, /function\s+maybePrewarm\(/);

const barQml = ["MacBar.qml", "MacBarScreen.qml"].map((f) => read(`MacShell/${f}`)).join("\n");
assert.match(barQml, /spotContent\.maybePrewarm\(spQuery\)/);

console.log("shell ai fast-path ok");
