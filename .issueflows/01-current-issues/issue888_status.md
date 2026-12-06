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

## Current state

Model and config catalog only. No cycle resolution and no `get_cap(rpt=)`.
The issue stays open (`Part of #888`).

## Remaining

- PR 2 — `find_slow_cycles` / `find_rpt_blocks`, inclusive summary
  setpoints, essential HPPC test.
- PR 3 — `rpt_values`, `get_cap(rpt=)`, `get_cycle_summary`, agent docs.
- PR 4 — optional summary-plot labels.
- Merge. Do not merge from this agent.
