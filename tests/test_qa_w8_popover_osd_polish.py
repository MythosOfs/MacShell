"""Item 609 QA-W8: P2 menu-bar popover & OSD polish (BUG-15, BUG-16, BUG-17, BUG-18)."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class PopoverOsdPolishTest(unittest.TestCase):
    def test_bug15_ethernet_uses_ethernet_glyph_not_wifi(self):
        src = read("MacShell/WifiContent.qml")
        line = next(l for l in src.splitlines() if 'kind:(modelData.type==="vpn"' in l)
        self.assertIn('"802-3-ethernet"', line)
        self.assertIn('"ethernet"', line)
        self.assertIn('"lock"', line)
        glyph = read("MacShell/Glyph.qml")
        self.assertIn('k === "ethernet"', glyph)

    def test_bug16_clouds_avoid_white_on_light_glass(self):
        src = read("MacShell/WeatherIcon.qml")
        cloud_calls = [l for l in src.splitlines() if "cloud(ctx" in l and "function cloud" not in l]
        self.assertTrue(cloud_calls, "cloud call sites missing")
        for line in cloud_calls:
            self.assertNotIn('"#FFFFFF"', line, line)
            self.assertNotIn('"#F2F5FA"', line, line)
        body = src[src.index("function cloud("):]
        body = body[:body.index("function sun(")]
        self.assertIn("strokeStyle", body, "cloud needs a visible rim")
        self.assertIn("ctx.stroke()", body)
        self.assertRegex(body, r"rgba\(\s*58\s*,\s*74\s*,\s*102")
        self.assertNotIn('"#FFFFFF"', body)
        self.assertNotIn('"#F2F5FA"', body)

    def test_bug17_volume_osd_level_can_reach_muted_zero(self):
        src = read("MacShell/OsdWindow.qml")
        m = re.search(r"level:\s*barRef\.osdKind !== \"volume\".*", src)
        self.assertIsNotNone(m)
        expr = m.group(0)
        self.assertIn("barRef.muted", expr)
        self.assertIn("barRef.osdValue <= 0.001", expr)
        self.assertIn("? 0 :", expr)

    def test_bug18_transcribe_record_button_contrast_both_modes(self):
        src = read("MacShell/LiveTranscribePopover.qml")
        start = src.index("id: txMainBtn")
        block = src[start:start + 1400]
        self.assertNotIn('color: "white"', block)
        self.assertIn("txPop._pal.dark", block)
        self.assertIn("#1D1D1F", block)


if __name__ == "__main__":
    unittest.main()
