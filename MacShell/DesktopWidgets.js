.pragma library

// keepId: a card that stays visible although its app is folded (the one being answered)
function groupNotifications(list, expandedMap, keepId) {
    if (!Array.isArray(list)) return { visibleIds: {}, extraCounts: {}, appOrder: [] };
    var byApp = new Map(), order = [], i;
    for (i = 0; i < list.length; i++) {
        var it = list[i];
        if (!it) continue;
        var key = String(it.app || "Notification").trim().toLowerCase() || "notification";
        if (!byApp.has(key)) {
            byApp.set(key, []);
            order.push(key);
        }
        byApp.get(key).push(it);
    }
    var visibleIds = {}, extraCounts = {};
    var exp = expandedMap || {};
    for (i = 0; i < order.length; i++) {
        var k = order[i], arr = byApp.get(k);
        var isExp = exp[k] === true;
        if (arr.length === 0) continue;
        visibleIds[arr[0].nid] = true;
        var hidden = 0;
        for (var j = 1; j < arr.length; j++) {
            if (isExp || arr[j].nid === keepId) visibleIds[arr[j].nid] = true;
            else hidden++;
        }
        extraCounts[arr[0].nid] = { appKey: k, total: arr.length, hidden: hidden, expanded: isExp };
    }
    return { visibleIds: visibleIds, extraCounts: extraCounts, appOrder: order };
}

function widgetMatchesScreen(widgetScreen, screenName, primaryScreenName) {
    var ws = String(widgetScreen || "").trim();
    if (!ws) return screenName === primaryScreenName;
    return ws === screenName;
}

function stackCategoryFor(item, groupBy, nowMs) {
    if (!item) return "Other";
    if (groupBy === "date") {
        var m = Number(item.mtime || 0);
        if (m <= 0) return "Earlier";
        var now = Number(nowMs || Date.now());
        var ageMs = Math.max(0, now - (m < 1e12 ? m * 1000 : m));
        if (ageMs < 86400000) return "Today";
        if (ageMs < 7 * 86400000) return "This Week";
        return "Earlier";
    }
    if (item.isDir) return "Folders";
    var name = String(item.name || "").toLowerCase();
    var dot = name.lastIndexOf(".");
    var ext = dot >= 0 ? name.substring(dot + 1) : "";
    if (["png", "jpg", "jpeg", "webp", "gif", "bmp", "svg", "avif", "heic"].indexOf(ext) >= 0) return "Images";
    if (["pdf", "doc", "docx", "odt", "rtf", "txt", "md", "pages", "xls", "xlsx", "csv", "ppt", "pptx"].indexOf(ext) >= 0) return "Documents";
    if (["mp4", "mkv", "webm", "mov", "avi", "mp3", "flac", "wav", "ogg", "m4a"].indexOf(ext) >= 0) return "Media";
    if (["zip", "tar", "gz", "xz", "zst", "bz2", "7z", "rar", "deb", "rpm", "appimage"].indexOf(ext) >= 0) return "Archives";
    if (["js", "mjs", "ts", "tsx", "py", "qml", "sh", "lua", "c", "cpp", "h", "rs", "go", "json", "toml", "yaml", "yml", "html", "css"].indexOf(ext) >= 0) return "Code";
    return "Other";
}

function buildDesktopStacks(items, enabled, groupBy, nowMs) {
    if (!Array.isArray(items)) return [];
    if (!enabled) return items;
    var groups = {}, order = [];
    for (var i = 0; i < items.length; i++) {
        var it = items[i];
        if (!it) continue;
        var cat = stackCategoryFor(it, groupBy || "kind", nowMs);
        if (!groups[cat]) {
            groups[cat] = [];
            order.push(cat);
        }
        groups[cat].push(it);
    }
    var out = [];
    for (var j = 0; j < order.length; j++) {
        var c = order[j], arr = groups[c];
        if (arr.length === 1) {
            out.push(arr[0]);
        } else {
            out.push({
                name: c,
                path: "__stack:" + c,
                isDir: true,
                isStack: true,
                stackName: c,
                stackCount: arr.length,
                stackItems: arr,
                kind: "Stack",
                mtime: arr[0].mtime || 0
            });
        }
    }
    return out;
}

// the real files behind a list of icons: a stack is no folder on disk, only the files it holds exist
function expandStacks(items) {
    var out = [];
    for (var i = 0; i < items.length; i++) out = out.concat(items[i].isStack ? items[i].stackItems : [items[i]]);
    return out;
}

// preserve previously fetched stock quotes when a fetch fails or only returns a subset.
function mergeStockQuotes(prev, rawText) {
    var out = {};
    if (prev && typeof prev === "object") {
        for (var k in prev) {
            if (Object.prototype.hasOwnProperty.call(prev, k)) out[k] = prev[k];
        }
    }
    var lines = String(rawText || "").split("\n");
    for (var i = 0; i < lines.length; i++) {
        var line = lines[i].trim();
        if (!line) continue;
        try {
            var o = JSON.parse(line);
            if (o && o.s && o.p) out[o.s] = o;
        } catch (e) {}
    }
    return out;
}

// toggle only the leading markdown checkbox prefix, never "[ ]" / "[x]" inside the reminder text.
function toggleReminderLine(line) {
    var s = String(line === undefined || line === null ? "" : line);
    return s.replace(/^(\s*[-*]\s*)\[( |x|X)\]/, function (_, prefix, mark) {
        return prefix + (mark === " " ? "[x]" : "[ ]");
    });
}

function toggleReminderText(text, lineNo) {
    var lines = String(text === undefined || text === null ? "" : text).split("\n");
    if (lineNo < 0 || lineNo >= lines.length) return null;
    lines.splice(lineNo, 1, toggleReminderLine(lines[lineNo]));
    return lines.join("\n");
}

// "/usr/share/zoneinfo/Europe/Berlin" -> "BER", the short city name of the Clock widget; "" when there is no zone name
function cityCode(zonePath) {
    var m = /\/zoneinfo\/(.+)$/.exec(String(zonePath || "").trim());
    if (!m) return "";
    var city = m[1].split("/").pop();
    var known = { New_York: "NYC", Los_Angeles: "LAX", Dubai: "DXB" };
    return known[city] || city.replace(/[^A-Za-z]/g, "").substring(0, 3).toUpperCase();
}
