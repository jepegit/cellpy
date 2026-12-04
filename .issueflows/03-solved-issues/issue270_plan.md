# Issue #270 — plan

## Goal

Make `biologics_mpr` read Bio-Logic `.mpr` files whose data module is
version 3, without changing how versions 0 and 2 are read.

## Constraints

- Stage 5 I1, one pull request, default behaviour for existing files
  unchanged (`CURRENT.md`, 2026-12-04).
- Galvani (echemdata/galvani#36) is the reference. Version 3 is the
  version-2 layout plus one `0x01` byte, so the data array starts at
  offset 406 rather than 405. Treating version 3 as a plain version 2
  leaves a one-byte remainder and cannot decode the records.
- EC-Lab 11.50's longer module header (`VMPmodule_hdr_v2`, the `v1150`
  fixtures, data-module version 0) is a different format. Out of scope.
- New fixture must be redistributable. Galvani's code is GPL-3.0-or-later;
  `tests/testdata/*` is CC-BY-4.0. Do not copy the Python sources.

### Prior art

- `_load_mpr_data` in `src/cellpy/readers/instruments/biologics_mpr.py`
  already branches on data-module version 0 and 2. Extend that branch.
- `bl_dtypes` in `loader_specific_modules/biologic_file_format.py` already
  names the column ids in the chosen fixture. No new column map.
- `tests/test_biologics.py` and `tests/test_biologics_two_stage.py` cover
  the in-repo version-2 file `testdata/data/biol.mpr`.

## Approach

1. In the version-2 branch, also accept version 3 and start the records
   at byte 406. Keep 405 for version 2. Any other version still raises
   `IOError` with the existing message.
2. Vendor `Rapp_Error.mpr` (1204 points, data-module version 3, has
   current / voltage / time / half-cycle) as
   `testdata/data/biologic_mpr_v3.mpr`, with a CC-BY-4.0 sidecar
   (Danzi Federico).
3. Essential test: `cellpy.get` returns 1204 rows, the first voltage,
   current and time match an independent parse at offset 406, the log
   start is `2010-12-02 04:26:45`, and step table / summary build.
   A second test rewrites the data-module version to 1 and expects the
   existing error.
4. Note the new versions in `HISTORY.md`, the supported-instruments
   table, and the agent quick facts. Record the licence pass in
   `public-tester-file-sources.md`.

## Files to touch

- `src/cellpy/readers/instruments/biologics_mpr.py` — version-3 offset.
- `tests/test_biologics.py` — load and reject tests.
- `testdata/data/biologic_mpr_v3.mpr` and `.LICENSE.txt` — fixture.
- `HISTORY.md`, `docs/index.md`, `docs/agents/index.md`, `AGENTS.md`.
- `.issueflows/04-designs-and-guides/public-tester-file-sources.md`.

## Test strategy

`uv run pytest -m essential`, plus `tests/test_biologics.py` and
`tests/test_biologics_two_stage.py` so the version-2 fixture still loads.

## Open questions

None. The 11.50 module header stays out of this issue.
