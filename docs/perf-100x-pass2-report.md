# MacShell 100x pass 2 — real-workload report (Item 483)

Branch `MythosOfs/macshell-100x-pass2`, based on `main` @ `44fd60b`.
All numbers below are reproducible; see "Reproducing" at the end.

## Method

- **Profiling first.** Loaded the real QML JS modules in Node, drove them with
  realistic workloads (800 apps, 500 clipboard entries, the real 30 settings
  panes plus the generated 241-row settings index, 300 Hyprland clients,
  200-entry menus, 2000-entry Spotlight JSON) and timed each hot path.
- **Paired benchmarking.** A separate process per revision is not trustworthy on
  a shared machine: an unchanged function moved by ±40 % between runs. The
  harness therefore loads both trees in one process and alternates
  baseline/candidate measurements, normalising by a fixed CPU-bound loop.
  Unchanged functions then land at 0.86–1.08×, i.e. a ~15 % noise floor; only
  results outside that band are claimed.
- **Iterate while gains are real.** Rounds that did not beat the noise floor
  were kept only when they were provably behaviour-preserving and cost nothing
  (and are reported as marginal), otherwise discarded.

## Before / after (paired, normalised)

| Dimension | Metric | Before | After | Factor |
|---|---|---:|---:|---:|
| Speed | settings search "wifi", per keystroke | 1015–1199 ms | 149–211 ms | **5.7–6.8×** |
| Speed | settings search "s", per keystroke | 952–998 ms | 296–299 ms | **3.2–3.3×** |
| Speed | settings sidebar, empty query | 76–97 ms | 72–87 ms | 1.1× (no regression) |
| Speed | app search, 800 apps × 6 queries | 57–72 ms | 56–68 ms | ~1.05× (marginal) |
| Speed | Spotlight JSON parse, 2000 entries | 173–198 ms | 158–190 ms | ~1.05× (marginal) |
| CPU | QML `Process {}` spawns (static) | 144 | 144 | 1.0× |
| CPU | repeating Timers / ungated (static) | 64 / 8 | 64 / 8 | 1.0× |
| RAM/VRAM | `Image`/`AnimatedImage` (static) | 75 / 4 | 75 / 4 | 1.0× |
| RAM/VRAM | images without `sourceSize` (static) | 2 | 2 | 1.0× (intentional) |
| Storage | no-op settings rewrites | every signature change | skipped when JSON is unchanged | 2 stores guarded |
| Bandwidth | http(s) endpoint literals (static) | 23 | 23 | 1.0× |

Live CPU/RSS/VRAM/IO/spawn counters are available through `--live` on a running
`qs -c MacShell`, but the task forbids restarting the live shell, so no live
runtime numbers are claimed here.

## Non-obvious structural improvements

1. **Lowercased, pane-grouped settings index (the main win).** The per-keystroke
   search used to lowercase every title, subtitle and pane name on every
   character, and concatenate them into one string per candidate. The index is
   now normalised once (it is a module constant, not an unbounded cache) and
   grouped by pane, so a query only touches its own pane's rows. Matching rules
   are unchanged and are now locked by an equivalence test against the old
   algorithm over many queries and a translating `tr`.
2. **Score-bucketed app ranking.** App scores are small bounded integers, so a
   broad query that matches hundreds of apps is ordered by bucketing instead of
   an O(n log n) sort. Buckets preserve insertion order, which is exactly the
   stable order the sort produced; an equivalence test covers the >64-hit path.
3. **Diff-gated settings writes.** Both `MacBar` and `MacDock` serialise the
   whole settings object on every signature change. They now compare the
   serialised text with the last written/loaded text and skip identical writes,
   so toggling a value back and forth costs no disk writes.
4. **Allocation-free Spotlight JSON fast path.** `parseSearchJson` returns the
   parsed array directly when every entry is valid instead of always allocating
   a filtered copy.
5. **O(1) file-kind lookup.** `fileKindFromPath` used up to five linear
   `indexOf` scans over extension arrays per call; it is now one map lookup.

## What is still open / marginal

- The settings win is large, but the other JS paths are already cheap; further
  micro-optimisation there stays inside the noise floor.
- Bandwidth: the weather/currency/dictionary/lyrics endpoints have no
  conditional-request (ETag / If-Modified-Since) cache. Adding one changes QML
  runtime behaviour that cannot be verified without restarting the shell, so it
  is left as a follow-up.
- VRAM: 38 `layer.enabled: true` sites and 2 `Image`s without `sourceSize`
  (a full-screen capture snapshot and an invisible dimension probe) were not
  changed because sizing them down would alter rendering/capture output.
- The remaining ~15 % measurement noise needs a quiet machine or a pinned CPU
  to push the noise floor lower.

## Tests

Relevant suites are green:

```
node tests/test_search_core.mjs tests/test_settings_nav.mjs \
     tests/test_settings_persistence.mjs tests/test_startup_gating.mjs \
     tests/test_iphone_mirroring.mjs tests/test_spotlight_27.mjs
```

`bash scripts/check.sh` additionally reports three failures that are
pre-existing on `44fd60b` and unrelated to this branch (none touches a changed
file): `test_r3_batch1_security.ShellAiBearerOrderTest` (`Daemon` has no
attribute `tiny` in `MacShell/assets/shell-ai.py`), the Qt-version-derived
`tests/qml_sinks_inventory.json` mismatch, and a `shellcheck` finding in the
installed shellcheck version. The full node/python suites otherwise pass.

## Reproducing

```sh
python3 -I tools/bench_macshell_100x.py --compare 44fd60b --repeat 5
```

`--rev REV` measures a single revision in a temp checkout (removed on exit);
`--live` adds `/proc` counters for a running shell; `--json FILE` saves the raw
metrics.
