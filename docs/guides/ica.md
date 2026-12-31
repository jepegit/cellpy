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
`normalize` [`"area"` for ICA, `False` for DVA],
`increment_method` [`"diff"`]. Full list:
[`IcaOptions`][cellpy.ica.IcaOptions].

### Histogram method

By default dQ/dV is made by interpolating the curve and differentiating it
(`increment_method="diff"`). The alternative is to sum the measured charge in
voltage bins and divide by the bin width, like a density of states:

```python
frame = ica.dqdv(
    c,
    cycles=3,
    increment_method="hist",
    voltage_resolution=0.005,  # bin width in volts (this is also the default)
    post_smoothing=False,      # the bins as they are
    normalize=False,           # physical units
)
```

- Every bit of measured charge ends up in one of the bins, so the sum of
  `dqdv` times the bin width is the capacity of the half-cycle.
- It handles a voltage that goes back, from noise or from a second step at
  another current. Differentiating the interpolated curve can then give large
  spikes, also with the wrong sign.
- The charge between two points is shared between the bins they span, so bins
  narrower than the point spacing are not empty. On a curve without reversals
  the two methods therefore agree closely.
- The result depends on the bin width. Bins narrower than the voltage
  resolution of the tester only show that resolution.
- Charge passed at constant voltage (a CV step) lands in the bins at that
  voltage and gives a tall peak at the end of the curve.

<figure markdown>
  ![dQ/dV of one discharge made with both methods: the default method has large spikes of both signs near 3.2 V, the histogram has one small peak there](figures/ica_hist_vs_diff.png){ loading=lazy }
  <figcaption>The same full-cell discharge with 5 mV steps and no smoothing. It has two steps: down to 3.0 V, then a second one at lower current, where the voltage is back near 3.2 V. The default method cannot place the charge of the second step (4.5 %). The histogram puts it at 3.2 V, so that peak comes from the test protocol and not from the material.</figcaption>
</figure>

Smoothing (`post_smoothing`, `voltage_fwhm`) and `normalize` work as for
`"diff"` and are on by default. The options for interpolation and
Savitzky-Golay smoothing (`capacity_resolution`, `max_points`,
`interpolation_method`, `pre_smoothing`, `diff_smoothing`) do not apply and
raise a `ValueError`, and so does `dvdq`. `ica_plot` and `collect_ica` accept
the method too.

Thanks to Asbjørn Uvestad, who showed us how to make dQ/dV plots with the
histogram method.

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

### Plot the fit

```python
fit.plot(c)            # model and peaks over the measured dQ/dV, one panel per cycle
fit.plot(c, cycles=[2, 10], parts=False, backend="matplotlib")
fit.plot_peaks()       # centre and area of every peak against cycle number
fit.plot_peaks(quantities=("center", "area", "fwhm"))
```

`fit.plot(c)` draws the dQ/dV of the cell as points (not normalised, so the
units are those of the fit), the model as a solid line and every peak and the
background as dashed lines. Leave out the cell to draw the model alone. In
`plot_peaks` the error bars are one standard error, and fits that are not
identifiable have open markers. Plotly is the default (`cellpy[batch]`);
`backend="matplotlib"` needs `cellpy[plotting-mpl]`. The result of
`fit_silicon_delithiation` has the same `plot(c)`.

To draw it yourself, compute dQ/dV in the same units:

```python
data = ica.dqdv(c, cycles=5, direction="charge", normalize=False)
model = fit.curves[(fit.curves.cycle == 5) & (fit.curves.component == "model")]
```

### Peaks of a whole batch

```python
from cellpy.collect import collect_ica_peaks

peaks = collect_ica_peaks(b, cycles=[2, 10, 50], direction="charge", n_peaks=2)
peaks.data     # the peak columns plus cell, group and sub_group
peaks.plot()   # one line per cell and peak: colour is the cell, marker is the peak
```

Every cell is fitted on its own with the same recipe. Without `n_peaks` the
number of peaks is found per cell, so check the centres before you compare
"peak 2" between cells. Cells with no fitted peak are left out with a warning
(`meta.cells_skipped`). `meta.options["not_identifiable"]` counts the
doubtful fits per cell.

One half-cycle as arrays, without a cell:
[`fit_half_cycle`][cellpy.ica_fit.fit_half_cycle]`(voltage, capacity)`.

## Silicon delithiation

For the delithiation of a silicon half-cell there is a named model, the
empirical function of Huld et al.,
[Batteries 2023, 9, 251](https://doi.org/10.3390/batteries9050251). It has
two phases, I (Li3.5Si to Li2Si, near 0.3 V) and II (Li2Si to Si, near
0.48 V). Each is a skewed pseudo-Voigt: a skew-Gaussian and a Lorentzian at
the same position. The function is fitted to the measured Q(V) of the charge
step.

```python
fit = ica.fit_silicon_delithiation(c, cycles=range(2, 18))

fit.report   # per cycle: capacity_measured, capacity_model, reservoir, residual
fit.phases   # per cycle and phase: capacity, share, center, scale, skew, hwhm, weight (+ _se)
fit.curves   # dQ/dV of the model, of each phase and of each part of a phase
```

- `capacity` is the capacity the model gives a phase, `share` its part of
  `capacity_model` (full conversion would give 43 % and 57 %).
- `reservoir` is `capacity_model - capacity_measured`: the part of the two
  steps outside the voltage window. `capacity_above_window` is the part above
  the end voltage, the lithium the model says is still in the electrode.
- `at_bound` names parameters that ended on a limit. A `weight` of 1 or 0 is
  normal (that phase has no Lorentzian or no skew-Gaussian part). Anything
  else there is a warning.

The function starts from zero far below the first voltage, but a measured
capacity is zero *at* the first voltage. `zero_at_start=True` fits the
function minus its own value at the first voltage. On curves made from the
function itself, only this gives the phase capacities back. On the silicon
cell in the test data it follows the curve three times closer, but the split
between the phases then jumps from cycle to cycle, while the function as
printed gives a steady split. So try both, and trust a split only when it is
steady and its standard errors are small. The default is the function as
printed in the paper.

Every cycle is fitted on its own from three sets of start values, and the
lowest residual is kept. One half-cycle as arrays:
[`fit_silicon_half_cycle`][cellpy.ica_fit.fit_silicon_half_cycle]`(voltage, capacity)`.

## See also

- [Tutorial notebook](../examples/04_incremental_capacity_analysis.md)
- [ICA / DVA API](../api/ica.md) — includes peak fitting
- [Collect](../api/collect.md) — `collect_ica` / `collect_dva`
- [2.0 → 2.1 migration](../getting_started/migration_v2.0_to_2.1.md) — removed 1.x helpers
