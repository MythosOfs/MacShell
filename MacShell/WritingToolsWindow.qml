import QtQuick
import Quickshell
import Quickshell.Wayland
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts

// Lazy-loaded PanelWindow for WritingTools.qml (keeps PanelWindow out of eager parse
// so WritingTools.qml can load cleanly under headless `qs -p` offscreen).
PanelWindow {
    id: wtWin
    property var wt: null

    readonly property var _wtFallback: ({
        bar: null,
        dark: true,
        accent: "#0A84FF",
        fam: "Open Runde",
        reduceMotion: false,
        fg: "#FFFFFF",
        fg2: Qt.rgba(1, 1, 1, 0.62),
        fg3: Qt.rgba(1, 1, 1, 0.38),
        sep: Qt.rgba(1, 1, 1, 0.14),
        tile: Qt.rgba(1, 1, 1, 0.10),
        hoverC: Qt.rgba(1, 1, 1, 0.18),
        modes: [],
        open: false,
        openScreen: null,
        mode: "concise",
        instruction: "",
        errorText: "",
        statusText: "",
        selectionSource: "",
        sourceText: "",
        busy: false,
        showDiff: false,
        hasResult: false,
        richPreview: false,
        previewPlain: "",
        previewHtml: "",
        instrFocusRequest: 0
    })
    readonly property var root: wt ? wt : _wtFallback

    visible: root.open
    screen: root.openScreen
    anchors { top: true; bottom: true; left: true; right: true }
    exclusionMode: ExclusionMode.Ignore
    color: "transparent"
    WlrLayershell.namespace: "macwriting"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

    contentItem.opacity: glass.ready ? 1 : 0

    Shortcut { sequence: "Escape"; onActivated: if (wtWin.wt) root.closePanel() }

    Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.22) }
    MouseArea { anchors.fill: parent; onClicked: if (wtWin.wt) root.closePanel() }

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
                            textFormat: Text.PlainText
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
                            textFormat: Text.PlainText
                            text: I18n.tr("Writing Tools")
                            color: root.fg
                            font.family: Fonts.forWeight(Font.DemiBold, root.fam)
                            font.weight: Font.DemiBold
                            font.pixelSize: 16
                        }
                        Text {
                            textFormat: Text.PlainText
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
                            textFormat: Text.PlainText
                            text: "\u00d7"
                            color: closeMa.containsMouse ? "#FFFFFF" : root.fg2
                            font.pixelSize: 16
                        }
                        MouseArea {
                            id: closeMa
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (wtWin.wt) root.closePanel()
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
                                textFormat: Text.PlainText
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
                                onClicked: if (wtWin.wt) root.applyMode(modelData.id)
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
                            onTextChanged: if (wtWin.wt && wtWin.wt.instruction !== text) wtWin.wt.instruction = text
                            Keys.onReturnPressed: if (wtWin.wt) root.startRewrite()
                            Keys.onEnterPressed: if (wtWin.wt) root.startRewrite()
                            // instrField lives in the lazy-loaded window and is not visible to root
                            // functions: focus from inside this scope when asked.
                            Connections {
                                target: wtWin.wt
                                function onInstrFocusRequestChanged() {
                                    if (root.open && root.mode === "custom") instrField.forceActiveFocus();
                                }
                            }
                            Connections {
                                target: wtWin
                                function onWtChanged() {
                                    if (root.instrFocusRequest > 0 && root.open && root.mode === "custom") instrField.forceActiveFocus();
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
                            textFormat: Text.PlainText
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
                        onClicked: if (wtWin.wt) root.startRewrite()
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
                        textFormat: Text.PlainText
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
                                    textFormat: Text.PlainText
                                    text: modelData.label
                                    color: selected ? root.fg : root.fg3
                                    font.family: Fonts.forWeight(Font.Medium, root.fam)
                                    font.pixelSize: 11
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (wtWin.wt) wtWin.wt.showDiff = modelData.id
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
                    textFormat: Text.PlainText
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
                            textFormat: Text.PlainText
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
                        onClicked: if (wtWin.wt) root.closePanel()
                    }
                    WtButton {
                        label: I18n.tr("Kopieren")
                        enabled: root.hasResult
                        onClicked: if (wtWin.wt) root.copyResult()
                    }
                    WtButton {
                        label: I18n.tr("Ersetzen")
                        primary: true
                        enabled: root.hasResult
                        onClicked: if (wtWin.wt) root.replaceResult()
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
        color: !btn.enabled ? (wtWin.root.dark ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.04))
                            : primary ? wtWin.root.accent
                            : (btnMa.containsMouse ? wtWin.root.hoverC : wtWin.root.tile)
        border.width: primary ? 0 : 1
        border.color: wtWin.root.sep
        opacity: btn.enabled ? 1 : 0.55
        Behavior on color { ColorAnimation { duration: wtWin.root.reduceMotion ? 0 : 120 } }
        Text {
            id: btnText
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: btn.label
            color: btn.primary ? "#FFFFFF" : wtWin.root.fg
            font.family: Fonts.forWeight(btn.primary ? Font.DemiBold : Font.Medium, wtWin.root.fam)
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
