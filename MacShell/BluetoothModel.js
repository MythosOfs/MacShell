.pragma library

function compare(a, b) {
    if (a.connected !== b.connected) return a.connected ? -1 : 1;
    if (a.paired !== b.paired) return a.paired ? -1 : 1;
    return a.name.localeCompare(b.name);
}

function entries(devices, iconFor) {
    var out = [];
    for (var i = 0; i < devices.length; i++) {
        var d = devices[i], mac = String(d.address || "");
        if (!mac) continue;
        var name = String(d.name || d.deviceName || mac).trim() || mac;
        out.push({ mac: mac, name: name, icon: iconFor(name), connected: !!d.connected,
                   paired: !!(d.paired || d.bonded),
                   bat: d.batteryAvailable ? String(Math.round(d.battery)) : "" });
    }
    out.sort(compare);
    return out;
}

function connectedCount(devices) {
    var n = 0;
    for (var i = 0; i < devices.length; i++) if (devices[i].connected) n++;
    return n;
}

function connectedName(devices) {
    var n = 0, first = "";
    for (var i = 0; i < devices.length; i++) {
        if (!devices[i].connected) continue;
        n++;
        if (!first) first = String(devices[i].name || devices[i].address || "");
    }
    return n === 1 ? first : (n > 1 ? n + " Connected" : "");
}
