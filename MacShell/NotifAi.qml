import QtQuick
import Quickshell.Io

// Non-visual bridge to assets/notif-ai.py. Owns the settings (shared spotlight-content.json via shell-ai.py) and
// one persistent NDJSON client, so summaries / triage / replies run off the UI thread. When the feature is off or
// the model is missing every call comes back ok=false and the caller keeps its quiet, non-AI behaviour.
Item {
    id: nai

    property var barCtx: null
    visible: false
    width: 0
    height: 0

    readonly property string scriptPath: decodeURIComponent(String(Qt.resolvedUrl("assets/notif-ai.py")).replace(/^file:\/\//, ""))

    property bool loaded: false
    property bool aiEnabled: false
    property bool summaryOn: true
    property bool priorityOn: false
    property bool repliesOn: true
    property string model: ""
    property bool modelReady: false
    property var models: []

    property int reqSeq: 0
    property var pending: ({})
    property bool clientReady: false
    property var sendQueue: []
    property bool starting: false

    signal configChanged()

    Component.onCompleted: loadConfig()

    function applyConfig(c) {
        if (!c || typeof c !== "object") return;
        aiEnabled = c.notifAiEnabled === true;
        summaryOn = c.notifAiSummary !== false;
        priorityOn = c.notifAiPriority === true;
        repliesOn = c.notifAiReplies !== false;
        model = String(c.notifAiModel || "");
        modelReady = String(c.modelPath || "") !== "";
        models = Array.isArray(c.models) ? c.models : [];
        loaded = true;
        configChanged();
    }

    function loadConfig() {
        if (!cfgProc.running) cfgProc.running = true;
    }

    function setConfig(key, value) {
        if (key === "notifAiEnabled") {
            aiEnabled = value === true;
            if (!aiEnabled) stopClient();
        } else if (key === "notifAiSummary") summaryOn = value === true;
        else if (key === "notifAiPriority") priorityOn = value === true;
        else if (key === "notifAiReplies") repliesOn = value === true;
        else if (key === "notifAiModel") model = String(value || "");
        else return;
        cfgQueue = cfgQueue.concat([[key, String(value === true ? "true" : value)]]);
        configChanged();
        if (!cfgSet.running) cfgNext();
    }

    property var cfgQueue: []
    function cfgNext() {
        if (cfgQueue.length === 0) return;
        var kv = cfgQueue[0];
        cfgQueue = cfgQueue.slice(1);
        cfgSet.command = ["python3", "-S", "-B", "-I", scriptPath, "config-set", kv[0], kv[1]];
        cfgSet.running = true;
    }

    Process {
        id: cfgProc
        running: false
        command: ["python3", "-S", "-B", "-I", nai.scriptPath, "config"]
        stdout: StdioCollector {
            onStreamFinished: {
                if (cfgSet.running || nai.cfgQueue.length > 0) return;     // a write is on its way: its exit asks again
                var c = null;
                try { c = JSON.parse(text); } catch (e) { c = null; }
                nai.applyConfig(c);
            }
        }
    }

    Process {
        id: cfgSet
        running: false
        // all written: ask again, so "Local model found" follows a new model path instead of the one from shell start
        onExited: { if (nai.cfgQueue.length > 0) nai.cfgNext(); else nai.loadConfig(); }
    }

    // ── persistent client ──
    function ensureClient() {
        if (!aiEnabled) return;
        if (aiClient.running) return;
        starting = true;
        aiClient.running = true;
    }

    function stopClient() {
        sendQueue = [];
        pending = ({});
        clientReady = false;
        starting = false;
        if (aiClient.running) aiClient.running = false;
    }

    function send(obj) {
        ensureClient();
        if (!aiEnabled) {
            deliver(obj.id, { ok: false, error: "disabled" });
            return;
        }
        if (!aiClient.running) {
            // the Process start is asynchronous: hold the message until "ready"
            sendQueue = sendQueue.concat([obj]);
            return;
        }
        if (!clientReady) { sendQueue = sendQueue.concat([obj]); return; }
        try { aiClient.write(JSON.stringify(obj) + "\n"); }
        catch (e) { deliver(obj.id, { ok: false, error: "write" }); }
    }

    function flushQueue() {
        var q = sendQueue;
        sendQueue = [];
        for (var i = 0; i < q.length; i++) {
            try { aiClient.write(JSON.stringify(q[i]) + "\n"); }
            catch (e) { deliver(q[i].id, { ok: false, error: "write" }); }
        }
    }

    function deliver(id, res) {
        var p = pending[id];
        if (!p) return;
        var next = {};
        for (var k in pending) if (String(k) !== String(id)) next[k] = pending[k];
        pending = next;
        if (typeof p.cb === "function") { try { p.cb(res || {}); } catch (e) {} }
    }

    function handleLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") { clientReady = true; starting = false; flushQueue(); }
        else if (msg.type === "done") deliver(msg.id, msg);
    }

    Process {
        id: aiClient
        running: false
        command: ["python3", "-S", "-B", "-I", nai.scriptPath, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => nai.handleLine(line) }
        onExited: {
            nai.clientReady = false;
            nai.starting = false;
            var p = nai.pending;
            nai.pending = ({});
            for (var k in p) {
                if (typeof p[k].cb === "function") { try { p[k].cb({ ok: false, error: "exited" }); } catch (e) {} }
            }
        }
    }

    // ── requests ──
    function request(kind, payload, cb) {
        if (!aiEnabled) { if (cb) cb({ ok: false, error: "disabled" }); return 0; }
        var id = ++reqSeq;
        var p = {};
        for (var k in pending) p[k] = pending[k];
        p[id] = { cb: cb };
        pending = p;
        var obj = { op: kind, id: id };
        for (var pk in payload) obj[pk] = payload[pk];
        send(obj);
        return id;
    }

    function summarize(target, lang, cb) {
        var items = [];
        for (var i = 0; i < target.items.length; i++) {
            items.push({ summary: target.items[i].summary, body: target.items[i].body });
        }
        return request("summary", { app: target.app, items: items, lang: lang || "" }, cb);
    }

    function triage(rec, cb) {
        return request("triage", { app: rec.app, summary: rec.summary, body: rec.body }, cb);
    }

    function replies(rec, lang, cb) {
        return request("replies", { app: rec.app, summary: rec.summary, body: rec.body, lang: lang || "" }, cb);
    }
}
