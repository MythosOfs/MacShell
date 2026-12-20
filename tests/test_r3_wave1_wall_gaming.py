"""Game Mode / wallpaper script fixes.

Black-box tests: every script runs against its own temp HOME / XDG_RUNTIME_DIR with fake binaries first in PATH.
No live Hyprland, mpvpaper, GPU, qs or desktop state is touched.
"""
import os
import pathlib
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "hypr-macshell" / "scripts"
GAMING = SCRIPTS / "macshell-gaming.sh"
WALLPAUSE = SCRIPTS / "macshell-wallpause.sh"
SUPERVISOR = SCRIPTS / "macshell-wallsupervisor.sh"
SETWALL = SCRIPTS / "macshell-setwall.sh"

FAKE_MPVPAPER = """#!/bin/sh
echo "$$ $*" >> "$FAKE_LOG_DIR/mpvpaper.log"
trap 'exit 0' TERM
while :; do /bin/sleep 0.2; done
"""
FAKE_SOCAT = """#!/bin/sh
case "$1" in
    -) cat >> "$FAKE_LOG_DIR/ipc.log"; echo "-> $2" >> "$FAKE_LOG_DIR/ipc.log" ;;
    *) echo "$*" >> "$FAKE_LOG_DIR/socat.log"; exit 1 ;;
esac
"""
FAKE_SLEEP = """#!/bin/sh
echo "$1" >> "$FAKE_LOG_DIR/sleep.log"
exec /bin/sleep 0.05
"""
FAKE_HYPRCTL = """#!/bin/sh
case "$*" in
    *monitors*) echo '[{"name":"DP-1","width":1920,"height":1080,"transform":0}]' ;;
    getoption*) echo "int: 1" ;;
esac
exit 0
"""
FAKE_FFMPEG = """#!/bin/sh
for a; do last="$a"; done
# the optimized copy (last arg ends in .mp4) of a.mp4 blocks on a gate file instead of a blind sleep, so the
# interleaving of two setwall calls is deterministic; the 10 s cap keeps a broken test from hanging
case "$last" in
    *.mp4)
        case "$*" in
            *a.mp4*)
                : > "$FAKE_LOG_DIR/a-started"
                i=0
                while [ ! -e "$FAKE_LOG_DIR/release-a" ] && [ "$i" -lt 200 ]; do /bin/sleep 0.05; i=$((i + 1)); done
                : > "$FAKE_LOG_DIR/a-done"
                ;;
        esac
        ;;
esac
echo data > "$last"
"""
FAKE_FFPROBE = "#!/bin/sh\necho video\n"
FAKE_AWWW = "#!/bin/sh\nexit 0\n"
FAKE_NOOP = "#!/bin/sh\nexit 0\n"


def proc_state(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0]
    except OSError:
        return None


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="r3w1-"))
        self.home = self.tmp / "home"
        self.run_dir = self.tmp / "run"
        self.bin = self.tmp / "bin"
        self.logs = self.tmp / "logs"
        for d in (self.home, self.run_dir, self.bin, self.logs):
            d.mkdir()
        self.run_dir.chmod(0o700)
        self.cache = self.home / ".cache" / "macshell"
        self.cache.mkdir(parents=True)
        self.procs = []
        for name, body in (("mpvpaper", FAKE_MPVPAPER), ("socat", FAKE_SOCAT), ("sleep", FAKE_SLEEP),
                           ("hyprctl", FAKE_HYPRCTL), ("ffmpeg", FAKE_FFMPEG), ("ffprobe", FAKE_FFPROBE),
                           ("awww", FAKE_AWWW), ("powerprofilesctl", FAKE_NOOP), ("nice", "#!/bin/sh\nshift 2\nexec \"$@\"\n"),
                           ("ionice", "#!/bin/sh\nshift\nexec \"$@\"\n")):
            self.fake(name, body)
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "FAKE_LOG_DIR": str(self.logs),
            "LC_ALL": "C",
        }

    def tearDown(self):
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGCONT)
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                p.wait(timeout=2)
            except Exception:
                pass
        sup = self.cache / "wallsup.pid"
        if sup.exists():
            try:
                g = int(sup.read_text())
                os.killpg(g, signal.SIGCONT)
                os.killpg(g, signal.SIGKILL)
            except (ValueError, ProcessLookupError, PermissionError):
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake(self, name, body):
        p = self.bin / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IEXEC)

    def log(self, name):
        p = self.logs / name
        return p.read_text() if p.exists() else ""

    def sh(self, script, *args, env=None, timeout=30):
        e = dict(self.env)
        e.update(env or {})
        return subprocess.run(["sh", str(script), *map(str, args)], env=e, capture_output=True, text=True,
                              timeout=timeout)

    def start_player(self, own=False):
        """A fake mpvpaper in its own process group (pgid == pid). own=True registers it as the supervisor group."""
        p = subprocess.Popen([str(self.bin / "mpvpaper"), "x"], env=self.env, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        self.assertTrue(wait_for(lambda: proc_state(p.pid) is not None))
        # the shebang exec must be done so comm is "mpvpaper"
        self.assertTrue(wait_for(lambda: (pathlib.Path(f"/proc/{p.pid}/comm").read_text().strip() == "mpvpaper")))
        if own:
            (self.cache / "wallsup.pid").write_text(f"{p.pid}\n")
        return p

    def stop(self, p):
        os.kill(p.pid, signal.SIGSTOP)
        self.assertTrue(wait_for(lambda: proc_state(p.pid) == "T"))

    def make_socket(self, out):
        path = self.run_dir / f"macshell-mpv-{out}.sock"
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(path))
        s.close()
        self.assertTrue(path.is_socket())
        return path

    def gaming_state(self):
        (self.run_dir / "macshell-gaming.state").write_text("blur=1\nshadow=1\nanim=1\nprofile=balanced\n")


class GamingModeBug001(Env):
    def test_wallpause_in_game_mode_sends_no_cont_no_ipc_and_persists_marker(self):
        own = self.start_player(own=True)
        self.make_socket("DP-1")
        self.stop(own)
        self.gaming_state()
        r = self.sh(WALLPAUSE, "DP-1", "pause")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.sh(WALLPAUSE, "DP-1", "resume")
        self.assertEqual(r.returncode, 0, r.stderr)
        time.sleep(0.3)
        self.assertEqual(proc_state(own.pid), "T", "Game Mode must stay stopped")
        self.assertEqual(self.log("ipc.log"), "", "no IPC in Game Mode")
        self.assertEqual((self.run_dir / "macshell-mpv-DP-1.paused").read_text().strip(), "false")
        self.sh(WALLPAUSE, "DP-1", "pause")
        self.assertEqual((self.run_dir / "macshell-mpv-DP-1.paused").read_text().strip(), "true")
        self.assertEqual(proc_state(own.pid), "T")

    def test_wallpause_all_in_game_mode(self):
        own = self.start_player(own=True)
        self.make_socket("DP-1")
        self.make_socket("HDMI-A-1")
        self.stop(own)
        self.gaming_state()
        self.assertEqual(self.sh(WALLPAUSE, "all", "pause").returncode, 0)
        for o in ("DP-1", "HDMI-A-1"):
            self.assertEqual((self.run_dir / f"macshell-mpv-{o}.paused").read_text().strip(), "true")
        self.assertEqual(self.log("ipc.log"), "")
        self.assertEqual(proc_state(own.pid), "T")

    def test_marker_written_without_socket(self):
        # the supervisor must be able to start paused before the socket exists
        self.assertEqual(self.sh(WALLPAUSE, "DP-2", "pause").returncode, 0)
        self.assertEqual((self.run_dir / "macshell-mpv-DP-2.paused").read_text().strip(), "true")

    def test_wallpause_outside_game_mode_wakes_own_and_sends_ipc(self):
        own = self.start_player(own=True)
        self.make_socket("DP-1")
        self.stop(own)
        self.assertEqual(self.sh(WALLPAUSE, "DP-1", "pause").returncode, 0)
        self.assertTrue(wait_for(lambda: proc_state(own.pid) != "T"))
        self.assertIn('"pause",true', self.log("ipc.log"))

    def test_wallpause_supfile_honours_xdg_cache_home(self):
        src = WALLPAUSE.read_text()
        self.assertIn('supfile="${XDG_CACHE_HOME:-$HOME/.cache}/macshell/wallsup.pid"', src)
        own = self.start_player(own=False)
        xdg_cache = self.tmp / "xdgcache"
        alt = xdg_cache / "macshell"
        alt.mkdir(parents=True)
        (alt / "wallsup.pid").write_text(f"{own.pid}\n")
        self.make_socket("DP-1")
        self.stop(own)
        r = self.sh(WALLPAUSE, "DP-1", "pause", env={"XDG_CACHE_HOME": str(xdg_cache)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(wait_for(lambda: proc_state(own.pid) != "T"),
                        "wallpause must find the supervisor in XDG_CACHE_HOME")
        self.assertIn('"pause",true', self.log("ipc.log"))

    def test_gaming_off_reapplies_paused_markers_after_cont(self):
        own = self.start_player(own=True)
        self.make_socket("DP-1")
        self.make_socket("HDMI-A-1")
        self.gaming_state()
        (self.run_dir / "macshell-mpv-DP-1.paused").write_text("true\n")
        (self.run_dir / "macshell-mpv-HDMI-A-1.paused").write_text("false\n")
        self.stop(own)
        r = self.sh(GAMING, "off")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(wait_for(lambda: proc_state(own.pid) != "T"))
        ipc = self.log("ipc.log")
        self.assertEqual(ipc.count('"pause",true'), 1, ipc)
        self.assertIn("macshell-mpv-DP-1.sock", ipc)
        self.assertNotIn("HDMI-A-1", ipc)
        self.assertFalse((self.run_dir / "macshell-gaming.state").exists())


class OwnProcessesOnlyBug002(Env):
    def test_gaming_on_off_only_signals_own_group(self):
        own = self.start_player(own=True)
        foreign = self.start_player(own=False)
        r = self.sh(GAMING, "on")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(wait_for(lambda: proc_state(own.pid) == "T"), "own player must be stopped")
        time.sleep(0.3)
        self.assertNotEqual(proc_state(foreign.pid), "T", "foreign mpvpaper must not be stopped")
        self.stop(foreign)  # a user-stopped foreign player must not be woken by us either
        self.assertEqual(self.sh(GAMING, "off").returncode, 0)
        self.assertTrue(wait_for(lambda: proc_state(own.pid) != "T"), "own player must be continued")
        time.sleep(0.3)
        self.assertEqual(proc_state(foreign.pid), "T", "foreign mpvpaper must not be continued")

    def test_wallpause_never_wakes_foreign(self):
        own = self.start_player(own=True)
        foreign = self.start_player(own=False)
        self.make_socket("DP-1")
        self.stop(own)
        self.stop(foreign)
        self.assertEqual(self.sh(WALLPAUSE, "DP-1", "pause").returncode, 0)
        self.assertTrue(wait_for(lambda: proc_state(own.pid) != "T"))
        time.sleep(0.3)
        self.assertEqual(proc_state(foreign.pid), "T")

    def test_no_supervisor_group_means_nothing_is_signalled(self):
        foreign = self.start_player(own=False)
        self.assertEqual(self.sh(GAMING, "on").returncode, 0)
        time.sleep(0.3)
        self.assertNotEqual(proc_state(foreign.pid), "T")

    def test_gaming_supfile_honours_xdg_cache_home(self):
        src = GAMING.read_text()
        self.assertIn('supfile="${XDG_CACHE_HOME:-$HOME/.cache}/macshell/wallsup.pid"', src)
        own = self.start_player(own=False)
        xdg_cache = self.tmp / "xdgcache"
        alt = xdg_cache / "macshell"
        alt.mkdir(parents=True)
        (alt / "wallsup.pid").write_text(f"{own.pid}\n")
        r = self.sh(GAMING, "on", env={"XDG_CACHE_HOME": str(xdg_cache)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(wait_for(lambda: proc_state(own.pid) == "T"), "own player from XDG cache must be stopped")

    def test_gaming_off_keeps_state_when_hyprctl_eval_fails(self):
        src = GAMING.read_text()
        off_branch = src[src.index("\noff)\n"):]
        eval_pos = off_branch.index("if ! hyprctl eval")
        self.assertLess(eval_pos, off_branch.index("sig_players CONT"))
        self.assertLess(eval_pos, off_branch.index("powerprofilesctl set"))
        self.assertLess(eval_pos, off_branch.index('rm -f "$state"'))
        own = self.start_player(own=True)
        self.stop(own)
        self.gaming_state()
        self.fake("hyprctl", """#!/bin/sh
case "$*" in
    eval*) exit 1 ;;
    getoption*) echo "int: 1" ;;
esac
exit 0
""")
        self.fake("powerprofilesctl", f"""#!/bin/sh
printf '%s\\n' "$*" >> "{self.logs}/power.log"
exit 0
""")
        r = self.sh(GAMING, "off")
        self.assertNotEqual(r.returncode, 0, "failed restore must be reported")
        self.assertTrue((self.run_dir / "macshell-gaming.state").exists(),
                        "state must be kept until hyprctl eval succeeds")
        self.assertEqual(proc_state(own.pid), "T", "failed eval must not wake paused players")
        self.assertFalse((self.logs / "power.log").exists(),
                         "failed eval must not change the power profile")


class SupervisorTests(Env):
    def run_supervisor(self, extra_env=None, outs=("DP-1",)):
        state = self.home / "wallpaper-video"
        state.write_text("/v/a.mp4\n")
        self.sup_state = state
        e = dict(self.env)
        e.update(extra_env or {})
        p = subprocess.Popen(["sh", str(SUPERVISOR), "/v/a.mp4", "/v/play.mp4", str(state), "opts",
                              str(self.cache / "wallsup.pid"), str(self.run_dir), str(self.logs / "sup.log"), *outs],
                             env=e, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        return p

    def player_pids(self):
        return [int(l.split()[0]) for l in self.log("mpvpaper.log").splitlines() if l.strip()]

    def test_spawn_in_game_mode_stops_new_player_immediately(self):
        self.gaming_state()
        self.run_supervisor()
        self.assertTrue(wait_for(lambda: len(self.player_pids()) >= 1), "player was never spawned")
        pid = self.player_pids()[0]
        self.assertTrue(wait_for(lambda: proc_state(pid) == "T"), f"state={proc_state(pid)}")

    def test_spawn_outside_game_mode_keeps_player_running(self):
        self.run_supervisor()
        self.assertTrue(wait_for(lambda: len(self.player_pids()) >= 1))
        pid = self.player_pids()[0]
        time.sleep(0.5)
        self.assertNotEqual(proc_state(pid), "T")

    def test_respawn_after_crash_in_game_mode_is_stopped_too(self):
        self.run_supervisor()
        self.assertTrue(wait_for(lambda: len(self.player_pids()) >= 1))
        first = self.player_pids()[0]
        self.gaming_state()
        os.kill(first, signal.SIGKILL)
        self.assertTrue(wait_for(lambda: len(self.player_pids()) >= 2, 15))
        second = self.player_pids()[1]
        self.assertTrue(wait_for(lambda: proc_state(second) == "T"))

    def test_paused_marker_is_applied_on_start(self):
        (self.run_dir / "macshell-mpv-DP-1.paused").write_text("true\n")
        self.make_socket("DP-1")
        self.run_supervisor()
        self.assertTrue(wait_for(lambda: '"pause",true' in self.log("ipc.log"), 5), self.log("ipc.log"))

    def test_reconnect_backoff_and_reresolve(self):
        old = self.run_dir / "hypr" / "OLD"
        new = self.run_dir / "hypr" / "NEW"
        for d in (old, new):
            d.mkdir(parents=True)
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.bind(str(d / ".socket2.sock"))
            s.close()
        now = time.time()
        os.utime(old / ".socket2.sock", (now - 100, now - 100))
        os.utime(new / ".socket2.sock", (now, now))
        p = self.run_supervisor({"HYPRLAND_INSTANCE_SIGNATURE": "OLD"})
        self.assertTrue(wait_for(lambda: self.log("socat.log").count("\n") >= 10, 20), self.log("socat.log"))
        time.sleep(0.5)
        calls = self.log("socat.log").splitlines()
        self.assertTrue(all("macshell-wall-events.fifo" in c for c in calls))
        self.assertEqual(sum(1 for c in calls if "/OLD/" in c), 5, calls)
        self.assertTrue(any("/NEW/" in c for c in calls), "must re-resolve the newest socket after 5 failures")
        self.assertLessEqual(len(calls), 15, "no fork storm: bounded attempts, then polling fallback")
        sleeps = [float(x) for x in self.log("sleep.log").split()]
        backoff = [x for x in sleeps if x in (1, 2, 4, 8, 16, 30)]
        self.assertEqual(backoff[:4], [1, 2, 4, 8], sleeps)
        self.assertIsNone(p.poll())
        # polling fallback ends cleanly once the wallpaper changes
        self.sup_state.write_text("/v/other.mp4\n")
        self.assertTrue(wait_for(lambda: p.poll() is not None, 10))

    def test_late_supervisor_of_older_pick_never_overwrites_pidfile(self):
        # A's supervisor starts after B was picked; wallsup.pid must keep pointing at B's supervisor
        b = self.start_player(own=True)  # stands in for B's supervisor group; wallsup.pid == b.pid
        (self.run_dir / "macshell-mpv-DP-1.sup.pid").write_text("12345\n")
        state = self.home / "wallpaper-video"
        state.write_text("/v/b.mp4\n")
        r = subprocess.run(["sh", str(SUPERVISOR), "/v/a.mp4", "/v/play.mp4", str(state), "opts",
                            str(self.cache / "wallsup.pid"), str(self.run_dir), str(self.logs / "sup.log"), "DP-1"],
                           env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.cache / "wallsup.pid").read_text().strip(), str(b.pid))
        self.assertEqual((self.run_dir / "macshell-mpv-DP-1.sup.pid").read_text().strip(), "12345")
        self.assertNotIn("DP-1", self.log("mpvpaper.log"), "A's late supervisor must not spawn a player")

    def lock_busy(self):
        return subprocess.run(["flock", "-n", str(self.run_dir / "macshell-setwall.lock"), "true"],
                              capture_output=True).returncode != 0

    def waits_on_lock(self, pid):
        try:
            return os.readlink(f"/proc/{pid}/fd/9") == str(self.run_dir / "macshell-setwall.lock") and self.lock_busy()
        except OSError:
            return False

    def test_supervisor_registration_waits_for_lock_then_rechecks_state(self):
        b = self.start_player(own=True)
        state = self.home / "wallpaper-video"
        state.write_text("/v/a.mp4\n")
        holder = subprocess.Popen(["flock", str(self.run_dir / "macshell-setwall.lock"), "/bin/sleep", "30"],
                                  env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  start_new_session=True)
        self.procs.append(holder)
        self.assertTrue(wait_for(self.lock_busy, 5), "the flock holder never took the setwall lock")
        p = subprocess.Popen(["sh", str(SUPERVISOR), "/v/a.mp4", "/v/play.mp4", str(state), "opts",
                              str(self.cache / "wallsup.pid"), str(self.run_dir), str(self.logs / "sup.log"), "DP-1"],
                             env=self.env, start_new_session=True, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        self.procs.append(p)
        self.assertTrue(wait_for(lambda: self.waits_on_lock(p.pid), 10),
                        "supervisor never blocked on the setwall lock")
        self.assertIsNone(p.poll(), "supervisor must wait for the setwall lock")
        self.assertEqual((self.cache / "wallsup.pid").read_text().strip(), str(b.pid))
        state.write_text("/v/b.mp4\n")  # B was picked while A's supervisor waited
        os.killpg(holder.pid, signal.SIGKILL)  # flock's sleep child holds the lock too
        self.assertTrue(wait_for(lambda: p.poll() is not None, 10))
        self.assertEqual((self.cache / "wallsup.pid").read_text().strip(), str(b.pid))
        self.assertNotIn("DP-1", self.log("mpvpaper.log"))

    def test_supervisor_players_do_not_inherit_the_lock(self):
        self.run_supervisor()
        self.assertTrue(wait_for(lambda: len(self.player_pids()) >= 1))
        self.assertEqual((self.cache / "wallsup.pid").read_text().strip(), str(self.procs[-1].pid))
        r = subprocess.run(["flock", "-n", str(self.run_dir / "macshell-setwall.lock"), "true"])
        self.assertEqual(r.returncode, 0, "lock must be free while supervisor and player run")

    def test_paused_marker_is_read_without_forking_cat(self):
        src = SUPERVISOR.read_text()
        self.assertNotIn('$(cat "$run/macshell-mpv-$out.paused"', src)
        self.assertIn('IFS= read -r paused < "$run/macshell-mpv-$out.paused"', src)

    def test_tmp_event_socket_fallback_requires_own_uid(self):
        src = SUPERVISOR.read_text()
        self.assertIn('[ "$d" = "/tmp" ] && [ "$(stat -c \'%u\' -- "$_s" 2>/dev/null)" != "$_uid" ]', src)

    def test_wallsup_log_is_trimmed_atomically_above_64k(self):
        src = SUPERVISOR.read_text()
        self.assertIn("-gt 65536", src)
        self.assertIn("tail -n 200", src)
        self.assertIn('mv -f "$_lt" "$log"', src)
        log = self.logs / "sup.log"
        log.write_text("old line\n" * 10000)
        self.run_supervisor()
        seen = set()
        for _ in range(5):
            self.assertTrue(wait_for(lambda: any(p not in seen for p in self.player_pids()), 10),
                            "player was not respawned")
            pid = next(p for p in self.player_pids() if p not in seen)
            seen.add(pid)
            os.kill(pid, signal.SIGKILL)
        self.assertTrue(wait_for(lambda: (self.run_dir / "macshell-mpv-DP-1.gaveup").exists(), 15))
        lines = log.read_text().splitlines()
        self.assertLessEqual(len(lines), 200, f"log must be rotated to <=200 lines, got {len(lines)}")
        self.assertIn("give-up DP-1", lines[-1])

    def test_state_ok_is_fork_free(self):
        src = SUPERVISOR.read_text()
        self.assertNotIn('$(cat "$state"', src)
        line = next(l for l in src.splitlines() if l.startswith("state_ok()"))
        script = self.tmp / "so.sh"
        script.write_text(f'state="$1"; src="$2"\n{line}\nstate_ok && echo yes || echo no\n')
        self.fake("cat", f'#!/bin/sh\necho cat >> "{self.logs}/cat.log"\n')
        st = self.tmp / "st"
        st.write_text("/v/a.mp4\n")
        e = dict(self.env)
        r = subprocess.run(["sh", str(script), str(st), "/v/a.mp4"], env=e, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "yes", r.stderr)
        r = subprocess.run(["sh", str(script), str(st), "/v/b.mp4"], env=e, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "no")
        r = subprocess.run(["sh", str(script), str(self.tmp / "missing"), "/v/a.mp4"], env=e, capture_output=True,
                           text=True)
        self.assertEqual(r.stdout.strip(), "no")
        self.assertEqual(r.stderr, "")
        self.assertEqual(self.log("cat.log"), "", "state_ok must not fork cat")


class SetwallTests(Env):
    def test_key_of_single_stat_and_same_key_as_before(self):
        src = SETWALL.read_text()
        start = next(l for l in src.splitlines() if l.startswith("key_of()"))
        f = self.tmp / "clip.mp4"
        f.write_text("x" * 123)
        script = self.tmp / "ko.sh"
        script.write_text(f'{start}\nkey_of "$1"\n')
        self.fake("stat", f'#!/bin/sh\necho stat >> "{self.logs}/stat.log"\nexec /usr/bin/stat "$@"\n')
        r = subprocess.run(["sh", str(script), str(f)], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.log("stat.log").count("stat"), 1)
        st = os.stat(f)
        old = subprocess.run(["md5sum"], input=f"{f}:{int(st.st_mtime)}:{st.st_size}:{st.st_ino}",
                             capture_output=True, text=True).stdout[:16]
        self.assertEqual(r.stdout.strip(), old)

    def test_overlapping_a_then_b_leaves_b_active(self):
        for n in ("a.mp4", "b.mp4"):
            (self.home / n).write_text(n)
        env = {"PATH": self.env["PATH"]}
        env.update({k: v for k, v in self.env.items() if k != "PATH"})
        env["PATH"] = f"{self.bin}:/usr/bin:/bin"
        # keep the real sleep for setwall (awww_ready / stop_video) but fast
        a = subprocess.run(["sh", str(SETWALL), str(self.home / "a.mp4")], env=env, capture_output=True, text=True,
                           timeout=30)
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertTrue(wait_for(lambda: (self.logs / "a-started").exists(), 10),
                        "A's slow build never reached the gate")
        b = subprocess.run(["sh", str(SETWALL), str(self.home / "b.mp4")], env=env, capture_output=True, text=True,
                           timeout=30)
        self.assertEqual(b.returncode, 0, b.stderr)
        state = self.home / ".config" / "macshell" / "wallpaper-video"
        self.assertEqual(state.read_text().strip(), str(self.home / "b.mp4"))

        def b_running():
            log = self.log("mpvpaper.log")
            return log.count("\n") >= 1 and (self.cache / "wallsup.pid").exists()

        self.assertTrue(wait_for(b_running, 20), "B's supervisor never started")
        # B's SETWALL call is done: let A's background job finish; after a-done it can no longer spawn a player,
        # because it must re-check the state (already B's) before start_video
        (self.logs / "release-a").write_text("1\n")
        self.assertTrue(wait_for(lambda: (self.logs / "a-done").exists(), 10), "A's slow build never finished")
        play = (self.home / ".config" / "macshell" / "wallpaper-video-play").read_text().strip()
        self.assertTrue(play.endswith(".mp4"))
        g = int((self.cache / "wallsup.pid").read_text())
        players = subprocess.run(["pgrep", "-g", str(g), "-x", "mpvpaper"], capture_output=True, text=True).stdout
        self.assertTrue(players.split(), "B's player must be alive (no dead still frame)")
        # every spawned player ran B's optimized copy, never A's
        for line in self.log("mpvpaper.log").splitlines():
            self.assertIn(play, line)

    def test_preview_glass_and_state_use_atomic_pid_temps(self):
        src = SETWALL.read_text()
        self.assertIn('cache="${XDG_CACHE_HOME:-$HOME/.cache}/macshell"', src)
        self.assertIn('tmp="${t%.jpg}.tmp.$$.jpg"', src)
        self.assertIn('tmp="${w%.webp}.tmp.$$.webp"', src)
        self.assertIn('tmp="$g.part.$$.webp"', src)
        self.assertIn('tmp_state="$state.tmp.$$"', src)
        self.assertIn('mv -f "$tmp_state" "$state"', src)
        self.assertIn('wall_lock\n    tmp_state="$state.tmp.$$"', src)
        self.assertNotIn('rm -f "$lock"', src, "unlinking the flock file races concurrent encoders")

        xdg_cache = self.tmp / "xdgcache"
        f = self.tmp / "clip.mp4"
        f.write_text("x")
        self.fake("nice", "#!/bin/sh\nshift 2\nexec \"$@\"\n")
        self.fake("ffmpeg", """#!/bin/sh
for a; do last="$a"; done
case "$last" in
    *.jpg) printf 'partial' > "$last"; exit 1 ;;
esac
echo data > "$last"
""")
        r = self.sh(SETWALL, "--prepare", f, env={"XDG_CACHE_HOME": str(xdg_cache)})
        self.assertEqual(r.returncode, 0, r.stderr)
        thumbs = list((xdg_cache / "macshell" / "thumbs").iterdir())
        self.assertTrue(any(p.suffix == ".webp" for p in thumbs), thumbs)
        self.assertFalse(any(p.suffix == ".jpg" for p in thumbs), "failed preview must not publish a partial jpg")
        self.assertFalse(any(".tmp." in p.name for p in thumbs), "no temp files may be left behind")
        self.assertEqual([p for p in self.cache.rglob("*") if p.is_file()], [],
                         "cache must live under XDG_CACHE_HOME, not $HOME/.cache")

    def test_flock_guards_critical_section(self):
        src = SETWALL.read_text()
        self.assertIn("macshell-setwall.lock", src)
        self.assertIn("flock 9", src)
        self.assertIn('9>&-', src)


class StaticTests(unittest.TestCase):
    def test_syntax_and_shellcheck(self):
        files = [str(p) for p in (GAMING, WALLPAUSE, SUPERVISOR, SETWALL)]
        for f in files:
            r = subprocess.run(["bash", "-n", f], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(["sh", "-n", f], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        if shutil.which("shellcheck"):
            r = subprocess.run(["shellcheck", "-S", "warning", *files], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_no_blind_pkill_of_mpvpaper(self):
        for f in (GAMING, WALLPAUSE):
            self.assertNotRegex(f.read_text(), r"pkill\s+-(STOP|CONT)\s+-x\s+mpvpaper")


if __name__ == "__main__":
    unittest.main()
