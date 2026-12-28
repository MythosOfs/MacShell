import QtQuick
import QtQuick.Effects
import "shared/I18n.js" as I18n

Item {
    property var barRef: null
    property var uiRef: null
    property var palRef: null
    property var wxPopLoader: null
                        id: wxPop
                        z: 10
                        readonly property var wx: barRef.hub && barRef.hub.widgets ? barRef.hub.widgets : null
                        property real mx: 0
                        readonly property bool latchOn: uiRef.pop === "weather" && wxPopLoader.status === Loader.Ready
                        onLatchOnChanged: if (latchOn) mx = uiRef.menuX
                        readonly property real ps: barRef.barPopupScale
                        readonly property real fullW: 300
                        readonly property real fullH: wxCol.height + 28
                        readonly property real srcW: 50
                        readonly property real srcH: 22
                        readonly property real srcX: wxPop.mx - 25
                        readonly property real srcY: Math.max(0, (barRef.barH - srcH) / 2)
                        readonly property real dstX: Math.max(6, Math.min(uiRef.width - fullW * ps - 8, wxPop.mx - fullW * ps / 2))
                        readonly property real dstY: barRef.barH + 6

                        readonly property bool opening: latchOn
                        Spring { id: wxPopOpenS; target: wxPop.opening ? 1 : 0; response: wxPop.opening ? 0.28 : 0.2; epsilon: wxPop.opening ? 0.001 : 0.02; animated: !barRef.reduceMotion }
                        readonly property real openT: wxPopOpenS.value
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

                        readonly property real blurAmt: Math.pow(1 - t, 1.3)
                        readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
                        layer.enabled: morphing
                        layer.smooth: true
                        layer.effect: MultiEffect {
                            blurEnabled: true
                            blurMax: 48
                            blur: wxPop.blurAmt * 0.9
                            autoPaddingEnabled: true
                        }

                        PopGlassCtx { barCtx: barRef; id: wxPopGlass; pop: wxPop; frame: uiRef; source: uiRef.glassSrc; fullW: wxPop.fullW; fullH: wxPop.fullH }
                        GGlass { anchors.fill: parent; gx: wxPopGlass.ctx; cornerR: Math.min(24, 8 + 16 * wxPop.t); thickness: 22; shadowAmt: 0; flatInner: 1 }
                        MenuBorder { z: 2; anchors.fill: parent; cornerR: Math.min(24, 8 + 16 * wxPop.t); dark: wxPopGlass.ctx.dark; tint: wxPopGlass.ctx.borderTint; amount: 1 }
                        MouseArea { anchors.fill: parent }      // clicks inside don't close the popover

                        Item {
                            anchors.fill: parent
                            anchors.margins: 1
                            clip: true
                        Item {
                            x: -1; y: -1 + 10 * (1 - wxPop.contentT)
                            width: wxPop.fullW; height: wxPop.fullH
                            opacity: wxPop.contentT
                        Column {
                            id: wxCol
                            x: 14; y: 14
                            width: wxPop.fullW - 28

                            Text {
                                x: 2; width: parent.width - 4; elide: Text.ElideRight
                                textFormat: Text.PlainText
                                text: wxPop.wx ? wxPop.wx.wxCity : ""
                                color: palRef.fg; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 13; font.weight: Font.DemiBold
                            }
                            Item {
                                width: parent.width; height: 52
                                Text {
                                    id: wxNow
                                    x: 2; anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: wxPop.wx ? (wxPop.wx.wxReady ? Math.round(wxPop.wx.wxTemp) + "\u00b0" : "\u2014\u00b0") : ""
                                    color: palRef.fg; font.family: barRef.fontForWeight(Font.Light, palRef.fam); font.pixelSize: 38; font.weight: Font.Light
                                    font.features: { "tnum": 1 }
                                }
                                Column {
                                    anchors.right: parent.right; anchors.rightMargin: 2; anchors.verticalCenter: parent.verticalCenter
                                    spacing: 2
                                    WeatherIcon { anchors.right: parent.right; size: 20; kind: wxPop.wx && wxPop.wx.wxReady && wxPop.wx.wxInfo ? wxPop.wx.wxInfo.k : "cloud" }
                                    Text {
                                        anchors.right: parent.right
                                        textFormat: Text.PlainText
                                        text: wxPop.wx && wxPop.wx.wxReady && wxPop.wx.wxInfo ? I18n.tr(wxPop.wx.wxInfo.t) : ""
                                        color: palRef.fg; font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12
                                    }
                                    Text {
                                        anchors.right: parent.right
                                        textFormat: Text.PlainText
                                        text: wxPop.wx && wxPop.wx.wxReady ? I18n.tr("H:") + Math.round(wxPop.wx.wxHi) + "\u00b0  " + I18n.tr("L:") + Math.round(wxPop.wx.wxLo) + "\u00b0" : ""
                                        color: palRef.fg2; font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12; font.features: { "tnum": 1 }
                                    }
                                }
                            }
                            Item { width: 1; height: 8 }
                            Rectangle { width: parent.width; height: 1; color: palRef.sep }
                            Item { width: 1; height: 8 }
                            Row {
                                id: wxHours
                                width: parent.width
                                readonly property var hours: wxPop.wx && Array.isArray(wxPop.wx.wxHourly) ? wxPop.wx.wxHourly.slice(0, 6) : []
                                Repeater {
                                    model: wxHours.hours
                                    delegate: Column {
                                        required property var modelData
                                        width: wxHours.width / Math.max(1, wxHours.hours.length)
                                        spacing: 4
                                        Text {
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            textFormat: Text.PlainText
                                            text: modelData.h === "Now" ? I18n.tr("Now") : String(modelData.h)
                                            color: palRef.fg2; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                        }
                                        WeatherIcon { anchors.horizontalCenter: parent.horizontalCenter; size: 18; kind: String(modelData.k || "sun") }
                                        Text {
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            textFormat: Text.PlainText
                                            text: (modelData.t === null || modelData.t === undefined || String(modelData.t).trim() === "" || !isFinite(Number(modelData.t))) ? "\u2014" : Math.round(Number(modelData.t)) + "\u00b0"
                                            color: palRef.fg; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 12; font.weight: Font.DemiBold
                                            font.features: { "tnum": 1 }
                                        }
                                    }
                                }
                            }
                            Item { width: 1; height: 8 }
                            Rectangle { width: parent.width; height: 1; color: palRef.sep }
                            Item { width: 1; height: 5 }
                            Item {
                                width: parent.width; height: 30
                                Rectangle { anchors.fill: parent; anchors.leftMargin: -6; anchors.rightMargin: -6; radius: 8; color: palRef.hover; visible: wxSetMa.containsMouse }
                                Text {
                                    x: 2; anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Menu Bar Settings…"); color: palRef.fg
                                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 13
                                }
                                MouseArea { id: wxSetMa; anchors.fill: parent; hoverEnabled: true; onClicked: { uiRef.pop = ""; barRef.openSettings("menubar"); } }
                            }
                        }
                        }
                        }
                    }
