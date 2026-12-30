import QtQuick
import "MenuBar.js" as MenuBar

// The keyboard for open menus and popovers. MacBarScreen.qml loads it with the first key and forwards to it.
QtObject {
    property var uiCtx: null
    property var barRef: null
    property var menuPopL: null
    property var menuTitleRep: null

    // Tab / Shift+Tab walk the Control Center controls in reading order (row, then column)
    function ccStep(d) {
        var it = (barRef.ccPlan.items || []).slice().sort(function (a, b) { return a.row - b.row || a.col - b.col; });
        if (it.length === 0) return;
        var at = -1;
        for (var i = 0; i < it.length; i++) if (it[i].id === uiCtx.ccKbId) at = i;
        uiCtx.ccKbId = it[at < 0 ? (d > 0 ? 0 : it.length - 1) : ((at + d) % it.length + it.length) % it.length].id;
    }
    function menuActivate() {
        var m = (barRef.loaderProp(menuPopL, "activeItems") || [])[uiCtx.menuKbIdx];
        if (!m || m.kind === "sep" || m.disabled === true) return;
        if (Array.isArray(m.children) && m.children.length > 0) {
            uiCtx.menuSubStack = uiCtx.menuSubStack.concat([{ title: m.label, items: m.children }]);
            uiCtx.menuStep(1);
            return;
        }
        if (m.confirm === true && uiCtx.armed !== m.label) { uiCtx.armed = m.label; return; }
        var run = m.run;
        uiCtx.pop = "";
        if (run) run();
    }
    function menuSwitch(d) {
        var ids = [];
        for (var i = 0; i < menuTitleRep.count; i++) ids.push(barRef.repItem(menuTitleRep, i).modelData.id);
        var to = ids.indexOf(MenuBar.adjacentMenuTitle(ids, uiCtx.pop, d));
        if (to >= 0) uiCtx.hoverPop(ids[to], barRef.repItem(menuTitleRep, to).mapToItem(uiCtx, 0, 0).x);
    }
    function popKey(ev) {
        var k = ev.key;
        if (k === Qt.Key_Escape) {
            var esc = MenuBar.popEscapeAction({
                pop: uiCtx.pop,
                ccEdit: uiCtx.ccEdit,
                ccQuery: uiCtx.ccQuery,
                ccPage: uiCtx.ccPage,
                wifiPrompt: uiCtx.wifiPrompt,
                isMenu: uiCtx.isMenu,
                menuSubDepth: uiCtx.menuSubStack.length,
                trayDepth: uiCtx.trayStack.length
            });
            if (esc === "closeWifiPrompt") uiCtx.wifiPrompt = "";
            else if (esc === "clearCcQuery") uiCtx.ccQuery = "";
            else if (esc === "exitCcEdit") { uiCtx.ccEdit = false; uiCtx.forceActiveFocus(); }
            else if (esc === "exitCcPage") { uiCtx.ccPage = ""; uiCtx.forceActiveFocus(); }
            else if (esc === "popMenuSub") uiCtx.menuSubStack = uiCtx.menuSubStack.slice(0, uiCtx.menuSubStack.length - 1);
            else if (esc === "popTraySub") uiCtx.trayStack = uiCtx.trayStack.slice(0, uiCtx.trayStack.length - 1);
            else uiCtx.pop = "";
        } else if (uiCtx.pop === "tray") {            // status-item menu: same keys as the app menus
            var tp = uiCtx.trayNav;
            if (!tp) return;
            if (k === Qt.Key_Down) tp.trayStep(1);
            else if (k === Qt.Key_Up) tp.trayStep(-1);
            else if (k === Qt.Key_Return || k === Qt.Key_Enter || k === Qt.Key_Space) tp.trayActivate(false);
            else if (k === Qt.Key_Right) tp.trayActivate(true);
            else if (k === Qt.Key_Left && uiCtx.trayStack.length > 0) uiCtx.trayStack = uiCtx.trayStack.slice(0, uiCtx.trayStack.length - 1);
            else return;
        } else if (uiCtx.pop === "cal") {             // calendar: arrows page through the months
            if (k === Qt.Key_Left) uiCtx.shiftMonth(-1);
            else if (k === Qt.Key_Right) uiCtx.shiftMonth(1);
            else return;
        } else if (uiCtx.pop === "cc" && uiCtx.ccPage === "" && !uiCtx.ccEdit) {
            if (k === Qt.Key_Tab) ccStep(1);
            else if (k === Qt.Key_Backtab) ccStep(-1);
            else if ((k === Qt.Key_Return || k === Qt.Key_Enter || k === Qt.Key_Space) && uiCtx.ccKbId !== "") uiCtx.ccKbFire++;
            else if ((k === Qt.Key_Left || k === Qt.Key_Right) && uiCtx.ccKbId !== "") uiCtx.ccKbStep(k === Qt.Key_Right ? 1 : -1);
            else return;
        } else if (!uiCtx.isMenu || barRef.loaderProp(menuPopL, "showingHelpSearch")) return;
        else if (k === Qt.Key_Down) uiCtx.menuStep(1);
        else if (k === Qt.Key_Up) uiCtx.menuStep(-1);
        else if (k === Qt.Key_Return || k === Qt.Key_Enter || k === Qt.Key_Space) menuActivate();
        else if (k === Qt.Key_Right) {
            var m = (barRef.loaderProp(menuPopL, "activeItems") || [])[uiCtx.menuKbIdx];
            if (m && Array.isArray(m.children) && m.children.length > 0) menuActivate();
            else menuSwitch(1);
        } else if (k === Qt.Key_Left) {
            if (uiCtx.menuSubStack.length > 0) uiCtx.menuSubStack = uiCtx.menuSubStack.slice(0, uiCtx.menuSubStack.length - 1);
            else menuSwitch(-1);
        } else return;
        ev.accepted = true;
    }
}
