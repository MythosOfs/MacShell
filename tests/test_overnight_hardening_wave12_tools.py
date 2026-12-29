"""Wave 12 hardening for untouched tools/scripts/gate helpers.

All checks run in private temp directories with stubbed binaries; nothing touches the live desktop,
Hyprland, greetd, systemd or /var/lib.
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
SETWALL = ROOT / "hypr-macshell" / "scripts" / "macshell-setwall.sh"
INSTALL_LADYBIRD = ROOT / "contrib" / "helium-tab-mixer" / "install-ladybird-bridge.sh"
GEN_COLAB = ROOT / "tools" / "shell-ai-tiny" / "generate_data_colab.py"
TRAIN_COLAB = ROOT / "tools" / "shell-ai-tiny" / "train_colab.py"
MEM = ROOT / "scripts" / "gate" / "mem.py"
LEAK = ROOT / "scripts" / "gate" / "leak.py"
BENCH100 = ROOT / "tools" / "bench_macshell_100x.py"


def load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SetwallSymlinkLockTest(unittest.TestCase):
    def test_stop_refuses_symlinked_lock_instead_of_reporting_success(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave12-setwall-") as td:
            base = pathlib.Path(td)
            home, run = base / "home", base / "run"
            cfg = home / ".config" / "macshell"
            cfg.mkdir(parents=True)
            run.mkdir()
            clip = home / "clip.mp4"
            clip.write_bytes(b"x")
            state = cfg / "wallpaper-video"
            state.write_text(str(clip) + "\n", encoding="utf-8")
            (run / "macshell-setwall.lock").symlink_to(base / "elsewhere")
            env = {
                "HOME": str(home), "XDG_RUNTIME_DIR": str(run),
                "XDG_CACHE_HOME": str(base / "cache"), "PATH": "/usr/bin:/bin", "LC_ALL": "C",
            }
            r = subprocess.run(["/bin/sh", str(SETWALL), "--stop"], env=env,
                               capture_output=True, text=True, timeout=20)
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("symlink", r.stderr.lower())
            self.assertTrue(state.is_file(), "refused stop must not forget the saved wallpaper")


class LadybirdInstallSymlinkSafetyTest(unittest.TestCase):
    def test_symlinked_token_file_is_rejected_without_chmodding_target(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave12-ladybird-") as td:
            base = pathlib.Path(td)
            victim = base / "victim"
            victim.write_text("a" * 64 + "\n", encoding="utf-8")
            victim.chmod(0o644)
            token = base / "token"
            token.symlink_to(victim)
            r = subprocess.run(
                ["bash", str(INSTALL_LADYBIRD), "--prefix", str(base / "prefix"),
                 "--config-dir", str(base / "cfg"), "--token-file", str(token), "--stage-only"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(victim.stat().st_mode & 0o777, 0o644,
                             "rejecting a symlinked token must not chmod its target")

    def test_uninstall_removes_broken_managed_symlinks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave12-ladybird-uninstall-") as td:
            base = pathlib.Path(td)
            prefix, sd = base / "prefix", base / "systemd"
            ext = prefix / "extension"
            ext.mkdir(parents=True)
            sd.mkdir()
            links = [
                prefix / "helium-audio-bridge.py",
                prefix / "ladybird-audio-bridge.py",
                ext / "manifest.json",
                sd / "macshell-ladybird-audio.service",
            ]
            for i, link in enumerate(links):
                link.symlink_to(base / f"missing-{i}")
            r = subprocess.run(
                ["bash", str(INSTALL_LADYBIRD), "--uninstall", "--prefix", str(prefix),
                 "--config-dir", str(base / "cfg"), "--systemd-dir", str(sd)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            leftovers = [str(p) for p in links if os.path.lexists(p)]
            self.assertEqual(leftovers, [], f"broken managed symlinks left behind: {leftovers}")


class ColabJsonlParserTest(unittest.TestCase):
    def test_generate_data_colab_load_prompts_skips_malformed_rows(self) -> None:
        mod = load_module("wave12_generate_data_colab", GEN_COLAB)
        with tempfile.TemporaryDirectory(prefix="wave12-gen-colab-") as td:
            path = pathlib.Path(td) / "prompts.jsonl"
            path.write_text("\n".join([
                json.dumps({"prompt": "hallo", "target": "chat"}),
                "not json",
                "null",
                "[1, 2]",
                json.dumps({"prompt": "kaputt", "target": 7}),
                json.dumps({"prompt": "ohne target"}),
                json.dumps({"prompt": "lauter", "target": "set_volume percent=100"}),
            ]) + "\n", encoding="utf-8")
            prompts = mod.load_prompts(str(path))
            self.assertEqual(prompts, [
                {"prompt": "hallo", "target": "chat"},
                {"prompt": "lauter", "target": "set_volume percent=100"},
            ])

    def test_train_colab_load_rows_skips_malformed_rows(self) -> None:
        mod = load_module("wave12_train_colab", TRAIN_COLAB)
        with tempfile.TemporaryDirectory(prefix="wave12-train-colab-") as td:
            path = pathlib.Path(td) / "rows.jsonl"
            path.write_text("\n".join([
                json.dumps({"input": "hallo", "output": "chat"}),
                "not json",
                "null",
                "[1, 2]",
                json.dumps({"input": 3, "output": "chat"}),
                json.dumps({"input": "ohne output"}),
                json.dumps({"input": "leiser", "output": "set_volume percent=20"}),
            ]) + "\n", encoding="utf-8")
            rows = mod.load_rows([str(path)])
            self.assertEqual(rows, [
                {"input": "hallo", "output": "chat"},
                {"input": "leiser", "output": "set_volume percent=20"},
            ])


class GateMemCliTest(unittest.TestCase):
    def test_invalid_pid_is_a_clean_usage_error_and_live_pid_still_works(self) -> None:
        for bad in ((), ("abc",), ("-1",), ("0",), ("1.5",)):
            with self.subTest(args=bad):
                r = subprocess.run([sys.executable, "-I", "-B", str(MEM), *bad],
                                   capture_output=True, text=True, timeout=15)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("usage", r.stderr.lower())
                self.assertNotIn("Traceback", r.stderr)
        ok = subprocess.run([sys.executable, "-I", "-B", str(MEM), str(os.getpid())],
                            capture_output=True, text=True, timeout=15)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("rss_qs=", ok.stdout)


class Bench100xRepeatValidationTest(unittest.TestCase):
    def test_non_positive_repeat_is_rejected_cleanly(self) -> None:
        for repeat in ("0", "-1"):
            with self.subTest(repeat=repeat):
                r = subprocess.run([sys.executable, "-I", "-B", str(BENCH100), "--repeat", repeat],
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("repeat", r.stderr.lower())
                self.assertNotIn("Traceback", r.stderr)


class LeakLimitTests(unittest.TestCase):
    """The leak gate judges the first use and the rounds after it separately (Item 1782)."""

    def limits(self, warmup: float, steady: float) -> list[str]:
        return load_module("gate_leak", LEAK).over_limits(150.0, 150.0 + warmup, 150.0 + warmup + steady)

    def test_measured_growth_is_green(self) -> None:
        for warmup, steady in ((11.6, 4.0), (15.65, 0.0)):
            self.assertEqual(self.limits(warmup, steady), [])

    def test_steady_growth_over_5_mib_is_red_even_after_a_small_first_use(self) -> None:
        for warmup in (0.0, 11.6):
            red = self.limits(warmup, 5.1)
            self.assertEqual(len(red), 1)
            self.assertRegex(red[0], r"^FAIL the rounds after the first added 5\.10 MiB")

    def test_first_use_over_18_mib_is_red_even_if_later_rounds_shrink(self) -> None:
        red = self.limits(18.1, -10.0)
        self.assertEqual(len(red), 1)
        self.assertRegex(red[0], r"^FAIL the first use kept 18\.10 MiB")


if __name__ == "__main__":
    unittest.main()
