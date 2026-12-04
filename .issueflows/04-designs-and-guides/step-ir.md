# Step-jump internal resistance (#313)

Stage 5 S1. Cellpy-side, opt-in. No cellpy-core release.

## Decision

`CURRENT.md` (2026-12-04) says the older `StepJumpIRExtractor` plus a
cellpycore 0.2.8 release is not required for the 2.2.0 tag. The step table
already stores potential and current at the first and last point of each
step. This estimate uses those columns.

Default `make_summary` / `cellpy.get` output is unchanged. `find_ir` still
copies the tester's own resistance into `ir_charge` / `ir_discharge`.

## Formula

For a charge or discharge step (including `cv_*`, `taper_*`, and `*_cv`),
the neighbour is the immediately previous or next step in time, within one
step-table `test_id`, of type `rest`, `ocvrlx_up`, or `ocvrlx_down`.

`R = (V_after - V_before) / (I_after - I_before)`.

A zero or non-finite current change is missing. An `ir` pulse, or any other
step, between the polarization step and the rest leaves that side missing.

## Columns

Step table: `ir_start`, `ir_end`, `relaxation_potential` (first potential of
the following rest), `open_circuit_potential` (last potential of that rest).

Summary, names already reserved on `CycleCols`: `ir_start_charge`,
`ir_end_charge`, `ir_start_discharge`, `ir_end_discharge`,
`relaxation_potential_{charge,discharge}`,
`open_circuit_potential_{charge,discharge}`.

Per cycle, `ir_start_*` is the first finite jump of that family and
`ir_end_*` plus the two potentials come from the last finite jump.
Summary `test_id` is a join key only when it matches the step table's
grouping key. A lab test id on an older summary is not that key.

## API

`c.add_step_ir()`, or `make_summary(calculate_ir=True)`, or
`cellpy.get(..., summary_kwargs={"calculate_ir": True})`.
`make_step_table()` drops the step columns. `refresh_after` rebuilds the
summary columns when the step columns are already there.

Streaming continuation still rejects `summary_kwargs` other than `find_ir`.
`calculate_ir` on that path raises, same as any other extra summary keyword.
