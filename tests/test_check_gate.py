"""Guards the R3-Batch 6 gate hardening in scripts/check.sh so it cannot silently regress.

These are string-level wiring checks on purpose: the gate itself is shell, and the failures they
prevent (a missing tool reported as green, an untested .frag, no JS syntax gate, the E2E suite
skipped without a trace) only ever reappear by editing scripts/check.sh.
"""
from pathlib import Path
import concurrent.futures
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout

from strict_timing import STRICT_TIMING, parse_time_factor

ROOT = Path(__file__).resolve().parents[1]
CHECK = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")


_CHECK_CACHE_MOD = None


def _load_check_cache():
    global _CHECK_CACHE_MOD
    if _CHECK_CACHE_MOD is not None:
        return _CHECK_CACHE_MOD
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(
        "macshell_gate_check_cache", ROOT / "scripts" / "check-cache.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _CHECK_CACHE_MOD = mod
    return mod


def _extract_bash_function(src: str, name: str) -> str:
    m = re.search(rf"^{re.escape(name)}\(\)\s*\{{.*?\n\}}", src, re.M | re.S)
    if m is None:
        raise AssertionError(f"could not locate bash function {name}() in scripts/check.sh")
    return m.group(0)


def _write_qmllint_flags(repo: Path) -> None:
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "scripts" / "qmllint-flags.txt", repo / "scripts" / "qmllint-flags.txt")


def _run_dx5_qmllint(mode: str, extra_env: dict | None = None) -> dict:
    script = (
        "import importlib.util, json, os, sys, unittest\n"
        "from pathlib import Path\n"
        "ROOT = Path(sys.argv[1]); mode = sys.argv[2]\n"
        "spec = importlib.util.spec_from_file_location('dx5_qmllint', ROOT / 'tests' / 'test_dx5_track_a_qmllint.py')\n"
        "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)\n"
        "if mode in ('missing', 'strict'):\n"
        "    mod.QMLLINT = '/nonexistent/qmllint'\n"
        "    mod.shutil.which = lambda *a, **k: None\n"
        "if mode == 'gate':\n"
        "    def fail_lint():\n"
        "        raise AssertionError('qmllint must not run under MACSHELL_GATE=1')\n"
        "    mod.qmllint_bin = fail_lint\n"
        "suite = unittest.defaultTestLoader.loadTestsFromModule(mod)\n"
        "res = unittest.TestResult()\n"
        "suite.run(res)\n"
        "print(json.dumps({'ran': res.testsRun, 'failures': len(res.failures), 'errors': len(res.errors), "
        "'skipped': len(res.skipped), 'messages': [m for _, m in res.skipped] + [m for _, m in res.failures] + [m for _, m in res.errors]}))\n"
    )
    env = {k: v for k, v in os.environ.items() if k not in ("MACSHELL_GATE", "MACSHELL_STRICT")}
    env.update(extra_env or {})
    r = subprocess.run(
        [sys.executable, "-B", "-c", script, str(ROOT), mode],
        capture_output=True, text=True, env=env, timeout=30 if STRICT_TIMING else 90,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def _run_isolated_method(test, method_name: str) -> subprocess.CompletedProcess:
    import inspect
    preamble = (
        "import importlib.util, json, os, pickle, sys, tempfile, unittest\n"
        "from pathlib import Path\n"
        "from types import SimpleNamespace\n"
        "ROOT = Path(sys.argv[1])\n"
        "_CHECK_CACHE_MOD = None\n"
    )
    script = "\n".join([
        preamble,
        inspect.getsource(_load_check_cache),
        "class _IsolatedCase(unittest.TestCase):",
        inspect.getsource(getattr(test, method_name)),
        f'_IsolatedCase("run").{method_name}()',
    ])
    return subprocess.run(
        [sys.executable, "-B", "-c", script, str(ROOT)],
        capture_output=True,
        text=True,
        timeout=60 if STRICT_TIMING else 180,
    )


class RetryAloneTest(unittest.TestCase):
    """Laptop only: a second, lone run decides about a failed job, and a real failure stays one."""

    def retry(self, results, second=0, **env):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = Path(tmp) / "jobs"
            jobs.mkdir()
            (Path(tmp) / "joblist").write_text("".join(f"{n}\n" for n in results), encoding="utf-8")
            for name, rc in results.items():
                (jobs / f"{name}.rc").write_text(f"{rc}\n", encoding="utf-8")
                (jobs / f"{name}.log").write_text(f"first log of {name}\n", encoding="utf-8")
            script = "\n".join([
                "work=$1; second=$2; declare -A cache_hit_jobs=()",
                'run_one_job() { ( echo "$second" > "$work/jobs/$1.rc"; exit "$second" ) & last_job_pid=$!; }',
                _extract_bash_function(CHECK, "retry_alone"), "retry_alone"])
            r = subprocess.run(["bash", "-c", script, "_", tmp, str(second)], capture_output=True, text=True, timeout=30,
                               env={"PATH": os.environ["PATH"], **env})
            self.assertEqual(r.stderr, "")
            return r.stdout, {n: int((jobs / f"{n}.rc").read_text()) for n in results}

    def test_off_by_default(self):
        self.assertEqual(self.retry({"py-a.py": 1}), ("", {"py-a.py": 1}))

    def test_second_run_decides_and_is_reported(self):
        jobs = {"py-a.py": 1, "pym-b.C": 0, "node-d.mjs": 1}
        out, rcs = self.retry(jobs, MACSHELL_RETRY_ALONE="1")
        self.assertEqual(rcs, {**jobs, "py-a.py": 0})
        self.assertIn("first log of py-a.py", out)
        self.assertEqual(re.findall("RETRIED ALONE: .*", out), ["RETRIED ALONE: py-a.py (exit 0)"])
        self.assertEqual(self.retry(jobs, second=1, MACSHELL_RETRY_ALONE="1")[1], jobs)

    def test_many_failures_are_not_retried(self):
        jobs = {f"py-{i}.py": 1 for i in range(11)}
        self.assertEqual(self.retry(jobs, MACSHELL_RETRY_ALONE="1"), ("", jobs))


class PreflightTest(unittest.TestCase):
    """check.sh stops at once where it cannot pass, e.g. in a laptop-run mirror (Item 1690)."""

    TOOLS = ("git", "python3", "node", "bwrap", "dbus-daemon", "quickshell")

    def run_check(self, *, git_repo=True, without=(), prefix=(), extra=(), args=()):
        with tempfile.TemporaryDirectory() as tmp:
            repo, tools = Path(tmp) / "repo", Path(tmp) / "bin"
            (repo / "scripts").mkdir(parents=True)
            shutil.copy(ROOT / "scripts" / "check.sh", repo / "scripts")
            tools.mkdir()
            for name in ("bash", "dirname", "uname", "git"):
                (tools / name).symlink_to(shutil.which(name))
            for name in self.TOOLS:
                if name != "git":
                    (tools / name).symlink_to("/bin/true")
            # the first thing after the preflight: proves that it let the run through
            (tools / "worker-job").write_text("#!/bin/sh\necho passed preflight\n", encoding="utf-8")
            (tools / "worker-job").chmod(0o755)
            if git_repo:
                subprocess.run(["git", "init", "-q", str(repo)], check=True)
            for name in without:
                (tools / name).unlink()
            for name in extra:
                (tools / name).symlink_to("/bin/true")
            (repo / "scripts/check-container").mkdir()
            (repo / "scripts/check-container/run.sh").write_text('echo container "$@"\n', encoding="utf-8")
            env = {"PATH": str(tools), "HOME": tmp, "GIT_CEILING_DIRECTORIES": tmp}
            start = time.monotonic()
            r = subprocess.run([*prefix, shutil.which("bash"), str(repo / "scripts/check.sh"), *args], env=env,
                               capture_output=True, text=True, timeout=30)
            return r, time.monotonic() - start

    def assert_stops(self, missing, **kw):
        r, took = self.run_check(**kw)
        self.assertEqual((r.returncode, r.stdout), (3, ""), r.stderr)
        self.assertEqual(re.findall(r"^  - (.*)$", r.stderr, re.M), missing)
        self.assertIn("worker-job --local --kind test", r.stderr)
        if STRICT_TIMING:
            self.assertLess(took, 1.0)

    def test_complete_checkout_passes(self):
        r, _ = self.run_check()
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "passed preflight\n", ""))

    def test_mirror_without_git_stops(self):
        self.assert_stops(["git repository (.git)"], git_repo=False)

    def test_other_distro_with_docker_runs_the_gate_in_the_container(self):
        r, _ = self.run_check(git_repo=False, without=["quickshell"], extra=["docker"], args=["--strict"])
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "container --strict\n", ""))

    def test_docker_changes_nothing_on_arch_or_with_all_tools(self):
        self.assert_stops(["quickshell"], without=["quickshell"], extra=["docker", "pacman"])
        r, _ = self.run_check(extra=["docker"])
        self.assertEqual((r.returncode, r.stdout), (0, "passed preflight\n"))

    def test_each_missing_tool_is_named(self):
        for tool in self.TOOLS:
            with self.subTest(tool):
                self.assert_stops([tool], without=[tool])

    def test_missing_qt_tools_are_named(self):
        # both are also looked up by absolute path, so that directory has to go
        self.assert_stops(["qsb", "qml6"], prefix=[shutil.which("bwrap"), "--dev-bind", "/", "/", "--tmpfs", "/usr/lib/qt6/bin"])


class CheckGateWiringTest(unittest.TestCase):
    def test_strict_mode_turns_missing_tools_into_failures(self):
        self.assertIn("--strict", CHECK)
        self.assertIn("MACSHELL_STRICT", CHECK)
        self.assertIn("require_tool()", CHECK)
        for tool in ("shellcheck", "luac", "qsb", "qmllint", "node"):
            self.assertIn(f"require_tool {tool}", CHECK, f"{tool} must fail under --strict when missing")

    def test_python_and_shader_sets_include_untracked_files(self):
        self.assertGreaterEqual(
            CHECK.count("git ls-files -z --cached --others --exclude-standard"),
            3,
            "python/shader/qml file sets must include untracked files",
        )
        # Extensionless helpers are discovered via their shebang, not a hardcoded path list.
        self.assertIn("*python*)", CHECK)
        self.assertNotIn(
            "for f in MacShell/assets/mac-discord-ctl MacShell/assets/mac-earbuds-ctl",
            CHECK,
            "extensionless python helpers must be discovered by shebang scan",
        )

    def test_shader_qsb_gaps_are_hard_failures(self):
        self.assertIn("missing .qsb for", CHECK)
        self.assertIn("orphaned .qsb without source", CHECK)
        self.assertNotIn('[ -f "$f.qsb" ] || continue', CHECK)

    def test_js_syntax_gate_strips_qml_pragma(self):
        self.assertIn("node --check", CHECK)
        self.assertIn(r"\.(pragma|import)", CHECK)

    def test_qmllint_reports_type_categories(self):
        flags_text = (ROOT / "scripts" / "qmllint-flags.txt").read_text(encoding="utf-8")
        for category in ("missing-property", "missing-type", "unresolved-type", "incompatible-type"):
            self.assertNotIn(f"--{category} disable", flags_text, f"--{category} must not be disabled globally")
            self.assertIn(f"--{category} warning", flags_text)
        self.assertIn("id-shadows-member", CHECK)
        self.assertIn("scripts/qmllint-flags.txt", CHECK)

    def test_qmllint_flags_single_source_and_dx5_test_delegation(self):
        flags_file = ROOT / "scripts" / "qmllint-flags.txt"
        self.assertTrue(flags_file.is_file())
        tokens = []
        for line in flags_file.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                tokens.extend(line.split())
        self.assertIn("--missing-property", tokens)
        self.assertEqual(tokens[tokens.index("--missing-property") + 1], "warning")
        self.assertIn("scripts/qmllint-flags.txt", CHECK)
        self.assertNotIn("local ql_flags=(\n", CHECK, "scripts/check.sh must not keep a private qmllint flag list")

        spec = importlib.util.spec_from_file_location(
            "macshell_dx5_qmllint_parity", ROOT / "tests" / "test_dx5_track_a_qmllint.py"
        )
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.FLAGS, tokens, "tests/test_dx5_track_a_qmllint.py must load the shared flags")

        res_missing = _run_dx5_qmllint("missing")
        self.assertEqual(
            (res_missing["ran"], res_missing["failures"], res_missing["errors"], res_missing["skipped"]),
            (2, 0, 0, 1),
            res_missing,
        )
        self.assertIn("qmllint (qt6-declarative) not found", " ".join(res_missing["messages"]))

        res_strict = _run_dx5_qmllint("strict", {"MACSHELL_STRICT": "1"})
        self.assertEqual(
            (res_strict["ran"], res_strict["failures"], res_strict["errors"], res_strict["skipped"]),
            (2, 1, 0, 0),
            res_strict,
        )
        self.assertIn("qmllint (qt6-declarative) not found", " ".join(res_strict["messages"]))

        res_gate = _run_dx5_qmllint("gate", {"MACSHELL_GATE": "1"})
        self.assertEqual(
            (res_gate["ran"], res_gate["failures"], res_gate["errors"], res_gate["skipped"]),
            (2, 0, 0, 1),
            res_gate,
        )
        self.assertIn("covered by sharded cached qmllint step in scripts/check.sh", " ".join(res_gate["messages"]))

    def test_shellcheck_is_stricter_than_error_only(self):
        self.assertIn("shellcheck -S warning", CHECK)
        self.assertNotIn("shellcheck -S error", CHECK)

    def test_e2e_is_visible_and_runs_every_script_when_enabled(self):
        self.assertIn("MACSHELL_E2E", CHECK)
        self.assertIn("SKIPPED (not enabled)", CHECK)
        self.assertIn("tests/e2e/*.sh", CHECK)
        self.assertIn('echo "FAILED: MACSHELL_E2E=1 but gpu-job is not installed"', CHECK)
        self.assertIn("exit 77", CHECK)
        # Already wired as its own rendered step; running it twice would double GPU work.
        self.assertIn("tests/e2e/settings-scroll.sh) continue", CHECK)

    def test_result_and_shellcheck_caches_respect_nocache_and_verify_counts(self):
        self.assertIn("MACSHELL_CHECK_NOCACHE", CHECK)
        self.assertIn("scripts/check-cache.py", CHECK)
        self.assertIn("tests/run-all.mjs", CHECK)
        self.assertIn("node test file count mismatch", CHECK)
        self.assertIn("python test count mismatch", CHECK)
        self.assertIn("cache summary:", CHECK)

    def test_cold_lpt_orders_heavy_jobs_without_times_file(self):
        fn = _extract_bash_function(CHECK, "lpt_order_jobs")
        self.assertNotIn("NR == FNR", fn, "NR == FNR breaks when times file is empty or /dev/null")

        jobs = [
            "node-a_fast.mjs",
            "node-test_hillclimb_wave5_desktop.mjs",
            "py-a_fast.py",
            "py-test_r2_wave10_allowlist_mutations.py",
            "pym-test_repo_invariants.RepoInvariantsTest.test_macshell_and_maclock_configs_isolated",
        ]
        expected_cold_head = [
            "pym-test_repo_invariants.RepoInvariantsTest.test_macshell_and_maclock_configs_isolated",
            "py-test_r2_wave10_allowlist_mutations.py",
            "node-test_hillclimb_wave5_desktop.mjs",
        ]

        with tempfile.TemporaryDirectory(prefix="macshell-gate-lpt-") as td:
            root = Path(td)
            main_list = root / "main_list"
            main_list.write_text("\n".join(jobs) + "\n", encoding="utf-8")
            empty_times = root / "empty.times"
            empty_times.write_text("", encoding="utf-8")
            missing_times = root / "does_not_exist.times"
            warm_times = root / "warm.times"
            warm_times.write_text("35.0 node-a_fast.mjs\n1.0 py-test_r2_wave10_allowlist_mutations.py\n", encoding="utf-8")

            cases = (
                ("devnull", "/dev/null"),
                ("unset", ""),
                ("empty", str(empty_times)),
                ("missing", str(missing_times)),
                ("warm", str(warm_times)),
            )
            script = [fn, "set -e"]
            for label, tpath in cases:
                out_file = root / f"order_{label}"
                script.append(f'lpt_order_jobs {tpath!r} {str(main_list)!r} {str(out_file)!r}')
            r = subprocess.run(
                ["bash", "-c", "\n".join(script)],
                capture_output=True,
                text=True,
                timeout=10 if STRICT_TIMING else 30,
            )
            self.assertEqual(r.returncode, 0, r.stderr)

            for label, _ in cases[:4]:
                out_file = root / f"order_{label}"
                ordered = [ln for ln in out_file.read_text(encoding="utf-8").splitlines() if ln]
                self.assertEqual(ordered[:3], expected_cold_head, f"cold LPT failed for {label}: {ordered}")
                self.assertEqual(set(ordered), set(jobs))

            warm_out = root / "order_warm"
            warm_ordered = [ln for ln in warm_out.read_text(encoding="utf-8").splitlines() if ln]
            self.assertEqual(warm_ordered[0], "node-a_fast.mjs")
            self.assertEqual(
                warm_ordered[1],
                "pym-test_repo_invariants.RepoInvariantsTest.test_macshell_and_maclock_configs_isolated",
            )
            self.assertEqual(warm_ordered[-1], "py-test_r2_wave10_allowlist_mutations.py")

    def test_parse_node_batch_ran_handles_missing_newline_and_splices(self):
        fn = _extract_bash_function(CHECK, "parse_node_batch_ran")
        with tempfile.TemporaryDirectory(prefix="macshell-gate-nbr-") as td:
            root = Path(td)
            cases = [
                ("clean", "ok\nNODE_BATCH_RAN 14 files\n", "14"),
                ("no_newline_prefix", "AssertionError: expected x to equal yNODE_BATCH_RAN 7 files\n", "7"),
                (
                    "macbar_splice",
                    "  '    readonly property bool capLNODE_BATCH_RAN 16 files\n"
                    'og: Quickshell.env("MACSHELL_CAPLOG") === "1"\\n\' +\n',
                    "16",
                ),
                ("multiple_takes_last", "NODE_BATCH_RAN 2 files\nerrNODE_BATCH_RAN 9 files\n", "9"),
                ("missing_marker_fails_closed", "Fatal error: aborted mid-batch\n", "0"),
            ]
            paths = []
            for name, content, _expected in cases:
                p = root / f"{name}.log"
                p.write_text(content, encoding="utf-8")
                paths.append(str(p))
            missing = root / "nonexistent.log"
            paths.append(str(missing))
            harness = f'{fn}\nfor p in "$@"; do parse_node_batch_ran "$p"; done'
            r = subprocess.run(
                ["bash", "-c", harness, "_", *paths],
                capture_output=True,
                text=True,
                timeout=10 if STRICT_TIMING else 30,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stderr, "")
            got = r.stdout.splitlines()
            expected_all = [expected for _n, _c, expected in cases] + ["0"]
            self.assertEqual(got, expected_all)

    def test_scheduler_pool_completes_all_jobs_with_zero_exit_missing(self):
        run_one = _extract_bash_function(CHECK, "run_one_job")
        self.assertIn(
            '< /dev/null > "$work/jobs/$name.log" 2>&1 &',
            run_one,
            "run_one_job must redirect stdin from /dev/null so jobs cannot drain scheduler FDs",
        )
        pool_fn = _extract_bash_function(CHECK, "run_main_pool")
        self.assertIn("mapfile -t", pool_fn, "run_main_pool must load the queue before spawning jobs")
        self.assertNotIn('done < "$work/order"', CHECK)
        self.assertNotIn('done < "$work/low_order"', CHECK)
        self.assertNotIn('done < "$work/quiet_order"', CHECK)

        with tempfile.TemporaryDirectory(prefix="macshell-gate-sched-") as td:
            work = Path(td)
            (work / "jobs").mkdir()
            (work / "bg").mkdir()
            (work / "bg" / "static.run").write_text("", encoding="utf-8")

            # Mix passing, failing (rc=1/2/3), and stdin-draining jobs (reproducing the Block-1 abort).
            job_specs = []
            for i in range(1, 13):
                if i % 6 == 0:
                    job_specs.append((f"job-stdin-{i:02d}", 0))
                elif i % 4 == 0:
                    job_specs.append((f"job-fail-{i:02d}", (i % 3) + 1))
                else:
                    job_specs.append((f"job-ok-{i:02d}", 0))

            order = work / "order"
            order.write_text("\n".join(name for name, _ in job_specs) + "\n", encoding="utf-8")

            harness = f"""
work={str(work)!r}
njobs=4
{pool_fn}
run_one_job() {{
    local name=$1 slot=$2
    mkdir "$work/$slot"
    (
        case "$name" in
            job-stdin-*)
                if IFS= read -r data; then rc=99; else rc=0; fi
                ;;
            job-fail-*)
                idx=${{name#job-fail-}}
                rc=$(( (10#$idx % 3) + 1 ))
                ;;
            *)
                rc=0
                ;;
        esac
        echo "$rc" > "$work/jobs/$name.rc"
        exit "$rc"
    ) < /dev/null > "$work/jobs/$name.log" 2>&1 &
    printf '%s\n' "$!" >> "$work/jobpids"
    last_job_pid=$!
}}
(
    sleep {0.01 if STRICT_TIMING else 0.1}
    rm -f -- "$work/bg/static.run"
) &
bg_cleaner=$!
run_main_pool "$work/order"
wait "$bg_cleaner" || true
"""
            r = subprocess.run(
                ["bash", "-c", harness],
                capture_output=True,
                text=True,
                timeout=30 if STRICT_TIMING else 90,
            )
            self.assertEqual(r.returncode, 0, f"scheduler failed: stdout={r.stdout!r} stderr={r.stderr!r}")

            missing = []
            for name, expected_rc in job_specs:
                rc_file = work / "jobs" / f"{name}.rc"
                if not rc_file.is_file():
                    missing.append(name)
                    continue
                got_rc = int(rc_file.read_text(encoding="utf-8").strip())
                self.assertEqual(got_rc, expected_rc, f"{name}: expected rc={expected_rc}, got {got_rc}")
            self.assertEqual(missing, [], f"scheduler left jobs unlaunched (exit missing): {missing}")

    def test_early_never_cache_jobs_are_reaped_before_quiet_tail_and_results(self):
        # Gate-self jobs start before the scheduler, so their pids must be tracked and reaped explicitly; without
        # the reap a fast warm run reads `.rc` files of still-running jobs and reports "exit missing".
        m_start = re.search(r"^never_started=\(\)\n.*?^done\n", CHECK, re.M | re.S)
        self.assertIsNotNone(m_start, "could not locate the early CACHE_NEVER_JOBS start block in scripts/check.sh")
        assert m_start is not None
        start_block = m_start.group(0)
        self.assertIn('never_pids+=("$last_job_pid")', start_block, "early never-cache jobs must record their pid")
        self.assertIn('py-*) [ -f "tests/${name#py-}" ] || continue ;;', start_block)
        self.assertIn("*) continue ;;", start_block, "only per-module jobs may start before $work/args exists")

        sched_at = CHECK.index('wait "$sched" || true')
        tail_at = CHECK.index("( run_quiet_tail )")
        self.assertLess(sched_at, tail_at)
        self.assertIn('for pid in "${never_pids[@]}"; do', CHECK[sched_at:tail_at], "reap must follow the pool wait")
        self.assertLess(
            CHECK.index('for pid in "${never_pids[@]}"; do'),
            CHECK.index('step "node tests"'),
            "reaping must happen before job `.rc` files are read back",
        )
        self.assertIn('"${never_pids[@]}"', _extract_bash_function(CHECK, "cleanup"), "cleanup must stop them too")

        m_wait = re.search(
            r'^for pid in "\$\{never_pids\[@\]}"; do\n    wait "\$pid" 2>/dev/null \|\| true\ndone\n',
            CHECK,
            re.M,
        )
        self.assertIsNotNone(m_wait, "could not locate the never_pids reap loop in scripts/check.sh")
        assert m_wait is not None

        with tempfile.TemporaryDirectory(prefix="macshell-gate-never-") as td:
            work = Path(td) / "work"
            (work / "jobs").mkdir(parents=True)
            (Path(td) / "tests").mkdir()
            for mod in ("check_gate.py", "check_isolation.py"):
                (Path(td) / "tests" / mod).write_text("", encoding="utf-8")
            harness = f"""
cd {td!r}
work={str(work)!r}
CACHE_NEVER_JOBS=(py-check_gate.py py-check_isolation.py nodeb-1 pyb-shard-rest)
run_one_job() {{
    ( echo 0 > "$work/jobs/$1.rc" ) &
    last_job_pid=$!
}}
{start_block}
{m_wait.group(0)}for pid in "${{never_pids[@]}}"; do
    kill -0 "$pid" 2>/dev/null && echo "unreaped $pid"
done
echo "started=${{#never_started[@]}} pids=${{#never_pids[@]}}"
"""
            r = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, timeout=30 if STRICT_TIMING else 90)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("started=2 pids=2", r.stdout, "only py-* never jobs may start early")
            self.assertNotIn("unreaped", r.stdout, "the reap must collect every early job's pid")
            for name in ("py-check_gate.py", "py-check_isolation.py"):
                self.assertTrue((work / "jobs" / f"{name}.rc").is_file(), f"{name} never ran")

    def test_quiet_tail_includes_load_sensitive_ai6_timing_jobs_and_solo_node_job(self):
        quiet_fn = _extract_bash_function(CHECK, "is_quiet_job")
        required_quiet = (
            "py-test_ai6_wave7_spotlight_perf.py",
            "py-test_ai6_wave1_notif_fifo.py",
            "py-test_ai8_wave2_semantic_simd.py",
            "py-test_ai8_wave3_spotlight_perf_safety.py",
            "node-test_ai6_wave8_qml_clients.mjs",
        )
        non_quiet_jobs = ("py-test_check_gate.py", "nodeb-1")
        harness = (
            f'{quiet_fn}\n'
            'for j in "$@"; do if is_quiet_job "$j"; then echo "quiet $j"; else echo "notquiet $j"; fi; done'
        )
        r = subprocess.run(
            ["bash", "-c", harness, "_", *required_quiet, *non_quiet_jobs],
            capture_output=True,
            text=True,
            timeout=10 if STRICT_TIMING else 30,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        verdicts = {line.split(" ", 1)[1]: line.split(" ", 1)[0] for line in r.stdout.splitlines()}
        for job in required_quiet:
            self.assertEqual(verdicts.get(job), "quiet", f"{job} must be classified as a quiet-tail job")
        for non_quiet in non_quiet_jobs:
            self.assertEqual(verdicts.get(non_quiet), "notquiet", f"{non_quiet} must not be classified as quiet")

        m = re.search(r"python3 -B -c '(import hashlib, os, re, sys.*?)' \"\$work/args\"", CHECK, re.S)
        self.assertIsNotNone(m, "could not locate nodeb batch snippet in scripts/check.sh")
        assert m is not None
        with tempfile.TemporaryDirectory(prefix="macshell-gate-nodeb-") as td:
            import io
            root = Path(td)
            sample_bar = root / "test_sample_macbar.mjs"
            sample_shell = root / "test_sample_shell.mjs"
            sample_bar.write_text('// MacBar\n', encoding="utf-8")
            sample_shell.write_text('// shell.qml\n', encoding="utf-8")
            node_files = [
                str(ROOT / "tests" / "test_ai6_wave8_qml_clients.mjs"),
                str(sample_bar),
                str(sample_shell),
            ]
            old_argv = sys.argv
            old_stdout = sys.stdout
            buf = io.StringIO()
            sys.argv = ["-c", td, *node_files]
            sys.stdout = buf
            try:
                exec(compile(m.group(1), "<nodeb>", "exec"), {"__name__": "__main__"})
            finally:
                sys.argv = old_argv
                sys.stdout = old_stdout
            emitted = [ln.strip() for ln in buf.getvalue().splitlines() if ln.strip()]
            self.assertIn(
                "node-test_ai6_wave8_qml_clients.mjs",
                emitted,
                "test_ai6_wave8_qml_clients.mjs must be emitted as a solo named Node job",
            )
            for p in root.glob("nodeb-*"):
                contents = p.read_text(encoding="utf-8")
                self.assertNotIn(
                    "test_ai6_wave8_qml_clients.mjs",
                    contents,
                    f"test_ai6_wave8_qml_clients.mjs must not be placed in parallel bucket {p.name}",
                )
                self.assertIn("test_sample_macbar.mjs", contents)
                self.assertIn("test_sample_shell.mjs", contents)


    def test_shellcheck_failure_fails_shell_syntax_gate(self):
        m = re.search(r'^step "shell syntax"\n(.*?)(?=^step "lua syntax")', CHECK, re.M | re.S)
        self.assertIsNotNone(m, "shell syntax step must exist")
        assert m is not None
        self.assertIn("bg_show shellcheck", m.group(1))
        bg_start = _extract_bash_function(CHECK, "bg_start")
        bg_show = _extract_bash_function(CHECK, "bg_show")
        sc_fn = _extract_bash_function(CHECK, "bg_shellcheck")
        with tempfile.TemporaryDirectory(prefix="macshell-gate-shellcheck-") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            (repo / "bad.sh").write_text("#!/bin/sh\necho $unquoted\n", encoding="utf-8")
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_sc = fake_bin / "shellcheck"
            fake_sc.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo \"shellcheck 9.9\"; exit 0; fi\n"
                "echo \"In bad.sh line 2:\"\n"
                "echo \"echo $unquoted # SC2086\"\n"
                "exit 1\n",
                encoding="utf-8",
            )
            fake_sc.chmod(0o755)
            work = root / "work"
            (work / "bg").mkdir(parents=True)
            cache_dir = root / "cache"
            cache_dir.mkdir()
            harness = (
                f"work={str(work)!r}\n"
                f"cache_base={str(cache_dir)!r}\n"
                "sh_files='bad.sh'\n"
                "njobs=1\n"
                "fail=0\n"
                "bg_pids=()\n"
                f"{bg_start}\n{bg_show}\n{sc_fn}\n"
                "bg_start shellcheck\n"
                "bg_show shellcheck\n"
                "exit \"$fail\"\n"
            )
            env = dict(os.environ)
            env["MACSHELL_CHECK_NOCACHE"] = "1"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
            r = subprocess.run(
                ["bash", "-c", harness], cwd=repo, env=env,
                capture_output=True, text=True, timeout=30 if STRICT_TIMING else 90,
            )
            self.assertNotEqual(r.returncode, 0, "shellcheck failure must fail the gate")
            self.assertIn("SC2086", r.stdout, "bg_show shellcheck must surface the warning output")

    def test_qmllint_shard_warnings_parsed_once_and_warm_reports_preserved(self):
        fn = _extract_bash_function(CHECK, "bg_qmllint")
        with tempfile.TemporaryDirectory(prefix="macshell-gate-qmllint-shard-") as td:
            root = Path(td)
            repo = root / "repo"
            (repo / "MacShell").mkdir(parents=True)
            _write_qmllint_flags(repo)
            (repo / "MacShell" / "CompA.qml").write_text(
                "import QtQuick\nItem {}\n", encoding="utf-8"
            )
            (repo / "MacShell" / "CompB.qml").write_text(
                "import QtQuick\nItem {}\n", encoding="utf-8"
            )
            (repo / "MacShell" / "qmldir").write_text(
                "module MacShell\nCompA 1.0 CompA.qml\nCompB 1.0 CompB.qml\n",
                encoding="utf-8",
            )
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_git = fake_bin / "git"
            fake_git.write_text(
                "#!/bin/sh\n"
                "dep=0\n"
                "for a in \"$@\"; do\n"
                "    if [ \"$a\" = \"qmldir\" ]; then dep=1; fi\n"
                "done\n"
                "printf 'MacShell/CompA.qml\\0MacShell/CompB.qml\\0'\n"
                "if [ \"$dep\" = 1 ]; then printf 'MacShell/qmldir\\0'; fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_git.chmod(0o755)
            lint_log = root / "lint.log"
            fake_qmllint = root / "fake-qmllint"
            fake_qmllint.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo \"qmllint 9.9\"; exit 0; fi\n"
                "seen=0\n"
                "for a in \"$@\"; do\n"
                "    if [ \"$a\" = \"--\" ]; then seen=1; continue; fi\n"
                "    if [ \"$seen\" = 1 ]; then\n"
                f"        printf '%s\\n' \"$a\" >> {str(lint_log)!r}\n"
                "        case \"$a\" in\n"
                "            *CompA.qml) printf 'Warning: %s:2:5: bad prop [missing-property]\\n    Foo {}\\n    ^^^\\n' \"$a\";;\n"
                "            *CompB.qml) printf 'Warning: %s:2:5: bad type [missing-type]\\n    Bar {}\\n    ^^^\\n' \"$a\";;\n"
                "        esac\n"
                "    fi\n"
                "done\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_qmllint.chmod(0o755)
            fn = fn.replace(
                "qmllint=/usr/lib/qt6/bin/qmllint", f"qmllint={str(fake_qmllint)!r}", 1
            )
            work = root / "work"
            (work / "bg").mkdir(parents=True)
            cache_dir = root / "cache"
            cache_dir.mkdir()
            list_file = root / "list"
            outlog = root / "out.log"
            harness = (
                f"work={str(work)!r}\n"
                f"cache_base={str(cache_dir)!r}\n"
                f"list_file={str(list_file)!r}\n"
                "njobs=1\n"
                "fail=0\n"
                f"{fn}\n"
                f"printf '===RUN1===\\n' >> {str(outlog)!r}\n"
                f"bg_qmllint >> {str(outlog)!r} 2>&1\n"
                f"printf '===RUN2===\\n' >> {str(lint_log)!r}\n"
                f"printf '===RUN2===\\n' >> {str(outlog)!r}\n"
                f"bg_qmllint >> {str(outlog)!r} 2>&1\n"
                "exit \"$fail\"\n"
            )
            env = dict(os.environ)
            env.pop("MACSHELL_CHECK_NOCACHE", None)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
            r = subprocess.run(
                ["bash", "-c", harness], cwd=repo, env=env,
                capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180,
            )
            self.assertEqual(r.returncode, 1, "a [missing-property] fails the gate, also from the warm cache")
            out_text = outlog.read_text(encoding="utf-8")
            self.assertIn("===RUN1===", out_text)
            first, second = out_text.split("===RUN2===", 1)
            self.assertIn("qmllint: 2 ran, 0 cached", first)
            self.assertIn("qmllint: 0 ran, 2 cached", second)
            for segment in (first, second):
                self.assertIn("FAILED: qmllint [missing-property]", segment)
                self.assertIn("reported (non-fatal", segment)
                self.assertRegex(segment, r"1 \[missing-property\]")
                self.assertRegex(segment, r"1 \[missing-type\]")
                self.assertNotRegex(segment, r"[2-9] \[missing-property\]")
                self.assertNotRegex(segment, r"[2-9] \[missing-type\]")
                warning = "Warning: MacShell/CompA.qml:2:5: bad prop [missing-property]"
                self.assertEqual(segment.count(warning), 1, segment)
                self.assertLess(
                    segment.index(warning), segment.index("FAILED: qmllint [missing-property]"),
                    "concrete [missing-property] warning must be printed before the budget failure",
                )
            self.assertNotIn("CompB.qml", lint_log.read_text(encoding="utf-8").split("===RUN2===", 1)[1])
            cache_files = sorted((cache_dir / "qmllint").glob("out-*.ok"))
            self.assertEqual(len(cache_files), 2)
            contents = [p.read_text(encoding="utf-8") for p in cache_files]
            a_text = next((c for c in contents if "CompA.qml" in c), "")
            b_text = next((c for c in contents if "CompB.qml" in c), "")
            self.assertEqual(a_text.count("Warning: MacShell/CompA.qml"), 1, a_text)
            self.assertEqual(b_text.count("Warning: MacShell/CompB.qml"), 1, b_text)
            self.assertIn("[missing-property]", a_text)
            self.assertNotIn("[missing-type]", a_text)
            self.assertIn("[missing-type]", b_text)
            self.assertNotIn("[missing-property]", b_text)

    def test_sidecar_rejects_pickle_corrupt_and_foreign_blobs(self):
        r = _run_isolated_method(self, "_body_sidecar_rejects_pickle_corrupt_and_foreign_blobs")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def _body_sidecar_rejects_pickle_corrupt_and_foreign_blobs(self):
        cc = _load_check_cache()
        source = (ROOT / "scripts" / "check-cache.py").read_text(encoding="utf-8")
        self.assertNotIn("pickle", source)
        with tempfile.TemporaryDirectory(prefix="macshell-gate-sidecar-") as td:
            root = Path(td)
            cpath = root / "cache" / "results-v1" / "sidecar-test.json"
            job_id = "py-sidecar-test"
            entry = {
                "version": cc.CACHE_VERSION,
                "job_id": job_id,
                "kind": "python",
                "cmd": ["unittest", "discover"],
                "stdout_stderr": "OK\n",
                "ran_count": 1,
                "exit_code": 0,
                "repo_files": {},
            }
            cc.write_result_entry(cpath, entry)
            sidecar = cc._meta_sidecar_path(cpath)
            self.assertTrue(sidecar.is_file())
            st = os.stat(cpath)
            sig = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
            real_entries = cc._load_cache_meta_entries(cpath)
            self.assertTrue(real_entries)
            self.assertEqual(real_entries[0]["job_id"], job_id)
            import pickle
            sidecar.write_bytes(pickle.dumps((sig, {"job_id": "py-evil"})))
            loaded = cc._load_cache_meta_entries(cpath)
            self.assertTrue(loaded)
            self.assertEqual(loaded[0]["job_id"], job_id, "legacy pickle sidecar must be ignored")
            self.assertNotIn("py-evil", [e.get("job_id") for e in loaded])
            for raw in (b"M2not-marshal", b"XXforeign", b"M2"):
                sidecar.write_bytes(raw)
                loaded = cc._load_cache_meta_entries(cpath)
                self.assertTrue(loaded, f"corrupt sidecar {raw!r} must fall back to JSON")
                self.assertEqual(loaded[0]["job_id"], job_id)


    def test_qmllint_url_string_does_not_hide_following_component_dependency(self):
        fn = _extract_bash_function(CHECK, "bg_qmllint")
        with tempfile.TemporaryDirectory(prefix="macshell-gate-qmllint-url-") as td:
            root = Path(td)
            repo = root / "repo"
            (repo / "MacShell").mkdir(parents=True)
            _write_qmllint_flags(repo)
            (repo / "MacShell" / "CompA.qml").write_text(
                "import QtQuick\n"
                "Item {\n"
                '    property string endpoint: "https://example.com/a"\n'
                "    CompB { }\n"
                '    property string label: "x"\n'
                "}\n",
                encoding="utf-8",
            )
            (repo / "MacShell" / "CompB.qml").write_text(
                "import QtQuick\nItem {}\n", encoding="utf-8"
            )
            (repo / "MacShell" / "qmldir").write_text(
                "module MacShell\nCompA 1.0 CompA.qml\nCompB 1.0 CompB.qml\n",
                encoding="utf-8",
            )
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_git = fake_bin / "git"
            fake_git.write_text(
                "#!/bin/sh\n"
                "dep=0\n"
                "for a in \"$@\"; do\n"
                "    if [ \"$a\" = \"qmldir\" ]; then dep=1; fi\n"
                "done\n"
                "printf 'MacShell/CompA.qml\\0MacShell/CompB.qml\\0'\n"
                "if [ \"$dep\" = 1 ]; then printf 'MacShell/qmldir\\0'; fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_git.chmod(0o755)
            lint_log = root / "lint.log"
            fake_qmllint = root / "fake-qmllint"
            fake_qmllint.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo \"qmllint 9.9\"; exit 0; fi\n"
                "seen=0\n"
                "for a in \"$@\"; do\n"
                "    if [ \"$a\" = \"--\" ]; then seen=1; continue; fi\n"
                f"    if [ \"$seen\" = 1 ]; then printf '%s\\n' \"$a\" >> {str(lint_log)!r}; fi\n"
                "done\n"
                "exit 0\n",
                encoding="utf-8",
            )
            fake_qmllint.chmod(0o755)
            fn = fn.replace(
                "qmllint=/usr/lib/qt6/bin/qmllint", f"qmllint={str(fake_qmllint)!r}", 1
            )
            work = root / "work"
            (work / "bg").mkdir(parents=True)
            cache_dir = root / "cache"
            cache_dir.mkdir()
            list_file = root / "list"
            harness = (
                f"work={str(work)!r}\n"
                f"cache_base={str(cache_dir)!r}\n"
                f"list_file={str(list_file)!r}\n"
                "njobs=1\n"
                "fail=0\n"
                f"{fn}\n"
                "bg_qmllint\n"
                f"printf '===RUN1===\\n' >> {str(lint_log)!r}\n"
                "bg_qmllint\n"
                f"printf '===RUN2===\\n' >> {str(lint_log)!r}\n"
                "printf '%s\\n' 'import QtQuick' 'Item { property int changed: 1 }' > MacShell/CompB.qml\n"
                "bg_qmllint\n"
                f"printf '===RUN3===\\n' >> {str(lint_log)!r}\n"
                "exit \"$fail\"\n"
            )
            env = dict(os.environ)
            env.pop("MACSHELL_CHECK_NOCACHE", None)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
            r = subprocess.run(
                ["bash", "-c", harness], cwd=repo, env=env,
                capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            segments: dict[str, list[str]] = {"first": []}
            cur = "first"
            for line in lint_log.read_text(encoding="utf-8").splitlines():
                if line.startswith("===RUN"):
                    cur = line
                    segments[cur] = []
                else:
                    segments[cur].append(line)
            self.assertIn("MacShell/CompA.qml", segments["first"], "cold run must lint CompA")
            self.assertIn("MacShell/CompB.qml", segments["first"], "cold run must lint CompB")
            self.assertEqual(
                segments["===RUN1==="], [], "warm run must hit both per-file cache entries"
            )
            self.assertIn(
                "MacShell/CompA.qml", segments["===RUN2==="],
                "CompB edit must invalidate CompA referenced after a URL string",
            )
            self.assertIn("MacShell/CompB.qml", segments["===RUN2==="])

    def test_py_expected_helper_submodule_invalidation_and_dynamic_setattr_bypass(self):
        m = re.search(
            r"python3 -B -c '(import hashlib, json, os, sys.*?)' \"\$work/py_expected\.\$py_s\"",
            CHECK,
            re.S,
        )
        self.assertIsNotNone(m, "could not locate py_expected snippet in scripts/check.sh")
        assert m is not None
        script = m.group(1)
        with tempfile.TemporaryDirectory(prefix="macshell-gate-pyexp-") as td:
            root = Path(td)
            tests = root / "tests"
            pkg = tests / "helperpkg"
            pkg.mkdir(parents=True)
            (pkg / "__init__.py").write_text(
                "from .impl import make_count_tests\n", encoding="utf-8"
            )
            impl = pkg / "impl.py"
            impl_template = (
                "import unittest\n"
                "COUNT = {count}\n"
                "def make_count_tests():\n"
                "    attrs = {{\"test_0\": lambda self: None}}\n"
                "    if COUNT == 2:\n"
                "        attrs[\"test_1\"] = lambda self: None\n"
                "    return type(\"Generated\", (unittest.TestCase,), attrs)\n"
            )
            impl.write_text(impl_template.format(count=1), encoding="utf-8")
            (tests / "test_pkgmod.py").write_text(
                "from helperpkg import make_count_tests\nGenerated = make_count_tests()\n",
                encoding="utf-8",
            )
            (tests / "test_dynfunc.py").write_text(
                "import unittest\n"
                "def _gen():\n"
                "    class Dynamic(unittest.TestCase):\n"
                "        def test_a(self): pass\n"
                "    setattr(Dynamic, \"test_b\", lambda self: None)\n"
                "    return Dynamic\n"
                "Generated = _gen()\n",
                encoding="utf-8",
            )
            (tests / "dynhelper.py").write_text(
                "import unittest\n"
                "def make_dynamic():\n"
                "    attrs = {\"test_a\": lambda self: None}\n"
                "    cls = type(\"Dynamic\", (unittest.TestCase,), attrs)\n"
                "    setattr(cls, \"test_b\", lambda self: None)\n"
                "    return cls\n",
                encoding="utf-8",
            )
            (tests / "test_dynhelper.py").write_text(
                "from dynhelper import make_dynamic\nGenerated = make_dynamic()\n",
                encoding="utf-8",
            )
            cache = root / "cache"
            compiled = compile(script, "<py_expected>", "exec")

            def run_count() -> int:
                old_argv = sys.argv
                old_path = list(sys.path)
                old_cwd = os.getcwd()
                old_mods = set(sys.modules)
                buf = io.StringIO()
                sys.argv = [
                    "-c", str(root / "work/py_expected.0"), str(cache), "0",
                    "tests/test_pkgmod.py", "tests/test_dynfunc.py",
                    "tests/test_dynhelper.py",
                ]
                try:
                    os.chdir(root)
                    with redirect_stdout(buf):
                        exec(compiled, {"__name__": "__main__"})
                finally:
                    os.chdir(old_cwd)
                    sys.argv = old_argv
                    sys.path[:] = old_path
                    for name in set(sys.modules) - old_mods:
                        sys.modules.pop(name, None)
                return int(buf.getvalue().strip())

            self.assertEqual(run_count(), 5)
            index_path = cache / "py-counts" / "index.json"
            index = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual(index["test_pkgmod"]["count"], 1)
            self.assertTrue(
                any(Path(p).name == "impl.py" for p in index["test_pkgmod"]["helpers"]),
                "relative helper submodule must be recorded in helpers",
            )
            self.assertNotIn(
                "test_dynfunc", index,
                "setattr inside a main-module function must bypass py_expected caching",
            )
            self.assertNotIn(
                "test_dynhelper", index,
                "setattr inside an imported helper function must bypass py_expected caching",
            )
            impl.write_text(impl_template.format(count=2), encoding="utf-8")
            self.assertEqual(run_count(), 6, "helper submodule edit must invalidate cached count")
            index = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual(index["test_pkgmod"]["count"], 2)
            self.assertNotIn("test_dynfunc", index)
            self.assertNotIn("test_dynhelper", index)

    def test_cache_missing_and_evicted_log_blobs_are_misses_without_orphans(self):
        r = _run_isolated_method(self, "_body_cache_missing_and_evicted_log_blobs")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def _body_cache_missing_and_evicted_log_blobs(self):
        cc = _load_check_cache()
        with tempfile.TemporaryDirectory(prefix="macshell-gate-logs-") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            cache_root = root / "cache"
            old_cache_env = os.environ.get("MACSHELL_CACHE_DIR")
            old_nocache = os.environ.pop("MACSHELL_CHECK_NOCACHE", None)
            os.environ["MACSHELL_CACHE_DIR"] = str(cache_root)
            try:
                job_id = "py-dummy-missing-log"
                cmd = ["unittest", "discover", "-s", "tests", "-p", "test_x.py", "-v"]
                entry = {
                    "version": cc.CACHE_VERSION,
                    "job_id": job_id,
                    "kind": "python",
                    "cmd": cmd,
                    "tool_fingerprint": cc.tool_fingerprint("python", repo),
                    "env_fingerprint": cc.env_fingerprint("python"),
                    "stdout_stderr": "Ran 1 test in 0.0s\nOK\n",
                    "ran_count": 1,
                    "exit_code": 0,
                    "repo_files": {},
                }
                cpath = cc.results_cache_dir() / f"{cc.job_cache_key(job_id, 'python', cmd)}.json"
                cc.write_result_entry(cpath, entry)
                data = json.loads(cpath.read_text(encoding="utf-8"))
                blob = cpath.parent / "logs" / data["log_file"]
                self.assertTrue(blob.is_file())

                specs = root / "specs.json"
                specs.write_text(json.dumps([{
                    "job_id": job_id, "kind": "python", "cmd": cmd, "cache_policy": "auto"
                }]), encoding="utf-8")
                jobs = root / "jobs"
                hits = root / "hits"
                misses = root / "misses"
                args = SimpleNamespace(
                    repo=str(repo), specs=str(specs), jobs_dir=str(jobs),
                    hits_out=str(hits), misses_out=str(misses), explain_dot_roots=False,
                )
                self.assertEqual(cc.cmd_preflight(args), 0)
                self.assertEqual(hits.read_text(encoding="utf-8").splitlines(), [job_id])
                self.assertEqual(misses.read_text(encoding="utf-8").splitlines(), [])
                self.assertEqual((jobs / f"{job_id}.log").read_text(encoding="utf-8"), entry["stdout_stderr"])

                blob.unlink()
                self.assertEqual(cc.load_cache_entries(cpath), [], "missing log blob must be a miss")
                self.assertFalse(blob.exists(), "loading must not recreate a 0-byte log blob")
                self.assertEqual(cc.load_cache_entries(cpath, load_logs=False), [])
                if jobs.exists():
                    for p in jobs.iterdir():
                        p.unlink()
                self.assertEqual(cc.cmd_preflight(args), 0)
                self.assertEqual(hits.read_text(encoding="utf-8").splitlines(), [])
                self.assertEqual(misses.read_text(encoding="utf-8").splitlines(), [job_id])
                self.assertFalse((jobs / f"{job_id}.log").exists())

                e_path = cc.results_cache_dir() / "evict.json"
                for i in range(1, 6):
                    cc.write_result_entry(
                        e_path,
                        {**entry, "stdout_stderr": f"output-{i}\n", "repo_files": {"x": f"h{i}"}},
                        max_slots=4,
                    )
                data = json.loads(e_path.read_text(encoding="utf-8"))
                refs = {data["log_file"]} | {h["log_file"] for h in data["history"]}
                logs = {p.name for p in (e_path.parent / "logs").glob(f"{e_path.stem}.*.log")}
                self.assertEqual(len(refs), 4)
                self.assertEqual(logs, refs, "evicted history slots must leave zero orphan log blobs")
                self.assertTrue(all((e_path.parent / "logs" / r).stat().st_size > 0 for r in refs))

                dropped = data["history"][0]
                dropped_blob = e_path.parent / "logs" / dropped["log_file"]
                dropped_blob.unlink()
                self.assertEqual(
                    len(cc.load_cache_entries(e_path)), 3,
                    "missing history log blob must be dropped instead of becoming empty",
                )
                self.assertFalse(dropped_blob.exists())
                cc.write_result_entry(
                    e_path,
                    {**entry, "stdout_stderr": "output-6\n", "repo_files": {"x": "h6"}},
                    max_slots=4,
                )
                data = json.loads(e_path.read_text(encoding="utf-8"))
                refs = {data["log_file"]} | {h["log_file"] for h in data["history"]}
                logs = {p.name for p in (e_path.parent / "logs").glob(f"{e_path.stem}.*.log")}
                self.assertEqual(logs, refs)
                self.assertNotIn(dropped["repo_files"], [h["repo_files"] for h in data["history"]])
                self.assertTrue(all((e_path.parent / "logs" / r).stat().st_size > 0 for r in refs))
            finally:
                if old_cache_env is None:
                    os.environ.pop("MACSHELL_CACHE_DIR", None)
                else:
                    os.environ["MACSHELL_CACHE_DIR"] = old_cache_env
                if old_nocache is not None:
                    os.environ["MACSHELL_CHECK_NOCACHE"] = old_nocache


    def test_qmllint_missing_rc_file_fails_closed_without_cache_entry(self):
        fn = _extract_bash_function(CHECK, "bg_qmllint")
        with tempfile.TemporaryDirectory(prefix="macshell-gate-qmllint-") as td:
            root = Path(td)
            repo = root / "repo"
            (repo / "MacShell").mkdir(parents=True)
            _write_qmllint_flags(repo)
            (repo / "MacShell" / "App.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            fake_bin = root / "bin"
            fake_bin.mkdir()
            fake_git = fake_bin / "git"
            fake_git.write_text("#!/bin/sh\nprintf 'MacShell/App.qml\\0'\n", encoding="utf-8")
            fake_git.chmod(0o755)

            fake_qmllint = root / "fake-qmllint"
            fake_qmllint.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--version\" ]; then echo \"qmllint 9.9\"; exit 0; fi\n"
                "kill -9 \"$PPID\"\n",
                encoding="utf-8",
            )
            fake_qmllint.chmod(0o755)
            fn = fn.replace("qmllint=/usr/lib/qt6/bin/qmllint", f"qmllint={str(fake_qmllint)!r}", 1)

            work = root / "work"
            (work / "bg").mkdir(parents=True)
            cache_dir = root / "cache"
            cache_dir.mkdir()
            list_file = root / "list"
            harness = (
                f"work={str(work)!r}\n"
                f"cache_base={str(cache_dir)!r}\n"
                f"list_file={str(list_file)!r}\n"
                "njobs=1\n"
                "fail=0\n"
                f"{fn}\n"
                "bg_qmllint >/dev/null 2>&1\n"
                "exit \"$fail\"\n"
            )
            env = dict(os.environ)
            env.pop("MACSHELL_CHECK_NOCACHE", None)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
            r = subprocess.run(
                ["bash", "-c", harness], cwd=repo, env=env,
                capture_output=True, text=True, timeout=30 if STRICT_TIMING else 90,
            )
            self.assertNotEqual(r.returncode, 0, f"missing .rc must fail the gate: {r.stdout}{r.stderr}")
            ok_entries = list((cache_dir / "qmllint").glob("mod-*.ok")) if (cache_dir / "qmllint").is_dir() else []
            self.assertEqual(ok_entries, [], "missing .rc shards must not write a qmllint cache entry")

    def test_cache_keys_are_versioned_and_include_flags_or_embedded_check_source(self):
        sc_fn = _extract_bash_function(CHECK, "bg_shellcheck")
        self.assertIn("printf 'v2\\n%s\\n-S warning --exclude=%s\\n'", sc_fn)
        self.assertIn("js_check_src=$(cat <<'JS_CHECK_EOF'", CHECK)
        self.assertIn("printf 'v2\\n%s\\n' \"$node_ver\"", CHECK)
        self.assertIn("printf '%s\\n' \"$js_check_src\"", CHECK)
        self.assertIn("printf 'v2\\n--qt6\\n%s\\n%s\\n' \"$qsb_ver\" \"$qsb_stat\"", CHECK)
        self.assertIn('tmp = f"{tf}.{os.getpid()}.tmp"', CHECK)
        self.assertIn("os.replace(tmp, tf)", CHECK)
        self.assertIn("os.unlink(tmp)", CHECK)

    def test_smoke_cache_key_invalidates_on_macshell_assets_change(self):
        nul_fn = _extract_bash_function(CHECK, "nul_sha256")
        files_fn = _extract_bash_function(CHECK, "smoke_cache_files")
        key_fn = _extract_bash_function(CHECK, "smoke_cache_key")
        self.assertIn("'MacShell/assets'", files_fn)
        self.assertIn("':(glob)MacShell/**/*.qml'", files_fn)
        with tempfile.TemporaryDirectory(prefix="macshell-gate-smoke-") as td:
            root = Path(td)
            repo = root / "repo"
            (repo / "MacShell" / "assets").mkdir(parents=True)
            (repo / "MacShell" / "App.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            (repo / "MacShell" / "assets" / "tone.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            (repo / "shared").mkdir()
            (repo / "shared" / "Theme.qml").write_text("import QtQuick\nQtObject {}\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, timeout=10 if STRICT_TIMING else 30)
            script = (
                f"{nul_fn}\n{files_fn}\n{key_fn}\n"
                "smoke_cache_key 'qml 6.9' '/usr/bin/qml6'\n"
                "smoke_cache_key 'qml 6.9' '/usr/bin/qml6'\n"
                "printf '<svg/>\\n' > MacShell/assets/icon.svg\n"
                "smoke_cache_key 'qml 6.9' '/usr/bin/qml6'\n"
                "printf '<svg><rect/></svg>\\n' > MacShell/assets/icon.svg\n"
                "smoke_cache_key 'qml 6.9' '/usr/bin/qml6'\n"
            )
            r = subprocess.run(["bash", "-c", script], cwd=repo, capture_output=True, text=True, timeout=10 if STRICT_TIMING else 30)
            self.assertEqual(r.returncode, 0, r.stderr)
            k1, k1_again, k2, k3 = r.stdout.split()
            self.assertRegex(k1, r"^[0-9a-f]{64}$")
            self.assertEqual(k1_again, k1)
            self.assertNotEqual(k2, k1, "new file under MacShell/assets/ must invalidate sm_key")
            self.assertNotEqual(k3, k2, "edit under MacShell/assets/ must invalidate sm_key")

    def test_nul_safe_hash_empty_argument_list_returns_immediately(self):
        nul_fn = _extract_bash_function(CHECK, "nul_sha256")
        r = subprocess.run(
            ["bash", "-c", f'{nul_fn}\nnul_sha256'],
            input="must-not-be-read\n",
            capture_output=True,
            text=True,
            timeout=5 if STRICT_TIMING else 15,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "", "empty argument list must not read stdin or emit a hash")

    def test_nul_safe_hash_handles_backslash_filename(self):
        nul_fn = _extract_bash_function(CHECK, "nul_sha256")
        with tempfile.TemporaryDirectory(prefix="macshell-gate-nulhash-") as td:
            root = Path(td)
            f = root / "back\\slash.sh"
            f.write_bytes(b"#!/bin/sh\necho ok\n")
            r = subprocess.run(
                ["bash", "-c", f'{nul_fn}\nnul_sha256 "$1"', "_", str(f)],
                capture_output=True, timeout=10 if STRICT_TIMING else 30, check=True,
            )
            records = [rec for rec in r.stdout.split(b"\0") if rec]
            self.assertEqual(len(records), 1, r.stdout)
            rec = records[0]
            self.assertRegex(rec[:64].decode("ascii"), r"^[0-9a-f]{64}$")
            self.assertEqual(rec[64:66], b"  ")
            self.assertEqual(rec[66:].decode("utf-8"), str(f))

    def test_fast_cli_parser_parity_with_argparse(self):
        """`_parse_fast_cli` in scripts/check-cache.py must match `_build_parser()` for prepare and preflight."""
        import argparse
        from contextlib import redirect_stderr

        mod = _load_check_cache()
        self.assertTrue(
            callable(getattr(mod, "_build_parser", None)),
            "scripts/check-cache.py must expose canonical _build_parser() factory",
        )
        parser = mod._build_parser()
        sub_action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))

        def parse_argparse(argv: list[str]):
            err = io.StringIO()
            with redirect_stderr(err):
                return parser.parse_args(argv)

        for sub_name in ("prepare", "preflight"):
            sub_parser = sub_action.choices[sub_name]
            actions = [a for a in sub_parser._actions if not isinstance(a, argparse._HelpAction)]
            self.assertTrue(actions, f"{sub_name}: expected actions on subparser")

            req_actions = [a for a in actions if a.required]
            opt_single = [
                a for a in actions
                if not a.required and a.nargs is None and not isinstance(a, argparse._StoreTrueAction)
            ]
            multi_actions = [a for a in actions if a.nargs == "+"]
            bool_actions = [a for a in actions if isinstance(a, argparse._StoreTrueAction)]
            single_actions = [
                a for a in actions
                if a.nargs is None and not isinstance(a, argparse._StoreTrueAction)
            ]
            accounted = set(req_actions) | set(opt_single) | set(multi_actions) | set(bool_actions)
            self.assertEqual(
                len(accounted),
                len(actions),
                f"{sub_name}: unhandled argparse action type(s) in parity test",
            )

            def req_argv() -> list[str]:
                out = [sub_name]
                for a in req_actions:
                    out.extend([a.option_strings[0], f"val_{a.dest}"])
                return out

            # 1. Minimal required args: every default, dest, and subcmd must match argparse.
            min_argv = req_argv()
            fast_min = mod._parse_fast_cli(min_argv)
            self.assertIsNotNone(fast_min, f"{sub_name}: fast parser rejected minimal required argv")
            self.assertEqual(vars(fast_min), vars(parse_argparse(min_argv)))

            # 2. All flags set (required + optional + multi-value + boolean flags).
            full_argv = req_argv()
            for a in opt_single:
                full_argv.extend([a.option_strings[0], f"opt_{a.dest}"])
            for a in multi_actions:
                full_argv.extend([a.option_strings[0], f"m1_{a.dest}", f"m2_{a.dest}"])
            for a in bool_actions:
                full_argv.append(a.option_strings[0])
            fast_full = mod._parse_fast_cli(full_argv)
            self.assertIsNotNone(fast_full, f"{sub_name}: fast parser rejected full argv")
            self.assertEqual(vars(fast_full), vars(parse_argparse(full_argv)))

            # 3. Empty string "" values for required and optional single-value flags.
            empty_argv = [sub_name]
            for a in req_actions:
                empty_argv.extend([a.option_strings[0], ""])
            for a in opt_single:
                empty_argv.extend([a.option_strings[0], ""])
            fast_empty = mod._parse_fast_cli(empty_argv)
            self.assertIsNotNone(fast_empty, f"{sub_name}: fast parser rejected empty-string option values")
            self.assertEqual(vars(fast_empty), vars(parse_argparse(empty_argv)))

            # 4. Omitting any required flag must be rejected by both fast parser (None) and argparse (SystemExit).
            for missing in req_actions:
                bad_argv = [sub_name]
                for a in req_actions:
                    if a is not missing:
                        bad_argv.extend([a.option_strings[0], f"val_{a.dest}"])
                with self.subTest(sub=sub_name, missing=missing.option_strings[0]):
                    self.assertIsNone(mod._parse_fast_cli(bad_argv))
                    with self.assertRaises(SystemExit):
                        parse_argparse(bad_argv)

            # 5. Multi-value (nargs='+') flags with 0 values (trailing or followed by another flag) must be rejected.
            for multi in multi_actions:
                flag = multi.option_strings[0]
                other_flag = req_actions[0].option_strings[0]
                for bad_argv in (
                    req_argv() + [flag],
                    [sub_name, flag] + req_argv()[1:],
                    req_argv() + [flag, "-x"],
                ):
                    with self.subTest(sub=sub_name, empty_multi=flag, argv=bad_argv):
                        self.assertIsNone(
                            mod._parse_fast_cli(bad_argv),
                            f"_parse_fast_cli must not accept nargs='+' flag {flag} with 0 values",
                        )
                        with self.assertRaises(SystemExit):
                            parse_argparse(bad_argv)
                # Followed by another valid flag after >=1 item still works.
                valid_multi = [sub_name, flag, "item1", "item2"] + req_argv()[1:]
                fast_m = mod._parse_fast_cli(valid_multi)
                self.assertIsNotNone(fast_m)
                self.assertEqual(vars(fast_m), vars(parse_argparse(valid_multi)))
                # Ensure other_flag isn't unused
                self.assertTrue(other_flag.startswith("--"))

            # 6. Single-value flags missing their value or given another flag as value must return None.
            for single in single_actions:
                flag = single.option_strings[0]
                for bad_argv in (
                    req_argv() + [flag],
                    req_argv() + [flag, "--bogus-next-flag"],
                ):
                    with self.subTest(sub=sub_name, bad_single=flag, argv=bad_argv):
                        self.assertIsNone(mod._parse_fast_cli(bad_argv))
                        with self.assertRaises(SystemExit):
                            parse_argparse(bad_argv)

            # 7. Boolean store_true flags default False, flip True when passed, reject stray value.
            for bflag in bool_actions:
                flag = bflag.option_strings[0]
                self.assertFalse(getattr(fast_min, bflag.dest))
                self.assertTrue(getattr(fast_full, bflag.dest))
                stray_argv = req_argv() + [flag, "stray"]
                self.assertIsNone(mod._parse_fast_cli(stray_argv))
                with self.assertRaises(SystemExit):
                    parse_argparse(stray_argv)

            # 8. Unknown flags, help flags, and --flag=value fallback behavior.
            for fallback_argv in (
                req_argv() + ["--unknown-flag"],
                req_argv() + ["--help"],
                req_argv() + ["-h"],
            ):
                self.assertIsNone(mod._parse_fast_cli(fallback_argv))

        # 9. Non-fast subcommands return None and fast path avoids importing argparse.
        self.assertIsNone(mod._parse_fast_cli(["plan-splits"]))
        self.assertIsNone(mod._parse_fast_cli([]))
        probe = (
            "import importlib.util, sys; "
            f"spec = importlib.util.spec_from_file_location('cc_probe', {str(ROOT / 'scripts' / 'check-cache.py')!r}); "
            "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); "
            "res = mod._parse_fast_cli(['preflight', '--specs', 's', '--jobs-dir', 'j', '--hits-out', 'h', '--misses-out', 'm']); "
            "assert res is not None and res.subcmd == 'preflight'; "
            "assert 'argparse' not in sys.modules, 'fast CLI path must not import argparse'"
        )
        proc = subprocess.run(
            [sys.executable, "-S", "-I", "-B", "-c", probe],
            capture_output=True,
            text=True,
            timeout=15 if STRICT_TIMING else 45,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)



    def test_parallel_suite_keeps_global_mutating_tests_serial(self):
        available = {name for name in dir(type(self)) if name.startswith("test_")}
        self.assertLessEqual(_PARALLEL_SAFE_TESTS, available)
        serial = {
            "test_py_expected_helper_submodule_invalidation_and_dynamic_setattr_bypass",
            "test_quiet_tail_includes_load_sensitive_ai6_timing_jobs_and_solo_node_job",
        }
        self.assertLessEqual(serial, available)
        self.assertTrue(_PARALLEL_SAFE_TESTS.isdisjoint(serial))


_PARALLEL_SAFE_TESTS = frozenset({
    "test_cache_keys_are_versioned_and_include_flags_or_embedded_check_source",
    "test_cache_missing_and_evicted_log_blobs_are_misses_without_orphans",
    "test_parse_node_batch_ran_handles_missing_newline_and_splices",
    "test_cold_lpt_orders_heavy_jobs_without_times_file",
    "test_e2e_is_visible_and_runs_every_script_when_enabled",
    "test_early_never_cache_jobs_are_reaped_before_quiet_tail_and_results",
    "test_fast_cli_parser_parity_with_argparse",
    "test_js_syntax_gate_strips_qml_pragma",
    "test_nul_safe_hash_empty_argument_list_returns_immediately",
    "test_nul_safe_hash_handles_backslash_filename",
    "test_python_and_shader_sets_include_untracked_files",
    "test_qmllint_missing_rc_file_fails_closed_without_cache_entry",
    "test_qmllint_reports_type_categories",
    "test_qmllint_shard_warnings_parsed_once_and_warm_reports_preserved",
    "test_qmllint_url_string_does_not_hide_following_component_dependency",
    "test_result_and_shellcheck_caches_respect_nocache_and_verify_counts",
    "test_scheduler_pool_completes_all_jobs_with_zero_exit_missing",
    "test_shader_qsb_gaps_are_hard_failures",
    "test_shellcheck_failure_fails_shell_syntax_gate",
    "test_shellcheck_is_stricter_than_error_only",
    "test_sidecar_rejects_pickle_corrupt_and_foreign_blobs",
    "test_smoke_cache_key_invalidates_on_macshell_assets_change",
    "test_strict_mode_turns_missing_tools_into_failures",
})


class StrictTimingFactor(unittest.TestCase):
    def test_parse_time_factor_falls_back_and_clamps(self):
        for raw in (None, "", "abc", "0", "-2", "0.5", "nan", "inf", "-inf"):
            self.assertEqual(parse_time_factor(raw), 1.0, raw)
        for raw, expected in (("1", 1.0), ("2.5", 2.5), (" 3 ", 3.0)):
            self.assertEqual(parse_time_factor(raw), expected, raw)

    def test_import_with_environment_values(self):
        cases = [(None, 1.0), ("", 1.0), ("abc", 1.0), ("0", 1.0), ("-2", 1.0), ("0.5", 1.0), ("nan", 1.0), ("inf", 1.0), ("2.5", 2.5)]
        for raw, expected in cases:
            env = dict(os.environ)
            if raw is None:
                env.pop("MACSHELL_TIME_FACTOR", None)
            else:
                env["MACSHELL_TIME_FACTOR"] = raw
            out = subprocess.run(
                [sys.executable, "-B", "-c", "import strict_timing; print(strict_timing.TIME_FACTOR)"],
                cwd=ROOT / "tests", env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(out.returncode, 0, f"{raw!r}: {out.stderr}")
            self.assertEqual(float(out.stdout.strip()), expected, raw)


class _ParallelSuite(unittest.TestSuite):
    _LOCK = threading.Lock()

    def _flatten(self, suite):
        out = []
        for t in suite:
            if isinstance(t, unittest.TestSuite):
                out.extend(self._flatten(t))
            else:
                out.append(t)
        return out

    def _replay(self, test, result):
        local = unittest.TestResult()
        test.run(local)
        with self._LOCK:
            result.startTest(test)
            result.skipped.extend(local.skipped)
            result.expectedFailures.extend(local.expectedFailures)
            result.failures.extend(local.failures)
            result.errors.extend(local.errors)
            result.unexpectedSuccesses.extend(local.unexpectedSuccesses)
            if not (
                local.skipped
                or local.expectedFailures
                or local.failures
                or local.errors
                or local.unexpectedSuccesses
            ):
                result.addSuccess(test)
            result.stopTest(test)

    def run(self, result, debug=False):
        tests = self._flatten(self)
        parallel = [t for t in tests if getattr(t, "_testMethodName", "") in _PARALLEL_SAFE_TESTS]
        serial = [t for t in tests if getattr(t, "_testMethodName", "") not in _PARALLEL_SAFE_TESTS]
        if parallel:
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                futures = [pool.submit(self._replay, t, result) for t in parallel]
                for fut in futures:
                    fut.result()
        for t in serial:
            t.run(result)
        return result


def load_tests(loader, tests, pattern):
    suite = _ParallelSuite()
    for t in suite._flatten(tests):
        suite.addTest(t)
    return suite


if __name__ == "__main__":
    unittest.main()
