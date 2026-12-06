# Issue #888 — plan

Approved by Jan on 2026-12-06 with the recommended answers.

- Back-to-back checkups merge. The value is the last cycle of each role.
  `isolate_cycles=True` splits a one-role recipe. It is not the default.
- Builtin `c20_25c`: absolute 0.05 C ± 0.01, 25 °C ± 1. Opt-in only.
- Rest / OCV cycles stay out of v1. No `step_types` predicate.

Decision record: `.issueflows/04-designs-and-guides/rpt-selection.md`.

Four PRs, merged in order to `master`. Do not stack them (squash merges).
Branch slugs: `888-rpt-model`, `888-rpt-resolve`, `888-rpt-api`,
`888-rpt-plot`. A cloud agent branch keeps that slug inside
`cursor/<slug>-<suffix>`.

## PR 1 — model

Frozen `ReferencePerformanceTest` (schema 1) in `cellpy.utils.rpt`.
Dict / JSON / TOML round trip. Builtin `c20_25c`. `resolve_rpt`. `RptConfig`
on `CellpyConfig`. Regenerated configuration reference. Design note.
Round-trip and config tests. No cell, no `get_cap`.

## PR 2 — resolve

`find_slow_cycles`, `find_rpt_blocks`. `filter_summary` delta 0 and
`closed="both"`. Temperature filter. Synthetic frames, including the
essential HPPC test. Still no getter.

## PR 3 — API

`rpt_values`, `get_cap(rpt=)`, `get_cycle_summary`. Agent docs and the
AGENTS.md paragraph. Getter tests.

## PR 4 — plot

Label matched blocks on a summary plot. Skip if the labelled frame from
PR 3 is enough. Bonus, not the acceptance bar.
