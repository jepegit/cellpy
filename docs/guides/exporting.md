# Get your data out

Sooner or later you want the numbers somewhere else — in Excel, in Origin, in
a colleague's hands, or in a data repository. cellpy has a different answer for
each of those.

## Which one do you want?

| You want to… | Use |
| --- | --- |
| come back to this cell in cellpy later | `c.save("cell.cellpy")` |
| open it in Excel | `c.to_excel("cell.xlsx")` |
| open it in Origin, MATLAB, or anything else | `c.to_csv("out_folder")` |
| do your own analysis in Python | the frames on `c.data` |
| share or archive it in a standard format | `c.to_bdf("cell.bdf.csv")` |
| run GITT, ICI, HPPC or half-cell fits in ampworks | `to_ampworks(c, cycles=5)` |
| simulate the cell in PyBaMM, or compare a model with it | `to_pybamm_drive_cycle(c, cycles=2)` and [the others](#pybamm-run-a-model-on-your-measurement) |
| get the whole batch's cycle summaries | `b.summaries` |
| hand a colleague a working batch | `b.export_project("bundle")` |
| save a figure | see [Plot one cell](plotting.md#saving-a-figure) |

## A cellpy file — the one that keeps everything

```python
c.save("my_run.cellpy")
```

This is the only format that round-trips: frames, metadata, units, step table
and summary all come back with `cellpy.get("my_run.cellpy")`. It is a zip of
parquet tables plus a `meta.json`, so it is compact and fast to reopen — much
faster than re-reading the tester's raw file.

Writing is atomic: an interrupted save leaves the existing file intact rather
than truncating it.

To write the legacy HDF5 layout instead (only if a collaborator is still on
cellpy 1.x):

```python
c.save("my_run.h5")                                # suffix decides
c.save("out.cellpy", cellpy_file_format="hdf5")    # or say so explicitly
```

This is deprecated and warns since 2.5. That path needs `pip install "cellpy[legacy-files]"`. See
[File formats](../fundamentals/file_formats.md).

## Excel

```python
c.to_excel("my_run.xlsx")
```

One workbook, several sheets:

```text
meta_common          cell metadata, plus cellpy_units and raw_units
meta_test_dependent  per-test metadata
summary              the per-cycle summary
steps                the step table
```

Add the voltage–capacity curves as one sheet per cycle:

```python
c.to_excel("my_run.xlsx", cycles=[1, 2, 5, 10])
```

```text
meta_common  meta_test_dependent  summary  steps  cycle_001  cycle_002  cycle_005  cycle_010
```

| Argument | Meaning |
| --- | --- |
| `filename` | the `.xlsx` file to write. Leave it out and cellpy names it `<timestamp>_cellpy.xlsx` |
| `cycles` | `None` (no curve sheets), `True`, or a list of cycle numbers |
| `raw` | add the raw frame too (default `False`) |
| `steps` | include the step table (default `True`) |
| `nice` | formatting (default `True`) |
| `get_cap_kwargs` | passed to `get_cap` — how the curves are built |
| `to_excel_kwargs` | passed to pandas' `DataFrame.to_excel` |

!!! warning "`to_excel` takes a file name, not a folder"
    `c.to_excel("out_folder")` fails. It is `c.to_csv` that takes a directory.

Excel tops out at 1 048 576 rows per sheet, so with `raw=True` a large raw
frame is split over several sheets (`raw_00`, `raw_01`, ...), with a warning
in the log. Writing millions of rows to Excel is slow; for raw data, use CSV.

## CSV

```python
c.to_csv("out_folder")   # the folder is created if it does not exist
```

Writes several files, named after the file the cell was loaded from:

```text
20160805_test001_45_cc_01_normal.csv   the raw frame
20160805_test001_45_cc_01_steps.csv    the step table
20160805_test001_45_cc_01_stats.csv    the per-cycle summary
```

| Argument | Meaning |
| --- | --- |
| `datadir` | folder to write into, created if missing (current folder if omitted) |
| `sep` | column separator (defaults to the configured `sep`) |
| `raw` | write the raw and step files (default `True`) |
| `summary` | write the summary file (default `True`) |
| `cycles` | also write a voltage–capacity file (default `False`) |
| `method` | how the curves are laid out: `"back-and-forth"`, `"forth"`, `"forth-and-forth"` |
| `shifted`, `shift` | cumulate the shift between cycles, starting at `shift` |
| `last_cycle` | stop after this cycle |

If your locale expects a semicolon separator and a comma decimal mark, set
`sep=";"` here (and check `[reader] sep` in your configuration for the
default).

## Straight to pandas

The per-cell frames *are* pandas DataFrames, so you never have to go through
cellpy's exporters:

```python
c.data.summary.to_csv("summary.csv")
c.data.raw.to_excel("raw.xlsx")
c.data.steps.head()
```

Use `c.schema` for the column names, as in
[the data structure](../fundamentals/data_structure.md).

## Battery Data Format (BDF) — for sharing and archiving

[BDF](https://github.com/battery-data-alliance/battery-data-format) is a
community format for battery cycling data, with spelled-out column names and
units in the header. It is the right choice when the data is leaving your group
— a supplementary file for a paper, or a deposit in a repository.

```python
c.to_bdf("my_run.bdf.csv")
```

```text
Test Time / s,Voltage / V,Current / A,Unix Time / s,Cycle Count / 1,Step Index / 1,
Charging Capacity / Ah,Discharging Capacity / Ah,Charging Energy / Wh,...
```

| Argument | Meaning |
| --- | --- |
| `filename` | output path; a missing suffix becomes `<cell_name>.bdf.<format>` |
| `format` | `"csv"` (default) or `"parquet"` |
| `cycles` / `last_cycle` | export a subset |
| `header_style` | `"preferred"` (BDF spec, `"Test Time / s"`) or `"machine"` (`test_time_second`) |
| `extras` | append raw columns that BDF does not define. The file is then no longer strictly BDF-compliant |
| `bdf_units` | write in units other than the BDF defaults (also breaks strict compliance) |
| `preprocess_fn` | a function applied to the raw frame before export |

cellpy can also *read* BDF files — see
[BatMo BDF files](../examples/08_batmo_bdf.md).

## ampworks — GITT, ICI, HPPC and half-cell fits

[ampworks](https://github.com/NatLabRockies/ampworks) is a Python package from
the National Laboratory of the Rockies with analyses that cellpy mostly does not
have.
`to_ampworks` gives it the data of a loaded cell with the columns, units and
signs it expects. Install it with `pip install ampworks`.

```python
import ampworks as amp
from cellpy.exporters import to_ampworks

# GITT and ICI take one direction at a time
gitt = to_ampworks(c, cycles=5, direction="charge")
params = amp.gitt.extract_params(gitt, radius=1.8e-6)   # SOC, Ds, Eeq

# HPPC has pulses in both directions
hppc = to_ampworks(c, cycles=3)
resistance = amp.hppc.extract_impedance(hppc, tmax=31)

# Half-cell fit of dQ/dV: one curve, without rests
fitter = amp.dqdv.DqdvFitter(
    neg=to_ampworks(graphite, cycles=2, direction="discharge", rests=False),
    pos=to_ampworks(nmc, cycles=2, direction="discharge", rests=False),
    cell=to_ampworks(c, cycles=2, direction="discharge", rests=False),
)
fit = fitter.constrained_fit(fitter.grid_search(11).x)
```

| Argument | Meaning |
| --- | --- |
| `cycles` | cycle number, or several (default: all) |
| `direction` | `"charge"` or `"discharge"`: only that part, with the rests around it, plus the columns `Ah` and `SOC`. It follows the tester's current, also for half-cells: the voltage goes up in a charge |
| `rests` | `False` leaves out the rows without current |
| `zero_below` | currents (in A) below this become 0, which is how ampworks finds rests. Default: 0.1 % of the largest current |

!!! warning "Check these before you trust the numbers"
    - `SOC` runs from 0 to 1 over the part you select. It is only the state of
      charge of the cell if that part is a full charge or discharge.
    - cellpy has its own [GITT analysis](gitt.md), which does not need ampworks.
    - The GITT and ICI diffusivity is for one electrode with one particle
      radius. On a full cell without a reference electrode it mixes both.
    - The fit needs smooth curves. Leave out a constant-voltage step, where
      dV/dQ is 0.

ampworks is at an early stage and its functions still change between versions.
`to_ampworks` is tested by hand with 0.1.1 and with the development version of
December 2026. For pulse resistance alone, `cellpy.utils.dcir.pulse_resistance`
gives the same values without ampworks, also with state of charge and
resistance per area (`soc=True`, `area=True`).

## PyBaMM — run a model on your measurement

[PyBaMM](https://github.com/pybamm-team/PyBaMM) simulates batteries with
physics-based models. It can take four things that a loaded cell has. Install it
with `pip install pybamm`.

| PyBaMM takes | From cellpy | You get |
| --- | --- | --- |
| a current to run the model with | `to_pybamm_drive_cycle(c, cycles)` | array of time (s) and current (A) |
| an experiment, as steps in words | `to_pybamm_steps(c, cycles)`, `to_pybamm_experiment(c, cycles)` | step texts, or a `pybamm.Experiment` |
| data to compare with or fit to | `to_pybamm_data(c, cycles)` | frame with PyBaMM's variable names |
| the open-circuit potential of an electrode | `to_pybamm_ocp(half_cell, cycle, direction, stoichiometry)` | array of stoichiometry and voltage (V) |

!!! warning "The current changes sign"
    PyBaMM counts a discharge current as positive. Most testers, and cellpy,
    count it as negative. Everything these functions return has PyBaMM's sign.

### The same current as the cell got

This is the safest way to compare a model with a measurement. The model gets
the measured current point by point, so nothing has to be read out of the test
protocol.

```python
import pybamm
from cellpy.exporters import to_pybamm_data, to_pybamm_drive_cycle

measured = to_pybamm_data(c, cycles=2)
load = pybamm.step.current(to_pybamm_drive_cycle(c, cycles=2))

sim = pybamm.Simulation(model, parameter_values=params, experiment=pybamm.Experiment([load]))
solution = sim.solve(initial_soc=f"{measured['Voltage [V]'].iloc[0]} V")

simulated = solution["Voltage [V]"](measured["Time [s]"].to_numpy())
error = simulated - measured["Voltage [V]"]
```

`to_pybamm_data` gives `Time [s]` (from 0), `Current [A]`, `Voltage [V]`,
`Discharge capacity [A.h]` (the current integrated over time, as PyBaMM does
it), `Cycle` and `Step`. The model starts at the first measured voltage here,
which is only the state of the cell if it was at rest.

With cycles that are not next to each other, such as `cycles=[2, 5]`, the
parts are joined and the time between them is left out.

### The protocol as an experiment

`to_pybamm_steps` reads the protocol from the data. Each tester step becomes
one line of text that PyBaMM understands, with one tuple for each cycle:

```python
from cellpy.exporters import to_pybamm_steps

steps = to_pybamm_steps(c, cycles=2)
```

```text
[('Charge at 0.0001808 A until 4.2 V',
  'Charge at 0.00007246 A until 4.2 V',
  'Rest for 1800 seconds',
  'Discharge at 0.0001805 A until 3 V',
  'Discharge at 0.00007245 A for 7200 seconds',
  'Rest for 900 seconds')]
```

```python
experiment = pybamm.Experiment(steps, period="30 seconds")
# or in one go
experiment = to_pybamm_experiment(c, cycles=2, period="30 seconds")
```

With an experiment the model runs each step until its own limit, so its steps
do not last as long as the measured ones. Use this to simulate the protocol,
and the drive cycle to compare point by point.

!!! warning "The steps are a reading of the data, not the protocol file"
    cellpy does not have the tester's protocol. It reads each step like this:

    - no current is a rest, constant current is a charge or discharge,
      constant voltage is a hold. A step that is neither is given with its
      average current, and a warning in the log.
    - a step that lasted a whole number of 10 seconds is taken as ended by its
      timer (`for 7200 seconds`). Any other step is taken as ended by a limit:
      the last voltage of a current step, or the last current of a hold.
    - steps with a single point, such as internal resistance readings, are
      left out.

    Look at the steps and correct them where the protocol was something else.
    They are plain text.

### Data to fit parameters to

[PyBOP](https://github.com/pybop-team/PyBOP) fits PyBaMM parameters to data.
Its dataset uses the same names, except for the current:

```python
import pybop

measured = to_pybamm_data(c, cycles=2)
dataset = pybop.Dataset(
    {
        "Time [s]": measured["Time [s]"].to_numpy(),
        "Current function [A]": measured["Current [A]"].to_numpy(),
        "Voltage [V]": measured["Voltage [V]"].to_numpy(),
    }
)
```

### The open-circuit potential of an electrode

PyBaMM takes the open-circuit potential (OCP) of each electrode as a function
of its stoichiometry. A slow charge or discharge of a half-cell is the usual
measurement of it:

```python
from cellpy.exporters import to_pybamm_ocp

ocp = to_pybamm_ocp(graphite, cycle=2, direction="discharge", stoichiometry=(0.01, 0.9))

def graphite_ocp(sto):
    return pybamm.Interpolant(ocp[:, 0], ocp[:, 1], sto, name="graphite_ocp")

params["Negative electrode OCP [V]"] = graphite_ocp
```

| Argument | Meaning |
| --- | --- |
| `cycle` | the cycle to take the curve from |
| `direction` | `"charge"` or `"discharge"`, the direction of the tester's current: the voltage goes up in a charge |
| `stoichiometry` | the stoichiometry at the start and at the end of the curve |
| `points` | number of evenly spaced stoichiometries (default 200). `None` keeps the measured points |

!!! warning "Check these before you trust the numbers"
    - cellpy cannot know the stoichiometry at the two ends of the curve. You
      give them, and they decide the result. In between, stoichiometry is taken
      as linear in the capacity.
    - The curve still has the overpotential of the measurement in it. Use a
      low rate, such as C/20 or slower. The rest voltages from
      [GITT](gitt.md) are closer to equilibrium.
    - Rests in the curve are left out. A constant-voltage step is kept.

`to_pybamm_drive_cycle`, `to_pybamm_experiment` and `to_pybamm_ocp` are tested
with PyBaMM 26.12.1, and the dataset with PyBOP 26.12. The tests that need
PyBaMM are skipped where it is not installed. cellpy does not give PyBaMM any
model parameters other than the OCP: capacity, electrode area and the rest
come from a PyBaMM parameter set.

## A whole batch

### The combined summaries

```python
from cellpy import batch

b = batch.load(name="paper01", project="cool_project")

b.summaries          # every cell's per-cycle summary, stacked
```

!!! warning "Batch frames are polars, not pandas"
    `c.data.summary` on a single cell is a **pandas** DataFrame, but
    `b.summaries`, `b.journal.pages` and `b.tests` are **polars** DataFrames.
    They look similar and behave differently — `.to_csv()` does not exist on a
    polars frame.

    ```python
    b.summaries.write_csv("summaries.csv")           # polars
    b.summaries.to_pandas().to_excel("summaries.xlsx")   # via pandas
    ```

    `write_excel()` exists on polars too, but needs `pip install xlsxwriter`.
    Going through `to_pandas()` uses the openpyxl that cellpy already has.

### A shareable bundle

```python
journal = b.export_project("bundle")
```

Writes one `<label>.cellpy` per cell into `bundle/`, rewrites the journal so it
points at those files, and saves the journal JSON. A colleague can then
`batch.load(...)` the journal without access to your raw files or your database.

Every cell has to be loaded first — `export_project` raises `ValueError` and
names the unloaded cells otherwise. It does **not** copy the raw files.

To write only the journal:

```python
b.save()                   # cellpy_batch_<name>.json
b.export_journal(path)     # the same thing, to a chosen path
```

## What survives which format

| | frames | metadata | units | step table | reopens in cellpy |
| --- | --- | --- | --- | --- | --- |
| `.cellpy` | ✅ | ✅ | ✅ | ✅ | ✅ |
| Excel | summary + steps (+ raw, curves) | ✅ (own sheets) | ✅ (own sheet) | ✅ | ❌ |
| CSV | ✅ | ❌ | ❌ | ✅ | ❌ |
| BDF | raw only | header only | ✅ (in headers) | ❌ | ✅ (as raw) |

Keep the `.cellpy` file as your working copy and treat the rest as output. If
you only ever export CSV, you will be re-reading raw tester files — and
re-entering masses — forever.

## See also

- [File formats](../fundamentals/file_formats.md) — what a cellpy file contains
- [Plot one cell](plotting.md#saving-a-figure) — saving figures
- [Set up the cellpy database](batch_database.md) — where batch cells come from
- [Command line](../reference/cli.md#cellpy-convert) — `cellpy convert` for old
  files
