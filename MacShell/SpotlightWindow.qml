import QtQuick
import Quickshell
import Quickshell.Wayland

// Spotlight in its own layer (namespace "macspot"), loaded by MacBarScreen.qml while it is in use.
PanelWindow {
    id: spotWin
    property var barRef: null
    property var uiRef: null
    property var palRef: null
    property var panelPalRef: null
    property var barWinRef: null
    readonly property var panel: barRef.loaderItem(spotUi)
    property bool countedPop: false
    function syncPopCount() {
        if (openish && !countedPop) { countedPop = true; barRef.popCount += 1; barRef.modalOpened(); }
        else if (!openish && countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
    }
    Component.onCompleted: syncPopCount()
    Component.onDestruction: if (countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
    // Mapped only while open (or fading out) and on the Overlay layer, so it shows above fullscreen windows: changing the
    // layer of an already-mapped surface is ignored by Hyprland, so it cannot just stay mapped on Top. The glass backdrop
    // below stays loaded while open and for overlayUnloadMs after closing (bdWarm), so quick reopens find it ready; after that
    // it is unloaded, so a hidden Spotlight keeps no backdrop copy (FBO + item tree) in its window. If the layer fade
    // looks off:  layerrule = noanim, macspot
    visible: barRef.spotlightEnabled && openish
    function spotItem() { var su = barRef.loaderItem(spotUi); return su ? su.spotItem : null; }
    readonly property bool openish: uiRef.pop === "spot" || (spotItem() !== null && spotItem().shown)
    onOpenishChanged: { syncPopCount(); if (!openish) glassGo = false; bdLinger = true; }     // keeps the window-geometry poller running while Spotlight is open
    // The windows behind Spotlight only start STREAMING once its open animation is over: starting every window capture
    // (a compositor round trip each) in the middle of the 220 ms pop was what made toggling Spotlight stutter. Until then the
    // backdrop shows the warm single captures (refreshed 4x a second), which is not visible in a half-transparent pop.
    property bool glassGo: false
    property bool bdLinger: false
    readonly property bool bdWarm: openish || bdLinger
    Timer { interval: barRef.overlayUnloadMs; running: !spotWin.openish && spotWin.bdLinger; onTriggered: spotWin.bdLinger = false }
    Timer { interval: 420; running: spotWin.openish && !spotWin.glassGo; onTriggered: spotWin.glassGo = true }
    mask: Region { item: spotWin.openish ? spotShell : spotNoInput }
    Item { id: spotNoInput; width: 0; height: 0 }
    // Auto contrast, live: while a panel (menu, Control Center, Spotlight) is open on this screen, the area around it is
    // re-measured, so opening / closing / switching apps behind it flips it light <-> dark. Windows opening or closing
    // trigger a measurement at once; otherwise it polls.
    readonly property var shellScreen: screen
    function panelRect() {
        if (uiRef.pop === "spot") { var s = spotWin.spotItem(); return s ? Qt.rect(shellScreen.x + s.x, shellScreen.y + s.y, s.width, s.height) : null; }
        var r = uiRef.glassRect;
        if (r.width <= 128) return null;
        return Qt.rect(shellScreen.x + r.x + 64, shellScreen.y + r.y + 64, r.width - 128, r.height - 128);
    }
    function measureLive() {
        if (!barRef.autoContrast || uiRef.pop === "" || !uiRef.toastScreen) return;
        var pr = panelRect();
        if (pr) barRef.measureAround(screen, pr, false);
    }
    Timer { interval: 700; repeat: true; running: barRef.autoContrast && uiRef.pop !== "" && uiRef.toastScreen; onTriggered: spotWin.measureLive() }
    Timer { id: liveKick; interval: 450; onTriggered: spotWin.measureLive() }
    Connections { target: barRef; function onGlassClientsChanged() { if (uiRef.pop !== "") liveKick.restart(); } }
    anchors { left: true; right: true; top: true; bottom: true }
    color: "transparent"
    exclusionMode: ExclusionMode.Ignore

    WlrLayershell.namespace: "macspot"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: uiRef.pop === "spot" ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

    Item {
        id: spotShell
        anchors.fill: parent

        Loader {
            id: spotBackdrop
            active: barRef.backdropLoaded && spotWin.bdWarm
            sourceComponent: Backdrop { barRef: spotWin.barRef; uiRef: spotWin.uiRef; winRef: spotWin.barWinRef }
            onLoaded: { var it = barRef.loaderItem(spotBackdrop); it.regionOnly = true;
                        it.hostShown = Qt.binding(function () { return spotWin.openish && !barRef.gaming; });
                        it.needed = Qt.binding(function () { return spotWin.openish; });
                        it.streamOk = Qt.binding(function () { return spotWin.glassGo; });
                        it.region = Qt.binding(function () { var s = spotWin.spotItem(); return s ? Qt.rect(s.x - 128, s.y - 128, s.width + 256, s.height + 256) : Qt.rect(0, 0, 0, 0); }); }
        }
        // auto contrast around Spotlight in-process from its own backdrop
        BarToneProbe {
            barRef: spotWin.barRef
            tex: (spotBackdrop.item as Backdrop) ? (spotBackdrop.item as Backdrop).texture : null
            probeScreen: spotWin.screen
            usable: spotWin.openish && !barRef.backdropDraining
        }

        // The Spotlight UI is built together with this window when it opens on this screen; MacBarScreen drops both 45 s after it
        // closed. `uiRef` reaches the search fields through MacBarScreen's spotPanel(), a no-op while the window is not loaded.
        Loader {
            id: spotUi
            anchors.fill: parent
            Component.onCompleted: spotUi.setSource(Qt.resolvedUrl("SpotlightPanel.qml"), { barCtx: barRef, uiCtx: uiRef, panelPalCtx: panelPalRef, palCtx: palRef, spotBackdropCtx: spotBackdrop, spotWinCtx: spotWin })
        }
    }
}
