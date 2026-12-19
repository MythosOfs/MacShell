import QtQuick

Item {
    id: txPop
    property var barRef: null
    property var uiRef: null
    property var palRef: null

    readonly property bool recording: !!barRef && barRef.txState === "recording"
    readonly property bool busy: !!barRef && (barRef.txState === "transcribing" || barRef.txState === "summarizing")
    readonly property string statusText: !barRef ? ""
        : barRef.txState === "recording" ? "Recording"
        : barRef.txState === "transcribing" ? "Transcribing\u2026"
        : barRef.txState === "summarizing" ? "Summarizing\u2026"
        : barRef.txTranscript !== "" ? "Ready" : "Idle"
    readonly property color tint: recording ? "#FF453A" : "#5E5CE6"
    function clockText(secs) {
        var total = Math.max(0, Math.floor(secs || 0));
        var m = Math.floor(total / 60), s = total % 60;
        return m + ":" + (s < 10 ? "0" : "") + s;
    }

    property real mx: 0
    readonly property bool latchOn: uiRef && uiRef.pop === "transcribe"
    onLatchOnChanged: {
        if (latchOn) mx = uiRef.menuX;
        if (barRef) barRef.txPopOpen = latchOn;
    }
    Component.onDestruction: if (barRef && latchOn) barRef.txPopOpen = false

    width: 396
    height: txCol.height + 28
    x: Math.max(6, Math.min(uiRef.width - width * barRef.barPopupScale - 8, txPop.mx - width / 2))
    y: barRef.barH + 6
    opacity: latchOn ? 1 : 0
    visible: opacity > 0
    scale: barRef.barPopupScale * (latchOn ? 1 : 0.96)
    transformOrigin: Item.Top
    Behavior on opacity { NumberAnimation { duration: 110 } }
    Behavior on scale { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }

    LGlass {
        barCtx: barRef
        anchors.fill: parent
        backdrop: uiRef.glassSrc
        shaderUrl: barRef.glassShaderUrl
        liquid: barRef.liquidActive
        dark: barRef.effDark
        bx: txPop.x; by: txPop.y
        cornerR: 22
        tint: barRef.glassOpacity
        thickness: 22
        strength: 0.55 * barRef.glassLiquid
        rim: barRef.glassRim
        grain: barRef.glassGrain
        blur: 42
        debug: barRef.glassDebug
        onShaderError: barRef.glassState = "failed"
        rimTint: 1
        ringW: 1.4
    }
    MenuBorder {
        z: 2
        anchors.fill: parent
        cornerR: 22
        dark: barRef.effDark
        tint: barRef.menuBorderColor
    }
    MouseArea { anchors.fill: parent }

    Column {
        id: txCol
        x: 14; y: 14
        width: parent.width - 28
        spacing: 11

        Item {
            width: parent.width
            height: 30

            Rectangle {
                id: txIcon
                width: 28; height: 28; radius: 9
                anchors.verticalCenter: parent.verticalCenter
                color: Qt.rgba(txPop.tint.r, txPop.tint.g, txPop.tint.b, 0.18)
                border.width: 1
                border.color: Qt.rgba(txPop.tint.r, txPop.tint.g, txPop.tint.b, 0.42)
                Row {
                    anchors.centerIn: parent
                    spacing: 2
                    Repeater {
                        model: [8, 14, 10]
                        Rectangle {
                            id: txBar
                            required property int modelData
                            required property int index
                            width: 2.5; radius: 1.25
                            height: modelData
                            anchors.verticalCenter: parent.verticalCenter
                            color: txPop.tint
                            SequentialAnimation on height {
                                running: txPop.recording && txPop.latchOn && !barRef.reduceMotion && txBar.visible && txPop.visible && !barRef.gaming
                                loops: Animation.Infinite
                                NumberAnimation { from: 4; to: 15; duration: 360 + index * 80 }
                                NumberAnimation { from: 15; to: 5; duration: 400 + index * 70 }
                            }
                        }
                    }
                }
            }

            Text {
                id: txTitle
                anchors.left: txIcon.right
                anchors.leftMargin: 9
                anchors.verticalCenter: parent.verticalCenter
                text: "Live Transcription"
                color: palRef.fg
                font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                font.pixelSize: 13
                font.weight: Font.DemiBold
            }

            Rectangle {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                height: 22; radius: 11
                width: txStatusRow.implicitWidth + 18
                color: palRef.tile
                border.width: 1
                border.color: palRef.tileBorder
                Row {
                    id: txStatusRow
                    anchors.centerIn: parent
                    spacing: 5
                    Rectangle {
                        width: 6; height: 6; radius: 3
                        anchors.verticalCenter: parent.verticalCenter
                        color: txPop.recording ? "#FF453A" : (txPop.busy ? "#5E5CE6" : palRef.fg3)
                    }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: txPop.statusText
                        color: palRef.fg2
                        font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                        font.pixelSize: 10
                        font.weight: Font.DemiBold
                    }
                }
            }
        }

        Item {
            width: parent.width
            height: 28
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: "Source"
                color: palRef.fg2
                font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }
            Row {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: 3
                Repeater {
                    model: [{ id: "mic", label: "Microphone" }, { id: "system", label: "System Audio" }]
                    Rectangle {
                        required property var modelData
                        readonly property bool active: barRef.txSource === modelData.id
                        width: 108; height: 26; radius: 8
                        color: active ? palRef.accent : palRef.tile
                        border.width: 1
                        border.color: active ? "transparent" : palRef.tileBorder
                        Text {
                            anchors.centerIn: parent
                            text: modelData.label
                            color: parent.active ? "white" : palRef.fg
                            font.family: barRef.fontForWeight(parent.active ? Font.DemiBold : Font.Normal, palRef.fam)
                            font.pixelSize: 11
                            font.weight: parent.active ? Font.DemiBold : Font.Normal
                        }
                        MouseArea {
                            anchors.fill: parent
                            enabled: !txPop.recording
                            cursorShape: Qt.PointingHandCursor
                            onClicked: barRef.txSource = modelData.id
                        }
                    }
                }
            }
        }

        Item {
            width: parent.width
            height: 28
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: "Mode"
                color: palRef.fg2
                font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }
            Row {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: 3
                Repeater {
                    model: [{ id: "note", label: "Note + Summary" }, { id: "dictation", label: "Dictation" }]
                    Rectangle {
                        required property var modelData
                        readonly property bool active: barRef.txMode === modelData.id
                        width: 108; height: 26; radius: 8
                        color: active ? palRef.accent : palRef.tile
                        border.width: 1
                        border.color: active ? "transparent" : palRef.tileBorder
                        Text {
                            anchors.centerIn: parent
                            text: modelData.label
                            color: parent.active ? "white" : palRef.fg
                            font.family: barRef.fontForWeight(parent.active ? Font.DemiBold : Font.Normal, palRef.fam)
                            font.pixelSize: 11
                            font.weight: parent.active ? Font.DemiBold : Font.Normal
                        }
                        MouseArea {
                            anchors.fill: parent
                            enabled: !txPop.recording
                            cursorShape: Qt.PointingHandCursor
                            onClicked: barRef.txMode = modelData.id
                        }
                    }
                }
            }
        }

        Item {
            width: parent.width
            height: 28
            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: "Language"
                color: palRef.fg2
                font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }
            Row {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: 3
                Repeater {
                    model: [{ id: "auto", label: "Auto" }, { id: "de", label: "DE" }, { id: "en", label: "EN" }]
                    Rectangle {
                        required property var modelData
                        readonly property bool active: barRef.txLanguage === modelData.id
                        width: 54; height: 26; radius: 8
                        color: active ? palRef.accent : palRef.tile
                        border.width: 1
                        border.color: active ? "transparent" : palRef.tileBorder
                        Text {
                            anchors.centerIn: parent
                            text: modelData.label
                            color: parent.active ? "white" : palRef.fg
                            font.family: barRef.fontForWeight(parent.active ? Font.DemiBold : Font.Normal, palRef.fam)
                            font.pixelSize: 11
                            font.weight: parent.active ? Font.DemiBold : Font.Normal
                        }
                        MouseArea {
                            anchors.fill: parent
                            enabled: !txPop.recording
                            cursorShape: Qt.PointingHandCursor
                            onClicked: barRef.txLanguage = modelData.id
                        }
                    }
                }
            }
        }

        Item {
            width: parent.width
            height: 58

            Column {
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                spacing: 0
                Text {
                    text: txPop.clockText(barRef.txSecs)
                    color: palRef.fg
                    font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                    font.pixelSize: 26
                    font.weight: Font.DemiBold
                }
                Text {
                    text: txPop.recording ? (barRef.txSource === "system" ? "Call monitor" : "Microphone")
                                         : (barRef.txTranscript !== "" ? "Transcript saved" : "Ready when you are")
                    color: palRef.fg2
                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam)
                    font.pixelSize: 11
                }
            }

            Rectangle {
                id: txMainBtn
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                width: 116; height: 38; radius: 19
                color: txPop.recording ? "#FF453A" : palRef.accent
                opacity: barRef.txAvailable || txPop.recording ? 1 : 0.45
                scale: txMainMa.pressed ? 0.96 : 1
                Behavior on scale { NumberAnimation { duration: 110 } }
                Row {
                    anchors.centerIn: parent
                    spacing: 7
                    Rectangle {
                        width: 10; height: 10; radius: txPop.recording ? 2 : 5
                        anchors.verticalCenter: parent.verticalCenter
                        color: "white"
                    }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: txPop.recording ? "Stop" : "Record"
                        color: "white"
                        font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                    }
                }
                MouseArea {
                    id: txMainMa
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    enabled: !txPop.busy && (barRef.txAvailable || txPop.recording)
                    onClicked: txPop.recording ? barRef.txStop() : barRef.txStart()
                }
            }
        }

        Text {
            visible: barRef.txError !== ""
            width: parent.width
            text: barRef.txError
            wrapMode: Text.WordWrap
            color: "#FF453A"
            font.family: barRef.fontForWeight(Font.Normal, palRef.fam)
            font.pixelSize: 11
        }

        Rectangle {
            width: parent.width
            height: 92
            radius: 12
            color: palRef.tile
            border.width: 1
            border.color: palRef.tileBorder
            Flickable {
                id: txScroll
                anchors.fill: parent
                anchors.margins: 10
                contentWidth: width
                contentHeight: txText.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                interactive: contentHeight > height
                Text {
                    id: txText
                    width: parent.width
                    text: barRef.txTranscript !== "" ? barRef.txTranscript
                                                     : (txPop.recording ? "Listening\u2026 live transcript will appear here."
                                                     : (txPop.busy ? "Working\u2026" : "The transcript appears here after you stop recording."))
                    color: barRef.txTranscript !== "" ? palRef.fg : palRef.fg3
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam)
                    font.pixelSize: 12
                    onImplicitHeightChanged: {
                        if (txPop.recording && txScroll.contentHeight > txScroll.height)
                            txScroll.contentY = txScroll.contentHeight - txScroll.height;
                    }
                }
            }
        }

        Item {
            width: parent.width
            height: 26
            Text {
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                text: "Summary"
                color: palRef.fg2
                font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }
            Row {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: 6
                Rectangle {
                    visible: barRef.txTranscript !== ""
                    width: 92; height: 24; radius: 8
                    color: summarizeMa.pressed ? palRef.btnHover : palRef.tile
                    border.width: 1
                    border.color: palRef.tileBorder
                    opacity: barRef.txSummaryAvailable && !txPop.busy && !txPop.recording ? 1 : 0.4
                    Text {
                        anchors.centerIn: parent
                        text: barRef.txSummary !== "" ? "Regenerate" : "Summarize"
                        color: palRef.fg
                        font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }
                    MouseArea {
                        id: summarizeMa
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        enabled: barRef.txSummaryAvailable && !txPop.busy && !txPop.recording
                        onClicked: barRef.txSummarize()
                    }
                }
                Rectangle {
                    visible: barRef.txTranscript !== ""
                    width: 62; height: 24; radius: 8
                    color: copyMa.pressed ? palRef.btnHover : palRef.tile
                    border.width: 1
                    border.color: palRef.tileBorder
                    Text {
                        anchors.centerIn: parent
                        text: "Copy"
                        color: palRef.fg
                        font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam)
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }
                    MouseArea {
                        id: copyMa
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: barRef.txCopy()
                    }
                }
            }
        }

        Rectangle {
            visible: barRef.txSummary !== ""
            width: parent.width
            height: Math.max(58, txSummaryText.implicitHeight + 20)
            radius: 12
            color: Qt.rgba(Qt.color(palRef.accent).r, Qt.color(palRef.accent).g, Qt.color(palRef.accent).b, 0.10)
            border.width: 1
            border.color: Qt.rgba(Qt.color(palRef.accent).r, Qt.color(palRef.accent).g, Qt.color(palRef.accent).b, 0.24)
            Text {
                id: txSummaryText
                x: 10; y: 10
                width: parent.width - 20
                text: barRef.txSummary
                color: palRef.fg
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                font.family: barRef.fontForWeight(Font.Normal, palRef.fam)
                font.pixelSize: 12
            }
        }

        Text {
            visible: barRef.txFile !== ""
            width: parent.width
            text: "Saved to " + barRef.txFile
            elide: Text.ElideMiddle
            color: palRef.fg3
            font.family: barRef.fontForWeight(Font.Normal, palRef.fam)
            font.pixelSize: 10
        }
    }
}
