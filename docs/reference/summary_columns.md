# Summary columns explained

`c.data.summary` has one row per cycle and — for a plain load from any tester
with no extra options — **58 columns**. This page says what each one means, how it is
computed, and which units it is in.

```python
print(len(c.data.summary.columns))   # 58
```

For the raw and step frames, see
[the data structure](../fundamentals/data_structure.md).

---

## Read this first: the base column is not in your units

Every capacity-like quantity appears in four forms:

| Column | Normalised by | Units |
| --- | --- | --- |
| `charge_capacity` | nothing | **the tester's units** (`c.data.raw_units`) |
| `charge_capacity_absolute` | nothing | your units (`c.cellpy_units`) |
| `charge_capacity_gravimetric` | active mass | your units, per `specific_gravimetric` |
| `charge_capacity_areal` | electrode area | your units, per `specific_areal` |

The three postfixed columns are the base column multiplied by a conversion
factor that includes the raw → cellpy unit change. The **base column does
not** get that conversion.

For example, with an Arbin `.res` file, which records charge in Ah, and the
default cellpy unit of mAh:

```python
c.data.summary["charge_capacity"]            # 0.00163   <- Ah, the tester's unit
c.data.summary["charge_capacity_absolute"]   # 1.63      <- mAh
c.data.summary["charge_capacity_gravimetric"]# 2308.8    <- mAh/g
```

!!! warning "Use `_absolute`, not the bare name, when you want mAh"
    `charge_capacity` and `charge_capacity_absolute` differ by exactly the
    raw → cellpy unit factor. They happen to be equal only when your tester
    already wrote the unit cellpy is configured for. Reaching for the bare name
    and assuming mAh is the easiest way to be off by a factor of 1000.

Check the factor for your cell:

```python
print(c.data.raw_units.charge, "->", c.cellpy_units.charge)
print(c.get_converter_to_specific(mode="absolute"))     # e.g. 1000.0
```

The columns that come in all four forms are:

`charge_capacity`, `discharge_capacity`, `charge_capacity_loss`,
`discharge_capacity_loss`, `coulombic_difference`,
`test_cumulated_charge_capacity`, `test_cumulated_discharge_capacity`,
`test_cumulated_charge_capacity_loss`,
`test_cumulated_discharge_capacity_loss`,
`test_cumulated_coulombic_difference`.

More on the unit machinery: [Units, mass, area and C-rates](../guides/units.md).

---

## Identity

| Column | Meaning |
| --- | --- |
| `cycle_num` | cycle number |
| `test_id` | which test this cycle belongs to (0 for a single, unmerged run) |
| `datapoint_num_last` | index of the last raw point in the cycle |
| `last_test_time` | test time at the end of the cycle |

`test_id` matters for campaign merges: every cumulated column below is
accumulated **within** a test, so a merged object never carries capacity from
one test into the next.

## Capacities

| Column | Meaning |
| --- | --- |
| `charge_capacity` | capacity delivered on charge in this cycle |
| `discharge_capacity` | capacity delivered on discharge in this cycle |
| `test_cumulated_charge_capacity` | running sum of `charge_capacity` |
| `test_cumulated_discharge_capacity` | running sum of `discharge_capacity` |

Each cycle's capacity starts at zero: cellpy rebases the tester's cumulative
column per cycle on load. A tester that forgot a reset used to look like
doubled capacity in cellpy 1.x; you get a `UserWarning` when this rebasing
actually changed values.

## Efficiency and losses

`coulombic_efficiency` and `coulombic_difference` are referenced to the
**first** step of the cycle, so they depend on `cycle_mode`:

| `cycle_mode` | `coulombic_efficiency` | `coulombic_difference` |
| --- | --- | --- |
| `anode` (half cell — starts on discharge) | `100 · charge / discharge` | `discharge − charge` |
| `full_cell` / `cathode` / `normal` | `100 · discharge / charge` | `charge − discharge` |

Get this wrong and your CE is upside down. See
[Troubleshooting](../troubleshooting.md#charge-and-discharge-look-swapped-and-the-coulombic-efficiency-is-upside-down).

| Column | Computed as |
| --- | --- |
| `coulombic_efficiency` | above; a percentage |
| `coulombic_difference` | above |
| `charge_capacity_loss` | `charge_capacity[n−1] − charge_capacity[n]` |
| `discharge_capacity_loss` | `discharge_capacity[n−1] − discharge_capacity[n]` |
| `test_cumulated_coulombic_difference` | running sum of `coulombic_difference` |
| `test_cumulated_charge_capacity_loss` | running sum of `charge_capacity_loss` |
| `test_cumulated_discharge_capacity_loss` | running sum of `discharge_capacity_loss` |
| `cumulated_coulombic_efficiency` | running sum of `coulombic_efficiency` |

The loss columns are per-direction and do **not** depend on `cycle_mode`. The
first cycle's loss is `NaN` — there is no previous cycle.

## Shifted capacities

| Column | Computed as |
| --- | --- |
| `shifted_charge_capacity` | cumulative sum of `charge_capacity − discharge_capacity` |
| `shifted_discharge_capacity` | `shifted_charge_capacity + charge_capacity` |

These offset each cycle's curve by the irreversible capacity accumulated so
far, so that a stack of voltage curves lines up the way the electrode actually
drifted. Handy for silicon and other high-loss electrodes.

## SOC and Ah balance (opt-in)

Not filled by a plain `make_summary()`. Call `c.add_soc()` afterwards:

```python
c.add_soc()  # reference="nominal", anchor="first_full_state"
c.data.summary[["cycle_num", "soc_start", "soc_end", "ah_balance_end"]]
```

| Column | Meaning |
| --- | --- |
| `soc_start` / `soc_end` | Unclamped coulomb-SOC in **percent** at the start / end of the cycle |
| `ah_balance_start` / `ah_balance_end` | Running Ah balance (always **Ah**) |
| `ah_balance_max` / `ah_balance_min` | Intra-cycle extrema from a discharge-then-charge walk of the cycle capacities |

`ΔAh = charge_capacity − discharge_capacity` per cycle, divided by absolute
nominal capacity (`nom_cap_abs`). By default the sum resets at each `test_id`
(a campaign merge); rows with a missing `test_id` are their own window. `c.add_soc(carry_across_tests=True)` keeps one Ah window
in summary row order and applies the anchor once, so a later capacity check
does not snap the balance back to empty. A number passed as `anchor=` is the
starting Ah of that window (the whole cell when carrying, each test when not).
That number is the manual override for a known starting state of charge. A
cell loaded on its own can take the previous cell's last `ah_balance_end`.
Continuation of one test (`cellpy.get([f1, f2])`) is already one `test_id`,
so the flag does not change it. Raw capacity columns are unchanged.

Default anchor `first_full_state`: after the first deep discharge ≈ nominal,
set balance to empty (0 Ah) at that mid-cycle point, then continue. Values
are unclamped (can be &lt;0 or &gt;100). Half-cell / anode `cycle_mode` sign
flip is not applied in this MVP. Column name strings live in
`cellpy.utils.soc` for now (not yet on `HeadersSummary` / cellpy-core
`CycleCols`).

### Re-anchoring (opt-in)

Over a long carried campaign the coulomb count drifts (coulombic efficiency
below 1, self-discharge between files, tester bias). `reanchor=` resets the
balance at more than one point; the default `reanchor=None` anchors once.

```python
c.add_soc(
    nom_cap="64.0 Ah",
    nom_cap_specifics="absolute",
    carry_across_tests=True,
    reanchor="deep_discharge",          # or "full_charge", pairs, an RPT
    reanchor_reference="previous",      # fade-aware threshold
)
```

| `reanchor=` | Resets at |
| --- | --- |
| `"deep_discharge"` | every cycle whose discharge ≥ `reanchor_fraction` (0.85) × reference: empty after the discharge block |
| `"full_charge"` | every cycle whose charge passes the same test: full (nominal) after the charge block |
| `[(test_id, cycle), ...]` | those cycles only; `(None, cycle)` when the summary has no `test_id` |
| `ReferencePerformanceTest`, `"rpt"`, `"rpt:<name>"` | the last `capacity` cycle of each RPT block (`find_rpt_blocks`); `reanchor_rpt_role=` picks another role |

Bare cycle numbers are refused: a campaign merged with
`renumber_cycles=False` repeats them across tests. Knobs:
`reanchor_state` (`"empty"` / `"full"`), `reanchor_fraction`,
`reanchor_reference` (`"nominal"`, `"previous"`, `"rolling"` with
`reanchor_window`; the fade-aware ones use nominal only for the first
detection, so a faded cell keeps re-anchoring) and `reanchor_min_gap`
(minimum rows between two detected anchors). If the ageing cycles are full
depth, every cycle re-anchors; use `reanchor_min_gap`, pairs or an RPT
instead. Placement inside the cycle follows `cycle_order`.

Each re-anchor writes `ah_balance_reanchor_offset` (Ah): what the running
count read at the anchor point minus the target, positive when the count ran
high. It is NaN on other rows, and at an anchor with no earlier absolute
scale (the first `first_full_state` anchor itself). The new offset applies
from the anchor row's start, so `ah_balance_start` there is the previous
`ah_balance_end` minus the offset; plot the column to see the drift per
stretch. The settings are stored in the cell meta and reused by
`refresh_after("nominal_capacity")`, which also re-matches an RPT recipe on
the new step `c_rate`. RPT matching and the SoC scale share the cell's
nominal capacity, so set it on the cell rather than through `nom_cap=`.

## RIC — relative irreversible capacity

Three cumulative ageing indicators, each a running sum over cycles
(`cc` = charge capacity, `dc` = discharge capacity):

| Column | Computed as |
| --- | --- |
| `cumulated_ric` | Σ `(cc[n−1] − dc[n]) / dc[n−1]` |
| `cumulated_ric_sei` | Σ `(cc[n] − dc[n−1]) / dc[n−1]` |
| `cumulated_ric_disconnect` | Σ `(dc[n−1] − dc[n]) / dc[n−1]` |

The split is diagnostic: `_sei` tracks loss consistent with continued
surface-film growth, `_disconnect` tracks loss consistent with material losing
electrical contact, and `cumulated_ric` is the overall figure. They are ratios,
so they carry no unit and get no specific variants.

The first cycle is `NaN` in all three.

## Rate and throughput

| Column | Meaning |
| --- | --- |
| `charge_c_rate` | mean charge current expressed as a C-rate |
| `discharge_c_rate` | mean discharge current expressed as a C-rate |
| `test_cumulated_capacity_throughput` | total charge passed, both directions |
| `equivalent_full_cycles` | `test_cumulated_capacity_throughput / (2 · nominal capacity)` |
| `normalized_cycle_index` | `test_cumulated_charge_capacity / nominal capacity` |

All five need a **nominal capacity** to mean anything:

```python
c = cellpy.get("my_cell.res", mass=0.704, nominal_capacity="3579 mAh/g")
```

Without one, `nom_cap` defaults to 1.0 and these columns come out with
plausible-looking but meaningless values — they are not `NaN`, so nothing warns
you. `equivalent_full_cycles` counts a full charge *and* discharge as one
cycle, which is why the denominator has the factor 2.

## End-of-cycle potentials

| Column | Meaning |
| --- | --- |
| `potential_end_charge` | potential at the end of the charge step |
| `potential_end_discharge` | potential at the end of the discharge step |

Useful as a cheap health check: a drifting end-of-discharge potential often
shows up before capacity fade does.

## Energy and mean voltages (opt-in)

`c.add_energy_columns()`, or `make_summary(calculate_energy=True)` /
`cellpy.get(..., summary_kwargs={"calculate_energy": True})`, adds (#1291):

| Column | Meaning | Unit |
| --- | --- | --- |
| `charge_energy` / `discharge_energy` | energy of the cycle in that direction, at the same row as `charge_capacity` and with the same `exclude_step_types` correction | raw energy unit (`c.data.raw_units["energy"]`) |
| `potential_charge_mean_cw` / `potential_discharge_mean_cw` | capacity-weighted mean voltage E / Q = ∫V dQ / ∫dQ of that direction; CC and CV both count | V |
| `energy_efficiency` | 100 · E_discharge / E_charge | % |
| `voltage_efficiency` | 100 · V_discharge,cw / V_charge,cw | % |
| `potential_hysteresis_cw` | V_charge,cw − V_discharge,cw | V |

The efficiencies are discharge over charge for every `cycle_mode`, so they stay
below 100 % for an ordinary full cell. `coulombic_efficiency` flips with
`cycle_mode`, so `energy_efficiency = coulombic_efficiency · voltage_efficiency /
100` holds only where `coulombic_efficiency` is discharge over charge too. A
direction with no charge or energy gives `NaN` (not `inf`).

The energies come from the tester's cumulative energy counters when the raw
frame has both. Otherwise cellpy integrates Q and E from the raw rows
(trapezoid rule, positive current is charge), and a cycle with a logging gap
longer than 300 s under current is `NaN`, with a warning. The log says which
source was used.

`steps.potential_mean` is a plain mean of the logged rows, not E / Q. It
differs whenever the current or the logging interval changes inside a step.

## After `update()` and `append_raw()`

The SOC and energy columns, like those of `add_step_ir()`, are made again when
`c.update()` or `c.append_raw()` adds raw rows, with the options you gave
(#1433). A plain `make_summary()` removes them. Two limits:

- The options are not stored in the `.cellpy` file. A reopened cell gets the
  default options, with a warning; call the method again if you used others.
- `exclude_step_types` is not kept. The refreshed capacities and energies
  include every step, with a warning if the summary has energy columns.

`append_to_cellpy_file` drops the energy columns, with a warning, because it
holds only some of the raw rows in memory.

## Columns you may not see

The schema declares more than the summary engine currently fills in. These are
in `c.schema.summary` but are **not** in a default summary frame:

- per-direction current / potential / power statistics
  (`current_charge_mean`, `potential_discharge_max`, …)
- `cv_share` (percent of the charge capacity from constant voltage), unless you
  load with `cccv_split=True` or call `c.make_summary(calculate_cv_share=True)` (#312)
- `cv_charge_capacity`, `cc_charge_capacity`
- `charge_energy`, `discharge_energy`, `energy_efficiency`, `voltage_efficiency`,
  `potential_*_mean_cw` and `potential_hysteresis_cw`, unless you opt in with
  `c.add_energy_columns()` or `make_summary(calculate_energy=True)` (#1291)
- `ir_charge` / `ir_discharge` unless `find_ir=True` (the tester's own resistance)
- `ir_start_charge` / `ir_end_charge` / `ir_start_discharge` / `ir_end_discharge`
  (ohms, whatever the loader's raw units),
  and `relaxation_potential_*` / `open_circuit_potential_*`, unless you opt in
  with `c.add_step_ir()` or `make_summary(calculate_ir=True)` (#313)
- cell-temperature statistics

Always check before you index:

```python
"cv_share" in c.data.summary.columns    # False, for a plain load
```

The CV/non-CV split is available through the plotting families
(`summary_plot(c, y="capacities_gravimetric_split_constant_voltage")`), which
compute it on the way to the figure.

## Listing what you actually have

```python
for name in c.data.summary.columns:
    print(name)
```

and, for the schema-resolved names your code should use:

```python
[a for a in dir(c.schema.summary) if not a.startswith("_")]
```

## See also

- [Units, mass, area and C-rates](../guides/units.md) — the unit and
  normalisation machinery
- [The data structure](../fundamentals/data_structure.md) — the raw and step
  frames
- [Understand the step table](../guides/step_table.md) — where these
  numbers come from
- [Legacy header map](../other/header_migration_map.md) — the 1.x names
- [Troubleshooting](../troubleshooting.md) — when a number looks wrong
