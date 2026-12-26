import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"

spec = importlib.util.spec_from_file_location("macshell_notif_ai_wave3", ASSETS / "notif-ai.py")
notif = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notif)


class NotifParserEdgeCases(unittest.TestCase):
    def test_negated_german_and_non_urgency_stay_normal(self):
        for text in ("nicht dringend", "nicht wichtig", "nicht so dringend", "non urgent"):
            self.assertEqual(notif.parse_triage(text), "normal", text)
        self.assertEqual(notif.parse_triage("unwichtig"), "low")

    def test_batch_uses_negated_german_triage(self):
        self.assertEqual(notif.parse_triage_batch("1=nicht dringend\n2=urgent", 2), ["normal", "urgent"])

    def test_single_emoji_and_cjk_replies_are_kept(self):
        self.assertEqual(notif.parse_replies("👍\n好"), ["👍", "好"])


class NdjsonIdleEdgeCases(unittest.TestCase):
    def run_client(self, value):
        env = dict(os.environ, MACSHELL_CLIENT_IDLE=value)
        code = (
            "import sys; sys.path.insert(0, %r); "
            "from ndjson_client import NdjsonClient; "
            "raise SystemExit(NdjsonClient().run(lambda req, client: None, idle=0.05, announce=False))"
        ) % str(ASSETS)
        proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        try:
            _, err = proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            _, err = proc.communicate()
            self.fail(f"MACSHELL_CLIENT_IDLE={value!r} did not stop after the bounded idle timeout: {err!r}")
        self.assertEqual(proc.returncode, 0, err.decode("utf-8", "replace"))

    def test_non_finite_and_invalid_idle_use_the_bounded_default(self):
        for value in ("inf", "-inf", "nan", "bogus"):
            self.run_client(value)


if __name__ == "__main__":
    unittest.main()
