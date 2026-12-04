# Issue #270 — status

- [x] Done

## What's done

- `biologics_mpr` reads data-module version 3. The records use the version-2
  layout and start one byte later (offset 406). Versions 0 and 2 still start
  where they did. Any other version still raises
  `Unrecognised version for data module`.
- Fixture `testdata/data/biologic_mpr_v3.mpr` is galvani's `Rapp_Error.mpr`
  (CC-BY-4.0, Danzi Federico). The sidecar records that. Galvani's GPL
  sources were not copied.
- Essential tests: 1204 rows, first voltage / current / time, log start
  `2010-12-02 04:26:45`, step table and summary build, and a version-1
  module still raises.
- `uv run pytest -m essential`: 1116 passed, 77 skipped.

## Current state

Version-3 `.mpr` files that use the original module header load through
`cellpy.get(..., instrument="biologics_mpr")`.

## Remaining work

None in this issue.

EC-Lab 11.50's longer module header (galvani `v1150` fixtures, data-module
version 0 with a different column-id layout) is still unread. That is not
data-module version 3 and was left out of this change.
