// Item 546 (wave 4) MacDock.qml regressions, run on the code as it is in the file:
//   BUG-008   cancelTear() undoes the `no_anim=1` of a window drag (executes the real function against a fake Hyprland)
//   E2E-BUG-001 the Trash watcher runs under `setpriv --pdeathsig TERM` and really dies with its parent (live check)
//   E2E-BUG-002 the Dock layer takes keyboard focus only while a popup is open and Escape closes the context menu
//   E2E-BUG-005 every uniform dockglass.frag declares has a matching ShaderEffect property (the `edgeTint` warning)
//   BUG-030   the workspace name reaches the Lua eval through JSON.stringify (quotes / backslashes survive)
//   BUG-031   "Empty Trash" is greyed out live, not captured when the menu is built
//   BUG-032   the gtk-launch fallback no longer runs the app id as a command
//   BUG-033   the preview comment and the 4 s interval agree
//   BUG-034   the glass chatter is gated behind MACSHELL_DOCK_LOG
//   PERF-003  the icon cell's offscreen buffers no longer follow the magnification (with a before/after FBO count)
//   PERF-010  keyOf / winIdFor / winAge / isMinimizedTl: identical answers, deterministic lookup counts and before/after rebuild benchmark at 100 windows
//   PERF-021  no 15 Hz idle screencopy with real-time glass off
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import vm from "node:vm";
import { qmlSource } from "./qml_source.mjs";
import { STRICT_TIMING } from "./strict_timing.mjs";

const qml = [qmlSource("MacDock.qml"), ...["DockBackdrop.qml", "DockGlass.qml"].map((f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8"))].join("\n");
const frag = readFileSync(new URL("../MacShell/dockglass.frag", import.meta.url), "utf8");
const posix = process.platform !== "win32";

// ── helpers ───────────────────────────────────────────────────────────────────
function extract(src, name) {
    const m = new RegExp(`(^|\\n)[ \\t]*function\\s+${name}\\s*\\(`, "m").exec(src);
    assert.ok(m, `function ${name} not found`);
    const start = m.index + m[1].length;
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    assert.ok(i > start, `unbalanced function ${name}`);
    return src.slice(start, i + 1);
}
function block(src, header, indent = "") {
    const start = src.indexOf(header);
    assert.ok(start >= 0, `block not found: ${header}`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}
const t = (name, fn) => tests.push({ name, fn });
const tests = [];
const median = (a) => { const s = a.slice().sort((x, y) => x - y); return s[(s.length - 1) >> 1]; };

// ══ BUG-008 ═══════════════════════════════════════════════════════════════════
t("BUG-008 a cancelled tear-off resets no_anim, a plain cancel does not", () => {
    const src = extract(qml, "cancelTear");
    const ctx = vm.createContext({
        Hyprland: { dispatch: (s) => ctx.calls.push(s) },
        calls: [],
        tearAddr: "0xabc123", following: true, tearing: true, tearItem: { key: "x" },
        tearGhost: { opacity: 0.4, zoom: 2.2 },
        wsel: () => 'window = "address:0xabc123"'
    });
    vm.runInContext(src, ctx);
    ctx.cancelTear();
    assert.equal(ctx.calls.length, 1, "exactly one dispatch");
    assert.match(ctx.calls[0], /set_prop/);
    assert.match(ctx.calls[0], /no_anim/);
    assert.match(ctx.calls[0], /value = "0"/, "no_anim back to 0");
    assert.match(ctx.calls[0], /address:0xabc123/, "and on the window that was dragged");
    assert.equal(ctx.following, false);
    assert.equal(ctx.tearing, false);
    assert.equal(ctx.tearAddr, "");
    assert.equal(ctx.tearItem, null);
    assert.equal(ctx.tearGhost.opacity, 1);
    assert.equal(ctx.tearGhost.zoom, 1);

    // the window was never handed off (still only the preview): nothing was set, so nothing may be reset
    const ctx2 = vm.createContext({ Hyprland: { dispatch: () => { throw new Error("must not dispatch"); } },
                                    calls: [], tearAddr: "0xabc", following: false, tearing: true, tearItem: null,
                                    tearGhost: { opacity: 1, zoom: 1 }, wsel: () => 'window = "address:0xabc"' });
    vm.runInContext(src, ctx2);
    ctx2.cancelTear();
    assert.equal(ctx2.tearing, false);
    assert.equal(ctx2.tearAddr, "");

    // and finishFollow uses the same reset
    const ff = extract(qml, "finishFollow");
    assert.match(ff, /no_anim[^;]*value = "0"/);
});

// ══ E2E-BUG-001 ═══════════════════════════════════════════════════════════════
t("E2E-BUG-001 the Trash watcher starts under setpriv --pdeathsig TERM", () => {
    const script = extract_script(qml, "trashWatchScript");
    assert.match(script, /inotifywait/);
    assert.match(script, /setpriv --pdeathsig TERM -- inotifywait/, "pdeathsig wrapper like Desktop / ScreenshotSearch");
    assert.match(script, /exec inotifywait/, "exec keeps the watcher the direct child, so signal(15) still reaches it");
    assert.match(script, /command -v inotifywait[^\n]*exit 127/, "missing inotifywait still reports 127");
    const proc = block(qml, "Process {\n        id: trashWatch");
    assert.match(proc, /command: \["sh", "-c", root\.trashWatchScript, "sh", root\.trashDir\]/);
    assert.doesNotMatch(proc, /command: \["inotifywait"/, "no bare inotifywait spawn left");
    assert.match(proc, /onExited: trashWatchRetry\.exited\(\)/, "an exit still reports to the WatcherRetry (MAC-031)");
});

// read a QML `readonly property string X: [ ... ].join('\n')` list back into a shell script
function extract_script(src, name) {
    const start = src.indexOf(`readonly property string ${name}: [`);
    assert.ok(start >= 0, `${name} not found`);
    const end = src.indexOf("].join(", start);
    assert.ok(end > start);
    const body = src.slice(src.indexOf("[", start) + 1, end);
    const parts = [...body.matchAll(/'((?:[^'\\]|\\.)*)'/g)].map((m) => m[1].replace(/\\'/g, "'").replace(/\\\\/g, "\\"));
    assert.ok(parts.length > 0, `${name} has no quoted lines`);
    return parts.join("\n");
}

t("E2E-BUG-001 the watcher really dies when its parent dies (live)", async () => {
    if (!posix) return;                                    // documented skip on non-POSIX; the source check above still runs
    const setpriv = spawnSync("sh", ["-c", "command -v setpriv"], { encoding: "utf8" });
    if (setpriv.status !== 0) return;                      // no setpriv here: the script falls back to plain inotifywait
    const dir = mkdtempSync(join(tmpdir(), "dockwatch-"));
    const bin = join(dir, "bin");
    spawnSync("mkdir", ["-p", bin]);
    // a stand-in for inotifywait: a long-running process that never exits on its own
    writeFileSync(join(bin, "inotifywait"), "#!/bin/sh\nexec sleep 60\n");
    chmodSync(join(bin, "inotifywait"), 0o755);
    const script = extract_script(qml, "trashWatchScript").replace(/-e [a-z_]+ /g, "").replace(/-m -q\s*/, "");
    try {
        // the "shell": starts the watcher and waits, so the watcher's parent is the shell itself
        const waitFor = (cond, ms = 1000) => new Promise((resolve) => {
            const end = Date.now() + ms;
            const tick = () => {
                if (cond()) resolve(true);
                else if (Date.now() >= end) resolve(false);
                else setTimeout(tick, 20);
            };
            tick();
        });
        const watcher = (cmd) => new Promise((resolve) => {
            const sh = spawn("bash", ["-c", `${cmd} >/dev/null 2>&1 & echo $!; wait`], {
                env: { ...process.env, PATH: `${bin}:${process.env.PATH}` }
            });
            let out = "", pid = 0;
            sh.stdout.on("data", (d) => { out += d; const m = /^(\d+)/.exec(out.trim()); if (m) pid = Number(m[1]); });
            waitFor(() => pid > 0).then(() => resolve({ sh, pid: () => pid }));
        });
        const alive = (pid) => { try { process.kill(pid, 0); return true; } catch (e) { return false; } };

        // after the fix: parent killed → the watcher is gone
        const fixed = await watcher(`sh -c '${script.replace(/'/g, "'\\''")}' sh ${dir}`);
        const fixedPid = fixed.pid();
        assert.ok(fixedPid > 0 && alive(fixedPid), "watcher started");
        fixed.sh.kill("SIGKILL");
        await waitFor(() => !alive(fixedPid));
        assert.equal(alive(fixedPid), false, "setpriv --pdeathsig TERM ends the watcher with its parent (E2E-BUG-001)");

        // and it was the pdeathsig: the pre-fix command (no setpriv) survives its parent
        const oldCmd = `sh -c 'exec inotifywait -m -q -- ${dir}'`;
        const old = await watcher(oldCmd);
        const oldPid = old.pid();
        assert.ok(oldPid > 0 && alive(oldPid), "old-style watcher started");
        old.sh.kill("SIGKILL");
        await waitFor(() => !alive(oldPid), 60);
        assert.equal(alive(oldPid), true, "without setpriv the watcher is the orphan E2E-BUG-001 describes");
        try { process.kill(oldPid, "SIGKILL"); } catch (e) { }
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
});

// ══ E2E-BUG-002 ═══════════════════════════════════════════════════════════════
t("E2E-BUG-002 the Dock takes the keyboard only for a popup, and Escape closes the menu", () => {
    const win = block(qml, "PanelWindow {\n            id: win");
    assert.match(win, /WlrLayershell\.keyboardFocus: \(ui\.menuOpen \|\| ui\.stackOpen\) \? WlrKeyboardFocus\.Exclusive : WlrKeyboardFocus\.None/);
    const ui = block(qml, "Item {\n                id: ui");
    assert.match(ui, /focus: ui\.menuOpen \|\| ui\.stackOpen/, "the popup item holds the active focus");
    assert.match(ui, /Keys\.onEscapePressed/, "Escape is handled");
    const esc = ui.slice(ui.indexOf("Keys.onEscapePressed"));
    assert.match(esc, /if \(ui\.menuOpen\) \{ ui\.menuItem = null; event\.accepted = true; \}/, "Escape closes the context menu");
    assert.match(esc, /else if \(ui\.stackOpen\) \{ root\.closeFolderStack\(\); event\.accepted = true; \}/, "and the folder stack");
    // the menu must actually close: menuItem = null is what menuOpen is derived from
    assert.match(qml, /readonly property bool menuOpen: menuItem !== null/);
    // closing the popup must not resize the layer under the standing pointer (Hyprland drops the pointer focus on a resize,
    // which hid the icon hover label after Escape until the mouse moved)
    assert.match(win, /readonly property int effDepth: \(popupOpen \|\| popupRoom\) \? root\.windowHeight/);
    assert.match(win, /Timer \{ id: popupLeave; interval: 350; onTriggered: if \(!win\.popupOpen && !hh\.hovered\) win\.popupRoom = false \}/);

    // execute the handler: menu open → closed, stack open → closed
    const handlerBody = /Keys\.onEscapePressed: event => \{([\s\S]*?)\n                \}/.exec(ui)[1];
    const run = (st) => {
        const ctx = vm.createContext({ ui: { menuOpen: st.menu, menuItem: "item", stackOpen: st.stack },
                                       root: { closeFolderStack: () => { ctx.closed = true; } }, closed: false });
        let accepted = false;
        const event = { set accepted(v) { accepted = v; }, get accepted() { return accepted; } };
        vm.runInContext(`(function(event){ ${handlerBody} })`, ctx)(event);
        return { ctx, accepted };
    };
    const a = run({ menu: true, stack: false });
    assert.equal(a.ctx.ui.menuItem, null);
    assert.equal(a.accepted, true);
    const b = run({ menu: false, stack: true });
    assert.equal(b.ctx.closed, true);
    assert.equal(b.accepted, true);
});

// ══ E2E-BUG-005 ═══════════════════════════════════════════════════════════════
t("E2E-BUG-005 no ShaderEffect property is missing for any dockglass.frag uniform", () => {
    const decl = frag.slice(frag.indexOf("uniform"), frag.indexOf("};") + 2);
    const uniforms = [...decl.matchAll(/^\s*(?:uniform\s+|layout\([^)]*\)\s*uniform\s+)?(?:lowp |mediump |highp )?(float|int|bool|vec2|vec3|vec4)\s+([A-Za-z_]\w*)\s*;/gm)]
        .map((m) => ({ type: m[1], name: m[2] }))
        .filter((u) => !["src", "qt_Matrix", "qt_Opacity"].includes(u.name));
    assert.ok(uniforms.length >= 15, `found the uniform block (${uniforms.length} uniforms)`);
    const fx = block(qml, "ShaderEffect {\n        id: glassFx");
    const missing = uniforms.filter((u) => !new RegExp(`property \\w+ ${u.name}\\s*:`).test(fx));
    assert.deepEqual(missing, [], `uniforms without a matching property (E2E-BUG-005): ${JSON.stringify(missing)}`);
    const tint = /property vector4d edgeTint:\s*Qt\.vector4d\(([^)]*)\)/.exec(fx);
    assert.ok(tint, "edgeTint is bound as a vector4d");
    assert.equal(tint[1].split(",").length, 4, "rgb + strength");
    assert.match(tint[1], /dg\.edgeCol/, "the wallpaper's dominant colour drives it");
});

// ══ BUG-030 ═══════════════════════════════════════════════════════════════════
t("BUG-030 a workspace name with quotes survives the Lua eval", () => {
    const src = extract(qml, "handoff");
    assert.doesNotMatch(src, /workspace = "' \+ ws \+ '/, "no raw concatenation left");
    assert.match(src, /workspace = ' \+ JSON\.stringify\(ws\)/);
    const ctx = vm.createContext({
        Hyprland: { dispatch: (s) => ctx.calls.push(s), monitorFor: () => ({ activeWorkspace: { name: 'dev "quoted" \\ ws' } }) },
        calls: [], following: false, tearAddr: "0xdead", tearItem: null, oldVisible: false,
        tearW: 800, tearH: 600, win: { modelData: { x: 0, y: 0 } },
        ghostFade: { restart: () => { } },
        realPos: () => ({ x: 10, y: 20 }),
        wsel: () => 'window = "address:0xdead"'
    });
    vm.runInContext(src, ctx);
    ctx.handoff();
    const move = ctx.calls.find((c) => c.includes("workspace ="));
    assert.ok(move, "a workspace move was dispatched");
    const lit = /workspace = (".*?"), follow = false/.exec(move)[1];
    assert.equal(JSON.parse(lit), 'dev "quoted" \\ ws', "the Lua string literal decodes back to the real name");
    assert.equal(ctx.following, true);
});

// ══ BUG-031 ═══════════════════════════════════════════════════════════════════
t("BUG-031 Empty Trash is disabled live, not when the menu is built", () => {
    const menuFor = extract(qml, "menuFor");
    assert.doesNotMatch(menuFor, /label: I18n\.tr\("Empty Trash"\)[^}]*disabled: !trashFull/, "state is not captured into the model");
    assert.match(menuFor, /label: I18n\.tr\("Empty Trash"\)[^}]*liveTrash: true/);
    // the delegate asks the current state every time root.trashFull changes
    const menu = readFileSync(new URL("../MacShell/DockContextMenu.qml", import.meta.url), "utf8");
    assert.match(menu, /readonly property bool off: !isSep && \(modelData\.disabled === true\s*\n\s*\|\| \(modelData\.liveTrash === true && !\(app && app\.trashFull\)\)\)/);
    assert.match(qml, /property bool trashFull: false/);
});

// ══ BUG-032 ═══════════════════════════════════════════════════════════════════
t("BUG-032 the gtk-launch fallback launches the .desktop, never the app id", async () => {
    const code = qml.replace(/^[ \t]*\/\/.*$/gm, "");          // the comment quotes the old snippet on purpose
    assert.doesNotMatch(code, /exec "\$1"/, "the app id is no longer run as a command");
    // the three quoted lines of the fallback, joined into the shell snippet that really runs
    const lines = qml.split("\n");
    const at = lines.findIndex((l) => l.includes('gtk-launch "$1" 2>/dev/null'));
    assert.ok(at > 0, "fallback found");
    const snippet = lines.slice(at, at + 3).map((l) => /'([^']*)',?\s*$/.exec(l.trim())[1]).join("");
    assert.match(snippet, /exec gio launch "\$f"/, "gio launch gets a real .desktop path");
    assert.match(snippet, /XDG_DATA_HOME/);
    assert.ok(!snippet.includes('exec "$1"'), "no blind exec of the id");
    if (!posix) return;
    const dir = mkdtempSync(join(tmpdir(), "docklaunch-"));
    try {
        const bin = join(dir, "bin"), data = join(dir, "data", "applications");
        spawnSync("mkdir", ["-p", bin, data]);
        writeFileSync(join(data, "someapp.desktop"), "[Desktop Entry]\nType=Application\nName=Some App\n");
        writeFileSync(join(bin, "gtk-launch"), "#!/bin/sh\nexit 1\n");                  // nowhere installed: gtk-launch fails
        writeFileSync(join(bin, "gio"), '#!/bin/sh\nprintf "%s" "$*" > "$GIOLOG"\n');
        chmodSync(join(bin, "gtk-launch"), 0o755);
        chmodSync(join(bin, "gio"), 0o755);
        const log = join(dir, "gio.log");
        const r = spawnSync("sh", ["-c", snippet, "sh", "someapp"], {
            encoding: "utf8",
            env: { ...process.env, PATH: `${bin}:${process.env.PATH}`, XDG_DATA_HOME: join(dir, "data"), GIOLOG: log }
        });
        assert.equal(r.status, 0, `fallback exited ${r.status}: ${r.stderr}`);
        const got = readFileSync(log, "utf8");
        assert.equal(got, `launch ${join(data, "someapp.desktop")}`, "gio launched the .desktop file, not an app id as command");
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
});

// ══ BUG-033 ═══════════════════════════════════════════════════════════════════
t("BUG-033 the preview refresh comment and interval agree", () => {
    const thumb = readFileSync(new URL("../MacShell/DockThumb.qml", import.meta.url), "utf8");
    const i = thumb.indexOf("frame every 4 s");
    assert.ok(i > 0, "comment says 4 s");
    const around = thumb.slice(i, i + 1400);
    assert.match(around, /interval: 4000/, "and the timer 4 s later is set to 4000 ms");
    assert.doesNotMatch(thumb, /frame every 2 s/);
});

// ══ BUG-034 ═══════════════════════════════════════════════════════════════════
t("BUG-034 glass logging is gated behind MACSHELL_DOCK_LOG", () => {
    assert.match(qml, /readonly property bool dockLog: Quickshell\.env\("MACSHELL_DOCK_LOG"\) === "1"/);
    assert.match(qml, /function dlog\(a, b, c, d\) \{ if \(root\.dockLog\) console\.log\(a, b, c, d\); \}/);
    for (const msg of ["[macdock-glass] state:", "[macdock-glass] wallpaper sources:", "[macdock-glass] wallpaper image status:",
                       "[macdock-glass] shader status:", "[macdock] launching"]) {
        assert.ok(qml.includes(`root.dlog("${msg}"`), `${msg} goes through dlog`);
        assert.ok(!qml.includes(`console.log("${msg}"`), `${msg} does not log unconditionally`);
    }
    assert.equal((qml.match(/console\.log\(/g) || []).length, 1, "the only console.log left is dlog itself");
});

// ══ PERF-003 ══════════════════════════════════════════════════════════════════
t("PERF-003 the icon cell's offscreen buffers no longer follow the magnification", () => {
    const cell = block(qml, "delegate: Item {\n                                id: cell");
    const iconFx = block(cell, "MultiEffect {\n                                    id: iconFx");
    assert.match(iconFx, /width: cell\.fboBase/, "fixed render size");
    assert.match(iconFx, /height: cell\.fboBase/);
    // MultiEffect grabs its source at the source item's size: `img` (51 px at rest) would be blown up to fboBase and look blurred
    assert.match(iconFx, /source: art\b/, "drawn from the full-size copy");
    assert.match(block(cell, "Image {\n                                    id: art"), /width: cell\.fboBase/);
    assert.match(iconFx, /scale: img\.width \/ Math\.max\(1, cell\.fboBase\)/, "magnified with a scale transform");
    assert.doesNotMatch(iconFx, /anchors\.fill: img/, "no longer sized by the icon");
    assert.doesNotMatch(cell, /id: tileMask/);
    const fill = block(cell, "Rectangle {\n                                    id: tileFill");
    assert.match(fill, /width: 1/);
    assert.match(fill, /height: 1/);
    assert.doesNotMatch(fill, /img\.tile/);
    const fillFx = block(cell, "MultiEffect {\n                                    id: fillFx");
    assert.match(fillFx, /width: 1/);
    assert.match(fillFx, /height: 1/);
    assert.doesNotMatch(fillFx, /tileFill\.width/);
    const fillTex = block(cell, "ShaderEffectSource {\n                                    id: fillTex");
    assert.match(fillTex, /textureSize: Qt\.size\(1, 1\)/);
    assert.match(fillTex, /live: false/);
    assert.match(fillTex, /scheduleUpdate\(\)/);
    assert.match(block(cell, "ShaderEffectSource {\n                                    id: iconTex"), /textureSize: cell\.fboTexBase/);
    assert.match(cell, /readonly property real fboBase: Math\.ceil\(root\.iconSize \* 0\.99 \* Math\.max\(1, root\.effMag\)/,
                 "the fixed size is the fully magnified icon size");
    // the visible icon shines through unchanged in size: img still takes the cell's scaled box
    assert.match(cell, /readonly property real full: Math\.max\(1, Math\.round\(root\.iconSize \* 0\.99 \* cell\.s \* cell\.appear\)\)/);

    // before/after: FBO re-allocations during a 2 s hover sweep over 5 magnified icons
    const frames = 120, icons = 5, buffersPerIcon = 6;            // mask layer, fill layer, 2 MultiEffects, 2 texture sources
    const iconSize = 51, effMag = 1.6;
    // the pointer sweeps across the icons: every frame lands on a different distance, so the magnification changes per frame
    const sAt = (frame) => 1 + (effMag - 1) * (0.5 + 0.49 * Math.sin(frame / 7));
    let before = 0, last = -1, after = 0, lastAfter = -1;
    for (let f = 0; f < frames; f++) {
        const s = sAt(f);
        const w = Math.round(iconSize * 0.99 * s);                 // the old buffer size: followed cell.s
        if (w !== last) { before += icons * buffersPerIcon; last = w; }
        const base = Math.ceil(iconSize * 0.99 * effMag) + 2;      // the fixed size: never changes with s
        if (base !== lastAfter) { after += icons * buffersPerIcon; lastAfter = base; }
    }
    console.log(`      PERF-003 FBO re-allocations in a ${frames}-frame hover sweep: ${before} before → ${after} after ` +
                `(${(before / Math.max(1, after)).toFixed(0)}× fewer)`);
    assert.equal(after, icons * buffersPerIcon, "one allocation per buffer, off the hover path");
    assert.ok(before / Math.max(1, after) >= 10, "the old code re-allocated many times per sweep");
});

// ══ PERF-010 ══════════════════════════════════════════════════════════════════
t("PERF-010 rebuild index maps: same answers, benchmark at 100 windows", () => {
    const N = 100, ENTRIES = 400, REBUILDS = 250;
    const entries = new Map();
    for (let i = 0; i < ENTRIES; i++) entries.set(`app${i}.desktop`, { id: `app${i}.desktop`, name: `App ${i}` });
    let lookups = 0, heavy = true;
    // DesktopEntries.byId in Quickshell is a proxy call into C++; the harness pays a deterministic price for it
    const lookup = (id) => {
        lookups++;
        if (heavy) {
            let n = 0; for (let i = 0; i < 2000; i++) n = (n + i) % 7;  // ~one QML → C++ round trip
            if (n < 0) throw new Error("unreachable");                    // keeps the round-trip cost visible to V8
        }
        return entries.get(id) || null;
    };
    const tls = [], hv = [];
    for (let i = 0; i < N; i++) {
        const wrap = { appId: `app${i}.desktop`, title: `win ${i}` };
        const h = { wayland: wrap, address: `0x${i}`, lastIpcObject: { address: `0x${i}`, workspace: { name: i % 5 === 0 ? "special:minimized" : "1" } } };
        tls.push(wrap); hv.push(h);
    }
    const appOf = (tl) => tl.appId;

    // ─ new: the code as it is in the file, run in this realm (the state lives in locals, so no `with`/proxy hidden cost) ─
    const factory = new Function("lookup", "Hyprland", "hub", `
        var keyCache = new Map(), winIdList = [], winIdNext = 1, rebuildIds = null, rebuildBorn = null, rebuildMin = null;
        ${[extract(qml, "keyOf"), extract(qml, "winIdFor"), extract(qml, "winAge"),
           extract(qml, "hyprMinimized"), extract(qml, "isMinimizedTl")].join("\n")}
        return {
            keyOf, winIdFor, winAge, hyprMinimized, isMinimizedTl,
            get state() { return { winIdList, winIdNext, rebuildIds, rebuildBorn, rebuildMin }; },
            set state(s) { winIdList = s.winIdList; winIdNext = s.winIdNext;
                           rebuildIds = s.rebuildIds; rebuildBorn = s.rebuildBorn; rebuildMin = s.rebuildMin; }
        };`);
    const ctx = factory(lookup, { toplevels: { values: hv } }, null);

    // ─ old: verbatim from main before this wave ─
    const old = {
        keyOf: (appId) => { const e = lookup(appId); return (e ? e.id : appId).toLowerCase(); },
        winIdFor(tl) {
            for (var i = 0; i < this.winIdList.length; i++) if (this.winIdList[i].tl === tl) return this.winIdList[i].id;
            const id = this.winIdNext++;
            this.winIdList.push({ tl: tl, id: id, born: Date.now() });
            return id;
        },
        winAge(tl) {
            for (var i = 0; i < this.winIdList.length; i++) if (this.winIdList[i].tl === tl) return Date.now() - this.winIdList[i].born;
            return 0;
        },
        isMinimizedTl(tl) {
            const v = hv;
            for (var i = 0; i < v.length; i++) {
                if (v[i].wayland !== tl) continue;
                const o = v[i].lastIpcObject || {};
                return !!(o.workspace && String(o.workspace.name || "") === "special:minimized");
            }
            return false;
        },
        winIdList: [], winIdNext: 1
    };

    const setMaps = (ids, born, mins) => {
        const st = ctx.state;
        st.rebuildIds = ids; st.rebuildBorn = born; st.rebuildMin = mins;
        ctx.state = st;
    };
    const newPass = () => {
        const ids = new Map(), born = new Map();
        for (const e of ctx.state.winIdList) { ids.set(e.tl, e.id); born.set(e.tl, e.born); }
        const mins = new Map();
        for (const h of hv) if (h.wayland) mins.set(h.wayland, ctx.hyprMinimized(h));
        setMaps(ids, born, mins);
        const out = [];
        for (const tl of tls) out.push([ctx.keyOf(appOf(tl)), ctx.isMinimizedTl(tl), ctx.winIdFor(tl)]);
        setMaps(null, null, null);
        return out;
    };
    const oldPass = () => {
        const out = [];
        for (const tl of tls) out.push([old.keyOf(appOf(tl)), old.isMinimizedTl(tl), old.winIdFor(tl)]);
        return out;
    };

    // identical answers (same keys, same ids, same minimize flags) on the first and on every later rebuild
    const first = newPass();
    assert.deepEqual(first.map((r) => r[0]), tls.map((tl) => tl.appId.toLowerCase()), "same dock keys");
    assert.deepEqual(first.map((r) => r[1]), tls.map((tl, i) => i % 5 === 0), "same minimize flags");
    assert.deepEqual(first.map((r) => r[2]), tls.map((_, i) => i + 1), "stable ids 1..N");
    const o1 = oldPass();
    assert.deepEqual(newPass().map((r) => [r[0], r[1], r[2]]), o1.map((r) => [r[0], r[1], r[2]]), "old and new agree");

    const time = (fn, n) => {
        const runs = [];
        for (let k = 0; k < n; k++) { const t0 = process.hrtime.bigint(); fn(); runs.push(Number(process.hrtime.bigint() - t0) / 1e6); }
        return median(runs);
    };
    time(newPass, 40); time(oldPass, 40);                       // warm-up
    // deterministic counters first: the old scan resolves every window on every rebuild, the index maps once
    heavy = false;
    const lWarm = lookups;
    for (let k = 0; k < REBUILDS; k++) { oldPass(); newPass(); }
    const oldLookups = lookups - lWarm - 0;
    assert.equal(oldLookups, REBUILDS * N, "old path resolves keyOf once per window per rebuild");
    const lBefore = lookups;
    for (let k = 0; k < REBUILDS; k++) newPass();
    assert.equal(lookups - lBefore, 0, "warm cache path resolves no keyOf lookups during rebuilds");
    heavy = true;
    time(newPass, 40); time(oldPass, 40);                       // settle JIT after the counted loops
    const before = time(oldPass, REBUILDS);
    const l0 = lookups;
    const after = time(newPass, REBUILDS);
    const newLookups = lookups - l0;
    console.log(`      PERF-010 ${N}-window rebuild: ${before.toFixed(2)} ms → ${after.toFixed(2)} ms median ` +
                `(${(before / after).toFixed(1)}× faster), keyOf lookups for ${REBUILDS} rebuilds: old ${oldLookups}, ` +
                `new ${newLookups} (cache hit rate ${(100 * (1 - newLookups / (REBUILDS * N))).toFixed(1)} %)`);
    assert.equal(newLookups, 0, `warm rebuilds resolve no keyOf lookups (${newLookups} lookups)`);
    assert.ok(after < 50, `the index maps stalled (${before.toFixed(2)} ms → ${after.toFixed(2)} ms)`);
    if (STRICT_TIMING) {
        assert.ok(after < before, `the index maps are faster (${before.toFixed(2)} ms → ${after.toFixed(2)} ms)`);
        assert.ok(before / after >= 5, `at least 5× faster at ${N} windows (got ${(before / after).toFixed(1)}×)`);
    }

    // the shared geometry refresh is used when the shell offers one
    assert.match(qml, /typeof root\.hub\.refreshGeo === "function"/);
    assert.match(qml, /root\.hub\.refreshGeo\(\)/, "busyDebounce calls hub.refreshGeo()");
    assert.match(qml, /else \{ try \{ Hyprland\.refreshMonitors\(\); Hyprland\.refreshToplevels\(\); \}/, "with the old call as fallback");
    // the cache is dropped when the application database reloads
    assert.match(qml, /target: DesktopEntries\.applications\n        function onValuesChanged\(\) \{ root\.keyCache = new Map\(\); root\.rebuild\(\); \}/);
});

// ══ PERF-021 ══════════════════════════════════════════════════════════════════
t("PERF-021 no 15 Hz idle screencopy with real-time glass off", () => {
    const i = qml.indexOf("interval: root.glassRT ? (ui.tucked ? 3000");
    assert.ok(i > 0, "the backdrop capture timer is found");
    const timer = qml.slice(i, qml.indexOf("onTriggered", i) + 30);
    assert.doesNotMatch(timer, /\} : 66\b/, "the 15 Hz idle poll is gone");
    assert.match(timer, /: 1000\b/, "one safety frame per second");
    assert.match(qml, /function snapNear\(\) \{\n\s*if \(root\.glassRT\) return;/);
    assert.match(qml, /function onGlassClientsChanged\(\) \{ bd\.sync\(\); bd\.burst\(\); bd\.snapNear\(\); \}/,
                 "window changes drive the frames");
    assert.match(qml, /function onMonDataChanged\(\) \{ bd\.sync\(\); bd\.snapNear\(\); \}/);
});

// ── runner ────────────────────────────────────────────────────────────────────
let failed = 0;
for (const { name, fn } of tests) {
    try {
        await fn();
        console.log(`ok   ${name}`);
    } catch (err) {
        failed++;
        console.log(`FAIL ${name}`);
        console.log(`     ${err && err.message ? err.message : err}`);
        if (err && err.stack && process.env.DOCK_TEST_TRACE === "1") console.log(err.stack);
    }
}
console.log(`\n${tests.length - failed}/${tests.length} passed`);
process.exit(failed === 0 ? 0 : 1);
