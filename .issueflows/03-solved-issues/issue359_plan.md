# Issue #359 — plan (cellpy side of Stage 5 S3)

Core half is released: `cellpycore.renumber_cycles(data, schema, opening=StepDirection.X)`
(core#153, `cellpycore==0.2.7`). This PR wires it into cellpy, opt-in, default off.

## Decision: a separate `cycle_opening` setting, not a new `cycle_mode` spelling

Core's design note suggested a `cycle_mode` variant (e.g. `"full_cell_discharge_first"`).
In cellpy, `cycle_mode` is a free string compared in many places: core maps it to
`TestMode` and logs a warning for unknown values, ICA's direction labels fall back to
`"anode"` for unknown values, plotting and `capacity_curves` test `== "anode"`. A new
spelling would need edits in all of them plus a core release. Core itself kept polarity
(`TestMode`) and half-cycle ordering (`StepDirection`) as two axes, so cellpy mirrors that:

- `cycle_mode` stays as it is (polarity: which capacity is the CE numerator).
- New `cycle_opening`: `None` (default, trust the cycler's counter), `"charge"` or
  `"discharge"` (renumber so every cycle opens with that direction).

## Slice

1. `CellpyMetaIndividualTest.cycle_opening: Optional[str] = None` (saved in `.cellpy`
   meta; older files read as `None`). `CellpyCell.cycle_opening` property (validated
   against `StepDirection`, `ValueError` otherwise), mirroring `cycle_mode`.
2. `CellpyCell.make_step_table`: after the normal table, if `cycle_opening` is set (and
   not `from_data_point`), call core `renumber_cycles` on the schema columns of `raw` +
   the fresh step table; write `cycle_num` and the cumulative capacity / energy columns
   back onto `data.raw`; rebuild the step table through the normal cellpy path (C-rate,
   spec info). Already-correct counters are a no-op. Native schema only (`ValueError` on
   the legacy schema).
3. `cellpy.get(..., cycle_opening=None)`: raw path sets it before `make_step_table`;
   `.cellpy` path re-makes steps + summary when the value changes (needs raw rows).
   Batch: `batch.load(..., cycle_opening="charge")` already forwards unknown keywords to
   `cellpy.get`.
4. Live / append paths:
   - `update()`: keeps `cycle_opening` across a full reload; skips the incremental path
     (appended rows carry the cycler's counter) when it is set.
   - `append_raw()`: after folding, rebuilds steps + summary so the new rows are renumbered.
   - `streaming.build_cellpy_file` / `append_to_cellpy_file`: only part of the raw is in
     memory, so continuation / `chunk_rows` with `cycle_opening` raise `ValueError`
     (campaign mode works per file).
5. Tests `tests/test_cycle_opening.py` (essential): default off equals today's frames;
   `neware_uio.csv` (`[D…C]` per cycler cycle) with `"charge"` gives `[D] [C D]… [C]`,
   capacities conserved and paired as expected; `pec.csv` is a no-op; `.cellpy` round trip;
   `get(cellpy_file, cycle_opening=…)`; `update()` keeps the renumbering; guards.
   Loader goldens: `meta.json` gains `"cycle_opening": null`.
6. Docs: `docs/agents/index.md`, AGENTS.md "Using cellpy", HISTORY, a how-to section,
   design note `.issueflows/04-designs-and-guides/cycle-opening.md` (decision + Δ verdict).

## Δ / comparator

Opt-in with default `None`, so no default number changes and the golden / parity oracles
need no exception. The Δ-register row (design repo, architecture plan §7) is "opt-in
convention change, no default delta"; recorded in the design note and the PR for the
coordinator to copy.

## Not in this slice

- Journal column / `CellSpec` field for per-cell `cycle_opening` in batch.
- A config default (`reader.cycle_opening`).
- `cycle_opening` in streaming continuation / chunked builds.
- Keeping the cycler's original counter in a second raw column (core spec said no).
