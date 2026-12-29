// CaptureSuite — macOS Cmd+Shift+5 Capture Toolbar, Floating Screenshot Thumbnail, and Built-in Markup / Annotation Editor.
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl

Scope {
    id: root
    property var hub: null
    readonly property var bar: hub ? hub.bar : null
    readonly property var dock: hub ? hub.dock : null
    readonly property bool darkMode: dock ? dock.darkMode : true
    readonly property color accent: dock ? dock.accent : "#0A84FF"
    readonly property string fam: dock ? dock.fontFamily : "Open Runde"
    readonly property string dimsScript: decodeURIComponent(String(Qt.resolvedUrl("assets/image-dims.py")).replace(/^file:\/\//, ""))

    // ── Capture Toolbar state ──
    property bool toolbarOpen: false
    property var toolbarScreen: null
    property var thumbScreen: null
    property var markupScreen: null
    property int markupSrcW: 0
    property int markupSrcH: 0
    property int delaySecs: 0          // 0 | 5 | 10
    property int countdown: 0
    property string pendingMode: ""    // "screen" | "sel" | "window" | "record"
    // Options menu (macOS Cmd+Shift+5 › Options): timer, microphone, system audio. The choices live in MacBar's settings.
    property bool optionsOpen: false
    property var micSources: []        // [{ name, desc }] PipeWire inputs, read each time the menu opens

    // ── Floating Screenshot Thumbnail state ──
    property string thumbPath: ""
    property bool thumbOpen: false
    property bool thumbHovered: false

    // ── Markup / Annotation Editor state ──
    property bool markupOpen: false
    property string markupPath: ""
    property string markupTool: "arrow"   // "pen" | "arrow" | "rect" | "redact" | "text"
    property color markupColor: "#FF453A"
    property string markupText: "Note"
    property string markupFreePath: ""    // first free "<name>-markup.png" / "<name>-markup-2.png" …, read when the editor opens
    property bool markupAsk: false        // "discard the drawing?" is showing
    property var markupShapes: []         // [{ tool, color, w, h (size of the canvas it was drawn on), x0, y0, x1, y1, pts, text }]
    property var markupSave: null         // pending grab callback after the save folder exists

    function openToolbar() { toolbarScreen = focusedScreen(); toolbarOpen = true; }
    function closeToolbar() { toolbarOpen = false; optionsOpen = false; countdown = 0; delayTimer.stop(); }
    function cancelCountdown() { countdown = 0; pendingMode = ""; delayTimer.stop(); }
    function toggleOptions() {
        optionsOpen = !optionsOpen;
        if (optionsOpen && !micProc.running) micProc.running = true;
    }
    // `pactl -f json list sources` → the microphones (no output monitors, not the recording mix itself)
    function parseMicSources(text) {
        var out = [], a;
        try { a = JSON.parse(text); } catch (e) { return out; }
        if (!Array.isArray(a)) return out;
        for (var i = 0; i < a.length; i++) {
            var n = String(a[i].name || ""), cls = a[i].properties ? String(a[i].properties["device.class"] || "") : "";
            if (n === "" || cls === "monitor" || /\.monitor$/.test(n) || n.indexOf("macbar_rec_mix") === 0) continue;
            out.push({ name: n, desc: String(a[i].description || n) });
        }
        return out;
    }
    // the menu as rows: { h } section title, { sep }, { l, c, a } a choice (label, checked, action)
    // the picked microphone stays listed while it is unplugged (the recording then skips it)
    function optionRows(delay, sources, mic, sys) {
        var r = [{ h: I18n.tr("Timer") }], seen = mic === "";
        [0, 5, 10].forEach(function (d) { r.push({ l: d === 0 ? I18n.tr("None") : d + " " + I18n.tr("Seconds"), c: delay === d, a: "delay:" + d }); });
        r.push({ sep: true }, { h: I18n.tr("Microphone") }, { l: I18n.tr("None"), c: mic === "", a: "mic:" });
        for (var i = 0; i < sources.length; i++) {
            r.push({ l: sources[i].desc, c: sources[i].name === mic, a: "mic:" + sources[i].name });
            if (sources[i].name === mic) seen = true;
        }
        if (!seen) r.push({ l: mic + " " + I18n.tr("(not connected)"), c: true, a: "mic:" + mic });
        r.push({ sep: true }, { h: I18n.tr("Capture") }, { l: I18n.tr("Include System Audio"), c: sys, a: "sys" });
        return r;
    }
    function optionPicked(a) {
        if (a.indexOf("delay:") === 0) delaySecs = parseInt(a.substring(6));
        else if (!bar) return;
        else if (a.indexOf("mic:") === 0) bar.recordMicSource = a.substring(4);
        else if (a === "sys") bar.recordSystemAudio = !bar.recordSystemAudio;
    }
    Process {
        id: micProc
        command: ["pactl", "-f", "json", "list", "sources"]
        stdout: StdioCollector { onStreamFinished: root.micSources = root.parseMicSources(text) }
    }
    Process {
        id: imgDimsProc
        property string imgPath: ""
        command: ["python3", "-S", "-B", root.dimsScript, imgPath]
        stdout: StdioCollector {
            onStreamFinished: {
                var m = /^(\d+)x(\d+)$/.exec(String(text).trim());
                if (m && imgDimsProc.imgPath === root.markupPath) {
                    root.markupSrcW = parseInt(m[1], 10);
                    root.markupSrcH = parseInt(m[2], 10);
                }
            }
        }
    }
    function toggleToolbar() { if (toolbarOpen) closeToolbar(); else openToolbar(); }

    function showThumbnail(path) {
        var p = String(path || "").trim();
        if (!p) return;
        thumbScreen = focusedScreen();
        thumbPath = p;
        thumbOpen = true;
        thumbAutoHide.restart();
    }
    function dismissThumbnail() {
        thumbOpen = false;
        thumbHovered = false;
        thumbAutoHide.stop();
    }
    function openMarkup(path) {
        var p = String(path || thumbPath || "").trim();
        if (!p) return;
        dismissThumbnail();
        closeToolbar();
        markupScreen = focusedScreen();
        markupPath = p;
        markupShapes = [];
        markupAsk = false;
        markupFreePath = "";
        markupNameProc.running = false;
        markupNameProc.outPath = markupOutPath(p);
        markupNameProc.running = true;
        markupSrcW = 0;
        markupSrcH = 0;
        imgDimsProc.running = false;
        imgDimsProc.imgPath = p;
        imgDimsProc.running = true;
        markupOpen = true;
    }
    // Save & Copy writes "<name>-markup.png" next to the screenshot; the original file and earlier markups stay untouched
    function markupOutPath(p) { return String(p).replace(/(\.[^./]*)?$/, "-markup.png"); }
    Process {
        id: markupNameProc
        property string outPath: ""
        command: ["sh", "-c", "b=${1%.png}; f=$1; n=2; while [ -e \"$f\" ] || [ -L \"$f\" ]; do f=$b-$n.png; n=$((n+1)); done; printf '%s' \"$f\"", "sh", outPath]
        stdout: StdioCollector { onStreamFinished: if (text !== "" && markupNameProc.outPath === root.markupOutPath(root.markupPath)) root.markupFreePath = text }
    }
    Process {
        id: markupSaveProc
        property string outPath: ""
        command: ["sh", "-c", "mkdir -p -- \"$(dirname -- \"$1\")\"", "sh", outPath]
        onExited: (code, status) => {
            var grab = root.markupSave;
            root.markupSave = null;
            if (!grab) return;
            if (code !== 0) {
                Quickshell.execDetached(["notify-send", "-a", "macbar", "-u", "critical", I18n.tr("Markup Not Saved"), I18n.tr("Could not write ") + markupSaveProc.outPath]);
                return;
            }
            grab();
        }
    }
    // Escape and Cancel: a drawing is only thrown away after a question
    function requestCloseMarkup() { if (markupShapes.length > 0) markupAsk = true; else closeMarkup(); }
    // A click without a drag draws nothing visible, except with the text tool
    function shapeVisible(s) {
        if (s.tool === "text") return true;
        var xs = s.pts.map(function (p) { return p[0]; }).concat(s.x0, s.x1), ys = s.pts.map(function (p) { return p[1]; }).concat(s.y0, s.y1);
        return Math.max(Math.max.apply(null, xs) - Math.min.apply(null, xs), Math.max.apply(null, ys) - Math.min.apply(null, ys)) >= 3;
    }
    function closeMarkup() {
        markupOpen = false;
        markupAsk = false;
        markupShapes = [];
        markupPath = "";
        markupFreePath = "";
        markupSave = null;
        imgDimsProc.running = false;
        markupNameProc.running = false;
        markupSaveProc.running = false;
    }

    // hide the pill/toolbar first, wait one event-loop turn (a frame) plus 50 ms before shooting so the
    // compositor has dropped the overlay from the captured frame.
    Timer {
        id: captureDefer
        interval: 50
        repeat: false
        property string mode: ""
        onTriggered: {
            var m = mode;
            mode = "";
            root.executeCaptureNow(m);
        }
    }
    function runCapture(mode) {
        toolbarOpen = false;
        optionsOpen = false;
        if (delaySecs > 0) {
            pendingMode = mode;
            countdown = delaySecs;
            delayTimer.restart();
            return;
        }
        executeCapture(mode);
    }
    function executeCapture(mode) {
        toolbarOpen = false;
        optionsOpen = false;
        countdown = 0;
        pendingMode = "";
        captureDefer.mode = mode;
        Qt.callLater(function () { captureDefer.restart(); });
    }
    function executeCaptureNow(mode) {
        if (!bar) return;
        if (mode === "record") bar.toggleRecording();
        else if (mode === "window") bar.shotWindow(bar.activeWin);
        else if (mode === "sel") bar.shot("sel");
        else bar.shot("");
    }

    Timer {
        id: delayTimer
        interval: 1000; repeat: true
        onTriggered: {
            root.countdown--;
            if (root.countdown <= 0) {
                stop();
                var m = root.pendingMode;
                root.pendingMode = "";
                root.executeCapture(m);
            }
        }
    }
    Timer {
        id: thumbAutoHide
        interval: 6500
        onTriggered: if (!root.thumbHovered) root.thumbOpen = false
    }

    function focusedScreen() {
        var fm = Hyprland.focusedMonitor;
        if (fm) {
            for (var i = 0; i < Quickshell.screens.length; i++)
                if (Quickshell.screens[i].name === fm.name) return Quickshell.screens[i];
        }
        return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null;
    }
    // an unplugged monitor takes its windows along: show an open tool on one that is left
    // (the compositor has closed the window by then: hide it for a moment, showing it again makes a new one)
    property bool screenGone: false
    Connections {
        target: Quickshell
        function onScreensChanged() {
            var gone = function (s) { return Quickshell.screens.indexOf(s) < 0; };
            if ((root.toolbarOpen || root.countdown > 0) && gone(root.toolbarScreen) || root.thumbOpen && gone(root.thumbScreen)
                || root.markupOpen && gone(root.markupScreen)) {
                root.screenGone = true;
                Qt.callLater(function () { root.screenGone = false; });
            }
            if (gone(root.toolbarScreen)) root.toolbarScreen = root.focusedScreen();
            if (gone(root.thumbScreen)) root.thumbScreen = root.focusedScreen();
            if (gone(root.markupScreen)) root.markupScreen = root.focusedScreen();
        }
    }

    // ═════════════ 1. CAPTURE TOOLBAR (Cmd+Shift+5 style) ═════════════
    Loader {
        id: toolbarLoader
        active: root.toolbarOpen || root.countdown > 0
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
        sourceComponent: PanelWindow {
            visible: !root.screenGone
            screen: root.toolbarScreen
            anchors { bottom: true; left: true; right: true }
            id: tbWin
            // grows only while the Options menu is open, so the empty strip above the toolbar does not eat clicks
            implicitHeight: root.optionsOpen ? Math.max(190, optMenu.height + 8 + tbPill.height + tbPill.anchors.bottomMargin + 12) : 190
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            // input mask follows the visible pill/menu only, and the timer takes no keyboard focus, so the shot can be
            // prepared (menus, typing) while it runs: a click on the pill cancels it instead of Escape.
            mask: Region {
                Region { x: root.countdown > 0 ? countdownPill.x : 0; y: root.countdown > 0 ? countdownPill.y : 0; width: root.countdown > 0 ? countdownPill.width : 0; height: root.countdown > 0 ? countdownPill.height : 0 }
                Region { x: root.toolbarOpen ? tbPill.x : 0; y: root.toolbarOpen ? tbPill.y : 0; width: root.toolbarOpen ? tbPill.width : 0; height: root.toolbarOpen ? tbPill.height : 0 }
                Region { x: root.optionsOpen ? optMenu.x : 0; y: root.optionsOpen ? optMenu.y : 0; width: root.optionsOpen ? optMenu.width : 0; height: root.optionsOpen ? optMenu.height : 0 }
            }
            WlrLayershell.namespace: "maccapturebar"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: root.toolbarOpen ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

            Item {
                anchors.fill: parent
                focus: root.toolbarOpen || root.countdown > 0
                Keys.onEscapePressed: {
                    if (root.countdown > 0) root.cancelCountdown();
                    else if (root.optionsOpen) root.optionsOpen = false;
                    else root.closeToolbar();
                }
                // a click beside the menu closes it (macOS menus do the same)
                MouseArea { anchors.fill: parent; enabled: root.optionsOpen; onClicked: root.optionsOpen = false }

                // Countdown pill
                Rectangle {
                    id: countdownPill
                    visible: root.countdown > 0
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom; anchors.bottomMargin: 36
                    width: countdownRow.implicitWidth + 32; height: 42; radius: 21
                    color: countdownMa.containsMouse ? Qt.rgba(0.20, 0.20, 0.23, 0.95) : Qt.rgba(0.10, 0.10, 0.12, 0.92)
                    border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.22)
                    Row {
                        id: countdownRow
                        anchors.centerIn: parent; spacing: 10
                        Text {
                            textFormat: Text.PlainText
                            text: I18n.tr("Capturing in ") + root.countdown + "s"
                            color: "#FFFFFF"; font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 13
                        }
                        Text { textFormat: Text.PlainText; text: I18n.tr("Cancel"); color: Qt.rgba(1, 1, 1, 0.65); font.family: root.fam; font.pixelSize: 13 }
                    }
                    MouseArea { id: countdownMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.cancelCountdown() }
                }

                // Main toolbar pill (sits cleanly above the Dock like macOS Cmd+Shift+5)
                Rectangle {
                    id: tbPill
                    visible: root.toolbarOpen
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: (root.dock && root.dock.dockEnabled && !root.dock.isVertical) ? (root.dock.bgHeight + 24) : 28
                    height: 58; radius: 20
                    width: tbRow.implicitWidth + 24
                    color: root.darkMode ? Qt.rgba(0.12, 0.12, 0.14, 0.98) : Qt.rgba(0.96, 0.96, 0.98, 0.98)
                    border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)

                    Row {
                        id: tbRow
                        anchors.centerIn: parent
                        spacing: 8

                        Repeater {
                            model: [
                                { id: "screen", label: I18n.tr("Entire Screen") },
                                { id: "window", label: I18n.tr("Window") },
                                { id: "sel",    label: I18n.tr("Selection") },
                                { id: "record", label: (root.bar && root.bar.recording) ? I18n.tr("Stop Rec") : I18n.tr("Record") }
                            ]
                            delegate: Rectangle {
                                id: tbBtn
                                required property var modelData
                                height: 38; radius: 12; width: tbLbl.implicitWidth + 22
                                color: tbMa.containsMouse ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06))
                                Text {
                                    id: tbLbl; anchors.centerIn: parent
                                    textFormat: Text.PlainText
                                    text: tbBtn.modelData.label
                                    color: tbMa.containsMouse ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F")
                                    font.family: Fonts.forWeight(Font.Medium, root.fam); font.pixelSize: 12
                                }
                                MouseArea {
                                    id: tbMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: root.runCapture(tbBtn.modelData.id)
                                }
                            }
                        }

                        Rectangle { width: 1; height: 28; anchors.verticalCenter: parent.verticalCenter; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12) }

                        // Options ▾ (timer, microphone, system audio), like the macOS capture toolbar
                        Rectangle {
                            id: optBtn
                            height: 38; radius: 12; width: optLbl.implicitWidth + 22
                            color: (optMa.containsMouse || root.optionsOpen) ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.05))
                            Text {
                                id: optLbl; anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: I18n.tr("Options") + "  \u25BE"
                                color: (optMa.containsMouse || root.optionsOpen) ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F")
                                font.family: Fonts.forWeight(Font.Normal, root.fam); font.pixelSize: 12
                            }
                            MouseArea { id: optMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.toggleOptions() }
                        }

                        // Close button
                        Rectangle {
                            width: 30; height: 30; radius: 15; anchors.verticalCenter: parent.verticalCenter
                            color: tcMa.containsMouse ? "#FF453A" : (root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08))
                            Text { anchors.centerIn: parent; text: "\u00d7"; color: tcMa.containsMouse ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 15 }
                            MouseArea { id: tcMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.closeToolbar() }
                        }
                    }
                }

                // Options menu: opens upwards from the Options button (scale + fade from its anchor, 160 ms)
                Rectangle {
                    id: optMenu
                    readonly property var rows: root.optionRows(root.delaySecs, root.micSources,
                        root.bar ? root.bar.recordMicSource : "", root.bar ? root.bar.recordSystemAudio : false)
                    visible: opacity > 0.01
                    opacity: root.optionsOpen ? 1 : 0
                    scale: root.optionsOpen ? 1 : 0.96
                    transformOrigin: Item.Bottom
                    Behavior on opacity { NumberAnimation { duration: root.optionsOpen ? 160 : 110; easing.type: Easing.OutCubic } }
                    Behavior on scale { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
                    x: Math.min(parent.width - width - 12, Math.max(12, tbPill.x + tbRow.x + optBtn.x + optBtn.width / 2 - width / 2))
                    y: tbPill.y - height - 8
                    width: optCol.width + 12
                    height: optCol.implicitHeight + 12
                    radius: 12
                    color: root.darkMode ? Qt.rgba(0.16, 0.16, 0.18, 0.97) : Qt.rgba(0.97, 0.97, 0.98, 0.97)
                    border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12)
                    MouseArea { anchors.fill: parent }          // clicks between rows must not fall through and close the menu

                    Column {
                        id: optCol
                        x: 6; y: 6
                        width: 260
                        spacing: 1
                        Repeater {
                            model: optMenu.rows
                            delegate: Item {
                                id: orow
                                required property var modelData
                                readonly property bool isRow: modelData.a !== undefined
                                width: optCol.width
                                height: modelData.sep ? 9 : (isRow ? 24 : 22)
                                Rectangle {
                                    visible: !!orow.modelData.sep
                                    x: 8; width: parent.width - 16; height: 1; anchors.verticalCenter: parent.verticalCenter
                                    color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.10)
                                }
                                Text {
                                    visible: orow.modelData.h !== undefined
                                    x: 22; anchors.bottom: parent.bottom; anchors.bottomMargin: 3
                                    textFormat: Text.PlainText
                                    text: orow.modelData.h || ""
                                    color: root.darkMode ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                                    font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 11
                                }
                                Rectangle {
                                    visible: orow.isRow
                                    anchors.fill: parent; radius: 6
                                    color: ormA.containsMouse ? root.accent : "transparent"
                                    Text {
                                        x: 7; anchors.verticalCenter: parent.verticalCenter
                                        visible: !!orow.modelData.c; textFormat: Text.PlainText; text: "\u2713"
                                        color: ormA.containsMouse ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F")
                                        font.pixelSize: 12
                                    }
                                    Text {
                                        x: 22; width: parent.width - 30; anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: orow.modelData.l || ""; elide: Text.ElideRight
                                        color: ormA.containsMouse ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F")
                                        font.family: Fonts.forWeight(Font.Normal, root.fam); font.pixelSize: 13
                                    }
                                    MouseArea { id: ormA; anchors.fill: parent; hoverEnabled: true; enabled: orow.isRow; onClicked: root.optionPicked(orow.modelData.a) }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ═════════════ 2. FLOATING SCREENSHOT THUMBNAIL (bottom-right) ═════════════
    Loader {
        id: thumbLoader
        active: root.thumbOpen && root.thumbPath !== ""
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
        sourceComponent: PanelWindow {
            visible: !root.screenGone
            screen: root.thumbScreen
            anchors { bottom: true; right: true }
            implicitWidth: 220; implicitHeight: 230
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            mask: Region { item: thumbCard }      // clicks beside the card reach the windows below
            WlrLayershell.namespace: "macthumb"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

            Rectangle {
                id: thumbCard
                property real swipeX: 0
                anchors.right: parent.right; anchors.rightMargin: 16 - swipeX
                anchors.bottom: parent.bottom
                anchors.bottomMargin: (root.dock && root.dock.dockEnabled && !root.dock.isVertical) ? (root.dock.bgHeight + 18) : 18
                width: 184; height: 124; radius: 14
                opacity: Math.max(0.25, 1 - Math.max(0, swipeX) / 120)
                Behavior on swipeX { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
                color: root.darkMode ? Qt.rgba(0.11, 0.11, 0.13, 0.98) : Qt.rgba(0.97, 0.97, 0.98, 0.98)
                border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.14)
                HoverHandler { onHoveredChanged: { root.thumbHovered = hovered; if (!hovered) thumbAutoHide.restart(); } }

                Image {
                    anchors.fill: parent; anchors.margins: 6
                    source: FileUrl.fromPath(root.thumbPath)
                    sourceSize: Qt.size(360, 240)
                    fillMode: Image.PreserveAspectCrop; clip: true; asynchronous: true; smooth: true
                    MouseArea {
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        property real sx: 0; property bool swiped: false
                        onPressed: mouse => { sx = mouse.x; swiped = false; }
                        onPositionChanged: mouse => {
                            var dx = mouse.x - sx;
                            if (dx > 12) { swiped = true; thumbCard.swipeX = dx; }
                        }
                        onReleased: {
                            if (thumbCard.swipeX > 64) root.dismissThumbnail();
                            else if (!swiped) root.openMarkup(root.thumbPath);
                            thumbCard.swipeX = 0;
                        }
                    }
                }
                Row {
                    visible: root.thumbHovered
                    anchors.bottom: parent.bottom; anchors.bottomMargin: 8
                    anchors.horizontalCenter: parent.horizontalCenter
                    spacing: 6
                    Rectangle {
                        height: 22; radius: 7; width: thEd.implicitWidth + 12
                        color: thEdMa.containsMouse ? root.accent : Qt.rgba(0.08, 0.08, 0.10, 0.88)
                        Text { id: thEd; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Markup"); color: "#FFFFFF"; font.pixelSize: 11 }
                        MouseArea { id: thEdMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.openMarkup(root.thumbPath) }
                    }
                    Rectangle {
                        height: 22; radius: 7; width: thCp.implicitWidth + 12
                        color: thCpMa.containsMouse ? root.accent : Qt.rgba(0.08, 0.08, 0.10, 0.88)
                        Text { id: thCp; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Copy"); color: "#FFFFFF"; font.pixelSize: 11 }
                        MouseArea { id: thCpMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: { Quickshell.execDetached(["sh", "-c", "wl-copy < \"$1\"", "sh", root.thumbPath]); root.dismissThumbnail(); } }
                    }
                    Rectangle {
                        height: 22; radius: 7; width: thCl.implicitWidth + 10
                        color: thClMa.containsMouse ? "#FF453A" : Qt.rgba(0.08, 0.08, 0.10, 0.88)
                        Text { id: thCl; anchors.centerIn: parent; text: "\u00d7"; color: "#FFFFFF"; font.pixelSize: 12 }
                        MouseArea { id: thClMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.dismissThumbnail() }
                    }
                }
            }
        }
    }

    // ═════════════ 3. BUILT-IN MARKUP / ANNOTATION EDITOR ═════════════
    Loader {
        id: markupLoader
        active: root.markupOpen && root.markupPath !== ""
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
        sourceComponent: PanelWindow {
            id: mkWin
            visible: !root.screenGone
            screen: root.markupScreen
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "macmarkup"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            Item {
                anchors.fill: parent
                focus: true
                Keys.onEscapePressed: { if (root.markupAsk) root.markupAsk = false; else root.requestCloseMarkup(); }

                Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.55) }

                Rectangle {
                    id: mkCard
                    anchors.centerIn: parent
                    anchors.verticalCenterOffset: -20
                    width: Math.min(parent.width - 60, 960)
                    height: Math.min(parent.height - 150, 640)
                    radius: 18
                    color: root.darkMode ? "#1A1A1E" : "#F5F5F7"
                    border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)

                    // Top annotation toolbar
                    Row {
                        id: mkBar
                        anchors.top: parent.top; anchors.topMargin: 10
                        anchors.horizontalCenter: parent.horizontalCenter
                        spacing: 6
                        Repeater {
                            model: [
                                { id: "arrow",  label: I18n.tr("Arrow") },
                                { id: "rect",   label: I18n.tr("Box") },
                                { id: "pen",    label: I18n.tr("Pen") },
                                { id: "redact", label: I18n.tr("Redact") },
                                { id: "text",   label: I18n.tr("Text") }
                            ]
                            delegate: Rectangle {
                                id: mTool; required property var modelData
                                height: 28; radius: 8; width: mtL.implicitWidth + 16
                                color: root.markupTool === mTool.modelData.id ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.07))
                                Text { id: mtL; anchors.centerIn: parent; textFormat: Text.PlainText; text: mTool.modelData.label; color: root.markupTool === mTool.modelData.id ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.markupTool = mTool.modelData.id }
                            }
                        }
                        Rectangle {
                            visible: root.markupTool === "text"
                            width: 120; height: 28; radius: 8
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                            border.width: 1; border.color: root.accent
                            TextInput {
                                anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                                verticalAlignment: TextInput.AlignVCenter; clip: true
                                color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12
                                text: root.markupText; onTextEdited: root.markupText = text
                            }
                        }
                        Rectangle { width: 1; height: 20; anchors.verticalCenter: parent.verticalCenter; color: Qt.rgba(1, 1, 1, 0.18) }
                        Repeater {
                            model: ["#FF453A", "#FF9F0A", "#FFD60A", "#30D158", "#0A84FF", "#FFFFFF"]
                            delegate: Rectangle {
                                required property string modelData
                                width: 18; height: 18; radius: 9; anchors.verticalCenter: parent.verticalCenter
                                color: modelData
                                border.width: String(root.markupColor).toLowerCase() === modelData.toLowerCase() ? 2 : 1
                                border.color: "#FFFFFF"
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.markupColor = parent.modelData }
                            }
                        }
                        Rectangle { width: 1; height: 20; anchors.verticalCenter: parent.verticalCenter; color: Qt.rgba(1, 1, 1, 0.18) }
                        Rectangle {
                            height: 28; radius: 8; width: mkUndo.implicitWidth + 14
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.07)
                            Text { id: mkUndo; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Undo"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12 }
                            MouseArea {
                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.markupShapes.length > 0) {
                                        root.markupShapes = root.markupShapes.slice(0, root.markupShapes.length - 1);
                                        mkCanvas.requestPaint();
                                    }
                                }
                            }
                        }
                        Rectangle {
                            id: mkSaveBtn
                            height: 28; radius: 8; width: mkSave.implicitWidth + 18; color: root.accent
                            Text { id: mkSave; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Save & Copy"); color: "#FFFFFF"; font.pixelSize: 12; font.weight: Font.DemiBold }
                            MouseArea {
                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    var outPath = root.markupFreePath || root.markupOutPath(root.markupPath);
                                    var onGrabbed = function (res) {
                                        if (!res || !res.saveToFile(outPath)) {   // keep the editor (and the drawing) open
                                            Quickshell.execDetached(["notify-send", "-a", "macbar", "-u", "critical", I18n.tr("Markup Not Saved"), I18n.tr("Could not write ") + outPath]);
                                            return;
                                        }
                                        Quickshell.execDetached(["sh", "-c", "wl-copy < \"$1\" 2>/dev/null; notify-send -a macbar \"$2\" \"$1\"", "sh", outPath, I18n.tr("Markup Saved")]);
                                        root.closeMarkup();
                                    };
                                    var grab = function () {
                                        // render at the source image size, not the stage's fitted size (a 4K shot
                                        // was saved downscaled ~4x). Target size is known from the header probe.
                                        if (root.markupSrcW > 0 && root.markupSrcH > 0)
                                            mkShot.grabToImage(onGrabbed, Qt.size(root.markupSrcW, root.markupSrcH));
                                        else
                                            mkShot.grabToImage(onGrabbed);
                                    };
                                    if (typeof markupSaveProc === "undefined") { grab(); return; }
                                    if (markupSaveProc.running) return;
                                    root.markupSave = grab;
                                    markupSaveProc.outPath = outPath;
                                    markupSaveProc.running = true;
                                }
                            }
                        }
                        Rectangle {
                            height: 28; radius: 8; width: mkClose.implicitWidth + 14
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.07)
                            Text { id: mkClose; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Cancel"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12 }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.requestCloseMarkup() }
                        }
                    }

                    // Annotation stage (Image + Canvas)
                    Item {
                        id: mkStage
                        anchors.top: mkBar.bottom; anchors.topMargin: 10
                        anchors.bottom: parent.bottom; anchors.bottomMargin: 14
                        anchors.left: parent.left; anchors.leftMargin: 14
                        anchors.right: parent.right; anchors.rightMargin: 14
                        clip: true

                        // the picture and the drawing on it, exactly the picture's rectangle: Save & Copy grabs this, not the stage margins
                        Item {
                            id: mkShot
                            anchors.centerIn: parent
                            width: mkImg.width; height: mkImg.height

                            Image {
                                id: mkImg
                                // Decoded at the stage's device-pixel size, the size Save & Copy grabs. Default fillMode on
                                // purpose: PreserveAspectFit plus sourceSize would upscale small or thin captures at decode; this
                                // only scales down and the fit comes from the size below (same rect as PreserveAspectFit).
                                // The source waits for a real stage (a 0x0 sourceSize, first layout pass, decodes in full) plus one
                                // event-loop turn: on the same change either binding may apply first, and a source applied before
                                // sourceSize decodes a second time.
                                readonly property real fit: implicitWidth > 0 && implicitHeight > 0 ? Math.min(mkStage.width / implicitWidth, mkStage.height / implicitHeight) : 0
                                anchors.centerIn: parent
                                width: implicitWidth * fit; height: implicitHeight * fit
                                sourceSize: Qt.size(Math.max(0, Math.ceil(mkStage.width * mkWin.devicePixelRatio)), Math.max(0, Math.ceil(mkStage.height * mkWin.devicePixelRatio)))
                                property bool staged: false
                                Timer { interval: 0; running: mkStage.width > 0 && mkStage.height > 0; onTriggered: mkImg.staged = true }
                                source: mkImg.staged ? FileUrl.fromPath(root.markupPath) : ""
                                // a 4K/5K screenshot is several megapixels; decode it on the
                                // scene-graph thread instead of blocking the UI thread when Markup opens.
                                asynchronous: true
                                smooth: true
                            }

                            Canvas {
                                id: mkCanvas
                                anchors.fill: parent
                                property var liveShape: null
                                onPaint: {
                                    var ctx = getContext("2d");
                                    ctx.clearRect(0, 0, width, height);
                                    var all = root.markupShapes.slice();
                                    if (liveShape) all.push(liveShape);
                                    for (var i = 0; i < all.length; i++) {
                                        var s = all[i];
                                        ctx.save();
                                        ctx.scale(width / s.w, height / s.h);     // the picture is shown at another size on another monitor
                                        ctx.strokeStyle = s.color;
                                        ctx.fillStyle = s.color;
                                        ctx.lineWidth = 3.5;
                                        ctx.lineCap = "round";
                                        ctx.lineJoin = "round";
                                        if (s.tool === "pen" && s.pts && s.pts.length > 1) {
                                            ctx.beginPath();
                                            ctx.moveTo(s.pts[0][0], s.pts[0][1]);
                                            for (var j = 1; j < s.pts.length; j++) ctx.lineTo(s.pts[j][0], s.pts[j][1]);
                                            ctx.stroke();
                                        } else if (s.tool === "rect") {
                                            ctx.strokeRect(Math.min(s.x0, s.x1), Math.min(s.y0, s.y1), Math.abs(s.x1 - s.x0), Math.abs(s.y1 - s.y0));
                                        } else if (s.tool === "redact") {
                                            ctx.fillStyle = "#000000";
                                            ctx.fillRect(Math.min(s.x0, s.x1), Math.min(s.y0, s.y1), Math.abs(s.x1 - s.x0), Math.abs(s.y1 - s.y0));
                                        } else if (s.tool === "arrow") {
                                            ctx.beginPath();
                                            ctx.moveTo(s.x0, s.y0);
                                            ctx.lineTo(s.x1, s.y1);
                                            ctx.stroke();
                                            var ang = Math.atan2(s.y1 - s.y0, s.x1 - s.x0), hl = 14;
                                            ctx.beginPath();
                                            ctx.moveTo(s.x1, s.y1);
                                            ctx.lineTo(s.x1 - hl * Math.cos(ang - 0.5), s.y1 - hl * Math.sin(ang - 0.5));
                                            ctx.moveTo(s.x1, s.y1);
                                            ctx.lineTo(s.x1 - hl * Math.cos(ang + 0.5), s.y1 - hl * Math.sin(ang + 0.5));
                                            ctx.stroke();
                                        } else if (s.tool === "text") {
                                            ctx.font = "bold 18px sans-serif";
                                            ctx.fillText(s.text || "Note", s.x0, s.y0);
                                        }
                                        ctx.restore();
                                    }
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    onPressed: mouse => {
                                        mkCanvas.liveShape = {
                                            tool: root.markupTool,
                                            w: mkCanvas.width, h: mkCanvas.height,
                                            color: String(root.markupColor),
                                            x0: mouse.x, y0: mouse.y, x1: mouse.x, y1: mouse.y,
                                            pts: [[mouse.x, mouse.y]],
                                            text: root.markupText
                                        };
                                        mkCanvas.requestPaint();
                                    }
                                    onPositionChanged: mouse => {
                                        if (!mkCanvas.liveShape) return;
                                        mkCanvas.liveShape.x1 = mouse.x;
                                        mkCanvas.liveShape.y1 = mouse.y;
                                        if (mkCanvas.liveShape.tool === "pen") mkCanvas.liveShape.pts.push([mouse.x, mouse.y]);
                                        mkCanvas.requestPaint();
                                    }
                                    onReleased: {
                                        if (!mkCanvas.liveShape) return;
                                        if (root.shapeVisible(mkCanvas.liveShape)) root.markupShapes = root.markupShapes.concat([mkCanvas.liveShape]);
                                        mkCanvas.liveShape = null;
                                        mkCanvas.requestPaint();
                                    }
                                }
                            }
                        }
                    }
                }

                // ── question before a drawing is thrown away ──
                Rectangle {
                    visible: root.markupAsk
                    anchors.fill: mkCard; radius: mkCard.radius
                    color: Qt.rgba(0, 0, 0, 0.45)
                    MouseArea { anchors.fill: parent; hoverEnabled: true }
                    Rectangle {
                        anchors.centerIn: parent
                        width: Math.max(300, askRow.implicitWidth + 40); height: 112; radius: 14
                        color: root.darkMode ? "#2A2A2E" : "#FFFFFF"
                        border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)
                        Text {
                            y: 22; width: parent.width; horizontalAlignment: Text.AlignHCenter
                            textFormat: Text.PlainText; text: I18n.tr("Discard your drawing?")
                            color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 14; font.weight: Font.DemiBold
                        }
                        Row {
                            id: askRow
                            anchors.horizontalCenter: parent.horizontalCenter
                            y: 64; spacing: 10
                            Repeater {
                                model: [{ keep: true, label: I18n.tr("Keep Editing") }, { keep: false, label: I18n.tr("Discard") }]
                                delegate: Rectangle {
                                    id: askBtn; required property var modelData
                                    width: Math.max(110, askL.implicitWidth + 24); height: 28; radius: 8
                                    color: modelData.keep ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08))
                                    Text { id: askL; anchors.centerIn: parent; textFormat: Text.PlainText; text: askBtn.modelData.label; color: askBtn.modelData.keep ? "#FFFFFF" : "#FF453A"; font.family: root.fam; font.pixelSize: 13 }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { if (askBtn.modelData.keep) root.markupAsk = false; else root.closeMarkup(); } }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
