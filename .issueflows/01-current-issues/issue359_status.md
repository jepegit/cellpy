# Issue #359 — status

- [x] Done

## Done

- `CellpyCell.cycle_opening` (`None` / `"charge"` / `"discharge"`, validated against
  core `StepDirection`), `cellpy.get(..., cycle_opening=)`, stored as a top-level v9
  `meta.json` key when set (`Data.cycle_opening`).
- `make_step_table` runs core `renumber_cycles` when set, writes `cycle_num` + the
  cumulative raw columns back, rebuilds steps through the cellpy path, drops a stale
  summary. No-op for an already-correct counter; idempotent.
- `update()` full-reloads (and keeps the setting); `append_raw()` rebuilds from the
  whole raw; `get(cellpy_file, cycle_opening=)` rebuilds when the value changes
  (refuses `load_raw=False`); streaming continuation / `chunk_rows` refuse it;
  `batch.load(..., cycle_opening=)` forwards it to every cell.
- Tests: `tests/test_cycle_opening.py` (17, essential). `uv run pytest -m essential`:
  1101 passed, 77 skipped.
- Docs: step-table guide section, `docs/agents/index.md`, AGENTS.md, HISTORY, design note
  `04-designs-and-guides/cycle-opening.md`, test registry rows.

## Decisions for the maintainer to check

See `04-designs-and-guides/cycle-opening.md`. Main ones: a separate `cycle_opening`
instead of a new `cycle_mode` spelling; stored on cellpy's `Data` (not the legacy meta
dataclass, which core pins); CE of a lone leading discharge left as `inf`.

## Remaining (not in this issue's scope; listed as follow-ups)

- Per-cell journal column / `CellSpec.cycle_opening`; optional config default;
  streaming continuation support.
- Δ-register row in the design repo (architecture plan §7): "opt-in, no default delta".
