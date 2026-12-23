import QtQuick
import Quickshell

Scope {
    property var barCtx: null
    function txParseJson(raw) {
        var lines = String(raw || "").trim().split("\n");
        for (var i = lines.length - 1; i >= 0; i--) {
            var line = lines[i].trim();
            if (line.charAt(0) !== "{") continue;
            try { return JSON.parse(line); } catch (err) { }
        }
        return null;
    }
    function txToggle() {
        if (barCtx.txRecording) barCtx.txStop(); else barCtx.txStart();
    }
    function txOpen() { barCtx.txRequest(); }
    function pickColor() { barCtx.sh("c=$(hyprpicker -a) && [ -n \"$c\" ] && notify-send -a macbar 'Color copied' \"$c\""); }
    // ── Spotlight file search + Quick Look preview: one persistent NDJSON client, 0 forks/keystroke ──
    function txApplyStatus(o) {
        if (!o || typeof o !== "object") return;
        if (o.state !== undefined) barCtx.txState = String(o.state);
        if (o.seconds !== undefined) barCtx.txSecs = Math.max(0, Number(o.seconds) || 0);
        if (o.transcript !== undefined) barCtx.txTranscript = String(o.transcript || "");
        if (o.summary !== undefined) barCtx.txSummary = String(o.summary || "");
        if (o.file !== undefined) barCtx.txFile = String(o.file || "");
        if (o.error !== undefined) barCtx.txError = String(o.error || "");
        if (o.available !== undefined) barCtx.txAvailable = !!o.available;
        if (o.summaryAvailable !== undefined) barCtx.txSummaryAvailable = !!o.summaryAvailable;
        if (o.model !== undefined) barCtx.txModel = String(o.model || "");
        if (o.dir !== undefined) barCtx.txDir = String(o.dir || "");
        if (o.running !== undefined) barCtx.txDaemonRunning = !!o.running;
    }
    function txClientQueuePush(payload) {
        var q = barCtx.txClientQueue.slice();
        if (payload.cmd === "status" || payload.cmd === "subscribe") {
            for (var i = 0; i < q.length; i++) {
                if (q[i] && q[i].cmd === payload.cmd) return;
            }
        }
        q.push(payload);
        barCtx.txClientQueue = q;
    }
    function txClientWriteObj(payload) {
        try {
            barCtx.lazyIds.txClientProc.write(JSON.stringify(payload) + "\n");
            return true;
        } catch (e) {
            barCtx.txClientReady = false;
            barCtx.txSubscribed = false;
            barCtx.txSubReqId = 0;
            if (payload.cmd !== "status" && payload.cmd !== "subscribe") txClientQueuePush(payload);
            if (barCtx.lazyIds.txClientProc.running) barCtx.lazyIds.txClientProc.running = false;
            return false;
        }
    }
    function txClientSend(payload) {
        var req = payload;
        var id = ++barCtx.txClientReqSeq;
        req.id = id;
        var nextInflight = {};
        if (req.cmd === "start" || req.cmd === "stop" || req.cmd === "summary") {
            var now = Date.now();
            var curInflight = (barCtx.txInflightCmds && typeof barCtx.txInflightCmds === "object") ? barCtx.txInflightCmds : {};
            var inflightKeys = Object.keys(curInflight);
            for (var ik = 0; ik < inflightKeys.length; ik++) {
                var k = inflightKeys[ik], ent = curInflight[k];
                if (ent && (now - Number(ent.ts || 0)) < 15000) nextInflight[k] = ent;
            }
            nextInflight[String(id)] = { cmd: req.cmd, ts: now };
            barCtx.txInflightCmds = nextInflight;
            if (req.cmd === "stop") barCtx.txIgnoreRecordingUntilMs = now + 500;
            else if (req.cmd === "start") barCtx.txIgnoreRecordingUntilMs = 0;
        }
        barCtx.lazyIds.txClientIdleTimer.stop();
        barCtx.lazyIds.txClientRestartTimer.stop();
        if (!barCtx.lazyIds.txClientProc.running) {
            barCtx.txClientStopping = false;
            barCtx.txClientReady = false;
            barCtx.txClientGotLine = false;
            barCtx.txSubscribed = false;
            barCtx.txSubReqId = 0;
            txClientQueuePush(req);
            barCtx.lazyIds.txClientProc.running = true;
            return id;
        }
        if (!barCtx.txClientReady) {
            txClientQueuePush(req);
            return id;
        }
        txClientWriteObj(req);
        return id;
    }
    function txClientEnsureSubscribed() {
        if (barCtx.txSubscribed || barCtx.txClientFallback) return;
        for (var i = 0; i < barCtx.txClientQueue.length; i++) {
            if (barCtx.txClientQueue[i] && barCtx.txClientQueue[i].cmd === "subscribe") return;
        }
        barCtx.txSubscribed = true;
        barCtx.txSubReqId = txClientSend({ cmd: "subscribe" });
    }
    function txClientStopIdle() {
        var activeInflight = (barCtx.txInflightCmds && typeof barCtx.txInflightCmds === "object") ? barCtx.txInflightCmds : {};
        var now = Date.now();
        var activeKeys = Object.keys(activeInflight);
        for (var ai = 0; ai < activeKeys.length; ai++) {
            var aEnt = activeInflight[activeKeys[ai]];
            if (aEnt && (now - Number(aEnt.ts || 0)) < 15000) return;
        }
        if (barCtx.txPopOpen || barCtx.txRecording || barCtx.txBusy || barCtx.txClientQueue.length > 0) return;
        if (barCtx.lazyIds.txClientProc.running) {
            barCtx.txClientStopping = true;
            barCtx.txClientReady = false;
            barCtx.txSubscribed = false;
            barCtx.txSubReqId = 0;
            barCtx.txInflightCmds = ({});
            barCtx.lazyIds.txClientProc.running = false;
        }
    }
    function txOnPopOpenChanged() {
        if (barCtx.txPopOpen) {
            barCtx.lazyIds.txClientIdleTimer.stop();
            barCtx.lazyIds.txClientRestartTimer.stop();
            if (barCtx.txClientFallback) { txRefresh(); return; }
            barCtx.txClientFailCount = 0;
            txClientSend({ cmd: "status" });
        } else if (!barCtx.txRecording && !barCtx.txBusy && barCtx.txClientQueue.length === 0 && barCtx.lazyIds.txClientProc.running) {
            barCtx.lazyIds.txClientIdleTimer.restart();
        }
    }
    function txHandleClientLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        barCtx.txClientGotLine = true;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (!msg || typeof msg !== "object") return;
        function sweepInflight(now) {
            var next = {};
            var cur = (barCtx.txInflightCmds && typeof barCtx.txInflightCmds === "object") ? barCtx.txInflightCmds : {};
            var keys = Object.keys(cur);
            var changed = false;
            for (var si = 0; si < keys.length; si++) {
                var sk = keys[si], se = cur[sk];
                if (se && (now - Number(se.ts || 0)) < 15000) next[sk] = se;
                else changed = true;
            }
            if (changed || !barCtx.txInflightCmds || typeof barCtx.txInflightCmds !== "object") barCtx.txInflightCmds = next;
            return next;
        }
        function hasInflightCmd(cmd) {
            var active = sweepInflight(Date.now());
            var keys = Object.keys(active);
            for (var hi = 0; hi < keys.length; hi++) {
                if (active[keys[hi]] && active[keys[hi]].cmd === cmd) return true;
            }
            return false;
        }
        var remaining = {};
        var partial = {};
        if (msg.type === "ready") {
            barCtx.txClientReady = true;
            barCtx.txClientFailCount = 0;
            var queued = barCtx.txClientQueue;
            barCtx.txClientQueue = [];
            for (var i = 0; i < queued.length; i++) {
                if (!txClientWriteObj(queued[i])) break;
            }
            return;
        }
        if (msg.type === "event") {
            barCtx.txDaemonRunning = true;
            var evState = String(msg.state || "");
            var now = Date.now();
            // AI3-BUG-009: only suppress stale `recording` state events while a `stop` command is in flight
            // (or during the post-stop grace window) — never during `start`/`summary`, and never live partials.
            if (evState === "recording" && (hasInflightCmd("stop") || (barCtx.txState === "transcribing" && now < barCtx.txIgnoreRecordingUntilMs))) {
                if (typeof msg.transcript === "string" && msg.transcript !== "" && msg.transcript.length >= barCtx.txTranscript.length)
                    barCtx.txTranscript = msg.transcript;
                return;
            }
            txApplyStatus(msg);
            if (!barCtx.txPopOpen && !barCtx.txRecording && !barCtx.txBusy && barCtx.txClientQueue.length === 0) barCtx.lazyIds.txClientIdleTimer.restart();
            return;
        }
        if (msg.type === "done") {
            var mid = Number(msg.id || 0);
            if (msg.subscribe === true || (barCtx.txSubReqId !== 0 && mid === barCtx.txSubReqId)) {
                barCtx.txSubscribed = false;
                barCtx.txSubReqId = 0;
                if (msg.ok === false) {
                    barCtx.txDaemonRunning = false;
                    if (barCtx.txState === "transcribing" || barCtx.txState === "summarizing" || barCtx.txState === "recording") {
                        barCtx.txState = "idle";
                        if (barCtx.txError === "") barCtx.txError = String(msg.error || "Transcription daemon stopped");
                    }
                }
                return;
            }
            var inflight = sweepInflight(Date.now());
            var midKey = String(mid);
            var matched = (mid !== 0 && inflight[midKey]) ? inflight[midKey] : null;
            var finishedCmd = "";
            var inflightKeys = Object.keys(inflight);
            var hasAnyOtherInflight = false;
            var hasNewerInflight = false;
            for (var rk = 0; rk < inflightKeys.length; rk++) {
                var rKey = inflightKeys[rk];
                if (matched && rKey === midKey) continue;
                remaining[rKey] = inflight[rKey];
                hasAnyOtherInflight = true;
                if (Number(rKey) > mid) hasNewerInflight = true;
            }
            if (matched) {
                finishedCmd = String(matched.cmd || "");
                barCtx.txInflightCmds = remaining;
            } else if (hasAnyOtherInflight) {
                return;
            }
            if (matched && hasNewerInflight) {
                var msgKeys = Object.keys(msg);
                for (var mk = 0; mk < msgKeys.length; mk++) {
                    var mKey = msgKeys[mk];
                    if (mKey !== "state") partial[mKey] = msg[mKey];
                }
                if (msg.ok === false) {
                    var pErr = String(msg.error || "");
                    if (pErr !== "" && barCtx.txError === "") barCtx.txError = pErr;
                } else {
                    if (msg.ok === true && msg.running !== false) barCtx.txDaemonRunning = true;
                    txApplyStatus(partial);
                }
                return;
            }
            if (msg.ok === false) {
                var errStr = String(msg.error || "");
                if (errStr === "no-daemon") {
                    barCtx.txDaemonRunning = false;
                    if (finishedCmd === "start" || finishedCmd === "stop" || finishedCmd === "summary") {
                        barCtx.txState = "idle";
                        if (barCtx.txError === "") barCtx.txError = errStr;
                    } else if (barCtx.txState === "transcribing" || barCtx.txState === "summarizing") {
                        barCtx.txState = "idle";
                    }
                } else {
                    if (errStr !== "") barCtx.txError = errStr;
                    if (msg.state !== undefined) txApplyStatus(msg);
                    else if (finishedCmd !== "" || barCtx.txState === "transcribing" || barCtx.txState === "summarizing") barCtx.txState = "idle";
                }
            } else {
                if (msg.running === false) barCtx.txDaemonRunning = false;
                else if (msg.ok === true) barCtx.txDaemonRunning = true;
                txApplyStatus(msg);
                if (barCtx.txRecording || barCtx.txBusy || (barCtx.txPopOpen && barCtx.txDaemonRunning)) txClientEnsureSubscribed();
            }
            if (!barCtx.txPopOpen && !barCtx.txRecording && !barCtx.txBusy && barCtx.txClientQueue.length === 0) barCtx.lazyIds.txClientIdleTimer.restart();
        }
    }
    function txHandleClientExit(exitCode, exitStatus) {
        var wasReady = barCtx.txClientReady;
        var gotLine = barCtx.txClientGotLine;
        var stopping = barCtx.txClientStopping;
        barCtx.txClientReady = false;
        barCtx.txClientGotLine = false;
        barCtx.txClientStopping = false;
        barCtx.txSubscribed = false;
        barCtx.txSubReqId = 0;
        barCtx.txInflightCmds = ({});
        if (stopping) { barCtx.txClientQueue = []; return; }
        if (!wasReady && !gotLine && exitCode === 2) {
            barCtx.txClientFallback = true;
            barCtx.txClientQueue = [];
            txRefresh();
            return;
        }
        var crashed = exitCode !== 0 || exitStatus !== 0;
        if (barCtx.txState === "transcribing" || barCtx.txState === "summarizing") {
            barCtx.txState = "idle";
            if (crashed && barCtx.txError === "") barCtx.txError = "Transcription process exited (" + exitCode + ")";
        }
        if (crashed || !wasReady) {
            barCtx.txClientFailCount = Math.min(6, barCtx.txClientFailCount + 1);
            if (barCtx.txClientFailCount >= 5) {
                if (barCtx.txRecording || barCtx.txBusy) barCtx.txState = "idle";
                if (barCtx.txError === "") barCtx.txError = "Transcription client failed repeatedly";
                barCtx.txClientQueue = [];
                return;
            }
            if (barCtx.txClientQueue.length > 0 || barCtx.txRecording || barCtx.txPopOpen) {
                barCtx.lazyIds.txClientRestartTimer.interval = Math.min(10000, 500 * Math.pow(2, barCtx.txClientFailCount - 1));
                barCtx.lazyIds.txClientRestartTimer.restart();
            }
            return;
        }
        if (barCtx.txClientQueue.length > 0 || barCtx.txRecording || barCtx.txBusy) {
            barCtx.lazyIds.txClientRestartTimer.interval = 500;
            barCtx.lazyIds.txClientRestartTimer.restart();
        }
    }
    function txRun(args) {
        if (barCtx.lazyIds.txProcess.running) {
            if (args[0] !== "status") barCtx.txPendingArgs = args;
            return false;
        }
        barCtx.lazyIds.txProcess.isStatus = args[0] === "status";
        barCtx.lazyIds.txProcess.command = ["python3", "-S", "-B", barCtx.transcribeScript].concat(args);
        barCtx.lazyIds.txProcess.running = true;
        return true;
    }
    // PERF-103: the status is read straight from the daemon socket (no python3 per second while recording); only when no
    // daemon answers (idle, not started yet) does the helper run, which also reports the idle status.
    function txRefresh() {
        if (barCtx.lazyIds.txProcess.running || barCtx.txPendingArgs) return;
        if ((barCtx.txDaemonRunning || barCtx.txRecording || barCtx.txBusy) && barCtx.lazyIds.txStatusSock.poll()) return;
        txRun(["status"]);
    }
    function txStartArgs() {
        // an unknown source / mode (hand-edited settings) falls back instead of the helper refusing to start
        var a = ["start", "--source", barCtx.txSource === "system" ? "system" : "mic", "--mode", barCtx.txMode === "dictation" ? "dictation" : "note", "--language", barCtx.txLanguage];
        if (barCtx.txMode === "dictation" && barCtx.txAutoPaste) a.push("--auto-paste");
        if (barCtx.txNano) a.push("--nano");
        return a;
    }
    function txStart() {
        barCtx.txError = ""; barCtx.txTranscript = ""; barCtx.txSummary = ""; barCtx.txFile = ""; barCtx.txSecs = 0;
        barCtx.txState = "recording";
        if (barCtx.txClientFallback) { txRun(txStartArgs()); return; }
        txClientSend({
            cmd: "start",
            source: barCtx.txSource === "system" ? "system" : "mic",
            mode: barCtx.txMode === "dictation" ? "dictation" : "note",
            language: barCtx.txLanguage,
            autoPaste: barCtx.txMode === "dictation" && barCtx.txAutoPaste,
            nano: barCtx.txNano
        });
    }
    function txStop() {
        if (!barCtx.txRecording) return;
        barCtx.txState = "transcribing";
        if (barCtx.txClientFallback) { txRun(["stop"]); return; }
        txClientSend({ cmd: "stop" });
    }
    function txSummarize() {
        if (barCtx.txTranscript === "" || barCtx.txBusy || barCtx.txRecording) return;
        barCtx.txSummary = "";
        barCtx.txState = "summarizing";
        if (barCtx.txClientFallback) { txRun(["summary"]); return; }
        txClientSend({ cmd: "summary" });
    }
    function txCopy() {
        if (barCtx.txTranscript === "") return;
        Quickshell.execDetached(["wl-copy", "--", barCtx.txTranscript]);
    }
}
