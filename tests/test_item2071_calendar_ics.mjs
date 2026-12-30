// Covers ICS parsing, backend config/fetch result handling (event, empty feed, failed feed), and the QML display wiring.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
const backendQml = read("CalendarBackend.qml");
const popoverQml = read("CalendarPopover.qml");
const widgetQml = read("CalendarWidget.qml");
const visualQml = read("WidgetVisual.qml");
const screenQml = read("MacBarScreen.qml");

const icsCtx = vm.createContext({ Date });
vm.runInContext(read("shared/Ics.js").replace(/^\s*\.pragma\s+library\s*$/m, ""), icsCtx);
const Ics = icsCtx;

// ── ICS parsing ──
const SYNTH = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nX-WR-CALNAME:SubTrackr Renewals\r\n" +
    "BEGIN:VEVENT\r\nUID:abo-1\r\nDTSTART;VALUE=DATE:20260115\r\nDTEND;VALUE=DATE:20260116\r\nSUMMARY:Netflix Abo\r\nEND:VEVENT\r\n" +
    "BEGIN:VEVENT\r\nUID:abo-2\r\nDTSTART:20260120T183000Z\r\nSUMMARY:Lang\r\n er Titel\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
{
    const p = Ics.parse(SYNTH, "SubTrackr");
    assert.ok(p, "synthetic feed parses");
    assert.equal(p.name, "SubTrackr Renewals");
    assert.equal(p.events.length, 2);
    const allDay = p.events.find((e) => e.uid === "abo-1");
    assert.equal(allDay.summary, "Netflix Abo");
    assert.equal(allDay.allDay, true);
    assert.equal(allDay.endMs - allDay.startMs, 86400000);
    assert.equal(new Date(allDay.startMs).getDate(), 15);
    assert.equal(new Date(allDay.startMs).getHours(), 0);
    const timed = p.events.find((e) => e.uid === "abo-2");
    assert.equal(timed.summary, "Langer Titel", "folded line is unfolded");
    assert.equal(timed.allDay, false);
    assert.equal(timed.endMs - timed.startMs, 3600000, "missing DTEND defaults to one hour");
    assert.equal(timed.startMs, Date.UTC(2026, 0, 20, 18, 30, 0));
}
{
    const empty = Ics.parse("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", "SubTrackr");
    assert.ok(empty);
    assert.equal(empty.events.length, 0, "empty valid feed is 0 events, not an error");
    assert.equal(empty.name, "SubTrackr");
    assert.equal(Ics.parse("not an ical", "SubTrackr"), null, "malformed body is rejected");
    assert.equal(Ics.parse("<html>error</html>", "SubTrackr"), null);
}

// ── backend functions executed against a fake QML context ──
function block(src, marker) {
    const at = src.indexOf(marker);
    assert.notEqual(at, -1, `missing ${marker}`);
    const open = src.indexOf("{", at + marker.length);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    assert.fail(`unbalanced ${marker}`);
}
function qmlFunction(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing function ${name}`);
    const params = src.slice(at + `function ${name}(`.length, src.indexOf(")", at));
    return { params, body: block(src, `function ${name}(`) };
}
function bind(ctx, src, name) {
    const f = qmlFunction(src, name);
    ctx[name] = new Function("ctx", `return function (${f.params}) { with (ctx) ${f.body} };`)(ctx);
}

const rows = [];
const calModel = {
    clear: () => { rows.length = 0; },
    append: (o) => rows.push(o),
    get count() { return rows.length; },
    get: (i) => rows[i],
};
const ctx = { Date, Ics, calModel, Qt: { callLater: () => {} }, defaultColor: "#0A84FF", events: [], revision: 0, _procs: [], calendars: [] };
ctx.root = ctx;
for (const fn of ["configList", "applyConfig", "applyFeed", "rebuildEvents", "eventsOnDay", "eventsInMonth", "dayColors"]) bind(ctx, backendQml, fn);

const cfg = ctx.configList(JSON.stringify({
    calendars: [
        { name: "SubTrackr", url: "https://subtrackr.example/ical/secret-token.ics", color: "#FF453A" },
        { name: "Bad", url: "file:///etc/passwd" },
        { name: "AlsoBad", url: "javascript:alert(1)" },
    ],
}));
assert.equal(cfg.length, 1, "only http(s) feeds are accepted");
assert.equal(cfg[0].name, "SubTrackr");
assert.equal(cfg[0].color, "#FF453A");
assert.deepEqual(ctx.configList("{broken"), []);
assert.deepEqual(ctx.configList(""), []);

ctx.applyConfig(JSON.stringify({ calendars: [{ name: "SubTrackr", url: "https://example/ical/x.ics" }] }));
assert.equal(calModel.count, 1, "configured calendar is registered");
assert.equal(ctx.calendars[0].name, "SubTrackr");
assert.equal(ctx.calendars[0].url, undefined, "public calendar list does not expose the feed URL");

ctx._procs = [{ index: 0, calName: "SubTrackr", calColor: "#FF453A", parsed: null }];
ctx.applyFeed(ctx._procs[0], SYNTH, true);
assert.equal(ctx.events.length, 2, "synthetic event arrives in the list");
assert.equal(ctx.events[0].calendarName, "SubTrackr", "event carries its calendar label");
assert.equal(ctx.events[0].color, "#FF453A");
assert.deepEqual(ctx.dayColors(2026, 0, 15), ["#FF453A"], "day marker gets the event colour");
assert.equal(ctx.eventsInMonth(2026, 0).length, 2);
assert.equal(ctx.eventsOnDay(2026, 0, 16).length, 0);

ctx.applyFeed(ctx._procs[0], "curl: (28) timed out", true);
assert.equal(ctx.events.length, 2, "invalid body keeps previous events");

ctx.applyFeed(ctx._procs[0], "", false);
assert.equal(ctx.events.length, 2, "network failure keeps previous events");

ctx.applyFeed(ctx._procs[0], "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", true);
assert.equal(ctx.events.length, 0, "valid empty feed clears stale events");
assert.deepEqual(ctx.dayColors(2026, 0, 15), []);

// ── display wiring and zero-exposure guards ──
assert.match(popoverQml, /monthEvents:/);
assert.match(popoverQml, /modelData\.dots/);
assert.match(popoverQml, /modelData\.summary/);
assert.match(popoverQml, /modelData\.calendarName/);
assert.match(popoverQml, /eventWhen\(/);
assert.match(widgetQml, /function dayColors\(/);
assert.match(widgetQml, /cell\.dots/);
assert.match(visualQml, /calendarBackend\.events/);
assert.match(screenQml, /cb\.dayColors\(/);
assert.match(screenQml, /calEventsInMonth/);
assert.match(screenQml, /calendarBackend\.revision/);
assert.match(backendQml, /calendar\.json/);
assert.match(backendQml, /--max-time 10/);
assert.match(backendQml, /2>\/dev\/null/);
assert.match(backendQml, /-K -/);
assert.match(backendQml, /p\.stdinEnabled = true/);
assert.doesNotMatch(backendQml, /console\.(?:log|warn|error)/, "no feed/URL logging");
assert.doesNotMatch(popoverQml, /console\.log/);

console.log("item2071 calendar ics: ok");
