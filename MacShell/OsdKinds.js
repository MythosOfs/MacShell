.pragma library

// What the glass OSD capsule (MacBar.qml, levelOsd) shows for each kind. Pure, so tests/test_osd_kinds.mjs runs it in node.
// Level kinds (volume, brightness, kbd) draw a glyph and the segmented bar; the others draw the compact capsule:
// a glyph (or, for "input", the layout's code badge) and one label. `value` is 0..1 for level kinds, 1 = on / 0 = off otherwise.

function isLevel(kind) { return kind === "volume" || kind === "brightness" || kind === "kbd"; }

// Glyph.kind to draw; "" for "input", which shows its layout badge instead
function glyph(kind) {
    switch (kind) {
    case "brightness": return "sun";
    case "kbd": return "kblight";
    case "copy": return "clipboard";
    case "caps": return "capslock";
    case "micmute": return "mic";
    case "input": return "";
    }
    return "speaker";
}

// Glyph.flag: the slash through the muted microphone, the filled arrow of an active Caps Lock
function glyphFlag(kind, value) {
    if (kind === "micmute") return !(value > 0);
    if (kind === "caps") return value > 0;
    return false;
}

// English label (MacBar passes it through I18n.tr); `text` is the layout's name for "input"
function label(kind, value, text) {
    switch (kind) {
    case "copy": return "Copied to Clipboard";
    case "caps": return value > 0 ? "Caps Lock On" : "Caps Lock Off";
    case "micmute": return value > 0 ? "Microphone On" : "Microphone Muted";
    case "input": return String(text || "");
    }
    return "";
}

// Caps Lock state from `hyprctl -j devices`: the main keyboard's, else whether any keyboard has it on; null = unreadable
function capsFromDevices(json) {
    var ks;
    try { ks = JSON.parse(json).keyboards; } catch (e) { return null; }
    if (!ks || !ks.length) return null;
    for (var i = 0; i < ks.length; i++) if (ks[i] && ks[i].main && ks[i].capsLock !== undefined) return !!ks[i].capsLock;
    var known = false;
    for (var j = 0; j < ks.length; j++) {
        if (!ks[j] || ks[j].capsLock === undefined) continue;
        known = true;
        if (ks[j].capsLock) return true;
    }
    return known ? false : null;
}
