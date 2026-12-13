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
import "shared"

Item {

        id: s
        property var t
        property real value: 0
        property string leftKind: "sun"
        property string rightKind: "sun"
        property real leftLevel: 1
        property real rightLevel: 3
        property var gx: null               // glass context: when set, the knob turns into Liquid Glass while it is held
        property real glassMul: 1.0         // refraction boost for the knob (the macOS-style panel runs its glass very softly)
        signal moved(real v)
        height: 28
        property bool tileHover: false        // the pointer is anywhere over the tile that holds this slider
        readonly property bool hovering: sma.containsMouse || sma.pressed || tileHover
        // knob animation state: hover pops a rounded square in, holding it springs it bigger and turns it to glass
        property real hoverT: hovering ? 1 : 0
        Behavior on hoverT { NumberAnimation { duration: 220; easing.type: Easing.OutBack; easing.overshoot: 2.2 } }
        property real pressT: sma.pressed ? 1 : 0
        Behavior on pressT { NumberAnimation { duration: sma.pressed ? 420 : 300; easing.type: Easing.OutBack; easing.overshoot: 3.0 } }
        readonly property real trackX: 28
        readonly property real trackW: Math.max(1, s.width - 28 - 26)
        // jiggle: the knob stretches, leans and wobbles when the value moves; how hard depends on how fast it moves.
        // `vel` is the smoothed speed (px/ms); `jig` chases a target set from it through a spring, so it overshoots and rings
        // out after the movement stops (the target goes back to 0 shortly after the last change).
        property real vel: 0
        property real jig: 0
        property real lastV: value
        property real lastT: 0
        Behavior on jig { SpringAnimation { spring: 3.4; damping: 0.2; epsilon: 0.004 } }
        onValueChanged: {
            var now = Date.now();
            if (lastT > 0) {
                var dt = Math.max(1, now - lastT);
                vel = vel * 0.45 + ((value - lastV) * trackW / dt) * 0.55;
                jig = Math.max(-1.5, Math.min(1.5, vel * 0.6));
            }
            lastV = value; lastT = now;
            jigIdle.restart();
        }
        Timer { id: jigIdle; interval: 70; onTriggered: { s.vel = 0; s.jig = 0; } }
        Glyph {
            x: 4; anchors.verticalCenter: parent.verticalCenter
            width: 16; height: 16
            kind: s.leftKind; level: s.leftLevel
            color: s.t.fg
        }
        Rectangle {
            x: s.trackX; width: s.trackW; height: 4; radius: 2
            anchors.verticalCenter: parent.verticalCenter
            color: s.t.track
        }
        Rectangle {
            x: s.trackX
            width: Math.max(0, Math.min(1, s.value)) * s.trackW
            height: 4; radius: 2
            anchors.verticalCenter: parent.verticalCenter
            color: s.t.fg
        }
        Glyph {
            x: s.width - 20; anchors.verticalCenter: parent.verticalCenter
            width: 16; height: 16
            kind: s.rightKind; level: s.rightLevel
            color: s.t.fg2
        }
        // the knob: a rounded square on hover; held, it grows with a little spring and becomes Liquid Glass
        Item {
            id: knob
            readonly property real kw: 21 + 6 * s.pressT
            readonly property real kh: 14 + 3 * s.pressT
            width: Math.max(1, kw); height: Math.max(1, kh)
            x: s.trackX + Math.max(0, Math.min(1, s.value)) * s.trackW - width / 2 - s.jig * 3     // trails a little behind when moving
            anchors.verticalCenter: parent.verticalCenter
            visible: s.hoverT > 0.01
            opacity: Math.min(1, s.hoverT * 1.6)
            scale: 0.5 + 0.5 * s.hoverT
            rotation: s.jig * 7
            transform: Scale {      // squash and stretch along the movement: longer and flatter the faster it goes
                origin.x: knob.width / 2; origin.y: knob.height / 2
                xScale: 1 + 0.32 * Math.min(1.5, Math.abs(s.jig))
                yScale: 1 - 0.16 * Math.min(1.5, Math.abs(s.jig))
            }
            readonly property real rad: Math.max(2, Math.min(height / 2, 8 + 3 * s.pressT))
            // solid white-ish square (fades out while the glass takes over)
            Rectangle {
                anchors.fill: parent
                radius: knob.rad
                color: s.t.fg
                opacity: s.gx ? Math.max(0, 1 - s.pressT * 1.4) : 1
            }
            Loader {
                anchors.fill: parent
                active: s.gx !== null && s.pressT > 0.02
                opacity: Math.min(1, s.pressT * 1.6)
                sourceComponent: Item {
                    GGlass { anchors.fill: parent; gx: s.gx; cornerR: knob.rad; thickness: 16; strengthMul: s.glassMul * 0.85; shadowAmt: 0.5 }
                    // the slider bar seen through the glass: the part of the track that lies under the knob.
                    // Cut to the knob by geometry, not clip: the knob rotates, a rotated clip needs the stencil buffer and shell.qml renders without one.
                    Item {
                        id: kTrack
                        anchors.fill: parent
                        readonly property real a0: s.trackX - knob.x     // track start in knob coordinates
                        readonly property real l: Math.max(0, a0)
                        readonly property real lr: a0 >= 0 ? 2 : 0       // keep the rounded end only where the track really ends
                        Rectangle {
                            readonly property real a1: kTrack.a0 + s.trackW
                            x: kTrack.l; width: Math.max(0, Math.min(kTrack.width, a1) - x); height: 4
                            topLeftRadius: kTrack.lr; bottomLeftRadius: kTrack.lr
                            topRightRadius: a1 <= kTrack.width ? 2 : 0; bottomRightRadius: topRightRadius
                            anchors.verticalCenter: parent.verticalCenter
                            color: Qt.rgba(s.t.fg.r, s.t.fg.g, s.t.fg.b, 0.35)
                        }
                        Rectangle {
                            readonly property real a1: kTrack.a0 + Math.max(0, Math.min(1, s.value)) * s.trackW
                            x: kTrack.l; width: Math.max(0, Math.min(kTrack.width, a1) - x); height: 4
                            topLeftRadius: kTrack.lr; bottomLeftRadius: kTrack.lr
                            topRightRadius: a1 <= kTrack.width ? 2 : 0; bottomRightRadius: topRightRadius
                            anchors.verticalCenter: parent.verticalCenter
                            color: Qt.rgba(s.t.fg.r, s.t.fg.g, s.t.fg.b, 0.9)
                        }
                    }
                    // edge: the same border as the Control Center buttons (thin, brighter shade of the background, fading out at the top-right and bottom-left corners, a bit translucent)
                    CornerBorder { z: 2; anchors.fill: parent; cornerR: knob.rad; dark: s.gx.dark; tint: s.gx.borderTint; amount: s.gx.borderAmount; lineW: 0.8 }
                    // glassy sheen: a soft specular highlight along the top, fading out towards the middle
                    Rectangle {
                        anchors.fill: parent
                        radius: knob.rad
                        gradient: Gradient {
                            GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, s.t.dark ? 0.12 : 0.2) }
                            GradientStop { position: 0.5; color: Qt.rgba(1, 1, 1, 0.02) }
                            GradientStop { position: 1.0; color: Qt.rgba(1, 1, 1, s.t.dark ? 0.04 : 0.08) }
                        }
                    }
                }
            }
        }
        MouseArea {
            id: sma
            anchors.fill: parent
            hoverEnabled: true
            preventStealing: true
            function setFrom(mx) { s.moved(Math.max(0, Math.min(1, (mx - s.trackX) / s.trackW))); }
            onPressed: mouse => setFrom(mouse.x)
            onPositionChanged: mouse => { if (pressed) setFrom(mouse.x); }
        }
    
}
