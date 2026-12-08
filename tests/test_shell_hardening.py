import os
import socket
from pathlib import Path
import subprocess
import tempfile
import unittest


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


class TerminalGlassKittyTest(unittest.TestCase):
    """--terminal-glass adds a marked include to kitty.conf; --no-terminal-glass gives back the file exactly as it was."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.kitty = Path(self.tmp.name) / "kitty"
        text = (ROOT / "install.sh").read_text()
        lines = [l for l in text.splitlines() if l.startswith(("sedi() ", "KGLASS_BEGIN=", "KGLASS_END="))]
        func = "terminal_glass_kitty() {" + text.split("\nterminal_glass_kitty() {", 1)[1].split("\n}\n", 1)[0] + "\n}"
        self.script = "\n".join(lines + ["ok() { :; }", f'KITTY_DIR="{self.kitty}"', func]) + "\n"

    def step(self, on):
        r = subprocess.run(["bash", "-c", self.script + f"TERM_GLASS={on} terminal_glass_kitty"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_on_twice_then_off_restores_user_config(self):
        self.kitty.mkdir()
        conf = self.kitty / "kitty.conf"
        user = "include themes/x.conf\nbackground_opacity 1.0\n"
        conf.write_text(user)
        self.step(1)
        self.step(1)
        text = conf.read_text()
        self.assertEqual(text.count("include macshell-glass.conf"), 1)
        self.assertTrue(text.rstrip().endswith("<<< MacShell terminal glass <<<"), "the include must come last to win")
        self.assertIn("background_opacity", (self.kitty / "macshell-glass.conf").read_text())
        self.step(0)
        self.assertEqual(conf.read_text(), user)
        self.assertFalse((self.kitty / "macshell-glass.conf").exists())

    def test_without_kitty_config_leaves_nothing_behind(self):
        self.step(1)
        self.assertTrue((self.kitty / "kitty.conf").exists())
        self.step(0)
        self.assertEqual(sorted(p.name for p in self.kitty.iterdir()), [])

    def test_glass_needs_hyprland_057(self):
        text = (ROOT / "install.sh").read_text()
        funcs = "".join(name + "() {" + text.split("\n" + name + "() {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"
                        for name in ("hyprland_version", "glass_capable"))
        bin_ = Path(self.tmp.name) / "bin"
        bin_.mkdir()
        for tool in ("grep", "head"):   # only these: the real Hyprland binary must stay out of PATH
            (bin_ / tool).symlink_to(subprocess.run(["which", tool], capture_output=True, text=True).stdout.strip())
        for out, want in (("Hyprland 0.56.2 built from branch", 1), ("Hyprland v0.57.0-287-g361cb009d", 0), ("", 1)):
            (bin_ / "hyprctl").write_text(f"#!/bin/sh\necho '{out}'\n")
            (bin_ / "hyprctl").chmod(0o755)
            r = subprocess.run(["/bin/bash", "-c", 'have() { command -v "$1" >/dev/null; }\n' + funcs + "glass_capable"],
                               env={"PATH": str(bin_)}, timeout=30)
            self.assertEqual(r.returncode == 0, want == 0, out)


if __name__ == "__main__":
    unittest.main()
