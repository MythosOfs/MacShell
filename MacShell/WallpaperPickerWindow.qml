import QtQuick
import Quickshell
import Quickshell.Wayland
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl

// CTRL + ALT + W wallpaper picker in its own layer (namespace "macwall"), loaded by MacBarScreen.qml while it is in use.
// Its text and controls use the panel palette (MacBar panelPal): the picker sits on panel glass, so its colours follow the
// glass tint, not the top bar.
PanelWindow {
    id: wpWin
    property var barRef: null
    property var uiRef: null
    property var palRef: null       // the panel palette (MacBar panelPal)
    property var barWinRef: null
    readonly property bool shown: (barRef.wpOpen && uiRef.toastScreen) || wpPanel.opacity > 0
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

    WlrLayershell.namespace: "macwall"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: (barRef.wpOpen && uiRef.toastScreen) ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

    Item {
        id: wpRoot
        anchors.fill: parent
        focus: true
        Component.onCompleted: if (barRef.wpOpen) { wpGrid.currentIndex = 0; wpGrid.forceActiveFocus(); }
        Keys.onEscapePressed: event => { if (barRef.wpQuery !== "") barRef.wpQuery = ""; else barRef.wpOpen = false; event.accepted = true; }
        Connections {
            target: barRef
            function onWpOpenChanged() { if (barRef.wpOpen) { barRef.wpQuery = ""; wpGrid.currentIndex = 0; wpGrid.forceActiveFocus(); } }
            function onWpQueryChanged() {
                if (wpSearch.text !== barRef.wpQuery) wpSearch.text = barRef.wpQuery;
                wpGrid.currentIndex = 0;
                wpGrid.positionViewAtBeginning();
            }
        }

        Loader {
            id: wpBackdrop
            active: barRef.backdropLoaded
            sourceComponent: Backdrop { barRef: wpWin.barRef; uiRef: wpWin.uiRef; winRef: wpWin.barWinRef }
            onLoaded: { var it = barRef.loaderItem(wpBackdrop); it.regionOnly = true;
                        it.hostShown = Qt.binding(function () { return wpWin.visible; });
                        it.needed = Qt.binding(function () { return wpWin.visible; });
                        it.region = Qt.binding(function () { return Qt.rect(wpPanel.x - 96, wpPanel.y - 96, wpPanel.width + 192, wpPanel.height + 192); }); }
        }
        MouseArea { anchors.fill: parent; onPressed: barRef.wpOpen = false }      // click outside closes

        Item {
            id: wpPanel
            z: 10
            width: Math.min(980, wpRoot.width - 120)
            height: Math.min(640, wpRoot.height - 160)
            x: Math.round((wpRoot.width - width) / 2)
            y: Math.round((wpRoot.height - height) / 2)
            opacity: (barRef.wpOpen && uiRef.toastScreen) ? 1 : 0
            visible: opacity > 0
            scale: (barRef.wpOpen && uiRef.toastScreen) ? 1 : 0.96
            transformOrigin: Item.Center
            Behavior on opacity { NumberAnimation { duration: 120 } }
            Behavior on scale { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

            MouseArea { anchors.fill: parent }      // a click on the panel itself is not a click outside
            LGlass {
                barCtx: barRef
                anchors.fill: parent
                backdrop: barRef.loaderItem(wpBackdrop)
                shaderUrl: barRef.glassShaderUrl
                liquid: barRef.liquidActive
                dark: barRef.effDark
                bx: wpPanel.x; by: wpPanel.y
                cornerR: 28
                tint: barRef.glassOpacity
                thickness: 22
                strength: 0.75 * barRef.glassLiquid
                rim: barRef.glassRim
                grain: barRef.glassGrain
                blur: barRef.wpBlur
                debug: barRef.glassDebug
                onShaderError: barRef.glassState = "failed"
                rimTint: 1
                ringW: 1.4
            }
            // Light mode: the glass adds no light veil, so dark text would sit on the raw wallpaper. This frosted white layer
            // keeps #1D1D1F text above 4.5:1 even over a black wallpaper.
            Rectangle {
                id: veil
                anchors.fill: parent
                radius: 28
                visible: !barRef.effDark
                color: Qt.rgba(1, 1, 1, barRef.reduceTransparency ? 0.9 : Math.min(0.85, Math.max(0.56, 0.6 * barRef.glassIntensity)))
            }
            // Dark mode: the same strength in dark, for white text over a bright window
            Rectangle {
                anchors.fill: parent
                radius: 28
                visible: barRef.effDark
                color: Qt.rgba(0.11, 0.11, 0.13, veil.color.a)
            }
            MenuBorder {
                z: 2
                anchors.fill: parent
                cornerR: 28
                dark: barRef.effDark
                tint: barRef.menuBorderColor
            }

            // ── header: title, folder path, Choose… ──
            Item {
                id: wpHead
                x: 22; y: 14
                width: parent.width - 44; height: 34
                Text {
                    id: wpTitle
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: I18n.tr("Wallpapers")
                    color: palRef.fg
                    font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                }
                Rectangle {
                    id: wpChoose
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: 84; height: 30; radius: 10
                    color: wpChooseMa.containsMouse ? palRef.btnHover : palRef.btnOff
                    Text { anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Choose\u2026"); color: palRef.fg; font.family: barRef.fontForWeight(Font.Medium, palRef.fam); font.pixelSize: 12; font.weight: Font.Medium }
                    MouseArea { id: wpChooseMa; anchors.fill: parent; hoverEnabled: true; onClicked: barRef.wpPickFolder() }
                }
                Rectangle {
                    anchors.left: wpTitle.right; anchors.leftMargin: 18
                    anchors.right: wpChoose.left; anchors.rightMargin: 10
                    anchors.verticalCenter: parent.verticalCenter
                    height: 30; radius: 10
                    color: palRef.tile
                    border.width: 1
                    border.color: dirInput.activeFocus ? palRef.accent : palRef.tileBorder
                    TextInput {
                        id: dirInput
                        anchors.fill: parent
                        anchors.leftMargin: 10; anchors.rightMargin: 10
                        verticalAlignment: TextInput.AlignVCenter
                        clip: true
                        selectByMouse: true
                        color: palRef.fg
                        selectionColor: palRef.accent
                        font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12
                        text: barRef.wpDirEff
                        onAccepted: { barRef.wpSetDir(text); wpGrid.forceActiveFocus(); }
                        Connections { target: barRef; function onWpDirEffChanged() { dirInput.text = barRef.wpDirEff; } }
                    }
                }
            }
            // ── search + status ──
            Rectangle {
                id: wpSearchBox
                x: 22; y: 54
                width: Math.min(260, parent.width * 0.4); height: 28; radius: 10
                color: palRef.tile
                border.width: 1
                border.color: wpSearch.activeFocus ? palRef.accent : palRef.tileBorder
                Glyph { x: 9; anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; kind: "search"; color: palRef.fg2 }
                TextInput {
                    id: wpSearch
                    anchors.fill: parent
                    anchors.leftMargin: 30; anchors.rightMargin: 26
                    verticalAlignment: TextInput.AlignVCenter
                    clip: true
                    selectByMouse: true
                    color: palRef.fg
                    selectionColor: palRef.accent
                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12
                    onTextChanged: if (barRef.wpQuery !== text) barRef.wpQuery = text
                    Keys.onDownPressed: wpGrid.forceActiveFocus()
                    onAccepted: {
                        if (barRef.wpShown.length > 0) { barRef.wpApply(barRef.wpShown[Math.max(0, wpGrid.currentIndex)].path); barRef.wpOpen = false; }
                    }
                    Text {
                        visible: wpSearch.text === "" && !wpSearch.activeFocus
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: I18n.tr("Search")
                        color: palRef.fg2
                        font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12
                    }
                }
                Rectangle {
                    visible: barRef.wpQuery !== ""
                    anchors.right: parent.right; anchors.rightMargin: 6
                    anchors.verticalCenter: parent.verticalCenter
                    width: 16; height: 16; radius: 8
                    color: palRef.btnOff
                    Text { anchors.centerIn: parent; text: "\u00d7"; color: palRef.fg; font.family: Fonts.forWeight(Font.Normal, palRef.fam); font.pixelSize: 12 }
                    MouseArea { anchors.fill: parent; onClicked: { barRef.wpQuery = ""; wpGrid.forceActiveFocus(); } }
                }
            }
            Text {
                id: wpSub
                anchors.left: wpSearchBox.right; anchors.leftMargin: 14
                anchors.right: parent.right; anchors.rightMargin: 22
                y: 54; height: 28
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                textFormat: Text.PlainText
                text: barRef.wpStatus !== "" ? barRef.wpStatus
                      : ((barRef.wpShown.length === 1 ? I18n.tr("%1 image") : I18n.tr("%1 images")).arg(barRef.wpShown.length)
                         + ((barRef.wallpaperFavs || []).length > 0 ? "  \u00b7  " + I18n.tr("\u2605 first") : "")
                         + "  \u00b7  " + I18n.tr("Type to search, Enter apply, Space favourite"))
                color: palRef.fg2
                font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 11
            }

            // ── grid ──
            GridView {
                id: wpGrid
                x: 16; y: 94
                width: parent.width - 38; height: parent.height - 94 - 14
                clip: true
                readonly property int cols: Math.max(2, Math.floor(width / 210))
                cellWidth: Math.floor(width / cols)
                cellHeight: Math.round(cellWidth * 0.64)
                model: barRef.wpShown
                currentIndex: 0
                keyNavigationEnabled: true
                highlightMoveDuration: 0
                // favourites move to the front: the selection goes with its picture (a new model puts it on the first one)
                function toggleFav(path) {
                    var sel = barRef.wpShown[currentIndex];
                    barRef.wpToggleFav(path);
                    var i = sel ? barRef.wpShown.findIndex(f => f.path === sel.path) : -1;
                    if (i >= 0) currentIndex = i;
                }
                Keys.onPressed: event => {
                    var ok = currentIndex >= 0 && currentIndex < barRef.wpShown.length;
                    if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter) && ok) {
                        barRef.wpApply(barRef.wpShown[currentIndex].path); barRef.wpOpen = false; event.accepted = true;
                    } else if (event.key === Qt.Key_Space && ok) {
                        toggleFav(barRef.wpShown[currentIndex].path); event.accepted = true;
                    } else if (event.key === Qt.Key_Slash || (event.text.length === 1 && event.text > " " && event.text !== "\u007f"
                               && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)))) {
                        // typing anywhere starts a search
                        wpSearch.forceActiveFocus();
                        if (event.key !== Qt.Key_Slash) barRef.wpQuery += event.text;
                        wpSearch.cursorPosition = wpSearch.length;
                        event.accepted = true;
                    }
                }

                delegate: Item {
                    id: wc
                    required property int index
                    required property var modelData
                    width: wpGrid.cellWidth; height: wpGrid.cellHeight
                    readonly property bool sel: wpGrid.currentIndex === index
                    readonly property bool cur: modelData.video ? barRef.wallpaperVideo === modelData.path
                                                                : (barRef.wallpaperVideo === "" && barRef.wallpaperPath === modelData.path)
                    Item {
                        id: wcBox
                        anchors.fill: parent
                        anchors.margins: 5
                        Item {
                            anchors.fill: parent
                            // Lightweight rounded thumbnail: a single ShaderEffect samples the decoded image
                            // and discards the corners, instead of an offscreen layer + MultiEffect mask per tile.
                            Rectangle { anchors.fill: parent; radius: 12; color: palRef.btnOff }
                            Image {
                                id: wpTileImg
                                anchors.fill: parent
                                source: FileUrl.fromPath(wc.modelData.video ? wc.modelData.thumb : wc.modelData.path)
                                sourceSize.width: Math.max(1, Math.round(wcBox.width * Math.max(1, Screen.devicePixelRatio)))
                                fillMode: Image.PreserveAspectCrop
                                asynchronous: true
                                cache: false
                                smooth: true
                                // live: false only re-renders on scheduleUpdate(): trigger it when the async decode
                                // finishes, when the delegate recycles (source swap) and when the tile is resized.
                                onStatusChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                onSourceChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                onPaintedWidthChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                onPaintedHeightChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                onWidthChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                onHeightChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                Component.onCompleted: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                            }
                            // Qt 6 no longer supplies a texture for an invisible Image used as a ShaderEffect
                            // source, so the (visible) Image is rendered once into a hidden FBO. live: false keeps
                            // it to one pass per load: cheaper than the old layer + MultiEffect mask per tile.
                            ShaderEffectSource {
                                id: wpTileTex
                                sourceItem: wpTileImg
                                hideSource: true
                                live: false
                                smooth: true
                            }
                            ShaderEffect {
                                anchors.fill: parent
                                property variant source: wpTileTex
                                property vector2d itemSize: Qt.vector2d(width, height)
                                property real radius: 12
                                property real texAspect: width / Math.max(1, height)
                                fragmentShader: Qt.resolvedUrl("wpclip.frag.qsb")
                            }
                            Rectangle {
                                anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                                height: 26
                                topLeftRadius: 0; topRightRadius: 0; bottomLeftRadius: 12; bottomRightRadius: 12
                                color: Qt.rgba(0, 0, 0, 0.5)
                                opacity: (wc.sel || wcMa.containsMouse) ? 1 : 0
                                Behavior on opacity { NumberAnimation { duration: 120 } }
                                Text {
                                    anchors.fill: parent
                                    anchors.leftMargin: 10; anchors.rightMargin: 36
                                    verticalAlignment: Text.AlignVCenter
                                    elide: Text.ElideRight
                                    textFormat: Text.PlainText
                                    text: wc.modelData.name
                                    color: "white"
                                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 11
                                }
                            }
                            // animated wallpaper: its looping preview plays while hovered or selected
                            Loader {
                                anchors.fill: parent
                                active: wc.modelData.video && wc.modelData.preview !== "" && (wcMa.containsMouse || wc.sel) && barRef.wpOpen
                                sourceComponent: Item {
                                    anchors.fill: parent
                                    AnimatedImage {
                                        id: wpTilePreview
                                        anchors.fill: parent
                                        source: FileUrl.fromPath(wc.modelData.preview)
                                        sourceSize.width: Math.max(1, Math.round(wcBox.width * Math.max(1, Screen.devicePixelRatio)))
                                        fillMode: Image.PreserveAspectCrop
                                        asynchronous: true
                                        cache: false
                                        playing: true
                                    }
                                    // live while the picker is on screen because the preview animates; the Loader only exists
                                    // for the one hovered/selected tile, so this is at most one FBO at a time.
                                    ShaderEffectSource {
                                        id: wpTilePreviewTex
                                        sourceItem: wpTilePreview
                                        hideSource: true
                                        live: wpWin.visible
                                        smooth: true
                                    }
                                    ShaderEffect {
                                        anchors.fill: parent
                                        property variant source: wpTilePreviewTex
                                        property vector2d itemSize: Qt.vector2d(width, height)
                                        property real radius: 12
                                        property real texAspect: width / Math.max(1, height)
                                        fragmentShader: Qt.resolvedUrl("wpclip.frag.qsb")
                                    }
                                }
                            }
                            Rectangle {
                                visible: wc.modelData.video
                                x: 8; y: 8
                                width: wcBadge.implicitWidth + 14; height: 20; radius: 10
                                color: Qt.rgba(0, 0, 0, 0.5)
                                Text {
                                    id: wcBadge
                                    anchors.centerIn: parent
                                    textFormat: Text.PlainText
                                    text: I18n.tr("\u25B6  Animated")
                                    color: "white"
                                    font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 10; font.weight: Font.DemiBold
                                }
                            }
                        }
                        // selection / current-wallpaper ring
                        Rectangle {
                            anchors.fill: parent
                            radius: 12
                            color: "transparent"
                            border.width: wc.sel ? 3 : (wc.cur ? 2 : 0)
                            border.color: wc.sel ? palRef.accent : "white"
                        }
                        MouseArea {
                            id: wcMa
                            anchors.fill: parent
                            hoverEnabled: true
                            onPositionChanged: wpGrid.currentIndex = wc.index      // real mouse movement only, so the keyboard keeps control
                            onClicked: { barRef.wpApply(wc.modelData.path); barRef.wpOpen = false; }
                        }
                        // favourite star
                        Rectangle {
                            anchors.right: parent.right; anchors.top: parent.top
                            anchors.margins: 7
                            width: 26; height: 26; radius: 13
                            visible: wc.modelData.fav || wcMa.containsMouse || wcStarMa.containsMouse
                            color: Qt.rgba(0, 0, 0, wcStarMa.containsMouse ? 0.62 : 0.45)
                            Text {
                                anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: wc.modelData.fav ? "\u2605" : "\u2606"
                                color: wc.modelData.fav ? "#ffd60a" : "white"
                                font.family: Fonts.forWeight(Font.Normal, palRef.fam); font.pixelSize: 15
                            }
                            MouseArea {
                                id: wcStarMa
                                anchors.fill: parent
                                hoverEnabled: true
                                onClicked: wpGrid.toggleFav(wc.modelData.path)
                            }
                        }
                    }
                }
            }
            // ── scrollbar ──
            Item {
                id: wpTrack
                visible: wpGrid.contentHeight > wpGrid.height + 1
                x: parent.width - 16; y: wpGrid.y + 2
                width: 10; height: wpGrid.height - 4
                readonly property real ratio: Math.min(1, wpGrid.visibleArea.heightRatio)
                readonly property real thumbH: Math.max(32, ratio * height)
                readonly property real maxY: Math.max(1, height - thumbH)
                Rectangle { anchors.horizontalCenter: parent.horizontalCenter; width: 4; height: parent.height; radius: 2; color: palRef.track; opacity: 0.6 }
                MouseArea {                      // click the track to jump
                    anchors.fill: parent
                    onPressed: mouse => wpTrack.jumpTo(mouse.y - wpTrack.thumbH / 2)
                }
                function jumpTo(ty) {
                    var maxY = wpTrack.maxY;
                    var f = maxY > 0 && isFinite(ty) ? Math.max(0, Math.min(1, ty / maxY)) : 0;
                    wpGrid.contentY = wpGrid.originY + f * Math.max(0, wpGrid.contentHeight - wpGrid.height);
                }
                Rectangle {
                    id: wpThumb
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: wpThumbMa.containsMouse || wpThumbMa.drag.active ? 7 : 5
                    height: wpTrack.thumbH
                    radius: width / 2
                    color: wpThumbMa.drag.active ? palRef.fg2 : palRef.fg3
                    Behavior on width { NumberAnimation { duration: 100 } }
                    Binding {
                        target: wpThumb; property: "y"
                        when: !wpThumbMa.drag.active
                        value: (1 - wpTrack.ratio) > 0.0001 ? Math.max(0, Math.min(wpTrack.maxY, wpGrid.visibleArea.yPosition / (1 - wpTrack.ratio) * wpTrack.maxY)) : 0
                    }
                    MouseArea {
                        id: wpThumbMa
                        anchors.fill: parent
                        anchors.margins: -4
                        hoverEnabled: true
                        drag.target: wpThumb
                        drag.axis: Drag.YAxis
                        drag.minimumY: 0
                        drag.maximumY: wpTrack.maxY
                        onPositionChanged: if (drag.active) wpTrack.jumpTo(wpThumb.y)
                    }
                }
            }
            Text {
                visible: barRef.wpShown.length === 0
                anchors.centerIn: parent
                width: parent.width - 80
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: barRef.wpQuery !== "" ? I18n.tr("No wallpapers match \u201c") + barRef.wpQuery + "\u201d"
                      : I18n.tr("No images in ") + barRef.wpDirEff + I18n.tr("\nDrop some in, or pick another folder with Choose\u2026")
                color: palRef.fg2
                font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 13
            }
        }
    }
}
