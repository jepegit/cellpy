---
icon: material/api
---

# API reference

Generated from the docstrings in the source, so it cannot drift from the code.

If you are looking for *how to do something*, start with the
[tutorials](../examples/index.md) or the
[how-to guides](../guides/index.md) — this section is for when
you already know what you want and need the signature.

## Where to look

| You want | Look in |
| --- | --- |
| Load a file | [cellpy](cellpy.md) — `get`, `merge_cells` |
| Get capacities and curves, save, export | [The cell object](cell.md) — `CellpyCell`, grouped by task |
| The data containers and metadata behind a cell | [Readers](readers.md) |
| Instrument loaders and the plugin contract | [Instruments](instruments.md) |
| Run a set of cells as one job | [Batch](batch.md) |
| Collect a batch into one tidy frame | [Collect](collect.md) — summaries, curves, ICA, DVA |
| Incremental capacity / DVA | [ICA and DVA](ica.md) — `dqdv`, `dvdq`, `IcaOptions` |
| GITT pulses and diffusivity | [GITT](gitt.md) — `pulses` |
| Impedance sweeps in a cycling file | [Impedance spectra (EIS)](eis.md) — `get_eis`, `get_eis_spectra`, `to_eis_arrays` |
| Data for a PyBaMM simulation | [PyBaMM](pybamm.md) — `to_pybamm_drive_cycle`, `to_pybamm_steps`, `to_pybamm_data`, `to_pybamm_ocp` |
| Plot a cell or collection | [Plotting](plotting.md) (`summary_plot`, `raw_plot`, `ica_plot`, `dva_plot`, ...) |
| Helpers (OCV, …) | [Utils](utils.md) |
| Configuration and column schemas | [Parameters and config](parameters.md) |

## Stability

The surfaces documented here follow the deprecation cadence in
[Deprecations](../reference/deprecations.md): anything introduced as a shim in
2.0 is removed in 2.1, and anything prefixed with `_` may change without
notice.
