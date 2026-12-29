import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "WritingTools.js" as Diff
import "shared/I18n.js" as I18n

// System-wide Writing Tools: reads the primary selection, rewrites it with a small local CPU model and offers
// Replace / Copy / Cancel in a Liquid Glass popover. See assets/writing-tools.py for the backend.
Scope {
    id: root
    property var hub: null

    readonly property var bar: hub ? hub.bar : null
    readonly property bool dark: bar ? bar.panelDarkMode : true
    readonly property color accent: bar ? bar.accent : "#0A84FF"
    readonly property string fam: bar ? bar.fontFamily : "Open Runde"
    readonly property bool reduceMotion: bar ? bar.reduceMotion : false
    readonly property color fg: dark ? "#FFFFFF" : "#1D1D1F"
    readonly property color fg2: dark ? Qt.rgba(1, 1, 1, 0.62) : Qt.rgba(0, 0, 0, 0.55)
    readonly property color fg3: dark ? Qt.rgba(1, 1, 1, 0.38) : Qt.rgba(0, 0, 0, 0.34)
    readonly property color sep: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.12)
    readonly property color tile: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06)
    readonly property color hoverC: dark ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.10)

    readonly property string script: decodeURIComponent(String(Qt.resolvedUrl("assets/writing-tools.py")).replace(/^file:\/\//, ""))
    readonly property var modes: [
        { id: "concise", label: I18n.tr("Concise") },
        { id: "professional", label: I18n.tr("Professional") },
        { id: "casual", label: I18n.tr("Casual") },
        { id: "proofread", label: I18n.tr("Proofread") },
        { id: "translate", label: I18n.tr("Translate (DE↔EN)") },
        { id: "summary", label: I18n.tr("Summarize") },
        { id: "custom", label: I18n.tr("Custom Instruction") }
    ]

    // The local model rewrites the whole text or nothing: a shortened one would delete the rest of the selection on Replace.
    readonly property int maxText: 8000
    readonly property string tooLongText: I18n.tr("The selected text is too long for Writing Tools. Select a shorter part.")

    property bool open: false
    property bool clientReady: false
    property bool clientRetried: false     // one restart per request while the panel is open, see client.onExited
    property var pendingMsgs: []
    property int reqSeq: 0
    property int activeId: 0
    property int selectionId: 0
    property string mode: "concise"
    property string sourceText: ""
    property string resultText: ""
    property string streamText: ""
    property var streamChunks: []
    property bool streamDirty: false
    property string instruction: ""
    property string errorText: ""
    property string statusText: ""
    property string selectionSource: ""
    property bool busy: false
    property bool showDiff: false
    property var openScreen: null
    property int instrFocusRequest: 0

    readonly property bool hasResult: resultText.length > 0
    readonly property bool richPreview: !busy && hasResult && showDiff
    readonly property string previewPlain: (busy && streamText.length > 0) ? streamText : (hasResult ? resultText : sourceText)
    // Only build the diff HTML while the Diff view is actually showing.
    readonly property string previewHtml: (showDiff && hasResult) ? Diff.diffHtml(sourceText, resultText) : sourceText

    function focusedScreen() {
        var fm = Hyprland.focusedMonitor;
        if (fm) {
            for (var i = 0; i < Quickshell.screens.length; i++)
                if (Quickshell.screens[i].name === fm.name) return Quickshell.screens[i];
        }
        return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null;
    }
    // an unplugged monitor takes its windows along: show an open panel on one that is left
    // (the compositor has closed the window by then: `visible` reads the screen too, so the new one shows it again)
    Connections {
        target: Quickshell
        function onScreensChanged() { if (Quickshell.screens.indexOf(root.openScreen) < 0) root.openScreen = root.focusedScreen(); }
    }
    function focusInstruction() { instrFocusRequest++; }

    Timer {
        id: streamFlushTimer
        interval: 33
        repeat: false
        onTriggered: root.flushStream()
    }
    // guard against a hung daemon / backend so the spinner can never stick indefinitely.
    Timer {
        id: rewriteTimeout
        interval: 190000
        repeat: false
        onTriggered: {
            if (!root.busy) return;
            root.activeId = 0;
            root.flushStream();
            root.busy = false;
            root.errorText = I18n.tr("Writing Tools did not respond in time.");
            if (client.running) client.running = false;
        }
    }
    Timer {
        id: selectionTimeout
        interval: 5000
        repeat: false
        onTriggered: {
            if (root.selectionId === 0) return;
            root.selectionId = 0;
            root.busy = false;
            root.errorText = I18n.tr("Could not read the selection.");
        }
    }

    function flushStream() {
        streamFlushTimer.stop();
        if (!streamDirty) return;
        streamDirty = false;
        if (streamChunks.length === 0) return;
        var delta = streamChunks.join("");
        streamChunks = [];
        streamText = streamText + delta;
    }
    function appendStream(delta) {
        var s = String(delta || "");
        if (s.length === 0) return;
        var first = streamText.length === 0;
        streamChunks.push(s);
        streamDirty = true;
        if (first) { flushStream(); return; }
        if (!streamFlushTimer.running) streamFlushTimer.start();
    }
    function clearStream() {
        streamFlushTimer.stop();
        streamChunks = [];
        streamDirty = false;
        streamText = "";
    }

    function reset() {
        rewriteTimeout.stop();
        selectionTimeout.stop();
        sourceText = "";
        resultText = "";
        clearStream();
        instruction = "";
        errorText = "";
        statusText = "";
        selectionSource = "";
        busy = false;
        activeId = 0;
        selectionId = 0;
        showDiff = false;
        mode = "concise";
    }

    function openPanel() {
        if (open) return;
        reset();
        openScreen = focusedScreen();
        clientRetried = false;
        open = true;
        ensureClient();
        sendClient({ op: "prewarm", id: ++reqSeq });
    }

    function closePanel() {
        if (!open) return;
        open = false;
        rewriteTimeout.stop();
        selectionTimeout.stop();
        streamFlushTimer.stop();
        busy = false;
        activeId = 0;
        selectionId = 0;
        pendingMsgs = [];
        if (client.running) sendClient({ op: "cancel", id: ++reqSeq });     // a client that already left has nothing to cancel
    }

    function togglePanel() { open ? closePanel() : openPanel(); }

    function ensureClient() {
        if (!client.running) {
            clientReady = false;
            pendingMsgs = [];
            client.running = true;
        }
        requestSelection();
    }

    function requestSelection() {
        selectionId = ++reqSeq;
        selectionTimeout.restart();
        sendClient({ op: "selection", id: selectionId });
    }

    function sendClient(obj) {
        if (!client.running) {
            clientReady = false;
            queueMsg(obj);
            client.running = true;
            return;
        }
        if (!clientReady) {
            queueMsg(obj);
            return;
        }
        try { client.write(JSON.stringify(obj) + "\n"); } catch (e) { rewriteTimeout.stop(); errorText = I18n.tr("Writing Tools are not reachable."); busy = false; }
    }

    function queueMsg(obj) {
        var q = pendingMsgs.slice();
        if (obj.op === "rewrite") {
            q = q.filter(function (m) { return m.op !== "rewrite"; });
        }
        if (q.length >= 6) q = q.slice(q.length - 5);
        q.push(obj);
        pendingMsgs = q;
    }

    function flushMsgs() {
        var q = pendingMsgs;
        pendingMsgs = [];
        for (var i = 0; i < q.length; i++) sendClient(q[i]);
    }

    function handleLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") { clientReady = true; flushMsgs(); return; }
        if (msg.type === "selection") {
            if (!root.open) return;
            if (root.selectionId === 0 || msg.id === undefined || Number(msg.id) !== root.selectionId) return;
            selectionTimeout.stop();
            selectionId = 0;
            clientRetried = false;
            selectionSource = String(msg.source || "");
            sourceText = String(msg.text || "");
            if (msg.error === "too-long") {
                errorText = tooLongText;
                busy = false;
            } else if (sourceText.length === 0) {
                errorText = I18n.tr("Select text in an app first.");
                busy = false;
            } else {
                applyMode(mode);
            }
            return;
        }
        if (activeId === 0 || msg.id === undefined || Number(msg.id) !== activeId) return;
        // clear preview buffer before a CPU-fallback retry streams again.
        if (msg.type === "reset") { clearStream(); return; }
        if (msg.type === "delta") { appendStream(msg.delta); return; }
        if (msg.type === "done") {
            rewriteTimeout.stop();
            flushStream();
            busy = false;
            if (msg.ok === true) {
                resultText = String(msg.text || streamText || "");
                errorText = resultText.length > 0 ? "" : I18n.tr("No preview received.");
            } else if (msg.error !== "cancelled") {
                errorText = String(msg.message || I18n.tr("Writing Tools could not rewrite the text."));
            }
            return;
        }
    }

    function applyMode(id) {
        mode = id;
        errorText = "";
        if (id === "custom" && instruction.trim().length === 0) {
            var hadActive = busy || activeId !== 0;
            rewriteTimeout.stop();
            busy = false;
            activeId = 0;
            clearStream();
            if (hadActive && client.running) sendClient({ op: "cancel", id: ++reqSeq });
            statusText = I18n.tr("Enter an instruction and press Return.");
            focusInstruction();
            return;
        }
        startRewrite();
    }

    function startRewrite() {
        if (!sourceText) {
            if (selectionId !== 0) return;         // still being read: the answer starts the chosen mode
            errorText = I18n.tr("Select text in an app first.");
            return;
        }
        if (sourceText.length > maxText) { errorText = tooLongText; return; }
        if (mode === "custom" && instruction.trim().length === 0) {
            errorText = I18n.tr("Please enter an instruction.");
            focusInstruction();
            return;
        }
        activeId = ++reqSeq;
        clearStream();
        resultText = "";
        errorText = "";
        statusText = "";
        busy = true;
        rewriteTimeout.restart();
        var instr = String(instruction).slice(0, 400);
        sendClient({ op: "rewrite", id: activeId, mode: mode, text: String(sourceText), instruction: instr, stream: true });
    }

    function copyResult() {
        if (!hasResult) return;
        Quickshell.execDetached(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", resultText]);
        closePanel();
    }

    function replaceResult() {
        if (!hasResult) return;
        var text = resultText;
        var terminal = bar && bar.appKind && bar.appKind(bar.activeAppId) === "terminal";
        var mods = terminal ? "CTRL SHIFT" : "CTRL";
        var lua = 'hl.dsp.send_shortcut({ mods = "' + mods + '", key = "v" })';
        var legacy = mods + ", V, activewindow";
        closePanel();
        // The user's own clipboard comes back once the paste is done (not a password manager's entry, that never goes to
        // a file, nor one whose owner does not answer within a second). If the paste was refused the result stays on the clipboard, ready for a paste by hand.
        Quickshell.execDetached(["sh", "-c",
            'umask 077; t=; old=; types=$(timeout 1 wl-paste --list-types 2>/dev/null) || types=; ' +
            'has() { printf "%s\\n" "$types" | grep -qxF -- "$1"; }; ' +
            'if [ -n "$types" ] && ! has x-kde-passwordManagerHint; then ' +
            '  for w in text/uri-list "text/plain;charset=utf-8" UTF8_STRING text/plain image/png; do if has "$w"; then t=$w; break; fi; done; ' +
            '  [ -n "$t" ] || t=$(printf "%s\\n" "$types" | head -n 1); ' +
            '  old=$(mktemp "$XDG_RUNTIME_DIR/writing-tools.XXXXXX") && timeout 1 wl-paste --no-newline --type "$t" > "$old" 2>/dev/null || t=; ' +
            'fi; ' +
            'paste() { hyprctl dispatch "$1" 2>/dev/null | grep -qx ok; }; ' +
            'printf %s "$1" | wl-copy; sleep 0.28; ' +
            'if { paste "$2" || paste "$3"; } && [ -n "$t" ]; then sleep 1; wl-copy --type "$t" < "$old"; fi; ' +
            '[ -z "$old" ] || rm -f -- "$old"',
            "sh", text, lua, legacy]);
    }

    Process {
        id: client
        command: ["python3", "-S", "-B", "-I", root.script, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => root.handleLine(line) }
        onExited: {
            // The panel was opened while the previous client was ending: start a new one and keep what it did not take.
            if (root.open && !root.clientRetried && (root.selectionId !== 0 || root.pendingMsgs.length > 0)) {
                root.clientRetried = true;
                root.clientReady = false;
                root.pendingMsgs = root.pendingMsgs.filter(function (m) { return m.op !== "selection"; });
                if (root.selectionId !== 0) root.requestSelection();
                else client.running = true;
                return;
            }
            if (root.open && root.selectionId !== 0) root.errorText = I18n.tr("Could not read the selection.");
            rewriteTimeout.stop();
            selectionTimeout.stop();
            root.activeId = 0;
            root.selectionId = 0;
            root.clientReady = false;
            root.pendingMsgs = [];
            if (root.busy) {
                root.flushStream();
                root.busy = false;
                root.errorText = I18n.tr("Writing Tools were closed.");
            }
        }
    }

    Timer { id: keepT; interval: 400 }
    onOpenChanged: if (!open) keepT.restart()

    Loader {
        id: winLoader
        active: root.open || keepT.running
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
        source: Qt.resolvedUrl("WritingToolsWindow.qml")
        onLoaded: root.attachWindow(item)
    }
    // untyped parameter: an `as WritingToolsWindow` cast would compile the window file at startup
    function attachWindow(win) {
        win.wt = root;
    }
}
