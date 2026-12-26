"""DX3-W3 regressions: on-demand Desktop sheets, gated macdesktop window, Dock lazy-split and idle gates."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MS = ROOT / "MacShell"


def read(name: str) -> str:
    return (MS / name).read_text(encoding="utf-8")


class DesktopDockVramTests(unittest.TestCase):
    def test_desktop_no_boot_warmup(self):
        src = read("Desktop.qml")
        self.assertNotIn("warmUp", src)
        self.assertNotIn("sheetsWarmed", src)
        self.assertNotIn("warmOff", src)
        self.assertNotRegex(read("DesktopSheet.qml"), r"\bwarm\b")
        self.assertNotRegex(read("PictureSheet.qml"), r"\bwarm\b")

    def test_desktop_sheets_are_lazy_and_unload_after_30s(self):
        src = read("Desktop.qml")
        for lid in ("previewSheetL", "picSheetL", "glyphSheetL", "emojiSheetL"):
            m = re.search(r"Loader \{\s*id: " + lid + r"\b([\s\S]*?)\n\s*sourceComponent:", src)
            self.assertIsNotNone(m, f"missing lazy Loader {lid}")
            body = m.group(1)
            self.assertRegex(body, r"active:\s*open \|\| settleTimer\.running")
            self.assertRegex(body, r"Timer \{[^}]*interval: 30000;[^}]*gc\(\)")

    def test_desktop_window_mounts_only_when_needed(self):
        src = read("Desktop.qml")
        self.assertIn(
            "active: root.items.length > 0 || root.anySheetOpen || root.desktopMenuOpen || root.dragActive",
            src,
        )
        self.assertIn("onSheetOpenChanged: root.anySheetOpen = sheetOpen", src)
        self.assertIn("onDragActiveChanged: root.dragActive = dragActive", src)
        self.assertRegex(src, r"onOpenChanged: \{\s+if \(open\) root\.menuOwner = dctx;[^}]*root\.desktopMenuOpen = open;\s+\}")

    def test_dock_lazy_split_files_and_loaders(self):
        dock = read("MacDock.qml")
        self.assertNotIn('import "DisplayLayout.js"', dock)
        for name in ("DockDisplaysBackend.qml", "DockDragOverlay.qml", "DockStackPopover.qml", "DockContextMenu.qml"):
            self.assertTrue((MS / name).is_file(), name)
            self.assertIn(f'Qt.resolvedUrl("{name}")', dock)
        self.assertIn('import "DisplayLayout.js" as DisplayLayout', read("DockDisplaysBackend.qml"))
        self.assertIn("gc()", dock)
        self.assertIn("Timer { id: prefsUnloadT; interval: 45000;", dock)
        self.assertRegex(dock, r"Connections \{ target: prefsUnloadT;[^\n]*gc\(\)")

    def test_dock_bblur2_only_when_needed(self):
        dock = read("DockGlass.qml")
        block = dock[dock.index("id: bblur2Fx"):]
        self.assertIn("blurEnabled: dg.bn > 1.0", block[:400])
        self.assertIn("enabled: dg.bn > 1.0", block[:400])
        self.assertRegex(dock, r"sourceItem:\s*dg\.bn > 1\.0 \? bblur2Fx : null")
        self.assertRegex(dock, r"live:\s*dg\.bn > 1\.0 && dg\.fboLive")

    def test_desktop_placesheet_only_uses_declared_ids(self):
        src = read("Desktop.qml")
        ids = set(re.findall(r"\bid:\s*([A-Za-z_]\w*)", src))
        calls = re.findall(r"\.placeSheet\(\s*([A-Za-z_]\w*)\s*\)", src)
        self.assertGreaterEqual(len(calls), 5, "placeSheet calls missing")
        for arg in calls:
            self.assertIn(arg, ids, f"placeSheet({arg}) references an unknown id")
        for loader_id in ("previewSheetL", "picSheetL", "glyphSheetL", "emojiSheetL"):
            self.assertIn(loader_id, ids)

    def test_extracted_dock_files_declare_context_properties(self):
        context = {
            "DockDisplaysBackend.qml": ("dock", "bar"),
            "DockDragOverlay.qml": ("root", "ui", "win"),
            "DockStackPopover.qml": ("app", "hostUi", "barItem", "fanItemTransform"),
            "DockContextMenu.qml": ("app", "hostUi", "barItem", "backdropItem"),
        }
        for name, props in context.items():
            src = read(name)
            for prop in props:
                self.assertRegex(src, rf"property\s+(?:var|Item|QtObject)\s+{prop}\b", f"{name}: missing context property {prop}")
        for name in ("DockStackPopover.qml", "DockContextMenu.qml"):
            self.assertNotRegex(read(name), r"(?<![\w.])ui\.", f"{name}: unresolved ui context")


if __name__ == "__main__":
    unittest.main()
