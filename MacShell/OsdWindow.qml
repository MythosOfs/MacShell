import QtQuick
import Quickshell
import Quickshell.Wayland
import "shared/I18n.js" as I18n
import "OsdKinds.js" as OsdKinds

// Volume / brightness popup in its own Overlay layer (namespace "macosd"), loaded by MacBarScreen.qml while it is in use.
// The bar is on the Top layer, which sits UNDER fullscreen windows, so an OSD drawn inside it was hidden by them. Only
// the Overlay layer shows above a fullscreen window, and the bar itself must not go there, hence a window of its own.
// Hyprland: `layerrule = noanim, macosd` keeps its fade clean.
PanelWindow {
    id: osdWin
    property var barRef: null
    property var uiRef: null
    property var palRef: null       // the bar palette (MacBar pal)
    property var barWinRef: null
    readonly property bool shown: uiRef.toastScreen && (barRef.osdVisible || levelOsd.opacity > 0)
    property bool countedPop: false
    function syncPopCount() {
        if (shown && !countedPop) { countedPop = true; barRef.popCount += 1; }
        else if (!shown && countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
    }
    visible: shown
    onShownChanged: syncPopCount()     // keeps the window-geometry poller running while it is up
    Component.onCompleted: syncPopCount()
    Component.onDestruction: if (countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
    anchors { left: true; right: true; top: true; bottom: true }
    color: "transparent"
    exclusionMode: ExclusionMode.Ignore
    mask: Region { }                                       // never takes input: clicks go straight through

    WlrLayershell.namespace: "macosd"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

    Item {
        id: osdRoot
        anchors.fill: parent

        Loader {
            id: osdBackdrop
            active: barRef.backdropLoaded
            sourceComponent: Backdrop { barRef: osdWin.barRef; uiRef: osdWin.uiRef; winRef: osdWin.barWinRef }
            onLoaded: { var it = barRef.loaderItem(osdBackdrop); it.regionOnly = true;
                        it.hostShown = Qt.binding(function () { return osdWin.visible; });
                        it.needed = Qt.binding(function () { return osdWin.visible; });
                        it.region = Qt.binding(function () { return Qt.rect(levelOsd.x - 96, levelOsd.y - 96, levelOsd.width + 192, levelOsd.height + 192); }); }
        }

        Item {
            id: levelOsd
            z: 1000
            // copy / caps / input / micmute: a smaller capsule sized to its label, concentric padding (glyph inset = vertical inset)
            readonly property bool copy: !OsdKinds.isLevel(barRef.osdKind)
            width: copy ? copyRow.implicitWidth + 2 * 16 + 4 : 256; height: copy ? 48 : 67
            // notifications and the right-aligned panels use the same corner: the capsule stands to their left while one is up
            property real aside: uiRef.toastsShown || ["notif", "cc", "cal"].indexOf(uiRef.pop) >= 0 ? 380 * Math.max(1, barRef.barPopupScale) : 0
            Behavior on aside { enabled: levelOsd.visible; NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
            x: Math.max(8, osdRoot.width - width - 22 - aside)
            y: barRef.barH + 14
            visible: uiRef.toastScreen && opacity > 0
            opacity: barRef.osdVisible ? 1 : 0
            scale: barRef.osdVisible ? 1 : 0.94
            transformOrigin: Item.TopRight
            Behavior on opacity { NumberAnimation { duration: 160 } }
            Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
            LGlass {
                barCtx: barRef
                anchors.fill: parent
                backdrop: barRef.loaderItem(osdBackdrop)
                shaderUrl: barRef.glassShaderUrl
                liquid: barRef.liquidActive
                dark: barRef.effDark
                bx: levelOsd.x; by: levelOsd.y
                cornerR: height / 2
                tint: barRef.glassOpacity
                thickness: 22
                strength: 0.8 * barRef.glassLiquid
                rim: barRef.glassRim
                grain: barRef.glassGrain
                blur: barRef.glassBlur
                debug: barRef.glassDebug
                onShaderError: barRef.glassState = "failed"
                rimTint: 1
                ringW: 1.4
                shadowAmt: 0        // no outer drop shadow
                flatInner: 1        // no darker inner edge shading
            }
            // Light mode: frosted white under the dark glyphs, as the glass adds no light veil (keeps them readable over a dark wallpaper)
            Rectangle {
                anchors.fill: parent
                radius: height / 2
                visible: !barRef.effDark
                color: Qt.rgba(1, 1, 1, barRef.reduceTransparency ? 0.9 : Math.min(0.85, Math.max(0.56, 0.6 * barRef.glassIntensity)))
            }
            MenuBorder {
                z: 2
                anchors.fill: parent
                cornerR: height / 2
                dark: barRef.effDark
                tint: barRef.menuBorderColor
                outline: false      // no dark hairline around the capsule
            }
            Glyph {
                visible: !levelOsd.copy
                x: 20; anchors.verticalCenter: parent.verticalCenter
                width: 24; height: 24
                kind: OsdKinds.glyph(barRef.osdKind)
                level: barRef.osdKind !== "volume" ? 3 : ((barRef.muted || barRef.osdValue <= 0.001) ? 0 : (barRef.osdValue < 0.34 ? 1 : (barRef.osdValue < 0.67 ? 2 : 3)))
                color: barRef.effDark ? "white" : "#1D1D1F"     // follows the glass tint: white on dark glass, dark on light glass
            }
            // segmented level bar: bright segments are filled, the rest are dim
            Row {
                id: osdBar
                visible: !levelOsd.copy
                x: 62; anchors.verticalCenter: parent.verticalCenter
                readonly property int n: 22
                readonly property real segW: (levelOsd.width - 62 - 24 - (n - 1) * 3) / n
                spacing: 3
                Repeater {
                    model: osdBar.n
                    Rectangle {
                        required property int index
                        width: osdBar.segW; height: 4; radius: 2
                        color: barRef.effDark ? "white" : "#1D1D1F"
                        // partial last segment fades proportionally
                        opacity: Math.max(0.28, Math.min(1, barRef.osdValue * osdBar.n - index) * 0.95)
                        Behavior on opacity { NumberAnimation { duration: 90 } }
                    }
                }
            }
            Row {
                id: copyRow
                visible: levelOsd.copy
                x: 16; anchors.verticalCenter: parent.verticalCenter
                spacing: 9
                Glyph {
                    visible: barRef.osdKind !== "input"
                    anchors.verticalCenter: parent.verticalCenter
                    width: 20; height: 20
                    kind: OsdKinds.glyph(barRef.osdKind) || "clipboard"
                    flag: OsdKinds.glyphFlag(barRef.osdKind, barRef.osdValue)
                    color: palRef.fg
                }
                // input source: the layout's code in a small rounded badge (macOS input-menu style), then its name
                Rectangle {
                    visible: barRef.osdKind === "input"
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(26, inputCode.implicitWidth + 10); height: 20; radius: 5
                    color: "transparent"
                    border.width: 1.5; border.color: palRef.fg
                    Text {
                        id: inputCode
                        anchors.centerIn: parent
                        textFormat: Text.PlainText
                        text: barRef.keyboardLayout
                        color: palRef.fg
                        font.family: barRef.fontForWeight(Font.Bold, palRef.fam); font.pixelSize: 11; font.weight: Font.Bold
                    }
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: I18n.tr(OsdKinds.label(barRef.osdKind, barRef.osdValue, barRef.osdText))
                    color: palRef.fg
                    font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 14; font.weight: Font.DemiBold
                }
            }
        }
    }
}
