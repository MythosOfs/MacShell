import QtQuick
import Quickshell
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
    property var pending: new Map()
    property int pendingCount: 0
    property var pendingTs: []          // [{ id, ts }] fallback timeout tracking when plain object injected in unit tests
    property bool hasPending: pendingCount > 0 || pendingTs.length > 0
    property bool clientReady: false
    property var sendQueue: []
    readonly property int maxSendQueue: 32
    property bool starting: false
    property bool stopping: false
    property bool wantClient: false
    property int reqTimeoutMs: 45000
    property int restartBackoffMs: 250
    property int restartAttempts: 0
    readonly property int maxRestartAttempts: 2
    readonly property int maxCrashBackoffMs: 30000
    readonly property int maxSummaryItems: 12
    readonly property int maxTriageSummaryChars: 300
    readonly property int maxTriageBodyChars: 600
    readonly property int maxAppChars: 80
    readonly property int maxLangChars: 8
    property double crashCooldownUntil: 0

    signal configChanged()

    Component.onCompleted: loadConfig()

    function applyConfig(c) {
        if (!c || typeof c !== "object") return;
        var wasEnabled = aiEnabled;
        aiEnabled = c.notifAiEnabled === true;
        summaryOn = c.notifAiSummary !== false;
        priorityOn = c.notifAiPriority === true;
        repliesOn = c.notifAiReplies !== false;
        model = String(c.notifAiModel || "");
        modelReady = String(c.modelPath || "") !== "";
        models = Array.isArray(c.models) ? c.models : [];
        loaded = true;
        if (wasEnabled && !aiEnabled) {
            stopClient();
            Quickshell.execDetached(["python3", "-S", "-B", "-I", scriptPath, "stop"]);
        }
        configChanged();
    }

    function loadConfig() {
        if (!cfgProc.running) cfgProc.running = true;
    }

    function setConfig(key, value) {
        if (key === "notifAiEnabled") {
            aiEnabled = value === true;
            if (!aiEnabled) {
                stopClient();
                Quickshell.execDetached(["python3", "-S", "-B", "-I", scriptPath, "stop"]);
            }
        } else if (key === "notifAiSummary") summaryOn = value === true;
        else if (key === "notifAiPriority") priorityOn = value === true;
        else if (key === "notifAiReplies") repliesOn = value === true;
        else if (key === "notifAiModel") model = String(value || "");
        else return;
        var queued = value === true ? "true" : value === false ? "false" : (value === null || value === undefined ? "" : String(value));
        cfgQueue = cfgQueue.concat([[key, queued]]);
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
        wantClient = true;
        if (aiClient.running || stopping) return;
        // Circuit breaker: after repeated unexpected exits wait out the exponential cooldown
        // before forking a new client, so a broken backend cannot trigger a re-fork storm.
        if (Date.now() < crashCooldownUntil) return;
        starting = true;
        aiClient.running = true;
    }

    function stopClient() {
        wantClient = false;
        sendQueue = [];
        pendingTs = [];
        restartTimer.stop();
        restartAttempts = 0;
        if (typeof crashCooldownUntil !== "undefined") crashCooldownUntil = 0;
        var p = pending;
        clientReady = false;
        starting = false;
        if (aiClient.running) {
            stopping = true;
            aiClient.running = false;
        }
        if (p instanceof Map) {
            pending = new Map();
            pendingCount = 0;
            p.forEach(function (ent) {
                if (ent && typeof ent.cb === "function") {
                    try { ent.cb({ ok: false, error: "stopped" }); } catch (e) {}
                }
            });
        } else {
            pending = ({});
            for (var k in p) {
                if (p[k] && typeof p[k].cb === "function") {
                    try { p[k].cb({ ok: false, error: "stopped" }); } catch (e) {}
                }
            }
        }
    }

    function recordPendingTs(id) {
        if (pending instanceof Map) {
            var ent = pending.get(String(id));
            if (ent) ent.ts = Date.now();
            return;
        }
        var now = Date.now(), next = [], sid = String(id);
        for (var i = 0; i < pendingTs.length; i++) {
            if (String(pendingTs[i].id) !== sid) next.push(pendingTs[i]);
        }
        next.push({ id: sid, ts: now });
        pendingTs = next;
    }

    function dropFromSendQueue(id) {
        if (sendQueue.length === 0) return;
        var sid = String(id), next = [];
        for (var i = 0; i < sendQueue.length; i++) {
            if (String(sendQueue[i].id) !== sid) next.push(sendQueue[i]);
        }
        sendQueue = next;
    }

    function dropPendingTs(id) {
        if (pendingTs.length === 0) return;
        var sid = String(id), next = [];
        for (var i = 0; i < pendingTs.length; i++) {
            if (String(pendingTs[i].id) !== sid) next.push(pendingTs[i]);
        }
        pendingTs = next;
    }

    function expirePending() {
        var now = Date.now(), expired = [];
        if (pending instanceof Map) {
            pending.forEach(function (ent, key) {
                if (ent && typeof ent.ts === "number" && (now - ent.ts) >= reqTimeoutMs) expired.push(key);
            });
        } else {
            var next = [];
            for (var i = 0; i < pendingTs.length; i++) {
                var entry = pendingTs[i];
                if ((now - entry.ts) >= reqTimeoutMs) expired.push(entry.id);
                else next.push(entry);
            }
            pendingTs = next;
        }
        for (var j = 0; j < expired.length; j++) {
            dropFromSendQueue(expired[j]);
            deliver(expired[j], { ok: false, error: "timeout" });
        }
    }

    Timer {
        id: restartTimer
        interval: nai.restartBackoffMs
        repeat: false
        onTriggered: {
            if (!nai.aiEnabled || !nai.wantClient || nai.sendQueue.length === 0) return;
            if (aiClient.running || nai.stopping) return;
            nai.starting = true;
            aiClient.running = true;
        }
    }

    Timer {
        id: reqTimeoutTimer
        interval: 2000
        repeat: true
        running: nai.hasPending
        onTriggered: nai.expirePending()
    }

    function send(obj) {
        ensureClient();
        if (!aiEnabled) {
            deliver(obj.id, { ok: false, error: "disabled" });
            return;
        }
        if (typeof crashCooldownUntil !== "undefined" && Date.now() < crashCooldownUntil && !aiClient.running) {
            deliver(obj.id, { ok: false, error: "cooldown" });
            return;
        }
        recordPendingTs(obj.id);
        if (stopping || !aiClient.running || !clientReady) {
            // hold while Process starts, restarts after stop, or waits for "ready" (capped at maxSendQueue)
            var q = sendQueue.concat([obj]);
            if (q.length > maxSendQueue) {
                var dropped = q.slice(0, q.length - maxSendQueue);
                sendQueue = q.slice(q.length - maxSendQueue);
                for (var di = 0; di < dropped.length; di++) {
                    deliver(dropped[di].id, { ok: false, error: "queue_full" });
                }
                return;
            }
            sendQueue = q;
            return;
        }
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
        dropPendingTs(id);
        dropFromSendQueue(id);
        var p = null;
        if (pending instanceof Map) {
            var sid = String(id);
            p = pending.get(sid);
            if (!p) return;
            pending.delete(sid);
            pendingCount = pending.size;
        } else {
            p = pending[id];
            if (!p) return;
            delete pending[id];
        }
        if (typeof p.cb === "function") { try { p.cb(res || {}); } catch (e) {} }
    }

    function handleLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") { clientReady = true; starting = false; restartAttempts = 0; crashCooldownUntil = 0; flushQueue(); }
        else if (msg.type === "done") deliver(msg.id, msg);
    }

    function handleClientExit(wasStopping) {
        stopping = false;
        clientReady = false;
        starting = false;
        // Only restart when the old client exited from an intentional stopClient() and the user
        // re-enabled + queued a new request mid-shutdown. Unexpected exits before "ready" never
        // loop in a 0-ms fork-exec storm, and restarts are capped + backed off via restartTimer.
        if (wasStopping && wantClient && sendQueue.length > 0 && aiEnabled && restartAttempts < maxRestartAttempts) {
            var isQueued = function (id) {
                for (var qi = 0; qi < sendQueue.length; qi++) {
                    if (String(sendQueue[qi].id) === String(id)) return true;
                }
                return false;
            };
            var keys = [];
            if (pending instanceof Map) {
                pending.forEach(function (_v, k) { keys.push(k); });
            } else {
                keys = Object.keys(pending);
            }
            for (var ki = 0; ki < keys.length; ki++) {
                var pk = keys[ki];
                if (!isQueued(pk)) deliver(pk, { ok: false, error: "stopped" });
            }
            if (sendQueue.length > 0) {
                restartAttempts++;
                restartTimer.interval = restartBackoffMs * Math.pow(2, Math.max(0, restartAttempts - 1));
                restartTimer.restart();
                return;
            }
        }
        if (!wasStopping) {
            // Unexpected exit: keep counting and back off exponentially with a cooldown.
            // Never reset restartAttempts here — only a successful "ready" or stopClient() may.
            restartAttempts++;
            var expShift = Math.min(Math.max(0, restartAttempts - 1), 7);
            var backoff = restartBackoffMs * Math.pow(2, expShift);
            var cap = (typeof maxCrashBackoffMs !== "undefined") ? maxCrashBackoffMs : 30000;
            if (backoff > cap) backoff = cap;
            if (typeof crashCooldownUntil !== "undefined") crashCooldownUntil = Date.now() + backoff;
        }
        restartTimer.stop();
        if (wasStopping) restartAttempts = 0;
        sendQueue = [];
        var p = pending;
        pendingTs = [];
        var err = wasStopping ? "stopped" : "exited";
        if (p instanceof Map) {
            pending = new Map();
            pendingCount = 0;
            p.forEach(function (ent) {
                if (ent && typeof ent.cb === "function") {
                    try { ent.cb({ ok: false, error: err }); } catch (e) {}
                }
            });
        } else {
            pending = ({});
            var pKeys = Object.keys(p);
            for (var i = 0; i < pKeys.length; i++) {
                var ent = p[pKeys[i]];
                if (ent && typeof ent.cb === "function") {
                    try { ent.cb({ ok: false, error: err }); } catch (e) {}
                }
            }
        }
    }

    Process {
        id: aiClient
        running: false
        command: ["python3", "-S", "-B", "-I", nai.scriptPath, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => nai.handleLine(line) }
        onExited: nai.handleClientExit(nai.stopping)
    }

    // ── requests ──
    function request(kind, payload, cb) {
        if (!aiEnabled) { if (cb) cb({ ok: false, error: "disabled" }); return 0; }
        var id = ++reqSeq;
        if (!(pending instanceof Map)) pending = new Map();
        pending.set(String(id), { cb: cb, ts: Date.now() });
        pendingCount = pending.size;
        var obj = Object.assign({}, { op: kind, id: id }, payload);
        send(obj);
        return id;
    }

    // Payload caps: every string that crosses the NDJSON pipe is clamped here, so a huge item list, a
    // 10 KB notification body or a missing record can never blow up the client (no TypeError, no unbounded IPC):
    // app <= 80 (maxAppChars), summary <= 300 (maxTriageSummaryChars), body <= 600 (maxTriageBodyChars),
    // lang <= 8 (maxLangChars). Each function is self-contained and falls back to the hard 80/8 budget via a
    // typeof guard, so the node harnesses can run one function alone against a bare env object.
    function summarize(target, lang, cb) {
        var t = target || {};
        var appCap = (typeof maxAppChars === "number" && maxAppChars > 0) ? maxAppChars : 80;
        var langCap = (typeof maxLangChars === "number" && maxLangChars > 0) ? maxLangChars : 8;
        var src = Array.isArray(t.items) ? t.items : [];
        var count = Math.min(src.length, maxSummaryItems);
        var items = [];
        for (var i = 0; i < count; i++) {
            var it = src[i] || {};
            items.push({
                summary: String(it.summary != null ? it.summary : "").slice(0, maxTriageSummaryChars),
                body: String(it.body != null ? it.body : "").slice(0, maxTriageBodyChars)
            });
        }
        return request("summary", { app: String(t.app != null ? t.app : "").slice(0, appCap), items: items, lang: String(lang != null ? lang : "").slice(0, langCap) }, cb);
    }

    function triage(rec, cb) {
        var r = rec || {};
        var appCap = (typeof maxAppChars === "number" && maxAppChars > 0) ? maxAppChars : 80;
        var summary = String(r.summary != null ? r.summary : "").slice(0, maxTriageSummaryChars);
        var body = String(r.body != null ? r.body : "").slice(0, maxTriageBodyChars);
        return request("triage", { app: String(r.app != null ? r.app : "").slice(0, appCap), summary: summary, body: body }, cb);
    }

    function replies(rec, lang, cb) {
        var r = rec || {};
        var appCap = (typeof maxAppChars === "number" && maxAppChars > 0) ? maxAppChars : 80;
        var langCap = (typeof maxLangChars === "number" && maxLangChars > 0) ? maxLangChars : 8;
        var summary = String(r.summary != null ? r.summary : "").slice(0, maxTriageSummaryChars);
        var body = String(r.body != null ? r.body : "").slice(0, maxTriageBodyChars);
        return request("replies", { app: String(r.app != null ? r.app : "").slice(0, appCap), summary: summary, body: body, lang: String(lang != null ? lang : "").slice(0, langCap) }, cb);
    }
}
