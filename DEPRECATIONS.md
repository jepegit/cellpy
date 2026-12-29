# Deprecations

Auto-generated table of registered deprecations. Regenerate with:

```shell
uv run python -m cellpy._deprecation
```

| Name | Replacement | Introduced | Removal |
| --- | --- | --- | --- |
| `CellpyCell(native_schema=False)` | `the native schema (the default; use cell.schema for column names)` | 2.4 | X3, after the 2027-07-26 gate |
| `cellpy.readers.instruments.base.AtomicLoad` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.base.AutoLoader` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.base.BaseLoader` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.base.TxtLoader` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.processors.post_processors` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `cellpy.readers.instruments.processors.pre_processors` | `a plain InstrumentLoader class (cellpy.readers.instruments.contract; see docs/guides/writing_a_loader_plugin.md)` | 2.4 | 2.6 |
| `the v8 (HDF5, .h5) cellpy-file format` | `the v9 .cellpy format (run 'cellpy convert old.h5 new.cellpy')` | 2.5 | X3, after the 2027-07-26 gate |
