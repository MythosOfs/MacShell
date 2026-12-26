"""Black-box check of real decodes (qt.quick.image log, offscreen, DPR 1 and 2): the Settings sidebar glass reuses the wallpaper
copy the Dock's glass already decoded, and the desktop image widget decodes to the device pixels it covers. The Image blocks are
cut verbatim out of the QML."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_transient_image_decode import FILEURL_JS, MACSHELL, QML, block, png

HARNESS = """
import QtQuick
import QtQuick.Effects
import "file://%(FILEURL)s" as FileUrl
import "file://%(GLASSWALL)s" as GlassWall
Window {
    id: hw
    visible: true; width: 1000; height: 700
    readonly property int monW: 1600
    readonly property int monH: 1000
    Item {
        id: dockSide
        Item { id: ui; function pokeGlass() {} }
        Item { id: flatRoot; readonly property real ts: 0.5 * Screen.devicePixelRatio }
        Item {
            id: bd
            width: hw.monW; height: hw.monH
            property string shownPath: %(WALL)s
%(DOCK)s
        }
    }
    Item {
        id: windowFrame
        Item { id: root; property var hub: null; property real uiS: %(UIS)s; function wallpaperFor(mon) { return %(WALL)s; } }
        Item { id: prefsGlassGeo; property string mon: "DP-1"; property real mw: hw.monW / root.uiS; property real mh: hw.monH / root.uiS; x: 40; y: 30 }
        Item { id: sgl; readonly property real m: 64; function recap() {} }
        Loader {
            id: settingsSide
            active: wpShown.status === Image.Ready
            sourceComponent: Item {
                property alias img: wpImg
%(SETTINGS)s
            }
        }
    }
    Item {
        id: w
        width: 300; height: 200
        property string mediaUrl: %(PHOTO)s
        Item { id: maskItem; anchors.fill: parent; layer.enabled: true }
%(WIDGET)s
    }
    Timer {
        interval: 20; repeat: true; running: true
        onTriggered: {
            if (!settingsSide.item || settingsSide.item.img.status !== Image.Ready || img.status !== Image.Ready) return;
            stop();
            console.log("RESULT " + JSON.stringify({ widget: [img.implicitWidth, img.implicitHeight] }));
            Qt.quit();
        }
    }
}
"""


class GlassWallpaperDecode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert QML.exists(), "Qt qml runtime not installed"

    def probe(self, dpr, ui_scale):
        with tempfile.TemporaryDirectory() as d:
            wall, photo = Path(d) / "wall.png", Path(d) / "photo.png"
            png(wall, 3200, 2400)
            png(photo, 2400, 1600)
            f = Path(d) / "t.qml"
            f.write_text(HARNESS % {
                "FILEURL": FILEURL_JS.as_posix(), "GLASSWALL": (MACSHELL / "GlassWall.js").as_posix(), "UIS": ui_scale, "WALL": json.dumps(str(wall)), "PHOTO": json.dumps(str(photo)),
                "DOCK": block((MACSHELL / "DockBackdrop.qml").read_text(), "id: wpShown"),
                "SETTINGS": block((MACSHELL / "SettingsWindow.qml").read_text(), "id: wpImg"),
                "WIDGET": block((MACSHELL / "ImageWidget.qml").read_text(), "id: img\n"),
            })
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_SCALE_FACTOR=str(dpr),
                       QT_FORCE_STDERR_LOGGING="1", QT_LOGGING_RULES="qml.debug=true;qt.quick.image.debug=true")
            out = subprocess.run([str(QML), str(f)], env=env, capture_output=True, text=True, timeout=30)
        log = out.stdout + out.stderr
        line = next((l for l in log.splitlines() if "RESULT " in l), None)
        self.assertIsNotNone(line, log[-3000:])
        walls = re.findall(r'QUrl\("file://[^"]+/wall\.png"\).*-> scSize', log)
        return json.loads(line.split("RESULT ", 1)[1]), len(walls)

    def test_settings_sidebar_reuses_the_dock_wallpaper_and_widget_photo_fits_its_pixels(self):
        for dpr, ui_scale in ((1, 1), (1, 1.15), (2, 1)):
            with self.subTest(dpr=dpr, ui_scale=ui_scale):
                res, walls = self.probe(dpr, ui_scale)
                self.assertEqual(walls, 1, "the sidebar glass decoded the wallpaper again")
                dw, dh = res["widget"]
                # covers the 300x200 widget in device pixels, and no more than a cover of its longer side
                self.assertTrue(dw >= 300 * dpr and dh >= 200 * dpr, f"blurry photo: {dw}x{dh}")
                self.assertTrue(dw <= 450 * dpr and dh <= 300 * dpr, f"oversized photo: {dw}x{dh}")


if __name__ == "__main__":
    unittest.main()
