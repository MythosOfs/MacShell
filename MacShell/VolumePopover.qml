import QtQuick
import QtQuick.Effects
import "shared/I18n.js" as I18n

Item {
    property var barRef: null
    property var uiRef: null
    property var palRef: null
    property var volPopLoader: null
                        id: volPop
                        z: 10
                        // anchor X, latched while this popover is open: uiRef.menuX is shared and is overwritten (e.g. 0 by the Control Center)
                        // while this one is still folding away, which used to fling its closing animation to the top-left corner
                        property real mx: 0
                        readonly property bool latchOn: uiRef.pop === "vol" && volPopLoader.status === Loader.Ready
                        onLatchOnChanged: if (latchOn) mx = uiRef.menuX
                        // same morph as the Wi-Fi popover, growing out of the speaker icon (menuX is the icon's centre here)
        readonly property real ps: barRef.barPopupScale
                        readonly property real fullW: 330
                        readonly property real fullH: Math.min(volCol.height + 28, barRef.popRoom - 40)
                        // the rectangle it grows from (the bar icon, in screen px) and the one it grows into
                        readonly property real srcW: 26
                        readonly property real srcH: 22
                        readonly property real srcX: volPop.mx - 13
                        readonly property real srcY: Math.max(0, (barRef.barH - srcH) / 2)
                        readonly property real dstX: Math.max(6, Math.min(uiRef.width - fullW * ps - 8, volPop.mx - fullW * ps / 2))
                        readonly property real dstY: barRef.barH + 6

                        readonly property bool opening: uiRef.pop === "vol" && volPopLoader.status === Loader.Ready
                        // critically damped spring: macOS popovers settle without overshoot (response 0.28 s open, 0.2 s close)
                        Spring { id: volPopOpenS; target: volPop.opening ? 1 : 0; response: volPop.opening ? 0.28 : 0.2; epsilon: volPop.opening ? 0.001 : 0.02; animated: !barRef.reduceMotion }
                        readonly property real openT: volPopOpenS.value
                        readonly property real t: Math.max(0, Math.min(1, openT))
                        readonly property real contentT: Math.max(0, Math.min(1, (openT - 0.28) / 0.55))

                        width: (srcW + (fullW * ps - srcW) * openT) / ps
                        height: (srcH + (fullH * ps - srcH) * openT) / ps
                        x: srcX + (dstX - srcX) * openT
                        y: srcY + (dstY - srcY) * openT
                        opacity: Math.min(1, t * 4)
                        visible: openT > 0.002
                        scale: ps
                        transformOrigin: Item.TopLeft

                        // morph blur: only exists while the animation runs, so the open panel is drawn directly (crisp text)
                        readonly property real blurAmt: Math.pow(1 - t, 1.3)
                        readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
                        layer.enabled: morphing
                        layer.smooth: true
                        layer.effect: MultiEffect {
                            blurEnabled: true
                            blurMax: 48
                            blur: volPop.blurAmt * 0.9
                            autoPaddingEnabled: true
                        }

                        PopGlassCtx { barCtx: barRef; id: volPopGlass; pop: volPop; frame: uiRef; source: uiRef.glassSrc; fullW: volPop.fullW; fullH: volPop.fullH }
                        GGlass { anchors.fill: parent; gx: volPopGlass.ctx; cornerR: Math.min(26, 8 + 18 * volPop.t); thickness: 22; shadowAmt: 0; flatInner: 1 }
                        MenuBorder { z: 2; anchors.fill: parent; cornerR: Math.min(26, 8 + 18 * volPop.t); dark: volPopGlass.ctx.dark; tint: volPopGlass.ctx.borderTint; amount: 1 }   // same border as the top-bar menus
                        MouseArea { anchors.fill: parent }      // clicks inside don't close the popover

                        Item {
                            anchors.fill: parent
                            anchors.margins: 1
                            clip: true
                        Item {
                            id: volBody
                            x: -1; y: -1 + 10 * (1 - volPop.contentT)
                            width: volPop.fullW; height: volPop.fullH
                            opacity: volPop.contentT
                        Flickable {
                            id: volFlick
                            x: 0; y: 14
                            width: parent.width
                            height: parent.height - 28
                            contentWidth: width
                            contentHeight: volCol.height
                            clip: true
                            boundsBehavior: Flickable.StopAtBounds
                            interactive: contentHeight > height
                            Column {
                                id: volCol
                                x: 14
                                width: volFlick.width - 28
                                spacing: 3

                                Text { x: 4; textFormat: Text.PlainText; text: I18n.tr("Output"); color: palRef.fg2; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 12; font.weight: Font.DemiBold; bottomPadding: 3 }
                                Item {
                                    width: parent.width; height: 32
                                    CCSlider {
                                        t: palRef; gx: volPopGlass.ctx
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: parent.width
                                        value: barRef.muted ? 0 : barRef.volume
                                        leftKind: "speaker"; leftLevel: barRef.volLevel
                                        rightKind: "speaker"; rightLevel: 3
                                        onMoved: v => barRef.setVolume(v)
                                    }
                                    MouseArea { width: 28; height: parent.height; onClicked: barRef.toggleMute() }     // the left speaker icon mutes
                                }
                                Repeater {
                                    model: barRef.audioOutputs
                                    delegate: AudioRow {
                                        barCtx: barRef
                                        required property var modelData
                                        t: palRef
                                        readonly property var parts: barRef.audioSplit(modelData.description || modelData.name)
                                        title: parts[0]
                                        sub: parts[1]
                                        kind: barRef.audioKind(modelData, true)
                                        selected: barRef.pendingSinkId >= 0 ? (barRef.pendingSinkId === modelData.id) : (barRef.sink !== null && barRef.sink !== undefined && barRef.sink.id === modelData.id)
                                        onClicked: barRef.chooseAudio(modelData)
                                    }
                                }
                                Text { visible: barRef.audioOutputs.length === 0; x: 4; textFormat: Text.PlainText; text: I18n.tr("No output devices"); color: palRef.fg2; font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12; topPadding: 4; bottomPadding: 4 }
                                Item { width: 1; height: 5 }
                                Text { x: 4; textFormat: Text.PlainText; text: I18n.tr("Apps"); color: palRef.fg2; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 12; font.weight: Font.DemiBold; bottomPadding: 2 }
                                Repeater {
                                    model: barRef.appAudioKeys
                                    delegate: Item {
                                        id: appRow
                                        required property string modelData
                                        readonly property var app: barRef.appByKey(modelData)
                                        // while dragging, the knob follows the pointer instead of waiting for the next volume update
                                        property bool dragging: false
                                        property real dragV: 0
                                        readonly property real vol: dragging ? dragV : (app && !app.muted ? app.volume : 0)
                                        Timer { id: dragEnd; interval: 500; onTriggered: appRow.dragging = false }
                                        // the browser row folds out into its tabs (Helium Tab Mixer), only while the bridge reports some
                                        readonly property bool tabbed: modelData === barRef.heliumAppKey && barRef.heliumOnline
                                        Spring { id: tabsS; target: appRow.tabbed && barRef.heliumExpanded ? 1 : 0; response: 0.32; animated: !barRef.reduceMotion }
                                        readonly property real tabsT: Math.max(0, tabsS.value)
                                        visible: app !== null
                                        width: volCol.width - 28; height: app ? 54 + tabsBox.fullH * tabsT : 0
                                        Text {
                                            x: 4; y: 0; width: parent.width - 8 - (tabsPill.visible ? tabsPill.width + 6 : 0)
                                            textFormat: Text.PlainText
                                            text: (appRow.app ? appRow.app.name : "") + "  ·  " + Math.round(appRow.vol * 100) + "%"
                                            color: palRef.fg; elide: Text.ElideRight
                                            font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12
                                        }
                                        // tab count + chevron; the whole name line toggles the list
                                        Rectangle {
                                            id: tabsPill
                                            visible: appRow.tabbed
                                            anchors.right: parent.right; y: -2
                                            width: pillRow.implicitWidth + 14; height: 19; radius: 9.5
                                            color: tabsMa.pressed ? palRef.btnHover : palRef.btnOff
                                            opacity: tabsMa.containsMouse || tabsMa.pressed || barRef.heliumExpanded ? 1 : 0.75
                                            Behavior on opacity { NumberAnimation { duration: 120 } }
                                            Row {
                                                id: pillRow
                                                anchors.centerIn: parent
                                                spacing: 2
                                                Text {
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    textFormat: Text.PlainText
                                                    text: barRef.heliumTabs.length
                                                    color: palRef.fg; font.features: { "tnum": 1 }
                                                    font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                                }
                                                Glyph { anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; kind: "chevron"; level: appRow.tabsT; color: palRef.fg }
                                            }
                                        }
                                        MouseArea {
                                            id: tabsMa
                                            enabled: appRow.tabbed
                                            width: parent.width; height: 18
                                            hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                            onClicked: barRef.heliumExpanded = !barRef.heliumExpanded
                                        }
                                        CCSlider {
                                            t: palRef; gx: volPopGlass.ctx; x: 0; y: 20; width: parent.width
                                            value: appRow.vol
                                            leftKind: "speaker"; leftLevel: appRow.vol <= 0.001 ? 0 : appRow.vol < 0.34 ? 1 : (appRow.vol < 0.67 ? 2 : 3)
                                            rightKind: "speaker"; rightLevel: 3
                                            onMoved: v => {
                                                appRow.dragV = v; appRow.dragging = true; dragEnd.restart();
                                                barRef.setAppVolume(appRow.app, v);
                                            }
                                        }
                                        Item {
                                            id: tabsBox
                                            readonly property real rowH: 46
                                            // up to three and a half rows, then it scrolls (the half row shows there is more)
                                            readonly property real fullH: appRow.tabbed ? Math.min(tabsCol.height, rowH * 3.5) + 4 : 0
                                            y: 52; width: parent.width; height: fullH * appRow.tabsT
                                            visible: appRow.tabsT > 0.002
                                            opacity: Math.min(1, appRow.tabsT * 1.6)
                                            clip: true
                                            Flickable {
                                                id: tabsList
                                                y: -6 * (1 - appRow.tabsT)
                                                width: parent.width; height: tabsBox.fullH - 4
                                                contentWidth: width; contentHeight: tabsCol.height
                                                boundsBehavior: Flickable.StopAtBounds
                                                interactive: contentHeight > height
                                                clip: true
                                                Column {
                                                    id: tabsCol
                                                    width: tabsList.width
                                                    Repeater {
                                                        model: barRef.heliumIds
                                                        delegate: Item {
                                                            id: tabRow
                                                            required property var modelData      // the tab id
                                                            readonly property var tab: barRef.heliumTab(modelData)
                                                            readonly property bool muted: !!(tab && tab.muted)
                                                            property bool dragging: false
                                                            property real dragV: 0
                                                            readonly property real vol: dragging ? dragV : (tab ? tab.volume / 100 : 1)
                                                            Timer { id: tabDragEnd; interval: 700; onTriggered: tabRow.dragging = false }
                                                            width: tabsCol.width; height: tabsBox.rowH
                                                            HoverHandler { id: tabHover }
                                                            Rectangle {
                                                                x: 8; width: parent.width - 8; height: parent.height - 2; y: 1
                                                                radius: 10; color: palRef.hover
                                                                opacity: tabHover.hovered ? 1 : 0
                                                                Behavior on opacity { NumberAnimation { duration: 90 } }
                                                            }
                                                            Item {
                                                                x: 16; y: 5; width: parent.width - 16 - 8 - (tabsList.interactive ? 6 : 0); height: 16
                                                                opacity: tabRow.muted ? 0.5 : 1
                                                                Behavior on opacity { NumberAnimation { duration: 120 } }
                                                                Image {
                                                                    id: tabIcon
                                                                    width: 16; height: 16
                                                                    source: tabRow.tab && tabRow.tab.favIconUrl ? tabRow.tab.favIconUrl : ""
                                                                    sourceSize.width: 32; sourceSize.height: 32
                                                                    asynchronous: true          // favicons come from the browser tab mixer, never decode on the UI thread
                                                                    fillMode: Image.PreserveAspectFit; smooth: true; mipmap: true
                                                                    visible: status === Image.Ready
                                                                }
                                                                Glyph { width: 16; height: 16; kind: "globe"; color: palRef.fg2; visible: tabIcon.status !== Image.Ready }
                                                                Text {
                                                                    x: 23; width: parent.width - 23 - tabPct.width - 8
                                                                    anchors.verticalCenter: parent.verticalCenter
                                                                    textFormat: Text.PlainText
                                                                    text: tabRow.tab ? tabRow.tab.title : ""
                                                                    color: palRef.fg; elide: Text.ElideRight; maximumLineCount: 1
                                                                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12
                                                                }
                                                                Text {
                                                                    id: tabPct
                                                                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                                                    textFormat: Text.PlainText
                                                                    text: Math.round(tabRow.vol * 100) + "%"
                                                                    color: palRef.fg2; font.features: { "tnum": 1 }
                                                                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 11
                                                                }
                                                            }
                                                            // the left speaker mutes the tab: a soft circle shows it is a button
                                                            Rectangle {
                                                                x: 10; y: 22; width: 24; height: 24; radius: 12
                                                                color: tabMuteMa.pressed ? palRef.btnHover : palRef.hover
                                                                opacity: tabMuteMa.containsMouse || tabMuteMa.pressed ? 1 : 0
                                                                Behavior on opacity { NumberAnimation { duration: 90 } }
                                                            }
                                                            CCSlider {
                                                                t: palRef; gx: volPopGlass.ctx
                                                                x: 10; y: 20; width: parent.width - 10 - (tabsList.interactive ? 6 : 0)
                                                                value: tabRow.vol
                                                                opacity: tabRow.muted ? 0.5 : 1
                                                                leftKind: "speaker"; leftLevel: tabRow.muted || tabRow.vol <= 0.001 ? 0 : (tabRow.vol < 0.34 ? 1 : (tabRow.vol < 0.67 ? 2 : 3))
                                                                rightKind: "speaker"; rightLevel: 3
                                                                onMoved: v => {
                                                                    tabRow.dragV = v; tabRow.dragging = true; tabDragEnd.restart();
                                                                    if (tabRow.muted && !tabRow.dragUnmuted) { tabRow.dragUnmuted = true; barRef.heliumSend({ type: "set_muted", tabId: tabRow.modelData, muted: false }); }
                                                                    barRef.heliumSetVolume(tabRow.modelData, v);
                                                                }
                                                            }
                                                            property bool dragUnmuted: false        // dragging a muted tab's slider unmutes it once, like the app rows
                                                            onMutedChanged: dragUnmuted = false
                                                            MouseArea {
                                                                id: tabMuteMa
                                                                x: 10; y: 20; width: 28; height: 28
                                                                hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                                onClicked: barRef.heliumSend({ type: "set_muted", tabId: tabRow.modelData, muted: !tabRow.muted })
                                                            }
                                                        }
                                                    }
                                                }
                                            }
                                            LiquidScrollBar {
                                                flick: tabsList; compact: true; alwaysVisible: true; dark: palRef.dark
                                                visible: tabsList.interactive
                                                anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom; anchors.bottomMargin: 4
                                            }
                                        }
                                    }
                                }
                                Text { visible: barRef.appAudioKeys.length === 0; x: 4; textFormat: Text.PlainText; text: I18n.tr("No apps are playing audio"); color: palRef.fg2; font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 11; topPadding: 2; bottomPadding: 4 }
                                Item { width: 1; height: 5 }
                                Rectangle { width: parent.width; height: 1; color: palRef.sep }
                                Item { width: 1; height: 5 }
                                Item {
                                    width: parent.width; height: 32
                                    Text { x: 4; anchors.verticalCenter: parent.verticalCenter; textFormat: Text.PlainText; text: I18n.tr("Input"); color: palRef.fg2; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 12; font.weight: Font.DemiBold }
                                    Rectangle {
                                        anchors.right: parent.right
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 30; height: 30; radius: 15
                                        color: barRef.micMuted ? palRef.btnOff : palRef.accent
                                        Behavior on color { ColorAnimation { duration: 120 } }
                                        Glyph { anchors.centerIn: parent; width: 16; height: 16; kind: "mic"; flag: barRef.micMuted; color: barRef.micMuted ? palRef.fg : "white" }
                                        MouseArea { anchors.fill: parent; onClicked: barRef.toggleMicMute() }
                                    }
                                }
                                Item {
                                    width: parent.width; height: 32
                                    CCSlider {
                                        t: palRef; gx: volPopGlass.ctx
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: parent.width
                                        value: barRef.micMuted ? 0 : barRef.micVolume
                                        leftKind: "mic"; rightKind: "mic"
                                        onMoved: v => barRef.setMicVolume(v)
                                    }
                                }
                                Repeater {
                                    model: barRef.audioInputs
                                    delegate: AudioRow {
                                        barCtx: barRef
                                        required property var modelData
                                        t: palRef
                                        readonly property var parts: barRef.audioSplit(modelData.description || modelData.name)
                                        title: parts[0]
                                        sub: parts[1]
                                        kind: "mic"
                                        selected: barRef.pendingSourceId >= 0 ? (barRef.pendingSourceId === modelData.id) : (barRef.micSource !== null && barRef.micSource !== undefined && barRef.micSource.id === modelData.id)
                                        onClicked: barRef.chooseAudio(modelData)
                                    }
                                }
                                Text { visible: barRef.audioInputs.length === 0; x: 4; textFormat: Text.PlainText; text: I18n.tr("No input devices"); color: palRef.fg2; font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12; topPadding: 4; bottomPadding: 4 }
                            }
                        }
                        }
                        }
                    }
