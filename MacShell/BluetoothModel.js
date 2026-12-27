.pragma library

function compare(a, b) {
    if (a.connected !== b.connected) return a.connected ? -1 : 1;
    if (a.paired !== b.paired) return a.paired ? -1 : 1;
    return a.name.localeCompare(b.name);
}

function entries(devices, iconFor) {
    var out = [];
    if (!devices) return out;
    for (var i = 0; i < devices.length; i++) {
        var d = devices[i];
        if (!d) continue;
        var mac = String(d.address || "");
        if (!mac) continue;
        var name = String(d.name || d.deviceName || mac).trim() || mac;
        var bat = d.batteryAvailable && typeof d.battery === "number" && isFinite(d.battery)
            ? String(Math.round(Math.max(0, Math.min(1, d.battery)) * 100)) : "";
        out.push({ mac: mac, name: name, icon: iconFor(name), connected: !!d.connected,
                   paired: !!(d.paired || d.bonded), bat: bat });
    }
    out.sort(compare);
    return out;
}

function connectedCount(devices) {
    var n = 0;
    if (!devices) return n;
    for (var i = 0; i < devices.length; i++) if (devices[i] && devices[i].connected) n++;
    return n;
}

// same name pattern as AUDIO_NAME_RE in assets/mac-earbuds-ctl
var AUDIO_NAME_RE = /buds|airpods|headphones|earbuds|headset|wh-|wf-|sony|bose|sennheiser|jbl|nothing|beats|anker|soundcore/i;

// connected devices mac-earbuds-ctl could count as audio; an empty icon stays in (the script may still match it by UUID)
function connectedAudioCount(devices) {
    var n = 0;
    if (!devices) return n;
    for (var i = 0; i < devices.length; i++) {
        var d = devices[i];
        if (!d || !d.connected) continue;
        var icon = String(d.icon || "").toLowerCase();
        if (!icon || /audio|headset|headphones/.test(icon)
            || AUDIO_NAME_RE.test(String(d.name || "")) || AUDIO_NAME_RE.test(String(d.deviceName || ""))) n++;
    }
    return n;
}

function connectedName(devices, tr) {
    var names = [];
    if (!devices) return "";
    for (var i = 0; i < devices.length; i++) {
        if (!devices[i] || !devices[i].connected) continue;
        names.push(String(devices[i].name || devices[i].address || ""));
    }
    if (names.length === 0) return "";
    if (names.length === 1) return names[0];
    names.sort(function (a, b) { return a.localeCompare(b); });   // deterministic summary, not D-Bus order
    var suffix = typeof tr === "function" ? tr(" Connected") : " Connected";
    return names.length + suffix;
}
