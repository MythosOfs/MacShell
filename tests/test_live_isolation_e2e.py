"""tests/measure_live_isolation.py must turn red for every way a test can touch the live session, and stay green otherwise.

Each case runs a small script under the real strace audit against a made-up live session in a temporary directory.
"""
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import textwrap
import unittest
import unittest.mock
from pathlib import Path

import measure_live_isolation as iso

PRELUDE = "import os, signal, socket, subprocess, sys\nT, PID = sys.argv[1], int(sys.argv[2])\n" + textwrap.dedent("""
    def connect(path):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(path)
    def private(code, **env):
        subprocess.run([sys.executable, "-c", code], check=True, env={"XDG_RUNTIME_DIR": T + "/private.abcd1234", **env})
""")

STUBS = "home/.cache/msh-e2e.abcd1234/stubs"      # where the harness writes its injector stubs


class LiveIsolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="iso.", dir="/tmp")      # short: socket paths end at 108 bytes
        self.addCleanup(tmp.cleanup)
        self.t = t = Path(tmp.name)
        for d in ("run/hypr/livesig", "home/.config/hypr-macshell", "home/.config/macbar", "private.abcd1234", "x11", "bin", STUBS, "dev"):
            (t / d).mkdir(parents=True)
        (t / "home/.config/hypr-macshell/user.lua").write_text("live\n")
        (t / "link").symlink_to(t / "home/.config/hypr-macshell")
        (t / "dev/uinput").touch()
        for name in ("run/wayland-1", "run/bus", "run/hypr/livesig/.socket.sock", "x11/X0", "private.abcd1234/wayland-1"):
            s = socket.socket(socket.AF_UNIX)
            self.addCleanup(s.close)
            s.bind(str(t / name))
            s.listen()
        for name in ("bin/ydotool", f"{STUBS}/ydotool"):
            (t / name).write_text("#!/bin/sh\nexit 0\n")
            (t / name).chmod(0o755)
        (t / "bin/systemctl").write_text(f"#!{sys.executable}\nimport socket\nsocket.socket(socket.AF_UNIX).connect({str(t / 'run/bus')!r})\n")
        (t / "bin/systemctl").chmod(0o755)
        self.other = subprocess.Popen(["sleep", "60"])      # stands for the live qs: not started by the audited run
        self.addCleanup(self.other.wait)
        self.addCleanup(self.other.kill)
        self.live = iso.Live(str(t / "home"), str(t / "run"), x11=str(t / "x11"), system_bus=(str(t / "sysbus"),),
                             input_devices=(str(t / "dev/uinput"),), private_prefix=str(t / "private."))

    def audit(self, code: str) -> dict:
        rc, audit = iso.run_traced([sys.executable, "-c", PRELUDE + textwrap.dedent(code), str(self.t), str(self.other.pid)],
                                   self.live, str(self.t))
        res = audit.result()
        self.assertEqual(rc, 0, "the script itself failed")
        self.assertEqual(res["unparsed"], [])
        return res

    def test_isolated_run_counts_zero(self):
        res = self.audit("""
            private('import os, socket; socket.socket(socket.AF_UNIX).connect(os.environ["XDG_RUNTIME_DIR"] + "/wayland-1")',
                    WAYLAND_DISPLAY="wayland-1", HYPRLAND_INSTANCE_SIGNATURE="privatesig")
            open(T + "/private.abcd1234/settings.json", "w").close()
            open(T + "/home/.config/hypr-macshell/user.lua").read()
            subprocess.run([T + "/home/.cache/msh-e2e.abcd1234/stubs/ydotool"], check=True)
            child = subprocess.Popen(["sleep", "60"], start_new_session=True)
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            os.kill(PID, 0)
        """)
        self.assertEqual((res["disturbances"], res["findings"]), (0, []))
        self.assertGreaterEqual(res["traced_processes"], 4)

    def test_every_touch_is_counted(self):
        cases = {
            "live Wayland socket": ("connect", 'connect(T + "/run/wayland-1")'),
            "live Hyprland socket": ("connect", 'connect(T + "/run/hypr/livesig/.socket.sock")'),
            "live X11 socket": ("connect", 'connect(T + "/x11/X0")'),
            "live bus from a private stack": (
                "connect", 'private(f"import socket; socket.socket(socket.AF_UNIX).connect({T + chr(47)!r} + \'run/bus\')")'),
            "live config": ("write", 'open(T + "/home/.config/hypr-macshell/user.lua", "a").close()'),
            "live config through a symlink": ("write", 'open(T + "/link/user.lua", "a").close()'),
            "live config by relative path": ("write", 'os.chdir(T + "/home"); os.unlink(".config/hypr-macshell/user.lua")'),
            "live config replaced": ("write", 'open(T + "/n", "w").close(); os.rename(T + "/n", T + "/link/new.lua")'),
            "socket in the live runtime dir": ("write", 'socket.socket(socket.AF_UNIX).bind(T + "/run/new.sock")'),
            "uinput": ("input", 'open(T + "/dev/uinput", "rb").close()'),
            "real input injector": ("input", 'subprocess.run([T + "/bin/ydotool"], check=True)'),
            "signal to a foreign process": ("signal", "os.kill(PID, signal.SIGCONT)"),
            "signal by pidfd": ("signal", "signal.pidfd_send_signal(os.pidfd_open(PID), signal.SIGCONT)"),
            "live Hyprland signature": ("env", 'private("pass", HYPRLAND_INSTANCE_SIGNATURE="livesig")'),
            "live Wayland display": ("env", 'private("pass", WAYLAND_DISPLAY=T + "/run/wayland-1")'),
            "live session bus": ("env", 'private("pass", DBUS_SESSION_BUS_ADDRESS=f"unix:path={T}/run/bus")'),
            "live runtime dir below a private stack": (
                "env", 'private("import subprocess; subprocess.run([\'true\'], env={\'XDG_RUNTIME_DIR\': \'%s/run\'})" % T)'),
        }
        for name, (kind, code) in cases.items():
            with self.subTest(name):
                res = self.audit(code)
                self.assertGreaterEqual(res["disturbances"], 1)
                self.assertEqual({f["kind"] for f in res["findings"]}, {kind}, res["findings"])
                if not (self.t / "home/.config/hypr-macshell/user.lua").exists():
                    (self.t / "home/.config/hypr-macshell/user.lua").touch()

    def test_only_the_safety_proof_may_ask_the_live_bus(self):
        res = self.audit('subprocess.run([T + "/bin/systemctl", "--user", "show-environment"], check=True)')
        self.assertEqual((res["disturbances"], len(res["allowed_reads"])), (0, 1))
        for code in ('subprocess.run([T + "/bin/systemctl", "--user", "set-environment"], check=True)',
                     'private("import subprocess; subprocess.run([\'%s/bin/systemctl\', \'--user\', \'show-environment\'])" % T)'):
            with self.subTest(code):
                self.assertEqual([f["kind"] for f in self.audit(code)["findings"]], ["connect"])

    def test_changed_live_session_is_counted(self):
        session = {"live_qs": [{"pid": 7, "starttime": "1"}], "live_hyprland": [], "systemd_user_env": [], "x11_unix": {},
                   "tmp_entries_ours": [], "cache_entries_ours": []}
        pre = {"session": session, "sockets": self.live.sockets()}
        self.assertEqual(len(pre["sockets"]), 2)
        self.assertEqual(iso.snapshot_diff(pre, pre), [])
        restarted = {"session": {**session, "live_qs": [{"pid": 8, "starttime": "2"}]}, "sockets": {}}
        self.assertEqual(len(iso.snapshot_diff(pre, restarted)), 3)

    def test_added_live_socket_is_counted(self):
        session = {"live_qs": [], "live_hyprland": [], "systemd_user_env": [], "x11_unix": {}, "tmp_entries_ours": [],
                   "cache_entries_ours": []}
        pre = {"session": session, "sockets": self.live.sockets()}
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(self.t / "run/wayland-2"))
            found = iso.snapshot_diff(pre, {"session": session, "sockets": self.live.sockets()})
        self.assertEqual([(f["kind"], f["detail"]) for f in found], [("snapshot", f"{self.t}/run/wayland-2 appeared")])

    def test_only_the_exact_runtime_dir_is_private(self):
        live = iso.Live(str(self.t / "home"), str(self.t / "run"), private_prefix="/tmp/msh-e2e.")
        for path in ("/tmp/msh-e2e.abcd1234", "/tmp/msh-e2e.abcd1234/", "/tmp/msh-e2e.abcd1234/sub"):
            with self.subTest(path):
                self.assertEqual(live.private_root({"XDG_RUNTIME_DIR": path}), "/tmp/msh-e2e.abcd1234")
        for path in ("", "/tmp/msh-e2e.", "/tmp/msh-e2e.abcd12342", "/tmp/msh-e2e.abcd1234-live", "/tmp/msh-e2e.abcd1234/../live",
                     "/tmp/msh-e2e.x/../../run/user/1000", "/x/tmp/msh-e2e.abcd1234"):
            with self.subTest(path):
                self.assertFalse(live.is_private({"XDG_RUNTIME_DIR": path}))

    def test_injector_in_a_foreign_stubs_dir_is_counted(self):
        for name in ("stubs", "home/.cache/msh-e2e.abcd1234/other/stubs", "home/.cache/msh-e2e.abcd12342/stubs"):
            with self.subTest(name):
                (self.t / name).mkdir(parents=True)
                (self.t / name / "ydotool").symlink_to(self.t / "bin/ydotool")
                res = self.audit(f'subprocess.run([T + "/{name}/ydotool"], check=True)')
                self.assertEqual([f["kind"] for f in res["findings"]], ["input"])

    def run_main(self, live_hyprland: list, live_qs: list = ()) -> tuple[int, dict]:
        """main() around a complete, undisturbed run."""
        session = {"live_qs": live_qs, "live_hyprland": live_hyprland, "systemd_user_env": [], "x11_unix": {}, "tmp_entries_ours": [],
                   "cache_entries_ours": []}
        report = self.t / "report.json"
        clean = {"disturbances": 0, "findings": [], "allowed_reads": [], "traced_processes": 9, "traced_calls": 9,
                 "private_stacks": 1, "unparsed": []}

        def run_traced(argv, _live, _cwd):
            Path(argv[-1]).write_text(json.dumps({"scenarios": [{"id": "S1", "status": "PASS"}]}))
            return 0, unittest.mock.Mock(result=lambda: clean)
        with unittest.mock.patch.multiple(iso, run_traced=run_traced, snapshot=lambda _live: {"session": session, "sockets": {}}), \
                unittest.mock.patch.object(iso.shutil, "which", lambda name: "/usr/bin/" + name), \
                unittest.mock.patch.object(iso.signal, "signal"), \
                unittest.mock.patch.dict(os.environ, {"GPU_JOB_SUPERVISOR": "1", "MACSHELL_NO_WORKER_JOB": "1"}), \
                unittest.mock.patch.object(sys, "argv", ["measure", "--report", str(report), "--only", "S1"]), \
                contextlib.redirect_stdout(io.StringIO()):
            return iso.main(), json.loads(report.read_text())

    def test_run_without_a_live_session_is_not_valid(self):
        rc, res = self.run_main([{"pid": 7, "starttime": "1"}])
        self.assertEqual((rc, res["valid"], res["invalid_because"]), (0, True, []))
        self.assertFalse(res["live_qs_present"])
        self.assertIn("no live qs", res["warnings"][0])
        rc, res = self.run_main([{"pid": 7, "starttime": "1"}], [{"pid": 8, "starttime": "1"}])
        self.assertEqual((rc, res["valid"], res["live_qs_present"], res["warnings"]), (0, True, True, []))
        rc, res = self.run_main([])
        self.assertEqual((rc, res["valid"], res["live_session_present"]), (2, False, False))
        self.assertIn("no live session", res["invalid_because"][0])


if __name__ == "__main__":
    unittest.main()
