# MacShell

- Keep `MacShell/` and `MacLock/` as separate Quickshell configs (own process so a shell crash cannot take down the lock screen).
- Target Hyprland 0.55+ Lua syntax (`hl.*`) for new Hyprland config and dispatches.
- Verify before committing: `bash scripts/check.sh`
- UI changes also pass the headless gate `python3 -I tests/e2e_interactive_hyprland.py`; latency or start-up claims add `--bench-ui 7 --compare-baseline main`. Both queue in `worker-job` on their own.
- Release gate (all of the above plus UI dark/light, FBO glass and timings): `scripts/gate.sh --out <empty dir> [--baseline-ref <ref>] [--e2e-runs 2]`; start it directly, not inside `worker-job`, and write no new gate scripts.
