import QtQuick
import "shared/I18n.js" as I18n
import "Spotlight.js" as Spotlight

// The Shell AI conversation inside Spotlight (mode "ask"): history, tool results and the input at the bottom. It grows out of
// the search pill once a question is sent; the turns live in SpotlightContent.chat. Its own file because SpotlightPanel.qml
// already holds every other mode.
Item {
    id: ap
    property var barCtx: null
    property var uiCtx: null
    property var panelPalCtx: null
    property var gx: null
    property bool open: false
    property real screenW: 1920
    property real screenH: 1080
    readonly property var content: barCtx.spotContent
    readonly property alias input: agentInput
    readonly property bool dark: barCtx.panelDarkMode
    readonly property color hair: dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.10)
    readonly property color fill: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06)
    readonly property color warn: dark ? "#FF9F8F" : "#B3261E"
    readonly property color good: dark ? "#5BE37D" : "#1B7A36"
    function warnTint(a) { return Qt.rgba(warn.r, warn.g, warn.b, a); }
    function ms(d) { return barCtx.reduceMotion ? 0 : d; }

    // two sizes: a medium panel, and once the turns outgrow it the full one until the conversation is cleared. Everything inside
    // is laid out at the final width, so text never reflows while the panel grows.
    readonly property int fullW: Math.round(Math.max(Math.min(640, screenW - 32), Math.min(960, screenW * 0.42)))
    readonly property int fullH: Math.round(Math.max(Math.min(420, screenH * 0.78), Math.min(860, screenH * 0.62)))
    readonly property int midH: Math.min(fullH, Math.max(400, Math.round(fullH * 0.56)))
    property bool tall: false
    readonly property int turnCount: content.chat ? content.chat.count : 0
    onTurnCountChanged: if (turnCount === 0) tall = false
    function fitTall() { if (open && turns.height > midH - header.height - bottomBar.height) tall = true; }

    width: wS.value; height: hS.value
    Spring { id: wS; target: ap.open ? ap.fullW : 640; response: 0.26; epsilon: 0.3; animated: !ap.barCtx.reduceMotion }
    Spring { id: hS; target: ap.open ? (ap.tall ? ap.fullH : ap.midH) : 52; response: 0.26; epsilon: 0.3; animated: !ap.barCtx.reduceMotion }
    // the glass covers the pill at once and only what stands on it fades in: two half-faded panes would show the desktop
    opacity: 0
    visible: opacity > 0
    onOpenChanged: { fadeOut.stop(); if (open) opacity = 1; else fadeOut.start(); }
    NumberAnimation { id: fadeOut; target: ap; property: "opacity"; to: 0; duration: ap.ms(140); easing.type: Easing.OutCubic }
    property real reveal: open ? 1 : 0
    Behavior on reveal { NumberAnimation { duration: ap.ms(180); easing.type: Easing.OutCubic } }

    // stays on the newest text unless the reader scrolled up
    property bool stick: true
    property real endY: 0           // where the end was last seen; Flickable itself moves by less than a pixel when text grows
    function follow() {
        if (!stick) return;
        historyFlick.contentY = Math.max(0, historyFlick.contentHeight - historyFlick.height);
    }
    function scrollPages(n) {
        historyFlick.contentY = Math.max(0, Math.min(Math.max(0, historyFlick.contentHeight - historyFlick.height), historyFlick.contentY + n * historyFlick.height * 0.85));
    }
    Connections { target: ap.content; function onAsked() { ap.stick = true; ap.follow(); } }

    MouseArea { anchors.fill: parent }          // a click on the panel is not a click outside Spotlight
    GGlass { anchors.fill: parent; gx: ap.gx; cornerR: 28; thickness: 34; strengthMul: 1.0; shadowAmt: 0.22 }
    Rectangle { anchors.fill: parent; radius: 28; color: ap.dark ? Qt.rgba(0, 0, 0, 0.22) : Qt.rgba(1, 1, 1, 0.34) }      // calms the glass behind long text
    MenuBorder { amount: 0.3; anchors.fill: parent; cornerR: 28; dark: ap.dark; tint: ap.barCtx.menuBorderColor }

    component Label: Text {
        property int weight: Font.Normal        // read from here: font.family bound to font.weight is a binding loop
        textFormat: Text.PlainText
        color: ap.panelPalCtx.fg
        font.family: ap.barCtx.fontForWeight(weight, ap.panelPalCtx.fam)
        font.weight: weight
        font.pixelSize: 13
    }
    // text button; `strong` fills it with the accent colour
    component PillButton: Rectangle {
        id: pb
        property string label: ""
        property string glyph: ""
        property bool strong: false
        signal clicked()
        width: pbRow.implicitWidth + 24; height: 30; radius: 15
        color: strong ? ap.barCtx.accent : ap.dark ? Qt.rgba(1, 1, 1, pbMa.containsMouse ? 0.20 : 0.11) : Qt.rgba(0, 0, 0, pbMa.containsMouse ? 0.12 : 0.06)
        scale: pbMa.pressed ? 0.96 : 1
        Behavior on scale { NumberAnimation { duration: ap.ms(120); easing.type: Easing.OutCubic } }
        Behavior on color { ColorAnimation { duration: ap.ms(120) } }
        Row {
            id: pbRow
            anchors.centerIn: parent
            spacing: 6
            Glyph { visible: pb.glyph !== ""; anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; kind: pb.glyph; color: pb.strong ? "white" : ap.panelPalCtx.fg }
            Label { anchors.verticalCenter: parent.verticalCenter; text: pb.label; color: pb.strong ? "white" : ap.panelPalCtx.fg; font.pixelSize: 12; weight: Font.Medium }
        }
        MouseArea { id: pbMa; anchors.fill: parent; anchors.margins: -4; hoverEnabled: true; onClicked: pb.clicked() }
    }

    Item {
        id: header
        opacity: ap.reveal
        width: parent.width; height: 56
        Glyph { id: headGlyph; x: 22; anchors.verticalCenter: parent.verticalCenter; width: 18; height: 18; kind: "bolt"; color: ap.barCtx.accent }
        Label { x: 48; anchors.verticalCenter: parent.verticalCenter; text: I18n.tr("Shell AI"); font.pixelSize: 16; weight: Font.DemiBold }
        PillButton {
            anchors.right: parent.right; anchors.rightMargin: 14
            anchors.verticalCenter: parent.verticalCenter
            label: I18n.tr("New Chat")
            onClicked: ap.uiCtx.spNewChat()
        }
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: ap.hair }
    }

    Flickable {
        id: historyFlick
        opacity: ap.reveal
        anchors { left: parent.left; right: parent.right; top: header.bottom; bottom: bottomBar.top }
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        contentWidth: width; contentHeight: turns.height
        onContentYChanged: {
            if (contentY >= contentHeight - height - 24) { ap.stick = true; ap.endY = contentY; }
            else if (contentY < ap.endY - 1) ap.stick = false;
        }
        onHeightChanged: ap.follow()
        onContentHeightChanged: { ap.fitTall(); ap.follow(); }

        Label {
            visible: ap.turnCount === 0
            width: historyFlick.width; y: Math.max(24, historyFlick.height / 2 - 10)
            horizontalAlignment: Text.AlignHCenter
            text: I18n.tr("Ask a question or say what to do"); color: ap.panelPalCtx.fg2
        }

        Column {
            id: turns
            x: Math.round((historyFlick.width - width) / 2)
            width: ap.fullW - 48
            topPadding: 20; bottomPadding: 20
            spacing: 26
            Repeater {
                model: ap.visible ? ap.content.chat : null
                delegate: Column {
                    id: turn
                    required property int index
                    required property string q
                    required property string mode
                    required property string answer
                    required property string tools
                    required property string status
                    readonly property bool live: status === "running"
                    readonly property string body: live ? ap.content.streamBodyText : answer
                    readonly property var blocks: status === "error" ? [] : Spotlight.answerBlocks(body)
                    width: turns.width
                    spacing: 10
                    opacity: 0
                    Component.onCompleted: turnIn.start()
                    NumberAnimation { id: turnIn; target: turn; property: "opacity"; to: 1; duration: ap.ms(200); easing.type: Easing.OutCubic }

                    // the question: a bubble on the right
                    Rectangle {
                        anchors.right: parent.right
                        width: Math.min(ask.implicitWidth, ask.maxW) + 28
                        height: ask.height + 18
                        radius: 18
                        color: ap.dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.09)
                        Label {
                            id: ask
                            readonly property real maxW: turn.width * 0.78 - 28
                            x: 14; y: 9
                            width: Math.min(implicitWidth, maxW)
                            text: (turn.mode === "screen" ? I18n.tr("Screen") + ": " : turn.mode === "sel" ? I18n.tr("Selection") + ": " : "") + turn.q
                            wrapMode: Text.Wrap
                            font.pixelSize: 15
                        }
                    }

                    // what was done: one pill per tool
                    Flow {
                        width: parent.width
                        spacing: 8
                        visible: turn.tools !== ""
                        Repeater {
                            model: turn.tools === "" ? [] : turn.tools.split("\n")
                            delegate: Rectangle {
                                id: tool
                                required property string modelData
                                readonly property bool ok: modelData.indexOf("✓ ") === 0
                                readonly property bool pending: modelData.indexOf("… ") === 0 || modelData.indexOf("– ") === 0
                                width: Math.min(toolText.implicitWidth + 42, turn.width); height: 30; radius: 15
                                color: ap.fill
                                border.width: 1; border.color: (ok || pending) ? ap.hair : ap.warnTint(0.55)
                                Glyph { x: 12; anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; kind: tool.pending ? "clock" : tool.ok ? "check" : "close"; color: tool.pending ? ap.panelPalCtx.fg : tool.ok ? ap.good : ap.warn }
                                Label {
                                    id: toolText
                                    x: 31; anchors.verticalCenter: parent.verticalCenter
                                    width: Math.min(implicitWidth, parent.width - 42)
                                    elide: Text.ElideRight
                                    text: (tool.ok || tool.pending) ? tool.modelData.slice(2) : tool.modelData
                                    weight: Font.Medium
                                }
                            }
                        }
                    }

                    // the answer: prose and code blocks, growing while it streams
                    Repeater {
                        model: turn.blocks.length
                        delegate: Rectangle {
                            id: block
                            required property int index
                            readonly property var part: turn.blocks[index] || ({ code: false, text: "" })
                            width: turn.width
                            height: blockText.height + (part.code ? 24 : 0)
                            radius: 12
                            color: part.code ? (ap.dark ? Qt.rgba(0, 0, 0, 0.34) : Qt.rgba(0, 0, 0, 0.06)) : "transparent"
                            Label {
                                id: blockText
                                x: block.part.code ? 14 : 0; y: block.part.code ? 12 : 0
                                width: parent.width - 2 * x
                                text: block.part.text
                                wrapMode: block.part.code ? Text.WrapAnywhere : Text.Wrap
                                lineHeight: block.part.code ? 1.2 : 1.32
                                font.family: block.part.code ? "monospace" : ap.barCtx.fontForWeight(Font.Normal, ap.panelPalCtx.fam)
                                font.pixelSize: block.part.code ? 13 : 15
                            }
                        }
                    }

                    Row {                                       // nothing streamed yet
                        id: wait
                        visible: turn.live && ap.content.streamBodyText === ""
                        spacing: 10
                        Row {
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 5
                            Repeater {
                                model: 3
                                delegate: Rectangle {
                                    id: dot
                                    required property int index
                                    width: 6; height: 6; radius: 3
                                    color: ap.panelPalCtx.fg
                                    opacity: 0.3
                                    SequentialAnimation on opacity {
                                        running: wait.visible && ap.visible && ap.uiCtx.pop === "spot" && !ap.barCtx.reduceMotion
                                        loops: Animation.Infinite
                                        PauseAnimation { duration: dot.index * 140 }
                                        NumberAnimation { to: 0.9; duration: 280; easing.type: Easing.InOutSine }
                                        NumberAnimation { to: 0.3; duration: 280; easing.type: Easing.InOutSine }
                                        PauseAnimation { duration: (2 - dot.index) * 140 + 200 }
                                    }
                                }
                            }
                        }
                        Label {
                            text: I18n.tr(turn.mode === "screen" ? "Analysing the active window…" : turn.mode === "sel" ? "Reading the selection…" : "Thinking…")
                            color: ap.panelPalCtx.fg2
                        }
                    }

                    Rectangle {                                 // a failed answer
                        visible: turn.status === "error"
                        width: Math.min(parent.width, errText.implicitWidth + 58); height: errText.height + 22; radius: 14
                        color: ap.warnTint(0.12)
                        border.width: 1; border.color: ap.warnTint(0.45)
                        Glyph { x: 14; y: 13; width: 15; height: 15; kind: "close"; color: ap.warn }
                        Label { id: errText; x: 40; y: 11; width: turn.width - 58; wrapMode: Text.Wrap; font.pixelSize: 14; text: turn.answer !== "" ? turn.answer : I18n.tr("Shell AI did not answer.") }
                    }

                    // closing a window waits for a second Return
                    Rectangle {
                        visible: turn.status === "confirm"
                        width: parent.width; height: confirmCol.height + 28; radius: 16
                        color: ap.fill
                        border.width: 1; border.color: ap.hair
                        Column {
                            id: confirmCol
                            x: 16; y: 14; width: parent.width - 32
                            spacing: 4
                            Label {
                                width: parent.width; wrapMode: Text.Wrap; font.pixelSize: 15; weight: Font.DemiBold
                                text: turn.status === "confirm" ? I18n.tr("Close") + " " + (ap.content.pendingClose || []).map(function (w) { return "“" + w.title + "”"; }).join(", ") + "?" : ""
                            }
                            Label { width: parent.width; wrapMode: Text.Wrap; color: ap.panelPalCtx.fg2; text: I18n.tr("Unsaved changes in the window may be lost.") }
                            Item { width: 1; height: 6 }
                            Row {
                                spacing: 8
                                PillButton { strong: true; label: I18n.tr("Close") + "  \u21b5"; onClicked: ap.content.confirmClose() }
                                PillButton { label: I18n.tr("Cancel") + "  Esc"; onClicked: ap.content.cancelAsk() }
                            }
                        }
                    }

                    Label {
                        visible: turn.status === "cancelled" || (turn.status === "done" && turn.answer === "" && turn.tools === "")
                        text: turn.status === "cancelled" ? I18n.tr("Cancelled") : I18n.tr("No answer")
                        color: ap.panelPalCtx.fg2
                    }

                    PillButton {
                        id: copyBtn
                        property bool copied: false
                        visible: turn.status === "done" && turn.answer !== ""
                        height: 26
                        glyph: copied ? "check" : "clipboard"
                        label: I18n.tr(copied ? "Copied" : "Copy")
                        onClicked: { ap.barCtx.copyWithFeedback(turn.answer); copied = true; copiedT.restart(); }
                        Timer { id: copiedT; interval: 1500; onTriggered: copyBtn.copied = false }
                    }
                }
            }
        }
    }
    LiquidScrollBar { flick: historyFlick; compact: true; dark: ap.dark; anchors { right: parent.right; rightMargin: 3; top: historyFlick.top; bottom: historyFlick.bottom; topMargin: 6; bottomMargin: 6 } }

    Item {
        id: bottomBar
        opacity: ap.reveal
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: field.height + 42
        Rectangle { width: parent.width; height: 1; color: ap.hair }
        Rectangle {
            id: field
            x: 14; y: 12
            width: parent.width - 28
            height: Math.min(agentInput.implicitHeight, 126) + 20
            radius: 18
            color: ap.dark ? Qt.rgba(0, 0, 0, 0.26) : Qt.rgba(1, 1, 1, 0.62)
            border.width: 1; border.color: ap.hair
            Label {
                x: 16; anchors.verticalCenter: parent.verticalCenter
                visible: agentInput.text === "" && agentInput.preeditText === ""
                text: I18n.tr("Ask Shell AI"); color: ap.panelPalCtx.fg2; font.pixelSize: 15
            }
            Flickable {
                id: inputFlick
                x: 16; y: 10
                width: parent.width - 66; height: parent.height - 20
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                contentWidth: width; contentHeight: agentInput.implicitHeight
                TextEdit {
                    id: agentInput
                    width: inputFlick.width
                    textFormat: TextEdit.PlainText
                    wrapMode: TextEdit.Wrap
                    color: ap.panelPalCtx.fg
                    selectionColor: ap.barCtx.accent
                    selectedTextColor: "white"
                    font.family: ap.barCtx.fontForWeight(Font.Normal, ap.panelPalCtx.fam); font.pixelSize: 15
                    Keys.onPressed: event => ap.uiCtx.spKey(event)
                    onCursorRectangleChanged: {
                        var r = cursorRectangle;
                        if (r.y < inputFlick.contentY) inputFlick.contentY = r.y;
                        else if (r.y + r.height > inputFlick.contentY + inputFlick.height) inputFlick.contentY = r.y + r.height - inputFlick.height;
                    }
                }
            }
            Rectangle {                                         // send, or stop while an answer runs
                readonly property bool stop: ap.content.asking && agentInput.text.trim() === ""
                readonly property bool ready: stop || agentInput.text.trim() !== ""
                anchors { right: parent.right; rightMargin: 5; bottom: parent.bottom; bottomMargin: 5 }
                width: 30; height: 30; radius: 15
                color: ready ? ap.barCtx.accent : ap.fill
                scale: sendMa.pressed ? 0.94 : 1
                Behavior on color { ColorAnimation { duration: ap.ms(120) } }
                Behavior on scale { NumberAnimation { duration: ap.ms(120); easing.type: Easing.OutCubic } }
                Rectangle { visible: parent.stop; anchors.centerIn: parent; width: 10; height: 10; radius: 2.5; color: "white" }
                Label { visible: !parent.stop; anchors.centerIn: parent; text: "\u2191"; color: parent.ready ? "white" : ap.panelPalCtx.fg2; font.pixelSize: 17; weight: Font.DemiBold }
                MouseArea { id: sendMa; anchors.fill: parent; anchors.margins: -5; onClicked: { if (parent.stop) ap.content.cancelAsk(); else if (parent.ready) ap.uiCtx.spAskSend(); } }
            }
        }
        Label {
            anchors { bottom: parent.bottom; bottomMargin: 8; horizontalCenter: parent.horizontalCenter }
            text: "\u21b5 " + I18n.tr("Send") + "   ·   \u21e7\u21b5 " + I18n.tr("New Line") + "   ·   Ctrl+N " + I18n.tr("New Chat") + "   ·   Esc " + I18n.tr(ap.content.asking ? "Stop" : "Close")
            color: ap.panelPalCtx.fg2; font.pixelSize: 11
        }
    }
}
