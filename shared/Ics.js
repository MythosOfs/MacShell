.pragma library

function unescapeText(v) {
    return String(v || "").replace(/\\([nN,;\\])/g, function (_, c) {
        return c === "n" || c === "N" ? "\n" : c;
    });
}

function parseDate(v) {
    var s = String(v || "").trim();
    var m = /^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})(Z)?)?$/.exec(s);
    if (!m) return null;
    var y = parseInt(m[1], 10), mo = parseInt(m[2], 10), d = parseInt(m[3], 10);
    if (mo < 1 || mo > 12 || d < 1 || d > 31) return null;
    if (!m[4]) return { ms: new Date(y, mo - 1, d).getTime(), allDay: true };
    var h = parseInt(m[4], 10), mi = parseInt(m[5], 10), se = parseInt(m[6], 10);
    var ms = m[7] === "Z" ? Date.UTC(y, mo - 1, d, h, mi, se) : new Date(y, mo - 1, d, h, mi, se).getTime();
    return { ms: ms, allDay: false };
}

function dayAfter(ms) {
    var d = new Date(ms);
    return new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1).getTime();
}

function propLine(line) {
    var c = line.indexOf(":");
    if (c < 0) return null;
    var head = line.slice(0, c).split(";");
    return { name: head[0].toUpperCase(), value: line.slice(c + 1) };
}

function parse(text, fallbackName) {
    var raw = String(text || "");
    if (!/BEGIN:VCALENDAR/i.test(raw) || !/END:VCALENDAR/i.test(raw)) return null;
    var src = raw.replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
    var lines = [];
    for (var i = 0; i < src.length; i++) {
        var line = src[i];
        if ((line.charAt(0) === " " || line.charAt(0) === "\t") && lines.length > 0) {
            var prev = lines.pop();
            lines.push(prev + line.slice(1));
        } else {
            lines.push(line);
        }
    }
    var calName = "", events = [], cur = null;
    for (var j = 0; j < lines.length; j++) {
        var ln = lines[j];
        if (ln === "BEGIN:VEVENT") { cur = {}; continue; }
        if (ln === "END:VEVENT") {
            if (cur) {
                var start = cur.dtstart ? parseDate(cur.dtstart.value) : null;
                if (start) {
                    var end = cur.dtend ? parseDate(cur.dtend.value) : null;
                    var fallback = start.allDay ? dayAfter(start.ms) : start.ms + 3600000;
                    var endMs = end && end.ms > start.ms ? end.ms : fallback;
                    var summary = cur.summary ? unescapeText(cur.summary.value).trim() : "";
                    events.push({
                        uid: cur.uid ? String(cur.uid.value).trim() : "",
                        summary: summary !== "" ? summary : "(Event)",
                        location: cur.loc ? unescapeText(cur.loc.value).trim() : "",
                        startMs: start.ms,
                        endMs: endMs,
                        allDay: start.allDay
                    });
                }
            }
            cur = null;
            continue;
        }
        var p = propLine(ln);
        if (!p) continue;
        if (cur) {
            if (p.name === "DTSTART") cur.dtstart = p;
            else if (p.name === "DTEND") cur.dtend = p;
            else if (p.name === "SUMMARY") cur.summary = p;
            else if (p.name === "LOCATION") cur.loc = p;
            else if (p.name === "UID") cur.uid = p;
        } else if (p.name === "X-WR-CALNAME" && calName === "") {
            calName = unescapeText(p.value).trim();
        }
    }
    events.sort(function (a, b) { return a.startMs - b.startMs || (a.summary < b.summary ? -1 : (a.summary > b.summary ? 1 : 0)); });
    return { name: calName || String(fallbackName || "Calendar"), events: events };
}
