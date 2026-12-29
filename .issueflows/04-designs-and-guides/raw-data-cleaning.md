# Cleaning raw data without losing the original (#1436)

Phase 1 of #206, in memory only. Design:
cellpy-design-and-development, `active/cellpy2-data-curation-provenance.md`.

## Decision

- `data.raw` is the recipe applied to `data._original_raw`. Steps and summary
  come from `data.raw`. The original is a shallow copy (pandas copy-on-write).
- The steps are pure functions of a frame (`cellpy.utils.cleaning`); the cell
  logic is in `cellpy.readers.curation`.
- Each step works inside one step visit and keeps its first and last row. This
  keeps the end values, and makes cleaning and selecting cycles interchangeable
  (except for the data point numbers after `interpolate`).
- `remove_spikes(threshold=)` is an absolute distance in the unit of the
  column, not a number of standard deviations: voltage curves are so smooth
  that a noise estimate is often 0.
- `update` / `append_raw` put the original back, add rows as for any cell, and
  apply the recipe again. A failure restores the cleaned cell.
- Changes that would touch only the cleaned rows are refused (counter resets,
  cycle renumbering, `merge`).
- `save(only_processed=True)` writes `curation: {only_processed: true, recipe}`
  to `meta.json`, so a reopened file is not taken for original data. Older
  cellpy versions ignore the key. HDF5 cannot hold it and is refused.

## Not done here

Saving the recipe with the original (2.6), pinned steps (dropping named points).
