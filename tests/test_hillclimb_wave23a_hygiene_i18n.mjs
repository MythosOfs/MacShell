// Hillclimb Wave 23A (Item 546): hygiene, AI-BUG-010 dropdown, Wave-10/AI-Wave-2A follow-ups and ru/es key parity.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const loadLang = (p) => new Function(read(p).replace(/^\.pragma library/m, "") + ";return strings;")();

// ── ru/es parity + every key introduced by Waves 3, 5 and 12 ──
{
    const ru = loadLang("shared/lang/ru.js"), es = loadLang("shared/lang/es.js");
    assert.deepEqual(Object.keys(es).sort(), Object.keys(ru).sort(), "ru and es key sets differ");
    for (const [name, d] of [["ru", ru], ["es", es]])
        for (const [k, v] of Object.entries(d))
            assert.ok(typeof v === "string" && v.trim() !== "", `${name}: empty value for ${JSON.stringify(k)}`);

    const waveKeys = [
        // Wave 3: MacBar clipboard/wallpaper texts
        "%1 image", "%1 images", "Copied %1", "Copied Yesterday, %1",
        "No folder dialog found (install zenity or kdialog) - type the path instead.",
        "Type to search, Enter apply, Space favourite", "★ first",
        // Wave 5: Desktop stack menu (Date already existed before)
        "Use Stacks", "Group Stacks By: %1", "Date", "Kind",
        // Wave 12: LockScreen live/lyrics texts
        "Stopwatch", "Timer", "Alarm", "Done", "now", "m ago",
        "Lyrics are unavailable right now", "No lyrics for this song", "Online lyrics are off",
    ];
    for (const k of waveKeys) {
        assert.ok(k in ru, `ru missing ${JSON.stringify(k)}`);
        assert.ok(k in es, `es missing ${JSON.stringify(k)}`);
    }
    assert.notEqual(ru["Use Stacks"], "Use Stacks", "ru Use Stacks is not translated");
    assert.notEqual(es["Use Stacks"], "Use Stacks", "es Use Stacks is not translated");
    assert.notEqual(ru["Kind"], "Kind");
    assert.notEqual(es["Kind"], "Kind");

    // Dynamic strings of the stack menu and the LockScreen go through I18n.tr and are all present.
    const desktop = read("MacShell/Desktop.qml") + "\n" + read("MacShell/DesktopContextOverlay.qml");
    assert.match(desktop, /t: "Use Stacks"/);
    assert.match(desktop, /t: "Group Stacks By: %1"/);
    assert.match(desktop, /I18n\.tr\(mrow\.modelData\.t\)/);
    assert.match(desktop, /I18n\.tr\(mrow\.modelData\.arg\)/);
    const lock = read("MacLock/LockScreen.qml");
    for (const m of lock.matchAll(/I18n\.tr\("((?:[^"\\]|\\.)*)"\)/g)) {
        const key = JSON.parse(`"${m[1]}"`);
        assert.ok(key in ru, `ru missing LockScreen key ${JSON.stringify(key)}`);
        assert.ok(key in es, `es missing LockScreen key ${JSON.stringify(key)}`);
    }
    for (const key of ["Stop", "Snooze"]) {
        assert.ok(key in ru && key in es, `missing translated ring button ${key}`);
    }
}

// ── recording tile/pill and Spotlight texts: a text the dictionaries translate is never shown as a bare literal ──
{
    const es = loadLang("shared/lang/es.js"), ru = loadLang("shared/lang/ru.js");
    for (const [file, keys] of [["MacShell/ControlCenterPanel.qml", ["Stop", "Record", "Screen Recording"]],
                                ["MacShell/MacDock.qml", ["Trash"]],
                                ["MacShell/SpotlightPanel.qml", ["No Results", "Click again to confirm"]]]) {
        const bare = read(file).replace(/I18n\.tr\("[^"]*"\)/g, "");
        for (const k of keys) {
            assert.ok(k in es && k in ru, `${k} is not translated`);
            assert.ok(!new RegExp(`"${k} ?"`).test(bare), `${file}: "${k}" bypasses I18n.tr`);
        }
    }
    assert.doesNotMatch(read("MacShell/ClockApp.qml"), /label: [^\n]*[?:] "Stop"/, "the stopwatch button is translated");
}

// ── AI-BUG-010: the Settings dropdown ships only chat models ──
{
    const qml = Object.values(loadSources()).join("\n");
    const start = qml.indexOf("readonly property var models: (spotCard.sc ? spotCard.sc.models : []).filter(function (m) {");
    assert.ok(start >= 0, "chat-model filter missing on modelRow");
    const bodyStart = qml.indexOf("{", start) + 1;
    let depth = 0, bodyEnd = -1;
    for (let i = bodyStart - 1; i < qml.length; i++) {
        if (qml[i] === "{") depth++;
        else if (qml[i] === "}" && --depth === 0) { bodyEnd = i; break; }
    }
    assert.ok(bodyEnd > bodyStart, "unbalanced chat-model filter");
    const keep = new Function("m", qml.slice(bodyStart, bodyEnd).replace(/^\s*\/\/.*$/gm, "") + "\nreturn true;");
    const models = [
        { path: "/home/leon/models/shell-ai-tiny/phase2d_orpo-Q4_K_M.gguf", name: "phase2d_orpo-Q4_K_M" },
        { path: "/home/leon/models/router/small-router-Q4_K_M.gguf", name: "small-router-Q4_K_M" },
        { path: "/home/leon/models/r2/text/Qwen3-4B-Instruct-2507-Q4_K_M.gguf", name: "Qwen3-4B-Instruct-2507-Q4_K_M" },
        { path: "/home/leon/models/r2/text/Qwen3.5-2B-Q4_K_M.gguf", name: "Qwen3.5-2B-Q4_K_M" },
        { path: "/home/leon/models/gemma-4-E2B-it/gemma-4-E2B-it-Q4_0.gguf", name: "gemma-4-E2B-it-Q4_0" },
        { path: "/home/leon/models/e5/multilingual-e5-small.gguf", name: "multilingual-e5-small" },
        { path: "/home/leon/models/r2/embed/jina-embeddings-v2-base-de-Q8_0.gguf", name: "jina-embeddings-v2-base-de-Q8_0" },
        { path: "/home/leon/models/r2/vision/Qwen3VL-4B-Instruct-Q4_K_M.gguf", name: "Qwen3VL-4B-Instruct-Q4_K_M" },
        { path: "/home/leon/models/r2/stt/cohere-transcribe-2.0-Q4_K_M.gguf", name: "cohere-transcribe-2.0-Q4_K_M" },
    ];
    const kept = models.filter((m) => keep(m));
    assert.deepEqual(kept.map((m) => m.name), [
        "Qwen3-4B-Instruct-2507-Q4_K_M", "Qwen3.5-2B-Q4_K_M", "gemma-4-E2B-it-Q4_0",
    ], "router, embedding, vision and STT models must not be offered as chat models");
}

// ── AI-Wave 2A follow-up: rare idioms fall through to the router, no duplicate block word ──
{
    const src = read("MacShell/ShellAiFastPath.js").replace(/^\s*\.pragma\s+library\s*/m, "");
    const { parse } = new Function(`${src}\nreturn { parse };`)();
    for (const q of ["starte neu", "mach die lampe an", "open source software"])
        assert.equal(parse(q), null, `must go to the router: ${q}`);
    assert.equal((src.match(/erkl\\u00e4rung/g) || []).length, 1, "duplicate erklärung entry removed");
    assert.deepEqual(parse("starte das terminal"), { tool: "open_app", args: { name: "Terminal" } });
    assert.deepEqual(parse("öffne firefox"), { tool: "open_app", args: { name: "Firefox" } });
}

// ── Wave 10 follow-up: ClockApp creates ~/.config/macshell before the very first FileView.setText ──
{
    const qml = read("MacShell/ClockApp.qml");
    const proc = qml.slice(qml.indexOf("id: configDirProc"), qml.indexOf("Timer { id: saveLater"));
    assert.match(proc, /command: \["mkdir", "-p", root\.home \+ "\/\.config\/macshell"\]/,
        "first save runs mkdir -p for the config folder");
    const fnStart = qml.indexOf("function saveNow()");
    const fnEnd = qml.indexOf("// ── alarms ──", fnStart);
    const fnSrc = qml.slice(fnStart, fnEnd);
    assert.match(fnSrc, /if \(!configDirReady\)[\s\S]*configDirProc\.running = true;[\s\S]*store\.setText\(/,
        "saveNow waits for mkdir -p before store.setText");
    // execute the real handler: first call defers to the process, onExited performs the save
    const calls = [];
    const ctx = {
        alarms: [], cities: [], timer: {}, sw: {}, recents: [], snoozes: [], ringing: null,
        configDirReady: false, savePending: false,
        configDirProc: { running: false },
        store: { setText(t) { calls.push(JSON.parse(t)); } },
    };
    ctx.root = ctx;
    const saveNow = new Function("ctx", `with (ctx) { return function saveNow() { ${fnSrc.slice(fnSrc.indexOf("{") + 1, fnSrc.lastIndexOf("}"))} }; }`)(ctx);
    ctx.saveNow = saveNow;
    saveNow();
    assert.equal(calls.length, 0, "no write before the folder exists");
    assert.equal(ctx.configDirProc.running, true);
    assert.equal(ctx.savePending, true);
    const exited = proc.slice(proc.indexOf("onExited: {"));
    const exitedBody = exited.slice(exited.indexOf("{") + 1, exited.indexOf("}") + 1);
    new Function("ctx", `with (ctx) { ${exitedBody} }`)(ctx);
    assert.equal(ctx.configDirReady, true);
    assert.equal(calls.length, 1, "the deferred save writes once the folder exists");
    saveNow();
    assert.equal(calls.length, 2, "later saves write directly");
}

// ── Gate stability: check.sh owns its child jobs and never signals process group 0 ──
{
    const sh = read("scripts/check.sh");
    assert.match(sh, /cleanup\(\) \{/, "cleanup trap function present");
    assert.match(sh, /trap cleanup EXIT/);
    assert.match(sh, /trap 'cleanup; exit 130' INT/);
    assert.match(sh, /trap 'cleanup; exit 143' TERM/);
    assert.match(sh, /kill -TERM -- "-\$pid"/, "kills recorded job process groups");
    assert.match(sh, /setsid bash -c/, "each test job runs in its own session");
    assert.match(sh, /printf '%s\\n' "\$!" >> "\$work\/jobpids"/, "job PIDs are recorded");
    assert.doesNotMatch(sh, /kill\s+-?\w*\s*0\b/, "never kill process group 0");
    const watch = read("tests/test_desktop_watch.py");
    assert.match(watch, /_watching\(qs\.pid, xdg_desk\), HANG\),\s*"watcher did not come back after the backoff/,
        "the desktop watcher's return is waited for as an event, not in a window that parallel load outlasts");
    assert.ok(Number(watch.match(/^HANG = ([\d.]+)$/m)?.[1]) >= 5, "its hang bound stays above the old 5 s window");
}

console.log("ok: hillclimb wave23a hygiene + i18n parity");
