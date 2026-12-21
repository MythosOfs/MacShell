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
        self.assertIn('color: ls.st.message !== "" ? Qt.rgba(1, 0.82, 0.80, 0.98) : Qt.rgba(1, 1, 1, 0.92)', self.src)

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


if __name__ == "__main__":
    unittest.main()
