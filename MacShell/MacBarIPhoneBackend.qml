import QtQuick
import Quickshell
import Quickshell.Io
import "shared/I18n.js" as I18n

Scope {
    property var barCtx: null

    // assets/uxplay-ctl.sh owns the uxplay process (own session, pid file, lock), so it outlives a shell restart without a
    // zombie and a second start is a no-op. Nothing runs while the switch is off; the state is read once per action.
    readonly property string mirrorScript: decodeURIComponent(String(Qt.resolvedUrl("assets/uxplay-ctl.sh")).replace(/^file:\/\//, ""))
    property bool mirrorAnnounce: false       // say how to connect once a user-started receiver is up
    property var mirrorNext: null             // the latest request made while the helper was busy
    property string mirrorOp: ""
    function mirrorRun(args) {
        if (mirrorProc.running) { mirrorNext = args; return; }
        mirrorOp = args[0];
        mirrorProc.command = ["sh", "-c", "\"$0\" \"$@\" 2>&1", mirrorScript].concat(args);
        mirrorProc.running = true;
    }
    function mirrorApply(restart, announce) {
        mirrorAnnounce = announce;
        mirrorRun(barCtx.iphoneMirroring ? [restart ? "restart" : "start", barCtx.iphoneMirroringName] : ["stop"]);
    }
    function mirrorRefresh() { if (!mirrorProc.running && !mirrorNext) mirrorRun(["status"]); }     // a busy helper reports the state anyway
    Process {
        id: mirrorProc
        stdout: StdioCollector {
            onStreamFinished: {
                var lines = text.trim().split("\n");
                var st = lines.pop();
                var op = mirrorOp;
                barCtx.mirrorState = st;
                if (op !== "start" && op !== "restart") return;
                if (st === "running") {
                    if (mirrorAnnounce)
                        Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Mirroring"),
                            I18n.tr("On your iPhone or iPad: Control Center › Screen Mirroring › ") + (barCtx.iphoneMirroringName || I18n.tr("this computer"))]);
                } else if (barCtx.iphoneMirroring) {
                    barCtx.iphoneMirroring = false;     // the switch shows what really runs
                    Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Mirroring"), st === "missing"
                        ? I18n.tr("uxplay is not installed. Install it with: sudo pacman -S uxplay (avahi-daemon must be running)")
                        : I18n.tr("Couldn't start the AirPlay receiver. ") + lines.join(" ")]);
                }
            }
        }
        // later: the output of this run is read first
        onExited: Qt.callLater(function () { if (mirrorNext) { var a = mirrorNext; mirrorNext = null; mirrorRun(a); } })
    }
    // assets/iphone-hid-ctl.sh owns the bridge process (own session, pid file, lock), like uxplay-ctl.sh. The bridge only
    // advertises while the switch is on; mouse and keyboard go to the iPhone only after "capture" (Settings button,
    // Super+Ctrl+I) and come back with Ctrl+Alt+Esc. hidInfo: need (first missing requirement), link, capture, pairing, passkey.
    readonly property string hidScript: decodeURIComponent(String(Qt.resolvedUrl("assets/iphone-hid-ctl.sh")).replace(/^file:\/\//, ""))
    property bool hidAnnounce: false
    property var hidNext: null
    property string hidOp: ""
    function hidRun(args) {
        if (hidProc.running) { hidNext = args; return; }
        hidOp = args[0];
        hidProc.command = ["sh", "-c", "\"$0\" \"$@\" 2>&1", hidScript].concat(args);
        hidProc.running = true;
    }
    function hidApply(announce) {
        hidAnnounce = announce;
        hidRun(barCtx.iphoneControl ? ["start", barCtx.iphoneMirroringName] : ["stop"]);
    }
    function hidRefresh() { if (!hidProc.running && !hidNext) hidRun(["status"]); }
    // capture / release / pair: a signal to the running bridge (it tells the user what happened); the status follows
    function hidSignal(cmd) {
        if (barCtx.iphoneControl) hidRun([cmd]);
        else Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Control"),
                I18n.tr("Turn on iPhone Control in System Settings › Sharing first.")]);
    }
    // the first missing requirement, as a hint for the user
    function hidNeedText(code) {
        return ({
            "python": I18n.tr("python3 is missing \u2013 install it with: sudo pacman -S python"),
            "python-dbus": I18n.tr("python-dbus is missing \u2013 install it with: sudo pacman -S python-dbus"),
            "python-gobject": I18n.tr("python-gobject is missing \u2013 install it with: sudo pacman -S python-gobject"),
            "python-evdev": I18n.tr("python-evdev is missing \u2013 install it with: sudo pacman -S python-evdev"),
            "input": I18n.tr("No access to keyboard and mouse \u2013 run once: sudo usermod -aG input $USER, then log in again"),
            "bluez-old": I18n.tr("BlueZ is too old \u2013 version 5.56 or newer is needed"),
            "bluetoothd": I18n.tr("The Bluetooth service is not running \u2013 run: sudo systemctl enable --now bluetooth"),
            "adapter": I18n.tr("No Bluetooth adapter found"),
            "le": I18n.tr("This Bluetooth adapter has no Bluetooth LE (needed for the iPhone)"),
            "peripheral": I18n.tr("This Bluetooth adapter can't act as a mouse or keyboard (no peripheral role)"),
            "powered": I18n.tr("Bluetooth is off \u2013 turn it on first")
        })[code] || I18n.tr("Not available on this computer");
    }
    Process {
        id: hidProc
        stdout: StdioCollector {
            onStreamFinished: {
                var lines = text.trim().split("\n");
                var st = lines.pop();
                var info = {}, rest = [];
                for (var i = 0; i < lines.length; i++) {
                    var m = /^(need|link|capture|pairing|passkey)=(.*)$/.exec(lines[i]);
                    if (!m) rest.push(lines[i]);
                    else if (!(m[1] in info)) info[m[1]] = m[2];
                }
                barCtx.hidInfo = info;
                barCtx.hidState = st;
                if (hidOp !== "start") {
                    if (st !== "running" && ["capture", "release", "pair"].indexOf(hidOp) >= 0)
                        Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Control"),
                            I18n.tr("The Bluetooth bridge is not running \u2013 turn iPhone Control off and on in System Settings › Sharing.")]);
                    return;
                }
                if (st === "running") {
                    if (hidAnnounce)
                        Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Control"),
                            I18n.tr("On your iPhone: Settings › Bluetooth › ") + (barCtx.iphoneMirroringName || I18n.tr("this computer"))
                            + I18n.tr(", then type the code shown here. Super+Ctrl+I takes control, Ctrl+Alt+Esc gives it back.")]);
                } else if (barCtx.iphoneControl) {
                    barCtx.iphoneControl = false;       // the switch shows what really runs
                    Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Control"), info.need
                        ? hidNeedText(info.need) : I18n.tr("Couldn't start the Bluetooth bridge. ") + rest.join(" ")]);
                }
            }
        }
        onExited: Qt.callLater(function () { if (hidNext) { var a = hidNext; hidNext = null; hidRun(a); } })
    }
}
