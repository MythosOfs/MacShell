"""Black-box check of the decode size of three transient images: the Finder inspector preview (EcosystemApps.qml), the
Markup stage (CaptureSuite.qml) and the Spotlight clipboard drag ghost (MacBar.qml). Cuts each Image block verbatim out of
the QML, runs it in Qt's offscreen platform at DPR 1 and 2 and reads every decode from the qt.quick.image log."""
import concurrent.futures
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from strict_timing import STRICT_TIMING

QML = Path("/usr/lib/qt6/bin/qml")
ROOT = Path(__file__).resolve().parent.parent
MACSHELL = ROOT / "MacShell"
FILEURL_JS = ROOT / "shared" / "FileUrl.js"


def block(text, marker):
    """The QML object block (brace matched) that directly contains the unique marker."""
    assert text.count(marker) == 1, marker
    i = j = text.index(marker)
    depth = 0
    while True:
        j -= 1
        if text[j] == "}":
            depth += 1
        elif text[j] == "{":
            if depth == 0:
                break
            depth -= 1
    k, depth = j, 0
    while True:
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            break
        k += 1
    return text[text.rindex("\n", 0, j) + 1:k + 1]


def png(path, w, h):
    raw = b"".join(b"\0" + bytes((x * 7 + y * 3) & 255 for x in range(w)) * 3 for y in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b""))


IMAGES = {"big": (2400, 1600), "tall": (900, 2400), "strip": (2000, 20), "small": (100, 80)}

HARNESS = """
import QtQuick
import "file://%(FILEURL)s" as FileUrl
Window {
    id: hw
    visible: true; width: 1200; height: 800
    property var images: %(IMAGES)s
    function findImg(it) {
        if (it.hasOwnProperty("sourceSize") && it.hasOwnProperty("fillMode")) return it;
        for (var i = 0; i < it.children.length; i++) { var r = findImg(it.children[i]); if (r) return r; }
        return null;
    }
    function rect(img, box) {
        var p = img.mapToItem(box, 0, 0);
        return { decoded: [img.implicitWidth, img.implicitHeight], x: p.x, y: p.y, w: img.width, h: img.height };
    }
    Repeater {
        model: hw.images
        Item {
            id: insp
            required property string modelData
            property alias finderSelected: root.finderSelected
            Item { id: fnWin; readonly property real devicePixelRatio: Screen.devicePixelRatio }
            Item { id: root; property var finderSelected: null }
            Column {
                id: col
                width: 216
%(INSPECTOR)s
            }
            Timer { interval: 50; running: true; onTriggered: { root.finderSelected = { isImage: true, path: insp.modelData }; insp.selSet = true; } }
            function result() { return rect(findImg(col), col.children[0]); }
            function ready() { var im = findImg(col); return selSet && im && im.status === Image.Ready; }
            property bool selSet: false
            Component.onCompleted: hw.cases.push(["inspector", modelData, insp])
        }
    }
    Repeater {
        model: hw.images
        Item {
            id: mk
            required property string modelData
            Item { id: mkWin; readonly property real devicePixelRatio: Screen.devicePixelRatio }
            Item { id: root; property string markupPath: mk.modelData }
            Item {
                id: mkStage
                width: 0; height: 0           // the first layout pass of the layer-shell window
%(MARKUP)s
            }
            Timer { interval: 50; running: true; onTriggered: { mkStage.width = 932; } }
            Timer { interval: 100; running: true; onTriggered: { mkStage.height = 578; mk.stageSized = true; } }
            property bool stageSized: false
            function result() { return rect(mkImg, mkStage); }
            function ready() { return stageSized && mkImg.status === Image.Ready; }
            Component.onCompleted: hw.cases.push(["markup", modelData, mk])
        }
    }
    Item {
        id: gh
        // the Spotlight clipboard row thumbnail (MacBar.qml) is loaded before the ghost appears
        Image { id: rowThumb; source: hw.images.length ? "file://" + hw.images[0] : ""; sourceSize: Qt.size(72, 72); fillMode: Image.PreserveAspectCrop; asynchronous: true }
        Item { id: spotWin; readonly property real devicePixelRatio: Screen.devicePixelRatio }
        Item {
            id: clipGhost
            width: 220; height: 150
            property var en: null
%(GHOST)s
        }
        Timer { interval: 400; running: true; onTriggered: { clipGhost.en = { kind: "image", thumb: "file://" + hw.images[0] }; gh.ghostSet = true; } }
        property bool ghostSet: false
        function result() { return rect(findImg(clipGhost), clipGhost); }
        function ready() { var im = clipGhost.en ? findImg(clipGhost) : null; return ghostSet && im && im.status === Image.Ready && rowThumb.status === Image.Ready; }
        Component.onCompleted: hw.cases.push(["ghost", hw.images[0], gh])
    }
    property var cases: []
    property double startedAt: Date.now()
    Timer {
        interval: 20; repeat: true; running: true
        onTriggered: {
            var allReady = true;
            for (var i = 0; i < cases.length; i++) if (!cases[i][2].ready()) { allReady = false; break; }
            if (!allReady && Date.now() - startedAt < %(READY_MS)d) return;
            stop();
            var out = cases.map(function (c) { var r = c[2].result(); r.site = c[0]; r.image = c[1]; return r; });
            console.log("RESULT " + JSON.stringify({ dpr: Screen.devicePixelRatio, cases: out }));
            Qt.quit();
        }
    }
}
"""


@unittest.skipUnless(QML.exists() or shutil.which("qml"), "Qt qml runtime not installed")
class TransientImageDecode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        eco = (MACSHELL / "EcosystemApps.qml").read_text()
        cap = (MACSHELL / "CaptureSuite.qml").read_text()
        spot = (MACSHELL / "SpotlightPanel.qml").read_text()
        blocks = {
            "INSPECTOR": block(eco, "visible: !!(root.finderSelected && root.finderSelected.isImage)"),
            "MARKUP": block(cap, "id: mkImg"),
            "GHOST": block(spot, "source: clipGhost.en && clipGhost.en.thumb ? FileUrl.fromPath(clipGhost.en.thumb)"),
        }
        cls.runs = {}
        with tempfile.TemporaryDirectory() as d:
            paths = {}
            for name, (w, h) in IMAGES.items():
                paths[name] = Path(d) / f"{name}.png"
                png(paths[name], w, h)
            f = Path(d) / "t.qml"
            f.write_text(HARNESS % dict(blocks, FILEURL=FILEURL_JS.as_posix(), IMAGES=json.dumps([str(paths[n]) for n in IMAGES]),
                                        READY_MS=5000 if STRICT_TIMING else 60000))
            def probe(dpr):
                env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_SCALE_FACTOR=str(dpr),
                           QT_FORCE_STDERR_LOGGING="1", QT_LOGGING_RULES="qml.debug=true;qt.quick.image.debug=true")
                out = subprocess.run([str(QML) if QML.exists() else "qml", str(f)], env=env, capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180)
                log = out.stdout + out.stderr
                line = next((l for l in log.splitlines() if "RESULT " in l), None)
                assert line, log[-3000:]
                res = json.loads(line.split("RESULT ", 1)[1])
                decodes = {}       # image name -> [(requested scSize) ...], one entry per real decode
                for m in re.finditer(r'QUrl\("file://([^"]+)"\).*-> scSize QSize\((-?\d+), (-?\d+)\)', log):
                    decodes.setdefault(Path(m.group(1)).stem, []).append((int(m.group(2)), int(m.group(3))))
                cases = {(c["site"], Path(c["image"]).stem): c for c in res["cases"]}
                return dpr, (res["dpr"], cases, decodes)

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                for dpr, result in pool.map(probe, (1, 2)):
                    cls.runs[dpr] = result

    def fit(self, name, bw, bh):
        w, h = IMAGES[name]
        k = min(bw / w, bh / h)
        return w * k, h * k

    def check_fit(self, c, name, bw, bh):
        # within a pixel: the decoded aspect is rounded and anchors.centerIn aligns to whole pixels
        fw, fh = self.fit(name, bw, bh)
        self.assertAlmostEqual(c["w"], fw, delta=1, msg=f"{name}: not the PreserveAspectFit width")
        self.assertAlmostEqual(c["h"], fh, delta=1, msg=f"{name}: not the PreserveAspectFit height")
        self.assertAlmostEqual(c["x"], (bw - fw) / 2, delta=1, msg=f"{name}: not centred like PreserveAspectFit")
        self.assertAlmostEqual(c["y"], (bh - fh) / 2, delta=1, msg=f"{name}: not centred like PreserveAspectFit")

    def test_inspector_preview_decodes_small_and_draws_the_fit_rect(self):
        for dpr, (real_dpr, cases, decodes) in self.runs.items():
            self.assertEqual(real_dpr, dpr)
            box_h = 150 * max(2, dpr)
            for name, (w, h) in IMAGES.items():
                c = cases[("inspector", name)]
                dw, dh = c["decoded"]
                self.assertLessEqual(dh, max(box_h, 0) if h > box_h else h, f"{name}@{dpr}: decoded {dw}x{dh}")
                self.assertLessEqual(dw * dh, w * h, f"{name}@{dpr}: upscaled at decode ({dw}x{dh} from {w}x{h})")
                if h <= box_h:
                    self.assertEqual((dw, dh), (w, h), f"{name}@{dpr}: small image must decode as is")
                self.check_fit(c, name, 216, 150)

    def test_markup_stage_decodes_at_stage_device_size_once(self):
        for dpr, (_, cases, decodes) in self.runs.items():
            sw, sh = 932 * dpr, 578 * dpr
            for name, (w, h) in IMAGES.items():
                c = cases[("markup", name)]
                dw, dh = c["decoded"]
                self.assertTrue(dw <= max(sw, w) and dh <= max(sh, h), f"{name}@{dpr}: decoded {dw}x{dh}")
                self.assertLessEqual(dw * dh, w * h, f"{name}@{dpr}: upscaled at decode ({dw}x{dh} from {w}x{h})")
                if w > sw or h > sh:
                    self.assertTrue(dw <= sw and dh <= sh, f"{name}@{dpr}: decoded {dw}x{dh}, stage {sw}x{sh}")
                    self.assertTrue(dw >= sw - 1 or dh >= sh - 1, f"{name}@{dpr}: decoded below the stage ({dw}x{dh})")
                self.check_fit(c, name, 932, 578)

    def test_every_image_decodes_once_per_site_and_the_ghost_reuses_the_row_thumb(self):
        # inspector + markup per image, plus the clipboard row thumb of "big"; the ghost must be a pixmap cache hit and
        # the markup stage's 0x0 / 932x0 layout passes must not decode at all (a 0 sourceSize decodes at full size)
        for dpr, (_, _, decodes) in self.runs.items():
            for name in IMAGES:
                want = 3 if name == "big" else 2
                self.assertEqual(len(decodes.get(name, [])), want, f"{name}@{dpr}: decodes {decodes.get(name)}")
            self.assertNotIn((-1, -1), decodes["big"], f"dpr {dpr}: a full-size decode of the big image")

if __name__ == "__main__":
    unittest.main()
