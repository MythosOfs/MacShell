import QtQuick
import "shared/I18n.js" as I18n

Item {
    id: txPop
    property var barRef: null
    property var uiRef: null
    property var palRef: null

    readonly property var _barFallback: ({ reduceTransparency: false })
    readonly property var _pal: palRef ? palRef : ({
        dark: true,
        fg: "#FFFFFF",
        fg2: Qt.rgba(1, 1, 1, 0.65),
        fg3: Qt.rgba(1, 1, 1, 0.40),
        tile: Qt.rgba(1, 1, 1, 0.08),
        tileBorder: Qt.rgba(1, 1, 1, 0.14),
        accent: "#0A84FF",
        btnHover: Qt.rgba(1, 1, 1, 0.16),
        fam: "Open Runde"
    })
    readonly property color _accentColor: Qt.color(_pal.accent)
    readonly property real _popupScale: (barRef && typeof barRef.barPopupScale === "number") ? barRef.barPopupScale : 1
    function _font(weight) {
        return (barRef && typeof barRef.fontForWeight === "function")
            ? barRef.fontForWeight(weight, _pal.fam)
            : _pal.fam;
    }

    readonly property bool recording: !!barRef && barRef.txState === "recording"
    readonly property bool busy: !!barRef && (barRef.txState === "transcribing" || barRef.txState === "summarizing")
    readonly property string statusText: !barRef ? ""
        : barRef.txState === "recording" ? I18n.tr("Recording")
        : barRef.txState === "transcribing" ? I18n.tr("Transcribing\u2026")
        : barRef.txState === "summarizing" ? I18n.tr("Summarizing\u2026")
        : String(barRef.txTranscript || "") !== "" ? I18n.tr("Ready") : I18n.tr("Idle")
    readonly property color tint: recording ? "#FF453A" : "#5E5CE6"
    function clockText(secs) {
        var total = Math.max(0, Math.floor(secs || 0));
        var m = Math.floor(total / 60), s = total % 60;
        return m + ":" + (s < 10 ? "0" : "") + s;
    }

    property real mx: 0
    readonly property bool latchOn: !!uiRef && uiRef.pop === "transcribe"
    onLatchOnChanged: {
        if (latchOn && uiRef) mx = uiRef.menuX || 0;
        if (barRef) barRef.txPopOpen = latchOn;
    }
    Component.onDestruction: if (barRef && latchOn) barRef.txPopOpen = false

    width: 396
    height: txCol.height + 28
    x: Math.max(6, Math.min((uiRef ? (uiRef.width || 0) : 1280) - width * _popupScale - 8, txPop.mx - width / 2))
    y: (barRef ? (barRef.barH || 28) : 28) + 6
    opacity: latchOn ? 1 : 0
    visible: opacity > 0
    scale: _popupScale * (latchOn ? 1 : 0.96)
    transformOrigin: Item.Top
    Behavior on opacity { NumberAnimation { duration: (barRef && barRef.reduceMotion) ? 0 : 110 } }
    Behavior on scale { NumberAnimation { duration: (barRef && barRef.reduceMotion) ? 0 : 140; easing.type: Easing.OutCubic } }

    LGlass {
        barCtx: barRef ? barRef : txPop._barFallback
        anchors.fill: parent
        backdrop: uiRef ? uiRef.glassSrc : null
        shaderUrl: barRef ? (barRef.glassShaderUrl || "") : ""
        liquid: !!(barRef && barRef.liquidActive)
        dark: barRef ? !!barRef.effDark : true
        bx: txPop.x; by: txPop.y
        cornerR: 22
        tint: barRef ? (barRef.glassOpacity || 0) : 0
        thickness: 22
        strength: 0.55 * (barRef ? (barRef.glassLiquid || 0) : 0)
        rim: barRef ? (barRef.glassRim || 0) : 0
        grain: barRef ? (barRef.glassGrain || 0) : 0
        blur: 42
        veil: barRef ? 1.3 * (barRef.glassIntensity || 0) : 0
        debug: !!(barRef && barRef.glassDebug)
        onShaderError: if (barRef) barRef.glassState = "failed"
        rimTint: 1
        ringW: 1.4
    }
    MenuBorder {
        z: 2
        anchors.fill: parent
        cornerR: 22
        dark: barRef ? !!barRef.effDark : true
        tint: (barRef && barRef.menuBorderColor) ? barRef.menuBorderColor : "#8A9AB5"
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
                textFormat: Text.PlainText
                text: I18n.tr("Live Transcription")
                color: txPop._pal.fg
                font.family: txPop._font(Font.DemiBold)
                font.pixelSize: 13
                font.weight: Font.DemiBold
            }

            Rectangle {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                height: 22; radius: 11
                width: txStatusRow.implicitWidth + 18
                color: txPop._pal.tile
                border.width: 1
                border.color: txPop._pal.tileBorder
                Row {
                    id: txStatusRow
                    anchors.centerIn: parent
                    spacing: 5
                    Rectangle {
                        width: 6; height: 6; radius: 3
                        anchors.verticalCenter: parent.verticalCenter
                        color: txPop.recording ? "#FF453A" : (txPop.busy ? "#5E5CE6" : txPop._pal.fg3)
                    }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: txPop.statusText
                        color: txPop._pal.fg2
                        font.family: txPop._font(Font.DemiBold)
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
                textFormat: Text.PlainText
                text: I18n.tr("Source")
                color: txPop._pal.fg2
                font.family: txPop._font(Font.DemiBold)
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
                        readonly property bool active: !!barRef && barRef.txSource === modelData.id
                        width: 108; height: 26; radius: 8
                        color: active ? txPop._pal.accent : txPop._pal.tile
                        border.width: 1
                        border.color: active ? "transparent" : txPop._pal.tileBorder
                        Text {
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: I18n.tr(modelData.label)
                            color: parent.active ? "white" : txPop._pal.fg
                            font.family: txPop._font(parent.active ? Font.DemiBold : Font.Normal)
                            font.pixelSize: 11
                            font.weight: parent.active ? Font.DemiBold : Font.Normal
                        }
                        MouseArea {
                            anchors.fill: parent
                            enabled: !txPop.recording
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (barRef) barRef.txSource = modelData.id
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
                textFormat: Text.PlainText
                text: I18n.tr("Mode")
                color: txPop._pal.fg2
                font.family: txPop._font(Font.DemiBold)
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
                        readonly property bool active: !!barRef && barRef.txMode === modelData.id
                        width: 108; height: 26; radius: 8
                        color: active ? txPop._pal.accent : txPop._pal.tile
                        border.width: 1
                        border.color: active ? "transparent" : txPop._pal.tileBorder
                        Text {
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: I18n.tr(modelData.label)
                            color: parent.active ? "white" : txPop._pal.fg
                            font.family: txPop._font(parent.active ? Font.DemiBold : Font.Normal)
                            font.pixelSize: 11
                            font.weight: parent.active ? Font.DemiBold : Font.Normal
                        }
                        MouseArea {
                            anchors.fill: parent
                            enabled: !txPop.recording
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (barRef) barRef.txMode = modelData.id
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
                textFormat: Text.PlainText
                text: I18n.tr("Language")
                color: txPop._pal.fg2
                font.family: txPop._font(Font.DemiBold)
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
                        readonly property bool active: !!barRef && barRef.txLanguage === modelData.id
                        width: 54; height: 26; radius: 8
                        color: active ? txPop._pal.accent : txPop._pal.tile
                        border.width: 1
                        border.color: active ? "transparent" : txPop._pal.tileBorder
                        Text {
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: I18n.tr(modelData.label)
                            color: parent.active ? "white" : txPop._pal.fg
                            font.family: txPop._font(parent.active ? Font.DemiBold : Font.Normal)
                            font.pixelSize: 11
                            font.weight: parent.active ? Font.DemiBold : Font.Normal
                        }
                        MouseArea {
                            anchors.fill: parent
                            enabled: !txPop.recording
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (barRef) barRef.txLanguage = modelData.id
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
                    textFormat: Text.PlainText
                    text: txPop.clockText(barRef ? barRef.txSecs : 0)
                    color: txPop._pal.fg
                    font.family: txPop._font(Font.DemiBold)
                    font.pixelSize: 26
                    font.weight: Font.DemiBold
                }
                Text {
                    textFormat: Text.PlainText
                    text: txPop.recording ? (barRef && barRef.txSource === "system" ? I18n.tr("System Audio") : I18n.tr("Microphone"))
                                         : (barRef && String(barRef.txTranscript || "") !== "" ? I18n.tr("Transcript saved") : I18n.tr("Ready when you are"))
                    color: txPop._pal.fg2
                    font.family: txPop._font(Font.Normal)
                    font.pixelSize: 11
                }
            }

            Rectangle {
                id: txMainBtn
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                width: 116; height: 38; radius: 19
                color: txPop.recording ? "#FF453A" : txPop._pal.accent
                opacity: (barRef && barRef.txAvailable) || txPop.recording ? 1 : 0.55
                scale: txMainMa.pressed ? 0.96 : 1
                Behavior on scale { NumberAnimation { duration: (barRef && barRef.reduceMotion) ? 0 : 110 } }
                Row {
                    anchors.centerIn: parent
                    spacing: 7
                    Rectangle {
                        width: 10; height: 10; radius: txPop.recording ? 2 : 5
                        anchors.verticalCenter: parent.verticalCenter
                        color: txPop.recording || txPop._pal.dark ? "white" : "#1D1D1F"
                    }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: txPop.recording ? I18n.tr("Stop") : I18n.tr("Record")
                        color: txPop.recording || txPop._pal.dark ? "white" : "#1D1D1F"
                        font.family: txPop._font(Font.DemiBold)
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                    }
                }
                MouseArea {
                    id: txMainMa
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    enabled: !txPop.busy && ((barRef && barRef.txAvailable) || txPop.recording)
                    onClicked: if (barRef) { if (txPop.recording) barRef.txStop(); else barRef.txStart(); }
                }
            }
        }

        Text {
            visible: !!barRef && String(barRef.txError || "") !== ""
            width: parent.width
            textFormat: Text.PlainText
            text: barRef ? String(barRef.txError || "") : ""
            wrapMode: Text.WordWrap
            color: "#FF453A"
            font.family: txPop._font(Font.Normal)
            font.pixelSize: 11
        }

        Rectangle {
            width: parent.width
            height: 92
            radius: 12
            color: txPop._pal.tile
            border.width: 1
            border.color: txPop._pal.tileBorder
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
                    text: txPop.visible
                          ? (barRef && String(barRef.txTranscript || "") !== "" ? String(barRef.txTranscript || "")
                             : (txPop.recording ? I18n.tr("Listening\u2026 live transcript will appear here.")
                             : (txPop.busy ? I18n.tr("Working\u2026") : I18n.tr("The transcript appears here after you stop recording."))))
                          : ""
                    color: (barRef && String(barRef.txTranscript || "") !== "") ? txPop._pal.fg : txPop._pal.fg3
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                    font.family: txPop._font(Font.Normal)
                    font.pixelSize: 12
                    onImplicitHeightChanged: {
                        if (txPop.visible && txPop.recording && txScroll.contentHeight > txScroll.height)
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
                textFormat: Text.PlainText
                text: I18n.tr("Summary")
                color: txPop._pal.fg2
                font.family: txPop._font(Font.DemiBold)
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }
            Row {
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: 6
                Rectangle {
                    visible: !!barRef && String(barRef.txTranscript || "") !== ""
                    width: 92; height: 24; radius: 8
                    color: summarizeMa.pressed ? txPop._pal.btnHover : txPop._pal.tile
                    border.width: 1
                    border.color: txPop._pal.tileBorder
                    opacity: (barRef && barRef.txSummaryAvailable) && !txPop.busy && !txPop.recording ? 1 : 0.4
                    Text {
                        anchors.centerIn: parent
                        textFormat: Text.PlainText
                        text: (barRef && String(barRef.txSummary || "") !== "") ? I18n.tr("Regenerate") : I18n.tr("Summarize")
                        color: txPop._pal.fg
                        font.family: txPop._font(Font.DemiBold)
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }
                    MouseArea {
                        id: summarizeMa
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        enabled: !!(barRef && barRef.txSummaryAvailable) && !txPop.busy && !txPop.recording
                        onClicked: if (barRef && typeof barRef.txSummarize === "function") barRef.txSummarize()
                    }
                }
                Rectangle {
                    visible: !!barRef && String(barRef.txTranscript || "") !== ""
                    width: 62; height: 24; radius: 8
                    color: copyMa.pressed ? txPop._pal.btnHover : txPop._pal.tile
                    border.width: 1
                    border.color: txPop._pal.tileBorder
                    Text {
                        anchors.centerIn: parent
                        textFormat: Text.PlainText
                        text: I18n.tr("Copy")
                        color: txPop._pal.fg
                        font.family: txPop._font(Font.DemiBold)
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }
                    MouseArea {
                        id: copyMa
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (barRef && typeof barRef.txCopy === "function") barRef.txCopy()
                    }
                }
            }
        }

        Rectangle {
            visible: !!barRef && String(barRef.txSummary || "") !== ""
            width: parent.width
            height: Math.max(58, txSummaryText.implicitHeight + 20)
            radius: 12
            color: Qt.rgba(txPop._accentColor.r, txPop._accentColor.g, txPop._accentColor.b, 0.10)
            border.width: 1
            border.color: Qt.rgba(txPop._accentColor.r, txPop._accentColor.g, txPop._accentColor.b, 0.24)
            Text {
                id: txSummaryText
                x: 10; y: 10
                width: parent.width - 20
                text: (txPop.visible && barRef) ? String(barRef.txSummary || "") : ""
                color: txPop._pal.fg
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                font.family: txPop._font(Font.Normal)
                font.pixelSize: 12
            }
        }

        Text {
            visible: !!barRef && String(barRef.txFile || "") !== ""
            width: parent.width
            textFormat: Text.PlainText
            text: barRef ? I18n.tr("Saved to %1").arg(String(barRef.txFile || "")) : ""
            elide: Text.ElideMiddle
            color: txPop._pal.fg3
            font.family: txPop._font(Font.Normal)
            font.pixelSize: 10
        }
    }
}
