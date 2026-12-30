import QtQuick
import QtQuick.Controls
import QtQuick.Effects
import "shared/I18n.js" as I18n

Item {
    property var barCtx: null
    property var uiCtx: null
    property var palCtx: null
    property var notifHistory: null
    property var sysClock: null
    property var hostLoader: null
    property var screenModel: null

                        id: notifPop
                        z: 10
                        // anchor X, latched while this popover is open: uiCtx.menuX is shared and is overwritten (e.g. 0 by the Control Center)
                        // while this one is still folding away, which used to fling its closing animation to the top-left corner
                        property real mx: 0
                        readonly property bool latchOn: uiCtx.pop === "notif" && hostLoader.status === Loader.Ready
                        onLatchOnChanged: if (latchOn) mx = uiCtx.menuX
                        // same morph as the Wi-Fi popover: one glass shape grows out of the bell. When popups merge in it appears
                        // at once instead (its cards are the popups) and only the chrome builds in around them.
                        // while clearing the height tracks the collapsing list frame by frame (never shorter than the empty state),
                        // so the dust and the shrink are one motion; otherwise it eases to its new size
                        readonly property real chromeH: 92 + 14 + (barCtx.sidebarWidgets ? (notifWidgetsStrip.implicitHeight + 16) : 0)
                        property real fullH: chromeH + (notifHistory.count === 0 ? 70 : (barCtx.notifClearing ? Math.max(70, nfl.height) : nfl.height))
                        Behavior on fullH { enabled: !barCtx.notifClearing; NumberAnimation { duration: 560; easing.type: Easing.OutQuint } }
                        readonly property real ps: barCtx.barPopupScale
                        readonly property real fullW: 380
                        readonly property real srcW: 26
                        readonly property real srcH: 22
                        readonly property real srcX: Math.max(0, Math.min(uiCtx.width - srcW, notifPop.mx + 1))
                        readonly property real srcY: Math.max(0, (barCtx.barH - srcH) / 2)
                        readonly property real dstX: Math.max(6, uiCtx.width - fullW * ps - 8)
                        readonly property real dstY: barCtx.barH + 6

                        readonly property bool merging: uiCtx.toastsShown
                        readonly property bool opening: uiCtx.pop === "notif" && hostLoader.status === Loader.Ready
                        // critically damped spring: macOS popovers settle without overshoot (response 0.32 s open, 0.22 s close)
                        Spring { id: notifPopOpenS; target: notifPop.opening ? 1 : 0; response: notifPop.opening ? 0.32 : 0.22; epsilon: notifPop.opening ? 0.001 : 0.02; animated: !barCtx.reduceMotion && !notifPop.merging }
                        readonly property real openT: notifPopOpenS.value
                        readonly property real t: Math.max(0, Math.min(1, openT))
                        readonly property real contentT: Math.max(0, Math.min(1, (openT - 0.28) / 0.55))
                        // chrome (glass fill, header, Do Not Disturb): follows the morph, or builds in on its own while popups merge
                        property real chromeM: notifPop.opening ? 1 : 0
                        Behavior on chromeM { NumberAnimation { duration: 320; easing.type: Easing.OutCubic } }
                        readonly property real chrome: merging ? chromeM : contentT

                        width: (srcW + (fullW * ps - srcW) * openT) / ps
                        height: (srcH + (fullH * ps - srcH) * openT) / ps
                        x: srcX + (dstX - srcX) * openT
                        y: srcY + (dstY - srcY) * openT
                        opacity: Math.min(1, t * 4)
                        visible: openT > 0.002
                        scale: ps
                        transformOrigin: Item.TopLeft

                        readonly property real blurAmt: Math.pow(1 - t, 1.3)
                        readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
                        layer.enabled: morphing
                        layer.smooth: true
                        layer.effect: MultiEffect {
                            blurEnabled: true
                            blurMax: 48
                            blur: notifPop.blurAmt * 0.9
                            autoPaddingEnabled: true
                        }

                        // exactly the glass + border of the Wi-Fi / Bluetooth / audio popovers (same context, blur, rim, no drop shadow, no inner shading)
                        PopGlassCtx { barCtx: notifPop.barCtx; id: notifPopGlass; pop: notifPop; frame: uiCtx; source: uiCtx.glassSrc; fullW: notifPop.fullW; fullH: notifPop.fullH; topBarBlur: 91 }
                        Rectangle {
                            anchors.fill: parent
                            radius: Math.min(26, 8 + 18 * notifPop.t)
                            color: barCtx.effDark
                                   ? Qt.rgba(0.11, 0.11, 0.13, 0.97)
                                   : Qt.rgba(0.96, 0.96, 0.98, 0.97)
                        }
                        GGlass {
                            anchors.fill: parent
                            opacity: notifPop.merging ? notifPop.chromeM : 1
                            gx: notifPopGlass.ctx
                            cornerR: Math.min(26, 8 + 18 * notifPop.t)
                            thickness: 22
                            shadowAmt: 0
                            flatInner: 1
                        }
                        // the faint wallpaper-tinted edge of the top-bar menus, without their dark outer hairline: the glass rim
                        // already draws the bright specular edge, a second dark line around it read as a double border
                        MenuBorder {
                            z: 2
                            anchors.fill: parent
                            cornerR: Math.min(26, 8 + 18 * notifPop.t)
                            dark: notifPopGlass.ctx.dark
                            tint: notifPopGlass.ctx.borderTint
                            amount: 1
                            outline: false
                        }
                        MouseArea { anchors.fill: parent }      // clicks inside the panel don't close it

                        // the content keeps its full size and is revealed by the growing glass (clipped), so nothing reflows mid-morph
                        Item {
                            anchors.fill: parent
                            clip: true
                        Item {
                            id: notifBody
                            x: 0; y: notifPop.merging ? 0 : 10 * (1 - notifPop.contentT)
                            width: notifPop.fullW; height: notifPop.fullH

                        Item {
                            x: 18; y: 14; width: parent.width - 36; height: 26
                            opacity: notifPop.chrome
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Notification Center")
                                color: palCtx.fg
                                font.family: barCtx.fontForWeight(Font.DemiBold, palCtx.fam); font.pixelSize: 17; font.weight: Font.DemiBold
                            }
                            Rectangle {
                                visible: notifHistory.count > 0
                                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                width: clrText.implicitWidth + 20; height: 24; radius: 12
                                color: clrMa.containsMouse ? palCtx.btnHover : palCtx.btnOff
                                Text {
                                    id: clrText
                                    anchors.centerIn: parent
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Clear All")
                                    color: palCtx.fg
                                    font.family: barCtx.fontForWeight(Font.Medium, palCtx.fam); font.pixelSize: 12; font.weight: Font.Medium
                                }
                                MouseArea { id: clrMa; anchors.fill: parent; hoverEnabled: true; onClicked: barCtx.notifClearAnimated() }
                            }
                        }
                        Item {
                            x: 12; y: 46; width: parent.width - 24; height: 36
                            opacity: notifPop.chrome
                            Rectangle { anchors.fill: parent; radius: 12; color: palCtx.tile; border.width: 1; border.color: Qt.rgba(palCtx.tileBorder.r, palCtx.tileBorder.g, palCtx.tileBorder.b, palCtx.tileBorder.a * 0.4) }
                            Glyph { x: 12; anchors.verticalCenter: parent.verticalCenter; width: 15; height: 15; kind: "moon"; color: palCtx.fg }
                            Text {
                                x: 36; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Do Not Disturb")
                                color: palCtx.fg
                                font.family: barCtx.fontForWeight(Font.Normal, palCtx.fam); font.pixelSize: 13
                            }
                            // the same Liquid Glass switch as everywhere else (see GlassSwitch.qml)
                            PSwitch { barCtx: notifPop.barCtx;
                                t: palCtx
                                anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter
                                checked: barCtx.notifDnd
                                onToggled: v => barCtx.notifDnd = v
                            }
                        }
                        Text {
                            // fades in as the list finishes collapsing (no pop at the end of Clear All)
                            opacity: notifHistory.count === 0 ? 1 : 0
                            visible: opacity > 0.01
                            Behavior on opacity { NumberAnimation { duration: 360; easing.type: Easing.OutCubic } }
                            x: 0; y: 96; width: parent.width; height: 60
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                            textFormat: Text.PlainText
                            text: I18n.tr("No Notifications")
                            color: palCtx.fg2
                            font.family: barCtx.fontForWeight(Font.Normal, palCtx.fam); font.pixelSize: 14
                        }
                            Flickable {
                            id: nfl
                            opacity: notifPop.merging ? 1 : notifPop.contentT
                            x: 12; y: 92
                            width: parent.width - 24
                            height: Math.min(ncol.height, Math.max(320, Math.round(uiCtx.height * 0.55) - notifPop.chromeH))
                            contentHeight: ncol.height
                            clip: true
                            boundsBehavior: Flickable.StopAtBounds
                            ScrollBar.vertical: ScrollBar {
                                policy: ScrollBar.AsNeeded
                                visible: nfl.contentHeight > nfl.height
                                width: 6
                                padding: 1
                                background: Rectangle { color: palCtx.fg2; opacity: 0.14; radius: 3 }
                                contentItem: Rectangle { color: palCtx.fg; opacity: 0.45; radius: 3 }
                            }
                            Column {
                                id: ncol
                                width: nfl.width
                                spacing: 8
                                Repeater {
                                    model: notifHistory
                                    delegate: Dissolve {
                                        id: hcd
                                        required property int nid
                                        required property int index
                                        required property string app
                                        required property string summary
                                        required property string body
                                        required property string icon
                                        required property int urgency
                                        required property real time
                                        required property string actionsJson
                                        required property bool hasReply
                                        required property string replyPlaceholder
                                        required property string iconAlt
                                        readonly property var grpInfo: barCtx.notifGrouped ? (barCtx.notifGroupState.extraCounts[nid] || null) : null
                                        readonly property bool grpHidden: barCtx.notifGrouped && !barCtx.notifGroupState.visibleIds[nid]
                                        visible: !grpHidden
                                        width: ncol.width
                                        // entrance: grows into the list (cards below glide down), slides in from above, comes into focus
                                        property real inT: 0
                                        property bool snapIn: hostLoader.status !== Loader.Ready
                                        Component.onCompleted: inT = 1
                                        Behavior on inT { enabled: !hcd.snapIn && !barCtx.notifClearing; NumberAnimation { duration: 560; easing.type: Easing.OutQuint } }
                                        // morph from the popup: the card starts at the popup's spot / width and flies into its slot
                                        property real flipX: 0
                                        property real flipY: 0
                                        property real flipS: 1
                                        function flyFromPopup() {
                                            var f = barCtx.notifMergeFrom[hcd.nid];
                                            if (!f || flipAnim.running) return;
                                            // the card's final width is the panel's list width (the list may not be laid out yet)
                                            var cw = notifPop.fullW - 24;
                                            if (!(cw > 0)) return;
                                            var here = hcd.mapToItem(uiCtx, 0, 0);
                                            hcd.flipX = f.x + f.w - (here.x + cw);      // right edges line up (scale origin is the right edge)
                                            // starts where its popup was, but never above the list's top edge (it would be clipped there)
                                            var listTop = nfl.mapToItem(uiCtx, 0, 0).y;
                                            hcd.flipY = Math.max(f.y, listTop) - here.y;
                                            hcd.flipS = Math.max(0.5, Math.min(1.5, f.w / cw));
                                            flyDelay.interval = 1 + Math.max(0, hcd.index) * 40;
                                            flyDelay.restart();
                                        }
                                        Timer { id: flyDelay; onTriggered: flipAnim.restart() }
                                        ParallelAnimation {
                                            id: flipAnim
                                            NumberAnimation { target: hcd; property: "flipX"; to: 0; duration: 620; easing.type: Easing.OutQuint }
                                            NumberAnimation { target: hcd; property: "flipY"; to: 0; duration: 620; easing.type: Easing.OutQuint }
                                            NumberAnimation { target: hcd; property: "flipS"; to: 1; duration: 620; easing.type: Easing.OutQuint }
                                        }
                                        Connections {
                                            target: barCtx
                                            function onNotifMergeFromChanged() { Qt.callLater(hcd.flyFromPopup); }
                                        }
                                        height: grpHidden ? 0 : ((hc.height + (grpStackPill.visible ? 24 : 0)) * inT)
                                        cardH: hc.height
                                        Rectangle {
                                            id: grpStackPill
                                            visible: !hcd.grpHidden && hcd.grpInfo !== null && (hcd.grpInfo.hidden > 0 || (hcd.grpInfo.expanded && hcd.grpInfo.total > 1))
                                            anchors.bottom: parent.bottom; anchors.horizontalCenter: parent.horizontalCenter
                                            width: parent.width - 20; height: 20; radius: 8
                                            color: grpPillMa.containsMouse ? palCtx.btnHover : palCtx.tile
                                            border.width: 1; border.color: palCtx.sep
                                            Text {
                                                anchors.centerIn: parent
                                                textFormat: Text.PlainText
                                                text: hcd.grpInfo ? (hcd.grpInfo.expanded
                                                    ? I18n.tr("Show less")
                                                    : ("+" + hcd.grpInfo.hidden + " " + I18n.tr("more from") + " " + (hcd.app || "App"))) : ""
                                                color: palCtx.fg2; font.family: barCtx.fontForWeight(Font.Medium, palCtx.fam); font.pixelSize: 11
                                            }
                                            MouseArea {
                                                id: grpPillMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                onClicked: if (hcd.grpInfo) barCtx.toggleNotifGroup(hcd.grpInfo.appKey)
                                            }
                                        }
                                        opacity: inT
                                        transform: [
                                            Scale { origin.x: hcd.width; origin.y: 0; xScale: hcd.flipS; yScale: hcd.flipS },
                                            Translate { x: hcd.flipX; y: (hcd.inT - 1) * 18 + hcd.flipY }
                                        ]
                                        z: (flipAnim.running || flyDelay.running) ? 10 : 0
                                        // after the dust: the gap closes smoothly, then the entry is removed
                                        onDone: { if (barCtx.notifClearing) return; hcd.inT = 0; delT.restart(); }
                                        Timer { id: delT; interval: 560; onTriggered: barCtx.notifDelete(hcd.nid) }
                                        // during Clear All the slot shrinks while the card turns to dust (one fluid motion)
                                        Timer { id: collapseT; onTriggered: collapseAnim.restart() }
                                        NumberAnimation { id: collapseAnim; target: hcd; property: "inT"; to: 0; duration: 820; easing.type: Easing.InOutCubic }
                                        Connections {
                                            target: barCtx
                                            function onNotifDustAll() {
                                                // staggered by place in the list: cards folded into a group take no turn, and the ones
                                                // past the 12th go together (notifClearAnimated empties the list then)
                                                var turn = 0;
                                                for (var i = 0; i < hcd.index && turn < 12; i++)
                                                    if (!barCtx.notifGrouped || barCtx.notifGroupState.visibleIds[notifHistory.get(i).nid]) turn++;
                                                hcd.dissolve(turn * 55);
                                                collapseT.interval = 120 + turn * 55; collapseT.restart();
                                            }
                                        }
                                    Rectangle {
                                        id: hc
                                        readonly property int nid: hcd.nid
                                        readonly property string app: hcd.app
                                        readonly property string summary: hcd.summary
                                        readonly property string body: hcd.body
                                        readonly property string icon: hcd.icon
                                        readonly property string iconAlt: hcd.iconAlt
                                        readonly property int urgency: hcd.urgency
                                        readonly property real time: hcd.time
                                        readonly property string actionsJson: hcd.actionsJson
                                        readonly property bool hasReply: hcd.hasReply
                                        readonly property string replyPlaceholder: hcd.replyPlaceholder
                                        width: hcd.width
                                        height: hbody.height
                                        radius: 18
                                        color: palCtx.tile
                                        border.width: 1; border.color: Qt.rgba(palCtx.tileBorder.r, palCtx.tileBorder.g, palCtx.tileBorder.b, palCtx.tileBorder.a * 0.4)
                                        HoverHandler { id: hhov }
                                        MouseArea {
                                            anchors.fill: parent
                                            onClicked: { barCtx.notifActivate(hc.nid); uiCtx.pop = ""; }
                                        }
                                        NotifBody { barCtx: notifPop.barCtx;
                                            id: hbody
                                            t: palCtx
                                            width: parent.width
                                            app: hc.app; summary: hc.summary; body: hc.body; icon: hc.icon; iconAlt: hc.iconAlt
                                            urgency: hc.urgency; stamp: hc.time; nowMs: sysClock.date.getTime()
                                            actionsJson: hc.actionsJson
                                            hasReply: hc.hasReply
                                            replyPlaceholder: hc.replyPlaceholder
                                            replying: barCtx.notifReplyNid === hc.nid && barCtx.notifOpen && barCtx.notifReplyScreen === screenModel.modelData.name
                                            showTime: true
                                            showClose: hhov.hovered
                                            onCloseClicked: hcd.dissolve(1)          // dust away, then removed
                                            onActionClicked: actionId => {
                                                var res = barCtx.notifRefs[hc.nid] && barCtx.notifRefs[hc.nid].resident === true;
                                                barCtx.notifInvokeAction(hc.nid, actionId);
                                                if (!res) uiCtx.pop = "";
                                            }
                                            onReplyRequested: open => { if (open) barCtx.notifStartReply(hc.nid, screenModel.modelData.name); else barCtx.notifClearReply(hc.nid); }
                                            onReplySubmitted: txt => {
                                                barCtx.notifSendReply(hc.nid, txt);
                                            }
                                        }
                                    }
                                    }
                                }
                            }
                            Rectangle {
                                visible: nfl.contentHeight > nfl.height && !nfl.atYEnd
                                x: nfl.x; y: nfl.y + nfl.height - height
                                width: nfl.width; height: 28
                                gradient: Gradient {
                                    orientation: Gradient.Vertical
                                    GradientStop { position: 0; color: barCtx.effDark ? Qt.rgba(0.11, 0.11, 0.13, 0.0) : Qt.rgba(0.96, 0.96, 0.98, 0.0) }
                                    GradientStop { position: 1; color: barCtx.effDark ? Qt.rgba(0.11, 0.11, 0.13, 0.95) : Qt.rgba(0.96, 0.96, 0.98, 0.95) }
                                }
                            }
                        }
                        // Combined Widgets Sidebar strip (Calendar + Weather + System quick cards inside Notification Center)
                        Column {
                            id: notifWidgetsStrip
                            visible: barCtx.sidebarWidgets
                            opacity: notifPop.chrome
                            x: 12
                            y: 92 + (notifHistory.count === 0 ? 70 : (barCtx.notifClearing ? Math.max(70, nfl.height) : nfl.height)) + 10
                            width: parent.width - 24
                            spacing: 8

                            Rectangle { width: parent.width; height: 1; color: palCtx.sep }
                            Row {
                                width: parent.width; spacing: 8
                                // Mini Calendar card (click opens full Calendar popover)
                                Rectangle {
                                    width: Math.floor((parent.width - 8) / 2); height: 78; radius: 14
                                    color: palCtx.tile; border.width: 1; border.color: Qt.rgba(palCtx.tileBorder.r, palCtx.tileBorder.g, palCtx.tileBorder.b, palCtx.tileBorder.a * 0.4)
                                    Column {
                                        anchors.fill: parent; anchors.margins: 10; spacing: 2
                                        Text {
                                            textFormat: Text.PlainText
                                            text: I18n.locale().toString(sysClock.date, "dddd").toUpperCase()
                                            color: barCtx.effDark ? "#FF8A80" : "#D70015"; font.family: barCtx.fontForWeight(Font.DemiBold, palCtx.fam); font.pixelSize: 10; font.weight: Font.DemiBold
                                        }
                                        Text {
                                            textFormat: Text.PlainText
                                            text: I18n.locale().toString(sysClock.date, "d")
                                            color: palCtx.fg; font.family: barCtx.fontForWeight(Font.DemiBold, palCtx.fam); font.pixelSize: 24; font.weight: Font.DemiBold
                                        }
                                        Text {
                                            textFormat: Text.PlainText
                                            text: I18n.locale().toString(sysClock.date, "MMMM yyyy")
                                            color: palCtx.fg2; font.family: barCtx.fontForWeight(Font.Normal, palCtx.fam); font.pixelSize: 10
                                        }
                                    }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: uiCtx.openPop("cal", 0) }
                                }
                                // Mini Weather card
                                Rectangle {
                                    id: wxCard
                                    readonly property var wgt: barCtx.hub ? barCtx.hub.widgets : null
                                    width: Math.floor((parent.width - 8) / 2); height: 78; radius: 14
                                    color: palCtx.tile; border.width: 1; border.color: Qt.rgba(palCtx.tileBorder.r, palCtx.tileBorder.g, palCtx.tileBorder.b, palCtx.tileBorder.a * 0.4)
                                    Column {
                                        anchors.fill: parent; anchors.margins: 10; spacing: 2
                                        Text {
                                            width: parent.width; elide: Text.ElideRight
                                            textFormat: Text.PlainText
                                            text: (wxCard.wgt && wxCard.wgt.wxReady) ? wxCard.wgt.wxCity : I18n.tr("Weather")
                                            color: palCtx.fg2; font.family: barCtx.fontForWeight(Font.DemiBold, palCtx.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                        }
                                        Text {
                                            textFormat: Text.PlainText
                                            text: (wxCard.wgt && wxCard.wgt.wxReady) ? (Math.round(wxCard.wgt.wxTemp) + "\u00b0") : "\u2014"
                                            color: palCtx.fg; font.family: barCtx.fontForWeight(Font.DemiBold, palCtx.fam); font.pixelSize: 22; font.weight: Font.DemiBold
                                        }
                                        Text {
                                            width: parent.width; elide: Text.ElideRight
                                            readonly property bool wxEmpty: !(wxCard.wgt && wxCard.wgt.wxReady && wxCard.wgt.wxInfo)
                                            textFormat: Text.PlainText
                                            text: wxEmpty ? I18n.tr("No location data") : wxCard.wgt.wxInfo.t
                                            // the empty state sits on bare glass with no icon or value beside it: full foreground, a touch muted
                                            color: wxEmpty ? Qt.rgba(palCtx.fg.r, palCtx.fg.g, palCtx.fg.b, 0.78) : palCtx.fg2
                                            font.family: barCtx.fontForWeight(wxEmpty ? Font.Medium : Font.Normal, palCtx.fam); font.pixelSize: 10; font.weight: wxEmpty ? Font.Medium : Font.Normal
                                        }
                                    }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { uiCtx.pop = ""; barCtx.openSettings("widgets"); } }
                                }
                            }
                            // Dedicated macOS "Edit Widgets…" pill button below the widget cards
                            Rectangle {
                                anchors.horizontalCenter: parent.horizontalCenter
                                height: 26; radius: 13; width: editWgtTxt.implicitWidth + 24
                                color: editWgtMa.containsMouse ? palCtx.btnHover : palCtx.btnOff
                                Text {
                                    id: editWgtTxt; anchors.centerIn: parent
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Edit Widgets\u2026")
                                    color: palCtx.fg; font.family: barCtx.fontForWeight(Font.Medium, palCtx.fam); font.pixelSize: 11
                                }
                                MouseArea {
                                    id: editWgtMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: { uiCtx.pop = ""; barCtx.openSettings("widgets"); }
                                }
                            }
                        }
                        }
                        }
                    
}
