---
description: "How a coding agent calls cellpy as a library to load cells, plot them, and save results."
icon: material/robot
---

# Using cellpy from an agent

This page is for **coding agents** (and humans directing them) that need to
**call cellpy as a library** — for example a researcher building a small
desktop GUI, web app, or notebook pipeline around cell cycling data.

For contributing to the cellpy *codebase*, start at
[AGENTS.md](https://github.com/jepegit/cellpy/blob/master/AGENTS.md) in the
repo root and the [developers guide](../contributing/developers_guide/index.md).

This section has three pages:

| Page | Use it when |
| --- | --- |
| This page | your agent writes Python that imports cellpy |
| [Connect an agent IDE (MCP)](mcp.md) | you want Cursor, VS Code, Claude or another MCP client to load cells *without* writing Python |
| [Copy-paste prompts](prompts.md) | you just want a prompt to paste into your agent |

!!! tip "Findability"
    Root `AGENTS.md` points here. Prefer this chapter for usage recipes; keep
    `AGENTS.md` short (commands + link). Site-root indexes for crawlers:
    [`llms.txt`](https://cellpy.readthedocs.io/en/latest/llms.txt) and
    [`llms-short.txt`](https://cellpy.readthedocs.io/en/latest/llms-short.txt).
    Copy-paste prompts a human can give the agent:
    [Copy-paste prompts for your agent](prompts.md).

## What cellpy is (and is not)

| Is | Is not |
| --- | --- |
| A Python library that loads battery-tester files into a consistent shape | A GUI or web server product |
| Builds **step** and **summary** tables from raw time-series | A plotting-first dashboard (helpers exist; bring your own UI) |
| Ships a `cellpy` CLI (`setup`, `info`, `serve` → Jupyter). Third-party commands via `[project.entry-points."cellpy.cli_plugins"]` | Long-running app hosting — `serve` only launches Jupyter |

Primary object: **`CellpyCell`**. Measurement frames live on **`c.data`**
(`raw`, `steps`, `summary`). Column names for the active schema are on
**`c.schema`** — prefer that over legacy `headers_*` attributes.

A portable Agent Skill for that analysis lives at
[`skills/cellpy/`](https://github.com/jepegit/cellpy/tree/master/skills/cellpy)
in the repository. It is for people using cellpy on their own data. Copy
`skills/cellpy` into the user's agent skills directory. Do not install it
as a Cursor project skill inside a cellpy development checkout.

## Install and smoke-check

Consumer install:

```bash
uv pip install cellpy            # preferred; or: pip install cellpy
# old .h5 cellpy files: uv pip install "cellpy[legacy-files]"  (tables wheel bundles HDF5, no conda)
# matplotlib backend:   uv pip install "cellpy[plotting-mpl]"
# Jupyter kernel:       uv pip install "cellpy[notebook]"
# Arbin .res on Windows, Arbin SQL Server: uv pip install "cellpy[arbin]"
# ssh:// sftp:// scp:// paths:             uv pip install "cellpy[remote]"
# cellpy new / cellpy pull:                uv pip install "cellpy[cli]"
# or: conda install -c conda-forge cellpy
```

From a clone of this repo (dev):

```bash
uv sync
uv run cellpy setup --silent
uv run cellpy info --check
uv run pytest -m essential
```

Always run Python through the project environment (`uv run …` in this repo,
or the user's activated venv/conda env). Do not call bare `python` unless the
user already activated an env that has `cellpy` installed.

## Minimal load → inspect → export

Use bundled example data when the agent has network access (first call may
download small fixtures from GitHub):

```python
from cellpy.utils import example_data

c = example_data.raw_file()  # Arbin .res → CellpyCell with steps + summary

# Prefer schema-resolved column names (v2 native headers)
potential = c.data.raw[c.schema.raw.potential]
charge_cap = c.data.summary[c.schema.summary.charge_capacity]

print(c.data.summary.head())
print(c.get_cycle_numbers()[:5])
```

Load a path the user provides:

```python
import cellpy

c = cellpy.get(
    r"C:\data\my_cell_01.res",
    mass=0.85,  # active material mass in mg (instrument-dependent context)
    instrument="arbin_res",  # omit to use config default / extension guess
    cell_name="SAL_010",  # stored name; wins over the filename. Omit to keep the stem.
    # For raw .h5/.hdf5, a set instrument= wins over native suffix auto-pick.
)
c.save("out/my_cell.cellpy")  # cellpy file — fast reload later
c.to_csv("out/csv_export")
```

Bio-Logic `.mpr` files load with `instrument="biologics_mpr"`. Data-module
versions 0, 2 and 3 are read. Version 3 uses the version-2 record layout
with one extra byte before the data array. A file that uses the longer
EC-Lab 11.50 module header is still not read.

`save` is atomic: it writes a staged file next to the destination and replaces it
only once complete, so an interrupted save leaves any previous file intact and
never produces a half-written archive. No app-side staging needed for a single
file.

`cell_name` is consumed by `get`. It is not forwarded to the instrument
loader or to `CellpyCell.load`. The same keyword on `build_cellpy_file`
is written into the file, so opening that file reports the name without
passing it again. An empty `cellpy.get(cell_name="SAL_010")` (no file)
sets the session name too.

Peek metadata only (no raw/steps/summary — good for file browsers):

```python
meta = cellpy.read_meta("out/my_cell.cellpy")
mass = meta["cell"]["mass"]  # also under tests["0"]["cell"] on v9 archives
```

Cheap v9 manifest (meta + parquet footers: column lists, row counts, member
sizes, summary cycle count — still no table bodies):

```python
info = cellpy.peek("out/my_cell.cellpy")
info.cycle_count          # summary.parquet row count
info.columns["summary"]   # on-disk native names
info.member_sizes         # zip member byte sizes
```

Load only the summary frame from a v9 file (does not open steps or raw).
Optional `columns=` (pyarrow projection; `cycle` / `cycle_index` alias
`cycle_num`) and `cycles=` (keep matching `cycle_num` rows):

```python
c = cellpy.read_frames(
    "out/my_cell.cellpy",
    frames=("summary",),
    columns=["cycle_num", "discharge_capacity"],
    cycles=range(1, 51),
)
c.data.summary  # only those cycles / columns (+ test_id when injected)
```

To check a local cycling export before choosing a reader, request a layout hint.

```python
from cellpy.readers.csv_inspection import inspect_csv

hint = inspect_csv(path)
print(hint.status, hint.instrument, hint.models, hint.reason)
```

The inspector compares the first 100 physical lines within 64 KiB with PEC,
Neware, Maccor and BatMo layouts. It reads one extra byte to detect truncation.
A `match` means a single header configuration and a first record of the
expected width. Names in `models` on a match are aliases. For `choose_cell`,
list the cells with `cellpy.readers.instruments.pec_csv.list_pec_csv_cells(path)`
and pass the intended `cell=` explicitly. On `unknown`, `incomplete`,
`ambiguous` or `header_only`, check the export with the lab before loading.
The one-based `header_line` counts blank lines and can differ from a reader's
`skiprows` after preprocessing. Inspection leaves `cellpy.get` unchanged.
Confirm the reader, units and data values separately.

Build an ingestion form for a picked instrument (shared `cellpy.get` meta knobs today):

```python
schema = cellpy.instrument_meta_schema("maccor_txt")
for field in schema["fields"]:
    print(field["name"], field["required"], field.get("unit"))
```

Reload a `.cellpy` file the same way:

```python
c = cellpy.get("out/my_cell.cellpy")
```

A v9 reopen restores `c.cellpy_units` from `meta.json` (including a
non-default `charge` or `mass`). `cellpy.get(..., units={...})` still
overrides only the keys you pass, after that restore. `data.raw_units`
round-trips on its own. A summary built after reopen uses the restored
units.

Find local files by project token and inclusive number range (paths from
config, not a hardcoded folder). Empty is `[]`; `kind="cellpy"` does not
search `rawdatadir`:

```python
from cellpy import filefinder

hits = filefinder.find_by_project("SAL", 10, 15, kind="cellpy")
# [{path, name, number, kind}, ...] from config.paths.cellpydatadir
raw_hits = filefinder.find_by_project("SAL", 10, 15, kind="raw")
```

MCP equivalent: `find_cells` (same arguments). Empty `kind=cellpy` returns
`offer_raw: true` and does not search raw. `kind=raw` lists matching raw
files (local paths or configured remote URIs) and sets
`needs_metadata: ["mass", "nominal_capacity"]`. See
[Connect an agent IDE to cellpy](mcp.md).

## Core mental model for app code

```text
cellpy.get(path, ...)  →  CellpyCell
                            ├─ .data.raw      # time-series (pandas DataFrame)
                            ├─ .data.steps    # per-step stats / types
                            ├─ .data.summary  # per-cycle summary
                            └─ .schema        # stable names → actual columns
```

Defaults profiles (2.4, #1248): a raw load with no `cycle_mode=` /
`nom_cap_specifics=` takes them from a profile. PEC, Neware and Maccor use
`cell` (`full_cell`, absolute nominal capacity in mAh); other loaders use
`material` (`anode`, gravimetric mAh/g); `electrode` (`full_cell`, areal) is
opt-in. `config.defaults.profile = "material"` gives every instrument the 2.3
behaviour; `config.reader.cycle_mode` / `config.defaults.materials.default_nom_cap_specifics`
win when set. No nominal capacity (or mass/area when the specifics need it)
⇒ `cellpy.readers.cellreader.PlaceholderMetadataWarning`, since the
placeholder 1.0 would drive the C-rates. Profile table:
`cellpy.config.profiles`.

Useful methods on `CellpyCell` (non-exhaustive):

- `get_cycle_numbers()` — list of cycle indices
- `get_step_data(cycle=1, step="charge", pick=0)`: voltage and current versus
  time for one step (`time` starts at 0; `time_start=None` keeps the test time).
- `get_cap(...)` / capacity–voltage style extracts (see API / examples).
  After a raw load, each cycle's raw capacity starts at 0. Testers that forgot
  a reset (1.x plotted doubled capacity) are rebased on load for every loader;
  a `UserWarning` names the columns and how many cycles carried over (#989).
  `.cellpy` files written by cellpy ≤ 2.1.5 keep the un-rebased raw —
  regenerate them from raw (`batch.load(..., force_raw_file=True)`).
  A counter that the tester zeroes once inside a cycle and that counts nothing
  more there keeps its value; if it counts on, cellpy only warns
  (`ResetGranularityWarning` names cycle and data point). Not for PEC csv.
- ICA / DVA — `from cellpy import ica` then `ica.dqdv(c)` / `ica.dvdq(c)`
  (see [Compute ICA / DVA](../guides/ica.md))
- Impedance sweeps inside a cycling file (Bio-Logic Modulo Bat) —
  `from cellpy import eis` then `eis.get_eis(c)` (one row per frequency,
  signed `z_imag`) and `eis.get_eis_spectra(c)` (one row per sweep);
  `cellpy.exporters.to_eis_arrays(c, spectrum=1)` gives `(frequencies, z)`
  for an EIS library (see [Get impedance spectra](../guides/eis.md))
- PyBaMM — `from cellpy.exporters import to_pybamm_drive_cycle, to_pybamm_steps,
  to_pybamm_experiment, to_pybamm_data, to_pybamm_ocp`; PyBaMM's units and
  signs (discharge current positive). See
  [Get your data out](../guides/exporting.md#pybamm-run-a-model-on-your-measurement)
- `make_step_table()` / `make_summary()` — usually already run by `get`
  (`find_ir=True` so `ir_charge` / `ir_discharge` exist for `b.plot(ir=True)`)
- `add_soc()` — opt-in coulomb-SOC / Ah-balance summary columns
  (`soc_start` / `soc_end`, `ah_balance_*`). Not part of default
  `make_summary`. Nominal reference; default anchor `first_full_state`
  (first deep discharge ≈ nom → empty, then continue). Resets per
  `test_id`. `carry_across_tests=True` keeps one Ah window in summary
  row order and anchors once (a later capacity check does not re-zero).
  A numeric `anchor=` is the starting Ah of that window — the manual
  override, including the previous cell's last `ah_balance_end`.
  Continuation of one test is already a single `test_id`. Raw capacity
  is unchanged. Opt-in `reanchor=` resets the balance at more points
  against drift: `"deep_discharge"`, `"full_charge"`,
  `[(test_id, cycle), ...]` (never bare cycles), or an RPT recipe
  (`ReferencePerformanceTest`, `"rpt"`, `"rpt:<name>"`); knobs
  `reanchor_fraction` / `_reference` (`nominal` / `previous` / `rolling`)
  / `_window` / `_min_gap` / `_state` / `_rpt_role`. The correction per
  anchor is `ah_balance_reanchor_offset`. See `cellpy.utils.soc` and
  [summary columns](../reference/summary_columns.md#soc-and-ah-balance-opt-in).
- Opt-in pulse DCIR (#1292): `from cellpy.utils.dcir import pulse_resistance`
  then `pulse_resistance(c, times=(10.0, 30.0), min_rest=60, max_pulse=60)`
  → one row per rest-then-pulse step: `r_first`, `r_<t>s`, `censored_<t>s`
  (pulse ended or went CV before t), `r_end`, `v_rest_end`, `i_pulse`, in Ω
  from the rest-end voltage. Raw-row based; `add_step_ir` is step-table based.
  HPPC: `soc=True` adds `soc` (%) before each pulse, `area=True` (or cm²) adds
  `r_*_areal` (Ω cm²). Select the HPPC cycles (`cycles=[3]`) and lower
  `min_rest` for 40 s rests. Default SOC assumes the selection spans full to
  empty; else pass `capacity=` (Ah) and `soc_start=` (%).
- GITT: `from cellpy import gitt` then `gitt.pulses(c, cycles=5,
  radius=1.8e-6)` (radius in m) → one row per pulse: `capacity` (Ah), `v_eq`
  (last rest voltage before it), `diffusivity` (m²/s), `d_over_r2` (also
  without `radius`), quality columns `t_over_tau`, `r_squared`, `n_fit`,
  `rest_drift`. Current-based, needs rests ≥ `min_rest` (300 s) on both sides.
- Clean raw data (#1436): `c.clean.remove_spikes(threshold=0.05, column=None,
  window=5)`, `c.clean.interpolate(every=10)`, `c.clean.downsample(every=60)`
  (seconds) each return a **new** cell with remade steps/summary; the original
  raw stays in memory. `c.history()` (recipe), `c.is_original()`,
  `c.revert_to_original()` (new cell). `update()` / `append_raw()` add rows to
  the original and apply the recipe again. `save()` on a cleaned cell raises:
  revert, or `save(path, only_processed=True)` under a new `.cellpy` name (that
  file has no original raw: no revert, update or more cleaning). `merge`,
  `reset_counters_at` and `cycle_opening` go before cleaning.
- Pulse loop that never resets the counter (#1297): opt-in
  `c.reset_counters_at(cuts=[(test_id, cycle_num, step_num[, visit])],
  columns=("discharge",))` restarts the raw capacity and energy counters at
  0 at each named step visit (all visits unless `visit`, from 1), rewrites
  raw in place, rebuilds steps/summary (`refresh=True`) and warns
  `CounterResetWarning` with totals before → after. Stored in
  `c.data.counter_resets` and v9 `meta.json`. `update()` re-applies them to
  the cycles it reads again (`reapply_counter_resets=False` or
  `config.reader.reapply_counter_resets = False` drops them, with a warning).
  A new `cellpy.get` of the raw does not: `c.apply_counter_resets(records)`.
- Opt-in energy (#1291): `c.add_energy_columns()` or
  `make_summary(calculate_energy=True)` adds `charge_energy` /
  `discharge_energy` (raw energy unit), `potential_{charge,discharge}_mean_cw`
  (E/Q in V), `energy_efficiency` and `voltage_efficiency` (discharge over
  charge, %, every `cycle_mode`) and `potential_hysteresis_cw` (V). Uses the
  raw energy counters, else integrates V dQ from raw rows. Zero direction ⇒
  NaN. `steps.potential_mean` is a plain row mean, not E/Q.
- `add_step_ir()` — opt-in internal resistance from the potential jump
  between a charge or discharge and the neighbouring rest (Ohm's law).
  Step columns `ir_start` / `ir_end` (plus the following rest's first and
  last potential). Summary columns `ir_start_charge`, `ir_end_charge`,
  `ir_start_discharge`, `ir_end_discharge`, and the matching
  `relaxation_potential_*` / `open_circuit_potential_*`. Not part of
  default `make_summary`. `make_summary(calculate_ir=True)` or
  `cellpy.get(..., summary_kwargs={"calculate_ir": True})` runs it.
  Does not change `ir_charge` / `ir_discharge` (`find_ir`). See
  `cellpy.utils.step_ir`.
- Combined CCCV step (#312): `cellpy.get(path, cccv_split=True)` (or a list of
  step numbers) gives such a step a `charge` and a `cv_charge` row (same
  `step_num`, `sub_step_num` 1 and 2) and adds `cv_share` (% of the charge
  capacity from constant voltage) to the summary. Raw, capacities and `get_cap`
  are unchanged; `charge_c_rate` becomes that of the CC part. Stored in the
  `.cellpy` file; kept by `update()`, `append_raw()` and later
  `make_step_table()` calls (`make_step_table(cccv_split=False)` turns it off,
  then `make_summary()`). Batch: `batch.load(..., cccv_split=True)`. Refused
  with `chunk_rows` (`ValueError`). Separate CC and CV steps already:
  `c.make_summary(calculate_cv_share=True)` adds the column. See
  [step table guide](../guides/step_table.md#cccv-charges-reported-as-one-step).
- Full cell whose test starts with a discharge (tester counts `[D C][D C]…`
  or `[D C D][C D]…`): `cellpy.get(path, cycle_mode="full_cell",
  cycle_opening="charge")` renumbers raw / steps / summary so each cycle opens
  with a charge (a leading lone discharge stays cycle 1; its CE is `inf`).
  Default `None` keeps the tester's counter. `"discharge"` is the mirror.
  Stored in the `.cellpy` file. Kept by `update()` (always a full reload then)
  and `append_raw()` (whole rebuild). `cellpy.get("x.cellpy",
  cycle_opening=...)` rebuilds when the value changes (not with
  `load_raw=False`). Batch: `batch.load(..., cycle_opening="charge")`. Streaming
  continuation / `chunk_rows` builds refuse it (`ValueError`). See
  [step table guide](../guides/step_table.md#cells-that-start-with-a-discharge).
- `refresh_after(("mass",))` — after editing mass / area / `nominal_capacity` /
  `cycle_mode` on a cell that already has a summary, rebuild only the
  meta-dependent columns (cheaper than a full `make_summary()`). See
  `cellpy.readers.cellreader.SUMMARY_META_DEPENDENCIES` for the map GUIs
  can use for messaging. Rebuilds SOC columns when they are already present.
- `update()` — refresh a cell from a raw file that is still being written
  (a running test). Returns `True` if the frames changed, `False` when the
  file's size/mtime are unchanged (`force=True` overrides). With
  `arbin_res` / `arbin_sql` / `neware_txt` / `maccor_txt` only the new rows
  are read and appended (the last cycle is re-read whole); other loaders,
  or a head too short to append to, fall back to a full reload that keeps
  mass / area / nominal capacity / cycle mode, the test's metadata and uuid,
  and `external_links`. A refreshed cell always has a
  step table and a summary, also if it was loaded with `auto_summary=False`.
  `update()` and `append_raw()` remake the columns of `add_soc()`,
  `add_energy_columns()` and `add_step_ir()` with the options you gave. The
  options are not in the `.cellpy` file: a reopened cell gets the defaults,
  with a warning. `exclude_step_types` is not kept.
  Works on a cell loaded from a
  `.cellpy` file too (the raw path is stored in it); pass loader kwargs
  such as `model="UIO"` when the instrument needs them.
  To follow a running test on an interval use
  `from cellpy.utils import live` then
  `live.poll(c_or_path, interval=60, on_update=callback, max_polls=..., until=...)`;
  it calls `update()` each tick, runs `on_update(c)` when frames changed,
  and records the run on `c.poll_status`. Pass `sleep=` to drive it from
  your own scheduler. `Ctrl-C` stops it cleanly and returns the cell.
- `append_raw(files)` — a *new* raw file arrived for the same test (e.g. the
  next PEC export): read only that file, continue data points / cycles /
  test time from the cell, and refresh steps and summary from the first new
  row. Files already recorded on the cell (same name, size and mtime) are
  skipped, so pass the full sorted file list each time; returns the appended
  names (`[]` = nothing new). The result matches `cellpy.get([f1, ..., fN])`.
  Works on a cell loaded from a `.cellpy` file; `c.save(path)` persists it
  (atomic). A recorded file that changed on disk raises `ValueError`
  (rebuild, or `update()` if it is the last, still-growing file). Files
  need not have the same columns (a PEC export's `[VarN]` program-variable
  columns change with the test program): the cell gets the union, with
  nulls where a file has no such column (#1319). For a
  *different* test use `c.merge(cellpy.get(new_file), mode="campaign")`.
- Many raw files for one cell (e.g. ~90 PEC exports, several GiB): build or
  grow the `.cellpy` file without holding the merged raw in memory.
  `from cellpy.readers.streaming import build_cellpy_file, append_to_cellpy_file`,
  then `build_cellpy_file(files, "cell.cellpy", instrument="pec_csv", mass=...)`.
  `mode="continuation"` (default) treats the files as one resumed test
  (same frames as `cellpy.get(files[0])` + `append_raw(files[1:])`);
  `mode="campaign"` makes each file its own test (as
  `merge(cellpy.get(f), mode="campaign")`). New raw rows are spooled to disk
  after each file, so peak memory follows the largest single file;
  `config.reader.max_raw_files_to_merge` does not apply. Pass
  `overwrite=True` to rebuild. `append_to_cellpy_file("cell.cellpy", files)`
  adds only files not recorded in it (returns their names, `[]` = nothing
  written) and copies the stored raw row group by row group.
- Raw file with a header but no data rows (a test that never ran):
  `cellpy.exceptions.EmptyRawFile` (also a `LoaderError`, `NoDataFound` and
  `OSError`; catch it before those to tell it from a missing or unreadable
  file). To leave such files out of a streamed build or append:
  `build_cellpy_file(files, out, skip_empty=True, skipped=names)`, where
  `names` is a list the skipped files are added to; one `UserWarning` names
  them. All files empty ⇒ the build raises; an append returns `[]`.
- One big PEC export (wide commercial CSV, ~70 columns): pass
  `passthrough_columns=[]` to `cellpy.get` / `build_cellpy_file` with
  `instrument="pec_csv"` to keep only the core columns (V, I, capacities,
  energies, times, cycle/step, IR). Steps and summary are unchanged; the
  other columns are never parsed, and peak RSS drops to ~2–2.5× the file
  size (default, all columns: ~7.5×). List names to keep a few extras
  (`passthrough_columns=["temp_degc"]`, sanitised name or original header).
  Pass the same value to `append_to_cellpy_file`, or the new rows' columns
  will not match the file's.
- A PEC export too big to load whole: `cellpy.get(export,
  instrument="pec_csv", chunk_rows=200_000)` reads it 200 000 rows at a
  time through the streaming builder and returns the cell. A chunk can
  end inside a cycle or a step; the steps are made from per-step
  statistics merged chunk by chunk. For one file, raw, steps, and
  summary match `cellpy.get` without `chunk_rows` (step means and standard
  deviations within floating-point rounding). polars parses the CSV
  once into a temporary parquet spool (a local file is read in place), and
  the chunks are folded from there; memory follows `chunk_rows`, however
  long the cycles are. The default `config.reader.chunk_engine = "stream"`
  (since 2.4, #1321) reads the csv in blocks without the spool and
  folds the chunks as polars frames (same file, about 2x faster on one big
  export; a file it cannot type the same way is rebuilt with `"polars"`,
  the spool engine; `"pandas"` uses the older pandas chunk parse; a
  campaign `build_cellpy_file` with it
  reads the files biggest first and merges them in batches, and
  `config.reader.build_read_workers = 2` reads two at a time, about 25%
  faster for more memory). The returned cell then holds the
  full frames. Several files are one continued test, and
  `config.reader.max_raw_files_to_merge` does not apply.
  `build_cellpy_file([export], "cell.cellpy", instrument="pec_csv",
  chunk_rows=200_000)` writes the file without holding that raw. A 4.1 GiB
  synthetic export with `passthrough_columns=[]` builds in about a minute
  at 200 000 rows with 0.9 GiB peak RSS (4 cores); whole, a 1.4 GiB export
  needs about 11 GiB. Long cycles do not raise the peak (a 1 GiB export
  of 1.5 M-row cycles: 0.8 GiB).
  Open that file with `load_raw=False` when the cell itself is too big.
  `append_to_cellpy_file(path, files, chunk_rows=...)` the same.
  `pec_csv` only. A `.cellpy` file, another instrument, `step_kwargs`
  (`usteps`), `summary_kwargs` beyond `find_ir`, or `cycle_opening`
  raises `ValueError`. `LoaderError` (read the file whole instead) for
  rows with no cycle number or cycle numbers that go back (and, with the
  pandas engine only, a text column that is empty in the first chunks).
  Not a `batch.load` argument. Without `chunk_rows`, a local `pec_csv`
  file of at least `config.reader.auto_chunk_mib` MiB (256) is read in
  chunks of `config.reader.auto_chunk_rows` (200 000) rows anyway, by
  `get`, `build_cellpy_file` and `append_to_cellpy_file`; a file the
  chunked read refuses is then read whole with a `UserWarning`. Set
  `auto_chunk_mib = None` to always read whole files.
- A PEC export with several cells side by side (each cell repeats the
  column headers, #827): `cellpy.get(export, instrument="pec_csv",
  cell="TestCell-03")` loads one cell (a `Cell ID` value, or a position
  from 0); the cell is named after it, and
  `custom_info["pec_metadata"]` records `cell` and `cells_in_file`.
  Without `cell=`, `get` raises `ValueError` (the cells are never joined).
  `from cellpy.readers.instruments.pec_csv import list_pec_csv_cells,
  load_pec_csv_cells`; `list_pec_csv_cells(export)` lists the cells and
  `load_pec_csv_cells(export, mass=...)` returns `{name: CellpyCell}`.
  `update()` and `append_raw` in the same session keep the cell. Not with
  `chunk_rows` (`LoaderError`).
- `cellpy.peek("cell.cellpy")` is the cheap v9 manifest (footers only).
  `cellpy.read_frames("cell.cellpy", frames=("summary",))` loads summary
  without opening steps or raw; pass `columns=` / `cycles=` to project.
- `cellpy.get("cell.cellpy", load_raw=False)` opens a v9 file with steps,
  summary and metadata only (`c.data.raw` has the columns but no rows), for
  plotting or reading summaries of a big cell. Methods that need raw rows
  (`get_cap`, `make_step_table`, …) will not work; `c.save()` copies the raw
  member from the source file, so metadata edits can be saved.
- `fetch_meta(source, key=None, kind="cell_name", apply=True, strict=False)`
  — pull cell/test metadata (mass, area, nominal capacity, project, …) from
  an external source such as a lab database. `source` is a registered name
  (`from cellpy.readers.metadata_sources import names`); the BatBase adapter
  comes with the `cellpy-connectors` package. Returns the matching
  `MetaRecord`s and, with `apply=True`, writes the first one onto the cell the
  way a journal row would (above the raw file, below explicit user values);
  `c.external_links[source]` then holds the back-link (`external_id`,
  `source_uri`, `fields`) and survives `save()`. An unreachable or unknown
  source returns `()` and changes nothing (`strict=True` raises); a rejected
  credential always raises `MetadataSourceAuthError`. Call
  `refresh_after(("mass",))` afterwards if a summary already exists.
- `cellpy.get(source="batbase", key="SAL_010", kind="tag")` — let the source
  say *which files* to open (its `MetaRecord.files` pointers); `filefinder`
  only runs when the record has none. Explicit keywords (`mass=`) still win;
  with no filename the lookup is strict (unknown/unreachable source raises,
  no record ⇒ `NoDataFound`). `c.external_links[source].files` lists the
  URIs used. Same as `CellpyCell.from_source(source, key, kind=)`.
  Batch: `batch.from_source("batbase", "SAL_010")` (kind `"tag"`) builds the
  journal pages from the records, then `b.update()`.
  When a raw pointer carries `size` / `mtime`, it is kept on
  `c.external_links[source].file_refs` and `c.update()` / `b.refresh()` /
  `poll()` skip the remote `stat` while those values equal what was loaded
  (a differing or missing value falls back to the stat; `force=True`
  always reloads). Re-run `c.fetch_meta(...)` or `batch.from_source(...)`
  to pick up fresher values from the source.
  Stored share URIs (`smb://lab-share/pec/T1.csv`) are mapped to this
  machine's mount by `CELLPY_URI_MAP="smb://lab-share/pec=/mnt/pec;..."`
  (or `config.paths.uri_map`; env wins; longest prefix, whole segments).
  The mapped path is opened; `external_links[source].files` keeps the stored
  URI. An unmapped unsupported scheme raises `ValueError` naming the setting.
  Helper: `metadata_sources.local_path(uri)`.
- `push_meta(source, external_id=None, dry_run=False)` — tell the source which
  files the cell was loaded from (path, size, modification time and loader per
  raw file, and the `.cellpy` file if one was opened). Use `dry_run=True` first
  and show the user the returned `MetaRecord`; the real call writes to a shared
  database, so make it only when the user asks. Loading and saving never push.
  Every failure raises: `MetadataPushNotSupported` when the source can only be
  read (the BatBase adapter, so far), `MetadataSourceAuthError`,
  `UnknownMetadataSource`. Batch: `b.push_meta(source, labels=None,
  dry_run=False)` returns `{label: MetaRecord}`, with the exception object for
  a cell that failed.
- `save` / `to_csv` / Excel helpers — persist for the user's workflow

Deeper shape docs: [Data structure](../fundamentals/data_structure.md).
Human tutorial path: [Cheat sheet](../getting_started/basic_usage.md),
[Examples](../examples/index.md).

## Reference performance tests

`checkup_readings` returns the last cycle at a rate. A reference
performance test is the lifetime series of those checkups. Rates are
absolute C. The recipe is an argument; `fetch_meta` does not load it.
`get_summary` was removed in 2.4 (use `c.data.summary`).

```python
from cellpy.utils.rpt import find_slow_cycles, plot_rpt, rpt_values

slow = find_slow_cycles(c, discharge_rate="c20", temperature=25)
curves = c.get_cap(rpt="c20_25c")          # roles with curves=True
summary = c.get_cycle_summary(rpt="c20_25c")  # member rows, labelled
wide = rpt_values(c, "c20_25c")            # one row per checkup
fig = plot_rpt(c, "c20_25c")               # capacity vs cycle, blocks marked
```

`plot_rpt` needs `cellpy[plotting-mpl]`. Pass `ax` to mark a summary
figure that already exists. It does not draw raw voltage curves.

`rpt=` together with `cycle` or `cycles` raises `ValueError`. No `rpt`
argument keeps today's behaviour. `get_cycle_summary()` with no arguments
is a copy of `data.summary`.

## Recipe: researcher GUI / app around cellpy

Typical agent task: “build a small app that loads my tester files and shows
capacities.” Keep **cellpy in the data layer**; keep UI (Streamlit, Qt,
Panel, FastAPI, …) thin.

Suggested layering:

1. **Load** — `cellpy.get(path, mass=..., instrument=...)` in a worker thread
   or async job so the UI stays responsive on large files.
2. **Resolve columns** — always via `c.schema.*`, never hard-coded legacy
   strings, so v1→v2 and instrument differences hurt less.
3. **Present** — pass pandas frames or simple dicts to the UI
   (`summary` for cycle tables; slices of `raw` for plots).
4. **Export** — offer `.cellpy` (canonical) plus CSV/Excel for the user.
   For a file a coauthor can redraw without installing cellpy, write a
   `.cfz` bundle. This needs `cellpy[plotting-mpl]` or `cellpy[batch]`:

   ```python
   from cellpy.plotting.bundle import save_bundle

   save_bundle(c, kind="cycles", path="cell.cfz", cycles=[1, 2, 3])
   save_bundle(c, kind="summary", path="summary.cfz")
   save_bundle(c, kind="ica", path="ica.cfz", cycles=[1])
   save_bundle(c, kind="dva", path="dva.cfz", cycles=[1])
   ```

   The reader is `cellpy-figure`, not cellpy. Do not pin a git URL.
   For a Plotly download response from a collected figure:

   ```python
   from cellpy.plotting import image_media_type

   png = collection.to_image("png")  # needs cellpy[batch] (plotly + kaleido)
   # FastAPI: Response(content=png, media_type=image_media_type("png"))
   # Or: cellpy.plotting.write_image(collection.plot(...), "svg")
   ```

!!! tip "DataFrame types & quiet startup (building GUIs)"

    - **polars vs pandas — know the boundary.** A cell's frames
      (`c.data.raw` / `.steps` / `.summary`) are **pandas**; a
      `cellpy.collect.Collection.data` is **polars**, and `Collection.plot()`
      converts to pandas internally. Convert explicitly at the seam
      (`collection.data.to_pandas()` / `pl.from_pandas(df)`) rather than mixing
      the two in UI code.
    - **Summary facet y-scales.** Collected summary plots default to
      independent y-axes (`share_y=False`). For Capacity+CE, pin CE with
      `collection.plot(y_ranges={"coulombic_efficiency": [0, 110]})`
      (Plotly). `share_y=True` / `match_axes=True` restores a shared scale.
      Default y-axis titles include units (`Charge Capacity (mAh/g)`). Facet
      rows follow the collected `columns=` order top → bottom.
    - **Instrument picker for free.** `cellpy.list_instruments()` returns
      `[{"id", "label", "models", "suffixes", "available", "reason"}, ...]`
      and is quiet by contract (probe/discovery skips stay at DEBUG — no
      `WARNING` spam on the root logger). Rows with `available=False` are
      still listed so a UI can grey them out (`reason` names the missing
      tool, e.g. mdbtools / `libodbc.so.2`).
    - **Keep the console quiet.** cellpy logs through the `cellpy` logger; raise
      its level in an app you want silent:
      `logging.getLogger("cellpy").setLevel(logging.ERROR)`. Suppress
      deprecation notices with
      `warnings.filterwarnings("ignore", category=DeprecationWarning, module="cellpy")`.

Skeleton (UI-agnostic):

```python
from dataclasses import dataclass
from pathlib import Path

import cellpy


@dataclass
class LoadRequest:
    path: Path
    mass_mg: float
    instrument: str | None = None


def load_cell(req: LoadRequest):
    kwargs = {"filename": str(req.path), "mass": req.mass_mg}
    if req.instrument:
        kwargs["instrument"] = req.instrument
    return cellpy.get(**kwargs)


def cycle_table(c):
    s = c.schema.summary
    df = c.data.summary
    cols = [s.charge_capacity, s.discharge_capacity]
    cols = [col for col in cols if col in df.columns]
    return df[cols].copy()
```

Instrument strings and formats: see
[Loading different formats](../examples/06_loading_different_formats.md) and
the instruments API. Coming from cellpy 1.x:
[migration guide](../getting_started/migration_v1_to_v2.md).

## Recipe: incremental capacity and differential voltage

Use `from cellpy import ica`. `cellpy.utils.ica` was removed in 2.5. Do not use the removed 1.x helpers (`Converter`, `dqdv_cycle`,
`dqdv_cycles`, `dqdv_np`) or the old `dq` column.

```python
from cellpy import ica
from cellpy.plotting import ica_plot, dva_plot

frame = ica.dqdv(c, cycles=[1, 2])           # cycle, direction, voltage, capacity, dqdv
dva = ica.dvdq(c, cycles=1, direction="charge")  # cycle, direction, capacity, voltage, dvdq
charge = frame[frame.direction == "charge"]  # cell-centric labels

# reusable recipe (frozen — tweak with replace() or stack a keyword)
opts = ica.IcaOptions(voltage_resolution=0.005, voltage_fwhm=0.015)
frame = ica.dqdv(c, cycles=[1, 2], options=opts)
frame = ica.dqdv(c, cycles=[1, 2], options=opts.replace(pre_smoothing=True))
fig = ica_plot(c, cycles=[1, 2], options=opts)
```

`cellpy.ica.IcaOptions` is the transform recipe for `dqdv` / `dvdq` /
`ica_plot` / `collect_ica` / `collect_dva`. Collect keeps `cycles=` (and
`transforms=`) as its own knobs. How-to:
[Compute ICA / DVA](../guides/ica.md).

Noisy voltage: `increment_method="hist"` bins the measured charge instead of
differentiating (dQ/dV only). `voltage_resolution` is the bin width (default
0.005 V); it cannot be combined with `pre_smoothing` / `diff_smoothing`.

Multi-cell: `cellpy.collect.collect_ica(batch, options=opts, cycles=(1, 2))`.

Peaks in dQ/dV: `fit = ica.fit_peaks(c, cycles=[2, 3, 4], direction="charge")`
(needs `cellpy[fit]`). `fit.peaks` has one row per peak (`center`, `area`,
`fwhm`, each with `_se`), `fit.report` one row per half-cycle (`n_peaks`,
`identifiable`, `restarted`, `message`), `fit.curves` the model to plot. The
default fits the measured Q(V) curve, not the smoothed dQ/dV. Check
`identifiable` before quoting a peak. Silicon half-cell, charge step:
`ica.fit_silicon_delithiation(c, cycles=...)` gives `.phases` (capacity and
share of phase I and II) and `.report` (`capacity_model`, `reservoir`,
`at_bound`). Recipe:
[Fit peaks](../guides/ica.md#fit-peaks).
Worked notebook: [Incremental capacity analysis](../examples/04_incremental_capacity_analysis.md).
API: [ICA and DVA](../api/ica.md).

## Recipe: loading many cells (batch) and its speed knobs

```python
from cellpy import batch

b = batch.load(name="my_experiment", project="my_project")
summaries = b.summaries          # polars frame across cells
# Text in the cellpy_db group column is journal group_label (legend default
# for summary_collector(..., group_it=True)). custom_group_labels= overrides.
c = b.cells["my_cell_01"]        # a CellpyCell
fig = b.plot()                   # cycle-life summary (cap / CE)
# ir=True is the default. A normal get/batch load includes IR columns
# (find_ir=True). direction="discharge" uses ir_discharge, and falls
# back to ir_charge with a UserWarning if that column is missing.
fig = b.plot(ir=True, rate=True, direction="discharge")
# Named plot families via the collector: charge and discharge of one quantity
# share a panel. Both on that panel → charge solid, discharge dashed.
# Charge and Discharge buttons hide that direction (click again to show it).
# The series legend still hides the whole series. Only one direction → solid
# line, no Direction buttons. combine_directions=False gives one facet per
# variable instead.
from cellpy.collect import summary_collector
fig = summary_collector(b, family="fullcell_standard_gravimetric").plot()
# First rest before cycling (one line per cell, earliest step_type == "rest").
# ocvrlx_up / ocvrlx_down are not included. x defaults to step_time.
from cellpy.collect import first_rest_collector
fig = first_rest_collector(b).plot()
fig = first_rest_collector(b, x="test_time").plot()
fig = first_rest_collector(b).plot(backend="matplotlib")  # cellpy[plotting-mpl]
# First hold labelled rest or ocvrlx_* ("ocv" = both ocvrlx types).
from cellpy.collect import step_type_collector
fig = step_type_collector(b, step_type=("rest", "ocv")).plot()
# Another step type; all_steps=True takes every step of it, not only the first.
fig = step_type_collector(b, step_type="charge", all_steps=True).plot(color="cycle_num")
# One cell: c.get_first_rest(step_type="charge", all_steps=True); step_order = 1, 2, ...
# If filefinder found no raw files, those cells are FAILED (not empty
# LOADED). Check b.result.report() / the UserWarning from load.
# A cellpy_batch_<name>.json in cwd (or journal_dir) is reused as-is: the
# database is NOT re-read (a UserWarning fires if you also passed db args).
# Use allow_from_journal=False to rebuild the journal from the db.
b = batch.load(name="my_experiment", project="my_project", allow_from_journal=False)
# Tests still running? Pick up appended raw rows without a reload:
changed = b.refresh()            # {label: True/False} via c.update() per cell
# or keep following them; summaries and b.last_report are rebuilt on change
status = b.poll(interval=120, max_polls=30, on_update=lambda b, out: print(out))
```

Dropping cells:

- `b.mark_as_bad("my_cell_01")` only writes `journal.session["bad_cells"]`.
  The cell stays in `pages`, the store, and plots until you drop it. A name
  that is not in `b.cell_names` raises `ValueError` (it could never drop
  anything); `b.drop` warns instead of doing nothing quietly.
- `b.drop("my_cell_01")` (or `b.drop_cells_marked_bad()`) removes it now.
  `b.plot()` / `b.summaries` / `b.report()` then use the remaining cells —
  no `update()` required. Call `b.save()` to persist the thinner journal.
- Next `batch.load(...)` (default `drop_bad_cells=True`) drops
  `session["bad_cells"]` **before** it loads, so a saved mark is enough if
  you reload instead of dropping in the same session. Saved journals include
  a top-level `version` (missing on old files means 1).

Building a batch from cells you already hold (a GUI, a notebook, a file
picker) goes through `from_cells`, which takes cells — not paths:

```python
from cellpy.collect import from_cells

b = from_cells({"cell_01": cellpy.get(path_1), "cell_02": cellpy.get(path_2)})
```

- A value that is not a cell raises `ValueError` naming every offending key
  and the type that arrived. Watch the `example_data` asymmetry:
  `cellpy_file()` hands back a cell, `rate_file()` hands back a **path**.
- `collect_summaries` warns (`UserWarning`) and names any cell that
  contributed no rows, so a collection that is thinner than your cell list
  says why. `collection.meta.cells_included` is the authoritative list.
- `collect_ica` / `collect_dva` do the same for a cell with no cycle curve
  (missing requested cycles, empty `get_cap`, or an empty derivative frame).
  The warning names the cell; `meta.cells_skipped` lists them.
  `dqdv` / `dvdq` on that cell alone still raises
  `ValueError: cycle frame is empty`.

`batch.load` (and `Batch.update` / `Batch.load` under it) takes an `executor`
and a `progress` knob:

```python
b = batch.load(name="my_experiment", project="my_project", executor="threads")
b = batch.load(name="my_experiment", project="my_project", progress=False)
```

`progress=None` (default) shows tqdm on a TTY or in JupyterLab. `False` turns
bars off. `True` forces them on. A callable receives progress events
(`journal` / `search` / `copy` / `parse` / `save` / `cell_done`). The older
`on_progress(i, n, result)` callback still fires on each finished cell.
`executor="threads"` draws one child bar per in-flight cell; `processes`
keeps the overall bar only.

| `executor` | When it helps |
| --- | --- |
| `"serial"` (default) | Always correct; the only mode that never adds overhead |
| `"threads"` | **Reopening** cells from local `.cellpy` files — measured 25 warm cells 5.2 s → 2.0 s |
| `"processes"` | Rarely; Windows process spawn usually eats the gain |

The **first** load of remote raw files stays effectively serial on the wire —
SFTP transfers do not overlap, so `executor="threads"` buys ~nothing there
(measured 38.5 s serial vs 37.1 s threads for 3 remote `.h5`). Use threads for
the reopen path, not the download path.

Other measured knobs for a slow first batch load:

- **File search.** Creating a journal from the database searches for each
  cell's raw files, and on a shared remote `rawdatadir` that walks the tree
  once per cell. `config.batch.auto_use_file_list` (default `false`) is the
  switch for dumping the directory **once** and matching every cell against
  that list instead (project-scoped when the batch has a `project`). Wiring it
  into the v3 journal path is tracked in
  [#900](https://github.com/jepegit/cellpy/issues/900); either way, pointing
  `rawdatadir` at the project folder is the cheapest fix. See
  [Remote paths](../guides/remote_paths.md#behaviour-notes).
- **Saving `.cellpy` files.** First load writes one file per cell. Pass
  `save_cellpy=False` if the app only needs the frames in memory.
- **`pyarrow` installed twice.** A pip `pyarrow` on top of a conda
  `pyarrow-core` (or the reverse) breaks `.cellpy` reads with a DLL error at
  load time. Keep one installer's copy — see the environment notes in
  [CONTRIBUTING.md](https://github.com/jepegit/cellpy/blob/master/CONTRIBUTING.md).
- **A cold first reopen is not a decode bug.** On Windows the first read of a
  large `.cellpy` can be slower than parsing the raw file, because of page
  cache / antivirus, not the v9 format.

## Pitfalls agents hit

- **Hard-coded column names** — use `c.schema.raw.potential` (etc.), not
  remembered 1.x header strings.
- **Blocking the UI thread** — `get` on large raw files (`.res`, SQL dumps, …) can take
  seconds; load off the main thread.
- **Missing mass / instrument** — wrong capacities or wrong loader; surface
  these as required inputs in the GUI.
- **Writing into the install tree** — treat user data dirs as read/write;
  never assume repo `testdata/` exists for end users.
- **Committing secrets / local config** — `cellpy setup` writes
  `.env_cellpy` and a user `cellpy.toml` (legacy installs may still have
  `~/.cellpy_prms_*.conf`) and creates any missing configured local
  folders (remote path URIs are skipped); do not commit those.
- **Plot backends in headless CI** — set `MPLBACKEND=Agg` when running tests
  or batch plot export without a display.
- **SSH Host aliases** — `scp://odin/...` connects when `~/.ssh/config` has
  `Host odin` / `HostName` (and `IdentityFile`, or `CELLPY_KEY_FILENAME`).
  The saved path stays the alias. `Include` is followed; `ProxyJump` is not.
  `check_connection(uri)` prints the rewrite. See
  [Remote paths](../guides/remote_paths.md).

## Where to read next

| Need | Page |
| --- | --- |
| Install / config / CLI checkup | [Installation](../getting_started/installation.md), [Configuration](../getting_started/configuration.md), [Checkup](../getting_started/checkup.md) |
| Frames and `schema` | [Data structure](../fundamentals/data_structure.md) |
| Tutorials | [Examples](../examples/index.md) |
| ICA / DVA | [How-to](../guides/ica.md), [API](../api/ica.md) |
| API signatures | [API reference](../api/index.md) |
| Read a new instrument format (write a loader) | [Loader plugin guide](../guides/writing_a_loader_plugin.md) |
| Contribute to cellpy itself | [Developers guide](../contributing/developers_guide/index.md) |

## Maintaining this page

When you change the public `cellpy.get` / `CellpyCell` / `schema` / CLI
surface, update **this file** and the short pointer section in root
`AGENTS.md` in the same PR. That rule is also recorded in
`.issueflows/04-designs-and-guides/this-project.md`.
