import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "I18n.js" as I18n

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

    function request(q) {
        q = String(q || "").trim();
        if (q === query) return;
        query = q;
        if (q.length < 2) { hits = []; resultsFor = q; debounce.stop(); return; }
        debounce.restart();
    }
    Timer {
        id: debounce
        interval: 120
        onTriggered: if (sc.query.length >= 2 && !providerProc.running) { sc.runFor = sc.query; providerProc.running = true; }
    }
    Process {
        id: providerProc
        command: ["python3", "-I", sc.providerScript, "search", sc.runFor]
        stdout: StdioCollector { onStreamFinished: {
            var a = [];
            try { a = JSON.parse(text); } catch (e) { a = []; }
            sc.hits = Array.isArray(a) ? a : [];
            sc.resultsFor = sc.runFor;
        } }
        onExited: if (sc.runFor !== sc.query) debounce.restart()      // the user typed on: latest query wins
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

    // Rows for the query; [] until the provider answered this exact query. `taken` holds rows already shown,
    // so an open window the shell lists itself does not appear twice.
    function items(q, taken) {
        Qt.callLater(sc.request, String(q || ""));      // not inside the caller's binding: it would loop on `query`
        var s = String(q || "").trim();
        if (s.length < 2 || resultsFor !== s) return [];
        var seen = {};
        for (var i = 0; taken && i < taken.length; i++) seen[String(taken[i].title)] = true;
        var out = [];
        for (var j = 0; j < hits.length; j++) {
            var h = hits[j];
            if (!h || typeof h.title !== "string" || !kindLabel[h.kind]) continue;
            if (h.kind === "window" && seen[h.title]) continue;
            out.push({
                title: h.title,
                sub: I18n.tr(kindLabel[h.kind]) + (h.sub ? " · " + h.sub : ""),
                glyph: kindGlyph[h.kind],
                filePath: h.kind === "content" && h.action ? String(h.action.path || "") : undefined,
                run: actionRun(h.action)
            });
        }
        return out;
    }

    // ── Shell AI: assets/shell-ai.py; nothing runs until the user presses Return on an Ask row ──
    readonly property string aiScript: decodeURIComponent(String(Qt.resolvedUrl("assets/shell-ai.py")).replace(/^file:\/\//, ""))
    property bool aiEnabled: false
    property string aiModel: ""
    property string aiEndpoint: ""
    property var contentDirs: []
    property var models: []
    property string askQ: ""          // question sent
    property string askFor: ""        // question the answer belongs to
    property bool asking: false
    property var reply: null
    property string feedback: ""

    // "?" always opens the Ask card; "ask …" only while Shell AI is on, so app searches like "ask" stay normal
    function isAsk(q) { return (sc.aiEnabled ? /^(\?\s*|ask\s+)\S/i : /^\?\s*\S/).test(String(q || "").trim()); }
    function question(q) {
        return String(q || "").trim().replace(/^(\?\s*|ask\s+)/i, "").replace(/^["“„](.*)["”“]$/, "$1").trim();
    }

    function askItems(q) {
        var qq = question(q);
        var answered = reply !== null && askFor === qq && !asking;
        var body, title, sub;
        if (!aiEnabled) {
            title = I18n.tr("Shell AI is off");
            sub = I18n.tr("Turn it on in System Settings → Spotlight");
            body = sub;
        } else if (asking && askQ === qq) {
            title = qq; sub = I18n.tr("Shell AI · Thinking…");
            body = I18n.tr("Thinking…");
        } else if (answered) {
            title = String(reply.answer || feedback || I18n.tr("Done")).split("\n")[0];
            sub = "Shell AI" + (feedback ? " · " + feedback : "");
            body = String(reply.answer || "") + (feedback ? (reply.answer ? "\n\n" : "") + feedback : "");
        } else {
            title = I18n.tr("Ask Shell AI") + ": " + qq;
            sub = I18n.tr("Shell AI · Local model · Return to ask");
            body = I18n.tr("Runs on this computer. Can set volume, brightness, Do Not Disturb, dark mode, focus windows, open apps, search your notes and start timers.");
        }
        return [{
            title: title, sub: sub, glyph: "bolt", keepOpen: true,
            card: { kind: "ai", title: answered ? "Shell AI" : qq, subtitle: answered ? qq : sub, body: body },
            run: function () { if (sc.aiEnabled) sc.ask(qq); }
        }];
    }

    function ask(qq) {
        if (!qq || asking) return;
        askQ = qq; asking = true; reply = null; feedback = "";
        aiProc.running = true;
    }
    Process {
        id: aiProc
        command: ["python3", "-I", sc.aiScript, "ask", sc.askQ]
        stdout: StdioCollector { onStreamFinished: {
            var r = null;
            try { r = JSON.parse(text); } catch (e) { r = null; }
            if (!r || typeof r !== "object") r = { ok: false, answer: I18n.tr("Shell AI did not answer.") };
            sc.feedback = r.action ? sc.runAction(r.action) : "";
            sc.reply = r;
            sc.askFor = sc.askQ;
            sc.asking = false;
        } }
        onExited: (code) => { if (sc.asking) { sc.reply = { ok: false, answer: I18n.tr("Shell AI did not answer.") }; sc.askFor = sc.askQ; sc.asking = false; } }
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
        case "set_brightness":
            v = clampNum(g.percent, 1, 100); if (v === null) return "";
            bar.setBrightness(v / 100); return "✓ " + I18n.tr("Brightness") + " " + Math.round(v) + " %";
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
        if (key === "aiEnabled" && value !== true) Quickshell.execDetached(["python3", "-I", aiScript, "stop"]);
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
