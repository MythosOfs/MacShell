import os
import socket
from pathlib import Path
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor


ROOT = Path(__file__).resolve().parents[1]
GAMING = ROOT / "hypr-macshell" / "scripts" / "macshell-gaming.sh"
GREETER = ROOT / "MacGreeter" / "macshell-greeter"


class GamingScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.calls = self.dir / "calls"
        for name in ("hyprctl", "pkill"):
            self.stub(name, "exit 0")
        self.stub("powerprofilesctl", f'echo "powerprofilesctl $*" >> "{self.calls}"\n[ "$1" = get ] && echo balanced; exit 0')

    def stub(self, name, body):
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + body + "\n")
        p.chmod(0o755)

    def run_script(self, arg, **env_extra):
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.dir / "home")}
        env.update(env_extra)
        return subprocess.run(["sh", str(GAMING), arg], env=env, capture_output=True, text=True, timeout=20)

    def test_off_does_not_execute_state_file(self):
        rt = self.dir / "rt"
        rt.mkdir()
        state = rt / "macshell-gaming.state"
        state.write_text(
            f"blur=$(touch {self.dir}/pwned)\n"
            f"profile=balanced; touch {self.dir}/pwned2\n"
        )
        r = self.run_script("off", XDG_RUNTIME_DIR=str(rt))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.dir / "pwned").exists())
        self.assertFalse((self.dir / "pwned2").exists())
        self.assertFalse(self.calls.exists() and "set balanced;" in self.calls.read_text())
        self.assertFalse(self.calls.exists() and "pwned2" in self.calls.read_text())
        self.assertFalse(state.exists())

    def test_off_restores_valid_profile(self):
        rt = self.dir / "rt"
        rt.mkdir()
        (rt / "macshell-gaming.state").write_text("blur=1\nshadow=1\nanim=1\nprofile=power-saver\n")
        self.run_script("off", XDG_RUNTIME_DIR=str(rt))
        self.assertIn("powerprofilesctl set power-saver", self.calls.read_text())

    def test_on_without_runtime_dir_uses_state_home_not_tmp(self):
        state_home = self.dir / "state"
        env = {"XDG_STATE_HOME": str(state_home)}
        r = self.run_script("on", **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((state_home / "macshell" / "macshell-gaming.state").is_file())
        self.assertEqual(oct((state_home / "macshell").stat().st_mode & 0o777), "0o700")
        self.assertEqual(self.run_script("status", **env).stdout.strip(), "on")


class NoTmpFallbackTest(unittest.TestCase):
    def test_no_tmp_default(self):
        for script in (GREETER, GAMING):
            self.assertNotIn(":-/tmp", script.read_text(), script.name)


class StartGuardTest(unittest.TestCase):
    """macshell-start (from install.sh) must skip only when a shell already runs on its own Wayland socket."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.name = f"MacShellGuardTest{os.getpid()}"   # never matches the real session's shell
        text = (ROOT / "install.sh").read_text()
        body = text.split("<<'START'\n", 1)[1].split("\nSTART\n", 1)[0]
        self.start = self.dir / "macshell-start"
        self.start.write_text(body + "\n")
        self.home = self.dir / "home"
        stubs = self.home / ".local" / "bin"   # macshell-start puts this first in PATH
        stubs.mkdir(parents=True)
        self.started = self.dir / "started"
        for name, sh in (("qs", f'echo "$*" >> "{self.started}"'),
                         ("dbus-update-activation-environment", ""), ("macshell-greeter-sync", "")):
            (stubs / name).write_text(f"#!/bin/sh\n{sh}\nexit 0\n")
            (stubs / name).chmod(0o755)
        self.rt = self.socket_dir("rt")
        self.fake = self.dir / "fake" / "qs"   # an already running shell: cmdline ".../qs -c NAME"
        self.fake.parent.mkdir()
        self.fake.write_text("#!/bin/sh\nsleep 30\n")

    def socket_dir(self, name):
        d = self.dir / name
        d.mkdir()
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(d / "wayland-1"))
        self.addCleanup(s.close)
        return d

    def env(self, home, rt):
        return {"PATH": os.environ["PATH"], "HOME": str(home), "XDG_RUNTIME_DIR": str(rt), "WAYLAND_DISPLAY": "wayland-1"}

    def running_shell(self, home, rt):
        p = subprocess.Popen(["sh", str(self.fake), "-c", self.name], env=self.env(home, rt),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(lambda: (os.killpg(p.pid, 9), p.wait()))

    def run_start(self):
        return subprocess.run(["sh", str(self.start), self.name], env=self.env(self.home, self.rt),
                              capture_output=True, text=True, timeout=30)

    def test_shell_of_another_compositor_does_not_block(self):
        self.running_shell(self.dir / "otherhome", self.socket_dir("otherrt"))   # e.g. an agent's test shell
        r = self.run_start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.started.read_text().split(), ["-c", self.name])

    def test_second_start_in_same_session_exits(self):
        self.running_shell(self.home, self.rt)
        r = self.run_start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.started.exists())


class TerminalGlassInstallTest(unittest.TestCase):
    """install.sh --terminal-glass / --no-terminal-glass / --uninstall, run whole in a throwaway HOME (hyprctl stubbed)."""

    def install(self, home, *args, hypr="0.57.0"):
        stub = home.parent / "stub"
        stub.mkdir(exist_ok=True)
        (stub / "hyprctl").write_text(f'#!/bin/sh\n[ "$1" = version ] && echo "Hyprland {hypr} built from branch main at commit 0"\nexit 0\n')
        for c in ("systemctl", "notify-send", "qs", "pkill", "pgrep", "killall", "loginctl"):
            (stub / c).write_text("#!/bin/sh\nexit 1\n" if c == "pgrep" else "#!/bin/sh\nexit 0\n")
        for f in stub.iterdir():
            f.chmod(0o755)
        env = {"HOME": str(home), "XDG_RUNTIME_DIR": str(home.parent), "PATH": f"{stub}:/usr/bin:/bin", "TERM": "dumb"}
        r = subprocess.run(["bash", str(ROOT / "install.sh"), "-y", "--no-deps", "--no-services", "--no-start", "--no-verify",
                            "--no-gui", "--no-lock", "--local", "--from-dir", str(ROOT), *args],
                           env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        return r.stdout + r.stderr

    def home(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / "home"
        (home / ".config/kitty").mkdir(parents=True)
        return home

    def test_on_update_off_gives_back_kitty_conf_byte_for_byte(self):
        cases = {"plain": "font_size 11\n", "blank tail": "font_size 11\n\n\n", "no final newline": "font_size 11",
                 "empty": "", "none": None}
        def case(item):
            name, user = item
            home = self.home()
            conf, lua = home / ".config/kitty/kitty.conf", home / ".config/hypr/macshell.lua"
            if user is not None:
                conf.write_text(user)
            self.install(home, "--terminal-glass")
            self.install(home)   # a later run without the flag keeps it (saved in state.env)
            text = conf.read_text()
            self.assertEqual(text.count("include macshell-glass.conf"), 1, name)
            self.assertTrue(text.endswith("# <<< MacShell terminal glass <<<\n"), f"{name}: the include must come last to win")
            self.assertIn("background_opacity", (home / ".config/kitty/macshell-glass.conf").read_text())
            self.assertIn('name = "macshell-glass-kitty"', lua.read_text())
            self.assertNotIn("blur", lua.read_text().lower(), name)   # the glass must not switch Hyprland's blur on   # rounding, hairline and inner rim only for kitty
            self.install(home, "--no-terminal-glass")
            self.assertEqual(conf.read_text() if conf.exists() else None, user, name)
            self.assertFalse((home / ".config/kitty/macshell-glass.conf").exists(), name)
            self.assertNotIn("macshell-glass", lua.read_text(), name)
        with ThreadPoolExecutor(len(cases)) as pool:
            list(pool.map(case, cases.items()))

    def test_uninstall_removes_the_glass(self):
        home = self.home()
        conf = home / ".config/kitty/kitty.conf"
        conf.write_text("font_size 11\n")
        self.install(home, "--terminal-glass")
        self.install(home, "--uninstall")
        self.assertEqual(conf.read_text(), "font_size 11\n")
        self.assertFalse((home / ".config/kitty/macshell-glass.conf").exists())

    def test_hyprland_older_than_057_gets_no_glass_block(self):
        home = self.home()
        out = self.install(home, "--terminal-glass", hypr="0.56.2")
        self.assertIn("needs Hyprland 0.57", out)
        self.assertNotIn("macshell-glass", (home / ".config/hypr/macshell.lua").read_text())
        self.install(home, hypr="0.57.2")   # the update after the Hyprland upgrade adds it
        self.assertIn("macshell-glass-kitty", (home / ".config/hypr/macshell.lua").read_text())


if __name__ == "__main__":
    unittest.main()
