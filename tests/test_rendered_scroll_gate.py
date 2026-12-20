"""Tests for the rendered scroll/visibility gate (Item 426)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import re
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
    _CASE_BLOCK_RE = re.compile(
        r'(case "\$sr_path" in\s*\n\s*([^\n]+?)\)\s*\n\s*sr_need_py=1\s*\n\s*break\s*\n\s*;;\s*\n\s*esac)',
        re.MULTILINE,
    )

    @classmethod
    def _extract_scroll_case(cls, src: str) -> tuple[str, set[str]]:
        m = cls._CASE_BLOCK_RE.search(src)
        assert m is not None, "Could not locate rendered-scroll `case \"$sr_path\"` prefilter block in scripts/check.sh"
        case_block = m.group(1)
        patterns = {p.strip() for p in m.group(2).split("|") if p.strip()}
        return case_block, patterns

    @staticmethod
    def _eval_scroll_case(case_block: str, rel_path: str) -> bool:
        # Remove `break` (only valid inside the enclosing `while` loop in check.sh) to execute standalone.
        standalone = re.sub(r"^\s*break\s*$", "", case_block, flags=re.MULTILINE)
        script = f'sr_path="$1"\nsr_need_py=0\n{standalone}\nprintf "%s" "$sr_need_py"\n'
        res = subprocess.run(
            ["bash", "-c", script, "_", rel_path],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return res.stdout.strip() == "1"

    def test_check_sh_wires_rendered_scroll_gate(self):
        src = CHECK_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("scripts/rendered-scroll-trigger.py", src)
        self.assertIn("gpu-job --shared tests/e2e/settings-scroll.sh", src)

    def test_tracked_featherblur_covered_by_trigger_paths(self):
        tracked = subprocess.run(
            ["git", "ls-files", "*FeatherBlur.qml"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        self.assertTrue(tracked, "expected at least one tracked *FeatherBlur.qml in repo")
        for rel in tracked:
            self.assertIn(
                rel,
                trigger_mod.TRIGGER_PATHS,
                f"tracked {rel} must be listed in scripts/rendered-scroll-trigger.py:TRIGGER_PATHS",
            )
        # Behavioral proof: editing shared/FeatherBlur.qml without mentioning FeatherBlur/ShaderEffectSource still triggers.
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(Path(td))
            (repo / "shared").mkdir()
            fb = repo / "shared" / "FeatherBlur.qml"
            fb.write_text("Item { property bool active: true }\n", encoding="utf-8")
            subprocess.run(["git", "add", "shared/FeatherBlur.qml"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "add shared featherblur"], cwd=repo, check=True, capture_output=True)
            fb.write_text("Item { property bool active: false }\n", encoding="utf-8")
            reason = trigger_mod.detect_trigger_reason(repo)
            self.assertIsNotNone(reason)
            self.assertIn("shared/FeatherBlur.qml", reason)

    def test_check_sh_prefilter_parity_with_trigger_paths(self):
        src = CHECK_SCRIPT.read_text(encoding="utf-8")
        case_block, patterns = self._extract_scroll_case(src)
        expected = set(trigger_mod.TRIGGER_PATHS) | {"*.qml"}
        self.assertEqual(
            patterns,
            expected,
            f"scripts/check.sh scroll prefilter drifted from TRIGGER_PATHS | {{'*.qml'}}:\n"
            f"  missing in check.sh: {sorted(expected - patterns)}\n"
            f"  extra in check.sh:   {sorted(patterns - expected)}",
        )

        # Execute the real extracted Bash case block against every TRIGGER_PATH, *.qml, and negatives.
        for path in sorted(trigger_mod.TRIGGER_PATHS):
            with self.subTest(trigger_path=path):
                self.assertTrue(self._eval_scroll_case(case_block, path))
        for qml_path in ("MacShell/Widget.qml", "shared/NewGlass.qml", "MacLock/Overlay.qml"):
            with self.subTest(qml_path=qml_path):
                self.assertTrue(self._eval_scroll_case(case_block, qml_path))
        for non_path in ("helper.py", "scripts/check.sh", "README.md", "tests/e2e/other.sh", "MacShell/Widget.qml.bak"):
            with self.subTest(non_trigger_path=non_path):
                self.assertFalse(self._eval_scroll_case(case_block, non_path))

        # Counterexample verification: dropping a non-QML TRIGGER_PATH from the Bash case block is caught.
        dropped = "tests/e2e/settings-scroll.sh"
        self.assertIn(dropped, trigger_mod.TRIGGER_PATHS)
        mutated = case_block.replace(f"|{dropped}", "").replace(f"{dropped}|", "")
        _mut_block, mut_patterns = self._extract_scroll_case(mutated)
        self.assertNotEqual(mut_patterns, expected)
        self.assertFalse(self._eval_scroll_case(mutated, dropped))

    def test_settings_scroll_uses_sigkill_teardown_only(self):
        src = E2E_SCRIPT.read_text(encoding="utf-8")
        self.assertIn('kill -KILL "$QS"', src)
        self.assertIn('kill -KILL -- "-$PG"', src)
        self.assertNotIn("kill -TERM", src)


if __name__ == "__main__":
    unittest.main()
