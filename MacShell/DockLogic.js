.pragma library

function normalizePosition(pos) {
    var p = String(pos || "bottom").toLowerCase();
    return (p === "left" || p === "right") ? p : "bottom";
}

function isVerticalPosition(pos) {
    var p = normalizePosition(pos);
    return p === "left" || p === "right";
}

function expandHome(path, home) {
    var s = String(path || "").trim();
    if (!s) return "";
    if (s === "~") return home || "";
    if (s.indexOf("~/") === 0) return (home || "") + s.substring(1);
    return s;
}

function folderBaseName(path) {
    var clean = String(path || "").replace(/\/+$/, "");
    if (!clean) return "/";
    var ix = clean.lastIndexOf("/");
    return ix >= 0 ? clean.substring(ix + 1) : clean;
}

function normalizeFolders(raw, home) {
    if (!Array.isArray(raw)) return [];
    var out = [], seen = {};
    for (var i = 0; i < raw.length; i++) {
        var r = raw[i];
        var p = typeof r === "string" ? r : (r && typeof r.path === "string" ? r.path : "");
        p = expandHome(p, home);
        if (!p || seen[p]) continue;
        seen[p] = true;
        var view = (r && typeof r.view === "string" && ["fan", "grid", "list"].indexOf(r.view) >= 0) ? r.view : "fan";
        var label = (r && typeof r.name === "string" && r.name.trim()) ? r.name.trim() : folderBaseName(p);
        out.push({ path: p, name: label, view: view });
    }
    return out;
}

function updateRecentApps(prevRecent, closedKeys, pinnedSet, runningSet, maxCount) {
    var limit = Math.max(0, Math.min(10, parseInt(maxCount, 10) || 3));
    var out = [], seen = {};
    var add = function (k) {
        var key = String(k || "").trim().toLowerCase();
        if (!key || key.indexOf("__") === 0 || seen[key]) return;
        if (pinnedSet && pinnedSet[key]) return;
        if (runningSet && runningSet[key]) return;
        seen[key] = true;
        out.push(key);
    };
    if (Array.isArray(closedKeys)) {
        for (var i = 0; i < closedKeys.length; i++) add(closedKeys[i]);
    }
    if (Array.isArray(prevRecent)) {
        for (var j = 0; j < prevRecent.length; j++) add(prevRecent[j]);
    }
    return out.slice(0, limit);
}

function badgeCountFor(item, notifCounts, overrides) {
    if (!item || item.kind !== "app" || item.special) return 0;
    var candidates = [];
    if (item.key) candidates.push(String(item.key).toLowerCase());
    if (item.appId) candidates.push(String(item.appId).toLowerCase());
    if (item.name) candidates.push(String(item.name).toLowerCase());
    var maxVal = 0;
    function checkMap(map) {
        if (!map || typeof map !== "object") return;
        for (var k in map) {
            var val = parseInt(map[k], 10) || 0;
            if (val <= 0) continue;
            var lk = String(k).toLowerCase().trim();
            if (!lk) continue;
            for (var i = 0; i < candidates.length; i++) {
                var c = candidates[i];
                if (!c) continue;
                if (c === lk || c.indexOf(lk) >= 0 || lk.indexOf(c) >= 0) {
                    if (val > maxVal) maxVal = val;
                    break;
                }
            }
        }
    }
    checkMap(overrides);
    checkMap(notifCounts);
    return maxVal;
}

function formatBadgeText(count) {
    var n = parseInt(count, 10) || 0;
    if (n <= 0) return "";
    return n > 99 ? "99+" : String(n);
}

function fanItemTransform(index, total) {
    var i = Math.max(0, index);
    var n = Math.max(1, total);
    var t = n > 1 ? i / (n - 1) : 0;
    return {
        offsetX: Math.round(-Math.pow(t, 1.35) * 26),
        offsetY: Math.round(-(i + 1) * 56),
        rotation: -(1.5 + t * 11.5)
    };
}

function encodeFileUri(path) {
    var p = String(path || "");
    if (!p) return "";
    if (p.indexOf("file://") === 0) p = decodeFileUri(p);
    var joined = p.split("/").map(function (seg) {
        try { return encodeURIComponent(seg); } catch (e) { return seg; }
    }).join("/");
    return (joined.charAt(0) === "/" ? "file://" : "file:///") + joined;
}

function decodeFileUri(uri) {
    var s = String(uri || "").replace(/[\r\n]+$/g, "");
    if (!s) return "";
    if (s.indexOf("file://localhost/") === 0) s = s.substring(16);
    else if (s.indexOf("file://") === 0) s = s.substring(7);
    try { return decodeURIComponent(s); } catch (e) { return s; }
}

function encodeUriList(paths) {
    if (!Array.isArray(paths) || paths.length === 0) return "";
    var out = [], seen = {};
    for (var i = 0; i < paths.length; i++) {
        var raw = String(paths[i] || "");
        if (!raw) continue;
        var uri = encodeFileUri(raw);
        if (!uri || seen[uri]) continue;
        seen[uri] = true;
        out.push(uri);
    }
    return out.length > 0 ? (out.join("\r\n") + "\r\n") : "";
}

function decodeUriList(text) {
    var lines = String(text || "").split(/\r?\n/);
    var out = [], seen = {};
    for (var i = 0; i < lines.length; i++) {
        var line = lines[i];
        if (!line || line.charAt(0) === "#") continue;
        var p = decodeFileUri(line);
        if (!p || seen[p]) continue;
        seen[p] = true;
        out.push(p);
    }
    return out;
}

function toLocalPath(raw) {
    var s = String(raw || "").replace(/[\r\n]+$/g, "");
    if (!s) return "";
    if (s.indexOf("file://") === 0) return decodeFileUri(s);
    if (/^[A-Za-z][A-Za-z0-9+.-]*:\/\//.test(s)) return "";
    return s;
}

function toLocalPaths(paths) {
    var out = [], seen = {};
    if (!Array.isArray(paths)) return out;
    for (var i = 0; i < paths.length; i++) {
        var p = toLocalPath(paths[i]);
        if (!p || seen[p]) continue;
        seen[p] = true;
        out.push(p);
    }
    return out;
}

function parseDesktopMimeLine(line) {
    var raw = String(line || "");
    if (raw.indexOf("MimeType=") === 0) raw = raw.substring(9);
    var parts = raw.split(";"), out = [], seen = {};
    for (var i = 0; i < parts.length; i++) {
        var m = parts[i].trim().toLowerCase();
        if (!m || m.indexOf("/") < 1 || seen[m]) continue;
        seen[m] = true;
        out.push(m);
    }
    return out;
}

function parseDesktopMimeTable(stdoutText) {
    var map = {};
    var lines = String(stdoutText || "").split("\n");
    for (var i = 0; i < lines.length; i++) {
        var line = lines[i];
        if (!line) continue;
        var tab = line.indexOf("\t");
        if (tab <= 0) continue;
        var id = line.substring(0, tab).trim().toLowerCase().replace(/\.desktop$/, "");
        if (!id) continue;
        map[id] = parseDesktopMimeLine(line.substring(tab + 1));
    }
    return map;
}

var _EXT_MIMES = {
    "png": ["image/png"],
    "jpg": ["image/jpeg"],
    "jpeg": ["image/jpeg"],
    "jpe": ["image/jpeg"],
    "webp": ["image/webp"],
    "gif": ["image/gif"],
    "bmp": ["image/bmp"],
    "svg": ["image/svg+xml"],
    "avif": ["image/avif"],
    "ico": ["image/vnd.microsoft.icon", "image/x-icon"],
    "tif": ["image/tiff"],
    "tiff": ["image/tiff"],
    "heic": ["image/heic", "image/heif"],
    "heif": ["image/heif", "image/heic"],
    "jxl": ["image/jxl"],
    "psd": ["image/vnd.adobe.photoshop"],
    "xcf": ["image/x-xcf"],
    "pdf": ["application/pdf"],
    "html": ["text/html"],
    "htm": ["text/html"],
    "xhtml": ["application/xhtml+xml", "text/html"],
    "xml": ["application/xml", "text/xml"],
    "md": ["text/markdown", "text/plain"],
    "markdown": ["text/markdown", "text/plain"],
    "csv": ["text/csv", "text/plain"],
    "tsv": ["text/tab-separated-values", "text/plain"],
    "txt": ["text/plain"],
    "text": ["text/plain"],
    "log": ["text/plain"],
    "ini": ["text/plain"],
    "conf": ["text/plain"],
    "cfg": ["text/plain"],
    "json": ["application/json", "text/plain"],
    "yaml": ["application/x-yaml", "text/yaml", "text/plain"],
    "yml": ["application/x-yaml", "text/yaml", "text/plain"],
    "toml": ["application/toml", "text/plain"],
    "rtf": ["application/rtf", "text/rtf"],
    "epub": ["application/epub+zip"],
    "js": ["text/javascript", "application/javascript", "text/plain"],
    "mjs": ["text/javascript", "application/javascript", "text/plain"],
    "cjs": ["text/javascript", "application/javascript", "text/plain"],
    "ts": ["text/typescript", "text/plain"],
    "tsx": ["text/tsx", "text/plain"],
    "jsx": ["text/jsx", "text/plain"],
    "py": ["text/x-python", "text/plain"],
    "sh": ["application/x-shellscript", "text/x-shellscript", "text/plain"],
    "bash": ["application/x-shellscript", "text/x-shellscript", "text/plain"],
    "zsh": ["application/x-shellscript", "text/x-shellscript", "text/plain"],
    "c": ["text/x-csrc", "text/plain"],
    "h": ["text/x-chdr", "text/plain"],
    "cpp": ["text/x-c++src", "text/plain"],
    "cc": ["text/x-c++src", "text/plain"],
    "cxx": ["text/x-c++src", "text/plain"],
    "hpp": ["text/x-c++hdr", "text/plain"],
    "rs": ["text/rust", "text/plain"],
    "go": ["text/x-go", "text/plain"],
    "java": ["text/x-java", "text/plain"],
    "css": ["text/css", "text/plain"],
    "qml": ["text/x-qml", "text/plain"],
    "lua": ["text/x-lua", "text/plain"],
    "sql": ["application/sql", "text/plain"],
    "php": ["application/x-php", "text/plain"],
    "rb": ["application/x-ruby", "text/plain"],
    "mp3": ["audio/mpeg"],
    "flac": ["audio/flac"],
    "wav": ["audio/wav", "audio/x-wav"],
    "ogg": ["audio/ogg"],
    "oga": ["audio/ogg"],
    "opus": ["audio/opus", "audio/ogg"],
    "m4a": ["audio/mp4"],
    "aac": ["audio/aac"],
    "wma": ["audio/x-ms-wma"],
    "mp4": ["video/mp4"],
    "m4v": ["video/mp4"],
    "mkv": ["video/x-matroska"],
    "webm": ["video/webm"],
    "mov": ["video/quicktime"],
    "avi": ["video/x-msvideo"],
    "wmv": ["video/x-ms-wmv"],
    "flv": ["video/x-flv"],
    "zip": ["application/zip"],
    "tar": ["application/x-tar"],
    "tgz": ["application/x-compressed-tar", "application/gzip"],
    "gz": ["application/gzip"],
    "tbz2": ["application/x-bzip-compressed-tar", "application/x-bzip2"],
    "bz2": ["application/x-bzip2", "application/bzip2"],
    "txz": ["application/x-xz-compressed-tar", "application/x-xz"],
    "xz": ["application/x-xz"],
    "zst": ["application/zstd"],
    "7z": ["application/x-7z-compressed"],
    "rar": ["application/vnd.rar", "application/x-rar"],
    "docx": ["application/vnd.openxmlformats-officedocument.wordprocessingml.document"],
    "xlsx": ["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
    "pptx": ["application/vnd.openxmlformats-officedocument.presentationml.presentation"],
    "odt": ["application/vnd.oasis.opendocument.text"],
    "ods": ["application/vnd.oasis.opendocument.spreadsheet"],
    "odp": ["application/vnd.oasis.opendocument.presentation"],
    "doc": ["application/msword"],
    "xls": ["application/vnd.ms-excel"],
    "ppt": ["application/vnd.ms-powerpoint"],
    "torrent": ["application/x-bittorrent"],
    "desktop": ["application/x-desktop"],
    "appimage": ["application/x-executable"],
    "iso": ["application/x-cd-image"]
};

var _COMPOUND_EXT_MIMES = {
    ".tar.gz": ["application/x-compressed-tar", "application/gzip"],
    ".tar.bz2": ["application/x-bzip-compressed-tar", "application/x-bzip2"],
    ".tar.xz": ["application/x-xz-compressed-tar", "application/x-xz"],
    ".tar.zst": ["application/x-zstd-compressed-tar", "application/zstd"]
};

function mimeTypesForPath(path, isDir) {
    var local = toLocalPath(path);
    if (!local) return [];
    if (isDir === true || (local.length > 1 && local.charAt(local.length - 1) === "/")) {
        return ["inode/directory"];
    }
    var base = folderBaseName(local).toLowerCase();
    for (var ce in _COMPOUND_EXT_MIMES) {
        if (base.length > ce.length && base.substring(base.length - ce.length) === ce) {
            return _COMPOUND_EXT_MIMES[ce].slice();
        }
    }
    var dot = base.lastIndexOf(".");
    if (dot > 0 && dot < base.length - 1) {
        var ext = base.substring(dot + 1);
        if (_EXT_MIMES[ext]) return _EXT_MIMES[ext].slice();
        return ["application/octet-stream"];
    }
    if (base === "readme" || base === "license" || base === "makefile" || base === "changelog" || base === "notes") {
        return ["text/plain"];
    }
    return ["application/octet-stream"];
}

function mimeMatchesPattern(fileMime, pattern) {
    var fm = String(fileMime || "").trim().toLowerCase();
    var pat = String(pattern || "").trim().toLowerCase();
    if (!fm || !pat) return false;
    if (pat.indexOf("x-scheme-handler/") === 0) return false;
    if (pat === fm) return true;
    if (pat === "*/*") return true;
    if (pat === "application/octet-stream" && fm !== "inode/directory") return true;
    var slash = pat.indexOf("/*");
    if (slash > 0 && slash === pat.length - 2) {
        var prefix = pat.substring(0, slash + 1);
        return fm.indexOf(prefix) === 0;
    }
    return false;
}

function appAcceptsDropPaths(appMimeTypes, paths, dirSet) {
    if (!Array.isArray(appMimeTypes) || appMimeTypes.length === 0) return false;
    var filePatterns = [];
    for (var i = 0; i < appMimeTypes.length; i++) {
        var pat = String(appMimeTypes[i] || "").trim().toLowerCase();
        if (!pat || pat.indexOf("x-scheme-handler/") === 0) continue;
        filePatterns.push(pat);
    }
    if (filePatterns.length === 0) return false;
    // Opaque external drag where Qt did not expose URLs before drop: allow apps with file MimeTypes
    if (paths === null || paths === undefined) return true;
    if (!Array.isArray(paths) || paths.length === 0) return false;
    for (var j = 0; j < paths.length; j++) {
        var lp = toLocalPath(paths[j]);
        if (!lp) continue;
        var isDir = !!(dirSet && dirSet[lp] === true);
        var mimes = mimeTypesForPath(lp, isDir);
        for (var k = 0; k < mimes.length; k++) {
            for (var p = 0; p < filePatterns.length; p++) {
                if (mimeMatchesPattern(mimes[k], filePatterns[p])) return true;
            }
        }
    }
    return false;
}

function dragExceedsThreshold(dx, dy, thresholdPx) {
    var t = (typeof thresholdPx === "number" && thresholdPx > 0) ? thresholdPx : 4;
    return (dx * dx + dy * dy) >= (t * t);
}

function clampHotSpot(x, y, width, height) {
    var w = Math.max(1, Number(width) || 1);
    var h = Math.max(1, Number(height) || 1);
    return {
        x: Math.max(4, Math.min(w - 4, Math.round(Number(x) || w / 2))),
        y: Math.max(4, Math.min(h - 4, Math.round(Number(y) || h / 2)))
    };
}

function tokenizeDesktopExec(execStr) {
    var s = String(execStr || "");
    var tokens = [], cur = "", inToken = false, quote = "";
    for (var i = 0; i < s.length; i++) {
        var ch = s.charAt(i);
        if (quote === '"') {
            if (ch === "\\" && i + 1 < s.length) {
                var nx = s.charAt(i + 1);
                if (nx === '"' || nx === "`" || nx === "$" || nx === "\\") { cur += nx; i++; continue; }
            }
            if (ch === '"') { quote = ""; continue; }
            cur += ch;
        } else if (quote === "'") {
            if (ch === "'") { quote = ""; continue; }
            cur += ch;
        } else {
            if (ch === " " || ch === "\t" || ch === "\r" || ch === "\n") {
                if (inToken) { tokens.push(cur); cur = ""; inToken = false; }
            } else if (ch === '"' || ch === "'") {
                quote = ch; inToken = true;
            } else if (ch === "\\" && i + 1 < s.length) {
                cur += s.charAt(++i); inToken = true;
            } else {
                cur += ch; inToken = true;
            }
        }
    }
    if (inToken) tokens.push(cur);
    return tokens;
}

function _normalizeDropItems(paths) {
    var out = [];
    if (!Array.isArray(paths)) return out;
    for (var i = 0; i < paths.length; i++) {
        var raw = String(paths[i] || "").replace(/[\r\n]+$/g, "");
        if (!raw) continue;
        if (raw.indexOf("file://") === 0) {
            var localPath = decodeFileUri(raw);
            if (localPath) out.push({ path: localPath, uri: encodeFileUri(localPath) });
        } else if (/^[A-Za-z][A-Za-z0-9+.-]*:\/\//.test(raw)) {
            out.push({ path: raw, uri: raw });
        } else {
            out.push({ path: raw, uri: encodeFileUri(raw) });
        }
    }
    return out;
}

function _expandExecTokens(tokens, items, opts) {
    var argv = [], usedFiles = false;
    var icon = (opts && opts.icon) ? String(opts.icon) : "";
    var name = (opts && opts.name) ? String(opts.name) : "";
    var desktopFile = (opts && opts.desktopFile) ? String(opts.desktopFile) : "";
    for (var i = 0; i < tokens.length; i++) {
        var tok = tokens[i];
        if (tok === "%F") {
            usedFiles = true;
            for (var a = 0; a < items.length; a++) argv.push(items[a].path);
            continue;
        }
        if (tok === "%U") {
            usedFiles = true;
            for (var b = 0; b < items.length; b++) argv.push(items[b].uri);
            continue;
        }
        if (tok === "%f") {
            usedFiles = true;
            if (items.length > 0) argv.push(items[0].path);
            continue;
        }
        if (tok === "%u") {
            usedFiles = true;
            if (items.length > 0) argv.push(items[0].uri);
            continue;
        }
        if (tok === "%i") {
            if (icon) { argv.push("--icon"); argv.push(icon); }
            continue;
        }
        if (tok === "%c") {
            if (name) argv.push(name);
            continue;
        }
        if (tok === "%k") {
            if (desktopFile) argv.push(desktopFile);
            continue;
        }
        if (tok === "%d" || tok === "%D" || tok === "%n" || tok === "%N" || tok === "%v" || tok === "%m") {
            continue;
        }
        if (tok.indexOf("%") < 0) {
            argv.push(tok);
            continue;
        }
        var built = "";
        for (var j = 0; j < tok.length; j++) {
            var ch = tok.charAt(j);
            if (ch !== "%" || j + 1 >= tok.length) { built += ch; continue; }
            var code = tok.charAt(j + 1);
            j++;
            if (code === "%") built += "%";
            else if (code === "f") { usedFiles = true; if (items.length > 0) built += items[0].path; }
            else if (code === "u") { usedFiles = true; if (items.length > 0) built += items[0].uri; }
            else if (code === "F") { usedFiles = true; built += items.map(function (x) { return x.path; }).join(" "); }
            else if (code === "U") { usedFiles = true; built += items.map(function (x) { return x.uri; }).join(" "); }
            else if (code === "c") built += name;
            else if (code === "k") built += desktopFile;
            else if (code === "i" || code === "d" || code === "D" || code === "n" || code === "N" || code === "v" || code === "m") { /* drop */ }
            else built += "%" + code;
        }
        argv.push(built);
    }
    if (!usedFiles) {
        for (var k = 0; k < items.length; k++) argv.push(items[k].path);
    }
    if (argv.length > 0 && /^[A-Za-z_][A-Za-z0-9_]*=/.test(argv[0])) {
        argv.unshift("env");
    }
    return argv;
}

function buildOpenFilesCommands(desktopExec, paths, opts) {
    var items = _normalizeDropItems(paths);
    if (items.length === 0) return [];
    var tokens = Array.isArray(desktopExec)
        ? desktopExec.map(function (t) { return String(t); })
        : tokenizeDesktopExec(desktopExec);
    if (tokens.length === 0) {
        return items.map(function (it) { return ["xdg-open", it.path]; });
    }
    var hasSingle = false, hasMulti = false;
    for (var i = 0; i < tokens.length; i++) {
        var t = tokens[i];
        for (var j = 0; j < t.length - 1; j++) {
            if (t.charAt(j) !== "%") continue;
            var c = t.charAt(++j);
            if (c === "f" || c === "u") hasSingle = true;
            else if (c === "F" || c === "U") hasMulti = true;
        }
    }
    if (hasSingle && !hasMulti && items.length > 1) {
        var cmds = [];
        for (var m = 0; m < items.length; m++) {
            var one = _expandExecTokens(tokens, [items[m]], opts);
            if (one.length > 0) cmds.push(one);
        }
        return cmds;
    }
    var argv = _expandExecTokens(tokens, items, opts);
    return argv.length > 0 ? [argv] : [];
}

function buildOpenFilesArgs(desktopExec, paths, opts) {
    var cmds = buildOpenFilesCommands(desktopExec, paths, opts);
    return cmds.length > 0 ? cmds[0] : null;
}

function parseFolderListing(stdoutText, folderPath) {
    var out = [], lines = String(stdoutText || "").split("\n");
    var base = String(folderPath || "").replace(/\/+$/, "");
    for (var i = 0; i < lines.length; i++) {
        var line = lines[i];
        if (!line) continue;
        var parts = line.split("\t");
        if (parts.length < 3) continue;
        var mtime = Number(parts[0]) || 0;
        var kind = parts[1]; // "d" or "f"
        var name = parts.slice(2).join("\t");
        if (!name || name.charAt(0) === ".") continue;
        var ext = "";
        var dot = name.lastIndexOf(".");
        if (kind !== "d" && dot > 0) ext = name.substring(dot + 1).toLowerCase();
        var isImg = ["png", "jpg", "jpeg", "webp", "gif", "bmp", "svg"].indexOf(ext) >= 0;
        out.push({
            name: name,
            path: base + "/" + name,
            isDir: kind === "d",
            isImage: isImg,
            ext: ext,
            mtime: mtime
        });
    }
    return out;
}
