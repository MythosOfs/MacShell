import QtQuick
import Quickshell
import Quickshell.Services.SystemTray
import "MenuBar.js" as MenuBar
import "shared/I18n.js" as I18n

                Item {
    property var barRef: null
    property var uiRef: null
    property var panelPalRef: null
                    id: trayPop
                    z: 10
                    readonly property bool shown: uiRef.pop === "tray"
                    readonly property var cur: uiRef.trayStack.length > 0 ? uiRef.trayStack[uiRef.trayStack.length - 1]
                                               : (uiRef.trayItem ? uiRef.trayItem.menu : null)
                    readonly property bool hasLead: {
                        var v = trayOpener.children ? trayOpener.children.values : [];
                        for (var i = 0; i < v.length; i++)
                            if (v[i].buttonType !== QsMenuButtonType.None || (v[i].icon && v[i].icon !== "")) return true;
                        return false;
                    }
                    function clean(t) {     // dbusmenu mnemonics: "_File" -> "File", "__" -> "_"
                        return (t || "").replace(/__/g, "\u0001").replace(/_/g, "").replace(/\u0001/g, "_");
                    }
                    property var trayModel: SystemTray.items
                    property var traySeenTop: null
                    property bool traySubHadEntries: false
                    function trayModelEntries(model) {
                        if (!model) return [];
                        if (Array.isArray(model)) return model;
                        var v = model.values;
                        return v || [];
                    }
                    function trayEntries() { return trayOpener.children ? trayOpener.children.values : []; }
                    function trayRootEntries() { return trayRootOpener.children ? trayRootOpener.children.values : []; }
                    function trayRegistered() {
                        var v = trayModelEntries(SystemTray.items);
                        for (var i = 0; i < v.length; i++) if (v[i] === uiRef.trayItem) return true;
                        return false;
                    }
                    function trayStep(d) {
                        uiRef.trayKbIdx = MenuBar.nextMenuRow(trayEntries().map(function (e) { return { kind: e.isSeparator ? "sep" : "", disabled: !e.enabled }; }), uiRef.trayKbIdx, d);
                    }
                    function trayActivate(subOnly) {
                        var e = trayEntries()[uiRef.trayKbIdx];
                        if (!e || e.isSeparator || !e.enabled) return;
                        if (e.hasChildren) { uiRef.trayStack = uiRef.trayStack.concat([e]); uiRef.trayKbFirst = true; Qt.callLater(trayPickFirst); }
                        else if (!subOnly) { e.triggered(); uiRef.pop = ""; }
                    }
                    function trayPickFirst() { if (uiRef.trayKbFirst && trayEntries().length > 0) { uiRef.trayKbFirst = false; trayStep(1); } }
                    function trayRevalidate() {
                        if (!uiRef) return;
                        if (uiRef.pop !== "tray") { traySeenTop = null; traySubHadEntries = false; return; }
                        if (uiRef.trayItem && !trayRegistered()) {
                            uiRef.trayStack = []; uiRef.trayItem = null; uiRef.trayKbIdx = -1; uiRef.trayKbFirst = false; uiRef.pop = "";
                            return;
                        }
                        var rootEntries = trayRootEntries();
                        if (uiRef.trayStack.length > 0) {
                            var rootTop = uiRef.trayStack[0];
                            var rootValid = !!rootTop && !rootTop.isSeparator && rootTop.enabled !== false && rootTop.hasChildren === true;
                            if (rootValid) {
                                rootValid = false;
                                for (var k = 0; k < rootEntries.length; k++) if (rootEntries[k] === rootTop) { rootValid = true; break; }
                            }
                            if (!rootValid) uiRef.trayStack = [];
                        }
                        while (uiRef.trayStack.length > 0) {
                            var top = uiRef.trayStack[uiRef.trayStack.length - 1];
                            var valid = !!top && !top.isSeparator && top.enabled !== false && top.hasChildren === true;
                            if (valid && uiRef.trayStack.length === 1) {
                                valid = false;
                                for (var j = 0; j < rootEntries.length; j++) if (rootEntries[j] === top) { valid = true; break; }
                            }
                            if (valid) break;
                            uiRef.trayStack = uiRef.trayStack.slice(0, uiRef.trayStack.length - 1);
                        }
                        var list = trayEntries();
                        var top = uiRef.trayStack.length > 0 ? uiRef.trayStack[uiRef.trayStack.length - 1] : null;
                        if (top !== traySeenTop) { traySeenTop = top; traySubHadEntries = false; }
                        if (top !== null && list.length === 0 && traySubHadEntries) {
                            uiRef.trayStack = uiRef.trayStack.slice(0, uiRef.trayStack.length - 1);
                            uiRef.trayKbIdx = -1;
                            traySeenTop = null; traySubHadEntries = false;
                            return;
                        }
                        if (top !== null && list.length > 0) traySubHadEntries = true;
                        var idx = uiRef.trayKbIdx;
                        if (idx >= list.length || (idx >= 0 && (list[idx].isSeparator || !list[idx].enabled))) uiRef.trayKbIdx = -1;
                        trayPickFirst();
                    }
                    width: 260
                    height: Math.min(trayCol.height + 14, barRef.popRoom - 20)
                    x: Math.max(6, Math.min(uiRef.width - width * barRef.barPopupScale - 6, uiRef.trayX - 4))
                    y: barRef.barH + 3
                    opacity: shown ? 1 : 0
                    visible: opacity > 0
                    scale: barRef.barPopupScale * (shown ? 1 : 0.97)
                    transformOrigin: Item.TopLeft
                    Behavior on opacity { NumberAnimation { duration: 90 } }
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                    Component.onCompleted: if (uiRef) uiRef.trayNav = trayPop
                    Component.onDestruction: if (uiRef && uiRef.trayNav === trayPop) uiRef.trayNav = null
                    QsMenuOpener { id: trayOpener; menu: trayPop.cur }
                    QsMenuOpener { id: trayRootOpener; menu: uiRef.trayItem ? uiRef.trayItem.menu : null }
                    Connections { target: trayOpener.children; function onValuesChanged() { trayPop.trayRevalidate(); } }
                    Connections { target: trayRootOpener.children; function onValuesChanged() { trayPop.trayRevalidate(); } }
                    Connections { target: trayPop.trayModel; function onValuesChanged() { trayPop.trayRevalidate(); } }
                    Connections { target: trayPop; function onCurChanged() { trayPop.trayRevalidate(); } }

                    LGlass {
                        barCtx: barRef
                        anchors.fill: parent
                        backdrop: uiRef.glassSrc
                        shaderUrl: barRef.glassShaderUrl
                        liquid: barRef.liquidActive
                        dark: barRef.panelDarkMode
                        bx: trayPop.x; by: trayPop.y
                        capScale: barRef.barPopupScale
                        magnifyMul: 0
                        refreshOnResize: true
                        shadowAmt: 0
                        flatInner: 1
                        rimTint: 1
                        ringW: 0
                        cornerR: 14
                        tint: barRef.glassOpacity
                        thickness: 22
                        strength: barRef.glassLiquid * 1.25
                        rim: barRef.glassRim
                        grain: barRef.glassGrain
                        blur: 28
                        debug: barRef.glassDebug
                        onShaderError: barRef.glassState = "failed"
                    }
                    // same border as the top-bar menus (File, Edit, ...)
                    MenuBorder {
                        id: trayBorder
                        z: 2
                        anchors.fill: parent
                        cornerR: 14
                        dark: barRef.panelDarkMode
                        tint: barRef.menuBorderColor
                        amount: 1
                    }

                    Flickable {
                        id: trayFlick
                        x: 6; y: 7                          // 14 outer radius = 8 (row highlight) + 6 inset, like the menus
                        width: parent.width - 12
                        height: parent.height - 14
                        contentWidth: width
                        contentHeight: trayCol.height
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        interactive: contentHeight > height
                        Connections { target: trayPop; function onCurChanged() { trayFlick.contentY = 0; } }

                        Column {
                            id: trayCol
                            width: trayFlick.width

                            // submenu header: click to go back one level
                            Item {
                                id: trayBack
                                visible: uiRef.trayStack.length > 0
                                width: trayCol.width
                                height: visible ? 26 : 0
                                Rectangle {
                                    anchors.fill: parent
                                    radius: 8
                                    color: backMa.containsMouse ? barRef.accent : "transparent"
                                }
                                Text {
                                    x: 12
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width - 24
                                    elide: Text.ElideRight
                                    textFormat: Text.PlainText
                                    text: "\u2039  " + (uiRef.trayStack.length > 0 ? trayPop.clean(uiRef.trayStack[uiRef.trayStack.length - 1].text) : "")
                                    color: backMa.containsMouse ? "white" : panelPalRef.fg
                                    font.family: barRef.fontForWeight(Font.DemiBold, panelPalRef.fam); font.pixelSize: 13; font.weight: Font.DemiBold
                                }
                                MouseArea {
                                    id: backMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    onClicked: uiRef.trayStack = uiRef.trayStack.slice(0, uiRef.trayStack.length - 1)
                                }
                            }
                            Item {
                                visible: trayBack.visible
                                width: trayCol.width; height: visible ? 11 : 0
                                Rectangle { anchors.verticalCenter: parent.verticalCenter; x: 8; width: parent.width - 16; height: 1; color: panelPalRef.sep }
                            }

                            Repeater {
                                model: trayOpener.children
                                delegate: Item {
                                    id: te
                                    required property var modelData
                                    required property int index
                                    readonly property bool isSep: modelData.isSeparator
                                    readonly property bool live: !isSep && modelData.enabled
                                    readonly property bool hot: live && uiRef.trayKbIdx === index
                                    width: trayCol.width
                                    height: isSep ? 11 : 26

                                    Rectangle {
                                        visible: te.isSep
                                        anchors.verticalCenter: parent.verticalCenter
                                        x: 8; width: parent.width - 16; height: 1
                                        color: panelPalRef.sep
                                    }
                                    Rectangle {
                                        visible: te.hot
                                        anchors.fill: parent
                                        radius: 8
                                        color: barRef.accent
                                    }
                                    // check mark / radio dot / app-provided icon
                                    Text {
                                        visible: !te.isSep && te.modelData.buttonType !== QsMenuButtonType.None && te.modelData.checkState === Qt.Checked
                                        x: 10
                                        anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: te.modelData.buttonType === QsMenuButtonType.RadioButton ? I18n.tr("\u25CF") : "\u2713"
                                        color: te.hot ? "white" : (te.live ? panelPalRef.fg : panelPalRef.fg2)
                                        font.family: barRef.fontForWeight(Font.Normal, panelPalRef.fam)
                                        font.pixelSize: te.modelData.buttonType === QsMenuButtonType.RadioButton ? 8 : 13
                                    }
                                    Image {
                                        id: trayMenuImg
                                        visible: !te.isSep && te.modelData.buttonType === QsMenuButtonType.None && te.modelData.icon !== ""
                                        x: 10
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 16; height: 16
                                        source: te.modelData.icon
                                        sourceSize: Qt.size(32, 32)
                                        fillMode: Image.PreserveAspectFit
                                        opacity: te.live ? 1 : 0.4
                                    }
                                    Glyph {
                                        visible: !te.isSep && te.modelData.buttonType === QsMenuButtonType.None && te.modelData.icon !== "" && trayMenuImg.status === Image.Error
                                        x: 10
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 14; height: 14
                                        kind: "monitor"
                                        color: te.hot ? "white" : (te.live ? panelPalRef.fg : panelPalRef.fg2)
                                        opacity: te.live ? 1 : 0.4
                                    }
                                    Text {
                                        visible: !te.isSep
                                        x: trayPop.hasLead ? 32 : 12
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: parent.width - x - 12 - (te.modelData.hasChildren ? 14 : 0)
                                        elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: te.isSep ? "" : trayPop.clean(te.modelData.text)
                                        color: te.hot ? "white" : (te.live ? panelPalRef.fg : panelPalRef.fg2)
                                        font.family: barRef.fontForWeight(Font.Normal, panelPalRef.fam)
                                        font.pixelSize: 13
                                    }
                                    Text {
                                        visible: !te.isSep && te.modelData.hasChildren
                                        anchors.right: parent.right
                                        anchors.rightMargin: 10
                                        anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: "\u203A"
                                        color: te.hot ? "white" : panelPalRef.fg2
                                        font.family: barRef.fontForWeight(Font.Normal, panelPalRef.fam); font.pixelSize: 15
                                    }
                                    MouseArea {
                                        id: tma
                                        anchors.fill: parent
                                        enabled: te.live
                                        hoverEnabled: true
                                        onContainsMouseChanged: if (containsMouse) uiRef.trayKbIdx = te.index; else if (uiRef.trayKbIdx === te.index) uiRef.trayKbIdx = -1
                                        onClicked: {
                                            if (te.modelData.hasChildren) {
                                                uiRef.trayStack = uiRef.trayStack.concat([te.modelData]);
                                            } else {
                                                te.modelData.triggered();
                                                uiRef.pop = "";
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
