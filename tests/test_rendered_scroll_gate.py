"""Tests for the rendered scroll/visibility gate (Item 426)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
TRIGGER_SCRIPT = ROOT / "scripts" / "rendered-scroll-trigger.py"
CHECK_SCRIPT = ROOT / "scripts" / "check.sh"
E2E_SCRIPT = ROOT / "tests" / "e2e" / "settings-scroll.sh"

_spec = importlib.util.spec_from_file_location("rendered_scroll_trigger", TRIGGER_SCRIPT)
assert _spec is not None and _spec.loader is not None
trigger_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trigger_mod)


def _init_repo(tmp: Path) -> Path:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp, check=True, capture_output=True, text=True)

    git("init", "-b", "main")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    (tmp / "MacShell").mkdir()
    (tmp / "MacShell" / "FeatherBlur.qml").write_text("Item { property bool active: true }\n", encoding="utf-8")
    (tmp / "MacShell" / "SettingsWindow.qml").write_text("Item { id: prefs }\n", encoding="utf-8")
    (tmp / "MacShell" / "Widget.qml").write_text(
        "Item {\n" + "    // filler\n" * 20 + "    ShaderEffectSource { id: s; live: true }\n" + "    // filler\n" * 20 + "    Text { text: \"hi\" }\n}\n",
        encoding="utf-8",
    )
    (tmp / "helper.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "init")
    return tmp


class RenderedScrollTriggerTests(unittest.TestCase):
    def test_clean_repo_does_not_trigger(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(Path(td))
            self.assertIsNone(trigger_mod.detect_trigger_reason(repo))

    def test_uncommitted_featherblur_edit_triggers(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(Path(td))
            (repo / "MacShell" / "FeatherBlur.qml").write_text("Item { property bool active: false }\n", encoding="utf-8")
            reason = trigger_mod.detect_trigger_reason(repo)
            self.assertIsNotNone(reason)
            self.assertIn("MacShell/FeatherBlur.qml", reason)

    def test_committed_branch_settings_window_edit_triggers(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(Path(td))
            subprocess.run(["git", "checkout", "-b", "feat/settings"], cwd=repo, check=True, capture_output=True)
            (repo / "MacShell" / "SettingsWindow.qml").write_text("Item { id: prefs; visible: true }\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-am", "edit settings"], cwd=repo, check=True, capture_output=True)
            reason = trigger_mod.detect_trigger_reason(repo)
            self.assertIsNotNone(reason)
            self.assertIn("MacShell/SettingsWindow.qml", reason)

    def test_qml_diff_touching_shader_or_layer_enabled_triggers(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(Path(td))
            w = repo / "MacShell" / "Widget.qml"
            w.write_text(w.read_text(encoding="utf-8").replace("live: true", "live: false"), encoding="utf-8")
            reason = trigger_mod.detect_trigger_reason(repo)
            self.assertIsNotNone(reason)
            self.assertIn("ShaderEffectSource", reason)

        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(Path(td))
            w = repo / "MacShell" / "Widget.qml"
            w.write_text(w.read_text(encoding="utf-8").replace('text: "hi"', 'text: "hi"; layer.enabled: visible'), encoding="utf-8")
            reason = trigger_mod.detect_trigger_reason(repo)
            self.assertIsNotNone(reason)
            self.assertIn("layer.enabled", reason)

    def test_untracked_qml_with_featherblur_triggers(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(Path(td))
            (repo / "MacShell" / "NewPane.qml").write_text("Item { FeatherBlur {} }\n", encoding="utf-8")
            reason = trigger_mod.detect_trigger_reason(repo)
            self.assertIsNotNone(reason)
            self.assertIn("FeatherBlur", reason)

    def test_unrelated_edits_do_not_trigger(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(Path(td))
            (repo / "helper.py").write_text("x = 2\n", encoding="utf-8")
            w = repo / "MacShell" / "Widget.qml"
            w.write_text(w.read_text(encoding="utf-8").replace('text: "hi"', 'text: "hello"'), encoding="utf-8")
            self.assertIsNone(trigger_mod.detect_trigger_reason(repo))


class FeatherBlurRenderGates(unittest.TestCase):
    def setUp(self):
        self.fb = (ROOT / "shared" / "FeatherBlur.qml").read_text(encoding="utf-8")

    def test_masks_are_one_pixel_wide_layers(self):
        self.assertEqual(
            self.fb.count("layer.textureSize: Qt.size(1, Math.max(1, Math.ceil(height)))"),
            2,
            "sharpMask and blurMask must render into 1xH layer textures instead of full-width FBOs",
        )

    def test_target_is_captured_once(self):
        self.assertEqual(self.fb.count("sourceItem: fb.target"), 1, "only one live capture may read fb.target")
        self.assertRegex(self.fb, r"id:\s*src\s*\n\s*sourceItem:\s*raw\s*\n[\s\S]*?live:\s*true")

    def test_masks_are_not_toggled_in_place(self):
        self.assertNotIn("layer.enabled: fb.active", self.fb)


class WatcherRetryGates(unittest.TestCase):
    def setUp(self):
        self.src = (ROOT / "MacShell" / "WatcherRetry.qml").read_text(encoding="utf-8")

    def test_ladder_derives_from_the_5000ms_default(self):
        self.assertRegex(self.src, r"return ms >= 50 \? Math\.min\(ms, 5000\) : 5000")
        self.assertIn("quickExitMs: retry.baseDelayMs * 6", self.src)
        self.assertIn("maxDelayMs: retry.baseDelayMs * 60", self.src)
        self.assertIn("property int backoff: retry.baseDelayMs", self.src)


class RenderedScrollGateWiringTests(unittest.TestCase):
    def test_check_sh_wires_rendered_scroll_gate(self):
        src = CHECK_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("scripts/rendered-scroll-trigger.py", src)
        self.assertIn("gpu-job --shared tests/e2e/settings-scroll.sh", src)

    def test_settings_scroll_uses_sigkill_teardown_only(self):
        src = E2E_SCRIPT.read_text(encoding="utf-8")
        self.assertIn('kill -KILL "$QS"', src)
        self.assertIn('kill -KILL -- "-$PG"', src)
        self.assertNotIn("kill -TERM", src)


if __name__ == "__main__":
    unittest.main()
