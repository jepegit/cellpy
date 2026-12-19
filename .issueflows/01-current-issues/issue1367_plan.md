# Issue #1367: Stage 6 P2, port tier-1 loaders — plan

Status: in progress (2026-12-18). P1 is merged (#1364, #1377, #1378).

## What "ported" means

A ported loader module exposes `LOADER`, a plain class with the contract's
`name` / `instrument` / `supported_suffixes`, `can_load()` and `load()` →
tuple of `LoaderResult`. It does not subclass `BaseLoader`. It may keep
`parse()` / `declarations()` (streaming, `append_raw` and the conformance
tests use them) and the optional protocols (`load_since`,
`chunked_reader`). Two framework-facing class attributes are allowed beside
the contract, because the step table needs them before any file is read:
`raw_limits` (resolution limits) and `raw_units`.

## Framework part (first PR)

`CellpyCell` still talks to "a loader" through the legacy surface
(`loader_executor`, `get_raw_limits`, `get_raw_units`, `instrument_name`,
`parse`, `declarations`). A small `ContractLoaderBinding`
(`instruments/binding.py`) gives a ported class that surface:

- `InstrumentFactory.create()` returns a binding when the module defines
  `LOADER`, else the legacy `DataLoader` as now.
- `binding.read(source, **kwargs)` resolves a remote `OtherPath` to a local
  copy (a local file is read in place), calls `load()`, and builds the
  `Data` shell from the result: `FileID`, `loaded_from`,
  `raw_data_files_length`, meta boxes from `test_meta` / `cell_meta`. No
  vendor summary table.
- `from_raw` (`_from_raw_native`) uses `binding.read` for a binding and
  `read_legacy` otherwise. `binding.loader_executor` returns the same shell,
  so `append_raw` / `update` keep working.
- `registry.find_loader(instrument=…)` returns `LOADER` for a ported module,
  the face otherwise. The module leaves `legacy_adapter.BUILTIN_LOADERS`.

The binding is temporary: it goes when `CellpyCell` calls the contract
directly (with P4b, 2.6).

## Findings that need a rule

1. **Resumed tests (settled).** `testdata/data/20200624_test001_cc_01.h5`
   holds one test that was resumed twice: `data_df` has `Test_ID` 1, 2, 3,
   while `info_df` lists one test. Only `Data_Point` restarts; Arbin's
   `Test_Time` already carries on across a resume. The port joins the
   segments itself (`join_resumed_segments`: data points continue, nothing
   else changes) and returns one `LoaderResult`. It now passes the
   conformance kit. `from_raw` can still fold several results from one file
   like continuation files, for loaders whose files really hold several
   tests.
2. **Vendor summary tables** (Arbin stat tables) are not carried by the
   contract. `make_summary` already ignores them unless
   `use_cellpy_stat_file` is set, and that path warns "not properly supported
   anymore". **Proposed:** ported loaders drop them.
3. **File-known cell values** (the h5 `info_df` holds `SpecificMASS`,
   `SpecificCapacity`) go in `LoaderResult.cell_meta`; the framework applies
   them as the legacy loader did, and explicit `mass=` / `nom_cap=` still win.

## Order

1. Framework + `arbin_sql_h5` (smallest; has a golden; fixes its xfail).
2. `arbin_sql_csv`, `arbin_sql_xlsx` (same shape as h5; no fixtures here —
   check whether goldens exist first).
3. `maccor_txt` and `neware_txt`: they sit on `TxtLoader`, so the
   config-driven text reader moves out of `base.py` into a helper module
   first (also needed by P3's `batmo_bdf`, `local_instrument`, `custom`).
   Fold `maccor_txt_native` in.
4. `arbin_res`, `arbin_sql`, `arbin_sql_7` last (ODBC / SQL Server; only
   `arbin_res` can be tested here, with mdbtools).

Oracle for every port: the loader goldens (raw frame and meta), port parity
and the conformance kit, unchanged except where rule 1 changes the frame.

## Behaviour changes in the arbin_sql_h5 port

- `data_point` continues across a resume (was 1, 2, 1, 2, 3, ...).
- `date_time` and `start_datetime` are naive UTC from the Arbin ticks, on
  every host (the legacy decode was host-local). Golden regenerated.
- `native_schema=False` and `use_harmonized_raw=False` give the same frame
  (a ported loader has one path, translated to legacy names).
- `pre_processor_hook` is ignored with a warning.

## arbin_sql_csv / arbin_sql_xlsx port (step 2)

- Both ported (`ArbinSqlCsvLoader`, `ArbinSqlXlsxLoader`); shared tail in
  `instruments/porting.py` (`harmonized_result`, `native_only`).
- New hook `hooks.backward_fill`. The legacy xlsx loader filled internal
  resistance forward and backward; the harmonized path since P1 step 3 lost
  that (no hooks declared). The port declares both again. csv never filled.
- No vendor fixtures: tests write small synthetic exports
  (`tests/test_arbin_sql_exports.py`).

## maccor_txt / neware_txt port (step 3)

- New `instruments/config_txt.py`: `ConfigTxtLoader`, the contract-native
  successor of `TxtLoader` (configuration modules, formatters with
  auto-detect, pre-processors on a temp copy, `load_since`). The delimiter
  detection moved there from `base.py` (re-exported). `TxtLoader` stays in
  `base.py` for `local_instrument` and `batmo_bdf` until they move.
- `MaccorTxtLoader`, `NewareTxtLoader` subclass it. Load keywords
  (`sep`, `skiprows`, `raw_units`, `unit_labels`, `raw_limits`, ...) update a
  deep copy of the configuration.
- Binding: passes `instrument_config` to loaders that take it (model is
  needed for `raw_limits` / `raw_units`); `update()` checks the wrapped
  loader for `SupportsIncrementalLoad`; `build_data` sets
  `FileID.last_data_point`.
- Legacy-schema raw (`native_schema=False`) no longer carries vendor columns
  without a cellpy name (as the native default already did); `test_ID` is 0
  instead of None. Goldens regenerated.
- `maccor_txt_native` (test-only pilot) moved to `tests/maccor_reference_support.py` as a hand-declared reference loader (step 6).

## arbin_sql / arbin_sql_7 port (step 4)

- `ArbinSqlLoader`, `ArbinSql7Loader`: `is_db = True`, `supported_suffixes = ()`,
  `can_load` is always False (chosen by name). `source_label()` gives the
  legacy `loaded_from` (`server:test:test_id`).
- Binding: a database source goes to `load()` unchanged; `FileID(is_db=True)`.
- The statistics table is not carried (plan finding 2). `start_datetime`
  for arbin_sql is naive UTC from the first tick (as arbin_sql_h5).
- Tests mock `_query_sql` (`tests/test_sql.py`, `tests/test_load_since.py`).

## arbin_res port (step 5, last tier-1)

- The Access reader is now `arbin_res.ResReader` (no `BaseLoader`; the old
  `DataLoader` body with small replacements for what the base class gave).
  `ArbinResLoader` wraps it: `load` = `ResReader.parse` + `declarations` +
  `harmonize`, meta via `draft_test_meta` of the reader's shell (Arbin's test
  id and the file comment kept). Multi-test files: one frame, as before.
- **The reader deletes its input after reading**, so `copy_to_temporary`
  always copies (also local files) into its own temp dir, removed after the
  read. (The first draft read in place and deleted a test fixture.)
- Golden `loader_arbin_res`: `test_ID` 0, raw values now from the default
  (harmonized) path; equal within float32 rounding to the old legacy-path
  golden.
