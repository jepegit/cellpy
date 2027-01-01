# History

## [2.5.0] - unreleased

<!-- changelog-ids: 0c79919fbcf2 0dfa53c35b93 1d6b58f2a9c4 2f8d61b09ae4 3b7e5d90c1f4 3e9a41c7b680 3fa84d1c6e90 4b1e7c93d2a6 4b7e19c2a6d0 4c1e9a72b35d 4f8a62be07d3 5a83c1e7f402 5b20f7d9c3e6 5c1e7a90d3b2 5c1e8a3f9d27 5c1e8a7b40d2 5c1e9a4d07b3 5d09e7a3c61f 5d81c3f0a97e 5e1b8c2f7a90 6c2f80e4d19b 70955cd22208 7b2e90c4d1a8 7b3e90d1c52a 7c41e9a2d508 7d2f90b6a4c8 880ef41685cd 8d02f6b1a4e7 8f24b6c1e05d 91b6f3d07ea4 91be4d07c2f6 92c5d0e7ab14 9d05f2ab7c18 a70d5b1f92ce b3d7f2084e6a b7e24c90d1f6 c3a90d7e4f16 c5a34a385df3 c7a0418e6b5d c9fc6feb20f5 e19b47d0c6a8 f09f3f5b1585 f64c80f0b7c6 -->

Depends on `cellpycore==0.2.9`. Includes the fixes in 2.4.1 to 2.4.6, which are
listed under those versions.

How to move over: the migration page "From cellpy 2.4"
(`docs/getting_started/migration_v2.4_to_2.5.md`).

### Packages that now need an extra

- Plain `cellpy` no longer installs the packages that serve one instrument
  family or a few commands. Install `cellpy[arbin]` for Arbin `.res` files on
  Windows and Arbin SQL Server, `cellpy[cli]` for `cellpy new` and `cellpy pull`,
  and `cellpy[remote]` for `ssh://`, `sftp://` and `scp://` paths. cellpy says
  which one is missing. (#1248, #1533)

### Changes that can alter your numbers

- `cellpy.get("x.cellpy", mass=...)` updates the summary to the new mass. It
  used to keep the values made with the saved mass. The same goes for `area`,
  `nominal_capacity`, `nom_cap_specifics`, `cycle_mode` and `units`, and for a
  batch whose journal has another mass than the saved cell. `auto_summary=False`
  keeps the saved summary. (#1483)
- Arbin `.h5` exports where `Data_Point` repeats within one test gave wrong
  capacities. The rows are put in time order and numbered on from the first
  repeat. Load affected files from raw again. (#1525)
- `make_step_table` raises an error for an unknown `nom_cap_specifics` and for
  `"volumetric"`. It used to accept them and give wrong C-rates. For a
  gravimetric cell without a mass, the step C-rates use a mass of 1.0, as the
  summary does. (#1431)
- Steps that are mostly impedance points get the step type `eis`. It used to be
  empty. (#1497)

### Analysis

- `cellpy.gitt.pulses` finds the pulses in a GITT measurement and gives the
  equilibrium voltage and the diffusivity for each. (#1502)
- `pulse_resistance(c, soc=True, area=True)` adds the state of charge before each
  pulse and the resistance per electrode area, for HPPC tests. (#1503)
- `ica.fit_peaks` finds and fits the peaks in dQ/dV. `ica.fit_silicon_delithiation`
  splits the delithiation of a silicon half-cell into its two phases (Huld et al.,
  Batteries 2023, 9, 251). Both need `cellpy[fit]`. (#1493)
- `ica.dqdv(c, increment_method="hist")` sums the measured charge in voltage bins
  instead of differentiating; also in `ica_plot` and `collect_ica`. (#1506)
- `cellpy.eis.get_eis` and `get_eis_spectra` find impedance sweeps inside a
  cycling file (Bio-Logic Modulo Bat). `to_eis_arrays` and `to_eis_csv` in
  `cellpy.exporters` give them to an EIS library. (#1497)

### Working with data

- `c.clean.remove_spikes`, `c.clean.interpolate` and `c.clean.downsample` return a
  new cell and keep the original raw data in memory. See also `c.history()`,
  `c.is_original()`, `c.revert_to_original()` and
  `save(..., only_processed=True)`. (#1436)
- `c.get_step_data` returns voltage and current versus time for one step or
  several. (#155)
- `step_type_collector(batch, step_type=..., all_steps=True)` plots the first or
  every step of a type for a batch; `c.get_first_rest` takes the same
  options. (#352)
- `cellpy.exporters.to_pybamm_drive_cycle`, `to_pybamm_steps`,
  `to_pybamm_experiment`, `to_pybamm_data` and `to_pybamm_ocp` give a loaded cell
  to PyBaMM. (#1509)
- `cellpy.exporters.to_ampworks` gives a loaded cell to ampworks. `to_bdf(cycles=)`
  also takes numpy integers. (#1494)
- `cellpy.readers.csv_inspection.inspect_csv` compares a CSV or TXT file with the
  PEC, Maccor, Neware and BatMo layouts before you choose a loader. Contributed by
  Jim Jin (@realJimJin). (#338, #1481)
- `CellpyCell.push_meta` and `Batch.push_meta` tell a metadata source which files
  were loaded, only when called. The BatBase connector cannot receive this
  yet. (#1438)

### Loading and updating

- `cellpy.get(raw_file, cellpy_file="x.cellpy")`, and a batch with
  `SourcePreference.NEWEST`, open the `.cellpy` file when the raw file is
  unchanged. They used to read the raw file every time. (#1482)
- `update()` and `append_raw()` keep the columns of `add_soc()` and
  `add_energy_columns()`. An `update()` that reloads the whole file also keeps
  `external_links`, the test uuid, the test metadata and the name of a reopened
  cell. (#1433)
- A raw file with a header but no data rows raises `EmptyRawFile`, which is still
  a `LoaderError` and an `OSError`. `build_cellpy_file` and
  `append_to_cellpy_file` can leave such files out (`skip_empty=True`,
  `skipped=[...]`). (#1288, #1449)
- Arbin `.h5` exports with tests that ran at the same time give an
  `OverlappingTestsWarning`. They are still joined as one test. (#1525)
- When the project folder is not found, the message suggests folders with a
  similar name. (#691)
- `cellpy.get()` works when the config file does not name a tester. An unknown
  instrument name gives a clear error. (#165)

### Fixes

- A campaign `merge()` of many files uses about half the extra memory.
  `merge(mode="continuation")` no longer hangs when the first cell is empty, and
  `merge_step_table=True` no longer raises `KeyError`. (#1429)
- `make_summary` works on a cell from `with_cycles` or `split` when the nominal
  capacity is absolute (mAh). (#1436)
- `get_raw(..., additional_headers=[...])` no longer raises
  `AttributeError`. (#1482)
- The first rest of a cell from an old HDF5 file is no longer left out. (#352)
- Arbin `.res` files read over ODBC (Windows): `bad_steps` is no longer ignored
  when `limit_loaded_cycles` is one cycle, and a load no longer leaves a copy of
  the file in the temp folder. (#1527)
- `get_cap` with `split=True` or `capacity_then_voltage=True` crashed on a cycle
  without charge and discharge steps. The cycle is now skipped. (#1528)
- `summary_plotter` crashed when `group_cells` was given for group-averaged data.
  (#1528)
- `summary_plot` crashed with `fullcell_standard_normalization_type="area"`, and
  `create_colormarkerlist_for_journal` on every call. (#1532)
- Setting `cell.data.loading` had no effect. The value is now kept and saved, and
  `example_data.biologics_file_path()` no longer always fails. (#1534)
- Warnings from cellpy name the line that called cellpy, not a line inside
  cellpy. (#1532)

### Removed

- The names that warned "removed in 2.5": the modules `cellpy.utils.ica` and
  `cellpy.utils.collectors`, `cellpy.collect.IcaOptions`,
  `cellpy.utils.helpers.concat_summaries`, and six private loader settings in
  `cellpy.parameters.prms`. Setting one of those six gives no error and has no
  effect. (#1440)

### Deprecations

- Opening or saving a cellpy file in the old HDF5 layout (v8, `.h5`) gives a
  `DeprecationWarning`, once per session. `cellpy convert old.h5 new.cellpy`
  rewrites it and does not warn. (#1439)

### Developers and docs

- `CellpyCell` is split: the code is in modules under `cellpy.readers`, and the
  methods call it. The class went from about 2,800 to 565 code lines, and 15
  unused private methods are gone. (#1428 to #1435)
- The test suite no longer reads the developer's own cellpy settings;
  `CELLPY_TEST_CONFIG` runs it with a chosen config file. (#242)
- New guide for using cellpy in your own Python code, and the example notebooks
  run every week in CI. (#1023)

## [2.4.6] - 2026-12-30

<!-- changelog-ids: c1d7e93b5a08 a84f0c6e19d2 -->

Bug fixes only. Depends on `cellpycore==0.2.9`. The bugs are also in 2.4.5 and
earlier, and in 2.3.

### Fixes that change your numbers

Cells already saved from affected files keep the old numbers. Load them again
from the raw file and save them. `update()` does nothing when the raw file is
unchanged.

- Arbin `.h5` exports with a block of rows out of order gave too low capacities
  in the summary. The rows are now put in order when the file is loaded. (#1512)
- A capacity or energy counter that the tester sets back to 0 once inside a
  cycle, and that counts nothing more there, keeps its value, with a warning.
  The summary used to show 0 for it. PEC csv files are not changed. (#1498)
- A counter that carries over into a cycle and is set back to 0 later in that
  cycle no longer gives a capacity that is too low or negative. (#1498)

## [2.4.5] - 2026-12-30

<!-- changelog-ids: 8c41f7e02b9d -->

One bug fix. Depends on `cellpycore==0.2.9`. The bug is in 2.4.0 to 2.4.4.

### Fixes

- `ica.dqdv`, `ica.dvdq`, `ica_plot`, `dva_plot`, `collect_ica`, `collect_dva`
  and `save_bundle` no longer swap charge and discharge when `cycle_mode` is
  `full_cell`, the default for PEC, Neware and Maccor files since 2.4.0. The
  dQ/dV and dV/dQ values were right. Saved cells do not have to be loaded again,
  but tables and figures made from these functions do have to be made
  again. (#1507)

## [2.4.4] - 2026-12-30

<!-- changelog-ids: f23567f848d4 9b78ed81eea4 3b9d41c7e826 7e2c5a90d4b1 71e4c0d9a35b b80d3f62e917 867d4522553c -->

Bug fixes only. Depends on `cellpycore==0.2.9`. The bugs are also in 2.4.3.

### Fixes that change your numbers

Cells already saved from these files keep the old numbers. Load them again from
the raw file and save them. Do not use `update()` for this: it does nothing when
the raw file is unchanged, and on a Maccor cell it corrects only the last cycle.

- `biologics_mpr` stores capacity from positive current as charge capacity. It
  was stored as discharge capacity, which swapped the two in the summary and
  left constant-current charge steps without a step type. (#1496)
- `maccor_txt` files read with `model="two"` (S4000-KIT) get the right
  `test_time` and `step_time`. The files have minutes, which cellpy stored as
  seconds, 60 times too short. (#1495)

### Fixes

- `mod_raw_split_cycle` gives the right capacity and energy when the tester set
  the counters back to 0 inside the cycle. It used to give negative
  values. (#1490)
- The warning about such a restart names the cycle and data point, and says how
  to split the cycle. The data points are the raw file's own; those of later
  files are higher in `c.data.raw`. (#1490, #1491)
- `append_raw`, `build_cellpy_file`, `append_to_cellpy_file` and `update` no
  longer fail when a raw column is empty in the cell and has text in the new
  rows, such as `cell_id` in PEC files. (#1467)
- `update` no longer cuts decimals in a raw column that held only whole numbers
  until then. (#1467)
- A name set with `c.cell_name = "x"` on a loaded cell is saved with the cell.
  Parts from `split()` can be renamed without changing the original. (#1462)

## [2.4.3] - 2026-12-28

<!-- changelog-ids: 7c2e5a90d1b4 -->

Bug fix only. Depends on `cellpycore==0.2.9`. The bug is also in 2.4.2.

### Fixes

- Raw Arbin `.h5` files (`arbin_sql_h5`) and HDF5 cellpy-files (v8 and older)
  load without write access to the file. (#1457)

## [2.4.2] - 2026-12-27

<!-- changelog-ids: ce61a070b240 d6fdd67217f1 -->

Bug fixes only. Depends on `cellpycore==0.2.9`. Both bugs are also in 2.4.1.

### Fixes

- `update()` keeps raw limits set by hand (`c.raw_limits`) when it reloads the
  whole raw file, also on a saved and reopened cell. (#1446)
- `update()` no longer crashes on a cell loaded with `auto_summary=False`. It
  also makes the step table and the summary. (#1443)

### Behaviour changes

- `update()` does not put the instrument's raw limits back after you set your
  own. Use `c.raw_limits = c.loader_class.get_raw_limits()` for that. (#1446)

## [2.4.1] - 2026-12-26

<!-- changelog-ids: 0be19ecf5069 4b7e19c0a6d3 e25d8f7031bc 4b9e07d1c6a2 60d3cb9dbe27 -->

Bug fixes only. Depends on `cellpycore==0.2.9`. The bugs are also in 2.4.0 and
2.3.1.

### Fixes

- A reopened cell keeps the raw limits of its instrument. Before, a reopened
  PEC or Bio-Logic cell used the Arbin limits, so `make_step_table()` or a
  batch recalculation gave some steps the wrong type or none. `.cellpy` files
  from a built-in instrument are repaired when they are opened; HDF5 files and
  custom instrument files are not. Step tables that were remade and saved with
  the wrong limits have to be remade once. (#1426)
- `update()`, `append_raw()` and `append_to_cellpy_file` work on a cell that
  has `add_step_ir()` columns, and recompute those columns. (#1424)
- An `update()` that fails no longer makes the next `update()` skip raw rows
  without an error. (#1424)
- `find_rpt_blocks`, `find_slow_cycles` and the re-anchoring of state of charge
  no longer take hours on cells with many tests. The results are the
  same. (#1425)
- `ssh://` loads connect again after the server closed the connection. (#1423)
- `.cellpy` and `.h5` files on a server (`ssh://`) can be loaded. (#1423)
- `batch.load(executor="processes")` no longer hangs on Linux when a cell was
  loaded earlier in the same session. (#1423)

### Behaviour changes

- On Linux, a script that uses `executor="processes"` needs an
  `if __name__ == "__main__":` guard, as on Windows and macOS. (#1423)
- `c.set_instrument(...)` does not change the raw limits of a cell whose limits
  are recorded. Assign `c.raw_limits` or use `override_raw_limits`. (#1426)

## [2.4.0] - 2026-12-26

<!-- changelog-ids: 4b36590e2aa1 c1c927e6930a 2286f21c3f3e 9c41d7e2a6b8 318e49786b0c a937857d44ed 54f8e0aafe16 f5561c1b74f5 7c41e9a0d2b5 3e8a51c07f2d eaec14bbb4ba 5b0e2c9a71d4 9d2f6b3e18a7 4a7e0c2b91f6 2c6f8e1a5b09 6f1d9a2c4e38 8e3b5d07c1a4 0b7c2e9d4f15 1d5a8f3c7e20 5e9c1b7a3d26 7a2d4f8e0c51 5c1e8a2f7b90 8d3b6f0a1e47 8a27c4e91f53 267ad1e54070 fcbfb0eb1e6f e2e36d48cf7f 8c3f6a1e2b97 a7e3c19d5b28 0c67d9e49752 2d94b7e0c615 4612c413f06a 01e3ff41bd1d 5c1e7a90d2b4 8f3b62d7e915 -->

Depends on `cellpycore==0.2.9`. Includes the fixes in 2.3.1.

How to move over: the migration page "From cellpy 2.3"
(`docs/getting_started/migration_v2.3_to_2.4.md`).

### Changes that can alter your numbers

- **Defaults profiles.** A raw PEC, Neware or Maccor file loaded without
  `cycle_mode=` / `nom_cap_specifics=` is now read as a full cell with an
  absolute nominal capacity (mAh), not as an anode half-cell in mAh/g. This
  changes coulombic efficiencies, the charge/discharge reading of each cycle
  and C-rates. Other loaders keep the 2.3 defaults.
  `config.defaults.profile = "material"` restores the 2.3 defaults for every
  instrument. Values pinned in an existing `cellpy.toml` still win. (#1248)
- The unit of `nominal_capacity` sets `nom_cap_specifics` when that is not
  given: `"372 mAh/g"` is gravimetric, `"2 mAh/cm**2"` areal, `"2.5 Ah"`
  absolute. A plain number takes its unit from the profile, so it is mAh for
  PEC, Neware and Maccor. (#1248, #1417)
- A raw load with no nominal capacity (or no mass or area when it is needed)
  warns `PlaceholderMetadataWarning`. (#1248)
- `cycle_mode` is stored with one spelling per mode (`full_cell`, `anode`,
  `cathode`), `default_material` is `"unknown"` (was `"silicon"`), and the
  default voltage limits are unset (were 0.0 / 1.0 V). (#1248)
- Arbin SQL timestamps (`arbin_sql`, `arbin_sql_h5`) are naive UTC on every
  computer. `arbin_sql_h5` continues data points across a resumed test, and
  `arbin_sql_xlsx` fills internal resistance both forward and backward
  again. (#1367)

### Loaders

- Every built-in instrument loader reads through the loader contract
  (`cellpy.readers.instruments.contract`), checked against golden outputs from
  2.3. (#1366, #1367, #1368)
- A file that a loader cannot read raises `LoaderError`, which is not an
  `OSError`. There is no silent fallback to the cellpy 1 reader. (#1366, #1368)
- PEC csv exports with several cells side by side load with
  `cellpy.get(..., instrument="pec_csv", cell=...)` or `load_pec_csv_cells`;
  `list_pec_csv_cells` shows what is in the file. (#827)
- `append_raw` gives the same raw columns as a multi-file `cellpy.get`, also
  onto a single-file cell. (#1371)
- `arbin_sql` no longer attaches the SQL statistics table, and no longer needs
  pyodbc/libodbc at import time. (#1367, #1248)
- `registry.find_loader(instrument=...)` knows the built-in loaders, which
  report the file's start time, channel and test id. (#1366)
- Chunked reads (`chunk_rows=`) work with any loader that implements the
  optional `SupportsChunkedRead` protocol. (#1365)

### Performance

- Chunked PEC csv reads and `build_cellpy_file` use the `"stream"` engine by
  default. A campaign build of 90 files took 46 s instead of 103 s with the
  same result. `config.reader.chunk_engine = "polars"` selects the old engine.
  (#1321)

### Fixes

- `cellpy.utils.rpt`, `add_c_rate`, `add_normalized_capacity` and
  `get_cycle_summary(cycles=...)` work on native cells. (#1397)
- `cycles_plot` draws a single non-formation cycle with plotly, and raises a
  clear `ValueError` when the chosen cycles have no curves. `Batch.plot` works
  for journals without a `sub_group` column. (#1397)
- `to_excel(raw=True)` splits raw frames that are too long for one sheet,
  `to_csv` creates its folder, and a cellpy BDF export loads back with
  `batmo_bdf`. (#1397)
- A truncated `.cellpy` file raises `CorruptCellpyFile`. `cellpy.get` without
  `instrument=` suggests a loader. `cellpy setup --silent --root-dir` needs no
  terminal. (#1397)
- The cell name of a load from several raw files follows the file order
  instead of changing from run to run. (#1418)

### Packaging

- New extras `cellpy[arbin]`, `cellpy[cli]` and `cellpy[remote]`. Their
  packages still come with plain `cellpy` in 2.4 and only with the extra from
  2.5. `setuptools` is no longer a dependency. (#1248)

### Removed

- The names deprecated for 2.4: the `cellpy.utils.batch` module (use
  `cellpy.batch`), `CellpyCell.loadcell` / `get_summary` / `set_nom_cap` /
  `set_tot_mass` / `set_mass`, `make_summary(selector=, selector_type=,
  exclude_types=, exclude_steps=)`, `HeadersSummary.areal_*`,
  `helpers.concatenate_summaries` / `load_and_save_resfile`,
  `MultiCycleOcvFit.data` / `set_data`, and
  `collected_plot(backend="matplotlib")`. (#1372)

### Deprecations

- The cellpy 1 loader classes (`AtomicLoad`, `BaseLoader`, `AutoLoader`,
  `TxtLoader`) and the `processors` modules go in 2.6. Write loaders against
  the `InstrumentLoader` protocol. (#1369)
- `CellpyCell(native_schema=False)` warns; the legacy schema is reached
  through `cellpy.legacy`. (#1371)
- `cellpy.collect.IcaOptions` goes in 2.5; use `cellpy.ica.IcaOptions`.
  (#1373)
- Reading a legacy `.cellpy_prms_*.conf` logs a warning that suggests
  `cellpy setup migrate`. (#1372)

### Developers and docs

- The loader plugin guide is rewritten for the loader contract. (#1370)
- Tests that need mdbtools or ODBC skip with an install hint when those are
  missing. (#1248)
- The release workflow publishes maintenance releases only from protected
  branches listed on master. (#1404)

## [2.3.2] - 2026-12-26

<!-- changelog-ids: 4b7e19c0a6d3 e25d8f7031bc 60d3cb9dbe27 -->

Bug fixes only. Depends on `cellpycore==0.2.9`. Both fixes are also in 2.4.1.

### Fixes

- A reopened cell keeps the raw limits of its instrument. Before, a reopened
  PEC or Bio-Logic cell used the Arbin limits, so `make_step_table()` or a
  batch recalculation gave some steps the wrong type or none. `.cellpy` files
  from a built-in instrument are repaired when they are opened; HDF5 files and
  custom instrument files are not. Step tables that were remade and saved with
  the wrong limits have to be remade once. (#1426)
- `update()`, `append_raw()` and `append_to_cellpy_file` work on a cell that
  has `add_step_ir()` columns, and recompute those columns. (#1424)
- An `update()` that fails no longer makes the next `update()` skip raw rows
  without an error. (#1424)

### Behaviour changes

- `c.set_instrument(...)` does not change the raw limits of a cell whose limits
  are recorded. Assign `c.raw_limits` or use `override_raw_limits`. (#1426)

## [2.3.1] - 2026-12-23

<!-- changelog-ids: b25ff03673db d1bdc27f87b8 -->

Depends on `cellpycore==0.2.9`.

### Fixes and behaviour changes

- Parallel loads of raw files that share a name no longer get each other's
  data or only part of their own. Every temporary copy now has its own folder,
  which is removed after the load. In 2.3.0 and earlier such a load could
  return the wrong rows without an error, for local and remote files. If you
  have loaded same-named files in parallel, check the number of raw rows.
  (#1412)
- `OtherPath.copy()` without a destination returns a path in a new temporary
  folder instead of in the shared one. Code that calls it directly has to
  remove that folder. `with path.as_local() as local:` does it for you. (#1412)
- `cellpy.get` on a single remote (`ssh://`) raw file no longer raises
  `TypeError` when it names the cell. (#1412)

## [2.3.0] - 2026-12-18

<!-- changelog-ids: 7c41a9e2d5b3 3e8b51d07a94 abb959c8ca91 4f8a2c61d9e0 a83d5e07c1b9 7c41e9a2d05b 3e9b52f0a6d1 b8d21f64c0e7 b18aa15a6c75 7c6a354f6616 8f0f6ee4a417 7170e3b57a1f 2a1a763dc5ba f4e569967357 67bdc559ccba a75f5cc9c876 16aeea51b03a 122e3536efe3 574067352678 14267e291a6a 006613452c3c cd3be795c6be 9ede1d65e411 99039bbda1a0 9602c0ac5f07 628f01d1f7b2 ff5e5865dec7 3c4b78e8acd2 eae8c36500cf 86ade992479d 1c5b51fe92a1 c3d4e4bb4e3b b21187e17054 c8b8e12b4c6c 83c584fd5dfb -->

Depends on `cellpycore==0.2.9`.

### Large PEC exports

- Big local `pec_csv` exports are read in chunks without asking. When no
  `chunk_rows` is given, `cellpy.get`, `build_cellpy_file` and
  `append_to_cellpy_file` chunk a file of at least
  `config.reader.auto_chunk_mib` MiB (default 256) in chunks of
  `config.reader.auto_chunk_rows` rows (default 200 000). A file the chunked
  reader refuses is read whole with a `UserWarning`.
  `config.reader.auto_chunk_mib = None` turns it off. (#1314)
- Chunked `pec_csv` reads parse once with polars into a temporary parquet
  spool and fold each chunk at flat cost, about 2× faster than before.
  `config.reader.chunk_engine = "pandas"` keeps the old reader. (#1314)
- Chunks end after `chunk_rows` rows instead of at cycle ends, and the open
  cycle is kept as mergeable step statistics, so files with very long cycles
  no longer hold a whole cycle in memory. Raw and summary equal a whole-file
  read; step mean/std agree within float rounding. (#1314)
- Opt-in `config.reader.chunk_engine = "stream"` builds big PEC exports about
  twice as fast with the same result. It makes steps and summary once per
  file and reads small files whole (90-file campaign build 87 s -> 43 s).
  (#1321)
- Stream campaign builds merge files in batches, read them biggest first,
  and can read several at a time with `config.reader.build_read_workers`
  (default 1). (#1321)
- `append_raw`, `build_cellpy_file` and `append_to_cellpy_file` take the
  union of the raw columns across exports, filling nulls where a file lacks a
  column, as a multi-file `cellpy.get` already did. (#1319)
- Benchmark tooling: `benchmarks/synthetic_pec.py` writes PEC exports of any
  size, and `benchmarks/engine_equivalence.py` checks that two ingest engines
  build the same `.cellpy` file. (#1314, #1321)

### Fixes and behaviour changes

- `cellpy run -f <folder>` runs every journal in the folder again;
  `run -j` / `run -k` use `cellpy.batch`, and `--nom-cap` is applied to every
  cell.
- Logging is opt-in: `cellpy.get` sets up console and file logging only when
  `logging_mode`, `custom_log_dir` or `custom_log_config_path` is given, or
  after `cellpy.log.setup_logging()`. Modules log through
  `logging.getLogger(__name__)`, and cellpy's handlers sit on the `cellpy`
  logger instead of the root logger. (#1324, #1325)
- Library code no longer prints diagnostics; they go to each module's
  `cellpy.*` logger (`cellreader`, `cellpy_file.read`, `plotting.cell`,
  `plotting.collected`, `utils.helpers`, `utils.ocv_rlx`,
  `utils.example_data`, and the `arbin_res`, `arbin_sql_h5`, `custom`,
  `neware_nda` and `neware_xlsx` loaders). Unused print-only dev helpers and
  demo blocks are removed from `data_structures`, `filefinder`,
  `sql_dbreader`, `prmreader`, `biologics_mpr` and `exporters.bdf`; loading
  behaviour is unchanged. (#1333)
- Bug fixes from the code review: `arbin_res` raised `NameError` on an
  unknown test id; the `sql_dbreader` `add_*_object` methods never committed;
  the `ocv_rlx` empty-data guard never fired. (#1324)
- `cellpy.exceptions.Error` derives from `CellpyError`, so
  `except CellpyError` catches every cellpy error. The module's `IOError` is
  renamed `CellpyIOError` (the old name is still an alias). (#1324)
- Arbin/Neware loader settings (`odbc`, `search_for_odbc_driver`,
  `sort_if_subprocess`, `date_time_format`, `use_local_fastnda`) are config
  fields now; the old private `prms` globals are deprecated. (#1329)
- The one-cell plot functions (`summary_plot`, `raw_plot`,
  `cycle_info_plot`, `cycles_plot`, `ica_plot`, `dva_plot`) live in
  `cellpy.plotting.cell` and can be imported from `cellpy.plotting`;
  `cellpy.utils.plotutils` keeps working as a silent re-export. (#1324,
  #1331)
- cellpy ships `py.typed`; mypy checks `cellpy.config`, `cellpy.batch` and
  `cellpy.collect` in CI. (#1330)
- Docs warn to open only trusted HDF5 (`.h5`) files; PyTables unpickling can
  run code (GHSA-3r7g-mq96-7hhc).

### Deprecations

- `cellpy.utils.batch` is deprecated (use `cellpy.batch`). It and the older
  deprecated names listed in `DEPRECATIONS.md` are removed in 2.4.
- Importing `cellpy.utils.ica` or `cellpy.utils.collectors` warns; use
  `cellpy.ica`, `cellpy.collect` and `cellpy.plotting` (removed in 2.5).
  (#1327)
- `cellpy.utils.helpers.concat_summaries` is deprecated; use
  `cellpy.collect.collect_summaries` (removed in 2.5). (#1328)

### Developers and docs

- 2.x maintenance branches (`v2.Y.x`), mandatory pre-releases from 2.4, and
  a forward-port check that blocks a master release while a maintenance fix
  is missing there (`dev/release_lines.py`, `release.yml`).
- ruff check (bug-finding rules) runs in CI; `DEPRECATIONS.md` lists every
  deprecation. (#1324)
- `sequence_plotter` is split into smaller private helpers with snapshot
  tests; no behaviour change. (#1332)
- The batch example notebook and the project template use
  `from cellpy import batch` and the 2.2 plotting API. Migration-era batch
  tests were cleaned up. (#770)

## [2.2.3] - 2026-12-15

- Depends on `cellpycore==0.2.8`. Summary and raw `equivalent_full_cycles`,
  and summary `normalized_cycle_index`, now accumulate across `test_id` in
  row order (jepegit/cellpy#1296 / cellpy/cellpy-core#159). Per-test
  `test_cumulated_*` columns still restart. Reopening a saved `.cellpy`
  keeps the stored values; the new default applies when the summary or
  raw throughput is built. Single-test cells are unchanged.
- Opt-in per-cycle energy columns: `c.add_energy_columns()` or
  `make_summary(calculate_energy=True)`. Adds `charge_energy` /
  `discharge_energy` (raw energy unit), capacity-weighted mean potentials
  `potential_{charge,discharge}_mean_cw` (V), `energy_efficiency` and
  `voltage_efficiency` (discharge over charge, %), and
  `potential_hysteresis_cw` (V). Uses raw energy counters when present,
  else integrates V dQ. Default `make_summary` is unchanged. (#1291)
- Opt-in pulse DCIR: `from cellpy.utils.dcir import pulse_resistance` then
  `pulse_resistance(c, times=(10.0, 30.0), min_rest=60, max_pulse=60)` —
  one row per rest-then-pulse step with `r_first`, `r_<t>s`,
  `censored_<t>s`, `r_end`, `v_rest_end`, `i_pulse` (Ω from rest-end
  voltage). Raw-row based; `add_step_ir` stays step-table based. (#1292)
- Opt-in counter reset at caller-named steps:
  `c.reset_counters_at(cuts=[(test_id, cycle_num, step_num[, visit])],
  columns=("discharge",))` restarts raw capacity and energy at each named
  step visit, rebuilds steps/summary, and stores the cuts on
  `c.data.counter_resets` / v9 `meta.json`. `update()` re-applies them to
  cycles it re-reads (`reapply_counter_resets=False` drops them). A fresh
  `cellpy.get` of the raw does not; use `c.apply_counter_resets(records)`.
  (#1297)
- Step-jump IR (`add_step_ir` / `make_summary(calculate_ir=True)`) now
  reports ohms for every loader: current and potential are scaled from
  the step table's `raw_units` to V and A before V/I. Loaders that store
  current in mA no longer under-report by 1000×. (#1289)
- Shared `cumulate_per_step` helper for testers that restart capacity and
  energy at every step; `neware_nda` uses it so cycle totals are the sum of
  per-step counters instead of the last step only. (#1290, #1293)
- `cellpy serve` honours `reader.jupyter_executable` (and `--executable`),
  falls back to `python -m jupyter` in cellpy's own environment, and fails
  with a clear error instead of an unhandled `FileNotFoundError` when
  Jupyter is missing. (#660)

## [2.2.2] - 2026-12-10

- `cellpy.peek(path)` returns a cheap v9 manifest (meta, frame column lists,
  row counts, zip member sizes, summary `cycle_count`) from parquet footers
  only — no table bodies. `cellpy.read_frames(path, frames=("summary",),
  columns=None, cycles=None)` loads only the requested v9 frames with pyarrow
  column projection and optional `cycle_num` filtering. Summary-only does not
  open steps or raw. Existing `get` / `load_raw=False` behaviour is unchanged.
  (#1294)

## [2.2.1] - 2026-12-06

<!-- changelog-ids: ce106ccda650 c0068f5ee70d 9ce2f4f00972 34df4a2e4ad2 87e6b6b89c9e f197f3c0c824 04357a3ec15f 1c0b706862f6 caacb2c87ced 0b0546b33278 57220cbde6fb -->

- The benchmark compare no longer runs on pull requests. It runs on the Monday
  scheduled suite and on a manual CI (scheduled) dispatch, still on
  ubuntu-latest with uv against the committed v1.x baseline. Warn stays +20%
  and fail stays +100%. A slowdown does not fail the pull request. (#1178)
- Reopening a v9 `.cellpy` file restores `cellpy_units` from `meta.json`. A
  summary built after reopen uses the units that were saved.
  `cellpy.get(..., units={...})` still overrides the keys you pass, after the
  restore. A file saved with the defaults reopens with the defaults.
  `raw_units` is unchanged. HDF5 files do not store the mapping. (#1256)
- `cellpy.get(cell_name=)` keeps that name on the cell. It replaces the name
  taken from the filename and is what a later `get` of the saved file reports.
  The keyword is not forwarded to the loader. Omitting it still uses the file
  stem. `build_cellpy_file(..., cell_name=)` writes the same name. (#1255)
- A versioned reference-performance recipe,
  `cellpy.utils.rpt.ReferencePerformanceTest` (schema 1). Rates are absolute
  C. Dict, JSON, and TOML round-trip, including an `[rpt]` section on
  `CellpyConfig`. The builtin recipe is `c20_25c`. cellpy does not write the
  recipe onto the cell; a caller (BatBase) stores the dict and passes it
  back. (#888)
- `find_slow_cycles` and `find_rpt_blocks` turn a schema-1 recipe into cycle
  indexes and blocks. Summary setpoints are inclusive. Each test is matched
  on its own, so the same cycle number in two tests is not one peak. An HPPC
  peak still does not match `c20`. (#888)
- `c.get_cap(rpt=)` returns voltage curves for roles that set `curves`.
  `c.get_cycle_summary(rpt=)` copies the member rows and labels each one
  (`rpt_name`, `rpt_version`, `rpt_block`, `rpt_role`). `rpt_values(c, rpt)`
  returns one row per checkup. `get_summary` stays deprecated. A summary
  whose `test_id` is entirely missing is selected by cycle. (#888)
- `plot_rpt(cell, rpt)` draws summary capacity against cycle index and marks
  every member cycle of each matched block. The annotation is the block id,
  or `test.block` when more than one test is on the figure. Pass `ax` to mark
  a figure that already exists, and `y` to choose another summary column
  (default discharge capacity). Matplotlib is imported only when the function
  runs (`cellpy[plotting-mpl]`). Raw voltage curves stay on `get_cap`.
  `summary_plot` and `Batch.plot` are unchanged. (#888)
- Opt-in SoC re-anchoring. `add_soc(reanchor=...)` resets the Ah balance at
  deep discharges (`"deep_discharge"`), full charges (`"full_charge"`), chosen
  `(test_id, cycle)` pairs, or the capacity cycle of each block of a reference
  performance test (`ReferencePerformanceTest`, `"rpt"`, `"rpt:<name>"`), so a
  long carried campaign no longer drifts. Knobs: `reanchor_fraction` (default
  0.85), `reanchor_reference` (`"nominal"`, fade-aware `"previous"` /
  `"rolling"`), `reanchor_window`, `reanchor_min_gap`, `reanchor_state`,
  `reanchor_rpt_role`. The correction at each anchor is
  `ah_balance_reanchor_offset`. `refresh_after("nominal_capacity")` keeps the
  settings and rebuilds SoC after the C-rates. Default `reanchor=None` anchors
  once and adds no new column. Bare cycle numbers are refused. (#1276)
- `refresh_after` rebuilds SoC after `add_soc(anchor=<number>)`. The stored
  label is `explicit:<repr(float)>` and is read back (a value that used to be
  written with six digits, such as `10`, now reads `10.0`). `add_soc` without
  `carry_across_tests` keeps summary rows whose `test_id` is missing; those
  rows are their own window instead of being dropped. (#1276)
- `c.get_first_rest()` returns the raw rows of the earliest step whose type
  is exactly `rest` (not `ocvrlx_up` or `ocvrlx_down`).
  `first_rest_collector(batch).plot()` draws one voltage-versus-time curve
  per cell. The x axis defaults to `step_time`. A cell with no rest is
  skipped, named in a `UserWarning`, and listed on `meta.cells_skipped`.
  Plotly is the default (`cellpy[batch]`). `backend="matplotlib"` needs
  `cellpy[plotting-mpl]`. `get_ocv` is unchanged. Later slices (any step
  type, then every step of that type) stay on #352. (#352)
- Each first-rest curve stays inside that step's datapoint window
  (`datapoint_num_first`–`datapoint_num_last`, or legacy
  `point_first`–`point_last`). A later ustep that reuses the cycle and step
  number stays out. The same `test_id` split applies when the raw column is
  present. (#352)

## [2.2.0] - 2026-12-05

<!-- changelog-ids: 026f63eb7ad8 ca76c83ae846 -->

- Remote `scp://`, `sftp://`, and `ssh://` URIs honour an OpenSSH `Host` alias
  in `~/.ssh/config`: `HostName`, `User`, `Port`, and `IdentityFile` (the key
  is used only when `CELLPY_KEY_FILENAME` and `CELLPY_PASSWORD` are unset).
  `Include` is followed. The URI text stays as written. `ProxyJump` and
  `ProxyCommand` are not applied. `check_connection` prints the rewrite. (#687)
- Opt-in internal resistance from the jump between a charge or discharge and the neighbouring rest. `c.add_step_ir()` (or `make_summary(calculate_ir=True)`, or `summary_kwargs={"calculate_ir": True}`) writes `ir_start` and `ir_end` on those step rows, the first and last potential of the following rest, and the summary columns `ir_start_charge`, `ir_end_charge`, `ir_start_discharge`, `ir_end_discharge`, `relaxation_potential_charge`, `relaxation_potential_discharge`, `open_circuit_potential_charge`, and `open_circuit_potential_discharge`. Resistance is `(V_after - V_before) / (I_after - I_before)` in the step table's potential and current units (ohms when those are V and A). A rest is the immediately previous or next step of type `rest`, `ocvrlx_up`, or `ocvrlx_down`; an IR pulse in between leaves that side empty. CV and taper steps count with their charge or discharge, so the start jump stays on the constant-current step and the end jump is the step that meets the rest. Default `make_summary` does not add the columns. `ir_charge` / `ir_discharge` (`find_ir`, the tester's own resistance) are unchanged. (#313)
- Bio-Logic `.mpr` data-module version 3 now loads with `instrument="biologics_mpr"`. The records match version 2, with one extra byte before the data array. Versions 0 and 2 are unchanged. A file that uses the longer EC-Lab 11.50 module header is still not read. (#270)
- `cellpy.get(..., chunk_rows=n)` reads a PEC CSV export `n` rows at a time, through the same streaming builder as `build_cellpy_file`. For one file the returned cell's raw, steps, and summary match a `get` without `chunk_rows`. The CSV parse stays bounded by `chunk_rows` (plus the longest cycle); the cell then holds those frames. Several files are one continued test, and `max_raw_files_to_merge` does not apply. Only `instrument="pec_csv"`. A `.cellpy` file, another instrument, `step_kwargs` (including `usteps`), `summary_kwargs` other than `find_ir`, `load_raw=False`, or `cycle_opening` raises `ValueError` instead of being ignored. Rows with no cycle number, or cycle numbers that go back, still raise `LoaderError`. `build_cellpy_file` remains the path that never holds the raw in memory. (#1251)
- The v8 `.cellpy` load benchmark times five rounds, so one slow read on a shared runner is no longer the mean the CI baseline gate compares. Other single-round benchmarks stay at one round. The committed baseline is unchanged. (#1266)
- Opt-in: carry SoC across test files in one campaign. `add_soc(carry_across_tests=True)` cumulates one Ah window in summary row order and anchors once. The default still resets at each `test_id`. A numeric anchor stays the starting Ah of that window, and `refresh_after` keeps the flag. (#1268)

## [2.1.7] - 2026-12-04

* Opt-in rate-based check-up readings: `checkup_readings(..., rates=("3c4", "c4", "c20"))`
  matches cycles from the step-table peak `c_rate` within absolute
  `rate_tolerance` (default `0.05` C) and returns rated names such as
  `capacity_c4` / `capacity_3c4`. Token grammar (`cN` / `Nc` / `AcB`, reduced
  fractions only) lives in `cellpy.utils.rate_token`; matching in
  `cellpy.utils.rate_match`. Multi-regime pulse / HPPC cycles are rejected.
  Default behaviour with `rates=None` is unchanged. Per-rate tolerance via
  `{"rate": "c20", "rate_tolerance": 0.02}`.

* Opt-in derived SOC / Ah-balance summary columns via `c.add_soc()` (and
  `cellpy.utils.soc.add_soc_to_summary`): `soc_start`, `soc_end`, and
  `ah_balance_{start,end,max,min}`. Coulomb count from per-cycle
  charge−discharge Ah vs absolute nominal capacity; resets per `test_id`;
  default anchor is the first deep discharge ≈ nominal (`first_full_state`).
  Unclamped percent SOC; Ah-balance always in Ah. Default `make_summary`
  output is unchanged.

* `checkup_readings(..., cycle_policy="balanced")` is an opt-in guard that picks
  the last complete cycle whose charge and discharge capacities are within
  `balance_tolerance` of each other (default 0.1, so `Qch/Qdis` in
  `[0.9, 1.1]`). The default `cycle_policy="complete"` keeps the previous
  behaviour (last cycle with both a charge and a discharge step). Use the
  balanced policy to skip HPPC / pulse blocks that move far more Ah in one
  direction than the other. Falls back to the last complete cycle when none
  are balanced. Explicit `cycle=` still wins.

* `cycle_opening` renumbers the cycles of a test that starts with the "wrong" half-cycle, for example a full cell started with a discharge, where the tester counts discharge-charge as one cycle. `cellpy.get(path, cycle_mode="full_cell", cycle_opening="charge")` makes every cycle open with a charge: the leading discharge stays cycle 1 on its own, and each charge is paired with the discharge after it in the coulombic efficiency and the extracted curves. The raw cycle numbers and cycle-cumulative capacities are rewritten (cellpy-core `renumber_cycles`), and steps and summary are rebuilt. `"discharge"` does the mirror image. The default, `None`, keeps the tester's counter, so nothing changes unless you set it. The value is stored in the `.cellpy` file. `update()` always does a full reload for such a cell, `append_raw()` rebuilds from the whole raw, and `batch.load(..., cycle_opening="charge")` passes it to every cell. The streaming continuation and `chunk_rows` builds raise `ValueError` for it. (#359)

* Pin `cellpycore==0.2.7` (additive: `CellMeta.uuid`, `renumber_cycles` / `StepDirection`).

* Conda env files (`environment.yml`, `environment_dev.yml`, `github_actions_environment.yml`) pin `cellpycore ==0.2.7`, matching `pyproject.toml`. conda-forge's latest build is still 0.2.6, so a conda solve fails until the cellpycore feedstock picks up 0.2.7.

* A chunked PEC CSV read (`chunk_rows=n`) now picks the value it guesses the date format from the way pandas does for the whole file: it skips `"NaT"`, `"nan"` and empty strings, as well as missing values. Before, an export whose first `Real Time` or `Position Start Time` value was `"NaT"` was parsed date by date, so rows in another format later in the file got a date where the whole-file read gives NaT.

* `build_cellpy_file(..., chunk_rows=n)` and `append_to_cellpy_file(..., chunk_rows=n)` read a PEC CSV export `n` rows at a time, so a big export never sits in memory whole. Chunks are cut where a cycle ends and folded in like continuation files, and the frames are the same as without `chunk_rows`. A first pass over the cycle and capacity columns gives every chunk the whole file's cycle-number shift and forgotten-reset threshold. On a 1.4 GiB export, peak RSS is 1.3 GiB at 200 000 rows, and 0.7 GiB with `passthrough_columns=[]`. Without chunks the same build needs about 11 GiB (7.6 times the file, as measured on a 362 MiB export), or 2.9 GiB core-only. Smaller chunks use less memory but take longer, and the `.cellpy` file is up to a tenth bigger. Only `pec_csv` supports it. A file with rows that have no cycle number, or with cycle numbers that go back, raises a `LoaderError` that says to read it without `chunk_rows`.

* Loading one PEC CSV export needs much less memory. The `pec_csv` loader reads the file once instead of twice, no longer copies the frame between pandas and polars three times, and converts `hh:mm:ss.xxx` time columns without a Python call per row. The step table and summary get only the raw columns they read rather than a copy of the whole raw frame (all loaders). Frames are unchanged. On a 362 MiB export, peak RSS fell from 3.8 GiB to 2.7 GiB, and load time from 11 s to 6 s. The new `passthrough_columns` option (`cellpy.get(..., instrument="pec_csv", passthrough_columns=[])`) skips the columns cellpy does not map, so they are never parsed. Steps and summary stay the same. Peak RSS is then 0.9 GiB for the 362 MiB file and 2.9 GiB for a 1.4 GiB one. List names to keep a few of those columns.

* A mass, electrode area, or volume of zero or less no longer stops a load with a `ZeroDivisionError` from pint. `get_converter_to_specific` logs a warning that names the value and where it came from and returns NaN, so the gravimetric (or areal, volumetric) columns are NaN and the absolute ones are kept. (#1223)

* `CellpyCell.append_raw(files)` adds new raw files to a cell, for example one loaded from a `.cellpy` file, without reloading the raw files already in it. Only the files not yet recorded on the cell are read. They continue the cell's data points, cycles, and test time, and the step table and summary are rebuilt from the first new row. The result matches `cellpy.get([f1, ..., fN])`. Multi-file `cellpy.get([...])` now joins the raw frames once instead of re-copying the merged frame for every file. Results are unchanged. (#1226)

* `cellpy.readers.streaming.build_cellpy_file(files, path)` writes a v9 `.cellpy` file from many raw files without holding the merged raw data in memory, and `append_to_cellpy_file(path, files)` adds new raw files to an existing one the same way. After each file the new raw rows are written to disk, so peak memory stays near that of the largest single file rather than growing with the number of files. On 36 synthetic files (3.3 M rows), peak RSS was 0.53 GiB, against 2.0 GiB for the in-memory merge. Both functions take `mode="continuation"` (one test resumed across files) or `mode="campaign"` (one test per file), and give the same frames as `append_raw` and `merge(mode="campaign")`. `cellpy.get(path, load_raw=False)` opens a v9 file with only its steps, summary, and metadata; saving such a cell copies the raw data from the source file. (#1226)

* Metadata sources can store share URIs such as `smb://lab-share/pec/T1.csv`.
  Map the prefix to a local mount with `CELLPY_URI_MAP`
  (`prefix=/local/folder;…`, longest whole-segment prefix) or
  `config.paths.uri_map` (env wins). `cellpy.get(source=…)` and
  `batch.from_source` open the mapped path; `ExternalLink` keeps the stored
  URI. An unmapped unsupported scheme raises `ValueError` naming the setting.
  Mapped paths refuse `..` traversal after decoding. (#1222)

* `from_raw` / `append_raw` errors at `max_raw_files_to_merge` now name the
  count, the config knob, and the bounded-memory alternative
  (`build_cellpy_file` / `append_to_cellpy_file`). Streaming paths stay
  uncapped. (#1235)

* Arbin SQL xlsx and Neware xlsx loaders fill internal-resistance gaps with
  `ffill`/`bfill` instead of the removed pandas `fillna(method=…)` API. (#1225)

## [2.1.6] - 2026-11-29

* `checkup_readings` returns one named value per check-up quantity from a loaded cell: discharge and charge capacity in Ah, DC resistance in mOhm, and OCV in V, converted from the tester's units. A quantity that does not apply is left out. (#1221)

* Installation docs recommend uv first, then pip, then conda. They document `cellpy[legacy-files]` for the old `.h5` cellpy format: the PyPI `tables` wheel bundles HDF5, so neither conda nor a compiler is needed. (#1212)

* A regression test locks the `ica_collector` fix from 2.1.5.post9: a cell with one empty cycle frame is skipped instead of failing the whole batch. (#1203)

## [2.1.5.post11] - 2026-11-13

* `save_bundle` writes a `.cfz` file for cycles, summary, ICA, and DVA from the prepare path. `cellpy-figure` 0.1.0 is a dependency of the `batch`, `plotting-mpl`, and `all` extras. (#1132)

* Tutorials 01 and 02 load bundled example data instead of local Arbin files the reader does not have. (#1023)

* Search and social previews for the top docs pages now use a one-sentence description of that page. (#1023)

* Docs pages ask "Was this page helpful?" and a negative answer links to a GitHub issue, without Google Analytics. (#1023)

* Bio-Logic `.mpr` loader ignores the acquisition start time, so all timestamps fall at midnight. (#1164)

* `cycle_info_plot` shows a figure and returns `None` unless `get_axes=True`. The docstring and plotting guide now say so. Plotly then returns the figure. Matplotlib returns an axes tuple. (#1158)

* Neware `.nda`/`.ndax` loads keep the aux channels fastnda decodes: the cell
  thermocouple as `aux_temperature_cell`, the CPU temperature as
  `aux_temperature_cpu` and the single-cell voltage as
  `aux_potential_single_cell`. Before, `harmonize()` dropped them with a
  warning. (#1184)

## [2.1.5.post10] - 2026-10-20

* Edit batch plot function doc string. (#1153)

* The `batch` and `all` extras allow kaleido 1.5 (`kaleido>=0.1,<1.6`). (#1148)

## [2.1.5.post9] - 2026-10-19

* Improve function ica_collector. (#1152)

## [2.1.5.post8] - 2026-10-16

* Possible nominal capacity confusion. The Excel unit row is not applied, so a
  bare nominal-capacity cell stays the number on the sheet and is treated as
  mAh/g. (#1131)

* Neware `.ndax` loads report current in mA and capacity in mAh, taken from
  the fastnda column names. Gravimetric capacity and C-rate no longer treat
  those milli-unit values as A and Ah. (#1149)

## [2.1.5.post7] - 2026-10-03

* Summary facet rows keep a shared cycle axis when each row has its own
  y-scale. `share_y=False` no longer clears x-axis linking, including the
  group-average plot with spread.

* `refresh_after` recomputes step and summary C-rates after a mass, area, or
  nominal-capacity change. The rate is step current divided by the new
  absolute nominal capacity, using the same current-unit factor as
  `make_summary`.

* API reference: docstring examples render as highlighted code again.
  Eleven docstrings used a singular `Example:` section title, which griffe
  does not recognise, so the block became a markdown admonition and the
  `>>>` prompts turned into nested blockquotes. Renamed to `Examples:`, the
  two prose examples use fenced code blocks, the `list_templates` return
  description is one item, and a small essential test fails on any new
  `Example:` title. (#1128)

* Docs and docstrings made instrument neutral: generic prose in
  `cellreader` no longer calls raw files "res-files" or cellpy files
  "hdf5 files"; copy-paste docstrings in the Neware xlsx and Biologic mpr
  loaders name the right tester; unit/summary pages phrase the Arbin Ah
  example as one tester among many. Genuinely Arbin-specific text
  (drivers, `arbin_res`, `dataset_number`) is unchanged. (#1125)

* File pointers from external metadata sources (Epic M / M4). `MetaRecord`
  gains `files: tuple[FileRef, ...]` (`kind`, `uri`, `order`, `size`,
  `mtime`, `checksum`, `loader`); `cellpy.get(source=, key=, kind=, project=)`
  and `CellpyCell.from_source(...)` open the pointed-at raw / `.cellpy`
  files directly and fall back to `filefinder` only when a record has none;
  `batch.from_source(source, key, kind="tag")` builds journal pages from the
  records (rows without pointers use the journal file search). Explicit
  keywords still win over the source; `ExternalLink.files` records the URIs
  used and survives save/load. Records without `files` behave exactly as
  before. (#1107)

* Scheduled CI `pip install` job installs `cellpy[legacy-files,plotting-mpl]`
  so matplotlib is present for Agg plot-test collection (regression after
  matplotlib left the required set in #937).

* `cellpy info --check`: missing Arbin `.res` ODBC/mdbtools is a soft
  warning (exit 0); only imports/configuration failures exit non-zero. (#1111)

* Move the installable package from `cellpy/` to `src/cellpy/`. (#1109)

* Pluggable external metadata sources (read path). New
  `cellpy.readers.metadata_sources`: a `MetadataSource` Protocol
  (`name`, `fetch(MetaQuery) -> tuple[MetaRecord, ...]`), the
  `cellpy.metadata_sources` entry-point registry (`register`, `names`,
  `get_source`), and a null-object `fetch_meta` (unreachable or unknown
  source ⇒ empty layer; auth errors still raise). `MetaResolver` takes
  `external=` records into the journal/db layer *below* the journal row and
  `Resolution.origin_of()` / `explain()` name the source that won a field.
  `CellpyCell.fetch_meta(source, key=None, kind=, apply=, strict=)` pulls a
  record onto the cell and records an `ExternalLink` in
  `c.external_links`, persisted in v9 `meta.json` (`"external_links"`).
  `metadata_sources.testing.check_metadata_source` is the conformance kit
  for adapters. No push. The BatBase adapter ships in `cellpy-connectors`.
  (#784)

* Optional `SupportsIncrementalLoad` protocol (`load_since`) with
  `LoadMarker` and `IncrementalChunk`, hosted in cellpy. Shipped loaders
  stay full-read until they opt in. (#779)

* `load_since()` on `arbin_res`, `arbin_sql`, `neware_txt`, and
  `maccor_txt`: returns the harmonized rows read since a marker plus the
  next marker, which rewinds to the start of the last cycle so cycle-local
  capacity normalisation stays correct. Other loaders stay full-read. (#780)

* `CellpyCell.update()`: refresh a cell from a raw file that grew. Detects
  changes from file size/mtime, reads only the new rows for incremental
  loaders (arbin_res, arbin_sql, neware_txt, maccor_txt) and appends them
  through cellpy-core, otherwise reloads fully while keeping mass, area,
  nominal capacity, cycle mode and cell name. Works on cells loaded from a
  cellpy-file. Returns `True` when the frames changed. (#164)

* `cellpy.utils.live.poll(cell_or_path, interval, on_update=, until=,
  max_polls=, timeout=, stop_when_complete=True)`: follow a running test by
  calling `c.update()` on an interval; the run is recorded on
  `c.poll_status`. The unused `cellpy.utils.processor` module is removed
  (its thread-pool fan-out lives in `batch.runner`'s `executor="threads"`).
  (#781)

* Batch live refresh: `b.refresh()` (alias `b.update(live=True)`) calls
  `c.update()` on every loaded cell and returns `{label: changed}`;
  `b.poll(interval=, until=, max_polls=, on_update=)` repeats it, rebuilding
  `b.summaries` and the QC report (`b.last_report`) on ticks that changed.
  (#782)

* Docs: how-to guide "Pull cell metadata from a lab database" (BatBase via
  `cellpy-connectors`: install, `cellpy connectors configure batbase`,
  `fetch_meta` key kinds, `refresh_after`, `external_links`, field/unit map,
  troubleshooting), wired into the guides index, How-do-I and `llms.txt`.
  (#1023)

* Epic M: use `FileRef` size/mtime from the metadata source to skip stat-ing
  raw files on `update()`. Raw pointers that carry `size` / `mtime` are kept
  on `ExternalLink.file_refs` (persisted in v9 `meta.json`, omitted when
  empty) and `CellpyCell.update()` / `Batch.refresh()` / `poll()` treat the
  file as unchanged without a remote `stat` while they equal what was
  loaded; a differing or missing value, or `force=True`, falls back to
  today's path. A re-run of `fetch_meta` / `batch.from_source` refreshes the
  hints. (#1124)

## [2.1.5.post6] - 2026-09-25

* `summary_collector(...).plot()` keeps a lone charge or discharge series
  solid and drops the extra Direction legend; dash + that legend stay only
  when both directions share a panel. (#1096)

* Docs usability pass: tutorials get an "In this tutorial" box, working
  cross-links and shorter output; navigation regrouped (top tabs, "Use with AI
  agents", "Upgrading", tutorials split into core path and other instruments)
  with redirects for moved pages; new landing page, cheat sheet, guide figures,
  pipeline diagram, and a `CellpyCell` API page grouped by task. `to_csv`
  documents that its folder must exist. (#1023)

* MCP `find_cells(kind=raw)` lists raw files (including configured remote
  URIs), sets `needs_metadata`, and `load_cell` opens those URIs only when
  they sit under the configured root. (#1089)

* MCP `load_cell` forwards optional `nominal_capacity` to `cellpy.get`. (#1088)

* Docs: MCP `find_cells` (project + number range; empty cellpy offers raw,
  never a silent crawl) and a SAL 10–15 agent prompt. (#1080)

* `filefinder.find_by_project` lists cellpy or raw files by project token
  and inclusive number range. (#1076)

* Parse `<date>_<project><number>` cell filenames. (#1075)

* Docs: tutorials 01–02 use `full_cell`, `refresh_after`, and native `.cellpy`
  save/reload; How-do-I and first-hour link the numbered tutorials. (#1023)

* `cellpy.get` / batch recalc default `find_ir=True`, so `b.plot(ir=True)`
  gets `ir_charge` / `ir_discharge` without a second `make_summary`. (#949)

## [2.1.5.post5] - 2026-09-21

* Docs: add copy-paste prompts for LLM agents, with tracked `latest` RTD
  links. (#1064)

* Docs: copy button on the agent prompt snippets (`content.code.copy` on
  fenced `text` blocks). (#1064)

## [2.1.5.post4] - 2026-09-20

* Changelog: move leftover Unreleased notes onto the 2.1.5 / post1 / post2
  headings they already shipped in.

## [2.1.5.post3] - 2026-09-20

* Docs: add site-root `llms.txt` and `llms-short.txt` for agent crawlers.
  (#1054)

* Docs: drop repeated stdio JSON and VS Code `servers` copy from the MCP
  getting-started chapter. (#1053)

* `cellpy mcp check [--client cursor]` spawns the MCP server the way a chat
  client does (from the client's own `mcp.json` with `--client`), runs the
  MCP handshake, lists the tools and calls `list_instruments`; exits 1 with
  the decisive line (missing interpreter, banner on stdout, last stderr
  line) when it cannot. `cellpy mcp install` hints at upgrading `cellpy-mcp`
  when the installed build does not know the requested client. Docs: an
  "Ask your agent to do it" checklist on the MCP page, so "install cellpy
  MCP and test it" is something an agent can carry out end to end.

* Exercise the live cellpy-connectors CLI plugin from a GitHub dev
  dependency. (#1060)

* Third-party packages can add `cellpy` subcommands via the
  `cellpy.cli_plugins` entry-point group. `--help` lists the name without
  importing the plugin; built-in command names win. (#1058)

* Discover CLI plugins via the `cellpy.cli_plugins` entry-point group
  without mounting them on the live CLI. (#1055)

## [2.1.5.post2] - 2026-09-17

* Docs: glossary mapping battery-lab terms (CE, C-rate, OCV, IR, areal,
  SOC, …) onto cellpy names, wired into Concepts, How-do-I, units, and
  the data-structure page. (#1023)

* Docs: connect Cursor, VS Code, Claude, and other stdio MCP clients to
  cellpy — `docs/getting_started/mcp.md`, with WSL vs Windows `mcp.json`
  and `cellpy mcp install --list-clients` through the shim. (#1051)

* Packaged default for `file_names.cellpy_file_extension` is now `cellpy`
  (was `h5`), so a fresh install looks for and writes `<run>.cellpy`.
  Existing `cellpy.toml` / legacy conf that set the key are unchanged.
  (#1028)

* `cellpy setup` creates missing configured local folders (including `raw/`)
  on a re-run, not only on first-time `--reset`. Remote `OtherPath` URIs are
  still skipped, and `setup -i` with an existing config no longer crashes on
  `instrumentdir`. (#1037)

* Docs: `[db_cols]` in `cellpy.toml` maps cellpy field names to the Excel
  db's row-1 headers, so a renamed (or never-default) column is a config
  edit rather than a sheet rewrite. Worked snippet, batch-database
  subsection, and a How-do-I entry. (#1038)

* `cycles_plot(..., backend="matplotlib")` no longer raises
  `ValueError: arange: cannot compute length` when every selected cycle is a
  formation cycle (e.g. `cycles=[1, 2, 3]` with the default
  `formation_cycles=3`); the formation cycles are drawn, and with
  `show_formation=False` an empty axes is returned with a warning. (#1026)

* Custom loader raises `LoaderError` naming a declared-but-absent column
  instead of silently dropping it. (#761)

## [2.1.5.post1] - 2026-09-10

* Fix the capacity doubling that came back for Arbin data: the per-cycle
  rebase in `normalize_reset_granularity` only ran for loaders that declared
  a `reset_granularity`, and no Arbin loader does. It now handles every
  cumulative capacity/energy column present, treating undeclared columns as
  `PER_CYCLE` with a forgotten-reset guard: a cycle whose first value exceeds
  1 % of the column's largest magnitude (`CYCLE_START_RTOL`) is rebased to
  start at 0, legitimate first-sample increments are left alone, and one
  `UserWarning` reports the columns and how many cycles carried over. Kit
  check 7 now asserts the cycle-starts-at-0 property. `.cellpy` files written
  by ≤ 2.1.5 keep the un-rebased raw; regenerate them from raw
  (`force_raw_file=True`). (#989)

## [2.1.5] - 2026-09-09

Patch release — docs on-ramp and How-do-I index (#1023),
`cellpycore==0.2.6`, collected-summary direction layout, batch
journal/db warnings, and the `skip_file_search` journal crash.
Additive, no breaking changes. Ships on `cellpycore==0.2.6`
(empty-tail no-op, core #147; gap-append mid-step trim, core #148).

* Drop the two strict xfails on `test_empty_tail_is_noop` and
  `test_gap_append_mid_step_equals_full_load` now that core lands the
  empty-tail no-op and gap-append mid-step trim.

* Collected summary plots (`summary_collector(...).plot()`) draw charge and
  discharge of the same quantity in one panel: charge solid, discharge dashed,
  one legend entry per cell/group plus a separate "Direction" legend.
  `combine_directions=False` restores one facet per variable. The
  `fullcell_standard_*` families also collected the CV split of every column
  (10–12 facets instead of 4); `summary_options` now requests the declared
  columns literally and `collect_summaries` takes a column list that names a
  `*_cv` / `*_non_cv` column literally. (#1009)

* `batch.load` warns when a cached `cellpy_batch_<name>.json` is reused while
  db arguments were passed (the database is not re-read; use
  `allow_from_journal=False`). The Excel db reader warns once per configured
  `db_cols` header that is missing from the sheet instead of silently
  returning empty values. (#1008)

* `journal_from_db(..., skip_file_search=True)` works with the Excel db reader
  (and JSON readers that do not carry paths) instead of raising
  `ValueError: All arrays must be of the same length`; `raw_file_names` /
  `cellpy_file_name` are `None` per cell until filled. (#1017)

* Golden equality test for incremental updates (L6): head + tail through
  `update_core_data` must equal a full load on raw/steps/summary. (#778)

* Docs: every class and function in the API reference now has a collapsible
  "Source code in …" block showing its implementation (mkdocstrings
  `show_source`). (#1015)

* Docs: new top-level **How do I…?** page — the whole documentation set
  indexed by question, with the shortest working snippet under each and a link
  to the detail. Fixes `c.get_ocv(ocv_type=..., cycle_number=...)` in Basic
  usage: the real signature is `get_ocv(cycles=..., direction="up"|"down", …)`,
  so the documented call raised `TypeError`. (#1023)

* Docs: new **Your first hour with cellpy** on-ramp — a linear, verified
  walkthrough on the bundled example data (install, check, load, read the
  summary, plot, one cycle's curve, save/export) that ends by switching to the
  reader's own file with the three arguments the example supplied for free
  (`instrument`, `mass`, `cycle_mode`). Installation gains a full optional-extras
  table (`batch`, `plotting-mpl`, `legacy-files`, `notebook`, `fit`, `all`) with
  what each one is needed for. (#1023)

* Docs: new how-to guide **Understand the step table** — what a step row
  holds, the step types the classifier actually emits (uncategorized is `""`,
  not `not_known`), the ordered classification rules and the `raw_limits`
  thresholds behind them, and the three ways to correct a misclassification
  (`override_raw_limits`, `override_step_types`, `step_specifications` — the
  last of which replaces the classifier rather than extending it). Corrects the
  stale step-type list in the data-structure page. (#1023)

* Docs: new reference page **Summary columns** documenting all 58 columns of
  a default `c.data.summary` — identity, capacities, the `cycle_mode`-dependent
  coulombic efficiency/difference, losses, shifted capacities, the RIC family,
  rate/throughput/equivalent-full-cycles, end-of-cycle potentials, and the
  schema fields the engine does not populate. Formulas verified numerically.
  Also corrects the units guide and Troubleshooting: the **bare**
  `charge_capacity` column is in `raw_units` (the tester's unit) while
  `charge_capacity_absolute` is in `cellpy_units` — for an Arbin `.res` file
  that is a factor of 1000. (#1023)

* Docs: new how-to guide **Get your data out** — a chooser table plus
  per-format detail for `save` (.cellpy), `to_excel`, `to_csv`, `to_bdf`,
  the raw pandas frames, `b.summaries` and `b.export_project`, with a
  what-survives-which-format matrix. Flags that batch frames are polars while
  per-cell frames are pandas. Fixes `c.to_excel(out_folder)` in the file-formats
  page — `to_excel` takes a file name, `to_csv` takes a directory. (#1023)

* Docs: new **command-line reference** covering every `cellpy` sub-command
  and option (`setup` incl. `setup migrate`, `info`, `edit`, `new`, `run`,
  `serve`, `pull`, `convert`, `mcp`) plus the global `-q` / `--verbose` /
  `--no-color` flags. The Check-your-installation page's sub-command table was
  incomplete and listed `migrate` as a top-level command. (#1023)

* Docs: new how-to guide **Set up the cellpy database** — which of the
  example sheet's 67 columns actually have to be filled in, that `exists > 0`
  gates batch selection, that `cell_type` becomes the cell's `cycle_mode`, how
  `b01`-`b07` batch columns work, how `file_name_indicator` is globbed into raw
  paths, the `argument` column's `key=value;key=value` form, the db-column →
  journal-column map, and why cached-journal reuse makes spreadsheet edits look
  like they did nothing. (#1023)

* Docs: new how-to guide **Plot one cell** — what `summary_plot`,
  `cycles_plot`, `raw_plot` and `cycle_info_plot` are each for, the
  returns-a-figure vs shows-it-itself split, discovering plot families with
  `cellpy.plotting.families()`, backend choice, `return_data=True`, and saving
  figures (`write_image`, `write_html`, `savefig`). (#1023)

* Docs: new how-to guide **Units, mass, area and C-rates** — `raw_units` vs
  `cellpy_units`, the default unit table, changing units per load (`units=`),
  per session (`[units]` in `cellpy.toml`) and on a loaded cell
  (`refresh_after`), the `units_label` / `with_cellpy_unit` label helpers,
  mass / area / loading, the gravimetric-areal-absolute column split, and
  nominal capacity with `nom_cap_specifics`. Fixes a wrong schema name in the
  data-structure page (`cumulated_capacity_throughput` →
  `test_cumulated_capacity_throughput`). (#1023)

* Docs: new symptom-indexed **Troubleshooting** page covering the
  `get`-returns-`None` trap, choosing the right loader, Arbin `.res` drivers,
  legacy `.h5` files, the 1.0 mg default mass, the `anode` default
  `cycle_mode`, the gravimetric/areal/absolute capacity columns, optional
  plotting dependencies and batch journal reuse. Linked from the landing page,
  Getting started, Basic usage and Check your installation. Also fixes an
  unrecognised `cycle_mode="full-cell"` spelling in the loading tutorial.
  (#1023)

## [2.1.4] - 2026-09-08

Patch release — the last of the `v2.1.x` reactive stream before Stage 5 (2.2)
work starts. Additive, no breaking changes; one behaviour change on load
(#989, below). Ships on `cellpycore==0.2.5` (legacy `cycle_mode` list
unwrapping, core #143).

* Batch journal JSON files have a top-level `version` (missing means 1).
  New writes store 1; a newer file version warns and still loads. (#1000)

* Text in the cellpy_db `group` column is kept as journal `group_label`, so
  `summary_collector(..., group_it=True)` uses those names as default legend
  labels. Numeric group ids stay unlabeled; `custom_group_labels=` still
  overrides. (#982)

* `cellpy setup` writes (or refreshes) `cellpy.toml` only. It no longer
  creates a new legacy `.cellpy_prms_*.conf`; convert an existing one with
  `cellpy setup migrate`. (#960)

* Missing `mdb-export` on Linux/macOS raises `OptionalDependencyError` naming
  mdbtools (`apt` / `brew`). `list_instruments()` still lists loaders that
  fail to import, with `available=False` and a `reason` a UI can show, and
  marks `arbin_res` unavailable when mdbtools is absent. (#938)

* `matplotlib` and `ipykernel` are no longer required pip dependencies.
  Use `cellpy[plotting-mpl]` / `cellpy[notebook]` (or `cellpy[all]`) when you
  need them; a missing matplotlib backend raises `OptionalDependencyError`.
  (#937)

* After load, vendor capacity/energy that does not already start at 0 each
  cycle is rebased so it does; a `UserWarning` names the columns when values
  actually change (1.x kept the tester column as-is). (#989)

* `b.plot(ir=True, direction="discharge")` shows an IR panel: it prefers
  `ir_discharge`, falls back to `ir_charge` with a warning if that column is
  missing, and warns instead of silently skipping when neither IR column is
  in the summary. (#949)

* `summary_collector(..., custom_group_labels=...).plot(spread=True)` keeps
  those labels in the Plotly legend (same as the non-spread plot). Per-panel
  y-limits stay `y_ranges=` — do not reuse `fig.update_yaxes(..., row=N)`
  from a non-spread figure. (#948)

* `layout="per_cycle"` + `direction="both"` ICA/DVA collected plots show
  cell labels in the Plotly legend instead of group numbers. (#983)

* `cellpy new` honours `no_input` when the project directory does not exist:
  `cli_api.create_project(..., no_input=True)` creates the directory instead of
  prompting, so it can be driven from a script, a GUI, or an MCP tool. (#990)

* `cli_api.list_templates()` returns the batch templates as data (default,
  registered, local, and the template directory), and `cellpy new --list`
  renders its listing from that same dictionary so the two cannot drift
  apart. (#991)

* Docstring cross-references name their target by its importable dotted path
  again — `cellpy.readers.capacity_curves.get_cap` rather than a bare
  `get_cap` — so IDEs, `help()` and docs tooling can follow a thin wrapper to
  the delegate that documents its arguments. A new test resolves every such
  reference, so a future docs pass cannot quietly drop the paths again. (#993)

## [2.1.3.post2] - 2026-09-02

Post-release of 2.1.3 — one `IcaOptions` recipe for collect and verbs, ICA/DVA
docs, and clearer errors for empty cycles and unknown batch labels.

* `collect_ica` / `collect_dva` take the same `cellpy.ica.IcaOptions` recipe
  as `dqdv` / `dvdq` (smoothing, FWHM, normalize, …) and keep `cycles` /
  `transforms` as collect-level keyword arguments. The thinner
  `cellpy.collect.IcaOptions` still works and warns (removal 2.3). (#987)

* ICA / DVA guide documents how to construct `IcaOptions`, pass it as
  `options=`, and use `.replace()` for one-off tweaks, plus the collect
  verbs that share the same recipe. (#986)

* `from_cells` raises `ValueError` naming every value that is not a cell (and
  the type that arrived) instead of accepting it and quietly producing a
  thinner collection later. `collect_summaries` warns and names the cells it
  leaves out, so a collection narrower than your cell list says why. (#939)

* `b.mark_as_bad("typo")` raises `ValueError` naming the batch's cells instead
  of recording a label that can never be dropped, and `b.drop("typo")` warns
  rather than doing nothing quietly. `drop_cells_marked_bad` stays silent about
  labels dropped in an earlier session (`bad_cells` survives `save`). (#950)

* `ica.dqdv` / `ica.dvdq` raise when the cycle frame is empty (missing
  requested cycle) instead of claiming missing curve columns. (#971)

* Sync conda env files with `pyproject.toml`: pin `cellpycore ==0.2.4`,
  `sqlalchemy >= 2.0.0`, and `xlrd >= 2.0.1`. Add `xlrd>=2.0.1` to
  install requires (old `.xls` loaders). (#969)

* Zensical API pages no longer show raw Sphinx roles (`:class:`,
  `:meth:`, `:func:`); library docstrings use markdown code spans. (#967)

## [2.1.3] - 2026-08-16

Patch release — batch load/plot/docs, CLI quietness, collect/plot polish, and
cheaper remote `.cellpy` writes. Additive, no breaking changes. The interim
`v2.1.3.post1` packaging tag (2026-08-25) is folded into this section.

* Batch docs start from ``b = batch.load(...)`` (what ``b`` can do, including
  ``b.plot()``) instead of a "Facade" heading. Public ``Batch`` methods have
  Shift-Tab docstrings. (#963)

* ``batch.load`` no longer treats a filefinder miss as success: cells with
  no raw files and no local ``.cellpy`` are ``FAILED`` (not an empty
  ``LOADED`` cell), ``find_files`` warns with the labels, and load warns
  pointing at ``batch.result.report()``. (#962)

* Missing ``env_file`` is named in the ``UnderDefined`` remote-auth error
  (and a load-time warning) instead of only mentioning ``CELLPY_PASSWORD`` /
  ``CELLPY_KEY_FILENAME``. (#961)

* `Batch.drop` (and `drop_cells_marked_bad`) remove the cell from the store,
  not just the cache, so `plot` / `summaries` / `report` work without a
  following `update()`. `mark_as_bad` stays a session flag. (#952)

* Collected summary y-axis titles include units
  (`Charge Capacity (mAh/g)`, `Coulombic Efficiency (%)`).
  `spread=True` legends use `custom_group_labels=`, and facet rows follow
  the collected `columns=` order top to bottom. (#947)

* `Collection.plot(backend="matplotlib")` no longer raises
  `TypeError: warn_once() missing 1 required positional argument`. It keeps
  aliasing to the seaborn layout path (and now actually returns a figure -
  the y-label mapper crashed on the summary path). (#925)

* `cycles_collector(b).plot(layout="per_cell")` follows the shared cycle
  legend policy: more than `legend_cycle_limit` cycles (default 8, the same as
  the single-cell `cycles_plot`) get a colorbar instead of a legend hundreds of
  entries long. `force_colorbar` / `force_legend` override. (#928)

* Grouped summary collections plot the way they were collected: facets follow
  the `columns=` order instead of coming out alphabetical (derived series such
  as the CV split or a normalized retention curve keep their own order after
  the requested ones), `custom_group_labels=` reach the legend (integer *and*
  string group ids now match; an unlabelled group keeps its id), and the legend
  title of a grouped summary is **Group** rather than **Cell**. `legend_title=`
  and `order_variables=` still override. (#923)

* `cellpy setup` reports one line per real action instead of narrating itself.
  The parameter dump (`init_filename`, `dst_file`, `not_relative`, …) moved to
  `--verbose`, a dry run states each file once instead of twice in two
  formats, and **`--silent` is now genuinely silent** - it used to stop the
  questions but still print ~25 lines. A per-command `--silent` / `--debug`
  now also reaches the structured output, not only the plain lines. Copy pass
  over the remaining commands (`edit`, `new`, `pull`, `serve`, `setup
  migrate`): no more `[cellpy] (cmd)` prefixes, 80-column rules, apologies or
  `RUNNING SOMETHING ELSE` debug prints, and several bare `print()` calls that
  bypassed `echo=` (and `--silent`) now go through it. `cellpy new --list`
  shows template locations instead of Python tuples, `cellpy pull` with
  nothing selected and `cellpy edit <unknown>` are real usage errors (stderr,
  exit 2). (#891)

* `cellpy info` and `cellpy info --check` report rather than narrate. The check
  run is one line per check with a symbol, a short detail and a hint when it
  fails, closing with `N of M checks passed` - instead of `=== checking ===`
  banners, 80-column rules, a page of probe output per check and a
  `failed!!!!` line that shipped with a stray `f`. The probe narration is still
  there under `--verbose`. **`cellpy info --check` now exits 1 when a check
  fails** (it always exited 0), so it can be used in a script. A path setting
  that *may* be remote is now only skipped when the value actually is remote,
  so a broken local `cellpydatadir` is reported instead of excused. Output
  lines changed: `[cellpy] version: X` is now `cellpy X`, and
  `[cellpy] -> <path>` is now `config   <path>`. (#891)

* `executor="processes"` writes ``.cellpy`` in the worker on a raw load and
  lazy-reopens on the parent, so ``batch.load(..., save_cellpy=True)`` no
  longer crashes with ``None.save``. Cached ``None`` is not treated as
  loaded. (#920)
* Fix batch tqdm bars: thread children start when a worker runs (not on
  submit) and complete before close so Jupyter does not leave red 2/3
  widgets; the overall bar ``reset()``s its total after the journal exists
  so 4/25 no longer looks full. `batch.load` documents when to use
  ``executor`` and that ``config.batch.auto_use_file_list`` needs ``project``
  to match the raw folder name exactly.
* `batch.load` / `Batch.update` show tqdm progress on a TTY or in Jupyter
  (`progress=None` auto, `False` off, `True` force, or a callable). Overall
  bar covers journal → search → cells → persist; per-cell bars cover
  copy / parse / save. `executor="threads"` draws one child bar per in-flight
  cell; `processes` keeps the overall bar only. The 3-arg `on_progress`
  callback is unchanged. (#916)
* CLI: new global `--quiet` / `-q`, `--verbose` and `--no-color` options.
  `--quiet` reports problems and the output you asked for (`cellpy info` still
  answers) and drops progress chatter; colour is otherwise automatic and
  honours `NO_COLOR`. `cellpy run` without a NAME, or with a NAME but no
  `--journal` / `--key` / `--folder` / `--cellpy-project`, is now a real usage
  error on stderr with exit code 2 — it used to print hand-made usage text (or
  a flag dump and an apology) to stdout and exit 255 or 0. `cellpy convert`
  reports a rejected `--to` on stderr. (#891)
* Figure export is discoverable from a collector: `BatchCollector.to_image()`
  returns image bytes and `BatchCollector.save_figure(path)` /
  `Collection.save_figure(path)` write one to disk. `.save()` still writes
  frame + `meta.json` only, and now says so and names the figure API. (#926)
* `Batch.export_project(destination)` writes a shareable `.cellpy` + journal
  bundle (2.x replacement for `duplicate_cellpy_files`). (#878)
* Run the real `essential` and `full` CI gates once for every PR targeting
  `master` and every `master` push; remove same-named docs-only no-op checks
  that could mask test results. (#876)
* Validate collected `layout=` / `kind=` / `method=` (raise on unknown values);
  `layout='film'` aliases `kind='film'` so apps no longer get a silent wrong
  line plot. (#874)
* `spread_plot`: mean traces get a real `hovertemplate` (group/cell, variable,
  cycle, mean, std); Upper/Lower Bound band traces use `hoverinfo='skip'`. (#875)
* Collector help is usable from Jupyter: `summary_collector`, `cycles_collector`,
  `ica_collector` and `dva_collector` spell out the kwargs people actually pass
  (`columns`, `group_it`, `custom_group_labels`, `rate`, `cycles`, `mode`,
  `voltage_resolution`, …) in their signature and a Google-style docstring, and
  point at `SummaryOptions` / `CurveOptions` / `IcaOptions` for the rest.
  Shift-Tab no longer shows a one-line wrapper and `**overrides`. (#924)
* `summary_collector(b, family="fullcell_standard_gravimetric")` (or `y=`, the
  `summary_plot` alias) builds the collection from a registered plot family,
  resolved against the first loaded cell's summary schema. Explicit `columns=`
  / `options=` still win; an unknown name raises the same `ValueError` that
  lists the known families. (#927)
* Fix scheduled CI: keep `sqlalchemy-access` Windows-only in conda env files,
  and install `legacy-files` (PyTables) in the scheduled pip matrix. (#885)
* Iterative fixes: document for devs how to add plots. (#892)
* `arbin_sql_h5` two-stage load reads the export once: `parse()` caches the HDF
  frames and the temp copy for the following `loader()`, `parse()` honours
  `refuse_copying`, and when the harmonize prefetch succeeds the legacy
  row-wise datetime decode (whose only product is a raw frame that is
  discarded) is skipped. Prefetch failure still takes the full legacy path.
  (#902)
* Remote loads are cheaper: an `OtherPath` builds its credentialed filesystem
  once and reuses it for `is_file` / `stat` / `copy`, and `from_raw` no longer
  STATs a remote raw file it is about to copy (the copy raises if it is
  missing). Missing local files still raise `NoDataFound`. (#901)
* `config.batch.auto_use_file_list` is wired into `journal_from_db` /
  `find_files`: when enabled (default stays **false**) the raw-file directory
  is dumped once — scoped to the batch `project` by an exact join — and every
  cell is matched against that list instead of searching the tree per cell. A
  missing project folder raises with the joined path instead of producing an
  empty journal. (#900)
* Docs: `batch.load(..., executor="threads")` and the other measured speed
  knobs (`auto_use_file_list`, `save_cellpy`, cold reopen) are documented for
  agents; CONTRIBUTING warns about a mixed pip/conda `pyarrow`. (#903)
* Per-cell `search_for_files` searches sub-folders with
  `rglob(..., files_only=True)`, so a remote search can use the single
  `find -L` listing instead of walking the tree per cell. (#899)
* v9 `.cellpy` writes parquet members with zstd level 3 so new files stay
  near the old DEFLATE size without a second zip compressor. Snappy members
  from #898-era files still load. (#912)
* v9 `.cellpy` writes its parquet members with `ZIP_STORED` instead of
  DEFLATE-ing already-compressed parquet, cutting seconds off every `save`.
  `meta.json` stays deflated; the file format is unchanged. (#898)
* Remote `rglob(..., files_only=True)` keeps the `find -L` listing when `find`
  exits 1 because a sibling directory was unreadable, instead of discarding it
  and falling back to the slow SFTP walk. (#897)
* Example notebooks use the 2.1 schema and public APIs (`c.schema`,
  `potential` / `cycle_num` / `step_type`, `cellpy.readers.data_structures`,
  registered `summary_plot` families). `cellpy.get` docstring examples load
  `.cellpy` files and pass `nominal_capacity=`. (#940)

## [2.1.2] - 2026-08-09

Patch release — plotting and collect improvements for app builders, config and
CLI correctness fixes, and safer cellpy-file writes. Additive, no breaking
changes. The interim `v2.1.1.post7` / `v2.1.1.post8` tags and the `v2.1.2a1`–
`v2.1.2a4` pre-releases are folded into this section.

### Plotting and collect

* `PlotFamily.summary_options(hdr)` returns ready `SummaryOptions`, so
  `collect_summaries(batch, options=family.summary_options(hdr))` produces the
  columns a family declares. Families now carry the CV partition they need
  (`*_split_constant_voltage` and the full-cell families no longer depend on the
  caller knowing to pass `partition_by_cv=True`), and the synthetic `mod_01_*`
  retention column is materialised by a real transform. On the demo cell the
  number of registered summary families an app can actually plot goes from 8/20
  (defaults) to 15/20 — the rest lack `*_absolute` source data. `transforms()`
  is documented as the `summary_plot` normalization spec, not a collect
  transform. (#868)
* New `cellpy.collect.normalize_column_on_max`, the counterpart of
  `normalize_column` for normalising against a column's own maximum. (#868)
* `raw_plot` can now be bounded: `cycles=` selects cycles (as the other plot
  families already allow) and `max_points=` thins the traces with min/max
  decimation per bucket, so spikes survive where plain striding would drop
  them. Both are plumbed through `RawPrepareConfig`, and the cycle filter runs
  before the frame is copied. On the bundled demo cell `plot_type="full"` drops
  from 18 MiB of figure JSON to 0.33 MiB at `max_points=5000`. (#867)
* `cellpy.collect.collect_dva`: multi-cell DVA collection (mirrors
  `collect_ica`), returning a `Collection` with the same `Collection.plot()` /
  grouping / save entry points; `dva_collector` convenience wrapper. (#863)
* In-memory static figure export: `collection.to_image` /
  `cellpy.plotting.write_image` (PNG/SVG/PDF bytes). (#818)
* ICA plotter: honour `direction` for line layouts, including
  `direction='both'`. (#821)
* `ica_plot` / `dva_plot`: dash discharge (dotted) vs charge (solid) when
  `direction='both'` so the two half-cycles stay distinguishable on a static
  export. (#862)
* Pretty-print cycles collector facet strips (`Cycle N` / cell label, not
  `cycle_num=`). (#820)
* Honour `share_y` / `match_axes` on collected summary `spread_plot`. (#817)
* **Bug fix (collect):** `group_it=True` averages multi-member groups even when
  some groups are singletons. (#816)

### Configuration and CLI

* `cellpy info`, `cellpy edit config` and `cellpy info --check` now act on the
  config file that is actually loaded (`cellpy.toml` before a legacy `.conf`),
  and name a shadowed legacy file instead of pointing at it. (#851)
* `cellpy info --configloc` names a project `cellpy.toml` when one applies (and
  outranks the user file). (#853)
* `config.override()` is thread-/task-local via `contextvars` (no cross-talk
  between concurrent jobs). (#850)
* **Security:** config file dump/load no longer persist or accept legacy Arbin
  `SQL_PWD` / `SQL_UID` under `[instruments]` (env-only credentials). (#849)
* Keep default `cellpy setup` off the reader stack: `--check` / `--deps` are
  opt-in; `--no-deps` deprecated. (#839)
* Speed up CLI cold start: lazy package/CLI imports so `cellpy info --version`
  no longer loads the full reader stack. (#837)

### Data and files

* Atomic `.cellpy` / `.h5` writes: `save` stages next to the destination and
  replaces it only when complete, so an interrupted save no longer corrupts or
  destroys the file. (#845)
* `refresh_after` + `SUMMARY_META_DEPENDENCIES`: rebuild meta-dependent summary
  columns after mass / area / nominal-capacity / cycle-mode edits without a
  full `make_summary()`. (#846)
* `cellpy.get`: when `instrument=` is set, do not auto-pick the native `.h5` /
  `.hdf5` format. (#819)

### Documentation

* Tutorial notebooks are no longer duplicated. The top-level `examples/` folder
  holds the single maintained copy — the one the docs link to as a download —
  and `docs/examples/` now contains only generated markdown, figure directories
  and screenshots. `dev/render_example_notebooks.py` renders from `examples/`
  into `docs/examples/`, covering every tutorial, so `08_batmo_bdf` and
  `09_loading_pec_data` gain documentation pages. The batch tutorial moves to
  `examples/batch_utility/cellpy_batch_processing.ipynb` (page:
  `examples/batch_utility/cellpy_batch_processing.md`), and committed run
  artifacts under `docs/examples/` (cellpy files, dumps, output CSVs) are gone.
  `09_loading_pec_data` no longer sets the removed `prms.Reader`. (#869)

* Release-prep documentation sweep. The **Incremental capacity analysis** and
  **Batch processing** tutorials taught API that was removed in 2.1 and could no
  longer be run as written; both notebooks were rewritten onto the current API,
  re-executed, and re-rendered, so their code, tables and figures are real again
  (`prms.Paths` -> `cellpy.config.paths`, `collectors.Batch*Collector` ->
  `cellpy.collect` with `.show()` -> `.plot()`, `ica.dqdv_cycle` / `dqdv_cycles` /
  `dqdv_np` -> `ica.dqdv`, `y="dq"` -> `y="dqdv"`, `get_cap().voltage` ->
  `.potential`, and polars-aware access to `b.summaries`). Also corrected the
  frame-type claim in *The fundamentals of cellpy* (pandas per-cell, polars in
  `cellpy.collect`, parquet on disk), nine factual errors in the *About loaders*
  developers-guide section, and "deprecated, removal in 2.1" wording in the
  migration guides for API that has since been removed. (#866)

### Chores

* Ignore stray local leftovers `cellpy_batch_test_batch.json` and
  `testdata/hdf5/20160805_test001_45_cc.cellpy`. (#855)

## [2.1.1.post6] - 2026-08-02

- Batch load: ``AUTO`` prefers existing ``.cellpy`` (new ``NEWEST`` for freshness checks), ``force_recalc`` remakes steps/summary, and skip rewriting cellpy files already loaded from disk. (#825)

## [2.1.1.post4] - 2026-07-31

Post-release of 2.1.1 — batch JSON load path, metadata peek, ingestion-form schema.

* `cellpy.instrument_meta_schema(instrument)` describes `cellpy.get` metadata
  knobs for building per-instrument ingestion forms. (#800)

* Lightweight `cellpy.read_meta(path)` peeks v9 / HDF5 cellpy-file metadata
  without loading raw/steps/summary frames. (#799)

* Batch: load BatBase / custom JSON journals via `cellpy.batch.load(..., db_reader=...)`
  with file search after read (`reader=` alias). (#345)

* Add issue-flow as a uv `dev` dependency so agents get the CLI from
  `uv sync` / `uv run issue-flow`. (#809)

* App-friendly collected figures: theme / label / height hook (or pass a
  FigureSpec). (#801)

## [2.1.1.post3] - 2026-07-30

Post-release of 2.1.1 — silence loader-discovery WARNING spam for apps.

* `list_instruments()` is quiet by contract: expected loader-probe skips
  (no `DataLoader` / missing custom def) log at DEBUG on the module logger;
  the scan uses `create_all(quiet=True)` so apps no longer see
  `WARNING:root: Could not create loader …` on every call. (#786)

## [2.1.1.post2] - 2026-07-30

Post-release of 2.1.1 — collected summary facet y-axis controls for apps.

* Per-panel y-limits (and clearer `share_y`) for collected summary facet
  plots. (#804)

## [2.1.1.post1] - 2026-07-29

Docs-only post-release of 2.1.1 — no API, schema, or runtime changes.

* Backfill `HISTORY.md` for the already-shipped 2.1.1 and 2.1.0.post1
  releases. (#802)

## [2.1.1] - 2026-07-29

Patch release — app-builder fixes and conveniences (gathered while building
on 2.1.0.post1). Additive, no breaking changes.

* **Bug fix (collect):** group-averaged collected summaries plot again —
  `Collection.plot()` / `plot(spread=True)` render group-keyed `mean`±`std`
  frames instead of raising `KeyError 'cell'`. (#785)
* `cellpy.collect.from_cells()` (+ `Batch.from_cells`): build a batch from
  already-loaded in-memory `CellpyCell` objects. (#787)
* `Collection.is_grouped` / `meta.grouped`: whether group-averaging actually
  happened. (#790)
* `Collection.save()` supports `xlsx` and `json` (was parquet/csv only). (#789)
* `CurveOptions` gains `mode` / `method`, forwarded per cell to `get_cap`
  (parity with the single-cell call). (#788)
* `cellpy.list_instruments()`: quiet app-facing listing →
  `[{"id", "label", "models", "suffixes"}]`, no per-module warnings. (#786)
* App/agents guide: note on the polars/pandas frame boundary and quieting
  cellpy's logger/warnings. (#791)

## [2.1.0.post1] - 2026-07-28

Docs-only post-release of 2.1.0 — no API, schema, or runtime changes.

* Retire `v2-docs-stable`: docs land on `master`; RTD stable tracks release
  tags. (#775)
* Strip issue-tracker references and migration narrative from package
  docstrings so the API reference reads cleanly. (#771)
* Document Read the Docs header release-badge behaviour (badge shows the live
  GitHub latest release; the RTD version switcher is the source of truth).
  (#776)

## [2.1.0] - 2026-07-28

### cellpy 2.1 (Stage 4)

* **Batch / collect redesign.** New top-level `cellpy.batch` (journal / policy /
  runner / store / aggregate / outputs / facade) and `cellpy.collect`
  (options / collection / summary / curves / ica) packages replace the
  `utils/batch_tools` "farm/barn" machinery. `cellpy.utils.batch` and
  `cellpy.utils.collectors` remain as permanent re-export shims. (#697–#708, #716)
* **Bug fix (collectors):** cross-cell cycle collection no longer reassigns the
  shared `cycles` list — a cell missing a requested cycle no longer drops that
  cycle for every cell after it. (#705)
* New `Batch.tests` / `aggregate.combine_tests`. (#711)
* **Breaking — 2.0 deprecation shims removed (Epic E).** Every shim that warned
  *"removed in 2.1"* is gone; see
  [`docs/getting_started/migration_v2.0_to_2.1.md`](docs/getting_started/migration_v2.0_to_2.1.md):
    * `CellpyCell.headers_normal` / `_summary` / `_step_table` → `c.schema.raw` /
      `.summary` / `.steps`; `make_new_cell()` → `CellpyCell.vacant()`. (#715)
    * ICA 1.x shims (`Converter`, `dqdv_cycle` / `dqdv_cycles` / `dqdv_np`, the
      legacy `dqdv` kwargs, the duplicate `dq` column) → `ica.dqdv`. (#714)
    * Plotting `interactive=`, `xlim=` / `ylim=`, `summary_plot_legacy`, and the
      **seaborn + bokeh** backends removed (plotly + matplotlib remain). (#713)
    * `cellpy/utils/batch_tools/` deleted; the DB-journal path is now native in
      `cellpy.batch`. (#716)
    * The `prms.*` global-mutation shim (`prms.Paths` / `prms.Reader` / …) →
      `cellpy.config` (`config.paths.x = …` or `config.override(...)`). The
      `CellpyCell.mass` / `.nom_cap` property facades are **kept**. (#717)

* **Example data regenerated as v9.** The downloadable example cells served via
  `cellpy.utils.example_data` (`CELLPY`, `OLD_CELLPY`, `RATE`) are now v9
  `.cellpy` (zip-of-parquet) files instead of v8 HDF5 `.h5`; same data, ~45%
  smaller. `example_data.cellpy_file_path()` / `old_cellpy_file_path()` /
  `rate_file()` now resolve `.cellpy` assets. (#718)

* Tried shipping marimo notebooks in the docs (#724); withdrawn — Zensical
  embeds could not keep a real marimo table/plot experience without hanging
  Pyodide or replacing widgets with non-marimo UI.

* Clarify Neware docs: binary `.nda`/`.ndax` via `neware_nda` (bundled fastnda) vs exported `neware_txt` models.

* Iterative docs fixes: example notebook typos/hedges, GITT intro quote, and batch config note for 1.x vs `cellpy.toml`. (#695).

* Loader golden oracles for host-local Arbin SQL datetime (`arbin_sql_h5`)
  compare relative offsets / omit `start_datetime`, so CEST regenerators and
  UTC CI agree (#768).
* Shipped to PyPI and conda-forge; docs synced to `v2-docs-stable` (#768).

## [2.0.0] - 2026-07-26

* **Stable cellpy 2.0.0.** Native headers, v9 zip-of-parquet cellpy files
  (v8 HDF5 still readable; write v8 via escape), `cellpycore==0.2.4`, and the
  Stage-3 assembly close-out (#574). Soak tags: `v2.0.0rc1`, `v2.0.0rc2`.
* **Support:** Python ≥3.13. The `v1.x` line is **bugfix-only for 12 months
  from this release date** (decision #438-6). See
  `docs/getting_started/migration_v1_to_v2.md` and `DEPRECATIONS.md`.
* **Known limitation (#687):** `scp://` / `sftp://` URIs that use an OpenSSH
  `Host` alias (short name from `~/.ssh/config`) may fail DNS after the
  OtherPath → UPath switch. Workaround: put the real hostname in the URI and
  set `CELLPY_KEY_FILENAME` — documented in
  `docs/getting_started/remote_paths.md`. Fix tracked in #687.

* Speed up remote auto_use_file_list / OtherPath.rglob dump. (#690).

* Follow directory symlinks in remote OtherPath.rglob so batch file discovery works under symlink project dirs. (#688).

* Rate-limit noisy collector warnings from max_segments interpolation fallback and dqdv half-cycle failures. (#669).

* Fix BatchICACollector fig_pr_cycle KeyError on cycle_num (use ICA cycle column). (#679).
* Add agent usage chapter for library/app builders. (#682).

* Update docs about data structure. (#680).
* Update docs and batch-loader examples for native step/raw headers (cellpy 2.0). (#676).
* Pin `cellpycore==0.2.4` (EFC summary columns); sync `HeadersSummary` and pipeline_smoke goldens (#675).

* Iterative docs cleanup: landing pages, packaging/conda/dev guides, Mermaid and tutorial rendering, and a clean Zensical build (#673).
* Report dry-run setup destinations without claiming that files were written (#666).

* Align 2.0 release guides for a `v2.0.0rc1` soak and record the Stage 3.17 gate audit (#574).

* Lock the file-format compatibility matrix (v8/v9 read/write, convert, pre-v8 freeze) (#573).

* Complete cli_api extraction for remaining CLI commands (new, serve, setup, …) (#651).

* Fix summary CV-split plots: use exclude_step_types and full−non_cv instead of dead selector_type (#654).

* Wire Batch.plot to plotting and delete batch_plotters.py (#658).

* Add ica_plot / dva_plot families on the new pipeline (#648).

* Port raw_plot and cycle_info_plot to prepare→spec→render (#647).

* Port cycles_plot to prepare→spec→render (#646).

* Matplotlib backend; retire SeabornPlotBuilder; unify backend= (#639).

* Port summary prepare path and flip summary_plot to prepare→spec→render (#638).

* Generic plotly panel/formation layout backend (#637).

* Add FigureSpec dataclasses and a PlotFamily registry (#636).

* Tier-3 loader close-out: `biologics_mpr` / `batmo_bdf` pass `check_loader`
  (native-projected adapters); `ext_nda_reader` parked; `local_instrument`
  confirmed as warn-only escape hatch (#561).

* Sync conda env files with `pyproject.toml`: pin `cellpycore ==0.2.3` from
  conda-forge (was PyPI 0.2.1), add `pyyaml` / `paramiko` / `universal-pathlib`,
  drop obsolete `fabric` (#628).

* Include plotting tests in the nightly Tier-3 matrix: drop the stale
  `test_plotutils_summary_plot` `--ignore` from `ci-scheduled.yml` and set
  `MPLBACKEND=Agg` on `conda-pytest` / `pip-install` (#594).

* Docs: expand the 1.x→2.x migration guide (support matrix, config/`c.schema`,
  ICA, plotting, alpha caveats, loader notes) and point at `DEPRECATIONS.md`
  (#572).

* **Maccor txt / 2.0.0a5:** zero capacities from a swallowed pandas-3
  `Series.update` failure (#580, fixed #581). Cellpy files saved from Maccor
  raw on 2.0.0a5 may have zeros baked in — re-load from raw after upgrading.
  Only `maccor_txt` (`split_capacity: True`) was affected.

* ICA redesign (#566): `ica.dqdv()` returns the long frame
  `cycle, direction, voltage, capacity, dqdv` (`dq` duplicate deprecated);
  new `ica.dvdq()`; failed half-cycles warn + `frame.attrs["failures"]`;
  old entry points shimmed to 2.1. Direction is **cell-centric** (#591).

* CLI: `cellpy convert` defaults to **v9**; `--to {v9,v8}` added; help is
  rich-formatted (Typer cutover #569). `click` is no longer a direct dependency.

* Plotting on 2.0.0a5: `raw_plot` / `cycle_info_plot` `KeyError: 'voltage'`,
  `summary_plot(x="cycle_index")`, and in-memory summary corruption from
  CV-split `y=` sets are fixed (#593 / #567 Phase 0). Re-load in-memory cells
  that hit the CV-split bug; disk files were unaffected.

* Dependency budget (#570): drop required `python-box` / `ruamel.yaml` /
  `python-dotenv`; move PyTables to `cellpy[legacy-files]` (conda still ships
  pytables). Missing extra raises `OptionalDependencyError` with the install
  hint.

* Loaders: unknown undeclared vendor columns warn once (#599); Maccor
  model-one `Watt-hr` maps to energy (`cumulative_charge_energy`), not power
  (#599). `harmonize()` raises if a schema cast empties a column; new
  `LoaderDeclarations.duration_columns` for string durations (loader authors).

* Re-base collectors' drawing half onto `cellpy.plotting` (#657).

## [2.0.0a6] - 2026-07-22

* **Breaking:** `CellpyCell.get_cap` now returns native `cellpycore` curve
  columns (#540, native-headers flip Stage 1): `voltage` → `potential` and
  `cycle` → `cycle_num` (`capacity` / `direction` unchanged). All in-repo
  consumers — `plotutils.cycles_plot`, the batch collectors, `ica`, and the
  CSV/Excel exporters — are updated; user code that indexes the `get_cap`
  frame directly must rename. See `docs/getting_started/migration_v1_to_v2.md`.

* Removed the deprecated `cellpy.utils.easyplot` module (#544). It was
  deprecated since 1.1 with removal scheduled for 2.0; use
  `cellpy.utils.plotutils` and `cellpy.utils.collectors` instead. The module,
  its tests, its docs entry, and its `DEPRECATIONS.md` row are gone.

* Step-type string literals use the `cellpycore` vocabulary (#543, native-
  headers Phase-0 prerequisite): `CellpyCell.list_of_step_types` is now
  `list(config.STEP_TYPES)` (was a hand-maintained duplicate of the 13
  step-type names), and the step-table `type` comparisons in `utils/ocv_rlx.py`
  / `utils/helpers.py` use `StepType.CHARGE.value` / `.DISCHARGE.value` instead
  of bare `"charge"` / `"discharge"` literals. Behavior-identical.

* Header column literals in `utils/helpers.py` and `filters/summary.py` use
  header-object attributes (#538, native-headers Phase-0 prerequisite): the
  base-name string-keyed `hdr_summary["charge_capacity"]`-style lookups become
  attribute access, and `filter_summary`'s `rate_columns` default is resolved
  from `HeadersSummary` (was a hard-coded `("charge_c_rate", "discharge_c_rate")`
  tuple). Postfix/specific columns (`*_gravimetric`, `areal_*`) keep string-key
  composition. Behavior-identical.

* Journal-page column literals use `HeadersJournal` attributes (#537, native-
  headers Phase-0 prerequisite): the string-keyed `hdr_journal["mass"]`-style
  lookups in `batch_plotters.py` and `helpers.py` become attribute access
  (`hdr_journal.mass`, …) so a journal-header rename touches the header class
  only. Behavior-identical.

* Remote paths via `universal_pathlib` (#375, #371): `OtherPath` is now a thin
  wrapper around `UPath` (fsspec/Paramiko) instead of Fabric. Supported schemes
  remain `ssh://` / `sftp://` / `scp://` (scp aliased to sftp). Remote
  `exists` / `is_file` / `is_dir` are truthful (no longer stubbed as always
  true). Saving a cellpy file to a remote URI raises a clear error. Credentials
  still come from `CELLPY_KEY_FILENAME` / `CELLPY_PASSWORD`. See
  `docs/getting_started/remote_paths.md`.

* Units are per-cell now (#427): `get_cellpy_units` returns a fresh
  `CellpyUnits` per call (optionally seeded from its argument, which used to
  be silently ignored), so changing units on one `CellpyCell` — directly, via
  the constructor, or via `cellpy.get(units=...)` — no longer changes them
  for every other cell in the session.

* Campaign merge supports `renumber_cycles=False` (#529, unblocked by
  cellpycore 0.2.2): sources keep their original cycle numbers — the
  identifying key becomes `(test_id, cycle)` and cycle-keyed consumers see
  the union of matching cycles; data points are still offset to stay
  globally unique. Steps/summary group and window per test, and the merged
  object round-trips through v9.

* Dependency-injection tail of V2-09 (#520): `CellpyCell(core=...,
  instrument_factory=...)` — the core seam and the loader registry are now
  constructor-injectable (defaults unchanged);
  `register_instrument_readers()` keeps an injected factory instead of
  silently rebuilding. ADR:
  `.issueflows/04-designs-and-guides/cellpycell-di-restructuring.md`.

* Split/drop-cycle helpers extracted from `cellreader.py` into
  `cellpy.readers.slicing` (#519, V2-09 follow-up): `split`, `split_many`,
  `drop_from`/`drop_to`, `from_cycle`/`to_cycle`, `drop_edges`,
  `with_cycles`, `mod_raw_split_cycle` moved verbatim (instance-first
  functions, thin delegates keep the public API); new pin tests added where
  coverage was thin.

* Exporter family extracted from `cellreader.py` into
  `cellpy.exporters.tabular` (#518, V2-09 follow-up): `to_csv` / `to_excel`
  and the `_export_*` helpers moved verbatim (instance-first functions, thin
  delegates keep the public API); the near-dead `_cap_mod_*` helpers moved
  along with their removal deferred to #520. A stray `print(externals)` debug
  line in `to_excel` was dropped.

* Native schema opt-in (#511, V2-11): `CellpyCell(native_schema=True)` keeps
  frames in native cellpy-core column names and runs the polars engine
  directly — no legacy rename sandwich. Supported pipeline: `from_raw` /
  `load` → `make_step_table` → `make_summary` → `save` (v9). Legacy path
  stays the default; legacy-named consumers (`get_cap`, exporters, plotting,
  campaign merge) are not supported on a native-schema cell yet.

* cellpycore 0.2.2 sync: the legacy bridge now carries `test_id` on steps and
  summary for all objects (core #136), so the #507 re-stamp workaround in
  `make_step_table` is removed and the campaign merger remaps the right-hand
  summary's `test_id` onto its new ids (previously the merged, pre-recompute
  summary showed `test_id=0` everywhere).

* Cellpy-file format v9 (#510, V2-13/14): default `save()` writes
  zip-of-parquet + `meta.json` (``.cellpy``); `load()` still reads v4–v8 HDF5
  and sniffs v9. Full `TestMetaCollection` (+ units/limits) persists on v9;
  campaign-merged multi-`test_id` objects round-trip. Escape: ``.h5`` /
  `cellpy_file_format="hdf5"`. Cellpy-owned `save_meta_archive` /
  `load_meta_archive` (core archive stubs stay stubs). User guide:
  `docs/getting_started/migration_v1_to_v2.md`.

* `make_summary` gains `exclude_step_types` (#509, v2 theme V2-12): step-type
  prefixes (e.g. `["cv_"]`) whose per-cycle capacity contribution is subtracted
  from cycle-end charge/discharge capacities before derived columns — the
  core-native replacement (cellpy-core #54) for the removed selector-based
  exclusion. The deprecated no-effect `exclude_types`/`exclude_steps`/
  `selector_type`/`selector` kwargs still only warn. Also fixes a latent load
  bug: older cellpy files with a double-nested `cycle_mode` (`[['anode']]`) are
  now unwrapped at the file-load boundary.
* Slim `CellpyCell` (#509, v2 theme V2-09): remove dead/experimental code —
  the `_dev_update*` family (broken call signatures, never wired), the
  module-level `_check*`/`__main__` dev-scratch harness, `_export_cycles_old`,
  `_select_steps`, the long-dead `select_steps`/`populate_step_dict`
  (raised `DeprecatedFeature` since 1.x), and the superseded `_select_without`
  legacy exclusion. The capacity/curve getters (`get_cap`, `get_ccap`,
  `get_dcap`, `get_ocv`) moved verbatim to the new
  `cellpy.readers.capacity_curves` module with thin delegate methods — public
  API unchanged, curve goldens byte-identical. `cellreader.py`: 5987 → 4778
  lines (−20%). Follow-ups tracked separately: exporter extraction, split/drop
  extraction, dependency-injection restructuring.
* Top-level API (#509, v2 theme V2-10): `cellpy.get` confirmed as the
  sanctioned entry point (stale removal-TODO dropped); `cellpy.merge_cells`
  and `cellpy.print_instruments` now exported at package level.

* Loaders emit per-test metadata (#508, v2 Phase 2, themes V2-05/06/08):
  `from_raw` now routes loader-parsed metadata (tester `test_ID`,
  `channel_index`, `creator`, `schedule_file_name`) into `meta_test_dependent`
  (so it persists and surfaces in `Data.tests`; the orphan attributes remain
  set for backward compatibility), stamps the compact `test_id` grouping key
  (0) onto raw (tester ids stay as provenance — note: this overwrites Arbin's
  per-row tester Test_ID values in the raw column), and records load
  provenance (`uuid` — new per load until #510 persists it, `source_kind`,
  `source_type`, `source_uri`, `raw_file_names`, `loaded_datetime`) that the
  derived `TestMeta` record now carries. Config-driven loaders stamp
  instrument `raw_units` on the returned `Data` (shared
  `internal_settings.merge_raw_units` helper). Arbin `Global_Table.Comments`
  now maps to `meta_common.comment`; the full vendor-column mapping (incl.
  deliberately dropped columns) is documented in the arbin_res module
  docstring. Loader goldens regenerated accordingly.

* Campaign merge (#507, v2 Phase 1-2, themes V2-03/V2-07): `CellpyCell.merge`
  is rewritten (old signature was dead code) — `merge(cells, mode="campaign")`
  folds different tests into one multi-test object: distinct compact `test_id`
  per source stamped on raw (overwrites tester-assigned ids; provenance stays
  in `meta_test_dependent.test_ID`), per-test metadata records in `Data.tests`,
  globally renumbered cycles, offset data points, unshifted timelines, and no
  cumulative carry-forward (summaries window per test on recompute).
  `mode="continuation"` keeps the classic fold (identical to
  `from_raw([f1, f2])`, which is untouched). New non-mutating `merge_cells()`
  helper and `test_meta.cycle_ranges_per_test()`. Step tables of campaign
  objects carry a `test_id` column so the engine groups and windows per test
  end-to-end. Also fixes latent bugs in `_append`'s `merge_step_table` branch.

* Per-test metadata API (#506, v2 Phase 1, themes V2-01/02/04): `Data.tests`
  exposes a `cellpycore.metadata.TestMetaCollection` keyed by `test_id`
  (active record derived from the legacy meta boxes, which stay authoritative;
  extra records stored in memory), with `Data.set_test_meta`,
  `Data.get_cycle_mode(test_id)` / `set_cycle_mode(mode, test_id)` and
  `Data.active_test_id`. v1-v8 cellpy files load as a single-test collection
  (`test_id=0`). Engine compute on objects mixing different `cycle_mode`s now
  raises `MixedCycleModesError` instead of silently applying one convention
  (per-test engine polarity: #507/#510). On-disk format v8 unchanged; only the
  active test's metadata is persisted (full collection persistence: #510).
  Adds the legacy<->core metadata mapping contract tests that
  `cellpycore.legacy.meta_mapping` assigns to cellpy. Future vocabulary/export
  alignment target: BattINFO (BIG-MAP).

* Header single source (#505, v2 Phase 0 gate): drop the redundant module-level
  `HEADERS_NORMAL` / `HEADERS_SUMMARY` / `HEADERS_STEP_TABLE` constants in
  `cellreader.py` and `data_structures.py`; use the instance attributes /
  `get_headers_*()` accessors from `internal_settings` instead.
* Decommission the in-repo legacy summary engine (#385, v2 Phase 0 gate):
  remove `_make_summar_legacy`, `_generate_absolute_summary_columns`,
  `_ir_to_summary`, `_end_voltage_to_summary` and the `make_summary(old=True)`
  branch — the cellpy-core engine is the only summary path. Breaking: the `old`
  kwarg is gone (1.x users keep it on the `v1.x` branch). The arbin_sql_h5 test
  now runs on the core path (verified value-identical; core prunes 13 duplicate
  raw rows, 47→34).

* Stage 3.3: single-file raw loads default to `harmonize(parse())`
  (`Reader.use_harmonized_raw=True`); Arbin wide-aux columns keep values under
  `aux_<quantity>_<name>`; vendor `datapoint_num` is preserved; `batmo_bdf`
  decode runs in `parse()`; `arbin_sql_h5` keeps all loader-stage rows. (#560)


## 1.1.0.post1 - 2026-07-15

* Sync conda env files (`environment.yml`, `environment_dev.yml`,
  `github_actions_environment.yml`) with `pyproject.toml`: pandas ≥3.0.3,
  `cellpycore==0.2.1` from PyPI, drop obsolete pip tooling
* Remove invoke `tasks.py`; `noxfile.py` installs from `pyproject.toml`
  (`.[all]` + dependency-group `dev`)
* Docs: require Python 3.13+, copyright 2026; remove scratch root notes /
  Jupyter ZMQ fix markdown; refresh developer folder-structure tree

## 1.1.0 - 2026-07-15

* Pin `cellpycore==0.2.1` (bridge honors `cycle_mode` for coulombic columns);
  regenerate `pipeline_smoke` goldens and fix native summary parity helper
* Stage 1.8: config migration — prms shim / legacy YAML path, migrate internal
  call sites, remove import-time config init (#453); `cellpy setup` writes
  `cellpy.toml` twin + `setup migrate`; `info --config` (#454)
* Stage 1.15 / 1.14: dormant native↔legacy frame translation (#458); Polars
  Phase A — de-index raw/summary/journal (#457)
* Stage 1.6: delegate duplicated unit converters to `cellpycore.units` (#451)
* Stage 1.7: parallel `cellpy/config/` pydantic-settings stack — typed models, layered TOML loader, provenance, `override()`, inventory parity vs #430; not wired into legacy `prms` yet (#452)
* Fix: full-suite test failures — `extract_fids` test uses module helper; external `check_file_ids` test avoids live SCP; Arbin `.res` loader closes ODBC connections (#491)
* Stage 1.10: replace hard-coded column-header literals with canonical `headers_*` lookups in journal pages, ocv_rlx/plotutils, and instrument loaders (priorities 1–3); delete dead easyplot block (#455)
* Stage 1.4: redirect out-of-band HDF5 readers to `cellpy_file.read_table` / `read_fid_table`; `CorruptCellpyFile` for missing keys; `cellpy convert` CLI for v<8 upgrades (#449)
* Stage 1.3: move cellpy-file read/write paths into `cellpy_file/` (#448)
* Units Phase 1: re-export ``CellpyUnits`` and ``Q`` from cellpycore; remove cellpy-local pint registry; rename ``cellreader`` ``data_structures`` alias to ``ds`` (#450)
* Deprecation: `cellpy.utils.easyplot` warns on import via `warn_once`; use `plotutils`/`collectors` instead (removed in 2.0, #438 decision 5) (#479)
* Fix: loader PEC golden compares all datetime columns by epoch-ns (Windows `datetime64[us]` vs `ns`); benchmark baseline gate warns above +20% slowdown and fails only above +100% (#476)
* Stage 1.1: extract cellpy-file format spec into `cellpy/readers/cellpy_file/format.py`; `prms._cellpyfile_*` aliases preserved; template registry and example-data URL constants moved to owning modules (#446)
* Stage 1.2: stateless cellpy-file helpers in `cellpy_file/`; explicit `LoadSelector`/`LoadLimits` replaces `self.limit_*` side channel during HDF5 extraction (#447)
* Stage 0 foundations complete — all linked characterization, oracle, baseline, convention, and decision-register issues closed; ready for Stage 1 (#439)
* Docs: Stage 0.11 decision register recorded in architecture-plan (timezone, curve-schema, v9 container, IR semantics, easyplot, v1.x maintenance) (#438)
* Conventions: `cellpy._deprecation.warn_once` helper, `DEPRECATIONS.md` registry, exception-tree stubs (`CellpyError` re-export plus `CorruptCellpyFile`, `ConfigurationError`, `UnitsError`, `LoaderError`), and `make_new_cell` wired as first consumer (#437, closes #456)
* Testing: legacy v4/v5 cellpy-file loads now covered in the v4–v7 characterization matrix (removed stale TypeError pin) (#466)
* CI: retry `setup-miniconda` in scheduled workflow on transient conda-forge download failures (#465)
* Testing: Stage 0.9 benchmark harness — opt-in `pytest-benchmark` suite under `benchmarks/`, committed v1.x baseline JSON, and dedicated CI job with ±20% regression gate (#436)
* Docs: Stage-0 AST inventory scanners (`scan_member_usage.py`, `scan_hardcoded_headers.py`) in `.issueflows/00-tools/` for consumer/header reports (#435) (`tests/parity.py::assert_value_parity`) — legacy vs native frames compared through `cellpycore.legacy.mapping` with dtype-tolerant mapped-column equality, named exception list, and trivial-pass essential tests on the current bridge (#434)
* Testing: curve-extraction golden snapshots for `get_cap` / `get_ccap` / `get_dcap` / `get_ocv` on the canonical Arbin cell, including labeled/interpolated/multi-cycle variants and NullData edge cases (#433)
* Testing: per-loader golden snapshots for tier-1 loaders (`arbin_res`, `maccor_txt`, `neware_txt`, `pec_csv`, `custom`) — raw frame, `raw_units`, and loader meta oracles under `tests/data/goldens/loader_*/` with parametrized essential regression tests (#432)
* Testing: prms configuration characterization tests — inventory parity contract, config round-trip/precedence, OtherPath coercion, `.env_cellpy` pickup, and `cellpy setup` dir/file creation (#430)
* Testing: cellpy-file HDF5 characterization tests — v8 round-trip (fid-populated fixture), limits-prefix trap, `max_cycle` selector, legacy version matrix, and missing-key failure mode (#429)
* Testing: golden-fixture convention under `tests/data/goldens/`, `dev/regenerate_goldens.py` suite registry, and `pipeline_smoke` essential oracle on the canonical Arbin `.res` (#428)
* Docs: clarify cellpy_units defaults in `cellpy.get()` and Google docstring formatting cleanup in `cellreader.py` (#425)
* Fix: bump pandas to 3.0.3 — BDF Unix-time export, batch journal string extraction, and post-processor datetime handling (#415)
* CI: move Windows conda pytest from AppVeyor to GitHub Actions (ACE x64 install with cache) (#407)
* Testing: new offline unit tests for `utils/helpers.py` (outlier removal, group names, rate column) and `readers/filefinder.py` (tmp-path raw-file trees) (#372)
* Fix: local `OtherPath.rglob()` did not recurse into subdirectories, so `search_for_files(..., sub_folders=True)` missed files in subfolders (#372)
* Fix: `remove_outliers_from_summary_on_nn_distance` crashed on pandas ≥ 2 (`TypeError` in 2-element window branch) (#372)
* Fix: `list_raw_file_directory(extension=...)` raised `TypeError` when filtering path objects (#372)
* Testing: silenced `easyplot` `SyntaxWarning` and corrected an `xfail` marker to use `raises=` (#372)

## 1.0.4a1 - 2026-07-03

First **alpha** on the automated GitHub release → PyPI pipeline. Install with
`pip install cellpy --pre` or `pip install cellpy==1.0.4a1`.

* Integration: `cellpycore` consumed from **PyPI** (pinned `0.1.2` for this release); core
  step/summary processing delegated via `OldCellpyCellCore` seam (#377, #400–#401)
* CI: `release.yml` — published GitHub release triggers test + PyPI trusted publishing (#403)
* Testing: `essential` pytest marker for read → step-table → summary smoke + parity contract
* Build: Python **≥ 3.13**; hatchling + uv-dynamic-versioning from git tags (#354)
* Removed dependency on cellpy-core's deprecated `create_selector` (#399)
* Plus fixes and features merged since `v1.0.3a6` (PEC reader #393, batch/config #392/#397,
  module rename #381, filters #363, BDF export #356, …)

## 1.0.3 (pre-release)

* Refactor: Renamed internal modules accidentally named `core` — `cellpy.readers.core` → `cellpy.readers.data_structures` and `cellpy.internals.core` → `cellpy.internals.connections` — to avoid a name clash with the new cellpy-core package (#381)
* Testing: Added header/unit parity contract tests asserting cellpy-core's settings copies (HeadersNormal, HeadersSummary, HeadersStepTable, CellpyUnits) stay in sync with cellpy's internal_settings (#378)
* Build: Migrated packaging to a single `pyproject.toml` (hatchling + git-tag dynamic versioning), managed with `uv`; removed `setup.py`/`requirements*.txt`/`MANIFEST.in` and added a Docker-based local build test (#354)
* Filters: add filtering possibility to plotters in plotutils (#363)
* Fix: clear leaky seaborn facet titles (`row = ... | cycle_type = standard`) in multi-row `summary_plot` panes when `show_formation=True`, while preserving x-tick labels on the bottom row (pre-existing bug surfaced by the new `_with_rate` y-sets)
* Exporters: New `CellpyCell.to_bdf(...)` exports raw time-series in [Battery Data Format](https://github.com/battery-data-alliance/battery-data-format) (CSV/Parquet) with optional cycle filtering, for use by UiA's dsToolbox and other BDF-aware tools (#356)
* Exporters: `to_bdf` now accepts an `extras` keyword for appending custom/auxiliary raw columns alongside the BDF payload (`extras=True` for all unmapped columns, or pass a list/string of column names). Extras are written verbatim with no unit conversion; the resulting file is no longer strictly BDF-compliant.
* General: New `cellpy.exporters` and `cellpy.filters` packages; the `CellpyCell` class layer no longer imports from `cellpy.utils`
* Batch: Batch plotting with multiple subfigures (#343, #344, #346)
* Batch: JSON db reader from batbase (`batbase_json_reader`) - new database reader for JSON-based batch files
* Batch: Improved batch load functionality
* Batch: Enhanced error handling and logging in batch processing with clearer exception messages
* Batch: Changed default output directory name from 'out' to 'dump'
* Batch: Use local folder for journal file as default
* Batch: Allow prms to pass during batch update when reloading cellpy files
* Batch: Improved `concat_summaries` with support for different averaging methods and filtering (low/high values)
* Batch: Added CV-share partitioning support in summary collector
* Batch: Added line hooks in summary plot
* Batch: Summary plot now supports fullcell standard
* Batch: Added possibility to drop columns and filter low/high for non-grouped data
* Batch: Added helper function `collectors.standard_gravimetric_collector`
* General: Require numpy >= 2
* General: Made explicit imports of parameters and readers in top init-file
* General: Allow additional arguments to plotly save images
* CLI: New label for create new projectdir in `cellpy new`
* Readers: JSON db reader now supports optional storage of raw JSON data via `store_raw_data` parameter
* Readers: Added `raw_pages_dict` and `pages_dict` properties to JSON db reader for accessing data as dictionaries
* Bug fixes: Fixed bug in pandas.ExcelWriter call (#347)
* Bug fixes: Fixed bug in summary collector (concat summaries) that mutated list of selected columns
* Bug fixes: Fixed bug in OtherPathsNew
* Bug fixes: Various other bug fixes and improvements
* CI: Fix failing CI pipelines (pyarrow runtime dep + AppVeyor 64-bit Miniconda) (#360)
* Bug fixes: Fix `TypeError: bad operand type for unary ~: 'slice'` in `plotutils.summary_plot` when called with `formation_cycles=False` or `0` (#366)
* Exporters: `to_bdf` accepts a `bdf_units` keyword to control units written into the BDF file (#365)

## 1.0.2

* Batch: `only_selected` keyword added for concatenating summaries choosing only selected cells in the pages (selected==1)
* General: Add option to specify custom_log_path and path to logging config json in get() (#326) by @morrowrasmus
* Batch: implement wide format for collectors to csv
* Batch: adding more columns to pages (model, selected, nom_cap_specifics)
* General: Implemented lazy import to speed up loading of cellpy
* General: Added _absolute cols in the summary
* General: Add basic support for reading parquet for custom instruments (#322) by @morrowrasmus
* Utils: General improvements in plotutils
* General: Dropped support for python 3.9 and added support for python 3.12 (and probably beyond) by upgrading `OtherPaths`
* Bug fixes.

## 1.0.1

* Utils: `example_data` now includes auto-download of example data
* General: supports only python 3.10 and up to 3.11
* Batch: `naked` and `init(empty=True)` easier method for creating batch with empty pages
* File handling: new fix in `find_files`
* Batch / Utils: refactored and updated `Collectors` (using `plotly`)
* Batch: new summary plotter (using `plotly`)
* Batch: new convenience function for automatically creating batch from batch-file if file exists.
* Batch: added `mark` and `drop` methods
* CLI: added possibility to use custom jupyter executable
* Added checks (`c.has_xxx`) for checking if data has been processed correctly / fix errors in raw/semi-processed data.
* Added possibility to filter on C-rates (`c.get_cycles`)
* Added experimental feature `c.total_time_at_voltage_level` for calculating total time at low/high voltage
* Added experimental instrument reader for neware xlsx files (hopefully not used much because it is very slow)
* Added try-except block for ica post-processing step and add if-clause (suggested by Vajee)
* Fixed several smaller bugs and improved some of the functionality (most notably in `c.get_cap`)
* Added CI for macOS
* Added conda package including `sqlalchemy-access`
* Improved plotting tools
* Improved documentation
* Improved feedback from the CLI

## 1.0.0 (2023)

* Unit handling: new unit handling (using pint)
* Unit handling: renaming summary headers
* Unit handling: new cellpy-file-format version
* Unit handling: tool for converting old to new format
* Unit handling: parsing input parameters for units
* Templates: using one repository with sub-folders
* Templates: adding more documentation
* File handling: allow for external raw files (ssh)
* Readers: neware.txt (one version/model)
* Readers: `arbin_sql7` (experimental, @jtgibson91)
* Batch plotting: collectors for both data collection, plotting and saving
* OCV-rlx: improvements of the OCV-rlx tools
* Internals: rename main classes (`CellpyData` -> `CellpyCell`, `Cell` -> `Data`)
* Internals: rename `.cell` property to `.data`
* Internals: allow for only one `Data` object pr `CellpyCell` object
* CLI: general improvements and bug fixes
* CLI: move editing of db-file to the edit sub-command


## 0.4.3 (2023)

* Neware txt loader (supports one specific format only, other formats will have to wait for v.1.0)

## 0.4.2 (2022)

* Changed definition of Coulombic Difference (negative of previous)
* Updated loaders with hooks and additional base class `TxtLoader` with configuration mechanism
* Support for Maccor txt files
* Supports only python 3.8 and up
* Optional parameters through batch and pages
* Several bug fixes and minor improvements / adjustments
* Restrict use of instrument label to only one option
* Fix bug in example file (@kevinsmia1939)

## 0.4.1 (2021)

* Updated documentations
* CLI improvements
* New argument for get_cap: `max_cycle`
* Reverting from using Documents to user home for location of prm file in windows.
* Easyplot by Amund
* Arbin sql reader by Muhammad

## 0.4.0 (2020)

* Reading arbin .res files with auxiliary data should now work.
* Many bugs have been removed - many new introduced.
* Now on conda-forge (can be installed using conda).

## 0.4.0 a2 (2020)

* Reading PEC files now updated and should work

## 0.4.0 a1 (2020)

* New column names (lowercase and underscore)
* New batch concatenating and plotting routines

## 0.3.3 (2020)

* Switching from git-flow to github-flow
* New cli options for running batches
* cli option for creating template notebooks
* Using `ruamel.yaml` instead of `pyyaml`
* Using `python-box` > 4
* Several bug-fixes

## 0.3.2 (2019)

* Starting fixing documentation
* TODO: create conda package
* TODO: extensive tests

## 0.3.1 (2019)

* Refactoring - renaming from `dfsummary` to `summary`
* Refactoring - renaming from `step_table` to `steps`
* Refactoring - renaming from `dfdata` to `raw`
* Refactoring - renaming `cellpy.data` to `cellpy.get`
* Updated save and load cellpy files allowing for new naming
* Implemented cellpy new and cellpy serve cli functionality

## 0.3.0 (2019)

* New batch-feature
* Improved make-steps and make-summary functionality
* Improved cmd-line interface for setup
* More helper functions and tools
* Experimental support for other instruments
* invoke tasks for developers

## 0.2.1 (2018)

* Allow for using mdbtools also on win
* Slightly faster find_files using cache and `fnmatch`
* Bug fix: error in sorting files when using `pathlib` fixed

## 0.2.0 (2018-10-17)

* Improved creation of step tables (much faster)
* Default compression on cellpy (hdf5) files
* Bug fixes

## 0.1.22 (2018-07-17)

* Parameters can be set by dot-notation (`python-box`).
* The parameter Instruments.cell_configuration is removed.
* Options for getting voltage curves in different formats.
* Fixed python 3.6 issues with Read the Docs.
* Can now also be used on posix (the user must install `mdb_tools` first).
* Improved logging allowing for custom log-directory.

## 0.1.21 (2018-06-09)

* No legacy python.

## 0.1.0 (2016-09-26)

* First release on PyPI.
