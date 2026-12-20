"""Hard unit & mutation tests for the R3-Wave 5 input-hash result cache and Node batch runner.

Verifies zero false-positives / 100% coverage guarantee:
  1. Unchanged inputs -> verified cache hit (0 real executions) with identical test count
  2. Single-byte mutation in direct OR transitive dependency -> immediate cache invalidation
  3. New file added to an observed directory (listdir/scandir/glob/readdirSync) -> immediate invalidation
  4. Failing jobs (exit != 0) are NEVER cached
  5. MACSHELL_CHECK_NOCACHE=1 always forces fresh execution despite warm cache
  6. Subprocess operating on a repo directory triggers conservative subtree invalidation
  7. Batch preflight matches individual validation and isolates Node batch failures by exact filename
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE_SCRIPT = ROOT / "scripts" / "check-cache.py"
RUN_ALL_MJS = ROOT / "tests" / "run-all.mjs"


def _make_fake_repo(base: Path) -> Path:
    repo = base / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "pkg").mkdir(parents=True)
    (repo / "data").mkdir(parents=True)
    shutil.copy2(RUN_ALL_MJS, repo / "tests" / "run-all.mjs")
    return repo


class CheckCachePythonMutationTests(unittest.TestCase):
    def test_parse_ran_count_handles_spliced_node_batch_marker(self):
        spec = importlib.util.spec_from_file_location("macshell_check_cache_r3", CACHE_SCRIPT)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(
            mod.parse_ran_count("node-batch", "warn: some outputNODE_BATCH_RAN 7 files\n"),
            7,
        )
        self.assertEqual(
            mod.parse_ran_count("node-batch", "NODE_BATCH_RAN 2 files\nerrNODE_BATCH_RAN 9 files  \n"),
            9,
        )
        self.assertEqual(mod.parse_ran_count("node-batch", "aborted mid-batch\n"), None)

    def _run_py(
        self,
        repo: Path,
        cache_dir: Path,
        job_id: str,
        unittest_args: list[str],
        *,
        nocache: bool = False,
        hit_marker: Path | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["MACSHELL_CACHE_DIR"] = str(cache_dir)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if nocache:
            env["MACSHELL_CHECK_NOCACHE"] = "1"
        else:
            env.pop("MACSHELL_CHECK_NOCACHE", None)
        if extra_env:
            env.update(extra_env)
        cmd = [
            sys.executable, "-B", str(CACHE_SCRIPT), "run-py",
            "--repo", str(repo),
            "--job-id", job_id,
        ]
        if hit_marker is not None:
            cmd.extend(["--hit-marker", str(hit_marker)])
        cmd.append("--")
        cmd.extend(unittest_args)
        return subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, timeout=30)

    def test_cache_hit_and_direct_plus_transitive_byte_mutation_invalidation(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "exec_count.txt"

            # Direct data file + transitive Python helper module (helper_a -> helper_b -> data.txt)
            (repo / "data" / "payload.txt").write_text("alpha-1\n", encoding="utf-8")
            (repo / "pkg" / "helper_b.py").write_text(
                "from pathlib import Path\n"
                "def read_value(root):\n"
                "    return (Path(root) / 'data' / 'payload.txt').read_text(encoding='utf-8').strip()\n",
                encoding="utf-8",
            )
            (repo / "pkg" / "helper_a.py").write_text(
                "import helper_b\n"
                "def get_token(root):\n"
                "    return 'tok:' + helper_b.read_value(root)\n",
                encoding="utf-8",
            )
            (repo / "tests" / "test_sample.py").write_text(
                "import os, sys, unittest\n"
                "from pathlib import Path\n"
                "ROOT = Path(__file__).resolve().parents[1]\n"
                "sys.path.insert(0, str(ROOT / 'pkg'))\n"
                "import helper_a\n"
                "class SampleTests(unittest.TestCase):\n"
                "    def test_one(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        n = int(c.read_text()) if c.exists() else 0\n"
                "        c.write_text(str(n + 1))\n"
                "        self.assertTrue(helper_a.get_token(ROOT).startswith('tok:'))\n"
                "    def test_two(self):\n"
                "        self.assertEqual(2 + 2, 4)\n",
                encoding="utf-8",
            )

            extra = {"COUNTER_FILE": str(counter)}
            uargs = ["discover", "-s", "tests", "-p", "test_sample.py", "-v"]

            # 1) Cold miss: executes test body once and reports Ran 2 tests
            m1 = base / "hit1"
            r1 = self._run_py(repo, cache_dir, "py-test_sample.py", uargs, hit_marker=m1, extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertFalse(m1.exists())
            self.assertEqual(counter.read_text(), "1")
            self.assertIn("Ran 2 tests in ", r1.stdout)

            # 2) Warm hit: 0 real executions, exact same test count reported
            m2 = base / "hit2"
            r2 = self._run_py(repo, cache_dir, "py-test_sample.py", uargs, hit_marker=m2, extra_env=extra)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue(m2.exists(), "second identical run must be a cache hit")
            self.assertEqual(counter.read_text(), "1", "cached hit must not re-execute test body")
            self.assertIn("Ran 2 tests in ", r2.stdout)

            # 3) Single-byte mutation in direct data dependency -> instant cache invalidation!
            (repo / "data" / "payload.txt").write_text("alpha-2\n", encoding="utf-8")
            m3 = base / "hit3"
            r3 = self._run_py(repo, cache_dir, "py-test_sample.py", uargs, hit_marker=m3, extra_env=extra)
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
            self.assertFalse(m3.exists(), "1-byte edit in read data file must invalidate cache")
            self.assertEqual(counter.read_text(), "2")

            # 4) Single-byte mutation in transitively imported module (helper_b.py) -> instant invalidation!
            hb = repo / "pkg" / "helper_b.py"
            hb.write_text(hb.read_text(encoding="utf-8") + "# byte\n", encoding="utf-8")
            m4 = base / "hit4"
            r4 = self._run_py(repo, cache_dir, "py-test_sample.py", uargs, hit_marker=m4, extra_env=extra)
            self.assertEqual(r4.returncode, 0, r4.stdout + r4.stderr)
            self.assertFalse(m4.exists(), "1-byte edit in transitively imported module must invalidate cache")
            self.assertEqual(counter.read_text(), "3")

            # 5) MACSHELL_CHECK_NOCACHE=1 forces fresh execution despite warm cache
            m5 = base / "hit5"
            r5 = self._run_py(repo, cache_dir, "py-test_sample.py", uargs, nocache=True, hit_marker=m5, extra_env=extra)
            self.assertEqual(r5.returncode, 0, r5.stdout + r5.stderr)
            self.assertFalse(m5.exists())
            self.assertEqual(counter.read_text(), "4", "MACSHELL_CHECK_NOCACHE=1 must force fresh run")

            # Ensure zero __pycache__ created inside fake repo AND no unread .pyc entries in cache manifest
            self.assertEqual(list(repo.rglob("__pycache__")), [])
            entries = list((cache_dir / "results-v1").glob("*.json"))
            self.assertEqual(len(entries), 1)
            manifest = json.loads(entries[0].read_text(encoding="utf-8"))
            self.assertFalse(
                any(k.endswith((".pyc", ".pyo")) or "__pycache__" in k for k in (manifest.get("repo_files") or {})),
                f"unread .pyc paths must not be recorded in repo_files: {manifest.get('repo_files')}",
            )

    def test_tmpdir_bash_harness_sourcing_repo_file_invalidates_on_mutation(self):
        """Regression for StartAndVerifyTest blocker: bash <TMPDIR/harness.sh> sourcing a repo script."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "exec_count.txt"
            (repo / "install.sh").write_text("greet() { echo expected-ok; }\n", encoding="utf-8")

            # Parent Python never opens install.sh directly; it writes a TMPDIR harness that sources install.sh.
            (repo / "tests" / "test_harness.py").write_text(
                "import os, subprocess, tempfile, unittest\n"
                "from pathlib import Path\n"
                "ROOT = Path(__file__).resolve().parents[1]\n"
                "class HarnessTests(unittest.TestCase):\n"
                "    def test_sources_install_sh_via_tmpdir_harness(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        with tempfile.TemporaryDirectory() as hd:\n"
                "            harness = Path(hd) / 'harness.sh'\n"
                "            harness.write_text(f'source \"{ROOT / \"install.sh\"}\"\\ngreet\\n', encoding='utf-8')\n"
                "            r = subprocess.run(['bash', str(harness)], capture_output=True, text=True, check=True)\n"
                "            self.assertEqual(r.stdout.strip(), 'expected-ok')\n",
                encoding="utf-8",
            )

            extra = {"COUNTER_FILE": str(counter)}
            uargs = ["discover", "-s", "tests", "-p", "test_harness.py", "-v"]

            # 1) Cold populate -> pass
            r1 = self._run_py(repo, cache_dir, "py-test_harness.py", uargs, extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(counter.read_text(), "1")

            # 2) Warm hit when nothing changed
            m2 = base / "hit2"
            r2 = self._run_py(repo, cache_dir, "py-test_harness.py", uargs, hit_marker=m2, extra_env=extra)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue(m2.exists())
            self.assertEqual(counter.read_text(), "1")

            # 3) Mutate install.sh -> MUST be a cache miss and catch the new failure!
            (repo / "install.sh").write_text("greet() { echo broken; }\n", encoding="utf-8")
            m3 = base / "hit3"
            r3 = self._run_py(repo, cache_dir, "py-test_harness.py", uargs, hit_marker=m3, extra_env=extra)
            self.assertNotEqual(r3.returncode, 0, "mutated install.sh sourced by TMPDIR harness must fail!")
            self.assertFalse(m3.exists(), "TMPDIR harness sourcing mutated repo file must never be a cache hit")
            self.assertEqual(counter.read_text(), "2")

    def test_inline_python_dash_c_embedded_repo_path_invalidates_on_mutation(self):
        """Regression: python3 -c reading an embedded repo file path must invalidate on mutation."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "exec_count.txt"
            (repo / "data" / "embedded.txt").write_text("good-value\n", encoding="utf-8")

            # Parent Python never opens data/embedded.txt; only child `python3 -c` reads it via embedded string.
            (repo / "tests" / "test_inline_py.py").write_text(
                "import os, subprocess, sys, unittest\n"
                "from pathlib import Path\n"
                "ROOT = Path(__file__).resolve().parents[1]\n"
                "class InlinePyTests(unittest.TestCase):\n"
                "    def test_python_c_reads_embedded_path(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        target = str(ROOT / 'data' / 'embedded.txt')\n"
                "        code = f'print(open({target!r}, encoding=\"utf-8\").read().strip())'\n"
                "        r = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, check=True)\n"
                "        self.assertEqual(r.stdout.strip(), 'good-value')\n",
                encoding="utf-8",
            )

            extra = {"COUNTER_FILE": str(counter)}
            uargs = ["discover", "-s", "tests", "-p", "test_inline_py.py", "-v"]

            # 1) Cold populate -> pass
            r1 = self._run_py(repo, cache_dir, "py-test_inline_py.py", uargs, extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(counter.read_text(), "1")

            # 2) Warm hit when unchanged
            m2 = base / "hit2"
            r2 = self._run_py(repo, cache_dir, "py-test_inline_py.py", uargs, hit_marker=m2, extra_env=extra)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue(m2.exists())
            self.assertEqual(counter.read_text(), "1")

            # 3) Mutate data/embedded.txt -> MUST be a cache miss and catch the new failure!
            (repo / "data" / "embedded.txt").write_text("bad-value\n", encoding="utf-8")
            m3 = base / "hit3"
            r3 = self._run_py(repo, cache_dir, "py-test_inline_py.py", uargs, hit_marker=m3, extra_env=extra)
            self.assertNotEqual(r3.returncode, 0, "mutated file read by python3 -c must fail!")
            self.assertFalse(m3.exists(), "python3 -c with embedded mutated repo path must never be a cache hit")
            self.assertEqual(counter.read_text(), "2")

    def test_new_file_in_listed_or_globbed_directory_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "exec_count.txt"
            (repo / "data" / "a.txt").write_text("a\n", encoding="utf-8")

            (repo / "tests" / "test_dirscan.py").write_text(
                "import os, unittest\n"
                "from pathlib import Path\n"
                "ROOT = Path(__file__).resolve().parents[1]\n"
                "class DirScanTests(unittest.TestCase):\n"
                "    def test_only_expected_files(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        names = sorted(os.listdir(ROOT / 'data'))\n"
                "        self.assertEqual(names, ['a.txt'])\n",
                encoding="utf-8",
            )

            extra = {"COUNTER_FILE": str(counter)}
            uargs = ["discover", "-s", "tests", "-p", "test_dirscan.py", "-v"]

            r1 = self._run_py(repo, cache_dir, "py-test_dirscan.py", uargs, extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(counter.read_text(), "1")

            # Warm hit
            m2 = base / "hit2"
            r2 = self._run_py(repo, cache_dir, "py-test_dirscan.py", uargs, hit_marker=m2, extra_env=extra)
            self.assertEqual(r2.returncode, 0)
            self.assertTrue(m2.exists())
            self.assertEqual(counter.read_text(), "1")

            # Add a new file in the observed directory -> cache MUST invalidate and test MUST fail!
            (repo / "data" / "b.txt").write_text("intruder\n", encoding="utf-8")
            m3 = base / "hit3"
            r3 = self._run_py(repo, cache_dir, "py-test_dirscan.py", uargs, hit_marker=m3, extra_env=extra)
            self.assertNotEqual(r3.returncode, 0, "new file in observed directory must trigger rerun and catch assertion")
            self.assertFalse(m3.exists())
            self.assertEqual(counter.read_text(), "2")

    def test_failure_is_never_cached(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "exec_count.txt"

            (repo / "tests" / "test_fail.py").write_text(
                "import os, unittest\n"
                "from pathlib import Path\n"
                "class FailTests(unittest.TestCase):\n"
                "    def test_always_fails(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        self.fail('intentional failure')\n",
                encoding="utf-8",
            )

            extra = {"COUNTER_FILE": str(counter)}
            uargs = ["discover", "-s", "tests", "-p", "test_fail.py", "-v"]

            r1 = self._run_py(repo, cache_dir, "py-test_fail.py", uargs, extra_env=extra)
            self.assertNotEqual(r1.returncode, 0)
            self.assertEqual(counter.read_text(), "1")

            # Cache directory must contain zero entries for the failed job
            res_dir = cache_dir / "results-v1"
            entries = list(res_dir.glob("*.json")) if res_dir.exists() else []
            self.assertEqual(entries, [], "failed job must never write a cache entry")

            # Second run with identical inputs must execute again
            m2 = base / "hit2"
            r2 = self._run_py(repo, cache_dir, "py-test_fail.py", uargs, hit_marker=m2, extra_env=extra)
            self.assertNotEqual(r2.returncode, 0)
            self.assertFalse(m2.exists())
            self.assertEqual(counter.read_text(), "2")

    def test_subprocess_with_repo_directory_invalidates_on_subtree_mutation(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "exec_count.txt"
            (repo / "data" / "sub").mkdir(parents=True)
            (repo / "data" / "sub" / "secret.txt").write_text("ok\n", encoding="utf-8")

            # Parent Python never opens secret.txt; a child shell inspects repo/data
            (repo / "tests" / "test_subproc.py").write_text(
                "import os, subprocess, unittest\n"
                "from pathlib import Path\n"
                "ROOT = Path(__file__).resolve().parents[1]\n"
                "class SubprocTests(unittest.TestCase):\n"
                "    def test_shell_reads_subtree(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        c.write_text(str((int(c.read_text()) if c.exists() else 0) + 1))\n"
                "        r = subprocess.run(\n"
                "            ['sh', '-c', 'cat \"$1/sub/secret.txt\"', 'sh', str(ROOT / 'data')],\n"
                "            capture_output=True, text=True, check=True,\n"
                "        )\n"
                "        self.assertEqual(r.stdout.strip(), 'ok')\n",
                encoding="utf-8",
            )

            extra = {"COUNTER_FILE": str(counter)}
            uargs = ["discover", "-s", "tests", "-p", "test_subproc.py", "-v"]

            r1 = self._run_py(repo, cache_dir, "py-test_subproc.py", uargs, extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(counter.read_text(), "1")

            # Mutating file inside subprocess-referenced directory invalidates cache immediately!
            (repo / "data" / "sub" / "secret.txt").write_text("bad\n", encoding="utf-8")
            m2 = base / "hit2"
            r2 = self._run_py(repo, cache_dir, "py-test_subproc.py", uargs, hit_marker=m2, extra_env=extra)
            self.assertNotEqual(r2.returncode, 0)
            self.assertFalse(m2.exists())
            self.assertEqual(counter.read_text(), "2")

    def test_multi_slot_lru_hits_on_edit_revert_edit_and_backwards_compat_single_slot(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "exec_count.txt"
            payload = repo / "data" / "state.txt"
            payload.write_text("state-1\n", encoding="utf-8")

            (repo / "tests" / "test_lru.py").write_text(
                "import os, unittest\n"
                "from pathlib import Path\n"
                "ROOT = Path(__file__).resolve().parents[1]\n"
                "class LruTests(unittest.TestCase):\n"
                "    def test_reads_state(self):\n"
                "        c = Path(os.environ['COUNTER_FILE'])\n"
                "        n = int(c.read_text()) if c.exists() else 0\n"
                "        c.write_text(str(n + 1))\n"
                "        val = (ROOT / 'data' / 'state.txt').read_text(encoding='utf-8').strip()\n"
                "        self.assertTrue(val.startswith('state-'))\n",
                encoding="utf-8",
            )
            extra = {"COUNTER_FILE": str(counter)}
            uargs = ["discover", "-s", "tests", "-p", "test_lru.py", "-v"]

            # Populate 4 distinct valid snapshots (state-1 .. state-4)
            for idx in range(1, 5):
                payload.write_text(f"state-{idx}\n", encoding="utf-8")
                m = base / f"hit_pop_{idx}"
                r = self._run_py(repo, cache_dir, "py-test_lru.py", uargs, hit_marker=m, extra_env=extra)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertFalse(m.exists())
            self.assertEqual(counter.read_text(), "4")

            # Reverting to state-1 (oldest of the 4) and state-2 must both be 0 ms cache HITS!
            for idx in (1, 2, 4):
                payload.write_text(f"state-{idx}\n", encoding="utf-8")
                m = base / f"hit_rev_{idx}"
                r = self._run_py(repo, cache_dir, "py-test_lru.py", uargs, hit_marker=m, extra_env=extra)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertTrue(m.exists(), f"reverting to state-{idx} must hit multi-slot LRU")
            self.assertEqual(counter.read_text(), "4")

            # A 5th distinct snapshot evicts the oldest slot (caps at 4 entries).
            payload.write_text("state-5\n", encoding="utf-8")
            m5 = base / "hit_pop_5"
            r5 = self._run_py(repo, cache_dir, "py-test_lru.py", uargs, hit_marker=m5, extra_env=extra)
            self.assertEqual(r5.returncode, 0, r5.stdout + r5.stderr)
            self.assertFalse(m5.exists())
            self.assertEqual(counter.read_text(), "5")

            files = list((cache_dir / "results-v1").glob("*.json"))
            self.assertEqual(len(files), 1)
            data = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertNotIn("entries", data)
            self.assertEqual(len(data.get("history") or []), 3)

            # Backwards compatibility: a legacy single-slot file without history still hits cleanly.
            legacy = {k: v for k, v in data.items() if k not in ("entries", "history")}
            files[0].write_text(json.dumps(legacy), encoding="utf-8")
            m_leg = base / "hit_legacy"
            r_leg = self._run_py(repo, cache_dir, "py-test_lru.py", uargs, hit_marker=m_leg, extra_env=extra)
            self.assertEqual(r_leg.returncode, 0, r_leg.stdout + r_leg.stderr)
            self.assertTrue(m_leg.exists(), "legacy single-slot cache file must still produce a hit")
            self.assertEqual(counter.read_text(), "5")


class CheckCacheNodeAndPreflightTests(unittest.TestCase):
    def _run_node(
        self,
        repo: Path,
        cache_dir: Path,
        job_id: str,
        node_args: list[str],
        *,
        kind: str = "node",
        nocache: bool = False,
        hit_marker: Path | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["MACSHELL_CACHE_DIR"] = str(cache_dir)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if nocache:
            env["MACSHELL_CHECK_NOCACHE"] = "1"
        else:
            env.pop("MACSHELL_CHECK_NOCACHE", None)
        if extra_env:
            env.update(extra_env)
        cmd = [
            sys.executable, "-B", str(CACHE_SCRIPT), "run-node",
            "--repo", str(repo),
            "--job-id", job_id,
            "--kind", kind,
        ]
        if hit_marker is not None:
            cmd.extend(["--hit-marker", str(hit_marker)])
        cmd.append("--")
        cmd.extend(node_args)
        return subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, timeout=30)

    def test_node_cache_hit_transitive_import_and_dir_mutation_and_preflight(self):
        if not shutil.which("node"):
            self.skipTest("node not installed")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = _make_fake_repo(base)
            cache_dir = base / "cache"
            counter = base / "node_count.txt"

            (repo / "data" / "cfg.txt").write_text("v1", encoding="utf-8")
            (repo / "pkg" / "mod.mjs").write_text(
                "import { readFileSync } from 'node:fs';\n"
                "export function loadCfg() {\n"
                "  return readFileSync(new URL('../data/cfg.txt', import.meta.url), 'utf8');\n"
                "}\n",
                encoding="utf-8",
            )
            (repo / "tests" / "test_node_one.mjs").write_text(
                "import assert from 'node:assert/strict';\n"
                "import { existsSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';\n"
                "import { loadCfg } from '../pkg/mod.mjs';\n"
                "const cf = process.env.COUNTER_FILE;\n"
                "const n = existsSync(cf) ? Number(readFileSync(cf, 'utf8')) : 0;\n"
                "writeFileSync(cf, String(n + 1));\n"
                "assert.equal(loadCfg(), 'v1');\n"
                "assert.deepEqual(readdirSync(new URL('../data', import.meta.url)).sort(), ['cfg.txt']);\n"
                "console.log('ok node one');\n",
                encoding="utf-8",
            )
            (repo / "tests" / "test_node_two.mjs").write_text(
                "import assert from 'node:assert/strict';\n"
                "process.env.LEAKED_VAR = 'should_not_persist';\n"
                "globalThis.__LEAKED_TEST_GLOBAL = 123;\n"
                "assert.equal(1 + 1, 2);\n",
                encoding="utf-8",
            )
            (repo / "tests" / "test_node_three.mjs").write_text(
                "import assert from 'node:assert/strict';\n"
                "assert.equal(process.env.LEAKED_VAR, undefined, 'env leaked across batch');\n"
                "assert.equal(globalThis.__LEAKED_TEST_GLOBAL, undefined, 'global leaked across batch');\n",
                encoding="utf-8",
            )

            extra = {"COUNTER_FILE": str(counter)}
            batch_args = [
                "tests/run-all.mjs", "--",
                "tests/test_node_one.mjs", "tests/test_node_two.mjs", "tests/test_node_three.mjs",
            ]

            # 1) Cold batch run
            r1 = self._run_node(repo, cache_dir, "nodeb-1", batch_args, kind="node-batch", extra_env=extra)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertIn("NODE_BATCH_RAN 3 files", r1.stdout)
            self.assertEqual(counter.read_text(), "1")

            # 2) Preflight sees cache hit and writes log/rc/cached
            specs_file = base / "specs.json"
            jobs_dir = base / "jobs"
            hits_out = base / "hits"
            misses_out = base / "misses"
            specs = [{
                "job_id": "nodeb-1",
                "kind": "node-batch",
                "cmd": ["node", *batch_args],
                "cache_policy": "auto",
            }]
            specs_file.write_text(json.dumps(specs), encoding="utf-8")
            pf_env = {**os.environ, "MACSHELL_CACHE_DIR": str(cache_dir), "PYTHONDONTWRITEBYTECODE": "1", **extra}
            pf_env.pop("MACSHELL_CHECK_NOCACHE", None)
            pf1 = subprocess.run(
                [sys.executable, "-B", str(CACHE_SCRIPT), "preflight",
                 "--repo", str(repo), "--specs", str(specs_file), "--jobs-dir", str(jobs_dir),
                 "--hits-out", str(hits_out), "--misses-out", str(misses_out)],
                cwd=repo, env=pf_env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(pf1.returncode, 0, pf1.stderr)
            self.assertEqual(hits_out.read_text().strip(), "nodeb-1")
            self.assertEqual(misses_out.read_text().strip(), "")
            self.assertIn("NODE_BATCH_RAN 3 files", (jobs_dir / "nodeb-1.log").read_text(encoding="utf-8"))
            self.assertEqual(counter.read_text(), "1")

            # 3) Preflight under MACSHELL_CHECK_NOCACHE=1 forces miss
            pf_nc = subprocess.run(
                [sys.executable, "-B", str(CACHE_SCRIPT), "preflight",
                 "--repo", str(repo), "--specs", str(specs_file), "--jobs-dir", str(base / "jobs_nc"),
                 "--hits-out", str(hits_out), "--misses-out", str(misses_out)],
                cwd=repo, env={**pf_env, "MACSHELL_CHECK_NOCACHE": "1"}, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(pf_nc.returncode, 0)
            self.assertEqual(hits_out.read_text().strip(), "")
            self.assertEqual(misses_out.read_text().strip(), "nodeb-1")

            # 4) Single-byte mutation in transitively imported ESM module invalidates batch!
            mod = repo / "pkg" / "mod.mjs"
            mod.write_text(mod.read_text(encoding="utf-8") + "// change\n", encoding="utf-8")
            m_hit = base / "nhit"
            r2 = self._run_node(repo, cache_dir, "nodeb-1", batch_args, kind="node-batch", hit_marker=m_hit, extra_env=extra)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertFalse(m_hit.exists(), "transitive ESM import edit must invalidate cache")
            self.assertEqual(counter.read_text(), "2")

            # 5) MACSHELL_CHECK_NOCACHE=1 on run-node forces fresh execution despite warm cache
            m_nc = base / "nhit_nc"
            r_nc = self._run_node(
                repo, cache_dir, "nodeb-1", batch_args, kind="node-batch",
                nocache=True, hit_marker=m_nc, extra_env=extra,
            )
            self.assertEqual(r_nc.returncode, 0, r_nc.stdout + r_nc.stderr)
            self.assertFalse(m_nc.exists())
            self.assertEqual(counter.read_text(), "3", "MACSHELL_CHECK_NOCACHE=1 must bypass node cache")

            # 6) Adding a new file in readdirSync-observed directory invalidates cache and catches failure!
            (repo / "data" / "extra.txt").write_text("x", encoding="utf-8")
            r3 = self._run_node(repo, cache_dir, "nodeb-1", batch_args, kind="node-batch", extra_env=extra)
            self.assertNotEqual(r3.returncode, 0)
            self.assertIn("tests/test_node_one.mjs", r3.stdout + r3.stderr, "failing filename must be explicitly printed")
            self.assertEqual(counter.read_text(), "4")


if __name__ == "__main__":
    unittest.main()
