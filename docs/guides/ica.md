# Compute incremental capacity and differential voltage

dQ/dV (ICA) and dV/dQ (DVA) both live on [`cellpy.ica`](../api/ica.md). Use
`from cellpy import ica` — `cellpy.utils.ica` was removed in 2.5.

## One cell

```python
from cellpy import ica
from cellpy.utils import example_data

c = example_data.cellpy_file()

ica_frame = ica.dqdv(c, cycles=[2, 3])           # cycle, direction, voltage, capacity, dqdv
dva_frame = ica.dvdq(c, cycles=2, direction="charge")  # cycle, direction, capacity, voltage, dvdq

charge = ica_frame[ica_frame.direction == "charge"]
```

`direction` is cell-centric (`"charge"` = the cell is charging). Pass
`direction=` to keep one half-cycle, or filter the long frame.

## `IcaOptions` — the transform recipe

Smoothing, interpolation, and normalization live on a frozen
[`IcaOptions`][cellpy.ica.IcaOptions]. Three equivalent ways to use it:

```python
from cellpy import ica

# 1. One-off: override a single field (no dataclass needed)
frame = ica.dqdv(c, cycles=3, voltage_resolution=0.005)

# 2. Build a reusable recipe and pass it as options=
opts = ica.IcaOptions(
    voltage_resolution=0.005,
    voltage_fwhm=0.015,
    post_smoothing=True,
    normalize="area",
)
frame = ica.dqdv(c, cycles=3, options=opts)

# 3. Tweak a copy — IcaOptions is frozen, so use replace()
#    Keyword overrides also stack on an existing options object
frame = ica.dqdv(c, cycles=3, options=opts.replace(pre_smoothing=True))
frame = ica.dqdv(c, cycles=3, options=opts, voltage_fwhm=0.02)
```

`dvdq` uses the same class. Its default recipe is `ica.DVA_DEFAULTS`
(`normalize=False` — peak *positions* on the capacity axis are the signal):

```python
dva_opts = ica.DVA_DEFAULTS.replace(capacity_resolution=5.0)
dva = ica.dvdq(c, cycles=3, options=dva_opts)
```

The returned frame's `.attrs["options"]` is the recipe that was actually
used. `strict=True` raises instead of warning when a half-cycle fails.

Common fields (defaults in brackets): `voltage_resolution` / `capacity_resolution`
[`None`], `max_points` [`None`], `interpolation_method` [`"linear"`],
`pre_smoothing` / `diff_smoothing` / `post_smoothing` [`False` / `False` / `True`],
`voltage_fwhm` [`0.01`], `capacity_fwhm` [`None` = 1% of the half-cycle span],
`normalize` [`"area"` for ICA, `False` for DVA]. Full list:
[`IcaOptions`][cellpy.ica.IcaOptions].

Wide (cycle-per-column) layout is an explicit conversion:

```python
wide = ica.to_wide(ica_frame)
```

## Plot

```python
from cellpy.plotting import ica_plot, dva_plot

fig = ica_plot(c, cycles=[2, 3], voltage_resolution=0.005)
fig = ica_plot(c, cycles=[2, 3], options=opts)  # same IcaOptions as dqdv
fig = dva_plot(c, cycles=2, direction="charge")
```

Both accept `backend="plotly"` (default) or `"matplotlib"`. Set
`return_data=True` to also get the long frame.

<div class="grid" markdown>

<figure markdown>
  ![ica_plot: dQ/dV against voltage for cycles 2 and 3, charge solid and discharge dotted](figures/ica_plot.png){ loading=lazy }
  <figcaption><code>ica_plot(c, cycles=[2, 3])</code>: charge solid, discharge dotted.</figcaption>
</figure>

<figure markdown>
  ![dva_plot: dV/dQ against capacity for the charge of cycle 2](figures/dva_plot.png){ loading=lazy }
  <figcaption><code>dva_plot(c, cycles=2, direction="charge")</code></figcaption>
</figure>

</div>

## Many cells

```python
from cellpy import ica
from cellpy.collect import collect_ica, collect_dva

# same IcaOptions as dqdv / dvdq; cycles stay a collect-level knob
ica_coll = collect_ica(batch, options=opts, cycles=(2, 3))
dva_coll = collect_dva(
    batch, options=ica.DVA_DEFAULTS.replace(capacity_resolution=5.0), cycles=(2, 3)
)

# one-off field overrides still work
ica_coll = collect_ica(batch, cycles=(2, 3), voltage_resolution=0.005)
```

`cycles` and `transforms` are collect-level keyword arguments, not fields on
[`IcaOptions`][cellpy.ica.IcaOptions]. The old `cellpy.collect.IcaOptions`
was removed in 2.5.

## Fit peaks

`ica.fit_peaks` finds the peaks in dQ/dV and gives their centre, area and
width with standard errors. It needs `lmfit` (`pip install cellpy[fit]`).

```python
from cellpy import ica

fit = ica.fit_peaks(c, cycles=range(2, 18), direction="charge", reference_cycle=2)

fit.peaks    # cycle, direction, peak, center, area, fwhm (+ standard errors)
fit.report   # per half-cycle: peak count, residual, identifiable, restarted
fit.curves   # model, background and each peak as dQ/dV against voltage
```

The model is a constant background plus pseudo-Voigt peaks. How it works:

- **No differentiation by default.** A peak in dQ/dV is a step in Q(V), so the
  integrated model is fitted to the measured capacity curve
  (`domain="capacity"`). Nothing is smoothed, and the standard errors are
  realistic. `domain="dqdv"` fits the curve from `ica.dqdv` instead; its
  standard errors come out too small because smoothing ties neighbouring
  points together.
- **The number of peaks is found for you.** Peaks are added one at a time
  where the residual is tallest. A peak is kept only if the fit improves
  clearly and every peak area is still well determined
  (`max_relative_area_error`, default 30 %). Pass `n_peaks=2` to fix the
  number.
- **Cycles are followed.** The peaks are found on `reference_cycle` (default:
  the first cycle you ask for). Every other cycle starts from its
  neighbour's result with the same number of peaks, so peak 1 is the same
  peak in every cycle. `track=False` fits each half-cycle on its own.

Read `report` before `peaks`. `identifiable=False` means the peaks in that
half-cycle mostly describe each other, however small the residual is.
`restarted=True` means the neighbour's result was a poor start and the fit
was redone. A half-cycle with too few points has `n_peaks` 0 and a `message`.

Units follow the capacity curve: with gravimetric capacity in mAh/g, `area`
is in mAh/g and the curves in mAh/g per volt. `area_in_window` is the part of
the peak inside the measured voltage window; use it when a broad peak runs
past a cut-off voltage. Peak areas are empirical: they are not phase
fractions.

To draw the fit over the data, compute dQ/dV in the same units:

```python
data = ica.dqdv(c, cycles=5, direction="charge", normalize=False)
model = fit.curves[(fit.curves.cycle == 5) & (fit.curves.component == "model")]
```

One half-cycle as arrays, without a cell:
[`fit_half_cycle`][cellpy.ica_fit.fit_half_cycle]`(voltage, capacity)`.

## See also

- [Tutorial notebook](../examples/04_incremental_capacity_analysis.md)
- [ICA / DVA API](../api/ica.md) — includes peak fitting
- [Collect](../api/collect.md) — `collect_ica` / `collect_dva`
- [2.0 → 2.1 migration](../getting_started/migration_v2.0_to_2.1.md) — removed 1.x helpers
