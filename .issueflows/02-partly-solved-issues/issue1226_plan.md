# Issue #1226 — plan (first slice)

The issue has three parts: bounded-memory multi-file merge, incremental
append into an existing `.cellpy`, and the single-file memory footprint. One
PR cannot do all three. This slice ships the incremental append and removes
the quadratic concat. Out-of-core work is left for later.

## Slice

1. `CellpyCell.append_raw(files, **loader_kwargs)`. It reads only files not
   recorded on the cell (name + size + mtime), offsets them like a
   multi-file `from_raw`, and refreshes steps / summary through
   `_update_from_raw_rows` (core `update_core_data`,
   `partition_col=datapoint_num`). Works after `cellpy.get(".cellpy")`.
   A recorded file that changed raises `ValueError`.
2. The multi-file `from_raw` collects the offset frames and calls `pd.concat`
   once. The offset arithmetic moves to `_shift_continuation_raw` /
   `_continuation_time_shift`, shared with `_append`.
3. Parity tests (`tests/test_append_raw.py`, essential). The oracle is
   `cellpy.get([f1..fN])`, using the PEC multi-test fixtures, and a
   loader spy checks that only the new file is read.
4. Docs: `docs/agents/index.md`, AGENTS.md "Using cellpy", HISTORY,
   design note in `incremental-load-protocol.md`, test registry.

## Not in this slice

- Streaming raw into `raw.parquet` row groups / lazy raw. Needed for "90
  files in bounded memory": the merged `Data` still holds the full raw.
- Single-file footprint (wide vendor columns, harmonize/step copies).
- `mode="campaign"` on `append_raw` (use
  `c.merge(cellpy.get(new), mode="campaign")`).
- Grown *earlier* file / grown last file in a multi-file cell (currently
  `ValueError`; `update()` still does a full reload for multi-file cells).

# Second slice — bounded-memory build / append

1. `cellpy.readers.streaming.build_cellpy_file(files, path, mode=...)`: fold
   each file with `append_raw` (continuation) or `merge(get(f),
   mode="campaign")`, spool the new raw rows to parquet parts, shrink
   `data.raw` to the rows core still reads (last row per
   `(test_id, cycle, step)` run + last cycle), stream `raw.parquet` into the
   zip via a new `v9.save(raw_writer=...)`.
2. `append_to_cellpy_file(path, files, mode=...)`: load with
   `load_raw=False`, copy the stored raw row group by row group while
   building the kept rows, fold only unrecorded files, save atomically.
3. `load_raw=False` on `cellpy.get` / `CellpyCell.load` / `v9.load` (raw-less
   cell; `save` copies the raw member).
4. Tests (`tests/test_streaming_build.py`, essential) against the in-memory
   paths, plus `benchmarks/streaming_build_rss.py` for peak RSS.
5. Docs: agents index, AGENTS.md, PEC example, HISTORY, design note.

Not in this slice: lazy `Data.raw`, connectors/BatBase switch-over, single-file
footprint, `max_raw_files_to_merge` default.
