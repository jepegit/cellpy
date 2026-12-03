# Issue #1226 — status

- [ ] Done

## What's done

### First slice (PR #1233, merged)

- `CellpyCell.append_raw(files)` appends new raw files to a cell (also one
  loaded from a `.cellpy`) reading only those files. Recorded files (name +
  size + mtime) are skipped; a recorded file whose stats changed raises.
  The result equals `cellpy.get([f1, ..., fN])` on raw / steps / summary.
- Multi-file `from_raw` concatenates once instead of per file.
- Tests: `tests/test_append_raw.py` (7, essential).

### Second slice (branch `cursor/streaming-cellpy-build-a205`)

- `cellpy.readers.streaming.build_cellpy_file(files, path, mode=...)` writes
  a v9 `.cellpy` from many raw files without holding the merged raw. Each
  file is folded with the in-memory path (`append_raw` for
  `mode="continuation"`, `merge(cellpy.get(f), mode="campaign")` for
  `mode="campaign"`); the new raw rows then go to parquet part files and
  `data.raw` shrinks to the rows core still reads (last row of every
  `(test_id, cycle, step)` run + the last cycle in continuation). `raw.parquet`
  is streamed from the parts into the zip (`v9.save(raw_writer=...)`).
  No `max_raw_files_to_merge` cap.
- `append_to_cellpy_file(path, files, mode=...)`: adds only unrecorded files to
  an existing v9 file; its raw is copied row group by row group (never loaded
  whole). Atomic replace (or `out=`).
- `cellpy.get(path, load_raw=False)` / `CellpyCell.load(load_raw=False)`
  (v9 only): steps / summary / meta without raw rows; `save` copies the raw
  member from the source file; HDF5 save of such a cell raises.
- Parity (after save/load on both sides): continuation == `get(f1)` +
  `append_raw(rest)` exact on raw/steps/summary for PEC, Neware split mid-step
  and Arbin `.res`; steps/summary == multi-file `get` (values; steps key
  sorted). Campaign == per-file `merge(..., mode="campaign")` exact.
- Measured, `benchmarks/streaming_build_rss.py --files 36 --copies 10`
  (3.3 M rows, 665 MiB CSV, synthetic Neware): peak RSS streaming 526 MiB vs
  in-memory 2072 MiB (continuation), 484 vs 1578 MiB (campaign); single file
  ~370 MiB; append of one file to the 36-file `.cellpy` 619 MiB / 3 s.
  At 12 files streaming was 473 MiB, so growth is ~3 MiB per file.
- Tests: `tests/test_streaming_build.py` (13, essential). Essential suite on
  the VM (with `mdbtools`): 1023 passed; only the two ODBC collection errors
  that master has too.

## Remaining work

- Real-data run on the 90 PEC fixtures (`cellpy/cellpy-pec-fixtures`, not
  reachable from the agent VM) to confirm the ~4 GiB acceptance number.
- `cellpy-connectors` / BatBase: switch `load_merged_cell(..., mode="rebuild")`
  (one `get` + `campaign_fold` per file, full raw in RAM) to
  `build_cellpy_file(..., mode="campaign")` and append to
  `append_to_cellpy_file`. Lives in the connectors repo.
- Lazy `Data.raw` (load on first access) — only `load_raw=False` so far.
- Single-file memory footprint (~9–12x CSV for `pec_csv`): Phase A done on
  `cursor/pec-csv-footprint-phase-a-74d9` (one read, no pandas/polars
  ping-pong, schema-only core copy, opt-in `passthrough_columns=[]`). 362 MiB
  export: 3.8 → 2.7 GiB default, 0.9 GiB core-only; 1.4 GiB synthetic: 2.9 GiB
  core-only (`benchmarks/pec_csv_rss.py`). Left: Phase B chunked single-file
  spool, and connectors passing `passthrough_columns=[]` for big files.
- `config.reader.max_raw_files_to_merge` default (20) for in-memory `get`:
  maintainer decision; the error now points at `build_cellpy_file`.
- Multi-file `from_raw` raw columns (legacy loader + `to_native`) vs
  single-file harmonized (`mask` / `epoch_time_utc`, int widths).
- Grown last file in a multi-file cell (incremental `update()`); continuation
  streaming with `step_kwargs` / `summary_kwargs` (raises now).
