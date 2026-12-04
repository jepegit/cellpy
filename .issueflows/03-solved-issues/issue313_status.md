# Issue #313 — status

- [x] Done

## Done

- Opt-in step-jump IR in `cellpy.utils.step_ir` and `CellpyCell.add_step_ir`.
  `make_summary(calculate_ir=True)` and
  `cellpy.get(..., summary_kwargs={"calculate_ir": True})` run it.
  Default summary is unchanged. `find_ir` / `ir_charge` / `ir_discharge`
  are unchanged.
- Tests: `tests/test_step_ir.py` (13). `uv run pytest -m essential`:
  1115 passed, 77 skipped.
- Docs: step-table guide, summary-columns page, glossary, `docs/agents/index.md`,
  `AGENTS.md`, `HISTORY.md`. Design note
  `.issueflows/04-designs-and-guides/step-ir.md`.

## Decisions for the maintainer to check

See `.issueflows/04-designs-and-guides/step-ir.md`. Main ones: cellpy-side
instead of a core extractor; opt-in; CV/taper count with charge/discharge;
rest includes `ocvrlx_up` / `ocvrlx_down`; an `ir` pulse between the steps
blocks that side; summary `test_id` joins only when it matches the step
table's grouping key.

## Remaining

- Streaming continuation / `chunk_rows` still reject `summary_kwargs` other
  than `find_ir`, so `calculate_ir` raises there. Same rule as today.
- No curve fit. No change to `find_ir`.
