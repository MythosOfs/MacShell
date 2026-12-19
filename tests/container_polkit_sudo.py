"""BUG-104 (Item 546 wave 10) against real sudo: PolkitAuth's argv in a throwaway podman container.

Not part of check.sh (needs podman and builds a small ubuntu image once). Run by hand:
    python -m unittest tests/container_polkit_sudo.py
The check.sh suite covers the same flow with sudo's real stderr in tests/test_hillclimb_wave10_clock_polkit.mjs.
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

POLKIT = Path(__file__).resolve().parents[1] / "MacShell" / "PolkitAuth.qml"
IMAGE = "localhost/macshell-sudo-test:latest"
CONTAINERFILE = """FROM docker.io/library/ubuntu:noble
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends sudo procps \\
 && rm -rf /var/lib/apt/lists/* && useradd -m tester && echo 'tester:right-pw' | chpasswd \\
 && echo 'tester ALL=(ALL) ALL' > /etc/sudoers.d/tester && chmod 0440 /etc/sudoers.d/tester
"""


class PolkitSudoContainerTest(unittest.TestCase):
    """BUG-104 against real sudo: the argv PolkitAuth builds, the password written once to stdin, then EOF."""

    @classmethod
    def setUpClass(cls):
        if subprocess.run(["podman", "image", "exists", IMAGE]).returncode != 0:
            subprocess.run(["podman", "build", "-t", IMAGE, "-f", "-", "."], input=CONTAINERFILE, text=True,
                           cwd=tempfile.gettempdir(), check=True, capture_output=True)
        src = POLKIT.read_text(encoding="utf-8")
        m = re.search(r'(\["/usr/bin/sudo", "-k", "-S", "--"\])\.concat\(pendingArgv\)', src)
        assert m, "PolkitAuth sudo argv not found"
        cls.prefix = json.loads(m.group(1))
        body = src[src.index("function authRejected("):]
        cls.rejected = re.compile(re.search(r"return /(.*?)/i", body).group(1), re.I)

    def sudo(self, argv, password):
        return subprocess.run(["podman", "run", "--rm", "-i", "--user", "tester", IMAGE] + argv,
                              input=password + "\n", capture_output=True, text=True, timeout=60)

    def test_correct_password_runs_command_in_one_call(self):
        r = self.sudo(self.prefix + ["id", "-u"], "right-pw")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "0"), r.stderr)

    def test_wrong_password_fails_and_reads_as_rejected(self):
        r = self.sudo(self.prefix + ["id", "-u"], "wrong-pw")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "")
        self.assertRegex(r.stderr, self.rejected)

    def test_failing_command_is_not_a_rejected_password(self):
        r = self.sudo(self.prefix + ["false"], "right-pw")
        self.assertEqual(r.returncode, 1)
        self.assertNotRegex(r.stderr, self.rejected)

    def test_control_old_two_call_flow_fails_after_correct_password(self):
        r = subprocess.run(["podman", "run", "--rm", "-i", "--user", "tester", IMAGE, "sh", "-c",
                            "/usr/bin/sudo -k -S -v && /usr/bin/sudo -n -- id -u"],
                           input="right-pw\n", capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("a password is required", r.stderr)


if __name__ == "__main__":
    unittest.main()
