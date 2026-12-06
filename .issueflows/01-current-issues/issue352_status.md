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

## Current state

Slice 1 is on the branch. Not merged. The GitHub issue stays open.

`MPLBACKEND=Agg uv run pytest -m essential`: 1228 passed, 1 skipped,
2 xfailed, 1 xpassed. `uv run pytest tests/test_first_rest.py`: 13 passed
(plotly and matplotlib plots included).

## Remaining

- Maintainer merges the slice 1 pull request. It ships in 2.2.1 or 2.2.2.
- Slice 2: name the step type, still the first step of that type.
- Slice 3: every step of that type, cell and batch.
- Milestone stays `v.2.2`. Do not close #352 until those slices land.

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
