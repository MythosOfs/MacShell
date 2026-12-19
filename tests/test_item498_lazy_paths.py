"""Regression tests for the Item 498 fast-start follow-ups.

- the heavy stdlib imports stay lazy, so `config`/client-ready starts under `python3 -S -I -B`
- the helpers really do start with `-S` (no site-packages) and emit valid JSON
- screenshot-search.describe() turns a hanging/broken HTTP peer into a retryable OSError
  instead of an uncaught http.client.HTTPException
"""
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"

HELPERS = {
    "shell-ai.py": ("aiEnabled", ("http.client", "secrets", "ctypes")),
    "writing-tools.py": ("enabled", ("http.client", "secrets", "ctypes")),
    "notif-ai.py": ("notifAiEnabled", ("http.client", "secrets", "ctypes")),
}


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class LazyImportTest(unittest.TestCase):
    def test_heavy_modules_are_not_imported_at_startup(self):
        # A clean -S -I interpreter that only loads the helper must not pay for http.client/secrets/ctypes.
        probe = (
            "import importlib.util,json,sys\n"
            "p=sys.argv[1]\n"
            "spec=importlib.util.spec_from_file_location('m',p)\n"
            "m=importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            "names=sys.argv[2:]\n"
            "print(json.dumps({n: n in sys.modules for n in names}))\n"
        )
        for filename, (_, lazy) in HELPERS.items():
            with self.subTest(helper=filename):
                out = subprocess.check_output(
                    [sys.executable, "-S", "-I", "-B", "-c", probe, str(ASSETS / filename), *lazy],
                    text=True, timeout=60,
                )
                loaded = json.loads(out)
                for name in lazy:
                    self.assertFalse(loaded[name], f"{filename} imported {name} eagerly")


class SStartSmokeTest(unittest.TestCase):
    def test_helpers_start_without_site_and_emit_json(self):
        with tempfile.TemporaryDirectory() as d:
            env = {
                **os.environ,
                "HOME": d,
                "XDG_CONFIG_HOME": os.path.join(d, "config"),
                "XDG_DATA_HOME": os.path.join(d, "data"),
                "XDG_CACHE_HOME": os.path.join(d, "cache"),
            }
            for filename, (key, _) in HELPERS.items():
                with self.subTest(helper=filename):
                    proc = subprocess.run(
                        [sys.executable, "-S", "-I", "-B", str(ASSETS / filename), "config"],
                        env=env, capture_output=True, text=True, timeout=90,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    data = json.loads(proc.stdout)
                    self.assertIn(key, data)


class DescribeHttpExceptionTest(unittest.TestCase):
    def test_http_exception_becomes_oserror(self):
        screenshot_search = load("screenshot_search_item498", "screenshot-search.py")

        class BrokenConnection:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def close(self):
                pass

            def request(self, *args, **kwargs):
                import http.client
                raise http.client.HTTPException("peer went away")

            def getresponse(self):  # pragma: no cover - request() always raises first
                raise AssertionError("getresponse must not be reached")

        with unittest.mock.patch.object(screenshot_search.shutil, "which", lambda _name: None), \
                unittest.mock.patch.object(screenshot_search, "_port_owned_by_current_uid", lambda _port: True), \
                unittest.mock.patch.object(screenshot_search, "vision_token", lambda: ""), \
                unittest.mock.patch("http.client.HTTPConnection", BrokenConnection):
            with self.assertRaises(OSError) as ctx:
                screenshot_search.describe(b"png-bytes", "image/png", 45999)
        self.assertIn("peer went away", str(ctx.exception))


class PolkitBruteForceTest(unittest.TestCase):
    def test_prompt_has_failure_counter_backoff_and_idle_timeout(self):
        src = (ROOT / "MacShell" / "PolkitAuth.qml").read_text(encoding="utf-8")
        self.assertIn("property int failedAttempts", src)
        self.assertIn("property bool backoff", src)
        self.assertIn("function noteAuthFailure()", src)
        self.assertIn("id: backoffT", src)
        self.assertIn("id: idleTimeout", src)
        # the auth timeout may only end the password phase (phaseProbe), never the privileged command it authorised
        self.assertIn("id: phaseProbe", src)
        self.assertIn('["/usr/bin/sudo", "-k", "-S", "--"].concat(pendingArgv)', src)
        self.assertNotIn('"/usr/bin/sudo", "-n"', src)  # BUG-104: no ticket-dependent second call
        # a re-prompt during cooldown must not wipe the failure counter / backoff
        self.assertIn("maybeDecay()", src)
        self.assertIn("backoffUntilMs", src)
        self.assertIn("lastFailureMs", src)


class UpdateRollbackBehaviorTest(unittest.TestCase):
    """Run the real install.sh functions in a subprocess and prove the EXIT trap rolls back on failure.

    Plain `set -e` does not deliver ERR traps inside functions, so the rollback is wired to EXIT. This test drives
    the actual `cleanup`/`update_rollback` code: one case fails inside `sync_files`, one calls `die()`.
    """

    HARNESS = """#!/usr/bin/env bash
export MACSHELL_INSTALL_LIB_ONLY=1
export PATH="{bin}:$PATH"
set --
source "{install}"
DEST="{root}/dest"
LOCK_DEST="{root}/lock"
GREETER_DEST="{root}/greeter"
BACKUP_DIR="{root}/backups"
BACKUP_TS="testrun"
TMP=""
mkdir -p "$DEST"
printf 'new\\n' > "$DEST/VERSION"
mkdir -p "$BACKUP_DIR/$BACKUP_TS/MacShell"
printf 'old-backup\\n' > "$BACKUP_DIR/$BACKUP_TS/MacShell/VERSION"
UPDATE_IN_PROGRESS=1
UPDATE_OK=0
case "$TEST_MODE" in
    function) sync_files "{root}/missing-source" "$DEST" ;;
    die)      die "planned failure" ;;
    success)  UPDATE_OK=1 ;;
    *)        echo "unknown TEST_MODE" >&2; exit 2 ;;
esac
"""

    def _run(self, mode):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        root = pathlib.Path(d)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        notify_log = root / "notify.log"
        stub = bin_dir / "notify-send"
        stub.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {notify_log}\n", encoding="utf-8")
        stub.chmod(0o755)
        harness = root / "harness.sh"
        harness.write_text(self.HARNESS.format(bin=str(bin_dir), install=str(ROOT / "install.sh"),
                                               root=str(root)), encoding="utf-8")
        env = {**os.environ, "TEST_MODE": mode}
        proc = subprocess.run(["bash", str(harness)], env=env, capture_output=True, text=True, timeout=120)
        return proc, root, notify_log

    def test_function_failure_rolls_back_and_notifies(self):
        proc, root, notify_log = self._run("function")
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((root / "dest" / "VERSION").read_text(), "old-backup\n")
        self.assertTrue(notify_log.is_file())
        self.assertIn("rolled back", notify_log.read_text())

    def test_die_rolls_back_and_notifies(self):
        proc, root, notify_log = self._run("die")
        self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((root / "dest" / "VERSION").read_text(), "old-backup\n")
        self.assertIn("rolled back", notify_log.read_text())

    def test_successful_update_is_not_rolled_back(self):
        proc, root, notify_log = self._run("success")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((root / "dest" / "VERSION").read_text(), "new\n")
        self.assertFalse(notify_log.exists())


class InstallUpdateRollbackTest(unittest.TestCase):
    def test_python_deps_skip_unpinned_pip_install_during_update(self):
        src = (ROOT / "install.sh").read_text(encoding="utf-8")
        start = src.index("setup_python_deps()")
        end = src.index("write_state()", start)
        body = src[start:end]
        self.assertIn('[ "$UPDATE_MODE" = 1 ]', body)
        self.assertLess(body.index('[ "$UPDATE_MODE" = 1 ]'), body.index("pip --disable-pip-version-check"))


if __name__ == "__main__":
    unittest.main()
