# Issue #1256: v9 .cellpy reopen does not restore cellpy_units

Source: https://github.com/jepegit/cellpy/issues/1256

## Original issue text

Intended labels: `bug`, `v2`. The token that created this issue cannot set labels.

Please close #1254. It was opened a moment earlier with a one-line probe body (`probe — delete if this lands`) and the same token cannot edit or close it. This issue is the report.

## Problem

Saving a cell as a v9 `.cellpy` writes `cellpy_units` into `meta.json`. Opening that file again does not put those units back on the cell.

`CellpyCell.save` serializes `self.cellpy_units` into the v9 meta document. `apply_meta_document` restores `raw_units`, limits, and test metadata, and never reads `cellpy_units`. `CellpyCell.load` replaces `self.data` and leaves `self.cellpy_units` as a fresh default (`charge` `mAh`, `mass` `mg`, and the rest). `make_summary` converts with `cell.cellpy_units`, so a summary built after reopen can disagree with the units stored in the file.

An explicit `cellpy.get(..., units={...})` updates only the keys you pass. It does not load the stored mapping.

## Reproduction

Verified on `master` `3b67a771` with `uv sync --python 3.13` and `uv run` (`cellpy` `2.1.7.post1.dev0+3b67a771`).

```python
import cellpy

c = cellpy.get(
    "testdata/data/custom_data_001.csv",
    instrument_file="testdata/data/custom_instrument_001.yml",
    testing=True,
    units={"charge": "Ah", "mass": "g"},
)
# c.cellpy_units["charge"] == "Ah"
# c.cellpy_units["mass"] == "g"
c.save("cell.cellpy")
# meta.json "cellpy_units" has charge "Ah", mass "g" (18 keys)

re = cellpy.get("cell.cellpy", testing=True)
assert re.cellpy_units["charge"] == "mAh"  # default, not the stored "Ah"
assert re.cellpy_units["mass"] == "mg"     # default, not the stored "g"
```

`raw_units` still round-trip. Only `cellpy_units` is dropped.

## Acceptance criteria

- After `save` and `cellpy.get` of a v9 file, `cell.cellpy_units` matches the `cellpy_units` object stored in `meta.json`, including a non-default `charge` and `mass`.
- `cellpy.get(..., units={...})` still overrides keys after that restore.
- A cell saved with the default units reopens with the default units.
- `raw_units` round-trip is unchanged.
- A test covers the non-default charge and mass case.
