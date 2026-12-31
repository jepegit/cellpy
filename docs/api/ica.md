# ICA and DVA

Incremental capacity analysis (dQ/dV) and differential voltage analysis
(dV/dQ).

```python
from cellpy import ica

frame = ica.dqdv(c)                      # cycle, direction, voltage, capacity, dqdv
frame = ica.dvdq(c, direction="charge")  # cycle, direction, capacity, voltage, dvdq
```

The old import path `cellpy.utils.ica` was removed in 2.5.

Both verbs accept the same three kinds of source — a `CellpyCell`, a curve
frame from `get_cap`, or a bare `(voltage, capacity)` pair — and the same
[`IcaOptions`][cellpy.ica.IcaOptions] recipe (or individual fields as keyword
overrides):

```python
opts = ica.IcaOptions(voltage_resolution=0.005, voltage_fwhm=0.015)
frame = ica.dqdv(c, cycles=3, options=opts)
frame = ica.dqdv(c, cycles=3, options=opts.replace(pre_smoothing=True))
frame = ica.dqdv(c, cycles=3, voltage_resolution=0.005)  # one-off override
dva = ica.dvdq(c, cycles=3, options=ica.DVA_DEFAULTS.replace(capacity_resolution=5.0))
```

`increment_method="hist"` sums the measured charge in voltage bins instead of
differentiating; see [Histogram method](../guides/ica.md#histogram-method).

`direction` is **cell-centric**: `"charge"` means the *cell* is charging
(same sense as `get_ccap` / the summary). Filter the long frame, or pass
`direction="charge"` / `"discharge"` up front.

DVA (`dvdq`) defaults to `normalize=False` — peak *positions* on the capacity
axis are the signal. Wide layout is an explicit conversion, never an implicit
mode of `dqdv` / `dvdq`:

```python
wide = ica.to_wide(frame)
```

## Plot and collect

| Need | Call |
| --- | --- |
| One-cell dQ/dV figure | [`ica_plot`][cellpy.plotting.cell.ica_plot] |
| One-cell dV/dQ figure | [`dva_plot`][cellpy.plotting.cell.dva_plot] |
| Many cells, dQ/dV | [`collect_ica`][cellpy.collect.ica.collect_ica] |
| Many cells, dV/dQ | [`collect_dva`][cellpy.collect.dva.collect_dva] |

`collect_ica` / `collect_dva` take the same
[`IcaOptions`][cellpy.ica.IcaOptions] as `dqdv` / `dvdq`. `cycles` and
`transforms` stay collect-level keyword arguments.

Worked notebook: [Incremental capacity analysis](../examples/04_incremental_capacity_analysis.md).
Short recipe: [How to compute ICA / DVA](../guides/ica.md).

Coming from 1.x / 2.0: `Converter`, `dqdv_cycle` / `dqdv_cycles` / `dqdv_np`,
and the duplicate `dq` column are gone — see the
[2.0 → 2.1 migration guide](../getting_started/migration_v2.0_to_2.1.md).

::: cellpy.ica

## Peak fitting

`ica.fit_peaks` is a shortcut to [`cellpy.ica_fit.fit_peaks`][cellpy.ica_fit.fit_peaks].
It fits a constant background plus pseudo-Voigt peaks, by default to the
measured Q(V) curve and not to the differentiated data, and finds the number
of peaks itself. Needs `lmfit` (`pip install cellpy[fit]`).
Recipe: [Fit peaks](../guides/ica.md#fit-peaks).

`ica.fit_silicon_delithiation` fits the two-phase silicon model of Huld et
al. (Batteries 2023, 9, 251) and gives the capacity of each phase and the
reservoir. Recipe: [Silicon delithiation](../guides/ica.md#silicon-delithiation).

Plots: `fit.plot(c)` and `fit.plot_peaks()`. A whole batch:
[`collect_ica_peaks`][cellpy.collect.ica_peaks.collect_ica_peaks].

::: cellpy.ica_fit

::: cellpy.ica_fit_plot

::: cellpy.collect.ica_peaks
