.pragma library
// The one place that turns bytes and measured values into text: Quick Look, Spotlight, the desktop, System Settings, the system
// monitors and About This Mac all show sizes from here.
// decimal: the locale's decimal separator, Qt.locale().decimalPoint in QML ("." when left out)

// "512 B", "1,5 KB", "1,50 GB"; "" for something that is no size
function size(bytes, decimal) {
    var b = Number(bytes);
    if (!(b >= 0)) return "";
    if (b < 1024) return Math.round(b) + " B";
    if (b < 1048576) return decimals((b / 1024).toFixed(1), decimal) + " KB";
    if (b < 1073741824) return decimals((b / 1048576).toFixed(1), decimal) + " MB";
    if (b < 1099511627776) return decimals((b / 1073741824).toFixed(2), decimal) + " GB";
    return decimals((b / 1099511627776).toFixed(2), decimal) + " TB";
}

// Transfer speed: "512 B/s", "84 KB/s", "1,2 MB/s"
function rate(bytesPerSec, decimal) {
    var b = Math.max(0, Number(bytesPerSec) || 0);
    if (b >= 1048576) return decimals((b / 1048576).toFixed(1), decimal) + " MB/s";
    return b >= 1024 ? Math.round(b / 1024) + " KB/s" : Math.round(b) + " B/s";
}

// A number, or a finished text from a helper script ("1.2 MB/s"), with the locale's separator
function decimals(value, decimal) {
    return String(value).replace(/(\d)\.(?=\d)/g, "$1" + (decimal || "."));
}
