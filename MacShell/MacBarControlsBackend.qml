import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "MenuBar.js" as MenuBar
import "OsdKinds.js" as OsdKinds
import "shared/I18n.js" as I18n

Scope {
    property var barCtx: null

    function connectWifi(ssid, pw) {
        if (wifiConnProc.running) return;
        barCtx.wifiError = "";
        barCtx.wifiBusy = ssid;
        // The password travels via the environment and nmcli's stdin (--ask), never via argv where `ps` shows it.
        wifiConnProc.environment = (pw && pw !== "") ? { MACBAR_WIFI_PW: pw } : ({});
        wifiConnProc.command = ["sh", "-c", wifiConnProc.connScript, "sh", ssid];
        wifiConnProc.running = true;
    }
    Process {
        id: wifiConnProc
        readonly property string connScript: 'if [ -n "${MACBAR_WIFI_PW:-}" ]; then\n'
            + '  pw="$MACBAR_WIFI_PW"; unset MACBAR_WIFI_PW\n'
            + '  printf \'%s\\n\' "$pw" | nmcli --wait 25 --ask dev wifi connect "$1"\n'
            + 'else\n'
            + '  exec nmcli --wait 25 dev wifi connect "$1"\n'
            + 'fi'
        stderr: StdioCollector { onStreamFinished: if (text.trim() !== "") barCtx.wifiError = barCtx.nmErr(text) }
        onExited: (code, status) => {
            wifiConnProc.environment = ({});
            barCtx.wifiBusy = "";
            if (code !== 0 && barCtx.wifiError === "") barCtx.wifiError = I18n.tr("Couldn't join the network.");
            if (code === 0) barCtx.wifiError = "";
            barCtx.lazyIds.wifiAfter.restart();
        }
    }
    function disconnectWifi() {
        barCtx.sh("nmcli -t -f DEVICE,TYPE dev | grep ':wifi$' | cut -d: -f1 | head -n1 | xargs -r nmcli dev disconnect");
        barCtx.lazyIds.wifiAfter.restart();
    }
    function scanBt() {
        if (!barCtx.btOn || btScanProc.running) return;
        barCtx.btScanning = true;
        btScanProc.running = true;
    }
    Process {
        id: btScanProc
        command: ["sh", "-c", "bluetoothctl --timeout 10 scan on >/dev/null 2>&1 </dev/null; exit 0"]
        onExited: barCtx.btScanning = false
    }
    // Caps Lock key (IPC hardware capsLock, a non-consuming release bind in macshell.lua): read the new state once, no polling
    function hwCapsLock() { if (!capsProc.running) capsProc.running = true; }
    Process {
        id: capsProc
        command: ["hyprctl", "-j", "devices"]
        stdout: StdioCollector {
            onStreamFinished: {
                var on = OsdKinds.capsFromDevices(text);
                if (on !== null) barCtx.showOsd("caps", on ? 1 : 0);
            }
        }
    }
    function refreshKbBrightness() { if (!kbBrightProc.running) kbBrightProc.running = true; }
    // keyboard-backlight keys (IPC hardware kbdBrightnessUp/Down): the first press finds the LED device, then steps it
    property real kbPendingStep: 0
    function hwKbdBrightness(d) {
        if (!barCtx.kbBrightAvailable || barCtx.kbBrightDevice === "") { kbPendingStep += d; refreshKbBrightness(); return; }
        barCtx.setKbBrightness(Math.round((barCtx.kbBrightness + d) * 100) / 100);
        barCtx.showOsd("kbd", barCtx.kbBrightness);
    }
    Process {
        id: kbBrightProc
        command: ["sh", "-c",
            "dev=$(brightnessctl -l -c leds 2>/dev/null | sed -n \"s/^Device '\\([^']*kbd[^']*\\)'.*/\\1/ip\" | head -n1); " +
            "[ -z \"$dev\" ] && dev=$(brightnessctl -l -c leds 2>/dev/null | sed -n \"s/^Device '\\([^']*keyboard[^']*\\)'.*/\\1/ip\" | head -n1); " +
            "if [ -n \"$dev\" ]; then cur=$(brightnessctl -d \"$dev\" g 2>/dev/null || echo 0); max=$(brightnessctl -d \"$dev\" m 2>/dev/null || echo 1); printf '%s\\t%s\\t%s\\n' \"$dev\" \"$cur\" \"$max\"; fi"]
        stdout: StdioCollector {
            onStreamFinished: {
                var p = text.trim().split("\t");
                if (p.length >= 3 && p[0] !== "") {
                    barCtx.kbBrightDevice = p[0];
                    barCtx.kbBrightAvailable = true;
                    var cur = Number(p[1]) || 0, max = Math.max(1, Number(p[2]) || 1);
                    barCtx.kbBrightness = Math.max(0, Math.min(1, cur / max));
                    var step = kbPendingStep;
                    kbPendingStep = 0;
                    if (step !== 0) hwKbdBrightness(step);
                } else {
                    barCtx.kbBrightAvailable = false;
                    barCtx.kbBrightDevice = "";
                    kbPendingStep = 0;     // no backlight LED: the key does nothing, no OSD
                }
            }
        }
    }
    // the mirrored output's mode/position/scale before mirroring, restored by stopMirroring (BUG-013; Hyprland 0.55+ Lua rules)
    property var mirrorPrevMon: null
    function mirrorMonitors(srcName, dstName) {
        if (!srcName || !dstName || srcName === dstName) return;
        if (barCtx.mirrorDest !== "" && barCtx.mirrorDest !== dstName) stopMirroring();
        if (barCtx.mirrorDest !== dstName) {
            var ms = Hyprland.monitors.values, prev = null;
            for (var i = 0; i < ms.length; i++) if (ms[i].name === dstName) prev = ms[i].lastIpcObject || null;
            mirrorPrevMon = prev ? { width: prev.width, height: prev.height, refreshRate: prev.refreshRate, x: prev.x, y: prev.y,
                                     scale: prev.scale, transform: prev.transform } : null;
        }
        barCtx.mirrorSource = srcName;
        barCtx.mirrorDest = dstName;
        Quickshell.execDetached(["hyprctl", "eval", MenuBar.monitorRuleLua(dstName, null, srcName)]);
    }
    function stopMirroring() {
        if (barCtx.mirrorDest !== "") {
            Quickshell.execDetached(["hyprctl", "eval", MenuBar.monitorRuleLua(barCtx.mirrorDest, mirrorPrevMon, "")]);
        }
        barCtx.mirrorSource = "";
        barCtx.mirrorDest = "";
        mirrorPrevMon = null;
    }
    function refreshAirDrop() { if (!airdropProbe.running) airdropProbe.running = true; }
    Process {
        id: airdropProbe
        command: ["sh", "-c",
            "t=''; for c in localsend localsend_app kdeconnect-cli warpinator; do command -v \"$c\" >/dev/null 2>&1 && { t=\"$c\"; break; }; done; " +
            "on=0; if [ \"$t\" = localsend ] || [ \"$t\" = localsend_app ]; then { pgrep -x localsend || pgrep -x localsend_app; } >/dev/null 2>&1 && on=1; " +
            "elif [ \"$t\" = kdeconnect-cli ]; then pgrep -x kdeconnectd >/dev/null 2>&1 && on=1; " +
            "elif [ \"$t\" = warpinator ]; then pgrep -f \"$1\" >/dev/null 2>&1 && on=1; fi; " +
            "printf '%s\\t%s\\n' \"$t\" \"$on\"", "sh", barCtx.warpinatorRe]
        stdout: StdioCollector {
            onStreamFinished: {
                var p = text.trim().split("\t");
                barCtx.airdropTool = p[0] || "";
                barCtx.airdropActive = p.length >= 2 && p[1] === "1";
            }
        }
    }
}
