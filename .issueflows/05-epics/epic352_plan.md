# Epic #352: plot a raw trace by step type

Anchor: https://github.com/jepegit/cellpy/issues/352
Status: confirmed (Jan, 2026-12-06)
Milestone: `v.2.5` (moved from `v.2.2` by Jan). Slice 1 shipped in 2.2.1.

## Goal

Plot raw voltage against time for a chosen step type, for one cell and for a
batch. The first slice is the wetting check Inger Emma asked for: each cell's
first `rest`, one curve, overlaid.

Done when:

- A batch can plot the first `rest` of every cell (slice 1).
- The caller can name another step type and still get the first step of that
  type (slice 2).
- The caller can plot every step of that type, not only the first (slice 3).
- `get_ocv` defaults are unchanged. Nothing that already plotted is redrawn
  differently. Each slice is additive.

## Constraints

- Jan, 2026-12-06: this issue grows into the epic. Slice 1's step is the first
  `rest` (`step_type == "rest"` exactly, not `ocvrlx_*`). X is flexible and
  defaults to `step_time`. One curve per cell. We implement it. Milestone
  stays `v.2.2`. Patch-release friendly, additive only.
- Pull requests say `Part of #352`. They do not close the issue.
- Branch from `master`. One slice per PR.
- Matplotlib drawing stays behind the existing `plotting-mpl` extra. Plotly
  stays behind the `batch` extra. No new dependency.
- Public surface changes update `docs/agents/index.md` and the "Using cellpy"
  section of `AGENTS.md` in the same PR.
- Do not revive `utils.collectors.BatchSummaryCollector`. Do not fill the
  unused `ocv_first_*` summary headers in these slices.

## Stage 1 — first rest

### Slice 1: first rest trace for a batch

- Spec: `get_first_rest` plus `collect_first_rest` / `first_rest_collector`.
  Earliest `rest` by `datapoint_num_first` (legacy `point_first`). One curve
  per cell even when the cell holds several tests. Raw rows stay inside that
  step's datapoint window, so a later ustep that reuses the step number stays
  out. Plot `step_time` (default) or another column on the frame against
  `potential`. Skip a cell with no rest and name it.
  `backend="matplotlib"` uses matplotlib itself. The plot function lives in
  `cellpy.collect.rest_plot` so the plotly path does not import
  `cellpy.plotting` (that package imports matplotlib).
- Depends on: none
- Published: https://github.com/jepegit/cellpy/pull/1281
  (`cursor/issue-352-first-rest-3a70`). Not merged.

## Stage 2 — choose the step type

### Slice 2: first step of a named type

- Spec: `step_type=` on the cell method and the collector. Default remains
  `rest`, so slice 1 call sites keep working. First step of that type only.
  Same plot. Covers precharge (`charge`) and a drifting hold
  (`ocvrlx_up` / `ocvrlx_down`).
  Several types can be given; the earliest step of any of them is the first
  one. `"ocv"` means both `ocvrlx` types, as in `get_step_numbers`.
- Depends on: slice 1
- Published: one pull request with slice 3 (2026-12-29)

## Stage 3 — every step of that type

### Slice 3: all steps, not only the first

- Spec: an option to return every step of the chosen type, for one cell and
  for a batch. Default stays "first rest, one curve per cell".
  `all_steps=True`; `step_order` numbers the steps of a cell from 1.
- Depends on: slice 2
- Published: one pull request with slice 2 (2026-12-29)
