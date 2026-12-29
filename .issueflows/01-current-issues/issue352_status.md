# Issue #352 — status

- [ ] Done

## What's done

- Slice 1 is implemented on `cursor/issue-352-first-rest-3a70`.
  Pull request: https://github.com/jepegit/cellpy/pull/1281 (not merged).
- `CellpyCell.get_first_rest` returns the raw rows of the earliest
  `step_type == "rest"` (by `datapoint_num_first`, legacy `point_first`).
  `ocvrlx_*` is excluded. Several tests on one cell still yield one step.
  Rows stay inside that step's datapoint window, so a later ustep that
  reuses the step number stays out.
- `collect_first_rest` / `first_rest_collector` build one tidy frame.
  A cell with no rest is skipped, named in a `UserWarning`, and listed on
  `meta.cells_skipped`.
- `plot()` draws one line per cell. Default x is `step_time`.
  `plot(x="test_time")` switches. `backend="matplotlib"` uses matplotlib
  (`plotting-mpl`). `backend="plotly"` is the default (`batch` extra).
- Docs: `docs/agents/index.md`, `AGENTS.md`, `docs/how_do_i.md`.
- Epic: `.issueflows/05-epics/epic352_plan.md`.

- Slice 1 is merged (#1281) and shipped in 2.2.1.
- Slices 2 and 3: `step_type=` and `all_steps=` on `CellpyCell.get_first_rest`,
  `collect_first_rest` and the new `step_type_collector`; `color=` on `plot()`.
  The frame has three new columns, `step_type`, `step_order` and `visit`.
- Fixed on the way: a single cell from an old HDF5 file gave no first rest,
  because `test_id` is 0 in its steps and the tester's id in its raw rows.

## Current state

Slices 2 and 3 are in one pull request, waiting for review.

## Remaining

- Maintainer reviews and merges. Then #352 can be closed.

## Decisions

- "First rest" means `step_type == "rest"`, not `ocvrlx_up` / `ocvrlx_down`.
  A flat wetting hold is `rest`. A drifting hold is a later slice.
- One curve per cell. The earliest rest in `datapoint_num_first` order wins
  across `test_id`s. Legacy tables use `point_first`. The raw `test_id`
  column is used when it is on the frame, even if the legacy schema
  attribute does not resolve.
- A later ustep that shares cycle and step number is excluded by the step
  row's first and last datapoint.
- This plot's matplotlib backend draws with matplotlib. It does not use the
  collected-plot seaborn stand-in. The function lives in
  `cellpy.collect.rest_plot` so a plotly plot does not import
  `cellpy.plotting`.
- `get_ocv` is unchanged.
- Jan, 2026-12-29: add a general name for the batch plot and keep
  `first_rest_collector`. `step_type_collector` is that name.
- On the cell, slices 2 and 3 extend `get_first_rest`. `CellpyCell` may not get more
  methods while it is being split up (`tests/test_cellpycell_size.py`).
- One line per cell with gaps between steps, not one line per step: much
  faster to draw when a test has many steps.
