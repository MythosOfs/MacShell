"""Hardening wave 7: untouched gate/helper scripts under scripts/."""
import ast
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts" / "check.sh"
FBO = ROOT / "scripts" / "gate" / "fbo_sample.py"
BACKEND = ROOT / "scripts" / "gate" / "backend.py"


def _load_functions(path: Path, names, extra_env=None):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    selected = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in names
    ]
    module = ast.Module(body=selected, type_ignores=[])
    ast.fix_missing_locations(module)
    env = {
        "__builtins__": __builtins__,
        "os": os,
        "re": re,
        "sys": sys,
        "json": json,
        "time": time,
        "subprocess": subprocess,
        "statistics": statistics,
    }
    env.update(extra_env or {})
    exec(compile(module, str(path), "exec"), env)
    return env


class _FakeStdin:
    def __init__(self):
        self.closed = False
        self.writes = []

    def write(self, data):
        self.writes.append(data)

    def flush(self):
        pass

    def close(self):
        self.closed = True


class _FakeStdout:
    def __init__(self, lines):
        self.lines = list(lines)

    def readline(self):
        return self.lines.pop(0) if self.lines else b""


class _FakeProc:
    def __init__(self, lines, wait_exc=None):
        self.stdin = _FakeStdin()
        self.stdout = _FakeStdout(lines)
        self.stderr = _FakeStdout([])
        self.pid = os.getpid()
        self.returncode = None
        self.wait_exc = wait_exc
        self.terminated = False
        self.killed = False
        self.waits = []

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.returncode is None:
            if self.wait_exc is not None:
                exc = self.wait_exc
                self.wait_exc = None
                raise exc
            self.returncode = 0
        return self.returncode


class CheckShIsolationWave7Test(unittest.TestCase):
    def test_gate_drops_inherited_wayland_socket_before_first_step(self):
        m = re.search(r"^unset ([A-Z_ ]+)$", CHECK.read_text(encoding="utf-8"), re.M)
        self.assertIsNotNone(m)
        assert m is not None
        self.assertIn(
            "WAYLAND_SOCKET",
            m.group(1).split(),
            "an inherited Wayland fd handle must not reach gate tests",
        )
        self.assertLess(m.start(), CHECK.read_text(encoding="utf-8").index('\nstep "'))


class FboSampleWave7Test(unittest.TestCase):
    def test_cli_rejects_missing_and_non_numeric_arguments_cleanly(self):
        with tempfile.TemporaryDirectory(prefix="fbo-cli-") as td:
            for argv in ((), ("shots", "log", "123", "not-int", "1040", "0")):
                r = subprocess.run(
                    [sys.executable, "-B", "-I", str(FBO), *argv],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(r.returncode, 2, f"argv={argv}: {r.stdout}{r.stderr}")
                self.assertIn("usage:", r.stderr.lower())
                self.assertNotIn("Traceback", r.stderr)

    def test_window_retries_transient_hyprctl_failures(self):
        ns = _load_functions(FBO, ["window"])
        bad_outputs = [
            SimpleNamespace(returncode=0, stdout="not-json"),
            SimpleNamespace(returncode=0, stdout="   \n"),
            SimpleNamespace(returncode=1, stdout="[]"),
            SimpleNamespace(returncode=0, stdout='{"not": "a list"}'),
        ]
        for res in bad_outputs:
            with mock.patch.object(ns["subprocess"], "run", return_value=res):
                self.assertIsNone(window := ns["window"]())
        with mock.patch.object(
            ns["subprocess"], "run", side_effect=subprocess.TimeoutExpired("hyprctl", 5)
        ):
            self.assertIsNone(ns["window"]())
        valid = SimpleNamespace(
            returncode=0, stdout=json.dumps([{"class": "other"}, {"class": "fw-col"}])
        )
        with mock.patch.object(ns["subprocess"], "run", return_value=valid):
            self.assertEqual(ns["window"]()["class"], "fw-col")

    def test_events_tolerates_missing_log_at_startup(self):
        with tempfile.TemporaryDirectory(prefix="fbo-log-") as td:
            ns = _load_functions(FBO, ["events"], {"LOG": td})
            self.assertEqual(ns["events"](), [])
            (Path(td) / "qs.log").write_text("x\nFBOLIVE 1 123\nFBOLIVE 0 456\n", encoding="utf-8")
            self.assertEqual(ns["events"](), [(1, 123), (0, 456)])


class GateBackendCleanupWave7Test(unittest.TestCase):
    def _backend_ns(self):
        return _load_functions(
            BACKEND,
            ["_shutdown", "client", "prewarm"],
            {"A": "/nonexistent/assets", "env": lambda: {}},
        )

    def test_client_reaps_server_when_protocol_reply_breaks(self):
        ns = self._backend_ns()
        proc = _FakeProc([b"ready\n", b"{not-json}\n"])
        with mock.patch.object(ns["subprocess"], "Popen", return_value=proc):
            with self.assertRaises(Exception):
                ns["client"](0)
        self.assertTrue(proc.stdin.closed, "server stdin must be closed on error")
        self.assertTrue(proc.terminated or proc.killed, "server child must be stopped on error")
        self.assertTrue(proc.waits, "server child must be reaped on error")

    def test_prewarm_reaps_server_when_wait_times_out(self):
        ns = self._backend_ns()
        proc = _FakeProc(
            [b"ready\n"] + [b'{"ok": true}\n'] * 5,
            wait_exc=subprocess.TimeoutExpired("prewarm", 10),
        )
        with mock.patch.object(ns["subprocess"], "Popen", return_value=proc):
            result = ns["prewarm"]("writing-tools.py")
        self.assertEqual(len(result["ms"]), 5)
        self.assertTrue(proc.stdin.closed)
        self.assertTrue(proc.terminated or proc.killed, "timed-out server child must be stopped")
        self.assertGreaterEqual(len(proc.waits), 2, "timed-out server child must be reaped")


if __name__ == "__main__":
    unittest.main()
