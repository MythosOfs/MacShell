// Item 523: QML wiring that the helper-side fixes depend on.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { qmlSource } from "./qml_source.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => readFileSync(join(root, rel), "utf8");
const fn = (src, name) => {
    const start = src.indexOf("function " + name + "(");
    assert.ok(start >= 0, name + " exists");
    let depth = 0;
    for (let i = src.indexOf("{", start); i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(start, i + 1);
    }
    assert.fail(name + " has no end");
};

// Spotlight: Escape and a fast-path answer stop the generation, not only the card.
const sc = read("MacShell/SpotlightContent.qml");
assert.match(fn(sc, "cancelAsk"), /sendClient\(\{ op: "cancel"/, "Escape sends cancel to the Shell AI client");
assert.match(fn(sc, "ask"), /if \(asking\) \{[^}]*sendClient\(\{ op: "cancel"/, "a fast-path answer cancels the running question");

// Transcription: only source / mode values the helper accepts reach it or the saved settings.
const shell = read("MacShell/ShellMain.qml");
const ipc = shell.slice(shell.indexOf('target: "transcribe"'), shell.indexOf('target: "about"'));
assert.match(ipc, /function source\(name: string\)[^\n]*name === "mic" \|\| name === "system"/, "IPC source is validated");
assert.match(ipc, /function mode\(name: string\)[^\n]*name === "note" \|\| name === "dictation"/, "IPC mode is validated");
const startArgs = fn(qmlSource("MacBar.qml"), "txStartArgs");
const build = new Function("txSource", "txMode", "txLanguage", "txAutoPaste", "txNano",
    startArgs.replace(/^function txStartArgs\(\) \{/, "").replace(/\}$/, ""));
assert.deepEqual(build("system", "dictation", "de", true, true),
    ["start", "--source", "system", "--mode", "dictation", "--language", "de", "--auto-paste", "--nano"]);
assert.deepEqual(build("$(reboot)", "--nano", "auto", true, false),
    ["start", "--source", "mic", "--mode", "note", "--language", "auto"], "unknown values fall back to the defaults");

// Notification AI settings: "Local model found" is re-checked once a changed setting is on disk, and an answer
// that was read before a queued write does not flip the switches back.
const nai = read("MacShell/NotifAi.qml");
const cfgSet = nai.slice(nai.indexOf("id: cfgSet"), nai.indexOf("// ── persistent client ──"));
assert.match(cfgSet, /onExited: \{ if \(nai\.cfgQueue\.length > 0\) nai\.cfgNext\(\); else nai\.loadConfig\(\); \}/);
const cfgProc = nai.slice(nai.indexOf("id: cfgProc"), nai.indexOf("id: cfgSet"));
assert.ok(cfgProc.indexOf("if (cfgSet.running || nai.cfgQueue.length > 0) return;") >= 0 &&
          cfgProc.indexOf("if (cfgSet.running || nai.cfgQueue.length > 0) return;") < cfgProc.indexOf("nai.applyConfig(c)"),
    "a config read that raced a write is dropped");

// Writing Tools: closing the popover cancels through a running client only (an idle client exits by itself and
// must not be started again just to cancel nothing).
assert.match(fn(read("MacShell/WritingTools.qml"), "closePanel"), /if \(client\.running\) sendClient\(\{ op: "cancel"/);

console.log("test_item523_qml: ok");
