import QtQuick
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts

                Item {
    property var barRef: null
    property var uiRef: null
    property var panelPalRef: null
                    id: menuPop
                    z: 10
                    readonly property var activeItems: uiRef.menuSubStack.length > 0
                                                       ? uiRef.menuSubStack[uiRef.menuSubStack.length - 1].items
                                                       : uiRef.menuModel
                    readonly property bool showingHelpSearch: uiRef.pop === "help" && uiRef.helpQuery.trim() !== ""
                    // as wide as the longest label needs (like macOS), within sensible limits
                    FontMetrics { id: menuFm; font.family: Fonts.forWeight(Font.Normal, "Open Runde"); font.pixelSize: 13 }
                    FontMetrics { id: menuScFm; font.family: Fonts.forWeight(Font.Normal, "Open Runde"); font.pixelSize: 12 }
                    readonly property real labelW: {
                        var w = 0, items = activeItems || [];
                        for (var i = 0; i < items.length; i++) {
                            var m = items[i];
                            if (!m || m.kind === "sep") continue;
                            var tail = Array.isArray(m.children) && m.children.length > 0 ? 18 : (m.shortcut ? menuScFm.advanceWidth(m.shortcut) + 12 : 0);
                            w = Math.max(w, menuFm.advanceWidth(I18n.tr(m.label)) + tail);
                        }
                        return Math.ceil(w) + (uiRef.menuLead ? 28 : 12) + 12 + 2;
                    }
                    width: Math.max(uiRef.pop === "help" ? 292 : 260, Math.min(420, labelW + 12))
                    height: Math.min(menuCol.height + 14, Math.max(40, barRef.popRoom - 16))
                    // the Help search box lives in this file, so the dropdown focuses it itself when Help opens:
                    // in the same turn, a later focus loses the first key (E2E S21)
                    function focusHelpSearch() {
                        if (uiRef && uiRef.pop === "help") helpSearchInput.forceActiveFocus();
                    }
                    Component.onCompleted: if (uiRef && uiRef.pop === "help") Qt.callLater(focusHelpSearch)
                    // Help search: the highlighted result; Up/Down and the pointer move it, Return runs it
                    property int hitIdx: 0
                    function hitStep(d) {
                        var n = uiRef.helpSearchHits.length;
                        if (n === 0) return;
                        hitIdx = (Math.min(hitIdx, n - 1) + d + n) % n;
                        ensureVisible(hitRep.itemAt(hitIdx));
                    }
                    function runHit(idx) {
                        var hit = uiRef.helpSearchHits[idx];
                        if (!hit) return;
                        var run = hit.item ? hit.item.run : null;
                        uiRef.pop = "";
                        if (run) run();
                    }
                    // the focused search box gets Return first: without a query it belongs to the highlighted menu row
                    function helpReturn() {
                        if (showingHelpSearch) runHit(Math.min(hitIdx, uiRef.helpSearchHits.length - 1));
                        else uiRef.menuActivate();
                    }
                    function ensureKbVisible() {
                        ensureVisible(menuRep.itemAt(uiRef ? uiRef.menuKbIdx : -1));
                    }
                    function ensureVisible(item) {
                        if (!item) return;
                        var top = menuCol.mapFromItem(item, 0, 0).y;
                        var bot = top + item.height;
                        if (top < menuFlick.contentY) {
                            menuFlick.contentY = Math.max(0, top);
                        } else if (bot > menuFlick.contentY + menuFlick.height) {
                            menuFlick.contentY = Math.min(Math.max(0, menuFlick.contentHeight - menuFlick.height), bot - menuFlick.height);
                        }
                    }
                    Connections {
                        target: uiRef
                        function onMenuKbIdxChanged() { menuPop.ensureKbVisible(); }
                        function onPopChanged() { if (uiRef.isMenu) menuFlick.contentY = 0; if (uiRef.pop === "help") Qt.callLater(menuPop.focusHelpSearch); }
                        function onMenuSubStackChanged() { menuFlick.contentY = 0; }
                        function onHelpQueryChanged() { menuPop.hitIdx = 0; menuFlick.contentY = 0; }
                    }
                    x: Math.max(6, Math.min(uiRef.width - width * barRef.barPopupScale - 6, uiRef.menuDropX - 4))
                    y: barRef.barH + 3
                    opacity: uiRef.isMenu ? 1 : 0
                    visible: opacity > 0
                    scale: barRef.barPopupScale * (uiRef.isMenu ? 1 : 0.97)
                    transformOrigin: Item.TopLeft
                    Behavior on opacity { NumberAnimation { duration: 90 } }
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                    LGlass {
                        barCtx: barRef
                        anchors.fill: parent
                        backdrop: uiRef.glassSrc
                        shaderUrl: barRef.glassShaderUrl
                        liquid: barRef.liquidActive
                        dark: barRef.panelDarkMode
                        bx: menuPop.x; by: menuPop.y
                        capScale: barRef.barPopupScale
                        magnifyMul: 0
                        refreshOnResize: true
                        shadowAmt: 0
                        flatInner: 1
                        rimTint: 1
                        ringW: 1.4
                        cornerR: 14
                        tint: barRef.panelDarkMode ? Math.max(barRef.glassOpacity, 0.55 * Math.min(1, barRef.glassIntensity)) : barRef.glassOpacity
                        thickness: 22
                        strength: 0.55 * barRef.glassLiquid
                        rim: barRef.glassRim
                        grain: barRef.glassGrain
                        blur: 41
                        veil: 1.3 * barRef.glassIntensity
                        debug: barRef.glassDebug
                        onShaderError: barRef.glassState = "failed"
                    }
                    MenuBorder {
                        id: menuBorder
                        z: 2
                        anchors.fill: parent
                        cornerR: 14
                        dark: barRef.panelDarkMode
                        tint: barRef.menuBorderColor
                    }
                    Flickable {
                        id: menuFlick
                        x: 6; y: 7
                        width: parent.width - 12
                        height: Math.max(0, parent.height - 14)
                        contentWidth: width
                        contentHeight: menuCol.height
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        interactive: contentHeight > height
                    Column {
                        id: menuCol
                        width: menuFlick.width

                        // Searchable Help box (macOS Help menu)
                        Item {
                            visible: uiRef.pop === "help"
                            width: menuCol.width
                            height: visible ? 34 : 0
                            Rectangle {
                                x: 6; y: 3
                                width: parent.width - 12; height: 26; radius: 7
                                color: barRef.panelDarkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.07)
                                border.width: 1
                                border.color: helpSearchInput.activeFocus ? barRef.accent : panelPalRef.sep
                                Glyph { x: 8; anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; kind: "search"; color: panelPalRef.fg2 }
                                TextInput {
                                    id: helpSearchInput
                                    anchors.fill: parent
                                    anchors.leftMargin: 26; anchors.rightMargin: 22
                                    verticalAlignment: TextInput.AlignVCenter
                                    clip: true
                                    color: panelPalRef.fg
                                    selectionColor: barRef.accent
                                    font.family: Fonts.forWeight(Font.Normal, "Open Runde")
                                    font.pixelSize: 12
                                    text: uiRef.helpQuery
                                    onTextEdited: uiRef.helpQuery = text
                                    Keys.onEscapePressed: { if (uiRef.helpQuery !== "") uiRef.helpQuery = ""; else uiRef.pop = ""; }
                                    Keys.onReturnPressed: menuPop.helpReturn()
                                    Keys.onEnterPressed: menuPop.helpReturn()
                                    Keys.onUpPressed: ev => { if (menuPop.showingHelpSearch) menuPop.hitStep(-1); else ev.accepted = false; }
                                    Keys.onDownPressed: ev => { if (menuPop.showingHelpSearch) menuPop.hitStep(1); else ev.accepted = false; }
                                }
                                Text {
                                    visible: uiRef.helpQuery === ""
                                    x: 26; anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Search menu items\u2026")
                                    color: panelPalRef.fg2
                                    font.family: Fonts.forWeight(Font.Normal, "Open Runde")
                                    font.pixelSize: 12
                                }
                            }
                        }

                        // Search results when typing in Help menu
                        Repeater {
                            id: hitRep
                            model: menuPop.showingHelpSearch ? uiRef.helpSearchHits : []
                            delegate: Item {
                                id: hHit
                                required property var modelData
                                required property int index
                                readonly property bool hot: menuPop.hitIdx === index
                                width: menuCol.width
                                height: 34
                                Rectangle {
                                    visible: hHit.hot
                                    anchors.fill: parent; radius: 6
                                    color: barRef.accent
                                }
                                Column {
                                    x: 10; anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width - 20 - (hSc.visible ? hSc.implicitWidth + 8 : 0)
                                    spacing: 0
                                    Text {
                                        width: parent.width; elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: hHit.modelData.label
                                        color: hHit.hot ? "white" : panelPalRef.fg
                                        font.family: Fonts.forWeight(Font.DemiBold, "Open Runde")
                                        font.pixelSize: 12; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        width: parent.width; elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: hHit.modelData.path
                                        color: hHit.hot ? Qt.rgba(1, 1, 1, 0.8) : panelPalRef.fg2
                                        font.family: Fonts.forWeight(Font.Normal, "Open Runde")
                                        font.pixelSize: 10
                                    }
                                }
                                Text {
                                    id: hSc
                                    visible: hHit.modelData.shortcut !== ""
                                    anchors.right: parent.right; anchors.rightMargin: 10
                                    anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: hHit.modelData.shortcut
                                    color: hHit.hot ? Qt.rgba(1, 1, 1, 0.85) : panelPalRef.fg2
                                    font.family: Fonts.forWeight(Font.Normal, "Open Runde")
                                    font.pixelSize: 11
                                }
                                MouseArea {
                                    anchors.fill: parent; hoverEnabled: true
                                    onPositionChanged: menuPop.hitIdx = hHit.index      // only on real movement, so the arrows keep control
                                    onClicked: menuPop.runHit(hHit.index)
                                }
                            }
                        }
                        Item {
                            visible: menuPop.showingHelpSearch && uiRef.helpSearchHits.length === 0
                            width: menuCol.width; height: visible ? 28 : 0
                            Text {
                                anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: I18n.tr("No matching menu items")
                                color: panelPalRef.fg2
                                font.family: Fonts.forWeight(Font.Normal, "Open Runde")
                                font.pixelSize: 12
                            }
                        }

                        // Submenu back row (for nested DBusMenu trees)
                        Item {
                            visible: !menuPop.showingHelpSearch && uiRef.menuSubStack.length > 0
                            width: menuCol.width; height: visible ? 28 : 0
                            Rectangle { visible: subBackMa.containsMouse; anchors.fill: parent; radius: 6; color: barRef.accent }
                            Glyph { x: 8; anchors.verticalCenter: parent.verticalCenter; width: 12; height: 12; kind: "chevL"; color: subBackMa.containsMouse ? "white" : panelPalRef.fg2 }
                            Text {
                                x: 24; anchors.verticalCenter: parent.verticalCenter
                                width: parent.width - 32; elide: Text.ElideRight
                                textFormat: Text.PlainText
                                text: uiRef.menuSubStack.length > 0 ? uiRef.menuSubStack[uiRef.menuSubStack.length - 1].title : ""
                                color: subBackMa.containsMouse ? "white" : panelPalRef.fg
                                font.family: Fonts.forWeight(Font.DemiBold, "Open Runde")
                                font.pixelSize: 12; font.weight: Font.DemiBold
                            }
                            MouseArea {
                                id: subBackMa
                                anchors.fill: parent; hoverEnabled: true
                                onClicked: uiRef.menuSubStack = uiRef.menuSubStack.slice(0, uiRef.menuSubStack.length - 1)
                            }
                        }

                        Repeater {
                            id: menuRep
                            model: menuPop.showingHelpSearch ? [] : menuPop.activeItems
                            delegate: Item {
                                id: it
                                required property var modelData
                                required property int index
                                readonly property bool isSep: modelData.kind === "sep"
                                readonly property bool hasSub: !isSep && Array.isArray(modelData.children) && modelData.children.length > 0
                                readonly property bool armedNow: !isSep && modelData.confirm === true && uiRef.armed === modelData.label
                                readonly property bool off: !isSep && modelData.disabled === true
                                readonly property bool hot: !isSep && !off && uiRef.menuKbIdx === index
                                width: menuCol.width
                                height: isSep ? 11 : 26

                                Rectangle {
                                    visible: it.isSep
                                    anchors.verticalCenter: parent.verticalCenter
                                    x: 8; width: parent.width - 16; height: 1
                                    color: panelPalRef.sep
                                }
                                Rectangle {
                                    visible: it.hot
                                    anchors.fill: parent
                                    radius: 8                   // concentric: the menu's 14 minus its 6 px inset
                                    color: it.armedNow ? "#FF453A" : barRef.accent
                                }
                                Glyph {
                                    visible: !it.isSep && it.modelData.glyph !== undefined
                                    x: 10
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 15; height: 15
                                    kind: it.modelData.glyph !== undefined ? it.modelData.glyph : ""
                                    color: it.hot ? "white" : (it.off ? panelPalRef.fg2 : panelPalRef.fg)
                                }
                                Text {
                                    visible: !it.isSep && it.modelData.checked === true
                                    x: 11
                                    anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: "\u2713"
                                    color: it.hot ? "white" : panelPalRef.fg
                                    font.family: Fonts.forWeight(Font.Normal, "Open Runde")
                                    font.pixelSize: 13
                                    font.weight: Font.Normal
                                }
                                Text {
                                    visible: !it.isSep
                                    x: uiRef.menuLead ? 28 : 12
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width - x - 12 - (sc.visible ? sc.implicitWidth + 12 : (it.hasSub ? 18 : 0))
                                    elide: Text.ElideRight
                                    textFormat: Text.PlainText
                                    text: it.isSep ? "" : (it.armedNow ? I18n.tr("Click again to confirm") : I18n.tr(it.modelData.label))
                                    color: it.hot ? "white" : (it.off ? panelPalRef.fg2 : panelPalRef.fg)
                                    font.family: Fonts.forWeight(Font.Normal, "Open Runde")
                                    font.pixelSize: 13
                                    font.weight: Font.Normal
                                }
                                Glyph {
                                    visible: it.hasSub
                                    anchors.right: parent.right; anchors.rightMargin: 10
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 11; height: 11; kind: "chevR"
                                    color: it.hot ? "white" : panelPalRef.fg2
                                }
                                Text {
                                    id: sc
                                    visible: !it.isSep && !it.hasSub && it.modelData.shortcut !== undefined && it.modelData.shortcut !== ""
                                    anchors.right: parent.right
                                    anchors.rightMargin: 12
                                    anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: it.isSep ? "" : (it.modelData.shortcut || "")
                                    color: it.hot ? Qt.rgba(1, 1, 1, 0.8) : panelPalRef.fg2
                                    font.family: Fonts.forWeight(Font.Normal, "Open Runde")
                                    font.pixelSize: 12
                                    font.weight: Font.Normal
                                }
                                MouseArea {
                                    id: ima
                                    anchors.fill: parent
                                    enabled: !it.isSep && !it.off
                                    hoverEnabled: true
                                    onEntered: uiRef.menuKbIdx = it.index
                                    onExited: if (uiRef.menuKbIdx === it.index) uiRef.menuKbIdx = -1
                                    onClicked: {
                                        if (it.hasSub) {
                                            uiRef.menuSubStack = uiRef.menuSubStack.concat([{ title: it.modelData.label, items: it.modelData.children }]);
                                            return;
                                        }
                                        if (it.modelData.confirm === true && uiRef.armed !== it.modelData.label) {
                                            uiRef.armed = it.modelData.label;
                                            return;
                                        }
                                        var run = it.modelData.run;
                                        uiRef.pop = "";
                                        if (run) run();
                                    }
                                }
                            }
                        }
                    }
                    }
                }
