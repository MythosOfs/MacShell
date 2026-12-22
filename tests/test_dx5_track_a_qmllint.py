"""No QML file of the repo has a qmllint [missing-property]: every lookup resolves on a declared property or a real type."""

import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QMLLINT = "/usr/lib/qt6/bin/qmllint"
# the same flags scripts/check.sh lints with
FLAGS = [
    "-I", "/usr/lib/qt6/qml", "--unqualified", "disable", "--missing-property", "warning",
    "--missing-type", "warning", "--import", "disable", "--unused-imports", "disable",
    "--attached-property-reuse", "disable", "--unresolved-type", "warning",
    "--block-scope-var-declaration", "disable", "--incompatible-type", "warning",
]
MISSING_PROPERTY_BUDGET = 0


def qmllint_bin():
    for c in (QMLLINT, shutil.which("qmllint6"), shutil.which("qmllint")):
        if c and Path(c).is_file():
            return c
    raise AssertionError("qmllint (qt6-declarative) not found")


class MissingPropertyFreezeTest(unittest.TestCase):
    def test_missing_property_count_is_frozen(self):
        files = subprocess.run(
            ["git", "ls-files", "*.qml"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.split()
        self.assertGreater(len(files), 50)
        out = subprocess.run(
            [qmllint_bin(), *FLAGS, "--", *files], cwd=ROOT, capture_output=True, text=True, timeout=300,
        )
        text = out.stdout + out.stderr
        self.assertNotRegex(text, r"(?m)^Error:|Failed to open file|Unknown option")
        hits = [ln for ln in text.splitlines() if ln.endswith("[missing-property]")]
        self.assertEqual(len(hits), MISSING_PROPERTY_BUDGET, "\n".join(hits))


if __name__ == "__main__":
    unittest.main()
