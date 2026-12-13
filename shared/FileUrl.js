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
    if (path.indexOf("file://") === 0) return path;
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
