#!/usr/bin/env python3
"""Regression tests for untouched scripts/tools/contrib edge cases."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from strict_timing import STRICT_TIMING

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class BenchMaterializeQuotingTest(unittest.TestCase):
    def test_revision_is_not_passed_to_a_shell(self) -> None:
        bench = _load_module("bench_macshell_100x_wave2", ROOT / "tools" / "bench_macshell_100x.py")
        with tempfile.TemporaryDirectory(prefix="macshell-wave2-bench-") as td:
            base = Path(td)
            repo = base / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True, timeout=10 if STRICT_TIMING else 30)
            (repo / "tracked.txt").write_text("payload\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "tracked.txt"], check=True, timeout=10 if STRICT_TIMING else 30)
            subprocess.run(
                ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-q", "-m", "fixture"],
                check=True, timeout=10 if STRICT_TIMING else 30,
            )

            marker = base / "pwned"
            out = base / "out"
            out.mkdir()
            old_repo = bench.REPO
            bench.REPO = str(repo)
            try:
                with self.assertRaises(subprocess.CalledProcessError):
                    bench.materialize(f"HEAD >/dev/null; touch {marker}", str(out))
                self.assertFalse(marker.exists(), "materialize() executed shell metacharacters from the revision")

                clean = base / "clean"
                clean.mkdir()
                bench.materialize("HEAD", str(clean))
                self.assertTrue((clean / "tracked.txt").is_file())
            finally:
                bench.REPO = old_repo


class EvalCustomGrammarTest(unittest.TestCase):
    def test_endpoint_request_honours_custom_grammar(self) -> None:
        eval_mod = _load_module("eval_wave2", ROOT / "tools" / "shell-ai-tiny" / "eval.py")

        class FakeResponse:
            status = 200

            def read(self) -> bytes:
                return json.dumps({"choices": [{"message": {"content": "chat"}}]}).encode("utf-8")

        class FakeConnection:
            requests: list[dict] = []

            def __init__(self, host, port, timeout=None) -> None:
                self.host = host
                self.port = port
                self.timeout = timeout

            def request(self, method, path, body=None, headers=None) -> None:
                FakeConnection.requests.append(json.loads(body.decode("utf-8")))

            def getresponse(self):
                return FakeResponse()

            def close(self) -> None:
                pass

        with tempfile.TemporaryDirectory(prefix="macshell-wave2-eval-") as td:
            base = Path(td)
            grammar = base / "custom.gbnf"
            grammar.write_text('root ::= "chat"\n', encoding="utf-8")
            eval_set = base / "eval.jsonl"
            eval_set.write_text(
                json.dumps({"id": "item1", "input": "hello", "expect": {"chat": True}}) + "\n",
                encoding="utf-8",
            )
            FakeConnection.requests = []
            stdout = io.StringIO()
            with mock.patch.object(eval_mod.http.client, "HTTPConnection", FakeConnection), \
                    contextlib.redirect_stdout(stdout):
                rc = eval_mod.main([
                    "eval.py", "--eval-set", str(eval_set), "--grammar", str(grammar),
                    "--endpoint", "http://127.0.0.1:8080", "--json",
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(len(FakeConnection.requests), 1)
            self.assertEqual(FakeConnection.requests[0].get("grammar"), 'root ::= "chat"\n')


class GenSettingsIndexQmlEscapeTest(unittest.TestCase):
    def test_qml_js_string_escapes_are_decoded(self) -> None:
        runner_sources = {
            "SettingsWindow.qml": (
                "function show() {\n"
                "    switch (pane) {\n"
                '        case "general":\n'
                '            page.setSource(Qt.resolvedUrl("SettingsPaneGeneral.qml"))\n'
                "            break\n"
                "    }\n"
                "}\n"
            ),
            "SettingsPaneGeneral.qml": (
                "Item {\n"
                r'''    title: I18n.tr("Caf\u00e9 \'ok\'")''' + "\n"
                "}\n"
            ),
        }
        with tempfile.TemporaryDirectory(prefix="macshell-wave2-index-") as td:
            runner = Path(td) / "runner.mjs"
            runner.write_text(
                'import { pathToFileURL } from "node:url";\n'
                'const mod = await import(pathToFileURL(process.argv[2]).href);\n'
                f"const sources = {json.dumps(runner_sources, ensure_ascii=False)};\n"
                "console.log(JSON.stringify(mod.buildIndex(sources)));\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                ["node", str(runner), str(ROOT / "scripts" / "gen-settings-index.mjs")],
                capture_output=True, text=True, timeout=15 if STRICT_TIMING else 45,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(
                json.loads(proc.stdout),
                [{"p": "general", "t": "Café 'ok'"}],
            )


class ManagePartialDownloadTest(unittest.TestCase):
    def test_failed_download_does_not_leave_partial_archive(self) -> None:
        with tempfile.TemporaryDirectory(prefix="macshell-wave2-manage-") as td:
            root = Path(td)
            home = root / "home"
            home.mkdir()
            bins = root / "bin"
            bins.mkdir()
            contrib = root / "contrib"
            contrib.mkdir()
            manage = contrib / "manage"
            shutil.copy2(ROOT / "contrib" / "quickshell-capture-fix" / "manage", manage)
            (contrib / "quickshell-capture-fix.patch").write_text("dummy patch\n", encoding="utf-8")

            quickshell = bins / "quickshell"
            quickshell.write_text(
                "#!/bin/sh\n"
                '[ "$1" = --private-check-compat ] && exit 0\n'
                'echo quickshell stub\n'
                "exit 0\n",
                encoding="utf-8",
            )
            quickshell.chmod(0o755)

            pacman = bins / "pacman"
            pacman.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = "-Q" ] && [ "$2" = "quickshell" ] && [ "$#" = 2 ]; then\n'
                '    echo "quickshell 1.0-1"\n'
                "    exit 0\n"
                "fi\n"
                'if [ "$1" = "-Q" ] && [ "$2" = "quickshell" ]; then\n'
                '    echo "quickshell 1.0-1"\n'
                '    echo "qt6-base 6.8.0-1"\n'
                '    echo "qt6-declarative 6.8.0-1"\n'
                '    echo "qt6-wayland 6.8.0-1"\n'
                "    exit 0\n"
                "fi\n"
                'echo "unexpected pacman call: $*" >&2\n'
                "exit 1\n",
                encoding="utf-8",
            )
            pacman.chmod(0o755)

            git = bins / "git"
            git.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = "clone" ]; then\n'
                "    for last; do :; done\n"
                '    mkdir -p "$last" || exit 1\n'
                "    exit 0\n"
                "fi\n"
                'if [ "$1" = "-C" ]; then\n'
                "    shift 2\n"
                '    if [ "$1" = "archive" ]; then\n'
                "        shift\n"
                '        out=""\n'
                "        while [ $# -gt 0 ]; do\n"
                '            case "$1" in\n'
                '                -o) out=$2; shift 2 ;;\n'
                "                *) shift ;;\n"
                "            esac\n"
                "        done\n"
                '        printf "partial" > "$out" || exit 1\n'
                '        echo "fatal: simulated archive failure" >&2\n'
                "        exit 128\n"
                "    fi\n"
                "    exit 0\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            git.chmod(0o755)

            env = dict(os.environ, HOME=str(home), PATH=f"{bins}:/usr/bin:/bin", LANG="C", LC_ALL="C")
            proc = subprocess.run(
                ["bash", str(manage), "refresh"],
                env=env, capture_output=True, text=True, timeout=20 if STRICT_TIMING else 60,
            )
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            state = home / ".local" / "state" / "quickshell-capture-fix"
            leftovers = sorted(p.name for p in state.glob("*.part"))
            self.assertEqual(leftovers, [], f"partial download files leaked: {leftovers}")


class LyricsFetcherTimeoutTest(unittest.TestCase):
    RUNNER = (
        "import importlib.util, sys, time, types\n"
        "path, budget, delay, result = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4]\n"
        "fake = types.ModuleType('syncedlyrics')\n"
        "def search(query, **kwargs):\n"
        "    time.sleep(delay)\n"
        "    return None if result == 'NONE' else result\n"
        "fake.search = search\n"
        "sys.modules['syncedlyrics'] = fake\n"
        "spec = importlib.util.spec_from_file_location('lyrics_fetcher_wave2', path)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "mod.TOTAL_BUDGET = budget\n"
        "sys.argv = ['lyrics_fetcher.py', 'Artist', 'Title']\n"
        "mod.main()\n"
    )

    def _run(self, budget: str, delay: str, result: str, timeout: float):
        return subprocess.run(
            [sys.executable, "-B", "-c", self.RUNNER,
             str(ROOT / "shared" / "lyrics_fetcher.py"), budget, delay, result],
            capture_output=True, text=True, timeout=timeout,
        )

    def test_stuck_provider_is_bounded_and_normal_result_still_prints(self) -> None:
        try:
            slow = self._run("0.2", "3" if STRICT_TIMING else "9", "NONE", timeout=0.9 if STRICT_TIMING else 2.7)
        except subprocess.TimeoutExpired:
            self.fail("lyrics_fetcher has no time budget and hung on a stuck provider")
        self.assertEqual(slow.returncode, 0, slow.stderr)
        self.assertEqual(slow.stdout, "")

        quick = self._run("1.0", "0", "[00:01] hi", timeout=3 if STRICT_TIMING else 9)
        self.assertEqual(quick.returncode, 0, quick.stderr)
        self.assertEqual(json.loads(quick.stdout), {"syncedLyrics": "[00:01] hi"})


if __name__ == "__main__":
    unittest.main()
