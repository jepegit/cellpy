# Understand the step table

Before cellpy can tell you a charge capacity, it has to decide which parts of
the run *were* a charge. That decision lives in the **step table**, and every
per-cycle number is built on top of it.

Most of the time it is right and you never think about it. When a capacity
looks wrong and the mass is fine, this is the next place to look.

```python
c.data.steps          # one row per step, 64 columns
c.data.steps[c.schema.steps.step_type].value_counts()
```

```text
ir             33
ocvrlx_down    18
discharge      18
ocvrlx_up      17
charge         17
```

## What a row is

One row per (cycle, step, sub-step). The identity columns are:

| Column | Meaning |
| --- | --- |
| `cycle_num` | cycle number |
| `step_num` | the tester's step number within the cycle |
| `sub_step_num` | sub-step: 2 for the constant-voltage part of a [split CCCV step](#cccv-charges-reported-as-one-step) |
| `step_type` | what cellpy decided this step is |
| `c_rate` | C-rate estimate for the step |

Everything else is a statistic, named `<quantity>_<stat>`:

```text
current_mean   current_std   current_min   current_max   current_first   current_last
potential_mean potential_std potential_min potential_max potential_first potential_last
charge_capacity_mean  …  charge_capacity_delta
step_time_mean …
```

`_delta` (last − first) is the one the classifier leans on.

## The step types

| `step_type` | Meaning |
| --- | --- |
| `charge` | current positive, charge capacity increasing |
| `discharge` | current negative, discharge capacity increasing |
| `cv_charge` | constant-voltage part of a charge |
| `cv_discharge` | constant-voltage part of a discharge |
| `ocvrlx_up` | open-circuit relaxation, potential rising |
| `ocvrlx_down` | open-circuit relaxation, potential falling |
| `rest` | no current, potential stable |
| `ir` | nothing changed at all — an internal-resistance point |
| `eis` | more than half of the rows are impedance points (see [EIS](eis.md)); set by cellpy after the other rules |
| `""` (empty) | **uncategorized** — no rule matched |

The schema also defines `taper_charge`, `taper_discharge`, `charge_cv`,
`discharge_cv` and `not_known`. The built-in classifier never emits those; they
only appear if you supply them yourself, or in data written by an older cellpy.

!!! note "Uncategorized is `\"\"`, not `\"not_known\"`"
    A step that matched no rule gets the empty string. Filter for it with
    `c.data.steps[c.schema.steps.step_type] == ""`.

## How cellpy decides

Each step is classified from its own aggregates, against thresholds in
`c.raw_limits`. In order — **later rules win**:

| Condition | Label |
| --- | --- |
| no current, potential stable | `rest` |
| no current, potential rose | `ocvrlx_up` |
| no current, potential fell | `ocvrlx_down` |
| discharge capacity changed, current negative | `discharge` |
| charge capacity changed, current positive | `charge` |
| potential stable, current negative and falling | `cv_discharge` |
| potential stable, current positive and falling | `cv_charge` |
| nothing changed at all | `ir` |

"No current", "stable" and "changed" are all threshold questions, because no
instrument reads exactly zero:

```python
print(dict(c.raw_limits))
```

```text
{'current_hard': 1e-13, 'current_soft': 1e-05,
 'stable_current_hard': 2.0, 'stable_current_soft': 4.0,
 'stable_voltage_hard': 2.0, 'stable_voltage_soft': 4.0,
 'stable_charge_hard': 0.001, 'stable_charge_soft': 5.0,
 'ir_change': 1e-05}
```

The limits come from the instrument (these are the Arbin ones; PEC has
`current_hard` 0.1, for example). They are saved with the cell, so a reopened
cell is classified with the same limits. Limits you set yourself
(`c.raw_limits = {**c.raw_limits, "current_hard": 1e-9}`) are saved too, and
`c.update()` keeps them. Files saved by cellpy 2.4.0 or
earlier lack the limits. For a `.cellpy` file, cellpy looks them up from the stored
instrument name. An HDF5 (`.h5`) file does not store that name, so call
`c.set_instrument("pec_csv")` (or whichever instrument it was) before you
remake the step table.

| Limit | Used for |
| --- | --- |
| `current_hard` | below this, the current counts as zero |
| `stable_voltage_hard` | potential change smaller than this counts as stable |
| `stable_current_soft` | current drop larger than this counts as falling (CV) |
| `stable_charge_hard` | capacity change larger than this counts as real |

## Looking at what it decided

The quickest check is visual — raw traces with the step labels drawn on:

```python
from cellpy.plotting import cycle_info_plot

cycle_info_plot(c, cycle=3)
```

<figure markdown>
  ![cycle_info_plot for cycle 3: step numbers and step types drawn over the voltage and current traces](figures/cycle_info_plot.png){ loading=lazy }
  <figcaption>Cycle 3 of the example data: a discharge (step 3), an OCV relaxation (5), a charge (6) and another relaxation (8). Steps 4 and 7 are short IR pulses. Each label shows the changes cellpy used to decide the type.</figcaption>
</figure>

Or count them, and look at the ones that fell through:

```python
sc = c.schema.steps
steps = c.data.steps

print(steps[sc.step_type].value_counts())
steps[steps[sc.step_type] == ""]        # uncategorized
```

To pull out one kind of step:

```python
discharges = c.data.steps.query(f"{c.schema.steps.step_type}=='discharge'")
```

## Fixing a misclassification

Three tools, in increasing order of bluntness.

### 1. Nudge the thresholds

If a whole class of steps is wrong — a low-current cell whose CV tails read as
rests, say — the thresholds are the honest fix:

```python
c.make_step_table(override_raw_limits={"current_hard": 1e-9})
c.make_summary()          # the summary is built on the step table
```

Only the limits you name are overridden; the rest keep their values. Note that
`0` is respected as an override rather than falling back to the default.

### 2. Override individual step numbers

If the tester's step 5 is always a rest but cellpy reads it as a relaxation:

```python
c.make_step_table(override_step_types={5: "rest"})
c.make_summary()
```

The key is the **step number**, and it applies in every cycle.

### 3. Declare the whole schedule

If you know the schedule, you can hand cellpy the answer and skip the
classifier entirely:

```python
import pandas as pd

spec = pd.DataFrame({
    "step": [1, 2, 3],
    "type": ["charge", "rest", "discharge"],
})

c.make_step_table(step_specifications=spec, short=True)
```

!!! warning "Specifications replace the classifier — they do not extend it"
    Any step you do not list ends up **uncategorized** (`""`), not classified
    by the usual rules. On a cell whose steps run 1–8, a three-row
    specification leaves the other five blank, and the summary that follows
    will be missing capacities. List every step you have.

    `short=True` matches by step number alone. Leave it out to match on
    `(cycle, step)` pairs, and add a `cycle` column.

    An optional `info` column is carried through to the step table as free text.

### Always rebuild the summary

`make_step_table` does not touch `c.data.summary`. After any of the three:

```python
c.make_step_table(...)
c.make_summary()
```

## CCCV charges reported as one step

Some testers report constant current followed by constant voltage (CCCV) as one
step. The step table then has one row for both parts. With `cccv_split` cellpy
finds where the constant-voltage part starts and gives it a row of its own:

```python
c = cellpy.get("cell.ndax", instrument="neware_nda", cccv_split=True)
c.data.steps[["cycle_num", "step_num", "sub_step_num", "step_type"]]
c.data.summary["cv_share"]
```

| `step_num` | `sub_step_num` | `step_type` |
| --- | --- | --- |
| 5 | 1 | `charge` |
| 5 | 2 | `cv_charge` |

- `cccv_split=True` looks at every step. `cccv_split=[5, 9]` looks only at those
  step numbers. Steps without a constant-voltage part keep their single row, and
  discharges are split in the same way.
- The raw data, the capacities in the summary and the curves from `get_cap` do
  not change. `charge_c_rate` in the summary does: it is now the C-rate of the
  constant-current part, and no longer an average over both parts.
- The summary gets `cv_share`, the percentage of the charge capacity that comes
  from constant voltage. `c.make_summary(exclude_step_types=["cv_"])` leaves the
  constant-voltage part out of the capacities.
- The choice is saved in the `.cellpy` file and used again by `c.update()`,
  `c.append_raw()` and `c.make_step_table()`. An HDF5 (`.h5`) file does not store
  it. To change it on a loaded cell:

```python
c.make_step_table(cccv_split=True)      # or False
c.make_summary()
```

For a batch, use `batch.load(name=..., project=..., cccv_split=True)`.
`cccv_split` cannot be combined with `chunk_rows`, and a big PEC file is read
whole when you ask for it.

If the tester already has separate steps for the two parts, no split is needed.
`c.make_summary(calculate_cv_share=True)` adds `cv_share` to the summary.

!!! note "`cv_share` is slightly low when rows are far apart"
    The capacity between the last constant-current row and the first
    constant-voltage row is not counted. `cv_share` is also only as good as the
    capacity counter: if cellpy warns that the counters restart inside a cycle,
    do not trust it for that cycle.

## Cells that start with a discharge

Commercial and other full cells are often started with a discharge. The
tester then counts the half-cycles in the wrong pairs. Cycle 1 might be
discharge-charge-discharge, or every cycle might be discharge-charge. Both
pair each discharge with the wrong charge in the coulombic efficiency and in
the extracted curves. `cycle_opening` renumbers the cycles so that each one
opens with the direction you give:

```python
c = cellpy.get("commercial_cell.res", cycle_mode="full_cell", cycle_opening="charge")
```

| Tester counts | `cycle_opening="charge"` gives |
| --- | --- |
| `[D C D] [C D] [C D]` | `[D] [C D] [C D] [C D]` |
| `[D C] [D C] [D C]` | `[D] [C D] [C D] [C]` |
| `[D] [C D] [C D]` | unchanged |

- A leading discharge stays cycle 1 on its own. Its coulombic efficiency is
  `inf` under the full-cell convention (no charge in that cycle).
- Rest, IR and OCV steps stay in the cycle they occur in. A test with no
  charge or discharge steps at all ends up as one cycle.
- The cycle numbers and the cycle-cumulative capacity / energy columns in
  `raw` are rewritten. The step table and summary are rebuilt from them.
- `"discharge"` does the mirror image (for example an anode half-cell started
  with a charge).
- The default, `None`, keeps the tester's counter. `cycle_mode` still only
  sets the coulombic-efficiency convention, so set both for a full cell.

The setting is stored in the `.cellpy` file. It is kept by `c.update()`,
which then always does a full reload, and by `c.append_raw(...)`, which then
rebuilds the step table and summary from the whole raw. On a loaded cell, set
it and rebuild:

```python
c.cycle_opening = "charge"
c.make_step_table()
c.make_summary()
```

`cellpy.get("cell.cellpy", cycle_opening="charge")` does that for you. It
needs the raw rows, so it does not work with `load_raw=False`. To go back to
the tester's numbering, reload from the raw file. Not supported: `usteps=True`,
the legacy (`native_schema=False`) cell, and the streaming continuation /
`chunk_rows` builds in `cellpy.readers.streaming` (including
`cellpy.get(..., chunk_rows=)`). Those raise `ValueError`.
For a batch, `batch.load(name=..., project=..., cycle_opening="charge")` (or
`b.update(cycle_opening="charge")`) passes it to every cell.

## Repeated steps in one cycle — GITT

A GITT cycle has the same tester step number many times over. By default cellpy
collapses them; `usteps=True` keeps them apart and adds a `ustep` column:

```python
c.make_step_table(usteps=True)
c.data.steps["ustep"]
```

See the [GITT tutorial](../examples/05_GITT.md) for the full workflow.

## Other `make_step_table` options

| Argument | Effect |
| --- | --- |
| `add_c_rate` | include the `c_rate` estimate (default `True`) |
| `sort_rows` | sort the resulting rows (default `True`) |
| `from_data_point` | start from this raw data point |
| `nom_cap_specifics` | `"gravimetric"` / `"areal"` / `"absolute"` for the C-rate basis |
| `profiling` | print timings |

## Internal resistance from the neighbouring rest

The tester's own resistance, when the file has one, is copied to the summary
as `ir_charge` / `ir_discharge` by `find_ir` (on for a normal `cellpy.get`).
A separate estimate uses only the step table: the potential and current at
the two points where a charge or discharge meets a rest.

```python
c.add_step_ir()
# or, while rebuilding the summary:
c.make_summary(calculate_ir=True)
```

`ir_start` and `ir_end` are ohms, `(V_after - V_before) / (I_after - I_before)`.
The step table keeps the tester's raw units (mA for Neware and Bio-Logic, mV
and mA for Maccor), so cellpy converts the potential change to volts and the
current change to amperes with `c.data.raw_units` first. The result is ohms for
every loader. Up to 2.2.2 the division used the raw units directly, so loaders
that record current in mA gave values 1000 times too small (#1289).
`relaxation_potential_*` and `open_circuit_potential_*` stay in the step
table's raw voltage unit. The neighbour has to be the
immediately previous or next step and one of `rest`, `ocvrlx_up`, or
`ocvrlx_down`. An `ir` pulse between them leaves that side empty. CV and
taper steps count with the charge or discharge they belong to, so the start
of a CCCV charge stays on the constant-current step and the end is the step
that actually meets the rest. The summary takes `ir_start_*` from the first
finite jump of that family in the cycle, and `ir_end_*` plus the following
rest's first potential (`relaxation_potential_*`) and last potential
(`open_circuit_potential_*`) from the last finite jump. A summary `test_id`
is used only when it matches the step table's grouping key. A normal
`make_summary()` does not add any of these. Rebuilding the step table drops
them; call `add_step_ir()` again. `update()` and `append_raw()` keep them and
recompute them with the new rows.

## Pulse resistance (DCIR) at fixed times

`add_step_ir` only sees each step's first and last point. For a rest-then-pulse
check-up, `pulse_resistance` reads the raw rows and gives one row per pulse
(#1292):

```python
from cellpy.utils.dcir import pulse_resistance

table = pulse_resistance(c, times=(10.0, 30.0), min_rest=60.0, max_pulse=60.0)
table[["cycle_num", "step_num", "r_first", "r_10s", "r_30s", "censored_30s", "r_end"]]
```

A pulse is a charge or discharge step (CV and taper labels included) at most
`max_pulse` seconds long, right after rest steps (`rest`, `ocvrlx_*`, or `ir`
with zero current) that add up to at least `min_rest` seconds. Adjacent rests
are merged. `max_pulse=None` accepts any length, so an ordinary discharge after
a long rest counts too.

Every resistance is `(V - v_rest_end) / i_pulse` in ohms, from the last rest
voltage, with both signed, so normal charge and discharge pulses are positive.
`i_pulse` is the median current of the constant-current part. `r_first` is the
first record of the step, `r_<t>s` the record nearest to t seconds in (within
half a logging interval), and `r_end` the last record. `censored_<t>s` is True,
and `r_<t>s` is NaN, when the pulse ended before t or its current fell below
`cv_fraction` (0.9) of its peak before t. A pulse cut by a voltage limit is
flagged, not reported from its last point.

Some testers log the first record already under current, or repeat it (Neware
does both), so `r_first` can be the value one logging interval in. Step
durations come from `step_time_last - step_time_first`; `step_time_delta` is a
percentage.

### HPPC: state of charge and resistance per area

An HPPC test (hybrid pulse power characterization) repeats short pulses at
several states of charge. Ask for the state of charge at each pulse with `soc`
and for the resistance per electrode area with `area`:

```python
table = pulse_resistance(c, cycles=[3], times=(5.0, 10.0), min_rest=30, soc=True, area=True)
table.plot.scatter("soc", "r_10s_areal")
```

HPPC tests often have only 40 s of rest between the discharge and the charge
pulse. Set `min_rest` below that, or the charge pulses are left out.

| Argument | What it does |
|---|---|
| `soc=True` | adds `soc`, the state of charge in percent at the end of the rest before the pulse |
| `capacity` | capacity in Ah between 0 and 100 %. Default: the range of the selected data |
| `soc_start` | state of charge in percent where the selected data start. Default: the highest point of the selected data is 100 % |
| `area` | adds `r_first_areal`, `r_<t>s_areal` and `r_end_areal` in Ω cm². `True` uses `c.active_electrode_area`; a number is the area in cm² |

The state of charge is counted from the tester's capacity counters, per test,
from the first to the last of the selected `cycles`. With the defaults the
selection must take the cell all the way between full and empty, otherwise the
values are wrong. For a test that stops earlier, give `capacity`, and
`soc_start` if it does not start full. Select only the HPPC cycles, because
small charge losses add up over many cycles.

`area=True` warns when the cell has the placeholder area of 1.0 cm².

## See also

- [Summary columns](../reference/summary_columns.md) — what the step table
  feeds into
- [The data structure](../fundamentals/data_structure.md) — all three frames
- [Plot one cell](plotting.md) — `cycle_info_plot` and the rest
- [GITT](../examples/05_GITT.md) — the main user of `usteps`
