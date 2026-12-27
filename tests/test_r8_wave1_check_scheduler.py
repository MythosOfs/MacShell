#!/usr/bin/env python3
"""Tests for the check gate scheduler, static-check caches and quiet-tail planning."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
CHECK = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")


def _slice(start: str, end: str) -> str:
    i = CHECK.index(start)
    j = CHECK.index(end, i)
    return CHECK[i:j]


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("MACSHELL_CHECK_NOCACHE", None)
    return env


class PyExpectedParityTests(unittest.TestCase):
    def test_parallel_py_expected_matches_serial_discover(self) -> None:
        block = _slice("py_expected_files=(tests/test*.py)", "node_tests=(tests/test_*.mjs)")
        serial = subprocess.run(
            [sys.executable, "-B", "-c",
             "import sys, unittest; print(unittest.defaultTestLoader.discover(sys.argv[1]).countTestCases())",
             "tests"],
            cwd=str(ROOT), env=_clean_env(), capture_output=True, text=True, check=True, timeout=60 if STRICT_TIMING else 180,
        )
        with tempfile.TemporaryDirectory(prefix="macshell-r8-pyexp-") as td:
            harness = (
                f"work={td!r}\n"
                "bg_pids=()\n"
                "njobs=4\n"
                f"{block}\n"
                'for pid in "${py_expected_pids[@]}"; do wait "$pid" || exit 1; done\n'
                "total=0\n"
                'for ((i = 0; i < py_count_k; i++)); do [ -s "$work/py_expected.$i" ] || continue; total=$((total + $(cat "$work/py_expected.$i"))); done\n'
                'echo "$total"\n'
            )
            r = subprocess.run(
                ["bash", "-c", harness], cwd=str(ROOT), env=_clean_env(),
                capture_output=True, text=True, check=True, timeout=60 if STRICT_TIMING else 180,
            )
        self.assertEqual(r.stdout.strip(), serial.stdout.strip())


class StaticCacheTests(unittest.TestCase):
    def test_python_syntax_cache_hits_and_nocache_bypass(self) -> None:
        fn = _slice("python_syntax_check() {", "# Single source of truth for cache policy exceptions.")
        with tempfile.TemporaryDirectory(prefix="macshell-r8-pysyn-") as td:
            root = Path(td)
            a = root / "a.py"
            b = root / "b.py"
            a.write_text("x = 1\n", encoding="utf-8")
            b.write_text("def f():\n    return 2\n", encoding="utf-8")
            list_file = root / "list"
            list_file.write_bytes(("\0".join([str(a), str(b)]) + "\0").encode())
            cache = root / "cache"

            def run_syntax(nocache: bool) -> subprocess.CompletedProcess[str]:
                env = _clean_env()
                if nocache:
                    env["MACSHELL_CHECK_NOCACHE"] = "1"
                harness = (
                    "fail=0\n"
                    'run() { "$@" || fail=1; }\n'
                    f"cache_base={str(cache)!r}\n"
                    f"list_file={str(list_file)!r}\n"
                    f"{fn}\n"
                    "python_syntax_check\n"
                    "exit \"$fail\"\n"
                )
                return subprocess.run(
                    ["bash", "-c", harness], cwd=str(ROOT), env=env,
                    capture_output=True, text=True, timeout=30 if STRICT_TIMING else 90,
                )

            cold = run_syntax(False)
            self.assertEqual(cold.returncode, 0, cold.stdout + cold.stderr)
            self.assertIn("python syntax: 2 ran, 0 cached", cold.stdout)
            entries = list((cache / "py-syntax").glob("*.ok"))
            self.assertEqual(len(entries), 2)

            warm = run_syntax(False)
            self.assertEqual(warm.returncode, 0, warm.stdout + warm.stderr)
            self.assertIn("python syntax: 0 ran, 2 cached", warm.stdout)

            nocache_cache = root / "nocache-cache"
            harness = (
                "fail=0\n"
                'run() { "$@" || fail=1; }\n'
                f"cache_base={str(nocache_cache)!r}\n"
                f"list_file={str(list_file)!r}\n"
                f"{fn}\n"
                "python_syntax_check\n"
                "exit \"$fail\"\n"
            )
            env = _clean_env()
            env["MACSHELL_CHECK_NOCACHE"] = "1"
            bypass = subprocess.run(
                ["bash", "-c", harness], cwd=str(ROOT), env=env,
                capture_output=True, text=True, timeout=30 if STRICT_TIMING else 90,
            )
            self.assertEqual(bypass.returncode, 0, bypass.stdout + bypass.stderr)
            self.assertIn("python syntax: 2 ran, 0 cached", bypass.stdout)
            self.assertFalse(nocache_cache.exists(), "nocache run must not create cache dir")

    def test_split_plan_cache_and_module_outputs(self) -> None:
        fn = _slice("# Plan same-module splits", "# Single source of truth for cache policy exceptions.")
        with tempfile.TemporaryDirectory(prefix="macshell-r8-split-") as td:
            root = Path(td)
            args = root / "args"
            args.mkdir()
            cache = root / "cache"

            def plan(mod: str, nocache: bool = False) -> subprocess.CompletedProcess[str]:
                env = _clean_env()
                if nocache:
                    env["MACSHELL_CHECK_NOCACHE"] = "1"
                harness = (
                    f"cache_base={str(cache)!r}\n"
                    f"{fn}\n"
                    f"plan_split {str(args)!r} {mod}\n"
                )
                return subprocess.run(
                    ["bash", "-c", harness], cwd=str(ROOT), env=env,
                    capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180,
                )

            first = plan("test_screenshot_search")
            self.assertEqual(first.returncode, 0, first.stderr)
            lines = first.stdout.splitlines()
            self.assertIn("pym-test_screenshot_search.ShotFinishScriptTest", lines)
            for shard in ("pyb-test_screenshot_search-s1", "pyb-test_screenshot_search-s2", "pyb-test_screenshot_search-s3"):
                self.assertIn(shard, lines)
            cache_dir = cache / "split-plan"
            files = list(cache_dir.glob("*.plan"))
            self.assertEqual(len(files), 1)
            original = files[0].read_text(encoding="utf-8")
            cached_payload = json.loads(original)
            self.assertEqual(len(files), 1, "split plan cache must be one atomic file")
            self.assertFalse(any(p.is_dir() for p in cache_dir.iterdir()), "no sidecar args cache directory")
            files[0].write_text(json.dumps({"plan": ["CACHE_SENTINEL"], "args": {}}), encoding="utf-8")
            hit = plan("test_screenshot_search")
            self.assertEqual(hit.stdout, "CACHE_SENTINEL\n", "second plan must be served from cache")
            files[0].write_text(original, encoding="utf-8")
            fresh_args = root / "fresh-args"
            fresh_args.mkdir()
            cached_hit = subprocess.run(
                ["bash", "-c",
                 f"cache_base={str(cache)!r}\n{fn}\nplan_split {str(fresh_args)!r} test_screenshot_search\n"],
                cwd=str(ROOT), env=_clean_env(), capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180,
            )
            self.assertEqual(cached_hit.returncode, 0, cached_hit.stderr)
            self.assertEqual(cached_hit.stdout.splitlines(), cached_payload["plan"])
            self.assertTrue((fresh_args / "pyb-test_screenshot_search-s1").is_file(), "cache hit must recreate batch args")
            self.assertTrue((fresh_args / "pyb-test_screenshot_search-s2").is_file(), "cache hit must recreate batch args")

            r5 = plan("test_r5_wave7_scripts_net")
            self.assertEqual(r5.returncode, 0, r5.stderr)
            r5_lines = r5.stdout.splitlines()
            self.assertIn("pym-test_r5_wave7_scripts_net.BrightnessCacheTests", r5_lines)
            self.assertIn("pyb-test_r5_wave7_scripts_net-rest", r5_lines)
            self.assertNotIn("py-test_r5_wave7_scripts_net.py", r5_lines)

            expectations = {
                "test_ai5_wave1_ipc_llm_chaos": (
                    ["pym-test_ai5_wave1_ipc_llm_chaos.ColdStart"],
                    ["pym-test_ai5_wave1_ipc_llm_chaos.SlowlorisDeadlinesAndCleanShutdown"],
                ),
                "test_ai5_wave3_spotlight_snapshot_chaos": (
                    ["pym-test_ai5_wave3_spotlight_snapshot_chaos.SnapshotPerfTests"],
                    ["pym-test_ai5_wave3_spotlight_snapshot_chaos.ProviderDaemonChaosTests"],
                ),
                "test_ai6_wave1_notif_fifo": (
                    ["pym-test_ai6_wave1_notif_fifo.AcceptLoopStarvationTests"],
                    [],
                ),
                "test_ai5_wave2_semantic_simd_rrf": (
                    [
                        "pym-test_ai5_wave2_semantic_simd_rrf.HybridRrfAndDocuments",
                        "pym-test_ai5_wave2_semantic_simd_rrf.ScaleInt8TopKBenchmarks",
                    ],
                    [],
                ),
                "test_ai2_wave6_macbar_zerofork": (
                    ["pym-test_ai2_wave6_macbar_zerofork.SpotlightSearchClientTests"],
                    [],
                ),
                "test_ai2_wave1_semantic": (
                    [
                        "pym-test_ai2_wave1_semantic.ClientNdjson",
                        "pym-test_ai2_wave1_semantic.ColdSearchAndBackgroundVectors",
                    ],
                    [],
                ),
                "test_ai2_wave5_qml_zerofork": (
                    ["pym-test_ai2_wave5_qml_zerofork.ZeroForkClientLatencyTest"],
                    [],
                ),
                "test_ai4_wave4_screenshot_scale": (
                    [
                        "pym-test_ai4_wave4_screenshot_scale.ScreenshotScale10kTest",
                        "pym-test_ai4_wave4_screenshot_scale.ThinClientColdStartTest",
                    ],
                    ["pym-test_ai4_wave4_screenshot_scale.BoundedBufferAndZeroHzIdleTest"],
                ),
                "test_ai2_wave2_shell_ai": (
                    ["pym-test_ai2_wave2_shell_ai.ServerFastPathTests"],
                    [],
                ),
                "test_ai6_wave3_shell_ai": (
                    ["pym-test_ai6_wave3_shell_ai.ProcLeaseCacheTests"],
                    [],
                ),
            }
            for mod, (quiet, pinned) in expectations.items():
                r = plan(mod)
                self.assertEqual(r.returncode, 0, r.stderr)
                out = r.stdout.splitlines()
                for job in quiet + pinned:
                    self.assertIn(job, out, f"{mod} plan missing {job}")
                self.assertFalse(any(j == "py-" + mod + ".py" for j in out), f"{mod} must be split")

            wall = plan("test_r3_wave1_wall_gaming")
            self.assertEqual(wall.returncode, 0, wall.stderr)
            for cls in ("GamingModeBug001", "OwnProcessesOnlyBug002", "SetwallTests", "StaticTests", "SupervisorTests"):
                self.assertIn(f"pym-test_r3_wave1_wall_gaming.{cls}", wall.stdout.splitlines())

            fresh_cache = root / "fresh-cache"
            args2 = root / "args2"
            args2.mkdir()
            env = _clean_env()
            env["MACSHELL_CHECK_NOCACHE"] = "1"
            harness = (
                f"cache_base={str(fresh_cache)!r}\n"
                f"{fn}\n"
                f"plan_split {str(args2)!r} test_screenshot_search\n"
            )
            bypass = subprocess.run(
                ["bash", "-c", harness], cwd=str(ROOT), env=env,
                capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180,
            )
            self.assertEqual(bypass.returncode, 0, bypass.stderr)
            self.assertIn("pym-test_screenshot_search.ShotFinishScriptTest", bypass.stdout)
            self.assertFalse(fresh_cache.exists(), "nocache plan must not create cache dir")


class ShellSyntaxCacheTests(unittest.TestCase):
    def _shell_syntax_fn(self) -> str:
        return _slice("shell_syntax_check() {", "# Single source of truth for cache policy exceptions.")

    def _run_check(self, files: list[Path], cache: Path, nocache: bool = False) -> subprocess.CompletedProcess[str]:
        fn = self._shell_syntax_fn()
        env = _clean_env()
        if nocache:
            env["MACSHELL_CHECK_NOCACHE"] = "1"
        harness = (
            "fail=0\n"
            'run() { "$@" || fail=1; }\n'
            f"cache_base={str(cache)!r}\n"
            f"sh_files={shlex.quote(' '.join(str(p) for p in files))}\n"
            f"{fn}\n"
            "shell_syntax_check\n"
            'exit "$fail"\n'
        )
        return subprocess.run(
            ["bash", "-c", harness], cwd=str(ROOT), env=env,
            capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180,
        )

    def test_shell_syntax_cache_hits_bypass_and_reports_each_failing_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-shsyn-") as td:
            root = Path(td)
            a = root / "a.sh"
            b = root / "b.sh"
            a.write_text("#!/bin/bash\nx=1\n", encoding="utf-8")
            b.write_text("#!/bin/sh\nx=2\n", encoding="utf-8")
            cache = root / "cache"

            cold = self._run_check([a, b], cache)
            self.assertEqual(cold.returncode, 0, cold.stdout + cold.stderr)
            self.assertIn("shell syntax: 2 ran, 0 cached", cold.stdout)
            self.assertEqual(len(list((cache / "sh-syntax").glob("*.ok"))), 2)

            warm = self._run_check([a, b], cache)
            self.assertEqual(warm.returncode, 0, warm.stdout + warm.stderr)
            self.assertIn("shell syntax: 0 ran, 2 cached", warm.stdout)

            bypass_cache = root / "bypass-cache"
            bypass = self._run_check([a, b], bypass_cache, nocache=True)
            self.assertEqual(bypass.returncode, 0, bypass.stdout + bypass.stderr)
            self.assertIn("shell syntax: 2 ran, 0 cached", bypass.stdout)
            self.assertFalse(bypass_cache.exists(), "nocache shell syntax must not create cache dir")

            bad1 = root / "bad1.sh"
            bad2 = root / "bad2.sh"
            bad1.write_text('#!/bin/bash\necho "unclosed\n', encoding="utf-8")
            bad2.write_text('#!/bin/sh\necho "also unclosed\n', encoding="utf-8")
            bad_cache = root / "bad-cache"
            bad = self._run_check([bad1, bad2], bad_cache)
            self.assertNotEqual(bad.returncode, 0, "two unclosed quotes must fail")
            self.assertIn(str(bad1), bad.stdout + bad.stderr)
            self.assertIn(str(bad2), bad.stdout + bad.stderr)
            self.assertEqual(list((bad_cache / "sh-syntax").glob("*.ok")), [], "syntax failures must not be cached")


class SplitPlanCacheSoundnessTests(unittest.TestCase):
    def _planfn(self) -> str:
        return _slice("# Plan same-module splits", "python_syntax_check() {")

    def _plan(
        self, fn: str, args: Path, cache: Path, mod: str,
        nocache: bool = False, cwd: Path = ROOT,
    ) -> subprocess.CompletedProcess[str]:
        env = _clean_env()
        if nocache:
            env["MACSHELL_CHECK_NOCACHE"] = "1"
        harness = (
            f"cache_base={str(cache)!r}\n"
            f"{fn}\n"
            f"plan_split {str(args)!r} {mod}\n"
        )
        return subprocess.run(
            ["bash", "-c", harness], cwd=str(cwd), env=env,
            capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180,
        )

    def test_plan_py_change_invalidates_cache(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-plankey-") as td:
            root = Path(td)
            cache = root / "cache"
            args = root / "args"
            args.mkdir()
            fn = self._planfn()
            first = self._plan(fn, args, cache, "test_screenshot_search")
            self.assertEqual(first.returncode, 0, first.stderr)
            files = list((cache / "split-plan").glob("*.plan"))
            self.assertEqual(len(files), 1)

            changed = fn.replace("def flat(s):", "def flat(s):  # cache-key probe", 1)
            self.assertNotEqual(changed, fn)
            second = self._plan(changed, args, cache, "test_screenshot_search")
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(second.stdout, first.stdout)
            files = list((cache / "split-plan").glob("*.plan"))
            self.assertEqual(len(files), 2, "changed plan_py must produce a new cache key")
            self.assertEqual(len(list((cache / "split-plan").glob("*.args"))), 0)

    def test_import_fallback_is_not_cached(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-r8-planfall-") as td:
            root = Path(td)
            cache = root / "cache"
            args = root / "args"
            args.mkdir()
            mod = f"test_r8_fallback_probe_{os.getpid()}"
            (root / "tests").mkdir()
            probe = root / "tests" / f"{mod}.py"
            probe.write_text('raise ImportError("transient probe failure")\n', encoding="utf-8")
            r = self._plan(self._planfn(), args, cache, mod, cwd=root)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), f"py-{mod}.py")
            self.assertEqual(list((cache / "split-plan").glob("*.plan")), [], "fallback must never be cached")


class QuietTailTests(unittest.TestCase):
    def _quiet_defs(self) -> str:
        return _slice("is_stt_job() {", "# Plan same-module splits")

    def test_quiet_cap_single_and_stt_classification(self) -> None:
        defs = self._quiet_defs()
        harness = (
            f"{defs}\n"
            "for n in 1 2 3 4 7 8 15 16 32 64; do quiet_cap_single \"$n\"; done\n"
        )
        r = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, timeout=10 if STRICT_TIMING else 30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["1", "1", "1", "1", "1", "2", "3", "4", "4", "4"])
        for job in (
            "pym-test_ai_wave6_stt.RealFixtureEquivalenceAndLatencyTests",
            "py-test_ai_wave6_stt.py",
            "py-test_ai4_wave5_stt_dual_model.py",
        ):
            rr = subprocess.run(
                ["bash", "-c", f"{defs}\nis_stt_job \"$1\"", "_", job],
                capture_output=True, text=True, timeout=10 if STRICT_TIMING else 30,
            )
            self.assertEqual(rr.returncode, 0, job)
        rr = subprocess.run(
            ["bash", "-c", f"{defs}\nis_stt_job \"$1\"", "_", "pym-test_ai5_wave1_ipc_llm_chaos.ColdStart"],
            capture_output=True, text=True, timeout=10 if STRICT_TIMING else 30,
        )
        self.assertNotEqual(rr.returncode, 0)

    def test_quiet_tail_runs_single_capped_before_stt_alone(self) -> None:
        defs = self._quiet_defs()
        with tempfile.TemporaryDirectory(prefix="macshell-r8-quiet-") as td:
            work = Path(td)
            (work / "quiet_order").write_text(
                "s1\ns2\ns3\ns4\n", encoding="utf-8"
            )
            (work / "quiet_stt_order").write_text(
                "stt1\nstt2\n", encoding="utf-8"
            )
            harness = f'''
work={str(work)!r}
njobs=16
{defs}
run_one_job() {{
    local name=$1 slot=$2
    (
        printf 'start %s %s\\n' "$name" "$(date +%s%N)" >> "$work/trace"
        sleep {0.15 if STRICT_TIMING else 0.6}
        printf 'end %s %s\\n' "$name" "$(date +%s%N)" >> "$work/trace"
    ) &
}}
run_quiet_tail
'''
            r = subprocess.run(["bash", "-c", harness], capture_output=True, text=True, timeout=30 if STRICT_TIMING else 90)
            self.assertEqual(r.returncode, 0, r.stderr)
            events = []
            for line in (work / "trace").read_text(encoding="utf-8").splitlines():
                kind, name, ts = line.split()
                events.append((kind, name, int(ts)))
            starts = {n: t for k, n, t in events if k == "start"}
            ends = {n: t for k, n, t in events if k == "end"}
            single_names = ["s1", "s2", "s3", "s4"]
            stt_names = ["stt1", "stt2"]
            max_single_end = max(ends[n] for n in single_names)
            for n in stt_names:
                self.assertGreaterEqual(starts[n], max_single_end, "STT must start after all single quiet jobs")
            for a in stt_names:
                for b in stt_names:
                    if a == b:
                        continue
                    overlap = starts[a] < ends[b] and starts[b] < ends[a]
                    self.assertFalse(overlap, "STT jobs must not overlap")
            intervals = [(starts[n], ends[n]) for n in single_names]
            max_overlap = max(
                sum(1 for s, e in intervals if s <= t < e)
                for t in [s for s, _ in intervals]
            )
            self.assertGreaterEqual(max_overlap, 2, "single-thread quiet jobs should use qcap_single > 1")


class NodeSoloAndWiringTests(unittest.TestCase):
    def test_force_solo_node_tests_are_solo_jobs(self) -> None:
        m = re.search(r"python3 -B -c '(import hashlib, os, re, sys.*?)' \"\$work/args\"", CHECK, re.S)
        self.assertIsNotNone(m)
        assert m is not None
        required = (
            "test_delusional_shared_sync.mjs",
            "test_perf_budgets_465.mjs",
            "test_macos_parity.mjs",
            "test_capture_safety.mjs",
        )
        node_files = [str(p) for p in sorted((ROOT / "tests").glob("test_*.mjs"))]
        with tempfile.TemporaryDirectory(prefix="macshell-r8-nodeb-") as td:
            r = subprocess.run(
                [sys.executable, "-B", "-I", "-c", m.group(1), td, *node_files],
                cwd=str(ROOT), capture_output=True, text=True, check=True, timeout=10 if STRICT_TIMING else 30,
            )
            emitted = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
            for name in required:
                self.assertIn("node-" + name, emitted)
            batched = "\n".join(
                p.read_text(encoding="utf-8") for p in Path(td).glob("nodeb-*")
            )
            for name in required:
                self.assertNotIn(name, batched)


if __name__ == "__main__":
    unittest.main()
