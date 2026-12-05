# Issue #1256 — status

- [ ] Done

## What's done

- Reproduced on current `master`: a v9 save writes `cellpy_units` into
  `meta.json`, and `cellpy.get` of that file left `charge` at `mAh` and
  `mass` at `mg`.
- Failing test first:
  `tests/test_meta_roundtrip.py::test_cellpy_units_survive_a_v9_round_trip`
  (`@pytest.mark.essential`). It uses
  `testdata/data/custom_data_001.csv`. Before the fix it failed with
  `assert 'mAh' == 'Ah'`.
- Root cause: `cellpy_units` lives on `CellpyCell`, not on `Data`.
  `apply_meta_document` restores `raw_units` onto `Data` and never sees
  the cell. `v9.load` dropped the `cellpy_units` object, and
  `CellpyCell.load` kept the fresh default spec.
- Fix: `v9.load` returns the stored mapping on `LoadResult.cellpy_units`.
  `CellpyCell.load` applies it with `CellpyUnits.update` (unknown keys
  ignored). An empty mapping and an HDF5 load leave the units already on
  the cell. `cellpy.get(..., units=)` still runs afterwards and overrides
  only the keys it is given.
- Docs: `docs/guides/units.md`, `docs/agents/index.md`, and the agent
  quick facts in `AGENTS.md`.

## Current state

Fix is on branch `1256-restore-cellpy-units`. The issue stays open until
the PR merges.

`uv run pytest -m essential`: 1127 passed, 77 skipped.

## Remaining

- Merge the PR. Do not merge from this agent.
- Close #1254 by hand. The token that opened it cannot, and this issue
  asked for that close. Not done here.

## Decisions

- Hand the mapping through `LoadResult`, not a field on `Data`.
  `cellpy_units` is the cell's output policy. `raw_units` stays on
  `Data`.
- `update` overlays stored keys onto the cell. Keys missing from an
  older file keep whatever the cell already had. `units=` then overlays
  again.
