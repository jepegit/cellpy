# Issue #1255 — plan

Branch: `1255-cell-name-on-get`. Repo: `jepegit/cellpy`.

The assignment already asks to implement this approach. No separate approval stop.

## Goal

`cellpy.get(..., cell_name="SAL_010")` stores that name on an empty cell, a raw
file, and a `.cellpy` file. The keyword is not forwarded. Omitting it keeps
the filename stem. `build_cellpy_file(..., cell_name=)` writes the same name.

## Constraints

- KISS: one parameter on `get`, applied after load. Do not change the
  `cell_name` setter (a later assignment still fills `data.cell_name` only
  when that field is empty).
- `None` means "not given". A string, including an empty one, is the name.
- Toolchain: `uv run`. No new dependencies. No `HISTORY.md` edit; the
  changelog bullet is a commit trailer.

## Approach

1. Add `cell_name=None` to `cellpy.get` so it is no longer in `**kwargs`.
2. After each successful return (empty, cellpy file, chunked, raw), write
   the session name and `data.cell_name` when the cell already has data.
   An empty cell has no `Data`; the session name is enough for `c.cell_name`.
3. `build_cellpy_file` already forwards `**get_kwargs` and saves `cell.data`,
   so the stored name lands in the v9 file without a second path.
4. Tests in `tests/test_cell_name_get.py` (`@pytest.mark.essential`).
5. Docs: `docs/agents/index.md`, the agent quick facts in `AGENTS.md`, and
   the `build_cellpy_file` docstring.
