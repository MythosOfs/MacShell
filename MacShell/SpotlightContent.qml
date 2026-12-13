import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "shared/I18n.js" as I18n
import "ShellAiFastPath.js" as FastPath

// Spotlight app content (Helium bookmarks/history/tabs, windows, media, note contents) and the opt-in Shell AI.
// MacBar only calls items(q), isAsk(q) and askItems(q) from homeItems; everything else lives here.
Scope {
    id: sc

    property var bar: null

    // ── app content: assets/spotlight-providers.py (each provider has a 150 ms budget) ──
    readonly property string providerScript: decodeURIComponent(String(Qt.resolvedUrl("assets/spotlight-providers.py")).replace(/^file:\/\//, ""))
    property string query: ""         // latest query asked for
    property string runFor: ""        // query of the running process
    property string resultsFor: ""    // query the hits belong to
    property var hits: []
    property var rows: []             // hits formatted once when the result stream finishes, not per items() binding evaluation

    function request(q) {
        q = String(q || "").trim();
        if (q === query) return;
        query = q;
        if (q.length < 2) { hits = []; rows = []; resultsFor = q; debounce.stop(); return; }
        debounce.restart();
    }
    Timer {
        id: debounce
        interval: 60
        onTriggered: if (sc.query.length >= 2 && !providerProc.running) { sc.runFor = sc.query; providerProc.running = true; }
    }
    Process {
        id: providerProc
        command: ["python3", "-I", sc.providerScript, "search", sc.runFor]
        stdout: StdioCollector { onStreamFinished: {
            var a = [];
            try { a = JSON.parse(text); } catch (e) { a = []; }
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
            sc.rows = rows;
            sc.resultsFor = sc.runFor;
        } }
        onExited: if (sc.query.length >= 2 && sc.runFor !== sc.query) debounce.restart()      // the user typed on: latest query wins
    }

    readonly property var kindLabel: ({ bookmark: "Bookmark", history: "History", tab: "Tab", window: "Window", media: "Media", content: "File Content" })
    readonly property var kindGlyph: ({ bookmark: "link", history: "clock", tab: "link", window: "layers", media: "play", content: "doc" })

    function isWebUrl(u) { return /^https?:\/\/[^\s]+$/i.test(String(u || "")); }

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
        if (a.type === "media" && /^[A-Za-z0-9_.\-]+$/.test(String(a.player || "")))
            return function () { Quickshell.execDetached(["playerctl", "-p", String(a.player), "play-pause"]); };
        if (a.type === "path" && String(a.path || "").charAt(0) === "/") return function () { if (sc.bar) sc.bar.openPath(String(a.path)); };
        return function () {};
    }

    // Rows for the query; stale-while-revalidate keeps prior prefix hits visible while the new query runs.
    // `taken` holds rows already shown, so an open window the shell lists itself does not appear twice.
    function items(q, taken) {
        Qt.callLater(sc.request, String(q || ""));      // not inside the caller's binding: it would loop on `query`
        var s = String(q || "").trim();
        if (s.length < 2) return [];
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
        return out;
    }

    // ── Shell AI: assets/shell-ai.py; deterministic fast-path in QML, persistent client + streaming for LLM ──
    readonly property string aiScript: decodeURIComponent(String(Qt.resolvedUrl("assets/shell-ai.py")).replace(/^file:\/\//, ""))
    property bool aiEnabled: false
    property string aiModel: ""
    property string aiEndpoint: ""
    property var contentDirs: []
    property var models: []
    property string askQ: ""          // question sent
    property string askFor: ""        // question the answer belongs to
    property bool asking: false
    property var streamChunks: []     // incremental tokens while asking, joined only when rendered (no O(n²) string concat)
    property int streamTick: 0        // bumps on every chunk so the ask card binding re-evaluates
    property var reply: null
    property string feedback: ""
    property int reqSeq: 0
    property int activeReqId: 0
    property bool clientReady: false
    property var pendingClientMsgs: []
    property double lastPrewarmMs: 0

    // "?" always opens the Ask card; "ask …" only while Shell AI is on, so app searches like "ask" stay normal
    function isAsk(q) { return (sc.aiEnabled ? /^(\?\s*|ask\s+)\S/i : /^\?\s*\S/).test(String(q || "").trim()); }
    function isPrewarmTrigger(q) { return sc.aiEnabled && /^(?:\?\s+|ask\s+)/i.test(String(q || "").replace(/^\s+/, "")); }
    function maybePrewarm(q) { if (isPrewarmTrigger(q)) prewarm(); }
    function question(q) {
        return String(q || "").trim().replace(/^(\?\s*|ask\s+)/i, "").replace(/^["“„](.*)["”“]$/, "$1").trim();
    }
    function streamBody() { return streamChunks.join(""); }
    function appendStream(d) { streamChunks.push(d); streamTick++; }
    function clearStream() { streamChunks = []; streamTick++; }
    // Escape in Spotlight: drop the running answer instead of waiting out the 160 s deadline.
    function cancelAsk() {
        if (!asking) return;
        askTimeout.stop();
        asking = false;
        clearStream();
        feedback = I18n.tr("Cancelled");
        reply = null;
    }

    function prewarm() {
        if (!sc.aiEnabled || sc.asking) return;
        var now = Date.now();
        if (now - lastPrewarmMs < 15000) return;
        lastPrewarmMs = now;
        sendClient({ op: "prewarm", id: 0 });
    }

    function sendClient(obj) {
        if (!aiClient.running) {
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

    function queueClientMsg(obj) {
        var q = pendingClientMsgs.slice();
        if (obj.op === "prewarm") {
            for (var i = 0; i < q.length; i++) if (q[i].op === "prewarm") return;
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
            clientReady = true;
            flushClientMsgs();
        } else if (msg.type === "delta") {
            if (asking && Number(msg.id) === activeReqId && typeof msg.delta === "string") {
                appendStream(msg.delta);
            }
        } else if (msg.type === "done") {
            if (asking && Number(msg.id) === activeReqId) {
                askTimeout.stop();
                feedback = msgRunActions(msg);
                reply = msg;
                askFor = askQ;
                clearStream();
                asking = false;
            }
        }
    }

    // Run every action the reply carries (the tiny router can return up to three), in order.
    function msgRunActions(msg) {
        var out = [], acts = (msg && Array.isArray(msg.actions)) ? msg.actions : (msg && msg.action ? [msg.action] : []);
        for (var i = 0; i < acts.length; i++) {
            var f = runAction(acts[i]);
            if (f) out.push(f);
        }
        return out.join(" · ");
    }

    function askItems(q) {
        var qq = question(q), tick = streamTick;      // read streamTick so token updates re-evaluate the card
        var answered = reply !== null && askFor === qq && !asking;
        var streaming = asking && askQ === qq && streamChunks.length > 0;
        var streamVal = streaming ? streamBody() : "";
        if (aiEnabled && !asking && !answered && (Date.now() - lastPrewarmMs >= 15000)) {
            Qt.callLater(sc.prewarm);
        }
        var body, title, sub;
        if (!aiEnabled) {
            title = I18n.tr("Shell AI is off");
            sub = I18n.tr("Turn it on in System Settings → Spotlight");
            body = sub;
        } else if (streaming) {
            title = streamVal.split("\n")[0];
            sub = I18n.tr("Shell AI");
            body = streamVal;
        } else if (asking && askQ === qq) {
            title = qq; sub = I18n.tr("Shell AI · Thinking…");
            body = I18n.tr("Thinking…");
        } else if (answered) {
            title = String(reply.answer || feedback || I18n.tr("Done")).split("\n")[0];
            sub = I18n.tr("Shell AI") + (feedback ? " · " + feedback : "");
            body = String(reply.answer || "") + (feedback ? (reply.answer ? "\n\n" : "") + feedback : "");
        } else {
            title = I18n.tr("Ask Shell AI") + ": " + qq;
            sub = I18n.tr("Shell AI · Local model · Return to ask");
            body = I18n.tr("Runs on this computer. Can set volume, brightness, Do Not Disturb, dark mode, focus windows, open apps, search your notes and start timers.");
        }
        return [{
            title: title, sub: sub, glyph: "bolt", keepOpen: true,
            card: { kind: "ai", title: (answered || streaming) ? I18n.tr("Shell AI") : qq, subtitle: (answered || streaming) ? qq : sub, body: body },
            run: function () {
                if (sc.aiEnabled) sc.ask(qq);
                else if (sc.bar && sc.bar.openSettings) sc.bar.openSettings("spotlight");
            }
        }];
    }

    function ask(qq) {
        if (!qq) return;
        if (asking && askQ === qq) return;             // same question already running
        var fast = FastPath.parse(qq);
        if (fast) {
            if (asking) { askTimeout.stop(); asking = false; }   // a fast path answer supersedes a running request
            askQ = qq; clearStream();
            feedback = runAction(fast);
            reply = { ok: true, answer: "", action: fast, fastPath: true };
            askFor = qq;
            return;
        }
        // A new question supersedes the running one: bump the id so its late deltas/done are ignored (no 160 s block).
        askQ = qq; asking = true; reply = null; feedback = ""; clearStream();
        activeReqId = ++reqSeq;
        askTimeout.restart();
        sendClient({ op: "ask", id: activeReqId, q: qq, stream: true });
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
            if (aiClient.running) aiClient.running = false;
        }
    }
    Process {
        id: aiClient
        command: ["python3", "-I", sc.aiScript, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => sc.handleClientLine(line) }
        onExited: (code) => {
            sc.clientReady = false;
            sc.pendingClientMsgs = [];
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
    // The model only ever reaches these fixed shell functions; every argument is checked again here.
    function runAction(a) {
        if (!a || typeof a.tool !== "string" || !a.args || typeof a.args !== "object" || !bar) return "";
        var g = a.args, v;
        switch (a.tool) {
        case "set_volume":
            v = clampNum(g.percent, 0, 100); if (v === null) return "";
            bar.setVolume(v / 100); return "✓ " + I18n.tr("Volume") + " " + Math.round(v) + " %";
        case "adjust_volume": {
            v = clampNum(g.delta, -100, 100); if (v === null) return "";
            var curV = Number(bar.volume); if (!isFinite(curV)) curV = 0.5;
            var nextV = Math.max(0, Math.min(1, curV + v / 100));
            bar.setVolume(nextV); return "✓ " + I18n.tr("Volume") + " " + Math.round(nextV * 100) + " %";
        }
        case "set_mute":
            if (typeof g.muted !== "boolean") return "";
            if (bar.muted !== g.muted) bar.toggleMute();
            return "✓ " + I18n.tr("Volume") + " " + (g.muted ? I18n.tr("Off") : Math.round((Number(bar.volume) || 0) * 100) + " %");
        case "set_brightness":
            v = clampNum(g.percent, 1, 100); if (v === null) return "";
            bar.setBrightness(v / 100); return "✓ " + I18n.tr("Brightness") + " " + Math.round(v) + " %";
        case "adjust_brightness": {
            v = clampNum(g.delta, -100, 100); if (v === null) return "";
            var curB = Number(bar.brightness); if (!isFinite(curB)) curB = 0.5;
            var nextB = Math.max(0.01, Math.min(1, curB + v / 100));
            bar.setBrightness(nextB); return "✓ " + I18n.tr("Brightness") + " " + Math.round(nextB * 100) + " %";
        }
        case "set_bluetooth":
            if (typeof g.on !== "boolean") return "";
            if (bar.btOn !== g.on) bar.toggleBt();
            return "✓ " + I18n.tr("Bluetooth") + " " + (g.on ? I18n.tr("On") : I18n.tr("Off"));
        case "set_wifi":
            if (typeof g.on !== "boolean") return "";
            if (bar.wifiOn !== g.on) bar.toggleWifi();
            return "✓ " + I18n.tr("Wi-Fi") + " " + (g.on ? I18n.tr("On") : I18n.tr("Off"));
        case "set_dnd":
            if (typeof g.on !== "boolean") return "";
            bar.setFocusMode(g.on ? "dnd" : "", false);
            return "✓ " + I18n.tr("Do Not Disturb") + " " + (g.on ? I18n.tr("On") : I18n.tr("Off"));
        case "set_appearance":
            if (g.mode !== "dark" && g.mode !== "light") return "";
            bar.setAppearance(g.mode); return "✓ " + (g.mode === "dark" ? I18n.tr("Dark Mode") : I18n.tr("Light Mode"));
        case "focus_window": {
            var fq = String(g.query || "").toLowerCase().trim(); if (!fq) return "";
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
            var apps = bar.searchApps(String(g.name || "").slice(0, 80));
            if (!apps || apps.length === 0) return I18n.tr("No app named") + " “" + g.name + "”";
            bar.launchApp(apps[0]); return "✓ " + I18n.tr("Opened") + " " + apps[0].name;
        }
        case "start_timer": {
            v = clampNum(g.minutes, 0.1, 1440); if (v === null || !bar.hub || !bar.hub.clock) return "";
            var lbl = typeof g.label === "string" ? g.label.replace(/[\x00-\x1f\x7f]/g, " ").slice(0, 60) : "";
            bar.hub.clock.startTimer(Math.round(v * 60000), lbl);
            return "✓ " + I18n.tr("Timer") + " " + (v < 1 ? Math.round(v * 60) + " s" : Math.round(v * 10) / 10 + " min") + (lbl ? " — " + lbl : "");
        }
        }
        return "";
    }

    // ── settings (System Settings → Spotlight) ──
    property bool cfgLoaded: false
    function loadConfig() { if (!cfgProc.running) cfgProc.running = true; }
    function ensureConfig() { if (!cfgLoaded && !cfgProc.running) loadConfig(); }
    Process {
        id: cfgProc
        running: false
        command: ["python3", "-I", sc.aiScript, "config"]
        stdout: StdioCollector { onStreamFinished: {
            var c = null;
            try { c = JSON.parse(text); } catch (e) { c = null; }
            if (!c || typeof c !== "object") return;
            sc.cfgLoaded = true;
            sc.aiEnabled = c.aiEnabled === true;
            sc.aiModel = String(c.aiModel || "");
            sc.aiEndpoint = String(c.aiEndpoint || "");
            sc.contentDirs = Array.isArray(c.contentDirs) ? c.contentDirs : [];
            sc.models = Array.isArray(c.models) ? c.models : [];
        } }
    }
    property var cfgQueue: []
    function setConfig(key, value) {
        if (key === "aiEnabled") aiEnabled = value === true;
        else if (key === "aiModel") aiModel = String(value);
        else if (key === "aiEndpoint") aiEndpoint = String(value);
        else if (key === "contentDirs") contentDirs = String(value).split(/[,:\n]/).map(function (d) { return d.trim(); }).filter(function (d) { return d !== ""; });
        else return;
        cfgQueue = cfgQueue.concat([[key, key === "aiEnabled" ? String(value === true) : String(value)]]);
        if (!cfgSet.running) cfgNext();
        if (key === "aiEnabled" && value !== true) {
            askTimeout.stop();
            asking = false;
            clearStream();
            pendingClientMsgs = [];
            if (aiClient.running) aiClient.running = false;
            Quickshell.execDetached(["python3", "-I", aiScript, "stop"]);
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
        command: ["python3", "-I", sc.aiScript, "config-set", kv[0], kv[1]]
        onExited: sc.cfgNext()
    }
}
