import QtQuick
import "shared/I18n.js" as I18n

                Item {
    property var barRef: null
    property var uiRef: null
    property var palRef: null
    property var clockRef: null
                    id: cal
                    readonly property var monthEvents: {
                        var r = barRef.calendarBackend ? barRef.calendarBackend.revision : 0;
                        return uiRef.calEventsInMonth();
                    }
                    function eventWhen(e) {
                        var d = new Date(e.startMs);
                        var s = Qt.formatDate(d, "dd.MM.");
                        if (!e.allDay) s += " " + Qt.formatTime(d, "HH:mm");
                        return s;
                    }
                    z: 10
                    width: 310
                    height: calCol.height + 28
                    x: Math.max(6, uiRef.width - width - 8)
                    y: barRef.barH + 6
                    opacity: uiRef.pop === "cal" ? 1 : 0
                    visible: opacity > 0
                    scale: barRef.barPopupScale * (uiRef.pop === "cal" ? 1 : 0.96)
                    transformOrigin: Item.TopRight
                    Behavior on opacity { NumberAnimation { duration: 110 } }
                    Behavior on scale { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }

                    LGlass {
                        barCtx: barRef
                        anchors.fill: parent
                        backdrop: uiRef.glassSrc
                        shaderUrl: barRef.glassShaderUrl
                        liquid: barRef.liquidActive
                        dark: barRef.effDark
                        bx: cal.x; by: cal.y
                        cornerR: 24
                        tint: barRef.glassOpacity
                        thickness: 22
                        strength: 0.7 * barRef.glassLiquid
                        rim: barRef.glassRim
                        grain: barRef.glassGrain
                        blur: 28
                        veil: 1.3 * barRef.glassIntensity
                        debug: barRef.glassDebug
                        onShaderError: barRef.glassState = "failed"
                        shadowAmt: 0
                        flatInner: 1
                        rimTint: 1
                        ringW: 1.4
                    }
                    MenuBorder {
                        z: 2
                        anchors.fill: parent
                        cornerR: 24
                        dark: barRef.effDark
                        tint: barRef.menuBorderColor
                    }
                    MouseArea { anchors.fill: parent }      // clicks inside don't close the popover
                    Column {
                        id: calCol
                        x: 16; y: 14
                        width: parent.width - 32
                        spacing: 8

                        Text {
                            textFormat: Text.PlainText
                            text: I18n.locale().toString(clockRef.date, "dddd")
                            color: palRef.fg2
                            font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 12; font.weight: Font.DemiBold
                        }
                        Text {
                            textFormat: Text.PlainText
                            text: I18n.locale().toString(clockRef.date, I18n.tr("d MMMM yyyy"))
                            color: palRef.fg
                            font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 22; font.weight: Font.DemiBold
                        }
                        Item { width: 1; height: 2 }
                        Item {
                            width: parent.width; height: 26
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.locale().monthName(uiRef.calMonth, Locale.LongFormat) + " " + uiRef.calYear
                                color: palRef.fg
                                font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 14; font.weight: Font.DemiBold
                            }
                            Row {
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 2
                                Repeater {
                                    model: [{ k: "chevL", d: -1 }, { k: "chevR", d: 1 }]
                                    delegate: Rectangle {
                                        required property var modelData
                                        width: 26; height: 26; radius: 13
                                        color: cna.containsMouse ? palRef.hover : "transparent"
                                        Glyph { anchors.centerIn: parent; width: 13; height: 13; kind: parent.modelData.k; color: palRef.fg }
                                        MouseArea { id: cna; anchors.fill: parent; hoverEnabled: true; onClicked: uiRef.shiftMonth(parent.modelData.d) }
                                    }
                                }
                            }
                        }
                        Row {
                            Repeater {
                                model: 7
                                delegate: Text {
                                    required property int index
                                    width: calCol.width / 7
                                    horizontalAlignment: Text.AlignHCenter
                                    textFormat: Text.PlainText
                                    text: I18n.locale().dayName((index + (barRef.weekStartsMonday ? 1 : 0)) % 7, Locale.ShortFormat).substring(0, 2)
                                    color: palRef.fg2
                                    font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                }
                            }
                        }
                        Grid {
                            columns: 7
                            Repeater {
                                model: uiRef.calData
                                delegate: Item {
                                    required property var modelData
                                    width: calCol.width / 7
                                    height: 36
                                    Rectangle {
                                        id: dayCircle
                                        anchors.horizontalCenter: parent.horizontalCenter
                                        y: 2
                                        width: 28; height: 28; radius: 14
                                        color: modelData.today ? barRef.accent : "transparent"
                                    }
                                    Text {
                                        anchors.centerIn: dayCircle
                                        textFormat: Text.PlainText
                                        text: modelData.n
                                        color: modelData.today ? "white" : (modelData.cur ? palRef.fg : palRef.fg3)
                                        font.family: barRef.fontForWeight((modelData.today ? Font.DemiBold : Font.Normal), palRef.fam)
                                        font.pixelSize: 13
                                        font.weight: modelData.today ? Font.DemiBold : Font.Normal
                                    }
                                    Row {
                                        visible: modelData.dots.length > 0
                                        anchors.horizontalCenter: parent.horizontalCenter
                                        y: 31
                                        spacing: 2
                                        Repeater {
                                            model: modelData.dots
                                            delegate: Rectangle {
                                                required property string modelData
                                                width: 4; height: 4; radius: 2
                                                color: modelData
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        Item {
                            visible: cal.monthEvents.length > 0
                            width: parent.width
                            height: visible ? Math.max(36, Math.min(170, evList.contentHeight)) + 4 : 0
                            ListView {
                                id: evList
                                anchors.fill: parent
                                anchors.topMargin: 4
                                clip: true
                                spacing: 4
                                model: cal.monthEvents
                                delegate: Item {
                                    required property var modelData
                                    width: evList.width
                                    height: 34
                                    Rectangle { x: 0; y: 5; width: 6; height: 6; radius: 3; color: modelData.color || barRef.accent }
                                    Text {
                                        x: 12; y: 0; width: parent.width - 12
                                        textFormat: Text.PlainText
                                        text: modelData.summary
                                        elide: Text.ElideRight
                                        color: palRef.fg
                                        font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 12; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        x: 12; y: 16; width: parent.width - 12
                                        textFormat: Text.PlainText
                                        text: cal.eventWhen(modelData) + " · " + modelData.calendarName + (modelData.location ? " · " + modelData.location : "")
                                        elide: Text.ElideRight
                                        color: palRef.fg2
                                        font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 11
                                    }
                                }
                            }
                        }
                    }
                }
