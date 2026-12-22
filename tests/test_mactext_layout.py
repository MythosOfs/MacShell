import re
import unittest
from pathlib import Path

SHELL = Path(__file__).resolve().parent.parent / "MacText" / "shell.qml"


class MacTextLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = SHELL.read_text("utf-8")

    def test_banner_count_and_editor_top_offset_are_bound(self):
        self.assertRegex(self.src, r"readonly property bool guardVisible: root\.fileMode === \"readonly\" && !root\.errorOpen")
        self.assertRegex(
            self.src,
            r"readonly property int bannerCount: \(root\.externalChanged \? 1 : 0\) \+ \(root\.guardVisible \? 1 : 0\)",
        )
        self.assertRegex(self.src, r"readonly property int editorTopOffset: 60 \+ root\.bannerCount \* root\.bannerStep")
        self.assertIn("anchors.topMargin: root.editorTopOffset", self.src)

    def test_banners_are_stacked_and_editor_starts_below_them(self):
        self.assertRegex(self.src, r"id: externalBanner[\s\S]*?y: root\.bannerTop\b")
        self.assertRegex(
            self.src,
            r"id: guardBanner[\s\S]*?y: root\.bannerTop \+ \(root\.externalChanged \? root\.bannerStep : 0\)",
        )
        self.assertIn("y: root.editorTopOffset - 4", self.src)

    def test_dynamic_offset_keeps_editor_below_visible_banners(self):
        banner_top = int(re.search(r"readonly property int bannerTop: (\d+)", self.src).group(1))
        banner_step = int(re.search(r"readonly property int bannerStep: (\d+)", self.src).group(1))
        base = int(re.search(r"editorTopOffset: (\d+) \+ root\.bannerCount", self.src).group(1))
        banner_h = 36
        for external in (0, 1):
            for guard in (0, 1):
                count = external + guard
                editor_top = base + count * banner_step
                ys = []
                if external:
                    ys.append(banner_top)
                if guard:
                    ys.append(banner_top + (banner_step if external else 0))
                for y in ys:
                    self.assertLessEqual(y + banner_h, editor_top, "banner overlaps the editor area")
                if count:
                    lowest_bottom = max(y + banner_h for y in ys)
                    self.assertGreaterEqual(editor_top - lowest_bottom, 8, "editor needs breathing room below banners")
                else:
                    self.assertEqual(editor_top, base)

    def test_status_notes_are_readable_in_dark_and_light(self):
        def luminance(rgb):
            v = [int(rgb[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            v = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
            return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]

        warn = re.search(r'warn: dark \? "(#\w{6})" : "(#\w{6})"', self.src).groups()
        base = re.search(r'glassBase: dark \? "(#\w{6})" : "(#\w{6})"', self.src).groups()
        for theme, fg, bg in zip(("dark", "light"), warn, base):
            hi, lo = sorted((luminance(fg), luminance(bg)), reverse=True)
            self.assertGreaterEqual((hi + 0.05) / (lo + 0.05), 4.5, f"{theme}: {fg} on {bg}")


if __name__ == "__main__":
    unittest.main()
