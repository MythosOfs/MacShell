import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GLASS = ROOT / "MacLock" / "Glass.qml"
LOCK = ROOT / "MacLock" / "LockScreen.qml"
FRAG = ROOT / "shared" / "liquidglass.frag"


class MacLockGlassUniforms(unittest.TestCase):
    def test_all_shader_uniforms_declared(self):
        frag = FRAG.read_text(encoding="utf-8")
        m = re.search(r"layout\(std140, binding = 0\) uniform buf \{(.*?)\};", frag, re.S)
        self.assertIsNotNone(m, "liquidglass.frag uniform buf block missing")
        uniforms = set()
        for line in m.group(1).splitlines():
            line = line.split("//", 1)[0].strip()
            if not line:
                continue
            parts = line.split()
            uniforms.add(parts[-1].rstrip(";"))
        builtin = {"qt_Matrix", "qt_Opacity"}
        needed = uniforms - builtin - {"src"}
        src = GLASS.read_text(encoding="utf-8")
        decl = set(re.findall(r"\bproperty\s+\w+\s+(\w+)\s*:", src))
        missing = sorted(needed - decl)
        self.assertEqual(missing, [], f"MacLock/Glass.qml missing uniform properties: {missing}")
        self.assertIn("property variant src:", src)

    def test_appended_uniform_defaults_match_shared_slab(self):
        src = GLASS.read_text(encoding="utf-8")
        self.assertRegex(src, r"property real rimTint:\s*1\b")
        self.assertRegex(src, r"property real ringW:\s*0\b")
        self.assertRegex(src, r"property real flatInner:\s*1\b")


class MacLockClockContrast(unittest.TestCase):
    def test_clock_has_drop_shadow_for_direct_render(self):
        src = LOCK.read_text(encoding="utf-8")
        self.assertRegex(src, r"layer\.enabled:\s*ls\.shown\s*&&\s*visible")
        self.assertIn("layer.effect: MultiEffect { shadowEnabled: true; shadowBlur: 1.0; shadowOpacity: 0.6; shadowVerticalOffset: 2 }", src)

    def test_secondary_monitor_renders_clock_directly_with_shadow(self):
        src = LOCK.read_text(encoding="utf-8")
        self.assertRegex(src, r"visible:\s*!ls\.isPrimary\s*\|\|\s*!timeGlassLoader\.active")
        self.assertRegex(src, r"layer\.enabled:[^\n]*\n\s*layer\.effect: MultiEffect \{ shadowEnabled: true; shadowBlur: 1\.0; shadowOpacity: 0\.6; shadowVerticalOffset: 2 \}")


if __name__ == "__main__":
    unittest.main()
