import QtQuick
import Quickshell

Scope {
    property var barCtx: null
    function convertDbusItems(list) {
        var out = [];
        if (!Array.isArray(list)) return out;
        for (var i = 0; i < list.length; i++) {
            var it = list[i];
            if (!it) continue;
            if (it.kind === "sep") { out.push(barCtx.msep()); continue; }
            var kids = Array.isArray(it.children) && it.children.length > 0 ? convertDbusItems(it.children) : null;
            var rec = {
                kind: "item",
                label: String(it.label || ""),
                shortcut: String(it.shortcut || ""),
                disabled: it.disabled === true,
                run: (function (id) { return function () { barCtx.activateAppMenuItem(id); }; })(it.id)
            };
            if (it.checked !== undefined) rec.checked = !!it.checked;
            if (it.id !== undefined) rec.dbusId = Number(it.id);
            if (kids && kids.length > 0) rec.children = kids;
            out.push(rec);
        }
        return out;
    }
}
