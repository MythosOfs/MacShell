"""contrib/quickshell-capture-fix: build selection in manage and the launcher's fallback to the packaged qs."""
import math
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest

from strict_timing import STRICT_TIMING


ROOT = Path(__file__).resolve().parents[1]
MANAGE = ROOT / "contrib" / "quickshell-capture-fix" / "manage"


def stub(directory, name, body):
    p = directory / name
    p.write_text("#!/bin/bash\n" + body + "\n")
    p.chmod(0o755)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.home = self.dir / "home"
        self.bin = self.dir / "bin"
        self.bin.mkdir(parents=True)
        self.home.mkdir()


class ManageTest(Base):
    def setUp(self):
        super().setUp()
        tool = self.dir / "tool"
        tool.mkdir()
        (tool / "manage").write_bytes(MANAGE.read_bytes())
        (tool / "manage").chmod(0o755)
        (tool / "quickshell-capture-fix.patch").write_text("patch\n")
        self.manage = tool / "manage"
        stub(self.bin, "pacman", 'shift; for p; do [ "$p" = quickshell ] && echo "quickshell 0.3.2-1" || echo "$p ${SIM_QT:-6.12.1}-1"; done')
        self.calls = self.dir / "calls"
        # no git at all for SIM_GIT=none, no network for SIM_GIT=offline; git apply fails for SIM_FAIL=patch
        stub(self.bin, "git", f'echo "git $1" >> "{self.calls}"; [ "${{SIM_GIT:-}}" = none ] && exit 127\n'
             'case "$1" in clone) [ "${SIM_GIT:-}" = offline ] && exit 128; mkdir -p "${@: -1}"; echo src > "${@: -1}/CMakeLists.txt";;\n'
             '-C) case "$3" in apply) [ "${SIM_FAIL:-}" = patch ] && exit 1;; archive) tar -czf "$6" -C "$2" .;; esac;; esac; exit 0')
        # "cmake --build" fails for SIM_FAIL=build, else leaves a binary that reports its version
        stub(self.bin, "cmake", f'[ "$1" = --build ] || exit 0; echo build >> "{self.calls}"; [ "${{SIM_FAIL:-}}" = build ] && exit 1\n'
             'mkdir -p "$2/src"; printf "#!/bin/sh\\necho built\\n" > "$2/src/quickshell"; chmod +x "$2/src/quickshell"')
        # packaged qs: --private-check-compat fails when it was built for another Qt (SIM_STOCK_QT=old)
        stub(self.bin, "quickshell", '[ "$1" = --private-check-compat ] && [ "${SIM_STOCK_QT:-}" = old ] && exit 1; exit 0')
        stub(self.bin, "install", 'shift 3; cp "$1" "$2"; chmod 755 "$2"')  # install -s -m 755 SRC DST, no strip

    def run_manage(self, cmd, **env):
        e = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", **env}
        return subprocess.run([str(self.manage), cmd], env=e, capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180)

    def selected(self, **env):
        r = self.run_manage("select", **env)
        return r.stdout.strip() if r.returncode == 0 else None

    def state(self):
        return self.home / ".local/state/quickshell-capture-fix"

    def test_refresh_publishes_patched_build(self):
        self.assertIsNone(self.selected())
        r = self.run_manage("refresh", XDG_STATE_HOME=str(self.dir / "elsewhere"))
        self.assertEqual(r.returncode, 0, r.stderr)
        qs = self.selected()
        self.assertTrue(qs and qs.startswith(str(self.state())) and os.access(qs, os.X_OK))
        self.assertFalse((Path(qs).parent.parent / "unpatched").exists())
        self.assertEqual([p.name for p in self.state().glob("job.*")], [])

    def test_qt_update_replaces_and_prunes_old_build(self):
        self.run_manage("refresh")
        old = self.selected()
        self.assertIsNone(self.selected(SIM_QT="6.13.0"))
        self.assertEqual(self.run_manage("refresh", SIM_QT="6.13.0").returncode, 0)
        new = self.selected(SIM_QT="6.13.0")
        self.assertTrue(new and new != old)
        self.assertFalse(Path(old).exists())

    def test_failed_patch_with_matching_stock_keeps_stock(self):
        r = self.run_manage("refresh", SIM_FAIL="patch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("keeps using", r.stderr)
        self.assertIsNone(self.selected())

    def test_failed_patch_with_stock_for_other_qt_builds_unpatched(self):
        r = self.run_manage("refresh", SIM_FAIL="patch", SIM_STOCK_QT="old")
        self.assertEqual(r.returncode, 0, r.stderr)
        qs = self.selected()
        self.assertTrue(qs)
        self.assertTrue((Path(qs).parent.parent / "unpatched").exists())

    def test_failed_build_with_stock_for_other_qt_reports_recovery(self):
        r = self.run_manage("refresh", SIM_FAIL="build", SIM_STOCK_QT="old")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("downgrade Qt", r.stderr)
        self.assertIsNone(self.selected())
        self.assertEqual([p.name for p in self.state().glob("job.*")], [])

    def calls_of(self, what):
        return self.calls.read_text().splitlines().count(what) if self.calls.exists() else 0

    def test_qt_update_offline_builds_from_local_copy(self):
        self.assertEqual(self.run_manage("refresh").returncode, 0)
        r = self.run_manage("refresh", SIM_QT="6.13.0", SIM_GIT="offline")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls_of("git clone"), 1)
        self.assertTrue(self.selected(SIM_QT="6.13.0"))

    def test_qt_update_without_git_and_stock_for_other_qt_builds_unpatched(self):
        self.assertEqual(self.run_manage("refresh").returncode, 0)
        r = self.run_manage("refresh", SIM_QT="6.13.0", SIM_GIT="none", SIM_STOCK_QT="old")
        self.assertEqual(r.returncode, 0, r.stderr)
        qs = self.selected(SIM_QT="6.13.0")
        self.assertTrue(qs and (Path(qs).parent.parent / "unpatched").exists())

    def test_offline_without_local_copy_fails_cleanly(self):
        r = self.run_manage("refresh", SIM_GIT="offline")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no local copy", r.stderr)
        self.assertIsNone(self.selected())
        self.assertEqual([p.name for p in self.state().iterdir() if p.name.startswith(("job.", "quickshell-"))], [])

    def test_recover_replaces_patched_build_with_plain_one(self):
        self.assertEqual(self.run_manage("refresh").returncode, 0)
        r = self.run_manage("recover", SIM_GIT="none")
        self.assertEqual(r.returncode, 0, r.stderr)
        qs = r.stdout.strip()
        self.assertEqual(qs, self.selected())
        self.assertTrue((Path(qs).parent.parent / "unpatched").exists())
        builds = self.calls_of("build")
        again = self.run_manage("recover", SIM_GIT="none")
        self.assertEqual((again.returncode, again.stdout.strip(), self.calls_of("build")), (0, qs, builds))


class Launcher:
    """The start script install.sh writes, in its own home with stub tools. hyprctl: "ok" answers with the layers stub
    qs mapped, "flaky" fails the first query after each qs start, "down" always fails, "once" answers (no layers) the
    first query after each qs start and then fails, "foreign" lists a macbar of pid 1, "slow<s>" answers after <s> s,
    "reused" is "ok" while `kill -0` always succeeds (the dead qs's pid number taken by another process), "late" is "ok"
    but a reply that lists a layer arrives .83 s into a wall-clock second, "subtick" the same .008 s into a centisecond of
    CLOCK_BOOTTIME (/proc/uptime). With "down" the launcher starts .7 s into a wall-clock second."""

    def __init__(self, d, ipc="ok", virtual_clock=False):
        self.dir, self.home, self.bin, self.ipc = d, d / "home", d / "bin", ipc
        self.virtual_clock = virtual_clock or (ipc == "subtick")
        self.bin.mkdir(parents=True)
        text = (ROOT / "install.sh").read_text()
        body = re.search(r"<<'START'\n(.*?)\nSTART\n", text, re.S).group(1)
        self.uptime = d / "uptime"
        if self.virtual_clock:
            self.uptime.write_text("1000.70 0.00\n" if ipc == "down" else "1000.08 0.00\n")
            assert "< /proc/uptime" in body, "macshell-start missing '< /proc/uptime' read"
            body = body.replace("< /proc/uptime", f'< "{self.uptime}"', 1)
            poll_old = 'grep -qx ipc "$seen" || echo ipc >> "$seen"\n        fi\n        sleep 1\n      done ) &'
            poll_new = 'grep -qx ipc "$seen" || echo ipc >> "$seen"\n        fi\n        sleep 0.02\n      done ) &'
            assert poll_old in body
            body = body.replace(poll_old, poll_new, 1)
            retry_old = "        exit 1\n    fi\n    sleep 1\ndone"
            retry_new = "        exit 1\n    fi\n    sleep 0.02\ndone"
            assert retry_old in body
            body = body.replace(retry_old, retry_new, 1)
        self.launcher = d / "macshell-start"
        self.launcher.write_text(body + "\n")
        local_bin = self.home / ".local/bin"  # the launcher puts this first in PATH
        local_bin.mkdir(parents=True)
        self.bump_tool = local_bin / "uptime-bump"
        if self.virtual_clock:
            stub(local_bin, "uptime-bump",
                 'p=$1; ticks=$2; read -r _u _ < "$p" || exit 1\n'
                 '_t=$(( ${_u%.*} * 100 + 1${_u#*.} - 100 + ticks ))\n'
                 'printf "%d.%02d 0.00\\n" $((_t / 100)) $((_t % 100)) > "$p.tmp.$$" && mv "$p.tmp.$$" "$p"')
        self.calls = d / "calls"
        # packaged qs: SIM_STOCK=old was built for another Qt and does not start
        stub(local_bin, "qs", f'[ "$1" = --private-check-compat ] && {{ [ "${{SIM_STOCK:-}}" = old ] && exit 1; exit 0; }}\n'
             f'echo "stock $*" >> "{self.calls}"; [ "${{SIM_STOCK:-}}" = old ] && exit 1; exit 0')
        for name in ("dbus-update-activation-environment", "notify-send", "macshell-greeter-sync", "awww-daemon"):
            stub(local_bin, name, "exit 0")
        self.layers, self.fail_next = d / "layers", d / "fail-next"
        stub(local_bin, "hyprctl", {"ok": f'cat "{self.layers}" 2>/dev/null; exit 0',
                                    "flaky": f'if [ -e "{self.fail_next}" ]; then rm "{self.fail_next}"; exit 1; fi\n'
                                             f'cat "{self.layers}" 2>/dev/null; exit 0',
                                    "down": 'echo "HYPRLAND_INSTANCE_SIGNATURE not set!"; exit 1',
                                    "once": f'if [ -e "{self.fail_next}" ]; then rm "{self.fail_next}"; exit 0; fi; exit 1',
                                    "foreign": 'echo "Layer 1: xywh: 0 0 1 1, namespace: macbar, pid: 1"',
                                    "reused": f'cat "{self.layers}" 2>/dev/null; exit 0',
                                    "late": f'[ -s "{self.layers}" ] && python3 -c "{ALIGN % ALIGN_LATE}"; cat "{self.layers}" 2>/dev/null; exit 0',
                                    "subtick": f'cat "{self.layers}" 2>/dev/null; exit 0',
                                    }.get(ipc) or f'sleep {ipc[4:]}; cat "{self.layers}" 2>/dev/null; exit 0')
        self.env_extra = 'kill() { if [ "$1" = -0 ]; then return 0; fi; command kill "$@"; }\n' if ipc == "reused" else \
            f'python3 -c "{ALIGN % ALIGN_START}"\n' if (ipc == "down" and not self.virtual_clock) else ""
        # passes --version, fails to start a shell
        stub(self.bin, "qs-broken", f'[ "$1" = --version ] && {{ echo "Quickshell 0.3.2"; exit 0; }}; echo "broken $*" >> "{self.calls}"; exit 1')
        (self.home / ".config/macshell").mkdir(parents=True)
        self.rt = d / "rt"
        self.rt.mkdir()
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(str(self.rt / "wayland-9"))

    def candidate(self, layer, seq):
        """qs-cand: maps its menu bar layer `layer` s after it starts (None: never), then per start n does seq[n-1]:
        e = exit 1 2 s after that point, l = exit 1 after 9 s, h = exit 1 after 12 s, b / a = exit 1 4.55 / 5.45 s after
        the launcher noted the layer (no layer: after the start), s / t = advance MACSHELL_UPTIME by 500 / 501 ticks
        after the launcher noted the layer and exit 1, c or past the end = exit 0."""
        count = self.dir / "count"
        seen = f"{self.home}/.local/state/macshell/.seen-CapFixTest"
        noted = "" if layer is None else \
            f'while ! grep -q "^up " "{seen}"; do sleep .01; done; '

        if self.virtual_clock and self.ipc != "subtick":
            # Virtualize /proc/uptime for e/l/h/b/a and layer-delay ticks so multi-attempt readiness rows do not burn
            # seconds of wall-clock sleeps while still exercising every watcher poll, ipc/up state and 501-tick check.
            bump = lambda ticks: f'"{self.bump_tool}" "{self.uptime}" {ticks}'
            wait_ipc = f'while ! grep -qx ipc "{seen}"; do sleep .01; done'
            layer_line = f'echo "Layer 1: xywh: 0 0 1 1, namespace: macbar, pid: $$" >> "{self.layers}"'
            sync = self.dir / "layer-sync"
            if self.ipc.startswith("slow"):
                delta = int(round((float(self.ipc[4:]) - layer) * 100))
                stub(self.home / ".local/bin", "hyprctl",
                     f'if [ -e "{sync}" ]; then rm -f "{sync}"; '
                     f'"{self.bump_tool}" "{self.uptime}" {delta}; fi; '
                     f'cat "{self.layers}" 2>/dev/null; exit 0')
            if layer is None:
                if self.ipc in ("ok", "flaky", "foreign"):
                    pre_layer = f"sleep .05; {wait_ipc}\n"
                elif self.ipc == "once":
                    pre_layer = f"sleep .05; {wait_ipc}; sleep .2\n"
                else:
                    pre_layer = "sleep .15\n"
            elif layer == 0:
                pre_layer = (
                    f'sleep .05; {layer_line}\n'
                    f'while ! grep -q "^up " "{seen}"; do sleep .01; done\n'
                )
            else:
                sync_part = f': > "{sync}"\n' if self.ipc.startswith("slow") else ""
                pre_layer = (
                    f'sleep .05; {wait_ipc}; {bump(int(round(layer * 100)))}\n'
                    f'{layer_line}\n{sync_part}'
                    f'while ! grep -q "^up " "{seen}"; do sleep .01; done\n'
                )
            stub(self.bin, "qs-cand", f'n=$(($(cat "{count}" 2>/dev/null || echo 0) + 1)); echo $n > "{count}"\n'
                 f': > "{self.fail_next}"; echo cand >> "{self.calls}"\n'
                 + pre_layer
                 + f'case "$(printf %s "{seq}" | cut -c$n)" in e) {bump(200)};; l) {bump(900)};; h) {bump(1200)};; b) {bump(455)};; a) {bump(545)};; *) exit 0;; esac; exit 1')
            return self.bin / "qs-cand"

        stub(self.bin, "qs-cand", f'n=$(($(cat "{count}" 2>/dev/null || echo 0) + 1)); echo $n > "{count}"\n'
             f': > "{self.fail_next}"; echo cand >> "{self.calls}"\n'
             + ("" if layer is None else
                f'sleep {layer}; echo "Layer 1: xywh: 0 0 1 1, namespace: macbar, pid: $$" >> "{self.layers}"\n')
             + f'case "$(printf %s "{seq}" | cut -c$n)" in e) sleep 2;; l) sleep 9;; h) sleep 12;; b) {noted}sleep 4.55;; a) {noted}sleep 5.45;; s) {noted}python3 -B -c "{ADVANCE}" "{self.uptime}" "$(sed -n "s/^up //p" "{seen}")" 500;; t) {noted}python3 -B -c "{ADVANCE}" "{self.uptime}" "$(sed -n "s/^up //p" "{seen}")" 501;; *) exit 0;; esac; exit 1')
        return self.bin / "qs-cand"

    def launch(self, env_file, **env):
        (self.home / ".config/macshell/env").write_text(env_file + self.env_extra)
        e = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": str(self.rt),
             "WAYLAND_DISPLAY": "wayland-9", "XDG_CONFIG_HOME": str(self.home / ".config"),
             "XDG_STATE_HOME": str(self.home / ".local/state"), "XDG_CACHE_HOME": str(self.home / ".cache"),
             "HYPRLAND_INSTANCE_SIGNATURE": "test", **env}
        try:
            r = subprocess.run(["sh", str(self.launcher), "CapFixTest"], env=e, capture_output=True, text=True, timeout=120 if STRICT_TIMING else 360)
        finally:
            self.sock.close()
        return r.returncode, r.stderr, self.calls.read_text().splitlines()


C, S = "cand", "stock --no-detailed-logs -c CapFixTest"
ALIGN_LATE = 0.83 if STRICT_TIMING else 0.75
ALIGN_START = 0.7 if STRICT_TIMING else 0.62
ALIGN = "import time; time.sleep((%s - time.time()) %% 1)"  # wait until that fraction of a wall-clock second
ADVANCE = ("import os, sys; p, u, d = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]); "
           "t = p + '.tmp'; open(t, 'w').write(f'{(u + d) / 100:.2f} 0.00\\n'); os.replace(t, p)")
# Readiness matrix (hyprctl, layer after s, per start, expected qs starts). A start counts as failed unless a layer of
# its pid was up for 5 s; only while hyprctl never answered do 5 s alive count instead (then the layer is invisible).
# e71eb6c fails the "flaky" rows marked *: one failed query there gave time-only readiness.
MATRIX = [(ipc, layer, seq, exp) for ipc in ("ok", "flaky") for layer, seq, exp in [
    (None, "ee",   [C, C, S]),        # no layer, exit 1 after 2 s
    (None, "ll",   [C, C, S]),        # no layer, exit 1 after 9 s (round 2: slow failure)     * flaky
    (None, "c",    [C]),              # clean exit
    (None, "ehee", [C, C, S]),        # no layer, a 12 s run between does not reset            * flaky
    (0,    "ee",   [C, C, S]),        # layer at once, exit 1 2 s later (round 3: flash)
    (0,    "llc",  [C, C, C]),        # layer at once, exit 1 9 s later: started, restarted as it is
    (0,    "c",    [C]),
    (0,    "ehee", [C, C, C, C, S]),  # a 12 s session with layer resets the count
    (5,    "ee",   [C, C, S]),        # layer after 5 s, exit 1 2 s later                      * flaky
    (5,    "llc",  [C, C, C]),
    (5,    "c",    [C]),
    (5,    "ehee", [C, C, C, C, S]),
]] + [
    ("down", None, "ee",   [C, C, S]),        # no Hyprland IPC: exit 1 after 2 s counts
    ("down", None, "llc",  [C, C, C]),        # 9 s alive counts as started
    ("down", None, "c",    [C]),
    ("down", None, "ehee", [C, C, C, C, S]),
    # round 5 (review R4); df8f07c fails the rows marked *
    ("once",    None, "ll", [C, C, S]),  # hyprctl answered once, then down: no time-only readiness
    ("foreign", None, "ll", [C, C, S]),  # macbar of another pid does not count
    ("reused",  0,    "ee", [C, C, S]),  # qs exits 2 s after its layer, its pid number lives on        *
    ("slow4.3", 4,    "ee", [C, C, S]),  # the reply listing the layer arrives late, qs died meanwhile  *
    ("slow5",   5,    "ee", [C, C, S]),                                                               # *
    # round 6 (review R5): 5 s measured in whole seconds credited 4.55 s; 8cf3462 fails the rows marked *
    ("late", 0,    "bb",  [C, C, S]),  # exit 4.55 s after a reply late in the second              *
    ("late", 0,    "aac", [C, C, C]),  # 5.45 s: started
    # round 7 (review R6): 500 truncated centiseconds can be just under 5 s; a7e1fbd fails the row marked *
    ("subtick", 0, "ss",  [C, C, S]),  # exit at exact tick +500 after noted reply (not ready)    *
    ("subtick", 0, "ttc", [C, C, C]),  # exit at exact tick +501 after noted reply (ready)
    ("down", None, "bb",  [C, C, S]),  # no IPC, exit 4.55 s after a start late in the second      *
    ("down", None, "aac", [C, C, C]),
]


class LauncherTest(unittest.TestCase):
    """The start script install.sh writes: a custom qs that fails at start falls back to the packaged qs."""

    def fixture(self, ipc="ok", virtual_clock=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Launcher(Path(tmp.name), ipc, virtual_clock=virtual_clock)

    def test_falls_back_to_packaged_qs(self):
        fx = self.fixture(virtual_clock=True)
        rc, err, calls = fx.launch(f"MACSHELL_QS={fx.bin}/qs-broken\n")
        self.assertEqual((rc, calls), (0, ["broken --no-detailed-logs -c CapFixTest", "broken --no-detailed-logs -c CapFixTest", S]), err)
        log = (fx.home / ".local/state/macshell/CapFixTest.log").read_text()
        self.assertIn("qs-broken keeps failing, using the packaged qs", log)

    def test_readiness_matrix(self):
        def run(row):
            ipc, layer, seq, _exp = row
            # Uptime is virtualized for every row (bumps use the real 501-tick rule; late replies still align
            # to the wall-clock second, subtick still advances by exact centiseconds).
            fx = self.fixture(ipc, virtual_clock=True)
            return fx.launch(f"MACSHELL_QS={fx.candidate(layer, seq)}\n")
        with ThreadPoolExecutor(len(MATRIX)) as pool:  # the rows mostly sleep
            results = list(pool.map(run, MATRIX))
        for row, (rc, err, calls) in zip(MATRIX, results):
            with self.subTest(ipc=row[0], layer=row[1], seq=row[2]):
                self.assertEqual((rc, calls), (0, row[3]), err)

    def test_rebuilds_when_packaged_qs_is_for_other_qt(self):
        fx = self.fixture(virtual_clock=True)
        stub(fx.bin, "qs-good", f'echo "good $*" >> "{fx.calls}"; exit 0')
        stub(fx.bin, "manage", f'echo "manage $*" >> "{fx.calls}"; [ "$1" = recover ] && echo "{fx.bin}/qs-good"')
        rc, err, calls = fx.launch(f"MACSHELL_QS_MANAGE={fx.bin}/manage\nMACSHELL_QS={fx.bin}/qs-broken\n", SIM_STOCK="old")
        self.assertEqual((rc, calls), (0, ["broken --no-detailed-logs -c CapFixTest", "broken --no-detailed-logs -c CapFixTest", S, S,
                                           "manage recover", "good --no-detailed-logs -c CapFixTest"]), err)


class LauncherReadinessModelTest(unittest.TestCase):
    """Exhaustive model of the 5 s readiness decision, independent of wall-clock phase.

    Three commits fixed the same class: 8cf3462 (whole seconds, counted 4.55 s as started),
    a7e1fbd (centiseconds, but 500 ticks = a tick short), 16312c8 (501 ticks). The invariant is:
    the decision depends only on the true elapsed time, never on the fractional alignment of a
    second, and it is conservative at the 5 s boundary. Reads the real threshold and cs() from
    install.sh so a silent change here is caught.
    """

    CS_MARKER = "read -r u _ < /proc/uptime; echo $(( ${u%.*} * 100 + 1${u#*.} - 100 ))"
    THRESH_RE = re.compile(r"-ge (\d+) \] && started=1")

    def _threshold(self):
        body = re.search(r"<<'START'\n(.*?)\nSTART\n", (ROOT / "install.sh").read_text(), re.S).group(1)
        self.assertIn(self.CS_MARKER, body, "install.sh cs() changed; re-check the model")
        m = self.THRESH_RE.search(body)
        self.assertIsNotNone(m, "install.sh readiness threshold (>= N ticks) not found")
        return int(m.group(1))

    @staticmethod
    def _cs(t):
        # mirrors cs(): floor(t*100) with the same decimal hygiene as the shell arithmetic
        return math.floor(round(t * 100, 6))

    def _decide(self, threshold, t_up, t_end):
        return (self._cs(t_end) - self._cs(t_up)) >= threshold

    def _verdicts_across_phases(self, threshold, delta, n=1000):
        # sweep the fractional start phase across one centisecond at sub-centisecond resolution, so an
        # off-by-one-tick threshold (500) is caught: at delta just under 5 s, two independent truncations
        # can make 500 ticks look reached while 501 cannot.
        return {self._decide(threshold, 1000 + k * 0.001 / n, 1000 + k * 0.001 / n + delta) for k in range(n)}

    def test_threshold_is_501_centiseconds(self):
        self.assertEqual(self._threshold(), 501)

    def test_decision_is_phase_independent_and_conservative(self):
        thr = self._threshold()
        # truly up longer than 5 s: started, regardless of phase
        for delta in (5.01, 5.10, 5.99, 9.0):
            self.assertEqual(self._verdicts_across_phases(thr, delta), {True}, f"delta {delta} must always be started")
        # truly up shorter than 5 s: never started, regardless of phase. 4.9999 is the tick-truncation
        # case the 501 fix exists for: with 500, some phases report "started" here (miscrediting < 5 s).
        for delta in (4.0, 4.55, 4.90, 4.99, 4.999, 4.9999):
            self.assertEqual(self._verdicts_across_phases(thr, delta), {False}, f"delta {delta} must never be started")
        # exactly 5.00 s is at the boundary: the model may say started or not, but must be phase-consistent
        self.assertEqual(len(self._verdicts_across_phases(thr, 5.00)), 1, "5.00 s verdict depends on phase")


SOURCES = sorted((Path.home() / ".local/state/quickshell-capture-fix").glob("quickshell-*.tar.gz"))


@unittest.skipUnless(SOURCES and shutil.which("git"), "needs the Quickshell source manage refresh keeps")
class PatchApplies(unittest.TestCase):
    """The hand-maintained patch still applies to the source manage builds from (a broken hunk means the stock qs).
    manage keeps only the installed version's source; every kept one is checked, so a second one is never skipped."""
    def test_patch_applies_to_kept_source(self):
        for src in SOURCES:
            with self.subTest(src.name), tempfile.TemporaryDirectory() as d:
                subprocess.run(["tar", "-xzf", str(src), "-C", d], check=True)
                subprocess.run(["git", "-C", d, "init", "-q"], check=True)
                r = subprocess.run(["git", "-C", d, "apply", "--check", str(MANAGE.parent / "quickshell-capture-fix.patch")],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)


def selected_qs():
    """The qs MacShell runs: RX_QS, else the capture-fix build the installed manage selects."""
    if os.environ.get("RX_QS"):
        return os.environ["RX_QS"]
    m = Path.home() / ".local/share/quickshell-capture-fix/manage"
    r = subprocess.run([str(m), "select"], capture_output=True, text=True) if m.exists() else None
    return r.stdout.strip() if r and r.returncode == 0 else None


@unittest.skipUnless(os.environ.get("MACSHELL_E2E") == "1", "set MACSHELL_E2E=1 to run the compositor test")
@unittest.skipUnless(shutil.which("gpu-job"), "needs gpu-job")
class ReloadExitE2E(unittest.TestCase):
    """tests/e2e/reload-exit.sh: `qs kill` right after a live reload ends the shell without a crash, also when a second
    kill arrives during the first one's teardown."""
    def test_kill_right_after_reload(self):
        qs = selected_qs()
        if not qs:
            self.skipTest("no capture-fix build selected and RX_QS unset")
        for kills in ("1", "2"):
            with self.subTest(kills=kills):
                r = subprocess.run(["gpu-job", "--shared", str(ROOT / "tests/e2e/reload-exit.sh")],
                                   env={**os.environ, "RX_QS": qs, "RX_KILLS": kills},
                                   capture_output=True, text=True, timeout=900 if STRICT_TIMING else 1800)
                if r.returncode == 77:
                    self.skipTest(r.stdout.strip())
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


@unittest.skipUnless(os.environ.get("MACSHELL_E2E") == "1", "set MACSHELL_E2E=1 to run the compositor test")
@unittest.skipUnless(shutil.which("gpu-job"), "needs gpu-job")
class MemGrowthE2E(unittest.TestCase):
    """tests/e2e/mem-growth.sh: with the start script's MALLOC_CONF the shell keeps no freed memory after 10 reloads."""
    def test_reloads_keep_no_freed_memory(self):
        qs = selected_qs()
        if not qs:
            self.skipTest("no capture-fix build selected and RX_QS unset")
        r = subprocess.run(["gpu-job", "--shared", str(ROOT / "tests/e2e/mem-growth.sh")], env={**os.environ, "MG_QS": qs},
                           capture_output=True, text=True, timeout=1800 if STRICT_TIMING else 3600)
        if r.returncode == 77:
            self.skipTest(r.stdout.strip())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

if __name__ == "__main__":
    unittest.main()
