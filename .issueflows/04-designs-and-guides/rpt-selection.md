# RPT selection (#888)

**Context.** A commercial-cell lifetime test inserts reference performance
tests (RPTs) between aging blocks. One RPT is either a single slow cycle or
a block of neighbouring cycles. The same recipe reads capacity, internal
resistance, and any other summary column the lab names. Recipes differ by
lab and change over time.

GitHub: [jepegit/cellpy#888](https://github.com/jepegit/cellpy/issues/888).
Jan's comment on 2026-12-04: the issue sketch's `rpg` is a typo. The name
is **RPT**.

`checkup_readings` stays as it is: one capacity, from the **last** matching
cycle, tolerance 0.05 C. RPT is the lifetime series. Do not mix the two.

## Decisions (Jan, 2026-12-06)

1. **Back-to-back checkups merge.** With the default `max_gap=0`, two RPT
   events that have no non-matching cycle between them are one block. The
   value for each role is the last matching cycle in that block (the same
   "last wins" rule as `checkup_readings`, per block rather than per cell).
   `isolate_cycles=True` splits a one-role recipe into one block per cycle.
   It is not the default, and it is rejected when the recipe has more than
   one role.
2. **Builtin setpoints are `c20_25c`.** Absolute 0.05 C ± 0.01 and 25 °C
   ± 1. Taken from Volta's slow-cycle filter with the signed discharge
   target removed. Not applied unless the caller asks (`rpt="c20_25c"` or
   `rpt="default"`).
3. **Rest / OCV cycles stay out of v1.** No `step_types` predicate. Capacity
   and `ir_discharge` / `ir_charge` are read from the matched charge or
   discharge cycle. A later predicate can select a rest cycle if its own
   summary row holds a number the slow cycle does not.

## Absolute C-rate

Rates on a recipe are absolute C, the same sign as the columns the matcher
reads. A negative discharge rate matches nothing. Do not store Volta's
`current_dch_u_C = -0.05`.

| Source | Sign |
| --- | --- |
| Step `c_rate` | Absolute. `abs(current_mean / nom_cap_abs)`, 5 decimal places. |
| Summary `charge_c_rate`, `discharge_c_rate` | Absolute value of the **first** step of that type. |
| Rate tokens (`c20`, `3c4`) | Absolute. Same grammar as BatBase `runs.rate_token`. |

A string rate is a token (`c20` → 0.05) and is stored as that token. A
number is an absolute C-rate, must be finite and **> 0**, and is stored as
a float. Zero and negative rates raise `ValueError`.

Rate selection uses the step table (peak, single-regime) via
`match_rate_cycles`, one direction at a time. Both directions set means
the intersection. Do not route it through `filter_summary`'s rate window:
that window uses the first-step summary rate and one shared band, so an
HPPC cycle can look slow. An HPPC cycle whose peak is ~0.75 C does **not**
match `c20`.

`rate_match` hardcodes `cycle_num`, `step_type`, and `c_rate`. RPT calls it
and inherits that. A schema-aware rewrite of `rate_match` is out of scope.

## Document (schema 1)

JSON is the BatBase contract. TOML is the same dict for `cellpy.toml`.
`to_dict()` emits JSON-safe lists and omits null role fields. `temperature`
is always present, including null, because the recipe default is 25 °C and
omitting null would turn "do not filter on temperature" into that default.
TOML has no null, so `to_toml()` refuses a null temperature; use JSON.
Saving that recipe in `[rpt].definitions` refuses the same way. Dropping
the key would reload as 25 °C.

`version` is the lab's revision of the numbers. Editing 0.05 to 0.04 bumps
`version` and leaves `schema` at 1. Adding a document field bumps `schema`.
A reader of schema 1 refuses any other schema and refuses unknown keys.
Old readers do not silently ignore new fields. BatBase bumps `schema` in
lockstep with cellpy.

```json
{
  "schema": 1,
  "name": "c20_25c",
  "version": 1,
  "rate_tolerance": 0.01,
  "temperature": 25.0,
  "temperature_delta": 1.0,
  "max_gap": 0,
  "isolate_cycles": false,
  "roles": [
    {
      "name": "capacity",
      "charge_rate": 0.05,
      "discharge_rate": 0.05,
      "curves": true,
      "required": true,
      "variables": [
        "discharge_capacity",
        "charge_capacity",
        "ir_discharge",
        "ir_charge"
      ]
    }
  ]
}
```

Import path: `cellpy.utils.rpt`. The class is not re-exported from
`cellpy`. cellpy does not write the recipe onto the cell, into `.cellpy` /
`meta.json`, or through `metadata_sources`. BatBase stores this document,
links it to cells and tests, and passes the dict to
`ReferencePerformanceTest.from_dict`.

The identity of the recipe is `name` + `version`. `block_id` (once cycles
are resolved) is the position of the event in that test. It is not a
content hash and must not be a database primary key. The identity of an
event is `(cell or test, name, version, cycle_start)`.

### What a role means

All set predicates on a role are AND-ed.

- `charge_rate` / `discharge_rate`: peak step `c_rate`. A role-level
  `rate_tolerance` of `None` inherits the recipe (default 0.01).
- Temperature and `bands`: summary columns, inclusive absolute slack
  (`value - delta <= x <= value + delta`). A role-level temperature of
  `None` inherits the recipe. A recipe with `temperature=None` does not
  filter on temperature. A role needs a rate or a band. Temperature alone
  selects every aging cycle that sits at 25 °C, so that is rejected.
- `variables` are canonical summary names (`discharge_capacity`,
  `ir_discharge`, …). A name that is not a column is a missing value at
  read time, not a failed match. A predicate column that is absent is a
  `KeyError`.
- `curves=True` marks cycles a later `get_cap(rpt=)` will draw. The builtin
  capacity role sets it. A pulse role leaves it false.
- `required=False` is an optional sub-test. A block can exist without it.

`ReferencePerformanceTest.matching(name, charge_rate=..., discharge_rate=...)`
builds schema 1, version 1, one role named `capacity` with `curves=True`.
Its `rate_tolerance` default is `RPT_RATE_TOLERANCE` (0.01), not
`rate_match.DEFAULT_RATE_TOLERANCE` (0.05).

## Builtin `c20_25c`

| Field | Value |
| --- | --- |
| `charge_rate`, `discharge_rate` | `0.05` (`c20`) |
| `rate_tolerance` | `0.01` |
| `temperature` | `25.0` (°C, summary `temperature_mean`) |
| `temperature_delta` | `1.0`, inclusive |
| Voltage window | omitted. A lab that wants one adds a band on `end_voltage_discharge` / `end_voltage_charge`. |

Role `capacity`: both rates, `curves=True`, `required=True`, variables
`discharge_capacity`, `charge_capacity`, `ir_discharge`, `ir_charge`.

## Config

`CellpyConfig.rpt` (`RptConfig`, `extra="forbid"`):

```toml
[rpt]
default = "c20_25c"

# A table here replaces the builtin of the same name wholesale.
# Omitted fields take the recipe defaults, not the rest of the builtin.
# [rpt.definitions.lab_45c]
# schema = 1
# version = 3
# temperature = 45.0
# roles = [ ... ]
```

Lookup:

1. Start from `{ "c20_25c": <builtin> }`.
2. `definitions` replace a builtin of the same key. The recipe `name` must
   match that key (or be omitted, in which case the key is the name).
3. `resolve_rpt("default")` reads `config.rpt.default` and looks that name
   up. A missing name is a `KeyError` that lists the catalog keys.
   Duplicate `name` values are a `ValueError` when the catalog is built.

`CELLPY_RPT__DEFAULT` can rename the default. A nested
`CELLPY_RPT__DEFINITIONS__…` is one illegal field and fails validation.
Recipe bodies are not accepted from the environment. The `[rpt]` section
is ordinary config (no credentials) and may be written to `cellpy.toml`.
The builtin is not stored on the pydantic model, so the generated
configuration reference only shows `default` and an empty `definitions`.
A definition name that is not a bare TOML key is quoted in the table
header (`[rpt.definitions."lab.45"]`), so the key round-trips.

Users who still have only a legacy `.cellpy_prms_*.conf` get the builtin
catalog from code. There is no `[rpt]` key in that parser.

## Resolving cycles

`find_slow_cycles` and `find_rpt_blocks` implement the rules below.
`get_cap(rpt=)`, `get_cycle_summary(rpt=)`, and `rpt_values` read those
blocks. A getter with no `rpt` argument keeps today's behaviour.

Per recipe, per `test_id` (a cell with no `test_id` column on either frame
is one group; a block never crosses tests). The same cycle number in two
tests is matched on each test's own rows, so one test's peak does not
reject the other. The same id on the step table and the summary is one
test. Different ids are still one test when each cycle has a single id per
frame and those ids pair one-to-one. One summary id does not absorb
several step tests. Cycles of that id with no step test are still
returned. A `test_id` column whose values are all missing is
one test; rows with a missing id beside real ids are their own test. A
cycle number that sits in two tests is not taken from a frame that has
no `test_id`. Each role that asks for a rate warns on its own when that
direction has no finite step `c_rate`:

1. Resolve each role to cycle indexes. Temperature and bands go through
   `filter_summary` with an inclusive setpoint. Rates go through
   `match_rate_cycles`.
2. Candidates are the union, sorted.
3. `isolate_cycles` (one role only): each candidate is its own block.
4. Otherwise split where `cycle[i+1] - cycle[i] > max_gap + 1`. Default
   `max_gap=0` means strictly neighbouring cycle numbers. A missing index
   is not added to the block. An aging cycle between two checkups splits
   them. Back-to-back checkups with no gap merge, and the reported value
   is the last cycle of each role.
5. Keep a run only when every `required` role has at least one cycle in it.
6. The chosen cycle for a role is the last matching cycle of that role
   inside the run.
7. Number `block_id` from 1 in cycle order within the test.

`delta == 0` on a summary setpoint means equality. The value/delta form in
`filter_summary` stays exclusive-lower / inclusive-upper unless the mapping
sets `"closed": "both"`. RPT passes `closed="both"`.

Empty result: warn, return an empty list or frame, do not raise.

## Reading values

`CellpyCell.get_cap(rpt=)` collects the chosen cycle of every role with
`curves=True`, sorts the unique numbers, and passes them as `cycles`.
`rpt` is not forwarded into `capacity_curves.get_cap`. `cycle` or `cycles`
together with `rpt` raises `ValueError`. No role sets `curves` →
`ValueError`. Pulse cycles stay out of the voltage curve. The same cycle
number in two recipes (OR) is one curve.

`CellpyCell.get_cycle_summary()` returns a copy of `data.summary`.
`cycles=` filters that copy. `rpt=` returns every member cycle (every
role, not only `curves`) and adds `rpt_name`, `rpt_version`, `rpt_block`,
and `rpt_role`. `rpt_role` joins the matching role names in definition
order with `+`. One row per summary row. `get_summary` stays deprecated
and still returns `data.summary` itself.

`rpt_values(cell, rpt)` is one row per block: `cycle_<role>` is the chosen
cycle (missing when an optional role missed), `<role>__<variable>` is the
summary value on that cycle. A missing summary column warns once and is
missing values; other columns are still filled. `test_id` is present when
the summary has it.

## Summary plot

`plot_rpt(cell, rpt)` draws summary capacity against cycle index and marks
every member cycle of each block. The annotation is the block id, or
`test.block` when more than one test is on the figure. Pass `ax` to mark
a summary figure that already exists; the capacity line is not redrawn.
`y` selects another summary column. Matplotlib is imported only when the
function runs (`cellpy[plotting-mpl]`). An empty match warns and, when
the function created the axes, still draws the capacity line with no
marks. Raw voltage curves stay on `get_cap`. `summary_plot` and
`Batch.plot` are unchanged.

## Not in v1

- Storing the recipe from inside cellpy, or reading a protocol id off
  `MetaRecord`.
- Changing `.cellpy`, `meta.json`, or `external_links`.
- Changing `checkup_readings`, ICA/DVA, or batch plot defaults.
- Signed C-rates, a voltage window on the builtin, step-type roles, or
  aggregates other than "last cycle in the role".
- Moving the matcher into cellpy-core.
