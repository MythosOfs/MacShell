"""Regression tests for helper script hardening in scripts/ (outside check.sh/install.sh)."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BUILD_LIBTRANSCRIBE = ROOT / "scripts" / "build-libtranscribe.sh"
BUILD_VEC_ACCEL = ROOT / "scripts" / "build-vec-accel.sh"
BENCH = ROOT / "scripts" / "bench-macshell.sh"
MEASURE = ROOT / "scripts" / "gate" / "measure.sh"
TRIGGER = ROOT / "scripts" / "rendered-scroll-trigger.py"


def write_exe(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def load_trigger_module():
    spec = importlib.util.spec_from_file_location("scripts_hardening_trigger", TRIGGER)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class BuildLibtranscribeLeakTests(unittest.TestCase):
    def test_lock_failure_leaves_no_temp_dirs(self):
        with tempfile.TemporaryDirectory(prefix="msh-libtr-") as td:
            t = Path(td)
            src = t / "src"
            src.mkdir()
            (src / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.16)\n", encoding="utf-8")
            prefix = t / "prefix"
            tmp = t / "tmp"
            tmp.mkdir()
            fakebin = t / "bin"
            fakebin.mkdir()
            write_exe(fakebin / "cmake", "#!/bin/sh\nexit 0\n")
            lock = tmp / "macshell-libtranscribe-build.lock"
            lock.symlink_to("/dev/null")
            env = dict(os.environ, TMPDIR=str(tmp), PATH=f"{fakebin}:/usr/bin:/bin")
            r = subprocess.run(
                ["bash", str(BUILD_LIBTRANSCRIBE), "--src", str(src), "--prefix", str(prefix)],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
            self.assertEqual([p for p in tmp.glob("macshell-libtranscribe-build.*") if p.is_dir()], [])
            self.assertEqual(list(prefix.glob(".libtranscribe-stage.*")), [])


class BuildVecAccelLddTests(unittest.TestCase):
    def test_ldd_failure_blocks_install(self):
        with tempfile.TemporaryDirectory(prefix="msh-vec-") as td:
            t = Path(td)
            prefix = t / "prefix"
            fakebin = t / "bin"
            fakebin.mkdir()
            for d in (t / "tmp", t / "run"):
                d.mkdir()
            write_exe(fakebin / "ldd", "#!/bin/sh\necho 'ldd: cannot read' >&2\nexit 1\n")
            env = dict(
                os.environ,
                TMPDIR=str(t / "tmp"),
                XDG_RUNTIME_DIR=str(t / "run"),
                PATH=f"{fakebin}:/usr/bin:/bin",
            )
            cc = shutil.which("gcc") or shutil.which("cc")
            self.assertIsNotNone(cc, "need a C compiler for the vec_accel build")
            r = subprocess.run(
                [
                    "bash",
                    str(BUILD_VEC_ACCEL),
                    "--prefix",
                    str(prefix),
                    "--src",
                    str(ROOT / "MacShell" / "assets" / "vec_accel.c"),
                    "--cc",
                    str(cc),
                    "--march",
                    "native",
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
            self.assertFalse((prefix / "libvec_accel.so").exists())


class BenchMacshellArgumentTests(unittest.TestCase):
    def run_bench(self, *args: str, timeout: float = 5):
        return subprocess.run(
            ["bash", str(BENCH), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def test_missing_option_value_exits_2_instead_of_hanging(self):
        r = self.run_bench("--no-live", "--seconds", timeout=3)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("needs a value", r.stderr)

    def test_invalid_seconds_rejected_without_traceback(self):
        for value in ("0", "-1", "abc"):
            with self.subTest(value=value):
                r = self.run_bench("--no-live", "--seconds", value, timeout=10)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_non_numeric_pid_rejected(self):
        r = self.run_bench("--no-live", "--pid", "12x", timeout=5)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("--pid", r.stderr)

    def test_static_metrics_still_work(self):
        with tempfile.TemporaryDirectory(prefix="msh-bench-") as td:
            out = Path(td) / "bench.json"
            r = self.run_bench("--no-live", "--seconds", "1", "--json", str(out), timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            doc = json.loads(out.read_text(encoding="utf-8"))
            self.assertIn("static", doc)
            self.assertGreater(doc["static"]["files"], 0)


class RenderedScrollTriggerRobustnessTests(unittest.TestCase):
    def _init_repo(self, tmp: Path) -> Path:
        def git(*args: str) -> None:
            subprocess.run(["git", *args], cwd=tmp, check=True, capture_output=True, text=True)

        git("init", "-b", "main")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")
        (tmp / "MacShell").mkdir()
        (tmp / "MacShell" / "Widget.qml").write_text('Item { text: "ok" }\n', encoding="utf-8")
        (tmp / "MacShell" / "SettingsWindow.qml").write_text("Item { id: prefs }\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "init")
        return tmp

    def test_non_utf8_qml_diff_does_not_crash(self):
        mod = load_trigger_module()
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(Path(td))
            (repo / "MacShell" / "Widget.qml").write_bytes(b'Item { text: "caf\xe9" }\n')
            reason = mod.detect_trigger_reason(repo)
            self.assertIsNone(reason)

    def test_git_timeout_and_missing_git_are_fail_safe(self):
        mod = load_trigger_module()
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(Path(td))
            with mock.patch.object(mod.subprocess, "run", side_effect=subprocess.TimeoutExpired(["git"], 30)):
                reason = mod.detect_trigger_reason(repo)
            self.assertIsNotNone(reason)
            self.assertIn("fail-safe", reason)
            with mock.patch.object(mod.subprocess, "run", side_effect=FileNotFoundError("git")):
                reason = mod.detect_trigger_reason(repo)
            self.assertIsNotNone(reason)
            self.assertIn("fail-safe", reason)


class MeasureShSignalCleanupTests(unittest.TestCase):
    def test_sigterm_reaps_running_backend_child(self):
        with tempfile.TemporaryDirectory(prefix="msh-measure ") as td:
            t = Path(td)
            out = t / "out"
            base = t / "base"
            fakebin = t / "bin"
            fakebin.mkdir()
            pidfile = t / "backend.pid"
            write_exe(
                fakebin / "python3",
                '#!/bin/sh\n'
                'case " $* " in\n'
                '  *backend.py*) echo $$ > "$FAKE_PIDFILE"; exec sleep 60 ;;\n'
                'esac\n'
                'exit 0\n',
            )
            env = dict(os.environ, PATH=f"{fakebin}:/usr/bin:/bin", FAKE_PIDFILE=str(pidfile))
            proc = subprocess.Popen(
                ["bash", str(MEASURE), str(out), str(base), "main"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            child_pid = None
            try:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not pidfile.exists():
                    if proc.poll() is not None:
                        break
                    time.sleep(0.02)
                self.assertTrue(pidfile.exists(), "fake backend child never started")
                child_pid = int(pidfile.read_text(encoding="utf-8").strip())
                proc.terminate()
                rc = proc.wait(timeout=5)
                self.assertEqual(rc, 143)
                deadline = time.monotonic() + 2.0
                alive = True
                while time.monotonic() < deadline:
                    try:
                        os.kill(child_pid, 0)
                    except ProcessLookupError:
                        alive = False
                        break
                    time.sleep(0.02)
                self.assertFalse(alive, f"backend child {child_pid} survived SIGTERM cleanup")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if child_pid is not None:
                    try:
                        os.kill(child_pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass


if __name__ == "__main__":
    unittest.main()
