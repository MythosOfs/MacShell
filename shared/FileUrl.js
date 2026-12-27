.pragma library

// Canonical local-path -> file:// URL encoder shared across MacShell, MacLock, MacGreeter, and MacInstaller.
//
// - Empty / non-string input returns "".
// - Existing file:// URLs pass through unchanged.
// - Non-absolute paths (anything not starting with "/") return "".
// - Encodes `#` and `?` in addition to encodeURI() so filenames containing `#` or `?` are never truncated
//   as URL fragments or query strings.
function fromPath(path) {
    if (!path || typeof path !== "string") return "";
    if (path.indexOf("\u0000") >= 0 || /%00/i.test(path)) return "";
    var isFileUrl = path.indexOf("file://") === 0;
    if (isFileUrl && /%(?![0-9A-Fa-f]{2})/.test(path)) return "";
    // A raw ? or # ends the path of a URL, in a local path it belongs to the file name. Decoding is only for the
    // check below; it goes byte by byte because a local name may hold any %XX, not just valid UTF-8.
    var decoded = isFileUrl ? path.replace(/[?#].*$/, "") : path;
    while (/%[0-9A-Fa-f]{2}/.test(decoded))
        decoded = decoded.replace(/%([0-9A-Fa-f]{2})/g, function (_, h) { return String.fromCharCode(parseInt(h, 16)); });
    if (decoded.indexOf("\u0000") >= 0) return "";
    // Code files are refused by their full name and by the name in front of a ? or #.
    var code = /\.(?:qml|js|mjs|frag|qsb)\/*$/i;
    if (code.test(decoded) || code.test(decoded.replace(/[?#].*$/, ""))) return "";
    if (isFileUrl) return path;
    if (path.charAt(0) !== "/") return "";
    return "file://" + encodeURI(path).replace(/#/g, "%23").replace(/\?/g, "%3F");
}

// Like fromPath(), but preserves non-file URLs (https://, image://, etc.) untouched
// and only converts absolute local paths (starting with "/").
function fromPathOrUrl(value) {
    if (!value || typeof value !== "string") return "";
    if (value.charAt(0) === "/") return fromPath(value);
    return value;
}

// Schemes a copied string may be handed to xdg-open. Everything else — file:, data:, javascript:,
// application-specific handlers, absolute paths, scheme-relative //host — is refused, so a copied string can
// never launch a local program or a dangerous URI handler. A bare host ("www.x.org/path") becomes https.
var OPEN_SCHEMES = { http: 1, https: 1, mailto: 1 };

function safeOpenUrl(value) {
    if (!value || typeof value !== "string") return "";
    var s = value.trim();
    if (s === "" || s.charAt(0) === "/" || s.indexOf("//") === 0) return "";
    var m = /^([a-z][a-z0-9+.-]*):/i.exec(s);
    if (!m) {
        if (/^[a-z0-9-]+(\.[a-z0-9-]+)+([\/?#]|$)/i.test(s)) return "https://" + s;
        return "";
    }
    return OPEN_SCHEMES[m[1].toLowerCase()] === 1 ? s : "";
}
