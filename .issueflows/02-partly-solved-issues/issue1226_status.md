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

## Landed on master since the slices above (unreleased, after v2.1.6)

Checked 2026-12-04 against `origin/master` (`6876a09a`):

- #1233 `append_raw` (first slice).
- #1234 / #1235 streaming `build_cellpy_file` / `append_to_cellpy_file` /
  `load_raw=False` (second slice). No `max_raw_files_to_merge` cap on that path.
- #1238 PEC Phase A (`passthrough_columns`).
- #1240 / #1241 PEC Phase B (`chunk_rows`, PEC only). Chunked loading is not
  part of any loader protocol. That debt is recorded in the design repo
  (`CURRENT.md`, Stage 6 P0, not confirmed).

The "second slice" branch name and the "Phase B still to do" lines below are
history. Phase A and Phase B are merged.

## Remaining work

Plan home: `../cellpy-design-and-development/CURRENT.md`. J6
(`max_raw_files_to_merge`, default 20) is undecided.

- Real-data run on the 90 PEC fixtures (`cellpy/cellpy-pec-fixtures`, not
  reachable from the agent VM) to confirm the ~4 GiB acceptance number.
- cellpy-connectors has switched cell-level create/append/rebuild to
  `build_cellpy_file` / `append_to_cellpy_file` (its `batbase-results.md`).
  `passthrough_columns` and `chunk_rows` stay opt-in there.
- Lazy `Data.raw` (load on first access) — only `load_raw=False` so far.
- Single-file memory footprint: Phase A (#1238) and Phase B chunked reads
  (#1240 / #1241) are merged. Connectors still chooses `passthrough_columns`
  and `chunk_rows` (see cellpy-connectors `batbase-results.md`). Chunked
  reads are PEC-only.
- `config.reader.max_raw_files_to_merge` default (20) for in-memory `get`:
  maintainer decision; the error now points at `build_cellpy_file`.
- Multi-file `from_raw` raw columns (legacy loader + `to_native`) vs
  single-file harmonized (`mask` / `epoch_time_utc`, int widths).
- Grown last file in a multi-file cell (incremental `update()`); continuation
  streaming with `step_kwargs` / `summary_kwargs` (raises now).
