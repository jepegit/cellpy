# Cycle opening — renumbering discharge-first cycles

**Status:** merged in [#1244](https://github.com/jepegit/cellpy/pull/1244) on 2026-12-04
(closes #359). Default stays `None` (off), so existing files and numbers do not change.
The decisions below are the ones that shipped.

Issue: [#359](https://github.com/jepegit/cellpy/issues/359) (Stage 5 S3). Core half:
cellpy/cellpy-core#153 (`summarizers.renumber_cycles`, `config.StepDirection`),
released in `cellpycore==0.2.7`. Core design note:
`../cellpy-core/.issueflows/04-designs-and-guides/cycle-renumbering.md`.

## Context

A full cell started with a discharge gets a tester counter of `[D C][D C]…` or
`[D C D][C D]…`, so the coulombic efficiency and curve extraction pair the wrong
half-cycles. Core ships an opt-in `renumber_cycles(data, schema, opening=…)` that
rewrites `raw.cycle_num` and the cycle-cumulative raw columns, rebuilds the step
table and drops the summary.

## Decisions

1. **Separate setting `cycle_opening`, not a new `cycle_mode` spelling.** Core's note
   suggested `cycle_mode="full_cell_discharge_first"`. In cellpy, `cycle_mode` is a free
   string read in many places: core maps it to `TestMode` and logs a warning for unknown
   values, ICA's direction labels fall back to `"anode"` for unknown values, and plotting
   and `capacity_curves` compare against `"anode"`. A new spelling would need edits in all
   of them plus a core release. Core kept polarity (`TestMode`) and ordering
   (`StepDirection`) as two axes, and cellpy does the same: `cycle_mode` = CE convention,
   `cycle_opening` = `None` / `"charge"` / `"discharge"`.
2. **Default `None` (off).** It is opt-in, so no default number changes. It needs no
   feature flag beyond the keyword.
3. **Applied inside `CellpyCell.make_step_table`.** It runs after the normal table: core
   `renumber_cycles` gets the schema columns of `raw` (`_core_raw`) plus a row index and
   the fresh steps. `cycle_num` and the four `cumulative_*` columns are written back by
   row position, so passthrough columns never cross the seam. If anything changed, the
   step table is rebuilt through the normal cellpy path (C-rate, spec `info`) and a stale
   summary is dropped. An already-correct counter is a no-op, and running it again is
   idempotent. Core's own rebuilt step table is discarded: one extra step-table build,
   paid only when renumbering is on.
4. **Stored on cellpy's `Data`, not on the legacy meta dataclass.** A field on
   `CellpyMetaIndividualTest` breaks `cellpycore.legacy.meta_mapping`'s pinned field
   inventory (core-owned, `tests/test_core_meta_mapping_contract.py`). v9 `meta.json` is
   built from core `TestMeta` records anyway. So `Data.cycle_opening` is written as a
   top-level `meta.json` key **only when set**. Files without it, and all goldens, are
   unchanged. It is one value per cell; on a merged multi-test cell it applies to every
   test. Legacy HDF5 files do not store it.
5. **Live / append paths.**
   - `update()` skips the incremental path when it is set, because new rows carry the
     tester's counter. It does a full reload and keeps `cycle_opening` like `cycle_mode`.
   - `append_raw()` rebuilds steps + summary from the whole raw after folding. The result
     equals `cellpy.get([f1..fN], cycle_opening=…)`.
   - `streaming.build_cellpy_file` / `append_to_cellpy_file` hold only the raw tail in
     continuation folds and `chunk_rows` reads, so they raise `ValueError`. Campaign mode
     renumbers each file on its own (an append inherits the file's value). An append whose
     files are all recorded already stays a no-op (returns `[]`) and does not raise.
   - `make_step_table(usteps=True)` raises before building anything, so the cell keeps
     its step table (core also refuses ustep tables, but only after cellpy stored one).
6. **`get(cellpy_file, cycle_opening=…)` rebuilds** steps + summary when the value
   differs from the stored one. It raises with `load_raw=False`. Going back to `None` on
   a renumbered file needs a reload from raw, because the tester's counter is not kept
   (core spec: one `cycle_num`, repaired).
7. **Batch:** `batch.load(..., cycle_opening=…)` is routed to `update()` →
   `loader_kwargs` → `cellpy.get`. There is no journal column yet.
8. **CE of a lone leading discharge is `inf`** (no charge in cycle 1, NORMAL convention).
   It is left as core computes it. The default path already gives `inf` for any
   zero-charge cycle, and `cumulated_coulombic_efficiency` follows it.

## Δ register / comparator

Opt-in with default `None`: the default path and every golden / parity oracle are
unchanged, so no comparator exception is needed. Suggested Δ row for the design repo
(architecture plan §7): "S3 discharge-first renumbering — opt-in `cycle_opening`;
verdict: no default delta; with it set, cycle numbers, CE pairing and cycle count
change by design."

## Alternatives considered

- New `cycle_mode` value: rejected (decision 1).
- Public `renumber_cycles()` method on `CellpyCell`: not needed. Set the property and
  call `make_step_table()`, so one code path keeps `update()` / `append_raw()` / reload
  consistent.
- Second raw column with the tester's counter: rejected by the core spec. The raw file
  is the undo.

## Follow-ups

- Journal column / `CellSpec.cycle_opening` for per-cell batch values.
- Optional `config.reader.cycle_opening` default.
- Streaming continuation support (needs a whole-test pass over the spooled raw).
