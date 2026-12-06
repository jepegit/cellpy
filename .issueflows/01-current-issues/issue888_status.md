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
  (`cursor/888-rpt-resolve-1649`). `find_slow_cycles` and
  `find_rpt_blocks`. Inclusive summary setpoints (`delta == 0`,
  `closed="both"`, temperature). Essential HPPC test: a 0.05 step
  under a 0.75 peak does not match `c20`.

## Current state

PR 2 resolves a recipe to cycle indexes and blocks. Still no
`get_cap(rpt=)` and no `rpt_values`. The issue stays open
(`Part of #888`).

## Remaining

- PR 3 — `rpt_values`, `get_cap(rpt=)`, `get_cycle_summary`, agent docs.
- PR 4 — optional summary-plot labels.
- Merge. Do not merge from this agent.
