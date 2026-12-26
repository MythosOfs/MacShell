// Settings pages: the commands behind Lock Screen Now, Firewall, Clear Cache and the cursor theme, the light-mode text
// contrast and the language list. Every command runs with an empty environment and a stub-only PATH.
//   node tests/test_r13_w2_settings.mjs      (SETTINGS_SRC=<checkout> tests another tree)
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, test } from "node:test";
import vm from "node:vm";

const SRC = process.env.SETTINGS_SRC || new URL("..", import.meta.url).pathname;
const read = (f) => readFileSync(join(SRC, "MacShell", f), "utf8");
const tmp = mkdtempSync(join(tmpdir(), "r13w2-"));
after(() => rmSync(tmp, { recursive: true, force: true }));

// the JS array literal that starts at the first "[" after `mark`
function argv(src, mark, scope = {}) {
    const at = src.indexOf(mark);
    assert.ok(at >= 0, `${mark} missing`);
    const from = src.indexOf("[", at);
    for (let to = src.indexOf("]", from); to > 0; to = src.indexOf("]", to + 1)) {
        try { return Array.from(vm.runInNewContext(src.slice(from, to + 1), scope)); } catch (e) { if (e.name !== "SyntaxError") throw e; }
    }
    assert.fail(`${mark}: no array`);
}
let n = 0;
// a fresh HOME plus a PATH that holds only the named real tools and the given stub scripts
function box(tools, stubs = {}) {
    const root = join(tmp, String(n++)), home = join(root, "home"), bin = join(root, "bin");
    mkdirSync(home, { recursive: true });
    mkdirSync(bin);
    for (const t of tools) symlinkSync(["/usr/bin/", "/bin/"].map((d) => d + t).find(existsSync), join(bin, t));
    for (const [name, body] of Object.entries(stubs)) writeFileSync(join(bin, name), `#!/bin/sh\n${body}\n`, { mode: 0o755 });
    return {
        home,
        put(f, text = "x") { mkdirSync(dirname(join(home, f)), { recursive: true }); writeFileSync(join(home, f), text); return join(home, f); },
        run(cmd, env = {}) {
            const r = spawnSync("/bin/sh", cmd.slice(1), { env: { HOME: home, PATH: bin, ...env }, encoding: "utf8", timeout: 10000 });
            assert.equal(r.error, undefined);
            return r.stdout;
        },
    };
}

test("Lock Screen Now locks through the helper although the MacLock daemon is running", () => {
    const src = read("SettingsPaneClockLock.qml");
    const b = box(["sh"], { pgrep: "exit 0", qs: "echo started-second-daemon" });
    b.put(".config/quickshell/MacLock/lock-via-ipc.sh", "echo locked\n");
    assert.equal(b.run(argv(src.slice(src.indexOf('I18n.tr("Lock Screen Now")')), "execDetached(")), "locked\n");
});

test("Firewall reports what a normal user can really find out", () => {
    const state = (stubs, conf) => {
        const b = box(["sh", "grep", "head"], stubs);
        const cmd = argv(read("SettingsPaneSystem.qml").split("id: fwProc")[1], "command:");
        if (cmd.length > 4) cmd[4] = conf === undefined ? join(b.home, "missing") : b.put("ufw.conf", conf);
        return b.run(cmd).trim();
    };
    const ufw = "echo 'ERROR: You need to be root' >&2; exit 1";
    const up = (unit) => `[ "$3" = ${unit} ]`;
    assert.equal(state({ ufw, systemctl: up("ufw") }, "# ENABLED=no\nENABLED=yes\n"), "active");
    assert.equal(state({ ufw, systemctl: up("ufw") }, "ENABLED=no\n"), "inactive");     // the oneshot unit stays active
    assert.equal(state({ ufw, systemctl: "exit 3" }, "ENABLED=yes\n"), "admin");
    assert.equal(state({ ufw, systemctl: up("ufw") }), "admin");
    assert.equal(state({ ufw, "firewall-cmd": "echo running", systemctl: "exit 3" }, "ENABLED=no\n"), "active");
    assert.equal(state({ "firewall-cmd": "exit 252", systemctl: up("firewalld") }), "active");
    assert.equal(state({ "firewall-cmd": "exit 252", systemctl: "exit 3" }), "inactive");
    assert.equal(state({ systemctl: "exit 3" }), "none");
});

test("Sharing names the computer although the hostname tool is not installed", () => {
    const cmd = argv(read("SettingsPaneSystem.qml").split("id: shProbe")[1], "command:");
    const out = box(["sh"], { uname: '[ "$1" = -n ] && echo studio', systemctl: "exit 3", pgrep: "exit 1" }).run(cmd);
    assert.deepEqual(out.trim().split("\t"), ["studio", "inactive", "inactive", "inactive"]);
});

test("Clear Cache keeps the glass video on screen, one being written, and other caches", () => {
    const left = (keepName, building) => {
        const b = box(["sh", "rm"]);
        const c = ".cache/macshell/";
        for (const f of ["glass/now.mp4", "glass/old.mp4", "glass/new.part.mp4", "canvas/a.mp4", "thumbs/a.jpg", "frames/still.png", "anim/v.mp4"]) b.put(c + f);
        const cmd = argv(read("SettingsPaneSystem.qml").split("id: clearCacheProc")[1], "command:", { keep: keepName && join(b.home, c, "glass", keepName), building });
        b.run(cmd);
        return readdirSync(join(b.home, c), { recursive: true }).filter((f) => f.includes("/")).sort();
    };
    assert.deepEqual(left("now.mp4", false), ["anim/v.mp4", "frames/still.png", "glass/now.mp4"]);
    assert.deepEqual(left("", false), ["anim/v.mp4", "frames/still.png"]);
    assert.deepEqual(left("now.mp4", true), ["anim/v.mp4", "frames/still.png", "glass/new.part.mp4", "glass/now.mp4", "glass/old.mp4"]);
});

test("The cursor size keeps the user's cursor theme", () => {
    const src = read("SettingsPaneSystem.qml");
    const theme = (stubs, env) => box(["sh", "cat", "tr"], stubs).run(argv(src.split("id: accReadProc")[1], "command:", { accPaneCol: { accStateFile: "/nonexistent" } }), env).split("\n---\n")[3]?.trim();
    assert.equal(theme({ gsettings: "echo \"'Bibata Modern'\"" }), "Bibata Modern");
    assert.equal(theme({ gsettings: "echo \"'Bibata Modern'\"" }, { XCURSOR_THEME: "Env" }), "Env");
    assert.equal(theme({}), "default");
    const call = argv(src, 'execDetached(["hyprctl", "setcursor"', { accPaneCol: { cursorTheme: "Bibata Modern", cursorSize: 32 }, String });
    assert.deepEqual(call, ["hyprctl", "setcursor", "Bibata Modern", "32"]);
});

test("Text colours of the light and dark palette are readable (4.5:1) on every page background", () => {
    const src = read("SettingsWindow.qml");
    const Qt = { rgba: (r, g, b, a) => [r, g, b, a] };
    const colour = (name, dark) => {
        const m = new RegExp(`property color ${name}: (.+?)(?:\\s+//.*)?$`, "m").exec(src);
        assert.ok(m, `${name} missing`);
        const v = vm.runInNewContext(m[1], { dark, Qt });
        return typeof v === "string" ? [1, 3, 5].map((i) => parseInt(v.slice(i, i + 2), 16) / 255).concat(1) : v;
    };
    const lum = (c) => c.slice(0, 3).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
    const ratio = (fg, bg) => {
        const [a, b] = [lum(bg.slice(0, 3).map((v, i) => fg[i] * fg[3] + v * (1 - fg[3]))), lum(bg)].sort((x, y) => y - x);
        return (a + 0.05) / (b + 0.05);
    };
    const check = (names, dark) => {
        for (const name of names) for (const bg of ["card", "contentSolid", "sidebar"]) {
            const r = ratio(colour(name, dark), colour(bg, dark));
            assert.ok(r >= 4.5, `${dark ? "dark" : "light"} ${name} on ${bg}: ${r.toFixed(2)}`);
        }
    };
    check(["text", "text2", "danger", "ok", "warn", "info"], false);
    check(["text", "text2", "ok", "warn"], true);       // dark red and blue stay the macOS system colours
});

test("Every shipped language can be picked", () => {
    const src = read("SettingsPaneGeneral.qml").split('I18n.tr("Language")')[1];
    const codes = argv(src, "codes:"), names = argv(src, "model:");
    assert.equal(names.length, codes.length);
    for (const f of readdirSync(join(SRC, "shared/lang")).filter((f) => f.endsWith(".js"))) assert.ok(codes.includes(f.slice(0, -3)), f);
});

test("The keyboard page names the active layout", () => {
    const m = read("SettingsPaneInput.qml").match(/readonly property string layoutName: (\{[\s\S]*?\n {12}\})/);
    assert.ok(m, "layoutName missing");
    const name = (bar) => vm.runInNewContext(`(function()${m[1]})()`, { root: { bar } });
    const kbLayouts = [{ name: "English (US)" }, { name: "German" }];
    assert.equal(name({ kbLayouts, kbIndex: 1 }), "German");
    assert.equal(name({ kbLayouts: [], kbIndex: 0 }), "");
    assert.equal(name(null), "");
    assert.doesNotMatch(read("SettingsPaneInput.qml"), /I18n\.tr\("Layout: "\) \+ "us"/);
});
