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

Canvas {

        id: gl
        property string kind: ""
        property color color: "white"
        property real level: 3          // speaker / sun intensity 0..3, wifi bars 0..3, battery 0..100
        property bool flag: false       // "disabled" slash for wifi / bluetooth
        property real zoom: 1           // speaker only: scales the drawing about its centre (the bar's speaker is drawn larger)
        width: 18; height: 18
        antialiasing: true
        onKindChanged: requestPaint()
        onColorChanged: requestPaint()
        onLevelChanged: requestPaint()
        onFlagChanged: requestPaint()
        onZoomChanged: requestPaint()
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onPaint: {
            var ctx = getContext("2d");
            ctx.reset();
            var s = Math.min(width, height) / 18;
            ctx.scale(s, s);
            ctx.strokeStyle = color;
            ctx.fillStyle = color;
            ctx.lineWidth = 1.5;
            ctx.lineCap = "round";
            ctx.lineJoin = "round";
            var PI = Math.PI;
            function circ(x, y, r) { ctx.beginPath(); ctx.arc(x, y, r, 0, PI * 2); }
            function line(x1, y1, x2, y2) { ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke(); }
            function poly(p, fill) {
                ctx.beginPath(); ctx.moveTo(p[0], p[1]);
                for (var i = 2; i < p.length; i += 2) ctx.lineTo(p[i], p[i + 1]);
                if (fill) { ctx.closePath(); ctx.fill(); } else ctx.stroke();
            }
            // filled polygon with rounded corners (radius r), used by the media icons
            function rpoly(p, r) {
                var n = p.length / 2;
                ctx.beginPath();
                ctx.moveTo((p[0] + p[2 * (n - 1)]) / 2, (p[1] + p[2 * (n - 1) + 1]) / 2);
                for (var q = 0; q < n; q++) {
                    var x = p[2 * q], y = p[2 * q + 1];
                    var nx = p[2 * ((q + 1) % n)], ny = p[2 * ((q + 1) % n) + 1];
                    ctx.arcTo(x, y, (x + nx) / 2, (y + ny) / 2, r);
                }
                ctx.closePath(); ctx.fill();
            }
            function rrect(x, y, w, h, r) {
                ctx.beginPath(); ctx.moveTo(x + r, y); ctx.lineTo(x + w - r, y); ctx.arcTo(x + w, y, x + w, y + r, r);
                ctx.lineTo(x + w, y + h - r); ctx.arcTo(x + w, y + h, x + w - r, y + h, r);
                ctx.lineTo(x + r, y + h); ctx.arcTo(x, y + h, x, y + h - r, r);
                ctx.lineTo(x, y + r); ctx.arcTo(x, y, x + r, y, r); ctx.closePath();
            }
            // Tahoe-style speaker (speaker.wave.fill): a soft, rounded cone + body, and bold separated sound arcs
            function speaker(lv, slash) {
                ctx.save();
                if (gl.zoom !== 1) { ctx.translate(8.9, 9); ctx.scale(gl.zoom, gl.zoom); ctx.translate(-8.9, -9); }
                rpoly([1.4, 6.6, 4.5, 6.6, 8.3, 3.4, 8.3, 14.6, 4.5, 11.4, 1.4, 11.4], 1.1);
                ctx.lineWidth = 1.7;
                if (slash || lv <= 0) {
                    ctx.beginPath(); ctx.moveTo(11.2, 6.9); ctx.lineTo(15.8, 11.1); ctx.moveTo(15.8, 6.9); ctx.lineTo(11.2, 11.1); ctx.stroke();
                } else {
                    var n = Math.min(2, Math.ceil(lv / 1.5));
                    for (var a = 1; a <= n; a++) {
                        ctx.beginPath(); ctx.arc(7.6, 9, 2.5 + a * 3.1, -0.72, 0.72); ctx.stroke();
                    }
                }
                ctx.lineWidth = 1.5;
                ctx.restore();
            }
            var k = kind, i2;

            if (k === "arch") {
                ctx.translate(0.43, 0);
                ctx.beginPath();
                ctx.moveTo(8.54, 0.45);
                ctx.bezierCurveTo(7.78, 2.32, 7.32, 3.54, 6.48, 5.35);
                ctx.bezierCurveTo(7, 5.9, 7.63, 6.54, 8.67, 7.26);
                ctx.bezierCurveTo(7.56, 6.81, 6.8, 6.35, 6.23, 5.87);
                ctx.bezierCurveTo(5.15, 8.13, 3.45, 11.35, 0, 17.55);
                ctx.bezierCurveTo(2.71, 15.98, 4.81, 15.02, 6.77, 14.65);
                ctx.lineTo(6.64, 13.49);
                ctx.lineTo(6.64, 13.4);
                ctx.bezierCurveTo(6.68, 11.67, 7.59, 10.33, 8.66, 10.42);
                ctx.bezierCurveTo(9.72, 10.51, 10.56, 12, 10.51, 13.73);
                ctx.lineTo(10.4, 14.66);
                ctx.bezierCurveTo(12.34, 15.04, 14.44, 16, 17.13, 17.55);
                ctx.bezierCurveTo(16.6, 16.58, 16.12, 15.71, 15.67, 14.88);
                ctx.bezierCurveTo(14.96, 14.33, 14.22, 13.61, 12.75, 12.86);
                ctx.bezierCurveTo(13.77, 13.13, 14.51, 13.44, 15.08, 13.78);
                ctx.bezierCurveTo(10.24, 6.35, 9.4, 3.82, 8.54, 0.45);
                ctx.closePath();
                ctx.fill();
            } else if (k === "wifi") {
                // Filled fan: a wedge (the dot) and two bold arcs above it, flat sharp ends with a very slight rounding
                var wcx = 9, wcy = 15, a0 = -PI * 0.75, a1 = -PI * 0.25;
                var wr = [[0, 3.6], [5.6, 7.7], [9.7, 11.8]];      // [inner, outer] radius per bar, bottom to top
                for (i2 = 0; i2 < 3; i2++) {
                    ctx.globalAlpha = (i2 >= level) ? 0.3 : 1;
                    ctx.beginPath();
                    ctx.arc(wcx, wcy, wr[i2][1], a0, a1, false);
                    if (wr[i2][0] > 0) ctx.arc(wcx, wcy, wr[i2][0], a1, a0, true);
                    else ctx.lineTo(wcx, wcy);
                    ctx.closePath();
                    ctx.fill();
                    ctx.lineWidth = 0.7; ctx.lineJoin = "round"; ctx.lineCap = "round";
                    ctx.stroke();
                }
                ctx.globalAlpha = 1;
                ctx.lineWidth = 1.5;
                if (flag) line(2.5, 2.5, 15.5, 15.5);
            } else if (k === "chevrons") {
                // two chevrons, level 0 points left and level 1 points right
                var mt = Math.max(0, Math.min(1, level));
                var mTip = 4.3 + 3.5 * mt, mArm = 7.8 - 3.5 * mt;
                ctx.lineWidth = 1.8;
                poly([mArm, 4.5, mTip, 9, mArm, 13.5], false);
                poly([mArm + 5.5, 4.5, mTip + 5.5, 9, mArm + 5.5, 13.5], false);
                ctx.lineWidth = 1.5;
            } else if (k === "chevron") {
                // one chevron, level 0 points right and level 1 points down (turned about the centre)
                ctx.translate(9, 9); ctx.rotate(Math.max(0, Math.min(1, level)) * PI / 2); ctx.translate(-9, -9);
                ctx.lineWidth = 2;
                poly([7, 4.5, 11.5, 9, 7, 13.5], false);
                ctx.lineWidth = 1.5;
            } else if (k === "globe") {
                circ(9, 9, 6.8); ctx.stroke();
                ctx.beginPath(); ctx.ellipse(6.1, 2.2, 5.8, 13.6); ctx.stroke();
                line(2.4, 9, 15.6, 9);
                ctx.lineWidth = 1.1;
                line(3.6, 5.6, 14.4, 5.6); line(3.6, 12.4, 14.4, 12.4);
                ctx.lineWidth = 1.5;
            } else if (k === "bluetooth") {
                ctx.lineWidth = 2.1;
                poly([5, 5.5, 13, 12.5, 9, 16, 9, 2, 13, 5.5, 5, 12.5], false);
                ctx.lineWidth = 1.5;
                if (flag) line(2.5, 2.5, 15.5, 15.5);
            } else if (k === "airplane") {
                line(9, 1.8, 9, 16.2);
                poly([2, 10.5, 9, 7, 16, 10.5], false);
                poly([6, 15.5, 9, 13.5, 12, 15.5], false);
            } else if (k === "moon") {
                circ(9, 9, 6.8); ctx.fill();
                ctx.globalCompositeOperation = "destination-out";
                circ(12.2, 6.4, 5.6); ctx.fill();
                ctx.globalCompositeOperation = "source-over";
            } else if (k === "sun") {
                var r = 2.2 + level * 0.5, a = r + 2.2, b = a + 1.2 + level * 0.4;
                circ(9, 9, r); ctx.stroke();
                for (i2 = 0; i2 < 8; i2++) {
                    var ang = i2 * PI / 4;
                    line(9 + Math.cos(ang) * a, 9 + Math.sin(ang) * a, 9 + Math.cos(ang) * b, 9 + Math.sin(ang) * b);
                }
            } else if (k === "nightshift") {
                ctx.beginPath(); ctx.arc(9, 11, 4, PI, PI * 2); ctx.stroke();
                line(2, 11, 16, 11);
                line(5.5, 14.5, 12.5, 14.5);
                line(9, 3.2, 9, 5);
                line(3.6, 5.6, 4.9, 6.9);
                line(14.4, 5.6, 13.1, 6.9);
            } else if (k === "coffee") {
                ctx.beginPath(); ctx.moveTo(3.5, 7.5); ctx.lineTo(12, 7.5); ctx.lineTo(12, 11.5);
                ctx.quadraticCurveTo(12, 15, 7.75, 15); ctx.quadraticCurveTo(3.5, 15, 3.5, 11.5); ctx.closePath(); ctx.stroke();
                ctx.beginPath(); ctx.arc(12.4, 10, 2.2, -PI * 0.5, PI * 0.5); ctx.stroke();
                ctx.beginPath(); ctx.moveTo(6, 2.6); ctx.quadraticCurveTo(7.2, 4, 6, 5.4); ctx.stroke();
                ctx.beginPath(); ctx.moveTo(9.4, 2.6); ctx.quadraticCurveTo(10.6, 4, 9.4, 5.4); ctx.stroke();
            } else if (k === "speaker") {
                speaker(level, false);
            } else if (k === "record") {
                circ(9, 9, 7); ctx.stroke();
                circ(9, 9, 3.7); ctx.fill();
            } else if (k === "stoprec") {
                circ(9, 9, 7); ctx.stroke();
                rrect(5.9, 5.9, 6.2, 6.2, 1.6); ctx.fill();
            } else if (k === "mic") {
                rrect(6.5, 1.8, 5, 8.6, 2.5); ctx.stroke();
                ctx.beginPath(); ctx.arc(9, 8.4, 5, 0.12, PI - 0.12, false); ctx.stroke();
                line(9, 13.4, 9, 16); line(6.2, 16, 11.8, 16);
                if (flag) line(2.5, 2.5, 15.5, 15.5);
            } else if (k === "headphones") {
                ctx.beginPath(); ctx.arc(9, 9.8, 5.9, PI, 0, false); ctx.stroke();
                rrect(2.5, 9.4, 3.3, 5.8, 1.5); ctx.fill();
                rrect(12.2, 9.4, 3.3, 5.8, 1.5); ctx.fill();
            } else if (k === "monitor") {
                rrect(2, 3, 14, 9.4, 1.8); ctx.stroke();
                line(6.4, 15.4, 11.6, 15.4); line(9, 12.4, 9, 15.4);
            } else if (k === "camera") {
                rrect(2, 4.6, 14, 9.6, 2.2); ctx.stroke();
                circ(9, 9.4, 2.7); ctx.stroke();
                line(6.8, 3, 11.2, 3);
            } else if (k === "gamepad") {
                // game controller: rounded body, d-pad, two buttons
                ctx.beginPath();
                ctx.moveTo(5, 5); ctx.lineTo(13, 5);
                ctx.bezierCurveTo(16.4, 5, 17.4, 9.5, 16.6, 12.6); ctx.bezierCurveTo(16.1, 14.4, 14.2, 14.6, 13.1, 13.2);
                ctx.lineTo(11.8, 11.6); ctx.lineTo(6.2, 11.6); ctx.lineTo(4.9, 13.2);
                ctx.bezierCurveTo(3.8, 14.6, 1.9, 14.4, 1.4, 12.6); ctx.bezierCurveTo(0.6, 9.5, 1.6, 5, 5, 5);
                ctx.closePath(); ctx.stroke();
                line(5.3, 7.4, 5.3, 10.2); line(3.9, 8.8, 6.7, 8.8);
                circ(12.4, 8.0, 0.9); ctx.fill();
                circ(14.0, 9.6, 0.9); ctx.fill();
            } else if (k === "ethernet") {
                // Apple's Ethernet symbol: <···>
                ctx.lineWidth = 2.1;
                poly([5.2, 4.6, 1.6, 9, 5.2, 13.4], false);
                poly([12.8, 4.6, 16.4, 9, 12.8, 13.4], false);
                ctx.lineWidth = 1.5;
                circ(6.5, 9, 1.4); ctx.fill();
                circ(9, 9, 1.4); ctx.fill();
                circ(11.5, 9, 1.4); ctx.fill();
            } else if (k === "play") {
                rpoly([5, 3.2, 15, 9, 5, 14.8], 0.8);
            } else if (k === "pause") {
                rrect(4.2, 3.4, 3.4, 11.2, 0.7); ctx.fill();
                rrect(10.4, 3.4, 3.4, 11.2, 0.7); ctx.fill();
            } else if (k === "next") {
                rpoly([1.8, 4, 8.6, 9, 1.8, 14], 0.6);
                rpoly([9.4, 4, 16.2, 9, 9.4, 14], 0.6);
            } else if (k === "prev") {
                rpoly([16.2, 4, 9.4, 9, 16.2, 14], 0.6);
                rpoly([8.6, 4, 1.8, 9, 8.6, 14], 0.6);
            } else if (k === "note") {
                line(7, 12.5, 7, 3.5); line(7, 3.5, 14, 2.2); line(14, 2.2, 14, 11);
                circ(5.2, 13, 2); ctx.fill();
                circ(12.2, 11.6, 2); ctx.fill();
            } else if (k === "search") {
                ctx.lineWidth = 2.1;
                circ(7.6, 7.6, 4.8); ctx.stroke();
                line(11.2, 11.2, 15.4, 15.4);
                ctx.lineWidth = 1.5;
            } else if (k === "cc") {
                // two switches, as in the Tahoe menu bar: top = outline with a big knob on the left,
                // bottom = solid pill with a darker, see-through knob on the right
                ctx.lineWidth = 1.3;
                rrect(1.55, 1.55, 14.9, 5.5, 2.75); ctx.stroke();
                circ(4.5, 4.3, 1.95); ctx.fill();
                rrect(0.9, 10.3, 16.2, 6.8, 3.4); ctx.fill();
                ctx.globalCompositeOperation = "destination-out";
                ctx.fillStyle = "rgba(0,0,0,0.78)";
                circ(13.5, 13.7, 2.3); ctx.fill();
                ctx.globalCompositeOperation = "source-over";
                ctx.fillStyle = color;
                ctx.lineWidth = 1.5;
            } else if (k === "cpu") {
                rrect(4.5, 4.5, 9, 9, 1.8); ctx.stroke();
                ctx.fillRect(7, 7, 4, 4);
                line(2, 6.5, 4.5, 6.5); line(2, 11.5, 4.5, 11.5);
                line(13.5, 6.5, 16, 6.5); line(13.5, 11.5, 16, 11.5);
                line(6.5, 2, 6.5, 4.5); line(11.5, 2, 11.5, 4.5);
                line(6.5, 13.5, 6.5, 16); line(11.5, 13.5, 11.5, 16);
            } else if (k === "ram") {
                rrect(2.5, 5.5, 13, 7, 1.5); ctx.stroke();
                ctx.fillRect(4.5, 7.5, 2.2, 3);
                ctx.fillRect(8, 7.5, 2.2, 3);
                ctx.fillRect(11.3, 7.5, 2.2, 3);
                line(4, 12.5, 4, 14.5);
                line(6.5, 12.5, 6.5, 14.5);
                line(11.5, 12.5, 11.5, 14.5);
                line(14, 12.5, 14, 14.5);
            } else if (k === "gpu") {
                rrect(2.5, 4.5, 13, 8.5, 1.8); ctx.stroke();
                circ(9, 8.75, 2.5); ctx.stroke();
                line(9, 6.25, 9, 11.25);
                line(6.5, 8.75, 11.5, 8.75);
                line(4, 13, 4, 15);
                line(6.5, 13, 6.5, 15);
                line(11.5, 13, 11.5, 15);
                line(14, 13, 14, 15);
            } else if (k === "disk") {
                rrect(2.5, 4, 13, 10, 2); ctx.stroke();
                line(2.5, 10.5, 15.5, 10.5);
                circ(12.5, 12.2, 0.9); ctx.fill();
            } else if (k === "temp") {
                ctx.beginPath();
                ctx.arc(9, 13, 3, 0, 2 * PI); ctx.stroke();
                line(7.5, 11, 7.5, 4);
                line(10.5, 11, 10.5, 4);
                ctx.beginPath(); ctx.arc(9, 4, 1.5, PI, 0); ctx.stroke();
                ctx.beginPath(); ctx.arc(9, 13, 1.8, 0, 2 * PI); ctx.fill();
                line(9, 13, 9, 7);
            } else if (k === "net") {
                line(6, 4, 6, 14); line(3.5, 7.5, 6, 4); line(8.5, 7.5, 6, 4);
                line(12, 4, 12, 14); line(9.5, 10.5, 12, 14); line(14.5, 10.5, 12, 14);
            } else if (k === "volume") {
                speaker(3, false);
            } else if (k === "bolt") {
                poly([10, 1.5, 4.5, 10, 8.4, 10, 7.6, 16.5, 13.5, 7.6, 9.6, 7.6], true);
            } else if (k === "leaf") {                                  // energy mode: Low Power (power-saver)
                ctx.beginPath(); ctx.moveTo(3.5, 14.5);
                ctx.bezierCurveTo(2.5, 7, 7, 2.8, 15, 3);
                ctx.bezierCurveTo(15.4, 11, 11, 15.2, 3.5, 14.5);
                ctx.closePath(); ctx.fill();
                ctx.strokeStyle = ctx.fillStyle; ctx.lineWidth = 1.4;
                line(2.2, 15.8, 6.5, 11.5);
            } else if (k === "gauge") {                                 // energy mode: High Performance / Automatic
                ctx.beginPath(); ctx.arc(9, 11, 6.5, PI * 0.82, PI * 2.18); ctx.stroke();
                var ga = PI * (1.1 + 0.4 * level);
                line(9, 11, 9 + Math.cos(ga) * 4.6, 11 + Math.sin(ga) * 4.6);
                circ(9, 11, 1.2); ctx.fill();
            } else if (k === "appstore") {
                ctx.lineWidth = 2.3;
                line(10.0, 2.56, 5.5, 11.56);                       // left leg
                ctx.lineWidth = 1.9;
                line(1.74, 11.56, 15.78, 11.56);                    // bar
                ctx.lineWidth = 1.7;
                line(4.0, 13.47, 3.07, 15.34);                      // foot (detached below the bar)
                // the right leg cuts a thin gap on its left side through the bar and the left leg, below where the legs cross
                ctx.save();
                ctx.beginPath(); ctx.rect(0, 5.6, 18, 13); ctx.clip();
                ctx.globalCompositeOperation = "destination-out";
                ctx.lineWidth = 2.3;
                line(6.9, 2.56, 13.02, 15.34);
                ctx.restore();
                ctx.lineWidth = 2.3;
                line(7.5, 2.56, 13.62, 15.34);                      // right leg
                ctx.lineWidth = 1.5;
            } else if (k === "folder") {
                ctx.beginPath();
                ctx.moveTo(2.2, 13);
                ctx.lineTo(2.2, 5.6);
                ctx.arcTo(2.2, 3.8, 4, 3.8, 1.8);
                ctx.lineTo(6.6, 3.8);
                ctx.lineTo(8.2, 5.8);
                ctx.lineTo(14, 5.8);
                ctx.arcTo(15.8, 5.8, 15.8, 7.6, 1.8);
                ctx.lineTo(15.8, 13);
                ctx.arcTo(15.8, 15.2, 13.6, 15.2, 2.2);
                ctx.lineTo(4.4, 15.2);
                ctx.arcTo(2.2, 15.2, 2.2, 13, 2.2);
                ctx.closePath(); ctx.stroke();
            } else if (k === "layers") {
                ctx.beginPath(); ctx.moveTo(9, 2.4); ctx.lineTo(15.6, 5.8); ctx.lineTo(9, 9.2); ctx.lineTo(2.4, 5.8); ctx.closePath(); ctx.stroke();
                poly([2.4, 9.2, 9, 12.6, 15.6, 9.2], false);
                poly([2.4, 12.4, 9, 15.8, 15.6, 12.4], false);
            } else if (k === "clipboard") {
                rrect(3.6, 3.4, 10.8, 12.6, 2); ctx.stroke();
                rrect(6.4, 1.9, 5.2, 3.4, 1.2); ctx.stroke();
                line(6.4, 9, 11.6, 9);
                line(6.4, 12, 10, 12);
            } else if (k === "smile") {
                circ(9, 9, 6.6); ctx.stroke();
                circ(6.7, 7.5, 0.95); ctx.fill();
                circ(11.3, 7.5, 0.95); ctx.fill();
                ctx.beginPath(); ctx.arc(9, 9.2, 3.7, 0.25, PI - 0.25, false); ctx.stroke();
            } else if (k === "doc") {
                ctx.beginPath(); ctx.moveTo(4.6, 2.2); ctx.lineTo(10.2, 2.2); ctx.lineTo(13.8, 5.8); ctx.lineTo(13.8, 15.8); ctx.lineTo(4.6, 15.8); ctx.closePath(); ctx.stroke();
                poly([10.2, 2.2, 10.2, 5.8, 13.8, 5.8], false);
                line(6.8, 9.6, 11.6, 9.6);
                line(6.8, 12.4, 11.6, 12.4);
            } else if (k === "link") {
                ctx.save(); ctx.translate(9, 9); ctx.rotate(-PI / 4);
                rrect(-7.2, -2.7, 8.2, 5.4, 2.7); ctx.stroke();
                rrect(-1, -2.7, 8.2, 5.4, 2.7); ctx.stroke();
                ctx.restore();
            } else if (k === "photo") {
                rrect(2.4, 3.4, 13.2, 11.2, 2.2); ctx.stroke();
                circ(6.4, 7.4, 1.3); ctx.fill();
                poly([3.2, 13.4, 7.6, 9.4, 10.4, 12, 12.4, 10.2, 14.8, 13.4], false);
            } else if (k === "return") {
                poly([14.5, 4, 14.5, 10, 4.5, 10], false);
                poly([7.5, 7, 4.5, 10, 7.5, 13], false);
            } else if (k === "dots") {
                circ(3.6, 9, 1.35); ctx.fill();
                circ(9, 9, 1.35); ctx.fill();
                circ(14.4, 9, 1.35); ctx.fill();
            } else if (k === "lock") {
                rrect(3.6, 8, 10.8, 7.8, 2); ctx.stroke();
                ctx.beginPath(); ctx.moveTo(6, 8); ctx.lineTo(6, 6); ctx.arc(9, 6, 3, PI, 0, false); ctx.lineTo(12, 8); ctx.stroke();
            } else if (k === "power") {
                ctx.beginPath(); ctx.arc(9, 9.6, 6, -PI / 2 + 0.65, -PI / 2 - 0.65 + PI * 2, false); ctx.stroke();
                line(9, 2.2, 9, 8.4);
            } else if (k === "restart") {
                ctx.beginPath(); ctx.arc(9, 9, 5.8, -1.0, 4.4, false); ctx.stroke();
                poly([9.7, 2.7, 6.6, 1.6, 7.8, 5.4], true);
            } else if (k === "logout") {
                poly([9, 3, 3.5, 3, 3.5, 15, 9, 15], false);
                line(7.5, 9, 15.5, 9);
                poly([12.5, 6, 15.5, 9, 12.5, 12], false);
            } else if (k === "contrast") {
                circ(9, 9, 6.5); ctx.stroke();
                ctx.beginPath(); ctx.arc(9, 9, 6.5, -PI / 2, PI / 2, false); ctx.closePath(); ctx.fill();
            } else if (k === "check") {
                poly([3.5, 9.5, 7.5, 13.5, 14.5, 4.5], false);
            } else if (k === "chevL") {
                poly([11, 3.5, 5.5, 9, 11, 14.5], false);
            } else if (k === "chevR") {
                poly([7, 3.5, 12.5, 9, 7, 14.5], false);
            } else if (k === "airplay") {          // AirPlay Audio: two open rings with a little triangle under them
                ctx.lineWidth = 1.6;
                ctx.beginPath(); ctx.arc(9, 8.1, 7.1, PI * 0.80, PI * 2.20, false); ctx.stroke();
                ctx.beginPath(); ctx.arc(9, 8.1, 3.9, PI * 0.72, PI * 2.28, false); ctx.stroke();
                circ(9, 8.1, 1.15); ctx.fill();
                rpoly([9, 11.3, 13.6, 16.8, 4.4, 16.8], 0.8);
                ctx.lineWidth = 1.5;
            } else if (k === "bell") {
                ctx.beginPath(); ctx.moveTo(3.4, 12.9);
                ctx.bezierCurveTo(4.6, 11.8, 5.0, 10.6, 5.0, 8.2);
                ctx.bezierCurveTo(5.0, 5.6, 6.8, 3.9, 9.0, 3.9);
                ctx.bezierCurveTo(11.2, 3.9, 13.0, 5.6, 13.0, 8.2);
                ctx.bezierCurveTo(13.0, 10.6, 13.4, 11.8, 14.6, 12.9);
                ctx.closePath(); ctx.fill(); ctx.lineWidth = 1.2; ctx.stroke();
                line(9, 2.2, 9, 3.9);
                ctx.lineWidth = 2;
                ctx.beginPath(); ctx.arc(9, 14.3, 1.7, 0.25, PI - 0.25); ctx.stroke();
                ctx.lineWidth = 1.5;
            } else if (k === "close") {
                line(5, 5, 13, 13); line(13, 5, 5, 13);
            } else if (k === "gear") {
                circ(9, 9, 2.6); ctx.stroke();
                for (i2 = 0; i2 < 8; i2++) {
                    var g2 = i2 * PI / 4;
                    line(9 + Math.cos(g2) * 5.6, 9 + Math.sin(g2) * 5.6, 9 + Math.cos(g2) * 7.6, 9 + Math.sin(g2) * 7.6);
                }
                circ(9, 9, 5.6); ctx.stroke();
            } else if (k === "clock") {
                circ(9, 9, 6.4); ctx.stroke();
                line(9, 5.2, 9, 9); line(9, 9, 12.2, 10.6);
            } else if (k === "capslock") {
                // ⇪: an outlined up-arrow over a bar; flag = Caps Lock is on (filled arrow)
                var ca = [9, 2.4, 15.2, 8.8, 11.8, 8.8, 11.8, 12, 6.2, 12, 6.2, 8.8, 2.8, 8.8];
                ctx.beginPath(); ctx.moveTo(ca[0], ca[1]);
                for (var ci = 2; ci < ca.length; ci += 2) ctx.lineTo(ca[ci], ca[ci + 1]);
                ctx.closePath();
                if (flag) ctx.fill(); else ctx.stroke();
                rrect(6.2, 13.8, 5.6, 2, 0.6); if (flag) ctx.fill(); else ctx.stroke();
            } else if (k === "stage") {
                // Stage Manager: the front window on the right, the recent-app strip on the left
                rrect(6.6, 3.4, 9.4, 11.2, 2); ctx.stroke();
                rrect(2, 4.4, 2.8, 2.6, 0.8); ctx.fill();
                rrect(2, 7.7, 2.8, 2.6, 0.8); ctx.fill();
                rrect(2, 11, 2.8, 2.6, 0.8); ctx.fill();
            } else if (k === "kblight") {
                line(3.2, 13.5, 14.8, 13.5);
                line(6.2, 11.2, 11.8, 11.2);
                line(9, 3.6, 9, 6.5);
                line(4.5, 5.5, 6.4, 7.4);
                line(13.5, 5.5, 11.6, 7.4);
                line(2.8, 9.6, 5.0, 9.6);
                line(13.0, 9.6, 15.2, 9.6);
            } else if (k === "mirror") {
                rrect(2.4, 3.8, 9.4, 7.2, 1.5); ctx.stroke();
                rrect(6.2, 7.0, 9.4, 7.2, 1.5); ctx.stroke();
            } else if (k === "airdrop") {
                ctx.beginPath(); ctx.arc(9, 9.8, 6.4, PI * 0.78, PI * 2.22, false); ctx.stroke();
                ctx.beginPath(); ctx.arc(9, 9.8, 3.8, PI * 0.72, PI * 2.28, false); ctx.stroke();
                circ(9, 9.8, 1.25); ctx.fill();
            } else if (k === "briefcase") {
                rrect(2.6, 6.2, 12.8, 8.6, 1.8); ctx.stroke();
                ctx.beginPath(); ctx.moveTo(6.6, 6.2); ctx.lineTo(6.6, 4.5); ctx.lineTo(11.4, 4.5); ctx.lineTo(11.4, 6.2); ctx.stroke();
                line(2.6, 10.2, 15.4, 10.2);
            } else if (k === "bed") {
                line(2.5, 13.6, 15.5, 13.6);
                line(2.5, 7.4, 2.5, 15.0);
                line(15.5, 10.0, 15.5, 15.0);
                rrect(5.8, 9.2, 9.7, 4.4, 1.4); ctx.stroke();
                circ(4.4, 10.0, 1.15); ctx.fill();
            } else if (k === "person") {
                circ(9, 6.2, 2.8); ctx.stroke();
                ctx.beginPath(); ctx.arc(9, 16.0, 5.2, PI * 1.18, PI * 1.82, false); ctx.stroke();
            } else if (k.indexOf("m_") === 0) {
                // ── Apple-menu icons (drawn after the macOS ones; 18x18 grid, 1.5 px strokes) ──
                ctx.lineWidth = 1.4;
                var ell = function (cx, cy, rx, ry, fill) {
                    ctx.save(); ctx.translate(cx, cy); ctx.scale(rx, ry); ctx.beginPath(); ctx.arc(0, 0, 1, 0, PI * 2); ctx.restore();
                    if (fill) ctx.fill(); else ctx.stroke();
                };
                if (k === "m_about") {                       // Linux penguin (Tux), outline
                    ell(9, 9.2, 4.6, 6.6, false);
                    ctx.lineWidth = 1.1; ell(9, 11.6, 2.7, 3.5, false); ctx.lineWidth = 1.4;
                    circ(7.5, 6.2, 0.85); ctx.fill(); circ(10.5, 6.2, 0.85); ctx.fill();
                    poly([7.7, 7.6, 10.3, 7.6, 9, 9.1], true);
                    ell(6.1, 16.3, 2.1, 0.95, true); ell(11.9, 16.3, 2.1, 0.95, true);
                    line(4.5, 10, 3.1, 13.6); line(13.5, 10, 14.9, 13.6);
                } else if (k === "m_settings") {             // System Settings: ring with a half-disc
                    circ(9, 9, 6.7); ctx.stroke();
                    ctx.beginPath(); ctx.arc(9, 9, 3.2, -PI / 2, PI / 2, false); ctx.closePath(); ctx.fill();
                    line(9, 5.6, 9, 12.4);
                } else if (k === "m_sleep") {                // Sleep: ring, lower half filled
                    circ(9, 9, 6.7); ctx.stroke();
                    ctx.beginPath(); ctx.arc(9, 9, 6.7, 0, PI, false); ctx.closePath(); ctx.fill();
                } else if (k === "m_restart") {              // Restart: left-pointing triangle
                    ctx.lineWidth = 1.5;
                    poly([12.6, 3.6, 4.6, 9, 12.6, 14.4, 12.6, 3.6], false);
                } else if (k === "m_power") {                // Shut Down
                    ctx.beginPath(); ctx.arc(9, 9.6, 5.8, -PI / 2 + 0.7, -PI / 2 - 0.7 + PI * 2, false); ctx.stroke();
                    line(9, 2.6, 9, 8.4);
                } else if (k === "m_lock") {                 // Lock Screen: padlock
                    rrect(4, 8, 10, 7.6, 1.8); ctx.stroke();
                    ctx.beginPath(); ctx.moveTo(6.4, 8); ctx.lineTo(6.4, 6.4); ctx.arc(9, 6.4, 2.6, PI, 0, false); ctx.lineTo(11.6, 8); ctx.stroke();
                    circ(9, 11.8, 1.1); ctx.fill();
                } else if (k === "m_logout") {               // Log Out: ring with a person
                    circ(9, 9, 6.7); ctx.stroke();
                    circ(9, 7.2, 1.9); ctx.fill();
                    ctx.beginPath(); ctx.arc(9, 14.4, 4.2, PI * 1.22, PI * 1.78, false); ctx.stroke();
                }
            }
        }
    
}
