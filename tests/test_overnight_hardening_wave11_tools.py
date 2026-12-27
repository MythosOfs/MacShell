"""Wave 11 hardening regressions for untouched tools/contrib/greeter files.

Covers five independent edge cases: GBNF {0} repetition, wire empty argument
segments, greeter last-user path traversal, the Helium bridge line cap, and
boolean/numeric equality in the eval scorer.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools" / "shell-ai-tiny"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import eval as eval_mod  # noqa: E402
import gbnf  # noqa: E402
import wire  # noqa: E402

GREETER = ROOT / "MacGreeter" / "macshell-greeter"
BRIDGE = ROOT / "contrib" / "helium-tab-mixer" / "helium-audio-bridge.py"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class GbnfZeroRepetitionTest(unittest.TestCase):
    def test_zero_repetition_matches_only_the_empty_string(self):
        for text in ('root ::= "a"{0}', 'root ::= "a"{0,0}', 'root ::= ("ab" | "c"){0}'):
            with self.subTest(grammar=text):
                grammar = gbnf.Grammar(text)
                self.assertTrue(grammar.accepts(""))
                self.assertFalse(grammar.accepts("a"))
                self.assertFalse(grammar.accepts("ab"))
                self.assertFalse(grammar.accepts("c"))

    def test_nonzero_bounded_repetition_still_works(self):
        grammar = gbnf.Grammar('root ::= "a"{0,1}')
        self.assertTrue(grammar.accepts(""))
        self.assertTrue(grammar.accepts("a"))
        self.assertFalse(grammar.accepts("aa"))


class WireEmptyArgumentSegmentTest(unittest.TestCase):
    def test_empty_argument_segments_are_rejected(self):
        for text in (
            'start_timer minutes=5,',
            'start_timer minutes=5, label="x",',
            'start_timer minutes=5,, label="x"',
            'start_timer minutes=5, , label="x"',
            'start_timer , minutes=5',
        ):
            with self.subTest(text=text):
                with self.assertRaises(wire.WireError):
                    wire.parse(text)

    def test_canonical_pair_list_still_parses(self):
        parsed = wire.parse('start_timer minutes=5, label="Fokus"')
        self.assertEqual(parsed["actions"][0]["args"], {"minutes": 5, "label": "Fokus"})


class GreeterLastUserTraversalTest(unittest.TestCase):
    def _run(self, last_user: str) -> str:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sys_dir = base / "sys"
            sys_dir.mkdir()
            (sys_dir / "hyprland.lua.in").write_text(
                "kb_layout = \"@KB_LAYOUT@\"\nkb_variant = \"@KB_VARIANT@\"\nsys = \"@SYS@\"\n",
                encoding="utf-8",
            )
            state = base / "state"
            (state / "state").mkdir(parents=True)
            (state / "users").mkdir()
            (state / "kb").write_text("de\n\n", encoding="utf-8")
            (state / "users" / "kb").write_text("fr\n\n", encoding="utf-8")
            (state / "state" / "last-user").write_text(last_user, encoding="utf-8")
            runtime = base / "runtime"
            runtime.mkdir()
            bindir = base / "bin"
            bindir.mkdir()
            for name, body in (
                ("Hyprland", "#!/bin/sh\n[ \"$1\" = --version ] && { echo 'Hyprland v0.56.1'; exit 0; }\nexit 0\n"),
                ("xkbcli", "#!/bin/sh\nexit 0\n"),
            ):
                p = bindir / name
                p.write_text(body, encoding="utf-8")
                p.chmod(0o755)
            script = GREETER.read_text(encoding="utf-8")
            script = script.replace("SYS=/usr/local/share/macshell-greeter", f"SYS={sys_dir}")
            script = script.replace("STATE=/var/lib/macshell-greeter", f"STATE={state}")
            runner = base / "macshell-greeter"
            runner.write_text(script, encoding="utf-8")
            runner.chmod(0o755)
            env = {
                "PATH": f"{bindir}:/usr/bin:/bin",
                "HOME": str(base),
                "XDG_RUNTIME_DIR": str(runtime),
                "LANG": "C",
                "LC_ALL": "C",
            }
            proc = subprocess.run(["sh", str(runner)], env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            conf = runtime / "macshell-greeter-hyprland.lua"
            self.assertTrue(conf.is_file(), proc.stderr)
            m = re.search(r'kb_layout\s*=\s*"([^"]*)"', conf.read_text(encoding="utf-8"))
            self.assertIsNotNone(m)
            return m.group(1)

    def test_dotdot_and_dot_last_user_do_not_escape_users_dir(self):
        self.assertEqual(self._run(".."), "us")
        self.assertEqual(self._run("."), "us")


def _recv_line(sock: socket.socket, timeout: float = 2.0):
    sock.settimeout(timeout)
    data = b""
    while b"\n" not in data:
        chunk = sock.recv(65536)
        if not chunk:
            return data or None
        data += chunk
    return data.split(b"\n", 1)[0]


class HeliumBridgeLineLimitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sock_path = os.path.join(self.tmp.name, "h.sock")
        env = dict(os.environ, MACSHELL_HELIUM_SOCK=self.sock_path)
        self.proc = subprocess.Popen(
            [sys.executable, "-I", str(BRIDGE)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        self.addCleanup(self._close_proc)
        for _ in range(500):
            if os.path.exists(self.sock_path):
                try:
                    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    probe.connect(self.sock_path)
                    probe.close()
                    break
                except OSError:
                    pass
            if self.proc.poll() is not None:
                self.fail("bridge exited: " + self.proc.stderr.read().decode())
            time.sleep(0.01)
        else:
            self.fail("bridge socket never appeared")

    def _close_proc(self):
        if self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        for fh in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            try:
                fh.close()
            except OSError:
                pass

    def _client(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(2)
        s.connect(self.sock_path)
        self.addCleanup(s.close)
        self.assertEqual(json.loads(_recv_line(s)), {"type": "tabs", "tabs": []})
        return s

    def test_complete_line_over_limit_drops_client_without_running_it(self):
        bad = self._client()
        bad.sendall(b'{"type":"ping"}' + b" " * 5000 + b"\n")
        try:
            reply = _recv_line(bad)
        except (ConnectionResetError, BrokenPipeError):
            reply = None
        self.assertIsNone(reply, "an overlong complete line must be dropped, not executed")

        good = self._client()
        good.sendall(b'{"type":"ping"}\n')
        self.assertEqual(json.loads(_recv_line(good)), {"type": "pong"})


class EvalBoolEqualityTest(unittest.TestCase):
    def test_bool_arguments_do_not_equal_numbers(self):
        self.assertTrue(eval_mod._arg_equal(True, True))
        self.assertTrue(eval_mod._arg_equal(False, False))
        for a, b in ((True, 1), (False, 0), (1, True), (0, False)):
            with self.subTest(a=a, b=b):
                self.assertFalse(eval_mod._arg_equal(a, b))


if __name__ == "__main__":
    unittest.main()
