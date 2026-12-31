# MacShell

- Keep `MacShell/` and `MacLock/` as separate Quickshell configs (own process so a shell crash cannot take down the lock screen).
- Bug fix: first look the bug up in `MISTAKES.md` (recurring mistakes, each with its repo-wide test); if its class is listed, extend that test.
- Target Hyprland 0.55+ Lua syntax (`hl.*`) for new Hyprland config and dispatches.
- Verify before committing: `bash scripts/check.sh` in a git checkout on Leon-PC, or `laptop-run --run-timeout 1800 -- bash scripts/check.sh` to run it on the laptop (container from `scripts/check-container/`, a failed python job runs once more alone: `RETRIED ALONE` in the log, without the rendered scroll check; after changed `*.qml` that one needs a PC run)
- Wall-clock and CPU budgets (unit tests via `tests/strict_timing.py`, E2E S12 50 ms, S17 paused CPU) are only checked with `MACSHELL_STRICT_TIMING=1`, on a quiet host: `MACSHELL_STRICT_TIMING=1 bash scripts/check.sh`, `MACSHELL_STRICT_TIMING=1 python3 -I tests/e2e_interactive_hyprland.py --only S12,S17`. Plain `scripts/check.sh` prints a skip warning; `scripts/gate.sh` and `scripts/gate/measure.sh` force the flag. A new load-sensitive budget goes behind `STRICT_TIMING`; hang bounds and counts stay unconditional.
- UI changes also pass the headless gate `python3 -I tests/e2e_interactive_hyprland.py`; latency or start-up claims add `--bench-ui 7 --compare-baseline main`. Both queue in `worker-job` on their own.
- Release gate (all of the above plus UI dark/light, FBO glass and timings): `scripts/gate.sh --out <empty dir> [--baseline-ref <ref>] [--e2e-runs 2]`; start it directly, not inside `worker-job`, and write no new gate scripts.
