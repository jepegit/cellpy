# Issue #352 — plot the initial OCV before cycle 1 for a batch

Anchor: https://github.com/jepegit/cellpy/issues/352
Author: inger-emma (2026-03-06). Labels: `enhancement`, `v2`. Milestone: `v.2.2`.

## Request

Plot the open-circuit voltage of many cells before cycling starts, to check
the wetting stage, and the same view is useful for a precharge. The example
in the issue was `collectors.BatchSummaryCollector` with columns
`["OCV start"]` against time.

Jan (2026-07-30) widened that to plotting by step type, for one cell and for
a collector, and suggested an epic.

## Decisions (Jan, 2026-12-06)

1. Grow #352 into the step-type epic.
2. Slice 1's step is the first rest.
3. X axis is flexible. Default `step_time`.
4. One curve per cell.
5. We build it. Inger Emma will not.
6. Keep milestone `v.2.2`. Ship in 2.2.1 or 2.2.2. Branch from master.
   Additive only.

Plan: `.issueflows/05-epics/epic352_plan.md`.
