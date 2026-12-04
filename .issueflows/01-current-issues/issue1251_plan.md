# Issue #1251 — plan

Branch: `1251-chunk-rows-on-get`. Repo: `jepegit/cellpy`.

The assignment already asks to implement this approach. No separate approval stop.

## Goal

`cellpy.get(..., chunk_rows=N)` reads PEC CSV exports through the streaming
builder and returns a cell whose raw, steps, and summary match a non-chunked
load. Any instrument that cannot chunk raises `ValueError`.

## Constraints

- KISS: reuse `build_cellpy_file`. Do not grow a second chunk folder.
- `chunk_rows=None` (the default) stays the current `get` path.
- Existing refusals stay: non-`pec_csv`, bad `chunk_rows`, `step_kwargs`
  (`usteps`), `summary_kwargs` other than `find_ir`, `cycle_opening`.
- `max_raw_files_to_merge` still caps an in-memory `get`. The chunked path
  does not, because it is `build_cellpy_file`.
- Toolchain: `uv run`. No new dependencies.

### Prior art

- `streaming.build_cellpy_file` / `_check_chunk_rows` / `_check_cycle_opening`
  (`src/cellpy/readers/streaming.py`): the chunked PEC read, the refusals, and
  the uncapped file count. Mirror: `get` calls this, it does not reimplement it.
- `pec_csv.ChunkedRead`: loader keyword is `chunked=`, not `chunk_rows`. That
  is why `get(..., chunk_rows=)` is ignored today (`loader` takes `**kwargs`).
- `tests/test_pec_chunked.py`: oracle is the same build without `chunk_rows`.
  One export also matches `cellpy.get` after a save/load.
- `tests/test_soc.py::test_pec_chunk_aligned_soc_matches_whole_file`: already
  calls `cellpy.get(..., chunk_rows=)`. Skipped unless private PEC fixtures
  are on disk (`needs_pec`). No code change if the new path matches.
- `CellpyCell.from_raw`: enforces `max_raw_files_to_merge`. The chunked path
  must not go through it for the top-level load.

## Approach

1. Add `chunk_rows=None` to `cellpy.get`. Pop it out of `**kwargs` so the
   loader cannot swallow it.
2. When it is set and the call would load a `.cellpy` file, or there is no
   raw file, raise `ValueError`.
3. Otherwise call `build_cellpy_file` on a temporary `.cellpy` (same checks:
   instrument, `usteps`, `cycle_opening`, positive `chunk_rows`) and open
   that file with `get` so the returned cell holds full raw, steps, and
   summary. Delete the temp file. Point `loaded_from` back at the raw files.
4. The CSV parse stays bounded by `chunk_rows`. The returned cell then holds
   the canonical frames, same as a normal `get`. A file too big to hold as a
   cell still uses `build_cellpy_file` + `load_raw=False`.
5. If an external metadata `source` resolved a record, apply it after the
   load (explicit keywords win) and remake steps and summary. Same order as
   a normal raw `get`.
6. Leave `batch.load`. Unknown `load()` kwargs go to the database reader, and
   a second `load` prefers an existing `.cellpy`, which must reject
   `chunk_rows`. `Batch.update(chunk_rows=)` already forwards loader kwargs;
   that path fails fast on a `.cellpy` cell.

## Files to touch

- `src/cellpy/readers/cellreader.py` — argument, route, errors.
- `tests/test_pec_chunked.py` — match, non-PEC error, cap, refusals.
- `docs/agents/index.md`, `AGENTS.md`, `docs/examples/09_loading_pec_data.md`,
  `docs/guides/step_table.md`, `HISTORY.md`.
- `.issueflows/04-designs-and-guides/test-registry.md` — new essential rows.

## Test strategy

`uv run pytest tests/test_pec_chunked.py tests/test_soc.py -q` then
`uv run pytest -m essential`.

## Open questions

- None for this change. `batch.load` stays as decided above.
