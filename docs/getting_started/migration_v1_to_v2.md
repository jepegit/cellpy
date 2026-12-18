# Migrating from cellpy 1.x to 2.x

This guide maps **user-visible breaks** between the 1.x line and cellpy 2.0
to a named fix or workaround. Keep the `v1.x` branch / 1.x PyPI releases if you
need unchanged 1.x behaviour.

**Already on 2.0?** See [Coming from cellpy 2.0](migration_v2.0_to_2.1.md) for
the 2.0 → 2.1 shim removals (headers, ICA, plotting, batch, config).

After **cellpy 2.0.0**, the `v1.x` line is **bugfix-only for 12 months** from
the 2.0 release date (decision #438-6). Feature work lands only on 2.x.

**Remote paths:** `scp://` / `sftp://` / `ssh://` short names work when
`~/.ssh/config` has a `Host` entry with `HostName` (and `IdentityFile`, or
`CELLPY_KEY_FILENAME`). The URI text stays the alias. See
[Remote paths](../guides/remote_paths.md) (#687).

## Support matrix (files)

| | 1.x | 2.x (2.0.0+) |
|---|-----|-------------------------------------|
| Default `save()` | HDF5 (`.h5` / `.hdf5` / `.cellpy` as HDF5) | **v9** zip-of-parquet + `meta.json` (`.cellpy`) |
| `load()` | v4–v8 HDF5 | **v8 HDF5 and v9** only (sniffs zip vs HDF5). Pre-v8 raises `WrongFileVersion`. |
| Write v8 / HDF5 | default | Escape: `save("out.h5")` or `cellpy_file_format="hdf5"` / `"v8"` |
| Very old (pre-v8) rewrite | `cellpy convert` | Prefer **1.x** `cellpy convert`, then open in 2.x. 2.x `cellpy convert --to v9|v8` also rewrites. Escape: `load(..., accept_old=True)`. |

v9 stores raw / steps / summary (and optional fid) as parquet members inside a
zip, with typed metadata in `meta.json`. Parquet columns use **native** header
names plus a schema version stamp.

### Convert once

```bash
# CLI (2.x): default output is v9
cellpy convert old.h5                 # → .cellpy (v9)
cellpy convert old.h5 --to v8         # keep HDF5 if you must
```

```python
from cellpy.readers.cellreader import CellpyCell

cell = CellpyCell()
cell.load("legacy_run.h5")          # v8 HDF5 (or v9 .cellpy)
cell.save("legacy_run.cellpy")      # v9 zip-of-parquet
```

**Pip vs conda for legacy HDF5:** on pip, PyTables is **not** a required
dependency anymore (`#570`). Install `pip install cellpy[legacy-files]` (or
`cellpy[all]`) to read/write v4–v8 `.h5`. Without it, cellpy raises
`OptionalDependencyError` with that install hint. **Conda packages still ship
pytables** — conda users are unaffected. After a one-time convert to v9, you
can drop the extra.

## Frames and column names

### What is true on cellpy 2.0 (rc1+)

- **Default `CellpyCell` uses native headers**
  (`native_schema=True`). On-frame names match `cellpycore` (`cycle_num`,
  `potential`, `step_type`, `cumulative_discharge_capacity`, …). Frames are
  still **pandas** at the public surface; a full polars user-facing flip is a
  later flag-day — watch `HISTORY.md`.
- Prefer **`cell.schema`** for column identities:
  `cell.schema.raw` / `.steps` / `.summary`. The legacy
  `headers_normal` / `headers_summary` / `headers_step_table` attributes were a
  2.0 shim and were **removed in 2.1** (they now raise `AttributeError`) — see
  the [2.0 → 2.1 migration guide](migration_v2.0_to_2.1.md) and
  [`DEPRECATIONS.md`](../reference/deprecations.md).
- Column renames (raw examples): `voltage` → `potential`, `cycle_index` →
  `cycle_num`, `type` → `step_type`, capacity/energy columns gain a
  `cumulative_` prefix. Full table:
  [`header_migration_map.md`](../other/header_migration_map.md).
  Fundamentals overview:
  [`data_structure.md`](../fundamentals/data_structure.md).

Escape hatch for old on-frame names (not recommended for new work):
`CellpyCell(native_schema=False)`.

### Notebook and batch post-processing

Hard-coded 1.x names break under native headers, e.g.
`steps.query("type=='discharge'")` → `UndefinedVariableError` because the
column is `step_type`. Resolve names through `c.schema`:

```python
def update_cell(c):
    raw = c.data.raw
    steps = c.data.steps
    st, r = c.schema.steps, c.schema.raw

    type_col = st.step_type                       # "step_type"
    step_col = st.step_num                        # "step_num"
    cycle_col = r.cycle_num                       # "cycle_num"
    raw_step_col = r.step_num                     # "step_num"
    point_col = r.datapoint_num                   # "datapoint_num"
    # NOT schema.raw.discharge_capacity — that attribute does not exist:
    dc_col = r.cumulative_discharge_capacity      # "cumulative_discharge_capacity"

    discharge = steps.query(f"{type_col}=='discharge'")
    un = set(discharge[step_col].unique())
    for i, g in raw.groupby(cycle_col):
        sts = set(g[raw_step_col].unique()) & un
        dc_max = g[dc_col].max()
        if sts:
            lp = g.loc[g[raw_step_col] == max(sts), point_col].max()
            raw.loc[(raw[point_col] > lp) & (raw[cycle_col] == i), dc_col] = dc_max
    c.make_step_table()
    c.make_summary()
    return c
```

### Breaking: `get_cap` frame columns (#540)

| was (1.x / early v2) | now |
|---|---|
| `voltage` | `potential` |
| `cycle` | `cycle_num` |
| `capacity` | `capacity` (unchanged) |
| `direction` | `direction` (unchanged) |

If you index the `get_cap` result directly, rename. In-repo consumers
(`plotutils.cycles_plot`, collectors, `ica`, CSV/Excel exporters) are updated.

### Capacity reset granularity (#989)

1.x kept the tester capacity column as-is. If a step forgot to reset,
cycle plots showed doubled capacity. Both 1.x and 2.x still take the
cycle's last point for per-cycle summary capacity.

2.x additionally rebases vendor capacity/energy so **each cycle starts at
0** (`normalize_reset_granularity`). This runs for every loader, declared
granularity or not: a cycle whose first value exceeds 1 % of the column's
largest magnitude (`CYCLE_START_RTOL`) was not reset by the tester and is
rebased; a legitimate first-sample increment stays untouched. When the
rebase actually changes values, a `UserWarning` names the columns and how
many cycles carried over. Identity rebases stay silent.

`.cellpy` files written by cellpy ≤ 2.1.5 still hold the un-rebased raw
(the guard did not run for loaders without a granularity declaration, e.g.
all Arbin loaders). Regenerate them from raw
(`batch.load(..., force_raw_file=True)`); loading a `.cellpy` file never
rewrites its raw.

## Configuration: `prms` → `cellpy.config`

- Runtime config is the pydantic-settings stack under **`cellpy.config`**
  (TOML: `cellpy.toml`). See [configuration](configuration.md) and the
  generated [configuration reference](../reference/configuration.md).
- Legacy **`prms.Section.field`** still forwards through a shim with a
  one-shot `DeprecationWarning` per name; prefer `cellpy.config` for new code.
- **`import cellpy` no longer performs config file I/O** — first access /
  explicit setup loads settings (`#453`).
- `cellpy setup` writes/migrates TOML; `cellpy info --config` inspects the
  active stack (`#454`).

## Plotting

- **`cellpy.utils.easyplot` was removed in 2.0** (#544). Use
  `cellpy.utils.plotutils` and `cellpy.collect` (`cellpy.utils.collectors` is a
  deprecated re-export shim, removed in 2.5; its old `Batch*Collector` classes
  were removed in 2.1).
- Prefer native x names (`x="cycle_num"`). Legacy `x="cycle_index"` is accepted
  again with a warning (#593).
- `plotutils.summary_plot_legacy` was **removed in 2.1** — use `summary_plot`.
- **`batch_plotters.py` was removed** (#658). `Batch.plot` draws through
  `cellpy.plotting.batch_summary_plot`. Backends: **`plotly`** (primary) and
  **`matplotlib`**. As of 2.1 both `backend="seaborn"` and `backend="bokeh"`
  raise `ValueError` — use plotly or matplotlib instead.
- **`Batch.duplicate_cellpy_files`** is gone. Use
  `b.export_project("data/interim")` to write `<label>.cellpy` files, rewrite
  journal `cellpy_file_name` to those (relative) paths, and save the journal
  so a shared folder loads on another machine (#878).

### If a 2.0.0a5 script hit plotting bugs (#593 / #567 Phase 0)

These were fixed on master; worth knowing if you ran alphas:

| Symptom on 2.0.0a5 | What to do |
|---|---|
| `raw_plot` / `cycle_info_plot` → `KeyError: 'voltage'` | Upgrade; plots work again |
| `summary_plot(..., x="cycle_index")` → `KeyError` | Upgrade; or use `x="cycle_num"` |
| `summary_plot(..., y="capacities_*_split_constant_voltage")` **mutated** `c.data.summary` in memory | **Re-load the cell** (or upgrade first). Nothing was written to disk — unlike the Maccor case below |
| Hard-coded legacy step-table names inside `cycle_info_plot` | Upgrade |

Plotting tests now run under `MPLBACKEND=Agg` in Tier-1 CI and the nightly
matrix (#594).

## ICA / DVA (#566, #591)

`cellpy.ica.dqdv()` (also re-exported as `cellpy.utils.ica`, deprecated and removed in 2.5) returns a **long
frame**: `cycle`, `direction`, `voltage`, `capacity`, `dqdv` (plus deprecated
duplicate column `dq` for one release).

- **`direction` is cell-centric** — `"charge"` means the *cell* is charging
  (same sense as `get_ccap` / `get_dcap` / summary). For **anode** cells, batch
  ICA film plots labelled "charge" may show the branch that used to be labelled
  "discharge" under the old electrode-centric convention — one flip, then
  labels agree everywhere.
- No NaN "splitter" row between half-cycles (one fewer row per cycle vs 1.x).
- Failed half-cycles emit `RuntimeWarning` and record
  `frame.attrs["failures"]` instead of silent empty arrays.
- New: `ica.dvdq()` for differential voltage analysis.
- **Removed in 2.1**: `Converter`, `dqdv_cycle`, `dqdv_cycles`, `dqdv_np`, the
  old `dqdv(split=…/tidy=…/cycle=…/label_direction=…)` kwargs, and the `dq`
  column. `ica.dqdv(source, cycles=…, direction=…)` covers all of them — see the
  [2.0 → 2.1 migration guide](migration_v2.0_to_2.1.md) and
  [`DEPRECATIONS.md`](../reference/deprecations.md).

`cellpy.collect.collect_ica` (and the `ica_collector` wrapper, which replaced
`BatchICACollector` in 2.1) produces the same specced frame; filter on string
`direction` labels, not ±1 codes.

## Metadata and campaign merge

2.x exposes `Data.tests` — a `TestMetaCollection` keyed by compact `test_id`
(0 for a single unmerged test). Legacy boxes (`meta_common` /
`meta_test_dependent`) remain the in-memory source of truth for the active
test; extras live in the collection.

- **v8 HDF5** still persists only the **active** test.
- **v9 `.cellpy`** persists the **full** collection (+ units/limits /
  provenance where available).

```python
left.merge(right)                 # campaign (default for distinct tests)
left.save("campaign.cellpy")      # keeps tests + test_id columns on v9
```

## API cleanups (#509 and friends)

- Prefer `cellpy.get` as the entry point; `merge_cells` / `print_instruments`
  are package-level exports.
- `make_summary(exclude_step_types=[...])` replaces old no-effect selector
  exclusion kwargs (those still warn only).
- Curve helpers live in `cellpy.readers.capacity_curves` with thin
  `CellpyCell` delegates — call sites on `CellpyCell` stay the same.

## Dependencies (#570)

Dropped from the **required** pip set: `python-box`, `ruamel.yaml`,
`python-dotenv` (env-file behaviour still available transitively via
pydantic-settings). **`tables` (PyTables)** moved to the `legacy-files` extra
(see [Support matrix](#support-matrix-files)).

cellpy 2.x depends on **`cellpycore`** with an exact pin on releases. Dual-repo
dev: see `CONTRIBUTING.md` — do not commit path overrides.

## Loaders and raw ingestion (#560)

Single-file raw loads default to **`harmonize(parse())`**
(`Reader.use_harmonized_raw=True`). Set `False` for the legacy rename
fallback. Practical deltas:

- Arbin wide-aux columns keep values under `aux_<quantity>_<name>`
  (e.g. `aux_0_u_C` → `aux_temperature_0`).
- Vendor `data_point` / `datapoint_num` is preserved (not re-minted as `0..n-1`).
- Unknown undeclared vendor columns are still dropped, but now **warn once**
  naming them; loader authors can mark deliberate drops via
  `LoaderDeclarations.dropped`.
- Maccor model-one: vendor `Watt-hr` maps to **energy**
  (`cumulative_charge_energy`), not power — same values, corrected name.

Custom / out-of-tree loaders: see
[Writing an instrument loader](../guides/writing_a_loader_plugin.md) for
`harmonize()` cast behaviour and `duration_columns`.

## If you used 2.0.0a5

### Maccor `.txt` → zero capacities (#580 / #581)

Maccor txt files loaded with **zero capacities** on 2.0.0a5
(`Series.update(inplace=True)` broke under pandas 3; the failure was
swallowed). Fixed on master.

**cellpy files saved from Maccor raw on 2.0.0a5 can have zeros baked in.**
Upgrading alone does **not** repair them — re-load from the raw `.txt` and
save again. Only `maccor_txt` was affected (the shipped config with
`split_capacity: True`).

### Do **not** re-load Neware for the loader-port oracle

Bugs found while building the `#560` value-parity oracle were on a
pre-flag-day path (`harmonize` limited to the maccor pilot). **Neware
capacities loaded on 2.0.0a5 were correct.** There is no user-facing Neware
re-load advisory.

## Behavior deltas (1.0.3 → 1.0.4 / 2.0)

Architecture plan §7 tracks known summary/step deltas (CE inversion, coulombic
difference sign, dropped `shifted_*` / `reference_voltage_*` columns, etc.).
**Unsigned rows stay under review before 2.0 GA** (release checklist #574).
When a verdict lands, it will appear here and in `HISTORY.md`.

| ID | Topic | Status in this guide |
|---|---|---|
| Δ1 | `coulombic_difference` family sign | Under review before GA |
| Δ2 | `coulombic_efficiency` inversion (headline) | Under review before GA |
| Δ3 | Dropped `shifted_*` specific columns | Under review before GA |
| Δ4 | Dropped `reference_voltage_*` step aggregates | Under review before GA |
| Δ5 | Cycle-9 step misclassification fix | Treated as bug fix (keep) |
| Δ6 | steps `sub_type` `"None"` → null | Under review before GA |
| Δ7 | `discharge_c_rate` engine disagreement | Under review before GA |

## Deprecations

Every 2.0 shim with a 2.1 removal date is listed in
[`DEPRECATIONS.md`](../reference/deprecations.md) (generated from
`cellpy._deprecation`). Regenerate with:

```bash
uv run python -m cellpy._deprecation
```
