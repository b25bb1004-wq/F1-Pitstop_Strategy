# Pitwall backend: simplify, then update the data (plan, 2026-12-07)

Status (2026-12-08): Phases 0, 1 (PRs #1, #3), version pins (#2) and 1b (#4, live) are done. Phase 2 waits for the operator: an F1 account login for 2026, and whether to adopt today's fuller rebuild of 2024.

## What "Karpathy rules" means here
Simplest code that does the job, nothing speculative, every changed line traceable to the goal, and every step checked by a test or an identical output. Flat, readable modules (nanoGPT style) over layers and helpers. The model, its validation design and its numbers do not change in the simplify phase.

## Current state (measured 2026-12-07)
- `pitwall/` (the v2 pipeline): 15 modules, 1,923 lines. Run by `run_pipeline.sh` (8 steps: build, tune, evaluate, train, figures, report, export_web, export_tracks).
- `scripts/` (v1, unused by the pipeline): 8 scripts, an empty folder and a 2,224-line notebook, 3,472 lines. One live job hides in it: `data_pull.py` is still the only thing that fills the FastF1 cache.
- Long functions: `evaluate.run` 77 lines, `evaluate.decision_rows` 68, `evaluate._rival_context` 50, class `structural.Structural` 106. `evaluate.py` alone is 529 lines and mixes four jobs (lap-time, pit-loss and race-time evaluation, and the pit-call classifier).
- Odd coupling: `export_web` imports a one-line helper (`finite`) from `evaluate`.
- The four model fits (`tune`, `evaluate`, `train`, `export_web`) are not duplication: each fits on different seasons (train only, train plus dev, all seasons with 30 bootstraps). That is the honest temporal split. They stay.
- Tests: 10 (`tests/`). pytest is not installed in the PC venv.
- Data on the PC: FastF1 cache holds 2021, 2022 and part of 2023. 2024 and 2025 are missing (offline probe failed), and there is no `laps.parquet`, so the pipeline cannot be reproduced here yet. The Mac copy (`~/Projects/Formula_1/cache`) may be complete; the Mac was unreachable on 2026-12-07.
- Golden outputs already committed: `reports/metrics.json`, `reports/decision_tuning_dev.csv`, `models/pitwall_summary.json`, `web/public/data/*.json`.

## Phase 0: baseline
Needs: the full 2021-2025 cache (copy from the Mac over ssh, or re-download 2023-2025 with the operator's yes); `pip install -e ".[test]"`.
Steps: rebuild with the current code and confirm the outputs match the committed golden files. Record pytest green (10/10).
Gate: the current code reproduces the committed `metrics.json` and web JSON on this PC. If not, stop and find out why before touching code.
Fallback if the cache cannot be had: compare old and new code on the cached seasons only (same years, same temporary split, both versions), so the refactor is still proven identical.

## Phase 1: simplify (branch `backend-simplify` off `main`, own worktree)
1. Tag `v1`, then remove `scripts/` (kept in git history and the tag). Replace its one live job with `pitwall/pull.py` (fill the FastF1 cache for given seasons, about 30 lines) and add it as step 0 of `run_pipeline.sh`. Fix the README lines that cite `scripts/`.
2. Split `evaluate.py` by job only where it reads better, and cut every function to 40 lines or fewer by removing repetition, not by adding layers.
3. Move `finite` next to its users; remove imports that exist for one helper.
4. Read `structural.py` and `pitstops.py` end to end; simplify only what a reader would stumble on. No new abstractions, options or config.
5. Keep the CLI (`decide`, `predict`, `replay`) and the output files and their formats exactly.
Targets: `scripts/` 3,472 lines to 0; `pitwall/` 1,923 lines to fewer (no fixed number, every cut must keep outputs identical); no function over 40 lines.
Gate: on the same inputs, every output value is identical to Phase 0 (`metrics.json`, `decision_tuning_dev.csv`, `pitwall_summary.json`, every web JSON; `.pkl` and PNG compared through predictions, not bytes), pytest 10/10, CLI commands give the same answers. Then one PR for the operator to review.

## Phase 1b: one Rust core for the strategy optimiser (approved 2026-12-07, option 1)
Scope: only the optimiser that exists twice today (`pitwall/strategy.py` 156 lines and `web/src/core/pitwall-core.js` 147 lines: `lapCostTable`, `pitLosses`, `solve`, `GREEN`, `SC`, `VSC`). Written once as a Rust crate (`core/`), built two ways: a Python module (PyO3 + maturin) used by `pitwall/`, and WebAssembly (wasm-bindgen) used by the web app. Nothing else moves to Rust.
Design (revised 2026-12-07, simpler than PyO3 + wasm-bindgen): one crate `core/` exporting plain `extern "C"` functions over f64 buffers (lap-cost table, pit losses, solve). The browser loads the raw `wasm32-unknown-unknown` build with `WebAssembly.instantiate` and passes Float64Arrays through linear memory; Python loads the native cdylib of the same crate through `ctypes` with numpy buffers. No PyO3, maturin, wasm-bindgen or wasm-pack. PC has Rust 1.98 and the wasm32 target already. CI: GitHub ubuntu runners have cargo; add the wasm32 target in `pages.yml` and `ci.yml`.
Bit-identity risk: `solve` is element-wise min/max/where (exact in any language) except the expectation over track states (P times V): numpy may sum in a different order or with FMA. Rust must reproduce numpy's order; measure first with a tiny Rust port of `solve` alone against `strategy.solve` on the gate's cases before porting the rest. If exact identity is impossible, report which metrics move and by how much, and ask the operator.
Probe result (2026-12-07): on the PC, numpy's `V @ P.T` equals the FMA chain `fma(v2,p2, fma(v1,p1, v0*p0))` on 738/738 values (plain left-to-right sums match only 638/738). Rust: `v[2].mul_add(p[2], v[1].mul_add(p[1], v[0]*p[0]))` (correctly rounded on x86 and wasm32). The rest of `solve` is element-wise; keep numpy's argmin first-index tie rule and the strict `pit < stay`. The JS twin uses plain sums, so today's web and pipeline already disagree in the last bit on ~14% of these values; the Rust core removes that. Scope: port `solve` (the duplicated DP); `lap_cost_table` depends on `Structural.deg_curve` and stays in each language for now.
Order: after Phase 1 merges, so the Python side is already simple.
Risks to handle: WASM loads asynchronously, so the What If engine and Pit Wall must wait for it; `tests/test_whatif.py` runs the engine under node and must load the WASM too; CI (`ci.yml`, `pages.yml`) must build the crate.
Gate: the Rust core gives the same calls as today's Python on every case in `tests/test_strategy.py` and `tests/test_web_core.py`, the committed `metrics.json` and web JSON are reproduced exactly, the What If tests pass, and the live app makes the same Pit Wall calls. Then `pitwall-core.js` and the duplicate Python maths are deleted.

## Phase 2: bring the data up to date (separate PR, after Phase 1 merges)
Decision gate (operator):
- Is 2026 loadable? Check `fastf1.get_event_schedule(2026)` and load one race before planning on it.
- 2026 is a new rulebook [Certain: new cars, power units and active aero announced; details below Likely]: active aero instead of DRS, narrower tyres, 22 cars (Cadillac joins, Audi replaces Sauber), calendar changes. Values that may break: `START_FUEL_KG = 100`, the DRS-zone export in `export_tracks`, 2025 team colours, compound mapping, per-circuit pit loss.
- The split. Recommendation: fit 2022-2024 (one car era), tune 2025, test 2026. That makes the headline result "how well a model from the old rules predicts the new ones", and every published number (README, deck, resume line) gets replaced.
- Download size and time for 2024-2026 [Guessing: about 2 GB per season] need a yes.
Gate: new numbers reported honestly next to the old ones, tests green on the new data.

## Phase 3: follow-ups outside the backend
- Frontend (Avtansh): the web JSON changes with the data; What If examples are 2025 races (Leclerc at Monza, Verstappen at Zandvoort); copy that says "2025"; `tests/test_whatif.py` runs on the shipped web data.
- README, deck and resume numbers after Phase 2.
- Later, optional: one Rust core for the strategy optimiser (now twinned in `pitwall/strategy.py` and `web/src/core/pitwall-core.js`), compiled to WebAssembly and a Python module. Not part of this plan.

## Decisions needed from the operator
1. Get the cache from the Mac (needs the Mac online) or re-download 2023-2025?
2. OK to remove `scripts/` after tagging `v1`?
3. For Phase 2: the split (recommendation above) and the 2026 download.
