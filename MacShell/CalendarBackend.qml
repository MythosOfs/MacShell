// Calendar subscriptions: reads ~/.config/macbar/calendar.json ({ "calendars": [{ "name", "url", "color" }] }),
// fetches each iCalendar feed in the background and exposes parsed events to the bar popover and calendar widget.
// A missing config, an empty feed and a failed fetch are all quiet; a failed fetch keeps the last good events.
import QtQuick
import Quickshell
import Quickshell.Io
import "shared/Ics.js" as Ics

Item {
    id: root
    visible: false
    property string configDir: Quickshell.env("HOME") + "/.config/macbar"
    property var calendars: []          // name + color only; feed URLs stay in the private config/model
    property var events: []
    property int revision: 0
    property real lastRefreshAt: 0
    property bool _pendingRefresh: false
    property var _procs: []
    readonly property string defaultColor: "#0A84FF"
    readonly property int refreshIntervalMs: 30 * 60 * 1000

    FileView {
        id: configFile
        path: root.configDir + "/calendar.json"
        printErrors: false
        onLoaded: root.applyConfig(text())
        onLoadFailed: function (error) { root.applyConfig("") }
    }

    ListModel { id: calModel }

    Repeater {
        id: feedRepeater
        model: calModel
        delegate: Process {
            id: feedProc
            required property int index
            required property string url
            required property string calName
            required property string calColor
            property string raw: ""
            property var parsed: null
            stdinEnabled: true
            command: ["sh", "-c", "exec curl -fsS --connect-timeout 5 --max-time 10 -A 'MacShell-Calendar/1.0' -K - 2>/dev/null"]
            stdout: StdioCollector { onStreamFinished: feedProc.raw = text }
            onStarted: {
                try { write("url = \"" + url + "\"\n"); stdinEnabled = false; } catch (e) { running = false; }
            }
            Component.onCompleted: { root._procs.push(feedProc); Qt.callLater(root.refreshNow); }
            Component.onDestruction: { var at = root._procs.indexOf(feedProc); if (at >= 0) root._procs.splice(at, 1); }
            onExited: (code, status) => {
                root.applyFeed(feedProc, feedProc.raw, code === 0);
                if (root._pendingRefresh) root.maybeFinishRefresh();
            }
        }
    }

    function configList(txt) {
        var out = [], data = null;
        if (String(txt || "").trim() === "") return out;
        try { data = JSON.parse(txt); } catch (e) { return out; }
        var arr = Array.isArray(data) ? data : (data && Array.isArray(data.calendars) ? data.calendars : (data && data.url ? [data] : []));
        for (var i = 0; i < arr.length; i++) {
            var c = arr[i];
            if (!c || typeof c.url !== "string") continue;
            var url = c.url.trim();
            if (!/^https?:\/\/[^\s\\]+$/i.test(url) || url.indexOf('"') >= 0) continue;
            var name = typeof c.name === "string" && c.name.trim() !== "" ? c.name.trim() : "Calendar";
            var color = typeof c.color === "string" && /^#[0-9a-fA-F]{3,8}$/.test(c.color) ? c.color : root.defaultColor;
            out.push({ name: name, url: url, color: color });
        }
        return out;
    }

    function applyConfig(txt) {
        var list = configList(txt);
        calModel.clear();
        root._procs = [];
        root._pendingRefresh = false;
        root.events = [];
        root.calendars = list.map(function (c) { return { name: c.name, color: c.color }; });
        root.revision++;
        for (var i = 0; i < list.length; i++)
            calModel.append({ url: list[i].url, calName: list[i].name, calColor: list[i].color });
        if (list.length > 0) Qt.callLater(root.refreshNow);
    }

    function applyFeed(proc, raw, ok) {
        if (!proc) return;
        if (!ok) { root.revision++; return; }
        var parsed = Ics.parse(raw, proc.calName);
        if (!parsed) { root.revision++; return; }
        var out = [];
        for (var i = 0; i < parsed.events.length; i++) {
            var e = parsed.events[i];
            out.push({
                uid: e.uid || (proc.index + "-" + i),
                summary: e.summary,
                location: e.location,
                startMs: e.startMs,
                endMs: e.endMs,
                allDay: e.allDay,
                calendarName: proc.calName,
                color: proc.calColor
            });
        }
        proc.parsed = out;
        root.rebuildEvents();
    }

    function rebuildEvents() {
        var out = [];
        for (var i = 0; i < root._procs.length; i++)
            if (root._procs[i] && root._procs[i].parsed) out = out.concat(root._procs[i].parsed);
        out.sort(function (a, b) {
            return a.startMs - b.startMs || (a.calendarName < b.calendarName ? -1 : (a.calendarName > b.calendarName ? 1 : 0))
                || (a.summary < b.summary ? -1 : (a.summary > b.summary ? 1 : 0));
        });
        root.events = out;
        root.revision++;
    }

    function refreshNow() {
        root._pendingRefresh = false;
        var started = 0;
        for (var i = 0; i < root._procs.length; i++) {
            var p = root._procs[i];
            if (p && !p.running) {
                p.raw = "";
                p.stdinEnabled = true;
                p.running = true;
                started++;
            }
        }
        if (started > 0) root.lastRefreshAt = Date.now();
        else root.maybeFinishRefresh();
    }

    function maybeFinishRefresh() {
        if (!root._pendingRefresh) return;
        var any = false;
        for (var i = 0; i < root._procs.length; i++) {
            if (root._procs[i] && root._procs[i].running) { any = true; break; }
        }
        if (!any) root.finishRefresh();
    }

    function finishRefresh() {
        root._pendingRefresh = false;
        root.refreshNow();
    }

    function refresh() {
        if (calModel.count === 0) return;
        var busy = false;
        for (var i = 0; i < root._procs.length; i++) {
            if (root._procs[i] && root._procs[i].running) { busy = true; break; }
        }
        if (busy) { root._pendingRefresh = true; return; }
        root.refreshNow();
    }

    function refreshIfStale(maxAgeMs) {
        var age = Date.now() - root.lastRefreshAt;
        if (root.lastRefreshAt === 0 || age > maxAgeMs) root.refresh();
    }

    Timer {
        interval: root.refreshIntervalMs
        repeat: true
        running: root.calendars.length > 0
        onTriggered: root.refresh()
    }

    function eventsOnDay(y, m, d) {
        var out = [], evs = root.events;
        var a = new Date(y, m, d).getTime(), b = new Date(y, m, d + 1).getTime();
        for (var i = 0; i < evs.length; i++)
            if (evs[i].startMs < b && evs[i].endMs > a) out.push(evs[i]);
        return out;
    }

    function eventsInMonth(y, m) {
        var out = [], evs = root.events;
        var a = new Date(y, m, 1).getTime(), b = new Date(y, m + 1, 1).getTime();
        for (var i = 0; i < evs.length; i++)
            if (evs[i].startMs < b && evs[i].endMs > a) out.push(evs[i]);
        return out;
    }

    function dayColors(y, m, d) {
        var evs = eventsOnDay(y, m, d), out = [];
        for (var i = 0; i < evs.length && out.length < 3; i++)
            if (out.indexOf(evs[i].color) < 0) out.push(evs[i].color);
        return out;
    }
}
