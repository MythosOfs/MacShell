"""Fast CPU-only contract tests for R2-Wave 1 E2E harness & bench_macshell metric profiles."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


E2E = _load_module("r2_wave1_e2e_mod", "tests/e2e_interactive_hyprland.py")
BENCH = _load_module("r2_wave1_bench_mod", "tests/bench_macshell.py")


class TestScenarioRegistryAndCli(unittest.TestCase):
    def test_scenarios_s1_through_s14_registered(self):
        ids = [sid for sid, _, _ in E2E.SCENARIOS]
        expected = {
            "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S8b", "S9",
            "S10", "S11", "S12", "S13", "S14", "S15", "S16", "S17", "S18", "S19", "S20", "S21", "S22", "S23",
        }
        self.assertEqual(set(ids), expected)
        self.assertEqual(len(ids), len(set(ids)), "scenario IDs must be unique")
        for sid, name, fn in E2E.SCENARIOS:
            self.assertTrue(name, f"{sid} must have a non-empty description")
            self.assertTrue(callable(fn), f"{sid} handler must be callable")
        # S9 stops the shell cleanly at the end of a full-sequence run
        self.assertEqual(ids[-1], "S9")

    def test_e2e_cli_defaults_and_flags(self):
        parser = E2E.build_parser()
        a = parser.parse_args([])
        self.assertEqual(a.idle_warmup, 30.0)
        self.assertEqual(a.idle_seconds, 38.0)
        self.assertEqual(a.idle_warmup + a.idle_seconds, 68.0)
        self.assertGreaterEqual(a.threads_sample_at, 45.0)
        self.assertTrue(a.include_overlap)
        self.assertTrue(a.measure_warm_start)
        self.assertFalse(a.focus_diag)

        b = parser.parse_args([
            "--only", "S3,S5,S6,S10,S11,S12,S13,S14",
            "--no-include-overlap", "--no-measure-warm-start",
            "--focus-diag", "--idle-warmup", "32", "--idle-seconds", "40",
            "--threads-sample-at", "50",
        ])
        self.assertEqual(b.only, "S3,S5,S6,S10,S11,S12,S13,S14")
        self.assertFalse(b.include_overlap)
        self.assertFalse(b.measure_warm_start)
        self.assertTrue(b.focus_diag)
        self.assertEqual(b.idle_warmup, 32.0)
        self.assertEqual(b.idle_seconds, 40.0)
        self.assertEqual(b.threads_sample_at, 50.0)

    def test_bench_cli_defaults_and_ui_cmd(self):
        parser = BENCH.build_parser()
        a = parser.parse_args([])
        self.assertEqual(a.idle_warmup, 30.0)
        self.assertEqual(a.idle_seconds, 38.0)
        self.assertEqual(a.idle_warmup + a.idle_seconds, 68.0)
        self.assertGreaterEqual(a.threads_sample_at, 45.0)
        self.assertTrue(a.include_overlap)
        self.assertTrue(a.measure_warm_start)

        cmd = BENCH.build_ui_cmd(
            runs=3, out=Path("/tmp/fake-ui.json"), gpu_mode="exclusive",
            idle_seconds=38.0, idle_warmup=30.0, threads_sample_at=45.0,
            include_overlap=True, measure_warm_start=True,
        )
        self.assertIn("--idle-warmup", cmd)
        self.assertIn("30.0", cmd)
        self.assertIn("--idle-seconds", cmd)
        self.assertIn("38.0", cmd)
        self.assertIn("--threads-sample-at", cmd)
        self.assertIn("45.0", cmd)
        self.assertIn("--include-overlap", cmd)
        self.assertIn("--measure-warm-start", cmd)

        cmd_off = BENCH.build_ui_cmd(
            runs=2, out=Path("/tmp/fake-ui.json"), gpu_mode="shared",
            idle_seconds=38.0, include_overlap=False, measure_warm_start=False,
        )
        self.assertIn("--no-include-overlap", cmd_off)
        self.assertIn("--no-measure-warm-start", cmd_off)


class TestWarningAllowlistAndLogClassification(unittest.TestCase):
    def test_sandbox_bus_noise_separated_from_qml_warnings(self):
        lines = [
            "INFO Configuration Loaded",
            "WARN quickshell.services.upower: UPower service unavailable on system bus",
            "WARN org.bluez service error: not provided by any .service files",
            "WARN NetworkManager service not available on D-Bus",
            "WARN SpotlightPanel.qml:794: PauseAnimation: Cannot animate with negative duration",
            "qml: Warning: binding mismatch in custom panel",
            "ERROR ReferenceError: UPower is not defined",
        ]
        c = E2E.classify_log_warnings(lines)
        self.assertEqual(c["qs_env_noise_warnings"], 3)
        self.assertEqual(c["qs_qml_warnings"], 2)
        # Hard faults must NEVER be hidden by env-noise filtering even if they mention UPower
        self.assertEqual(len(c["faults"]), 1)
        self.assertIn("ReferenceError", c["faults"][0])

        summary = E2E.summarize_log(lines)
        self.assertEqual(summary["qs_qml_warnings"], 2)
        self.assertEqual(summary["qs_env_noise_warnings"], 3)
        self.assertEqual(summary["categories"]["qs_qml_warnings"], 2)
        self.assertEqual(summary["categories"]["qs_env_noise_warnings"], 3)
        self.assertEqual(len(summary["env_noise_unique"]), 3)

    def test_clean_sandbox_run_measures_zero_qml_warnings(self):
        lines = [
            "WARN org.freedesktop.UPower: Failed to connect to system bus",
            "WARN org.bluez: service unavailable",
            "WARN org.freedesktop.NetworkManager: org.freedesktop.DBus.Error.ServiceUnknown",
        ]
        c = E2E.classify_log_warnings(lines)
        self.assertEqual(c["qs_qml_warnings"], 0)
        self.assertEqual(c["qs_env_noise_warnings"], 3)
        self.assertEqual(c["faults"], [])

    def test_pause_animation_warning_regex(self):
        self.assertIsNotNone(E2E.PAUSE_ANIM_WARN_RE.search(
            "WARN QML PauseAnimation: Cannot animate with negative duration"
        ))
        self.assertIsNone(E2E.PAUSE_ANIM_WARN_RE.search("INFO Spotlight opened cleanly"))


class TestMetricsAndDiagnosticsContracts(unittest.TestCase):
    def test_measure_close_latency_splits_first_change_and_unmapped(self):
        class FakeInput:
            def __init__(self):
                self.keys = []

            def key(self, k):
                self.keys.append(k)

        class FakeCtx:
            def __init__(self):
                self.inp = FakeInput()
                self.step = 0

            def grab(self, region):
                # frame 0: open_img; frame 1: unchanged; frame 2: changed pixel frame
                val = self.step
                self.step += 1
                return val

            def diff(self, a, b, thr=24):
                return 0 if b <= 1 else 2500

        ctx = FakeCtx()
        polls = {"n": 0}

        def unmapped():
            polls["n"] += 1
            return polls["n"] >= 6

        first_ms, unmapped_ms = E2E.measure_close_latency(ctx, (0, 0, 100, 100), unmapped, timeout=2.0, min_px=400)
        self.assertEqual(ctx.inp.keys, ["Escape"])
        self.assertIsNotNone(first_ms)
        self.assertIsNotNone(unmapped_ms)
        self.assertLessEqual(first_ms, unmapped_ms)

    def test_format_ui_metrics_schema_and_units(self):
        sample_ui = {
            "bench_ui": {
                "controlcenter_close_first_change_ms": [18.2, 21.4, 19.8],
                "controlcenter_close_unmapped_ms": [390.0, 410.5, 402.1],
                "controlcenter_close_escape_ms": [390.0, 410.5, 402.1],
                "missioncontrol_close_first_change_ms": [16.5, 19.0, 17.8],
                "missioncontrol_close_unmapped_ms": [485.0, 492.0, 488.0],
                "missioncontrol_close_escape_ms": [485.0, 492.0, 488.0],
                "shell_layers_ready_cold_ms": [2650.0, 2710.0],
                "shell_layers_ready_warm_ms": [1420.0, 1480.0],
                "shell_layers_ready_ms": [2650.0, 2710.0],
                "idle_cpu_ms_per_s": [0.52, 0.49],
                "idle_wakeups_per_s": [5.1, 4.8],
                "idle_threads": [38, 38],
                "idle_pss_mb": [289.8, 290.1],
                "idle_overlap_cpu_ms_per_s": [41.2, 42.0],
                "idle_overlap_wakeups_per_s": [1590.0, 1615.0],
                "idle_overlap_threads": [41, 41],
            },
            "bench_ui_meta": [
                {"iter": 0, "layout": "ref", "window_start_s": 30.0, "window_end_s": 68.0, "threads_sample_age_s": 68.0},
                {"iter": 0, "layout": "overlap", "window_start_s": 70.0, "window_end_s": 108.0},
            ],
            "safety": {"verdict": {"all_ok": True}},
            "startup": {"layers_ready": True, "layers_ready_ms": 2650.0},
        }
        out = BENCH.format_ui_metrics(sample_ui)
        for key, unit in [
            ("ui.controlcenter_close_first_change_ms", "ms"),
            ("ui.controlcenter_close_unmapped_ms", "ms"),
            ("ui.controlcenter_close_escape_ms", "ms"),
            ("ui.missioncontrol_close_first_change_ms", "ms"),
            ("ui.missioncontrol_close_unmapped_ms", "ms"),
            ("ui.missioncontrol_close_escape_ms", "ms"),
            ("ui.shell_layers_ready_cold_ms", "ms"),
            ("ui.shell_layers_ready_warm_ms", "ms"),
            ("ui.idle_cpu_ms_per_s", "ms/s"),
            ("ui.idle_wakeups_per_s", "1/s"),
            ("ui.idle_threads", "count"),
            ("ui.idle_pss_mb", "MB"),
            ("ui.idle_overlap_cpu_ms_per_s", "ms/s"),
            ("ui.idle_overlap_wakeups_per_s", "1/s"),
            ("ui.idle_overlap_threads", "count"),
        ]:
            self.assertIn(key, out)
            self.assertEqual(out[key]["unit"], unit)
            self.assertGreater(out[key]["n"], 0)
        self.assertEqual(out["ui._idle_meta"]["n"], 2)
        self.assertTrue(out["ui._safety_all_ok"]["value"])

    def test_cc_panel_geom_matches(self):
        ref = [2250, 36, 2550, 560]
        self.assertTrue(E2E.cc_panel_geom_matches(ref, [2252, 38, 2550, 565]))
        self.assertFalse(E2E.cc_panel_geom_matches(ref, [2100, 36, 2320, 320]))
        self.assertFalse(E2E.cc_panel_geom_matches(ref, None))

    def test_capture_focus_diag_records_layers_activewindow_and_fakewin_events(self):
        class FakeProc:
            def __init__(self, lines):
                self.lines = lines

        class FakeW:
            def __init__(self, app_id, pid, lines):
                self.app_id = app_id
                self.pid = pid
                self.proc = FakeProc(lines)

        class FakeCtx:
            def __init__(self):
                self.wins = {
                    "A": FakeW("fw-alpha", 111, [(10.1, "1001 kbenter"), (10.2, "1005 key 1 0")]),
                }

            def hypr(self, req):
                if req == "j/layers":
                    return {
                        "DP-1": {
                            "levels": {
                                "2": [{"namespace": "macdock", "x": 900, "y": 1350, "w": 760, "h": 90, "keyboardInteractivity": 1}],
                                "3": [{"namespace": "macspot", "x": 800, "y": 240, "w": 960, "h": 500, "keyboardInteractivity": 2}],
                            }
                        }
                    }
                if req == "j/activewindow":
                    return {"class": "fw-alpha", "title": "Alpha"}
                if req == "j/devices":
                    return {"keyboards": [{"name": "virtual-keyboard", "main": True}]}
                return None

        diag = E2E.capture_focus_diag(FakeCtx(), "s4_test")
        self.assertEqual(diag["tag"], "s4_test")
        self.assertEqual(diag["activewindow"]["class"], "fw-alpha")
        self.assertEqual(len(diag["layers"]), 2)
        by_ns = {x["namespace"]: x for x in diag["layers"]}
        self.assertEqual(by_ns["macdock"]["keyboardInteractivity"], 1)
        self.assertEqual(by_ns["macspot"]["keyboardInteractivity"], 2)
        self.assertEqual(len(diag["fakewin_events"]["A"]["events"]), 2)

    def test_detect_active_gpu_jobs_against_synthetic_proc(self):
        with tempfile.TemporaryDirectory(prefix="msh-proc-test.") as d:
            pr = Path(d)
            # Parent gpu-job (pid 100), self (pid 200, ppid 100), foreign gpu-job (pid 300, ppid 1), unrelated (pid 400)
            for pid, ppid, cmd in [
                (100, 1, b"/usr/bin/python3\0/home/u/.local/bin/gpu-job\0--shared\0"),
                (200, 100, b"/usr/bin/python3\0bench_macshell.py\0"),
                (300, 1, b"/home/u/.local/bin/gpu-job\0cmd\0"),
                (400, 1, b"/usr/bin/sleep\060\0"),
            ]:
                p = pr / str(pid)
                p.mkdir()
                (p / "stat").write_text(f"{pid} (proc) S {ppid} 1 1 0 0 0 0 0 0 0 0 0 0 0 0 0 1 0 0\n")
                (p / "cmdline").write_bytes(cmd)
            res_e2e = E2E.detect_active_gpu_jobs(proc_root=pr, self_pid=200)
            res_bench = BENCH.detect_active_gpu_jobs(proc_root=pr, self_pid=200)
            for res in (res_e2e, res_bench):
                self.assertEqual(res["active_count"], 2)
                self.assertEqual(res["pids"], [100, 300])
                self.assertEqual(res["other_count"], 1)
                self.assertEqual(res["other_pids"], [300])

    def test_stateful_brightnessctl_and_wpctl_stubs(self):
        with tempfile.TemporaryDirectory(prefix="msh-stub-test.") as d:
            work = Path(d)
            (work / "log").mkdir()
            E2E.write_stubs(work, "/test.slice")
            env = dict(os.environ, PATH=f"{work}/stubs:/usr/bin:/bin", MSH_E2E_W=str(work))
            r_get = subprocess.run(["brightnessctl", "-m", "-c", "backlight"], env=env, capture_output=True, text=True, check=True)
            self.assertIn("50%", r_get.stdout)
            subprocess.run(["brightnessctl", "-q", "-c", "backlight", "set", "75%"], env=env, check=True)
            r_get2 = subprocess.run(["brightnessctl", "-m", "-c", "backlight"], env=env, capture_output=True, text=True, check=True)
            self.assertIn("75%", r_get2.stdout)

            subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "0.80"], env=env, check=True)
            r_vol = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], env=env, capture_output=True, text=True, check=True)
            self.assertIn("0.80", r_vol.stdout)

            log_txt = (work / "log" / "stubs.log").read_text()
            self.assertIn("brightnessctl -q -c backlight set 75%", log_txt)
            self.assertIn("wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.80", log_txt)

    def test_bench_macshell_writes_loadavg_gpu_jobs_and_idle_profile(self):
        with tempfile.TemporaryDirectory(prefix="msh-bench-meta.") as d:
            out_json = Path(d) / "bench.json"
            r = subprocess.run(
                [sys.executable, "-I", str(ROOT / "tests/bench_macshell.py"),
                 "--only", "ui", "--no-ui", "--runs", "1", "--json", str(out_json)],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            payload = json.loads(out_json.read_text())
            meta = payload["meta"]
            self.assertIn("loadavg_start", meta)
            self.assertIn("loadavg_end", meta)
            self.assertEqual(len(meta["loadavg_start"]), 3)
            self.assertIn("active_gpu_jobs_start", meta)
            self.assertIn("active_gpu_jobs_end", meta)
            self.assertIn("active_count", meta["active_gpu_jobs_start"])
            prof = meta["idle_profile"]
            self.assertEqual(prof["warmup_s"], 30.0)
            self.assertEqual(prof["window_s"], 38.0)
            self.assertEqual(prof["window_end_s"], 68.0)
            self.assertGreaterEqual(prof["threads_sample_at_s"], 45.0)
            self.assertTrue(prof["include_overlap"])
            self.assertTrue(prof["measure_warm_start"])


if __name__ == "__main__":
    unittest.main()
