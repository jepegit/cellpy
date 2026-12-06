# Issue #888 — status

- [ ] Done

## What's done

- PR 1 (model): https://github.com/jepegit/cellpy/pull/1275
  (`cursor/888-rpt-model-1649`).
- Frozen schema-1 `ReferencePerformanceTest` in `cellpy.utils.rpt`:
  validation, `to_dict` / `from_dict`, JSON and TOML, builtin `c20_25c`,
  `catalog` / `resolve_rpt`.
- `[rpt]` on `CellpyConfig` (`default`, `definitions`). Unknown keys and
  illegal recipe bodies fail at load. `CELLPY_RPT__DEFAULT` renames the
  default. Nested `CELLPY_RPT__DEFINITIONS__…` is rejected.
- Configuration reference regenerated. Design note:
  `.issueflows/04-designs-and-guides/rpt-selection.md`.
- Jan, 2026-12-06: back-to-back checkups merge (last cycle wins);
  builtin setpoints are `c20_25c`; rest/OCV stays out of v1.
- A null recipe temperature is refused when writing or loading
  `[rpt].definitions` (it must not come back as 25 °C). Definition names
  that are not bare TOML keys are quoted and round-trip.
- PR 2 (resolve): https://github.com/jepegit/cellpy/pull/1277
  (`cursor/888-rpt-resolve-1649`). Merged. `find_slow_cycles` and
  `find_rpt_blocks`. Inclusive summary setpoints (`delta == 0`,
  `closed="both"`, temperature). Essential HPPC test: a 0.05 step
  under a 0.75 peak does not match `c20`.
- PR 3 (API): https://github.com/jepegit/cellpy/pull/1278
  (`cursor/888-rpt-api-1649`). `get_cap(rpt=)`, `get_cycle_summary`
  (`get_summary` stays deprecated), and `rpt_values` (one row per block).
  Agent docs are in the same change.

## Current state

PR 3 is open. `get_cap(rpt=)` reads voltage curves for roles with
`curves=True`. An empty match keeps the usual `split` shape. A summary
`test_id` column that is entirely missing does not drop the values.
`get_cycle_summary` copies the summary and can label every member cycle.
`rpt_values` is one row per block. The issue stays open (`Part of #888`).

## Remaining

- PR 4 — optional summary-plot labels. Not started.
- Merge. Do not merge from this agent. #888 stays open.
