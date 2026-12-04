# Issue #1251: cellpy.get should load large PEC files with chunk_rows

Source: https://github.com/jepegit/cellpy/issues/1251

## Original issue text

`cellpy.get(..., chunk_rows=N)` is ignored. The loader accepts `**kwargs` and drops unknown names, so a chunk size never reaches the PEC reader. Chunked reads work only through `build_cellpy_file` / `append_to_cellpy_file`.

A large PEC export should load with the same call researchers already use:

```python
c = cellpy.get(path, instrument="pec_csv", chunk_rows=200_000)
```

### Expected

- `chunk_rows` is a real argument of `cellpy.get`, not a silent loader extra.
- When it is set, the load goes through the streaming builder (`build_cellpy_file`), so the CSV is read in cycle-aligned chunks and peak memory during the read follows `chunk_rows` rather than the whole file.
- The returned cell's raw, steps, and summary match `cellpy.get` without `chunk_rows` (one `pec_csv` file; multi-file continuation matches the streaming builder's continuation frames, which match steps and summary of a multi-file `get`).
- Anything that cannot chunk fails immediately with `ValueError`: an instrument other than `pec_csv`, a non-positive `chunk_rows`, `step_kwargs` (including `usteps`), `summary_kwargs` other than `find_ir`, and `cycle_opening` together with `chunk_rows`.
- `config.reader.max_raw_files_to_merge` still caps an in-memory `get`. The chunked path is not capped, same as `build_cellpy_file`.
- `batch.load` is left unchanged unless forwarding `chunk_rows` is a one-line pass-through with no interaction with the cellpy-vs-raw source preference.

### Acceptance

- Tests: chunked `cellpy.get` vs non-chunked on the PEC fixtures; `ValueError` for a non-chunkable instrument; the file-count cap does not apply; existing `usteps` / `cycle_opening` refusals still raise.
- `tests/test_soc.py::test_pec_chunk_aligned_soc_matches_whole_file` exercises this path when the private PEC fixtures are present.
- Docs: `docs/agents/index.md`, the agent quick facts in `AGENTS.md`, the PEC loading guide, and `HISTORY.md`.
