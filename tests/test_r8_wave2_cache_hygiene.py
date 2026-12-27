#!/usr/bin/env python3
"""Tests for multi-level deptrace mirroring and cache hygiene."""
from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
import warnings
from pathlib import Path
from unittest import mock
from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
CHECK_CACHE = ROOT / "scripts" / "check-cache.py"
BUILD_SH = ROOT / "scripts" / "build-deptrace.sh"


def _load_cache_module():
    spec = importlib.util.spec_from_file_location("macshell_check_cache_r8", CHECK_CACHE)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _clean_env(cache_dir: Path, deptrace_lib: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for k in (
        "LD_PRELOAD",
        "MACSHELL_DEPTRACE_DIR",
        "MACSHELL_DEPTRACE_MIRROR_DIR",
        "MACSHELL_DEPTRACE_MIRROR_NESTED",
    ):
        env.pop(k, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MACSHELL_CACHE_DIR"] = str(cache_dir)
    env.pop("MACSHELL_CHECK_NOCACHE", None)
    if deptrace_lib:
        env["MACSHELL_DEPTRACE_LIB"] = deptrace_lib
    else:
        env.pop("MACSHELL_DEPTRACE_LIB", None)
    return env


_SYS_EXECVE = {"x86_64": 59, "aarch64": 221, "arm64": 221}.get(platform.machine(), 59)


def _isolated_run(cmd, *, cwd, env, timeout=20):
    timeout = timeout if STRICT_TIMING else timeout * 3
    prog = os.fspath(cmd[0])
    if "/" not in prog:
        prog = shutil.which(prog, path=env.get("PATH", os.defpath)) or prog
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            pid = os.fork()
        if pid == 0:
            try:
                os.chdir(cwd)
                devnull = os.open(os.devnull, os.O_RDONLY)
                os.dup2(devnull, 0)
                os.dup2(out_f.fileno(), 1)
                os.dup2(err_f.fileno(), 2)
                os.closerange(3, 1024)
                argv = (ctypes.c_char_p * (len(cmd) + 1))(
                    *[os.fsencode(os.fspath(a)) for a in cmd], None
                )
                env_items = [os.fsencode(f"{k}={v}") for k, v in env.items()]
                envp = (ctypes.c_char_p * (len(env_items) + 1))(*env_items, None)
                libc = ctypes.CDLL(None, use_errno=True)
                libc.syscall.restype = ctypes.c_long
                libc.syscall(ctypes.c_long(_SYS_EXECVE), os.fsencode(prog), argv, envp)
                e = ctypes.get_errno()
                os.write(2, f"isolated exec failed: {os.strerror(e)}\n".encode())
            finally:
                os._exit(127)
        deadline = time.monotonic() + timeout
        while True:
            done_pid, status = os.waitpid(pid, os.WNOHANG)
            if done_pid == pid:
                break
            if time.monotonic() >= deadline:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
                raise subprocess.TimeoutExpired(cmd, timeout)
            time.sleep(0.005)
        out_f.seek(0)
        err_f.seek(0)
        stdout = out_f.read().decode("utf-8", "replace")
        stderr = err_f.read().decode("utf-8", "replace")
        rc = os.waitstatus_to_exitcode(status)
        return subprocess.CompletedProcess(cmd, rc, stdout, stderr)


def _collect_log_lines(log_dir: Path) -> list[str]:
    lines: list[str] = []
    for lf in sorted(log_dir.glob("*.log")):
        lines.extend(lf.read_text(encoding="utf-8", errors="replace").splitlines())
    return lines


class MultiLevelMirrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not shutil.which("gcc"):
            raise unittest.SkipTest("gcc not installed")
        cls._td = tempfile.TemporaryDirectory(prefix="macshell-r8-shim-")
        cache_dir = Path(cls._td.name) / "cache"
        r = subprocess.run(
            ["bash", str(BUILD_SH)],
            cwd=str(ROOT),
            env=_clean_env(cache_dir),
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        cls.so = r.stdout.strip()
        assert cls.so and os.path.isfile(cls.so)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._td.cleanup()

    def _run_chain(self, script: str, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
        r = _isolated_run(
            ["sh", "-c", script],
            cwd=str(cwd),
            env=env,
            timeout=20,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_two_level_mirroring(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-m2-") as td:
            tdp = Path(td)
            l0, l1, m0 = tdp / "l0", tdp / "l1", tdp / "m0"
            for d in (l0, l1, m0):
                d.mkdir()
            data = tdp / "x.txt"
            data.write_text("x-v1\n", encoding="utf-8")
            env = _clean_env(tdp / "unused", self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(l0)
            env["MACSHELL_DEPTRACE_MIRROR_DIR"] = str(m0)
            env["MACSHELL_DEPTRACE_MIRROR_NESTED"] = "1"
            script = f"MACSHELL_DEPTRACE_DIR={l1} sh -c 'cat {data}'"
            self._run_chain(script, env, tdp)
            expected = {f"R {data}", f"R {os.path.realpath(data)}"}
            for d in (l0, l1, m0):
                lines = set(_collect_log_lines(d))
                self.assertTrue(lines & expected, f"missing read in {d}: {sorted(lines)}")
                self.assertFalse(any(ln.startswith("E nested-deptrace") for ln in lines), lines)

    def test_three_level_mirroring(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-m3-") as td:
            tdp = Path(td)
            l0, l1, l2, m0 = tdp / "l0", tdp / "l1", tdp / "l2", tdp / "m0"
            for d in (l0, l1, l2, m0):
                d.mkdir()
            data = tdp / "y.txt"
            data.write_text("y-v1\n", encoding="utf-8")
            env = _clean_env(tdp / "unused", self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(l0)
            env["MACSHELL_DEPTRACE_MIRROR_DIR"] = str(m0)
            env["MACSHELL_DEPTRACE_MIRROR_NESTED"] = "1"
            script = (
                f"MACSHELL_DEPTRACE_DIR={l1} sh -c "
                f"'MACSHELL_DEPTRACE_DIR={l2} sh -c \"cat {data}\"'"
            )
            self._run_chain(script, env, tdp)
            expected = {f"R {data}", f"R {os.path.realpath(data)}"}
            for d in (l0, l1, l2, m0):
                lines = set(_collect_log_lines(d))
                self.assertTrue(lines & expected, f"missing read in {d}: {sorted(lines)}")
                self.assertFalse(any(ln.startswith("E nested-deptrace") for ln in lines), lines)

    def test_nested_overflow_without_opt_in_notifies_all_mirrors(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-m5-") as td:
            tdp = Path(td)
            l0, l1 = tdp / "l0", tdp / "l1"
            l0.mkdir()
            l1.mkdir()
            mirrors = [tdp / f"m{i}" for i in range(5)]
            for d in mirrors:
                d.mkdir()
            env = _clean_env(tdp / "unused", self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(l0)
            env["MACSHELL_DEPTRACE_MIRROR_DIR"] = ":".join(str(d) for d in mirrors)
            script = f"MACSHELL_DEPTRACE_DIR={l1} sh -c 'true'"
            self._run_chain(script, env, tdp)
            self.assertTrue(any(ln == "E nested-deptrace" for ln in _collect_log_lines(l0)))
            for d in mirrors[:4]:
                lines = _collect_log_lines(d)
                self.assertTrue(
                    any(ln == "E nested-deptrace" for ln in lines),
                    f"overflow E missing in mirror {d}: {lines}",
                )

    def test_mirror_overflow_after_trace_only_not_dedup_suppressed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-mdedup-") as td:
            tdp = Path(td)
            l0, l1, l2 = tdp / "l0", tdp / "l1", tdp / "l2"
            for d in (l0, l1, l2):
                d.mkdir()
            mirrors = [tdp / f"m{i}" for i in range(4)]
            for d in mirrors:
                d.mkdir()
            env = _clean_env(tdp / "unused", self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(l0)
            env["MACSHELL_DEPTRACE_MIRROR_DIR"] = ":".join(str(d) for d in mirrors)
            script = (
                f"MACSHELL_DEPTRACE_DIR={l1} sh -c 'true'\n"
                f"MACSHELL_DEPTRACE_DIR={l2} MACSHELL_DEPTRACE_MIRROR_NESTED=1 sh -c 'true'"
            )
            self._run_chain(script, env, tdp)
            for d in [l0, *mirrors]:
                lines = _collect_log_lines(d)
                self.assertTrue(
                    any(ln == "E nested-deptrace" for ln in lines),
                    f"mirror_all E suppressed or missing in {d}: {lines}",
                )

    def test_non_nested_child_merges_existing_and_parent_mirrors(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-mmerge-") as td:
            tdp = Path(td)
            l0, m0, m1 = tdp / "l0", tdp / "m0", tdp / "m1"
            for d in (l0, m0, m1):
                d.mkdir()
            data = tdp / "x.txt"
            data.write_text("x-v1\n", encoding="utf-8")
            env = _clean_env(tdp / "unused", self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(l0)
            env["MACSHELL_DEPTRACE_MIRROR_DIR"] = str(m0)
            script = f"MACSHELL_DEPTRACE_MIRROR_DIR=:{m1} sh -c 'cat {data}'"
            self._run_chain(script, env, tdp)
            expected = {f"R {data}", f"R {os.path.realpath(data)}"}
            for d in (l0, m0, m1):
                lines = set(_collect_log_lines(d))
                self.assertTrue(lines & expected, f"missing read in {d}: {sorted(lines)}")

    def test_non_nested_mirror_merge_overflow_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-mov-") as td:
            tdp = Path(td)
            l0 = tdp / "l0"
            l0.mkdir()
            mirrors = [tdp / f"m{i}" for i in range(4)]
            for d in mirrors:
                d.mkdir()
            extra = tdp / "mx"
            extra.mkdir()
            env = _clean_env(tdp / "unused", self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(l0)
            env["MACSHELL_DEPTRACE_MIRROR_DIR"] = ":".join(str(d) for d in mirrors)
            script = f"MACSHELL_DEPTRACE_MIRROR_DIR={extra} sh -c 'true'"
            self._run_chain(script, env, tdp)
            for d in [l0, *mirrors]:
                lines = _collect_log_lines(d)
                self.assertTrue(
                    any(ln == "E nested-deptrace" for ln in lines),
                    f"merge overflow E missing in {d}: {lines}",
                )

    def test_overflow_above_four_mirrors_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-m4-") as td:
            tdp = Path(td)
            l0, l1 = tdp / "l0", tdp / "l1"
            l0.mkdir()
            l1.mkdir()
            mirrors = [tdp / f"m{i}" for i in range(4)]
            for d in mirrors:
                d.mkdir()
            data = tdp / "z.txt"
            data.write_text("z-v1\n", encoding="utf-8")
            env = _clean_env(tdp / "unused", self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(l0)
            env["MACSHELL_DEPTRACE_MIRROR_NESTED"] = "1"
            mirror_val = ":".join(str(d) for d in mirrors)
            script = (
                f"MACSHELL_DEPTRACE_DIR={l1} "
                f"MACSHELL_DEPTRACE_MIRROR_DIR={mirror_val} sh -c 'cat {data}'"
            )
            self._run_chain(script, env, tdp)
            lines = _collect_log_lines(l0)
            self.assertTrue(
                any(ln == "E nested-deptrace" for ln in lines),
                f"expected fail-closed E nested-deptrace in {lines}",
            )


class CheckCacheMultiLevelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not shutil.which("gcc"):
            raise unittest.SkipTest("gcc not installed")
        cls._td = tempfile.TemporaryDirectory(prefix="macshell-r8-cc-")
        cache_dir = Path(cls._td.name) / "shim-cache"
        r = subprocess.run(
            ["bash", str(BUILD_SH)],
            cwd=str(ROOT),
            env=_clean_env(cache_dir),
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        cls.so = r.stdout.strip()
        assert cls.so and os.path.isfile(cls.so)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._td.cleanup()

    def _run_py(self, repo: Path, cache: Path, job_id: str, pattern: str, timeout: int = 60):
        env = _clean_env(cache, self.so)
        cmd = [
            sys.executable, "-B", str(CHECK_CACHE), "run-py",
            "--repo", str(repo),
            "--job-id", job_id,
            "--cache-policy", "auto",
            "--", "discover", "-s", "tests", "-p", pattern, "-v",
        ]
        return _isolated_run(cmd, cwd=str(repo), env=env, timeout=timeout)

    def _load_single_entry(self, cache: Path) -> dict:
        files = sorted((cache / "results-v1").glob("*.json"))
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text(encoding="utf-8"))

    def test_nested_child_mirrors_logs_without_dot_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-pym-") as td:
            tdp = Path(td)
            repo = tdp / "repo"
            cache = tdp / "cache"
            nested_trace = tdp / "nested_trace"
            nested_trace.mkdir()
            (repo / "tests").mkdir(parents=True)
            (repo / "x").write_text("x-v1\n", encoding="utf-8")
            (repo / "tests" / "test_nested_child.py").write_text(
                "import os, subprocess, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_read(self):\n"
                "        env = dict(os.environ)\n"
                f"        env['MACSHELL_DEPTRACE_DIR'] = {str(nested_trace)!r}\n"
                "        env.pop('MACSHELL_DEPTRACE_MIRROR_DIR', None)\n"
                "        r = subprocess.run(['sh', '-c', 'cat x'], env=env, capture_output=True, text=True, check=True)\n"
                "        self.assertEqual(r.stdout.strip(), 'x-v1')\n",
                encoding="utf-8",
            )
            r = self._run_py(repo, cache, "py-test_nested_child.py", "test_nested_child.py")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            entry = self._load_single_entry(cache)
            self.assertTrue(entry.get("deptrace_used"))
            self.assertNotIn(".", entry.get("tree_roots") or [])
            self.assertIn("x", entry.get("repo_files") or {})
            lines = _collect_log_lines(nested_trace)
            self.assertTrue(
                any(ln in (f"R {repo / 'x'}", f"R {os.path.realpath(repo / 'x')}") for ln in lines),
                f"child logs missing from nested trace: {lines}",
            )
            self.assertFalse(any(ln == "E nested-deptrace" for ln in lines), lines)

    def test_nested_mirror_overflow_marks_outer_incomplete(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-pyov-") as td:
            tdp = Path(td)
            repo = tdp / "repo"
            cache = tdp / "cache"
            (repo / "tests").mkdir(parents=True)
            (repo / "tests" / "test_overflow.py").write_text(
                "import os, subprocess, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_spawn(self):\n"
                "        env = dict(os.environ)\n"
                "        env['MACSHELL_DEPTRACE_DIR'] = '/tmp/macshell-nested-fake-trace'\n"
                "        env['MACSHELL_DEPTRACE_MIRROR_DIR'] = ':'.join(f'/tmp/macshell-m{i}' for i in range(4))\n"
                "        subprocess.run(['true'], env=env, capture_output=True, check=True)\n",
                encoding="utf-8",
            )
            r = self._run_py(repo, cache, "py-test_overflow.py", "test_overflow.py")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            entry = self._load_single_entry(cache)
            self.assertIn(".", entry.get("tree_roots") or [])
            self.assertIn("nested-deptrace", entry.get("deptrace_force_dot_reasons") or [])

    def test_nested_without_mirror_nested_opt_in_stays_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-pyguard-") as td:
            tdp = Path(td)
            repo = tdp / "repo"
            cache = tdp / "cache"
            prev_outer = tdp / "prev_outer"
            prev_outer.mkdir()
            nested_trace = tdp / "nested_trace"
            nested_trace.mkdir()
            (repo / "tests").mkdir(parents=True)
            (repo / "tests" / "test_guard.py").write_text(
                "import os, subprocess, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_spawn(self):\n"
                "        env = dict(os.environ)\n"
                f"        env['MACSHELL_DEPTRACE_DIR'] = {str(nested_trace)!r}\n"
                "        subprocess.run(['true'], env=env, capture_output=True, check=True)\n",
                encoding="utf-8",
            )
            env = _clean_env(cache, self.so)
            env["MACSHELL_DEPTRACE_DIR"] = str(prev_outer)
            cmd = [
                sys.executable, "-B", str(CHECK_CACHE), "run-py",
                "--repo", str(repo),
                "--job-id", "py-test_guard.py",
                "--cache-policy", "auto",
                "--", "discover", "-s", "tests", "-p", "test_guard.py", "-v",
            ]
            r = _isolated_run(cmd, cwd=str(repo), env=env, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            entry = self._load_single_entry(cache)
            self.assertIn(".", entry.get("tree_roots") or [])
            self.assertIn("nested-deptrace", entry.get("deptrace_force_dot_reasons") or [])

    def test_py_test_r4_wave2_deptrace_under_check_cache_has_no_dot_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-nodot-") as td:
            tdp = Path(td)
            repo = tdp / "repo"
            cache = tdp / "cache"
            shutil.copytree(ROOT / "scripts", repo / "scripts")
            (repo / "tests").mkdir(parents=True)
            for src in sorted((ROOT / "tests").glob("test_*.mjs")):
                shutil.copy2(src, repo / "tests" / src.name)
            shutil.copy2(ROOT / "tests" / "test_r4_wave2_deptrace.py", repo / "tests" / "test_r4_wave2_deptrace.py")
            env = _clean_env(cache, self.so)
            cmd = [
                sys.executable, "-B", str(repo / "scripts" / "check-cache.py"), "run-py",
                "--repo", str(repo),
                "--job-id", "py-test_r4_wave2_deptrace.py",
                "--cache-policy", "auto",
                "--", "discover", "-s", "tests", "-p", "test_r4_wave2_deptrace.py", "-v",
            ]
            r = _isolated_run(cmd, cwd=str(repo), env=env, timeout=180)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            entry = self._load_single_entry(cache)
            self.assertTrue(entry.get("deptrace_used"))
            roots = entry.get("tree_roots") or []
            self.assertNotEqual(roots, ["."], f"unexpected dot root: {entry.get('deptrace_force_dot_reasons')}")
            self.assertNotIn(".", roots, f"unexpected dot root: {entry.get('dot_root_reasons')}")
            self.assertFalse(entry.get("deptrace_force_dot_reasons"), entry.get("deptrace_force_dot_reasons"))


class CacheHygieneTests(unittest.TestCase):
    def test_ephemeral_tmp_stat_not_persisted_but_missing_probe_is(self) -> None:
        cc = _load_cache_module()
        with tempfile.TemporaryDirectory(prefix="macshell-r8-stat-") as td:
            base = Path(td)
            repo = base / "repo"
            repo.mkdir()
            job_tmp = base / "tmp"
            job_tmp.mkdir()
            fd, ephemeral = tempfile.mkstemp(prefix="macshell-r8-ephem-", dir="/tmp")
            os.close(fd)
            missing = f"/tmp/macshell-r8-missing-{os.getpid()}-{uuid.uuid4().hex}"
            try:
                sig_at_call = cc.stat_dep_sig(ephemeral)
                self.assertTrue(sig_at_call.get("exists"))
                os.unlink(ephemeral)
                sig_missing = cc.stat_dep_sig(missing)
                self.assertFalse(sig_missing.get("exists"))
                with mock.patch.dict(os.environ, {
                    "TMPDIR": str(job_tmp),
                    "MACSHELL_CACHE_DIR": str(base / "cache"),
                }):
                    deps = cc.finalize_dependencies(
                        repo, set(), set(), [],
                        cache_policy="auto",
                        raw_stat_deps={ephemeral: sig_at_call, missing: sig_missing},
                    )
            finally:
                if os.path.exists(ephemeral):
                    os.unlink(ephemeral)
            ext = deps.get("external_stat_deps") or {}
            self.assertNotIn(ephemeral, ext)
            self.assertIn(missing, ext)
            self.assertEqual(ext[missing], sig_missing)

    def test_result_entry_history_roundtrip_legacy_and_size_reduction(self) -> None:
        cc = _load_cache_module()
        with tempfile.TemporaryDirectory(prefix="macshell-r8-json-") as td:
            tdp = Path(td)
            e1 = {
                "version": cc.CACHE_VERSION,
                "job_id": "py-test_json.py",
                "kind": "python",
                "cmd": ["discover", "-s", "tests", "-p", "test_json.py", "-v"],
                "stdout_stderr": "A" * 20000,
                "repo_files": {"x": "h1"},
            }
            e2 = {
                **e1,
                "stdout_stderr": "B" * 20000,
                "repo_files": {"x": "h2"},
            }
            cpath = tdp / "entry.json"
            cc.write_result_entry(cpath, e1)
            data = json.loads(cpath.read_text(encoding="utf-8"))
            self.assertNotIn("entries", data)
            self.assertEqual(data.get("history"), [])
            self.assertEqual(cc.load_cache_entries(cpath), [e1])

            cc.write_result_entry(cpath, e2)
            data = json.loads(cpath.read_text(encoding="utf-8"))
            self.assertNotIn("entries", data)
            self.assertEqual(len(data.get("history") or []), 1)
            entries = cc.load_cache_entries(cpath)
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0]["repo_files"], {"x": "h2"})
            self.assertEqual(entries[1]["repo_files"], {"x": "h1"})
            self.assertEqual(entries[0]["stdout_stderr"], "B" * 20000)
            self.assertEqual(entries[1]["stdout_stderr"], "A" * 20000)

            legacy = tdp / "legacy.json"
            legacy.write_text(json.dumps({**e2, "entries": [e2, e1]}), encoding="utf-8")
            lentries = cc.load_cache_entries(legacy)
            self.assertEqual(len(lentries), 2)
            self.assertEqual(lentries[0]["stdout_stderr"], "B" * 20000)
            self.assertEqual(lentries[1]["stdout_stderr"], "A" * 20000)
            self.assertNotIn("entries", lentries[0])

            single = tdp / "single.json"
            single.write_text(json.dumps(e1), encoding="utf-8")
            self.assertEqual(cc.load_cache_entries(single), [e1])

            old_payload = {**e1, "entries": [e1]}
            old_size = len(json.dumps(old_payload, sort_keys=True, separators=(",", ":")))
            new_path = tdp / "new.json"
            cc.write_result_entry(new_path, e1)
            new_size = new_path.stat().st_size
            self.assertLess(new_size, old_size * 0.6, f"expected ~45% smaller: old={old_size} new={new_size}")


if __name__ == "__main__":
    unittest.main()
