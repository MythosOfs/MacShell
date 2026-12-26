import QtQuick
import QtQuick.Effects
import "shared/I18n.js" as I18n
import "FocusModes.js" as FocusModes

                Item {
    property var barRef: null
    property var uiRef: null
    property var clockRef: null
    property var perScreenRef: null
    property var batPopLoader: null
    property var ccLoader: null
    property var volPopLoader: null
    property var wifiPopLoader: null
    property var wxPopLoader: null
    property var palRef: null
    property var notifToastsRef: null
    property var menuPop: null
    property var cal: null
    property var trayPop: null
    property var kbPop: null
    readonly property var palColors: palRef ? palRef : pal
    readonly property var toastsModel: notifToastsRef ? notifToastsRef : notifToasts
                    id: toastArea
                    z: 12
                    width: 364
                    x: uiRef.width - width - 10
                    // a menu / popover open where the notifications are: they slide down below it, and back up after
                    readonly property real popBottom: {
                        if (uiRef.pop === "" || uiRef.pop === "spot") return 0;
                        var items = [menuPop, ccLoader.item, cal, wifiPopLoader.item, trayPop, volPopLoader.item, batPopLoader.item, wxPopLoader.item, kbPop], b = 0;
                        for (var i = 0; i < items.length; i++) {
                            var it = items[i];
                            if (!it || !it.visible) continue;
                            if (it.x < x + width && it.x + it.width > x) b = Math.max(b, it.y + it.height);
                        }
                        return b;
                    }
                    y: popBottom > 0 ? popBottom + 12 : barRef.barH + 8
                    Behavior on y { NumberAnimation { duration: 770; easing.type: Easing.OutQuint } }
                    height: toastCol.height
                    visible: uiRef.toastsShown && barRef.notificationsEnabled
                    onVisibleChanged: if (!visible && !barRef.notifOpen && barRef.notifReplyScreen === perScreenRef.modelData.name) barRef.notifClearReply()
                    Column {
                        id: toastCol
                        width: parent.width
                        spacing: 10
                        // the rest of the stack glides to its new place instead of jumping
                        move: Transition { NumberAnimation { properties: "y"; duration: 770; easing.type: Easing.OutQuint } }
                        // Notification AI: one-line summary above the stack (3+ unread from the same app)
                        Item {
                            id: summaryBanner
                            readonly property var entry: {
                                var m = barRef.notifSummaries || {};
                                for (var i = 0; i < toastsModel.count; i++) {
                                    var app = toastsModel.get(i).app, s = m[String(app || "").trim().toLowerCase()];
                                    // a critical popup gets through a Focus, the app's other texts do not
                                    if (s && s.text && FocusModes.shouldAllowNotification(barRef.activeFocusProfile, app, 1)) return { text: s.text, app: app };
                                }
                                return null;
                            }
                            readonly property string summaryText: entry ? entry.text : ""
                            visible: summaryText !== "" && barRef.notifAi.aiEnabled && barRef.notifAi.summaryOn
                            width: toastCol.width
                            height: visible ? sbody.implicitHeight + 22 : 0
                            opacity: visible ? 1 : 0
                            Behavior on opacity { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
                            Rectangle {
                                anchors.fill: parent
                                radius: 16
                                color: barRef.effDark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(1, 1, 1, 0.64)
                                border.width: 0.9
                                border.color: barRef.menuBorderColor
                            }
                            Row {
                                anchors.fill: parent
                                anchors.leftMargin: 14
                                anchors.rightMargin: 14
                                spacing: 10
                                Glyph {
                                    width: 18; height: 18
                                    anchors.verticalCenter: parent.verticalCenter
                                    kind: "bolt"
                                    color: palColors.accent
                                }
                                Column {
                                    id: sbody
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width - 28
                                    spacing: 1
                                    Text {
                                        width: parent.width
                                        textFormat: Text.PlainText
                                        text: I18n.tr("AI SUMMARY") + (summaryBanner.entry && summaryBanner.entry.app ? " · " + summaryBanner.entry.app.toUpperCase() : "")
                                        color: palColors.fg2
                                        font.family: barRef.fontForWeight(Font.DemiBold, palColors.fam)
                                        font.pixelSize: 10
                                        font.letterSpacing: 0.6
                                        elide: Text.ElideRight
                                    }
                                    Text {
                                        width: parent.width
                                        text: summaryBanner.summaryText
                                        textFormat: Text.PlainText
                                        color: palColors.fg
                                        font.family: barRef.fontForWeight(Font.Medium, palColors.fam)
                                        font.pixelSize: 13
                                        font.weight: Font.Medium
                                        wrapMode: Text.Wrap
                                        maximumLineCount: 2
                                        elide: Text.ElideRight
                                    }
                                }
                            }
                        }
                        Repeater {
                            model: toastsModel
                            delegate: Item {
                                id: toast
                                required property int nid
                                required property string app
                                required property string summary
                                required property string body
                                required property string icon
                                required property int urgency
                                required property real time
                                required property int timeout
                                required property string actionsJson
                                required property bool hasReply
                                required property string replyPlaceholder
                                required property string iconAlt
                                required property int gen
                                property bool shown: false
                                property bool leaving: false
                                readonly property int life: urgency === 2 || timeout < 0 ? 0 : (timeout > 0 ? timeout : 6000)      // 0 = stays until closed
                                // the clockRef runs only while the popup is on screen, not hovered (HoverHandler stays hovered
                                // over the action buttons) and not being replied to; pausing keeps the time left
                                readonly property bool lifeRunning: toastArea.visible && toast.shown && !toast.leaving && !thov.hovered && barRef.notifReplyNid !== toast.nid
                                property var lifeState: ({ left: 0, since: 0 })
                                onLifeRunningChanged: lifeState = barRef.notifLifeTick(lifeState, lifeRunning, Date.now())
                                // replaced through its stack tag: new text, full time again, and back if it was fading out
                                onGenChanged: {
                                    if (toast.leaving && toast.visible) { goneTimer.stop(); toast.leaving = false; }
                                    toast.lifeState = { left: toast.life, since: toast.lifeRunning ? Date.now() : 0 };
                                    if (lifeTimer.running) lifeTimer.restart();
                                }
                                // t: 0 = a small pill at the right edge (off to the side), 1 = the full card in place
                                property real t: (shown && !leaving) ? 1 : 0
                                Behavior on t { NumberAnimation { duration: 770; easing.type: toast.leaving ? Easing.OutCubic : Easing.OutQuint } }
                                readonly property real tc: Math.max(0, Math.min(1, t))
                                width: toastCol.width
                                // the slot grows with the card, so the stack below makes room smoothly
                                height: tbody.height * (0.35 + 0.65 * tc) + (toastCol.spacing * (tc - 1))
                                opacity: Math.min(1, tc * 2.2)
                                Component.onCompleted: { lifeState = { left: life, since: 0 }; shown = true; }
                                function dismiss() { if (leaving) return; leaving = true; barRef.notifClearReply(toast.nid); goneTimer.restart(); }
                                // Notification Center opened: record this popup's spot and hand over instantly — the card in the
                                // panel starts exactly here and flies into its slot (one object, no duplicate)
                                Timer { id: handOff; interval: 30; onTriggered: barRef.notifToastRemove(toast.nid) }
                                Connections {
                                    target: barRef
                                    function onNotifOpenChanged() {
                                        if (!barRef.notifOpen || toast.leaving || toast.tc < 0.5) return;
                                        var g = tslab.mapToItem(uiRef, 0, 0);
                                        // a NEW object, or nothing is notified and the cards never start their flight
                                        var m = {}, old = barRef.notifMergeFrom;
                                        for (var k in old) m[k] = old[k];
                                        m[toast.nid] = { x: g.x, y: g.y, w: tslab.width };
                                        barRef.notifMergeFrom = m;
                                        toast.leaving = true;
                                        toast.visible = false;
                                        handOff.restart();
                                    }
                                }
                                Timer { interval: 790; id: goneTimer; onTriggered: barRef.notifToastRemove(toast.nid) }
                                Timer {
                                    id: lifeTimer
                                    interval: Math.max(Math.min(toast.life, 1500), toast.lifeState.left)
                                    running: toast.lifeRunning && toast.life > 0
                                    onTriggered: toast.dismiss()
                                }
                                HoverHandler { id: thov }

                                // near-opaque backing like the Control Center: desktop icons behind the banner stay hidden
                                Rectangle {
                                    anchors.fill: tslab
                                    radius: tslab.cornerR
                                    color: barRef.effDark ? Qt.rgba(0.11, 0.11, 0.13, 0.97) : Qt.rgba(0.96, 0.96, 0.98, 0.97)
                                }
                                LGlass {
                                    barCtx: barRef
                                    id: tslab
                                    // pill → card: narrow and short at first, anchored to the right, sliding in from the right
                                    readonly property real slide: (1 - toast.tc) * 46
                                    width: toast.width * (0.42 + 0.58 * toast.tc)
                                    height: Math.max(36, toast.height)
                                    x: toast.width - width + slide
                                    backdrop: uiRef.glassSrc
                                    shaderUrl: barRef.glassShaderUrl
                                    liquid: barRef.liquidActive
                                    dark: barRef.effDark
                                    bx: toastArea.x + toast.x + tslab.x; by: toastArea.y + toast.y
                                    cornerR: Math.min(24 + (1 - toast.tc) * 40, height / 2)
                                    tint: barRef.glassOpacity
                                    thickness: 22
                                    strength: 0.7 * barRef.glassLiquid
                                    rim: barRef.glassRim
                                    grain: barRef.glassGrain
                                    blur: barRef.notifBlur
                                    debug: barRef.glassDebug
                                    onShaderError: barRef.glassState = "failed"
                                    rimTint: 1
                                    ringW: 0.9
                                    shadowAmt: 0.35
                                }
                                MenuBorder {
                                    z: 2
                                    anchors.fill: tslab
                                    cornerR: Math.min(24 + (1 - toast.tc) * 40, height / 2)
                                    dark: barRef.effDark
                                    tint: barRef.menuBorderColor
                                    amount: 0.5
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: {
                                        var nid = toast.nid, bar = barRef;
                                        toast.dismiss();
                                        bar.notifActivate(nid);
                                    }
                                }
                                // the slab reveals the content (clip), and inside it the content comes into focus. The blur sits on an
                                // inner layer with room to spread (auto padding), so it is soft all round instead of a cut-off smear,
                                // and it eases out gradually as the card settles.
                                Item {
                                    id: tcontent
                                    x: tslab.x; width: tslab.width; height: toast.height
                                    clip: toast.tc < 0.999
                                    opacity: Math.pow(toast.tc, 1.3)
                                Item {
                                    width: toast.width; height: toast.height
                                    x: tslab.width - width
                                    layer.enabled: toast.tc < 0.999
                                    layer.smooth: true
                                    layer.effect: MultiEffect { blurEnabled: true; blurMax: 56; blur: Math.pow(1 - toast.tc, 0.8); autoPaddingEnabled: true }
                                NotifBody { barCtx: barRef;
                                    id: tbody
                                    t: palColors
                                    width: toast.width
                                    app: toast.app; summary: toast.summary; body: toast.body; icon: toast.icon; iconAlt: toast.iconAlt
                                    urgency: toast.urgency; stamp: toast.time; nowMs: clockRef.date.getTime()
                                    actionsJson: toast.actionsJson
                                    hasReply: toast.hasReply
                                    replyPlaceholder: toast.replyPlaceholder
                                    suggestions: barRef.notifRepliesFor(toast.nid)
                                    replying: barRef.notifReplyNid === toast.nid && !barRef.notifOpen && barRef.notifReplyScreen === perScreenRef.modelData.name
                                    showClose: thov.hovered
                                    onCloseClicked: toast.dismiss()
                                    onActionClicked: actionId => {
                                        // Dismiss before invoking: Quickshell can emit closed() synchronously inside
                                        // invoke(), removing this Repeater delegate before a post-call toast.dismiss().
                                        var nid = toast.nid, bar = barRef;
                                        var res = !!(bar.notifRefs[nid] && bar.notifRefs[nid].resident === true);
                                        if (!res) toast.dismiss();
                                        bar.notifInvokeAction(nid, actionId, false);
                                    }
                                    onReplyRequested: open => { if (open) barRef.notifStartReply(toast.nid, perScreenRef.modelData.name); else barRef.notifClearReply(toast.nid); }
                                    onReplySubmitted: txt => {
                                        var nid = toast.nid, bar = barRef;
                                        var res = !!(bar.notifRefs[nid] && bar.notifRefs[nid].resident === true);
                                        if (!res) toast.dismiss();
                                        bar.notifSendReply(nid, txt, false);
                                    }
                                    onReplyChipClicked: txt => {
                                        var nid = toast.nid, bar = barRef;
                                        var n = bar.notifRefs[nid];
                                        var inline = !!(n && n.hasInlineReply);
                                        if (inline) toast.dismiss();
                                        bar.notifReplyChip(nid, txt);
                                    }
                                }
                                }
                                }
                            }
                        }
                    }
                }
