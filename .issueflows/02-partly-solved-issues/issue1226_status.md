# Issue #1226 — status

- [ ] Done

## What's done (first slice, branch `1226-incremental-raw-append`)

- `CellpyCell.append_raw(files)` appends new raw files to a cell (also one
  loaded from a `.cellpy`) reading only those files. Recorded files (name +
  size + mtime) are skipped; a recorded file whose stats changed raises.
  The result equals `cellpy.get([f1, ..., fN])` on raw / steps / summary
  (exact, column order included). From a single-file (harmonized) base,
  steps and summary are equal and raw keeps the harmonized extra columns.
  `max_raw_files_to_merge` caps new files per call, not the cell total.
- Multi-file `from_raw` concatenates once instead of per file. Output is
  identical to master (checked native + legacy, with and without `recalc`,
  plus file bookkeeping) and pinned by
  `test_multi_file_raw_matches_per_file_offsets`.
- Fixed while testing: the cellpy-file round trip returns `start_datetime`
  as an ISO string (now parsed). Base int columns are widened before
  `_align_dtypes` so float values in new rows are not truncated.
- Measured (41 PEC exports, 20k rows): full `cellpy.get` 1.56 s; load
  40-file `.cellpy` + `append_raw(1)` 0.27 s, identical frames.
- Tests: `tests/test_append_raw.py` (7, essential). The essential and full
  suites show the same failure set as master (all from the missing
  `mdbtools` / `libodbc` on the VM), with +7 passes.

## Remaining work

- Bounded-memory merge of ~90 files / 4 GiB: needs raw kept out of core
  (stream per-file frames into `raw.parquet` row groups, steps/summary per
  file + cumulative fix-up, lazy raw on load). The in-memory `Data` floor
  is the full raw today.
- Single-file memory footprint (~9–12x CSV for `pec_csv`): drop unused
  vendor columns, avoid harmonize / step-table copies.
- `config.reader.max_raw_files_to_merge` defaults to 20, so
  `cellpy.get(90 files)` is refused outright. Maintainer decision: raise the
  default or document `append_raw` as the way past it.
- Multi-file `from_raw` still uses the legacy loader + `to_native` per file
  (not `harmonize(parse())`), so a single-file and multi-file build differ
  in raw columns (`mask`, `test`, `epoch_time_utc`).
- Grown last file in a multi-file cell (incremental `update()`), and a
  `mode="campaign"` spelling on `append_raw` if wanted.
- Arbin `.res` path not exercised locally (no `mdbtools`); CI covers the
  shared offset code via `test_merge_continuation_matches_from_raw_list`.
