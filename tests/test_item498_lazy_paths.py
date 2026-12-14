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
        # the auth timeout must stay separate from the privileged execution phase
        self.assertIn('["/usr/bin/sudo", "-n", "--"].concat(argv)', src)


class InstallUpdateRollbackTest(unittest.TestCase):
    def test_update_failure_rolls_back_and_notifies(self):
        src = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn("trap update_failed ERR", src)
        self.assertIn("update_failed() {", src)
        self.assertIn('notify-send -u critical "MacShell"', src)
        self.assertIn("update_rollback", src)

    def test_python_deps_skip_unpinned_pip_install_during_update(self):
        src = (ROOT / "install.sh").read_text(encoding="utf-8")
        start = src.index("setup_python_deps()")
        end = src.index("write_state()", start)
        body = src[start:end]
        self.assertIn('[ "$UPDATE_MODE" = 1 ]', body)
        self.assertLess(body.index('[ "$UPDATE_MODE" = 1 ]'), body.index("pip --disable-pip-version-check"))


if __name__ == "__main__":
    unittest.main()
