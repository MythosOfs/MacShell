import QtQuick

// The live picture of a window in its Dock cell; MacDock loads it only for cells that show a window.
Item {
    id: th
    property var app: null
    property var hostUi: null
    property var cell: null
    property var dockHover: null
    property var pointer: null
    readonly property alias capture: sv
    // kept (almost) opaque while loading so the capture isn't paused by the renderer
    opacity: cell && cell.thumbReady ? 1 : 0.01

    Rectangle {      // soft drop shadow
        x: sv.x
        y: sv.y + 3
        width: sv.width
        height: sv.height
        radius: 5
        color: Qt.rgba(0, 0, 0, 0.32)
    }
    SafeCapture {
        id: sv
        anchors.centerIn: parent
        want: ((app.hub && !app.hub.windowCapture) || cell.closingWin || cell.leavingCell) ? null : cell.heldTl
        graceMs: 220        // strictly shorter than leaveMs + 30 (370 ms), so held is always null before cell is destroyed
        hold: app.previewHold || cell.closingWin || cell.leavingCell || (!!app.hub && app.hub.churn)
        healOnResize: false
        // live only while the pointer is on the Dock (where you look at them); otherwise one fresh
        // frame every 4 s (see the Timer's interval below) — live previews of every window were ~8% CPU at idle
        wantLive: !hostUi.tucked && !app.previewHold && !cell.closingWin && !cell.leavingCell && dockHover.hovered
        Timer {
            interval: 4000; repeat: true; triggeredOnStart: true
            running: !sv.wantLive && !hostUi.tucked && !app.previewHold && !cell.closingWin && sv.armed
            onTriggered: sv.snap()
        }
        readonly property real ar: (implicitWidth > 0 && implicitHeight > 0)
                                   ? implicitWidth / implicitHeight : 4 / 3
        width: Math.min(th.width, th.height * ar)
        height: width / ar
    }
    Rectangle {      // thin frame + pressed dimming
        anchors.fill: sv
        radius: 3
        color: pointer.pressed ? Qt.rgba(0, 0, 0, 0.3) : "transparent"
        border.width: 1
        border.color: app.dockDark ? Qt.rgba(1, 1, 1, 0.28) : Qt.rgba(0, 0, 0, 0.28)
    }
}
