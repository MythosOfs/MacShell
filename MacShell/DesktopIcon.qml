// DesktopIcon — one file / folder / app on the desktop. Purely visual: all mouse handling lives in Desktop.qml.
//
// Selected look: a frosted, translucent grey rounded square behind the icon with a light rim (no accent colour).
import QtQuick
import QtQuick.Effects
import Quickshell

Item {
    id: ic

    property var item: null              // { name, path, isDir, isApp, kind }
    property string iconUrl: ""          // resolved icon image
    property string fam: "Open Runde"
    property int iconSize: 48
    property bool selected: false
    property bool dropTarget: false      // another icon is being dragged over this one
    property bool dragging: false
    property string emoji: ""            // emoji shown on a folder ("" = none)
    property bool lightMode: false       // light appearance: the name gets a dark pill, white text vanishes on bright wallpapers
    readonly property bool iconFailed: iconUrl === "" || img.status === Image.Error
    readonly property string fallbackGlyph: item === null ? "text-x-generic" : (item.isDir ? "folder" : (item.isApp ? "application-x-executable" : (item.kind === "Image" ? "image-x-generic" : "text-x-generic")))

    readonly property int pad: 10
    readonly property int boxSize: iconSize + 2 * pad
    // pictures (screenshots) are shown as a short landscape thumbnail instead of a square one
    readonly property bool isPicture: item !== null && item.kind === "Image"
    readonly property int iconH: isPicture ? Math.round(iconSize * 0.6) : iconSize
    readonly property int boxH: iconH + 2 * pad

    opacity: dragging ? 0.82 : 1.0

    // ── selection / drop highlight ──
    Item {
        id: box
        anchors.horizontalCenter: parent.horizontalCenter
        y: 0
        width: ic.boxSize; height: ic.boxH
        opacity: (ic.selected || ic.dropTarget) ? 1 : 0

        // soft dark hairline just outside the rim, so the highlight stays readable on bright wallpapers
        Rectangle {
            anchors.fill: parent; anchors.margins: -1
            radius: 19
            color: "transparent"
            border.width: 1
            border.color: Qt.rgba(0, 0, 0, 0.16)
        }
        // frosted grey body
        Rectangle {
            anchors.fill: parent
            radius: 18
            color: ic.selected ? Qt.rgba(0.80, 0.82, 0.82, 0.32) : Qt.rgba(0.80, 0.82, 0.82, 0.22)
            border.width: 1.5
            border.color: Qt.rgba(1, 1, 1, ic.selected ? 0.42 : 0.30)
            gradient: Gradient {
                GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, 0.07) }
                GradientStop { position: 1.0; color: Qt.rgba(1, 1, 1, 0.00) }
            }
        }
    }

    // ── Desktop Stack layered back-cards + count badge ──
    readonly property bool isStack: item !== null && item.isStack === true
    Rectangle {
        visible: ic.isStack
        anchors.horizontalCenter: parent.horizontalCenter
        y: ic.pad - 4
        width: ic.iconSize * 0.84; height: ic.iconH * 0.84; radius: 7
        rotation: -5
        color: Qt.rgba(1, 1, 1, 0.22); border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.35)
    }
    Rectangle {
        visible: ic.isStack
        anchors.horizontalCenter: parent.horizontalCenter
        y: ic.pad - 2
        width: ic.iconSize * 0.90; height: ic.iconH * 0.90; radius: 7
        rotation: 4
        color: Qt.rgba(1, 1, 1, 0.16); border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.30)
    }

    // ── the icon itself: app icon, folder, image thumbnail or a plain document ──
    Image {
        id: img
        anchors.horizontalCenter: parent.horizontalCenter
        y: ic.pad
        width: ic.iconSize; height: ic.iconH
        asynchronous: true; cache: true; smooth: true; mipmap: true
        fillMode: ic.item && ic.item.kind === "Image" ? Image.PreserveAspectCrop : Image.PreserveAspectFit
        sourceSize: Qt.size(ic.iconSize * 2, ic.iconSize * 2)
        source: ic.iconUrl
    }
    // a generic icon while the real one is missing or broken
    Image {
        objectName: "fallbackIcon"
        anchors.fill: img
        asynchronous: true; smooth: true; mipmap: true
        fillMode: Image.PreserveAspectFit
        sourceSize: img.sourceSize
        source: ic.iconFailed ? Quickshell.iconPath(String(ic.fallbackGlyph).replace(/[^A-Za-z0-9_-]/g, "_"), "application-x-executable") : ""
    }
    Rectangle {
        visible: ic.isStack && (ic.item.stackCount || 0) > 1
        x: img.x + img.width - width + 4; y: img.y - 4
        height: 17; width: Math.max(17, stackBadgeTxt.implicitWidth + 8); radius: 8.5
        color: Qt.rgba(0.12, 0.12, 0.14, 0.86); border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.32)
        Text {
            id: stackBadgeTxt; anchors.centerIn: parent
            textFormat: Text.PlainText
            text: ic.isStack ? String(ic.item.stackCount || "") : ""
            color: "#FFFFFF"; font.pixelSize: 10; font.weight: Font.Bold
        }
    }

    // ── emoji set on a folder: drawn on the folder's body ──
    Text {
        visible: ic.emoji !== ""
        anchors.horizontalCenter: img.horizontalCenter
        y: ic.pad + Math.round(ic.iconH * 0.34)
        textFormat: Text.PlainText
        text: ic.emoji
        font.pixelSize: Math.round(ic.iconSize * 0.42)
        renderType: Text.QtRendering
    }

    // ── name ──
    Rectangle {
        visible: ic.lightMode && label.text !== ""
        anchors.horizontalCenter: label.horizontalCenter
        y: label.y - 1
        width: label.contentWidth + 10; height: label.contentHeight + 2
        radius: 6
        color: Qt.rgba(0, 0, 0, 0.6)
    }
    Text {
        id: label
        anchors.horizontalCenter: parent.horizontalCenter
        y: ic.boxH + 3
        width: parent.width - 8
        horizontalAlignment: Text.AlignHCenter
        maximumLineCount: 2; wrapMode: Text.Wrap; elide: Text.ElideRight
        textFormat: Text.PlainText
        text: ic.item ? (ic.item.isApp ? ic.item.name.replace(/\.desktop$/i, "") : ic.item.name) : ""
        color: "white"; font.family: ic.fam; font.pixelSize: 11
        layer.enabled: text !== ""
        layer.effect: MultiEffect {
            shadowEnabled: true
            shadowColor: "#000000"
            shadowBlur: 0.55
            shadowOpacity: 0.85
            shadowVerticalOffset: 1
        }
    }
}
