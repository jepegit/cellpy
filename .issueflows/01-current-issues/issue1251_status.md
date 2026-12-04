# Issue #1251 — status

- [ ] Done

## What's done

- `cellpy.get(..., chunk_rows=n)` is a real argument. It loads raw `pec_csv`
  files through `build_cellpy_file` and returns the cell (full raw, steps,
  summary). `chunk_rows=None` is the old path.
- Fail fast: another instrument, a `.cellpy` file, no raw file,
  `load_raw=False`, `step_kwargs` (`usteps`), `summary_kwargs` other than
  `find_ir`, a non-positive `chunk_rows`, and `cycle_opening`.
- `max_raw_files_to_merge` still caps an in-memory `get`. The chunked path
  is not capped.
- One file matches `cellpy.get` without `chunk_rows` (raw, steps, summary,
  file records, `custom_info`). Several files match `get(first)` +
  `append_raw`, and steps/summary match a multi-file `get`.
- Docs: `docs/agents/index.md`, `AGENTS.md`, `docs/examples/09_loading_pec_data.md`,
  `docs/guides/step_table.md`, `HISTORY.md`.
- `uv run pytest -m essential`: 1114 passed, 77 skipped.

## Current state

Implementation is on `1251-chunk-rows-on-get`. Not merged.

## Remaining

- Maintainer review and merge. Do not move these files until then.

## Decisions

- `batch.load` does not take `chunk_rows`. Unknown `load()` kwargs go to the
  database reader, and a later `load` prefers an existing `.cellpy`, which
  must reject `chunk_rows`. `Batch.update(chunk_rows=)` already forwards
  loader kwargs and then fails fast on a `.cellpy` cell.
- The returned cell holds the full frames. The CSV parse is what stays
  bounded. A file too big to hold as a cell still uses `build_cellpy_file`
  and `load_raw=False`.
- v9 does not store loader `custom_info`. The chunked `get` copies it off
  the in-memory builder cell (`_keep_cell`) so `pec_metadata` survives.
- `tests/test_soc.py::test_pec_chunk_aligned_soc_matches_whole_file` already
  calls `cellpy.get(..., chunk_rows=)`. It stays skipped here: the private
  PEC fixtures are not on this machine. No code change.
