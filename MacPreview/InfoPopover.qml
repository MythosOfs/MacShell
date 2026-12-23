import QtQuick
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared"

Item {
    id: pop

    property var pal
    property bool glassOk: true
    property string fam: "Open Runde"
    property string shaderUrl: ""
    property var info: null
    property bool loading: false
    property string errorText: ""
    property string fileName: ""

    signal closeRequested()

    implicitWidth: 280
    implicitHeight: Math.max(120, col.implicitHeight + 24)

    function fw(w) { return Fonts.forWeight(w, fam) }
    function fmtBytes(n) {
        var b = Number(n || 0);
        if (b < 1024) return b + " B";
        if (b < 1024 * 1024) return (b / 1024).toFixed(1) + " KB";
        if (b < 1024 * 1024 * 1024) return (b / 1024 / 1024).toFixed(1) + " MB";
        return (b / 1024 / 1024 / 1024).toFixed(2) + " GB";
    }
    function rows() {
        var o = info || {};
        var out = [];
        if (o.width && o.height) out.push([I18n.tr("Dimensions"), o.width + " × " + o.height]);
        if (o.bytes !== undefined) out.push([I18n.tr("File size"), fmtBytes(o.bytes)]);
        if (o.format) out.push([I18n.tr("Format"), String(o.format) + (o.mode ? " · " + o.mode : "")]);
        if (o.frames && o.frames > 1) out.push([I18n.tr("Frames"), String(o.frames)]);
        var cam = [o.make, o.model].filter(function (x) { return x; }).join(" ");
        if (cam) out.push([I18n.tr("Camera"), cam]);
        if (o.lens) out.push([I18n.tr("Lens"), String(o.lens)]);
        var shot = [];
        if (o.focal) shot.push(o.focal);
        if (o.aperture) shot.push(o.aperture);
        if (o.exposure) shot.push(o.exposure);
        if (o.iso) shot.push("ISO " + o.iso);
        if (shot.length) out.push([I18n.tr("Exposure"), shot.join(" · ")]);
        if (o.date) out.push([I18n.tr("Date"), String(o.date)]);
        if (o.gpsLat !== undefined && o.gpsLon !== undefined)
            out.push([I18n.tr("GPS"), Number(o.gpsLat).toFixed(5) + ", " + Number(o.gpsLon).toFixed(5)]);
        return out;
    }

    Rectangle {
        anchors.fill: glass
        radius: 14
        color: pop.pal ? pop.pal.shadow : "transparent"
        opacity: 0.3
        y: 4
        z: -1
    }

    GlassSlab {
        id: glass
        anchors.fill: parent
        baseColor: pop.pal ? pop.pal.glassBase : Qt.rgba(0.17,0.17,0.18,1)
        glass: pop.glassOk
        shaderUrl: pop.shaderUrl
        dark: pop.pal ? pop.pal.dark : true
        cornerR: 14
        thickness: 18
        strengthMul: 0.8
        rim: 0.11
        grain: 0.03
        tint: 0.45
        shadowAmt: 0.4
        onFailed: pop.glassOk = false
    }

    CornerBorder {
        anchors.fill: parent
        cornerR: 14
        dark: pop.pal ? pop.pal.dark : true
        tint: pop.pal ? pop.pal.rimTint : Qt.rgba(0.54,0.6,0.71,1)
        amount: 0.9
        lineW: 0.9
    }

    Column {
        id: col
        x: 14
        y: 12
        width: parent.width - 28
        spacing: 8

        Item {
            width: parent.width
            height: 24
            Text {
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: I18n.tr("Info")
                color: pop.pal ? pop.pal.fg : Qt.rgba(0.96,0.96,0.97,1)
                font.family: pop.fw(Font.DemiBold)
                font.pixelSize: 13
                font.weight: Font.DemiBold
            }
            Rectangle {
                id: closeBtn
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                width: 24
                height: 24
                radius: 8
                color: closeMa.containsMouse ? (pop.pal ? pop.pal.hover : Qt.rgba(1, 1, 1, 0.08)) : "transparent"
                Text {
                    anchors.centerIn: parent
                    text: "×"
                    color: pop.pal ? pop.pal.subFg : Qt.rgba(0.63,0.63,0.65,1)
                    font.pixelSize: 16
                }
                MouseArea {
                    id: closeMa
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: pop.closeRequested()
                }
            }
        }

        Rectangle {
            width: parent.width
            height: 1
            color: pop.pal ? pop.pal.sep : Qt.rgba(1, 1, 1, 0.12)
        }

        Text {
            width: parent.width
            visible: pop.fileName !== ""
            textFormat: Text.PlainText
            text: pop.fileName
            color: pop.pal ? pop.pal.subFg : Qt.rgba(0.63,0.63,0.65,1)
            font.family: pop.fw(Font.Normal)
            font.pixelSize: 11
            elide: Text.ElideMiddle
        }

        Text {
            visible: pop.loading
            width: parent.width
            textFormat: Text.PlainText
            text: I18n.tr("Reading metadata…")
            color: pop.pal ? pop.pal.subFg : Qt.rgba(0.63,0.63,0.65,1)
            font.family: pop.fw(Font.Normal)
            font.pixelSize: 12
        }

        Text {
            visible: !pop.loading && pop.errorText !== ""
            width: parent.width
            textFormat: Text.PlainText
            text: pop.errorText
            color: pop.pal ? pop.pal.danger : Qt.rgba(1,0.27,0.23,1)
            font.family: pop.fw(Font.Normal)
            font.pixelSize: 12
            wrapMode: Text.WordWrap
        }

        Repeater {
            model: pop.loading ? [] : pop.rows()
            delegate: Item {
                id: rowItem
                required property var modelData
                width: col.width
                height: rowText.implicitHeight
                Text {
                    anchors.left: parent.left
                    width: 88
                    textFormat: Text.PlainText
                    text: rowItem.modelData[0]
                    color: pop.pal ? pop.pal.subFg : Qt.rgba(0.63,0.63,0.65,1)
                    font.family: pop.fw(Font.Normal)
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }
                Text {
                    id: rowText
                    anchors.left: parent.left
                    anchors.leftMargin: 92
                    width: parent.width - 92
                    textFormat: Text.PlainText
                    text: rowItem.modelData[1]
                    color: pop.pal ? pop.pal.fg : Qt.rgba(0.96,0.96,0.97,1)
                    font.family: pop.fw(Font.Normal)
                    font.pixelSize: 11
                    font.features: { "tnum": 1 }
                    wrapMode: Text.WordWrap
                }
            }
        }
    }
}
