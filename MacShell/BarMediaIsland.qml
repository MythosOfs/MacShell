// Now-playing pill in the centre of the menu bar: cover, title, transport buttons. A click beside the buttons opens
// MediaIslandPopover. Built by MacBarScreen only while a player is playing or paused.
import QtQuick
import "shared/FileUrl.js" as FileUrl
import "shared/I18n.js" as I18n

Item {
    id: isl
    property var barRef: null
    property var ui: null
    property var barBpal: null
    property var win: null
    property var host: null              // the Loader in MacBarScreen: wanted, fit, s
    readonly property var p: barRef.islandPlayer
    readonly property bool playing: !!p && p.isPlaying
    readonly property bool dark: barBpal.dark
    readonly property bool shown: host.wanted && host.status === Loader.Ready && host.fit.w > 0
    readonly property real openT: openS.value
    readonly property real fullW: host.fit.w / host.s
    readonly property var btnCtx: ({ dark: isl.dark, fam: barBpal.fam, hasPlayer: p !== null, preview: false, editing: false })
    Spring { id: openS; target: isl.shown ? 1 : 0; response: 0.32; animated: !barRef.reduceMotion }

    width: fullW * openT
    height: 24
    opacity: Math.min(1, openT * 1.6)
    visible: openT > 0.002
    clip: openT < 0.999

    Rectangle {
        anchors.fill: parent
        radius: height / 2
        color: isl.dark ? Qt.rgba(0, 0, 0, pillMa.containsMouse || ui.pop === "media" ? 0.46 : 0.36)
                        : Qt.rgba(1, 1, 1, pillMa.containsMouse || ui.pop === "media" ? 0.62 : 0.5)
        border.width: 1
        border.color: barRef.showBorders ? (isl.dark ? barRef.a11yBorderDark : barRef.a11yBorderLight)
                                         : (isl.dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.08))
        Behavior on color { ColorAnimation { duration: 140 } }
    }
    MouseArea {
        id: pillMa
        anchors.fill: parent
        hoverEnabled: true
        onClicked: ui.openPop("media", isl.mapToItem(ui, isl.width / 2, 0).x)
    }

    Item {
        id: cover
        x: 3; width: 18; height: 18
        anchors.verticalCenter: parent.verticalCenter
        opacity: isl.playing ? 1 : 0.7
        readonly property string src: isl.p ? FileUrl.fromPathOrUrl(isl.p.trackArtUrl) : ""
        Rectangle {
            anchors.fill: parent
            radius: 5
            visible: !coverArt.ready
            color: isl.dark ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.10)
            Glyph { anchors.centerIn: parent; width: 11; height: 11; kind: "note"; color: barBpal.fg }
        }
        PlayerArt {
            id: coverArt
            anchors.fill: parent
            r: 5
            visible: ready
            placeholder: false               // the plain note above stands in: the embossed one takes two 512 px layers
            texSize: Math.ceil(cover.width * isl.host.s * Math.max(1, isl.win.devicePixelRatio || 1))
            wd: ({ artSrc: cover.src })
        }
    }

    Item {
        id: label
        x: 28; height: parent.height
        width: Math.max(0, isl.fullW - x - tail.width - 9)
        // not artistT.implicitWidth: a Text works that out while it is being read, which re-triggers artistW (binding loop).
        // + 1: a Text can need up to a pixel more than the advance width before it stops eliding
        TextMetrics { id: artistM; font: artistT.font; text: artistT.text }
        Text {
            id: titleT
            anchors.verticalCenter: parent.verticalCenter
            readonly property real artistW: artistT.text === "" ? 0 : Math.min(Math.ceil(artistM.advanceWidth) + 1, label.width * 0.4) + 6
            width: Math.min(implicitWidth, label.width - artistW)
            elide: Text.ElideRight
            textFormat: Text.PlainText
            text: isl.p ? (isl.p.trackTitle || isl.p.identity) : ""
            color: barBpal.fg
            font.family: barRef.fontForWeight(Font.DemiBold, barBpal.fam); font.pixelSize: 12; font.weight: Font.DemiBold
        }
        Text {
            id: artistT
            anchors.verticalCenter: parent.verticalCenter
            x: titleT.width + 6; width: label.width - x
            elide: Text.ElideRight
            textFormat: Text.PlainText
            text: isl.p && isl.p.trackTitle ? isl.p.trackArtist : ""
            color: barBpal.fg2
            font.family: barRef.fontForWeight(Font.Normal, barBpal.fam); font.pixelSize: 12
        }
    }

    Row {
        id: tail
        x: isl.fullW - width - 5
        height: parent.height
        Item {
            id: eq
            width: 20; height: parent.height
            opacity: isl.playing ? 0.9 : 0.35
            property int step: 0
            Timer {
                interval: 125; repeat: true
                running: isl.playing && isl.shown && win.visible && win.barShown && !barRef.reduceMotion && !barRef.gaming
                         && !(win.modelData ? barRef.screenFullscreen[win.modelData.name] : false)
                onTriggered: eq.step++
            }
            Repeater {
                model: [0.9, 1.35, 1.1, 0.7]
                Rectangle {
                    required property real modelData
                    required property int index
                    x: 2 + index * 4; width: 2; radius: 1
                    anchors.verticalCenter: parent.verticalCenter
                    height: isl.playing ? 3 + Math.round(8 * Math.abs(Math.sin(eq.step * modelData * 0.7 + index * 1.9 + 0.6))) : 3
                    color: barBpal.fg
                }
            }
        }
        MediaIslandBtn {
            width: 24; height: 24; gw: 12; gh: 12
            wd: isl.btnCtx; col: barBpal.fg
            kind: "prev"; label: I18n.tr("Previous Track")
            enabledBtn: !!isl.p && isl.p.canGoPrevious
            onClicked: isl.p.previous()
        }
        MediaIslandBtn {
            width: 24; height: 24; gw: 11; gh: 11
            wd: isl.btnCtx; col: barBpal.fg
            kind: isl.playing ? "pause" : "play"; label: isl.playing ? I18n.tr("Pause") : I18n.tr("Play")
            enabledBtn: !!isl.p && isl.p.canTogglePlaying
            onClicked: barRef.toggleIslandPlayer()
        }
        MediaIslandBtn {
            width: 24; height: 24; gw: 12; gh: 12
            wd: isl.btnCtx; col: barBpal.fg
            kind: "next"; label: I18n.tr("Next Track")
            enabledBtn: !!isl.p && isl.p.canGoNext
            onClicked: isl.p.next()
        }
        Glyph {
            width: 13; height: 13
            anchors.verticalCenter: parent.verticalCenter
            kind: "chevron"; level: 1; color: barBpal.fg2
            rotation: ui.pop === "media" ? 180 : 0
            Behavior on rotation { NumberAnimation { duration: barRef.reduceMotion ? 0 : 200; easing.type: Easing.OutCubic } }
        }
    }
}
