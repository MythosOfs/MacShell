import atexit
import os
import re
import shutil
import socket
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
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
    """Shipped files must never fall back to world-writable /tmp when XDG_RUNTIME_DIR is unset.

    Previously scoped to only 2 scripts (macshell-greeter, macshell-gaming.sh), which let shell-ai.py (fixed in
    Item 416) and 6 other shipped files re-introduce predictable /tmp fallbacks.
    """

    SHIPPED_DIRS = ("MacShell", "MacLock", "MacGreeter", "MacInstaller", "hypr-macshell", "contrib")
    SKIP_SUFFIXES = (".png", ".jpg", ".otf", ".ttf", ".qsb", ".svg", ".md", ".json", ".conf", ".css")
    PATTERNS = (
        ("shell XDG_RUNTIME_DIR:-/tmp fallback", r"XDG_RUNTIME_DIR:-[\"']?/tmp\b"),
        ("QML/JS XDG_RUNTIME_DIR || /tmp fallback", r'XDG_RUNTIME_DIR"\)\s*\|\|\s*["\']/tmp\b'),
        ("Python XDG_RUNTIME_DIR or /tmp fallback", r'XDG_RUNTIME_DIR["\']\)\s*or\s*f?["\']/tmp\b'),
    )

    def test_no_tmp_default(self):
        import re

        listed = subprocess.run(
            ["git", "ls-files", "-z", "--", *self.SHIPPED_DIRS],
            cwd=ROOT,
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8").split("\0")

        offenders = []
        for rel in listed:
            if not rel or rel.endswith(self.SKIP_SUFFIXES) or "/test/" in rel:
                continue
            path = ROOT / rel
            if not path.is_file() or path.is_symlink():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                for label, pat in self.PATTERNS:
                    if re.search(pat, line):
                        offenders.append(f"{rel}:{lineno} ({label}): {line.strip()}")

        self.assertEqual(
            offenders,
            [],
            "Predictable /tmp fallback when XDG_RUNTIME_DIR is unset; use a user-private 0700 dir such as "
            '${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell} instead:\n'
            + "\n".join(offenders),
        )

    def test_ctl_scripts_use_state_home_not_tmp_when_runtime_dir_unset(self):
        with tempfile.TemporaryDirectory() as td:
            state_home = Path(td) / "state"
            home = Path(td) / "home"
            home.mkdir()
            env = {
                "PATH": os.environ["PATH"],
                "HOME": str(home),
                "XDG_STATE_HOME": str(state_home),
            }
            # Both ctl scripts create their private dir under $XDG_STATE_HOME/macshell when XDG_RUNTIME_DIR is unset.
            for script, subdir in (
                (ROOT / "MacShell" / "assets" / "uxplay-ctl.sh", "macshell-uxplay"),
                (ROOT / "MacShell" / "assets" / "iphone-hid-ctl.sh", "macshell-iphone-hid"),
            ):
                r = subprocess.run(["bash", str(script), "stop"], env=env, capture_output=True, text=True, timeout=15)
                self.assertEqual(r.returncode, 0, f"{script.name} stop failed: {r.stderr}")
                expected_dir = state_home / "macshell" / subdir
                self.assertTrue(expected_dir.is_dir(), f"{script.name} did not create {expected_dir}")
                self.assertEqual(oct(expected_dir.stat().st_mode & 0o777), "0o700", script.name)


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
        self.fake = self.dir / "fake" / "qs"   # an already running shell: cmdline ".../qs --no-detailed-logs -c NAME"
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
        p = subprocess.Popen(["sh", str(self.fake), "--no-detailed-logs", "-c", self.name], env=self.env(home, rt),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(lambda: (os.killpg(p.pid, 9), p.wait()))

    def run_start(self):
        return subprocess.run(["sh", str(self.start), self.name], env=self.env(self.home, self.rt),
                              capture_output=True, text=True, timeout=30)

    def test_shell_of_another_compositor_does_not_block(self):
        self.running_shell(self.dir / "otherhome", self.socket_dir("otherrt"))   # e.g. an agent's test shell
        r = self.run_start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.started.read_text().split(), ["--no-detailed-logs", "-c", self.name])

    def test_second_start_in_same_session_exits(self):
        self.running_shell(self.home, self.rt)
        r = self.run_start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.started.exists())

    def shell_env(self, tz=None, link=None, timezone=None, probe='printf "%s" "${TZ-unset}"'):
        """What `probe` prints inside the shell that macshell-start launches; the host's zone files are replaced."""
        localtime, zonefile = self.dir / "localtime", self.dir / "timezone"
        for f in (localtime, zonefile):
            f.unlink(missing_ok=True)
        if link:
            localtime.symlink_to(link)
        else:
            shutil.copy("/usr/share/zoneinfo/Europe/Berlin", localtime)   # a plain copy carries no zone name
        if timezone is not None:
            zonefile.write_text(timezone)
        # a TZ of ":/etc/localtime" must stay literal, so only the files the script reads are redirected
        start = self.dir / "macshell-start-zone"
        start.write_text(self.start.read_text().replace("readlink -f /etc/localtime", f"readlink -f {localtime}")
                         .replace("/etc/timezone", str(zonefile)))
        out = self.dir / "probe"
        out.unlink(missing_ok=True)
        qs = self.home / ".local" / "bin" / "qs"
        qs.write_text(f'#!/bin/sh\n{{ {probe}; }} > "{out}" 2>&1\nexit 0\n')
        env = self.env(self.home, self.rt) | ({} if tz is None else {"TZ": tz})
        r = subprocess.run(["sh", str(start), self.name], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return out.read_text().strip()

    BERLIN = "/usr/share/zoneinfo/Europe/Berlin"

    def test_apps_started_from_the_shell_get_an_iana_time_zone(self):
        """Steam/Chromium/Node (ICU) cannot read TZ=:/etc/localtime and fail with "Invalid time zone: Etc/Unknown"."""
        node = "node -p 'Intl.DateTimeFormat().resolvedOptions().timeZone'"
        for tz in (None, "", ":/etc/localtime"):   # the last one: inherited from a shell started by an older launcher
            with self.subTest(tz=tz):
                self.assertEqual(self.shell_env(tz, link=self.BERLIN, probe=node), "Europe/Berlin")

    def test_time_zone_sources(self):
        for want, kw in (("Europe/Berlin", {"link": self.BERLIN, "timezone": "Asia/Tokyo\n"}),   # the link wins
                         ("Asia/Tokyo", {"timezone": "Asia/Tokyo\n"}),
                         ("unset", {"timezone": "Not/AZone\n"}),   # glibc would silently use UTC
                         ("unset", {}),
                         ("unset", {"tz": ":/etc/localtime"}),
                         ("America/New_York", {"tz": "America/New_York", "link": self.BERLIN})):   # the user's own TZ
            with self.subTest(kw):
                self.assertEqual(self.shell_env(**kw), want)

    def test_time_zone_is_not_looked_up_again_on_every_call(self):
        loop = "import time; [(time.tzset(), time.localtime()) for _ in range(200)]"
        trace = self.shell_env(link=self.BERLIN, probe=f"strace -e trace=%file {sys.executable} -I -c '{loop}'")
        self.assertIn("exited with 0", trace)
        self.assertLess(len(re.findall("localtime|zoneinfo", trace)), 20)


_GLASS_TPL_TMP: tempfile.TemporaryDirectory | None = None
_GLASS_TPL_CACHE: dict[str, tuple[Path, str]] = {}
_GLASS_SRC_TMP: tempfile.TemporaryDirectory | None = None
_GLASS_SRC_ROOT: Path | None = None
_GLASS_SRC_LOCK = threading.Lock()


def _glass_source_root() -> Path:
    global _GLASS_SRC_TMP, _GLASS_SRC_ROOT
    with _GLASS_SRC_LOCK:
        if _GLASS_SRC_ROOT is None:
            _GLASS_SRC_TMP = tempfile.TemporaryDirectory(prefix="macshell-glass-src-")
            root = Path(_GLASS_SRC_TMP.name)
            shutil.copy2(ROOT / "install.sh", root / "install.sh")
            (root / "MacShell").mkdir()
            shutil.copy2(ROOT / "MacShell" / "VERSION", root / "MacShell" / "VERSION")
            (root / "MacShell" / "shell.qml").write_text("import QtQuick\nItem {}\n", encoding="utf-8")
            shutil.copytree(ROOT / "contrib" / "hypr-terminal-glass", root / "contrib" / "hypr-terminal-glass")
            _GLASS_SRC_ROOT = root
        return _GLASS_SRC_ROOT


def _cleanup_glass_templates():
    global _GLASS_TPL_TMP, _GLASS_SRC_TMP, _GLASS_SRC_ROOT
    _GLASS_TPL_CACHE.clear()
    if _GLASS_TPL_TMP is not None:
        _GLASS_TPL_TMP.cleanup()
        _GLASS_TPL_TMP = None
    if _GLASS_SRC_TMP is not None:
        _GLASS_SRC_TMP.cleanup()
        _GLASS_SRC_TMP = None
        _GLASS_SRC_ROOT = None


atexit.register(_cleanup_glass_templates)


def tearDownModule():
    _cleanup_glass_templates()


class _TerminalGlassMixin:
    """Shared helpers and parallel throwaway-HOME templates for terminal-glass and glass-plugin install tests."""

    _HOME_TEXT_FILES = (
        ".config/hypr/macshell.lua",
        ".local/share/applications/macshell-installer.desktop",
        ".local/share/macshell/bin/macshell-installer",
        ".local/share/macshell/state.env",
    )

    @classmethod
    def _run_install(cls, home, *args, hypr="0.57.0", stubs=None, from_dir=None):
        stub = home.parent / "stub"
        stub.mkdir(exist_ok=True)
        (stub / "hyprctl").write_text(f'#!/bin/sh\n[ "$1" = version ] && echo "Hyprland {hypr} built from branch main at commit 0"\nexit 0\n')
        for name, text in (stubs or {}).items():
            (stub / name).write_text(text)
        # fc-cache scans every system font (~2.2 s per call); these tests exercise terminal-glass/plugin/uninstall only.
        for c in ("systemctl", "notify-send", "qs", "pkill", "pgrep", "killall", "loginctl", "fc-cache"):
            (stub / c).write_text("#!/bin/sh\nexit 1\n" if c == "pgrep" else "#!/bin/sh\nexit 0\n")
        for f in stub.iterdir():
            f.chmod(0o755)
        env = {"HOME": str(home), "XDG_RUNTIME_DIR": str(home.parent), "PATH": f"{stub}:/usr/bin:/bin", "TERM": "dumb"}
        r = subprocess.run(["bash", str(ROOT / "install.sh"), "-y", "--no-deps", "--no-services", "--no-start", "--no-verify",
                            "--no-gui", "--no-lock", "--local", "--from-dir", str(from_dir or _glass_source_root()), *args],
                           env=env, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            raise AssertionError(r.stdout[-2000:] + r.stderr[-2000:])
        return r.stdout + r.stderr

    @classmethod
    def _plugin_stubs(cls, installed="aaaa", running="aaaa", build_ok=True, hypr="0.57.0"):
        return {
            "cmake": '#!/bin/sh\n' + ('[ "$1" = --build ] && touch "$2/termglass.so"\nexit 0\n' if build_ok else 'exit 1\n'),
            "g++": "#!/bin/sh\nexit 0\n", "pkg-config": "#!/bin/sh\nexit 0\n",
            "Hyprland": f'#!/bin/sh\necho "Hyprland 0.57.0 built from branch main at commit {installed} clean (x)"\n',
            "hyprctl": f'''#!/bin/sh
case "$1 $2" in
  "version "*) echo "Hyprland {hypr} built from branch main at commit {running} clean (x)" ;;
  "plugin list") [ -e "$HOME/loaded" ] && echo "Plugin termglass by MacShell:" ;;
  "plugin load") echo "$3" >> "$HOME/load.log"; touch "$HOME/loaded" ;;
esac
exit 0
''',
        }

    @classmethod
    def _ensure_templates(cls, names):
        global _GLASS_TPL_TMP
        want_updated = "plugin_updated" in names
        base_names = [n for n in names if n != "plugin_updated"]
        if want_updated and "plugin" not in base_names and "plugin" not in _GLASS_TPL_CACHE:
            base_names.append("plugin")
        missing = [n for n in base_names if n not in _GLASS_TPL_CACHE]
        if not missing and (not want_updated or "plugin_updated" in _GLASS_TPL_CACHE):
            return
        if _GLASS_TPL_TMP is None:
            _GLASS_TPL_TMP = tempfile.TemporaryDirectory(prefix="macshell-glass-tpl-")
        tpl_root = Path(_GLASS_TPL_TMP.name)

        def build_one(name):
            home = tpl_root / name / "home"
            (home / ".config/kitty").mkdir(parents=True)
            if name == "plugin":
                out = cls._run_install(home, "--glass-plugin", stubs=cls._plugin_stubs())
            elif name == "glass":
                (home / ".config/kitty/kitty.conf").write_text("font_size 11\n")
                out = cls._run_install(home, "--terminal-glass")
            elif name == "old_glass":
                out = cls._run_install(home, "--terminal-glass", hypr="0.56.2")
            elif name == "old_plugin":
                out = cls._run_install(home, "--glass-plugin", stubs=cls._plugin_stubs(hypr="0.56.2"))
            elif name == "failed_plugin":
                out = cls._run_install(home, "--glass-plugin", stubs=cls._plugin_stubs(build_ok=False))
            else:
                raise ValueError(f"unknown template {name!r}")
            return name, home, out

        if missing:
            with ThreadPoolExecutor(len(missing)) as pool:
                for name, home, out in pool.map(build_one, missing):
                    _GLASS_TPL_CACHE[name] = (home, out)

        if want_updated and "plugin_updated" not in _GLASS_TPL_CACHE:
            tpl_home, _ = _GLASS_TPL_CACHE["plugin"]
            upd_home = tpl_root / "plugin_updated" / "home"
            cls._copy_home_tree(tpl_home, upd_home)
            out = cls._run_install(upd_home, stubs=cls._plugin_stubs())
            _GLASS_TPL_CACHE["plugin_updated"] = (upd_home, out)

    @classmethod
    def _copy_home_tree(cls, src_home, dst_home):
        shutil.copytree(src_home, dst_home, symlinks=True)
        src_str, dst_str = str(src_home), str(dst_home)
        for rel in cls._HOME_TEXT_FILES:
            p = dst_home / rel
            if p.is_file():
                text = p.read_text(encoding="utf-8")
                if src_str in text:
                    p.write_text(text.replace(src_str, dst_str), encoding="utf-8")
        local_bin = dst_home / ".local/bin"
        if local_bin.is_dir():
            for link in local_bin.iterdir():
                if link.is_symlink():
                    target = os.readlink(link)
                    if src_str in target:
                        link.unlink()
                        link.symlink_to(target.replace(src_str, dst_str))
        stub_src = src_home.parent / "stub"
        if stub_src.is_dir():
            shutil.copytree(stub_src, dst_home.parent / "stub")

    def _clone_template(self, name):
        tpl_home, _ = _GLASS_TPL_CACHE[name]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / "home"
        self._copy_home_tree(tpl_home, home)
        return home

    def install(self, home, *args, hypr="0.57.0", stubs=None, from_dir=None):
        return self._run_install(home, *args, hypr=hypr, stubs=stubs, from_dir=from_dir)

    def home(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / "home"
        (home / ".config/kitty").mkdir(parents=True)
        # Pre-seed generated UI sounds from an already-built class template so install.sh skips re-synthesizing WAVs.
        tpl_entry = _GLASS_TPL_CACHE.get("glass") or _GLASS_TPL_CACHE.get("plugin")
        if tpl_entry is not None:
            sounds_src = tpl_entry[0] / ".local/share/sounds"
            if sounds_src.is_dir():
                shutil.copytree(sounds_src, home / ".local/share/sounds")
        return home

    def plugin_stubs(self, installed="aaaa", running="aaaa", build_ok=True, hypr="0.57.0"):
        return self._plugin_stubs(installed=installed, running=running, build_ok=build_ok, hypr=hypr)

    def tool(self, home, cmd, stubs, compositor_pid=None):
        stub = home.parent / "stub"
        stub.mkdir(exist_ok=True)
        for name, text in stubs.items():
            (stub / name).write_text(text)
            (stub / name).chmod(0o755)
        # the compositor the tool identifies through the instance's lock file: by default a live, unreplaced process (this one)
        lock = home / "run/hypr/sig/hyprland.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(f"{compositor_pid or os.getpid()}\nwayland-9\n")
        env = {"HOME": str(home), "PATH": f"{stub}:/usr/bin:/bin", "TERM": "dumb",
               "XDG_RUNTIME_DIR": str(home / "run"), "HYPRLAND_INSTANCE_SIGNATURE": "sig"}
        return subprocess.run(["bash", str(home / ".local/share/macshell/bin/macshell-glass-plugin"), cmd],
                              env=env, capture_output=True, text=True, timeout=60)

    def loads(self, home):
        log = home / "load.log"
        return log.read_text().splitlines() if log.exists() else []


class TerminalGlassInstallTest(_TerminalGlassMixin, unittest.TestCase):
    """install.sh --terminal-glass / --no-terminal-glass / --uninstall, run whole in a throwaway HOME (hyprctl stubbed)."""

    @classmethod
    def setUpClass(cls):
        cls._ensure_templates(("glass", "plugin", "old_glass", "old_plugin", "failed_plugin"))

    def test_on_update_off_gives_back_kitty_conf_byte_for_byte(self):
        cases = {"plain": "font_size 11\n", "blank tail": "font_size 11\n\n\n", "no final newline": "font_size 11",
                 "empty": "", "none": None}
        def case(item):
            name, user = item
            if name == "plain":
                home = self._clone_template("glass")
            else:
                home = self.home()
                if user is not None:
                    (home / ".config/kitty/kitty.conf").write_text(user)
                self.install(home, "--terminal-glass")
            conf, lua = home / ".config/kitty/kitty.conf", home / ".config/hypr/macshell.lua"
            self.install(home)   # a later run without the flag keeps it (saved in state.env)
            text = conf.read_text()
            self.assertEqual(text.count("include macshell-glass.conf"), 1, name)
            self.assertTrue(text.endswith("# <<< MacShell terminal glass <<<\n"), f"{name}: the include must come last to win")
            self.assertIn("background_opacity", (home / ".config/kitty/macshell-glass.conf").read_text())
            self.assertIn('name = "macshell-glass-kitty"', lua.read_text())   # rounding, hairline and inner rim only for kitty
            self.assertNotIn("blur", lua.read_text().lower(), name)   # the glass must not switch Hyprland's blur on
            self.install(home, "--no-terminal-glass")
            self.assertEqual(conf.read_text() if conf.exists() else None, user, name)
            self.assertFalse((home / ".config/kitty/macshell-glass.conf").exists(), name)
            self.assertNotIn("macshell-glass", lua.read_text(), name)
        with ThreadPoolExecutor(len(cases)) as pool:
            list(pool.map(case, cases.items()))

    def test_uninstall_removes_the_glass(self):
        home = self._clone_template("glass")
        conf = home / ".config/kitty/kitty.conf"
        self.install(home, "--uninstall")
        self.assertEqual(conf.read_text(), "font_size 11\n")
        self.assertFalse((home / ".config/kitty/macshell-glass.conf").exists())

    def test_hyprland_older_than_057_gets_no_glass_block(self):
        _, out = _GLASS_TPL_CACHE["old_glass"]
        home = self._clone_template("old_glass")
        self.assertIn("needs Hyprland 0.57", out)
        self.assertNotIn("macshell-glass", (home / ".config/hypr/macshell.lua").read_text())
        self.install(home, hypr="0.57.2")   # the update after the Hyprland upgrade adds it
        self.assertIn("macshell-glass-kitty", (home / ".config/hypr/macshell.lua").read_text())

    def test_no_terminal_glass_takes_the_plugin_with_it(self):
        home = self._clone_template("plugin")
        self.install(home, "--no-terminal-glass", stubs=self.plugin_stubs())
        self.assertNotIn("termglass", (home / ".config/hypr/macshell.lua").read_text())
        self.assertFalse((home / ".local/share/macshell/glass-plugin").exists())

    def test_hyprland_older_than_057_gets_no_plugin(self):
        home = self._clone_template("old_plugin")
        self.assertNotIn("termglass", (home / ".config/hypr/macshell.lua").read_text())
        self.assertFalse((home / ".local/share/macshell/glass-plugin").exists())


class TerminalGlassPluginTest(_TerminalGlassMixin, unittest.TestCase):
    """Glass plugin build/load/rebuild decisions against stubbed cmake, Hyprland and hyprctl (runs in parallel with TerminalGlassInstallTest)."""

    @classmethod
    def setUpClass(cls):
        cls._ensure_templates(("plugin", "failed_plugin", "plugin_updated"))

    def test_glass_plugin_on_builds_and_writes_the_lua(self):
        home = self._clone_template("plugin")
        lua = (home / ".config/hypr/macshell.lua").read_text()
        self.assertIn("hl.plugin.termglass ~= nil", lua)
        self.assertIn("macshell-glass-plugin load", lua)
        self.assertIn("macshell-glass-noglow", lua)   # the blur-free variant is still there as the fallback branch
        self.assertNotRegex(lua, r"blur\s*=")   # still no Hyprland blur anywhere
        self.assertTrue((home / ".local/share/macshell/glass-plugin/termglass.so").exists())
        self.assertTrue((home / ".local/share/macshell/glass-plugin/src/src/main.cpp").exists())
        self.assertIn("glass_plugin=on", (home / ".local/share/macshell/state.env").read_text())
        self.assertTrue((home / ".config/kitty/macshell-glass.conf").exists())   # the plugin needs the see-through kitty
        self.assertEqual(self.loads(home), [], "the installer must never load a plugin into a running session")

    def test_glass_plugin_is_kept_by_updates_and_removed_by_no_glass_plugin(self):
        home = self._clone_template("plugin_updated")   # a plain update keeps it
        self.assertIn("hl.plugin.termglass", (home / ".config/hypr/macshell.lua").read_text())
        self.install(home, "--no-glass-plugin", stubs=self.plugin_stubs())
        lua = (home / ".config/hypr/macshell.lua").read_text()
        self.assertNotIn("termglass", lua)
        self.assertIn("macshell-glass-kitty", lua)   # the blur-free terminal glass stays
        self.assertFalse((home / ".local/share/macshell/glass-plugin").exists())
        self.assertFalse((home / ".local/bin/macshell-glass-plugin").exists())
        self.assertIn("glass_plugin=off", (home / ".local/share/macshell/state.env").read_text())

    def test_failed_build_keeps_the_install_and_the_blur_free_glass(self):
        _, out = _GLASS_TPL_CACHE["failed_plugin"]
        home = self._clone_template("failed_plugin")
        self.assertIn("could not be built", out)
        self.assertFalse((home / ".local/share/macshell/glass-plugin/termglass.so").exists())
        self.assertIn("macshell-glass-kitty", (home / ".config/hypr/macshell.lua").read_text())
        r = self.tool(home, "load", self.plugin_stubs(build_ok=False))
        self.assertEqual(self.loads(home), [], r.stdout + r.stderr)   # nothing to load, and no crash

    def test_load_loads_only_the_matching_build(self):
        home = self._clone_template("plugin")
        # running compositor is the installed build: loaded
        self.tool(home, "load", self.plugin_stubs())
        self.assertEqual(len(self.loads(home)), 1)
        (home / "loaded").unlink()
        # Hyprland was updated on disk, the session still runs the old build: rebuilt for the new one, but NOT loaded
        r = self.tool(home, "load", self.plugin_stubs(installed="bbbb", running="aaaa"))
        self.assertEqual(len(self.loads(home)), 1, r.stdout + r.stderr)
        self.assertIn("not the installed build", r.stdout)
        # the next login runs the new build: the rebuilt plugin loads
        self.tool(home, "load", self.plugin_stubs(installed="bbbb", running="bbbb"))
        self.assertEqual(len(self.loads(home)), 2)

    def test_load_rebuilds_for_a_new_hyprland_and_falls_back_when_that_fails(self):
        home = self._clone_template("plugin")
        broken = self.plugin_stubs(installed="cccc", running="cccc", build_ok=False)
        self.assertNotEqual(self.tool(home, "check", broken).returncode, 0)   # built for aaaa, installed is cccc
        self.tool(home, "load", broken)
        self.assertEqual(self.loads(home), [], "a plugin built for another Hyprland must never be loaded")

    def test_stamp_does_not_depend_on_the_locale(self):
        # the header hash decides "rebuild or not": a different sort order at login than in the installer would rebuild every time
        home = self._clone_template("plugin")
        tool = str(home / ".local/share/macshell/bin/macshell-glass-plugin")
        stub = str(home.parent / "stub")
        def stamp(locale):
            env = {"HOME": str(home), "PATH": f"{stub}:/usr/bin:/bin", "LC_ALL": locale}
            return subprocess.run(["bash", tool, "stamp"], env=env, capture_output=True, text=True, timeout=60).stdout
        self.assertEqual(stamp("C"), stamp("de_DE.UTF-8"))
        self.assertEqual(stamp("C"), stamp("en_US.UTF-8"))

    def test_load_refuses_a_compositor_that_was_replaced_on_disk(self):
        # same commit hash, but the binary was replaced by a package update after the session started: its exe is "(deleted)"
        home = self._clone_template("plugin")
        old = home / "old-sleep"
        shutil.copy("/bin/sleep", old)
        proc = subprocess.Popen([str(old), "30"])
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        old.unlink()
        r = self.tool(home, "load", self.plugin_stubs(), compositor_pid=proc.pid)
        self.assertEqual(self.loads(home), [], r.stdout)
        self.assertIn("replaced on disk", r.stdout)

    def test_changed_plugin_source_is_rebuilt_by_the_next_update(self):
        before = (_GLASS_TPL_CACHE["plugin"][0] / ".local/share/macshell/glass-plugin/termglass.stamp").read_text()
        home = self._clone_template("plugin_updated")
        stamp = home / ".local/share/macshell/glass-plugin/termglass.stamp"
        self.assertEqual(stamp.read_text(), before)   # unchanged source: nothing rebuilt
        # Copy the install source tree (excluding .git) into tmpdir so we never mutate the working tree.
        alt_root = home.parent / "alt-root"
        shutil.copytree(_glass_source_root(), alt_root, symlinks=True)
        src = alt_root / "contrib/hypr-terminal-glass/src/main.cpp"
        src.write_text(src.read_text() + "\n// changed\n")
        self.install(home, stubs=self.plugin_stubs(), from_dir=alt_root)
        self.assertNotEqual(stamp.read_text(), before)


if __name__ == "__main__":
    unittest.main()
