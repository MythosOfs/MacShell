import QtQuick
import "shared/I18n.js" as I18n

DockGlassPanel {
    id: menu
    property var app: null
    property var hostUi: null
    property Item barItem: null
    property var backdropItem: null
                    shadow: false
                    z: 60
                    visible: opacity > 0
                    opacity: hostUi && hostUi.menuOpen ? 1 : 0
                    scale: hostUi && hostUi.menuOpen ? 1 : 0.96
                    readonly property bool vertical: !!(app && app.isVertical)
                    transformOrigin: app && app.dockPosition === "left" ? Item.Left
                                   : (app && app.dockPosition === "right" ? Item.Right : Item.Bottom)
                    Behavior on opacity { NumberAnimation { duration: 110 } }
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                    backdrop: backdropItem
                    live: menu.visible && !!app && !!app.liquidActive && backdropItem !== null
                    frozen: hostUi ? hostUi.menuOpen : false      // the menu's glass stops updating while it is open
                    dark: app ? !!app.darkMode : false
                    k: app ? app.labelK : 1
                    radius: 16 * k
                    tailW: vertical ? 0 : 24 * k
                    tailH: vertical ? 0 : 9 * k
                    tailTipR: vertical ? 0 : 3.6 * k
                    readonly property real pad: Math.round(5 * k)

                    width: hostUi ? hostUi.menuW : 0
                    bodyH: menuCol.height + 2 * pad
                    x: app && hostUi ? (app.dockPosition === "left"
                       ? (barItem ? barItem.x + barItem.width + 12 : 8)
                       : (app.dockPosition === "right"
                          ? Math.max(8, (barItem ? barItem.x : 0) - width - 12)
                          : Math.max(8, Math.min(hostUi.width - width - 8, hostUi.menuCx - width / 2)))) : 0
                    y: app && hostUi ? (app.isVertical
                       ? Math.max(12, Math.min(hostUi.height - height - 12, (hostUi.menuCell ? hostUi.menuCell.mapToItem(hostUi, 0, hostUi.menuCell.height / 2).y : hostUi.height / 2) - height / 2))
                       : (hostUi.menuIconTop >= 0 ? hostUi.menuIconTop - Math.round(10 * k) - height
                                              : hostUi.height - app.margin - app.bgHeight - app.iconSize * (app.effMag - 1) - Math.round(10 * k) - height)) : 0
                    // The tail points at the icon the menu belongs to. Its position along the bubble is locked when the menu opens:
                    // re-evaluating tailX while the menu follows its icon during magnification changed shapeKey on every frame,
                    // repainting all of the bubble's canvases (blurred shadow included) on the CPU and causing severe magnification lag.
                    tailX: hostUi && hostUi.menuTailX >= 0 ? hostUi.menuTailX : width / 2

                    Column {
                        id: menuCol
                        x: menu.pad
                        y: menu.pad
                        width: menu.width - 2 * menu.pad

                        Repeater {
                            model: hostUi ? hostUi.menuModel : []

                            delegate: Item {
                                id: mi
                                required property var modelData
                                readonly property bool isSep: modelData.kind === "sep"
                                readonly property bool off: !isSep && (modelData.disabled === true
                                                                       || (modelData.liveTrash === true && !(app && app.trashFull)))
                                readonly property bool armedNow: !isSep && modelData.confirm === true && !!hostUi && hostUi.armed === modelData.label
                                width: menuCol.width
                                height: isSep ? Math.round(11 * menu.k) : Math.round(22 * menu.k)

                                Rectangle {
                                    visible: mi.isSep
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width
                                    height: 1
                                    color: menu.dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.12)
                                }
                                Rectangle {
                                    visible: !mi.isSep && !mi.off && mia.containsMouse
                                    anchors.fill: parent
                                    radius: Math.round(8 * menu.k)          // softly rounded selection
                                    color: mi.armedNow ? "#FF453A" : (app ? app.accent : "transparent")
                                }
                                Text {
                                    visible: !mi.isSep
                                    x: Math.round(11 * menu.k)
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width - 2 * Math.round(11 * menu.k)
                                    elide: Text.ElideRight
                                    textFormat: Text.PlainText
                                    text: mi.isSep ? "" : (mi.armedNow ? I18n.tr("Click again to confirm") : I18n.tr(mi.modelData.label))
                                    color: (!mi.isSep && !mi.off && mia.containsMouse) ? "white"
                                         : (mi.off ? (menu.dark ? Qt.rgba(1, 1, 1, 0.30) : Qt.rgba(0, 0, 0, 0.28))
                                                   : (menu.dark ? Qt.rgba(1, 1, 1, 0.92) : Qt.rgba(0, 0, 0, 0.86)))
                                    font.pixelSize: Math.max(9, Math.round(13 * menu.k))
                                    font.family: app ? app.fontForWeight(Font.Normal, app.fontFamily) : "sans-serif"
                                }
                                MouseArea {
                                    id: mia
                                    anchors.fill: parent
                                    enabled: !mi.isSep && !mi.off
                                    hoverEnabled: true
                                    onContainsMouseChanged: if (hostUi && !containsMouse && hostUi.armed === mi.modelData.label) hostUi.armed = ""
                                    onClicked: {
                                        if (!hostUi) return;
                                        if (mi.modelData.confirm === true && hostUi.armed !== mi.modelData.label) { hostUi.armed = mi.modelData.label; return; }
                                        var run = mi.modelData.run;
                                        hostUi.menuItem = null;
                                        if (run) run();
                                    }
                                }
                            }
                        }
                    }
                }
