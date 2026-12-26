"""R5-Wave 8 regression tests for native contrib code (termglass plugin + macshell-genie)."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
MAIN_CPP = ROOT / "contrib" / "hypr-terminal-glass" / "src" / "main.cpp"
GENIE = ROOT / "contrib" / "genie" / "macshell-genie"


def _extract_glsl(main_src: str) -> str:
    m = re.search(r'const char\* FS = R"\((.*?)\)";', main_src, re.S)
    if not m:
        raise AssertionError("fragment shader FS not found")
    return m.group(1)


def _balanced(text: str) -> bool:
    stack = []
    pairs = {")": "(", "}": "{", "]": "["}
    for ch in text:
        if ch in "({[":
            stack.append(ch)
        elif ch in ")}]":
            if not stack or stack.pop() != pairs[ch]:
                return False
    return not stack


class TermglassWave8Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = MAIN_CPP.read_text()

    def test_rim_shader_single_shared_16_tap_loop(self):
        fs = _extract_glsl(self.src)
        self.assertTrue(_balanced(fs), "fragment shader delimiters unbalanced")
        self.assertIn("abs(uDisp) < 1e-4", fs)
        self.assertIn("const int TAPS = 16;", fs)
        # Shared loop computes trigonometry/rotation/offset once for all channels.
        self.assertRegex(fs, r"for\s*\(int i = 0; i < TAPS; \+\+i\)\s*\{[\s\S]*?cos\(a\)[\s\S]*?sin\(a\)")
        self.assertIn("acc.r += tap(", fs)
        self.assertIn("acc.g += tap(", fs)
        self.assertIn("acc.b += tap(", fs)
        # No three independent blurred() calls in the rim path anymore.
        self.assertNotIn("blurred(fp + disp", fs)
        self.assertEqual(fs.count("blurred("), 2, "only definition + mode-0 frost call may use blurred()")
        validator = shutil.which("glslangValidator")
        if validator:
            with tempfile.TemporaryDirectory() as td:
                frag = Path(td) / "fs.frag"
                frag.write_text(fs)
                r = subprocess.run([validator, "-S", "frag", str(frag)],
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, f"shader syntax invalid:\n{r.stdout}\n{r.stderr}")

    def test_ensure_prog_deletes_compiled_shader_on_partial_failure(self):
        m = re.search(r"bool ensureProg\(\)\s*\{(.*?)\n\}", self.src, re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        fail = re.search(r"if \(!v \|\| !f\)\s*\{(.*?)\}", body, re.S)
        self.assertIsNotNone(fail, "partial shader failure block must delete compiled shaders")
        block = fail.group(1)
        self.assertIn("glDeleteShader(v)", block)
        self.assertIn("glDeleteShader(f)", block)
        self.assertLess(block.index("glDeleteShader(v)"), block.index("return false"))

    def test_snap_draw_saves_active_texture_and_reads_unit0_binding(self):
        m = re.search(r"class CSnapElement.*?(?=class CRingElement)", self.src, re.S)
        self.assertIsNotNone(m)
        cls = m.group(0)
        save = cls.index("glGetIntegerv(GL_ACTIVE_TEXTURE")
        switch = cls.index("glActiveTexture(GL_TEXTURE0)", save)
        read = cls.index("glGetIntegerv(GL_TEXTURE_BINDING_2D", switch)
        restore = cls.index("glActiveTexture(actTex)", read)
        self.assertLess(save, switch)
        self.assertLess(switch, read)
        self.assertLess(read, restore)

    def test_config_reload_reconciles_and_detaches_nonmatching_windows(self):
        m = re.search(r"void reconcileAll\(\)\s*\{(.*?)\n\}", self.src, re.S)
        self.assertIsNotNone(m, "reconcileAll() missing")
        body = m.group(1)
        self.assertIn("if (!matches(w)) collectDecos(w, toRemove);", body)
        self.assertIn("removeDecos(toRemove);", body)
        helpers = self.src[self.src.index("void collectDecos("):self.src.index("void attach(")]
        for needed in ("TermGlassSnap", "TermGlassRing", "HyprlandAPI::removeWindowDecoration"):
            self.assertIn(needed, helpers)
        reload_start = self.src.index("g_lReload  =")
        reload_end = self.src.index("HyprlandAPI::reloadConfig()", reload_start)
        reload_block = self.src[reload_start:reload_end]
        self.assertIn("reconcileAll();", reload_block)
        self.assertIn("attachAll();", reload_block)


class GenieWave8Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = GENIE.read_text()

    def _stub_env(self, td: Path, active="{}", clients="[]"):
        bin_dir = td / "bin"
        bin_dir.mkdir()
        rt_dir = td / "runtime"
        rt_dir.mkdir(mode=0o700)
        log_file = td / "hyprctl.log"
        stub = bin_dir / "hyprctl"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "args = sys.argv[1:]\n"
            f"open({str(log_file)!r}, 'a').write(json.dumps(args) + '\\n')\n"
            f"if args == ['-j', 'clients']:\n    print({clients!r})\n"
            f"elif args == ['-j', 'activewindow']:\n    print({active!r})\n"
            "elif args[:2] == ['hyprglass', 'minimize']:\n    print('ok')\n"
            "elif args[:2] == ['hyprglass', 'restore']:\n    print('ok')\n"
            "elif args and args[0] == 'dispatch':\n    print('ok')\n"
        )
        stub.chmod(0o755)
        env = dict(os.environ)
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
        env["XDG_RUNTIME_DIR"] = str(rt_dir)
        env.pop("XDG_STATE_HOME", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return rt_dir, log_file, env

    def test_shorter_lock_hold_and_sleep_outside_lock(self):
        with tempfile.TemporaryDirectory() as td:
            rt_dir, log_file, env = self._stub_env(
                Path(td),
                active=json.dumps({"address": "0xabc", "at": [10, 20], "monitor": None, "class": "kitty"}),
                clients=json.dumps([{"address": "0xabc", "workspace": {"name": "special:minimized"}}]),
            )
            proc = subprocess.Popen([sys.executable, "-B", str(GENIE), "min"], env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            state = rt_dir / "macshell-genie.json"
            deadline = time.monotonic() + (5.0 if STRICT_TIMING else 20.0)
            while time.monotonic() < deadline:
                try:
                    if json.loads(state.read_text()).get("0xabc") == [10, 20]:
                        break
                except (OSError, ValueError):
                    pass
                time.sleep(0.005)
            else:
                proc.kill()
                self.fail("genie min did not persist state in time")

            lock_path = state.with_suffix(".lock")
            probe = (
                "import fcntl, sys, time\n"
                "t = time.monotonic()\n"
                "f = open(sys.argv[1], 'a')\n"
                "fcntl.flock(f, fcntl.LOCK_EX)\n"
                "print(f'{time.monotonic() - t:.6f}')\n"
            )
            r = subprocess.run([sys.executable, "-B", "-I", "-c", probe, str(lock_path)],
                               capture_output=True, text=True, timeout=5)
            self.assertEqual(r.returncode, 0, r.stderr)
            waited = float(r.stdout.strip())
            self.assertLess(waited, 0.9, f"lock was held during animation sleep: {waited:.3f}s")
            if STRICT_TIMING:
                self.assertLess(waited, 0.100)
            self.assertIsNone(proc.poll(), "genie should still be sleeping after releasing the lock")
            out, err = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 0, err)
            calls = [json.loads(ln) for ln in log_file.read_text().splitlines()]
            self.assertTrue(any(c[0] == "dispatch" and "window.move" in c[1] for c in calls), calls)

    def test_runtime_dir_created_0700_and_state_home_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            rt_dir, _log, env = self._stub_env(td)
            new_rt = td / "nested" / "runtime-new"
            env["XDG_RUNTIME_DIR"] = str(new_rt)
            r = subprocess.run([sys.executable, "-B", str(GENIE), "min"], env=env,
                               capture_output=True, text=True, timeout=5)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(new_rt.is_dir())
            self.assertEqual(stat.S_IMODE(new_rt.stat().st_mode), 0o700)

            # Without XDG_RUNTIME_DIR, XDG_STATE_HOME is the fallback and is created private.
            state_home = td / "state-home"
            env.pop("XDG_RUNTIME_DIR", None)
            env["XDG_STATE_HOME"] = str(state_home)
            r = subprocess.run([sys.executable, "-B", str(GENIE), "min"], env=env,
                               capture_output=True, text=True, timeout=5)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((state_home / "macshell-genie.json").is_file())
            self.assertEqual(stat.S_IMODE(state_home.stat().st_mode), 0o700)

    def test_source_invariants_for_lock_tempfile_and_fallback(self):
        self.assertIn("XDG_STATE_HOME", self.src)
        self.assertIn("mode=0o700, parents=True, exist_ok=True", self.src)
        self.assertIn("NamedTemporaryFile", self.src)
        self.assertIn("fcntl.flock", self.src)
        main_body = self.src[self.src.index("def main(args)"):]
        lock_idx = main_body.index("with state_lock():")
        block_end = main_body.index("\n    if minimized:", lock_idx)
        sleep_idx = main_body.index("time.sleep(", lock_idx)
        self.assertGreater(sleep_idx, block_end, "time.sleep must run outside the state lock block")
        self.assertLess(lock_idx, block_end)
        self.assertIn("park_minimized(minimized)", main_body[block_end:])
        # Final parking re-acquires the lock only briefly and re-checks state.
        park_body = self.src[self.src.index("def park_minimized"):self.src.index("def restore")]
        self.assertIn("with state_lock():", park_body)
        self.assertIn("addr not in load()", park_body)


if __name__ == "__main__":
    unittest.main()
