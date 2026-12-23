import QtQuick
import "i18n.js" as I18n
import "shared"

Item {
    id: sb

    property var pal: ({})
    property string fontFamily: "Open Runde"
    property string monoFont: "monospace"
    property bool dark: true
    property bool glassOk: true
    property url shaderUrl: ""
    property int line: 1
    property int col: 1
    property int charCount: 0
    property string encoding: "UTF-8"
    property string eol: "LF"
    property string syntaxLabel: "Plain Text"
    property bool readOnly: false
    property bool truncated: false

    signal encodingClicked()
    signal eolClicked()
    signal syntaxClicked()

    height: 24

    function grouped(n) {
        var s = String(Math.max(0, n | 0));
        var out = "";
        for (var i = 0; i < s.length; i++) {
            if (i > 0 && (s.length - i) % 3 === 0) out += " ";
            out += s.charAt(i);
        }
        return out;
    }

    GlassSlab {
        anchors.fill: parent
        cornerR: 10
        baseColor: sb.pal.glassBase
        dark: sb.dark
        glass: sb.glassOk
        shaderUrl: sb.shaderUrl
        liquid: 1.0
        rim: 0.45
        grain: 0.03
        tint: 0.42
    }

    component StatusSeg: Text {
        id: seg
        property bool interactive: false
        property bool accent: false
        signal clicked()
        color: seg.accent ? sb.pal.accent : (segMa.containsMouse && seg.interactive ? sb.pal.text : sb.pal.text2)
        textFormat: Text.PlainText
        font.family: sb.monoFont
        font.pixelSize: 11
        MouseArea {
            id: segMa
            anchors.fill: parent
            anchors.margins: -4
            hoverEnabled: seg.interactive
            enabled: seg.interactive
            onClicked: seg.clicked()
        }
    }

    Row {
        x: 12
        anchors.verticalCenter: parent.verticalCenter
        spacing: 0
        StatusSeg { text: I18n.tr("Ln") + " " + sb.line + ", " + I18n.tr("Col") + " " + sb.col }
        StatusSeg { text: "  ·  "; color: sb.pal.text3 }
        StatusSeg { text: sb.grouped(sb.charCount) + " " + I18n.tr("characters") }
        StatusSeg { text: "  ·  "; color: sb.pal.text3 }
        StatusSeg { text: sb.encoding; interactive: true; accent: sb.readOnly; onClicked: sb.encodingClicked() }
        StatusSeg { text: "  ·  "; color: sb.pal.text3 }
        StatusSeg { text: sb.eol; interactive: true; onClicked: sb.eolClicked() }
        StatusSeg { text: "  ·  "; color: sb.pal.text3 }
        StatusSeg { text: sb.syntaxLabel; interactive: true; onClicked: sb.syntaxClicked() }
        StatusSeg { visible: sb.readOnly; text: "  ·  " + I18n.tr("Read-only"); color: sb.pal.warn }
        StatusSeg { visible: sb.truncated; text: "  ·  " + I18n.tr("Preview"); color: sb.pal.warn }
    }
}
