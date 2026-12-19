# Deprecations

Auto-generated table of registered deprecations. Regenerate with:

```shell
uv run python -m cellpy._deprecation
```

| Name | Replacement | Introduced | Removal |
| --- | --- | --- | --- |
| `CellpyCell(native_schema=False)` | `the native schema (the default; use cell.schema for column names)` | 2.4 | X3, after the 2027-07-26 gate |
| `CellpyCell.set_mass` | `CellpyCell.mass = value` | 2.0 | 2.5 |
| `cellpy.collect.IcaOptions` | `cellpy.ica.IcaOptions plus cycles= / transforms=` | 2.1 | 2.5 |
| `cellpy.parameters.prms._date_time_format` | `config.reader.date_time_format` | 2.3 | 2.5 |
| `cellpy.parameters.prms._odbc` | `config.instruments.Arbin.odbc` | 2.3 | 2.5 |
| `cellpy.parameters.prms._search_for_odbc_driver` | `config.instruments.Arbin.search_for_odbc_driver` | 2.3 | 2.5 |
| `cellpy.parameters.prms._sort_if_subprocess` | `config.instruments.Arbin.sort_if_subprocess` | 2.3 | 2.5 |
| `cellpy.parameters.prms._sub_process_path` | `config.instruments.Arbin.sub_process_path` | 2.3 | 2.5 |
| `cellpy.parameters.prms._use_local_fastnda` | `config.instruments.Neware.use_local_fastnda` | 2.3 | 2.5 |
| `cellpy.readers.instruments.base.AtomicLoad` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.base.AutoLoader` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.base.BaseLoader` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.base.TxtLoader` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.processors.post_processors` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.processors.pre_processors` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.utils.collectors` | `cellpy.collect (collectors) / cellpy.plotting (figure and legend helpers)` | 2.3 | 2.5 |
| `cellpy.utils.helpers.concat_summaries` | `cellpy.collect.collect_summaries` | 2.3 | 2.5 |
| `cellpy.utils.ica` | `cellpy.ica` | 2.3 | 2.5 |
