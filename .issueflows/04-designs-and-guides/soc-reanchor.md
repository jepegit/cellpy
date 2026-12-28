# SoC re-anchoring (#1276)

## Context

`add_soc()` coulomb-counts per-cycle `charge − discharge` into an Ah balance
and anchors it once per window (first deep discharge by default). With
`carry_across_tests=True` (#1268) a whole campaign is one window. On a 64 Ah
commercial cell over ~3,900 cycles the full-charge SoC drifts from ~98 % to
~110 % (~2 mAh/cycle: CE < 1, unlogged self-discharge between files, tester
bias). #1268 deliberately left re-anchoring out. Jan on the issue: keep it
flexible (knobs) — the best options are not known until tried.

## Decision

Opt-in `reanchor=` on `add_soc` / `add_soc_to_summary`; default `None` is
today's behaviour (same values, no new column).

- **Sources.** `"deep_discharge"` (empty after the discharge block),
  `"full_charge"` (nominal after the charge block), explicit
  `(test_id, cycle)` pairs, and on the cell only an RPT recipe
  (`ReferencePerformanceTest`, `"rpt"`, `"rpt:<name>"`) resolved with
  `find_rpt_blocks` → `(block.test_id, block.roles[role])`.
  `add_soc_to_summary` takes pairs, never a recipe (no steps there).
- **Knobs.** `reanchor_state`, `reanchor_fraction` (0.85),
  `reanchor_reference` (`nominal` / `previous` / `rolling` +
  `reanchor_window`, nominal only for the first detection), `reanchor_min_gap`
  (rows, default 1), `reanchor_rpt_role` (`capacity`). Bundled as a frozen
  `cellpy.utils.soc.ReanchorSettings`, which can also be passed directly.
- **Detection** runs on the whole frame in row order, independent of the
  `test_id` windows (fade belongs to the cell). Hits skipped by `min_gap`
  still update the fade-aware reference.
- **Pairs only, no bare cycles, no row mask.** Same test-id rule as
  `cellpy.utils.rpt` (#1278 d46a6bb2): a summary with no whole-number
  `test_id` (no column or all missing) is one test, so the pair's test id is
  not checked (an RPT block may carry the step-table id). With real ids,
  `(None, cycle)` names the rows whose id is missing, or any row when there
  is one test; with several tests and no missing ids it raises. Unmatched
  pairs warn.
- **Piecewise offset from the anchor row's start.** Each row keeps
  `end − start = Qch − Qdis` and consistent min/max; the jump is between the
  previous `ah_balance_end` and this `ah_balance_start` (same as the first
  `first_full_state` anchor back-fills its row today).
- **Drift stays visible.** `ah_balance_reanchor_offset` = running count at
  the anchor point − target (positive = count ran high), NaN elsewhere and at
  an anchor with no earlier absolute scale (the initial anchor row, or the
  first anchor after `anchor="none"`). Written only when re-anchoring is on;
  dropped when a later call turns it off. Not in `SOC_SUMMARY_COLUMNS`
  (stays the stable six); separate `SOC_REANCHOR_COLUMNS`.
- **Meta.** `soc_reanchor` = settings JSON (RPT stored as name or recipe
  dict, not as resolved pairs, so a refresh re-matches). Also
  `soc_cycle_order` and `soc_deep_discharge_fraction`, so a refresh rebuilds
  with the same placement. `refresh_after` restores them; a direct
  `add_soc()` uses its own arguments (like `anchor` / `carry` already did).
- **Refresh order.** `refresh_after` now rebuilds SoC after `summaries._refresh_c_rates`
  (was before), so an RPT re-anchor matches on the new step `c_rate`.
- **Same nominal.** RPT matching reads step `c_rate` from the cell's nominal;
  an `add_soc(nom_cap=...)` override that differs warns.

## Alternatives considered

- Inherit stored re-anchor settings on a plain `add_soc()` — rejected:
  inconsistent with `anchor` / `carry`, and no way to switch it off.
- Apply the new offset mid-row (start stays on the old stretch) — rejected:
  row-internal max/min would mix two stretches.
- A boolean row mask for explicit anchors — not offered (brief: pairs only).
- Sign of the offset column as the applied correction (new − old) — chose
  "count minus target" so the column reads as drift (positive = ran high).

## Pre-existing bugs fixed in the same PR

- **Numeric `anchor=` refresh.** The meta label `explicit:<Ah>` (formatted
  with `:g`, six digits) was not a known anchor, so `refresh_after` failed,
  only logged it, and left stale columns. The label is now
  `explicit:<repr(float)>` (exact round trip; `10` now reads `10.0`) and the
  refresh path parses it back to the number.
- **Missing `test_id` without carry.** The per-test split used
  `groupby(test_id)` with pandas' default `dropna=True`: an all-NaN column
  gave no SoC columns, and NaN rows beside real ids were dropped from the
  returned summary (`add_soc` then wrote the shorter frame back). Now
  `dropna=False`: missing ids are their own window, as in `cellpy.utils.rpt`.
