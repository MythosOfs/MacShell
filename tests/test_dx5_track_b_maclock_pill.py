import re
import unittest
from pathlib import Path

LOCK = Path(__file__).resolve().parents[1] / "MacLock" / "LockScreen.qml"

# Measured in the headless E2E on a #FAF8F0 wallpaper with the old 0.22 light overlay: pill pixel = (130, 130, 127).
MEASURED_PILL = 130 / 255
MEASURED_EXTRA = 0.22


def lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def lum(v):
    return lin(v)


def contrast(a, b):
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


class MacLockLightPill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = LOCK.read_text(encoding="utf-8")

    def test_light_pill_overlay_gives_4_5_to_1_for_placeholder(self):
        m = re.search(r"color: Qt\.rgba\(0, 0, 0, ([0-9.]+)\)\s*\n\s*visible: ls\.lightWall", self.src)
        self.assertIsNotNone(m)
        extra = float(m.group(1))
        bg = MEASURED_PILL / (1 - MEASURED_EXTRA) * (1 - extra)
        placeholder = 0.88 + 0.12 * bg
        self.assertGreaterEqual(contrast(placeholder, bg), 4.5, "placeholder on the light-mode pill")
        self.assertGreaterEqual(contrast(1.0, bg), 4.5, "typed dots / arrow on the light-mode pill")

    def test_dark_mode_pill_unchanged(self):
        self.assertIn("color: Qt.rgba(0, 0, 0, 0.28)\n            }", self.src)
        self.assertRegex(self.src, r"color: Qt\.rgba\(0, 0, 0, [0-9.]+\)\s*\n\s*visible: ls\.lightWall")


if __name__ == "__main__":
    unittest.main()
