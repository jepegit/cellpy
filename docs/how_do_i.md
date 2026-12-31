---
description: "An index by question: the shortest answer that works, plus a link when you need the detail."
icon: material/help-circle
---

# How do I…?

An index by question. Find what you are trying to do, get the shortest answer
that works, and follow the link when you need the detail.

Throughout, `c` is a loaded cell (`c = cellpy.get(...)`) and `b` is a loaded
batch (`b = batch.load(...)`).

---

## Get started

**…install cellpy so it can also plot?**

```console
uv pip install "cellpy[batch]"            # or: python -m pip install "cellpy[batch]"
```

→ [Installation](getting_started/installation.md#optional-extras)

**…try cellpy without having a data file?**

```python
from cellpy.utils import example_data

c = example_data.raw_file()
```

→ [Your first hour](getting_started/first_hour.md)

**…check that my installation is healthy?**

```console
cellpy info --check
```

→ [Check your installation](getting_started/checkup.md)

**…connect Cursor / Copilot / Claude to my cells?**

```console
python -m pip install cellpy-mcp
cellpy mcp install --client cursor
cellpy mcp check --client cursor
```

Or ask the agent itself — the page has the prompt and the checklist it
should follow. → [Connect an agent IDE to cellpy](agents/mcp.md)

**…paste a prompt to my agent?**
Copy one of the ready-made paragraphs (MCP install, load a file, batch,
plot, ICA, troubleshooting, schema names).
→ [Copy-paste prompts for your agent](agents/prompts.md)

**…find my configuration file?**

```console
cellpy info --configloc
cellpy edit config
```

→ [Setup and configuration](getting_started/configuration.md)

---

## Load data

**…load a file from my cycler?**

```python
c = cellpy.get("my_cell.res", instrument="arbin_res", mass=0.85)
```

→ [Cheat sheet](getting_started/basic_usage.md) ·
[Loading, saving and exporting (tutorial)](examples/01_loading_data.md)

**…see which instruments cellpy supports?**

```python
cellpy.print_instruments()
```

**…load a file format cellpy does not know?**
Describe it in a YAML file and pass `instrument_file=`, or write a loader
plugin.
→ [Writing a custom loader](examples/07_custom_loaders.md) ·
[Loader plugin](guides/writing_a_loader_plugin.md)

**…use cellpy in my own Python package or app?**
→ [Use cellpy in your own Python code](guides/python_projects.md)

**…add my own `cellpy` subcommands?**
Declare a `[project.entry-points."cellpy.cli_plugins"]` entry. The entry-point
name is the command.
→ [Writing a CLI plugin](guides/writing_a_cli_plugin.md)

**…load several raw files as one cell?**

```python
c = cellpy.get(["run_01.res", "run_02.res", "run_03.res"])
```

**…load only some of the data sets in an Arbin file?**

```python
c = cellpy.get("my_cell.res", dataset_number=1)
```

**…load files from a server?**
Use an `scp://` path in `rawdatadir` or in `cellpy.get`.
→ [Work with remote files](guides/remote_paths.md)

**…see a cellpy file's metadata without loading the data?**

```python
meta = cellpy.read_meta("my_cell.cellpy")
meta["cell"]["mass"]
```

**…open an old `.h5` file from cellpy 1.x?**

```console
uv pip install "cellpy[legacy-files]"     # or: python -m pip install ...
cellpy convert old_cell.h5 new_cell.cellpy
```

→ [File formats](fundamentals/file_formats.md)

---

## Set the cell up correctly

**…set the active mass?**

```python
c = cellpy.get("my_cell.res", mass=0.704)   # mg
```

**…change the mass after loading?**

```python
c.mass = 0.704
c.refresh_after("mass")
```

**…tell cellpy this is a full cell, or an anode half cell?**

```python
c = cellpy.get("my_cell.res", cycle_mode="full_cell")   # or "anode"
```

The default is `full_cell` for PEC, Neware and Maccor files, and `anode` for
the others.

**…set the electrode area, for areal capacities?**

```python
c = cellpy.get("my_cell.res", mass=0.704, area=1.77)   # cm²
```

**…give a nominal capacity, so C-rates mean something?**

```python
c = cellpy.get("my_cell.res", nominal_capacity="3579 mAh/g")
```

→ all four: [Units, mass, area and C-rates](guides/units.md)

**…get mass, area and nominal capacity from our lab database instead of typing them?**

```python
c.fetch_meta("batbase")      # needs the cellpy-connectors package + credentials
c.refresh_after()
```

→ [Pull cell metadata from a lab database](guides/metadata_sources.md)

**…tell our lab database which files I loaded?**

```python
c.push_meta("batbase", dry_run=True)   # look at it first; nothing is sent
c.push_meta("batbase")                 # needs a connector that can receive it
```

→ [Send the file list back](guides/metadata_sources.md#6-send-the-file-list-back)

**…remove spikes from the raw data, or make it smaller?**

```python
cleaned = c.clean.remove_spikes(threshold=0.05)   # volt
smaller = c.clean.downsample(every=60)            # seconds
original = cleaned.revert_to_original()
```

`c` itself is not changed. → [Clean raw data](guides/cleaning.md)

---

## Find the numbers

**…get capacity per gram / per cm² / not normalised?**

```python
c.data.summary["charge_capacity_gravimetric"]   # mAh/g
c.data.summary["charge_capacity_areal"]         # mAh/cm²
c.data.summary["charge_capacity_absolute"]      # mAh
```

The name with **no** postfix is in the tester's units, not yours.
→ [Summary columns](reference/summary_columns.md)

**…know what a summary column means?**
→ [Summary columns](reference/summary_columns.md)

**…look up what cellpy calls a lab term (CE, C-rate, OCV, IR, areal…)?**
→ [Glossary](fundamentals/glossary.md)

**…look up a column name without hard-coding it?**

```python
c.data.raw[c.schema.raw.potential]
c.data.summary[c.schema.summary.coulombic_efficiency]
```

**…translate a column name from cellpy 1.x?**
→ [Legacy header map](other/header_migration_map.md)

**…get a capacity–voltage curve for one cycle?**

```python
curve = c.get_cap(5)                       # potential, capacity
curve = c.get_cap(5, mode="absolute")      # not normalised
```

→ [Capacity vs voltage (tutorial)](examples/03_capacity_vs_voltage.md)

**…get one capacity, resistance and OCV value per test (check-up readings)?**

```python
from cellpy.utils.readings import checkup_readings

for r in checkup_readings(c):        # capacity / charge_capacity (Ah), dc_resistance (mOhm), ocv (V)
    print(r.name, r.value, r.unit, r.cycle)

# Skip pulse / HPPC blocks that are charge–discharge unbalanced:
for r in checkup_readings(c, cycle_policy="balanced"):
    print(r.name, r.value, r.cycle)

# Multi-rate check-ups by measured C-rate (tokens: c4 = C/4, 3c4 = 0.75C, 1c = 1C):
for r in checkup_readings(c, rates=("3c4", "c4", "c20")):
    print(r.name, r.value, r.cycle)  # capacity_3c4, capacity_c4, …
```

Capacity and resistance come from the last complete cycle (or `cycle=`); with
`cycle_policy="balanced"` they come from the last complete cycle whose charge
and discharge Ah are within `balance_tolerance` of each other (default 0.1,
i.e. ratio in `[0.9, 1.1]`), falling back to the last complete cycle when none
match. With `rates=…`, each token picks the last single-regime cycle whose peak
step `c_rate` is within absolute `rate_tolerance` (default `0.05` C) of that
rate, and returns rated names (`capacity_c4`); anonymous `capacity` is omitted
when any rated capacity matched. The OCV is the last voltage when the test ends
at rest. Units are converted from the tester's units for you. Readings that do
not apply are left out.

**…get the OCV relaxation after a cycle?**

```python
ocv = c.get_ocv(cycles=5, direction="up")   # cycle_num, step_num, step_time, potential
```

`direction` is `"up"` or `"down"`.

**…plot the first rest (wetting hold) for every cell in a batch?**

```python
from cellpy.collect import first_rest_collector

fig = first_rest_collector(b).plot()                 # step_time vs potential
fig = first_rest_collector(b).plot(x="test_time")    # same traces, other x
```

One curve per cell: the earliest step whose type is exactly `rest`.
`ocvrlx_up` and `ocvrlx_down` stay on `get_ocv`. A cell with no rest is
skipped and named in a `UserWarning`. `backend="matplotlib"` needs
`cellpy[plotting-mpl]`. One cell, no plot: `c.get_first_rest()`.

A hold where the voltage drifts is labelled `ocvrlx_up` or `ocvrlx_down`, not
`rest`. To get the first hold with either label, name both (`"ocv"` means the
two `ocvrlx` types):

```python
from cellpy.collect import step_type_collector

fig = step_type_collector(b, step_type=("rest", "ocv")).plot()
```

**…plot another type of step for a batch?**

```python
from cellpy.collect import step_type_collector

# The first charge of each cell, for example a precharge
fig = step_type_collector(b, step_type="charge").plot()

# Every relaxation after a discharge, coloured by cycle
fig = step_type_collector(b, step_type="ocvrlx_up", all_steps=True).plot(color="cycle_num")
```

The step types are listed in `c.list_of_step_types`; an unknown one raises
`ValueError`. The line has a gap between two steps. One cell, no plot:
`c.get_first_rest(step_type="charge", all_steps=True)`, where `step_order`
counts the steps from 1 and `visit` counts the times a tester loop ran the step.

**…compute dQ/dV or dV/dQ?**

```python
from cellpy import ica

ica_frame = ica.dqdv(c, cycles=[2, 3])
dva_frame = ica.dvdq(c, cycles=2, direction="charge")
```

→ [Compute ICA / DVA](guides/ica.md) ·
[ICA tutorial](examples/04_incremental_capacity_analysis.md)

**…find the peaks in dQ/dV?**

```python
from cellpy import ica

fit = ica.fit_peaks(c, cycles=[2, 3, 4], direction="charge")  # needs cellpy[fit]
fit.peaks[["cycle", "peak", "center", "area", "fwhm"]]
fit.plot(c)        # the peaks drawn over the measured dQ/dV
```

→ [Fit peaks](guides/ica.md#fit-peaks)

**…get diffusivity and equilibrium voltage from GITT?**

```python
from cellpy import gitt

table = gitt.pulses(c, cycles=5, radius=1.8e-6)  # one row per pulse, radius in m
table[["direction", "capacity", "v_eq", "diffusivity"]]
```

→ [GITT](guides/gitt.md)

**…split the delithiation of silicon into its two phases?**

```python
fit = ica.fit_silicon_delithiation(c, cycles=[2, 3, 4])  # needs cellpy[fit]
fit.phases[["cycle", "phase", "capacity", "share", "center"]]
fit.report[["cycle", "capacity_model", "reservoir_fraction"]]
```

→ [Silicon delithiation](guides/ica.md#silicon-delithiation)

**…pick out only the cycles run at a given C-rate?**

```python
c.get_cycle_numbers(rate=0.061, rate_on="charge", rate_std=0.005)
c.get_cycle_numbers(rate=0.061, rate_on="charge", rate_std=0.005, inverse=True)
```

Needs a `nominal_capacity` to be meaningful.

**…select all the discharge steps?**

```python
c.data.steps.query(f"{c.schema.steps.step_type}=='discharge'")
```

→ [Understand the step table](guides/step_table.md)

**…get voltage and current versus time for one step?**

```python
c.get_step_data(cycle=1, step="charge", pick=0)               # first charge step, time from 0
c.get_step_data(cycle=1, step=["charge", "cv_charge"])        # CC and CV part together
c.get_step_data(cycle=[1, 2, 3], step="discharge", time_start=None)  # time as in the raw data
```

The columns are `time`, `potential` and `current`, plus the cycle, the step and
the raw `step_time` and `test_time`. `pick=-1` gives the last such step in each
cycle. `step` can also be a step number.

---

## Plot

**…inspect a loaded cell and plot the obvious things?**
→ [Initial data inspection (tutorial)](examples/02_Initial_data_inspection.md)

**…plot capacity against cycle number?**

```python
from cellpy.plotting import summary_plot

fig = summary_plot(c, y="capacities_gravimetric_coulombic_efficiency")
fig.show()
```

**…see what else `summary_plot` can draw?**

```python
from cellpy.plotting import families

for name, description in families():
    print(name, "-", description)
```

**…plot voltage curves for a few cycles?**

```python
from cellpy.plotting import cycles_plot

cycles_plot(c, cycles=[5, 10, 15])
```

→ [Capacity vs voltage (tutorial)](examples/03_capacity_vs_voltage.md)

**…check how cellpy labelled the steps in a cycle?**

```python
from cellpy.plotting import cycle_info_plot

cycle_info_plot(c, cycle=3)
```

**…get the numbers behind a plot?**

```python
fig, data = summary_plot(c, y="capacities_gravimetric", return_data=True)
```

**…save a figure?**

```python
from cellpy.plotting import write_image

open("fig.png", "wb").write(write_image(fig, "png"))   # plotly
fig.write_html("fig.html")                             # interactive
fig.savefig("fig.png", dpi=300)                        # matplotlib
```

→ all six: [Plot one cell](guides/plotting.md)

---

## Get data out

**…save the cell so I can reopen it quickly?**

```python
c.save("my_cell.cellpy")
```

**…get it into Excel?**

```python
c.to_excel("my_cell.xlsx")                 # a file, not a folder
c.to_excel("my_cell.xlsx", cycles=[1, 5])  # plus curve sheets
```

**…get CSV files for Origin or MATLAB?**

```python
c.to_csv("out_folder")                     # a folder, not a file
```

**…export in a standard format for a paper or repository?**

```python
c.to_bdf("my_cell.bdf.csv")
```

**…export a batch's summaries?**

```python
b.summaries.write_csv("summaries.csv")             # polars, not pandas
b.summaries.to_pandas().to_excel("summaries.xlsx")
```

→ all five: [Get your data out](guides/exporting.md)

---

## Work on many cells

**…set up the database the batch utility reads?**
→ [Set up the cellpy database](guides/batch_database.md)

**…use a spreadsheet whose column names are not the defaults?**

```toml
[db_cols]
cell_name = "sample"              # cellpy field = your Excel header
file_name_indicator = "raw_stem"
```

→ [If you renamed a column](guides/batch_database.md#if-you-renamed-a-column)
and the [`[db_cols]` example](getting_started/configuration.md#example-cellpytoml)

**…load a batch?**

```python
from cellpy import batch

b = batch.load(name="paper01", project="cool_project", batch_col="b01")
```

**…make my spreadsheet edits actually take effect?**

```python
b = batch.load(name="paper01", project="cool_project", allow_from_journal=False)
```

The cached journal is reused otherwise.

**…see which cells failed to load?**

```python
b.result.report()
```

**…get one cell out of a batch?**

```python
c = b.cells["20180418_sf033_2_cc"]
```

**…hand a colleague a working copy of the batch?**

```python
b.export_project("bundle")
```

**…start a project folder with notebooks already wired up?**

```console
cellpy new -p my_project -e paper01
```

→ [Command line](reference/cli.md#cellpy-new) ·
[Batch processing](examples/batch_utility/cellpy_batch_processing.md)

---

## When something is wrong

**…find out why a file will not load?**

```python
c = cellpy.get("my_cell.res", logging_mode="INFO")
```

**…find the log file?**

```console
cellpy info --config     # look for filelogdir
```

**…fix capacities that are off by a factor of hundreds?**
The mass defaults to 1.0 mg. Set it, then `c.refresh_after("mass")`.

**…fix charge and discharge being swapped?**
The `cycle_mode` is wrong for your cell. Set `c.cycle_mode = "full_cell"` (or
`"anode"`), then `c.refresh_after("cycle_mode")`.
→ [Which default you get](troubleshooting.md#charge-and-discharge-look-swapped-and-the-coulombic-efficiency-is-upside-down)

**…fix a step cellpy classified wrongly?**

```python
c.make_step_table(override_step_types={5: "rest"})
c.make_summary()
```

→ [Understand the step table](guides/step_table.md)

**…anything else that looks wrong?**
→ [Troubleshooting](troubleshooting.md)

---

## Not answered here?

If your question is not on this page and you could not find it in the docs, it
is worth telling us — a question that is hard to look up is a documentation
bug. [Open an issue](https://github.com/jepegit/cellpy/issues).
