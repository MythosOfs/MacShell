import QtQuick

// The Dock's hover label (see DockGlassPanel.qml); MacDock loads it by URL while a label is shown.
DockGlassPanel {
    id: lp
    property var app: null
    property var cell: null
    property var backdropItem: null
    readonly property var entry: cell && !cell.isSep ? cell.modelData : null
    readonly property string title: !entry ? "" : ((entry.kind === "win" && entry.tl && entry.tl.title) ? entry.tl.title : entry.name)
    // a window cell names its window and, underneath, the app it belongs to
    readonly property string sub: (entry && entry.kind === "win" && entry.name && entry.name !== title) ? entry.name : ""
    readonly property real fs: Math.max(9, Math.round(13 * k))
    backdrop: backdropItem
    live: !!app && app.liquidActive && backdropItem !== null
    dark: !!app && app.darkMode
    k: app ? app.labelK : 1
    radius: Math.min(11.7 * k, bodyH / 2)
    tailW: 21 * k
    tailH: 5.8 * k
    tailTipR: 2.4 * k
    bodyH: sub !== "" ? 32 * k : 26 * k
    width: Math.ceil(Math.max(tt.width, st.visible ? st.width : 0)) + 2 * Math.round(12 * k)

    Text {
        id: tt
        textFormat: Text.PlainText
        text: lp.title
        width: Math.min(implicitWidth, Math.round(320 * lp.k))
        elide: Text.ElideRight
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.verticalCenter: parent.top
        anchors.verticalCenterOffset: lp.sub !== "" ? 9.2 * lp.k : lp.bodyH / 2 + 0.5 * lp.k
        color: lp.dark ? Qt.rgba(1, 1, 1, 0.92) : Qt.rgba(0, 0, 0, 0.86)
        font.pixelSize: lp.fs
        font.family: lp.app ? lp.app.fontForWeight(Font.Normal, lp.app.fontFamily) : ""
    }
    Text {
        id: st
        visible: lp.sub !== ""
        textFormat: Text.PlainText
        text: lp.sub
        width: Math.min(implicitWidth, Math.round(320 * lp.k))
        elide: Text.ElideRight
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.verticalCenter: parent.top
        anchors.verticalCenterOffset: 22.4 * lp.k
        color: lp.dark ? Qt.rgba(1, 1, 1, 0.60) : Qt.rgba(0, 0, 0, 0.58)
        font.pixelSize: Math.max(8, Math.round(10.2 * lp.k))
        font.family: lp.app ? lp.app.fontForWeight(Font.Normal, lp.app.fontFamily) : ""
    }
}
