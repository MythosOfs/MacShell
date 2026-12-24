#!/usr/bin/env python3
"""Item 914: job logs of cache hits survive a parallel run's prune, and open-path.sh really opens through xdg-open."""
import argparse
import errno
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
OPEN_PATH = ROOT / "MacShell" / "assets" / "open-path.sh"


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


CC = load("r13_check_cache", "scripts/check-cache.py")


class ParallelCacheTest(unittest.TestCase):
    JOBS = 12

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="r13-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"MACSHELL_CACHE_DIR": str(self.tmp / "cache")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("MACSHELL_CHECK_NOCACHE", None)
        self.specs = [{"job_id": f"py-{i}", "kind": "python", "cmd": ["t", str(i)]} for i in range(self.JOBS)]
        for spec in self.specs:
            CC.write_result_entry(self.path(spec), self.entry(spec, "one"))

    def path(self, spec):
        return CC.results_cache_dir() / f"{CC.job_cache_key(spec['job_id'], spec['kind'], spec['cmd'])}.json"

    def entry(self, spec, state):
        return {**spec, "version": 1, "tree_digest": state, "stdout_stderr": self.log(spec, state)}

    def log(self, spec, state):
        return f"{spec['job_id']} {state}\n" * 50 + "Ran 1 test in 0.1s\n"

    def preflight(self):
        (self.tmp / "specs.json").write_text(json.dumps(self.specs), encoding="utf-8")
        args = argparse.Namespace(repo=str(ROOT), specs=str(self.tmp / "specs.json"), jobs_dir=str(self.tmp / "jobs"),
                                  hits_out=str(self.tmp / "hits"), misses_out=str(self.tmp / "misses"))
        with mock.patch.object(CC, "validate_entry", return_value=True):
            self.assertEqual(CC.cmd_preflight(args), 0)
        return (self.tmp / "hits").read_text().split(), (self.tmp / "misses").read_text().split()

    def prune_all(self):
        for spec in self.specs:
            CC._prune_log_blobs(self.path(spec), {})
        self.assertEqual(list((CC.results_cache_dir() / "logs").glob("*.log")), [])

    def assert_logs_complete(self):
        for spec in self.specs:
            self.assertEqual((self.tmp / "jobs" / f"{spec['job_id']}.log").read_text(encoding="utf-8"), self.log(spec, "one"))

    def test_hit_logs_survive_a_prune(self):
        hits, misses = self.preflight()
        self.assertEqual((len(hits), misses), (self.JOBS, []))
        self.prune_all()
        self.assert_logs_complete()

    def test_hit_logs_survive_a_prune_across_filesystems(self):
        with mock.patch.object(CC.os, "link", side_effect=OSError(errno.EXDEV, "cross-device")):
            hits, _ = self.preflight()
        self.assertEqual(len(hits), self.JOBS)
        self.prune_all()
        self.assert_logs_complete()

    def test_blob_pruned_during_preflight_is_a_miss(self):
        real = CC._scan_log_names

        def scan_then_prune(logs_dir):
            names = real(logs_dir)
            self.prune_all()
            return names
        with mock.patch.object(CC, "_scan_log_names", side_effect=scan_then_prune):
            hits, misses = self.preflight()
        self.assertEqual((hits, len(misses)), ([], self.JOBS))
        self.assertEqual(list((self.tmp / "jobs").iterdir()), [])

    def test_parallel_writers_keep_each_others_entry_and_log(self):
        spec = self.specs[0]
        path = self.path(spec)
        for i in range(40):
            states = [f"{i}-a", f"{i}-b"]
            gate = threading.Barrier(2)

            def write(state):
                gate.wait()
                CC.write_result_entry(path, self.entry(spec, state))
            threads = [threading.Thread(target=write, args=(s,)) for s in states]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            stored = {e["tree_digest"]: e["stdout_stderr"] for e in CC.load_cache_entries(path)}
            for s in states:
                self.assertEqual(stored.get(s), self.log(spec, s), f"round {i}: entry {s} lost")


class OpenPathTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="r13-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for d in ("bin", "home", "data/applications", "files"):
            (self.tmp / d).mkdir(parents=True)
        self.files = self.tmp / "files"
        # rejects every option like xdg-open 1.2.1
        self.tool("xdg-open", 'case "$1" in -*) echo "unexpected option" >&2; exit 1 ;; esac\n'
                              '[ $# = 1 ] || exit 1\nprintf "xdg-open|%s\\n" "$1" >> "$LOG"')
        self.tool("viewer", "exit 0")
        self.tool("gio", '[ "$1" = info ] && { echo "  standard::content-type: ${GIO_TYPE:-text/plain}"; exit 0; }\nprintf "gio|%s|%s|%s\\n" "$1" "$2" "$3" >> "$LOG"')
        self.tool("notify-send", "exit 0")
        self.tool("zenity", "exit 1")
        self.tool("xdg-mime", 'if [ "$2" = filetype ]; then echo "text/plain; charset=x"; \n'
                              'elif [ "$3" = text/plain ]; then echo "$HANDLER"; else echo "other.desktop"; fi')
        self.handler("viewer.desktop", "Exec=viewer %f\nTerminal=false\n[Desktop Action x]\nExec=viewer \"new window\"\n")

    def tool(self, name, body):
        p = self.tmp / "bin" / name
        p.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        p.chmod(0o755)

    def handler(self, name, body):
        (self.tmp / "data" / "applications" / name).write_text(f"[Desktop Entry]\n{body}", encoding="utf-8")

    def open(self, arg, handler="viewer.desktop", gio_type="text/plain"):
        log = self.tmp / "log"
        log.write_text("")
        r = subprocess.run(["bash", str(OPEN_PATH), arg], cwd=self.files, capture_output=True, text=True, timeout=20, env={
            "HOME": str(self.tmp / "home"), "XDG_DATA_HOME": str(self.tmp / "data"), "XDG_DATA_DIRS": str(self.tmp / "none"),
            "PATH": f"{self.tmp / 'bin'}:/usr/bin:/bin", "LOG": str(log), "HANDLER": handler, "GIO_TYPE": gio_type})
        return r.returncode, log.read_text(encoding="utf-8").splitlines()

    def test_files_open_directly_with_xdg_open(self):
        for name in ("a.txt", "with space.txt", "-foo.txt", "--help", "ä'\"$(x)&;#%20.txt", "mailto:x.txt"):
            (self.files / name).write_text("x")
            want = (0, [f"xdg-open|{self.files / name}"])
            with self.subTest(name=name):
                self.assertEqual(self.open(str(self.files / name)), want)
                self.assertEqual(self.open(name), want, "relative path")

    def test_web_urls_open_directly_with_xdg_open(self):
        for url in ("https://example.org/a?b=c&d=%20#e", "HTTP://localhost:8080/"):
            self.assertEqual(self.open(url), (0, [f"xdg-open|{url}"]))

    def test_other_schemes_options_and_missing_files_open_nothing(self):
        for arg in ("--version", "ssh://host", "javascript:alert(1)", "file:///etc/passwd", str(self.files / "gone")):
            self.assertEqual(self.open(arg), (1, []), arg)

    def test_handlers_xdg_open_cannot_start_go_to_gio(self):
        f = self.files / "Makefile"
        f.write_text("x")
        self.handler("term.desktop", "Exec=vim %F\nTerminal=true\n")
        self.handler("quoted.desktop", 'Exec=sh -c "exec viewer \\"$1\\"" sh %f\n')
        self.handler("gone.desktop", "Exec=no-such-program-r13 %f\n")
        for handler in ("gone.desktop", "term.desktop", "quoted.desktop", "not-installed.desktop", ""):
            self.assertEqual(self.open(str(f), handler), (0, [f"gio|open|--|{f}"]), handler)

    def test_type_that_only_gio_recognises_keeps_its_app(self):
        f = self.files / "notes.md"
        f.write_text("x")
        self.assertEqual(self.open(str(f), gio_type="text/markdown"), (0, [f"gio|open|--|{f}"]))
        self.assertEqual(self.open(str(f), "other.desktop", "text/x-same-app"), (0, [f"gio|open|--|{f}"]), "app not installed")
        self.handler("other.desktop", "Exec=viewer %f\n")
        self.assertEqual(self.open(str(f), "other.desktop", "text/x-same-app"), (0, [f"xdg-open|{f}"]))

    def test_untrusted_launchers_still_need_a_yes(self):
        for name in ("x.desktop", "x.AppImage"):
            (self.files / name).write_text("x")
            self.assertEqual(self.open(str(self.files / name)), (1, []))


class E2EOutputTest(unittest.TestCase):
    def test_default_output_is_outside_the_worktree(self):
        e2e = load("r13_e2e", "tests/e2e_interactive_hyprland.py")
        out = Path(e2e.build_parser().parse_args([]).out).resolve()
        self.assertFalse(out.is_relative_to(ROOT), out)


if __name__ == "__main__":
    unittest.main()
