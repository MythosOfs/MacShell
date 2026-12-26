// MacLock: a macOS 26/27-style lock screen for Quickshell, matching MacShell's Liquid Glass.
//
//   qs -c MacLock                         lock now (one-shot; started by hypridle via maclock.sh)
//   MACLOCK_DAEMON=1 qs -c MacLock        start unlocked for an IPC-triggered lock
//   MACLOCK_PREVIEW=1 qs -c MacLock       draw it as an overlay window instead of a real lock (for tweaking)
//
// Runs as its own process on purpose: a MacShell crash can never take the lock with it, and maclock.sh
// relaunches this one if it dies (Hyprland's misc:allow_session_lock_restore lets the new instance take over).
// Password check: PAM, /etc/pam.d/hyprlock (same stack hyprlock uses).
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import Quickshell.Services.Pam
import "shared/I18n.js" as I18n

ShellRoot {
    // the UI font ("Open Runde") ships with MacLock: registered first, so every Text below can use it
    FontLoader { id: uiFontLoader; source: Qt.resolvedUrl("shared/fonts/OpenRunde-Regular.otf") }
    FontLoader { id: uiBoldFontLoader; source: Qt.resolvedUrl("shared/fonts/OpenRunde-Semibold.otf") }

    settings.watchFiles: false
    id: root
    readonly property bool preview: Quickshell.env("MACLOCK_PREVIEW") === "1"
    readonly property bool daemonMode: Quickshell.env("MACLOCK_DAEMON") === "1"
    // Default launch keeps the original behavior and locks immediately. In daemon mode, wait for IPC.
    property bool lockRequested: !daemonMode
    // A lock that the compositor never granted must not report "busy" forever: this flips once `lockRequested`
    // has been pending long without the session ever becoming secure, so the IPC state reflects the unlocked session.
    property bool lockTimedOut: false
    // Generation of the current unlock animation: a lock() arriving while the 430 ms unlock timer is armed bumps
    // this so the stale timer no longer drops the new lock request (the old code cleared lockRequested unconditionally).
    property int unlockGen: 0
    function screenName(s) { return s ? s.name : ""; }
    readonly property bool unlockPending: unlockTimer.running
    readonly property bool retiring: relockTimer.running || quitTimer.running
    function requestLock() {
        if (preview) return;
        // this instance's single-use lock is spent: only a fresh one can lock again
        if (retiring) return relock();
        // drop a request the compositor never granted, so that this one asks it again and gets its own time limit
        if (lockTimedOut) lockRequested = false;
        // Re-read the user's settings on every lock: in daemon mode this process can live for
        // hours, so wallpaper/avatar/language/clock must not stay frozen at its start-up values.
        lockState.refreshSettings();
        // lock() during the unlock animation: cancel the in-flight unlock instead of letting unlockTimer drop it.
        if (unlockTimer.running) {
            unlockGen++;
            unlockTimer.stop();
            lockState.unlocking = false;
        }
        // the focused output may have changed while unlocked (dock, hotplug), so re-pick the primary
        pickPrimary();
        lockRequested = true;
    }
    // A lost session lock (another locker took over, the compositor ended it, …) must not leave the
    // session unlocked. Retire this single-use WlSessionLock object and have lock-via-ipc.sh start a
    // fresh instance that requests the lock again.
    function relock() {
        if (preview || relockTimer.running) return;
        quitTimer.stop();
        lockRequested = false;
        relockTimer.start();
    }
    IpcHandler {
        target: "lockscreen"
        function state(): string {
            if (root.retiring) return "stopping";
            if (root.unlockPending) return "ready";     // still locked, but about to open: lock() cancels that
            if (sessionLock.wasSecure) return sessionLock.secure ? "busy" : "stopping";
            if (root.lockRequested && !root.lockTimedOut) return "busy";
            return "ready";
        }
        function lock(): void { root.requestLock(); }
    }

    // the monitor that was focused when the lock started gets the full layout
    property string primary: ""
    // true while `primary` only came from the start-up timeout rather than the focused monitor, so a
    // late-arriving focused monitor can still take it over instead of leaving the password on screen 0
    property bool primaryFallback: false
    function hasScreen(name) {
        const s = Quickshell.screens;
        for (let i = 0; i < s.length; i++) if (s[i].name === name) return true;
        return false;
    }
    function pickPrimary() {
        const f = Hyprland.focusedMonitor;
        // the fallback pick from the start-up timeout yields to the real focused monitor once it arrives
        if (primaryFallback && f && hasScreen(f.name)) {
            primary = f.name;
            primaryFallback = false;
            return;
        }
        // the primary output went away (dock unplugged, output disabled): pick a new one, or no screen shows the login
        if (primary !== "" && !hasScreen(primary)) {
            primary = f && hasScreen(f.name) ? f.name : (Quickshell.screens.length > 0 ? Quickshell.screens[0].name : "");
            primaryFallback = false;
            return;
        }
        if (primary === "" && f) { primary = f.name; primaryFallback = false; }
    }
    Component.onCompleted: { pickPrimary(); lockState.checkCaps(); }
    // Hyprland's state arrives a moment after startup; only fall back to the first screen if it never does
    Timer {
        interval: 400; running: true
        onTriggered: if (root.primary === "" && Quickshell.screens.length > 0) { root.primary = Quickshell.screens[0].name; root.primaryFallback = true; }
    }
    Connections { target: Hyprland; function onFocusedMonitorChanged() { root.pickPrimary(); } }
    Connections { target: Quickshell; function onScreensChanged() { root.pickPrimary(); } }

    QtObject {
        id: lockState
        property var now: new Date()
        property int clockMinute: -1
        // Qt timers run on CLOCK_MONOTONIC, which stops during suspend. Ticking once a second detects a wall-clock
        // minute jump (e.g. after resume) within 1 s instead of waiting up to a minute.
        function refreshClock() {
            var minute = Math.floor(Date.now() / 60000);
            if (minute === clockMinute) return;
            clockMinute = minute;
            now = new Date();
        }
        property string wallpaper: ""
        property string wallpaperVideo: ""      // animated wallpaper set in MacShell (~/.config/macshell/wallpaper-video)
        property string aerialVideo: ""         // optional slow-motion Aerial screensaver video (~/.config/maclock/settings.json)
        property real aerialRate: 0.75          // slow-motion playback rate for Aerial screensavers
        property string userName: Quickshell.env("USER") || ""
        property string avatar: ""
        property int wifiLevel: -1          // -1 unknown/hidden, 0 off, 1..3 bars
        property bool ethernet: false       // wired connection up
        property string pass: ""
        property bool busy: false
        property int fails: 0
        property bool cooldown: false     // backoff after a failed attempt (pam_faillock protection)
        property string message: ""
        property bool engaged: false
        property bool unlocking: false
        property string mediaSlot: "top"    // "top" (under the clock) | "bottom" (above the password field)
        property bool capsLock: false
        property bool use24h: true          // MacShell → Menu Bar → "24-hour clock"
        property string canvasMode: "off"
        // Privacy opt-in: online lyrics send the current track's artist/title to third-party providers.
        property bool lyricsOnline: false
        // Authentication generation. Every attempt gets a sequence number; fail()/unlock() advance it
        // so a late PAM callback from an aborted round can never resolve the next one.
        property int authSeq: 0
        property int activeSeq: 0
        property bool responded: false      // the password for the current attempt was already sent
        property string queuedPass: ""       // keys typed while a slow PAM attempt is still running
        property bool submitPending: false   // Enter pressed during a check or the backoff: sent once the backoff ends
        property string pamNotice: ""        // what PAM said without asking anything, e.g. pam_faillock's "account is locked"
        // Number of dots the lock screen shows: the password of this attempt plus the keys buffered during a slow
        // PAM round, so typing never goes unseen. It is a plain property written once at the end of each mutator
        // below (never a `pass.length + queuedPass.length` binding): fail() moves queuedPass into pass, and a
        // binding would re-evaluate between those two assignments and flash the dots (double count, then a shrink).
        property int passLen: 0
        // Settings → Lock Screen → Clock (MACLOCK_CLOCK='{"f":"serif",...}' overrides it, for previews)
        property var clockCfg: { try { return JSON.parse(Quickshell.env("MACLOCK_CLOCK") || "{}"); } catch (e) { return {}; } }
        property bool artBg: true           // blurred album art behind everything while the cover is enlarged (MacShell setting)
        property bool sounds: false         // MacShell's "Play user interface sound effects" (and not in Game Mode)
        function sound(name) {
            if (sounds) Quickshell.execDetached(["timeout", "-k", "2", "10", "pw-play", "--volume=0.7", Quickshell.env("HOME") + "/.local/share/sounds/macshell/" + name + ".wav"]);
        }
        // Now Playing presentation: "" (bubble), "art" (cover floats out, tap the cover) or "lyrics" (lyrics button)
        property string npMode: Quickshell.env("MACLOCK_NP") || (Quickshell.env("MACLOCK_ART") === "1" ? "art" : "")

        function setMediaSlot(v) {
            if (v === mediaSlot) return;
            mediaSlot = v;
            var data = lockSettings.readSettings();
            if (!data) return;      // keep a file we could not read as it is
            data.mediaSlot = v;
            lockSettings.setText(JSON.stringify(data, null, 2));
        }
        function checkCaps() { if (!capsProc.running) capsProc.running = true; }
        function refreshSettings() {
            if (!wallProbe.running) wallProbe.running = true;
            if (!userProbe.running) userProbe.running = true;
            if (!soundProbe.running) soundProbe.running = true;
        }

        function poke() {
            if (!engaged) checkCaps();     // only on the edge: poke() also runs on every mouse move
            engaged = true;
            idleTimer.restart();
        }
        function submit() {
            if (unlocking || passLen === 0) return;
            if (busy) { submitPending = queuedPass.length > 0; return; }
            if (cooldown) { submitPending = true; message = ""; return; }
            submitPending = false;
            pamNotice = "";
            if (pam.active) pam.abort();
            authSeq++;
            activeSeq = authSeq;
            responded = false;
            queuedPass = "";
            passLen = pass.length + queuedPass.length;
            busy = true;
            message = "";
            if (!pam.start()) {
                pamTimeout.stop();
                busy = false;
                fail("Couldn't start authentication");
                return;
            }
            pamTimeout.restart();
        }
        function typePass(text) {
            if (busy) queuedPass += text;
            else pass += text;
            submitPending = false;
            passLen = pass.length + queuedPass.length;
            message = "";
        }
        function backspacePass(all) {
            if (busy) queuedPass = all ? "" : queuedPass.slice(0, -1);
            else pass = all ? "" : pass.slice(0, -1);
            submitPending = false;
            passLen = pass.length + queuedPass.length;
        }
        function fail(msg) {
            // invalidate any callback still in flight for the failed round
            authSeq++;
            // keep what the user typed during the slow attempt, so the next attempt is not lost
            pass = queuedPass;
            queuedPass = "";
            passLen = pass.length + queuedPass.length;      // one atomic step: the buffered dots stay, the failed attempt's dots go
            message = I18n.tr(msg);
            fails++;
            // exponential backoff (1 s, 2 s, 4 s … capped at 30 s) so an automated retry cannot
            // hammer PAM until pam_faillock locks the account
            cooldownTimer.interval = Math.min(30000, 1000 * Math.pow(2, Math.min(5, Math.max(0, fails - 1))));
            cooldown = true;
            cooldownTimer.restart();
            msgTimer.restart();
        }
        function cancelAuth() {
            if (!busy) return;
            submitPending = false;
            authSeq++;
            queuedPass = "";
            passLen = pass.length + queuedPass.length;
            busy = false;
            if (pam.active) pam.abort();
            pamTimeout.stop();
            message = I18n.tr("Authentication cancelled");
            msgTimer.restart();
        }
        function unlock() {
            authSeq++;
            submitPending = false;
            queuedPass = "";
            passLen = pass.length + queuedPass.length;
            unlocking = true;
            unlockGen++;
            unlockTimer.unlockFor = unlockGen;
            sound("unlock");
            unlockTimer.start();
        }
    }

    readonly property string settingsDir: Quickshell.env("HOME") + "/.config/maclock"
    Process { command: ["mkdir", "-p", root.settingsDir]; running: true }
    FileView {
        id: lockSettings
        path: root.settingsDir + "/settings.json"
        atomicWrites: true
        blockWrites: true
        blockLoading: true
        preload: true
        printErrors: false

        property bool readFailed: false
        // {} for a missing or empty file, null when it has content we cannot read
        function readSettings() {
            if (readFailed) return null;
            var raw = text();
            if (raw.trim() === "") return {};
            try {
                var data = JSON.parse(raw);
                if (data && typeof data === "object" && !Array.isArray(data)) return data;
            } catch (e) { }
            return null;
        }
        onLoaded: {
            readFailed = false;
            var data = readSettings();
            if (!data) console.warn("[maclock] settings.json is not readable JSON, using the defaults and leaving the file alone");
            data = data || {};
            lockState.mediaSlot = data.mediaSlot === "bottom" ? "bottom" : "top";
            lockState.canvasMode = typeof data.canvasMode === "string" ? data.canvasMode : "off";
            lockState.lyricsOnline = data.lyricsOnline === true;
            lockState.aerialVideo = typeof data.aerialVideo === "string" ? data.aerialVideo.trim() : "";
            lockState.aerialRate = (typeof data.aerialRate === "number" && isFinite(data.aerialRate))
                ? Math.max(0.25, Math.min(1.0, data.aerialRate)) : 0.75;
        }
        onLoadFailed: error => {
            readFailed = error !== FileViewError.FileNotFound;
            if (readFailed) console.warn("[maclock] cannot read settings.json, using the defaults and leaving the file alone");
            lockState.canvasMode = "off"; lockState.lyricsOnline = false;
        }
    }
    // Caps Lock indicator
    Process {
        id: capsProc
        // Hyprland's own state, not the LEDs (a virtual keyboard such as GPU Screen Recorder's can leave the LEDs lit).
        // Caps Lock lives per keyboard in Hyprland; the one you typed on last is "main" and its state is what applies
        command: ["sh", "-c", "hyprctl devices -j 2>/dev/null | jq -r '[.keyboards[] | select(.main) | .capsLock] | any'"]
        stdout: StdioCollector {
            onStreamFinished: lockState.capsLock = text.trim() === "true"
        }
    }
    // polled only while the password field is engaged (9 s idle ends it); Caps Lock cannot change without a key press,
    // any key press pokes (engage = one check) and Caps Lock itself re-checks via capsSoon. An idle lock spawns nothing.
    Timer { interval: 700; repeat: true; running: lockState.engaged; triggeredOnStart: true; onTriggered: lockState.checkCaps() }

    // The clock only shows minutes, but the 1 s tick is intentional: a monotonic timer freezes across suspend,
    // and the wall-clock minute check catches resume/drift within one second instead of re-arming blindly.
    Timer {
        id: clockTimer
        interval: 1000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: lockState.refreshClock()
    }
    Timer { interval: 1500; repeat: true; running: root.preview && Quickshell.env("MACLOCK_TEST_MORPH") === "1"; onTriggered: lockState.use24h = !lockState.use24h }
    // a half-typed password is dropped too: a stray key must not keep the lock awake or spoil the next attempt
    Timer {
        id: idleTimer
        interval: lockState.passLen > 0 ? 30000 : 9000
        onTriggered: {
            if (lockState.busy || lockState.submitPending) { restart(); return; }
            lockState.backspacePass(true);
            lockState.engaged = false;
        }
    }
    Timer { id: msgTimer; interval: lockState.pamNotice !== "" ? 8000 : 3500; onTriggered: lockState.message = "" }
    Timer { id: cooldownTimer; onTriggered: { lockState.cooldown = false; if (lockState.submitPending) lockState.submit(); } }
    // let the exit animation play, then drop the lock and quit
    Timer {
        id: unlockTimer
        interval: 430
        // which unlock animation this timer belongs to; a lock() during the animation bumps root.unlockGen and
        // stops this timer, and even a timer that already fired must not clear a newer lock request.
        property int unlockFor: -1
        onTriggered: {
            if (unlockFor !== root.unlockGen) return;
            if (root.preview) Qt.quit();
            else {
                root.lockRequested = false;
                // A WlSessionLock is single-use in practice: retire this process after unlock so
                // the next IPC launch creates a fresh session-lock object.
                quitTimer.start();
            }
        }
    }
    Timer { id: quitTimer; interval: 150; onTriggered: Qt.quit() }
    // A lock request that never secures (compositor refused / another locker took over) must not leave the IPC
    // state at "busy" forever. Purely a reporting timeout; it never unlocks anything.
    Timer {
        id: lockConfirmT
        interval: 3000
        running: root.lockRequested && !root.preview && !sessionLock.wasSecure
        onTriggered: root.lockTimedOut = true
    }
    onLockRequestedChanged: if (!lockRequested) lockTimedOut = false

    Timer {
        id: pamTimeout
        interval: 15000
        onTriggered: {
            if (!lockState.busy || lockState.activeSeq !== lockState.authSeq) return;
            lockState.busy = false;
            if (pam.active) pam.abort();
            lockState.fail("Authentication timed out");
        }
    }

    PamContext {
        id: pam
        configDirectory: "/etc/pam.d"
        config: "hyprlock"
        onPamMessage: {
            if (!lockState.busy || lockState.activeSeq !== lockState.authSeq) return;
            if (!this.responseRequired) { lockState.pamNotice = (lockState.pamNotice + " " + this.message).trim(); return; }
            // Answer each prompt at most once. A stack that asks again after we answered with the
            // same password (typo, second factor) must fail the attempt instead of auto-retrying
            // until PAM locks the account or leaking the password into a second factor.
            if (lockState.responded) {
                pamTimeout.stop();
                lockState.busy = false;
                if (pam.active) pam.abort();
                lockState.fail("Incorrect password");
                return;
            }
            lockState.responded = true;
            this.respond(lockState.pass);
        }
        onCompleted: result => {
            pamTimeout.stop();
            if (!lockState.busy || lockState.activeSeq !== lockState.authSeq) return;
            lockState.busy = false;
            if (result === PamResult.Success) {
                lockState.pass = "";
                lockState.unlock();
            } else {
                lockState.fail(lockState.pamNotice || (result === PamResult.MaxTries ? "Too many attempts, try again shortly" : "Incorrect password"));
            }
        }
        onError: err => {
            pamTimeout.stop();
            if (!lockState.busy || lockState.activeSeq !== lockState.authSeq) return;
            lockState.busy = false;
            lockState.fail("Authentication error");
        }
    }

    // Resolve wallpaper paths independently of slower network/profile probes so the lock scene can decode them immediately.
    Process {
        id: wallProbe
        // daemon mode must not probe (and play the lock sound) at start-up and again on requestLock()
        running: !root.daemonMode
        command: ["sh", "-c",
            "p=$(jq -r '.wallpaperPath // empty' \"$HOME/.config/macbar/settings.json\" 2>/dev/null); "
            + "[ -f \"$p\" ] || p=$(jq -r '.wallpaperPath // empty' \"$HOME/.config/macdock/settings.json\" 2>/dev/null); "
            + "[ -f \"$p\" ] || p=$(awww query 2>/dev/null | sed -n 's/.*image: //p' | head -n1); "
            + "printf '%s\\n' \"$p\"; "
            + "v=$(cat \"$HOME/.config/macshell/wallpaper-video-play\" 2>/dev/null); [ -f \"$v\" ] || v=$(cat \"$HOME/.config/macshell/wallpaper-video\" 2>/dev/null); "
            + "[ -f \"$HOME/.config/macshell/wallpaper-video\" ] && [ -f \"$v\" ] && printf '%s' \"$v\"; echo"]
        stdout: StdioCollector {
            onStreamFinished: {
                var l = text.split("\n");
                lockState.wallpaper = (l[0] || "").trim();
                lockState.wallpaperVideo = (l[1] || "").trim();
            }
        }
    }

    // ── one-shot lookups: real name, avatar, wifi, and other settings
    Process {
        id: userProbe
        running: !root.daemonMode
        command: ["sh", "-c",
            "n=$(getent passwd \"$USER\" | cut -d: -f5 | cut -d, -f1); printf '%s\\n' \"${n:-$USER}\"; "
            + "for a in \"$HOME/.face\" \"$HOME/.face.icon\" \"/var/lib/AccountsService/icons/$USER\"; do [ -f \"$a\" ] && { printf '%s' \"$a\"; break; }; done; echo; "
            + "if [ \"$(timeout 3 nmcli radio wifi 2>/dev/null)\" = enabled ]; then s=$(timeout 3 nmcli -t -f ACTIVE,SIGNAL dev wifi 2>/dev/null | grep '^yes' | head -n1 | cut -d: -f2); "
            + "[ -n \"$s\" ] && printf '%s' \"$s\" || printf 0; else printf -- -1; fi; echo; "
            + "timeout 3 nmcli -t -f TYPE,STATE dev 2>/dev/null | grep -q '^ethernet:connected$' && echo eth || echo -; "
            + "[ \"$(jq -r '.uiSounds' \"$HOME/.config/macbar/settings.json\" 2>/dev/null)\" != false ] && [ ! -f \"${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}/macshell-gaming.state\" ] && echo snd || echo -; "
            + "jq -r '.lockArtBackground' \"$HOME/.config/macbar/settings.json\" 2>/dev/null || echo true; "
            + "jq -r '.use24h' \"$HOME/.config/macbar/settings.json\" 2>/dev/null || echo true; "
            + "jq -r '.language // \"auto\"' \"$HOME/.config/macbar/settings.json\" 2>/dev/null || echo auto; "
            + "jq -c '{f: .lockClockFont, w: .lockClockWeight, m: .lockClockMaterial, d: .lockClockDate, i: .lockClockIntensity, c: .lockClockTint, s: .lockClockScope}' \"$HOME/.config/macbar/settings.json\" 2>/dev/null || echo '{}'"]
        stdout: StdioCollector {
            onStreamFinished: {
                var l = text.split("\n");
                if ((l[0] || "").trim() !== "") lockState.userName = l[0].trim();
                lockState.avatar = (l[1] || "").trim();
                var s = parseInt((l[2] || "-1").trim());
                lockState.wifiLevel = isNaN(s) || s < 0 ? -1 : (s === 0 ? 0 : (s > 66 ? 3 : (s > 33 ? 2 : 1)));
                lockState.ethernet = (l[3] || "").trim() === "eth";
                lockState.sounds = (l[4] || "").trim() === "snd";
                lockState.artBg = (l[5] || "true").trim() !== "false";
                lockState.use24h = (l[6] || "true").trim() !== "false";
                var lang = (l[7] || "auto").trim();
                Qt.uiLanguage = (lang === "auto" || lang === "null") ? "" : lang;
                if (!Quickshell.env("MACLOCK_CLOCK")) { try { lockState.clockCfg = JSON.parse((l[8] || "{}").trim() || "{}"); } catch (e) { } }
            }
        }
    }
    // The lock sound must not wait behind the slower nmcli/status probe: read the one setting it needs with a
    // short timeout and play it as soon as that returns.
    Process {
        id: soundProbe
        running: !root.daemonMode
        command: ["sh", "-c",
            "[ \"$(jq -r '.uiSounds' \"$HOME/.config/macbar/settings.json\" 2>/dev/null)\" != false ] && [ ! -f \"${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}/macshell-gaming.state\" ] && echo snd || echo -"]
        stdout: StdioCollector {
            onStreamFinished: {
                lockState.sounds = text.trim() === "snd";
                if (!root.preview) lockState.sound("lock");
            }
        }
    }

    // ═════════════ the real lock ═════════════
    WlSessionLock {
        id: sessionLock
        locked: root.lockRequested && !root.preview
        // If this instance ever stops holding the lock without unlocking itself (another locker took over, the
        // compositor ended it, …), do not just vanish: start a fresh instance that re-locks (root.relock()),
        // otherwise the session is left unlocked with no locker watching it.
        property bool wasSecure: false
        onSecureChanged: {
            if (secure) { wasSecure = true; root.lockTimedOut = false; lockState.refreshClock(); return; }
            if (wasSecure && !root.preview && root.lockRequested) { console.log("[maclock] lost the session lock: re-locking"); root.relock(); }
        }

        WlSessionLockSurface {
            id: surf
            // transparent + Hyprland's session_lock_xray: the lock fades in over the desktop and fades out to it
            color: "transparent"
            LockScreen {
                anchors.fill: parent
                st: lockState
                isPrimary: root.primary === "" || screenName(surf.screen) === root.primary
            }
        }
    }

    // spawned after a lost lock: a new MacLock process (via lock-via-ipc.sh) requests the lock, then this
    // single-use instance retires. Session lock objects cannot be re-armed in place.
    Timer {
        id: relockTimer
        interval: 300
        onTriggered: {
            if (root.preview) return;
            Quickshell.execDetached(["sh", Quickshell.shellDir + "/lock-via-ipc.sh"]);
            quitTimer.start();
        }
    }

    // ═════════════ preview window ═════════════
    Variants {
        model: root.preview ? Quickshell.screens : []
        PanelWindow {
            id: pw
            required property var modelData
            screen: modelData
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.namespace: "maclock-preview"
            WlrLayershell.keyboardFocus: Quickshell.env("MACLOCK_PREVIEW_KB") === "1" && modelData.name === root.primary ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
            LockScreen {
                anchors.fill: parent
                st: lockState
                isPrimary: root.primary === "" || pw.modelData.name === root.primary
            }
        }
    }
}
