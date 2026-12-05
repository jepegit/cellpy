# Issue #1255: cellpy.get has no cell_name keyword

Source: https://github.com/jepegit/cellpy/issues/1255

## Original issue text

`cellpy.get` has no `cell_name` parameter. Passing `cell_name=` does not name the cell.

`inspect.signature(cellpy.get)` has no `cell_name`. The value is dropped:

- `cellpy.get(testing=True, cell_name="SAL_010")` returns a cell whose `cell_name` is `None`. Nothing in that path reads `**kwargs`.
- `cellpy.get(raw_file, cell_name="SAL_010")` invents the name from the file stem. The keyword is forwarded to the instrument loader (`from_raw(..., **kwargs)`), and loaders that take `**kwargs` ignore it.
- `CellpyCell.set_instrument("pec_csv", cell_name="SAL_010")` does not raise. The PEC loader constructor takes `**kwargs` and does not set a name, so `cell.cell_name` stays `None`. `cellpy.get("missing.csv", instrument="pec_csv", cell_name="SAL_010")` then fails with `NoDataFound` for the missing file, not for the unknown keyword.
- `cellpy.get(cellpy_file, cell_name="WANTED")` still names the cell from the `.cellpy` stem. `CellpyCell.load` only logs leftover keywords.
- `build_cellpy_file(..., **get_kwargs)` forwards those kwargs to `cellpy.get`, so a streamed build cannot pass the label through either.

Assigning `c.cell_name = "SAL_010"` after `get` sets the session name. The setter writes `data.cell_name` only when that field is still empty, so it does not replace a name already taken from the filename.

## Acceptance criteria

- `cellpy.get(..., cell_name="SAL_010")` sets `c.cell_name` to `SAL_010` for an empty cell, a raw file, and a `.cellpy` file.
- `get` consumes the keyword. It is not forwarded to the instrument loader or to `CellpyCell.load`.
- The given name wins over the filename-based name, and it is the name stored on the cell (a later `cellpy.get` of the saved v9 file reports `SAL_010` without passing the keyword again).
- Omitting `cell_name` keeps today's filename-based name.
- `build_cellpy_file(..., cell_name="SAL_010")` writes a file that opens with that name.
