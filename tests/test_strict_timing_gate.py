"""Release gate must enforce MACSHELL_STRICT_TIMING; plain check.sh must warn when budgets are skipped."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")
GATE = (ROOT / "scripts" / "gate.sh").read_text(encoding="utf-8")
MEASURE = ROOT / "scripts" / "gate" / "measure.sh"


class StrictTimingGateTest(unittest.TestCase):
    def test_check_warns_when_strict_timing_is_off(self):
        m = re.search(r"^timing_warning\(\) \{.*?\n\}", CHECK, re.M | re.S)
        self.assertIsNotNone(m, "check.sh must define timing_warning()")
        assert m is not None
        for value, expect_warn in ((None, True), ("0", True), ("1", False)):
            env = {k: v for k, v in os.environ.items() if k != "MACSHELL_STRICT_TIMING"}
            if value is not None:
                env["MACSHELL_STRICT_TIMING"] = value
            r = subprocess.run(
                ["bash", "-c", f"{m.group(0)}\ntiming_warning"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            if expect_warn:
                self.assertIn("WARNING:", r.stderr)
                self.assertIn("SKIPPED", r.stderr)
                self.assertIn("MACSHELL_STRICT_TIMING=1", r.stderr)
            else:
                self.assertNotIn("WARNING:", r.stderr)

    def test_check_calls_warning_at_start_and_end_and_disables_cache_when_strict(self):
        self.assertGreaterEqual(CHECK.count("\ntiming_warning\n"), 2)
        self.assertLess(CHECK.index("\ntiming_warning\n"), CHECK.index('step "'))
        self.assertGreater(CHECK.rindex("\ntiming_warning\n"), CHECK.index('step "rendered scroll/visibility check"'))
        self.assertIn('[ "${MACSHELL_STRICT_TIMING:-0}" = 1 ] && export MACSHELL_CHECK_NOCACHE=1', CHECK)

    def test_gate_enforces_strict_timing_before_check_and_measure(self):
        line = "export MACSHELL_STRICT_TIMING=1"
        self.assertIn(line, GATE)
        self.assertLess(GATE.index(line), GATE.index("start check bash scripts/check.sh"))
        self.assertLess(GATE.index(line), GATE.index('"$G/measure.sh"'))

    def test_measure_enforces_strict_timing_for_its_children(self):
        with tempfile.TemporaryDirectory(prefix="msh-measure-strict-") as td:
            root = Path(td)
            gate = root / "scripts" / "gate"
            gate.mkdir(parents=True)
            (root / "tests" / "e2e").mkdir(parents=True)
            (root / "tests" / "e2e_interactive_hyprland.py").write_text("", encoding="utf-8")
            (gate / "measure.sh").write_text(MEASURE.read_text(encoding="utf-8"), encoding="utf-8")
            (gate / "captures.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            (gate / "captures.sh").chmod(0o755)
            fakebin = root / "bin"
            fakebin.mkdir()
            envlog = root / "env.log"
            fake_py = fakebin / "python3"
            fake_py.write_text(
                '#!/bin/sh\n'
                'echo "${MACSHELL_STRICT_TIMING-unset}" >> "$FAKE_ENVLOG"\n'
                'exit 0\n',
                encoding="utf-8",
            )
            fake_py.chmod(0o755)
            env = {k: v for k, v in os.environ.items() if k != "MACSHELL_STRICT_TIMING"}
            env.update(PATH=f"{fakebin}:/usr/bin:/bin", FAKE_ENVLOG=str(envlog))
            r = subprocess.run(
                ["bash", str(gate / "measure.sh"), str(root / "out"), str(root / "base"), "main"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            seen = envlog.read_text(encoding="utf-8").split()
            self.assertGreaterEqual(len(seen), 7)
            self.assertEqual(set(seen), {"1"}, f"measure.sh children saw MACSHELL_STRICT_TIMING={seen}")


if __name__ == "__main__":
    unittest.main()
