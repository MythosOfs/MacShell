// Tests notification icon resolution, stack-tag replacement, the hover-pause clock and click-to-focus in MacBar.qml.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { hostFunction, qmlSource } from "./qml_source.mjs";

const qml = qmlSource("MacBar.qml", "root.") + "\n" + readFileSync(new URL("../MacShell/NotificationPopups.qml", import.meta.url), "utf8");
const FileUrl = (() => {
    const src = readFileSync(new URL("../shared/FileUrl.js", import.meta.url), "utf8").replace(/^\s*\.pragma\s+library\s*/m, "");
    const ctx = vm.createContext({ encodeURI });
    vm.runInContext(src, ctx, { filename: "shared/FileUrl.js" });
    return ctx;
})();

function fn(name, ...globals) {
    const marker = `function ${name}(`;
    const sigStart = qml.indexOf(marker);
    assert.ok(sigStart >= 0, `Could not find ${marker}`);
    const paramsEnd = qml.indexOf(")", sigStart + marker.length);
    const params = qml.slice(sigStart + marker.length, paramsEnd).split(",").map((s) => s.trim()).filter(Boolean);
    const bodyStart = qml.indexOf("{", paramsEnd);
    let depth = 0;
    for (let i = bodyStart; i < qml.length; i++) {
        if (qml[i] === "{") depth++;
        else if (qml[i] === "}" && --depth === 0) return globals.includes("root") ? hostFunction([...params, ...globals], qml.slice(bodyStart + 1, i)) : new Function(...params, ...globals, qml.slice(bodyStart + 1, i));
    }
    throw new Error(`Unclosed function ${name}`);
}

const iconFileFn = fn("notifIconFile", "FileUrl");
const iconFile = (s) => iconFileFn(s, FileUrl);
const iconNameFn = fn("notifIconName", "Quickshell");
const iconRefFn = fn("notifIconRef", "root");
const deskFn = fn("notifDesktopEntry", "DesktopEntries");
const choicesFn = fn("notifIconChoices", "root", "DesktopEntries");
const stackKey = fn("notifStackKey");
const lifeTick = fn("notifLifeTick");
const windowForFn = fn("notifWindowFor", "root");
const receiveFn = fn("notifReceive", "root", "NotificationUrgency", "notifHist", "notifToasts", "notifIndex", "Qt");
const closedFn = fn("notifHandleClosed", "root", "notifToastRemove", "notifIndex", "notifHist");

// ── icon resolution ──
const THEME = new Set(["firefox", "com.foo.Bar", "spotify-client", "discord", "dialog-information"]);
function makeEnv(entries) {
    const calls = { iconPath: 0, byId: [] };
    const Quickshell = { iconPath(nm, check) { calls.iconPath++; assert.equal(check, true); return THEME.has(nm) ? `image://icon/${nm}` : ""; } };
    const DesktopEntries = {
        byId(id) { calls.byId.push(id); return entries.find((e) => e.id.toLowerCase() === id.toLowerCase()) || null; },
        heuristicLookup(name) {
            return this.byId(name) || entries.find((e) => (e.startupClass || "").toLowerCase() === name.toLowerCase()) || null;
        },
    };
    const root = { notifIconCache: {}, notifIconCacheSize: 0 };
    root.notifIconFile = (s) => iconFile(s);
    root.notifIconName = (s) => iconNameFn(s, Quickshell);
    root.notifIconRef = (s) => iconRefFn(s, root);
    root.notifDesktopEntry = (h) => deskFn(h, DesktopEntries);
    root.notifIconChoices = (n) => choicesFn(n, root, DesktopEntries);
    return { root, calls };
}

// file paths and URIs: only plain image files, encoded, nothing that walks out or reads devices
assert.equal(iconFile("/usr/share/icons/a b/x.png"), "file:///usr/share/icons/a%20b/x.png");
assert.equal(iconFile("file:///home/u/My%20Pics/av.JPG"), "file:///home/u/My%20Pics/av.JPG");
assert.equal(iconFile("file://localhost/opt/app/icon.svg"), "file:///opt/app/icon.svg");
assert.equal(iconFile("file:/opt/app/icon.svgz"), "file:///opt/app/icon.svgz");
assert.equal(iconFile("/snap/spotify/80/usr/share/spotify/icons/spotify-linux-128.png"),
    "file:///snap/spotify/80/usr/share/spotify/icons/spotify-linux-128.png");
assert.equal(iconFile("/tmp/x#y.png"), "file:///tmp/x%23y.png");
for (const bad of ["/usr/share/../../etc/x.png", "file:///a/%2e%2e/b.png", "/a/./b.png", "/proc/self/fd/0.png", "/dev/stdin.png",
    "/sys/x.png", "/etc/passwd", "relative/x.png", "file://evil.host/x.png", "/a\nb.png", "file:///%E0%A4%A.png", "", null,
    "/" + "a".repeat(1100) + ".png"]) {
    assert.equal(iconFile(bad), "", `must reject ${JSON.stringify(bad)}`);
}

// theme names: checked with iconPath(name, true); path-like or URL-breaking names never reach it
{
    const { root, calls } = makeEnv([]);
    assert.equal(root.notifIconName("firefox"), "image://icon/firefox");
    assert.equal(root.notifIconName("nope"), "");
    const before = calls.iconPath;
    for (const bad of ["a/b", "x?fallback=y", "x#y", "x%2fy", "", "  ", "a".repeat(300)]) assert.equal(root.notifIconName(bad), "");
    assert.equal(calls.iconPath, before);
    assert.equal(root.notifIconRef("/usr/x.png"), "file:///usr/x.png");
    assert.equal(root.notifIconRef("file:///usr/x.png"), "file:///usr/x.png");
    assert.equal(root.notifIconRef("discord"), "image://icon/discord");
}

const entries = [
    { id: "com.foo.Bar", icon: "com.foo.Bar", startupClass: "bar" },                 // Flatpak
    { id: "spotify_spotify", icon: "/snap/spotify/80/icon.png", startupClass: "Spotify" }, // Snap: absolute Icon=
    { id: "firefox", icon: "firefox", startupClass: "firefox" },
];
const N = (o) => ({ image: "", appIcon: "", desktopEntry: "", appName: "", ...o });

{
    const { root, calls } = makeEnv(entries);
    // explicit image-data wins, app icon becomes the fallback
    assert.deepEqual(root.notifIconChoices(N({ image: "image://qsimage/12/3", appIcon: "firefox" })),
        { icon: "image://qsimage/12/3", alt: "image://icon/firefox" });
    // image-path with a plain path (Quickshell wraps it in image://icon/) is loaded as a file, off the UI thread
    assert.deepEqual(root.notifIconChoices(N({ image: "image://icon//home/u/avatar.png", appName: "Firefox" })),
        { icon: "file:///home/u/avatar.png", alt: "image://icon/firefox" });
    // image-path naming a theme icon that does not exist: skipped instead of the purple/black "missing" checker
    assert.deepEqual(root.notifIconChoices(N({ image: "image://icon/no-such-icon", appIcon: "discord" })),
        { icon: "image://icon/discord", alt: "" });
    // image-path file: URI is validated too
    assert.deepEqual(root.notifIconChoices(N({ image: "file:///proc/1/x.png" })), { icon: "", alt: "" });
    // app_icon as a file:// URI (was dropped before: iconPath(…, true) cannot check URIs) with the desktop entry as fallback
    assert.deepEqual(root.notifIconChoices(N({ appIcon: "file:///opt/foo/icon.png", desktopEntry: "com.foo.Bar" })),
        { icon: "file:///opt/foo/icon.png", alt: "image://icon/com.foo.Bar" });
    // app_icon not in the theme → Flatpak desktop-entry (reverse-DNS, sent lowercase with .desktop)
    assert.deepEqual(root.notifIconChoices(N({ appIcon: "bar-symbolic-missing", desktopEntry: "com.foo.bar.desktop" })),
        { icon: "image://icon/com.foo.Bar", alt: "" });
    // Snap: hint is only the snap name, the entry is <snap>_<app> and its Icon= is an absolute path
    assert.deepEqual(root.notifIconChoices(N({ desktopEntry: "spotify", appName: "Spotify" })),
        { icon: "file:///snap/spotify/80/icon.png", alt: "" });
    assert.ok(calls.byId.includes("spotify_spotify"));
    // app name only: heuristic lookup (StartupWMClass), then the lowercased name as a theme icon
    assert.deepEqual(root.notifIconChoices(N({ appName: "Bar" })), { icon: "image://icon/com.foo.Bar", alt: "" });
    assert.deepEqual(root.notifIconChoices(N({ appName: "Discord" })), { icon: "image://icon/discord", alt: "" });
    // nothing usable → "" (NotifBody draws the bell)
    assert.deepEqual(root.notifIconChoices(N({ appName: "Unknown Tool", appIcon: "x/../../y" })), { icon: "", alt: "" });
    // a hostile desktop-entry hint is never looked up
    const n0 = calls.byId.length;
    assert.equal(root.notifDesktopEntry("../../etc/passwd"), null);
    assert.equal(root.notifDesktopEntry("a b"), null);
    assert.equal(calls.byId.length, n0);
}

// cache: positive app lookups are reused, misses are not cached (an app installed later still resolves), size is capped
{
    const { root, calls } = makeEnv(entries);
    root.notifIconChoices(N({ appIcon: "firefox", appName: "Firefox" }));
    const after1 = calls.iconPath;
    root.notifIconChoices(N({ appIcon: "firefox", appName: "Firefox", image: "image://qsimage/1/1" }));
    assert.equal(calls.iconPath, after1, "second lookup must come from the cache");
    root.notifIconChoices(N({ appName: "Nothing" }));
    assert.equal(Object.keys(root.notifIconCache).length, 1);
    for (let i = 0; i < 70; i++) root.notifIconChoices(N({ appIcon: "discord", appName: `Discord ${i}` }));
    assert.ok(root.notifIconCacheSize <= 64 && Object.keys(root.notifIconCache).length <= 64);
}

// ── stack tags ──
assert.equal(stackKey({ appName: "Volume", hints: { "x-canonical-private-synchronous": "volume" } }), "volume\u001fvolume");
assert.equal(stackKey({ appName: "notify-send", hints: { synchronous: "bright" } }), "notify-send\u001fbright");
assert.equal(stackKey({ appName: "Dunstify", hints: { "x-dunst-stack-tag": " build " } }), "dunstify\u001fbuild");
assert.equal(stackKey({ appName: "A", hints: { "x-dunst-stack-tag": "  " } }), "");
assert.equal(stackKey({ appName: "A", hints: {} }), "");
assert.equal(stackKey({ appName: "A" }), "");
assert.notEqual(stackKey({ appName: "A", hints: { synchronous: "t" } }), stackKey({ appName: "B", hints: { synchronous: "t" } }));

function makeListModel() {
    const rows = [];
    return {
        rows,
        get count() { return rows.length; },
        get(i) { return rows[i]; },
        insert(i, rec) { rows.splice(i, 0, { ...rec }); },
        remove(i) { rows.splice(i, 1); },
        move(from, to, n) { rows.splice(to, 0, ...rows.splice(from, n)); },
        setProperty(i, role, val) { rows[i][role] = val; },
    };
}
function makeSignal() {
    const fns = [];
    return { connect(f) { fns.push(f); }, emit() { for (const f of fns) f(); } };
}
function makeNotif(o) {
    const n = {
        appName: "Volume", summary: "", body: "", image: "", appIcon: "", desktopEntry: "", urgency: 1, expireTimeout: 0,
        actions: [], hasInlineReply: false, inlineReplyPlaceholder: "", hints: {}, expired: 0,
        closed: makeSignal(), summaryChanged: makeSignal(), bodyChanged: makeSignal(), actionsChanged: makeSignal(),
        hasInlineReplyChanged: makeSignal(), inlineReplyPlaceholderChanged: makeSignal(),
        ...o,
    };
    n.expire = () => { n.expired++; n.closed.emit(); };
    return n;
}
function makeStackEnv() {
    const hist = makeListModel(), toasts = makeListModel();
    const idxOf = (m, id) => m.rows.findIndex((r) => r.nid === id);
    const root = {
        notifSeq: 0, notifRefs: {}, notifDnd: false, notifOpen: false, notifUnread: 0, notifAppCounts: {}, notifReplyNid: -1,
        activeFocusProfile: null,
        notifExtractActions: () => [],
        notifRequestReplies: () => {},
        notifIconChoices: () => ({ icon: "", alt: "" }),
        notifStackKey: (n) => stackKey(n),
        notifClearReply(id) { if (id === undefined || root.notifReplyNid === id) root.notifReplyNid = -1; },
        notifToastRemove(id) { const i = idxOf(toasts, id); if (i >= 0) toasts.remove(i); },
        notifHandleClosed(id) { closedFn(id, root, root.notifToastRemove, idxOf, hist); },
    };
    const receive = (n, updId) => receiveFn(n, updId, root, { Low: 0, Critical: 2 }, hist, toasts, idxOf, { callLater: (f) => f() });
    root.notifReceive = receive;
    return { hist, toasts, root, receive };
}

// same app + tag: one card, updated in place, popup reused, old notification closed as expired, unread counted once
{
    const { hist, toasts, root, receive } = makeStackEnv();
    const other = makeNotif({ appName: "Mail", summary: "Hi" });
    const v1 = makeNotif({ summary: "Volume 40%", hints: { "x-canonical-private-synchronous": "volume" } });
    const v2 = makeNotif({ summary: "Volume 50%", expireTimeout: 2000, hints: { "x-canonical-private-synchronous": "volume" } });
    receive(v1);
    receive(other);
    receive(v2);
    assert.equal(hist.count, 2);
    assert.equal(toasts.count, 2);
    assert.equal(v1.expired, 1);
    const top = hist.get(0);
    assert.equal(top.nid, 1, "replacement keeps the card's id");
    assert.equal(top.summary, "Volume 50%");
    assert.equal(top.gen, 1);
    assert.equal(top.timeout, 2000);
    assert.equal(toasts.rows.find((r) => r.nid === 1).summary, "Volume 50%");
    assert.equal(toasts.rows.find((r) => r.nid === 1).gen, 1);
    assert.equal(root.notifUnread, 2);
    assert.deepEqual(root.notifAppCounts, { volume: 1, mail: 1 });
    assert.equal(root.notifRefs[1], v2);
    // the old notification's late signals do nothing; the new one still drives the card
    v1.summary = "stale"; v1.summaryChanged.emit();
    assert.equal(hist.get(0).summary, "Volume 50%");
    v2.summary = "Volume 55%"; v2.summaryChanged.emit();
    assert.equal(hist.get(0).summary, "Volume 55%");
    v2.closed.emit();
    assert.equal(toasts.rows.find((r) => r.nid === 1), undefined);
    assert.equal(root.notifRefs[1], undefined);

    // popup already gone: the replacement pops up again (still one card); the card was unread so unread stays
    const v3 = makeNotif({ summary: "Volume 60%", hints: { "x-canonical-private-synchronous": "volume" } });
    receive(v3);
    assert.equal(hist.count, 2);
    assert.equal(toasts.rows.filter((r) => r.nid === 1).length, 1);
    assert.equal(root.notifUnread, 2);

    // a read card (Notification Center was opened since) that gets replaced counts as unread again
    root.notifUnread = 0;
    const v4 = makeNotif({ summary: "Volume 70%", hints: { "x-canonical-private-synchronous": "volume" } });
    receive(v4);
    assert.equal(root.notifUnread, 1);
    assert.equal(hist.count, 2);

    // same tag from another app is a separate card
    receive(makeNotif({ appName: "Other", hints: { "x-canonical-private-synchronous": "volume" } }));
    assert.equal(hist.count, 3);
}

// DND: the replacement updates the card but never brings up a popup
{
    const { hist, toasts, root, receive } = makeStackEnv();
    root.notifDnd = true;
    receive(makeNotif({ summary: "a", hints: { "x-dunst-stack-tag": "t" } }));
    receive(makeNotif({ summary: "b", hints: { "x-dunst-stack-tag": "t" } }));
    assert.equal(hist.count, 1);
    assert.equal(toasts.count, 0);
    assert.equal(hist.get(0).summary, "b");
}

// expireTimeout: Quickshell 0.3.2 passes the D-Bus milliseconds (docs say seconds); both give the same toast life
{
    const { hist, receive } = makeStackEnv();
    receive(makeNotif({ appName: "A", expireTimeout: 5000 }));
    receive(makeNotif({ appName: "B", expireTimeout: 5 }));
    receive(makeNotif({ appName: "C", expireTimeout: -1 }));
    assert.deepEqual([hist.get(2).timeout, hist.get(1).timeout, hist.get(0).timeout], [5000, 5000, 0]);
}

// ── hover pause clock ──
{
    let st = { left: 6000, since: 0 };
    st = lifeTick(st, true, 1000);
    assert.deepEqual(st, { left: 6000, since: 1000 });
    assert.equal(lifeTick(st, true, 5000), st, "running again must not restart the clock");
    st = lifeTick(st, false, 3500);                  // hovered after 2.5 s
    assert.deepEqual(st, { left: 3500, since: 0 });
    assert.equal(lifeTick(st, false, 9000), st, "a second pause signal changes nothing");
    st = lifeTick(st, true, 20000);                  // pointer left after a long hover
    assert.deepEqual(st, { left: 3500, since: 20000 });
    st = lifeTick(st, false, 23400);
    assert.deepEqual(st, { left: 100, since: 0 });
    assert.equal(lifeTick({ left: 100, since: 1 }, false, 99999).left, 0);

    const iv = qml.match(/interval:\s*(Math\.max\(Math\.min\(toast\.life, 1500\), toast\.lifeState\.left\))/);
    assert.ok(iv, "lifeTimer interval binding");
    const interval = new Function("toast", `return ${iv[1]};`);
    assert.equal(interval({ life: 6000, lifeState: { left: 6000 } }), 6000, "first run: the full life");
    assert.equal(interval({ life: 6000, lifeState: { left: 100 } }), 1500, "resume: at least 1.5 s");
    assert.equal(interval({ life: 800, lifeState: { left: 800 } }), 800, "a short app timeout stays short");
    assert.equal(interval({ life: 800, lifeState: { left: 0 } }), 800);

    const rm = qml.match(/readonly property bool lifeRunning:\s*(.+)/);
    const running = new Function("toastArea", "toast", "thov", "root", "barRef", `return (${rm[1]});`);
    const base = [{ visible: true }, { shown: true, leaving: false, nid: 3 }, { hovered: false }, { notifReplyNid: -1 }];
    assert.equal(running(base[0], base[1], base[2], base[3], base[3]), true);
    assert.equal(running(base[0], base[1], { hovered: true }, base[3], base[3]), false);
    assert.equal(running(base[0], { shown: true, leaving: true, nid: 3 }, base[2], base[3], base[3]), false);
    assert.equal(running(base[0], base[1], base[2], { notifReplyNid: 3 }, { notifReplyNid: 3 }), false);
    // the clock is a HoverHandler on the whole popup, so hovering an action button inside it keeps the pause
    assert.ok(/HoverHandler \{ id: thov \}/.test(qml));
    assert.ok(/onLifeRunningChanged: lifeState = (?:root|barRef)\.notifLifeTick\(lifeState, lifeRunning, Date\.now\(\)\)/.test(qml));
}

// ── click → focus the app's window ──
{
    const lookupTable = { "com.foo.bar": entries[0], bar: entries[0], spotify: entries[1], firefox: entries[2] };
    const root = {
        notifDesktopEntry: (h) => deskFn(h, makeEnvDesk()),
        lookup: (c) => lookupTable[String(c).toLowerCase()] || null,
    };
    function makeEnvDesk() {
        return {
            byId: (id) => entries.find((e) => e.id.toLowerCase() === id.toLowerCase()) || null,
            heuristicLookup: (n) => entries.find((e) => e.id.toLowerCase() === n.toLowerCase() || (e.startupClass || "").toLowerCase() === n.toLowerCase()) || null,
        };
    }
    const win = (cls, address, focusHistoryID) => ({ lastIpcObject: { class: cls, address, focusHistoryID } });
    const tls = [
        win("firefox", "0xaaa", 3),
        win("bar", "0xbbb", 5),           // Flatpak app whose window class is its StartupWMClass
        win("firefox", "0xccc", 1),       // most recently used Firefox window
        win("Spotify", "ddd", 2),         // address without 0x
        { wayland: { appId: "com.foo.Bar" }, address: "0xeee" },
    ];
    assert.equal(windowForFn(tls, "firefox", "Firefox", root), "0xccc");
    assert.equal(windowForFn(tls, "com.foo.Bar", "Bar App", root), "0xbbb");
    assert.equal(windowForFn(tls, "spotify", "Spotify", root), "0xddd");
    assert.equal(windowForFn(tls, "", "Unknown", root), "");
    assert.equal(windowForFn([win("firefox", '0x1" }) hl.exec("x', 0)], "firefox", "", root), "", "address must be plain hex");
    assert.equal(windowForFn([], "firefox", "Firefox", root), "");
    // body / default click focuses after invoking the default action; action buttons and replies do not
    const act = qml.slice(qml.indexOf("function notifActivate("), qml.indexOf("function notifInvokeAction("));
    assert.ok(act.includes("root.notifFocusApp(id);"));
    const inv = qml.slice(qml.indexOf("function notifInvokeAction("), qml.indexOf("// ═════════════ WALLPAPER PICKER"));
    assert.ok(!inv.includes("notifFocusApp"));
    assert.ok(/root\.hlx\('hl\.dsp\.focus\(\{ window = "address:' \+ addr \+ '" \}\)'\)/.test(qml));
}

console.log("ok");
