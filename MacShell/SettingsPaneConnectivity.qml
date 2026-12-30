// The Wi-Fi, Bluetooth, Network and Battery pages of System Settings.
// SettingsWindow loads this file by URL into its content Loader; paneId picks the page.
import QtQuick
import Quickshell.Io
import Quickshell.Services.UPower
import "shared/I18n.js" as I18n
import "shared"

Loader {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    sourceComponent: ({ wifi: paneWifi, bluetooth: paneBt, network: paneNetwork, battery: paneBattery })[paneId]

    // ── Wi-Fi ──
    Component {
        id: paneWifi
        Column {
            id: wifiPane
            spacing: 10
            property string ethInfo: ""
            property string joinSsid: ""        // the network whose password is being typed
            property var nets: []               // held still while typing: a rescan would rebuild the rows and drop the text
            Binding { target: wifiPane; property: "nets"; value: root.bar ? root.bar.wifiNets : []; when: wifiPane.joinSsid === ""; restoreMode: Binding.RestoreNone }
            readonly property string busySsid: root.bar ? root.bar.wifiBusy : ""
            function join(ssid, password) {
                if (!root.bar || busySsid !== "") return;
                joinSsid = "";
                root.bar.connectWifi(ssid, password);
            }
            function cancelJoin() {
                joinSsid = "";
                if (pal && pal.frame) pal.frame.forceActiveFocus();
            }
            Connections {
                target: root ? root.bar : null
                function onWifiOnChanged() {
                    if (wifiPane.joinSsid !== "" && (!root || !root.bar || !root.bar.wifiOn)) wifiPane.cancelJoin();
                }
            }
            Component.onCompleted: { if (root.bar) { root.bar.wifiError = ""; root.bar.scanWifi(); } ethProc.running = true; }
            Timer { interval: 4000; repeat: true; running: prefsWindow.visible && prefsWindow.panes[prefsWindow.cur].id === "wifi"; onTriggered: if (!ethProc.running) ethProc.running = true }
            Process {
                id: ethProc
                command: ["sh", "-c", "nmcli -t -f DEVICE,TYPE,STATE,CONNECTION dev 2>/dev/null | awk -F: '$2==\"ethernet\"' | head -1 | while IFS=: read -r d t st c; do ip=$(ip -4 -o addr show \"$d\" 2>/dev/null | awk '{print $4}' | head -1); sp=$(cat /sys/class/net/$d/speed 2>/dev/null); printf '%s\t%s\t%s\t%s\t%s' \"$d\" \"$st\" \"$c\" \"$ip\" \"$sp\"; done"]
                stdout: StdioCollector { onStreamFinished: wifiPane.ethInfo = text.trim() }
            }
            readonly property var eth: { var f = ethInfo.split("\t"); return f.length >= 2 ? { dev: f[0], up: f[1].indexOf("connected") === 0, con: f[2] || "", ip: f[3] || "", speed: f[4] || "" } : null; }
            // Ethernet first: it's what you're actually online through when it's plugged in
            SettingsControls.SCard {
                t: pal
                visible: wifiPane.eth !== null
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Ethernet")
                    subtitle: !wifiPane.eth ? "" : (wifiPane.eth.up
                              ? I18n.tr("Connected") + (wifiPane.eth.ip !== "" ? " · " + wifiPane.eth.ip : "") + (parseInt(wifiPane.eth.speed) > 0 ? " · " + wifiPane.eth.speed + I18n.tr(" Mb/s") : "")
                              : I18n.tr("Cable unplugged"))
                    Row {
                        spacing: 8
                        WGlyph { width: 18; height: 18; kind: "ethernet"; color: pal.text; anchors.verticalCenter: parent.verticalCenter }
                        Rectangle { width: 10; height: 10; radius: 5; anchors.verticalCenter: parent.verticalCenter; color: wifiPane.eth && wifiPane.eth.up ? "#30D158" : pal.text3 }
                    }
                }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Wi-Fi")
                    subtitle: !root.bar ? "" : (!root.bar.wifiOn ? I18n.tr("Off") : (root.bar.wifiSsid !== "" ? I18n.tr("Connected to ") + root.bar.wifiSsid : I18n.tr("Not connected")))
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.wifiOn : false; onToggled: v => { if (root.bar && root.bar.wifiOn !== v) root.bar.toggleWifi(); } }
                }
            }
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Known Networks & Other Networks"); visible: root.bar && root.bar.wifiOn }
            SettingsControls.SCard {
                t: pal
                visible: root.bar && root.bar.wifiOn
                Repeater {
                    model: wifiPane.nets
                    delegate: SettingsControls.SRow {
                        id: netRow
                        required property var modelData
                        readonly property bool busy: wifiPane.busySsid === modelData.ssid
                        readonly property bool joining: wifiPane.joinSsid === modelData.ssid
                        t: pal
                        title: modelData.ssid + (modelData.inUse ? "  ✓" : "")
                        subtitle: busy ? I18n.tr("Connecting\u2026") : (modelData.secure ? I18n.tr("Secured") : I18n.tr("Open")) + (modelData.saved ? I18n.tr(" · Saved") : "") + " · " + modelData.signal + "%"
                        Row {
                            spacing: 8
                            Rectangle {
                                visible: netRow.joining
                                width: 160; height: 24; radius: 6
                                color: pal.ctrl
                                border.width: 1
                                border.color: pwInput.activeFocus ? pal.accent : pal.cardBorder
                                TextInput {
                                    id: pwInput
                                    anchors.fill: parent
                                    anchors.leftMargin: 8; anchors.rightMargin: 8
                                    verticalAlignment: TextInput.AlignVCenter
                                    clip: true
                                    echoMode: TextInput.Password
                                    color: pal.text
                                    selectionColor: pal.accent
                                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                                    font.pixelSize: 12
                                    onVisibleChanged: { clear(); if (visible) forceActiveFocus(); }
                                    onAccepted: if (text !== "") wifiPane.join(netRow.modelData.ssid, text)
                                    Keys.onEscapePressed: ev => { wifiPane.cancelJoin(); ev.accepted = true; }
                                }
                                Text {
                                    visible: pwInput.text === ""
                                    x: 8; anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Password")
                                    color: pal.text2
                                    font: pwInput.font
                                }
                            }
                            SettingsControls.SButton { visible: netRow.joining; t: pal; text: I18n.tr("Cancel"); onClicked: wifiPane.cancelJoin() }
                            SettingsControls.SButton { visible: netRow.joining; t: pal; text: I18n.tr("Join"); opacity: pwInput.text !== "" ? 1 : 0.45; onClicked: if (pwInput.text !== "") wifiPane.join(netRow.modelData.ssid, pwInput.text) }
                            SettingsControls.SButton {
                                visible: !netRow.joining
                                t: pal
                                opacity: wifiPane.busySsid !== "" && !modelData.inUse ? 0.45 : 1
                                text: netRow.busy ? I18n.tr("Connecting\u2026") : modelData.inUse ? I18n.tr("Connected") : (modelData.saved || !modelData.secure ? I18n.tr("Connect") : I18n.tr("Join…"))
                                onClicked: {
                                    if (modelData.inUse || wifiPane.busySsid !== "") return;
                                    if (modelData.saved || !modelData.secure) wifiPane.join(modelData.ssid, "");
                                    else wifiPane.joinSsid = modelData.ssid;
                                }
                            }
                        }
                    }
                }
            }
            SettingsControls.SLabel { t: pal; visible: text !== ""; text: root.bar ? root.bar.wifiError : ""; color: pal.danger }
            Row {
                spacing: 8
                visible: root.bar && root.bar.wifiOn
                SettingsControls.SButton { t: pal; text: I18n.tr("Scan Again"); onClicked: if (root.bar) root.bar.scanWifi() }
            }
        }
    }

    // ── Bluetooth ── (uses the Menu Bar's Bluetooth backend, so pairing, scanning and errors behave like the Control Center)
    Component {
        id: paneBt
        Column {
            id: btPane
            spacing: 10
            readonly property var bar: root.bar
            readonly property var allDevs: bar ? bar.btDevices : []
            readonly property var myDevs: allDevs.filter(function (d) { return d.paired || d.connected; })
            readonly property var nearby: allDevs.filter(function (d) { return !d.paired && !d.connected; })
            Component.onCompleted: { if (bar) bar.scanBt(); }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Bluetooth")
                    subtitle: root.bar && root.bar.btOn ? I18n.tr("This computer is discoverable as \"") + root.userName + "\"" : I18n.tr("Off")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.btOn : false; onToggled: v => { if (root.bar && root.bar.btOn !== v) root.bar.toggleBt(); } }
                }
            }
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("My Devices"); visible: btPane.myDevs.length > 0 }
            SettingsControls.SCard {
                t: pal
                visible: btPane.myDevs.length > 0
                Repeater {
                    model: btPane.myDevs
                    delegate: SettingsControls.SRow {
                        required property var modelData
                        t: pal
                        title: modelData.name
                        subtitle: (root.bar && root.bar.btBusy === modelData.mac ? (modelData.connected ? I18n.tr("Disconnecting\u2026") : I18n.tr("Connecting\u2026"))
                                   : I18n.tr(modelData.connected ? "Connected" : "Not Connected")) + (modelData.bat !== "" ? " \u00B7 " + modelData.bat + "%" : "")
                        SettingsControls.SButton {
                            t: pal; text: modelData.connected ? I18n.tr("Disconnect") : I18n.tr("Connect")
                            enabled: !(root.bar && root.bar.btBusy !== "")
                            onClicked: { if (root.bar) root.bar.connectBt(modelData.mac, modelData.connected); }
                        }
                    }
                }
            }
            SettingsControls.SLabel { t: pal; header: true; text: (root.bar && root.bar.btScanning) ? I18n.tr("Nearby Devices \u2014 searching\u2026") : I18n.tr("Nearby Devices"); visible: root.bar && root.bar.btOn }
            SettingsControls.SCard {
                t: pal
                visible: root.bar && root.bar.btOn
                Repeater {
                    model: btPane.nearby
                    delegate: SettingsControls.SRow {
                        required property var modelData
                        t: pal
                        title: modelData.name
                        subtitle: root.bar && root.bar.btBusy === modelData.mac ? I18n.tr("Pairing\u2026") : I18n.tr("Not paired")
                        SettingsControls.SButton {
                            t: pal; text: I18n.tr("Connect")
                            enabled: !(root.bar && root.bar.btBusy !== "")
                            onClicked: { if (root.bar) root.bar.connectBt(modelData.mac, false); }
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: btPane.nearby.length === 0
                    title: root.bar && root.bar.btScanning ? I18n.tr("Searching for devices\u2026") : I18n.tr("No new devices found")
                    subtitle: I18n.tr("Put the device in pairing mode, then scan again")
                    SettingsControls.SButton { t: pal; text: I18n.tr("Scan Again"); enabled: !(root.bar && root.bar.btScanning); onClicked: { if (root.bar) root.bar.scanBt(); } }
                }
            }
            SettingsControls.SLabel { t: pal; text: root.bar ? root.bar.btError : ""; visible: root.bar && root.bar.btError !== "" }
        }
    }

    // ── Network ──
    Component {
        id: paneNetwork
        Column {
            id: netPane
            spacing: 10
            property var devs: []
            property bool loaded: false
            Component.onCompleted: netProc.running = true
            Timer { interval: 4000; repeat: true; running: prefsWindow.visible && prefsWindow.panes[prefsWindow.cur].id === "network"; onTriggered: if (!netProc.running) netProc.running = true }
            Process {
                id: netProc
                command: ["sh", "-c", "nmcli -t -f DEVICE,TYPE,STATE,CONNECTION dev 2>/dev/null | grep -vE ':(loopback|wifi-p2p|bridge):' | while IFS=: read -r d t s c; do ip=$(ip -4 -o addr show \"$d\" 2>/dev/null | awk '{print $4}' | head -1); printf '%s\\t%s\\t%s\\t%s\\t%s\\n' \"$d\" \"$t\" \"$s\" \"$c\" \"$ip\"; done"]
                stdout: StdioCollector {
                    onStreamFinished: {
                        var out = [], l = text.split("\n");
                        for (var i = 0; i < l.length; i++) { var f = l[i].split("\t"); if (f.length >= 3 && f[0] !== "") out.push({ dev: f[0], type: f[1], state: f[2], con: f[3] || "", ip: f[4] || "" }); }
                        netPane.devs = out;
                        netPane.loaded = true;
                    }
                }
            }
            SettingsControls.SCard {
                t: pal
                Repeater {
                    model: netPane.devs
                    delegate: SettingsControls.SRow {
                        id: devRow
                        required property var modelData
                        t: pal
                        readonly property bool up: modelData.state.indexOf("connected") === 0
                        title: ({ ethernet: I18n.tr("Ethernet"), wifi: I18n.tr("Wi-Fi"), tun: modelData.dev === "tailscale0" ? I18n.tr("Tailscale") : I18n.tr("VPN") })[modelData.type] || modelData.dev
                        subtitle: (up ? I18n.tr("Connected") : I18n.tr("Not Connected")) + (modelData.con !== "" ? " · " + modelData.con : "") + (modelData.ip !== "" ? " · " + modelData.ip : "")
                        Rectangle { width: 10; height: 10; radius: 5; color: devRow.up ? "#30D158" : pal.text3 }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: netPane.loaded && netPane.devs.length === 0
                    title: I18n.tr("No network devices found")
                    subtitle: I18n.tr("Connect Ethernet, join Wi-Fi or start a VPN, then check again")
                    SettingsControls.SButton { t: pal; text: I18n.tr("Check Again"); onClicked: if (!netProc.running) netProc.running = true }
                }
            }
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("VPN exceptions for Steam games") }
            SteamVpnExceptions { t: pal; width: parent.width }
        }
    }

    // ── Battery ──
    Component {
        id: paneBattery
        Column {
            id: batPane
            spacing: 10
            readonly property var dev: UPower.displayDevice
            readonly property real pct: dev ? Math.round(dev.percentage <= 1 ? dev.percentage * 100 : dev.percentage) : 0
            readonly property bool charging: dev && (dev.state === UPowerDeviceState.Charging || dev.state === UPowerDeviceState.FullyCharged)
            // read and set through power-profiles-daemon (Quickshell PowerProfiles), so the battery popover's Low Power switch and
            // this control always show the same profile
            readonly property var profiles: [PowerProfile.PowerSaver, PowerProfile.Balanced, PowerProfile.Performance]
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    visible: !!root.bar && root.bar.hasBattery
                    t: pal; title: I18n.tr("Battery Level")
                    subtitle: batPane.charging ? I18n.tr("Charging") : (batPane.dev && batPane.dev.timeToEmpty > 0 ? Math.floor(batPane.dev.timeToEmpty / 3600) + " h " + Math.round(batPane.dev.timeToEmpty % 3600 / 60) + I18n.tr(" min remaining") : I18n.tr("On battery"))
                    Row {
                        spacing: 8
                        Rectangle {
                            width: 120; height: 10; radius: 5; color: pal.track; anchors.verticalCenter: parent.verticalCenter
                            Rectangle { width: parent.width * batPane.pct / 100; height: parent.height; radius: 5; color: batPane.pct <= 20 && !batPane.charging ? "#FF453A" : "#30D158" }
                        }
                        Text { textFormat: Text.PlainText; text: batPane.pct + "%"; color: pal.text; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Energy Mode")
                    subtitle: I18n.tr("Power profile used by the system")
                    SettingsControls.SSegmented {
                        t: pal; model: ["Low Power", "Automatic", "High Power"]; segWidth: 84
                        current: batPane.profiles.indexOf(PowerProfiles.profile)
                        onPicked: i => { if (i === 0 && root.bar) root.bar.setLowPower(true); else PowerProfiles.profile = batPane.profiles[i]; }
                    }
                }
            }
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Game Mode") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Game Mode")
                    subtitle: I18n.tr("Turns off blur, shadows, animations and Liquid Glass, pauses an animated wallpaper and uses the performance power profile. Everything comes back when it turns off.")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.gamingMode : false; onToggled: v => { if (root.bar) root.bar.gamingMode = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Turn on automatically for fullscreen games")
                    subtitle: root.bar && root.bar.gamingAutoActive ? I18n.tr("On now: a game is fullscreen") : I18n.tr("Steam, Sober (Roblox), Minecraft, Lutris, Heroic and Windows games")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.gamingAuto : true; onToggled: v => { if (root.bar) root.bar.gamingAuto = v; } }
                }
            }
        }
    }
}
