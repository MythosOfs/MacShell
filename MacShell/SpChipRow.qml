import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Networking
import Quickshell.Bluetooth
import Quickshell.Wayland
import Quickshell.Services.SystemTray
import Quickshell.Services.UPower
import Quickshell.Services.Pipewire
import Quickshell.Services.Mpris
import Quickshell.Services.Notifications
import "BluetoothModel.js" as BluetoothModel
import "EmojiData.js" as EmojiData
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "MenuBar.js" as MenuBar
import "SearchCore.js" as SearchCore
import "FocusModes.js" as FocusModes
import "Spotlight.js" as Spotlight
import "DesktopWidgets.js" as DesktopWidgets
import "OsdKinds.js" as OsdKinds
import "SettingsSig.js" as SettingsSig

Flickable {
    property var barCtx: null
    property var panelPalCtx: null

        id: cr
        property var chips: []              // [{ id, label }]
        property string current: ""
        signal pick(string id)
        height: 28
        contentWidth: crRow.width; contentHeight: 28
        flickableDirection: Flickable.HorizontalFlick
        boundsBehavior: Flickable.StopAtBounds
        interactive: contentWidth > width
        clip: true
        onCurrentChanged: {
            for (var i = 0; i < crRep.count; i++) {
                var c = crRep.itemAt(i);
                if (!c || !c.on) continue;
                if (c.x < contentX) contentX = c.x;
                else if (c.x + c.width > contentX + width) contentX = c.x + c.width - width;
            }
            if (current === "" || current === (chips.length > 0 ? chips[0].id : "")) contentX = 0;
        }
        Row {
            id: crRow
            spacing: 6
            Repeater {
                id: crRep
                model: cr.chips
                delegate: SpChip { barCtx: cr.barCtx; panelPalCtx: cr.panelPalCtx;
                    required property var modelData
                    label: modelData.label
                    on: modelData.id === cr.current
                    onPicked: cr.pick(modelData.id)
                }
            }
        }
    
}
