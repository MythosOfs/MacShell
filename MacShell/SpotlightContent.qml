import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "shared/I18n.js" as I18n
import "SearchCore.js" as SearchCore
import "ShellAiFastPath.js" as FastPath

// Spotlight app content (Helium bookmarks/history/tabs, windows, media, note contents) and the opt-in Shell AI.
// MacBar only calls items(q), isAsk(q) and askItems(q) from homeItems; everything else lives here.
Scope {
    id: sc

    property var bar: null

    readonly property var reFilePrefix: /^file:\/\//
    readonly property var reContextMode: /^@(screen|sel)\b/i
    readonly property var reAskOn: /^(?:\?\s*|ask\s+)\S/i
    readonly property var reAskOff: /^\?\s*\S/
    readonly property var rePrewarm: /^(?:\?\s*\S|\?\s+|ask\s+|@screen\b|@sel\b)/i
    readonly property var reLeadingWs: /^\s+/
    readonly property var reQuestionPrefix: /^(\?\s*|ask\s+|@screen\b[\s:,+-]*|@sel\b[\s:,+-]*)/i
    readonly property var reWrappedQuote: /^["“„](.*)["”“]$/
    readonly property var reWebUrl: /^https?:\/\/[^\s]+$/i
    readonly property var rePlayerName: /^[A-Za-z0-9_.\-]+$/
    readonly property var reSemanticSpaces: /\s+/
    readonly property var reSemanticTilde: /^~\s+/
    readonly property var reControlChars: /[\x00-\x1f\x7f]/g
    readonly property var reBadPathChars: /[\x00-\x1f\x7f]/
    readonly property var reDirsSplit: /[,\r\n]+/

    // ── app content: assets/spotlight-providers.py (persistent NDJSON client, 0 forks/keystroke) ──
    readonly property string providerScript: decodeURIComponent(String(Qt.resolvedUrl("assets/spotlight-providers.py")).replace(sc.reFilePrefix, ""))
    property string query: ""         // latest query asked for
    property string runFor: ""        // query of the running / last sent request
    property string resultsFor: ""    // query the hits belong to
    property var hits: []
    property var rows: []             // hits formatted once when the result arrives, not per items() binding evaluation
    property bool providerFailed: false
    property string failedFor: ""     // last query whose provider run crashed (avoids binding-driven crash loops)
    property bool providerClientReady: false
    property bool providerStopping: false
    property bool providerWarmed: false
    property int providerReqSeq: 0
    property int providerActiveReqId: 0
    property string providerPendingQuery: ""
    property bool panelOpen: false    // Spotlight is showing: the idle timer leaves the clients alone until it closes

    function request(q, fromBinding) {
        q = String(q || "").trim();
        if (q === query && !(fromBinding !== true && failedFor === q && q.length >= 2)) return;
        query = q;
        providerFailed = false;
        failedFor = "";
        if (q.length < 2) {
            providerActiveReqId = ++providerReqSeq;
            providerPendingQuery = "";
            hits = [];
            rows = [];
            resultsFor = q;
            debounce.stop();
            return;
        }
        debounce.restart();
    }
    function applyProviderHits(a, forQ) {
        sc.hits = Array.isArray(a) ? a : [];
        var rows = [];
        for (var i = 0; i < sc.hits.length; i++) {
            var h = sc.hits[i];
            if (!h || typeof h.title !== "string" || !sc.kindLabel[h.kind]) continue;
            rows.push({
                title: h.title,
                sub: I18n.tr(sc.kindLabel[h.kind]) + (h.sub ? " · " + h.sub : ""),
                glyph: sc.kindGlyph[h.kind],
                filePath: h.kind === "content" && h.action ? String(h.action.path || "") : undefined,
                kind: h.kind,
                run: sc.actionRun(h.action)
            });
        }
        sc.resultsFor = forQ;
        sc.rows = rows;
        sc.failedFor = "";
    }
    function sendProviderQuery(q) {
        if (!q || q.length < 2) return;
        sc.runFor = q;
        sc.providerActiveReqId = ++sc.providerReqSeq;
        clientIdleTimer.restart();
        try {
            providerProc.write(JSON.stringify({ id: sc.providerActiveReqId, op: "search", query: q }) + "\n");
        } catch (e) {
            sc.providerFailed = true;
            sc.providerClientReady = false;
            if (providerProc.running) providerProc.running = false;
        }
    }
    function dispatchProviderQuery() {
        if (sc.query.length < 2) return;
        sc.runFor = sc.query;
        sc.providerFailed = false;
        clientIdleTimer.restart();
        if (!providerProc.running) {
            sc.providerStopping = false;
            sc.providerClientReady = false;
            sc.providerPendingQuery = sc.runFor;
            providerProc.running = true;
            return;
        }
        if (!sc.providerClientReady) {
            sc.providerPendingQuery = sc.runFor;
            return;
        }
        sc.sendProviderQuery(sc.runFor);
    }
    function handleProviderLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { sc.providerFailed = true; return; }
        if (Array.isArray(msg)) {
            if (sc.query.length < 2) return;
            sc.providerFailed = false;
            sc.applyProviderHits(msg, sc.runFor);
            return;
        }
        if (!msg || typeof msg !== "object") { sc.providerFailed = true; return; }
        if (msg.type === "ready") {
            if (sc.providerStopping) return;
            sc.providerClientReady = true;
            var pq = sc.providerPendingQuery || sc.query;
            sc.providerPendingQuery = "";
            if (pq.length >= 2) sc.sendProviderQuery(pq);
            else if (sc.panelOpen && !sc.providerWarmed) {
                sc.providerWarmed = true;
                try { providerProc.write(JSON.stringify({ id: 0, op: "warm", warm: true }) + "\n"); } catch (e) {}
            }
            return;
        }
        if (msg.warm === true) return;
        if (msg.id !== undefined && Number(msg.id) !== sc.providerActiveReqId) return;
        if (sc.query.length < 2) return;
        if (msg.ok === true && Array.isArray(msg.result)) {
            sc.providerFailed = false;
            sc.applyProviderHits(msg.result, sc.runFor);
            if (sc.query.length >= 2 && sc.runFor !== sc.query) sc.sendProviderQuery(sc.query);
        } else {
            sc.providerFailed = true;
            if (sc.runFor === sc.query) sc.failedFor = sc.runFor;
        }
    }
    Timer {
        id: debounce
        interval: 25
        onTriggered: sc.dispatchProviderQuery()
    }
    Process {
        id: providerProc
        command: ["python3", "-S", "-B", "-I", sc.providerScript, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => sc.handleProviderLine(line) }
        onExited: (exitCode, exitStatus) => {
            var wasReady = sc.providerClientReady;
            var wasStopping = sc.providerStopping;
            sc.providerStopping = false;
            sc.providerClientReady = false;
            sc.providerPendingQuery = "";
            sc.providerWarmed = false;
            if (wasStopping) {
                sc.providerFailed = false;
                return;
            }
            var crashed = exitCode !== 0 || exitStatus !== 0 || sc.providerFailed;
            sc.providerFailed = false;
            if (sc.query.length >= 2 && sc.runFor !== sc.query) { debounce.restart(); return; }      // the user typed on: latest query wins
            // record crash without clearing query so binding re-evaluations never spin-loop on 60 ms retries.
            if (crashed && sc.runFor === sc.query) sc.failedFor = sc.runFor;
            else if (sc.runFor === sc.query && !wasReady) sc.failedFor = "";
        }
    }

    readonly property var kindLabel: ({ bookmark: "Bookmark", history: "History", tab: "Tab", window: "Window", media: "Media", content: "File Content" })
    readonly property var kindGlyph: ({ bookmark: "link", history: "clock", tab: "link", window: "layers", media: "play", content: "doc" })

    function isWebUrl(u) { return reWebUrl.test(String(u || "")); }

    function focusWindow(addr, ws, cls) {
        if (!bar) return;
        bar.swPending = { addr: String(addr || ""), ws: Number(ws) || 0, cls: String(cls || "") };
        focusTimer.restart();
    }
    // the Spotlight layer holds keyboard focus: dispatch the focus a moment after it closed (same as the switcher)
    Timer {
        id: focusTimer
        interval: 60
        onTriggered: {
            var t = sc.bar ? sc.bar.swPending : null;
            if (sc.bar) sc.bar.swPending = null;
            var lua = t && sc.bar ? sc.bar.buildFocusLua(t) : "";
            if (lua !== "") Quickshell.execDetached(["hyprctl", "eval", lua]);
        }
    }

    function actionRun(a) {
        if (!a || typeof a !== "object") return function () {};
        if (a.type === "url" && isWebUrl(a.url)) return function () { Quickshell.execDetached(["xdg-open", String(a.url)]); };
        if (a.type === "window") return function () { sc.focusWindow(a.address, a.workspace, a["class"]); };
        if (a.type === "focus_class") return function () { sc.focusWindow("", 0, a["class"]); };
        if (a.type === "media" && rePlayerName.test(String(a.player || "")))
            return function () { Quickshell.execDetached(["playerctl", "-p", String(a.player), "play-pause"]); };
        if (a.type === "path" && String(a.path || "").charAt(0) === "/") return function () { if (sc.bar) sc.bar.openPath(String(a.path)); };
        return function () {};
    }

    // Rows for the query; stale-while-revalidate keeps prior prefix hits visible while the new query runs.
    // `taken` holds rows already shown, so an open window the shell lists itself does not appear twice.
    function items(q, taken) {
        Qt.callLater(sc.request, String(q || ""), true); // fromBinding=true: never auto-retry a crashed query on binding re-eval
        var s = String(q || "").trim();
        if (s.length < 2) return [];
        // kick off semantic search in parallel before the stale-provider early return
        var didSem = false;
        if (typeof sc.semanticWanted === "function" && typeof sc.semanticQueryOf === "function"
                && typeof sc.requestSemantic === "function" && sc.semanticWanted(s)) {
            Qt.callLater(sc.requestSemantic, sc.semanticQueryOf(s), true);
            didSem = true;
        }
        if (resultsFor !== s) {
            var sl = s.toLowerCase(), rl = resultsFor.toLowerCase();
            if (rl === "" || (sl.indexOf(rl) !== 0 && rl.indexOf(sl) !== 0)) return [];
        }
        var seen = {};
        for (var i = 0; taken && i < taken.length; i++) seen[String(taken[i].title)] = true;
        var out = [];
        for (var j = 0; j < rows.length; j++) {
            var h = rows[j];
            if (h.kind === "window" && seen[h.title]) continue;
            out.push(h);
        }
        var sem = (typeof sc.semanticItemsImpl === "function") ? sc.semanticItemsImpl(s, out, didSem)
                : (typeof sc.semanticItems === "function") ? sc.semanticItems(s, out) : [];
        for (var k = 0; k < sem.length && k < 4; k++) out.push(sem[k]);
        return out;
    }

    // ── semantic search: assets/semantic-search.py (persistent NDJSON client with CLI fallback; crash guard) ──
    readonly property string semanticScript: decodeURIComponent(String(Qt.resolvedUrl("assets/semantic-search.py")).replace(sc.reFilePrefix, ""))
    property string semQuery: ""
    property string semFor: ""
    property string semResultsFor: ""
    property var semHits: []
    property var semRows: []
    property bool semFailed: false
    property string semFailedFor: ""
    property bool semUseClient: true
    property double semFallbackMs: 0
    onSemUseClientChanged: if (!semUseClient) semFallbackMs = Date.now()
    property bool semClientReady: false
    property bool semStopping: false
    property int semClientFailCount: 0
    property int semReqSeq: 0
    property int semActiveReqId: 0
    property string semPendingQuery: ""
    property bool semGotLine: false

    function semanticWanted(s) {
        s = String(s || "").trim();
        if (s.indexOf("~ ") === 0) return s.length > 2;
        return s.split(reSemanticSpaces).length >= 3 && !sc.isExplicitAsk(s);
    }
    function semanticQueryOf(s) { return String(s || "").trim().replace(reSemanticTilde, ""); }
    function requestSemantic(q, fromBinding) {
        q = String(q || "").trim();
        if (q === semQuery && !(fromBinding !== true && semFailedFor === q && q.length >= 2)) return;
        semQuery = q;
        semFailed = false;
        semFailedFor = "";
        if (q.length < 2) {
            semActiveReqId = ++semReqSeq;
            semPendingQuery = "";
            semHits = [];
            semRows = [];
            semResultsFor = q;
            semDebounce.stop();
            return;
        }
        semDebounce.restart();
    }
    function applySemanticHits(a, forQ) {
        var rows = [];
        for (var i = 0; i < (Array.isArray(a) ? a.length : 0); i++) {
            var h = a[i];
            if (!h || typeof h.title !== "string" || !h.title) continue;
            rows.push({
                title: h.title,
                sub: I18n.tr("Semantic") + (h.kind ? " · " + h.kind : "") + (h.sub ? " · " + h.sub : ""),
                glyph: h.kind === "screenshot" ? "image" : (h.kind === "clipboard" ? "clipboard" : "doc"),
                filePath: h.path && String(h.path).charAt(0) === "/" ? String(h.path) : undefined,
                kind: "semantic",
                run: sc.semanticRun(h)
            });
        }
        sc.semHits = Array.isArray(a) ? a : [];
        sc.semResultsFor = forQ;
        sc.semRows = rows;
        sc.semFailedFor = "";
    }
    function sendSemanticQuery(q) {
        if (!q || q.length < 2) return;
        sc.semFor = q;
        sc.semActiveReqId = ++sc.semReqSeq;
        clientIdleTimer.restart();
        try {
            semProc.write(JSON.stringify({ id: sc.semActiveReqId, op: "search", query: q, limit: 12 }) + "\n");
        } catch (e) {
            sc.semFailed = true;
            sc.semClientReady = false;
            if (semProc.running) semProc.running = false;
        }
    }
    function dispatchSemanticQuery() {
        if (sc.semQuery.length < 2) return;
        sc.semFailed = false;
        clientIdleTimer.restart();
        // two crashes switched to one process per query: give the fast client another chance a minute later
        if (!sc.semUseClient && !semProc.running && Date.now() - sc.semFallbackMs >= 60000) {
            sc.semClientFailCount = 0;
            sc.semUseClient = true;
        }
        if (!sc.semUseClient) {
            if (!semProc.running) { sc.semFor = sc.semQuery; sc.semGotLine = false; semProc.running = true; }
            return;
        }
        sc.semFor = sc.semQuery;
        if (!semProc.running) {
            sc.semStopping = false;
            sc.semClientReady = false;
            sc.semGotLine = false;
            sc.semPendingQuery = sc.semFor;
            semProc.running = true;
            return;
        }
        if (!sc.semClientReady) {
            sc.semPendingQuery = sc.semFor;
            return;
        }
        sc.sendSemanticQuery(sc.semFor);
    }
    function handleSemanticLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        sc.semGotLine = true;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { sc.semFailed = true; return; }
        if (Array.isArray(msg)) {
            if (sc.semQuery.length < 2) return;
            sc.semFailed = false;
            sc.applySemanticHits(msg, sc.semFor);
            return;
        }
        if (!msg || typeof msg !== "object") { sc.semFailed = true; return; }
        if (msg.type === "ready") {
            if (sc.semStopping) return;
            sc.semClientReady = true;
            sc.semClientFailCount = 0;
            var pq = sc.semPendingQuery || sc.semQuery;
            sc.semPendingQuery = "";
            if (pq.length >= 2) sc.sendSemanticQuery(pq);
            return;
        }
        if (msg.id !== undefined && Number(msg.id) !== sc.semActiveReqId) return;
        if (sc.semQuery.length < 2) return;
        if (msg.ok === true && Array.isArray(msg.result)) {
            sc.semFailed = false;
            sc.applySemanticHits(msg.result, sc.semFor);
            if (sc.semQuery.length >= 2 && sc.semFor !== sc.semQuery) sc.sendSemanticQuery(sc.semQuery);
        } else {
            sc.semFailed = true;
            if (sc.semFor === sc.semQuery) sc.semFailedFor = sc.semFor;
        }
    }
    function onPanelClosed() {
        debounce.stop();
        semDebounce.stop();
        if (typeof sc.cancelAsk === "function") sc.cancelAsk();
        if (typeof sc.voiceCancel === "function") sc.voiceCancel();
        sc.providerActiveReqId = ++sc.providerReqSeq;
        sc.providerPendingQuery = "";
        sc.semActiveReqId = ++sc.semReqSeq;
        sc.semPendingQuery = "";
        sc.semQuery = "";
        sc.panelOpen = false;
        clientIdleTimer.restart();
    }
    // Spotlight opened: start the app-content and file-search clients now so the first keystroke finds them ready
    // (the semantic client still starts only for a `~ ` query)
    function onPanelOpened() {
        sc.panelOpen = true;
        clientIdleTimer.stop();
        if (!providerProc.running) {
            sc.providerStopping = false;
            sc.providerClientReady = false;
            sc.providerPendingQuery = "";
            sc.providerWarmed = false;
            providerProc.running = true;
        }
        if (sc.bar && typeof sc.bar.prewarmSpotlightSearch === "function") sc.bar.prewarmSpotlightSearch();
    }
    Timer {
        id: clientIdleTimer
        interval: 30000
        repeat: false
        onTriggered: {
            if (sc.panelOpen) return;
            if (providerProc.running) {
                sc.providerStopping = true;
                sc.providerClientReady = false;
                sc.providerPendingQuery = "";
                providerProc.running = false;
            }
            if (semProc.running) {
                sc.semStopping = true;
                sc.semClientReady = false;
                sc.semPendingQuery = "";
                semProc.running = false;
            }
        }
    }
    Timer {
        id: semDebounce
        interval: 30
        onTriggered: sc.dispatchSemanticQuery()
    }
    Process {
        id: semProc
        command: sc.semUseClient ? ["python3", "-S", "-B", "-I", sc.semanticScript, "client"]
                                 : ["python3", "-S", "-B", "-I", sc.semanticScript, "search", sc.semFor, "--limit", "12"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => sc.handleSemanticLine(line) }
        onExited: (exitCode, exitStatus) => {
            var wasReady = sc.semClientReady;
            var wasStopping = sc.semStopping;
            var gotLine = sc.semGotLine;
            sc.semStopping = false;
            sc.semClientReady = false;
            sc.semPendingQuery = "";
            sc.semGotLine = false;
            if (wasStopping) {
                sc.semFailed = false;
                return;
            }
            // Clean fallback when semantic-search.py does not yet expose `client` (exits 2 with usage).
            if (sc.semUseClient && !wasReady && !gotLine && exitCode === 2) {
                sc.semUseClient = false;
                sc.semClientFailCount = 0;
                sc.semFailed = false;
                if (sc.semQuery.length >= 2) semDebounce.restart();
                return;
            }
            var crashed = exitCode !== 0 || exitStatus !== 0 || sc.semFailed;
            sc.semFailed = false;
            // fall back to CLI after 2 pre-ready crashes of any exit code (e.g. exitCode === 1).
            if (sc.semUseClient && !wasReady && crashed) {
                sc.semClientFailCount++;
                if (sc.semClientFailCount >= 2) {
                    sc.semUseClient = false;
                    if (sc.semQuery.length >= 2) semDebounce.restart();
                    return;
                }
            }
            if (sc.semQuery.length >= 2 && sc.semFor !== sc.semQuery) { semDebounce.restart(); return; }
            if (crashed && sc.semFor === sc.semQuery) sc.semFailedFor = sc.semFor;
            else if (sc.semFor === sc.semQuery && !wasReady) sc.semFailedFor = "";
        }
    }
    function semanticRun(h) {
        if (h && h.path && String(h.path).charAt(0) === "/") return function () { if (sc.bar) sc.bar.openPath(String(h.path)); };
        // a clipboard hit's title is a shortened single line: copy the full entry by its id
        var clip = h && h.kind === "clipboard" ? /^clip:(\d+)$/.exec(String(h.id)) : null;
        if (clip) return function () { if (sc.bar) sc.bar.clipPick({ id: clip[1] }, false); };
        return function () { if (h && h.title) Quickshell.execDetached(["wl-copy", "--", String(h.title)]); };
    }
    function semanticItems(q, taken) {
        return sc.semanticItemsImpl(q, taken, false);
    }
    function semanticItemsImpl(q, taken, skipRequest) {
        var s = String(q || "").trim();
        if (!semanticWanted(s)) return [];
        var sq = semanticQueryOf(s);
        if (!skipRequest) Qt.callLater(sc.requestSemantic, sq, true);
        if (semResultsFor !== sq) return [];
        var seen = {};
        for (var i = 0; taken && i < taken.length; i++) seen[String(taken[i].title)] = true;
        var out = [];
        for (var j = 0; j < semRows.length; j++) {
            if (seen[semRows[j].title]) continue;
            out.push(semRows[j]);
        }
        return out;
    }

    // ── Shell AI: assets/shell-ai.py; deterministic fast-path in QML, persistent client + streaming for LLM ──
    readonly property string aiScript: decodeURIComponent(String(Qt.resolvedUrl("assets/shell-ai.py")).replace(sc.reFilePrefix, ""))
    readonly property string standardFolderScript: decodeURIComponent(String(Qt.resolvedUrl("assets/open-standard-folder.sh")).replace(sc.reFilePrefix, ""))
    property var folderOpenQueue: []
    property var folderOpenCurrent: null
    property string folderOpenResolved: ""
    property bool aiEnabled: false
    property string aiModel: ""
    property string aiEndpoint: ""
    property bool aiVisionEnabled: true
    property string aiVisionModel: ""
    property string aiVisionMmproj: ""
    property string aiVisionEndpoint: ""
    property var contentDirs: []
    property var models: []
    property string askQ: ""          // question sent
    property string askContext: ""    // "" | "screen" | "sel"
    property string askFor: ""        // question the answer belongs to
    property bool asking: false
    property var streamChunks: [] // incremental tokens while asking, joined only on 33 ms coalesced flush
    property string streamBodyText: "" // directly bound by SpotlightPanel preview pane (0/s spResults rebuilds!)
    property string streamFirstLine: ""// directly bound by SpotlightPanel live AI row title
    property bool streamFirstLineDone: false
    property bool streamActive: false // flips 0->1 once on first token so askItems() transitions without per-token rebuilds
    property bool streamDirty: false
    property var reply: null
    property string feedback: ""
    property int reqSeq: 0
    property int chatSeq: 0
    property int activeReqId: 0
    property bool clientReady: false
    property bool clientStopping: false
    property var pendingClientMsgs: []
    property double lastPrewarmMs: 0
    property double crashCooldownUntil: 0
    property double crashBackoffMs: 500

    // "?" always opens the Ask card; "ask …", "@screen …" and "@sel …" only while Shell AI is on.
    function isExplicitAsk(q) {
        var s = String(q || "").trim();
        var reCtx = (typeof reContextMode !== "undefined") ? reContextMode : new RegExp("^@(screen|sel)\\b", "i");
        if (reCtx.test(s)) return sc.aiEnabled;
        if (s === "?") return true;
        var reOn = (typeof reAskOn !== "undefined") ? reAskOn : new RegExp("^(?:\\?\\s*|ask\\s+)\\S", "i");
        var reOff = (typeof reAskOff !== "undefined") ? reAskOff : new RegExp("^\\?\\s*\\S");
        return (sc.aiEnabled ? reOn : reOff).test(s);
    }
    // Natural sentences (no "?" / "ask") become Shell AI candidates while Shell AI is on.
    function isNaturalAsk(q) {
        return sc.aiEnabled && typeof FastPath !== "undefined" && FastPath.isNaturalSentence(q);
    }
    function isAsk(q) {
        return sc.isExplicitAsk(q) || sc.isNaturalAsk(q);
    }
    function contextMode(q) {
        var re = (typeof reContextMode !== "undefined") ? reContextMode : new RegExp("^@(screen|sel)\\b", "i");
        var m = re.exec(String(q || "").trim());
        return m ? m[1].toLowerCase() : "";
    }
    function isPrewarmTrigger(q) {
        var re = (typeof sc !== "undefined" && sc && sc.rePrewarm) ? sc.rePrewarm
            : ((typeof rePrewarm !== "undefined") ? rePrewarm : new RegExp("^(?:\\?\\s*\\S|\\?\\s+|ask\\s+|@screen\\b|@sel\\b)", "i"));
        var ws = (typeof reLeadingWs !== "undefined") ? reLeadingWs : new RegExp("^\\s+");
        return sc.aiEnabled && (re.test(String(q || "").replace(ws, ""))
            || (typeof FastPath !== "undefined" && FastPath.isNaturalSentence(q)));
    }
    function maybePrewarm(q) { if (isPrewarmTrigger(q)) prewarm(); }
    function question(q) {
        var pre = (typeof reQuestionPrefix !== "undefined") ? reQuestionPrefix
            : new RegExp("^(\\?\\s*|ask\\s+|@screen\\b[\\s:,+-]*|@sel\\b[\\s:,+-]*)", "i");
        var wrap = (typeof reWrappedQuote !== "undefined") ? reWrappedQuote : new RegExp("^[\"“„](.*)[\"”“]$");
        return String(q || "").trim().replace(pre, "").replace(wrap, "$1").trim();
    }
    Timer {
        id: streamFlushTimer
        interval: 33
        repeat: false
        onTriggered: sc.flushStream()
    }
    function streamBody() { return streamChunks.length > 0 ? streamBodyText + streamChunks.join("") : streamBodyText; }
    function flushStream() {
        streamFlushTimer.stop();
        if (!streamDirty) return;
        streamDirty = false;
        if (streamChunks.length === 0) return;
        var delta = streamChunks.join("");
        streamChunks = [];
        streamBodyText = streamBodyText + delta;
        if (!streamFirstLineDone) {
            var nl = delta.indexOf("\n");
            if (nl >= 0) {
                streamFirstLine = streamFirstLine + delta.slice(0, nl);
                streamFirstLineDone = true;
            } else {
                streamFirstLine = streamFirstLine + delta;
            }
        }
    }
    function appendStream(d) {
        if (!d) return;
        streamChunks.push(d);
        streamDirty = true;
        if (!streamActive) {
            streamActive = true;
            flushStream();
            return;
        }
        if (!streamFlushTimer.running) streamFlushTimer.start();
    }
    function clearStream() {
        streamFlushTimer.stop();
        streamChunks = [];
        streamDirty = false;
        streamActive = false;
        streamFirstLineDone = false;
        streamBodyText = "";
        streamFirstLine = "";
    }
    // Escape in Spotlight: drop the running answer instead of waiting out the 160 s deadline.
    function cancelAsk() {
        if (confirming) { pendingClose = []; reply = null; chatDrop(); }
        if (!asking) return;
        askTimeout.stop();
        asking = false;
        activeReqId = ++reqSeq;
        clearStream();
        feedback = I18n.tr("Cancelled");
        reply = null;
        pendingClientMsgs = pendingClientMsgs.filter(function (m) { return !m || m.op !== "ask"; });
        sendClient({ op: "cancel", id: 0 });     // stop the generation too; the client reads stdin while an answer streams
    }

    function prewarm() {
        if (!sc.aiEnabled || sc.asking) return;
        var now = Date.now();
        if (now - lastPrewarmMs < 15000) return;
        lastPrewarmMs = now;
        sendClient({ op: "prewarm", id: 0 });
        loadMimeDefaults();
    }
    // the user's default apps by mime type (desktop ids), so "open the browser" means theirs
    property var mimeDefaults: ({})
    function loadMimeDefaults() { if (!mimeProc.running) mimeProc.running = true; }
    onAiEnabledChanged: if (aiEnabled) loadMimeDefaults()
    Process {
        id: mimeProc
        command: ["sh", "-c", "for m; do printf '%s %s\\n' \"$m\" \"$(xdg-mime query default \"$m\")\"; done", "sh"].concat(SearchCore.roleMimes())
        stdout: StdioCollector { onStreamFinished: {
            var d = {};
            text.split("\n").forEach(function (l) { var m = /^(\S+) (.+)\.desktop$/.exec(l.trim()); if (m) d[m[1]] = m[2]; });
            sc.mimeDefaults = d;
        } }
    }

    function sendClient(obj) {
        if (!aiClient.running) {
            if (Date.now() < crashCooldownUntil) {
                if (obj.op === "ask" && sc.asking && Number(obj.id) === sc.activeReqId) {
                    askTimeout.stop();
                    sc.reply = { ok: false, answer: I18n.tr("Shell AI did not answer.") };
                    sc.askFor = sc.askQ;
                    sc.clearStream();
                    sc.asking = false;
                }
                return;
            }
            clientReady = false;
            queueClientMsg(obj);
            aiClient.running = true;
            return;
        }
        if (!clientReady) {
            queueClientMsg(obj);
            return;
        }
        try {
            aiClient.write(JSON.stringify(obj) + "\n");
        } catch (e) {
            if (obj.op === "ask" && sc.asking && Number(obj.id) === sc.activeReqId) {
                askTimeout.stop();
                sc.reply = { ok: false, answer: I18n.tr("Shell AI did not answer.") };
                sc.askFor = sc.askQ;
                sc.clearStream();
                sc.asking = false;
            }
        }
    }

    // `running` stays true until the process is gone: messages sent meanwhile wait for its successor (onExited)
    function stopClient() {
        pendingClientMsgs = [];
        clientReady = false;
        if (!aiClient.running) return;
        clientStopping = true;
        aiClient.running = false;
    }

    function queueClientMsg(obj) {
        var q = pendingClientMsgs.slice();
        if (obj.op === "prewarm") {
            for (var i = 0; i < q.length; i++) if (q[i].op === "prewarm") return;
        } else if (obj.op === "ask") {
            q = q.filter(function (m) { return !m || m.op !== "ask"; });
        }
        if (q.length >= 4) q = q.slice(q.length - 3);
        q.push(obj);
        pendingClientMsgs = q;
    }

    function flushClientMsgs() {
        var q = pendingClientMsgs;
        pendingClientMsgs = [];
        for (var i = 0; i < q.length; i++) sendClient(q[i]);
    }

    function handleClientLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") {
            if (clientStopping) return;
            clientReady = true;
            crashCooldownUntil = 0;
            flushClientMsgs();
        } else if (msg.type === "delta") {
            if (asking && Number(msg.id) === activeReqId && typeof msg.delta === "string") {
                appendStream(msg.delta);
            }
        } else if (msg.type === "done") {
            if (asking && Number(msg.id) === activeReqId) {
                askTimeout.stop();
                flushStream();
                feedback = msgRunActions(msg);
                reply = msg;
                askFor = askQ;
                chatEnd();              // before the stream is cleared: the live text must not blink out
                clearStream();
                asking = false;
            }
        }
    }

    function safeHomePath(p) {
        var home = String(Quickshell.env("HOME") || "");
        var s = String(p || "");
        if (home === "" || s.indexOf(home + "/") !== 0 || reBadPathChars.test(s)) return "";
        return s;
    }
    // Run every action the reply carries (the tiny router can return up to three), in order.
    function msgRunActions(msg) {
        var out = [], acts = (msg && Array.isArray(msg.actions)) ? msg.actions : (msg && msg.action ? [msg.action] : []);
        if (msg && Array.isArray(msg.folderResults)) {
            for (var fr = 0; fr < msg.folderResults.length; fr++) {
                var r = msg.folderResults[fr];
                if (!r || typeof r.query !== "string") continue;
                if (Array.isArray(r.folders) && r.folders.length > 0) {
                    var fl = [];
                    for (var fi = 0; fi < r.folders.length && fi < 5; fi++) fl.push("• " + r.folders[fi]);
                    var ft = I18n.tr("Folder") + " “" + r.query + "”:\n" + fl.join("\n");
                    msg.answer = msg.answer ? String(msg.answer) + "\n" + ft : ft;
                } else {
                    out.push(I18n.tr("Folder not found") + " “" + r.query + "”");
                }
            }
        }
        if (msg && typeof msg.openFolder === "string") {
            var of = safeHomePath(msg.openFolder);
            if (of !== "") Quickshell.execDetached(["xdg-open", of]);
        }
        for (var i = 0; i < acts.length; i++) {
            var f = runAction(acts[i]);
            if (f) out.push(f);
        }
        if (out.length === 0 && acts.length > 0) {
            var onlyClose = true;
            for (var j = 0; j < acts.length; j++) if (!acts[j] || (acts[j].tool !== "close_window" && acts[j].tool !== "open_folder")) onlyClose = false;
            if (!onlyClose) { ran = []; return I18n.tr("That action could not run"); }
        }
        if (out.length === 0 && acts.length === 0 && !(msg && msg.answer)) { ran = []; return I18n.tr("Shell AI could not answer"); }
        ran = out;
        return out.join(" · ");
    }

    function askItems(q) {
        var qq = question(q), mode = contextMode(q);
        // do NOT read streamBodyText/streamChunks here; SpotlightPanel binds live tokens directly
        // to sc.streamBodyText / sc.streamFirstLine so spResults rebuilds 0/s during 175 tok/s streaming.
        var answered = reply !== null && askFor === qq && askContext === mode && !asking;
        var streaming = asking && askQ === qq && askContext === mode && streamActive;
        if (aiEnabled && !asking && !answered && (Date.now() - lastPrewarmMs >= 15000)) {
            Qt.callLater(sc.prewarm);
        }
        var body, title, sub;
        if (!aiEnabled) {
            title = I18n.tr("Shell AI is off");
            sub = I18n.tr("Turn it on in System Settings → Menu Bar");
            body = sub;
        } else if (streaming) {
            title = I18n.tr("Shell AI");
            sub = I18n.tr("Shell AI");
            body = "";
        } else if (asking && askQ === qq) {
            title = (mode === "screen" ? I18n.tr("Screen") : mode === "sel" ? I18n.tr("Selection") : qq);
            sub = I18n.tr("Shell AI · " + (mode === "screen" ? "Analysing the active window…" : mode === "sel" ? "Reading the selection…" : "Thinking…"));
            body = I18n.tr("Thinking…");
        } else if (answered) {
            title = String(reply.answer || feedback || I18n.tr("Shell AI could not answer")).split("\n")[0];
            sub = I18n.tr("Shell AI") + (mode ? " · " + (mode === "screen" ? I18n.tr("Screen") : I18n.tr("Selection")) : "")
                  + (feedback ? " · " + feedback : "");
            body = String(reply.answer || "") + (feedback ? (reply.answer ? "\n\n" : "") + feedback : "");
        } else if (mode) {
            title = (mode === "screen" ? I18n.tr("Screen") : I18n.tr("Selection")) + ": " + qq;
            sub = I18n.tr(mode === "screen" ? "Shell AI · Vision model · Return to analyse the active window"
                                            : "Shell AI · Selected text + active window · Return to explain");
            body = I18n.tr(mode === "screen"
                ? "Takes a screenshot of the active window and asks the local Qwen3VL-2B vision model (CPU-only)."
                : "Sends the primary selection and the active window title/app to the local model.");
        } else {
            title = qq ? I18n.tr("Shell AI") + ": " + qq : I18n.tr("Ask a question or say what to do");
            sub = I18n.tr("Shell AI · Return to run · just type a sentence");
            body = I18n.tr("Runs on this computer. Can set volume, brightness, Do Not Disturb, dark mode, Wi-Fi and Bluetooth, arrange and close windows, switch workspaces, control media, open apps and folders, search your notes and start timers.");
        }
        var closing = answered && confirming;
        if (closing) {
            title = I18n.tr("Close") + " " + pendingClose.map(function (w) { return "“" + w.title + "”"; }).join(", ") + "?";
            sub = I18n.tr("Return to close · Esc to cancel");
            body = title + "\n\n" + I18n.tr("Unsaved changes in the window may be lost.") + (feedback ? "\n\n" + feedback : "");
        }
        return [{
            title: title, sub: sub, glyph: mode === "screen" ? "image" : (mode === "sel" ? "clipboard" : "bolt"), keepOpen: aiEnabled || closing,
            card: qq === "" ? undefined : { kind: "ai", live: streaming, title: (answered || streaming) ? I18n.tr("Shell AI") : qq, subtitle: (answered || streaming) ? qq : sub, body: body },
            run: function () {
                if (closing) sc.confirmClose();
                else if (sc.aiEnabled) sc.ask(qq, mode);
                else if (sc.bar && sc.bar.openSettings) sc.bar.openSettings("menubar");
            }
        }];
    }

    // ── conversation (SpotlightAgentPanel.qml): kept in memory until "New Chat"; the model itself sees single questions ──
    readonly property ListModel chat: ListModel {}
    property var ran: []              // what the last reply's actions reported, one text each ("✓ …" = done)
    signal asked()                    // a question was sent: Spotlight grows into the conversation
    function chatBegin(qq, mode) {
        chatDrop();
        if (chat.count >= 50) chat.remove(0);
        ran = [];
        chat.append({ q: qq, mode: mode, id: ++chatSeq, answer: "", tools: "", status: "running" });     // running | confirm | done | error | cancelled
        asked();
    }
    function chatEnd() {
        var i = chat.count - 1;
        if (i < 0 || chat.get(i).status !== "running") return;
        chat.set(i, {
            answer: reply ? String(reply.answer || "") : streamBody(),
            tools: ran.map(function (t) { return t.replace(reControlChars, " "); }).join("\n"),
            status: !reply ? "cancelled" : confirming ? "confirm" : reply.ok === false ? "error" : "done"
        });
    }
    // the newest turn was given up: a new question, Escape, New Chat
    function chatDrop() {
        chatEnd();
        var i = chat.count - 1;
        if (i >= 0 && chat.get(i).status === "confirm") chat.setProperty(i, "status", "cancelled");
    }
    onAskingChanged: if (!asking) chatEnd()
    function newChat() { cancelAsk(); chat.clear(); reply = null; feedback = ""; }

    // commands that need no model: the strict parser, then "open <kind of app>" in any wording
    function fastAction(qq) {
        var act = FastPath.parse(qq), kind = act && act.tool !== "open_app" ? "" : SearchCore.roleRequest(qq);
        return kind ? { tool: "open_app", args: { name: kind } } : act;
    }
    function ask(qq, mode) {
        mode = mode || "";
        qq = String(qq || "").slice(0, 2000);
        if (!qq) return;
        if (asking && askQ === qq && askContext === mode) return;   // same question already running
        pendingClose = [];
        var fast = mode ? null : fastAction(qq);
        if (fast) {
            if (asking) { askTimeout.stop(); asking = false; sendClient({ op: "cancel", id: 0 }); }   // a fast path answer supersedes a running request
            chatBegin(qq, "");
            askQ = qq; askContext = ""; clearStream();
            feedback = runAction(fast);
            ran = feedback ? [feedback] : [];
            reply = { ok: true, answer: "", action: fast, fastPath: true };
            askFor = qq;
            chatEnd();
            return;
        }
        chatBegin(qq, mode);
        // A new question supersedes the running one: bump the id so its late deltas/done are ignored.
        askQ = qq; askContext = mode; asking = true; reply = null; feedback = ""; clearStream();
        activeReqId = ++reqSeq;
        askTimeout.interval = mode === "screen" ? 220000 : 160000;
        askTimeout.restart();
        // stream: true also for @screen vision responses.
        sendClient({ op: "ask", id: activeReqId, q: qq, stream: true, supersede: true, context: mode ? { mode: mode } : undefined, lang: typeof I18n.code === "function" ? I18n.code() : "" });
    }
    Timer {
        id: askTimeout
        interval: 160000
        onTriggered: {
            if (!sc.asking) return;
            sc.reply = { ok: false, answer: I18n.tr("Shell AI did not answer.") };
            sc.askFor = sc.askQ;
            sc.clearStream();
            sc.asking = false;
            sc.stopClient();
        }
    }
    Process {
        id: aiClient
        command: ["python3", "-S", "-B", "-I", sc.aiScript, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => sc.handleClientLine(line) }
        onExited: (code) => {
            sc.clientReady = false;
            if (sc.clientStopping) {
                sc.clientStopping = false;
                if (sc.pendingClientMsgs.length > 0) Qt.callLater(function () { aiClient.running = true; });
                return;
            }
            sc.pendingClientMsgs = [];
            if (code !== 0) sc.crashCooldownUntil = Date.now() + sc.crashBackoffMs;
            if (sc.asking) {
                askTimeout.stop();
                sc.reply = { ok: false, answer: I18n.tr("Shell AI did not answer.") };
                sc.askFor = sc.askQ;
                sc.clearStream();
                sc.asking = false;
            }
        }
    }

    function clampNum(v, lo, hi) {
        var n = Number(v);
        if (typeof v !== "number" || !isFinite(n)) return null;
        return Math.max(lo, Math.min(hi, n));
    }
    property var pendingClose: []     // [{ addr, title }] waiting for the confirming Return
    readonly property bool confirming: pendingClose.length > 0
    function windowInfo(t) {
        var o = t.lastIpcObject || {}, addr = String(o.address || t.address || "");
        if (addr === "") return null;
        return { addr: addr.indexOf("0x") === 0 ? addr : "0x" + addr, title: String(t.title || o.title || o["class"] || "") };
    }
    // The window that had the keyboard before Spotlight took it. On an empty workspace the last focused window is
    // somewhere else, out of sight: then there is none.
    function activeWindow() {
        var want = String(bar.lastWindowAddr || "").replace(/^0x/, ""), ts = Hyprland.toplevels.values, cur = Hyprland.focusedWorkspace;
        for (var i = 0; want !== "" && i < ts.length; i++) {
            var w = windowInfo(ts[i]);
            if (!w || w.addr !== "0x" + want) continue;
            var ws = ts[i].workspace;
            return ws && cur && ws.id > 0 && ws.id !== cur.id ? null : w;
        }
        return null;
    }
    // an app name wins over a title that merely mentions it
    function findWindow(query) {
        var q = String(query || "").toLowerCase().trim(), ts = Hyprland.toplevels.values, byTitle = null;
        for (var i = 0; q !== "" && i < ts.length; i++) {
            var o = ts[i].lastIpcObject || {}, w = windowInfo(ts[i]);
            if (!w) continue;
            if (String(o["class"] || ts[i].appId || "").toLowerCase().indexOf(q) >= 0) return w;
            if (!byTitle && w.title.toLowerCase().indexOf(q) >= 0) byTitle = w;
        }
        return byTitle;
    }
    function confirmClose() {
        var open = Hyprland.toplevels.values.map(windowInfo), done = [];
        pendingClose.forEach(function (p) {
            if (!open.some(function (w) { return w && w.addr === p.addr; })) return;
            Hyprland.dispatch('hl.dsp.window.close({ window = "address:' + p.addr + '" })');
            done.push(p.title);
        });
        feedback = done.length > 0 ? "✓ " + I18n.tr("Closed") + " " + done.join(", ") : I18n.tr("The window is already closed");
        pendingClose = [];
        var i = chat.count - 1;
        if (i >= 0) chat.set(i, { tools: (chat.get(i).tools ? chat.get(i).tools + "\n" : "") + feedback.replace(reControlChars, " "), status: "done" });
    }

    // ── voice: assets/live-transcribe.py ask (one process per question, apart from the transcription daemon) ──
    property string voiceState: ""    // "" | starting | listening | transcribing | off | error
    property string voiceText: ""     // live text while listening, the reason in "error"
    property var voiceDone: null      // gets the finished text
    property bool voiceStopQueued: false      // the key was released before the microphone was open
    readonly property bool voiceBusy: voiceState === "starting" || voiceState === "listening" || voiceState === "transcribing"
    function voiceStart(done) {
        if (voiceBusy) return;
        cancelAsk();
        voiceDone = done; voiceText = ""; voiceStopQueued = false;
        voiceState = "starting";
        if (cfgLoaded) voiceBegin(); else loadConfig();
    }
    onCfgLoadedChanged: if (cfgLoaded && voiceState === "starting") voiceBegin()
    function voiceBegin() {
        if (!aiEnabled) { voiceState = "off"; return; }
        if (voiceProc.running) voiceProc.again = true;      // the last one is still ending: onExited starts the next
        else voiceProc.running = true;
    }
    function voiceStop() {
        if (voiceState === "starting") voiceStopQueued = true;
        else if (voiceState === "listening") voiceProc.write("stop\n");
    }
    function voiceCancel() {
        if (voiceState === "") return;
        voiceState = ""; voiceText = ""; voiceDone = null; voiceStopQueued = false;
        if (voiceProc.running) { voiceProc.cancelled = true; voiceProc.write("cancel\n"); }
    }
    function handleVoiceLine(line) {
        var m = null;
        try { m = JSON.parse(line); } catch (e) { return; }
        if (voiceProc.cancelled && m.type === "listening") voiceProc.write("cancel\n");     // cancelled while it was starting
        if (voiceProc.cancelled || voiceProc.again || !voiceBusy) return;
        if (m.type === "listening") {
            voiceState = "listening";
            if (voiceStopQueued) voiceStop();
        } else if (m.type === "partial") voiceText = String(m.text || "");
        else if (m.type === "transcribing") voiceState = "transcribing";
        else if (m.type === "error") { voiceText = String(m.error || ""); voiceState = "error"; }
        else if (m.type === "result") {
            var done = voiceDone;
            voiceState = ""; voiceText = ""; voiceDone = null;
            if (done) done(String(m.text || ""));
        }
    }
    Process {
        id: voiceProc
        property bool cancelled: false
        property bool again: false
        command: ["python3", "-S", "-B", "-I", sc.bar ? sc.bar.transcribeScript : "", "ask", "--language", sc.bar ? sc.bar.txLanguage : "auto"].concat(sc.bar && sc.bar.txNano ? ["--nano"] : [])
        stdinEnabled: true
        stdout: SplitParser { onRead: line => sc.handleVoiceLine(line) }
        onExited: {
            var ended = cancelled || again, next = again;
            cancelled = false; again = false;
            if (next && sc.voiceState === "starting") Qt.callLater(sc.voiceBegin);
            else if (!ended && sc.voiceBusy) { sc.voiceText = ""; sc.voiceState = "error"; }
        }
    }
    function voiceItems() {
        if (voiceState === "") return [];
        if (voiceState === "off") return askItems("?");
        var heard = voiceState === "listening" && voiceText !== "";
        var title = voiceState === "starting" ? I18n.tr("Starting the microphone…")
                  : voiceState === "transcribing" ? I18n.tr("Transcribing…")
                  : voiceState === "error" ? I18n.tr("Voice input failed")
                  : heard ? voiceText : I18n.tr("Listening…");
        var sub = voiceState === "error" ? I18n.tr("Return to try again")
                : voiceState === "listening" ? I18n.tr("Return to send · Esc to cancel") : I18n.tr("Esc to cancel");
        return [{
            title: title, sub: sub, glyph: "mic", keepOpen: true,
            card: { kind: "ai", live: false, title: I18n.tr("Shell AI"), subtitle: sub, body: voiceState === "error" && voiceText ? voiceText : title },
            run: function () {
                if (sc.voiceState === "error") sc.voiceStart(sc.voiceDone);
                else sc.voiceStop();
            }
        }];
    }

    // The model only ever reaches these fixed shell functions; every argument is checked again here.
    function runAction(a) {
        if (!a || typeof a.tool !== "string") return I18n.tr("No tool for that");
        if (!a.args || typeof a.args !== "object" || !bar) return I18n.tr("That action could not run");
        var g = a.args, v;
        switch (a.tool) {
        case "set_volume":
            if (!(bar.sink && bar.sink.audio)) return I18n.tr("No audio output found");
            v = clampNum(g.percent, 0, 100); if (v === null) return I18n.tr("That action could not run");
            bar.setVolume(v / 100); return "✓ " + I18n.tr("Volume") + " " + Math.round(v) + " %";
        case "adjust_volume": {
            if (!(bar.sink && bar.sink.audio)) return I18n.tr("No audio output found");
            v = clampNum(g.delta, -100, 100); if (v === null) return I18n.tr("That action could not run");
            var curV = Number(bar.volume); if (!isFinite(curV)) curV = 0.5;
            var nextV = Math.max(0, Math.min(1, curV + v / 100));
            bar.setVolume(nextV); return "✓ " + I18n.tr("Volume") + " " + Math.round(nextV * 100) + " %";
        }
        case "set_mute":
            if (!(bar.sink && bar.sink.audio)) return I18n.tr("No audio output found");
            if (typeof g.muted !== "boolean") return I18n.tr("That action could not run");
            if (bar.muted !== g.muted) bar.toggleMute();
            return "✓ " + I18n.tr("Volume") + " " + (g.muted ? I18n.tr("Off") : Math.round((Number(bar.volume) || 0) * 100) + " %");
        case "set_brightness":
            if (bar.brightMode === "none") return I18n.tr("No brightness control found");
            v = clampNum(g.percent, 1, 100); if (v === null) return I18n.tr("That action could not run");
            bar.setBrightness(v / 100); return "✓ " + I18n.tr("Brightness") + " " + Math.round(v) + " %";
        case "adjust_brightness": {
            if (bar.brightMode === "none") return I18n.tr("No brightness control found");
            v = clampNum(g.delta, -100, 100); if (v === null) return I18n.tr("That action could not run");
            var curB = Number(bar.brightness); if (!isFinite(curB)) curB = 0.5;
            var nextB = Math.max(0.01, Math.min(1, curB + v / 100));
            bar.setBrightness(nextB); return "✓ " + I18n.tr("Brightness") + " " + Math.round(nextB * 100) + " %";
        }
        case "set_bluetooth": {
            if (typeof g.on !== "boolean") return I18n.tr("That action could not run");
            var btWant = g.on, btState = btWant ? I18n.tr("On") : I18n.tr("Off");
            if (bar.btBackend !== false && bar.btActual === btWant && bar.btOn === btWant) return "✓ " + I18n.tr("Bluetooth") + " " + btState;
            var btPending = "… " + I18n.tr("Turning Bluetooth") + " " + btState + "…";
            var btTurn = chat.count > 0 ? chat.get(chat.count - 1).id : -1;
            bar.toggleBt(btWant, function (ok, code) { finishRadioToggle("bt", btWant, ok, code, btTurn, btPending); });
            return btPending;
        }
        case "set_wifi": {
            if (typeof g.on !== "boolean") return I18n.tr("That action could not run");
            var wifiWant = g.on, wifiState = wifiWant ? I18n.tr("On") : I18n.tr("Off");
            if (bar.wifiBackend !== false && bar.wifiActual === wifiWant && bar.wifiOn === wifiWant) return "✓ " + I18n.tr("Wi-Fi") + " " + wifiState;
            var wifiPending = "… " + I18n.tr("Turning Wi-Fi") + " " + wifiState + "…";
            var wifiTurn = chat.count > 0 ? chat.get(chat.count - 1).id : -1;
            bar.toggleWifi(wifiWant, function (ok, code) { finishRadioToggle("wifi", wifiWant, ok, code, wifiTurn, wifiPending); });
            return wifiPending;
        }
        case "set_dnd":
            if (typeof g.on !== "boolean") return I18n.tr("That action could not run");
            // turning DND off must not cancel a non-DND focus mode (Work, Sleep, etc.).
            if (g.on) {
                bar.setFocusMode("dnd", false);
            } else if (!bar.focusActiveId || bar.focusActiveId === "dnd") {
                bar.setFocusMode("", false);
            } else {
                return I18n.tr("Focus is active") + " (" + bar.focusActiveId + ")";
            }
            return "✓ " + I18n.tr("Do Not Disturb") + " " + (g.on ? I18n.tr("On") : I18n.tr("Off"));
        case "set_appearance":
            if (g.mode !== "dark" && g.mode !== "light") return I18n.tr("That action could not run");
            bar.setAppearance(g.mode); return "✓ " + (g.mode === "dark" ? I18n.tr("Dark Mode") : I18n.tr("Light Mode"));
        case "close_window": {
            // nothing closes here: the card names the window and Return confirms (confirmClose)
            var cw = g.query === undefined ? activeWindow() : findWindow(g.query);
            if (!cw) return g.query === undefined ? I18n.tr("No active window") : I18n.tr("No open window matches") + " “" + g.query + "”";
            if (!pendingClose.some(function (p) { return p.addr === cw.addr; })) pendingClose = pendingClose.concat([cw]);
            return "";
        }
        case "arrange_window": {
            var layouts = { left: "Left", right: "Right", top: "Top", bottom: "Bottom", center: "Center", maximize: "Maximize",
                            restore: "Restore", fullscreen: "Full Screen", float: "Floating" };
            if (typeof layouts[g.layout] !== "string") return I18n.tr("That action could not run");
            var aw = activeWindow(); if (!aw) return I18n.tr("No active window");
            if (g.layout === "fullscreen") Hyprland.dispatch('hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle", window = "address:' + aw.addr + '" })');
            else if (g.layout === "float") Hyprland.dispatch('hl.dsp.window.float({ action = "toggle", window = "address:' + aw.addr + '" })');
            else {
                if (!bar.hub || !bar.hub.wm) return I18n.tr("Window tiling is still loading");
                bar.hub.wm.tileWindow(g.layout === "maximize" ? "fill" : g.layout, aw.addr);
            }
            return "✓ " + I18n.tr(layouts[g.layout]) + ": " + aw.title;
        }
        case "switch_workspace":
            v = clampNum(g.number, 1, 99); if (v === null || v !== g.number || v % 1 !== 0) return I18n.tr("That action could not run");
            Hyprland.dispatch('hl.dsp.focus({ workspace = "' + v + '" })');
            return "✓ " + I18n.tr("Workspace") + " " + v;
        case "move_to_workspace": {
            v = clampNum(g.number, 1, 99); if (v === null || v !== g.number || v % 1 !== 0) return I18n.tr("That action could not run");
            var mw = activeWindow(); if (!mw) return I18n.tr("No active window");
            Hyprland.dispatch('hl.dsp.window.move({ workspace = "' + v + '", follow = false, window = "address:' + mw.addr + '" })');
            return "✓ " + mw.title + " → " + I18n.tr("Workspace") + " " + v;
        }
        case "media_control": {
            if (["play_pause", "play", "pause", "next", "previous"].indexOf(g.action) < 0) return I18n.tr("That action could not run");
            var pl = bar.player; if (!pl) return I18n.tr("Nothing is playing");
            if (g.action === "next") { if (!pl.canGoNext) return I18n.tr("The player cannot skip"); pl.next(); return "✓ " + I18n.tr("Next"); }
            if (g.action === "previous") { if (!pl.canGoPrevious) return I18n.tr("The player cannot skip"); pl.previous(); return "✓ " + I18n.tr("Previous"); }
            var play = g.action === "play_pause" ? !pl.isPlaying : g.action === "play";
            if (play !== pl.isPlaying) bar.toggleIslandPlayer();
            return "✓ " + (play ? I18n.tr("Play") : I18n.tr("Pause"));
        }
        case "focus_window": {
            var fq = String(g.query || "").toLowerCase().trim(); if (!fq) return I18n.tr("That action could not run");
            var ts = Hyprland.toplevels.values;
            for (var i = 0; i < ts.length; i++) {
                var o = ts[i].lastIpcObject || {}, title = String(o.title || ts[i].title || ""), cls = String(o["class"] || ts[i].appId || "");
                if ((title + " " + cls).toLowerCase().indexOf(fq) < 0) continue;
                var addr = String(o.address || ts[i].address || ""); if (addr !== "" && addr.indexOf("0x") !== 0) addr = "0x" + addr;
                focusWindow(addr, o.workspace && o.workspace.id > 0 ? o.workspace.id : 0, cls);
                return "✓ " + I18n.tr("Focused") + " " + (title || cls);
            }
            return I18n.tr("No open window matches") + " “" + g.query + "”";
        }
        case "open_app": {
            var app = bar.resolveApp(String(g.name || "").slice(0, 80), mimeDefaults);
            if (!app) return I18n.tr("No app named") + " “" + g.name + "”";
            if (app === "settings") { bar.openSettings(""); return "✓ " + I18n.tr("Opened") + " " + I18n.tr("System Settings"); }
            bar.launchApp(app); return "✓ " + I18n.tr("Opened") + " " + app.name;
        }
        case "open_folder": {
            var folderKeys = { downloads: "DOWNLOAD", documents: "DOCUMENTS", pictures: "PICTURES", desktop: "DESKTOP", music: "MUSIC", videos: "VIDEOS", home: "HOME", trash: "TRASH" };
            var fk = folderKeys[g.name]; if (!fk) return I18n.tr("That action could not run");
            if (fk === "TRASH") {
                Quickshell.execDetached(["xdg-open", "trash:///"]);
                return "✓ " + I18n.tr("Opened folder") + " " + g.name;
            }
            if (fk === "HOME") {
                Quickshell.execDetached(["xdg-open", Quickshell.env("HOME") || "."]);
                return "✓ " + I18n.tr("Opened folder") + " " + g.name;
            }
            requestOpenFolder(g.name, fk);
            return "";
        }
        case "start_timer": {
            v = clampNum(g.minutes, 0.1, 1440); if (v === null || !bar.hub || !bar.hub.clock) return I18n.tr("That action could not run");
            var lbl = typeof g.label === "string" ? g.label.replace(reControlChars, " ").slice(0, 60) : "";
            bar.hub.clock.startTimer(Math.round(v * 60000), lbl);
            return "✓ " + I18n.tr("Timer") + " " + (v < 1 ? Math.round(v * 60) + " s" : Math.round(v * 10) / 10 + " min") + (lbl ? " — " + lbl : "");
        }
        }
        return I18n.tr("No tool for that");
    }

    // ── settings (System Settings → Menu Bar) ──
    property bool cfgLoaded: false
    function loadConfig() { if (!cfgProc.running) cfgProc.running = true; }
    // called each time Spotlight opens
    function ensureConfig() { onPanelOpened(); if (!cfgLoaded && !cfgProc.running) loadConfig(); }
    function requestOpenFolder(name, fk) {
        var fallbacks = { DOWNLOAD: "Downloads", DOCUMENTS: "Documents", PICTURES: "Pictures", DESKTOP: "Desktop", MUSIC: "Music", VIDEOS: "Videos" };
        var turnId = chat.count > 0 ? chat.get(chat.count - 1).id : -1;
        folderOpenQueue = folderOpenQueue.concat([{ name: name, fk: fk, fallback: fallbacks[fk], turn: turnId, ask: askQ }]);
        startNextFolderOpen();
    }
    function startNextFolderOpen() {
        if (standardFolderProc.running || folderOpenQueue.length === 0) return;
        var q = folderOpenQueue.slice();
        folderOpenCurrent = q.shift();
        folderOpenQueue = q;
        folderOpenResolved = "";
        standardFolderProc.command = ["sh", sc.standardFolderScript, folderOpenCurrent.fk, folderOpenCurrent.fallback];
        standardFolderProc.running = true;
    }
    function finishRadioToggle(kind, want, ok, code, turnId, pending) {
        var name = kind === "bt" ? I18n.tr("Bluetooth") : I18n.tr("Wi-Fi");
        var state = want ? I18n.tr("On") : I18n.tr("Off");
        var msg = ok ? "✓ " + name + " " + state
            : code === -2 ? "– " + I18n.tr("Cancelled")
            : code === 127 ? (kind === "bt" ? I18n.tr("Bluetooth could not be switched: bluetoothctl is missing.") : I18n.tr("Wi-Fi could not be switched: nmcli is missing."))
            : kind === "bt" ? (want ? I18n.tr("Could not turn Bluetooth on.") : I18n.tr("Could not turn Bluetooth off."))
            : (want ? I18n.tr("Could not turn Wi-Fi on.") : I18n.tr("Could not turn Wi-Fi off."));
        var idx = -1;
        for (var r = 0; r < chat.count; r++) if (chat.get(r).id === turnId) { idx = r; break; }
        if (idx < 0) return;
        var tools = String(chat.get(idx).tools || "");
        var lines = tools === "" ? [] : tools.split("\n");
        var nextLines = [], changed = false;
        for (var li = 0; li < lines.length; li++) {
            if (lines[li] === pending) { nextLines.push(msg); changed = true; }
            else nextLines.push(lines[li]);
        }
        if (!changed) nextLines.push(msg);
        chat.setProperty(idx, "tools", nextLines.join("\n"));
        if (idx === chat.count - 1) {
            var next = [];
            for (var i = 0; i < ran.length; i++) next.push(ran[i] === pending ? msg : ran[i]);
            if (next.indexOf(msg) < 0) next.push(msg);
            ran = next;
            feedback = ran.join(" · ");
        }
    }
    function finishOpenFolder(code, resolvedDir) {
        var job = folderOpenCurrent;
        folderOpenCurrent = null;
        var dir = String(resolvedDir || "").trim();
        var ok = code === 0 && dir !== "";
        if (ok) Quickshell.execDetached(["xdg-open", dir]);
        if (job && job.turn >= 0 && job.ask === askQ) {
            var idx = -1;
            for (var r = 0; r < chat.count; r++) if (chat.get(r).id === job.turn) { idx = r; break; }
            if (idx >= 0) {
                var msg = ok ? "✓ " + I18n.tr("Opened folder") + " " + job.name
                             : I18n.tr("Folder not found") + " “" + job.name + "”";
                if (idx === chat.count - 1) {
                    ran = ran.concat([msg]);
                    feedback = ran.join(" · ");
                    chat.setProperty(idx, "tools", ran.map(function (t) { return t.replace(reControlChars, " "); }).join("\n"));
                } else {
                    var tools = String(chat.get(idx).tools || "");
                    chat.setProperty(idx, "tools", (tools ? tools + "\n" : "") + msg.replace(reControlChars, " "));
                }
            }
        }
        startNextFolderOpen();
    }
    Process {
        id: standardFolderProc
        running: false
        command: []
        stdout: SplitParser { onRead: line => sc.folderOpenResolved = String(line || "").trim() }
        onExited: (code) => { var dir = sc.folderOpenResolved; sc.folderOpenResolved = ""; sc.finishOpenFolder(code, dir); }
    }
    Process {
        id: cfgProc
        running: false
        command: ["python3", "-S", "-B", "-I", sc.aiScript, "config"]
        stdout: StdioCollector { onStreamFinished: {
            var c = null;
            try { c = JSON.parse(text); } catch (e) { c = null; }
            if (!c || typeof c !== "object") return;
            sc.aiEnabled = c.aiEnabled === true;
            sc.cfgLoaded = true;        // after aiEnabled: a waiting voice input starts on this
            sc.aiModel = String(c.aiModel || "");
            sc.aiEndpoint = String(c.aiEndpoint || "");
            sc.aiVisionEnabled = c.aiVisionEnabled !== false;
            sc.aiVisionModel = String(c.aiVisionModel || "");
            sc.aiVisionMmproj = String(c.aiVisionMmproj || "");
            sc.aiVisionEndpoint = String(c.aiVisionEndpoint || "");
            sc.contentDirs = Array.isArray(c.contentDirs) ? c.contentDirs : [];
            sc.models = Array.isArray(c.models) ? c.models : [];
        } }
    }
    // split on commas and newlines (NOT ':'), so paths containing ':' stay intact
    // while single-line comma-separated input from SettingsWindow.qml keeps working.
    function parseContentDirs(value) {
        if (Array.isArray(value))
            return value.map(function (d) { return String(d).trim(); }).filter(function (d) { return d !== ""; });
        return String(value == null ? "" : value).split(reDirsSplit).map(function (d) { return d.trim(); }).filter(function (d) { return d !== ""; });
    }
    property var cfgQueue: []
    function setConfig(key, value) {
        if (key === "aiEnabled") aiEnabled = value === true;
        else if (key === "aiModel") aiModel = String(value);
        else if (key === "aiEndpoint") aiEndpoint = String(value);
        else if (key === "aiVisionEnabled") aiVisionEnabled = value === true;
        else if (key === "aiVisionModel") aiVisionModel = String(value);
        else if (key === "aiVisionMmproj") aiVisionMmproj = String(value);
        else if (key === "aiVisionEndpoint") aiVisionEndpoint = String(value);
        else if (key === "contentDirs") contentDirs = parseContentDirs(value);
        else return;
        var stored = (key === "aiEnabled" || key === "aiVisionEnabled") ? String(value === true)
                   : (key === "contentDirs" ? contentDirs.join("\n") : String(value));
        cfgQueue = cfgQueue.concat([[key, stored]]);
        if (!cfgSet.running) cfgNext();
        if (key === "aiEnabled" && value !== true) {
            askTimeout.stop();
            asking = false;
            clearStream();
            stopClient();
            Quickshell.execDetached(["python3", "-S", "-B", "-I", aiScript, "stop"]);
        }
    }
    function cfgNext() {
        if (cfgQueue.length === 0) return;
        cfgSet.kv = cfgQueue[0];
        cfgQueue = cfgQueue.slice(1);
        cfgSet.running = true;
    }
    Process {
        id: cfgSet
        property var kv: ["", ""]
        command: ["python3", "-S", "-B", "-I", sc.aiScript, "config-set", kv[0], kv[1]]
        onExited: sc.cfgNext()
    }
}
