# Issue #313 — plan

## Goal

Opt-in Ohm's-law internal resistance from the step table's first and last
potential and current, on steps and on the summary, without changing the
default summary or `find_ir`.

## Constraints

- Cellpy only. `CURRENT.md` (2026-12-04) drops the core-first
  `StepJumpIRExtractor` path for the 2.2.0 tag. `CycleCols` already reserves
  the summary names and cellpycore 0.2.7 does not fill them.
- Default behaviour unchanged. `calculate_ir` defaults to False.
- `ir_charge` / `ir_discharge` stay the tester-resistance columns.

### Prior art

- `cellpycore.extractors.LastIRExtractor` / `find_ir` — tester
  `internal_resistance` of the last charge and discharge step. Coexist.
- `CellpyCell.add_soc` — opt-in summary columns, rebuilt by `refresh_after`
  when present. Mirror that shape.
- Step columns `potential_first` / `potential_last` / `current_first` /
  `current_last` (legacy `voltage_*`). Reuse; do not re-read raw.

## Approach

1. `cellpy.utils.step_ir.add_step_ir_frames` computes
   `R = (V_after - V_before) / (I_after - I_before)` against the immediate
   rest-like neighbour (`rest`, `ocvrlx_up`, `ocvrlx_down`), per step-table
   `test_id`, in time order.
2. Charge family includes `cv_charge`, `taper_charge`, `charge_cv` (and the
   discharge twins) so a CCCV end jump is the step that meets the rest.
3. Summary: first finite `ir_start` and last finite `ir_end` per cycle.
   Join on `test_id` only when the summary ids match the step table.
4. `CellpyCell.add_step_ir` and `make_summary(calculate_ir=True)`.

## Files to touch

- `src/cellpy/utils/step_ir.py` — the estimate.
- `src/cellpy/readers/cellreader.py` — `add_step_ir`, `calculate_ir`, refresh.
- `tests/test_step_ir.py` — synthetic cases plus one essential opt-in check.
- Docs: `docs/guides/step_table.md`, `docs/reference/summary_columns.md`,
  `docs/fundamentals/glossary.md`, `docs/agents/index.md`, `AGENTS.md`,
  `HISTORY.md`.
- This note: `04-designs-and-guides/step-ir.md`.

## Test strategy

`uv run pytest tests/test_step_ir.py` and `uv run pytest -m essential`.

## Open questions

None left for this slice. Streaming continuation still rejects
`summary_kwargs` other than `find_ir`; `calculate_ir` there raises on
purpose, same as every other extra summary keyword.
