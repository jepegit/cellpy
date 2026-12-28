# Incremental load protocol

**Issue:** [#779](https://github.com/jepegit/cellpy/issues/779)
**Status:** decided with the #779 plan.

## Context

Epic L needs an optional way for a loader to return rows since a marker.
Core `update_data` already trims overlap. The marker must not become a
cellpycore type.

## Decision

- Host `SupportsIncrementalLoad`, `LoadMarker`, and `IncrementalChunk` in
  cellpy `readers/instruments/contract.py`.
- `IncrementalChunk.new_raw` is a polars `DataFrame`, the same type as
  `LoaderResult.raw` and `update_data`'s `new_raw`.
- The protocol is methods-only, so `issubclass` works. It is not part of
  `InstrumentLoader`. Loaders that omit `load_since` stay valid.
- cellpycore is unchanged. Overlap trimming stays in `update_data`.

## Alternatives

- Put the protocol in cellpycore so `update_data` could take a marker.
  Rejected: the issue and the live-incremental design keep the contract
  between loaders and a future `CellpyCell.update()`.
- Use pandas for `new_raw` because some cellpy frames are still pandas.
  Rejected: the core merge primitive and the loader result are polars.

## Loaders that implement it (#780)

`arbin_res`, `arbin_sql`, `neware_txt`, `maccor_txt`. Every other shipped
loader stays full-read and does **not** match the protocol (`TxtLoader`
itself has the shared `_load_since_rows`, but only those two text loaders
expose `load_since`).

- `new_raw` is the frame `harmonize(parse())` yields for the rows read, so
  it has the same columns as `data.raw` on the harmonized load path and can
  go straight into `update_core_data`. `test_id` is stamped 0 by
  `harmonize`; the caller (`update()`, #164) re-stamps `active_test_id`.
- **Rewind to a cycle start.** `harmonize.normalize_reset_granularity`
  re-accumulates per-step capacity and rebases each cycle to start at 0
  using the *first row of the cycle*. A chunk that begins mid-cycle would be
  rebased against the wrong row without raising. So the marker a loader
  returns points at the first row of the last cycle it read, and the next
  call re-reads that cycle whole. The overlap is allowed by the contract and
  `update_data` keeps the new rows for it (`kept_raw = raw < r2_start`).
  Helper: `cellpy/readers/instruments/incremental.py::last_cycle_start`.
- **Marker field per source:** text loaders set `row_count` (file data rows
  before the re-read position; header lines are not counted); arbin sets
  `last_source_datapoint_num` (rows with a larger `Data_Point` are returned,
  via the existing `data_points` filter for `.res` and one extra `WHERE`
  clause for SQL Server). `byte_offset` is unused. `complete` is always
  `False`; none of these sources can tell a test has ended.
- `marker=None` or an all-`None` marker reads everything. A marker past
  the end gives an empty `new_raw` and the marker back unchanged (empty
  `new_raw` is a no-op for `update_core_data`).
- `load_since` clears the loader's parse cache (`_parsed_frame` /
  `_parsed_data`) so a later `loader()` never reuses a partial frame.
- A caller-made marker mid-cycle still reads the right rows, but the
  cycle-local rebase may differ from a full load. Only loader-made markers
  carry the equality guarantee.

## `CellpyCell.update()` (#164)

The public consumer of the protocol, in `cellpy/readers/cellreader.py`
(section "incremental refresh"). Returns `bool` (frames changed).

- **Change detection** compares a fresh `FileID(fid.full_name)` size and
  mtime with the stored `raw_data_files` entry (same stats
  `check_file_ids` uses). Databases (`is_db`) and unreadable stats always
  count as changed. `force=True` skips the check.
- **Loader recovery.** A cell loaded from a cellpy-file carries the config
  default tester; `data._provenance["source_type"]` (persisted) names the
  loader that read the raw. `update()` calls `set_instrument` from it (and
  forwards `**loader_kwargs`, e.g. `model=`, since the model is not
  persisted). Decision: no new cellpy-file field.
- **Marker without state.** The marker is not persisted either. When the
  cell has no in-memory `_load_marker`, `updating._marker_from_raw` derives one from
  `data.raw` with **both** seek fields filled (`row_count` = index of the
  first row of the last cycle; `last_source_datapoint_num` = the datapoint
  before it), so text and arbin loaders each find their field. Rewinding to
  the cycle start mirrors the loaders' own policy above. Alternative
  rejected: storing the marker in the cellpy-file (extra schema, and the
  derived one is exact for loader-made markers anyway).
- **Incremental path** only when: one raw file, `native_schema`,
  `config.reader.use_harmonized_raw`, and
  `isinstance(loader_class, SupportsIncrementalLoad)`. The chunk gets
  `test_id = active_test_id` and its dtypes cast to the existing raw's
  (`updating.align_dtypes`; harmonize can yield Int32 where raw has Int64), then
  goes through `updating.update_from_raw_rows` → `core.update_core_data` with the
  by-value inputs cellpy owns (`nom_cap_abs`, current factor, raw limits),
  `_add_summary_extras`, and `summaries.refresh_scaled_summary_columns`.
  `find_ir` follows whether the current summary has `ir_charge`.
- **No step table** (`auto_summary=False`, #1443): the incremental path calls
  `make_step_table()` on the loaded raw first, since core joins the new step
  rows to existing ones. The cell then gets steps and summary, as in the full
  reload. `append_raw` still only appends raw rows to a cell without a summary.
- **Fallback = full reload** on `ValueError` / `LoaderError` from the
  incremental path (typically core refusing a chunk whose start is at or
  before the first kept row, i.e. a single-cycle head), for multi-file
  cells, and for non-incremental loaders. `from_raw` on all recorded
  sources, then `meta_common` (deep copy), `cycle_mode`, and `cell_name`
  are restored before `make_step_table()` / `make_summary(find_ir=...)`.
- **What the user added** (#1433): the SOC and energy columns are detected on
  the old summary and made again after either path, `append_raw`, and
  re-applied counter resets (`cellpy/readers/summary_extras.py`). Their options live in
  `Data.summary_extra_options`, in memory only; a reopened cell gets the
  defaults with a warning. Alternative left for later: storing the options in
  `meta.json`. The full reload also keeps `external_links`, the set fields of
  `meta_test_dependent` and the test uuid. `exclude_step_types` is not kept
  (it was not before either), so the energies are remade without it, to match
  the capacities. Streaming keeps only some raw rows in memory
  (`Data.raw_is_reduced`), so it drops the energy columns with a warning.
- **FileID refresh** after either path: size / mtimes, `last_data_point`
  (max datapoint), `raw_data_files_length[-1]`. A second `update()` on the
  same file is then a no-op.
- `tests/incremental_support.incremental_update` (the #778 oracle) now
  delegates to `updating.update_from_raw_rows`, so the equality tests
  cover the shipped engine.

## `live.poll()` (#781)

`cellpy/utils/live.py`. A loop over `update()` with injectable `sleep`
(tests use a fake clock that grows the file on chosen ticks). Stop
conditions, checked before each sleep: `cell.source_complete` (set by
`update()` from `IncrementalChunk.complete`; no shipped loader sets it yet),
`until(cell)`, `max_polls`, `timeout`. `on_update(cell)` fires only on
ticks that changed the frames (and for the initial load when a path is
passed). Errors from `update`/`on_update` end the loop with
`stopped_by="error"` unless `raise_errors=True`; `KeyboardInterrupt` ends it
with `"interrupted"`. Run bookkeeping lives on `cell.poll_status`
(`PollStatus`). Only `model=` from the `get` kwargs is forwarded to
`update()` (the one loader kwarg that is not persisted).

`utils/processor.py` (thread-pool `cellpy.get` fan-out sketch) is deleted;
`batch.runner` already has `executor="threads"`. The `batch_core.py`
`lstrip` bug is moot: `utils/batch_tools/` is gone since batch v3.

## Batch live refresh (#782)

`cellpy/batch/facade.py`. `Batch.refresh(labels=None, raise_errors=False,
**update_kwargs) -> {label: bool | Exception}` calls `c.update()` on the
**loaded** cells of the lazy store only (a refresh never triggers a first
load) and clears the combined-summary cache when any cell changed.
`Batch.update(live=True, **kw)` is the spec'd spelling: it delegates to
`refresh` and returns the existing `BatchResult` unchanged (no reload, no
runner). `Batch.poll(...)` mirrors `live.poll` (same `PollStatus`, same
stop conditions; "complete" = every loaded cell has `source_complete`), and
on a changed tick rebuilds `summaries`, recomputes the QC `report()` into
`last_report`, and calls `on_update(batch, outcome)`. A failing cell ends
the poll with `stopped_by="error"` unless `raise_errors=True`. Persisting
refreshed cells to `.cellpy` is left to the caller (`c.save`); not folded
into `refresh`.

## `CellpyCell.append_raw()` (#1226)

A *new* raw file for the same test (next PEC export, resumed Arbin run),
not a grown one. Reads only files not yet in `data.raw_data_files`.

- **Recorded = same name, size and mtime.** Same name and full path with
  other stats raises `ValueError` (the history changed; rebuild, or
  `update()` for a growing last file). Same name in another folder is a new
  file.
- **Offsets** are the multi-file `from_raw` ones (`shift_continuation_raw`
  + `continuation_time_shift` in `readers/merger.py`, shared with
  `merge(mode="continuation")`): data points and
  cycles continue from the cell's max, test time shifts by the start-time
  difference. `start_datetime` coming back from a cellpy-file as an ISO
  string is parsed.
- **Row builder follows the base.** A base with `epoch_time_utc` came from
  a single-file harmonized load, so the new rows come from
  `harmonize(parse())` too; otherwise loader frame + `raw_to_native`, as
  in a multi-file `from_raw`. Column sets must then match (else
  `ValueError`). Base int columns are widened when the new rows need float
  (as `pd.concat` would) before `updating.align_dtypes`, which would otherwise
  truncate.
- **Steps / summary** via `updating.update_from_raw_rows` with
  `partition_col=datapoint_num`: the offset rows always start past the
  base, so core does a gap-append (no `source_datapoint_num` overlap
  trimming across files). Summary column order is kept.
- **Oracle:** `cellpy.get([f1..fN])` + `append_raw(fN+1)` ==
  `cellpy.get([f1..fN+1])` (raw / steps / summary, exact). From a
  single-file base, steps and summary are equal and raw carries the three
  harmonized extras.
- Alternatives rejected for this slice: streaming raw into
  `raw.parquet` row groups (the in-memory `Data` still holds the full raw,
  so it needs a lazy-raw design first), and a `mode="campaign"` flag (that is
  `c.merge(cellpy.get(new), mode="campaign")` already, reading only the new
  file).

The multi-file `from_raw` loop now collects the offset frames and calls
`pd.concat` once (was one concat per file, re-copying the merged frame).

## Bounded-memory build / append (`cellpy.readers.streaming`, #1226)

`build_cellpy_file(files, path, mode=...)` / `append_to_cellpy_file(path,
files, mode=...)`. No lazy `Data.raw`: the cell stays an ordinary in-memory
cell whose raw frame is *reduced*.

- **Fold with the existing paths.** Continuation = `append_raw([f])`;
  campaign = `merge(cellpy.get(f), mode="campaign")`. Parity with those is
  the contract (tests compare after a save/load round trip).
- **Spool after each file.** Rows past the kept prefix go to a parquet part
  file; `data.raw` shrinks to the *kept rows*: the last row of every
  `(test_id, cycle_num, step_num)` run, plus (continuation) the whole last
  cycle. That is all core reads from raw outside the rebuilt tail:
  `make_summary` selects the cycle-end data points (`datapoint_num_last` of
  each cycle's last step), `LastIRExtractor` takes the last row per
  `(test, cycle, step)` group, and `update_data`'s gap-append may rebuild
  the trailing step from its first data point (inside the last cycle). So
  `update_core_data` on the reduced raw rebuilds the full summary exactly.
- **Guard.** The kept prefix must survive the fold unchanged (checked on
  `datapoint_num`); `update_data` overlap trimming or a reorder raises
  `RuntimeError` instead of writing a wrong file.
- **Assembly.** `v9.save(raw_writer=...)` streams `raw.parquet` into the
  zip member (`ZipFile.open(..., "w", force_zip64=True)`); parts are read
  back in row groups and cast to `pa.unify_schemas(promote_options=
  "permissive")` (int → float as `pd.concat` would).
- **Append to an existing file** loads it with `load_raw=False` and copies
  the stored raw row group by row group (the zip member is `ZIP_STORED`, so
  seeks are cheap) while building the kept rows, then folds the new files.
- **`load_raw=False`** (v9 only): zero-row raw with the stored columns;
  `data._raw_source` makes `save` copy the raw member byte for byte. HDF5
  save of such a cell raises.
- Measured (`benchmarks/streaming_build_rss.py`, 36 synthetic Neware files,
  3.3 M rows): peak RSS 526 MiB streaming vs 2072 MiB in memory
  (continuation), 484 vs 1578 MiB (campaign); single file 370 MiB.
- Not done: a lazily loaded `Data.raw`; `max_raw_files_to_merge` default
  (streaming ignores it); the grown *last*
  file of a multi-file cell; `step_kwargs` / `summary_kwargs` in
  continuation mode (append path does not take them; raises).

### One file in chunks (`chunk_rows`, `pec_csv` only, PEC Phase B)

`build_cellpy_file(..., chunk_rows=n)` / `append_to_cellpy_file(...,
chunk_rows=n)` treat one export as a run of continuation files.

- **Chunks end at cycle ends.** `pec_csv.ChunkedRead` reads `n` rows at a
  time and hands on chunks cut at the last cycle start in them. Core's
  gap-append (`_trim_steps_for_overlap`) reopens only the last step, and
  only when the first new row continues it; PEC loops interleave two step
  numbers row by row, so a cut inside a cycle gave extra step rows on a
  real 1.3 M-row export. Cost: memory is `n` plus the longest cycle.
- **Whole-file context from a pre-pass** over the cycle and
  capacity/energy columns: the zero-based cycle shift
  (`cycle_number_not_zero` looks at the whole file) and, per capacity
  column, the largest magnitude that sets the forgotten-reset threshold
  (`harmonize.ResetState`, `PER_CYCLE` only).
- **Per-chunk pandas quirks pinned:** the datetime format is guessed once
  (`guess_datetime_format`, else `"mixed"`); an all-null chunk column is
  cast to the dtype the column has elsewhere (`ChunkedRead.conform`), and a
  real conflict raises (pointing at `passthrough_columns`).
- **Refused, not approximated:** rows with no cycle number (a whole read
  groups them into one NaN step across the file) and cycle numbers that
  come back in a later chunk. Both raise `LoaderError`.
- **Campaign:** each file is chunk-built into a sub-spool whose kept rows
  include each step's first row (`keep_step_starts`; `merge` maps steps to
  test ids through `datapoint_num_first`), merged, then the sub-spool's
  parts are renumbered (data point / cycle offsets, test id) and adopted.
- **Spool parts are one per chunk**, so row groups follow `n` (file ~11 %
  bigger at `n=50 000`); joining them to 250 000-row groups cost ~400 MiB
  at write time and was dropped.
- Measured (`benchmarks/pec_csv_rss.py`, peak RSS): 362 MiB export, whole
  build 2735 MiB, chunked 1166 MiB at `n=200 000` and 654 MiB at 50 000;
  4× synthetic (1444 MiB) 1313 / 785 MiB, core-only 694 / 594 MiB (whole
  core-only 2927 MiB). The rest is mostly allocator high-water marks
  (pandas, polars, arrow) and the per-chunk copies in the fold path.
- The interleaved-step limit is core's and also applies to `update()` /
  `append_raw` when a *file* boundary cuts a PEC loop (follow-up for
  cellpy-core).

## Link

Design §3 in `cellpy-design-and-development/active/cellpy2-live-incremental-design.md`.
Tests: `tests/test_load_since.py` (#780), `tests/test_cell_update.py` (#164),
`tests/test_live_poll.py` (#781), `tests/test_batch_live.py` (#782).
