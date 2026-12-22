import QtQuick

// PlayerBtn with a round hover highlight (or a solid disc), for the media pill and its popover.
PlayerBtn {
    id: btn
    property string label: ""
    property color disc: "transparent"
    readonly property bool hovered: hov.hovered
    Accessible.role: Accessible.Button
    Accessible.name: label
    HoverHandler { id: hov }
    MouseArea { z: -1; anchors.fill: parent; enabled: !btn.enabledBtn }     // a click on a disabled button ends here
    Rectangle {
        z: -1
        anchors.centerIn: parent
        width: Math.min(btn.width, btn.height); height: width; radius: width / 2
        color: btn.disc.a > 0 ? btn.disc : (btn.wd.dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.10))
        opacity: btn.disc.a > 0 ? (btn.hovered ? 0.86 : 1) : (btn.hovered && btn.enabledBtn ? 1 : 0)
        Behavior on opacity { NumberAnimation { duration: 120 } }
    }
}
