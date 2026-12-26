import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

function extractFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.notEqual(start, -1, `missing function ${name}`);
    const argsEnd = src.indexOf(")", start);
    const args = src.slice(start + `function ${name}(`.length, argsEnd).split(",").map(s => s.trim()).filter(Boolean);
    const bodyStart = src.indexOf("{", argsEnd) + 1;
    let depth = 1, i = bodyStart;
    for (; i < src.length && depth > 0; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}") depth--;
    }
    return { args, body: src.slice(bodyStart, i - 1) };
}

// 1. MacBarGlobalMenuBackend: dbus:<index> must be strictly digits, not parseInt's junk prefix.
{
    const qml = read("MacShell/MacBarGlobalMenuBackend.qml");
    const conv = extractFunction(qml, "convertDbusItems");
    const menu = extractFunction(qml, "menuModelFor");
    const barCtx = {
        dbusMenus: [
            { items: [{ label: "First", id: 1 }] },
            { items: [{ label: "Second", id: 2 }] }
        ],
        activateAppMenuItem() { return false; },
        msep() { return { kind: "sep" }; }
    };
    const { menuModelFor } = new Function(
        "barCtx",
        `function convertDbusItems(${conv.args.join(",")}) { ${conv.body} }
         function menuModelFor(${menu.args.join(",")}) { ${menu.body} }
         return { menuModelFor };`
    )(barCtx);
    assert.equal(menuModelFor("dbus:1")[0].label, "Second");
    for (const bad of ["dbus:0x1", "dbus:1junk", "dbus:1.5", "dbus: 1", "dbus:+1", "dbus:-1", "dbus:"]) {
        assert.deepEqual(menuModelFor(bad), [], `${bad} must not resolve a menu index`);
    }
}

// 2. ExtraWidgets: comp(type) must not return Object.prototype members for unknown type names.
{
    const qml = read("MacShell/ExtraWidgets.qml");
    const fn = extractFunction(qml, "comp");
    const comp = new Function(
        "cBatteries", "cNotes", "cPhotos", "cReminders", "cAlarms", "cStocks",
        `return function comp(${fn.args.join(",")}) { ${fn.body} };`
    )("batteries", "notes", "photos", "reminders", "alarms", "stocks");
    for (const bad of ["constructor", "toString", "__proto__", "hasOwnProperty", "valueOf"]) {
        assert.equal(comp(bad), null, `prototype key ${bad} must not resolve a widget component`);
    }
    assert.equal(comp("notes"), "notes");
    assert.equal(comp("stocks"), "stocks");
    assert.equal(comp("unknown"), null);
}

// 3. NotifAi: setConfig must serialize null/undefined model values as empty, not the literal "null".
{
    const qml = read("MacShell/NotifAi.qml");
    const fn = extractFunction(qml, "setConfig");
    const state = {
        aiEnabled: false, summaryOn: true, priorityOn: false, repliesOn: true, model: "old",
        cfgQueue: [], cfgSet: { running: false }, scriptPath: "x",
        Quickshell: { execDetached() {} }, stopClient() {}, configChanged() {}, cfgNext() { state.cfgNextCalled = true; }
    };
    const setConfig = new Function(
        "state",
        `return function setConfig(${fn.args.join(",")}) { with (state) { ${fn.body} } };`
    )(state);
    setConfig("notifAiModel", null);
    assert.deepEqual(state.cfgQueue, [["notifAiModel", ""]]);
    assert.equal(state.model, "");
    state.cfgQueue = [];
    setConfig("notifAiModel", undefined);
    assert.deepEqual(state.cfgQueue, [["notifAiModel", ""]]);
    state.cfgQueue = [];
    setConfig("notifAiModel", "/models/a.gguf");
    assert.deepEqual(state.cfgQueue, [["notifAiModel", "/models/a.gguf"]]);
    state.cfgQueue = [];
    setConfig("notifAiEnabled", true);
    assert.deepEqual(state.cfgQueue, [["notifAiEnabled", "true"]]);
    state.cfgQueue = [];
    setConfig("notifAiEnabled", false);
    assert.deepEqual(state.cfgQueue, [["notifAiEnabled", "false"]]);
}

// 4. QuickLook: a valid-JSON primitive/array/null preview payload is not a preview object.
{
    const qml = read("MacShell/QuickLook.qml");
    const fn = extractFunction(qml, "handleQlStream");
    const makeRoot = () => ({
        qlToken: 7, loading: true, previewData: { keep: true }, previewError: "", fileKind: "file"
    });
    const handle = new Function(
        "root", "I18n",
        `return function handleQlStream(${fn.args.join(",")}) { ${fn.body} };`
    );
    for (const bad of ["null", "42", '"text"', "true", "[]"]) {
        const root = makeRoot();
        handle(root, { tr: s => s })(7, bad);
        assert.equal(root.loading, false, `${bad} must finish loading`);
        assert.equal(root.previewData, null, `${bad} must not be stored as preview data`);
        assert.notEqual(root.previewError, "", `${bad} must report a preview error`);
    }
    const okRoot = makeRoot();
    handle(okRoot, { tr: s => s })(7, '{"kind":"dir","ok":true}');
    assert.equal(okRoot.previewError, "");
    assert.equal(okRoot.fileKind, "dir");
    assert.deepEqual(okRoot.previewData, { kind: "dir", ok: true });
}

// 5. ShellAiFastPath: timer labels use the same bad-character filter as slot arguments.
{
    const src = read("MacShell/ShellAiFastPath.js").replace(/^\s*\.pragma\s+library\s*$/m, "");
    const { parse } = new Function(`${src}\nreturn { parse };`)();
    for (const bad of [
        "timer 5 min tee\x7f",
        "timer 5 min tee\x01",
        'timer 5 min tee"x"',
        "timer 5 min tee?x",
        "timer 5 min tee\\x"
    ]) {
        assert.equal(parse(bad), null, `timer label with bad characters must fall back to the LLM: ${JSON.stringify(bad)}`);
    }
    assert.deepEqual(parse("timer 10 min tee"), { tool: "start_timer", args: { minutes: 10, label: "tee" } });
}

console.log("test_wave8_qml_hardening: ok");
