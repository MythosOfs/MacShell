"""Hard regression tests for R4-Wave 1: scripts/check-cache.py soundness & libdeptrace.so hook.

Covers:
  1. R4-BUG-001: Wrapper unwrapping (setsid, nice, ionice, flock, dbus-run-session,
     command, stdbuf, chrt, taskset, xargs, lua -e, sh -s, unknown wrappers)
  2. R4-BUG-002: In-process shutil.which / os.stat / os.lstat / os.path.exists /
     isfile / isdir / lexists S-dependency tracking (including negative PATH candidates)
  3. R4-BUG-003: Git worktree HEAD tracking (.git file + symbolic ref + empty commits)
  4. R4-BUG-004: env_fingerprint invalidation on XDG_CONFIG_HOME / HOME / XDG_DATA_HOME /
     XDG_STATE_HOME / QT_* without breaking hits on isolated XDG_CACHE_HOME / TMPDIR
  5. R4-Wave 2 hook: MACSHELL_DEPTRACE_DIR log parser (R/L/S/X/E, listing vs content,
     static ELF fallback vs known system leaf, malformed log fallback) & racy-clean stat cache
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
CACHE_SCRIPT = ROOT / "scripts" / "check-cache.py"


def _load_cache_module():
    spec = importlib.util.spec_from_file_location("macshell_check_cache_r4", CACHE_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_fake_repo(base: Path) -> Path:
    repo = base / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "data").mkdir(parents=True)
    return repo


def _run_py(
    repo: Path,
    cache_dir: Path,
    job_id: str,
    unittest_args: list[str],
    *,
    nocache: bool = False,
    hit_marker: Path | None = None,
    extra_env: dict[str, str] | None = None,
    unset_env: tuple[str, ...] = (),
    run_args: tuple[str, ...] = (),
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["MACSHELL_CACHE_DIR"] = str(cache_dir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("MACSHELL_DEPTRACE_LIB", None)
    env.pop("MACSHELL_DEPTRACE_DIR", None)
    if nocache:
        env["MACSHELL_CHECK_NOCACHE"] = "1"
    else:
        env.pop("MACSHELL_CHECK_NOCACHE", None)
    for k in unset_env:
        env.pop(k, None)
    if extra_env:
        for k, v in extra_env.items():
            env[k] = v
    cmd = [
        sys.executable, "-B", str(CACHE_SCRIPT), "run-py",
        "--repo", str(repo),
        "--job-id", job_id,
        *run_args,
    ]
    if hit_marker is not None:
        cmd.extend(["--hit-marker", str(hit_marker)])
    cmd.append("--")
    cmd.extend(unittest_args)
    return subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, timeout=30)


def _qml_isolation_roots() -> list[str]:
    check_text = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")
    m = re.search(r'^QML_ISOLATION_TREE_ROOTS="([^"]*)"', check_text, re.M)
    assert m is not None, "QML_ISOLATION_TREE_ROOTS must be declared in scripts/check.sh"
    return [r for r in m.group(1).split(",") if r]


def _write_minimal_elf64(path: Path, *, with_interp: bool) -> None:
    """Write a minimal valid ELF64 header + single program header (PT_INTERP or PT_LOAD)."""
    # ELF64 header: 64 bytes; program header table starts at offset 64; 1 entry of 56 bytes
    e_ident = b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\x00" * 8
    ehdr = e_ident + struct.pack("<HHIQQQIHHHHHH", 2, 62, 1, 0, 64, 0, 0, 64, 56, 1, 0, 0, 0)
    p_type = 3 if with_interp else 1  # PT_INTERP=3, PT_LOAD=1
    phdr = struct.pack("<IIQQQQQQ", p_type, 5, 0, 0, 0, 0, 0, 4096)
    path.write_bytes(ehdr + phdr)
    path.chmod(0o755)


class WrapperUnwrappingTests(unittest.TestCase):
    """R4-BUG-001: indirect sh -c / sh -s / lua -e via wrappers must never produce stale hits."""

    def test_unwrap_unit_cases(self):
        cc = _load_cache_module()
        # Standard wrappers unwrap cleanly to inner command
        eff, eargs, force = cc._unwrap_wrapper_cmd("setsid", ["-w", "--", "sh", "-c", "echo hi"])
        self.assertEqual((eff, eargs, force), ("sh", ["-c", "echo hi"], False))

        eff, eargs, force = cc._unwrap_wrapper_cmd("nice", ["-n", "5", "cat", "data.txt"])
        self.assertEqual((eff, eargs, force), ("cat", ["data.txt"], False))

        eff, eargs, force = cc._unwrap_wrapper_cmd("nice", ["-10", "cat", "data.txt"])
        self.assertEqual((eff, eargs, force), ("cat", ["data.txt"], False))

        eff, eargs, force = cc._unwrap_wrapper_cmd("ionice", ["-c", "2", "-n", "7", "cat", "a"])
        self.assertEqual((eff, eargs, force), ("cat", ["a"], False))

        eff, eargs, force = cc._unwrap_wrapper_cmd("flock", ["-n", "-x", "-w", "5", "/tmp/l", "cat", "a"])
        self.assertEqual((eff, eargs, force), ("cat", ["a"], False))

        # flock -c executes via shell -> conservative '.'
        _, _, force = cc._unwrap_wrapper_cmd("flock", ["/tmp/l", "-c", "cat a"])
        self.assertTrue(force)

        eff, eargs, force = cc._unwrap_wrapper_cmd("dbus-run-session", ["--", "python3", "-c", "print(1)"])
        self.assertEqual((eff, eargs, force), ("python3", ["-c", "print(1)"], False))

        eff, eargs, force = cc._unwrap_wrapper_cmd("command", ["-p", "sh", "-c", "echo hi"])
        self.assertEqual((eff, eargs, force), ("sh", ["-c", "echo hi"], False))

        eff, eargs, force = cc._unwrap_wrapper_cmd("stdbuf", ["-o0", "-e", "L", "cat", "a"])
        self.assertEqual((eff, eargs, force), ("cat", ["a"], False))

        eff, eargs, force = cc._unwrap_wrapper_cmd("chrt", ["-r", "50", "cat", "a"])
        self.assertEqual((eff, eargs, force), ("cat", ["a"], False))

        eff, eargs, force = cc._unwrap_wrapper_cmd("taskset", ["-c", "0", "cat", "a"])
        self.assertEqual((eff, eargs, force), ("cat", ["a"], False))

        # Chained wrappers
        eff, eargs, force = cc._unwrap_wrapper_cmd(
            "env", ["FOO=1", "setsid", "nice", "-n", "1", "flock", "-n", "/tmp/l", "dbus-run-session", "--", "sh", "-c", "cat x"],
        )
        self.assertEqual((eff, eargs, force), ("sh", ["-c", "cat x"], False))

        # Conservative '.' cases
        for cmd0, argv in (
            ("xargs", ["cat"]),
            ("setsid", ["xargs", "cat"]),
            ("lua", ["-e", "print(1)"]),
            ("sh", ["-s"]),
            ("bash", ["-s"]),
            ("dash", ["-s"]),
            ("zsh", ["-s"]),
            ("unknown-wrap", ["sh", "-c", "cat data.txt"]),
            ("unknown-wrap", ["-c", "cat data.txt"]),
            ("unknown-wrap", ["-e", "print(1)"]),
            ("unknown-wrap", ["python3", "foo.py"]),
        ):
            _, _, forced = cc._unwrap_wrapper_cmd(cmd0, argv)
            self.assertTrue(forced, f"expected force_dot=True for {cmd0} {argv}")

        # Non-wrapper tools with -c / -e must NOT trigger unknown-wrapper fallback
        for cmd0, argv in (
            ("git", ["-c", "core.pager=cat", "rev-parse", "HEAD"]),
            ("grep", ["-e", "pattern", "file.txt"]),
            ("sed", ["-e", "s/a/b/", "file.txt"]),
            ("command", ["-v", "sh"]),
        ):
            _, _, forced = cc._unwrap_wrapper_cmd(cmd0, argv)
            self.assertFalse(forced, f"unexpected force_dot=True for {cmd0} {argv}")

    def test_wrappers_indirect_read_invalidate_on_mutation(self):
        """Parametrized end-to-end test: warm hit -> mutate indirect file -> guaranteed MISS + rc=1."""
        cases: list[tuple[str, str]] = [
            ("setsid", "['setsid']"),
            ("nice", "['nice', '-n', '1']"),
            ("flock", "['flock', str(lock_file)]"),
            ("dbus-run-session", "['dbus-run-session', '--']"),
            ("command", "['command']"),
            ("stdbuf", "['stdbuf', '-o0']"),
            ("sh-s", "['sh', '-s']"),
            ("lua-e", "['lua', '-e', '']"),
        ]
        # Only run lua-e live if lua is installed; otherwise verify via stubbed wrapper binary
        has_lua = shutil.which("lua") is not None
        has_dbus = shutil.which("dbus-run-session") is not None

        for label, prefix_expr in cases:
            with self.subTest(wrapper=label):
                with tempfile.TemporaryDirectory() as td:
                    base = Path(td)
                    repo = _make_fake_repo(base)
                    cache_dir = base / "cache"
                    counter = base / "count.txt"
                    bin_dir = base / "bin"
                    bin_dir.mkdir()
                    lock_file = base / "zzlock"
                    (repo / "data" / "data.txt").write_text("good-data\n", encoding="utf-8")

                    # Stub missing tools in PATH so every wrapper executes cleanly CPU-only
                    extra_path = os.environ.get("PATH", "")
                    if label == "dbus-run-session" and not has_dbus:
                        stub = bin_dir / "dbus-run-session"
                        stub.write_text("#!/bin/sh\n[ \"$1\" = \"--\" ] && shift\nexec \"$@\"\n", encoding="utf-8")
                        stub.chmod(0o755)
                        extra_path = f"{bin_dir}:{extra_path}"
                    if label == "command" and shutil.which("command") is None:
                        stub = bin_dir / "command"
                        stub.write_text("#!/bin/sh\n[ \"$1\" = \"-p\" ] && shift\n[ \"$1\" = \"--\" ] && shift\nexec \"$@\"\n", encoding="utf-8")
                        stub.chmod(0o755)
                        extra_path = f"{bin_dir}:{extra_path}"
                    if label == "lua-e" and not has_lua:
                        stub = bin_dir / "lua"
                        stub.write_text(
                            "#!/bin/sh\n"
                            "exec sh -c 'cat \"$1\"' sh \"$2\"\n",
                            encoding="utf-8",
                        )
                        stub.chmod(0o755)
                        extra_path = f"{bin_dir}:{extra_path}"

                    if label == "sh-s":
                        body = (
                            "r = subprocess.run(['sh', '-s'], input='cat data/da' + \"'\" + \"'\" + 'ta.txt\\n', "
                            "cwd=ROOT, capture_output=True, text=True, check=True)\n"
                        )
                    elif label == "lua-e":
                        if has_lua:
                            lua_code = "local f=assert(io.open('data/da'..'ta.txt','r')); io.write(f:read('*a')); f:close()"
                            body = (
                                f"r = subprocess.run(['lua', '-e', {lua_code!r}], "
                                "cwd=ROOT, capture_output=True, text=True, check=True)\n"
                            )
                        else:
                            body = (
                                "r = subprocess.run(['lua', '-e', 'data/da' + 'ta.txt'], "
                                "cwd=ROOT, capture_output=True, text=True, check=True)\n"
                            )
                    else:
                        body = (
                            f"prefix = {prefix_expr}\n"
                            "        r = subprocess.run(prefix + ['sh', '-c', \"cat data/da''ta.txt\"], "
                            "cwd=ROOT, capture_output=True, text=True, check=True)\n"
                        )

                    # Use relative split string so check-cache cannot see literal 'data/data.txt' path in argv
                    (repo / "tests" / "test_wrap.py").write_text(
                        "import os, subprocess, unittest\n"
                        "from pathlib import Path\n"
                        "ROOT = Path(__file__).resolve().parents[1]\n"
                        "class WrapTest(unittest.TestCase):\n"
                        "    def test_indirect_read(self):\n"
                        "        lock_file = Path(os.environ['LOCK_FILE'])\n"
                        "        c = Path(os.environ['COUNTER_FILE'])\n"
                        "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                        f"        {body}"
                        "        self.assertEqual(r.stdout.strip(), 'good-data')\n",
                        encoding="utf-8",
                    )

                    extra = {"COUNTER_FILE": str(counter), "LOCK_FILE": str(lock_file), "PATH": extra_path}
                    uargs = ["discover", "-s", "tests", "-p", "test_wrap.py", "-v"]
                    job_id = f"py-wrap-{label}"

                    # 1) Cold pass
                    r1 = _run_py(repo, cache_dir, job_id, uargs, extra_env=extra)
                    self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
                    self.assertEqual(counter.read_text(), "1")

                    # 2) Warm hit
                    m2 = base / "hit2"
                    r2 = _run_py(repo, cache_dir, job_id, uargs, hit_marker=m2, extra_env=extra)
                    self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
                    self.assertTrue(m2.exists(), f"{label}: second identical run must be a cache hit")
                    self.assertEqual(counter.read_text(), "1")

                    # 3) Mutate indirectly read file -> guaranteed MISS + rc=1
                    (repo / "data" / "data.txt").write_text("bad-data\n", encoding="utf-8")
                    m3 = base / "hit3"
                    r3 = _run_py(repo, cache_dir, job_id, uargs, hit_marker=m3, extra_env=extra)
                    self.assertNotEqual(r3.returncode, 0, f"{label}: stale PASS replayed after mutation!")
                    self.assertFalse(m3.exists(), f"{label}: must be a cache MISS after mutation")
                    self.assertEqual(counter.read_text(), "2")


class InProcessStatAndWhichTests(unittest.TestCase):
    """R4-BUG-002: shutil.which / os.path.exists negative dependencies must invalidate cache."""

    def test_which_miss_skip_invalidates_when_tool_installed_and_chmodded(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "count.txt"
            tool_dir = base / "fakebin"
            tool_dir.mkdir()

            (repo / "tests" / "test_which.py").write_text(
                "import os, shutil, unittest\n"
                "from pathlib import Path\n"
                "class WhichProbeTest(unittest.TestCase):\n"
                "    def test_probe(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        if not shutil.which('zzprobe-tool'):\n"
                "            self.skipTest('zzprobe-tool missing')\n"
                "        self.fail('zzprobe-tool appeared!')\n",
                encoding="utf-8",
            )

            extra = {
                "COUNTER_FILE": str(counter),
                "PATH": f"{tool_dir}:{os.environ.get('PATH', '')}",
            }
            uargs = ["discover", "-s", "tests", "-p", "test_which.py", "-v"]

            # 1) Cold skip
            r1 = _run_py(repo, cache_dir, "py-which", uargs, extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertIn("skipped", r1.stdout.lower())
            self.assertEqual(counter.read_text(), "1")

            # 2) Warm hit (still missing)
            m2 = base / "hit2"
            r2 = _run_py(repo, cache_dir, "py-which", uargs, hit_marker=m2, extra_env=extra)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue(m2.exists())
            self.assertEqual(counter.read_text(), "1")

            # 3) Install executable zzprobe-tool in PATH dir -> guaranteed MISS + FAILED
            tool = tool_dir / "zzprobe-tool"
            tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            tool.chmod(0o755)
            m3 = base / "hit3"
            r3 = _run_py(repo, cache_dir, "py-which", uargs, hit_marker=m3, extra_env=extra)
            self.assertNotEqual(r3.returncode, 0, "installed tool must invalidate skipped cache entry!")
            self.assertFalse(m3.exists(), "must be cache MISS after zzprobe-tool is installed")
            self.assertIn("zzprobe-tool appeared!", r3.stdout + r3.stderr)
            self.assertEqual(counter.read_text(), "2")

    def test_os_path_exists_negative_dependency_invalidates(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "count.txt"
            target_in_repo = repo / "data" / "flag.txt"
            target_outside = base / "external-flag.txt"
            # Give the inner check-cache job its own ephemeral TMPDIR separate from target_outside
            # (matching scripts/check.sh, where external probes live outside the job's own TMPDIR).
            job_tmpdir = base / "job-tmp"
            job_tmpdir.mkdir()

            (repo / "tests" / "test_exists.py").write_text(
                "import os, unittest\n"
                "from pathlib import Path\n"
                "class ExistsTest(unittest.TestCase):\n"
                "    def test_neg_dep(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        self.assertFalse(os.path.exists(os.environ['FLAG_REPO']))\n"
                "        self.assertFalse(os.path.exists(os.environ['FLAG_EXT']))\n",
                encoding="utf-8",
            )

            extra = {
                "COUNTER_FILE": str(counter),
                "FLAG_REPO": str(target_in_repo),
                "FLAG_EXT": str(target_outside),
                "TMPDIR": str(job_tmpdir),
            }
            uargs = ["discover", "-s", "tests", "-p", "test_exists.py", "-v"]

            r1 = _run_py(repo, cache_dir, "py-exists", uargs, extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(counter.read_text(), "1")

            # Warm hit
            m2 = base / "hit2"
            r2 = _run_py(repo, cache_dir, "py-exists", uargs, hit_marker=m2, extra_env=extra)
            self.assertEqual(r2.returncode, 0)
            self.assertTrue(m2.exists())
            self.assertEqual(counter.read_text(), "1")

            # Create repo flag -> guaranteed MISS + FAIL
            target_in_repo.write_text("present\n", encoding="utf-8")
            m3 = base / "hit3"
            r3 = _run_py(repo, cache_dir, "py-exists", uargs, hit_marker=m3, extra_env=extra)
            self.assertNotEqual(r3.returncode, 0, "creating repo negative-dep file must invalidate cache")
            self.assertFalse(m3.exists())
            self.assertEqual(counter.read_text(), "2")

            # Remove repo flag, create external flag -> guaranteed MISS + FAIL
            target_in_repo.unlink()
            r4 = _run_py(repo, cache_dir, "py-exists", uargs, extra_env=extra)
            self.assertEqual(r4.returncode, 0)
            target_outside.write_text("ext\n", encoding="utf-8")
            m5 = base / "hit5"
            r5 = _run_py(repo, cache_dir, "py-exists", uargs, hit_marker=m5, extra_env=extra)
            self.assertNotEqual(r5.returncode, 0, "creating external negative-dep file must invalidate cache")
            self.assertFalse(m5.exists())

    def test_stat_only_dependency_tracks_kind_not_content(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "count.txt"
            target = repo / "data" / "probe.dat"
            target.write_text("v1\n", encoding="utf-8")

            (repo / "tests" / "test_stat.py").write_text(
                "import os, unittest\n"
                "from pathlib import Path\n"
                "class StatTest(unittest.TestCase):\n"
                "    def test_isfile_only(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        st = os.stat(os.environ['TARGET'])\n"
                "        self.assertIsNotNone(st)\n"
                "        self.assertTrue(os.path.isfile(os.environ['TARGET']))\n"
                "        self.assertFalse(os.path.isdir(os.environ['TARGET']))\n"
                "        self.assertTrue(os.path.lexists(os.environ['TARGET']))\n",
                encoding="utf-8",
            )

            extra = {"COUNTER_FILE": str(counter), "TARGET": str(target)}
            uargs = ["discover", "-s", "tests", "-p", "test_stat.py", "-v"]

            r1 = _run_py(repo, cache_dir, "py-stat", uargs, extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(counter.read_text(), "1")

            # Content edit alone keeps S-dep HIT
            target.write_text("v2-different-content\n", encoding="utf-8")
            m2 = base / "hit2"
            r2 = _run_py(repo, cache_dir, "py-stat", uargs, hit_marker=m2, extra_env=extra)
            self.assertEqual(r2.returncode, 0)
            self.assertTrue(m2.exists(), "S-only dep must remain a hit on content-only edit")
            self.assertEqual(counter.read_text(), "1")

            # Changing type file -> dir MUST invalidate and fail
            target.unlink()
            target.mkdir()
            m3 = base / "hit3"
            r3 = _run_py(repo, cache_dir, "py-stat", uargs, hit_marker=m3, extra_env=extra)
            self.assertNotEqual(r3.returncode, 0)
            self.assertFalse(m3.exists())
            self.assertEqual(counter.read_text(), "2")


class GitWorktreeHeadTrackingTests(unittest.TestCase):
    """R4-BUG-003: linked git worktree (.git is a file) HEAD changes must invalidate cache."""

    def test_git_worktree_empty_commit_invalidates_head_job(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            main_repo = base / "main"
            wt_repo = base / "wt"
            cache_dir = base / "cache"
            counter = base / "count.txt"
            main_repo.mkdir()

            def git(cwd: Path, *args: str) -> str:
                r = subprocess.run(
                    ["git", *args],
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    check=True,
                    env={
                        **os.environ,
                        "GIT_AUTHOR_NAME": "Test",
                        "GIT_AUTHOR_EMAIL": "test@example.com",
                        "GIT_COMMITTER_NAME": "Test",
                        "GIT_COMMITTER_EMAIL": "test@example.com",
                    },
                )
                return r.stdout.strip()

            git(main_repo, "init", "-b", "main")
            (main_repo / "README.md").write_text("hi\n", encoding="utf-8")
            git(main_repo, "add", "README.md")
            git(main_repo, "commit", "-m", "init")
            git(main_repo, "worktree", "add", "-b", "wt-branch", str(wt_repo))

            # Confirm .git in worktree is indeed a file (the R4-BUG-003 trigger)
            self.assertTrue((wt_repo / ".git").is_file())
            old_sha = git(wt_repo, "rev-parse", "HEAD")

            (wt_repo / "tests").mkdir()
            (wt_repo / "tests" / "test_git_head.py").write_text(
                "import os, subprocess, unittest\n"
                "from pathlib import Path\n"
                "class GitHeadTest(unittest.TestCase):\n"
                "    def test_head_matches(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()\n"
                "        self.assertEqual(sha, os.environ['EXPECTED_SHA'])\n",
                encoding="utf-8",
            )

            extra = {"COUNTER_FILE": str(counter), "EXPECTED_SHA": old_sha}
            uargs = ["discover", "-s", "tests", "-p", "test_git_head.py", "-v"]

            # 1) Cold pass on worktree
            r1 = _run_py(wt_repo, cache_dir, "py-git-head", uargs, extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(counter.read_text(), "1")

            # 2) Warm hit
            m2 = base / "hit2"
            r2 = _run_py(wt_repo, cache_dir, "py-git-head", uargs, hit_marker=m2, extra_env=extra)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue(m2.exists())
            self.assertEqual(counter.read_text(), "1")

            # 3) Empty commit in worktree (working tree files unchanged!) -> guaranteed MISS + FAIL
            git(wt_repo, "commit", "--allow-empty", "-m", "empty bump")
            m3 = base / "hit3"
            r3 = _run_py(wt_repo, cache_dir, "py-git-head", uargs, hit_marker=m3, extra_env=extra)
            self.assertNotEqual(r3.returncode, 0, "empty commit in linked worktree must invalidate git rev-parse HEAD")
            self.assertFalse(m3.exists(), "must be a cache MISS after empty commit in worktree")
            self.assertEqual(counter.read_text(), "2")


class EnvFingerprintTests(unittest.TestCase):
    """R4-BUG-004: HOME, XDG_CONFIG_HOME/DATA_HOME/STATE_HOME, QT_* invalidate; XDG_CACHE_HOME/TMPDIR don't."""

    def test_xdg_config_home_and_qt_vars_invalidate_but_cache_tmpdir_do_not(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "count.txt"
            cfg_a = base / "cfg-a"
            cfg_b = base / "cfg-b"
            tmp_a = base / "tmp-a"
            tmp_b = base / "tmp-b"
            xcache_a = base / "xcache-a"
            xcache_b = base / "xcache-b"
            for d in (cfg_a, cfg_b, tmp_a, tmp_b, xcache_a, xcache_b):
                d.mkdir()

            (repo / "tests" / "test_env.py").write_text(
                "import os, unittest\n"
                "from pathlib import Path\n"
                "class EnvTest(unittest.TestCase):\n"
                "    def test_config_home(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        self.assertEqual(os.environ.get('XDG_CONFIG_HOME'), os.environ['EXPECT_CFG'])\n",
                encoding="utf-8",
            )

            uargs = ["discover", "-s", "tests", "-p", "test_env.py", "-v"]
            base_extra = {
                "COUNTER_FILE": str(counter),
                "EXPECT_CFG": str(cfg_a),
                "XDG_CONFIG_HOME": str(cfg_a),
                "XDG_CACHE_HOME": str(xcache_a),
                "TMPDIR": str(tmp_a),
                "QT_QUICK_BACKEND": "software",
            }

            r1 = _run_py(repo, cache_dir, "py-env", uargs, extra_env=base_extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(counter.read_text(), "1")

            # Changing XDG_CACHE_HOME + TMPDIR must STILL be a cache HIT
            m_hit = base / "hit_ok"
            r_hit = _run_py(
                repo, cache_dir, "py-env", uargs, hit_marker=m_hit,
                extra_env={**base_extra, "XDG_CACHE_HOME": str(xcache_b), "TMPDIR": str(tmp_b)},
            )
            self.assertEqual(r_hit.returncode, 0)
            self.assertTrue(m_hit.exists(), "isolated XDG_CACHE_HOME / TMPDIR must not break cache hits")
            self.assertEqual(counter.read_text(), "1")

            # Changing XDG_CONFIG_HOME MUST miss and fail (no false hit!)
            m_cfg = base / "hit_cfg"
            r_cfg = _run_py(
                repo, cache_dir, "py-env", uargs, hit_marker=m_cfg,
                extra_env={**base_extra, "XDG_CONFIG_HOME": str(cfg_b)},
            )
            self.assertNotEqual(r_cfg.returncode, 0, "XDG_CONFIG_HOME change must invalidate cache")
            self.assertFalse(m_cfg.exists())
            self.assertEqual(counter.read_text(), "2")

            # Changing any QT_* var MUST miss
            m_qt = base / "hit_qt"
            r_qt = _run_py(
                repo, cache_dir, "py-env", uargs, hit_marker=m_qt,
                extra_env={**base_extra, "QT_QUICK_BACKEND": "opengl"},
            )
            self.assertEqual(r_qt.returncode, 0)
            self.assertFalse(m_qt.exists(), "QT_* change must invalidate cache")
            self.assertEqual(counter.read_text(), "3")

            # Verify env_fingerprint helper explicitly includes HOME, XDG_DATA_HOME, XDG_STATE_HOME, QT_*
            cc = _load_cache_module()
            fp = cc.env_fingerprint("python", {
                "HOME": "/home/u1",
                "XDG_CONFIG_HOME": "/c1",
                "XDG_DATA_HOME": "/d1",
                "XDG_STATE_HOME": "/s1",
                "XDG_CACHE_HOME": "/ignored-cache",
                "TMPDIR": "/ignored-tmp",
                "QT_SCALE_FACTOR": "2",
            })
            self.assertEqual(fp["HOME"], "/home/u1")
            self.assertEqual(fp["XDG_CONFIG_HOME"], "/c1")
            self.assertEqual(fp["XDG_DATA_HOME"], "/d1")
            self.assertEqual(fp["XDG_STATE_HOME"], "/s1")
            self.assertEqual(fp["QT_SCALE_FACTOR"], "2")
            self.assertNotIn("XDG_CACHE_HOME", fp)
            self.assertNotIn("TMPDIR", fp)


class DeptraceParserHookTests(unittest.TestCase):
    """R4-Wave 2 hook: MACSHELL_DEPTRACE_DIR log parsing, L vs R vs S digests, static ELF fallback."""

    def test_deptrace_r_l_s_x_e_and_listing_vs_content_and_static_elf(self):
        cc = _load_cache_module()
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            unread = repo / "data" / "unread.txt"
            unread.write_text("content-v1\n", encoding="utf-8")
            read_file = repo / "data" / "read.txt"
            read_file.write_text("read-v1\n", encoding="utf-8")
            stat_probe = repo / "data" / "maybe.txt"

            dyn_bin = base / "dyn_bin"
            static_bin = base / "static_bin"
            _write_minimal_elf64(dyn_bin, with_interp=True)
            _write_minimal_elf64(static_bin, with_interp=False)

            # 1) Clean trace with R, L, S, X (dynamic ELF)
            dt_ok = base / "dt_ok"
            dt_ok.mkdir()
            (dt_ok / "101.log").write_text(
                f"R {read_file}\n"
                f"L {repo / 'data'}\n"
                f"S {stat_probe}\n"
                f"X {dyn_bin}\n",
                encoding="utf-8",
            )
            parsed = cc.parse_deptrace_logs(dt_ok)
            self.assertFalse(parsed["force_dot"], parsed["errors"])
            self.assertEqual(parsed["reads"], {os.path.abspath(read_file)})
            self.assertEqual(parsed["listings"], {os.path.abspath(repo / "data")})
            self.assertEqual(parsed["stats"], {os.path.abspath(stat_probe)})
            self.assertEqual(parsed["execs"], {os.path.abspath(dyn_bin)})

            # Build deps with an inline sh -c subprocess -> clean deptrace avoids '.' fallback!
            deps = cc.finalize_dependencies(
                repo, set(), set(),
                [{"cmd": "sh", "args": ["-c", "cat x"], "cwd": str(repo)}],
                deptrace_trace=parsed,
            )
            self.assertFalse(deps["tree_hashed"])
            self.assertEqual(deps["tree_roots"], [])
            self.assertTrue(deps["deptrace_used"])
            self.assertIn("data/read.txt", deps["repo_files"])
            self.assertNotIn("data/unread.txt", deps["repo_files"])
            self.assertEqual(deps["repo_dirs"]["data"], ["read.txt", "unread.txt"])
            self.assertEqual(deps["repo_stat_deps"]["data/maybe.txt"], {"exists": False, "kind": "missing"})

            entry = {
                "version": cc.CACHE_VERSION,
                "job_id": "dt-test",
                "kind": "python",
                "cmd": ["unittest"],
                "tool_fingerprint": cc.tool_fingerprint("python", repo),
                "env_fingerprint": cc.env_fingerprint("python"),
                "exit_code": 0,
                **deps,
            }

            def is_valid() -> bool:
                with mock.patch.dict(os.environ, {"MACSHELL_CHECK_NOCACHE": "0"}):
                    return cc.validate_entry(entry, repo, "dt-test", "python", ["unittest"], "auto", {}, {}, {}, {}, {})

            self.assertTrue(is_valid())

            # Mutating content of an UNREAD file in L <dir> MUST stay a HIT!
            unread.write_text("content-v2-changed\n", encoding="utf-8")
            self.assertTrue(is_valid(), "L <dir> must NOT invalidate on content edit of unread file")

            # Mutating content of a READ file (R) MUST invalidate!
            read_file.write_text("read-v2\n", encoding="utf-8")
            self.assertFalse(is_valid(), "R <file> must invalidate on content edit")
            read_file.write_text("read-v1\n", encoding="utf-8")
            self.assertTrue(is_valid())

            # Adding a new file (name change) in L <dir> MUST invalidate!
            added = repo / "data" / "added.txt"
            added.write_text("new\n", encoding="utf-8")
            self.assertFalse(is_valid(), "L <dir> must invalidate on directory entry change")
            added.unlink()
            self.assertTrue(is_valid())

            # Creating S <missing> file MUST invalidate!
            stat_probe.write_text("hi\n", encoding="utf-8")
            self.assertFalse(is_valid(), "S <path> must invalidate when missing path appears")
            stat_probe.unlink()
            self.assertTrue(is_valid())

            # 2) Unknown static ELF forces '.' fallback
            dt_static = base / "dt_static"
            dt_static.mkdir()
            (dt_static / "102.log").write_text(
                f"L {repo / 'data'}\n"
                f"X {static_bin}\n",
                encoding="utf-8",
            )
            parsed_static = cc.parse_deptrace_logs(dt_static)
            self.assertTrue(parsed_static["force_dot"])
            self.assertEqual(parsed_static["static_unknown"], [os.path.abspath(static_bin)])
            deps_static = cc.finalize_dependencies(repo, set(), set(), [], deptrace_trace=parsed_static)
            self.assertEqual(deps_static["tree_roots"], ["."])

            # 3) Known static system leaf (/sbin/ldconfig if present) does NOT force '.'
            ldcfg = Path("/sbin/ldconfig")
            if ldcfg.is_file():
                dt_leaf = base / "dt_leaf"
                dt_leaf.mkdir()
                (dt_leaf / "103.log").write_text(f"X {ldcfg}\n", encoding="utf-8")
                parsed_leaf = cc.parse_deptrace_logs(dt_leaf)
                self.assertFalse(parsed_leaf["force_dot"], parsed_leaf["errors"])

            # 4) E <reason> forces '.' fallback
            dt_err = base / "dt_err"
            dt_err.mkdir()
            (dt_err / "104.log").write_text("E preload-lost\n", encoding="utf-8")
            parsed_err = cc.parse_deptrace_logs(dt_err)
            self.assertTrue(parsed_err["force_dot"])
            self.assertIn("preload-lost", parsed_err["errors"])

            # 5) Empty directory with require_logs=True forces '.' fallback
            dt_empty = base / "dt_empty"
            dt_empty.mkdir()
            parsed_empty = cc.parse_deptrace_logs(dt_empty, require_logs=True)
            self.assertTrue(parsed_empty["force_dot"])

            # 6) Malformed log line forces '.' fallback
            dt_bad = base / "dt_bad"
            dt_bad.mkdir()
            (dt_bad / "105.log").write_text("CORRUPT_LINE\n", encoding="utf-8")
            parsed_bad = cc.parse_deptrace_logs(dt_bad)
            self.assertTrue(parsed_bad["force_dot"])

            # 7) Encoded CR/LF/% path records (r/l/s/x) decode cleanly; bad % escapes fail closed
            dt_enc = base / "dt_enc"
            dt_enc.mkdir()
            (dt_enc / "106.log").write_text("r /tmp/a%0Ab%0Dc%25d\n", encoding="utf-8")
            parsed_enc = cc.parse_deptrace_logs(dt_enc)
            self.assertFalse(parsed_enc["force_dot"], parsed_enc["errors"])
            self.assertEqual(parsed_enc["reads"], {"/tmp/a\nb\rc%d"})

            dt_bad_enc = base / "dt_bad_enc"
            dt_bad_enc.mkdir()
            (dt_bad_enc / "107.log").write_text("r /tmp/bad%ZZpath\n", encoding="utf-8")
            parsed_bad_enc = cc.parse_deptrace_logs(dt_bad_enc)
            self.assertTrue(parsed_bad_enc["force_dot"])

            # 8) GIT_WORKTREE_SUBCMDS forces '.' even when deptrace_active_clean is True
            deps_git = cc.finalize_dependencies(
                repo, set(), set(),
                [{"cmd": "git", "args": ["ls-files"], "cwd": str(repo)}],
                deptrace_trace=parsed,
            )
            self.assertEqual(deps_git["tree_roots"], ["."])

            # 9) S-dep signature tracks mode (chmod) and size_nonzero (empty <-> non-empty)
            mode_f = repo / "data" / "mode_probe.txt"
            mode_f.write_text("abc", encoding="utf-8")
            mode_f.chmod(0o644)
            sig_644 = cc.stat_dep_sig(mode_f)
            self.assertEqual(sig_644["mode"], 0o644)
            self.assertTrue(sig_644["size_nonzero"])
            mode_f.chmod(0o755)
            sig_755 = cc.stat_dep_sig(mode_f)
            self.assertNotEqual(sig_644, sig_755)
            self.assertEqual(sig_755["mode"], 0o755)
            mode_f.write_text("", encoding="utf-8")
            sig_empty = cc.stat_dep_sig(mode_f)
            self.assertNotEqual(sig_755, sig_empty)
            self.assertFalse(sig_empty["size_nonzero"])
            mode_f.chmod(0o644)

    def test_persistent_sha256_stat_cache_guards_racy_recent_edits(self):
        cc = _load_cache_module()
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {"MACSHELL_CHECK_NOCACHE": "0"}):
            base = Path(td)
            cache_file = base / "sha256-stat-v1.json"
            f = base / "f.txt"
            f.write_text("alpha-1\n", encoding="utf-8")

            sc = cc._PersistentSha256Cache(path=cache_file, enabled=True)
            prev = cc._ACTIVE_STAT_CACHE
            cc._ACTIVE_STAT_CACHE = sc
            try:
                d1 = cc.sha256_file(f)
                # Same size, immediate rewrite -> must NEVER return stale cached hash
                f.write_text("alpha-2\n", encoding="utf-8")
                d2 = cc.sha256_file(f)
                self.assertNotEqual(d1, d2)

                # Old mtime (> 2s ago) is safely persisted and reused
                old_ts = 1_700_000_000
                os.utime(f, (old_ts, old_ts))
                d3 = cc.sha256_file(f)
                self.assertEqual(d2, d3)
                sc.save()
                self.assertTrue(cache_file.is_file())
                raw = json.loads(cache_file.read_text(encoding="utf-8"))
                self.assertIn(os.path.realpath(f), raw["entries"])
            finally:
                cc._ACTIVE_STAT_CACHE = prev

    def test_ephemeral_tmpdir_and_xdg_cache_home_do_not_cause_warm_misses(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "count.txt"
            run1_root = base / "run1"
            tmp1 = run1_root / "s1"
            xcache1 = base / "xcache1"
            run2_root = base / "run2"
            tmp2 = run2_root / "s1"
            xcache2 = base / "xcache2"
            for d in (tmp1, xcache1, tmp2, xcache2):
                d.mkdir(parents=True)

            (repo / "tests" / "test_ephem_tmp.py").write_text(
                "import os, unittest\n"
                "from pathlib import Path\n"
                "class EphemTmpTest(unittest.TestCase):\n"
                "    def test_stats_ephemeral_dirs(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        td = os.environ['TMPDIR']\n"
                "        xc = os.environ['XDG_CACHE_HOME']\n"
                "        self.assertTrue(os.path.isdir(td))\n"
                "        self.assertTrue(os.path.isdir(os.path.dirname(td)))\n"
                "        self.assertFalse(os.path.exists(os.path.join(td, 'ephem.flag')))\n"
                "        self.assertFalse(os.path.exists(os.path.join(xc, 'xc.flag')))\n",
                encoding="utf-8",
            )

            uargs = ["discover", "-s", "tests", "-p", "test_ephem_tmp.py", "-v"]
            r1 = _run_py(
                repo, cache_dir, "py-ephem-tmp", uargs,
                extra_env={
                    "COUNTER_FILE": str(counter),
                    "TMPDIR": str(tmp1),
                    "XDG_CACHE_HOME": str(xcache1),
                },
            )
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(counter.read_text(), "1")

            # Confirm none of TMPDIR, dirname(TMPDIR), or XDG_CACHE_HOME landed in external_stat_deps
            entries = list((cache_dir / "results-v1").glob("*.json"))
            self.assertEqual(len(entries), 1)
            manifest = json.loads(entries[0].read_text(encoding="utf-8"))
            ext_stats = manifest.get("external_stat_deps") or {}
            for p in ext_stats:
                self.assertNotEqual(p, str(run1_root))
                self.assertFalse(p.startswith(str(tmp1)), f"ephemeral TMPDIR leaked into ext_stat_deps: {p}")
                self.assertFalse(p.startswith(str(xcache1)), f"XDG_CACHE_HOME leaked into ext_stat_deps: {p}")

            # Remove run1's ephemeral TMPDIR & XDG_CACHE_HOME and run with fresh dirs -> MUST still HIT!
            shutil.rmtree(run1_root)
            shutil.rmtree(xcache1)
            m2 = base / "hit2"
            r2 = _run_py(
                repo, cache_dir, "py-ephem-tmp", uargs, hit_marker=m2,
                extra_env={
                    "COUNTER_FILE": str(counter),
                    "TMPDIR": str(tmp2),
                    "XDG_CACHE_HOME": str(xcache2),
                },
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue(m2.exists(), "ephemeral TMPDIR / XDG_CACHE_HOME rotation must remain a cache HIT")
            self.assertEqual(counter.read_text(), "1")

    def test_popen_injects_deptrace_env_into_clean_and_existing_env_without_mutating_caller(self):
        cc = _load_cache_module()
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            fake_lib = base / "libdeptrace.so"
            fake_lib.write_bytes(b"")
            fake_dir = str(base / "dt-dir")

            # Unit checks: empty dict, existing LD_PRELOAD, bytes dict, caller dict untouched
            caller_empty: dict[str, str] = {}
            out_empty = cc._inject_deptrace_env(caller_empty, str(fake_lib), fake_dir)
            self.assertEqual(caller_empty, {})
            self.assertEqual(out_empty["LD_PRELOAD"], str(fake_lib))
            self.assertEqual(out_empty["MACSHELL_DEPTRACE_DIR"], fake_dir)

            caller_pre = {"LD_PRELOAD": "/custom/a.so", "FOO": "bar"}
            out_pre = cc._inject_deptrace_env(caller_pre, str(fake_lib), fake_dir)
            self.assertEqual(caller_pre, {"LD_PRELOAD": "/custom/a.so", "FOO": "bar"})
            self.assertEqual(out_pre["LD_PRELOAD"], f"/custom/a.so:{fake_lib}")
            self.assertEqual(out_pre["MACSHELL_DEPTRACE_DIR"], fake_dir)
            self.assertEqual(out_pre["FOO"], "bar")

            caller_bytes = {b"PATH": b"/usr/bin"}
            out_bytes = cc._inject_deptrace_env(caller_bytes, str(fake_lib), fake_dir)
            self.assertEqual(caller_bytes, {b"PATH": b"/usr/bin"})
            self.assertEqual(out_bytes[b"LD_PRELOAD"], os.fsencode(str(fake_lib)))
            self.assertEqual(out_bytes[b"MACSHELL_DEPTRACE_DIR"], os.fsencode(fake_dir))

            # End-to-end via run-py: child called with env={} must inherit LD_PRELOAD + MACSHELL_DEPTRACE_DIR
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            (repo / "tests" / "test_dt_popen.py").write_text(
                "import json, os, subprocess, sys, unittest\n"
                "class DtPopenTest(unittest.TestCase):\n"
                "    def test_clean_and_existing_env(self):\n"
                "        code = 'import json, os; print(json.dumps({\"ld\": os.environ.get(\"LD_PRELOAD\", \"\"), \"dt\": os.environ.get(\"MACSHELL_DEPTRACE_DIR\", \"\")}))'\n"
                "        caller_empty = {}\n"
                "        r1 = subprocess.run([sys.executable, '-I', '-B', '-c', code], env=caller_empty, capture_output=True, text=True, check=True)\n"
                "        self.assertEqual(caller_empty, {})\n"
                "        d1 = json.loads(r1.stdout.strip())\n"
                "        self.assertIn(os.environ['EXPECT_LIB'], d1['ld'].split(':'))\n"
                "        self.assertTrue(d1['dt'])\n"
                "        caller_pre = {'LD_PRELOAD': '/custom/keep.so'}\n"
                "        r2 = subprocess.run([sys.executable, '-I', '-B', '-c', code], env=caller_pre, capture_output=True, text=True, check=True)\n"
                "        self.assertEqual(caller_pre, {'LD_PRELOAD': '/custom/keep.so'})\n"
                "        d2 = json.loads(r2.stdout.strip())\n"
                "        parts = d2['ld'].split(':')\n"
                "        self.assertEqual(parts[0], '/custom/keep.so')\n"
                "        self.assertIn(os.environ['EXPECT_LIB'], parts)\n"
                "        self.assertEqual(d2['dt'], d1['dt'])\n",
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["MACSHELL_CACHE_DIR"] = str(cache_dir)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["MACSHELL_DEPTRACE_LIB"] = str(fake_lib)
            env["EXPECT_LIB"] = str(fake_lib)
            env.pop("MACSHELL_CHECK_NOCACHE", None)
            env.pop("MACSHELL_DEPTRACE_DIR", None)
            r = subprocess.run(
                [
                    sys.executable, "-B", str(CACHE_SCRIPT), "run-py",
                    "--repo", str(repo), "--job-id", "py-dt-popen",
                    "--", "discover", "-s", "tests", "-p", "test_dt_popen.py", "-v",
                ],
                cwd=repo, env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_deptrace_popen_handles_os_environ_and_bytes_env_without_type_error(self):
        cc = _load_cache_module()
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            fake_lib = base / "libdeptrace-fake.so"
            fake_lib.write_bytes(b"")
            fake_dir = str(base / "dt-dir")

            # Direct unit check: os.environb is an os._Environ requiring bytes keys (must not raise TypeError).
            cur_dt_b = os.environb.get(b"MACSHELL_DEPTRACE_DIR")
            if cur_dt_b and os.fsdecode(cur_dt_b).startswith("/"):
                self.assertFalse(cc._is_nested_dt_env(os.environb, os.fsdecode(cur_dt_b)))
                self.assertTrue(cc._is_nested_dt_env(os.environb, fake_dir))
            else:
                self.assertFalse(cc._is_nested_dt_env(os.environb, fake_dir))
            inj_eb = cc._inject_deptrace_env(os.environb, str(fake_lib), fake_dir, mirror_nested=True)
            self.assertEqual(inj_eb[b"MACSHELL_DEPTRACE_DIR"], os.fsencode(fake_dir))
            self.assertEqual(inj_eb[b"MACSHELL_DEPTRACE_MIRROR_NESTED"], b"1")

            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            (repo / "tests" / "test_dt_bytes_env.py").write_text(
                "import os, subprocess, sys, unittest\n"
                "class DtBytesEnvTest(unittest.TestCase):\n"
                "    def test_bytes_and_os_environ_and_environb(self):\n"
                "        benv = {b'PATH': b'/usr/bin:/bin'}\n"
                "        r1 = subprocess.run([sys.executable, '-I', '-B', '-c', 'import os; print(os.environ.get(\"MACSHELL_DEPTRACE_DIR\", \"\"))'], env=benv, capture_output=True, text=True, check=True)\n"
                "        self.assertTrue(r1.stdout.strip().startswith('/'))\n"
                "        r_eb = subprocess.run([sys.executable, '-I', '-B', '-c', 'import os; print(os.environ.get(\"MACSHELL_DEPTRACE_DIR\", \"\"))'], env=os.environb, capture_output=True, text=True, check=True)\n"
                "        self.assertTrue(r_eb.stdout.strip().startswith('/'))\n"
                "        saved = os.environ.pop('MACSHELL_DEPTRACE_DIR', None)\n"
                "        try:\n"
                "            r2 = subprocess.run([sys.executable, '-I', '-B', '-c', 'print(2)'], capture_output=True, text=True, check=True)\n"
                "            self.assertEqual(r2.stdout.strip(), '2')\n"
                "        finally:\n"
                "            if saved is not None:\n"
                "                os.environ['MACSHELL_DEPTRACE_DIR'] = saved\n",
                encoding="utf-8",
            )
            r = _run_py(
                repo, cache_dir, "py-dt-bytes-env",
                ["discover", "-s", "tests", "-p", "test_dt_bytes_env.py", "-v"],
                extra_env={"MACSHELL_DEPTRACE_LIB": str(fake_lib)},
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_qml_deptrace_gate_and_git_ls_files_pathspec_parser(self):
        cc = _load_cache_module()
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            (repo / "MacShell").mkdir()
            (repo / "shared").mkdir()
            qml_f = repo / "MacShell" / "App.qml"
            qml_f.write_text('import QtQuick\nLoader { source: "Sub.qml" }\n', encoding="utf-8")
            (repo / "MacShell" / "Sub.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")

            sp_qml = {
                "cmd": "qs",
                "args": ["-p", str(repo / "MacShell")],
                "cwd": str(repo),
                "qml_entry": (str(qml_f), qml_f.read_text(encoding="utf-8"), [str(repo / "shared")]),
            }
            # Without deptrace: conservative static QML fallback hashes MacShell & shared trees.
            deps_no_dt = cc.finalize_dependencies(repo, set(), set(), [sp_qml], deptrace_trace=None)
            self.assertEqual(deps_no_dt["tree_roots"], ["MacShell", "shared"])

            # With clean deptrace: static QML fallback is skipped (deptrace records exact R/L/S/X deps).
            clean_trace = {"reads": {str(qml_f)}, "listings": set(), "stats": set(), "execs": set(), "errors": [], "force_dot": False}
            deps_clean = cc.finalize_dependencies(repo, set(), set(), [sp_qml], deptrace_trace=clean_trace)
            self.assertEqual(deps_clean["tree_roots"], [])
            self.assertIn("MacShell/App.qml", deps_clean["repo_files"])

            # With dirty deptrace: still fails closed to '.'.
            dirty_trace = {"reads": set(), "listings": set(), "stats": set(), "execs": set(), "errors": ["preload-lost"], "force_dot": True}
            deps_dirty = cc.finalize_dependencies(repo, set(), set(), [sp_qml], deptrace_trace=dirty_trace)
            self.assertEqual(deps_dirty["tree_roots"], ["."])

            # git ls-files pathspec parser: explicit repo-relative dirs narrow tree_roots; globs/magic/bare fall back to '.'.
            for args, expected_roots in (
                (["ls-files", "-z", "--", "MacShell", "shared"], ["MacShell", "shared"]),
                (["ls-files", "-z", "--", "MacShell/App.qml"], ["MacShell/App.qml"]),
                (["ls-files", "-z"], ["."]),
                (["ls-files", "-z", "--"], ["."]),
                (["ls-files", "-z", "--", "*.qml"], ["."]),
                (["ls-files", "-z", "--", ":(exclude)tests"], ["."]),
                (["ls-files", "-z", "--pathspec-from-file=list.txt", "--", "MacShell"], ["."]),
                (["ls-files", "-z", "--", "../outside"], ["."]),
            ):
                deps_git = cc.finalize_dependencies(
                    repo, set(), set(),
                    [{"cmd": "git", "args": args, "cwd": str(repo)}],
                    deptrace_trace=clean_trace,
                )
                self.assertEqual(deps_git["tree_roots"], expected_roots, f"args={args}")

    def test_git_global_flags_env_and_explain_dot_roots(self):
        cc = _load_cache_module()
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            (repo / "MacShell").mkdir()
            (repo / "MacShell" / "App.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            clean_trace = {"reads": set(), "listings": set(), "stats": set(), "execs": set(), "errors": [], "force_dot": False}

            outside = base / "outside"
            outside.mkdir()

            def roots_for(args, env_extra=None, cwd=None):
                env = dict(os.environ)
                for k in (
                    "GIT_ICASE_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_LITERAL_PATHSPECS",
                    "GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
                    "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM",
                ):
                    env.pop(k, None)
                if env_extra:
                    env.update(env_extra)
                with mock.patch.dict(os.environ, env, clear=True):
                    deps = cc.finalize_dependencies(
                        repo, set(), set(),
                        [{"cmd": "git", "args": args, "cwd": cwd or str(repo)}],
                        deptrace_trace=clean_trace,
                    )
                return deps

            clean_cases = [
                ["--namespace", "ns", "ls-files", "-z", "--", "MacShell"],
                ["--namespace=ns", "ls-files", "-z", "--", "MacShell"],
                ["--super-prefix", "pre/", "ls-files", "-z", "--", "MacShell"],
                ["--super-prefix=pre/", "ls-files", "-z", "--", "MacShell"],
                ["--exec-path=/usr/lib/git-core", "ls-files", "-z", "--", "MacShell"],
                ["--exec-path", "ls-files", "-z", "--", "MacShell"],
                ["--config-env", "foo=BAR", "ls-files", "-z", "--", "MacShell"],
                ["--config-env=foo=BAR", "ls-files", "-z", "--", "MacShell"],
                ["-C", str(repo), "ls-files", "-z", "--", "MacShell"],
                ["-C" + str(repo), "ls-files", "-z", "--", "MacShell"],
                ["-c", "core.pager=cat", "ls-files", "-z", "--", "MacShell"],
                ["-ccore.pager=cat", "ls-files", "-z", "--", "MacShell"],
            ]
            for args in clean_cases:
                deps = roots_for(args)
                self.assertEqual(deps["tree_roots"], ["MacShell"], f"args={args}")

            force_cases = [
                ["--glob-pathspecs", "ls-files", "-z", "--", "MacShell"],
                ["--icase-pathspecs", "ls-files", "-z", "--", "MacShell"],
                ["--noglob-pathspecs", "ls-files", "-z", "--", "MacShell"],
                ["--literal-pathspecs", "ls-files", "-z", "--", "MacShell"],
                ["--pathspec-file-nul", "ls-files", "-z", "--", "MacShell"],
                ["-c", "core.ignorecase=true", "ls-files", "-z", "--", "MacShell"],
                ["-ccore.ignorecase=true", "ls-files", "-z", "--", "MacShell"],
                ["-c", "core.ignorecase", "ls-files", "-z", "--", "MacShell"],
                ["-ccore.ignorecase", "ls-files", "-z", "--", "MacShell"],
                ["--config-env", "core.ignorecase=VAR", "ls-files", "-z", "--", "MacShell"],
                ["--config-env=core.ignorecase=VAR", "ls-files", "-z", "--", "MacShell"],
                ["--attr-source", "HEAD", "ls-files", "-z", "--", "MacShell"],
                ["--attr-source=HEAD", "ls-files", "-z", "--", "MacShell"],
                ["ls-files", "-z", "--pathspec-file-nul", "--", "MacShell"],
            ]
            for args in force_cases:
                deps = roots_for(args)
                self.assertEqual(deps["tree_roots"], ["."], f"args={args}")
                self.assertTrue(deps.get("dot_root_reasons"), f"args={args}")

            # --git-dir / --work-tree from an external cwd pointing into the repo must fail closed.
            ext_cases = [
                (["--git-dir", str(repo / ".git"), "ls-files", "-z", "--", "MacShell"], None),
                (["--git-dir=" + str(repo / ".git"), "ls-files", "-z", "--", "MacShell"], None),
                (["--work-tree", str(repo), "ls-files", "-z", "--", "MacShell"], None),
                (["--work-tree=" + str(repo), "ls-files", "-z", "--", "MacShell"], None),
                (["ls-files", "-z", "--", "MacShell"], {"GIT_DIR": str(repo / ".git")}),
                (["ls-files", "-z", "--", "MacShell"], {"GIT_WORK_TREE": str(repo)}),
            ]
            for args, env_extra in ext_cases:
                deps = roots_for(args, env_extra=env_extra, cwd=str(outside))
                self.assertEqual(deps["tree_roots"], ["."], f"args={args} env={env_extra}")
                self.assertTrue(deps.get("dot_root_reasons"), f"args={args} env={env_extra}")

            for env_key, env_val in (
                ("GIT_ICASE_PATHSPECS", "1"),
                ("GIT_GLOB_PATHSPECS", "1"),
                ("GIT_NOGLOB_PATHSPECS", "1"),
                ("GIT_LITERAL_PATHSPECS", "1"),
                ("GIT_CONFIG_PARAMETERS", "'core.ignorecase=true"),
                ("GIT_CONFIG_COUNT", "1"),
                ("GIT_CONFIG_GLOBAL", str(base / "gitconfig")),
                ("GIT_CONFIG_SYSTEM", str(base / "gitconfig-system")),
            ):
                deps = roots_for(["ls-files", "-z", "--", "MacShell"], {env_key: env_val})
                self.assertEqual(deps["tree_roots"], ["."], env_key)
                self.assertTrue(deps.get("dot_root_reasons"), env_key)

            # --explain-dot-roots reports every cached job whose tree_roots collapsed to "." plus its reason.
            cache_dir = base / "cache"
            dirty_trace = {"reads": set(), "listings": set(), "stats": set(), "execs": set(), "errors": ["preload-lost"], "force_dot": True}
            with mock.patch.dict(os.environ, {"MACSHELL_CACHE_DIR": str(cache_dir), "MACSHELL_CHECK_NOCACHE": "0"}):
                deps = cc.finalize_dependencies(repo, set(), set(), [], deptrace_trace=dirty_trace)
                self.assertEqual(deps["tree_roots"], ["."])
                self.assertIn("deptrace_force_dot", deps.get("dot_root_reasons", []))
                job_id = "py-test_demo.py"
                cmd = ["unittest", "discover", "-s", "tests", "-p", "test_demo.py", "-v"]
                entry = {
                    "version": cc.CACHE_VERSION,
                    "job_id": job_id,
                    "kind": "python",
                    "cmd": cmd,
                    "tool_fingerprint": cc.tool_fingerprint("python", repo),
                    "env_fingerprint": cc.env_fingerprint("python"),
                    "stdout_stderr": "Ran 1 test in 0.0s\n",
                    "ran_count": 1,
                    "exit_code": 0,
                    **deps,
                }
                cpath = cc.results_cache_dir() / f"{cc.job_cache_key(job_id, 'python', cmd)}.json"
                cc.write_result_entry(cpath, entry)
                specs = base / "specs.json"
                specs.write_text(json.dumps([{"job_id": job_id, "kind": "python", "cmd": cmd, "cache_policy": "auto"}]),
                                 encoding="utf-8")
                hits = base / "hits"
                misses = base / "misses"
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cc.main([
                        "preflight", "--repo", str(repo), "--specs", str(specs),
                        "--jobs-dir", str(base / "jobs"), "--hits-out", str(hits), "--misses-out", str(misses),
                        "--explain-dot-roots",
                    ])
                self.assertEqual(rc, 0)
                self.assertEqual(hits.read_text(encoding="utf-8").strip(), job_id)
                out = buf.getvalue()
                self.assertIn(f"dot-root {job_id}:", out)
                self.assertIn("deptrace_force_dot", out)

            # MACSHELL_DEPTRACE_MIRROR_DIR and MACSHELL_DEPTRACE_MIRROR_NESTED must not churn env_fingerprint.
            fp = cc.env_fingerprint("python", {
                "MACSHELL_DEPTRACE_MIRROR_DIR": "/tmp/ephem-outer",
                "MACSHELL_DEPTRACE_MIRROR_NESTED": "1",
            })
            self.assertNotIn("MACSHELL_DEPTRACE_MIRROR_DIR", fp)
            self.assertNotIn("MACSHELL_DEPTRACE_MIRROR_NESTED", fp)

    @mock.patch.dict(os.environ, {"MACSHELL_CHECK_NOCACHE": "0"})
    def test_qt_qml_disk_cache_churn_is_derived_output_and_never_invalidates_warm_hit(self):
        """R6-Wave 9A anti-regression: Qt's qmlcache dir is a derived output, not an input.

        Every uncached Qt invocation compiles a fresh temp QML path into
        <cache_root>/QtProject/.../qmlcache (new qmlc/jsc files), which previously
        invalidated all 20-23 Qt-touching warm no-op jobs forever. The ignore must
        be strictly anchored to the real cache root and an exact qmlcache component;
        repo-internal paths and unrelated/symlinked/traversal paths remain tracked.
        """
        cc = _load_cache_module()

        with mock.patch.dict(os.environ, {"HOME": "/home/u"}):
            os.environ.pop("XDG_CACHE_HOME", None)
            self.assertTrue(cc._is_qt_qml_disk_cache_path(
                "/home/u/.cache/QtProject/Qml Runtime/qmlcache/abc.qmlc"))
            self.assertTrue(cc._is_qt_qml_disk_cache_path(
                "/home/u/.cache/QtProject/Qml Runtime/qmlcache"))
            for bad in (
                "/home/u/src/QtProject/macshell/x.jsc",
                "/home/u/src/qtproject/app/myqmlcache",
                "/usr/lib/qt6/QtProject/data/foo.jsc",
                "/home/u/QtProject/repo/Foo.qmlc",
                "/home/u/.cache/QtProject/Qml Runtime/myqmlcache/foo.qmlc",
                "/home/u/.cache/QtProject/Qml Runtime/qmlcache-extra/foo.qmlc",
                "/home/u/.cache/macshell/foo.qmlc",
                "/home/u/.cache/QtProject/qmlsettings.conf",
                "/home/u/.cache/QtProject/Qml Runtime/qmlcache/../../../../../etc/passwd",
            ):
                self.assertFalse(cc._is_qt_qml_disk_cache_path(bad), bad)
            self.assertTrue(cc._is_ignored_external(
                "/home/u/.cache/QtProject/Qml Runtime/qmlcache", ("/tmp",), "/home/u/.cache/macshell-check"))
            self.assertTrue(cc._is_ignored_stat_path(
                "/home/u/.cache/QtProject/Qml Runtime/qmlcache/abc.qmlc", "/home/u/.cache/macshell-check"))
            self.assertFalse(cc._is_ignored_external(
                "/home/u/.cache/other/data.txt", ("/tmp",), "/home/u/.cache/macshell-check"))
            self.assertFalse(cc._is_ignored_stat_path(
                "/home/u/.cache/other/data.txt", "/home/u/.cache/macshell-check"))

        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": "/xdg/cache", "HOME": "/home/u"}):
            self.assertTrue(cc._is_qt_qml_disk_cache_path(
                "/xdg/cache/QtProject/Qml Runtime/qmlcache/abc.jsc"))
            self.assertTrue(cc._is_qt_qml_disk_cache_path(
                "/xdg/cache/QtProject/Qml Runtime/qmlcache"))
            self.assertFalse(cc._is_qt_qml_disk_cache_path(
                "/home/u/.cache/QtProject/Qml Runtime/qmlcache/abc.qmlc"))

        # A real symlink named qmlcache pointing outside the cache root must NOT be ignored.
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            qtdir = base / "home" / ".cache" / "QtProject" / "Qml Runtime"
            qtdir.mkdir(parents=True)
            outside = base / "outside"
            outside.mkdir()
            link = qtdir / "qmlcache"
            os.symlink(outside, link)
            with mock.patch.dict(os.environ, {"HOME": str(base / "home")}):
                os.environ.pop("XDG_CACHE_HOME", None)
                self.assertFalse(cc._is_qt_qml_disk_cache_path(str(link)))
                self.assertFalse(cc._is_qt_qml_disk_cache_path(str(link / "foo.qmlc")))

        # Integration: build a real manifest from finalize_dependencies in a fake repo.
        # Use /var/tmp so the fixture is outside the /tmp volatile prefix and exercises
        # actual external-path dependency recording.
        with tempfile.TemporaryDirectory(prefix="macshell-qmlcache-", dir="/var/tmp") as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            qml = repo / "MacShell" / "App.qml"
            qml.parent.mkdir()
            qml.write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            qcache = base / "home" / ".cache" / "QtProject" / "Qml Runtime" / "qmlcache"
            qcache.mkdir(parents=True)
            qfile = qcache / "a.qmlc"
            qfile.write_text("compiled-v1\n", encoding="utf-8")
            other_dir = base / "home" / ".cache" / "other"
            other_dir.mkdir(parents=True)
            other_file = other_dir / "data.txt"
            other_file.write_text("keep-me\n", encoding="utf-8")
            jobtmp = base / "jobtmp"
            jobtmp.mkdir()

            trace = {
                "reads": {str(qml), str(qfile), str(other_file)},
                "listings": {str(qcache), str(other_dir)},
                "stats": {str(qfile), str(other_file), str(qcache)},
                "execs": set(),
                "errors": [],
                "force_dot": False,
            }
            with mock.patch.dict(os.environ, {
                "HOME": str(base / "home"),
                "TMPDIR": str(jobtmp),
                "MACSHELL_CACHE_DIR": str(base / "cache"),
            }):
                os.environ.pop("XDG_CACHE_HOME", None)
                deps = cc.finalize_dependencies(repo, set(), set(), [], deptrace_trace=trace)
            self.assertNotIn(str(qcache), deps.get("external_dirs") or {})
            self.assertNotIn(str(qfile), deps.get("external_files") or {})
            self.assertNotIn(str(qfile), deps.get("external_stat_deps") or {})
            # Unrelated external inputs outside the Qt qmlcache stay tracked (fail-closed).
            self.assertIn(str(other_dir), deps.get("external_dirs") or {})
            self.assertIn(str(other_file), deps.get("external_files") or {})
            self.assertIn(str(other_file), deps.get("external_stat_deps") or {})

            # Repo-internal paths are checked via _rel_in_repo before external ignores:
            # a repo that itself sits under .../QtProject/.../qmlcache must still be tracked.
            repo_inside = base / "home" / ".cache" / "QtProject" / "Qml Runtime" / "qmlcache" / "repo"
            inside_dir = repo_inside / "MacShell"
            inside_dir.mkdir(parents=True)
            inside_file = inside_dir / "Foo.qml"
            inside_file.write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {
                "HOME": str(base / "home"),
                "TMPDIR": str(jobtmp),
                "MACSHELL_CACHE_DIR": str(base / "cache"),
            }):
                os.environ.pop("XDG_CACHE_HOME", None)
                deps_inside = cc.finalize_dependencies(
                    repo_inside, {str(inside_file)}, {str(inside_dir)}, [],
                    raw_stat_deps={str(inside_file): cc.stat_dep_sig(inside_file)},
                )
            self.assertEqual(deps_inside.get("repo_files"), {"MacShell/Foo.qml": deps_inside["repo_files"].get("MacShell/Foo.qml")})
            self.assertIn("MacShell", deps_inside.get("repo_dirs") or {})
            self.assertIn("MacShell/Foo.qml", deps_inside.get("repo_stat_deps") or {})
            self.assertIsNotNone(deps_inside["repo_files"].get("MacShell/Foo.qml"))

            job_id = "py-test_qtcache.py"
            cmd = ["unittest", "discover", "-s", "tests", "-p", "test_qtcache.py", "-v"]
            entry = {
                "version": cc.CACHE_VERSION,
                "job_id": job_id,
                "kind": "python",
                "cmd": cmd,
                "tool_fingerprint": cc.tool_fingerprint("python", repo),
                "env_fingerprint": cc.env_fingerprint("python"),
                "stdout_stderr": "Ran 1 test in 0.0s\n",
                "ran_count": 1,
                "exit_code": 0,
                **deps,
            }
            with mock.patch.dict(os.environ, {"MACSHELL_CACHE_DIR": str(base / "cache")}):
                cpath = cc.results_cache_dir() / f"{cc.job_cache_key(job_id, 'python', cmd)}.json"
                cc.write_result_entry(cpath, entry)

            def validate() -> bool:
                fm, sm, dm, tm, toolm, sdm, ghm = {}, {}, {}, {}, {}, {}, {}
                with mock.patch.dict(os.environ, {"MACSHELL_CACHE_DIR": str(base / "cache")}):
                    entries = cc.load_cache_entries(cpath)
                    return cc.find_valid_entry(
                        entries, repo, job_id, "python", cmd, "auto",
                        fm, sm, dm, tm, toolm, stat_dep_memo=sdm, git_head_memo=ghm,
                    ) is not None

            self.assertTrue(validate(), "baseline entry must validate")
            # Mutate the derived Qt qmlcache (new file + rewritten content + different listing):
            # warm no-op must still HIT because none of it is recorded as an input.
            (qcache / "b.qmlc").write_text("compiled-v2\n", encoding="utf-8")
            qfile.write_text("compiled-changed\n", encoding="utf-8")
            (qcache / "sub").mkdir()
            self.assertTrue(validate(), "Qt qmlcache churn must not invalidate a warm cache hit")

            # Soundness stays fail-closed: a real repo source edit invalidates.
            qml.write_text("import QtQuick\nItem { changed: true }\n", encoding="utf-8")
            self.assertFalse(validate(), "repo source mutation must invalidate the cache entry")

            # And an unrelated external input mutation still invalidates.
            other_file.write_text("changed\n", encoding="utf-8")
            qml.write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            self.assertFalse(validate(), "unrelated external input mutation must invalidate the cache entry")


class QmlIsolationTreeRootsSoundnessTests(unittest.TestCase):
    def test_qml_isolation_tree_roots_cover_qml_js_but_not_non_qml_assets(self):
        cc = _load_cache_module()
        roots = _qml_isolation_roots()
        self.assertIn("*.qml", roots)
        self.assertIn("*.js", roots)
        self.assertIn("tests/qml_ast_allowlist.json", roots)
        self.assertIn("tests/qml_sinks_inventory.json", roots)
        for broad in ("MacShell", "MacLock", "MacGreeter", "MacInstaller", "shared"):
            self.assertNotIn(broad, roots, f"whole directory {broad} must not be a QML isolation root")

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            (repo / "MacShell" / "assets").mkdir(parents=True)
            qml_a = repo / "MacShell" / "App.qml"
            qml_a.write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            qml_b = repo / "MacLock" / "Lock.qml"
            qml_b.parent.mkdir(parents=True)
            qml_b.write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            qml_c = repo / "shared" / "Theme.qml"
            qml_c.parent.mkdir(parents=True)
            qml_c.write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            js_file = repo / "shared" / "Helper.js"
            js_file.write_text(".pragma library\nfunction f() { return 1; }\n", encoding="utf-8")
            asset = repo / "MacShell" / "assets" / "brightness.sh"
            asset.write_text("#!/bin/sh\necho 50\n", encoding="utf-8")
            (repo / "tests" / "qml_ast_allowlist.json").write_text("{}", encoding="utf-8")
            (repo / "tests" / "qml_sinks_inventory.json").write_text("{}", encoding="utf-8")

            clean_trace = {"reads": set(), "listings": set(), "stats": set(), "execs": set(), "errors": [], "force_dot": False}

            def tree_digest() -> str:
                return cc.compute_tree_digest(repo, roots)

            def deps_digest() -> str:
                deps = cc.finalize_dependencies(
                    repo, set(), set(), [], cache_policy="auto",
                    explicit_tree_roots=roots, deptrace_trace=clean_trace,
                )
                self.assertEqual(deps["tree_roots"], sorted(roots))
                return deps["tree_digest"]

            for mode in ("non-git", "git"):
                if mode == "git":
                    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, timeout=10)
                    subprocess.run(["git", "add", "."], cwd=repo, check=True, timeout=10)
                d0 = tree_digest()
                self.assertEqual(deps_digest(), d0, mode)
                asset.write_text("#!/bin/sh\necho 75\n", encoding="utf-8")
                self.assertEqual(tree_digest(), d0, f"{mode}: non-QML asset edit must HIT cache")
                self.assertEqual(deps_digest(), d0, f"{mode}: non-QML asset edit must HIT cache")
                for qf in (qml_a, qml_b, qml_c):
                    orig = qf.read_text(encoding="utf-8")
                    qf.write_text(orig + "// changed\n", encoding="utf-8")
                    self.assertNotEqual(tree_digest(), d0, f"{mode}: {qf.name} edit must MISS")
                    self.assertNotEqual(deps_digest(), d0, f"{mode}: {qf.name} edit must MISS")
                    qf.write_text(orig, encoding="utf-8")
                new_qml = repo / "MacShell" / "NewPane.qml"
                new_qml.write_text("import QtQuick\nItem {}\n", encoding="utf-8")
                self.assertNotEqual(tree_digest(), d0, f"{mode}: new .qml file must MISS")
                new_qml.unlink()
                orig_js = js_file.read_text(encoding="utf-8")
                js_file.write_text(orig_js + "\n// changed\n", encoding="utf-8")
                self.assertNotEqual(tree_digest(), d0, f"{mode}: .js edit must MISS")
                js_file.write_text(orig_js, encoding="utf-8")

    def test_tree_digest_ignores_inherited_git_pathspec_env(self):
        cc = _load_cache_module()
        roots = _qml_isolation_roots()
        with tempfile.TemporaryDirectory() as td:
            repo = _make_fake_repo(Path(td))
            qml = repo / "MacShell" / "App.qml"
            qml.parent.mkdir(parents=True)
            qml.write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            js = repo / "shared" / "Helper.js"
            js.parent.mkdir(parents=True)
            js.write_text(".pragma library\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, timeout=10)
            subprocess.run(["git", "add", "."], cwd=repo, check=True, timeout=10)
            clean_env = {k: v for k, v in os.environ.items() if not k.endswith("_PATHSPECS")}
            with mock.patch.dict(os.environ, clean_env, clear=True):
                d0 = cc.compute_tree_digest(repo, roots)
            empty = hashlib.sha256(f"roots={cc.normalize_tree_roots(roots)}\0".encode()).hexdigest()
            self.assertNotEqual(d0, empty, "clean digest must cover the .qml/.js files")
            for env_key in ("GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_LITERAL_PATHSPECS", "GIT_ICASE_PATHSPECS"):
                with mock.patch.dict(os.environ, {**clean_env, env_key: "1"}, clear=True):
                    self.assertEqual(cc.compute_tree_digest(repo, roots), d0, env_key)
                    for f in (qml, js):
                        orig = f.read_text(encoding="utf-8")
                        f.write_text(orig + "// changed\n", encoding="utf-8")
                        self.assertNotEqual(cc.compute_tree_digest(repo, roots), d0, f"{env_key}: {f.name} edit must MISS")
                        f.write_text(orig, encoding="utf-8")

    def test_tree_digest_hashes_symlink_targets_same_with_and_without_git(self):
        cc = _load_cache_module()
        with tempfile.TemporaryDirectory() as td:
            repo = _make_fake_repo(Path(td))
            for d in ("shared", "shared2"):
                (repo / d).mkdir()
                (repo / d / "Theme.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            shell = repo / "MacShell"
            shell.mkdir()
            (shell / "App.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            (shell / "Other.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            (shell / "shared").symlink_to("../shared")
            (shell / "Alias.qml").symlink_to("App.qml")
            (shell / "dangling").symlink_to("missing-a")

            retargets = (
                (shell / "shared", "../shared", "../shared2", ["MacShell"]),
                (shell / "Alias.qml", "App.qml", "Other.qml", ["*.qml"]),
                (shell / "dangling", "missing-a", "missing-b", ["MacShell"]),
            )
            digests: dict[str, dict[str, str]] = {}
            for mode in ("non-git", "git"):
                if mode == "git":
                    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, timeout=10)
                    subprocess.run(["git", "add", "."], cwd=repo, check=True, timeout=10)
                digests[mode] = {r: cc.compute_tree_digest(repo, [r]) for r in ("MacShell", "*.qml")}
                for link, old, new, roots in retargets:
                    d0 = cc.compute_tree_digest(repo, roots)
                    link.unlink()
                    link.symlink_to(new)
                    self.assertNotEqual(cc.compute_tree_digest(repo, roots), d0, f"{mode}: retargeting {link.name} must MISS")
                    link.unlink()
                    link.symlink_to(old)
                    self.assertEqual(cc.compute_tree_digest(repo, roots), d0, mode)
            self.assertEqual(digests["git"], digests["non-git"], "git and fallback walks must list the same entries")

    def _isolation_e2e_repo(self, base: Path) -> tuple[Path, dict[str, str], list[str]]:
        repo = _make_fake_repo(base)
        for rel in ("MacShell/App.qml", "MacLock/Lock.qml"):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text("import QtQuick\nItem {}\n", encoding="utf-8")
        (repo / "MacShell" / "assets").mkdir()
        for rel in ("MacShell/assets/brightness.sh", "MacShell/assets/other.sh", "MacLock/lock-via-ipc.sh"):
            (repo / rel).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (repo / "MacShell" / "assets" / "current.sh").symlink_to("brightness.sh")
        (repo / "tests" / "test_iso.py").write_text(
            "import os, unittest\n"
            "from pathlib import Path\n"
            "ROOT = Path(__file__).resolve().parents[1]\n"
            "class IsoTest(unittest.TestCase):\n"
            "    def test_configs_isolated(self):\n"
            "        c = Path(os.environ['COUNTER_FILE'])\n"
            "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
            "        seen = {}\n"
            "        for cfg, other in (('MacShell', 'MacLock'), ('MacLock', 'MacShell')):\n"
            "            for p in sorted((ROOT / cfg).rglob('*')):\n"
            "                if p.is_symlink():\n"
            "                    self.assertNotIn(other, p.readlink().parts, str(p))\n"
            "                    continue\n"
            "                if p.is_file():\n"
            "                    st = p.stat()\n"
            "                    prev = seen.setdefault((st.st_dev, st.st_ino), cfg)\n"
            "                    self.assertEqual(prev, cfg, f'hardlinked across configs: {p}')\n",
            encoding="utf-8",
        )
        extra = {"COUNTER_FILE": str(base / "count.txt")}
        uargs = ["discover", "-s", "tests", "-p", "test_iso.py", "-v"]
        return repo, extra, uargs

    def _isolation_e2e_run(self, repo: Path, base: Path, extra: dict[str, str], uargs: list[str], tag: str) -> bool:
        roots = ",".join(_qml_isolation_roots())
        marker = base / f"hit-{tag}"
        r = _run_py(
            repo, base / "cache", "py-iso", uargs, hit_marker=marker, extra_env=extra,
            run_args=("--cache-policy", "tree", "--tree-roots", roots),
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return marker.exists()

    def _isolation_preflight_hit(self, repo: Path, base: Path, extra: dict[str, str], uargs: list[str]) -> bool:
        specs = base / "specs.json"
        specs.write_text(json.dumps([{
            "job_id": "py-iso", "kind": "python", "cmd": ["unittest", *uargs], "cache_policy": "tree",
        }]), encoding="utf-8")
        env = {**os.environ, **extra, "MACSHELL_CACHE_DIR": str(base / "cache"), "PYTHONDONTWRITEBYTECODE": "1"}
        for k in ("MACSHELL_CHECK_NOCACHE", "MACSHELL_DEPTRACE_LIB", "MACSHELL_DEPTRACE_DIR"):
            env.pop(k, None)
        hits = base / "hits"
        subprocess.run(
            [sys.executable, "-B", str(CACHE_SCRIPT), "preflight", "--repo", str(repo), "--specs", str(specs),
             "--jobs-dir", str(base / "jobs"), "--hits-out", str(hits), "--misses-out", str(base / "misses")],
            cwd=repo, env=env, check=True, capture_output=True, timeout=30,
        )
        return "py-iso" in hits.read_text(encoding="utf-8").split()

    def _assert_isolation_stat_dep(self, base: Path, rel: str) -> None:
        entries = [json.loads(p.read_text(encoding="utf-8")) for p in (base / "cache").rglob("*.json")]
        self.assertTrue(any(rel in e.get("repo_stat_deps", {}) for e in entries), f"{rel} must be a stat dependency")

    def test_hardlink_across_configs_invalidates_scoped_isolation_entry(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo, extra, uargs = self._isolation_e2e_repo(base)
            self.assertFalse(self._isolation_e2e_run(repo, base, extra, uargs, "1"))
            self._assert_isolation_stat_dep(base, "MacLock/lock-via-ipc.sh")
            self.assertTrue(self._isolation_e2e_run(repo, base, extra, uargs, "2"), "warm rerun must HIT")

            # Atomic same-content rewrite (new inode, st_nlink == 1) keeps the warm hit.
            brightness = repo / "MacShell" / "assets" / "brightness.sh"
            tmp = brightness.with_name("brightness.sh.tmp")
            tmp.write_bytes(brightness.read_bytes())
            os.replace(tmp, brightness)
            self.assertTrue(self._isolation_preflight_hit(repo, base, extra, uargs))
            self.assertTrue(self._isolation_e2e_run(repo, base, extra, uargs, "3"), "atomic rewrite must HIT")
            self.assertEqual((base / "count.txt").read_text(), "1")

            lock_sh = repo / "MacLock" / "lock-via-ipc.sh"
            lock_sh.unlink()
            os.link(brightness, lock_sh)
            self.assertFalse(self._isolation_preflight_hit(repo, base, extra, uargs), "hardlink must MISS in preflight")
            marker = base / "hit-4"
            r = _run_py(
                repo, base / "cache", "py-iso", uargs, hit_marker=marker, extra_env=extra,
                run_args=("--cache-policy", "tree", "--tree-roots", ",".join(_qml_isolation_roots())),
            )
            self.assertNotEqual(r.returncode, 0, "uncached run must catch the cross-config hardlink")
            self.assertIn("hardlinked across configs", r.stdout + r.stderr)
            self.assertFalse(marker.exists())

    def test_symlink_retarget_on_stat_dep_invalidates_scoped_isolation_entry(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo, extra, uargs = self._isolation_e2e_repo(base)
            self.assertFalse(self._isolation_e2e_run(repo, base, extra, uargs, "1"))
            self._assert_isolation_stat_dep(base, "MacShell/assets/current.sh")
            self.assertTrue(self._isolation_preflight_hit(repo, base, extra, uargs))

            link = repo / "MacShell" / "assets" / "current.sh"
            link.unlink()
            link.symlink_to("other.sh")
            self.assertFalse(self._isolation_preflight_hit(repo, base, extra, uargs), "retarget must MISS in preflight")
            self.assertFalse(self._isolation_e2e_run(repo, base, extra, uargs, "2"), "retarget must MISS")
            self.assertEqual((base / "count.txt").read_text(), "2")


if __name__ == "__main__":
    unittest.main()
