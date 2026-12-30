"""scripts/check.sh stops at the first confirmed failure, leaves no process behind and runs tests of changed files first.

Runs the real script in a small git repo of its own, with stubs for what the repo's static checks need.
"""
import contextlib
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse_sh_extra(check_text: str, root: Path) -> tuple[str, ...]:
    match = re.search(r"^sh_extra=\(\n(.*?)^\)$", check_text, flags=re.M | re.S)
    if not match:
        raise AssertionError(
            "scripts/check.sh: sh_extra=(...) block not found; keep it parseable or update parse_sh_extra "
            "in tests/test_check_failfast.py"
        )
    entries = []
    for line in match.group(1).splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            entries.extend(shlex.split(line, comments=True))
    if not entries:
        raise AssertionError(
            "scripts/check.sh: sh_extra has no entries; add the shell scripts or update parse_sh_extra "
            "in tests/test_check_failfast.py"
        )
    expanded = []
    for entry in entries:
        if any(ch in entry for ch in "*?["):
            matches = sorted(p.relative_to(root).as_posix() for p in root.glob(entry) if p.is_file())
            if not matches:
                raise AssertionError(
                    f"scripts/check.sh: sh_extra glob {entry!r} matches no file under {root}; "
                    "fix sh_extra or update parse_sh_extra in tests/test_check_failfast.py"
                )
            expanded.extend(matches)
        else:
            if not (root / entry).is_file():
                raise AssertionError(
                    f"scripts/check.sh: sh_extra entry {entry!r} is not a file under {root}; "
                    "fix sh_extra or update parse_sh_extra in tests/test_check_failfast.py"
                )
            expanded.append(entry)
    return tuple(expanded)


CHECK_SH = (ROOT / "scripts/check.sh").read_text(encoding="utf-8")
SH_EXTRA = parse_sh_extra(CHECK_SH, ROOT)
STUB_SH = tuple(dict.fromkeys((*SH_EXTRA, "scripts/sync-shared.sh")))


def assert_sh_extra_stubbed(stubs: tuple[str, ...], check_text: str = CHECK_SH, root: Path = ROOT) -> None:
    missing = sorted(set(parse_sh_extra(check_text, root)) - set(stubs))
    if missing:
        raise AssertionError(
            "tests/test_check_failfast.py STUB_SH is missing sh_extra scripts from scripts/check.sh: "
            + ", ".join(missing)
            + "; derive STUB_SH from parse_sh_extra instead of hardcoding"
        )


assert_sh_extra_stubbed(STUB_SH)
HEAD = "import os, subprocess, time, unittest\nBOX = os.environ['FAILFAST_BOX']\n" \
       "def note(x):\n    with open(BOX + '/ran', 'a') as fh:\n        fh.write(x + '\\n')\n"


def module(name: str, body: str = "pass") -> str:
    return f"{HEAD}class T(unittest.TestCase):\n    def test_it(self):\n        note({name!r})\n        {body}\n"


def alive(marker: str) -> dict[int, str]:
    found = {}
    for proc in Path("/proc").iterdir():
        if proc.name.isdigit():
            try:
                if marker.encode() in (proc / "environ").read_bytes() and "\nState:\tZ" not in (proc / "status").read_text():
                    found[int(proc.name)] = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode()[:120]
            except OSError:
                pass
    return found


class CheckFailFastTest(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory(prefix="ff-")
        self.addCleanup(holder.cleanup)
        self.box = Path(holder.name) / "box"
        self.box.mkdir()
        self.addCleanup(self.kill_rest)
        self.repo = Path(holder.name) / "repo"
        for rel in STUB_SH:
            self.write(rel, "#!/bin/sh\nexit 0\n")
        self.write("tests/qml_runtime_smoke.py", "print('ok')\n")
        self.write("scripts/qmllint-flags.txt", (ROOT / "scripts/qmllint-flags.txt").read_text(encoding="utf-8"))
        self.write("tests/test_node.mjs", "process.exit(0);\n")
        shutil.copy(ROOT / "scripts/check-cache.py", self.repo / "scripts")
        shutil.copy(ROOT / "tests/run-all.mjs", self.repo / "tests")
        # The real list names modules this repo does not have.
        check = (ROOT / "scripts/check.sh").read_text(encoding="utf-8")
        check, n = re.subn(r'^split_mods=".*"$', 'split_mods=""', check, flags=re.M)
        self.assertEqual(n, 1)
        self.write("scripts/check.sh", check)
        self.git("init", "-q", "-b", "main")

    def kill_rest(self) -> None:
        for pid in alive(f"FAILFAST_BOX={self.box}"):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)

    def write(self, rel: str, text: str) -> None:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *args], cwd=self.repo, check=True,
                       capture_output=True, timeout=30)

    def commit(self) -> None:
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def check(self, jobs: int = 4, **extra: str) -> tuple[int, str, float]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MACSHELL_", "GIT_"))}
        env.update(MACSHELL_NO_WORKER_JOB="1", MACSHELL_RENDERED_SCROLL="0", MACSHELL_TEST_JOBS=str(jobs),
                   MACSHELL_CACHE_DIR=str(self.box / "cache"), FAILFAST_BOX=str(self.box), **extra)
        begin = time.monotonic()
        with open(self.box / "log", "w+", encoding="utf-8") as log:
            # A file, not a pipe: an orphan holding the pipe would block here instead of being found below.
            rc = subprocess.run(["bash", "scripts/check.sh"], cwd=self.repo, env=env, stdout=log, stderr=log,
                                timeout=60).returncode
            log.seek(0)
            out = log.read()
        took = time.monotonic() - begin
        self.assertEqual(alive(f"FAILFAST_BOX={self.box}"), {}, out[-3000:])
        return rc, out, took

    def ran(self) -> list[str]:
        path = self.box / "ran"
        return path.read_text(encoding="utf-8").split() if path.exists() else []

    def test_confirmed_failure_stops_the_run_and_its_orphans(self) -> None:
        # The sleeper ignores SIGTERM in a session of its own, without its parent it belongs to nobody.
        self.write("tests/test_slow.py", module("slow", "subprocess.run(['setsid', '-w', 'sh', '-c', \"trap '' TERM; sleep 100; sleep 100\"])"))
        self.write("tests/test_red.py", module("red", "time.sleep(1); self.fail('broken')"))
        self.commit()
        rc, out, took = self.check()
        self.assertEqual(rc, 1, out[-3000:])
        self.assertIn("stopped at the first confirmed failure", out)
        self.assertIn("AssertionError: broken", out)
        self.assertIn("CHECKS FAILED", out)
        self.assertEqual(self.ran().count("red"), 2, "red in the run and again on its own")
        self.assertLess(took, 50, "test_slow takes 200 s")

    def test_static_failure_stops_the_run(self) -> None:
        self.write("tests/test_slow.py", module("slow", "time.sleep(100)"))
        self.write("helper.py", "def broken(:\n")
        self.commit()
        rc, out, _ = self.check()
        self.assertEqual(rc, 1, out[-3000:])
        self.assertIn("FAILED: bg:syntax", out)
        self.assertIn("helper.py", out)

    def test_failure_during_the_list_of_changed_files_is_shown(self) -> None:
        self.write("tests/test_slow.py", module("slow", "time.sleep(100)"))
        # The smoke test fails, and fails again, while the main shell waits for git.
        self.write("tests/qml_runtime_smoke.py", "import os, sys, time\n"
                   "while not os.path.exists(os.environ['FAILFAST_BOX'] + '/listing'):\n    time.sleep(0.05)\nsys.exit('smoke broken')\n")
        self.commit()
        self.write("tool.txt", "1\n")
        bin_dir = self.box / "bin"
        bin_dir.mkdir()
        slow_git = bin_dir / "git"
        slow_git.write_text(f"#!/bin/sh\ncase \"$*\" in 'diff --name-only'*) : > {self.box}/listing; sleep 5 ;; esac\nexec {shutil.which('git')} \"$@\"\n")
        slow_git.chmod(0o755)
        rc, out, _ = self.check(PATH=f"{bin_dir}:{os.environ['PATH']}")
        self.assertEqual(rc, 1, out[-3000:])
        self.assertIn("FAILED: bg:smoke", out)

    def test_unconfirmed_failure_does_not_stop_the_run_nor_turn_it_green(self) -> None:
        self.write("tests/test_flaky.py", module("flaky", "f = BOX + '/f'; first = not os.path.exists(f); open(f, 'w').close(); self.assertFalse(first)"))
        self.write("tests/test_late.py", module("late", "time.sleep(4)"))
        self.commit()
        rc, out, _ = self.check()
        self.assertEqual(rc, 1, out[-3000:])
        self.assertNotIn("stopped at the first", out)
        self.assertIn("FLAKY, red in the run but green alone: py-test_flaky.py", out)
        self.assertIn("ran 2 tests in 2 jobs", out)
        shutil.rmtree(self.box / "cache")
        (self.box / "f").unlink()
        rc, out, _ = self.check(MACSHELL_RETRY_ALONE="1")
        self.assertEqual(rc, 0, out[-3000:])

    def test_off_switch_shows_every_failure(self) -> None:
        for name in ("a", "b"):
            self.write(f"tests/test_{name}.py", module(name, f"self.fail('broken {name}')"))
        self.commit()
        rc, out, _ = self.check(MACSHELL_FAILFAST="0")
        self.assertEqual(rc, 1, out[-3000:])
        self.assertIn("broken a", out)
        self.assertIn("broken b", out)
        self.assertEqual(sorted(self.ran()), ["a", "b"])

    def test_sh_extra_parser_tracks_check_sh_and_real_files(self) -> None:
        parsed = parse_sh_extra(CHECK_SH, ROOT)
        self.assertEqual(parsed, SH_EXTRA)
        for rel in ("MacShell/macshell-update", "contrib/luciole/macshell-luciole",
                    "contrib/luciole/scripts/Duplicate", "contrib/luciole/scripts/Tag Blue"):
            self.assertIn(rel, parsed)
        for path in sorted((ROOT / "contrib/luciole/scripts").iterdir()):
            if path.is_file() and os.access(path, os.X_OK):
                self.assertIn(path.relative_to(ROOT).as_posix(), parsed)
        for rel in parsed:
            self.assertTrue((ROOT / rel).is_file(), rel)
            self.assertTrue(os.access(ROOT / rel, os.X_OK), rel)
        self.assertEqual(set(STUB_SH), set(parsed) | {"scripts/sync-shared.sh"})
        unstubbed = tuple(p for p in STUB_SH if p != "contrib/luciole/scripts/Duplicate")
        with self.assertRaisesRegex(AssertionError, "contrib/luciole/scripts/Duplicate"):
            assert_sh_extra_stubbed(unstubbed)

    def test_sh_extra_parser_fails_loudly_on_bad_definition(self) -> None:
        for text in ("#!/bin/sh\n", "sh_extra=(\n    MacShell/macshell-update\n"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(AssertionError, "sh_extra"):
                    parse_sh_extra(text, ROOT)
        with self.assertRaisesRegex(AssertionError, "sh_extra"):
            parse_sh_extra("sh_extra=(\n)\n", ROOT)
        with self.assertRaisesRegex(AssertionError, "matches no file"):
            parse_sh_extra("sh_extra=(\n    missing-glob/*\n)\n", ROOT)
        with self.assertRaisesRegex(AssertionError, "not a file"):
            parse_sh_extra("sh_extra=(\n    missing-script\n)\n", ROOT)

    def test_tests_of_changed_files_run_first_and_all_run_once(self) -> None:
        names = ["a", "b", "c", "names_it", "changed"]
        for name in names:
            self.write(f"tests/test_{name}.py", module(name) + ("# covers tool.txt\n" if name == "names_it" else ""))
        # test_r4_e2e_headless.py is in the quiet group, which runs last
        self.write("tests/test_r4_e2e_headless.py", module("quiet"))
        self.write("tool.txt", "1\n")
        self.commit()
        self.git("checkout", "-qb", "work")
        self.write("tests/test_changed.py", module("changed") + "# edited\n")
        self.commit()
        self.write("tests/test_r4_e2e_headless.py", module("quiet") + "# edited\n")
        self.write("tool.txt", "2\n")
        rc, out, _ = self.check(jobs=1)
        self.assertEqual(rc, 0, out[-3000:])
        self.assertIn("ran 6 tests in 6 jobs", out)
        self.assertEqual(self.ran()[:3], ["changed", "quiet", "names_it"])
        self.assertEqual(sorted(self.ran()), sorted([*names, "quiet"]))

        (self.box / "ran").unlink()
        shutil.rmtree(self.box / "cache")
        rc, out, _ = self.check(jobs=1, MACSHELL_CHANGED_BASE="none")
        self.assertEqual(rc, 0, out[-3000:])
        self.assertEqual(self.ran()[-1], "quiet")


if __name__ == "__main__":
    unittest.main()
