.pragma library
// Text colour with usable contrast on an accent background (light accents need dark text).
function textFor(c) {
    function lin(v) { return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
    var l = 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
    return l > 0.35 ? "#000000" : "#FFFFFF";
}
