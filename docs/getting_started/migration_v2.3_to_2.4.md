# Migrating from cellpy 2.3 to 2.4

cellpy **2.4** finishes "Stage 6": every built-in instrument loader now reads
through the loader contract (`cellpy.readers.instruments.contract`), the cellpy 1
loader classes are deprecated, and the names that warned *"removed in 2.4"* are
gone.

**If your code ran on 2.3 without `DeprecationWarning`s, most of it runs on 2.4
unchanged.** Read on if you catch `OSError` around `cellpy.get`, compare raw
timestamps from Arbin SQL files, use `native_schema=False`, or ship your own
instrument loader. What still warns, and when it goes, is listed in
[`DEPRECATIONS.md`](../reference/deprecations.md).

Pre-releases (`2.4.0b1`, …) are not picked up by a plain `pip install cellpy`.
To test one, name the version:

```shell
pip install cellpy==2.4.0rc1        # or: uv pip install cellpy==2.4.0rc1
```

`pip install --pre cellpy` and `uv pip install --prerelease=allow cellpy` also
work, but they pull pre-releases of the packages cellpy depends on (scipy,
PyGithub, …) too.

## Removed names

| Removed in 2.4 | Use instead |
|---|---|
| `cellpy.utils.batch` (the whole module: `load`, `init`, `init2`, `from_journal`, `from_journal2`, `load_journal`, `load_pages`, `naked`, `process_batch`, `iterate_batches`) | `cellpy.batch` (`cellpy.batch.load`, `cellpy.batch.from_journal`, `cellpy.batch.read_journal(...).pages`); for `iterate_batches`, a loop over `cellpy.batch.load(...)` |
| `CellpyCell.loadcell(...)` | `cellpy.get(...)` |
| `CellpyCell.get_summary()` | `c.data.summary` |
| `CellpyCell.set_nom_cap(value)` | `c.nom_cap = value` |
| `CellpyCell.set_tot_mass(value)` | `c.tot_mass = value` |
| `CellpyCell.set_mass(value)` (removed in 2.4.0b2) | `c.mass = value` |
| `make_summary(selector=, selector_type=, exclude_types=, exclude_steps=)` | drop the arguments (they had no effect) |
| `HeadersSummary.areal_charge_capacity` / `areal_discharge_capacity` | the `"charge_capacity_areal"` / `"discharge_capacity_areal"` summary columns |
| `cellpy.utils.helpers.concatenate_summaries` | `cellpy.collect.collect_summaries` |
| `cellpy.utils.helpers.load_and_save_resfile` | `cellpy.get(...).save(...)` |
| `cellpy.plotting.batch_summary.plot_cycle_life_summary_matplotlib` | `cellpy.plotting.batch_summary_plot` (the matplotlib `Batch.plot` backend still works) |
| `MultiCycleOcvFit.data` / `set_data` | `MultiCycleOcvFit.cell` / `set_cell` |
| `collected_plot(backend="matplotlib")` (an old alias for seaborn) | `backend="seaborn"` or `backend="plotly"`; `"matplotlib"` now raises `ValueError` |

One name that was due to go is **kept until 2.5** because a released cellpy
package (cellpy-simple-gui 0.2.1) still uses it: `cellpy.collect.IcaOptions`
(use `cellpy.ica.IcaOptions` with `cycles=` / `transforms=`). It still warns.

A legacy `.cellpy_prms_*.conf` configuration file is still read, but now logs a
one-line warning that suggests `cellpy setup migrate`.

## Loaders: what you may notice

All built-in loaders (`arbin_res`, `arbin_sql`, `arbin_sql_7`, `arbin_sql_csv`,
`arbin_sql_h5`, `arbin_sql_xlsx`, `batmo_bdf`, `biologics_mpr`, `custom`,
`local_instrument`, `maccor_txt`, `neware_nda`, `neware_txt`, `neware_xlsx`,
`pec_csv`) were ported and checked against golden outputs from 2.3. The raw,
step and summary frames are the same, except for the points below.

- **Read errors are `LoaderError`.** A file a loader cannot read raises
  `cellpy.exceptions.LoaderError` from `cellpy.get`, where some loaders raised
  `OSError` before. `LoaderError` is not an `OSError`; catch `LoaderError` (or
  `cellpy.exceptions.CellpyError`) instead.
- **No silent fallback.** Every raw file, single or multi-file, goes through the
  same loader path. When it fails you get the error instead of a quiet retry on
  the old cellpy 1 reader.
- **Arbin SQL timestamps are UTC.** `arbin_sql_h5` and `arbin_sql` give
  `date_time` / `start_datetime` as naive UTC on every computer. In 2.3 the
  value depended on the time zone of the computer that read the file.
- **Resumed Arbin tests.** `arbin_sql_h5` continues the data point counter
  across a test that was paused and resumed, instead of restarting it.
- **Arbin SQL statistics table.** `arbin_sql` no longer attaches the SQL
  statistics table to the cell.
- **`arbin_sql_xlsx`** fills internal resistance both forward and backward
  again.
- **Several Arbin `.res` files in one `cellpy.get`** now keep the
  `epoch_time_utc` and `mask` raw columns, as a single file already did.
- **`append_raw`** gives the same raw columns as a multi-file `cellpy.get`
  (the union of the files' columns), also when appending to a single-file cell.
- **`native_schema=False` is deprecated.** `CellpyCell(native_schema=False)`
  warns. The legacy column machinery is reached through `cellpy.legacy`. With
  the legacy schema, `maccor_txt` and `neware_txt` raw frames no longer carry
  vendor columns that have no cellpy name.
- **Chunked reads** (`chunk_rows=`) are offered by any loader that implements
  the optional `SupportsChunkedRead` protocol, not only by name for `pec_csv`.
  Today that is still only `pec_csv`.

## Defaults profiles (2.4.0b2)

cellpy's defaults used to assume a silicon anode half-cell: anode cycle mode,
gravimetric nominal capacity in mAh/g, and a 0–1 V window. From 2.4.0b2 a
**defaults profile** says what is usually known about a cell (#1248):

| profile | used by default for | `cycle_mode` | `nom_cap_specifics` |
| --- | --- | --- | --- |
| `material` | Arbin, Bio-Logic, custom and other loaders | `anode` | `gravimetric` (mAh/g) |
| `electrode` | (choose it yourself) | `full_cell` | `areal` (mAh/cm²) |
| `cell` | PEC, Neware and Maccor | `full_cell` | `absolute` (mAh) |

**What changes for you:** a raw PEC, Neware or Maccor file loaded without
`cycle_mode=` / `nom_cap_specifics=` is now treated as a full cell with an
absolute nominal capacity. Coulombic efficiency and the charge/discharge
reading of each cycle follow the full-cell convention, and C-rates come from
`nominal_capacity` in mAh. Pass `nominal_capacity="2.5 Ah"` (or a number in mAh).

**Give the nominal capacity a unit.** The unit then sets `nom_cap_specifics`
(from 2.4.0rc1), whatever the profile says: `"372 mAh/g"` is gravimetric,
`"2 mAh/cm**2"` areal and `"2.5 Ah"` absolute. A plain number takes its unit from
the profile, so a half-cell script that passed mAh/g without saying so now gets
wrong C-rates for these instruments, and no error:

```python
cellpy.get(f, instrument="neware_txt", mass=0.47, nominal_capacity=372.0)         # 2.3: 372 mAh/g; 2.4: 372 mAh
cellpy.get(f, instrument="neware_txt", mass=0.47, nominal_capacity="372 mAh/g")   # the same on both
```

To keep the 2.3 behaviour:

```python
from cellpy import config
config.defaults.profile = "material"          # for every instrument
# or, per call:
c = cellpy.get(f, instrument="pec_csv", cycle_mode="anode", nom_cap_specifics="gravimetric")
```

`config.reader.cycle_mode` and `config.defaults.materials.default_nom_cap_specifics`
still win when you set them (both default to `None` now, which means "from
the profile"). A `cellpy.toml` written by an older `cellpy setup` holds the old
values (`anode`, `gravimetric`), so delete those two lines from it to use the
profiles. Neither running `cellpy setup` again nor `cellpy setup migrate` (from
a legacy `.conf`) removes them. Until they are gone, the same script can give
different C-rates and coulombic efficiencies on that computer than on one with a
new configuration file. `.cellpy` files keep what they were saved with.

Also new in b2:

- A raw load with no nominal capacity (and, for gravimetric/areal, no mass or
  area) warns `PlaceholderMetadataWarning`: the C-rates and specific
  capacities would otherwise come from the placeholder 1.0 without notice.
- `cycle_mode` is stored with one spelling per mode: `fullcell`, `full`,
  `normal`, `standard` become `full_cell`; `inverted` becomes `anode`.
- `default_material` is `"unknown"` (was `"silicon"`); the voltage limits
  `voltage_lim_low` / `voltage_lim_high` are unset (were 0.0 / 1.0 V).

## New in 2.4

- **Multi-cell PEC exports.** A PEC csv export that holds several cells side by
  side can be loaded: `cellpy.get(file, instrument="pec_csv", cell=...)` picks
  one cell (by Cell ID or position), and
  `cellpy.readers.instruments.pec_csv.load_pec_csv_cells(file)` loads all of
  them. `list_pec_csv_cells(file)` shows what is in the file.
- **`cellpy.readers.instruments.registry.find_loader(instrument=...)`** knows
  the built-in loaders. Their
  loaders report the file's start time, channel and test id.

## Your own loader

If you wrote a loader by subclassing `AtomicLoad`, `BaseLoader`, `AutoLoader` or
`TxtLoader`, or use the `processors.pre_processors` / `post_processors`
modules, it keeps working in 2.4 but warns. These classes go in **2.6**. Write
new loaders as a plain class against the `InstrumentLoader` protocol; the
[loader guide](../guides/writing_a_loader_plugin.md) shows how, with a short
tested example and the checks that prove a loader conforms.

## What to test in the 2.4 pre-releases

The loader port is the main change, so the most useful test is to load your own
raw files with 2.4 and compare with 2.3:

```python
import cellpy

c = cellpy.get("my_file.res", instrument="arbin_res", mass=1.0)
print(c.data.raw.shape, c.data.summary.shape)
```

Same frames on both versions (apart from the points listed above) is a pass.
Anything else is worth an issue at
<https://github.com/jepegit/cellpy/issues>, with the instrument and, if you can
share it, the file.
