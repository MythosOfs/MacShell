"""Guards the R3-Batch 6 gate hardening in scripts/check.sh so it cannot silently regress.

These are string-level wiring checks on purpose: the gate itself is shell, and the failures they
prevent (a missing tool reported as green, an untested .frag, no JS syntax gate, the E2E suite
skipped without a trace) only ever reappear by editing scripts/check.sh.
"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")


class CheckGateWiringTest(unittest.TestCase):
    def test_strict_mode_turns_missing_tools_into_failures(self):
        self.assertIn("--strict", CHECK)
        self.assertIn("MACSHELL_STRICT", CHECK)
        self.assertIn("require_tool()", CHECK)
        for tool in ("shellcheck", "luac", "qsb", "qmllint", "node"):
            self.assertIn(f"require_tool {tool}", CHECK, f"{tool} must fail under --strict when missing")

    def test_python_and_shader_sets_include_untracked_files(self):
        self.assertGreaterEqual(
            CHECK.count("git ls-files -z --cached --others --exclude-standard"),
            3,
            "python/shader/qml file sets must include untracked files",
        )
        # Extensionless helpers are discovered via their shebang, not a hardcoded path list.
        self.assertIn("*python*)", CHECK)
        self.assertNotIn(
            "for f in MacShell/assets/mac-discord-ctl MacShell/assets/mac-earbuds-ctl",
            CHECK,
            "extensionless python helpers must be discovered by shebang scan",
        )

    def test_shader_qsb_gaps_are_hard_failures(self):
        self.assertIn("missing .qsb for", CHECK)
        self.assertIn("orphaned .qsb without source", CHECK)
        self.assertNotIn('[ -f "$f.qsb" ] || continue', CHECK)

    def test_js_syntax_gate_strips_qml_pragma(self):
        self.assertIn("node --check", CHECK)
        self.assertIn(r"\.(pragma|import)", CHECK)

    def test_qmllint_reports_type_categories(self):
        for category in ("missing-property", "missing-type", "unresolved-type", "incompatible-type"):
            self.assertNotIn(f"--{category} disable", CHECK, f"--{category} must not be disabled globally")
            self.assertIn(f"--{category} warning", CHECK)
        self.assertIn("id-shadows-member", CHECK)

    def test_shellcheck_is_stricter_than_error_only(self):
        self.assertIn("shellcheck -S warning", CHECK)
        self.assertNotIn("shellcheck -S error", CHECK)

    def test_e2e_is_visible_and_runs_every_script_when_enabled(self):
        self.assertIn("MACSHELL_E2E", CHECK)
        self.assertIn("SKIPPED (not enabled)", CHECK)
        self.assertIn("tests/e2e/*.sh", CHECK)
        self.assertIn('echo "FAILED: MACSHELL_E2E=1 but gpu-job is not installed"', CHECK)
        self.assertIn("exit 77", CHECK)
        # Already wired as its own rendered step; running it twice would double GPU work.
        self.assertIn("tests/e2e/settings-scroll.sh) continue", CHECK)

    def test_result_and_shellcheck_caches_respect_nocache_and_verify_counts(self):
        self.assertIn("MACSHELL_CHECK_NOCACHE", CHECK)
        self.assertIn("scripts/check-cache.py", CHECK)
        self.assertIn("tests/run-all.mjs", CHECK)
        self.assertIn("node test file count mismatch", CHECK)
        self.assertIn("python test count mismatch", CHECK)
        self.assertIn("cache summary:", CHECK)


if __name__ == "__main__":
    unittest.main()
