# Plotting

The shared plotting machinery. Figure loading and saving, legend and marker
post-processing, and the plotly templates all live here in **one** copy —
`cellpy.utils.plotutils` re-exports from it, so existing imports keep working
(`cellpy.utils.collectors` does too, but is deprecated and removed in 2.5). `Batch.plot` delegates to
`cellpy.plotting.batch_summary_plot` (#658); the old
`cellpy.utils.batch_tools.batch_plotters` module is gone.

The one-cell drawing functions (`summary_plot`, `raw_plot`,
`cycle_info_plot`, `cycles_plot`, `ica_plot`, `dva_plot`) live in
`cellpy.plotting.cell` (below) and are importable from `cellpy.plotting`;
`cellpy.utils.plotutils` re-exports them.
`ica_plot` / `dva_plot` consume the long frames from
[`cellpy.ica`](ica.md).

::: cellpy.plotting.cell

::: cellpy.plotting.figures

::: cellpy.plotting.labels

::: cellpy.plotting.theme

::: cellpy.plotting.batch_summary
