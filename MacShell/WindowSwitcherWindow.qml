import QtQuick
import Quickshell
import Quickshell.Wayland

// ALT + TAB window switcher in its own layer (namespace "macswitch"), loaded by MacBarScreen.qml while it is in use.
PanelWindow {
    id: swWin
    property var barRef: null
    property var uiRef: null
    property var palRef: null       // the bar palette (MacBar pal)
    property var barWinRef: null
    readonly property var panel: barRef.loaderItem(swPanelL)
    readonly property bool shown: (barRef.swOpen && uiRef.toastScreen) || (!!panel && panel.opacity > 0)
    property bool countedPop: false
    function syncPopCount() {
        if (shown && !countedPop) { countedPop = true; barRef.popCount += 1; barRef.modalOpened(); }
        else if (!shown && countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
    }
    visible: shown
    onShownChanged: syncPopCount()     // keeps the window-geometry poller running while it is open
    Component.onCompleted: syncPopCount()
    Component.onDestruction: if (countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
    anchors { left: true; right: true; top: true; bottom: true }
    color: "transparent"
    exclusionMode: ExclusionMode.Ignore

    WlrLayershell.namespace: "macswitch"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: (barRef.swOpen && uiRef.toastScreen) ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

    Item {
        id: swRoot
        anchors.fill: parent
        focus: true

        // releasing ALT switches to the selected app; TAB / SHIFT+TAB / arrows cycle; ESC cancels
        Keys.onPressed: event => {
            if (event.key === Qt.Key_Tab || event.key === Qt.Key_Right) { barRef.swNext(1); event.accepted = true; }
            else if (event.key === Qt.Key_Backtab || event.key === Qt.Key_Left) { barRef.swNext(-1); event.accepted = true; }
            else if (event.key === Qt.Key_Escape) { barRef.swCancel(); event.accepted = true; }
            else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) { barRef.swCommit(); event.accepted = true; }
        }
        Keys.onReleased: event => {
            if (event.key === Qt.Key_Alt && !event.isAutoRepeat) { barRef.swCommit(); event.accepted = true; }
        }

        Loader {
            id: swBackdrop
            active: barRef.backdropLoaded
            sourceComponent: Backdrop { barRef: swWin.barRef; uiRef: swWin.uiRef; winRef: swWin.barWinRef }
            onLoaded: { var it = barRef.loaderItem(swBackdrop); it.regionOnly = true;
                        it.hostShown = Qt.binding(function () { return swWin.visible; });
                        it.needed = Qt.binding(function () { return swWin.visible; });
                        it.region = Qt.binding(function () { var p = swWin.panel; return p ? Qt.rect(p.x - 96, p.y - 96, p.width + 192, p.height + 192) : Qt.rect(0, 0, 0, 0); }); }
        }
        MouseArea { anchors.fill: parent; onPressed: barRef.swCommit() }      // a click anywhere switches to the selected app

        Loader {
            id: swPanelL
            Component.onCompleted: swPanelL.setSource(Qt.resolvedUrl("WindowSwitcherPanel.qml"), { barRef: barRef, uiRef: uiRef, palRef: palRef, swRootRef: swRoot, swBackdropRef: swBackdrop })
        }
    }
}
