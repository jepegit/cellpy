# About loaders

Instrument loaders turn a vendor file into raw data for a `CellpyCell`.

Since cellpy 2.4, a loader is a plain class that follows the `InstrumentLoader`
contract (`cellpy.readers.instruments.contract`): `name`, `instrument`,
`supported_suffixes`, `can_load()` and `load()`, which returns a tuple of
`LoaderResult`. How to write one, register it from another package, and test it
with the conformance kit is in
[Write an instrument loader](../../guides/writing_a_loader_plugin.md). This page
covers how the **built-in** loaders in `cellpy.readers.instruments` are wired
in.

## Built-in loaders

Each loader is a module in `cellpy/readers/instruments/`. A module that has
been ported to the contract defines `LOADER`, the loader class:

```python
class MaccorTxtLoader(ConfigTxtLoader):
    name = "maccor_txt"
    ...

LOADER = MaccorTxtLoader
```

Ported so far: `arbin_res`, `arbin_sql`, `arbin_sql_7`, `arbin_sql_csv`,
`arbin_sql_h5`, `arbin_sql_xlsx`, `maccor_txt`, `neware_txt`. The others
(`custom`, `local_instrument`, `batmo_bdf`, `biologics_mpr`, `neware_nda`,
`ext_nda_reader`, `neware_xlsx`, `pec_csv`) still define a cellpy 1
`DataLoader` and move over during 2.4 (Stage 6 P3).

Shared pieces for ported loaders:

- `porting.harmonized_result()`: vendor frame + declarations → `LoaderResult`
  (harmonize, error wrapping, optional passthrough trim).
- `config_txt.ConfigTxtLoader`: base for configuration-driven text formats
  (configuration modules in `instruments/configurations/`, formatters with
  delimiter detection, pre-processors on a temporary copy, `load_since`).
- `hooks`: vendor post hooks for `harmonize()` (state splitting,
  `forward_fill`, `backward_fill`, ...).
- `config_declarations`: derive `LoaderDeclarations` from a renaming dict or a
  configuration module.

## How `CellpyCell` finds and runs a loader

Discovery scans the package:

`CellpyCell.register_instrument_readers` -> `data_structures.generate_default_factory` -> `data_structures.find_all_instruments`

`register_instrument_readers` builds the default factory only when the
`CellpyCell` does not already have one. An injected `instrument_factory` is
kept as it is; set `self.instrument_factory = None` first to force a rebuild.

`CellpyCell.set_instrument` asks the factory for the loader
(`InstrumentFactory.create`). For a module with `LOADER`, the factory returns a
`ContractLoaderBinding` (`instruments/binding.py`) around it. The binding gives
`CellpyCell` the surface it still expects (`loader_executor`,
`get_raw_limits`, `get_raw_units`, `instrument_name`) and builds the legacy
`Data` shell from each `LoaderResult` (file id, metadata boxes, units). It is
temporary and goes when `CellpyCell` calls the contract directly (2.6).

`CellpyCell.from_raw` then reads every file through `_from_raw_native`: one
`load()` per file, results joined like continuation files, raw in native
names. With `native_schema=False` the frames are translated to the legacy
names afterwards.

Two details that are easy to trip over:

- Protocol checks (`isinstance(x, SupportsIncrementalLoad)`) look at the
  class, so they do not see methods the binding forwards. Check
  `binding.loader` instead.
- `registry.find_loader(instrument=...)` returns `LOADER` for a ported
  module and the P1 face (`legacy_adapter.builtin_loader`) for the rest;
  plugins cannot take a built-in name.

## The cellpy 1 loader classes (deprecated)

`AtomicLoad`, `BaseLoader`, `AutoLoader` and `TxtLoader` in
`cellpy/readers/instruments/base.py` are the cellpy 1 shell, and
`processors/pre_processors.py` / `processors/post_processors.py` hold its
pre- and post-processing functions. All are deprecated in 2.4 and removed in
2.6 (Stage 6 P4a, #1369 / P4b), and are listed in `DEPRECATIONS.md`. No
built-in loader uses the shell any more. Subclassing a shell class outside
cellpy, or importing a `processors` module, warns once with a
`DeprecationWarning`. The built-in loaders that still need the processing
functions import the private copies (`_pre_processors`, `_post_processors`),
which go when those loaders stop using them. Do not use any of this for new
loaders.

## The `local_instrument` loader

Loads csv-type files using a local yaml file that describes the layout
(`LocalInstrumentLoader`, a `ConfigTxtLoader`).

## The `custom` loader

Used with `instrument="custom"`. If no `instrument_file` is given (directly or
with the `::` separator), the default instrument file (yaml) is used. It can
read csv, xls and xlsx files and is more flexible, but also more complicated,
than `local_instrument`.
