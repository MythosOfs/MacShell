"""The E2E harness options that decide how long a gate takes: stacks of --only, worker-job registration, baseline drift."""
import argparse
import contextlib
import importlib.util
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("e2e_interactive_hyprland", ROOT / "tests" / "e2e_interactive_hyprland.py")
e2e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2e)


def args(*argv):
    return e2e.build_parser().parse_args(list(argv))


class Shards(unittest.TestCase):
    def test_full_run_and_serial(self):
        self.assertEqual(e2e.plan_shards(set(), False, 0), e2e.SHARDS)
        self.assertEqual(e2e.plan_shards({"S5", "S1"}, True, 0), [["S1", "S5"]])
        self.assertEqual(len(e2e.plan_shards(set(), False, 3)), 1)

    def test_only_uses_the_stacks_of_a_full_run(self):
        self.assertEqual(e2e.plan_shards({"S1", "S5", "S15"}, False, 0), [["S1", "S5"], ["S15"]])
        self.assertEqual(e2e.plan_shards({"S7"}, False, 0), [["S7a"], ["S7b"], ["S7c"]])

    def test_every_picked_scenario_runs_somewhere(self):
        sids = [sid for sid, _, _ in e2e.SCENARIOS]
        for a in sids:
            for b in sids:
                shards = e2e.plan_shards({a, b}, False, 0)
                ran = {u[:-1] if u in e2e.PARTS else u for shard in shards for u in shard}
                self.assertEqual(ran, {a, b}, shards)
                for shard in shards:      # S9 stops the shell; a live-Dock part starts its shell itself
                    self.assertNotIn("S9", shard[:-1])
                    if set(shard) & set(e2e.LIVE_DOCK):
                        self.assertEqual(len(shard), 1, shards)


class LiveSessionProof(unittest.TestCase):
    """What the safety proof counts as the live shell, on a made-up /proc."""
    LIVE = {"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}", "WAYLAND_DISPLAY": "wayland-1"}

    def snapshot(self, *procs):
        with tempfile.TemporaryDirectory() as tmp:
            for pid, start, cmd, env in procs:
                p = Path(tmp) / str(pid)
                p.mkdir()
                (p / "cmdline").write_bytes(b"".join(c.encode() + b"\0" for c in cmd))
                (p / "environ").write_bytes(b"".join(f"{k}={v}".encode() + b"\0" for k, v in env.items()))
                (p / "stat").write_text(f"{pid} (qs) S " + " ".join(["1"] * 18) + f" {start} 0\n")
            live, _, hypr = e2e.live_processes(Path(tmp))
        return {"live_qs": live, "live_hyprland": hypr, "systemd_user_env": [], "x11_unix": {},
                "tmp_entries_ours": [], "cache_entries_ours": []}

    def unchanged(self, pre, post):
        return e2e.compare_safety(self.snapshot(*pre), self.snapshot(*post))["live_qs_unchanged"]

    def test_offscreen_and_private_shells_of_other_jobs_do_not_count(self):
        shell = (100, 5, ["/usr/bin/qs", "-c", "MacShell"], self.LIVE)
        offscreen = (200, 9, ["/usr/bin/qs", "-p", "/tmp/x/shell.qml"],
                     {"XDG_RUNTIME_DIR": self.LIVE["XDG_RUNTIME_DIR"], "QT_QPA_PLATFORM": "offscreen"})
        private = (300, 9, ["qs"], {"XDG_RUNTIME_DIR": "/tmp/private", "WAYLAND_DISPLAY": "wayland-1"})
        self.assertTrue(self.unchanged([shell, offscreen, private], [shell]))
        self.assertTrue(self.unchanged([shell], [shell, offscreen, private]))

    def test_every_change_of_the_live_shell_is_reported(self):
        cmd = ["/usr/bin/qs", "-c", "MacShell"]
        shell = (100, 5, cmd, self.LIVE)
        self.assertFalse(self.unchanged([shell], []), "gone")
        self.assertFalse(self.unchanged([shell], [(101, 8, cmd, self.LIVE)]), "restarted")
        self.assertFalse(self.unchanged([shell], [(100, 8, cmd, self.LIVE)]), "restarted with the same pid")
        for env in (self.LIVE, {}, {"XDG_RUNTIME_DIR": self.LIVE["XDG_RUNTIME_DIR"]},
                    dict(self.LIVE, QT_QPA_PLATFORM="wayland"), dict(self.LIVE, QT_QPA_PLATFORM="offscreen;wayland")):
            self.assertFalse(self.unchanged([shell], [shell, (200, 9, cmd, env)]), f"second shell: {env}")


class ControlCenterCorner(unittest.TestCase):
    """find_cc_bar_x on a painted screen: a Control Center opened by IPC, other popovers opened by clicks."""

    class Screen:
        def __init__(self, osd_until=0.0, foreign=False):
            self.open, self.clicks, self.t0 = None, [], time.monotonic()
            self.osd_until, self.foreign = osd_until, foreign
            self.inp = self

        def osd(self):
            return time.monotonic() - self.t0 < self.osd_until

        def grab(self, region):
            from PIL import Image, ImageDraw
            img = Image.new("RGB", (e2e.SW, e2e.SH), (40, 60, 90))
            d = ImageDraw.Draw(img)
            if self.open:
                d.rectangle({"cc": (2224, 38, 2547, 591), "other": (2172, 38, 2550, 344)}[self.open], fill=(200, 200, 200))
                if self.open == "cc":
                    d.rectangle((2376, 3, 2404, 25), fill=(200, 200, 200))
                if self.osd() or self.foreign and self.open == "cc":
                    d.rectangle((1902, 42, 2158, 109), fill=(200, 200, 200))
            for x in (2305, 2390):
                d.rectangle((x - 5, 8, x + 5, 20), fill=(255, 255, 255))
            x, y, w, h = region
            return img.crop((x, y, x + w, y + h))

        def layers(self):
            bar = {"namespace": "macbar", "x": 0, "y": 0, "w": e2e.SW, "h": 1440 if self.open else 28}
            return [bar] + ([{"namespace": "macosd", "x": 0, "y": 0, "w": e2e.SW, "h": e2e.SH}] if self.osd() else [])

        def layer(self, ns):
            return next((x for x in self.layers() if x["namespace"] == ns), None)

        def menu_open(self):
            return self.open is not None

        def ipc(self, *_):
            self.open = "cc"
            return 0, "", 1.0

        def click(self, x, _y):
            self.clicks.append(x)
            self.open = "cc" if abs(x - 2390) < 12 else "other"

        def key(self, _):
            self.open = None

        def move_neutral(self):
            pass

        def client(self, _):
            return None

        diff = staticmethod(e2e.Ctx.diff)
        wait = e2e.Ctx.wait
        wait_change = e2e.Ctx.wait_change

    def test_an_osd_beside_the_panel_is_waited_for(self):
        screen = self.Screen(osd_until=2.0)
        x, diag = e2e.find_cc_bar_x(screen)
        self.assertAlmostEqual(x or 0, 2390, delta=3, msg=diag)

    def test_no_popover_passes_without_a_measured_control_center(self):
        screen = self.Screen(foreign=True)
        x, diag = e2e.find_cc_bar_x(screen)
        self.assertIsNone(x, diag)
        self.assertEqual(screen.clicks, [])
        self.assertEqual(diag["ipc_ref_changed"][:4], [1902, 38, 2547, 591])


class WorkerJobOptions(unittest.TestCase):
    def options(self, *argv, inside=False):
        a = args(*argv)
        return e2e.worker_job_options(a, e2e.plan_shards(e2e.picked(a), a.serial, a.bench_ui), inside)

    def test_flags(self):
        test = ["--kind", "test", "--cpu-slots", "4"]
        full = ["--kind", "test", "--cpu-slots", "6"]
        shared = ["--gpu", "shared", "--class", "light"]
        self.assertEqual(self.options(), [*test, *shared, "--vram-gib", "5.5"])
        self.assertEqual(self.options("--workers", "1"), [*test, *shared, "--vram-gib", "5.5"])
        self.assertEqual(self.options("--workers", "8"), [*full, *shared, "--vram-gib", "5.5"])
        self.assertEqual(self.options("--only", "S5"), [*test, *shared])
        self.assertEqual(self.options("--only", "S5", inside=True), test)
        for argv in ([], ["--only", "S5"], ["--serial"], ["--workers", "1"], ["--gpu-mode", "exclusive"]):
            self.assertNotIn("--quiet", self.options(*argv), argv)
        self.assertIn("--quiet", self.options("--bench-ui", "3"))
        self.assertEqual(self.options("--bench-ui", "3", "--gpu-mode", "exclusive"), ["--kind", "bench", "--gpu", "exclusive"])


class Workers(unittest.TestCase):
    def test_workers_must_be_a_positive_number(self):
        self.assertEqual(args().workers, 2)
        self.assertEqual(args("--workers", "3").workers, 3)
        for bad in ("0", "-1", "two", "1.5"):
            with self.assertRaises(SystemExit, msg=bad), open(os.devnull, "w") as null, contextlib.redirect_stderr(null):
                args(f"--workers={bad}")


class StackLimit(unittest.TestCase):
    def test_stacks_stay_within_what_the_outer_gpu_job_admitted(self):
        job = ["/usr/bin/python3", "/x/gpu-job"]
        for flags, want in (([], 12), (["--class", "bench"], 12), (["--shared", "--vram-gib", "5.5"], 12),
                            (["--shared", "--vram-gib=3"], 6), (["--shared", "--class", "light"], 2),
                            (["--shared", "--label", "--vram-gib", "--wait", "9"], 2)):
            self.assertEqual(e2e.stack_limit(job + flags + ["python3", "e2e.py", "--vram-gib", "9"], 12), want, flags)
        self.assertEqual(e2e.stack_limit([], 12), 2)          # unreadable: assume the least
        self.assertEqual(e2e.stack_limit(job + ["--shared"], 1), 1)


class Abort(unittest.TestCase):
    def test_a_queued_stack_does_not_start_after_an_abort(self):
        abort = e2e.threading.Event()
        abort.set()
        got = e2e.run_stack(args(), Path("/nonexistent"), Path("/nonexistent"), ["S1"], Path("/nonexistent"),
                            Path("/nonexistent"), abort)
        self.assertEqual((got["rc"], got["results"]), (2, {}))


class KeepFresh(unittest.TestCase):
    def test_waiting_dirs_stay_young_for_another_runs_reaper(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.utime(tmp, (0, 0))
            with e2e.keep_fresh([Path(tmp)], every=0.01):
                time.sleep(0.2 if STRICT_TIMING else 1.0)
            self.assertLess(time.time() - os.stat(tmp).st_mtime, 60)


class ReExec(unittest.TestCase):
    """The scripts queue themselves through a stub worker-job that only records its arguments."""

    def run_with_stub(self, cmd, **env):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "worker-job"
            stub.write_text('#!/bin/sh\necho "queued: $*"\n')
            stub.chmod(0o755)
            gpu = Path(tmp) / "gpu-job"
            gpu.write_text('#!/bin/sh\necho "gpu-job: $*"\n')
            gpu.chmod(0o755)
            clean = {k: v for k, v in os.environ.items()
                     if k not in ("WORKER_JOB_TICKET", "MACSHELL_NO_WORKER_JOB", "GPU_JOB_SUPERVISOR")}
            clean["PATH"] = f"{tmp}:{clean['PATH']}"
            clean.update({k: v.replace("@tmp", tmp) for k, v in env.items()})
            (Path(tmp) / "ticket").write_text("{}")
            r = subprocess.run(cmd, env=clean, capture_output=True, text=True, timeout=30 if STRICT_TIMING else 90)
            return r.stdout

    def test_check_sh_queues_unless_covered_or_disabled(self):
        sh = ["bash", str(ROOT / "scripts" / "check.sh"), "--strict"]
        self.assertIn("queued: --kind test --cpu-slots 4 -- bash scripts/check.sh --strict", self.run_with_stub(sh))
        head = (ROOT / "scripts" / "check.sh").read_text().split("# No check may reach", 1)[0]
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q", repo], check=True)
            (Path(repo) / "scripts").mkdir()
            script = Path(repo) / "scripts" / "check.sh"
            script.write_text(head + "echo ran\n")
            for env in ({"MACSHELL_NO_WORKER_JOB": "1"}, {"WORKER_JOB_TICKET": "@tmp/ticket"}):
                self.assertEqual(self.run_with_stub(["bash", str(script)], **env), "ran\n", env)
            self.assertIn("queued:", self.run_with_stub(["bash", str(script)], WORKER_JOB_TICKET="@tmp/gone"))

    def test_e2e_queues_unless_covered_or_disabled(self):
        cmd = [sys.executable, "-I", str(ROOT / "tests" / "e2e_interactive_hyprland.py"), "--only", "S5"]
        self.assertIn("queued: --kind test --cpu-slots 4 --gpu shared --class light --", self.run_with_stub(cmd))
        for env in ({"MACSHELL_NO_WORKER_JOB": "1"}, {"WORKER_JOB_TICKET": "@tmp/ticket"}):
            self.assertTrue(self.run_with_stub(cmd, **env).startswith("gpu-job: --shared"), env)


class Baseline(unittest.TestCase):
    def test_drift_needs_ten_percent_and_twenty_ms(self):
        base = {"a_ms": [30, 31, 32], "b_ms": [500], "idle_rss_mb": [300]}
        self.assertEqual(e2e.drifted(base, {"a_ms": [49], "b_ms": [540]}), {})
        self.assertEqual(e2e.drifted(base, {"a_ms": [60], "b_ms": [560]}), {"a_ms": [31, 60], "b_ms": [500, 560]})
        self.assertIn("b_ms", e2e.drifted(base, {"a_ms": [31]}))
        menu = "macbar_apple_open_layer_ms"
        self.assertEqual(e2e.drifted({menu: [47.3]}, {menu: [15.0]}), {})
        self.assertIn(menu, e2e.drifted({menu: [15.0]}, {menu: [60.0]}))

    def test_cache_is_bound_to_commit_and_parameters(self):
        old = e2e.BASELINE_DIR
        with tempfile.TemporaryDirectory() as tmp:
            e2e.BASELINE_DIR = Path(tmp)
            try:
                a = args("--bench-ui", "3")
                e2e.save_baseline(a, "c1", {"bench_ui": {"a_ms": [1]}})
                self.assertEqual(e2e.load_baseline(a, "c1")["bench_ui"], {"a_ms": [1]})
                self.assertIsNone(e2e.load_baseline(a, "c2"))
                self.assertIsNone(e2e.load_baseline(args("--bench-ui", "5"), "c1"))
            finally:
                e2e.BASELINE_DIR = old


if __name__ == "__main__":
    unittest.main()
