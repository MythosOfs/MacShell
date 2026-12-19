import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import Quickshell.Wayland
import "WritingTools.js" as Diff
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts

// System-wide Writing Tools: reads the primary selection, rewrites it with a small local CPU model and offers
// Replace / Copy / Cancel in a Liquid Glass popover. See assets/writing-tools.py for the backend.
Scope {
    id: root
    property var hub: null

    readonly property var bar: hub ? hub.bar : null
    readonly property bool dark: bar ? bar.panelDarkMode : true
    readonly property color accent: bar ? bar.accent : "#0A84FF"
    readonly property string fam: bar ? bar.fontFamily : "Open Runde"
    readonly property bool reduceMotion: bar ? bar.reduceMotion : false
    readonly property color fg: dark ? "#FFFFFF" : "#1D1D1F"
    readonly property color fg2: dark ? Qt.rgba(1, 1, 1, 0.62) : Qt.rgba(0, 0, 0, 0.55)
    readonly property color fg3: dark ? Qt.rgba(1, 1, 1, 0.38) : Qt.rgba(0, 0, 0, 0.34)
    readonly property color sep: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.12)
    readonly property color tile: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06)
    readonly property color hoverC: dark ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.10)

    readonly property string script: decodeURIComponent(String(Qt.resolvedUrl("assets/writing-tools.py")).replace(/^file:\/\//, ""))
    readonly property var modes: [
        { id: "concise", label: I18n.tr("Knapper") },
        { id: "professional", label: I18n.tr("Professioneller") },
        { id: "casual", label: I18n.tr("Lockerer") },
        { id: "proofread", label: I18n.tr("Korrekturlesen") },
        { id: "translate", label: I18n.tr("Übersetzen (DE↔EN)") },
        { id: "summary", label: I18n.tr("Zusammenfassen") },
        { id: "custom", label: I18n.tr("Eigene Anweisung") }
    ]

    property bool open: false
    property bool clientReady: false
    property var pendingMsgs: []
    property int reqSeq: 0
    property int activeId: 0
    property int selectionId: 0
    property string mode: "concise"
    property string sourceText: ""
    property string resultText: ""
    property string streamText: ""
    property var streamChunks: []
    property bool streamDirty: false
    property string instruction: ""
    property string errorText: ""
    property string statusText: ""
    property string selectionSource: ""
    property bool busy: false
    property bool showDiff: false
    property var openScreen: null
    property int instrFocusRequest: 0

    readonly property bool hasResult: resultText.length > 0
    readonly property bool richPreview: !busy && hasResult && showDiff
    readonly property string previewPlain: (busy && streamText.length > 0) ? streamText : (hasResult ? resultText : sourceText)
    // Only build the diff HTML while the Diff view is actually showing (PERF-101).
    readonly property string previewHtml: (showDiff && hasResult) ? Diff.diffHtml(sourceText, resultText) : sourceText

    function focusedScreen() {
        var fm = Hyprland.focusedMonitor;
        if (fm) {
            for (var i = 0; i < Quickshell.screens.length; i++)
                if (Quickshell.screens[i].name === fm.name) return Quickshell.screens[i];
        }
        return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null;
    }
    function focusInstruction() { instrFocusRequest++; }

    Timer {
        id: streamFlushTimer
        interval: 33
        repeat: false
        onTriggered: root.flushStream()
    }
    // AI2-BUG-010: guard against a hung daemon / backend so the spinner can never stick indefinitely.
    Timer {
        id: rewriteTimeout
        interval: 190000
        repeat: false
        onTriggered: {
            if (!root.busy) return;
            root.activeId = 0;
            root.flushStream();
            root.busy = false;
            root.errorText = I18n.tr("Writing Tools haben nicht rechtzeitig geantwortet.");
            if (client.running) client.running = false;
        }
    }

    function flushStream() {
        streamFlushTimer.stop();
        if (!streamDirty) return;
        streamDirty = false;
        streamText = streamChunks.join("");
    }
    function appendStream(delta) {
        var s = String(delta || "");
        if (s.length === 0) return;
        var first = streamChunks.length === 0;
        streamChunks.push(s);
        streamDirty = true;
        if (first) { flushStream(); return; }
        if (!streamFlushTimer.running) streamFlushTimer.start();
    }
    function clearStream() {
        streamFlushTimer.stop();
        streamChunks = [];
        streamDirty = false;
        streamText = "";
    }

    function reset() {
        rewriteTimeout.stop();
        sourceText = "";
        resultText = "";
        clearStream();
        instruction = "";
        errorText = "";
        statusText = "";
        selectionSource = "";
        busy = false;
        activeId = 0;
        showDiff = false;
        mode = "concise";
    }

    function openPanel() {
        if (open) return;
        reset();
        openScreen = focusedScreen();
        open = true;
        ensureClient();
    }

    function closePanel() {
        if (!open) return;
        open = false;
        rewriteTimeout.stop();
        streamFlushTimer.stop();
        busy = false;
        activeId = 0;
        if (client.running) sendClient({ op: "cancel", id: ++reqSeq });     // a client that already left has nothing to cancel
    }

    function togglePanel() { open ? closePanel() : openPanel(); }

    function ensureClient() {
        if (!client.running) {
            clientReady = false;
            pendingMsgs = [];
            client.running = true;
        }
        requestSelection();
    }

    function requestSelection() {
        selectionId = ++reqSeq;
        sendClient({ op: "selection", id: selectionId });
    }

    function sendClient(obj) {
        if (!client.running) {
            clientReady = false;
            queueMsg(obj);
            client.running = true;
            return;
        }
        if (!clientReady) {
            queueMsg(obj);
            return;
        }
        try { client.write(JSON.stringify(obj) + "\n"); } catch (e) { rewriteTimeout.stop(); errorText = I18n.tr("Writing Tools sind nicht erreichbar."); busy = false; }
    }

    function queueMsg(obj) {
        var q = pendingMsgs.slice();
        if (obj.op === "rewrite") {
            q = q.filter(function (m) { return m.op !== "rewrite"; });
        }
        if (q.length >= 6) q = q.slice(q.length - 5);
        q.push(obj);
        pendingMsgs = q;
    }

    function flushMsgs() {
        var q = pendingMsgs;
        pendingMsgs = [];
        for (var i = 0; i < q.length; i++) sendClient(q[i]);
    }

    function handleLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") { clientReady = true; flushMsgs(); return; }
        if (msg.type === "selection") {
            if (Number(msg.id) !== root.selectionId) return;
            selectionSource = String(msg.source || "");
            sourceText = String(msg.text || "");
            if (sourceText.length === 0) {
                errorText = I18n.tr("Markiere zuerst Text in einer App.");
                busy = false;
            } else {
                applyMode(mode);
            }
            return;
        }
        if (msg.id !== undefined && Number(msg.id) !== activeId) return;
        if (msg.type === "delta") { appendStream(msg.delta); return; }
        if (msg.type === "done") {
            rewriteTimeout.stop();
            flushStream();
            busy = false;
            if (msg.ok === true) {
                resultText = String(msg.text || streamText || "");
                errorText = resultText.length > 0 ? "" : I18n.tr("Keine Vorschau erhalten.");
            } else if (msg.error !== "cancelled") {
                errorText = String(msg.message || I18n.tr("Writing Tools konnten den Text nicht überarbeiten."));
            }
            return;
        }
    }

    function applyMode(id) {
        mode = id;
        errorText = "";
        if (id === "custom" && instruction.trim().length === 0) {
            var hadActive = busy || activeId !== 0;
            rewriteTimeout.stop();
            busy = false;
            activeId = 0;
            clearStream();
            if (hadActive && client.running) sendClient({ op: "cancel", id: ++reqSeq });
            statusText = I18n.tr("Anweisung eingeben und Enter drücken.");
            focusInstruction();
            return;
        }
        startRewrite();
    }

    function startRewrite() {
        if (!sourceText) { errorText = I18n.tr("Markiere zuerst Text in einer App."); return; }
        if (mode === "custom" && instruction.trim().length === 0) {
            errorText = I18n.tr("Bitte eine Anweisung eingeben.");
            focusInstruction();
            return;
        }
        activeId = ++reqSeq;
        clearStream();
        resultText = "";
        errorText = "";
        statusText = "";
        busy = true;
        rewriteTimeout.restart();
        sendClient({ op: "rewrite", id: activeId, mode: mode, text: sourceText, instruction: instruction, stream: true });
    }

    function copyResult() {
        if (!hasResult) return;
        Quickshell.execDetached(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", resultText]);
        closePanel();
    }

    function replaceResult() {
        if (!hasResult) return;
        var text = resultText;
        var terminal = bar && bar.appKind && bar.appKind(bar.activeAppId) === "terminal";
        var mods = terminal ? "CTRL SHIFT" : "CTRL";
        var lua = 'hl.dsp.send_shortcut({ mods = "' + mods + '", key = "v" })';
        var legacy = mods + ", V, activewindow";
        closePanel();
        Quickshell.execDetached(["sh", "-c",
            'printf %s "$1" | wl-copy; sleep 0.28; ' +
            'hyprctl dispatch "$2" >/dev/null 2>&1 || hyprctl dispatch "$3" >/dev/null 2>&1',
            "sh", text, lua, legacy]);
    }

    Process {
        id: client
        command: ["python3", "-S", "-I", root.script, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => root.handleLine(line) }
        onExited: {
            rewriteTimeout.stop();
            root.clientReady = false;
            root.pendingMsgs = [];
            if (root.busy) {
                root.flushStream();
                root.busy = false;
                root.errorText = I18n.tr("Writing Tools wurden beendet.");
            }
        }
    }

    Timer { id: keepT; interval: 400 }
    onOpenChanged: if (!open) keepT.restart()

    Loader {
        active: root.open || keepT.running
        sourceComponent: PanelWindow {
            id: wtWin
            visible: root.open
            screen: root.openScreen
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "macwriting"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            contentItem.opacity: glass.ready ? 1 : 0

            Shortcut { sequence: "Escape"; onActivated: root.closePanel() }

            Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.22) }
            MouseArea { anchors.fill: parent; onClicked: root.closePanel() }

            Item {
                id: panel
                anchors.centerIn: parent
                width: Math.max(420, Math.min(600, parent.width - 64))
                height: Math.max(380, Math.min(470, parent.height - 64))

                ScreenGlass {
                    id: glass
                    anchors.fill: parent
                    bar: root.bar
                    screen: wtWin.screen
                    dark: root.dark
                    cornerR: 24
                    scrim: 0.22
                }
                MouseArea { anchors.fill: parent }

                Item {
                    anchors.fill: parent
                    anchors.margins: 22

                    Column {
                        id: topCol
                        width: parent.width
                        spacing: 12

                        Item {
                            width: parent.width
                            height: 42

                            Rectangle {
                                id: badge
                                width: 34; height: 34; radius: 10
                                anchors.verticalCenter: parent.verticalCenter
                                color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.18)
                                Text {
                                    anchors.centerIn: parent
                                    text: "Aa"
                                    color: root.accent
                                    font.family: Fonts.forWeight(Font.DemiBold, root.fam)
                                    font.weight: Font.DemiBold
                                    font.pixelSize: 15
                                }
                            }
                            Column {
                                anchors.left: badge.right; anchors.leftMargin: 11
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 1
                                Text {
                                    text: I18n.tr("Writing Tools")
                                    color: root.fg
                                    font.family: Fonts.forWeight(Font.DemiBold, root.fam)
                                    font.weight: Font.DemiBold
                                    font.pixelSize: 16
                                }
                                Text {
                                    text: root.selectionSource === "clipboard" ? I18n.tr("Aus der Zwischenablage") : I18n.tr("Aus der Auswahl")
                                    color: root.fg2
                                    font.family: Fonts.forWeight(Font.Normal, root.fam)
                                    font.pixelSize: 11
                                }
                            }
                            Rectangle {
                                width: 28; height: 28; radius: 14
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                color: closeMa.containsMouse ? Qt.rgba(1, 0.37, 0.34, 0.92) : root.tile
                                Text {
                                    anchors.centerIn: parent
                                    text: "\u00d7"
                                    color: closeMa.containsMouse ? "#FFFFFF" : root.fg2
                                    font.pixelSize: 16
                                }
                                MouseArea {
                                    id: closeMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: root.closePanel()
                                }
                            }
                        }

                        Flow {
                            id: chips
                            width: parent.width
                            spacing: 7

                            Repeater {
                                model: root.modes
                                delegate: Rectangle {
                                    required property var modelData
                                    readonly property bool selected: root.mode === modelData.id
                                    width: chipText.implicitWidth + 22
                                    height: 28
                                    radius: 14
                                    color: selected ? root.accent : (chipMa.containsMouse ? root.hoverC : root.tile)
                                    border.width: selected ? 0 : 1
                                    border.color: root.sep
                                    Behavior on color { ColorAnimation { duration: root.reduceMotion ? 0 : 130 } }
                                    Text {
                                        id: chipText
                                        anchors.centerIn: parent
                                        text: modelData.label
                                        color: selected ? "#FFFFFF" : root.fg
                                        font.family: Fonts.forWeight(Font.Medium, root.fam)
                                        font.weight: Font.Medium
                                        font.pixelSize: 12
                                    }
                                    MouseArea {
                                        id: chipMa
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.applyMode(modelData.id)
                                    }
                                }
                            }
                        }

                        Row {
                            id: instrRow
                            width: parent.width
                            height: root.mode === "custom" ? 34 : 0
                            visible: root.mode === "custom"
                            spacing: 8

                            Rectangle {
                                width: parent.width - applyBtn.width - 8
                                height: 34
                                radius: 9
                                color: root.tile
                                border.width: 1
                                border.color: instrField.activeFocus ? root.accent : root.sep

                                TextInput {
                                    id: instrField
                                    text: root.instruction
                                    anchors.fill: parent
                                    anchors.leftMargin: 11
                                    anchors.rightMargin: 11
                                    verticalAlignment: TextInput.AlignVCenter
                                    clip: true
                                    color: root.fg
                                    selectionColor: root.accent
                                    selectedTextColor: "#FFFFFF"
                                    font.family: Fonts.forWeight(Font.Normal, root.fam)
                                    font.pixelSize: 12
                                    onTextChanged: root.instruction = text
                                    Keys.onReturnPressed: root.startRewrite()
                                    Keys.onEnterPressed: root.startRewrite()
                                    // instrField lives in the Loader's inline component and is not visible to root
                                    // functions (BUG-167): focus from inside this scope when asked.
                                    Connections {
                                        target: root
                                        function onInstrFocusRequestChanged() {
                                            if (root.open && root.mode === "custom") instrField.forceActiveFocus();
                                        }
                                    }
                                    Component.onCompleted: {
                                        if (root.instrFocusRequest > 0 && root.open && root.mode === "custom") instrField.forceActiveFocus();
                                    }
                                }
                                Text {
                                    anchors.left: parent.left; anchors.leftMargin: 11
                                    anchors.verticalCenter: parent.verticalCenter
                                    visible: instrField.text.length === 0
                                    text: I18n.tr("Eigene Anweisung, z. B. freundlicher formulieren")
                                    color: root.fg3
                                    font.family: Fonts.forWeight(Font.Normal, root.fam)
                                    font.pixelSize: 12
                                }
                            }
                            WtButton {
                                id: applyBtn
                                label: I18n.tr("Anwenden")
                                primary: true
                                enabled: !root.busy
                                onClicked: root.startRewrite()
                            }
                        }
                    }

                    Item {
                        id: preview
                        anchors.top: topCol.bottom
                        anchors.topMargin: 12
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: footer.top
                        anchors.bottomMargin: 12

                        Rectangle {
                            z: 0
                            anchors.fill: parent
                            radius: 14
                            color: root.dark ? Qt.rgba(0, 0, 0, 0.14) : Qt.rgba(1, 1, 1, 0.34)
                            border.width: 1
                            border.color: root.sep
                        }

                        Item {
                            id: pvHead
                            z: 3
                            anchors.top: parent.top
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.margins: 12
                            height: 24

                            Text {
                                anchors.left: parent.left
                                anchors.verticalCenter: parent.verticalCenter
                                text: I18n.tr("Vorschau")
                                color: root.fg2
                                font.family: Fonts.forWeight(Font.DemiBold, root.fam)
                                font.weight: Font.DemiBold
                                font.pixelSize: 11
                            }

                            Row {
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 4
                                Repeater {
                                    model: [{ id: false, label: I18n.tr("Text") }, { id: true, label: I18n.tr("Diff") }]
                                    delegate: Rectangle {
                                        required property var modelData
                                        readonly property bool selected: root.showDiff === modelData.id
                                        width: segText.implicitWidth + 18
                                        height: 22
                                        radius: 11
                                        color: selected ? root.hoverC : "transparent"
                                        Text {
                                            id: segText
                                            anchors.centerIn: parent
                                            text: modelData.label
                                            color: selected ? root.fg : root.fg3
                                            font.family: Fonts.forWeight(Font.Medium, root.fam)
                                            font.pixelSize: 11
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: root.showDiff = modelData.id
                                        }
                                    }
                                }
                            }
                        }

                        Item {
                            id: pvView
                            z: 4
                            anchors.top: pvHead.bottom
                            anchors.topMargin: 8
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.bottom: parent.bottom
                            anchors.leftMargin: 14
                            anchors.rightMargin: 14
                            anchors.bottomMargin: 12
                            clip: true
                            property real viewY: 0
                            readonly property real maxY: Math.max(0, pvText.implicitHeight - height)
                            onMaxYChanged: viewY = Math.min(viewY, maxY)

                            Text {
                                id: pvText
                                anchors.left: parent.left
                                anchors.right: parent.right
                                y: -pvView.viewY
                                wrapMode: Text.Wrap
                                textFormat: root.richPreview ? Text.RichText : Text.PlainText
                                text: root.richPreview ? root.previewHtml : root.previewPlain
                                color: root.fg
                                font.family: Fonts.forWeight(Font.Normal, root.fam)
                                font.pixelSize: 13
                                lineHeight: 1.25
                            }
                            MouseArea {
                                anchors.fill: parent
                                acceptedButtons: Qt.NoButton
                                onWheel: function (wheel) {
                                    pvView.viewY = Math.max(0, Math.min(pvView.maxY, pvView.viewY - wheel.angleDelta.y / 2));
                                }
                            }
                        }

                        Text {
                            anchors.centerIn: parent
                            width: parent.width - 40
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.WordWrap
                            visible: root.sourceText.length === 0
                            text: I18n.tr("Markiere Text in einer App, öffne Writing Tools,\nund wähle einen Stil.")
                            color: root.fg3
                            font.family: Fonts.forWeight(Font.Normal, root.fam)
                            font.pixelSize: 12
                        }
                    }

                    Item {
                        id: footer
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        height: 34

                        Item {
                            width: parent.width - actions.width - 12
                            height: parent.height

                            Row {
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 7
                                Rectangle {
                                    width: 7; height: 7; radius: 4
                                    anchors.verticalCenter: parent.verticalCenter
                                    visible: root.busy
                                    color: root.accent
                                    SequentialAnimation on opacity {
                                        running: root.busy && !root.reduceMotion
                                        loops: Animation.Infinite
                                        NumberAnimation { to: 0.25; duration: 520; easing.type: Easing.InOutSine }
                                        NumberAnimation { to: 1; duration: 520; easing.type: Easing.InOutSine }
                                    }
                                }
                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: Math.max(0, footer.width - actions.width - 30)
                                    maximumLineCount: 2
                                    elide: Text.ElideRight
                                    wrapMode: Text.Wrap
                                    text: root.errorText.length > 0 ? root.errorText : (root.busy ? I18n.tr("Schreibe Vorschau…") : root.statusText)
                                    color: root.errorText.length > 0 ? (root.dark ? "#FF9F9A" : "#C4271F") : root.fg2
                                    font.family: Fonts.forWeight(Font.Normal, root.fam)
                                    font.pixelSize: 11
                                }
                            }
                        }

                        Row {
                            id: actions
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 8

                            WtButton {
                                label: I18n.tr("Abbrechen")
                                onClicked: root.closePanel()
                            }
                            WtButton {
                                label: I18n.tr("Kopieren")
                                enabled: root.hasResult
                                onClicked: root.copyResult()
                            }
                            WtButton {
                                label: I18n.tr("Ersetzen")
                                primary: true
                                enabled: root.hasResult
                                onClicked: root.replaceResult()
                            }
                        }
                    }
                }
            }
        }
    }

    component WtButton: Rectangle {
        id: btn
        property string label: ""
        property bool primary: false
        signal clicked()
        width: Math.max(76, btnText.implicitWidth + 26)
        height: 34
        radius: 9
        color: !btn.enabled ? (root.dark ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.04))
                            : primary ? root.accent
                            : (btnMa.containsMouse ? root.hoverC : root.tile)
        border.width: primary ? 0 : 1
        border.color: root.sep
        opacity: btn.enabled ? 1 : 0.55
        Behavior on color { ColorAnimation { duration: root.reduceMotion ? 0 : 120 } }
        Text {
            id: btnText
            anchors.centerIn: parent
            text: btn.label
            color: btn.primary ? "#FFFFFF" : root.fg
            font.family: Fonts.forWeight(btn.primary ? Font.DemiBold : Font.Medium, root.fam)
            font.weight: btn.primary ? Font.DemiBold : Font.Medium
            font.pixelSize: 12
        }
        MouseArea {
            id: btnMa
            anchors.fill: parent
            hoverEnabled: true
            enabled: btn.enabled
            cursorShape: Qt.PointingHandCursor
            onClicked: btn.clicked()
        }
    }
}
