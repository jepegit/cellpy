# Issue #1255 — status

- [x] Done

## What's done

- `cellpy.get(..., cell_name=)` is a real argument. It sets the session name
  and, when the cell has data, `data.cell_name`.
- Applied after load, so it replaces the filename stem on a raw file and a
  `.cellpy` file. A saved v9 file reopens with that name.
- The keyword is not forwarded to `set_instrument`, `from_raw`, or `load`.
- Omitting it leaves the filename-based name.
- `build_cellpy_file(..., cell_name=)` writes a file that opens with that name,
  because it calls `get` and saves `cell.data`.
- An empty `get` (no file, no `initialize`) has no `Data`; `c.cell_name` is
  still the given name. `initialize=True` stores it on `data` as well.
- Docs: `docs/agents/index.md`, `AGENTS.md`, `build_cellpy_file` docstring.
- Changelog trailer on the commit. `HISTORY.md` not edited.

## Current state

Fix is on branch `1255-cell-name-on-get`. `uv run pytest -m essential`:
1133 passed, 77 skipped. Not merged.

## Remaining

- Maintainer merges the pull request.

## Decisions

- The `cell_name` setter is unchanged. `get` writes `data.cell_name`
  directly so an explicit name replaces one already taken from the file.
- `set_instrument(..., cell_name=)` is unchanged. The PEC loader still
  accepts and ignores unknown constructor kwargs. `get` simply does not
  forward the keyword.
- `cell_name` is not added to `instrument_meta_schema`. That catalog is
  still the numeric / cycle-mode knobs.
