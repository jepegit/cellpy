# Deprecations

Auto-generated table of registered deprecations. Regenerate with:

```shell
uv run python -m cellpy._deprecation
```

| Name | Replacement | Introduced | Removal |
| --- | --- | --- | --- |
| `CellpyCell.get_summary` | `CellpyCell.data.summary` | 2.0 | 3.0 |
| `CellpyCell.loadcell` | `cellpy.get` | 2.0 | 3.0 |
| `CellpyCell.set_mass` | `CellpyCell.mass = value` | 2.0 | 3.0 |
| `CellpyCell.set_nom_cap` | `CellpyCell.nom_cap = value` | 2.0 | 3.0 |
| `CellpyCell.set_tot_mass` | `CellpyCell.tot_mass = value` | 2.0 | 3.0 |
| `HeadersSummary.areal_charge_capacity` | `the "charge_capacity_areal" summary column` | 2.0 | 3.0 |
| `HeadersSummary.areal_discharge_capacity` | `the "discharge_capacity_areal" summary column` | 2.0 | 3.0 |
| `MultiCycleOcvFit.data` | `MultiCycleOcvFit.cell` | 2.1 | 2.2 |
| `MultiCycleOcvFit.set_data` | `MultiCycleOcvFit.set_cell` | 2.1 | 2.2 |
| `cellpy.collect.IcaOptions` | `cellpy.ica.IcaOptions plus cycles= / transforms=` | 2.1 | 2.3 |
| `cellpy.plotting.batch_summary.plot_cycle_life_summary_matplotlib` | `cellpy.plotting.batch_summary_plot` | 2.0 | 3.0 |
| `cellpy.utils.helpers.concatenate_summaries` | `cellpy.collect.collect_summaries` | 2.0 | 3.0 |
| `cellpy.utils.helpers.load_and_save_resfile` | `cellpy.get(...).save(...)` | 2.0 | 3.0 |
| `collected_plot(backend="matplotlib")` | `backend="plotly"` | 2.1 | 2.3 |
| `make_summary(selector=, selector_type=, exclude_types=, exclude_steps=)` | `nothing (the arguments have no effect)` | 2.0 | 3.0 |
