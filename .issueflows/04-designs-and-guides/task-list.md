# Planned work in cellpy

> **Out of date.** This list was written before 2.2.0. Current work is tracked in
> [jepegit/cellpy#1420](https://github.com/jepegit/cellpy/issues/1420) (cellpy 2.5).
> #783, named below, was closed on 2026-12-25 and its open items moved there.

Checked 2026-12-04 (Europe/Oslo) with `gh`. Open issues are in jepegit/cellpy.
cellpy-core, cellpy-connectors, and cellpy-mcp have none; Stage 6 items there are not filed.
Milestone `v.2.2` still holds the carry-over rows. The 2026-12-04 split sends them to 2.3.
Stage 6 is a draft with no tracking issue. Each bullet is (size, release).

## Done (closed; ships when 2.2.0 is tagged)

- #270, BioLogic `.mpr` data-module version 3 (small, 2.2)
- #313, IR at the start and end of a charge or discharge (medium, 2.2)
- #687, `scp://` SSH-config host aliases after the UPath switch (small, 2.2)
- #1226, large-raw append, streaming, and PEC chunked read; cellpy slice closed (large, 2.2)
- Also on master, unreleased: #359 cycle opening, #1222 URI map, #1245 balanced checkup guard, #1223 zero mass. #1221 checkup readings shipped in v2.1.6

## 1. Fix the bugs still open on master so 2.2.0 matches what a reopen and a name should do

- #1256, restore `cellpy_units` when a v9 `.cellpy` is opened again (small, 2.2)
- #1255, accept `cell_name` on `cellpy.get` and store it on the cell (small, 2.2)
- #1178, move the flaky benchmark onto the scheduled suite (small, 2.2)

## 2. Carry the rest of Stage 5 into 2.3 so the 2.2.0 tag is not waiting on it

- #312, split one CCCV step into CC and CV substeps; needs a core index first (medium, 2.3)
- #888, pick reference performance tests out of a lifetime run (large, 2.3)
- #338, add opt-in CSV sniffing so a wrong guess cannot change the loader (medium, 2.3)
- #306, export one test from an Arbin database (large, 2.3)
- #827, read several cells from one PEC CSV, and only after P0 if Stage 6 confirms it (medium, 2.3)
- #691, add fuzzy project-folder hints; the exact folder join already shipped in #900 (small, 2.3)
- #352, plot OCV before cycle 1 for a batch (small, 2.3)
- CEL-21, finish the #1226 tail: 90-file PEC acceptance run; connectors already call the streaming builders (small, 2.3)

## 3. Add the 2.3 analysis and housekeeping so GITT, ICA, and curation have an owner

- #73, add GITT/PITT analysis (large, 2.3)
- #889, add Fredrik ICA on galvanostatic curves (large, 2.3)
- #206, keep original and cleaned data, with revert, in memory first (large, 2.3)
- #770, drop migration tests that no longer guard a v9 read (small, 2.3)
- proposed, not yet filed (H2), remove deprecations due by 2.3, including `collect.IcaOptions` (small, waits on Stage 6)
- proposed, not yet filed (H3), remove `_old_docs/` and the legacy `.conf` reader (small, waits on Stage 6)
- proposed, not yet filed (M3), push journal edits back to the external metadata source (medium, waits on Stage 6)

## 4. Introduce SPEED-30 headers so each column carries a value, a unit, and a dtype

- proposed, not yet filed (F1, cellpy-core), versioned header object behind `Schema` (large, waits on cellpycore)
- proposed, not yet filed (F2), point `c.schema` and `units_label()` at that object and re-pin (medium, waits on cellpycore)
- proposed, not yet filed (F3), write cellpy-file v10, including projection and whether raw rows exist (large, waits on Stage 6)
- proposed, not yet filed (F4), add the comparator and a delta-register row (medium, waits on Stage 6)
- proposed, not yet filed (F5), document headers and units (small, waits on Stage 6)
- proposed, not yet filed — review #12, do not file a second issue: leave `internal_settings.py` until F1 (small, waits on cellpycore)

## 5. Retire the loader shell so a new instrument does not subclass BaseLoader

- proposed, not yet filed — review #9 / P0, make chunked read a loader protocol instead of a `pec_csv` branch (medium, waits on Stage 6)
- proposed, not yet filed — review #10 / P1–P4, port built-ins to `can_load`/`load` and delete the shell; port `pec_csv` last (large, waits on Stage 6)
- proposed, not yet filed (P5), write a short third-party loader guide (small, waits on Stage 6)

## 6. Isolate v1 leftovers so the 2027-07-26 sunset is a deletion

- proposed, not yet filed — review #11 / X1, list `native_schema=False`, `OldCellpyCellCore`, and both `from_raw` dialects before splitting `CellpyCell` again (large, waits on Stage 6)
- proposed, not yet filed (X2), move HDF5 v4–v8 reads to a legacy-files extra (medium, waits on Stage 6)
- proposed, not yet filed (X3), delete the legacy bridge after the sunset gate (large, later)

## 7. Loosen the hot modules so plotting, loaders, and the CLI can change one at a time

- proposed, not yet filed — review #1, stop `plotting` importing `plotutils`, and keep the public wrappers (medium, later)
- proposed, not yet filed — review #2, split `data_structures.py` along its existing types, with re-exports (medium, later)
- proposed, not yet filed — review #3, read loader settings from `cellpy.config` only (small, later)
- proposed, not yet filed — review #4, delete manual `_check_*` scripts inside loader modules (small, later)
- proposed, not yet filed — review #5, use one database argument-string parser in both readers (small, later)
- proposed, not yet filed — review #6, deprecate the unused summary-concat helpers (small, later)
- proposed, not yet filed — review #7, split `sequence_plotter` without changing its signature (medium, later)
- proposed, not yet filed — review #8, split `cli_api.py` into setup, templates, and MCP (medium, later)

## 8. Finish docs, agent stories, and the default scan so a lab user can reach a plot

- #1023, finish the open docs passes: version banner, notebooks in CI, plugin pages (medium, later)
- #1074, summary-plot SAL cells 10–15 from local files (large, later)
- #1073, set up a session from a BatBase tag without hard-coding the lab (large, later)
- #1072, process newly added BatBase cells end to end (large, later)
- #1248, find defaults that still assume an Arbin and a silicon anode (large, later)
- #1185, shorten the wait before an editor can import cellpy (medium, later)

## 9. Keep older open issues on the list so they are not dropped in silence

- #340, find why a plotly raw plot can sit for the better part of an hour (medium, later)
- #315, let the caller choose which columns `make_summary` keeps (small, later)
- #304, matplotlib backend; the plotting-mpl extra may already be enough to close this (small, later)
- #303, add more cycle-statistics columns (medium, later)
- #318, read metadata from legacy Arbin software (medium, later)
- #243, allow sqlite for the database reader (medium, later)
- #242, run tests against a chosen config file (small, later)
- #239, publish conda slim and full packages (medium, later)
- #238, read and export the Voltaic format (medium, later)
- #216, return every channel for one test (medium, later)
- #187, read BioLogic `.mpt` files (medium, later)
- #165, make loading of user parameters optional (small, later)
- #161, extend the Arbin SQL Server reader (medium, later)
- #155, add voltage and current versus step time (small, later)
- #125, collect a fuller set of files for testing (medium, later)
- #668, fix batch-plot bugs filed on the v1 line (medium, later)
- #660, fix `cellpy serve` on the v1 line (small, later)

Still open, not planned: #302 (wontfix, Spark), #87 (duplicate), #1254 (probe duplicate of #1256).
Outside this plan: cellpy-simple-gui #176 color schemes (small), #135 server-side figure export (medium).

## Open decisions

- J4. Δ verdicts for #1149 (ndax milli-units) and #1131 (nominal-capacity unit row) are still pending. Both issues are closed.
- J5. Confirm Stage 6 (§9 decisions 1–8), including P0 and the X1/F3 amendments. Undecided. After the 2.2.0 tag, then F1 and X1.
- J6. `max_raw_files_to_merge` stays 20 until you change it. Raising the default widens the in-memory path that runs out of memory.
- Stage 6 §9.4. Delete the legacy bridge in 2.4, or call that deletion 3.0. Undecided.
- J2 and J3 are decided: the next release is 2.2.0, and #312, #888, #338, #306, #827, #691, and #352 go to 2.3. CEL-21 is grouped with that set here. The list is not ticked on #783 yet.

## Manual steps for Jan

- Publish GitHub release `v2.2.0` from master. That publish starts PyPI trusted publishing. A cloud-agent token cannot create the release.
- Move #312, #888, #338, #306, #827, #691, and #352 to milestone `v.2.3`. Tick the finished boxes on #783. Close #1254.
- Answer J4, J5, and J6.
- conda-forge is still on cellpycore 0.2.6 while master pins 0.2.7. The feedstock bot publishes the bump.
- Run CEL-21 against `cellpy/cellpy-pec-fixtures`. That repo is not on the agent VM.
- Read PR #1261 (`coupling-cohesion-review`) before filing review issues 1–8. Leave review #9–#12 inside Stage 6; do not file them a second time.
