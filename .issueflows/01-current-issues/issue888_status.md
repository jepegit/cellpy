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
  (`cursor/888-rpt-api-1649`). Merged. `get_cap(rpt=)`,
  `get_cycle_summary` (`get_summary` stays deprecated), and `rpt_values`.

## Current state

PR 3 is merged. PR 4 (`cursor/888-rpt-plot-1649`) marks matched blocks
on a capacity-versus-cycle summary (`plot_rpt`). `summary_plot` and
`Batch.plot` are unchanged. This is the last slice of the plan.

## Remaining

- Record the PR 4 URL here after it is open.
- Merge. Do not merge from this agent.
