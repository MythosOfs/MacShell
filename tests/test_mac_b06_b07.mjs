// Regression tests for MAC-027..MAC-034 (lock-screen primary, notifications, Night Shift, Sleep, Activity Monitor, Bluetooth pane).
// JS that lives inside QML is cut out of the file and run against fakes; the rest are wiring guards.
import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, mkdirSync, writeFileSync, chmodSync, existsSync, rmSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { loadSources } from "../scripts/gen-settings-index.mjs";
import { qmlSource } from "./qml_source.mjs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const between = (text, start, end) => {
    const a = text.indexOf(start);
    assert.ok(a >= 0, `marker not found: ${start}`);
    const b = text.indexOf(end, a + start.length);
    assert.ok(b >= 0, `end marker not found: ${end}`);
    return text.slice(a, b);
};

// MAC-027: a vanished primary output is replaced, so some screen still shows the login column
{
    const src = between(read("MacLock/shell.qml"), "function hasScreen(name)", "Component.onCompleted: { pickPrimary();");
    const make = new Function("Quickshell", "Hyprland", "initial",
        `var primary = initial;\nvar primaryFallback = false;\n${src}\nreturn { pickPrimary, get: () => primary, setFallback: v => { primaryFallback = v; }, fallback: () => primaryFallback };`);
    const scr = (...names) => ({ screens: names.map(name => ({ name })) });
    // dock unplugged: DP-1 is gone, Hyprland still reports it as focused for a moment
    let lock = make(scr("eDP-1"), { focusedMonitor: { name: "DP-1" } }, "DP-1");
    lock.pickPrimary();
    assert.equal(lock.get(), "eDP-1");
    // focus already moved to a remaining output: that one wins
    lock = make(scr("eDP-1", "HDMI-A-1"), { focusedMonitor: { name: "HDMI-A-1" } }, "DP-1");
    lock.pickPrimary();
    assert.equal(lock.get(), "HDMI-A-1");
    // a primary that is still there is kept (focus changes do not move the login column)
    lock = make(scr("eDP-1", "DP-1"), { focusedMonitor: { name: "eDP-1" } }, "DP-1");
    lock.pickPrimary();
    assert.equal(lock.get(), "DP-1");
    // first pick still follows the focused monitor
    lock = make(scr("eDP-1", "DP-1"), { focusedMonitor: { name: "DP-1" } }, "");
    lock.pickPrimary();
    assert.equal(lock.get(), "DP-1");
    // a screen-0 fallback (Hyprland had not reported focus yet) yields to the real focused monitor
    lock = make(scr("eDP-1", "DP-1"), { focusedMonitor: { name: "DP-1" } }, "eDP-1");
    lock.setFallback(true);
    lock.pickPrimary();
    assert.equal(lock.get(), "DP-1");
    assert.equal(lock.fallback(), false);
    assert.match(read("MacLock/shell.qml"), /target: Quickshell; function onScreensChanged\(\) \{ root\.pickPrimary\(\); \}/);
}

const bar = qmlSource("MacBar.qml", "root.");

// MAC-028: notification app / summary / body are plain text (no Rich Text from unescaped client strings)
{
    const body = between(read("MacShell/NotifBody.qml"), "Item {", "id: extrasWrap");
    for (const t of ['text: nb.urgency === 2 ? I18n.tr("TIME SENSITIVE") : nb.app', "text: nb.summary", "text: nb.body"]) {
        const block = between(body, t, "}");
        assert.ok(block.includes("textFormat: Text.PlainText"), `${t} must render as plain text`);
    }
}

// MAC-029: a notification pushed out of the 60-entry history is released from the server
{
    const overflow = between(bar, "while (notifHist.count > 60) {", "notifToasts.insert(0, rec)");
    assert.ok(/\.expire\(\)/.test(overflow), "history overflow must expire() the dropped notification");
    assert.ok(overflow.indexOf("delete root.notifRefs[old]") >= 0);
}

// MAC-030: moving the Colour Temperature slider restarts hyprsunset with the new -t
{
    assert.match(bar, /onNightTempChanged: nightTempApply\.restart\(\)/);
    const t = between(bar, "id: nightTempApply", "}\n");
    // BUG-017 (Item 546): the restart flag is dropped once the old hyprsunset has exited, not in the same breath
    assert.ok(t.includes("root.nightRestart = true"), "restart must keep nightProc's running binding");
    assert.match(bar, /id: nightProc;[^\n]*wanted: root\.nightOn; paused: root\.nightRestart\s*\n\s*onExited: root\.nightRestart = false/,
        "nightProc starts again only after the old process exited");
    assert.match(bar, /running: wanted && !paused/);
}

// MAC-031: every long-running watcher restarts after it ended on its own
for (const [file, id] of [["MacShell/MacBar.qml", "gsettingsMonitor"], ["MacShell/MacBar.qml", "appMenuBridge"],
                          ["MacShell/Desktop.qml", "deskWatch"], ["MacShell/MacDock.qml", "trashWatch"]]) {
    const q = read(file);
    assert.ok(q.includes(`running: ${id}Retry.active && ${id}Retry.wanted`), `${file}: ${id} must run through WatcherRetry`);
    assert.ok(q.includes(`onExited: ${id}Retry.exited()`), `${file}: ${id} must report its exit`);
    assert.ok(q.includes(`id: ${id}Retry`), `${file}: ${id}Retry missing`);
}

// MAC-032: Sleep suspends only after a successful lock (fail closed), and says so when it could not lock
{
    const fn = between(bar, "function sleepMachine() {", "function logOut()");
    let cmd = null;
    new Function("sh", "I18n", `${fn}\nsleepMachine();`)(c => { cmd = c; }, { tr: s => s });
    assert.ok(cmd && cmd.includes("lock-via-ipc.sh"));
    const run = lockExit => {
        const home = mkdtempSync(join(tmpdir(), "macshell-sleep-"));
        try {
            mkdirSync(join(home, ".config/quickshell/MacLock"), { recursive: true });
            writeFileSync(join(home, ".config/quickshell/MacLock/lock-via-ipc.sh"), `exit ${lockExit}\n`);
            const bin = join(home, "bin");
            mkdirSync(bin);
            for (const tool of ["systemctl", "notify-send", "sleep"]) {
                writeFileSync(join(bin, tool), `#!/bin/sh\necho "${tool} $*" >> "$HOME/log"\n`);
                chmodSync(join(bin, tool), 0o755);
            }
            const r = spawnSync("sh", ["-c", cmd], { env: { HOME: home, PATH: `${bin}:/usr/bin:/bin` }, encoding: "utf8" });
            assert.equal(r.error, undefined);
            return existsSync(join(home, "log")) ? readFileSync(join(home, "log"), "utf8") : "";
        } finally {
            rmSync(home, { recursive: true, force: true });
        }
    };
    const failed = run(1);
    assert.ok(!failed.includes("systemctl"), `suspended although the lock failed:\n${failed}`);
    assert.ok(failed.includes("notify-send"), "a failed lock must be reported");
    const ok = run(0);
    assert.ok(ok.includes("systemctl suspend"), `did not suspend after a good lock:\n${ok}`);
    assert.ok(!ok.includes("notify-send"));
}

// MAC-033: Activity Monitor keeps processes whose name has spaces (Firefox's "Web Content", "Isolated Web Co")
{
    const dialogs = read("MacShell/SystemDialogs.qml");
    const proc = between(dialogs, "id: procPoll", "onActTabChanged");
    for (const m of proc.matchAll(/ps -eo ([^ ]+)/g)) assert.ok(m[1].endsWith(",comm="), `comm= must be the last column: ${m[1]}`);
    const handler = between(proc, "onRead: data => {", "root.procList = out;");
    const parse = new Function("data", `${handler.replace("onRead: data => {", "")}\nreturn out;`);
    const out = parse("  123  1.0  2.0  4096 Web Content\n    7  0.0  0.1   512 systemd\n 4242 12.5 3.3 204800 Isolated Web Co\n");
    assert.deepEqual(out.map(p => [p.pid, p.name, p.cpu, p.mem, p.rssMb]),
        [[123, "Web Content", 1, 2, 4], [7, "systemd", 0, 0.1, 1], [4242, "Isolated Web Co", 12.5, 3.3, 200]]);
}

// MAC-034: the Bluetooth pane no longer calls the removed bar.refreshBt(), and still scans on open
{
    const settings = Object.values(loadSources()).join("\n");
    assert.ok(!settings.includes("refreshBt"), "bar.refreshBt() was removed from MacBar");
    assert.ok(!bar.includes("refreshBt"));
    assert.ok(settings.includes("Component.onCompleted: { if (bar) bar.scanBt(); }"));
}

console.log("ok");
