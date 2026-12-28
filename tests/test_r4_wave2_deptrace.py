#!/usr/bin/env python3
"""Tests for R4-Wave 2: libdeptrace.so LD_PRELOAD shim, build-deptrace.sh, and check.sh wiring."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK_SH = ROOT / "scripts" / "check.sh"
BUILD_SH = ROOT / "scripts" / "build-deptrace.sh"
CHECK_CACHE = ROOT / "scripts" / "check-cache.py"


def _clean_env(cache_dir: Path, deptrace_lib: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK"):
        env.pop(k, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MACSHELL_CACHE_DIR"] = str(cache_dir)
    env.pop("MACSHELL_CHECK_NOCACHE", None)
    env.pop("LD_PRELOAD", None)
    env.pop("MACSHELL_DEPTRACE_DIR", None)
    env.pop("MACSHELL_DEPTRACE_MIRROR_DIR", None)
    env.pop("MACSHELL_DEPTRACE_MIRROR_NESTED", None)
    if deptrace_lib:
        env["MACSHELL_DEPTRACE_LIB"] = deptrace_lib
    else:
        env.pop("MACSHELL_DEPTRACE_LIB", None)
    return env


def _build_shim(cache_dir: Path) -> str:
    env = _clean_env(cache_dir)
    r = subprocess.run(
        ["bash", str(BUILD_SH)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    so = r.stdout.strip()
    assert so and os.path.isfile(so), f"build-deptrace.sh did not produce .so: {r.stdout!r} {r.stderr!r}"
    return so


def _extract_nodeb_snippet(check_text: str) -> str:
    m = re.search(r"python3 -B -c '(import hashlib, os, re, sys.*?)' \"\$work/args\"", check_text, re.S)
    assert m is not None, "could not locate nodeb batch snippet in scripts/check.sh"
    return m.group(1)


class DeptraceBuildAndLintTests(unittest.TestCase):
    def test_build_script_syntax_shellcheck_cache_and_no_lock_unlink(self) -> None:
        r_bn = subprocess.run(["bash", "-n", str(BUILD_SH)], capture_output=True, text=True, timeout=10)
        self.assertEqual(r_bn.returncode, 0, r_bn.stderr)

        if shutil.which("shellcheck"):
            r_sc = subprocess.run(
                ["shellcheck", "-S", "warning", str(BUILD_SH)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(r_sc.returncode, 0, r_sc.stdout + r_sc.stderr)

        src = BUILD_SH.read_text(encoding="utf-8")
        self.assertIn("-Wstack-usage=1024", src, "build-deptrace.sh must enforce -Wstack-usage=1024")
        # cleanup() must never unlink the flock lock file
        m_cleanup = re.search(r"cleanup\(\)\s*\{.*?\n\}", src, re.S)
        self.assertIsNotNone(m_cleanup)
        assert m_cleanup is not None
        self.assertNotIn("lock_file", m_cleanup.group(0))
        self.assertNotIn("LOCK_FILE", m_cleanup.group(0))

        with tempfile.TemporaryDirectory(prefix="macshell-w2-build-") as td:
            cdir = Path(td) / "cache"
            env_nc = _clean_env(cdir)
            env_nc["MACSHELL_CHECK_NOCACHE"] = "1"
            r_nc = subprocess.run(
                ["bash", str(BUILD_SH)],
                cwd=str(ROOT),
                env=env_nc,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(r_nc.returncode, 0, r_nc.stderr)
            self.assertEqual(r_nc.stdout.strip(), "")
            self.assertFalse(cdir.exists(), "MACSHELL_CHECK_NOCACHE=1 must not populate cache dir")

            so1 = _build_shim(cdir)
            st1 = os.stat(so1)
            so2 = _build_shim(cdir)
            st2 = os.stat(so2)
            self.assertEqual(so1, so2)
            self.assertEqual(st1.st_ino, st2.st_ino, "2nd build-deptrace.sh call should be a cache hit")
            self.assertEqual(st1.st_mtime_ns, st2.st_mtime_ns)


class DeptraceRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not shutil.which("gcc"):
            raise unittest.SkipTest("gcc not installed")
        cls._td = tempfile.TemporaryDirectory(prefix="macshell-w2-shim-")
        cls.cache_dir = Path(cls._td.name) / "cache"
        cls.so = _build_shim(cls.cache_dir)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._td.cleanup()

    def _run_py_cached(
        self, repo: Path, cache: Path, job_id: str, test_file: str,
    ) -> tuple[subprocess.CompletedProcess[str], Path | None]:
        env = _clean_env(cache, self.so)
        cmd = [
            sys.executable, "-B", str(CHECK_CACHE), "run-py",
            "--repo", str(repo),
            "--job-id", job_id,
            "--cache-policy", "auto",
            "--hit-marker", str(cache / f"{job_id}.hit"),
            "--", "discover", "-s", "tests", "-p", test_file, "-v",
        ]
        hit_marker = cache / f"{job_id}.hit"
        if hit_marker.exists():
            hit_marker.unlink()
        r = subprocess.run(cmd, cwd=str(repo), env=env, capture_output=True, text=True, timeout=30)
        return r, (hit_marker if hit_marker.exists() else None)

    def _load_single_entry(self, cache: Path) -> dict:
        rdir = cache / "results-v1"
        files = sorted(rdir.glob("*.json"))
        self.assertEqual(len(files), 1, f"expected 1 cache entry in {rdir}, found {files}")
        return json.loads(files[0].read_text(encoding="utf-8"))

    def test_reinjection_and_indirect_deps_miss_on_x_hit_on_other(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-w2-reinj-") as td:
            repo = Path(td) / "repo"
            cache = Path(td) / "cache"
            (repo / "tests").mkdir(parents=True)
            (repo / "x").write_text("x-v1\n", encoding="utf-8")
            (repo / "y").write_text("y-v1\n", encoding="utf-8")
            (repo / "z").write_text("z-v1\n", encoding="utf-8")
            (repo / "other").write_text("other-v1\n", encoding="utf-8")
            (repo / "tests" / "test_indirect.py").write_text(
                "import os, subprocess, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_all(self):\n"
                "        r1 = subprocess.run(['python3', '-I', '-c', \"print(open('x').read().strip())\"], capture_output=True, text=True, check=True)\n"
                "        r2 = subprocess.run(['sh', '-c', 'cat y'], capture_output=True, text=True, check=True)\n"
                "        r3 = subprocess.run(['env', '-i', '/bin/sh', '-c', 'cat z'], capture_output=True, text=True, check=True)\n"
                "        self.assertEqual(r1.stdout.strip(), 'x-v1')\n"
                "        self.assertEqual(r2.stdout.strip(), 'y-v1')\n"
                "        self.assertEqual(r3.stdout.strip(), 'z-v1')\n",
                encoding="utf-8",
            )

            # Cold run
            r1, hit1 = self._run_py_cached(repo, cache, "py-test_indirect.py", "test_indirect.py")
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertIsNone(hit1)

            entry = self._load_single_entry(cache)
            self.assertTrue(entry.get("deptrace_used"), f"deptrace not used: {entry}")
            self.assertEqual(entry.get("tree_roots"), [], f"expected no '.' fallback, got: {entry.get('tree_roots')} reasons={entry.get('deptrace_force_dot_reasons')}")
            repo_files = set((entry.get("repo_files") or {}).keys())
            for needed in ("x", "y", "z"):
                self.assertIn(needed, repo_files, f"missing indirect R-dep {needed!r} in {sorted(repo_files)}")
            self.assertNotIn("other", repo_files)

            # Edit unrelated file 'other' -> HIT
            (repo / "other").write_text("other-v2\n", encoding="utf-8")
            r2, hit2 = self._run_py_cached(repo, cache, "py-test_indirect.py", "test_indirect.py")
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIsNotNone(hit2, "editing unrelated file 'other' must stay HIT")

            # Edit indirect dependency 'x' -> MISS (and test fails because it expects 'x-v1')
            (repo / "x").write_text("x-v2\n", encoding="utf-8")
            r3, hit3 = self._run_py_cached(repo, cache, "py-test_indirect.py", "test_indirect.py")
            self.assertIsNone(hit3, "editing indirect dependency 'x' must be MISS")
            self.assertNotEqual(r3.returncode, 0, "re-run after mutating 'x' must fail")

    def test_listing_vs_content_deps(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-w2-list-") as td:
            repo = Path(td) / "repo"
            cache = Path(td) / "cache"
            (repo / "tests").mkdir(parents=True)
            ldir = repo / "ldir"
            ldir.mkdir()
            (ldir / "a.txt").write_text("alpha-1\n", encoding="utf-8")
            (repo / "tests" / "test_listing.py").write_text(
                "import os, subprocess, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_list_only(self):\n"
                "        names = sorted(os.listdir('ldir'))\n"
                "        out = subprocess.run(['ls', 'ldir'], capture_output=True, text=True, check=True).stdout.split()\n"
                "        self.assertEqual(names, ['a.txt'])\n"
                "        self.assertEqual(sorted(out), ['a.txt'])\n",
                encoding="utf-8",
            )

            r1, hit1 = self._run_py_cached(repo, cache, "py-test_listing.py", "test_listing.py")
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertIsNone(hit1)

            entry = self._load_single_entry(cache)
            self.assertTrue(entry.get("deptrace_used"))
            self.assertEqual(entry.get("tree_roots"), [], f"unexpected tree_roots: {entry.get('tree_roots')} reasons={entry.get('deptrace_force_dot_reasons')}")
            self.assertIn("ldir", entry.get("repo_dirs") or {})
            self.assertNotIn("ldir/a.txt", entry.get("repo_files") or {})

            # Mutating content of a file in ldir without changing names -> HIT
            (ldir / "a.txt").write_text("alpha-2-different-content\n", encoding="utf-8")
            r2, hit2 = self._run_py_cached(repo, cache, "py-test_listing.py", "test_listing.py")
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIsNotNone(hit2, "editing content of file in listed-only dir must stay HIT")

            # Adding a new file in ldir -> MISS (and fails assertion)
            (ldir / "b.txt").write_text("beta\n", encoding="utf-8")
            r3, hit3 = self._run_py_cached(repo, cache, "py-test_listing.py", "test_listing.py")
            self.assertIsNone(hit3, "adding a new file in listed-only dir must be MISS")
            self.assertNotEqual(r3.returncode, 0)

    def test_fd_hygiene_stdout_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-w2-fd-") as td:
            logdir = Path(td) / "logs"
            logdir.mkdir()
            env_without = dict(os.environ)
            env_without.pop("LD_PRELOAD", None)
            env_without.pop("MACSHELL_DEPTRACE_DIR", None)
            env_with = dict(env_without)
            env_with["LD_PRELOAD"] = self.so
            env_with["MACSHELL_DEPTRACE_DIR"] = str(logdir)

            # 1) ls /proc/self/fd
            r_no = subprocess.run(["ls", "/proc/self/fd"], env=env_without, capture_output=True, check=True, timeout=10)
            r_yes = subprocess.run(["ls", "/proc/self/fd"], env=env_with, capture_output=True, check=True, timeout=10)
            self.assertEqual(r_no.stdout, r_yes.stdout, "ls /proc/self/fd differed with LD_PRELOAD shim")

            # 2) Python child closing high FDs and writing stdout after file operations
            script = (
                "import os, sys, tempfile\n"
                "with tempfile.NamedTemporaryFile('w+', delete=True) as fh:\n"
                "    fh.write('payload'); fh.flush(); fh.seek(0)\n"
                "    data = fh.read()\n"
                "fds = sorted(os.listdir('/proc/self/fd'))\n"
                "sys.stdout.buffer.write((data + ':' + ','.join(fds) + '\\n').encode())\n"
            )
            p_no = subprocess.run([sys.executable, "-I", "-c", script], env=env_without, capture_output=True, check=True, timeout=10)
            p_yes = subprocess.run([sys.executable, "-I", "-c", script], env=env_with, capture_output=True, check=True, timeout=10)
            self.assertEqual(p_no.stdout, p_yes.stdout, "python child stdout differed with LD_PRELOAD shim")

            # 3) Closing FD >= 900 and reusing stdout/pipe must not leak log bytes
            script_close = (
                "import os, sys\n"
                "for fd in range(900, 960):\n"
                "    try: os.close(fd)\n"
                "    except OSError: pass\n"
                "open('/etc/hostname', 'r').read()\n"
                "sys.stdout.write('CLEAN_MARKER\\n')\n"
            )
            c_no = subprocess.run([sys.executable, "-I", "-c", script_close], env=env_without, capture_output=True, check=True, timeout=10)
            c_yes = subprocess.run([sys.executable, "-I", "-c", script_close], env=env_with, capture_output=True, check=True, timeout=10)
            self.assertEqual(c_no.stdout, c_yes.stdout)
            self.assertEqual(c_yes.stdout, b"CLEAN_MARKER\n")

    def test_nested_deptrace_preserves_inner_logs_and_marks_outer_incomplete(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-w2-nest-") as td:
            repo = Path(td) / "repo"
            inner_cache = Path(td) / "inner_cache"
            outer_dt = Path(td) / "outer_dt"
            outer_dt.mkdir()
            (repo / "tests").mkdir(parents=True)
            (repo / "x").write_text("x-v1\n", encoding="utf-8")
            (repo / "tests" / "test_nest.py").write_text(
                "import subprocess, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_read(self):\n"
                "        r = subprocess.run(['sh', '-c', 'cat x'], capture_output=True, text=True, check=True)\n"
                "        self.assertEqual(r.stdout.strip(), 'x-v1')\n",
                encoding="utf-8",
            )
            env = _clean_env(inner_cache, self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(outer_dt)
            cmd = [
                sys.executable, "-B", str(CHECK_CACHE), "run-py",
                "--repo", str(repo),
                "--job-id", "py-test_nest.py",
                "--cache-policy", "auto",
                "--", "discover", "-s", "tests", "-p", "test_nest.py", "-v",
            ]
            r = subprocess.run(cmd, cwd=str(repo), env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            entry = self._load_single_entry(inner_cache)
            self.assertTrue(entry.get("deptrace_used"))
            self.assertEqual(entry.get("tree_roots"), [], f"inner trace must stay clean: {entry.get('deptrace_force_dot_reasons')}")
            self.assertIn("x", entry.get("repo_files") or {})
            outer_logs = "".join(p.read_text(encoding="utf-8", errors="replace") for p in outer_dt.glob("*.log"))
            self.assertIn("E nested-deptrace", outer_logs)

    def test_sandbox_that_hides_the_shim_gets_no_loader_errors(self) -> None:
        box = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--die-with-parent"]
        # under check.sh an outer shim sits in this process too and adds itself while it is visible
        outer = [p for p in re.split(r"[: ]+", os.environ.get("LD_PRELOAD", "")) if "libdeptrace-" in p]
        hide = [a for d in {self._td.name, *map(os.path.dirname, outer)} for a in ("--tmpfs", d)]
        # two execs deep: bwrap -> sh -> env
        show = ["sh", "-c", "env | grep ^LD_PRELOAD= ; true"]
        other = "/usr/lib/libdl.so.2"
        with tempfile.TemporaryDirectory(prefix="macshell-w2-box-") as td:
            box += ["--bind", td, td]      # only this trace dir is writable, an outer trace stays as it is
            for traced in (False, True):
                env = _clean_env(self.cache_dir)
                if traced:
                    env["MACSHELL_DEPTRACE_DIR"] = td

                def run(preload: str, *opts: str) -> str:
                    r = subprocess.run([*box, *opts, *show], env={**env, "LD_PRELOAD": preload},
                                       capture_output=True, text=True, timeout=30)
                    self.assertEqual((r.returncode, r.stderr), (0, ""), f"traced={traced} {preload}")
                    return r.stdout

                with self.subTest(traced=traced):
                    self.assertEqual(run(self.so, *hide), "")
                    if os.path.exists(other):
                        for mixed in (f"{other}:{self.so}", f"{self.so} {other}"):
                            self.assertEqual(run(mixed, *hide), f"LD_PRELOAD={other}\n")
                    # a sandbox that still shows the shim keeps it
                    self.assertIn(self.so, run(self.so))
            logs = "".join(p.read_text(encoding="utf-8", errors="replace") for p in Path(td).glob("*.log"))
            self.assertRegex(logs, r"(?m)^X .*/env$", "the sandbox that shows the shim must stay traced")
            self.assertIn("E shim-hidden", logs, "an untraced sandbox must mark the trace incomplete")

    def test_vfork_clone_small_stack_no_tls_or_fd_leak(self) -> None:
        true_bin = shutil.which("true")
        if not true_bin:
            raise unittest.SkipTest("true binary not found")
        true_real = os.path.realpath(true_bin)

        c_src = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

struct linux_dirent64 {
    uint64_t d_ino;
    int64_t d_off;
    unsigned short d_reclen;
    unsigned char d_type;
    char d_name[];
};

static int count_open_fds_raw(void) {
    int dfd = (int)syscall(SYS_openat, AT_FDCWD, "/proc/self/fd", O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
    if (dfd < 0) {
        return -1;
    }
    char buf[4096];
    int count = 0;
    for (;;) {
        long n = syscall(SYS_getdents64, dfd, buf, sizeof(buf));
        if (n <= 0) {
            break;
        }
        long pos = 0;
        while (pos < n) {
            struct linux_dirent64 *d = (struct linux_dirent64 *)(buf + pos);
            if (strcmp(d->d_name, ".") != 0 && strcmp(d->d_name, "..") != 0) {
                count++;
            }
            pos += d->d_reclen;
        }
    }
    syscall(SYS_close, dfd);
    /* Subtract the temporary dfd itself. */
    return count - 1;
}

static int read_file_once(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        return -1;
    }
    char b[64];
    ssize_t n = read(fd, b, sizeof(b));
    close(fd);
    return n >= 0 ? 0 : -1;
}

struct child_ctx {
    int mode;
    const char *bin;
};

static int child_fn(void *arg) {
    struct child_ctx *c = (struct child_ctx *)arg;
    char *argv_abs[] = { (char *)c->bin, NULL };
    char *argv_path[] = { (char *)"true", NULL };
    char *argv_bad[] = { (char *)"/nonexistent-deptrace-vfork-test", NULL };
    if (c->mode == 0) {
        execv(c->bin, argv_abs);
    } else if (c->mode == 1) {
        execve(c->bin, argv_abs, environ);
    } else if (c->mode == 2) {
        execvp("true", argv_path);
    } else if (c->mode == 3) {
        execvpe("true", argv_path, environ);
    } else {
        int rc = execve("/nonexistent-deptrace-vfork-test", argv_bad, environ);
        if (rc == -1 && errno == ENOENT) {
            _exit(42);
        }
        _exit(99);
    }
    _exit(127);
}

int main(int argc, char **argv) {
    if (argc != 4) {
        return 2;
    }
    const char *file_a = argv[1];
    const char *file_b = argv[2];
    const char *true_bin = argv[3];

    if (read_file_once(file_a) != 0) {
        perror("read file_a");
        return 3;
    }

    int fd_before = count_open_fds_raw();
    if (fd_before < 0) {
        return 4;
    }

    /* 13.5 KiB stack matching Qt QProcess clone(CLONE_VM|CLONE_VFORK) */
    static unsigned char child_stack[13824] __attribute__((aligned(16)));

    for (int mode = 0; mode < 5; mode++) {
        struct child_ctx ctx = { .mode = mode, .bin = true_bin };
        int pid = clone(child_fn, child_stack + sizeof(child_stack),
                        CLONE_VM | CLONE_VFORK | SIGCHLD, &ctx);
        if (pid < 0) {
            perror("clone");
            return 10 + mode;
        }
        int status = 0;
        if (waitpid(pid, &status, 0) != pid) {
            perror("waitpid");
            return 20 + mode;
        }
        int expected = (mode == 4) ? 42 : 0;
        if (!WIFEXITED(status) || WEXITSTATUS(status) != expected) {
            fprintf(stderr, "mode %d unexpected status=0x%x\n", mode, status);
            return 30 + mode;
        }
    }

    if (read_file_once(file_b) != 0) {
        perror("read file_b");
        return 40;
    }

    int fd_after = count_open_fds_raw();
    printf("FDS=%d:%d\n", fd_before, fd_after);
    if (fd_after != fd_before) {
        fprintf(stderr, "parent FD count leaked: before=%d after=%d\n", fd_before, fd_after);
        return 50;
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory(prefix="macshell-w2-vfork-") as td:
            tdp = Path(td)
            src_c = tdp / "repro_vfork.c"
            bin_c = tdp / "repro_vfork"
            file_a = tdp / "file_a.txt"
            file_b = tdp / "file_b.txt"
            logdir = tdp / "logs"
            logdir.mkdir()
            src_c.write_text(c_src, encoding="utf-8")
            file_a.write_text("alpha\n", encoding="utf-8")
            file_b.write_text("beta\n", encoding="utf-8")

            r_cc = subprocess.run(
                ["gcc", "-O2", "-Wall", "-Wextra", "-Werror", str(src_c), "-o", str(bin_c)],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(r_cc.returncode, 0, r_cc.stdout + r_cc.stderr)

            env = _clean_env(tdp / "unused_cache", self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(logdir)
            r = subprocess.run(
                [str(bin_c), str(file_a), str(file_b), true_bin],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(r.returncode, 0, f"stdout={r.stdout!r} stderr={r.stderr!r}")
            m_fds = re.search(r"FDS=(\d+):(\d+)", r.stdout)
            self.assertIsNotNone(m_fds, f"missing FDS marker in {r.stdout!r}")
            assert m_fds is not None
            self.assertEqual(int(m_fds.group(1)), int(m_fds.group(2)), "parent FD count must remain unchanged across vfork+exec")

            log_files = sorted(logdir.glob("*.log"))
            self.assertGreaterEqual(len(log_files), 5, f"expected parent + child logs, got {log_files}")
            lines: list[str] = []
            for lf in log_files:
                lines.extend(lf.read_text(encoding="utf-8", errors="replace").splitlines())

            a_paths = {str(file_a), os.path.realpath(file_a)}
            b_paths = {str(file_b), os.path.realpath(file_b)}
            x_paths = {true_bin, true_real}
            self.assertTrue(any(ln.startswith("R ") and ln[2:] in a_paths for ln in lines), f"file_a missing in {lines}")
            self.assertTrue(any(ln.startswith("R ") and ln[2:] in b_paths for ln in lines), f"file_b missing after vfork+exec (g_in_hook TLS leak?): {lines}")
            self.assertTrue(any(ln.startswith("X ") and ln[2:] in x_paths for ln in lines), f"exec target {x_paths} missing in {lines}")
            self.assertFalse(any(ln.startswith("E ") for ln in lines), f"unexpected error records in {lines}")

    def test_mirror_nested_opt_in_mirrors_to_outer_without_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-w2-mirror-") as td:
            tdp = Path(td)
            repo = tdp / "repo"
            inner_cache = tdp / "inner_cache"
            outer_dt = tdp / "outer_dt"
            outer_dt.mkdir()
            (repo / "tests").mkdir(parents=True)
            (repo / "x").write_text("x-v1\n", encoding="utf-8")
            (repo / "y").write_text("y-v1\n", encoding="utf-8")
            (repo / "tests" / "test_nest_mirror.py").write_text(
                "import subprocess, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_read_both(self):\n"
                "        r1 = subprocess.run(['sh', '-c', 'cat x'], capture_output=True, text=True, check=True)\n"
                "        r2 = subprocess.run(['env', '-i', '/bin/sh', '-c', 'cat y'], capture_output=True, text=True, check=True)\n"
                "        self.assertEqual(r1.stdout.strip(), 'x-v1')\n"
                "        self.assertEqual(r2.stdout.strip(), 'y-v1')\n",
                encoding="utf-8",
            )
            env = _clean_env(inner_cache, self.so)
            env["LD_PRELOAD"] = self.so
            env["MACSHELL_DEPTRACE_DIR"] = str(outer_dt)
            env["MACSHELL_DEPTRACE_MIRROR_NESTED"] = "1"
            cmd = [
                sys.executable, "-B", str(CHECK_CACHE), "run-py",
                "--repo", str(repo),
                "--job-id", "py-test_nest_mirror.py",
                "--cache-policy", "auto",
                "--", "discover", "-s", "tests", "-p", "test_nest_mirror.py", "-v",
            ]
            r = subprocess.run(cmd, cwd=str(repo), env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

            entry = self._load_single_entry(inner_cache)
            self.assertTrue(entry.get("deptrace_used"))
            self.assertEqual(entry.get("tree_roots"), [], f"inner trace must stay clean: {entry.get('deptrace_force_dot_reasons')}")
            repo_files = set((entry.get("repo_files") or {}).keys())
            self.assertIn("x", repo_files)
            self.assertIn("y", repo_files)

            outer_lines: list[str] = []
            for lf in outer_dt.glob("*.log"):
                outer_lines.extend(lf.read_text(encoding="utf-8", errors="replace").splitlines())
            self.assertFalse(any("nested-deptrace" in ln for ln in outer_lines), f"unexpected nested-deptrace in {outer_lines}")
            x_real = os.path.realpath(repo / "x")
            y_real = os.path.realpath(repo / "y")
            self.assertTrue(any(ln == f"R {x_real}" or ln == f"R {repo / 'x'}" for ln in outer_lines), f"x not mirrored to outer_dt: {outer_lines}")
            self.assertTrue(any(ln == f"R {y_real}" or ln == f"R {repo / 'y'}" for ln in outer_lines), f"y (across env -i) not mirrored to outer_dt: {outer_lines}")

            # Non-fatal check: unwritable / missing MACSHELL_DEPTRACE_MIRROR_DIR must never break tracing.
            main_dt = tdp / "main_dt"
            main_dt.mkdir()
            env_nf = _clean_env(tdp / "unused_cache", self.so)
            env_nf["LD_PRELOAD"] = self.so
            env_nf["MACSHELL_DEPTRACE_DIR"] = str(main_dt)
            env_nf["MACSHELL_DEPTRACE_MIRROR_DIR"] = str(tdp / "does_not_exist" / "mirror")
            r_nf = subprocess.run(
                ["sh", "-c", "cat x"],
                cwd=str(repo),
                env=env_nf,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(r_nf.returncode, 0, r_nf.stderr)
            self.assertEqual(r_nf.stdout.strip(), "x-v1")
            main_lines = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in main_dt.glob("*.log"))
            self.assertTrue(f"R {x_real}" in main_lines or f"R {repo / 'x'}" in main_lines, main_lines)

    def test_path_with_newline_is_escaped_and_tracked_without_dot_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-w2-nl-") as td:
            repo = Path(td) / "repo"
            cache = Path(td) / "cache"
            (repo / "tests").mkdir(parents=True)
            nl_name = "line1\nline2%tok.txt"
            (repo / nl_name).write_text("nl-v1\n", encoding="utf-8")
            (repo / "tests" / "test_nl.py").write_text(
                "import subprocess, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_nl(self):\n"
                f"        nl = {nl_name!r}\n"
                "        r = subprocess.run(['sh', '-c', 'cat \"$1\"', '_', nl], capture_output=True, text=True, check=True)\n"
                "        self.assertEqual(r.stdout.strip(), 'nl-v1')\n",
                encoding="utf-8",
            )
            r1, hit1 = self._run_py_cached(repo, cache, "py-test_nl.py", "test_nl.py")
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertIsNone(hit1)
            entry = self._load_single_entry(cache)
            self.assertEqual(entry.get("tree_roots"), [], f"newline path caused dot root: {entry.get('deptrace_force_dot_reasons')}")
            self.assertIn(nl_name, entry.get("repo_files") or {})

            # Mutating the newline-named file must invalidate cache and fail
            (repo / nl_name).write_text("nl-v2\n", encoding="utf-8")
            r2, hit2 = self._run_py_cached(repo, cache, "py-test_nl.py", "test_nl.py")
            self.assertIsNone(hit2, "mutating newline-named file must MISS")
            self.assertNotEqual(r2.returncode, 0)


class CheckShWiringTests(unittest.TestCase):
    def test_stable_nodeb_hash_bucketing_moves_at_most_one_batch(self) -> None:
        check_text = CHECK_SH.read_text(encoding="utf-8")
        snippet = _extract_nodeb_snippet(check_text)
        base_files = [str(p) for p in sorted((ROOT / "tests").glob("test_*.mjs"))]
        self.assertGreaterEqual(len(base_files), 12)

        def run_bucketer(files: list[str]) -> dict[str, list[str]]:
            with tempfile.TemporaryDirectory(prefix="macshell-w2-nb-") as td:
                r = subprocess.run(
                    [sys.executable, "-B", "-c", snippet, td, *files],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=10,
                )
                batches: dict[str, list[str]] = {}
                for line in r.stdout.splitlines():
                    name = line.strip()
                    if name.startswith("nodeb-"):
                        batches[name] = (Path(td) / name).read_text(encoding="utf-8").splitlines()
                return batches

        b_before = run_bucketer(base_files)
        self.assertEqual(len(b_before), 8, f"expected 8 nodeb batches, got {sorted(b_before)}")

        mb_files = {
            os.path.basename(p) for p in (ROOT / "tests").glob("test_*.mjs")
            if "MacBar" in p.read_text(encoding="utf-8", errors="replace")
        }
        bar_buckets = set()
        for name, files in b_before.items():
            basenames = {os.path.basename(f) for f in files}
            if basenames & mb_files:
                bar_buckets.add(name)
                self.assertLessEqual(basenames, mb_files, f"{name} mixes MacBar and non-MacBar tests")
        self.assertEqual(bar_buckets, {"nodeb-1", "nodeb-2", "nodeb-3", "nodeb-4"})
        batched = {os.path.basename(f) for files in b_before.values() for f in files}
        isolated = set()
        for p in sorted((ROOT / "tests").glob("test_*.mjs")):
            if p.name in mb_files or p.name not in batched:
                continue
            src = p.read_text(encoding="utf-8", errors="replace")
            if "shell.qml" in src or "brightness.sh" in src:
                isolated.add(p.name)
        self.assertEqual(
            {os.path.basename(f) for f in b_before["nodeb-5"]},
            isolated,
            "shell.qml/brightness.sh tests must be grouped in their own nodeb-5 bucket",
        )
        for name in ("nodeb-6", "nodeb-7", "nodeb-8"):
            basenames = {os.path.basename(f) for f in b_before[name]}
            self.assertFalse(basenames & mb_files, f"{name} must not contain MacBar-touching tests")
            self.assertFalse(basenames & isolated, f"{name} must not contain shell/brightness tests")

        with tempfile.TemporaryDirectory(prefix="macshell-w2-newmjs-") as new_td:
            new_mjs = Path(new_td) / "zz_new.mjs"
            new_mjs.write_text("console.log('ok');\n", encoding="utf-8")
            b_after = run_bucketer(sorted([*base_files, str(new_mjs)]))
            self.assertEqual(len(b_after), 8)

            changed = [k for k in sorted(set(b_before) | set(b_after)) if b_before.get(k) != b_after.get(k)]
            self.assertLessEqual(len(changed), 1, f"expected <=1 changed nodeb batch, got {changed}")
            self.assertEqual(len(changed), 1)
            self.assertIn(str(new_mjs), b_after[changed[0]])

    def test_check_sh_dedup_policies_and_selftest_cacheable(self) -> None:
        src = CHECK_SH.read_text(encoding="utf-8")
        self.assertIn("CACHE_NEVER_JOBS=(", src)
        self.assertIn("CACHE_TREE_JOBS=(", src)
        self.assertIn("MACSHELL_DEPTRACE_LIB", src)
        self.assertIn("scripts/build-deptrace.sh", src)
        self.assertEqual(src.count("py-test_check_isolation.py"), 1, "NEVER job list must have a single source of truth")
        self.assertEqual(src.count("py-test_repo_invariants.py"), 1, "TREE job list must have a single source of truth")
        self.assertIsNone(re.search(r'\bNEVER\s*=\s*\{["\']', src), "duplicate NEVER set literal must be removed")
        self.assertIsNone(re.search(r'\bTREE\s*=\s*\{["\']', src), "duplicate TREE set literal must be removed")

        m_never = re.search(r"CACHE_NEVER_JOBS=\((.*?)\)", src, re.S)
        self.assertIsNotNone(m_never)
        assert m_never is not None
        self.assertNotIn("test_r3_wave5_check_cache", m_never.group(1))
        self.assertNotIn("test_r4_wave1_cache_soundness", m_never.group(1))

        # Check R4-PERF-006 split wiring
        self.assertIn("test_ai4_wave2_spotlight_scale", src)


if __name__ == "__main__":
    unittest.main()
