import QtQuick
import Quickshell
import "Spotlight.js" as Spotlight

// Spotlight's modes, keys and action panel. MacBarScreen.qml loads it the first time Spotlight is used and forwards to it;
// the state (spMode, spQuery, spSel, ...) stays on uiCtx, the bar window's ui item.
QtObject {
    property var uiCtx: null
    property var barRef: null

    function spSetMode(m) {
        uiCtx.spMode = m; uiCtx.spQuery = ""; uiCtx.spSel = 0; uiCtx.armed = ""; uiCtx.clipMenu = false; uiCtx.spScope = "all"; uiCtx.spAppCat = ""; uiCtx.spDirect = false;
        spCloseActions();
        var su = uiCtx.spotPanel();
        if (su) su.clearSearchInputs();
        if (m === "clip") barRef.clipRefresh();
        if (m === "files") barRef.loadRecents();
        if (m === "emoji") { barRef.emojiEnsure(); uiCtx.emCat = barRef.emojiRecent.length > 0 ? 0 : 1; }
        if (su) su.focusSearch();
    }
    // Back to the plain search pill with nothing typed, without grabbing focus (used once Spotlight has finished closing,
    // so the next open starts from the home layout instead of collapsing the Apps / Clipboard / Emoji panel while it fades in)
    function spResetClosed() {
        var su = uiCtx.spotPanel();
        // the content providers forget the closed session's query too, so reopening shows no stale rows
        if (typeof barRef.spotContent !== "undefined" && barRef.spotContent) barRef.spotContent.request("");
        barRef.stopSpotlightSearchClients();
        if (uiCtx.spMode === "home" && uiCtx.spQuery === "" && (su ? su.searchTextEmpty() : true) && !uiCtx.clipMenu && uiCtx.armed === "" && uiCtx.spScope === "all" && uiCtx.spAppCat === "") return;
        uiCtx.spMode = "home"; uiCtx.spQuery = ""; uiCtx.spSel = 0; uiCtx.spExpanded = ({}); uiCtx.armed = ""; uiCtx.clipMenu = false; uiCtx.spScope = "all"; uiCtx.spAppCat = "";
        spCloseActions();
        if (su) su.clearSearchInputs();
    }
    function spEscape() {
        if (typeof barRef.spotContent !== "undefined" && barRef.spotContent && (barRef.spotContent.asking || barRef.spotContent.confirming)) barRef.spotContent.cancelAsk();
        if (uiCtx.spActionOpen) { spCloseActions(); return; }
        if (barRef.spotContent && barRef.spotContent.voiceState) { barRef.spotContent.voiceCancel(); return; }
        if (uiCtx.spDirect) uiCtx.pop = "";      // keep the mode: the panel fades out as it is (spResetClosed resets it afterwards)
        else if (uiCtx.clipMenu) uiCtx.clipMenu = false;
        else if (uiCtx.spQuery !== "") { var su = uiCtx.spotPanel(); if (su) su.clearSearchInputs(); uiCtx.spQuery = ""; }
        else if (uiCtx.spMode !== "home") spSetMode("home");
        else uiCtx.pop = "";
    }
    function spMove(d) {
        var n = uiCtx.spResults.length;
        if (n > 0) uiCtx.spSel = (Math.min(uiCtx.spSel, n - 1) + d + n) % n;
        if (uiCtx.spActionOpen) { uiCtx.spActionSel = 0; uiCtx.spActionArmed = ""; }
    }
    function spActivate(i) {
        var it = uiCtx.spResults[i];
        if (!it || !it.run || it.hint) return;      // placeholder rows ("No Results", "Searching files…") keep Spotlight open
        if (it.confirm === true && uiCtx.armed !== it.title) { uiCtx.armed = it.title; return; }
        if (it.keepOpen !== true) uiCtx.pop = "";
        it.run();
    }
    // Platform callbacks for Spotlight.js's pure actionsFor(): the panel itself only knows labels and glyphs.
    function spotActionsFor(it) {
        if (!it) return [];
        return Spotlight.actionsFor(it, {
            copy: function (t) { barRef.copyWithFeedback(String(t)); },
            paste: function (t) { var b = barRef.spotlightBackend(); if (b) b.copyThenPaste(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", String(t)], true); },
            openPath: function (p) { barRef.openPath(p); },
            revealPath: function (p) { barRef.revealPath(p); },
            openWith: function (p) { barRef.openWithPath(p); },
            trash: function (p) { barRef.trashPath(p); },
            launch: function (e) { barRef.launchApp(e); },
            launchNew: function (e) { barRef.launchAppNew(e); },
            copyAppPath: function (e) { barRef.copyWithFeedback(barRef.desktopFileFor(e)); },
            insertClip: function (en) { barRef.clipPick(en, undefined); },
            copyEmoji: function (ch) { Quickshell.execDetached(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", String(ch)]); }
        });
    }
    function spOpenActions() {
        if (uiCtx.spResults.length === 0) return;
        uiCtx.spActionTarget = uiCtx.spResults[Math.min(uiCtx.spSel, uiCtx.spResults.length - 1)];
        if (uiCtx.spMode === "emoji") uiCtx.spEmojiForActions = uiCtx.spActionTarget;
        uiCtx.spActionSel = 0; uiCtx.spActionArmed = ""; uiCtx.spActionOpen = true;
    }
    function spCloseActions() { uiCtx.spActionOpen = false; uiCtx.spActionTarget = null; uiCtx.spActionSel = 0; uiCtx.spActionArmed = ""; }
    // "ask": the search field with "? " typed; "voice": the microphone, then the spoken question is asked
    function spAsk(want) {
        if (want === "ask" && barRef.spotContent.chat && barRef.spotContent.chat.count > 0 && uiCtx.spMode !== "ask") spSetMode("ask");      // back to the conversation
        if (uiCtx.spMode === "ask" && want === "ask") { var open = uiCtx.spotPanel(); if (open) open.focusSearch(); return; }
        if (uiCtx.spMode !== "home") spSetMode("home");
        uiCtx.spScope = "all";
        var su = uiCtx.spotPanel();
        if (su) { if (want === "ask") su.setSearch("? "); else su.clearSearchInputs(); su.focusSearch(); }
        if (want === "voice") barRef.spotContent.voiceStart(function (text) {
            var panel = uiCtx.spotPanel();
            if (uiCtx.pop !== "spot" || !panel) return;
            panel.setSearch("? " + text);
            barRef.spotContent.ask(barRef.spotContent.question(uiCtx.spQuery), "");
        });
    }
    // the conversation: Return sends (an empty field confirms a pending close), Shift+Return stays a line break
    function spAskSend() {
        var su = uiCtx.spotPanel(), text = su ? su.takeAgentText() : "", content = barRef.spotContent;
        if (text === "") { if (content.confirming) content.confirmClose(); }
        else if (content.aiEnabled) content.ask(content.question(text), content.contextMode(text));
        else { uiCtx.pop = ""; barRef.openSettings("menubar"); }
    }
    function spNewChat() { barRef.spotContent.newChat(); spSetMode("home"); }
    function spAskKey(ev) {
        var k = ev.key, ctrl = ev.modifiers & Qt.ControlModifier, su = uiCtx.spotPanel();
        if (k === Qt.Key_Escape) {
            if (barRef.spotContent.asking || barRef.spotContent.confirming) barRef.spotContent.cancelAsk();
            else uiCtx.pop = "";
        }
        else if ((k === Qt.Key_Return || k === Qt.Key_Enter) && !(ev.modifiers & Qt.ShiftModifier)) { if (!ev.isAutoRepeat) spAskSend(); }
        else if (ctrl && k === Qt.Key_N) spNewChat();
        else if (su && (k === Qt.Key_PageUp || k === Qt.Key_PageDown)) su.scrollAgent(k === Qt.Key_PageUp ? -1 : 1);
        else return;
        ev.accepted = true;
    }
    function spToggleActions() { if (uiCtx.spActionOpen) spCloseActions(); else spOpenActions(); }
    function spMoveAction(d) {
        var n = uiCtx.spActionItems.length;
        if (n === 0) return;
        uiCtx.spActionSel = (Math.max(0, Math.min(uiCtx.spActionSel, n - 1)) + d + n) % n;
        uiCtx.spActionArmed = "";
    }
    function spRunAction(i) {
        var a = uiCtx.spActionItems[i];
        if (!a) return;
        if (a.destructive === true && uiCtx.spActionArmed !== a.id) { uiCtx.spActionArmed = a.id; return; }   // second Return confirms
        spCloseActions();
        if (a.id !== "copy-path" && a.id !== "copy" && a.id !== "copy-value" && a.id !== "copy-all" && a.id !== "copy-title" && a.id !== "copy-sub" && a.id !== "copy-app-path") uiCtx.pop = "";
        a.run();
    }
    function spEnter() {
        if (uiCtx.spMode === "apps") {
            var r = barRef.searchApps(uiCtx.spQuery);
            if (r.length > 0) { uiCtx.pop = ""; barRef.launchApp(r[0]); }
        } else if (uiCtx.spMode === "emoji") {
            var em = uiCtx.spResults[Math.min(uiCtx.spSel, uiCtx.spResults.length - 1)];
            if (em) { uiCtx.pop = ""; barRef.emojiPick(em); }
        } else spActivate(Math.min(uiCtx.spSel, uiCtx.spResults.length - 1));
    }
    function spKey(ev) {
        var k = ev.key, n = uiCtx.spResults.length;
        // the action panel is modal while it is open: it takes the arrows, Return, Esc and Ctrl+K
        if (uiCtx.spActionOpen) {
            if (k === Qt.Key_Escape || ((ev.modifiers & Qt.ControlModifier) && k === Qt.Key_K)) { spCloseActions(); ev.accepted = true; }
            else if (k === Qt.Key_Down) { spMoveAction(1); ev.accepted = true; }
            else if (k === Qt.Key_Up) { spMoveAction(-1); ev.accepted = true; }
            else if (k === Qt.Key_Return || k === Qt.Key_Enter) { spRunAction(uiCtx.spActionSel); ev.accepted = true; }
            else if (k === Qt.Key_Tab || k === Qt.Key_Backtab) { spCloseActions(); ev.accepted = true; }
            return;
        }
        if (uiCtx.spMode === "ask") { spAskKey(ev); return; }
        if (k === Qt.Key_Escape) { spEscape(); ev.accepted = true; }
        else if ((ev.modifiers & Qt.ControlModifier) && k === Qt.Key_K) { spOpenActions(); ev.accepted = true; }
        else if (k === Qt.Key_Tab && !uiCtx.spFull && uiCtx.spResults.length > 0) { spOpenActions(); ev.accepted = true; }
        else if ((ev.modifiers & Qt.AltModifier) && (k === Qt.Key_Return || k === Qt.Key_Enter)) { spOpenActions(); ev.accepted = true; }
        // Backspace in an empty hot-word mode goes back to the plain search
        else if (k === Qt.Key_Backspace && uiCtx.spMode !== "home" && uiCtx.spQuery === "") { spSetMode("home"); ev.accepted = true; }
        else if ((ev.modifiers & Qt.ControlModifier) && (k === Qt.Key_Left || k === Qt.Key_Right) && spChipStep(k === Qt.Key_Right ? 1 : -1)) ev.accepted = true;
        else if (uiCtx.spMode === "emoji" && (k === Qt.Key_Left || k === Qt.Key_Right || k === Qt.Key_Up || k === Qt.Key_Down)) {
            var d = k === Qt.Key_Left ? -1 : (k === Qt.Key_Right ? 1 : (k === Qt.Key_Up ? -uiCtx.emCols : uiCtx.emCols));
            if (n > 0) uiCtx.spSel = Math.max(0, Math.min(n - 1, Math.min(uiCtx.spSel, n - 1) + d));
            ev.accepted = true;
        }
        else if (uiCtx.spMode === "emoji" && (k === Qt.Key_Tab || k === Qt.Key_Backtab)) {
            if (uiCtx.spQuery.trim() === "") { uiCtx.emCat = (uiCtx.emCat + (k === Qt.Key_Tab ? 1 : 9)) % 10; uiCtx.spSel = 0; }
            ev.accepted = true;
        }
        else if (k === Qt.Key_Down) { spMove(1); ev.accepted = true; }
        else if (k === Qt.Key_Up) { spMove(-1); ev.accepted = true; }
        else if (uiCtx.spMode === "clip" && k === Qt.Key_Delete) {
            if (n > 0) barRef.clipDelete(uiCtx.spResults[Math.min(uiCtx.spSel, n - 1)]);
            ev.accepted = true;
        }
        else if (ev.isAutoRepeat && (k === Qt.Key_Return || k === Qt.Key_Enter)) ev.accepted = true;      // a held key must not confirm
        else if (k === Qt.Key_Return || k === Qt.Key_Enter) {
            if (uiCtx.spMode === "clip" && (ev.modifiers & Qt.ShiftModifier) && n > 0) {
                var it = uiCtx.spResults[Math.min(uiCtx.spSel, n - 1)];
                uiCtx.pop = "";
                barRef.clipPick(it, false);       // Shift+Return: copy only, don't paste
            } else spEnter();
            ev.accepted = true;
        }
    }
    // Ctrl+Left/Right walks the chip row that is showing: scope chips over search results, category chips in Applications.
    // Returns false when no chip row is visible, so the key keeps its normal meaning (word jump in the field).
    function spChipStep(d) {
        if (uiCtx.spMode === "home" && uiCtx.spQuery.trim() !== "") {
            var i = uiCtx.spScopes.indexOf(uiCtx.spScopeEff), j = Math.max(0, Math.min(uiCtx.spScopes.length - 1, i + d));
            var su = uiCtx.spotPanel();
            if (j !== i && su) su.setScope(uiCtx.spScopes[j]);
            return true;
        }
        if (uiCtx.spMode === "apps" && uiCtx.spQuery.trim() === "") {
            var cats = [""].concat(barRef.appCatNames), c = cats.indexOf(uiCtx.spAppCat);
            uiCtx.spAppCat = cats[Math.max(0, Math.min(cats.length - 1, c + d))];
            return true;
        }
        return false;
    }
    function spToggleSection(name) {
        var o = {};
        for (var k in uiCtx.spExpanded) o[k] = uiCtx.spExpanded[k];
        o[name] = !o[name];
        uiCtx.spExpanded = o;
    }
}
