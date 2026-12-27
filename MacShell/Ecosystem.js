.pragma library

var FINDER_TAGS = [
    { id: "red",    name: "Red",    color: "#FF453A" },
    { id: "orange", name: "Orange", color: "#FF9F0A" },
    { id: "yellow", name: "Yellow", color: "#FFD60A" },
    { id: "green",  name: "Green",  color: "#30D158" },
    { id: "blue",   name: "Blue",   color: "#0A84FF" },
    { id: "purple", name: "Purple", color: "#BF5AF2" },
    { id: "gray",   name: "Gray",   color: "#8E8E93" }
];

function parseKdeConnectDevices(text) {
    var out = [], lines = String(text || "").trim().split("\n");
    for (var i = 0; i < lines.length; i++) {
        // "- Pixel 9: abc123def456 (paired and reachable)"
        var m = /^-\s+(.+?):\s+([A-Za-z0-9_\-]+)\s+\((.+)\)$/.exec(lines[i].trim());
        if (!m) continue;
        var st = m[3].toLowerCase();
        out.push({
            name: m[1].trim(),
            id: m[2].trim(),
            paired: st.indexOf("paired") >= 0,
            reachable: st.indexOf("reachable") >= 0
        });
    }
    return out;
}

// Minimal RFC 4180 CSV reader: quoted fields keep commas, quotes ("") and newlines.
function parseCsv(text) {
    var rows = [], row = [], field = "", inQuote = false, s = String(text || "");
    for (var i = 0; i < s.length; i++) {
        var ch = s.charAt(i);
        if (inQuote) {
            if (ch === '"') {
                if (s.charAt(i + 1) === '"') { field += '"'; i++; }
                else inQuote = false;
            } else field += ch;
        } else if (ch === '"') inQuote = true;
        else if (ch === ",") { row.push(field); field = ""; }
        else if (ch === "\n") { row.push(field); field = ""; rows.push(row); row = []; }
        else if (ch !== "\r") field += ch;
    }
    if (field !== "" || row.length > 0) { row.push(field); rows.push(row); }
    return rows;
}

function headerIndex(header, names) {
    for (var n = 0; n < names.length; n++) {
        for (var i = 0; i < header.length; i++) {
            var h = String(header[i] || "").toLowerCase().replace(/[^a-z0-9#]+/g, " ").trim();
            if (h === names[n] || h.indexOf(names[n]) === 0) return i;
        }
    }
    return -1;
}

function parseSnapperList(text, rootPrefix) {
    var raw = String(text || "");
    var base = rootPrefix || "/.snapshots";
    var out = [];
    // snapper --csvout list: header names columns (config,subvolume,number,...,date,...,description,...)
    if (/(?:^|\n)\s*config\s*,\s*subvolume\s*,\s*number\b/i.test(raw)) {
        var rows = parseCsv(raw), cols = null;
        var iNum = 2, iDate = 7, iDesc = 11, iType = 5;
        for (var r = 0; r < rows.length; r++) {
            var cells = rows[r];
            if (!cols) {
                var first = String(cells[0] || "").trim().toLowerCase();
                if (first === "config") {
                    cols = cells;
                    iNum = headerIndex(cols, ["number"]);
                    iDate = headerIndex(cols, ["date"]);
                    iDesc = headerIndex(cols, ["description", "desc"]);
                    iType = headerIndex(cols, ["type"]);
                    if (iNum < 0) iNum = 2;
                    if (iDate < 0) iDate = 7;
                    if (iDesc < 0) iDesc = 11;
                    continue;
                }
                if (iNum >= cells.length) continue;
            }
            if (cells.length <= iNum) continue;
            var numTxt = String(cells[iNum] || "").trim();
            if (!/^\d+$/.test(numTxt)) continue;
            var num = parseInt(numTxt, 10);
            if (num <= 0) continue;
            var desc = iDesc >= 0 && iDesc < cells.length ? String(cells[iDesc] || "").trim() : "";
            if (!desc && iType >= 0 && iType < cells.length) desc = String(cells[iType] || "").trim();
            out.push({
                id: String(num),
                backend: "snapper",
                date: iDate >= 0 && iDate < cells.length ? String(cells[iDate] || "").trim() : "",
                desc: desc || ("Snapshot #" + num),
                path: base + "/" + num + "/snapshot"
            });
        }
        out.reverse();
        return out;
    }
    // Default snapper table is pipe-delimited; locate Date/Description from its header (old p[6] was
    // "Cleanup" on newer snapper versions).
    var lines = raw.split("\n"), hdr = null, colDate = 3, colDesc = 5, colNum = 0;
    for (var li = 0; li < lines.length; li++) {
        var line = lines[li].trim();
        if (!line) continue;
        if (line.charAt(0) === "#" && line.indexOf("|") < 0) continue;
        if (line.indexOf("─") >= 0) continue;
        if (line.indexOf("|") >= 0) {
            var parts = line.split("|");
            if (!hdr && /description/i.test(line) && /date/i.test(line)) {
                hdr = parts;
                var dn = headerIndex(hdr, ["date"]), dd = headerIndex(hdr, ["description", "desc"]);
                var nn = headerIndex(hdr, ["#", "number", "id"]);
                if (dn >= 0) colDate = dn;
                if (dd >= 0) colDesc = dd;
                if (nn >= 0) colNum = nn;
                continue;
            }
            if (/^[\s+\-|]+$/.test(line)) continue;
            if (parts.length < 6) continue;
            var pnum = parseInt(String(parts[colNum] || "").replace(/[^\d]/g, ""), 10);
            if (isNaN(pnum) || pnum <= 0) continue;
            var pdesc = String(parts[colDesc] || "").trim();
            if (!pdesc) pdesc = String(parts[Math.min(parts.length - 1, colDesc + 1)] || "").trim();
            out.push({
                id: String(pnum),
                backend: "snapper",
                date: String(parts[colDate] || "").trim(),
                desc: pdesc || ("Snapshot #" + pnum),
                path: base + "/" + pnum + "/snapshot"
            });
            continue;
        }
        if (line.indexOf("Type") === 0) continue;
    }
    out.reverse();
    return out;
}

function parseTimeshiftList(text, rootPrefix) {
    var out = [], lines = String(text || "").trim().split("\n");
    var base = rootPrefix || "/run/timeshift/backup/timeshift-btrfs/snapshots";
    for (var i = 0; i < lines.length; i++) {
        var name = lines[i].trim();
        if (!name) continue;
        out.push({
            id: name,
            backend: "timeshift",
            date: name.replace("_", " "),
            desc: "Timeshift Snapshot",
            path: base + "/" + name + "/@"
        });
    }
    return out;
}

// Snapper keeps a config's snapshots next to its subvolume: / -> /.snapshots, /home -> /home/.snapshots.
function snapshotsPrefixForSubvolume(subvol) {
    var sv = String(subvol || "/").trim().replace(/\/+$/, "");
    if (!sv) return "/.snapshots";
    if (sv.charAt(0) !== "/") sv = "/" + sv;
    return sv + "/.snapshots";
}

function subvolumeFromCsv(text, config) {
    var raw = String(text || "");
    if (!/(?:^|\n)\s*config\s*,\s*subvolume\s*,\s*number\b/i.test(raw)) return "";
    var rows = parseCsv(raw), iCfg = -1, iSub = -1, firstSub = "";
    for (var r = 0; r < rows.length; r++) {
        var cells = rows[r];
        if (iCfg < 0) {
            if (String(cells[0] || "").trim().toLowerCase() === "config") {
                iCfg = headerIndex(cells, ["config"]);
                iSub = headerIndex(cells, ["subvolume"]);
            }
            continue;
        }
        if (iSub < 0 || iSub >= cells.length) continue;
        var sv = String(cells[iSub] || "").trim();
        if (!sv) continue;
        if (!firstSub) firstSub = sv;
        if (iCfg >= 0 && String(cells[iCfg] || "").trim() === config) return sv;
    }
    return firstSub;
}

function relativeSubPath(home, subvol) {
    var h = String(home || "").replace(/\/+$/, "");
    var sv = String(subvol || "/").trim().replace(/\/+$/, "") || "/";
    if (sv === "/") return h.replace(/^\/+/, "");
    if (h === sv) return "";
    if (h.indexOf(sv + "/") === 0) return h.substring(sv.length + 1);
    return h.substring(h.lastIndexOf("/") + 1);
}

// Parse the tagged output of EcosystemApps' Time Machine probe. Snapper errors (e.g. missing ALLOW_USERS
// permission) are carried back instead of being discarded; the selected config decides the snapshot sub-path:
// the "home" config snapshots the @home subvolume, so files live at snapshot/<basename HOME>, not home/<user>.
function parseTimeMachineOutput(text, home) {
    var raw = String(text || ""), lines = raw.split("\n");
    var h = String(home || "").replace(/\/+$/, "");
    var baseName = h.substring(h.lastIndexOf("/") + 1);
    var first = lines.length ? lines[0].trim() : "";
    var res = { backend: "", config: "", subvolume: "", snapshotsPrefix: "", snapshots: [], error: "", subPath: "" };
    if (first.indexOf("TM_CONFIG:") === 0) {
        res.backend = "snapper";
        var cfgPart = first.substring(10).trim();
        var explicitSub = "";
        var colon = cfgPart.indexOf(":");
        if (colon >= 0) { explicitSub = cfgPart.substring(colon + 1).trim(); cfgPart = cfgPart.substring(0, colon).trim(); }
        res.config = cfgPart;
        // Optional marker lines (TM_SUBVOLUME:...) come before the CSV/table body.
        var bodyStart = 1;
        while (bodyStart < lines.length && lines[bodyStart].indexOf("TM_SUBVOLUME:") === 0) {
            explicitSub = lines[bodyStart].substring(13).trim();
            bodyStart++;
        }
        var body = lines.slice(bodyStart).join("\n");
        var subvol = explicitSub || subvolumeFromCsv(body, res.config) || (res.config === "home" ? "/home" : "/");
        res.subvolume = subvol;
        res.snapshotsPrefix = snapshotsPrefixForSubvolume(subvol);
        res.snapshots = parseSnapperList(body, res.snapshotsPrefix);
        res.subPath = relativeSubPath(h, subvol);
        return res;
    }
    if (first.indexOf("TM_ERROR:") === 0) {
        res.backend = "snapper";
        res.config = first.substring(9).trim();
        res.error = lines.slice(1).join("\n").trim() || "snapper list failed";
        return res;
    }
    if (first.indexOf("TM_TIMESHIFT:") === 0) {
        var tsBase = first.substring(13).trim();
        res.backend = "timeshift";
        res.snapshots = parseTimeshiftList(lines.slice(1).join("\n"), tsBase + "/timeshift-btrfs/snapshots");
        res.subPath = "@home/" + baseName;
        return res;
    }
    if (first.indexOf("TIMESHIFT") === 0) {
        // legacy marker still understood by older callers/tests
        res.backend = "timeshift";
        res.snapshots = parseTimeshiftList(lines.slice(1).join("\n"));
        res.subPath = "@home/" + baseName;
        return res;
    }
    res.error = "No Snapper or Timeshift snapshots found.";
    return res;
}

function ownKey(obj, key) { return Object.prototype.hasOwnProperty.call(obj, key); }

function tagMapWithProto(map, tags) {
    var text = JSON.stringify(map);
    var pair = '"__proto__":' + JSON.stringify(tags);
    return JSON.parse(text === "{}" ? "{" + pair + "}" : text.substring(0, text.length - 1) + "," + pair + "}");
}

function toggleFileTag(tagMap, path, tagId) {
    var out = {}, protoTags = null;
    if (tagMap && typeof tagMap === "object") {
        for (var k in tagMap) {
            if (!ownKey(tagMap, k)) continue;
            var v = Array.isArray(tagMap[k]) ? tagMap[k].slice() : [];
            if (k === "__proto__") protoTags = v;
            else out[k] = v;
        }
    }
    var cur = path === "__proto__" ? (protoTags ? protoTags.slice() : [])
        : (ownKey(out, path) && out[path] ? out[path].slice() : []);
    var ix = cur.indexOf(tagId);
    if (ix >= 0) cur.splice(ix, 1);
    else cur.push(tagId);
    if (path === "__proto__") {
        protoTags = cur.length ? cur : null;
    } else if (cur.length === 0) {
        if (ownKey(out, path)) delete out[path];
    } else out[path] = cur;
    return protoTags ? tagMapWithProto(out, protoTags) : out;
}

function taggedPaths(tagMap, tagId) {
    var out = [];
    if (!tagMap || typeof tagMap !== "object") return out;
    for (var p in tagMap) {
        if (ownKey(tagMap, p) && Array.isArray(tagMap[p]) && tagMap[p].indexOf(tagId) >= 0) out.push(p);
    }
    out.sort();
    return out;
}

function parentDir(path) {
    var clean = String(path || "").replace(/\/+$/, "");
    if (!clean || clean === "/") return "/";
    var ix = clean.lastIndexOf("/");
    return ix <= 0 ? "/" : clean.substring(0, ix);
}
