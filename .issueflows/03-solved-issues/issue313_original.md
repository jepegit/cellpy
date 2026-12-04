# Issue #313: Estimate internal resistance at start and end of (dis)charge

Source: https://github.com/jepegit/cellpy/issues/313
Labels: `new feature`, `v2`, `cellpy2-stage5` · Milestone: `v.2.2` (Stage 5 item S1)

## Original issue text

Based on the potential drop/jump at the end/start of (dis)charge, the internal
resistance should be calculated and reported in the `steps` DataFrame and
possibly in the `summary` DataFrame.

A simple estimation: the potential change between the last point of a preceding
rest and the first point of a charge or discharge, and Ohm's law. The same at
the end of the (dis)charge and the first point of the following rest. Columns:
`ir_start` / `ir_end` on steps, and `ir_start_charge`, `ir_start_discharge`,
`ir_end_charge`, `ir_end_discharge` on the summary. Relaxation and OCV
potentials from the first and last potential of the following rest can be
added the same way.

The fitting-and-extrapolation alternative was deferred. `_ir_to_summary()` is
the Maccor/tester resistance path and should stay.

## Later comments

- jepegit (2024-06-28): keep the first implementation simple; tester IR and
  post-processed IR may both need columns.
- morrowrasmus (2024-07-31): prefer summary-only, opt-in `calculate_ir`,
  names with a `_calculated` suffix, do not touch `find_ir`.
- jepegit (2026-07-08): implement as an extractor sent to cellpy-core.

## How this was scoped for 2.2.0

`cellpy-design-and-development/CURRENT.md` (2026-12-04): a small cellpy-side
addition. The core extractor plus cellpycore 0.2.8 is not required for this
tag. Column names follow the issue and the reserved `CycleCols` fields, not
the `_calculated` suffix. Opt-in, so the default summary does not change.
