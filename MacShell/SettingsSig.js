.pragma library

function value(v) {
    if (v === null || v === undefined) return "";
    if (Array.isArray(v)) return JSON.stringify(v);
    if (typeof v === "object") {
        var s = String(v);
        return s === "[object Object]" ? JSON.stringify(v) : s;
    }
    return String(v);
}
