# Deprecations

Auto-generated table of registered deprecations. Regenerate with:

```shell
uv run python -m cellpy._deprecation
```

| Name | Replacement | Introduced | Removal |
| --- | --- | --- | --- |
| `CellpyCell.get_summary` | `CellpyCell.data.summary` | 2.0 | 2.4 |
| `CellpyCell.loadcell` | `cellpy.get` | 2.0 | 2.4 |
| `CellpyCell.set_mass` | `CellpyCell.mass = value` | 2.0 | 2.4 |
| `CellpyCell.set_nom_cap` | `CellpyCell.nom_cap = value` | 2.0 | 2.4 |
| `CellpyCell.set_tot_mass` | `CellpyCell.tot_mass = value` | 2.0 | 2.4 |
| `HeadersSummary.areal_charge_capacity` | `the "charge_capacity_areal" summary column` | 2.0 | 2.4 |
| `HeadersSummary.areal_discharge_capacity` | `the "discharge_capacity_areal" summary column` | 2.0 | 2.4 |
| `MultiCycleOcvFit.data` | `MultiCycleOcvFit.cell` | 2.1 | 2.2 |
| `MultiCycleOcvFit.set_data` | `MultiCycleOcvFit.set_cell` | 2.1 | 2.2 |
| `cellpy.collect.IcaOptions` | `cellpy.ica.IcaOptions plus cycles= / transforms=` | 2.1 | 2.3 |
| `cellpy.parameters.prms._date_time_format` | `config.reader.date_time_format` | 2.3 | 2.5 |
| `cellpy.parameters.prms._odbc` | `config.instruments.Arbin.odbc` | 2.3 | 2.5 |
| `cellpy.parameters.prms._search_for_odbc_driver` | `config.instruments.Arbin.search_for_odbc_driver` | 2.3 | 2.5 |
| `cellpy.parameters.prms._sort_if_subprocess` | `config.instruments.Arbin.sort_if_subprocess` | 2.3 | 2.5 |
| `cellpy.parameters.prms._sub_process_path` | `config.instruments.Arbin.sub_process_path` | 2.3 | 2.5 |
| `cellpy.parameters.prms._use_local_fastnda` | `config.instruments.Neware.use_local_fastnda` | 2.3 | 2.5 |
| `cellpy.plotting.batch_summary.plot_cycle_life_summary_matplotlib` | `cellpy.plotting.batch_summary_plot` | 2.0 | 2.4 |
| `cellpy.utils.batch.from_journal` | `cellpy.batch.from_journal(...).link()` | 2.2 | 2.4 |
| `cellpy.utils.batch.from_journal2` | `cellpy.batch.from_journal` | 2.2 | 2.4 |
| `cellpy.utils.batch.init` | `cellpy.batch.load` | 2.2 | 2.4 |
| `cellpy.utils.batch.init2` | `cellpy.batch.load` | 2.2 | 2.4 |
| `cellpy.utils.batch.iterate_batches` | `a loop over cellpy.batch.load(...) (see the migration guide recipe)` | 2.2 | 2.4 |
| `cellpy.utils.batch.load` | `cellpy.batch.load` | 2.2 | 2.4 |
| `cellpy.utils.batch.load_journal` | `cellpy.batch.from_journal` | 2.2 | 2.4 |
| `cellpy.utils.batch.load_pages` | `cellpy.batch.read_journal(...).pages` | 2.2 | 2.4 |
| `cellpy.utils.batch.naked` | `cellpy.batch.Batch(cellpy.batch.journal.Journal(name=..., project=...))` | 2.2 | 2.4 |
| `cellpy.utils.batch.process_batch` | `cellpy.batch.load(...)` | 2.2 | 2.4 |
| `cellpy.utils.collectors` | `cellpy.collect (collectors) / cellpy.plotting (figure and legend helpers)` | 2.3 | 2.5 |
| `cellpy.utils.helpers.concat_summaries` | `cellpy.collect.collect_summaries` | 2.3 | 2.5 |
| `cellpy.utils.helpers.concatenate_summaries` | `cellpy.collect.collect_summaries` | 2.0 | 2.4 |
| `cellpy.utils.helpers.load_and_save_resfile` | `cellpy.get(...).save(...)` | 2.0 | 2.4 |
| `cellpy.utils.ica` | `cellpy.ica` | 2.3 | 2.5 |
| `collected_plot(backend="matplotlib")` | `backend="plotly"` | 2.1 | 2.3 |
| `make_summary(selector=, selector_type=, exclude_types=, exclude_steps=)` | `nothing (the arguments have no effect)` | 2.0 | 2.4 |
