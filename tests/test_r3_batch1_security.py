"""Targeted regression tests for R3-Batch 1 (security, auth, privileged execution).

Covers the highest-impact fixes that are cheap to test without a live session:
- PolkitAuth: interpreter/wrapper argv rejection + fixed-action allowlist (also in test_r2_batch1_critical.mjs)
- spotlight-search: preview refuses credential stores, symlinks and system files
- shell-ai: config writes are 0600 and never follow a predictable temp/link
- screenshot-search: vision upload only to a same-uid listener
- appmenu-bridge: _NET_WM_PID lookup used for registration ownership
"""
import importlib.util
import os
import pathlib
import socket
import stat
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


spotlight_search = load("spotlight_search_r3", "spotlight-search.py")
shell_ai = load("shell_ai_r3", "shell-ai.py")
screenshot_search = load("screenshot_search_r3", "screenshot-search.py")
appmenu = load("appmenu_r3", "appmenu-bridge.py")


class PolkitAllowlistTest(unittest.TestCase):
    def test_qml_has_allowlist_and_action_registry(self):
        src = (ROOT / "MacShell" / "PolkitAuth.qml").read_text(encoding="utf-8")
        self.assertIn("readonly property var allowedCommands", src)
        self.assertIn("readonly property var allowedActions", src)
        self.assertIn("function promptAction(action, msg)", src)
        # no shell/interpreter execution path may survive
        self.assertNotIn('command: ["sudo"', src)
        self.assertIn('["/usr/bin/sudo", "-k", "-S", "--"].concat(pendingArgv)', src)
        self.assertNotIn('"/usr/bin/sudo", "-n"', src)  # BUG-104: no ticket-dependent second call
        for wrapper in ("env: 1", "xargs: 1", "find: 1", "python3: 1"):
            self.assertIn(wrapper, src, f"wrapper {wrapper} must be denied")


class PreviewContainmentTest(unittest.TestCase):
    def test_credential_store_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            ssh = pathlib.Path(d) / ".ssh"
            ssh.mkdir()
            key = ssh / "id_rsa"
            key.write_text("PRIVATE KEY\n", encoding="utf-8")
            self.assertFalse(spotlight_search.read_preview(str(key)).get("ok", False))

    def test_system_file_is_refused(self):
        self.assertFalse(spotlight_search.read_preview("/etc/passwd").get("ok", False))

    def test_symlink_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            target = pathlib.Path(d) / "real.txt"
            target.write_text("hello\n", encoding="utf-8")
            link = pathlib.Path(d) / "link.txt"
            link.symlink_to(target)
            self.assertFalse(spotlight_search.read_preview(str(link)).get("ok", False))

    def test_normal_file_still_previews(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "note.txt"
            p.write_text("plain\n", encoding="utf-8")
            res = spotlight_search.read_preview(str(p))
            self.assertTrue(res["ok"])
            self.assertIn("plain", res["text"])


class ShellAiSecureConfigTest(unittest.TestCase):
    def test_config_write_is_0600_and_ignores_predictable_tmp_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_home = pathlib.Path(d) / "config"
            victim = pathlib.Path(d) / "victim"
            victim.write_text("do not touch\n", encoding="utf-8")
            cfg_dir = cfg_home / "macbar"
            cfg_dir.mkdir(parents=True)
            # A symlink at the old predictable temp path must not be followed.
            (cfg_dir / "spotlight-content.json.tmp").symlink_to(victim)
            old = os.environ.get("XDG_CONFIG_HOME")
            os.environ["XDG_CONFIG_HOME"] = str(cfg_home)
            try:
                shell_ai.save_config_key("aiIdleSec", "120")
                self.assertEqual(victim.read_text(encoding="utf-8"), "do not touch\n")
                cfg = cfg_dir / "spotlight-content.json"
                self.assertTrue(cfg.is_file())
                self.assertEqual(stat.S_IMODE(cfg.stat().st_mode), 0o600)
            finally:
                if old is None:
                    os.environ.pop("XDG_CONFIG_HOME", None)
                else:
                    os.environ["XDG_CONFIG_HOME"] = old


class ShellAiBearerOrderTest(unittest.TestCase):
    """The Bearer key must never reach a port before its owner is proven ours (port-racer protection)."""

    class _Proc:
        def __init__(self):
            self.pid = os.getpid()

        def poll(self):
            return None

    def _daemon(self):
        d = object.__new__(shell_ai.Daemon)
        d.proc = self._Proc()
        d.model = "model.gguf"
        d.draft = ""
        d.tiny = False
        d.port = 45999
        d.key = "SECRET-BEARER"
        return d

    def test_owner_checked_before_health_request(self):
        d = self._daemon()
        events = []

        def fake_http(*args, **kwargs):
            events.append("http")
            return 200, {}

        def fake_owner(port, pid):
            # At this point no Bearer-carrying request may have happened yet.
            self.assertEqual(events, [], "health request sent before port ownership was verified")
            events.append("owner")
            return True

        shell_ai.Daemon.stop_llama = lambda self: None
        with unittest.mock.patch.object(shell_ai, "find_mtp_draft", lambda m: ""), \
                unittest.mock.patch.object(shell_ai, "http_json", fake_http), \
                unittest.mock.patch.object(shell_ai, "_port_owned_by_process_group", fake_owner):
            self.assertEqual(d.ensure_llama("model.gguf"), "")
        self.assertEqual(events, ["owner", "http"])

    def test_foreign_listener_never_receives_bearer(self):
        d = self._daemon()
        events = []

        def fake_http(*args, **kwargs):
            events.append("http")
            return 200, {}

        def fake_owner(port, pid):
            events.append("owner")
            return False

        class Abort(Exception):
            pass

        def fake_free_port():
            raise Abort

        shell_ai.Daemon.stop_llama = lambda self: None
        with unittest.mock.patch.object(shell_ai, "find_mtp_draft", lambda m: ""), \
                unittest.mock.patch.object(shell_ai, "http_json", fake_http), \
                unittest.mock.patch.object(shell_ai, "_port_owned_by_process_group", fake_owner), \
                unittest.mock.patch.object(shell_ai, "free_port", fake_free_port):
            with self.assertRaises(Abort):
                d.ensure_llama("model.gguf")
        self.assertEqual(events, ["owner"])
        self.assertNotIn("http", events)


class VisionPortOwnershipTest(unittest.TestCase):
    def test_listener_owned_by_this_uid(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            port = srv.getsockname()[1]
            self.assertTrue(screenshot_search._port_owned_by_current_uid(port))

    def test_unknown_port_is_not_owned(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        # closed again: nothing listens there
        self.assertFalse(screenshot_search._port_owned_by_current_uid(port))


class AppMenuOwnershipTest(unittest.TestCase):
    def test_window_owner_pid_reads_xprop(self):
        with tempfile.TemporaryDirectory() as d:
            xprop = pathlib.Path(d) / "xprop"
            xprop.write_text("#!/bin/sh\nprintf '%s\\n' \"_NET_WM_PID(CARDINAL) = 4242\"\n", encoding="utf-8")
            xprop.chmod(0o755)
            old = os.environ.get("PATH")
            os.environ["PATH"] = d + os.pathsep + (old or "")
            try:
                self.assertEqual(appmenu.window_owner_pid(0x1234), 4242)
            finally:
                os.environ["PATH"] = old or ""

    def test_missing_xprop_is_zero(self):
        old = os.environ.get("PATH")
        os.environ["PATH"] = "/nonexistent"
        try:
            self.assertEqual(appmenu.window_owner_pid(0x1234), 0)
        finally:
            os.environ["PATH"] = old or ""


POLKIT = ROOT / "MacShell" / "PolkitAuth.qml"


def _function_body(src, signature):
    start = src.index(signature)
    depth = 0
    i = src.index("{", start)
    begin = i
    while i < len(src):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[begin:i + 1]
        i += 1
    raise AssertionError(f"unbalanced braces around {signature!r}")


def _strip_line_comments(body):
    return "\n".join(line.split("//", 1)[0] for line in body.splitlines())


class PolkitBackoffDurabilityTest(unittest.TestCase):
    """Esc / idle close must not clear the brute-force brake (Item 503 regression)."""

    @classmethod
    def setUpClass(cls):
        cls.src = POLKIT.read_text(encoding="utf-8")

    def test_close_does_not_reset_attempts(self):
        body = _strip_line_comments(_function_body(self.src, "function close()"))
        self.assertNotIn("resetAttempts", body)
        self.assertIn("open = false", body)

    def test_idle_timeout_uses_close(self):
        body = _strip_line_comments(_function_body(self.src, "id: idleTimeout"))
        self.assertIn("root.close()", body)
        self.assertNotIn("resetAttempts", body)

    def test_prompt_preserves_backoff_via_decay(self):
        body = _strip_line_comments(_function_body(self.src, "function prompt(msg, cmd, action)"))
        self.assertIn("maybeDecay()", body)
        self.assertNotIn("if (!backoff) resetAttempts()", body)

    def test_decay_keeps_counter_until_quiet_period(self):
        body = _function_body(self.src, "function maybeDecay()")
        self.assertIn("backoffDecayMs", body)
        self.assertIn("backoffUntilMs", body)
        self.assertIn("resetAttempts()", body)

    def test_success_resets_attempts(self):
        # One sudo call authenticates and runs the command (BUG-104): its exit clears the brake only on code 0.
        # The other onExited is the timeout's phase probe, which must never clear it.
        sig = "onExited: (code, status) =>"
        self.assertEqual(sum(1 for i in range(len(self.src)) if self.src.startswith(sig, i)), 2)
        auth = _strip_line_comments(_function_body(self.src[self.src.index("id: authProc"):], sig))
        success = _function_body(auth, "if (code === 0)")
        self.assertIn("root.resetAttempts()", success)
        self.assertEqual(auth.count("resetAttempts"), 1)
        probe = _function_body(self.src[self.src.index("id: phaseProbe"):], sig)
        self.assertNotIn("resetAttempts", probe)

    def test_failure_sets_durable_expiry(self):
        body = _function_body(self.src, "function noteAuthFailure()")
        self.assertIn("backoffUntilMs = Date.now() + delay", body)
        self.assertIn("lastFailureMs = Date.now()", body)


if __name__ == "__main__":
    unittest.main()
