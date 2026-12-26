.pragma library

// Splits the output of `hyprctl --batch "j/monitors; j/clients"` into its two JSON arrays.
//
// hyprctl prints each command's result followed by its own newlines, so the separator differs between
// versions ("]\n[" on some builds, "]\n\n\n[" on Hyprland 0.57.0). Scanning for a literal separator is
// therefore wrong; this walks the text with bracket depth while ignoring brackets inside JSON strings
// (window titles can contain "] [" or escaped quotes) and parses the two halves.
//
// Returns [monitors, clients] or null when the text is not two JSON arrays.
function split(t) {
    if (typeof t !== "string") return null;
    var depth = 0, inStr = false, esc = false, start = -1;
    for (var i = 0; i < t.length; i++) {
        var ch = t.charAt(i);
        if (inStr) {
            if (esc) esc = false;
            else if (ch === "\\") esc = true;
            else if (ch === "\"") inStr = false;
            continue;
        }
        if (ch === "\"") inStr = true;
        else if (ch === "[") { if (depth === 0 && start < 0) start = i; depth++; }
        else if (ch === "]") {
            depth--;
            if (depth === 0 && start >= 0) {
                if (!/^\s*$/.test(t.slice(0, start))) return null;
                var rest = t.slice(i + 1).replace(/^\s+/, "");
                try {
                    var first = JSON.parse(t.slice(start, i + 1));
                    var second = JSON.parse(rest);
                    return (Array.isArray(first) && Array.isArray(second)) ? [first, second] : null;
                }
                catch (e) { return null; }
            }
        }
    }
    return null;
}
