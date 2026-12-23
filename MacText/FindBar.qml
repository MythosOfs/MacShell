import QtQuick
import "i18n.js" as I18n
import "shared"

Item {
    id: fb

    property var pal: ({})
    property string fontFamily: "Open Runde"
    property bool dark: true
    property bool glassOk: true
    property url shaderUrl: ""
    property bool replaceMode: false
    property alias query: queryInput.text
    property alias replacement: replaceInput.text
    property bool caseSensitive: false
    property bool wholeWord: false
    property bool regex: false
    property string matchLabel: "0/0"
    property string regexError: ""

    signal queryEdited(string text)
    signal replacementEdited(string text)
    signal caseToggled()
    signal wordToggled()
    signal regexToggled()
    signal nextRequested()
    signal prevRequested()
    signal replaceOneRequested()
    signal replaceAllRequested()
    signal closeRequested()
    signal glassFailed()

    width: 620
    height: replaceMode ? 92 : 48

    function focusQuery() {
        queryInput.forceActiveFocus();
        queryInput.selectAll();
    }

    GlassSlab {
        anchors.fill: parent
        cornerR: 14
        baseColor: fb.pal.glassBase
        dark: fb.dark
        glass: fb.glassOk
        shaderUrl: fb.shaderUrl
        liquid: 1.0
        rim: 0.45
        grain: 0.03
        tint: 0.42
        onFailed: fb.glassFailed()
    }

    component OptionChip: Rectangle {
        id: chip
        property string label: ""
        property bool active: false
        signal clicked()
        width: 30
        height: 28
        radius: 10
        color: chip.active ? fb.pal.accent : (chipMa.containsMouse ? fb.pal.hover : fb.pal.field)
        border.width: 1
        border.color: chip.active ? fb.pal.accent : fb.pal.border
        Text {
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: chip.label
            color: chip.active ? fb.pal.onAccent : fb.pal.text2
            font.family: fb.fontFamily
            font.pixelSize: 12
            font.weight: chip.active ? Font.DemiBold : Font.Normal
        }
        MouseArea {
            id: chipMa
            anchors.fill: parent
            hoverEnabled: true
            onClicked: chip.clicked()
        }
    }

    component BarButton: Rectangle {
        id: bb
        property string label: ""
        property bool primary: false
        signal clicked()
        width: Math.max(28, lbl.implicitWidth + 18)
        height: 28
        radius: 10
        color: bb.primary ? (bbMa.pressed ? Qt.darker(fb.pal.accent, 1.15) : fb.pal.accent)
                          : (bbMa.pressed ? fb.pal.buttonPressed : (bbMa.containsMouse ? fb.pal.hover : fb.pal.button))
        border.width: bb.primary ? 0 : 1
        border.color: fb.pal.border
        Text {
            id: lbl
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: bb.label
            color: bb.primary ? fb.pal.onAccent : fb.pal.text
            font.family: fb.fontFamily
            font.pixelSize: 12
        }
        MouseArea {
            id: bbMa
            anchors.fill: parent
            hoverEnabled: true
            onClicked: bb.clicked()
        }
    }

    Item {
        id: searchRow
        x: 14
        y: 10
        width: parent.width - 28
        height: 28

        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: "⌕"
            color: fb.pal.text3
            font.pixelSize: 17
            font.family: fb.fontFamily
        }

        Rectangle {
            id: queryBox
            x: 24
            anchors.verticalCenter: parent.verticalCenter
            width: 190
            height: 28
            radius: 10
            color: fb.pal.field
            border.width: 1
            border.color: queryInput.activeFocus ? fb.pal.accent : fb.pal.border

            TextInput {
                id: queryInput
                anchors.fill: parent
                leftPadding: 10
                rightPadding: 8
                verticalAlignment: TextInput.AlignVCenter
                clip: true
                selectByMouse: true
                color: fb.pal.text
                selectionColor: fb.pal.accent
                selectedTextColor: fb.pal.onAccent
                font.family: fb.fontFamily
                font.pixelSize: 13
                onTextEdited: fb.queryEdited(text)
                Keys.onPressed: function (event) {
                    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                        if (event.modifiers & Qt.ShiftModifier) fb.prevRequested();
                        else fb.nextRequested();
                        event.accepted = true;
                    } else if (event.key === Qt.Key_Escape) {
                        fb.closeRequested();
                        event.accepted = true;
                    }
                }
            }
            Text {
                anchors.left: parent.left
                anchors.leftMargin: 10
                anchors.verticalCenter: parent.verticalCenter
                visible: queryInput.text === ""
                textFormat: Text.PlainText
                text: I18n.tr("Find")
                color: fb.pal.text3
                font.family: fb.fontFamily
                font.pixelSize: 13
            }
        }

        Row {
            x: queryBox.x + queryBox.width + 8
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            OptionChip { label: "Aa"; active: fb.caseSensitive; onClicked: fb.caseToggled() }
            OptionChip { label: "W"; active: fb.wholeWord; onClicked: fb.wordToggled() }
            OptionChip { label: ".*"; active: fb.regex; onClicked: fb.regexToggled() }
        }

        Text {
            x: queryBox.x + queryBox.width + 118
            anchors.verticalCenter: parent.verticalCenter
            width: 66
            horizontalAlignment: Text.AlignRight
            textFormat: Text.PlainText
            text: fb.regexError !== "" ? I18n.tr("Invalid") : fb.matchLabel
            color: fb.regexError !== "" ? fb.pal.danger : fb.pal.text2
            font.family: "monospace"
            font.pixelSize: 12
            elide: Text.ElideLeft
        }

        Row {
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: 4
            BarButton { label: "‹"; onClicked: fb.prevRequested() }
            BarButton { label: "›"; onClicked: fb.nextRequested() }
            BarButton { label: "×"; onClicked: fb.closeRequested() }
        }
    }

    Item {
        visible: fb.replaceMode
        x: 14
        y: 50
        width: parent.width - 28
        height: 28

        Rectangle {
            id: replaceBox
            width: 300
            height: 28
            radius: 10
            color: fb.pal.field
            border.width: 1
            border.color: replaceInput.activeFocus ? fb.pal.accent : fb.pal.border
            TextInput {
                id: replaceInput
                anchors.fill: parent
                leftPadding: 10
                rightPadding: 8
                verticalAlignment: TextInput.AlignVCenter
                clip: true
                selectByMouse: true
                color: fb.pal.text
                selectionColor: fb.pal.accent
                selectedTextColor: fb.pal.onAccent
                font.family: fb.fontFamily
                font.pixelSize: 13
                onTextEdited: fb.replacementEdited(text)
                Keys.onPressed: function (event) {
                    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                        fb.replaceOneRequested();
                        event.accepted = true;
                    } else if (event.key === Qt.Key_Escape) {
                        fb.closeRequested();
                        event.accepted = true;
                    }
                }
            }
            Text {
                anchors.left: parent.left
                anchors.leftMargin: 10
                anchors.verticalCenter: parent.verticalCenter
                visible: replaceInput.text === ""
                textFormat: Text.PlainText
                text: I18n.tr("Replace with")
                color: fb.pal.text3
                font.family: fb.fontFamily
                font.pixelSize: 13
            }
        }

        Row {
            x: replaceBox.width + 8
            spacing: 6
            BarButton { label: I18n.tr("Replace"); onClicked: fb.replaceOneRequested() }
            BarButton { label: I18n.tr("Replace All"); primary: true; onClicked: fb.replaceAllRequested() }
        }
    }
}
