import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "MacLock" / "LockScreen.qml"


def lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb):
    return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2])


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


class MacLockBrightWallpaperContrast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = LOCK.read_text(encoding="utf-8")

    def _scrim(self, y):
        grad = re.search(r"gradient: Gradient \{(.*?)\n\s*\}", self.src, re.S)
        self.assertIsNotNone(grad, "LockScreen must keep the top/bottom gradient scrim")
        stops = []
        for m in re.finditer(r"position:\s*([0-9.]+);\s*color:\s*Qt\.rgba\(\s*0\s*,\s*0\s*,\s*0\s*,\s*([0-9.]+)\s*\)", grad.group(1)):
            stops.append((float(m.group(1)), float(m.group(2))))
        self.assertGreaterEqual(len(stops), 4)
        self.assertGreaterEqual(stops[0][1], 0.36, "top scrim must be strengthened")
        self.assertGreaterEqual(max(a for _, a in stops), 0.42, "bottom scrim must be strengthened")
        for (y0, a0), (y1, a1) in zip(stops, stops[1:]):
            if y0 <= y <= y1:
                return a0 + (a1 - a0) * (y - y0) / (y1 - y0)
        return stops[-1][1]

    def test_scrim_and_shadows_present(self):
        self.assertIn("layer.effect: MultiEffect { shadowEnabled: true; shadowBlur: 0.6; shadowOpacity: 0.5", self.src)
        self.assertIn("layer.effect: MultiEffect { shadowEnabled: true; shadowBlur: 0.6; shadowOpacity: 0.45", self.src)

    def test_hint_pill_visible_for_normal_prompt(self):
        self.assertRegex(
            self.src,
            r"opacity:\s*ls\.st\.message\s*!==\s*\"\"\s*\?\s*0\.7\s*:\s*\(ls\.st\.engaged\s*\|\|\s*ls\.st\.capsLock\s*\?\s*0\.38\s*:\s*0\)",
            "hint pill must show at 0.38 whenever the normal hint is visible",
        )

    def test_password_pill_tint_floor_and_placeholder_alpha(self):
        self.assertRegex(self.src, r"tint:\s*0\.5[89]\b|tint:\s*0\.6\d\b")
        self.assertIn("color: Qt.rgba(0, 0, 0, 0.28)", self.src)
        self.assertIn('color: Qt.rgba(1, 1, 1, 0.88)', self.src)
        self.assertIn('color: ls.st.message !== "" ? Qt.rgba(1, 0.82, 0.80, 0.98) : ls.ink(0.92)', self.src)
        self.assertIn("function ink(a) { return ls.lightWall ? Qt.rgba(0.11, 0.11, 0.12, a) : Qt.rgba(1, 1, 1, a); }", self.src)

    def test_contrast_on_bright_snow_wallpaper(self):
        wall = (250 / 255, 248 / 255, 240 / 255)
        s_status = self._scrim(0.03)
        bg_status = [c * (1 - s_status) for c in wall]
        self.assertGreaterEqual(contrast([1, 1, 1], bg_status), 4.5, "status icons/text over top scrim")
        s_user = self._scrim(0.87)
        bg_user = [c * (1 - s_user) for c in wall]
        self.assertGreaterEqual(contrast([1, 1, 1], bg_user), 4.5, "username over bottom scrim")
        s_hint = self._scrim(0.935)
        bg_hint = [c * (1 - s_hint) * (1 - 0.38) for c in wall]
        txt_hint = [0.92 + 0.08 * c for c in bg_hint]
        self.assertGreaterEqual(contrast(txt_hint, bg_hint), 4.5, "hint text on dark pill")
        s_pw = self._scrim(0.898)
        bg_pw = [c * (1 - s_pw) for c in wall]
        tint_mix = 0.58 * 0.55
        bg_pw = [c * (1 - tint_mix) + 0.09 * tint_mix for c in bg_pw]
        bg_pw = [c * (1 - 0.28) for c in bg_pw]
        txt_pw = [0.88 + 0.12 * c for c in bg_pw]
        self.assertGreaterEqual(contrast(txt_pw, bg_pw), 4.5, "password placeholder over pwBox glass")


def srgb_for_luminance(target):
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if luminance([mid] * 3) < target else (lo, mid)
    return lo


def over(fg, a, bg):
    return [f * a + b * (1 - a) for f, b in zip(fg, bg)]


def solid_clock(bg, tint, intensity):
    ls = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
    return [min(1.0, ls + (c - ls) * 1.35) * (1 - intensity) + t * intensity + 0.04 for c, t in zip(bg, tint)]


def glass_clock(bg, tint, intensity):
    lg = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
    g = [(lg + (c - lg) * 1.25) * 1.04 + 0.04 for c in bg]
    f = 0.08 + 0.52 * intensity
    g = [x * (1 - f) + (1 + (t - 1) * 0.85) * f for x, t in zip(g, tint)]
    k = 0.35 * (1 - tint[0] * tint[1] * tint[2])
    return [min(1.0, x * (1 - k) + x * t * k) for x, t in zip(g, tint)]


class MacLockLightAndDarkWallpaperContrast(unittest.TestCase):
    """The luma-adaptive look: dark text on a white veil for bright wallpapers, white text for dark ones."""

    @classmethod
    def setUpClass(cls):
        cls.src = LOCK.read_text(encoding="utf-8")

    def num(self, rx):
        m = re.search(rx, self.src)
        self.assertIsNotNone(m, rx)
        return [float(g) for g in m.groups()]

    def veil(self, y):
        grads = re.findall(r"gradient: Gradient \{(.*?)\n\s*\}", self.src, re.S)
        self.assertGreaterEqual(len(grads), 2, "light wallpapers need their own (white) veil")
        stops = [(float(a), float(b)) for a, b in re.findall(
            r"position:\s*([0-9.]+);\s*color:\s*Qt\.rgba\(\s*1\s*,\s*1\s*,\s*1\s*,\s*([0-9.]+)\s*\)", grads[1])]
        self.assertGreaterEqual(len(stops), 3)
        self.assertLessEqual(max(a for _, a in stops), 0.35, "the light look stays clear, not a white wash")
        for (y0, a0), (y1, a1) in zip(stops, stops[1:]):
            if y0 <= y <= y1:
                return a0 + (a1 - a0) * (y - y0) / (y1 - y0)
        return stops[-1][1]

    def bgs(self, wall, y):
        # the veil only brightens: dark text is worst without it, white text on the pills is worst with it
        v = self.veil(y)
        return [list(wall), over([1, 1, 1], v, wall)]

    def light_walls(self):
        (thr,) = self.num(r"readonly property bool lightWall: Math\.min\(wallLumaTop, wallLumaBottom\) >= ([0-9.]+)")
        self.assertGreaterEqual(thr, 0.35, "the light look must not switch on for mid-tone wallpapers")
        g = srgb_for_luminance(thr)
        return {"snow #FAF8F0": (250 / 255, 248 / 255, 240 / 255), "darkest light wallpaper": (g, g, g)}

    def test_light_mode_wiring(self):
        self.assertIn("opacity: ls.lightWall ? 0 : 1", self.src)
        self.assertIn('readonly property color halo: lightWall ? "white" : "black"', self.src)
        self.assertIn('color: ls.lightWall && ls.st.message === "" ? "white" : "black"', self.src)
        self.assertIn("!wallVideo.active", self.src)
        for el in ("color: ls.ink(1); font.family: ls.fam; font.pixelSize: 15", "color: ls.ink(0.92)",
                   "color: ls.ink(ls.isPrimary ? 1.0 : 0.88)", "kind: \"wifi\"; level"):
            self.assertIn(el, self.src)

    def test_luma_canvas_reads_the_wallpaper_file(self):
        # drawImage(wall) with the Image item reads back all zeros (lightWall never turned on); the canvas must draw the
        # file it loaded by URL and drop it again after measuring
        self.assertNotRegex(self.src, r"drawImage\(wall\s*,")
        for el in ("loadImage(src)", "onImageLoaded: requestPaint()", "c.drawImage(src, 0, 0, width, height);", "unloadImage(src);"):
            self.assertIn(el, self.src)

    def test_light_wallpaper_text_contrast(self):
        ink = self.num(r"function ink\(a\) \{ return ls\.lightWall \? Qt\.rgba\(([0-9.]+), ([0-9.]+), ([0-9.]+), a\)")
        (pill_extra,) = self.num(r"color: Qt\.rgba\(0, 0, 0, ([0-9.]+)\)\s*\n\s*visible: ls\.lightWall")
        for name, wall in self.light_walls().items():
            for what, y, a in (("status", 0.03, 1.0), ("date", 0.15, 0.92), ("username", 0.87, 1.0)):
                for bg in self.bgs(wall, y):
                    self.assertGreaterEqual(contrast(over(ink, a, bg), bg), 4.5, f"{what} on {name}")
            for bg in self.bgs(wall, 0.935):
                pill = over([1, 1, 1], 0.38, bg)
                self.assertGreaterEqual(contrast(over(ink, 0.92, pill), pill), 4.5, f"hint on {name}")
                err = [c * (1 - 0.7) for c in bg]
                self.assertGreaterEqual(contrast(over([1, 0.82, 0.80], 0.98, err), err), 4.5, f"error on {name}")
            for bg in self.bgs(wall, 0.898):
                tint_mix = 0.58 * 0.55
                pw = [c * (1 - tint_mix) + 0.09 * tint_mix for c in bg]
                pw = [c * (1 - 0.28) * (1 - pill_extra) for c in pw]
                self.assertGreaterEqual(contrast(over([1, 1, 1], 0.88, pw), pw), 4.5, f"password placeholder on {name}")

    def test_light_wallpaper_clock_contrast(self):
        m = re.search(r'\(ckInk \? "#([0-9A-Fa-f]{6})"', self.src)
        self.assertIsNotNone(m, "light wallpapers need a dark default clock tint")
        tint = [int(m.group(1)[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        (glass_i,) = self.num(r"ls\.ckGlass \? \(ls\.ckInk \? ([0-9.]+) : ls\.ckIntensity\)")
        (solid_floor,) = self.num(r"ls\.ckInk \? Math\.max\(([0-9.]+), 0\.55 \+ 0\.4 \* ls\.ckIntensity\)")
        for name, wall in self.light_walls().items():
            for bg in self.bgs(wall, 0.25):
                self.assertGreaterEqual(contrast(solid_clock(bg, tint, solid_floor), bg), 4.5, f"solid clock on {name}")
                self.assertGreaterEqual(contrast(glass_clock(bg, tint, glass_i), bg), 4.5, f"glass clock on {name}")

    def test_dark_wallpaper_keeps_white_look(self):
        night = (30 / 255, 34 / 255, 48 / 255)
        white = [1.0, 1.0, 1.0]
        # default materials (solid 0.8, glass 0.6); the clear glass clock is large text (WCAG AA: 3:1)
        self.assertGreaterEqual(contrast(solid_clock(night, white, 0.55 + 0.4 * 0.8), night), 4.5, "solid clock on night")
        self.assertGreaterEqual(contrast(glass_clock(night, white, 0.6), night), 3.0, "glass clock on night")
        for a in (1.0, 0.92):
            self.assertGreaterEqual(contrast(over(white, a, night), night), 4.5, "white text on night")
        self.assertIn('ckCfg.c : (ckInk ? "#000000" : "#FFFFFF")', self.src)


if __name__ == "__main__":
    unittest.main()
