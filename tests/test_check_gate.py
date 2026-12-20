"""Guards the R3-Batch 6 gate hardening in scripts/check.sh so it cannot silently regress.

These are string-level wiring checks on purpose: the gate itself is shell, and the failures they
prevent (a missing tool reported as green, an untested .frag, no JS syntax gate, the E2E suite
skipped without a trace) only ever reappear by editing scripts/check.sh.
"""
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")


def _extract_bash_function(src: str, name: str) -> str:
    m = re.search(rf"^{re.escape(name)}\(\)\s*\{{.*?\n\}}", src, re.M | re.S)
    if m is None:
        raise AssertionError(f"could not locate bash function {name}() in scripts/check.sh")
    return m.group(0)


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
        for category in ("missing-property", "missing-type", "unresolved-type", "incompatible-type"):
            self.assertNotIn(f"--{category} disable", CHECK, f"--{category} must not be disabled globally")
            self.assertIn(f"--{category} warning", CHECK)
        self.assertIn("id-shadows-member", CHECK)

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
                timeout=10,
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
                timeout=10,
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
            for i in range(1, 9):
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
                if IFS= read -r _; then rc=99; else rc=0; fi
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
    sleep 0.01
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
                timeout=30,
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
            timeout=10,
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
        node_files = [str(p) for p in sorted((ROOT / "tests").glob("test_*.mjs"))]
        with tempfile.TemporaryDirectory(prefix="macshell-gate-nodeb-") as td:
            import io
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
            for p in Path(td).glob("nodeb-*"):
                contents = p.read_text(encoding="utf-8")
                self.assertNotIn(
                    "test_ai6_wave8_qml_clients.mjs",
                    contents,
                    f"test_ai6_wave8_qml_clients.mjs must not be placed in parallel bucket {p.name}",
                )


    def test_qmllint_missing_rc_file_fails_closed_without_cache_entry(self):
        fn = _extract_bash_function(CHECK, "bg_qmllint")
        with tempfile.TemporaryDirectory(prefix="macshell-gate-qmllint-") as td:
            root = Path(td)
            repo = root / "repo"
            (repo / "MacShell").mkdir(parents=True)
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
                capture_output=True, text=True, timeout=30,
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
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, timeout=10)
            script = (
                f"{nul_fn}\n{files_fn}\n{key_fn}\n"
                "smoke_cache_key 'qml 6.9' '/usr/bin/qml6'\n"
                "smoke_cache_key 'qml 6.9' '/usr/bin/qml6'\n"
                "printf '<svg/>\\n' > MacShell/assets/icon.svg\n"
                "smoke_cache_key 'qml 6.9' '/usr/bin/qml6'\n"
                "printf '<svg><rect/></svg>\\n' > MacShell/assets/icon.svg\n"
                "smoke_cache_key 'qml 6.9' '/usr/bin/qml6'\n"
            )
            r = subprocess.run(["bash", "-c", script], cwd=repo, capture_output=True, text=True, timeout=10)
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
            timeout=5,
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
                capture_output=True, timeout=10, check=True,
            )
            records = [rec for rec in r.stdout.split(b"\0") if rec]
            self.assertEqual(len(records), 1, r.stdout)
            rec = records[0]
            self.assertRegex(rec[:64].decode("ascii"), r"^[0-9a-f]{64}$")
            self.assertEqual(rec[64:66], b"  ")
            self.assertEqual(rec[66:].decode("utf-8"), str(f))


if __name__ == "__main__":
    unittest.main()
