// Audit: system-tray popup state/keyboard, color picker and recorder abort reset, snap coordinates.
import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, mkdirSync, writeFileSync, rmSync, chmodSync, cpSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import vm from "node:vm";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");

function block(src, open) {
    let i = open + 1;
    for (let d = 1; d > 0; i++) d += src[i] === "{" ? 1 : src[i] === "}" ? -1 : 0;
    return src.slice(open, i);
}
function fn(src, name) {
    const m = new RegExp(`function ${name}\\(([^)]*)\\)[^{]*\\{`).exec(src);
    assert.ok(m, `function ${name} is missing`);
    return { params: m[1].split(",").map((s) => s.trim().split(":")[0]).filter(Boolean), body: block(src, m.index + m[0].length - 1) };
}
function scope(src, names, env) {
    const s = new Proxy(env, { has: (t, k) => typeof k === "string" && (k in t || !(k in globalThis)) });
    env.root ??= env;
    for (const n of names) {
        const { params, body } = fn(src, n);
        env[n] = new Function("__s", `with (__s) { return function (${params.join(",")}) ${body}; }`)(s);
    }
    env.__run = (code) => new Function("__s", `with (__s) { ${code} }`)(s);
    return env;
}
function objectOf(src, id) {
    const at = src.search(new RegExp(`\\bid: ${id}\\b`));
    assert.ok(at >= 0, `id ${id} is missing`);
    return block(src, src.lastIndexOf("{", at));
}
function handler(obj, name) {
    const m = new RegExp(`${name}:\\s*(?:function\\s*)?(?:\\(([^)]*)\\)\\s*(?:=>)?\\s*|(\\w+)\\s*=>\\s*)?`).exec(obj);
    assert.ok(m, `${name} is missing`);
    const start = m.index + m[0].length;
    const code = obj[start] === "{" ? block(obj, start) : obj.slice(start, obj.slice(start).search(/\n|\s*\}/) + start);
    return [(m[1] ?? m[2] ?? "").split(",").map((s) => s.trim()).filter(Boolean), code];
}
const failures = [];
function check(name, run) {
    try { run(); } catch (e) { failures.push(`${name}: ${e.message}`); }
}

const bar = read("MacBar.qml"), hub = read("MacBarHubBackend.qml"), barScreen = read("MacBarScreen.qml");
const tray = read("TrayMenuPopup.qml"), transcribe = read("MacBarTranscribeBackend.qml"), wmQml = read("WindowMgmt.qml");

// ── Tray: keyboard navigation lives in the popup that owns trayOpener ──
check("tray keyboard", () => {
    const pending = [];
    let leaf = 0, subChild = 0;
    const entries = [
        { isSeparator: true, enabled: true },
        { isSeparator: false, enabled: false, hasChildren: false },
        { isSeparator: false, enabled: true, hasChildren: false, text: "Leaf", triggered() { leaf++; } },
        { isSeparator: false, enabled: true, hasChildren: true, text: "Sub" },
    ];
    const subChildren = [{ isSeparator: false, enabled: true, hasChildren: false, text: "Child", triggered() { subChild++; } }];
    const uiRef = { pop: "tray", trayStack: [], trayKbIdx: -1, trayKbFirst: false };
    const env = {
        uiRef,
        trayOpener: { children: { values: entries } },
        MenuBar: { nextMenuRow(items, idx, d) {
            const n = items.length;
            const start = idx >= 0 ? idx : (d > 0 ? -1 : 0);
            for (let s = 1; s <= n; s++) {
                const m = items[((start + d * s) % n + n) % n];
                if (m && m.kind !== "sep" && m.disabled !== true) return ((start + d * s) % n + n) % n;
            }
            return -1;
        } },
        Qt: { callLater(f) { pending.push(f); } },
    };
    scope(tray, ["trayEntries", "trayStep", "trayActivate", "trayPickFirst"], env);
    env.trayStep(1);
    assert.equal(uiRef.trayKbIdx, 2, "Down skips a separator and a disabled row");
    env.trayActivate(true);
    assert.equal(leaf, 0, "Right on a leaf must not trigger it");
    env.trayActivate(false);
    assert.equal(leaf, 1, "Return triggers the highlighted leaf");
    assert.equal(uiRef.pop, "", "triggering a leaf closes the tray popup");
    uiRef.pop = "tray";
    uiRef.trayKbIdx = 3;
    env.trayActivate(false);
    assert.equal(uiRef.pop, "tray", "a submenu row opened with Return leaves the popup open");
    assert.deepEqual(uiRef.trayStack, [entries[3]], "Return enters the submenu");
    assert.equal(uiRef.trayKbFirst, true);
    env.trayOpener.children.values = subChildren;
    while (pending.length) pending.shift()();
    assert.equal(uiRef.trayKbIdx, 0, "opening a submenu from the keyboard highlights its first row");
    assert.equal(uiRef.trayKbFirst, false);
    env.trayActivate(false);
    assert.equal(subChild, 1, "Return in the submenu triggers the child row");
});

// ── Tray: reopening/toggling the same icon must not restore a stale submenu stack ──
check("tray stack reset", () => {
    const item = { hasMenu: true };
    const env = { pop: "tray", trayItem: item, trayStack: [{ text: "Sub" }], menuX: 0, trayX: 0, trayKbIdx: 2, trayKbFirst: true };
    scope(barScreen, ["openTray"], env);
    env.openTray(item, 120);
    assert.equal(env.pop, "", "clicking the open tray icon again closes the popup");
    assert.deepEqual(env.trayStack, [], "a closed tray popup must not remember its submenu path");
    assert.equal(env.trayKbFirst, false, "closing the popup clears the keyboard submenu flag");
    assert.equal(env.trayKbIdx, -1, "closing the popup clears the keyboard highlight");
    assert.match(barScreen, /onTrayStackChanged:[^\n]*trayKbIdx\s*=\s*-1/, "submenu changes reset the highlight");
    assert.match(barScreen, /onTrayItemChanged:\s*\{[^}]*trayKbIdx\s*=\s*-1[^}]*trayKbFirst\s*=\s*false/, "icon changes reset the highlight and first-row flag");
});

// ── Tray: a lazy DBusMenu submenu is initially empty when opened and only populated afterwards ──
check("tray lazy dbusmenu submenu", () => {
    const sub = { isSeparator: false, enabled: true, hasChildren: true, text: "Lazy" };
    const child = { isSeparator: false, enabled: true, hasChildren: false, text: "Child" };
    const item = { menu: {} };
    const uiRef = { pop: "tray", trayItem: item, trayStack: [], trayKbIdx: -1, trayKbFirst: true };
    const env = {
        uiRef, traySeenTop: null, traySubHadEntries: false,
        SystemTray: { items: { values: [item] } },
        trayOpener: { children: { values: [] } },
        trayRootOpener: { children: { values: [sub] } },
        MenuBar: { nextMenuRow(items, idx, d) { return items.length > 0 ? 0 : -1; } },
        Qt: { callLater() {} },
    };
    scope(tray, ["trayModelEntries", "trayEntries", "trayRootEntries", "trayRegistered", "trayStep", "trayActivate", "trayPickFirst", "trayRevalidate"], env);
    uiRef.trayStack = [sub];
    env.trayRevalidate();
    assert.deepEqual(uiRef.trayStack, [sub], "opening an initially empty lazy submenu keeps it open");
    env.trayOpener.children.values = [child];
    env.trayRevalidate();
    assert.deepEqual(uiRef.trayStack, [sub], "lazy submenu stays open when dbusmenu fills it after opening");
    assert.equal(uiRef.trayKbIdx, 0, "the first populated row gets keyboard focus");
    env.trayOpener.children.values = [];
    env.trayRevalidate();
    assert.deepEqual(uiRef.trayStack, [], "a submenu that loses its entries after being populated falls back");
});

// ── Tray: unregistering the item or its submenu must not leave an empty/stale popup ──
check("tray unregister", () => {
    const entries = [{ isSeparator: false, enabled: true, hasChildren: false, text: "Leaf" }];
    const item = { menu: {} }, other = { menu: {} };
    const uiRef = { pop: "tray", trayItem: item, trayStack: [], trayKbIdx: 0, trayKbFirst: false };
    const env = {
        uiRef, traySeenTop: null, traySubHadEntries: false,
        SystemTray: { items: { values: [other] } },
        trayOpener: { children: { values: entries } },
        trayRootOpener: { children: { values: entries } },
        MenuBar: { nextMenuRow(items, idx, d) {
            const n = items.length;
            const start = idx >= 0 ? idx : (d > 0 ? -1 : 0);
            for (let s = 1; s <= n; s++) {
                const m = items[((start + d * s) % n + n) % n];
                if (m && m.kind !== "sep" && m.disabled !== true) return ((start + d * s) % n + n) % n;
            }
            return -1;
        } },
        Qt: { callLater() {} },
    };
    scope(tray, ["trayModelEntries", "trayEntries", "trayRootEntries", "trayRegistered", "trayStep", "trayActivate", "trayPickFirst", "trayRevalidate"], env);
    env.trayRevalidate();
    assert.equal(uiRef.pop, "", "unregistered tray item closes the popup");
    assert.equal(uiRef.trayItem, null);
    assert.deepEqual(uiRef.trayStack, []);
    assert.equal(uiRef.trayKbIdx, -1);

    const sub = { isSeparator: false, enabled: true, hasChildren: true, text: "Sub" };
    const child = { isSeparator: false, enabled: true, hasChildren: false, text: "Child" };
    uiRef.pop = "tray"; uiRef.trayItem = other; uiRef.trayStack = [sub]; uiRef.trayKbIdx = 1;
    env.SystemTray.items = { values: [other] };
    env.trayRootOpener.children.values = [sub];
    env.trayOpener.children.values = [child, child];
    env.trayRevalidate();
    assert.deepEqual(uiRef.trayStack, [sub], "valid submenu path is kept");
    assert.equal(uiRef.trayKbIdx, 1);
    env.trayRootOpener.children.values = [];
    env.trayRevalidate();
    assert.deepEqual(uiRef.trayStack, [], "a submenu row removed from its parent pops the stack");
    uiRef.pop = "tray"; uiRef.trayStack = [sub]; uiRef.trayKbIdx = -1;
    env.trayRootOpener.children.values = [sub];
    env.trayOpener.children.values = [];
    env.trayRevalidate();
    assert.deepEqual(uiRef.trayStack, [sub], "an initially empty submenu is not popped before lazy entries arrive");
    env.trayOpener.children.values = [child];
    env.trayRevalidate();
    assert.deepEqual(uiRef.trayStack, [sub], "the lazy submenu remains open after its entries arrive");
    env.trayOpener.children.values = [];
    env.trayRevalidate();
    assert.deepEqual(uiRef.trayStack, [], "an emptied submenu falls back to its parent");
    const nested = { isSeparator: false, enabled: true, hasChildren: true, text: "Nested" };
    const nestedChild = { isSeparator: false, enabled: true, hasChildren: false, text: "Deep" };
    uiRef.pop = "tray"; uiRef.trayStack = [sub, nested]; uiRef.trayKbIdx = 0;
    env.trayRootOpener.children.values = [];
    env.trayOpener.children.values = [nestedChild];
    env.trayRevalidate();
    assert.deepEqual(uiRef.trayStack, [], "removing an ancestor root row drops a nested submenu");
    assert.match(tray, /target:\s*(?:SystemTray\.items|trayPop\.trayModel)[\s\S]*?onValuesChanged[\s\S]*?trayRevalidate/, "SystemTray unregister triggers revalidation");
    assert.match(tray, /target:\s*trayOpener\.children[\s\S]*?onValuesChanged[\s\S]*?trayRevalidate/, "menu child changes trigger revalidation");
});

// ── Color picker: plain lowercase hex, real feedback for success and a missing hyprpicker ──
check("color picker", () => {
    const tmp = mkdtempSync(join(tmpdir(), "macshell-color-"));
    try {
        const bin = join(tmp, "bin"), log = join(tmp, "log");
        mkdirSync(bin);
        const fake = (name, body) => {
            const p = join(bin, name);
            writeFileSync(p, `#!/bin/sh\necho "${name} $*" >> "${log}"\n${body}\n`);
            chmodSync(p, 0o755);
        };
        fake("hyprpicker", `case " $* " in *" -l "*) echo "#abcdef";; *) echo "#ABCDEF";; esac`);
        fake("wl-copy", "cat >/dev/null");
        fake("notify-send", "");
        let command = "";
        const env = { barCtx: { sh(cmd) { command = cmd; } }, I18n: { tr: (s) => s } };
        scope(transcribe, ["pickColor"], env);
        env.pickColor();
        assert.ok(command.length > 0);
        const sh = () => spawnSync("/bin/sh", ["-c", command], { env: { PATH: bin }, encoding: "utf8" });
        let r = sh();
        assert.equal(r.status, 0, r.stderr);
        let lines = readFileSync(log, "utf8").trim().split("\n");
        assert.match(lines[0], /^hyprpicker .*-a .*-b .*-l .*-f hex/, "hyprpicker must run plain lowercase hex");
        assert.equal(lines[1], "notify-send -a macbar Color copied #abcdef");

        rmSync(log);
        fake("hyprpicker", "exit 1");
        r = sh();
        assert.equal(r.status, 0, r.stderr);
        assert.ok(!readFileSync(log, "utf8").match(/notify-send/), "cancelling the picker is not an error");

        rmSync(join(bin, "hyprpicker"));
        rmSync(log);
        r = sh();
        assert.equal(r.status, 0, r.stderr);
        lines = readFileSync(log, "utf8").trim().split("\n");
        assert.ok(lines.some((l) => l.includes("Color Picker") && l.includes("hyprpicker is not installed")), "missing hyprpicker is reported");

        fake("hyprpicker", `echo "#abcdef"`);
        rmSync(join(bin, "wl-copy"));
        rmSync(log);
        r = sh();
        assert.equal(r.status, 0, r.stderr);
        lines = readFileSync(log, "utf8").trim().split("\n");
        assert.ok(lines.some((l) => l.includes("Color Picker") && l.includes("wl-copy is not installed")), "missing wl-copy is reported");
    } finally {
        rmSync(tmp, { recursive: true, force: true });
    }
});

// ── Recorder: stopping during the start delay or after a crash resets state and allows the next start ──
check("recorder abort", () => {
    const rig = () => {
        let now = 100000;
        const saved = [], timers = {};
        const timer = (id) => timers[id] = { due: 0, restart() { this.due = now + this.interval; }, stop() { this.due = 0; } };
        const procObj = objectOf(bar, "recordProc"), killObj = objectOf(hub, "recKill"), startObj = objectOf(hub, "recStartDelay");
        timer("recKill").interval = Number(/interval: (\d+)/.exec(killObj)[1]);
        timer("recStartDelay").interval = Number(/interval: (\d+)/.exec(startObj)[1]);
        const root = { recording: false, recRun: false, recGuardUntil: 0, recordFile: "", recSecs: 0, recQueued: false, recordScript: "r.sh" };
        const recorder = { file: "", get running() { return this.file !== ""; } };
        const env = {
            root, barCtx: root, ...timers, recordProc: recorder,
            Date: Object.assign(function () { return { t: now }; }, { now: () => now }),
            Qt: { formatDateTime: (d) => String(d.t) },
            I18n: { tr: (s) => s },
            Quickshell: { env: () => "/home/u", execDetached(c) { const f = c.find((a) => String(a).endsWith(".mp4")); if (f) saved.push(f); } },
        };
        root.lazyIds = { recordProc: recorder };
        scope(hub, ["toggleRecording"], env);
        root.toggleRecording = env.toggleRecording;
        const exit = () => {
            recorder.file = "";
            const [, code] = handler(procObj, "onExited");
            scope("", [], { ...env, code: 0, __proto__: null }).__run(code);
        };
        const sync = () => {
            if (root.recRun && !recorder.running) recorder.file = root.recordFile;
            else if (!root.recRun && recorder.running) exit();
        };
        return {
            root, recorder, saved, toggle: env.toggleRecording, exit: () => { exit(); sync(); },
            pass(ms) {
                for (const end = now + ms; now < end;) {
                    now += 100;
                    for (const [id, o] of [["recKill", killObj], ["recStartDelay", startObj]]) {
                        if (!timers[id].due || now < timers[id].due) continue;
                        timers[id].due = 0;
                        env.__run(handler(o, "onTriggered")[1]);
                    }
                    sync();
                }
            },
        };
    };
    let r = rig();
    r.toggle();
    assert.equal(r.root.recording, true);
    r.pass(500);
    assert.equal(r.recorder.running, false);
    r.toggle();
    assert.equal(r.root.recording, false, "stop during the start delay cancels the recording");
    assert.equal(r.root.recordFile, "", "aborted recording clears its pending file");
    assert.equal(r.root.recSecs, 0);
    r.toggle();
    assert.equal(r.root.recording, true, "an aborted recording does not block the next start");
    r.pass(1000);
    assert.ok(r.root.recRun && r.recorder.running);
    r.recorder.file = "";                                       // recorder crashed on its own
    r.exit();
    assert.equal(r.root.recording, false);
    assert.equal(r.root.recRun, false);
    assert.equal(r.root.recordFile, "");
    assert.equal(r.root.recSecs, 0);
});

// ── Snap preview: pick the monitor under the pointer and clear all preview state on cancel ──
check("snap coordinates", () => {
    const wmJs = read("WindowMgmt.js").replace(/^\s*\.pragma\s+library\s*/m, "");
    const ctx = vm.createContext({ Math, Number, String, Array, Object, Date });
    vm.runInContext(wmJs, ctx);
    const WM = ctx;
    const monitors = [
        { id: 1, name: "DP-1", x: 0, y: 0, width: 1920, height: 1080, scale: 1, reserved: [0, 28, 0, 0] },
        { id: 2, name: "HDMI-A-1", x: 1920, y: 0, width: 1920, height: 1080, scale: 1, reserved: [0, 28, 0, 0] },
    ];
    const tileCalls = [];
    const env = {
        WM,
        snapToEdges: true,
        snapPreviewActive: false, snapPreviewScreen: "", snapPreviewZone: "",
        snapPreviewRect: { x: 0, y: 0, width: 0, height: 0 },
        liveMonitors: () => monitors,
        monitorFor: (name) => monitors.find((m) => m.name === name) || null,
        usableOptsFor: () => ({ topInset: 28, bottomInset: 0, gap: 8 }),
        tileWindow: (...a) => { tileCalls.push(a); return true; },
    };
    scope(wmQml, ["updateDragSnap", "cancelDragSnap", "commitDragSnap"], env);
    env.updateDragSnap("DP-1", "0x1", 1925, 500);
    assert.equal(env.snapPreviewActive, true);
    assert.equal(env.snapPreviewScreen, "HDMI-A-1", "preview follows the pointer onto the other monitor");
    assert.equal(env.snapPreviewZone, "left");
    assert.deepEqual(env.snapPreviewRect, { x: 8, y: 36, width: 948, height: 1036 });
    env.cancelDragSnap();
    assert.equal(env.snapPreviewActive, false);
    assert.equal(env.snapPreviewScreen, "", "cancel clears the preview screen");
    assert.equal(env.snapPreviewZone, "", "cancel clears the preview zone");
    assert.deepEqual(env.snapPreviewRect, { x: 0, y: 0, width: 0, height: 0 });
    env.updateDragSnap("DP-1", "0x1", 1925, 500);
    env.commitDragSnap("0x1");
    assert.equal(tileCalls.length, 1);
    assert.equal(env.snapPreviewActive, false);
    assert.equal(env.snapPreviewScreen, "");
});

// ── Tray icon: empty and unloadable icons fall back to the monitor glyph, not a blank 26 px slot ──
check("tray icon fallback", () => {
    const qmlBin = spawnSync("which", ["qml6"], { encoding: "utf8" }).stdout.trim() || "/usr/lib/qt6/bin/qml";
    const tmp = mkdtempSync(join(tmpdir(), "macshell-tray-qml-"));
    try {
        for (const d of ["home", "cfg", "run", "cache", "state"]) mkdirSync(join(tmp, d), { recursive: true });
        chmodSync(join(tmp, "run"), 0o700);
        cpSync(new URL("../MacShell", import.meta.url), join(tmp, "MacShell"), { recursive: true, verbatimSymlinks: true });
        cpSync(new URL("../shared", import.meta.url), join(tmp, "shared"), { recursive: true, verbatimSymlinks: true });
        const uri = pathToFileURL(join(tmp, "MacShell")).href;
        const harness = join(tmp, "harness.qml");
        writeFileSync(harness, `import QtQuick
import Quickshell
import Quickshell.Services.SystemTray
import "${uri}"
Window {
    visible: true; width: 240; height: 60
    Item {
        id: fakeUi
        width: 200; height: 1
        property string pop: ""
        property var trayItem: null
        property bool trayExpanded: false
        function tipHover() {} function tipDismiss() {} function openTray() {}
    }
    property var fakeBar: ({ showTray: true, trayCollapse: false, trayAllowed: function () { return true; }, reduceMotion: true, showBorders: false, a11yBorderDark: "", a11yBorderLight: "", trayAllowedCount: 1 })
    property var fakePal: ({ hover: "#888", dark: true, fg: "#fff", fg2: "#aaa" })
    BarTray { id: tray; anchors.top: parent.top; barRef: fakeBar; ui: fakeUi; barBpal: fakePal; width: 200; height: 28 }
    Component.onCompleted: SystemTray.items = []
    Timer { interval: 120; running: true; onTriggered: {
        SystemTray.items = [
            { icon: "", title: "blank", onlyMenu: false, activate: function () {}, secondaryActivate: function () {} },
            { icon: "file:///no/such/icon.png", title: "missing", onlyMenu: false, activate: function () {}, secondaryActivate: function () {} },
        ];
    } }
    Timer { interval: 900; running: true; onTriggered: {
        var glyphs = 0;
        function walk(o, d) {
            if (!o || d > 8) return;
            if (o.kind === "monitor" && o.visible) glyphs++;
            for (var i = 0; i < o.children.length; i++) walk(o.children[i], d + 1);
        }
        walk(tray, 0);
        console.log("TRAY_GLYPHS " + glyphs);
        Qt.quit();
    } }
}
`);
        const env = { ...process.env, HOME: join(tmp, "home"), XDG_CONFIG_HOME: join(tmp, "cfg"), XDG_RUNTIME_DIR: join(tmp, "run"),
            XDG_CACHE_HOME: join(tmp, "cache"), XDG_STATE_HOME: join(tmp, "state"), QT_QPA_PLATFORM: "offscreen",
            QT_QUICK_BACKEND: "software", QT_FORCE_STDERR_LOGGING: "1" };
        for (const k of ["WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "QS_DMABUF_ALLOW_IMPLICIT", "QS_IPC_SOCKET_NAME"]) delete env[k];
        const r = spawnSync(qmlBin, ["-I", join(new URL("../tests/fixtures/qml_runtime", import.meta.url).pathname), harness], { env, encoding: "utf8", timeout: 8000 });
        const out = r.stdout + r.stderr;
        const m = /TRAY_GLYPHS (\d+)/.exec(out);
        assert.ok(m, `tray harness did not finish (exit ${r.status}): ${out.slice(-800)}`);
        assert.equal(Number(m[1]), 2, `empty and broken tray icons both need a visible fallback: ${out.slice(-500)}`);
    } finally {
        rmSync(tmp, { recursive: true, force: true });
    }
});

if (failures.length) {
    console.error(failures.join("\n"));
    process.exit(1);
}
console.log("tray/recorder tools checks passed");
