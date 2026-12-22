"""No QML file of the repo has a qmllint [missing-property]: every lookup resolves on a declared property or a real type."""

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QMLLINT = "/usr/lib/qt6/bin/qmllint"
FLAGS_FILE = ROOT / "scripts" / "qmllint-flags.txt"
MISSING_PROPERTY_BUDGET = 0


def load_flags(path=FLAGS_FILE):
    flags = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            flags.extend(line.split())
    return flags


FLAGS = load_flags()


def qmllint_bin():
    for c in (QMLLINT, shutil.which("qmllint6"), shutil.which("qmllint")):
        if c and Path(c).is_file():
            return c
    return None


class QmllintContractTest(unittest.TestCase):
    def test_check_sh_uses_shared_flags_and_blocks_missing_property(self):
        check = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")
        self.assertIn("scripts/qmllint-flags.txt", check, "scripts/check.sh must load the shared flags file")
        self.assertNotIn(
            "--missing-property warning", check,
            "scripts/check.sh must not keep a private copy of the qmllint flags",
        )
        m = re.search(
            r"if grep -qF '\[missing-property\]' \"\$ql_dir/all_reports\.txt\"; then\n"
            r".*?\n\s*echo \"FAILED: qmllint \[missing-property\] budget is 0\"\n\s*fail=1\b",
            check, re.S,
        )
        self.assertIsNotNone(m, "missing-property budget guard with fail=1 not found in scripts/check.sh")


class MissingPropertyFreezeTest(unittest.TestCase):
    def test_missing_property_count_is_frozen(self):
        if os.environ.get("MACSHELL_GATE") == "1":
            self.skipTest("covered by sharded cached qmllint step in scripts/check.sh")
        qmllint = qmllint_bin()
        if not qmllint:
            if os.environ.get("MACSHELL_STRICT") == "1":
                self.fail("qmllint (qt6-declarative) not found")
            self.skipTest("qmllint (qt6-declarative) not found")
        files = subprocess.run(
            ["git", "ls-files", "*.qml"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.split()
        self.assertGreater(len(files), 50)
        out = subprocess.run(
            [qmllint, *FLAGS, "--", *files], cwd=ROOT, capture_output=True, text=True, timeout=300,
        )
        text = out.stdout + out.stderr
        self.assertNotRegex(text, r"(?m)^Error:|Failed to open file|Unknown option")
        hits = [ln for ln in text.splitlines() if ln.endswith("[missing-property]")]
        self.assertEqual(len(hits), MISSING_PROPERTY_BUDGET, "\n".join(hits))


if __name__ == "__main__":
    unittest.main()
