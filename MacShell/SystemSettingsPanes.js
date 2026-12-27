.pragma library

function ownKey(obj, key) { return Object.prototype.hasOwnProperty.call(obj, key); }

function parseStorageBreakdown(text) {
    var out = { totalGb: 0, usedGb: 0, availGb: 0, segments: [] };
    var lines = String(text || "").trim().split("\n");
    var palette = {
        Documents: "#0A84FF",
        Downloads: "#30D158",
        Pictures: "#BF5AF2",
        Videos: "#FF9F0A",
        Cache: "#FF453A",
        Trash: "#8E8E93",
        Other: "#64D2FF"
    };
    for (var i = 0; i < lines.length; i++) {
        var p = lines[i].split("\t");
        if (p[0] === "DF" && p.length >= 4) {
            out.totalGb = Math.max(0.1, (Number(p[1]) || 0) / 1048576);
            out.usedGb = Math.max(0, (Number(p[2]) || 0) / 1048576);
            out.availGb = Math.max(0, (Number(p[3]) || 0) / 1048576);
        } else if (p[0] === "CAT" && p.length >= 3) {
            var gb = Math.max(0, (Number(p[2]) || 0) / 1048576);
            out.segments.push({ name: p[1], gb: gb, color: palette[p[1]] || "#5E5CE6" });
        }
    }
    var other = out.segments.reduce(function (rest, s) { return rest - s.gb; }, out.usedGb);
    if (other > 0.01) out.segments.push({ name: "Other", gb: other, color: palette.Other });
    return out;
}

function parseAutostartList(text) {
    var out = [], lines = String(text || "").trim().split("\n");
    for (var i = 0; i < lines.length; i++) {
        var p = lines[i].split("\t");
        if (p.length < 3 || !p[0]) continue;
        out.push({ path: p[0], name: p[1] || p[0], enabled: p[2] !== "1" });
    }
    return out;
}

function parsePrinters(text) {
    var out = [], lines = String(text || "").trim().split("\n");
    for (var i = 0; i < lines.length; i++) {
        var l = lines[i].trim();
        var m = /^printer\s+(\S+)\s+(.*)$/i.exec(l);
        if (m) out.push({ name: m[1], status: m[2] });
    }
    return out;
}

function parseTimedatectl(text) {
    var tz = "UTC", ntp = false;
    var lines = String(text || "").split("\n");
    for (var i = 0; i < lines.length; i++) {
        var l = lines[i].trim();
        if (l.indexOf("Time zone:") === 0) tz = l.substring(10).trim().split(" ")[0];
        else if (l.indexOf("NTP service:") === 0) ntp = l.toLowerCase().indexOf("active") >= 0 && l.toLowerCase().indexOf("inactive") < 0;
    }
    return { timezone: tz, ntp: ntp };
}

function parseUpdatesCount(text) {
    var lines = String(text || "").trim().split("\n").filter(function (x) { return x.trim() !== ""; });
    return { count: lines.length, sample: lines.slice(0, 12) };
}

function parseDesktopEntry(text) {
    var out = { name: "", exec: "", icon: "", comment: "", hidden: false, background: false, monitor: "", originalExec: "", type: "Application" };
    var lines = String(text || "").split(/\r?\n/), inDE = false;
    for (var i = 0; i < lines.length; i++) {
        var line = lines[i];
        if (/^\s*\[/.test(line)) { inDE = line.trim() === "[Desktop Entry]"; continue; }
        if (!inDE) continue;
        var eq = line.indexOf("=");
        if (eq < 1) continue;
        var key = line.substring(0, eq).trim(), val = desktopStringUnescape(line.substring(eq + 1).trim());
        if (key === "Name") out.name = val;
        else if (key === "Exec") out.exec = val;
        else if (key === "Icon") out.icon = val;
        else if (key === "Comment") out.comment = val;
        else if (key === "Type") out.type = val;
        else if (key === "Hidden") out.hidden = val.toLowerCase() === "true";
        else if (key === "X-MacShell-Background") out.background = val.toLowerCase() === "true";
        else if (key === "X-MacShell-Monitor") out.monitor = val;
        else if (key === "X-MacShell-Exec") out.originalExec = val;
    }
    return out;
}

function parseAutostartFiles(text) {
    var out = [], blocks = String(text || "").split("\u001e");
    for (var i = 0; i < blocks.length; i++) {
        var b = blocks[i];
        if (!b) continue;
        var sep = b.indexOf("\u001f");
        if (sep < 1) continue;
        var path = b.substring(0, sep), raw = b.substring(sep + 1);
        var f = parseDesktopEntry(raw);
        out.push({
            path: path,
            name: f.name || path.split("/").pop().replace(/\.desktop$/i, ""),
            enabled: !f.hidden,
            icon: f.icon,
            comment: f.comment,
            exec: f.exec,
            background: f.background,
            monitor: f.monitor,
            originalExec: f.originalExec || f.exec,
            type: f.type,
            raw: raw
        });
    }
    out.sort(function (a, b) { return a.name.localeCompare(b.name) || a.path.localeCompare(b.path); });
    return out;
}

function updateDesktopEntry(text, updates) {
    var lines = String(text || "").split(/\r?\n/);
    var out = [], inDE = false, sawDE = false, applied = {};
    function appendMissing(tail) {
        for (var k in updates) {
            if (!ownKey(updates, k) || applied["k:" + k]) continue;
            applied["k:" + k] = true;
            var v = updates[k];
            if (v !== "" && v !== null && v !== undefined) out.push(k + "=" + desktopStringEscape(cleanDesktopValue(v)));
        }
        if (tail) for (var i = 0; i < tail.length; i++) out.push(tail[i]);
    }
    for (var i = 0; i < lines.length; i++) {
        var line = lines[i];
        if (/^\s*\[/.test(line)) {
            var tail = [];
            if (inDE) {
                while (out.length > 0 && out[out.length - 1].trim() === "") tail.unshift(out.pop());
                appendMissing(tail);
            }
            inDE = line.trim() === "[Desktop Entry]";
            if (inDE) sawDE = true;
            out.push(line);
            continue;
        }
        if (inDE) {
            var eq = line.indexOf("=");
            var key = eq > 0 ? line.substring(0, eq).trim() : "";
            if (key && Object.prototype.hasOwnProperty.call(updates, key)) {
                applied["k:" + key] = true;
                var val = updates[key];
                if (val !== "" && val !== null && val !== undefined) out.push(key + "=" + desktopStringEscape(cleanDesktopValue(val)));
                continue;
            }
        }
        out.push(line);
    }
    if (inDE) {
        while (out.length > 0 && out[out.length - 1].trim() === "") out.pop();
        appendMissing([]);
    }
    if (!sawDE) {
        var fresh = ["[Desktop Entry]"];
        for (var u in updates) if (ownKey(updates, u) && updates[u] !== "" && updates[u] !== null && updates[u] !== undefined) fresh.push(u + "=" + desktopStringEscape(cleanDesktopValue(updates[u])));
        return fresh.join("\n") + "\n";
    }
    while (out.length > 0 && out[out.length - 1].trim() === "") out.pop();
    return out.join("\n") + "\n";
}

function cleanDesktopValue(v) { return String(v === undefined || v === null ? "" : v).replace(/[\r\n]+/g, " "); }

function desktopStringEscape(v) {
    var str = String(v === undefined || v === null ? "" : v), out = "";
    for (var i = 0; i < str.length; i++) {
        var ch = str.charAt(i);
        if (ch === "\\") out += "\\\\";
        else if (ch === "\n") out += "\\n";
        else if (ch === "\r") out += "\\r";
        else if (ch === "\t") out += "\\t";
        else out += ch;
    }
    return out;
}

function desktopStringUnescape(v) {
    var str = String(v === undefined || v === null ? "" : v), out = "";
    for (var i = 0; i < str.length; i++) {
        var ch = str.charAt(i);
        if (ch === "\\" && i + 1 < str.length) {
            var nx = str.charAt(i + 1);
            if (nx === "s") { out += " "; i++; continue; }
            if (nx === "n") { out += "\n"; i++; continue; }
            if (nx === "r") { out += "\r"; i++; continue; }
            if (nx === "t") { out += "\t"; i++; continue; }
            if (nx === "\\") { out += "\\"; i++; continue; }
        }
        out += ch;
    }
    return out;
}

function desktopQuote(s) {
    return '"' + String(s).replace(/([\\"`$])/g, "\\$1").replace(/%/g, "%%") + '"';
}

function stripFieldCodes(s) {
    var out = "", str = String(s);
    for (var i = 0; i < str.length; i++) {
        if (str.charAt(i) === "%" && i + 1 < str.length) {
            var n = str.charAt(i + 1);
            if (n === "%") { out += "%"; i++; continue; }
            if ("fFuUdDnNickvm".indexOf(n) >= 0) { i++; continue; }
        }
        out += str.charAt(i);
    }
    return out;
}

function desktopExecToArgv(exec) {
    var s = String(exec || ""), args = [], cur = "", quoted = false, has = false;
    for (var i = 0; i < s.length; i++) {
        var ch = s.charAt(i);
        if (quoted) {
            if (ch === "\\" && i + 1 < s.length) {
                var nx = s.charAt(i + 1);
                if (nx === '"' || nx === "`" || nx === "$" || nx === "\\") { cur += nx; i++; continue; }
                cur += ch; continue;
            }
            if (ch === '"') { quoted = false; continue; }
            cur += ch; has = true;
            continue;
        }
        if (ch === '"') { quoted = true; has = true; continue; }
        if (/\s/.test(ch)) {
            if (has) { var w = stripFieldCodes(cur); if (w !== "" || cur === "") args.push(w); cur = ""; has = false; }
            continue;
        }
        cur += ch; has = true;
    }
    if (has) { var w2 = stripFieldCodes(cur); if (w2 !== "" || cur === "") args.push(w2); }
    return args;
}

function desktopExecFromArgv(argv) {
    if (!Array.isArray(argv)) return "";
    var out = [];
    for (var i = 0; i < argv.length; i++) {
        var arg = String(argv[i]).replace(/[\r\n]+/g, " ");
        if (/^%[fFuUdDnNickvm]$/.test(arg)) continue;
        out.push(desktopQuote(stripFieldCodes(arg)));
    }
    return out.join(" ");
}

function shellQuote(s) {
    return "'" + String(s).replace(/'/g, "'\\''") + "'";
}

function luaQuote(s) {
    var out = '"', str = String(s);
    for (var i = 0; i < str.length; i++) {
        var ch = str.charAt(i), code = str.charCodeAt(i);
        if (ch === "\\") out += "\\\\";
        else if (ch === '"') out += '\\"';
        else if (ch === "\n") out += "\\n";
        else if (ch === "\r") out += "\\r";
        else if (ch === "\t") out += "\\t";
        else if (code < 32 || code === 127) out += "\\" + ("00" + code).slice(-3);
        else out += ch;
    }
    return out + '"';
}

function autostartExecValue(baseExec, monitor) {
    var base = cleanDesktopValue(baseExec);
    if (!monitor) return base;
    var argv = desktopExecToArgv(base);
    if (argv.length === 0) return base;
    var cmd = argv.map(shellQuote).join(" ");
    var lua = "hl.dispatch(hl.dsp.exec_cmd(" + luaQuote(cmd) + ", { monitor = " + luaQuote(monitor) + " }))";
    return "hyprctl eval " + desktopQuote(lua);
}

function autostartFileName(id) {
    var s = String(id || "").trim().replace(/\.desktop$/i, "").replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "");
    return (s || "app") + ".desktop";
}

function buildAutostartFile(fields) {
    var f = fields || {};
    var lines = ["[Desktop Entry]", "Type=" + desktopStringEscape(cleanDesktopValue(f.type) || "Application"),
        "Name=" + desktopStringEscape(cleanDesktopValue(f.name || "Application"))];
    if (f.comment) lines.push("Comment=" + desktopStringEscape(cleanDesktopValue(f.comment)));
    if (f.icon) lines.push("Icon=" + desktopStringEscape(cleanDesktopValue(f.icon)));
    lines.push("Exec=" + desktopStringEscape(cleanDesktopValue(f.exec)));
    lines.push("Hidden=" + (f.enabled === false ? "true" : "false"));
    if (f.background) lines.push("X-MacShell-Background=true");
    if (f.monitor) lines.push("X-MacShell-Monitor=" + desktopStringEscape(cleanDesktopValue(f.monitor)));
    if (f.originalExec && f.originalExec !== f.exec) lines.push("X-MacShell-Exec=" + desktopStringEscape(cleanDesktopValue(f.originalExec)));
    return lines.join("\n") + "\n";
}

function autostartMonitorOptions(monitors, saved, defaultLabel, disconnectedLabel) {
    var out = [{ name: "", label: defaultLabel || "Default", disconnected: false }], seen = {};
    for (var i = 0; i < (monitors || []).length; i++) {
        var m = monitors[i] || {}, name = String(m.name || "");
        if (!name || seen["k:" + name]) continue;
        seen["k:" + name] = true;
        var desc = cleanDesktopValue(m.description || "").trim();
        out.push({ name: name, label: desc && desc !== name ? desc + " (" + name + ")" : name, disconnected: false });
    }
    if (saved && !seen["k:" + String(saved)]) out.push({ name: saved, label: saved + " " + (disconnectedLabel || "(disconnected)"), disconnected: true });
    return out;
}
