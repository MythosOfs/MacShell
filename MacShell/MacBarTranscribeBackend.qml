import QtQuick
import Quickshell
import Quickshell.Io
import "shared/I18n.js" as I18n

Scope {
    id: txBackend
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
    function pickColor() {
        var t = function (s) { return I18n.tr(s).replace(/'/g, "'\\''"); };
        barCtx.sh("command -v hyprpicker >/dev/null 2>&1 || { notify-send -a macbar '" + t("Color Picker") + "' '" + t("hyprpicker is not installed") + "'; exit 0; }; "
            + "command -v wl-copy >/dev/null 2>&1 || { notify-send -a macbar '" + t("Color Picker") + "' '" + t("wl-copy is not installed") + "'; exit 0; }; "
            + "c=$(hyprpicker -a -b -l -f hex 2>/dev/null) || exit 0; "
            + "[ -n \"$c\" ] && notify-send -a macbar '" + t("Color copied") + "' \"$c\"");
    }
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
        txClientRestartTimer.stop();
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
    // LT-I: a lost connection says nothing about the microphone. The shown state stays until a status answer replaces it.
    function txAskState() {
        txClientRestartTimer.interval = 500;
        txClientRestartTimer.restart();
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
            txClientRestartTimer.stop();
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
                    if (barCtx.txRecording || barCtx.txBusy) txAskState();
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
                        txAskState();
                        if (barCtx.txError === "") barCtx.txError = errStr;
                    } else barCtx.txState = "idle";
                } else {
                    if (errStr !== "") barCtx.txError = errStr;
                    if (msg.state !== undefined) txApplyStatus(msg);
                    else if (finishedCmd !== "") txAskState();
                    else if (barCtx.txState === "transcribing" || barCtx.txState === "summarizing") barCtx.txState = "idle";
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
        if (crashed || !wasReady) {
            barCtx.txClientFailCount = Math.min(6, barCtx.txClientFailCount + 1);
            if (barCtx.txClientFailCount >= 5) {
                if (barCtx.txError === "") barCtx.txError = "Transcription client failed repeatedly";
                barCtx.txClientQueue = [];
                barCtx.txClientFallback = true;
                txRefresh();
                return;
            }
            if (barCtx.txClientQueue.length > 0 || barCtx.txRecording || barCtx.txBusy || barCtx.txPopOpen) {
                txClientRestartTimer.interval = Math.min(10000, 500 * Math.pow(2, barCtx.txClientFailCount - 1));
                txClientRestartTimer.restart();
            }
            return;
        }
        if (barCtx.txClientQueue.length > 0 || barCtx.txRecording || barCtx.txBusy) {
            txClientRestartTimer.interval = 500;
            txClientRestartTimer.restart();
        }
    }
    function txRun(args) {
        if (txProcess.running) {
            if (args[0] !== "status") barCtx.txPendingArgs = args;
            return false;
        }
        txProcess.isStatus = args[0] === "status";
        txProcess.command = ["python3", "-S", "-B", barCtx.transcribeScript].concat(args);
        txProcess.running = true;
        return true;
    }
    // PERF-103: the status is read straight from the daemon socket (no python3 per second while recording); only when no
    // daemon answers (idle, not started yet) does the helper run, which also reports the idle status.
    function txRefresh() {
        if (txProcess.running || barCtx.txPendingArgs) return;
        if ((barCtx.txDaemonRunning || barCtx.txRecording || barCtx.txBusy) && txStatusSock.poll()) return;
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

    Timer {
        id: txClientRestartTimer
        interval: 500
        repeat: false
        onTriggered: {
            if (barCtx.txClientFallback || (barCtx.lazyIds.txClientProc.running && barCtx.txClientQueue.length > 0)) return;
            if (barCtx.txClientQueue.length === 0 && !barCtx.txRecording && !barCtx.txBusy && !barCtx.txPopOpen) return;
            if (barCtx.txClientQueue.length === 0) barCtx.txClientSend({ cmd: "status" });
            else {
                barCtx.txClientStopping = false;
                barCtx.txClientReady = false;
                barCtx.txClientGotLine = false;
                barCtx.lazyIds.txClientProc.running = true;
            }
        }
    }
    // One status request per poll on the daemon socket (it answers one JSON line, then closes). Self-contained so
    // tests/test_hillclimb_wave8_9_22_macbar.py can run it against a fake daemon. poll() is false when there is no socket path.
    component TxStatusClient: Socket {
        id: txc
        property bool busy: false
        property real since: 0
        signal status(var o)
        signal failed()
        function poll() {
            if (path === "") return false;
            if (busy) {
                if (Date.now() - since < 3000) return true;
                finish(false);                                          // a stuck connection: drop it, the caller falls back
                return false;
            }
            busy = true; since = Date.now();
            connected = true;
            return true;
        }
        function finish(ok) {
            if (!busy) return;
            busy = false;
            connected = false;
            if (!ok) failed();
        }
        parser: SplitParser {
            onRead: line => {
                var o = null;
                try { o = JSON.parse(line); } catch (e) { o = null; }
                if (!o || typeof o !== "object") { txc.finish(false); return; }
                o.running = true;                                       // what the CLI `status` adds when the daemon answered
                txc.status(o);
                txc.finish(true);
            }
        }
        onConnectionStateChanged: {
            if (connected) { write('{"cmd":"status"}\n'); flush(); }
            else finish(false);
        }
        onError: finish(false)
    }
    readonly property string txSockPath: {
        var o = Quickshell.env("MACSHELL_TRANSCRIBE_SOCKET"), d = Quickshell.env("XDG_RUNTIME_DIR");
        return o ? String(o) : (d ? String(d) + "/macshell/live-transcribe.sock" : "");
    }
    TxStatusClient {
        id: txStatusSock
        path: txBackend.txSockPath
        onStatus: o => { if (!txProcess.running && !barCtx.txPendingArgs) barCtx.txApplyStatus(o); }
        onFailed: if (!txProcess.running && !barCtx.txPendingArgs) barCtx.txRun(["status"])
    }
    Timer {
        id: txFallbackRecoverTimer
        interval: 150
        repeat: false
        onTriggered: {
            if (txProcess.running || barCtx.txPendingArgs) return;
            if (!txProcess.isStatus) barCtx.txRefresh();
            else if (barCtx.txState === "transcribing" || barCtx.txState === "summarizing") {
                barCtx.txState = "idle";
                if (barCtx.txError === "") barCtx.txError = "Transcription helper exited without status";
            }
        }
    }
    Process {
        id: txProcess
        property bool isStatus: false
        stdout: StdioCollector {
            onStreamFinished: {
                var o = barCtx.txParseJson(text);
                if (!o) return;
                txFallbackRecoverTimer.stop();
                if (txProcess.isStatus && barCtx.txPendingArgs) return;       // older than the queued command's optimistic state
                if (o.ok === false && o.error) barCtx.txError = String(o.error);
                barCtx.txApplyStatus(o);
            }
        }
        stderr: StdioCollector { onStreamFinished: if (text.trim() !== "") console.log("[macshell-tx]", text.trim()) }
        onExited: if (barCtx.txPendingArgs) { var a = barCtx.txPendingArgs; barCtx.txPendingArgs = null; Qt.callLater(function () { barCtx.txRun(a); }); } else if (barCtx.txState === "transcribing" || barCtx.txState === "summarizing") { txFallbackRecoverTimer.restart(); }
    }
    Timer {
        interval: 1000
        repeat: true
        running: barCtx.txClientFallback && (barCtx.txRecording || barCtx.txBusy)
        onTriggered: barCtx.txRefresh()
    }
    Timer { interval: 1400; running: barCtx.txClientFallback && (barCtx.txRecording || barCtx.txBusy || barCtx.txPopOpen); onTriggered: barCtx.txRefresh() }
}
