// The Displays page of System Settings. SettingsWindow loads it by URL into its content Loader.
import QtQuick
import "shared/I18n.js" as I18n
import "shared/Contrast.js" as Contrast
import "DisplayLayout.js" as DisplayLayout

Column {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    id: dispPane
    spacing: 10
    // Editable draft of the arrangement; nothing reaches Hyprland until "Apply".
    property var draft: ({})
    property var edited: []                 // monitors changed by hand since the last Apply or profile; all others follow the live state
    property bool draftReady: false
    property string selected: ""
    property var guides: []
    readonly property var activeMonitors: {
        var out = [];
        for (var i = 0; i < root.monList.length; i++) {
            var m = root.monList[i];
            if (entryOf(m.name).enabled !== false) out.push(m);
        }
        return out;
    }
    readonly property var selectedMonitor: {
        for (var i = 0; i < root.monList.length; i++) if (root.monList[i].name === selected) return root.monList[i];
        return root.monList.length > 0 ? root.monList[0] : null;
    }
    readonly property var selectedModes: DisplayLayout.pickableModes(selectedMonitor)
    readonly property var selectedEntry: selectedMonitor ? entryOf(selectedMonitor.name) : ({ enabled: true, mode: "", position: "auto", scale: 1, transform: 0, vrr: 0 })

    function dismissCustomScale() {
        scaleRow.customScaleInvalid = false;
        scaleRow.customScaleTarget = "";
        customScale.discardInput();
        customScale.visible = false;
    }
    onSelectedChanged: dismissCustomScale()

    Component.onCompleted: { root.refreshMons(); initDraft(); }
    Connections {
        target: root
        function onMonListChanged() {
            if (!dispPane.draftReady) dispPane.initDraft();
            else dispPane.mergeNewMonitors();
        }
        function onPendingLayoutChanged() { if (root.pendingLayout !== null) dispPane.edited = []; }
    }
    // the primary display, else the first one that is on: a switched-off output is only picked when nothing else is there
    function defaultSelected() {
        var on = root.monList.filter(function (m) { return entryOf(m.name).enabled; }).map(function (m) { return m.name; });
        var pri = root.monitorPrimary || root.monitor;
        return on.indexOf(pri) >= 0 ? pri : on.length > 0 ? on[0] : root.monList[0].name;
    }
    function mergeNewMonitors() {
        if (root.monList.length === 0) return;
        var live = root.monitorLayout(), o = {}, occupied = [];
        for (var k in draft) {
            var keep = edited.indexOf(k) >= 0 || !live[k] || (!live[k].enabled && !draft[k].enabled);
            if (!keep && !live[k].enabled) continue;      // just switched off: placed below like a new one
            o[k] = keep ? draft[k] : live[k];
            occupied.push(rectOf2(k, o[k]));
        }
        var right = 0;
        for (var i = 0; i < occupied.length; i++) right = Math.max(right, occupied[i].x + occupied[i].w);
        for (var m = 0; m < root.monList.length; m++) {
            var nm = root.monList[m].name;
            if (o[nm] !== undefined) continue;
            var entry = live[nm] || { enabled: true, mode: "", position: right + "x0", scale: 1, transform: 0, vrr: 0 };
            var r = rectOf2(nm, entry), clash = false;
            for (var j = 0; j < occupied.length; j++) if (DisplayLayout.rectsOverlap(r, occupied[j])) clash = true;
            if (clash) { entry = { enabled: entry.enabled, mode: entry.mode, position: right + "x0", scale: entry.scale, transform: entry.transform, vrr: entry.vrr }; r = rectOf2(nm, entry); }
            o[nm] = entry;
            occupied.push(r);
            right = Math.max(right, r.x + r.w);
        }
        draft = o;
        if (!live[selected]) selected = defaultSelected();
    }

    function posOf(entry) {
        var m = /^(-?\d+)x(-?\d+)$/.exec(entry && entry.position ? entry.position : "");
        return m ? { x: parseInt(m[1]), y: parseInt(m[2]) } : { x: 0, y: 0 };
    }
    function entryOf(name) {
        return draft[name] || { enabled: true, mode: "", position: "auto", scale: 1, transform: 0, vrr: 0 };
    }
    function setEntry(name, patch) {
        var o = {};
        for (var k in draft) o[k] = draft[k];
        var e = entryOf(name), merged = {};
        for (var f in e) merged[f] = e[f];
        for (var g in patch) merged[g] = patch[g];
        o[name] = merged;
        draft = o;
        edited = edited.concat([name]);
    }
    function rectOf(m) {
        return rectOf2(m.name, entryOf(m.name));
    }
    function allRects() {
        var out = [];
        for (var i = 0; i < root.monList.length; i++) out.push(rectOf(root.monList[i]));
        return out;
    }
    function initDraft() {
        if (root.monList.length === 0) return;
        var live = root.monitorLayout(), o = {}, occupied = [];
        // Enabled displays keep their real place; a disabled one that would stack on top of another
        // (Hyprland reports 0x0 for powered-off outputs) is laid out to the right so it stays visible.
        for (var k in live) {
            if (live[k].enabled) { o[k] = live[k]; occupied.push(rectOf2(k, live[k])); }
        }
        var right = 0;
        for (var i = 0; i < occupied.length; i++) right = Math.max(right, occupied[i].x + occupied[i].w);
        for (var n in live) {
            if (live[n].enabled) continue;
            var r = rectOf2(n, live[n]), clash = false;
            for (var j = 0; j < occupied.length; j++) if (DisplayLayout.rectsOverlap(r, occupied[j])) clash = true;
            if (clash) { live[n].position = right + "x0"; right += r.w; }
            o[n] = live[n];
            occupied.push(rectOf2(n, live[n]));
        }
        draft = o;
        edited = [];
        draftReady = true;
        if (!live[selected]) selected = defaultSelected();
    }
    function rectOf2(name, e) {
        var m = null;
        for (var i = 0; i < root.monList.length; i++) if (root.monList[i].name === name) m = root.monList[i];
        if (!m) return { name: name, x: 0, y: 0, w: 1, h: 1 };
        var p = posOf(e);
        var sz = DisplayLayout.logicalSize(DisplayLayout.draftMonitor(m, e));
        return { name: name, x: p.x, y: p.y, w: Math.max(1, sz.w), h: Math.max(1, sz.h) };
    }
    function draftLayout() {
        var o = {};
        for (var k in draft) {
            var e = draft[k];
            o[k] = { enabled: e.enabled, mode: e.mode, position: e.position, scale: e.scale, transform: e.transform, vrr: e.vrr };
        }
        return o;
    }
    function applyDraft() { root.stageArrangement(draftLayout(), root.barState(), root.dockState(), I18n.tr("Custom layout")); }
    function nudgeSelected(dx, dy) {
        if (!selectedMonitor) return;
        var p = posOf(entryOf(selectedMonitor.name));
        setEntry(selectedMonitor.name, { position: (p.x + dx) + "x" + (p.y + dy) });
    }

    // ── monitor canvas (macOS Displays arrangement) ──
    Rectangle {
        id: canvas
        width: parent.width; height: 250; radius: 12
        color: pal.dark ? "#111113" : "#ECECF0"
        border.width: 1; border.color: pal.cardBorder
        clip: true
        readonly property var rects: dispPane.allRects()
        readonly property var view: DisplayLayout.fitTransform(rects, width, height, 22)
        property int dragIndex: -1

        // dotted grid so the empty canvas reads as a workspace
        Canvas {
            id: dispGridCanvas
            anchors.fill: parent
            property bool isDark: pal.dark
            onIsDarkChanged: requestPaint()
            onPaint: {
                var c = getContext("2d"); c.reset();
                c.fillStyle = isDark ? "rgba(255,255,255,0.055)" : "rgba(0,0,0,0.07)";
                for (var x = 14; x < width; x += 18)
                    for (var y = 14; y < height; y += 18) c.fillRect(x, y, 1.5, 1.5);
            }
        }
        // magnetic snap guides
        Repeater {
            model: dispPane.guides
            delegate: Rectangle {
                required property var modelData
                color: root.accent; opacity: 0.85
                x: modelData.axis === "x" ? canvas.view.ox + modelData.at * canvas.view.scale : canvas.view.ox + modelData.from * canvas.view.scale
                y: modelData.axis === "x" ? canvas.view.oy + modelData.from * canvas.view.scale : canvas.view.oy + modelData.at * canvas.view.scale
                width: modelData.axis === "x" ? 1 : Math.max(1, (modelData.to - modelData.from) * canvas.view.scale)
                height: modelData.axis === "x" ? Math.max(1, (modelData.to - modelData.from) * canvas.view.scale) : 1
            }
        }
        Repeater {
            model: root.monList
            delegate: Rectangle {
                id: monBox
                required property var modelData
                required property int index
                readonly property var entry: dispPane.entryOf(modelData.name)
                readonly property var monRect: dispPane.rectOf(modelData)
                readonly property bool isMain: modelData.name === (root.monitorPrimary || root.monitor)
                readonly property bool isSel: dispPane.selected === modelData.name
                property bool dragging: false
                property real dragX: 0
                property real dragY: 0
                x: dragging ? dragX : canvas.view.ox + monRect.x * canvas.view.scale
                y: dragging ? dragY : canvas.view.oy + monRect.y * canvas.view.scale
                width: Math.max(46, monRect.w * canvas.view.scale)
                height: Math.max(34, monRect.h * canvas.view.scale)
                radius: 8
                color: entry.enabled ? (isSel ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.24) : (pal.dark ? "#26262B" : "#FFFFFF")) : Qt.rgba(pal.text.r, pal.text.g, pal.text.b, 0.06)
                border.width: isSel ? 2 : 1
                border.color: isSel ? root.accent : (entry.enabled ? pal.cardBorder : pal.text2)
                opacity: entry.enabled ? 1 : 0.62
                Behavior on color { ColorAnimation { duration: 140 } }

                Column {
                    anchors.centerIn: parent
                    spacing: 2
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: monBox.width - 12; horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                        text: (monBox.modelData.description || monBox.modelData.name).replace(/\s*\(.*\)$/, "")
                        color: pal.text; font.family: pal.fam; font.pixelSize: Math.min(12, Math.max(9, monBox.height * 0.16)); font.weight: Font.DemiBold
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: monBox.width - 8; horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                        text: monBox.monRect.w + " × " + monBox.monRect.h
                              + ((!monBox.entry.enabled && monBox.height < 64) ? " · " + I18n.tr("Off") : "")
                        color: pal.text2; font.family: pal.fam
                        font.pixelSize: (!monBox.entry.enabled && monBox.height < 64) ? 9 : 10
                    }
                }
                Rectangle {
                    visible: monBox.isMain
                    anchors.top: parent.top; anchors.left: parent.left; anchors.margins: 4
                    width: 32; height: 14; radius: 7
                    color: root.accent
                    Text { anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Main"); color: Contrast.textFor(root.accent); font.family: pal.fam; font.pixelSize: 9; font.weight: Font.DemiBold }
                }
                Rectangle {
                    visible: !monBox.entry.enabled && monBox.height >= 64
                    anchors.bottom: parent.bottom; anchors.right: parent.right; anchors.margins: 4
                    width: 26; height: 14; radius: 7
                    color: Qt.rgba(pal.text.r, pal.text.g, pal.text.b, 0.16)
                    Text { anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Off"); color: pal.text2; font.family: pal.fam; font.pixelSize: 9 }
                }
                MouseArea {
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
                    property real pX: 0
                    property real pY: 0
                    property real sX: 0
                    property real sY: 0
                    onPressed: {
                        dispPane.selected = monBox.modelData.name;
                        pX = mouseX; pY = mouseY; sX = monBox.x; sY = monBox.y;
                        monBox.dragX = monBox.x; monBox.dragY = monBox.y; monBox.dragging = true;
                    }
                    onPositionChanged: mouse => {
                        if (!pressed || !monBox.dragging) return;
                        monBox.dragX = sX + mouse.x - pX;
                        monBox.dragY = sY + mouse.y - pY;
                    }
                    onReleased: {
                        if (!monBox.dragging) return;
                        var lx = (monBox.dragX - canvas.view.ox) / canvas.view.scale;
                        var ly = (monBox.dragY - canvas.view.oy) / canvas.view.scale;
                        var others = [];
                        var all = dispPane.allRects();
                        for (var i = 0; i < all.length; i++) if (all[i].name !== monBox.modelData.name) others.push(all[i]);
                        var s = DisplayLayout.snapMove({ name: monBox.modelData.name, x: lx, y: ly, w: monBox.monRect.w, h: monBox.monRect.h }, others, DisplayLayout.SNAP_THRESHOLD);
                        dispPane.setEntry(monBox.modelData.name, { position: Math.round(s.x) + "x" + Math.round(s.y) });
                        dispPane.guides = s.guides;
                        guideClear.restart();
                        monBox.dragging = false;
                    }
                }
            }
        }
        Timer { id: guideClear; interval: 650; onTriggered: dispPane.guides = [] }
        Text {
            anchors.bottom: parent.bottom; anchors.right: parent.right; anchors.margins: 10
            visible: root.monList.length === 0
            textFormat: Text.PlainText
            text: I18n.tr("No displays detected")
            color: pal.text2; font.family: pal.fam; font.pixelSize: 12
        }
    }

    // ── profile bar ──
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Display profile")
            subtitle: I18n.tr("Switch monitors plus the Menu Bar and Dock in one go")
            Flow {
                width: 340
                spacing: 6
                Repeater {
                    model: root.allProfiles()
                    delegate: Rectangle {
                        id: chip
                        required property var modelData
                        readonly property bool active: root.activeDisplayProfile() === modelData.id
                        width: chipLabel.implicitWidth + 24; height: 26; radius: 13
                        color: active ? root.accent : pal.ctrl
                        border.width: 1; border.color: active ? root.accent : pal.cardBorder
                        Behavior on color { ColorAnimation { duration: 140 } }
                        Text {
                            id: chipLabel
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: chip.modelData.name
                            color: chip.active ? Contrast.textFor(root.accent) : pal.text
                            font.family: pal.fam; font.pixelSize: 12; font.weight: chip.active ? Font.DemiBold : Font.Normal
                        }
                        MouseArea {
                            anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                            onClicked: root.applyDisplayProfile(chip.modelData.id)
                        }
                    }
                }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Save current layout as profile")
            subtitle: I18n.tr("Stores monitor positions, modes, scale, rotation, bar and dock state")
                      + (dispPane.edited.length > 0 ? "\n" + I18n.tr("Includes the changes above that are not applied yet") : "")
            Row {
                spacing: 8
                SettingsControls.SField { id: profileName; t: pal; width: 180; placeholder: I18n.tr("Profile name"); value: ""; onCommitted: text => value = text }
                SettingsControls.SButton {
                    t: pal; text: I18n.tr("Save")
                    onClicked: {
                        pal.frame.forceActiveFocus();     // the field hands over its text when it loses the focus
                        var b = root.displaysBackend;
                        if (b && b.saveCurrentAsProfile(profileName.value, dispPane.edited.length > 0 ? dispPane.draftLayout() : null) !== "") profileName.value = "";
                    }
                }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: { var id = root.activeDisplayProfile(), p = root.findProfile(id); return !!p && !p.builtin; }
            title: I18n.tr("Selected profile")
            subtitle: I18n.tr("Rename or delete the active custom profile")
            Row {
                spacing: 8
                SettingsControls.SField { id: renameField; t: pal; width: 180; placeholder: I18n.tr("New name"); value: ""; onCommitted: text => value = text }
                SettingsControls.SButton {
                    t: pal; text: I18n.tr("Rename")
                    onClicked: { pal.frame.forceActiveFocus(); var id = root.activeDisplayProfile(); if (id !== "" && renameField.value !== "") { root.renameDisplayProfile(id, renameField.value); renameField.value = ""; } }
                }
                SettingsControls.SButton {
                    t: pal; text: I18n.tr("Delete"); destructive: true
                    onClicked: root.deleteDisplayProfile(root.activeDisplayProfile())
                }
            }
        }
    }

    // ── keep / revert sheet (macOS: "Keep these display settings?") ──
    Rectangle {
        visible: root.pendingLayout !== null
        width: parent.width; height: 64; radius: 10
        color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.22)
        border.width: 1; border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.6)
        Text {
            x: 14; anchors.verticalCenter: parent.verticalCenter
            width: parent.width - 220; wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: (root.pendingLabel !== "" ? root.pendingLabel + ": " : "") + I18n.tr("Keep these display settings? Reverting in ") + root.revertLeft + " s."
            color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold
        }
        Row {
            anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter
            spacing: 8
            SettingsControls.SButton { t: pal; text: I18n.tr("Revert"); onClicked: root.revertDisplayChanges() }
            SettingsControls.SButton { t: pal; text: I18n.tr("Keep Changes"); onClicked: root.keepDisplayChanges() }
        }
    }

    // ── selected monitor controls ──
    SettingsControls.SCard {
        t: pal
        visible: dispPane.selectedMonitor !== null
        SettingsControls.SRow {
            t: pal
            title: dispPane.selectedMonitor ? (dispPane.selectedMonitor.description || dispPane.selectedMonitor.name).replace(/\s*\(.*\)$/, "") : ""
            subtitle: dispPane.selectedMonitor ? (dispPane.selectedMonitor.name + " · " + dispPane.selectedEntry.mode) : ""
            SettingsControls.SSwitch {
                t: pal
                checked: dispPane.selectedEntry.enabled
                onToggled: v => { if (dispPane.selectedMonitor) dispPane.setEntry(dispPane.selectedMonitor.name, { enabled: v }); }
            }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Resolution")
            SPopUp {
                t: pal
                readonly property var res: DisplayLayout.resolutionsOf(dispPane.selectedModes)
                model: res.map(function (r) { return r.w + " × " + r.h; })
                current: { var p = DisplayLayout.parseMode(dispPane.selectedEntry.mode); for (var i = 0; i < res.length; i++) if (p && res[i].w === p.w && res[i].h === p.h) return i; return 0; }
                onPicked: i => {
                    if (!dispPane.selectedMonitor || !res[i]) return;
                    var p = DisplayLayout.parseMode(dispPane.selectedEntry.mode);
                    var m = DisplayLayout.bestMode(dispPane.selectedModes, res[i].w, res[i].h, p ? p.hz : 60);
                    if (m) dispPane.setEntry(dispPane.selectedMonitor.name, { mode: DisplayLayout.modeString(m.w, m.h, m.hz), scale: Math.min(dispPane.selectedEntry.scale, DisplayLayout.maxScale(m.w, m.h)) });
                }
            }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Refresh rate")
            SPopUp {
                t: pal
                readonly property var parsedMode: DisplayLayout.parseMode(dispPane.selectedEntry.mode)
                readonly property var rates: DisplayLayout.ratesFor(dispPane.selectedModes, parsedMode ? parsedMode.w : 0, parsedMode ? parsedMode.h : 0)
                model: rates.map(function (h) { return h + " Hz"; })
                current: { var cur = parsedMode ? Math.round(parsedMode.hz) : 0, i = rates.indexOf(cur); return i < 0 ? 0 : i; }
                onPicked: i => {
                    if (!dispPane.selectedMonitor || !parsedMode || rates[i] === undefined) return;
                    var m = DisplayLayout.bestMode(dispPane.selectedModes, parsedMode.w, parsedMode.h, rates[i]);
                    if (m) dispPane.setEntry(dispPane.selectedMonitor.name, { mode: DisplayLayout.modeString(m.w, m.h, m.hz) });
                }
            }
        }
        SettingsControls.SRow {
            id: scaleRow
            readonly property real maxScale: DisplayLayout.maxScaleOf(dispPane.selectedEntry.mode)
            property bool customScaleInvalid: false
            property string customScaleTarget: ""
            t: pal; title: I18n.tr("Scale")
            subtitle: customScale.visible || dispPane.selectedEntry.scale >= maxScale
                      ? (customScaleInvalid
                         ? I18n.tr("Not saved: enter a number between 0.50 and") + " " + maxScale.toFixed(2)
                         : I18n.tr("Largest scale at this resolution:") + " " + maxScale)
                      : ""
            Row {
                spacing: 6
                SPopUp {
                    t: pal
                    width: 130
                    readonly property var opts: DisplayLayout.SCALES
                    model: opts.map(function (s) { return s.toFixed(2); }).concat([I18n.tr("Custom…")])
                    current: { var s = dispPane.selectedEntry.scale, i = opts.indexOf(s); return i < 0 ? opts.length : i; }
                    onPicked: i => {
                        if (!dispPane.selectedMonitor) return;
                        if (i < opts.length) {
                            dispPane.dismissCustomScale();
                            dispPane.setEntry(dispPane.selectedMonitor.name, { scale: opts[i] });
                        } else {
                            scaleRow.customScaleInvalid = false;
                            customScale.discardInput();
                            scaleRow.customScaleTarget = dispPane.selectedMonitor.name;
                            customScale.visible = true;
                            customScale.focusInput();
                        }
                    }
                }
                SettingsControls.SField {
                    id: customScale
                    t: pal; width: 70; visible: false; placeholder: "1.30"
                    border.color: scaleRow.customScaleInvalid ? pal.danger : pal.cardBorder
                    onCancelled: scaleRow.customScaleInvalid = false
                    onCommitted: text => {
                        if (!visible || scaleRow.customScaleTarget === "" || !dispPane.selectedMonitor
                                || dispPane.selectedMonitor.name !== scaleRow.customScaleTarget) return;
                        var v = parseFloat(text.replace(",", "."));
                        if (isFinite(v) && v >= 0.5 && v <= scaleRow.maxScale) {
                            dispPane.setEntry(scaleRow.customScaleTarget, { scale: v });
                            dispPane.dismissCustomScale();
                        } else {
                            scaleRow.customScaleInvalid = true;
                        }
                    }
                }
            }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Rotation")
            SettingsControls.SSegmented {
                t: pal; segWidth: 56
                model: ["0°", "90°", "180°", "270°"]
                current: DisplayLayout.TRANSFORMS.indexOf(dispPane.selectedEntry.transform)
                onPicked: i => { if (dispPane.selectedMonitor) dispPane.setEntry(dispPane.selectedMonitor.name, { transform: DisplayLayout.TRANSFORMS[i] }); }
            }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Variable refresh rate")
            subtitle: I18n.tr("VRR: lets the display follow the game's frame rate")
            SettingsControls.SSwitch {
                t: pal
                checked: dispPane.selectedEntry.vrr > 0
                onToggled: v => { if (dispPane.selectedMonitor) dispPane.setEntry(dispPane.selectedMonitor.name, { vrr: v ? 1 : 0 }); }
            }
        }
        SettingsControls.SRow {
            id: hdrRow
            t: pal; title: I18n.tr("HDR")
            readonly property string hdr: DisplayLayout.hdrState(dispPane.selectedMonitor)
            subtitle: hdr === "" ? I18n.tr("Hyprland does not report the HDR state of this display") : I18n.tr("Current state; turn HDR on or off in the Hyprland configuration")
            Text {
                visible: hdrRow.hdr !== ""
                textFormat: Text.PlainText
                text: hdrRow.hdr === "on" ? I18n.tr("On") : I18n.tr("Off")
                color: pal.text2; font.family: pal.fam; font.pixelSize: 13
            }
        }
    }

    // ── arrangement actions ──
    Text {
        readonly property var pair: DisplayLayout.draftOverlap(root.monList, dispPane.draft)
        visible: pair !== null
        width: parent.width; wrapMode: Text.WordWrap
        textFormat: Text.PlainText
        text: pair ? pair[0] + " + " + pair[1] + ": " + I18n.tr("These displays overlap. Move one of them or use “Re-arrange in a row” before you apply.") : ""
        color: pal.danger; font.family: pal.fam; font.pixelSize: 12
    }
    Row {
        spacing: 8
        SettingsControls.SButton { t: pal; text: I18n.tr("Apply"); onClicked: dispPane.applyDraft() }
        SettingsControls.SButton { t: pal; text: I18n.tr("Re-arrange in a row"); onClicked: {
            var row = DisplayLayout.autoArrange(root.monList.map(function (m) { return DisplayLayout.draftMonitor(m, dispPane.entryOf(m.name)); }));
            for (var k in row) if (dispPane.draft[k]) dispPane.setEntry(k, { position: row[k].x + "x" + row[k].y });
        } }
        SettingsControls.SButton { t: pal; text: I18n.tr("Reset"); onClicked: dispPane.initDraft() }
    }

    // ── main display + chrome ──
    SettingsControls.SCard {
        t: pal
        visible: dispPane.activeMonitors.length > 1
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Main display")
            subtitle: I18n.tr("The Dock, the lock screen controls and new widgets go here")
            SettingsControls.SSegmented {
                t: pal
                model: dispPane.activeMonitors.map(function (m) { return m.name; })
                segWidth: 96
                current: {
                    var p = root.monitorPrimary || root.monitor;
                    for (var i = 0; i < dispPane.activeMonitors.length; i++) if (dispPane.activeMonitors[i].name === p) return i;
                    return dispPane.activeMonitors.length > 0 ? 0 : -1;
                }
                onPicked: i => { if (dispPane.activeMonitors[i]) root.setPrimary(dispPane.activeMonitors[i].name); }
            }
        }
    }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Menu Bar")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barEnabled : true; onToggled: v => { if (root.bar) root.bar.barEnabled = v; } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Menu Bar auto-hide")
            subtitle: I18n.tr("Hides the bar until the pointer reaches the top edge")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barAutoHide !== "never" : false; onToggled: v => { if (root.bar) root.bar.barAutoHide = v ? "always" : "never"; } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Dock")
            SettingsControls.SSwitch { t: pal; checked: root.dockEnabled; onToggled: v => root.dockEnabled = v }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Dock auto-hide")
            SettingsControls.SSwitch { t: pal; checked: root.hideMode !== "never"; onToggled: v => root.hideMode = v ? "smart" : "never" }
        }
    }

    // ── brightness & night shift ──
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Brightness")
            SettingsControls.SSlider { t: pal; resetValue: 0.5; value: root.bar ? root.bar.brightness : 0.5; onMoved: v => { if (root.bar) root.bar.setBrightness(v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Night Shift")
            subtitle: I18n.tr("Warmer colours to reduce blue light")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.nightOn : false; onToggled: v => { if (root.bar) root.bar.nightOn = v; } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Colour Temperature"); visible: root.bar && root.bar.nightOn
            SettingsControls.SSlider {
                t: pal; resetValue: 0.571; leftLabel: I18n.tr("Less Warm"); rightLabel: I18n.tr("More Warm")
                value: root.bar ? 1 - (root.bar.nightTemp - 2500) / 3500 : 0.5
                onMoved: v => { if (root.bar) root.bar.nightTemp = Math.round(2500 + (1 - v) * 3500); }
            }
        }
    }
}
