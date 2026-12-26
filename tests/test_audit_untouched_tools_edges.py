"""Regression tests for edge cases in previously untouched helper scripts/tools."""
from __future__ import annotations

import collections
import importlib.util
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
NET_SH = ROOT / "MacGreeter" / "net.sh"
BATCH_SPLIT = ROOT / "shared" / "BatchSplit.js"
SOUNDS = ROOT / "hypr-macshell" / "scripts" / "macshell-make-sounds.py"
PRUNE_VOCAB = ROOT / "tools" / "shell-ai-tiny" / "prune_vocab.py"
COLAB = ROOT / "tools" / "shell-ai-tiny"


def load_module(name: str, path: pathlib.Path):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class NetStatusTest(unittest.TestCase):
    def test_disabled_radio_with_inactive_wifi_entries_reports_minus_one(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            bindir = tmp / "bin"
            bindir.mkdir()
            nmcli = bindir / "nmcli"
            nmcli.write_text(
                "#!/bin/sh\n"
                "case \"$*\" in\n"
                "  *'dev wifi'*) printf 'no:40\\n' ;;\n"
                "  *'radio wifi'*) printf 'disabled\\n' ;;\n"
                "  *'TYPE,STATE'*) printf 'ethernet:connected\\n' ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            nmcli.chmod(0o755)
            env = {"PATH": f"{bindir}:/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"}
            r = subprocess.run(["sh", str(NET_SH)], env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.splitlines(), ["-1", "eth"])


class BatchSplitValidationTest(unittest.TestCase):
    def test_rejects_garbage_prefix_and_non_array_halves(self):
        js = r"""
const fs = require("fs"), vm = require("vm");
const ctx = {};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8").replace(/^\s*\.pragma\s+library\s*/m, ""), ctx);
const cases = {
  garbagePrefix: ctx.split("garbage [1]\n[2]"),
  scalarSecond: ctx.split("[1]\n2"),
  objectSecond: ctx.split('[1]\n{"a":1}'),
  whitespaceOk: ctx.split("  [1]\n\n[2]  ")
};
process.stdout.write(JSON.stringify(cases));
"""
        r = subprocess.run(["node", "-e", js, str(BATCH_SPLIT)], capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0, r.stderr)
        import json
        got = json.loads(r.stdout)
        self.assertIsNone(got["garbagePrefix"])
        self.assertIsNone(got["scalarSecond"])
        self.assertIsNone(got["objectSecond"])
        self.assertEqual(got["whitespaceOk"], [[1], [2]])


class SoundsTempFileTest(unittest.TestCase):
    def test_force_does_not_follow_a_planted_new_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            out = pathlib.Path(td) / "sounds"
            out.mkdir()
            victim = pathlib.Path(td) / "victim"
            victim.write_bytes(b"KEEP\n")
            (out / "pop.wav.new").symlink_to(victim)
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            r = subprocess.run(
                [sys.executable, "-B", str(SOUNDS), "--force", str(out)],
                env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(victim.read_bytes(), b"KEEP\n", "the sound writer followed a planted temp symlink")
            self.assertTrue((out / "pop.wav").read_bytes().startswith(b"RIFF"))


class ColabShellInjectionTest(unittest.TestCase):
    def _run_script(self, script_name: str, prefix: str) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            work_name = "w;touch${IFS}EVIL;#"
            work = root / work_name
            tools = work / "shell-ai-tiny"
            tools.mkdir(parents=True)
            (tools / "train_colab.py").write_text(
                'SYSTEM_PROMPT = ""\n'
                "def convert_to_gguf(*args, **kwargs):\n"
                "    return {}\n",
                encoding="utf-8",
            )
            bindir = root / "bin"
            bindir.mkdir()
            for name in ("pip", "git", "cmake", "python3"):
                p = bindir / name
                p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                p.chmod(0o755)
            wrapper = root / "run_script.py"
            if script_name == "colab_phase2c_run.py":
                wrapper.write_text(
                    "import importlib.util, sys\n"
                    "spec = importlib.util.spec_from_file_location('m', sys.argv[1])\n"
                    "m = importlib.util.module_from_spec(spec)\n"
                    "spec.loader.exec_module(m)\n"
                    "raise SystemExit(m.main())\n",
                    encoding="utf-8",
                )
                env_key = "P2C_WORK"
            else:
                wrapper.write_text(
                    "import importlib.util, sys\n"
                    "spec = importlib.util.spec_from_file_location('m', sys.argv[1])\n"
                    "m = importlib.util.module_from_spec(spec)\n"
                    "spec.loader.exec_module(m)\n"
                    "m.build_soup = lambda: None\n"
                    "m.run_dpo = lambda: 'merged'\n"
                    "raise SystemExit(m.main())\n",
                    encoding="utf-8",
                )
                env_key = "P2D_WORK"
            env = {
                "PATH": f"{bindir}:/usr/bin:/bin",
                "LANG": "C",
                "LC_ALL": "C",
                "PYTHONDONTWRITEBYTECODE": "1",
                env_key: str(work),
            }
            r = subprocess.run(
                [sys.executable, "-B", str(wrapper), str(COLAB / script_name)],
                cwd=str(root), env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertFalse((root / "EVIL").exists(),
                             f"shell metacharacters in {env_key} were executed: {r.stdout}\n{r.stderr}")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_phase2c_work_path_is_not_shell_evaluated(self):
        self._run_script("colab_phase2c_run.py", "P2C")

    def test_phase2d_work_path_is_not_shell_evaluated(self):
        self._run_script("colab_phase2d_run.py", "P2D")


class PruneVocabSelectIdsTest(unittest.TestCase):
    def test_duplicate_special_ids_do_not_exceed_target_vocab_size(self):
        mod = load_module("audit_prune_vocab", PRUNE_VOCAB)
        class Tok:
            all_special_ids = [1, 1, 1]
        counts = collections.Counter({5: 100, 6: 90, 7: 80})
        selected = mod.select_ids(Tok(), counts, target=2)
        self.assertEqual(selected, [1, 5])


if __name__ == "__main__":
    unittest.main()
