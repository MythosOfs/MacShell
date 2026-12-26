"""AI11-W3: the seven AI thin-launchers answer cold-start commands without compiling their core.

Idle `status`/`stop`, client EOF, `--help` and `tag` must stay byte-identical to the `*_core.py`
behaviour, stay under the 9 ms cold-start budget, and delegate to the core unchanged whenever a
daemon socket exists or stdin carries a request.
"""
from __future__ import annotations

import ast
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
FAST_FLAGS = [sys.executable, "-S", "-I", "-B"]
COLD_CAP_MS = 9.0
PARALLEL_SAFETY_CAP_MS = 50.0
ALLOWED_TOP_IMPORTS = {"__future__", "os", "sys", "posix"}
LAUNCHERS = (
    "writing-tools.py",
    "notif-ai.py",
    "shell-ai.py",
    "spotlight-search.py",
    "spotlight-providers.py",
    "screenshot-search.py",
    "live-transcribe.py",
)

# launcher -> (core module, socket path inside the runtime dir, argv shape the core main() expects)
SOCKET_LAUNCHERS = {
    "writing-tools.py": ("writing_tools_core.py", "macshell-writing-tools.sock", "full"),
    "notif-ai.py": ("notif_ai_core.py", "macshell-notif-ai.sock", "full"),
    "shell-ai.py": ("shell_ai_core.py", "macshell-shell-ai.sock", "full"),
    "live-transcribe.py": ("live_transcribe_core.py", "macshell/live-transcribe.sock", "command"),
}
CLIENT_LAUNCHERS = ("spotlight-search.py", "spotlight-providers.py", "screenshot-search.py", "live-transcribe.py")
COLD_COMMANDS = (
    ("live-transcribe.py", ("status",)),
    ("live-transcribe.py", ("stop",)),
    ("writing-tools.py", ("status",)),
    ("notif-ai.py", ("status",)),
    ("shell-ai.py", ("status",)),
    ("spotlight-search.py", ("client",)),
    ("screenshot-search.py", ("--help",)),
    # `tag` is measured without hyprctl on PATH: the wave removes the core compile, not the window lookup.
    ("screenshot-search.py", ("tag", "{shot}", "screen")),
)
CORE_MAIN_PROBE = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("ai11w3_core", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
sys.exit(mod.main(["core", sys.argv[2]] if sys.argv[3] == "full" else [sys.argv[2]]))
"""
CORE_CLI_PROBE = """
import importlib.util, sys
sys.argv[0] = "screenshot-search.py"
spec = importlib.util.spec_from_file_location("ai11w3_cli", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
sys.exit(mod.main_cli(sys.argv[3:], description=sys.argv[2] or None))
"""
TRACE_PROBE = """
import builtins, json, runpy, sys
opened, imported = [], []
real_open = builtins.open
def watch_open(file, *args, **kwargs):
    opened.append(str(file))
    return real_open(file, *args, **kwargs)
builtins.open = watch_open
class Watch:
    def find_spec(self, name, path=None, target=None):
        imported.append(name)
        return None
sys.meta_path.insert(0, Watch())
sys.argv = sys.argv[1:2] + [sys.argv[2]] + sys.argv[3:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
    code = 0
except SystemExit as exc:
    code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
sys.stderr.write(json.dumps({"code": code, "opened": opened, "imported": imported}))
"""


def _env(tmp: str) -> dict:
    runtime = os.path.join(tmp, "run")
    os.makedirs(runtime, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MACSHELL_", "PYTHON"))}
    env.update({
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": tmp,
        "XDG_RUNTIME_DIR": runtime,
        "XDG_CONFIG_HOME": os.path.join(tmp, "config"),
        "XDG_DATA_HOME": os.path.join(tmp, "data"),
        "XDG_CACHE_HOME": os.path.join(tmp, "cache"),
        "XDG_STATE_HOME": os.path.join(tmp, "state"),
    })
    return env


def _run(args, env, stdin=b"", timeout=180):
    return subprocess.run(args, input=stdin, capture_output=True, env=env, timeout=timeout)


def _launcher(name: str, *argv: str, env: dict):
    return _run(FAST_FLAGS + [str(ASSETS / name), *argv], env)


def _core_main(core: str, command: str, shape: str, env: dict):
    return _run(FAST_FLAGS + ["-c", CORE_MAIN_PROBE, str(ASSETS / core), command, shape], env)


def _core_cli(argv, description: str, env: dict):
    return _run(FAST_FLAGS + ["-c", CORE_CLI_PROBE, str(ASSETS / "screenshot_search_core.py"),
                              description, *argv], env)


class _FakeDaemon:
    """A one-line JSON unix-socket peer standing in for a running AI daemon."""

    def __init__(self, path: str, reply: bytes = b'{"ok": true, "running": true, "note": "fake-daemon"}\n'):
        self.path = path
        self.reply = reply
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen(8)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.recv(65536)
                    conn.sendall(self.reply)
                except OSError:
                    pass

    def close(self) -> None:
        try:
            self.server.close()
        except OSError:
            pass
        try:
            os.unlink(self.path)
        except OSError:
            pass


class IdleStatusParityTest(unittest.TestCase):
    """No socket: the launcher prints exactly what the core prints, without compiling the core."""

    def test_idle_status_and_stop_match_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            for name, (core, _, shape) in SOCKET_LAUNCHERS.items():
                for command in ("status", "stop"):
                    with self.subTest(launcher=name, command=command):
                        fast = _launcher(name, command, env=env)
                        slow = _core_main(core, command, shape, env)
                        self.assertEqual(fast.returncode, slow.returncode, fast.stderr)
                        self.assertEqual(fast.stdout, slow.stdout)
                        self.assertEqual(fast.stderr, slow.stderr)

    def test_idle_status_matches_core_without_runtime_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            env.pop("XDG_RUNTIME_DIR")
            for name, (core, _, shape) in SOCKET_LAUNCHERS.items():
                with self.subTest(launcher=name):
                    fast = _launcher(name, "status", env=env)
                    slow = _core_main(core, "status", shape, env)
                    self.assertEqual(fast.returncode, slow.returncode, fast.stderr)
                    self.assertEqual(fast.stdout, slow.stdout)

    def test_transcribe_socket_override_is_honoured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            env["MACSHELL_TRANSCRIBE_SOCKET"] = os.path.join(tmp, "custom", "transcribe.sock")
            fast = _launcher("live-transcribe.py", "status", env=env)
            slow = _core_main("live_transcribe_core.py", "status", "command", env)
            self.assertEqual(fast.returncode, slow.returncode)
            self.assertEqual(fast.stdout, slow.stdout)

    def test_stale_socket_file_falls_back_like_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            for name, (core, socket_rel, shape) in SOCKET_LAUNCHERS.items():
                path = os.path.join(env["XDG_RUNTIME_DIR"], socket_rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                pathlib.Path(path).write_bytes(b"")
                try:
                    fast = _launcher(name, "status", env=env)
                    slow = _core_main(core, "status", shape, env)
                finally:
                    os.unlink(path)
                with self.subTest(launcher=name):
                    self.assertEqual(fast.returncode, slow.returncode, fast.stderr)
                    self.assertEqual(fast.stdout, slow.stdout)

    def test_idle_status_ignores_models_dir_like_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            env["MACSHELL_MODELS_DIR"] = os.path.join(tmp, "custom-models")
            fast = _launcher("live-transcribe.py", "status", env=env)
            slow = _core_main("live_transcribe_core.py", "status", "command", env)
            self.assertEqual(fast.returncode, slow.returncode, fast.stderr)
            self.assertEqual(fast.stdout, slow.stdout)
            self.assertNotIn(env["MACSHELL_MODELS_DIR"], json.loads(fast.stdout)["model"])


class RunningDaemonDelegationTest(unittest.TestCase):
    """A live socket means the launcher hands over to the core and answers like the core."""

    def test_status_delegates_to_live_daemon(self) -> None:
        for name in ("writing-tools.py", "live-transcribe.py"):
            core, socket_rel, shape = SOCKET_LAUNCHERS[name]
            with tempfile.TemporaryDirectory() as tmp:
                env = _env(tmp)
                path = os.path.join(env["XDG_RUNTIME_DIR"], socket_rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                daemon = _FakeDaemon(path)
                try:
                    fast = _launcher(name, "status", env=env)
                    slow = _core_main(core, "status", shape, env)
                finally:
                    daemon.close()
                with self.subTest(launcher=name):
                    self.assertEqual(fast.returncode, slow.returncode, fast.stderr)
                    self.assertEqual(fast.stdout, slow.stdout)
                    self.assertIn("fake-daemon", fast.stdout.decode())


class ClientFastPathTest(unittest.TestCase):
    def test_client_eof_exits_zero_after_single_ready_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            for name in CLIENT_LAUNCHERS:
                with self.subTest(launcher=name):
                    proc = _launcher(name, "client", env=env)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(proc.stdout, b'{"type":"ready"}\n')

    def test_first_request_reaches_the_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            for name in CLIENT_LAUNCHERS:
                with self.subTest(launcher=name):
                    proc = _run(FAST_FLAGS + [str(ASSETS / name), "client"], env, stdin=b'{"id":1}\n')
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    lines = proc.stdout.decode().splitlines()
                    self.assertEqual(lines[0], '{"type":"ready"}')
                    self.assertEqual(len(lines), 2, proc.stdout)
                    self.assertIn('"id":1', lines[1])
                    self.assertIn('"ok":false', lines[1])


class ScreenshotCliTest(unittest.TestCase):
    def _fake_hyprctl(self, tmp: str, active: dict) -> dict:
        bindir = os.path.join(tmp, "bin")
        os.makedirs(bindir, exist_ok=True)
        script = os.path.join(bindir, "hyprctl")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\nprintf '%s' %s\n" % ("%s", json.dumps(json.dumps(active))))
        os.chmod(script, 0o755)
        env = _env(tmp)
        env["PATH"] = bindir + os.pathsep + env["PATH"]
        return env

    def test_tag_writes_window_xattrs_from_hyprctl(self) -> None:
        active = {"address": "0x1", "class": "  Org  Test ", "title": "Doc - Editor"}
        with tempfile.TemporaryDirectory() as tmp:
            env = self._fake_hyprctl(tmp, active)
            shot = os.path.join(tmp, "shot.png")
            pathlib.Path(shot).write_bytes(b"png")
            proc = _launcher("screenshot-search.py", "tag", shot, "screen", env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout, b"")
            self.assertEqual(os.getxattr(shot, "user.macshell.window_class"), b"Org Test")
            self.assertEqual(os.getxattr(shot, "user.macshell.window_title"), b"Doc - Editor")

    def test_tag_errors_and_subcommand_help_match_the_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            for argv in (("tag",), ("tag", "shot.png"), ("tag", "shot.png", "bogus"),
                         ("tag", "a", "screen", "b", "c", "d", "e"), ("tag", "-h"), ("tag", "--help")):
                with self.subTest(argv=argv):
                    fast = _launcher("screenshot-search.py", *argv, env=env)
                    slow = _core_cli(list(argv), "", env)
                    self.assertEqual(fast.returncode, slow.returncode, fast.stderr)
                    self.assertEqual(fast.stdout, slow.stdout)
                    self.assertEqual(fast.stderr, slow.stderr)

    def test_help_matches_core_argparse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            doc = (ASSETS / "screenshot-search.py").read_text(encoding="utf-8").split('"""')[1]
            for flag in ("-h", "--help"):
                with self.subTest(flag=flag):
                    fast = _launcher("screenshot-search.py", flag, env=env)
                    slow = _core_cli([flag], doc, env)
                    self.assertEqual(fast.returncode, 0, fast.stderr)
                    self.assertEqual(fast.stdout, slow.stdout)

    def test_dash_tokens_with_h_are_not_help(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            for argv in (("index", "-xh"), ("index", "-hello"), ("index", "-shot.png")):
                with self.subTest(argv=argv):
                    fast = _launcher("screenshot-search.py", *argv, env=env)
                    slow = _core_cli(list(argv), "", env)
                    self.assertEqual(fast.returncode, 2, fast.stderr)
                    self.assertEqual(fast.returncode, slow.returncode)
                    self.assertEqual(fast.stdout, b"")
                    self.assertEqual(fast.stdout, slow.stdout)
                    self.assertEqual(fast.stderr, slow.stderr)
            for argv in (("index", "--hel"), ("index", "--h")):
                with self.subTest(argv=argv):
                    fast = _launcher("screenshot-search.py", *argv, env=env)
                    slow = _core_cli(list(argv), "", env)
                    self.assertEqual(fast.returncode, 0, fast.stderr)
                    self.assertIn(b"usage: screenshot-search.py index", fast.stdout)
                    self.assertEqual(fast.stdout, slow.stdout)
                    self.assertEqual(fast.stderr, slow.stderr)

    def test_index_folder_rejects_missing_or_option_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            for argv in (("index", "--folder"), ("index", "--folder", "--help"),
                         ("index", "--folder", "--"), ("index", "--folder", "-x"),
                         ("index", "--folder", "--rename-since-ms")):
                with self.subTest(argv=argv):
                    fast = _launcher("screenshot-search.py", *argv, env=env)
                    slow = _core_cli(list(argv), "", env)
                    self.assertEqual(fast.returncode, 2, fast.stderr)
                    self.assertEqual(fast.stdout, b"")
                    self.assertEqual(fast.returncode, slow.returncode)
                    self.assertEqual(fast.stdout, slow.stdout)
                    self.assertEqual(fast.stderr, slow.stderr)
                    self.assertIn(b"argument --folder: expected one argument", fast.stderr)

    def test_negative_and_space_positionals_parse_like_argparse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            shot = os.path.join(tmp, "shot.png")
            pathlib.Path(shot).write_bytes(b"png")
            for argv in (("tag", shot, "region", "DP-1", "-100", "200"),
                         ("tag", shot, "geom", "-100,200 300x400"),
                         ("tag", shot, "region", "-5", "200"),
                         ("search", "-5")):
                with self.subTest(argv=argv):
                    fast = _launcher("screenshot-search.py", *argv, env=env)
                    slow = _core_cli(list(argv), "", env)
                    self.assertEqual(fast.returncode, 0, fast.stderr)
                    self.assertEqual(fast.returncode, slow.returncode)
                    self.assertEqual(fast.stdout, slow.stdout)
                    self.assertEqual(fast.stderr, slow.stderr)

    def test_tag_launcher_delegates_options_and_double_dash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            for argv in (("tag", "shot.png", "screen", "-h"), ("tag", "shot.png", "screen", "--help")):
                with self.subTest(argv=argv):
                    fast = _launcher("screenshot-search.py", *argv, env=env)
                    slow = _core_cli(list(argv), "", env)
                    self.assertEqual(fast.returncode, 0, fast.stderr)
                    self.assertIn(b"usage: screenshot-search.py tag", fast.stdout)
                    self.assertEqual(fast.stdout, slow.stdout)
                    self.assertEqual(fast.stderr, slow.stderr)
            for argv in (("tag", "shot.png", "screen", "--bogus"), ("tag", "shot.png", "screen", "-xh")):
                with self.subTest(argv=argv):
                    fast = _launcher("screenshot-search.py", *argv, env=env)
                    slow = _core_cli(list(argv), "", env)
                    self.assertEqual(fast.returncode, 2, fast.stderr)
                    self.assertEqual(fast.returncode, slow.returncode)
                    self.assertEqual(fast.stdout, slow.stdout)
                    self.assertEqual(fast.stderr, slow.stderr)
            fast_shot = os.path.join(tmp, "fast.png")
            slow_shot = os.path.join(tmp, "slow.png")
            pathlib.Path(fast_shot).write_bytes(b"png")
            pathlib.Path(slow_shot).write_bytes(b"png")
            fast = _launcher("screenshot-search.py", "tag", fast_shot, "window", "--", "help", env=env)
            slow = _core_cli(["tag", slow_shot, "window", "--", "help"], "", env)
            self.assertEqual(fast.returncode, 0, fast.stderr)
            self.assertEqual(fast.returncode, slow.returncode)
            self.assertEqual(fast.stdout, slow.stdout)
            self.assertEqual(fast.stderr, slow.stderr)
            for path in (fast_shot, slow_shot):
                with self.assertRaises(OSError):
                    os.getxattr(path, "user.macshell.window_title")


class ColdStartBudgetTest(unittest.TestCase):
    def test_cold_commands_stay_under_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            bare = os.path.join(tmp, "no-tools")
            os.makedirs(bare, exist_ok=True)
            shot = os.path.join(tmp, "shot.png")
            pathlib.Path(shot).write_bytes(b"png")
            quiet = os.environ.get("MACSHELL_QUIET_BENCH") == "1"
            cap_ms = COLD_CAP_MS if quiet else PARALLEL_SAFETY_CAP_MS
            for name, argv in COLD_COMMANDS:
                args = [str(ASSETS / name), *(a.replace("{shot}", shot) for a in argv)]
                # tag runs with an empty PATH: the budget covers what the launcher adds, not hyprctl's start-up.
                run_env = {**env, "PATH": bare} if "tag" in argv else env
                best = None
                # Two rounds: a loaded machine can add a millisecond to every sample of a round, and the
                # budget is about what the launcher costs, not about the box's background load.
                for _ in range(2):
                    samples = []
                    for _ in range(7):
                        started = time.perf_counter()
                        proc = _run(FAST_FLAGS + args, run_env)
                        samples.append((time.perf_counter() - started) * 1000.0)
                        self.assertIn(proc.returncode, (0, 1, 2), proc.stderr)
                        self.assertNotIn(b"Traceback", proc.stderr)
                    best = min(samples) if best is None else min(best, min(samples))
                    if best <= cap_ms:
                        break
                with self.subTest(launcher=name, argv=argv):
                    if STRICT_TIMING:
                        self.assertLessEqual(best, cap_ms, f"{name} {argv} cold start {best:.2f} ms")


class NoHeavyColdImportTest(unittest.TestCase):
    def test_launchers_have_no_heavy_top_level_imports(self) -> None:
        for name in LAUNCHERS:
            with self.subTest(launcher=name):
                tree = ast.parse((ASSETS / name).read_text(encoding="utf-8"), filename=name)
                imported = set()
                for node in tree.body:
                    if isinstance(node, ast.Import):
                        imported.update(alias.name.split(".")[0] for alias in node.names)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        imported.add(node.module.split(".")[0])
                self.assertLessEqual(imported, ALLOWED_TOP_IMPORTS, f"{name}: {sorted(imported)}")

    def test_fast_paths_load_no_heavy_module_and_no_core(self) -> None:
        commands = (
            ("live-transcribe.py", "status"),
            ("writing-tools.py", "status"),
            ("notif-ai.py", "status"),
            ("shell-ai.py", "status"),
            ("spotlight-search.py", "client"),
            ("screenshot-search.py", "--help"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            env = _env(tmp)
            for name, command in commands:
                with self.subTest(launcher=name, command=command):
                    proc = _run(FAST_FLAGS + ["-c", TRACE_PROBE, str(ASSETS / name), command], env)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    trace = json.loads([line for line in proc.stderr.decode().splitlines() if line][-1])
                    self.assertNotIn("argparse", trace["imported"])
                    self.assertNotIn("pathlib", trace["imported"])
                    self.assertNotIn("json", trace["imported"])
                    compiled_core = [p for p in trace["opened"] if p.endswith("_core.py")]
                    self.assertEqual(compiled_core, [], f"{name} {command} compiled a core")


if __name__ == "__main__":
    unittest.main()
