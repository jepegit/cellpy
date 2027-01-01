"""Automatic peak fitting for incremental capacity analysis (dQ/dV).

```python
from cellpy import ica

fit = ica.fit_peaks(c, cycles=range(2, 18), direction="charge")
fit.peaks    # one row per peak: center, area, fwhm, each with a standard error
fit.curves   # the fitted model and its parts, ready to plot over ica.dqdv(c)
fit.report   # one row per half-cycle: peak count, residual, flags
```

The model is a constant dQ/dV background plus a sum of pseudo-Voigt peaks. It
can be fitted in two domains:

- `"capacity"` (default): a peak in dQ/dV is a smooth step in Q(V), so the
  *integrated* model is fitted to the measured capacity curve. The data are
  never differentiated or smoothed, and the standard errors are realistic.
- `"dqdv"`: the model is fitted to the curve from
  [`transform_half_cycle`][cellpy.ica.transform_half_cycle]. Smoothing makes
  neighbouring points depend on each other, so the standard errors come out
  too small.

The number of peaks is found by adding one peak at a time where the residual
is tallest. A peak is kept when the fit improves clearly (BIC) *and* every
peak area in the larger model is still well determined. A low residual alone
does not mean the peaks are real: without the second test the count grows
until the peaks only describe each other.

Peak areas are empirical. They say how much capacity the model puts in each
peak, not how much of a phase there is.

For the delithiation of silicon there is also a named model,
[`fit_silicon_delithiation`][cellpy.ica_fit.fit_silicon_delithiation]: two
phases, each a skewed pseudo-Voigt, with the capacity of each phase and the
"reservoir" as results.

Needs `lmfit` (`pip install cellpy[fit]`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import numpy as np
import pandas as pd
from scipy.ndimage import gaussian_filter1d
from scipy.special import erf, ndtr, owens_t

from cellpy import ica

logger = logging.getLogger(__name__)

__all__ = [
    "HalfCycleFit",
    "IcaFitOptions",
    "IcaFitResult",
    "PEAK_COLS",
    "REPORT_COLS",
    "CURVE_COLS",
    "SILICON_PHASE_COLS",
    "SILICON_REPORT_COLS",
    "SiliconFit",
    "SiliconFitResult",
    "fit_half_cycle",
    "fit_peaks",
    "fit_silicon_delithiation",
    "fit_silicon_half_cycle",
    "silicon_delithiation_capacity",
    "pseudo_voigt",
    "pseudo_voigt_integral",
]

#: Columns of [`IcaFitResult.peaks`][cellpy.ica_fit.IcaFitResult].
PEAK_COLS = (
    "cycle",
    "direction",
    "peak",
    "center",
    "center_se",
    "area",
    "area_se",
    "area_in_window",
    "fwhm",
    "fwhm_se",
    "eta",
    "identifiable",
)

#: Columns of [`IcaFitResult.report`][cellpy.ica_fit.IcaFitResult].
REPORT_COLS = (
    "cycle",
    "direction",
    "n_points",
    "n_peaks",
    "background",
    "rms_residual",
    "bic",
    "identifiable",
    "restarted",
    "message",
)

#: Columns of [`IcaFitResult.curves`][cellpy.ica_fit.IcaFitResult].
CURVE_COLS = ("cycle", "direction", "voltage", "component", "dqdv")

_SIGMA_TO_FWHM = 2.0 * np.sqrt(2.0 * np.log(2.0))
_PEAK_PARAMETERS = ("center", "area", "fwhm", "eta")
#: Smoothing (FWHM, volts) of the rough dQ/dV that is only used for start values.
_START_VALUE_SMOOTHING = 0.01
_START_VALUE_GRID = 400


def _import_lmfit():
    try:
        import lmfit
    except ImportError as error:  # pragma: no cover - depends on the install
        raise ImportError("Peak fitting needs lmfit. Install it with: pip install cellpy[fit]") from error
    return lmfit


# ---------------------------------------------------------------------------
# options
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IcaFitOptions:
    """The complete recipe for one peak fit.

    Attributes:
        domain: `"capacity"` fits the integrated model to the measured Q(V)
            curve. `"dqdv"` fits the model to the differentiated curve.
        n_peaks: Fixed number of peaks. `None` finds the number.
        max_peaks: Upper limit when the number is found automatically.
        min_bic_gain: A further peak must lower the Bayesian information
            criterion by at least this much.
        max_relative_area_error: A further peak is only kept when every peak
            area in the larger model has a relative standard error below this.
            The same limit sets the `identifiable` flag.
        fwhm_min: Lower bound on the peak width (full width at half maximum),
            in volts.
        fwhm_max: Upper bound on the peak width, in volts. A peak that ends on
            this bound is treated as background and makes the fit not
            identifiable.
        track: With several cycles, find the peaks on `reference_cycle` and
            start every other cycle from its neighbour's result with the same
            number of peaks. `False` fits every half-cycle on its own.
        reference_cycle: The cycle the peaks are found on when `track` is on.
            `None` uses the first cycle of the request. Pick a cycle that is
            typical for the cell; a formation cycle seldom is.
        min_points: Half-cycles with fewer points are reported and skipped.
        ica: The [`IcaOptions`][cellpy.ica.IcaOptions] that make the curve for
            `domain="dqdv"`. The default keeps physical units
            (`normalize=False`).
    """

    domain: Literal["capacity", "dqdv"] = "capacity"
    n_peaks: int | None = None
    max_peaks: int = 5
    min_bic_gain: float = 10.0
    max_relative_area_error: float = 0.3
    fwhm_min: float = 0.005
    fwhm_max: float = 0.5
    track: bool = True
    reference_cycle: int | None = None
    min_points: int = 30
    ica: ica.IcaOptions = field(default_factory=lambda: ica.IcaOptions(normalize=False))

    def __post_init__(self) -> None:
        if self.domain not in ("capacity", "dqdv"):
            raise ValueError(f"domain must be 'capacity' or 'dqdv', got {self.domain!r}")
        if self.n_peaks is not None and self.n_peaks < 1:
            raise ValueError(f"n_peaks must be >= 1 or None, got {self.n_peaks}")
        if self.max_peaks < 1:
            raise ValueError(f"max_peaks must be >= 1, got {self.max_peaks}")
        if not 0 < self.fwhm_min < self.fwhm_max:
            raise ValueError(f"need 0 < fwhm_min < fwhm_max, got {self.fwhm_min} and {self.fwhm_max}")
        if self.max_relative_area_error <= 0:
            raise ValueError(f"max_relative_area_error must be > 0, got {self.max_relative_area_error}")
        if self.ica.normalize:
            raise ValueError(
                "the IcaOptions used for peak fitting must have normalize=False, " "so that peak areas are capacities"
            )

    def replace(self, **overrides: Any) -> "IcaFitOptions":
        """Return a copy with *overrides* applied (validated)."""
        unknown = set(overrides) - set(self.__dataclass_fields__)
        if unknown:
            raise TypeError(
                f"unknown IcaFitOptions field(s): {', '.join(sorted(unknown))}. "
                f"Valid fields: {', '.join(sorted(self.__dataclass_fields__))}"
            )
        return replace(self, **overrides)


# ---------------------------------------------------------------------------
# the peak model
# ---------------------------------------------------------------------------


def pseudo_voigt(voltage, center, fwhm, eta):
    """Unit-area pseudo-Voigt peak (`eta=0` is a Gaussian, `eta=1` a Lorentzian)."""
    sigma, gamma = fwhm / _SIGMA_TO_FWHM, fwhm / 2.0
    gauss = np.exp(-0.5 * ((voltage - center) / sigma) ** 2) / (sigma * np.sqrt(2 * np.pi))
    lorentz = gamma / np.pi / ((voltage - center) ** 2 + gamma**2)
    return (1 - eta) * gauss + eta * lorentz


def pseudo_voigt_integral(voltage, center, fwhm, eta):
    """Integral of [`pseudo_voigt`][cellpy.ica_fit.pseudo_voigt] from minus infinity to *voltage*."""
    sigma, gamma = fwhm / _SIGMA_TO_FWHM, fwhm / 2.0
    gauss = 0.5 * (1 + erf((voltage - center) / (sigma * np.sqrt(2))))
    lorentz = 0.5 + np.arctan((voltage - center) / gamma) / np.pi
    return (1 - eta) * gauss + eta * lorentz


def _peak_shape(params, number):
    return [params[f"p{number}_{name}"].value for name in ("center", "fwhm", "eta")]


def _model_dqdv(params, x, n_peaks):
    """Background plus peaks, in dQ/dV units."""
    out = np.full(len(x), params["background"].value, dtype=float)
    for number in range(n_peaks):
        out += params[f"p{number}_area"].value * pseudo_voigt(x, *_peak_shape(params, number))
    return out


def _model_capacity(params, x, n_peaks):
    """The same model integrated over the abscissa, in capacity units."""
    out = params["offset"].value + params["background"].value * (x - x.min())
    for number in range(n_peaks):
        out = out + params[f"p{number}_area"].value * pseudo_voigt_integral(x, *_peak_shape(params, number))
    return out


# ---------------------------------------------------------------------------
# one half-cycle
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Curve:
    """What the optimiser sees: `y` against the internal abscissa `x`.

    `x` is the voltage, mirrored (`x = -voltage`) when the capacity grows
    towards lower voltage, so that every curve looks like a charge. `grid` and
    `target` are an even grid in `x` with a dQ/dV curve on it; they are used
    to find where the next peak should start.
    """

    x: np.ndarray
    y: np.ndarray
    grid: np.ndarray
    target: np.ndarray
    mirrored: bool

    @property
    def voltage_window(self) -> tuple[float, float]:
        low, high = float(self.x.min()), float(self.x.max())
        return (-high, -low) if self.mirrored else (low, high)


def _rough_dqdv(x, capacity):
    """Smoothed dQ/dV on an even grid. Only used to find start values."""
    order = np.argsort(x)
    grid = np.linspace(x.min(), x.max(), _START_VALUE_GRID)
    step = grid[1] - grid[0]
    derivative = np.gradient(np.interp(grid, x[order], capacity[order]), step)
    return grid, gaussian_filter1d(derivative, _START_VALUE_SMOOTHING / step / _SIGMA_TO_FWHM)


def _prepare_curve(voltage, capacity, options: IcaFitOptions) -> _Curve:
    voltage = np.asarray(voltage, dtype=float)
    capacity = np.asarray(capacity, dtype=float)
    keep = np.isfinite(voltage) & np.isfinite(capacity)
    voltage, capacity = voltage[keep], capacity[keep]

    # Does the capacity grow towards higher or lower voltage?
    order = np.argsort(capacity)
    mirrored = voltage[order[-1]] < voltage[order[0]]
    x = -voltage if mirrored else voltage

    if options.domain == "capacity":
        grid, target = _rough_dqdv(x, capacity)
        return _Curve(x, capacity, grid, target, mirrored)

    result = ica.transform_half_cycle(voltage, capacity, options.ica)
    curve_voltage, dqdv = np.asarray(result.x, float), np.asarray(result.y, float)
    keep = np.isfinite(curve_voltage) & np.isfinite(dqdv)
    curve_x = -curve_voltage[keep] if mirrored else curve_voltage[keep]
    dqdv = np.abs(dqdv[keep])
    order = np.argsort(curve_x)
    return _Curve(curve_x[order], dqdv[order], curve_x[order], dqdv[order], mirrored)


@dataclass
class HalfCycleFit:
    """The fit of one half-cycle.

    Attributes:
        n_peaks: Number of peaks in the model.
        peaks: One dict per peak, sorted by voltage, with `center`,
            `center_se`, `area`, `area_se`, `area_in_window`, `fwhm`,
            `fwhm_se` and `eta`. `area_in_window` is the part of the peak
            inside the measured voltage window.
        background: The constant dQ/dV background.
        rms_residual: Root mean square of the residual, in capacity units for
            `domain="capacity"` and in dQ/dV units for `domain="dqdv"`.
        bic: Bayesian information criterion of the fit.
        identifiable: Whether every peak area is well determined and no width
            sits on its upper bound.
        restarted: Whether the fit was redone from new start values because
            the first attempt was not identifiable.
        voltage_window: Lowest and highest voltage of the data.
        result: The `lmfit` result, for a closer look.
    """

    n_peaks: int
    peaks: list[dict[str, float]]
    background: float
    rms_residual: float
    bic: float
    identifiable: bool
    restarted: bool
    voltage_window: tuple[float, float]
    result: Any = field(repr=False)

    def start_values(self) -> list[tuple[float, float, float]]:
        """`(center, area, fwhm)` of every peak, to start another fit from."""
        return [(peak["center"], peak["area"], peak["fwhm"]) for peak in self.peaks]

    def model(self, voltage) -> dict[str, np.ndarray]:
        """The fitted dQ/dV at *voltage*: `model`, `background` and `peak_1`, `peak_2`, ..."""
        voltage = np.asarray(voltage, dtype=float)
        parts = {"background": np.full(len(voltage), self.background)}
        for number, peak in enumerate(self.peaks, start=1):
            parts[f"peak_{number}"] = peak["area"] * pseudo_voigt(voltage, peak["center"], peak["fwhm"], peak["eta"])
        return {"model": np.sum(list(parts.values()), axis=0), **parts}


def _value_or_nan(value) -> float:
    return float("nan") if value is None else float(value)


def _peaks_from_params(params, n_peaks, curve: _Curve) -> list[dict[str, float]]:
    low, high = curve.voltage_window
    peaks = []
    for number in range(n_peaks):
        values = {name: params[f"p{number}_{name}"] for name in _PEAK_PARAMETERS}
        center = -values["center"].value if curve.mirrored else values["center"].value
        fwhm, eta, area = values["fwhm"].value, values["eta"].value, values["area"].value
        share_in_window = pseudo_voigt_integral(high, center, fwhm, eta) - pseudo_voigt_integral(low, center, fwhm, eta)
        peaks.append(
            {
                "center": float(center),
                "center_se": _value_or_nan(values["center"].stderr),
                "area": float(area),
                "area_se": _value_or_nan(values["area"].stderr),
                "area_in_window": float(area * share_in_window),
                "fwhm": float(fwhm),
                "fwhm_se": _value_or_nan(values["fwhm"].stderr),
                "eta": float(eta),
            }
        )
    return sorted(peaks, key=lambda peak: peak["center"])


def _is_identifiable(peaks, options: IcaFitOptions) -> bool:
    for peak in peaks:
        relative_error = peak["area_se"] / peak["area"] if peak["area"] > 0 else np.inf
        if not relative_error <= options.max_relative_area_error:  # also catches NaN
            return False
        if peak["fwhm"] > 0.98 * options.fwhm_max:
            return False
    return True


def _fit_with_start(curve: _Curve, start, options: IcaFitOptions) -> HalfCycleFit:
    """Least-squares fit of `len(start)` peaks. `start` holds `(center, area, fwhm)` in volts."""
    lmfit = _import_lmfit()
    x, y = curve.x, curve.y
    params = lmfit.Parameters()
    params.add("background", value=0.0, min=0)
    if options.domain == "capacity":
        params.add("offset", value=float(y[np.argmin(x)]))
    for number, (center, area, fwhm) in enumerate(start):
        center_x = -center if curve.mirrored else center
        params.add(f"p{number}_center", value=center_x, min=x.min() - 0.05, max=x.max() + 0.05)
        params.add(f"p{number}_area", value=max(area, 1e-9), min=0)
        params.add(
            f"p{number}_fwhm",
            value=float(np.clip(fwhm, options.fwhm_min, options.fwhm_max)),
            min=options.fwhm_min,
            max=options.fwhm_max,
        )
        params.add(f"p{number}_eta", value=0.2, min=0, max=1)

    model = _model_capacity if options.domain == "capacity" else _model_dqdv
    n_peaks = len(start)
    result = lmfit.minimize(lambda p: model(p, x, n_peaks) - y, params, method="least_squares")

    residual_sum = float(np.sum(result.residual**2))
    peaks = _peaks_from_params(result.params, n_peaks, curve)
    return HalfCycleFit(
        n_peaks=n_peaks,
        peaks=peaks,
        background=float(result.params["background"].value),
        rms_residual=float(np.sqrt(residual_sum / len(y))),
        bic=float(len(y) * np.log(residual_sum / len(y)) + result.nvarys * np.log(len(y))),
        identifiable=_is_identifiable(peaks, options),
        restarted=False,
        voltage_window=curve.voltage_window,
        result=result,
    )


def _guess_next_peak(curve: _Curve, fit: HalfCycleFit | None) -> tuple[float, float, float]:
    """`(center, area, fwhm)` of the tallest feature the current model does not explain."""
    residual = curve.target.copy()
    if fit is not None:
        residual -= _model_dqdv(fit.result.params, curve.grid, fit.n_peaks)
    top = int(np.argmax(residual))
    low = high = top
    while low > 0 and residual[low - 1] > residual[top] / 2:
        low -= 1
    while high < len(curve.grid) - 1 and residual[high + 1] > residual[top] / 2:
        high += 1
    fwhm = float(np.clip(curve.grid[high] - curve.grid[low], 0.02, 0.3))
    center = float(curve.grid[top])
    # 1.06 * height * fwhm is the area of a Gaussian
    return (-center if curve.mirrored else center), float(residual[top] * fwhm * 1.06), fwhm


def _fit_growing(curve: _Curve, options: IcaFitOptions) -> HalfCycleFit:
    """Add peaks one at a time, each where the residual is tallest.

    With `n_peaks` set, stop at that count. Otherwise keep a peak only while
    the BIC improves and the larger model stays identifiable.
    """
    best = _fit_with_start(curve, [_guess_next_peak(curve, None)], options)
    while best.n_peaks < (options.n_peaks or options.max_peaks):
        trial = _fit_with_start(curve, best.start_values() + [_guess_next_peak(curve, best)], options)
        if options.n_peaks is None:
            too_little_gain = best.bic - trial.bic < options.min_bic_gain
            if too_little_gain or not trial.identifiable:
                break
        best = trial
    return best


def fit_half_cycle(
    voltage,
    capacity,
    options: IcaFitOptions | None = None,
    *,
    start: list[tuple[float, float, float]] | None = None,
) -> HalfCycleFit:
    """Fit peaks to one half-cycle given as arrays.

    Args:
        voltage: Voltage of the half-cycle.
        capacity: Capacity of the half-cycle, starting near zero and growing.
        options: An [`IcaFitOptions`][cellpy.ica_fit.IcaFitOptions].
        start: `(center, area, fwhm)` for every peak. When given, the number
            of peaks is `len(start)` and no peaks are searched for. If that
            fit is not identifiable, it is redone once from start values found
            on this curve, and the better of the two is returned.

    Returns:
        A [`HalfCycleFit`][cellpy.ica_fit.HalfCycleFit].

    Raises:
        ValueError: If the half-cycle has fewer than `options.min_points` points.
    """
    options = options or IcaFitOptions()
    curve = _prepare_curve(voltage, capacity, options)
    if len(curve.x) < options.min_points:
        raise ValueError(f"half-cycle has {len(curve.x)} usable points, need {options.min_points}")
    if start is None:
        return _fit_growing(curve, options)

    fit = _fit_with_start(curve, start, options)
    if fit.identifiable:
        return fit
    again = _fit_growing(curve, options.replace(n_peaks=len(start)))
    better = again if (again.identifiable or again.bic < fit.bic) else fit
    better.restarted = True
    return better


# ---------------------------------------------------------------------------
# many half-cycles
# ---------------------------------------------------------------------------


@dataclass
class IcaFitResult:
    """What [`fit_peaks`][cellpy.ica_fit.fit_peaks] returns.

    Attributes:
        peaks: One row per fitted peak, columns
            `PEAK_COLS`. Peaks are numbered from 1
            by rising voltage within each half-cycle.
        curves: The fitted dQ/dV in long format, columns
            `CURVE_COLS`. `component` is `model`,
            `background` or `peak_<n>`.
        report: One row per half-cycle, columns
            `REPORT_COLS`. `message` says why a
            half-cycle has no fit.
        fits: The [`HalfCycleFit`][cellpy.ica_fit.HalfCycleFit] of every
            fitted half-cycle, keyed by `(cycle, direction)`.
        options: The options used.
    """

    peaks: pd.DataFrame
    curves: pd.DataFrame
    report: pd.DataFrame
    fits: dict[tuple[int, str], HalfCycleFit] = field(repr=False)
    options: IcaFitOptions

    def plot(self, source=None, **kwargs):
        """Draw the model and its peaks over the measured dQ/dV of *source*, one panel per half-cycle.

        See [`plot_fit`][cellpy.ica_fit_plot.plot_fit].
        """
        from cellpy.ica_fit_plot import plot_fit

        return plot_fit(self, source, **kwargs)

    def plot_peaks(self, **kwargs):
        """Draw centre and area of every peak against cycle number.

        See [`plot_peaks`][cellpy.ica_fit_plot.plot_peaks].
        """
        from cellpy.ica_fit_plot import plot_peaks

        return plot_peaks(self.peaks, **kwargs)


def _fit_in_order(half_cycles, options: IcaFitOptions):
    """Fit the half-cycles of one direction. Returns `{cycle: fit or error message}`."""
    outcomes: dict[int, HalfCycleFit | str] = {}

    def fit_one(half_cycle, start):
        try:
            outcomes[half_cycle.cycle] = fit_half_cycle(half_cycle.voltage, half_cycle.capacity, options, start=start)
        except ValueError as error:
            outcomes[half_cycle.cycle] = str(error)
        outcome = outcomes[half_cycle.cycle]
        return outcome if isinstance(outcome, HalfCycleFit) else None

    if not options.track:
        for half_cycle in half_cycles:
            fit_one(half_cycle, None)
        return outcomes

    cycles = [half_cycle.cycle for half_cycle in half_cycles]
    reference = options.reference_cycle if options.reference_cycle in cycles else cycles[0]
    position = cycles.index(reference)
    reference_fit = fit_one(half_cycles[position], None)
    # walk away from the reference cycle in both directions
    for walk in (half_cycles[position + 1 :], half_cycles[:position][::-1]):
        previous = reference_fit
        for half_cycle in walk:
            start = previous.start_values() if previous else None
            previous = fit_one(half_cycle, start) or previous
    return outcomes


def _frames_from_outcomes(half_cycles, outcomes, n_curve_points):
    peak_rows, curve_frames, report_rows = [], [], []
    for half_cycle in half_cycles:
        key = {"cycle": half_cycle.cycle, "direction": half_cycle.direction}
        outcome = outcomes[(half_cycle.cycle, half_cycle.direction)]
        n_points = int(np.isfinite(half_cycle.voltage).sum())
        if not isinstance(outcome, HalfCycleFit):
            report_rows.append({**key, "n_points": n_points, "n_peaks": 0, "message": outcome})
            continue
        report_rows.append(
            {
                **key,
                "n_points": n_points,
                "n_peaks": outcome.n_peaks,
                "background": outcome.background,
                "rms_residual": outcome.rms_residual,
                "bic": outcome.bic,
                "identifiable": outcome.identifiable,
                "restarted": outcome.restarted,
                "message": "",
            }
        )
        for number, peak in enumerate(outcome.peaks, start=1):
            peak_rows.append({**key, "peak": number, **peak, "identifiable": outcome.identifiable})
        voltage = np.linspace(*outcome.voltage_window, n_curve_points)
        for component, values in outcome.model(voltage).items():
            curve_frames.append(pd.DataFrame({**key, "voltage": voltage, "component": component, "dqdv": values}))

    peaks = pd.DataFrame(peak_rows, columns=list(PEAK_COLS))
    report = pd.DataFrame(report_rows, columns=list(REPORT_COLS))
    curves = pd.concat(curve_frames, ignore_index=True) if curve_frames else pd.DataFrame(columns=list(CURVE_COLS))
    return peaks, curves, report


def fit_peaks(
    source,
    cycles=None,
    direction: str = ica.CHARGE,
    options: IcaFitOptions | None = None,
    *,
    cycle_mode: str | None = None,
    n_curve_points: int = 400,
    **overrides,
) -> IcaFitResult:
    """Fit peaks to the incremental capacity of one or more cycles.

    Args:
        source: A `CellpyCell`, a curve frame from
            `get_cap(categorical_column=True, label_cycle_number=True)`, or a
            `(voltage, capacity)` pair of arrays.
        cycles: Cycle number or list of cycle numbers. `None` fits all.
        direction: `"charge"`, `"discharge"` or `"both"`. With `"both"` the
            two directions are fitted separately.
        options: An [`IcaFitOptions`][cellpy.ica_fit.IcaFitOptions].
        cycle_mode: Overrides the cell's own `cycle_mode`, which decides
            whether the first half-cycle of each cycle is a charge or a
            discharge.
        n_curve_points: Number of voltage points per half-cycle in `curves`.
        **overrides: Individual [`IcaFitOptions`][cellpy.ica_fit.IcaFitOptions]
            fields, for the common case of changing one thing.

    Returns:
        An [`IcaFitResult`][cellpy.ica_fit.IcaFitResult].

    Examples:
        >>> fit = fit_peaks(c, cycles=[2, 3, 4], direction="charge")
        >>> fit.peaks[["cycle", "peak", "center", "area", "fwhm"]]
        >>> fit = fit_peaks(c, cycles=2, n_peaks=2, domain="dqdv")
    """
    if direction not in (ica.CHARGE, ica.DISCHARGE, ica.BOTH):
        raise ValueError(f"direction must be {ica.CHARGE!r}, {ica.DISCHARGE!r} or {ica.BOTH!r}, " f"got {direction!r}")
    options = options or IcaFitOptions()
    if overrides:
        options = options.replace(**overrides)

    half_cycles, _ = ica._resolve_source(source, cycles, direction, cycle_mode, None)
    half_cycles = sorted(half_cycles, key=lambda half_cycle: half_cycle.cycle)

    outcomes: dict[tuple[int, str], HalfCycleFit | str] = {}
    for label in (ica.CHARGE, ica.DISCHARGE):
        selected = [half_cycle for half_cycle in half_cycles if half_cycle.direction == label]
        if selected:
            for cycle, outcome in _fit_in_order(selected, options).items():
                outcomes[(cycle, label)] = outcome

    peaks, curves, report = _frames_from_outcomes(half_cycles, outcomes, n_curve_points)
    not_fitted = report.loc[report["n_peaks"] == 0]
    if len(not_fitted):
        logger.warning("%d of %d half-cycles could not be fitted; see the report", len(not_fitted), len(report))
    fits = {key: value for key, value in outcomes.items() if isinstance(value, HalfCycleFit)}
    return IcaFitResult(peaks=peaks, curves=curves, report=report, fits=fits, options=options)


# ---------------------------------------------------------------------------
# the silicon delithiation model
# ---------------------------------------------------------------------------

#: Columns of [`SiliconFitResult.phases`][cellpy.ica_fit.SiliconFitResult].
SILICON_PHASE_COLS = (
    "cycle",
    "phase",
    "capacity",
    "capacity_se",
    "share",
    "center",
    "center_se",
    "scale",
    "scale_se",
    "skew",
    "skew_se",
    "hwhm",
    "hwhm_se",
    "weight",
    "weight_se",
)

#: Columns of [`SiliconFitResult.report`][cellpy.ica_fit.SiliconFitResult].
SILICON_REPORT_COLS = (
    "cycle",
    "n_points",
    "capacity_measured",
    "capacity_model",
    "capacity_model_se",
    "reservoir",
    "reservoir_fraction",
    "capacity_above_window",
    "rms_residual",
    "max_residual_fraction",
    "at_bound",
    "message",
)

_SILICON_PHASES = ("I", "II")
#: One row per parameter of a phase: name, start value (phase I, phase II), lower and upper bound.
#: The centres are the positions given in the paper. The capacity starts at the
#: share of the measured capacity that full conversion Li3.5Si -> Li2Si -> Si gives.
_SILICON_PARAMETERS = (
    ("capacity", (1.5 / 3.5, 2.0 / 3.5), 0.0, np.inf),
    ("center", (0.30, 0.48), 0.0, 1.5),
    ("scale", (0.06, 0.06), 1e-3, 1.0),
    ("skew", (1.0, 1.0), -30.0, 30.0),
    ("hwhm", (0.02, 0.02), 1e-3, 1.0),
    ("weight", (0.7, 0.5), 0.0, 1.0),
)
_SILICON_PARAMETER_NAMES = tuple(row[0] for row in _SILICON_PARAMETERS)
#: The fit can end in different places from different start values, so it is
#: started from each of these (changes to the defaults above, the same for
#: both phases unless a pair is given) and the lowest residual is kept.
_SILICON_STARTS: tuple[tuple[dict[str, float], dict[str, float]], ...] = (
    ({}, {}),
    ({"scale": 0.15, "skew": 5.0, "weight": 1.0}, {"scale": 0.15, "skew": 5.0}),
    ({"scale": 0.15}, {"scale": 0.15}),
)
#: A fit that has not converged by now is on its way to a poor result.
_SILICON_MAX_EVALUATIONS = 2000


def _silicon_parts(voltage, center, scale, skew, hwhm):
    """Cumulative skew-Gaussian and Lorentzian part of one phase, each from 0 to 1."""
    z = (voltage - center) / scale
    skew_gaussian = ndtr(z) - 2 * owens_t(z, skew)
    lorentzian = np.arctan((voltage - center) / hwhm) / np.pi + 0.5
    return skew_gaussian, lorentzian


def silicon_delithiation_capacity(voltage, phases) -> np.ndarray:
    """Capacity against voltage for the delithiation of silicon.

    The empirical function of Huld et al., Batteries 2023, 9, 251, equation 1:
    every phase is a step in Q(V) made of a cumulative skew-Gaussian (weight
    `weight`) and a cumulative Lorentzian (weight `1 - weight`) at the same
    position.

    The skew-Gaussian is the skew-normal distribution (as in `scipy.stats`),
    with `scale` as its scale. Equation 1 as printed has a factor of the square
    root of two in the second (Owen's T) term that the skew-normal
    distribution does not have.

    Args:
        voltage: Voltage, in volts.
        phases: One mapping per phase with `capacity`, `center`, `scale`,
            `skew`, `hwhm` and `weight`.
    """
    voltage = np.asarray(voltage, dtype=float)
    total = np.zeros(len(voltage))
    for phase in phases:
        skew_gaussian, lorentzian = _silicon_parts(
            voltage, phase["center"], phase["scale"], phase["skew"], phase["hwhm"]
        )
        total += phase["capacity"] * (phase["weight"] * skew_gaussian + (1 - phase["weight"]) * lorentzian)
    return total


@dataclass
class SiliconFit:
    """The silicon delithiation fit of one half-cycle.

    Attributes:
        phases: One dict per phase (I: Li3.5Si to Li2Si, II: Li2Si to Si) with
            `capacity`, `center`, `scale`, `skew`, `hwhm`, `weight`, the
            standard error of each (`capacity_se`, ...) and `share`, the
            phase's part of `capacity_model`.
        capacity_measured: Capacity of the half-cycle.
        capacity_model: Sum of the phase capacities.
        capacity_model_se: Standard error of `capacity_model`.
        reservoir: `capacity_model - capacity_measured`, as in the paper.
        capacity_above_window: The part of `capacity_model` above the highest
            voltage: what the model says is still in the electrode at the end
            of the step. The rest of the reservoir lies below the first
            voltage.
        rms_residual: Root mean square of the residual, in capacity units.
        max_residual_fraction: Largest residual as a fraction of
            `capacity_measured`.
        at_bound: Names of parameters that ended on a bound. A weight of 0
            or 1 is common (the phase then has only one of its two parts);
            the unused part is held at its start value and has no standard error. Any
            other name is a warning.
        voltage_window: Lowest and highest voltage of the data.
        result: The `lmfit` result, for a closer look.
    """

    phases: list[dict[str, float]]
    capacity_measured: float
    capacity_model: float
    capacity_model_se: float
    reservoir: float
    capacity_above_window: float
    rms_residual: float
    max_residual_fraction: float
    at_bound: list[str]
    voltage_window: tuple[float, float]
    result: Any = field(repr=False)

    def start_values(self) -> list[dict[str, float]]:
        """The fitted parameters of every phase, to start another fit from."""
        return [{name: phase[name] for name in _SILICON_PARAMETER_NAMES} for phase in self.phases]

    def capacity(self, voltage) -> np.ndarray:
        """The fitted capacity at *voltage*."""
        return silicon_delithiation_capacity(voltage, self.phases)

    def model(self, voltage) -> dict[str, np.ndarray]:
        """The fitted dQ/dV at *voltage*.

        Keys: `model`, and for every phase `phase_I` (the whole phase),
        `phase_I_skew_gaussian` and `phase_I_lorentzian` (its two parts).
        """
        voltage = np.asarray(voltage, dtype=float)
        parts: dict[str, np.ndarray] = {}
        total = np.zeros(len(voltage))
        for label, phase in zip(_SILICON_PHASES, self.phases, strict=True):
            z = (voltage - phase["center"]) / phase["scale"]
            skew_normal_density = np.sqrt(2 / np.pi) * np.exp(-0.5 * z**2) * ndtr(phase["skew"] * z) / phase["scale"]
            skew_gaussian = phase["capacity"] * phase["weight"] * skew_normal_density
            lorentzian = (
                phase["capacity"]
                * (1 - phase["weight"])
                * (phase["hwhm"] / np.pi / ((voltage - phase["center"]) ** 2 + phase["hwhm"] ** 2))
            )
            parts[f"phase_{label}"] = skew_gaussian + lorentzian
            parts[f"phase_{label}_skew_gaussian"] = skew_gaussian
            parts[f"phase_{label}_lorentzian"] = lorentzian
            total += skew_gaussian + lorentzian
        return {"model": total, **parts}


def _silicon_phases_from_params(params) -> list[dict[str, float]]:
    return [{name: params[f"{label}_{name}"].value for name in _SILICON_PARAMETER_NAMES} for label in _SILICON_PHASES]


def _sum_standard_error(result, names) -> float:
    """Standard error of the sum of the parameters *names*, from the covariance matrix."""
    if result.covar is None:
        return float("nan")
    index = [result.var_names.index(name) for name in names]
    return float(np.sqrt(result.covar[np.ix_(index, index)].sum()))


def _silicon_fit_once(lmfit, voltage, capacity, measured, start, zero_at_start):
    params = lmfit.Parameters()
    for number, label in enumerate(_SILICON_PHASES):
        for name, defaults, low, high in _SILICON_PARAMETERS:
            default = defaults[number] * measured if name == "capacity" else defaults[number]
            value = float(np.clip(start[number].get(name, default), low, high))
            params.add(f"{label}_{name}", value=value, min=low, max=high)
    first = np.argmin(voltage)

    def residual(p):
        model = silicon_delithiation_capacity(voltage, _silicon_phases_from_params(p))
        return model - (model[first] if zero_at_start else 0.0) - capacity

    result = lmfit.minimize(residual, params, method="least_squares", max_nfev=_SILICON_MAX_EVALUATIONS)
    at_bound = [
        name
        for name, parameter in result.params.items()
        if np.isclose(parameter.value, parameter.min) or np.isclose(parameter.value, parameter.max)
    ]
    # A weight of 0 or 1 leaves one part of the phase without any capacity. Its
    # shape then cannot be determined, and no standard errors can be estimated
    # for the rest. Hold the weight and the unused shape fixed and fit again.
    unused_shape = {1.0: ("hwhm",), 0.0: ("scale", "skew")}
    refit = result.params.copy()
    for label in _SILICON_PHASES:
        weight = refit[f"{label}_weight"]
        if f"{label}_weight" in at_bound:
            weight.set(value=round(weight.value), vary=False)
            for name in unused_shape[weight.value]:
                refit[f"{label}_{name}"].set(value=params[f"{label}_{name}"].value, vary=False)
    if any(not parameter.vary for parameter in refit.values()):
        result = lmfit.minimize(residual, refit, method="least_squares", max_nfev=_SILICON_MAX_EVALUATIONS)
    return result, at_bound


def fit_silicon_half_cycle(
    voltage, capacity, *, start=None, zero_at_start: bool = False, min_points: int = 30
) -> SiliconFit:
    """Fit the silicon delithiation model to one half-cycle given as arrays.

    Args:
        voltage: Voltage of the delithiation step, rising.
        capacity: Capacity of the step, starting near zero and growing.
        start: One mapping per phase with start values for any of `capacity`,
            `center`, `scale`, `skew`, `hwhm` and `weight`. Missing values
            and `None` use the defaults (positions 0.30 V and 0.48 V,
            capacities 43 % and 57 % of the measured capacity). `None` tries
            a few sets of start values and keeps the lowest residual.
        zero_at_start: `False` fits the function as it stands in the paper.
            `True` fits the function minus its own value at the first
            voltage, which is what a capacity counted from the start of the
            step is. See
            [`fit_silicon_delithiation`][cellpy.ica_fit.fit_silicon_delithiation].
        min_points: Fewer usable points raise a `ValueError`.

    Returns:
        A [`SiliconFit`][cellpy.ica_fit.SiliconFit].
    """
    lmfit = _import_lmfit()
    voltage = np.asarray(voltage, dtype=float)
    capacity = np.asarray(capacity, dtype=float)
    keep = np.isfinite(voltage) & np.isfinite(capacity)
    voltage, capacity = voltage[keep], capacity[keep]
    if len(voltage) < min_points:
        raise ValueError(f"half-cycle has {len(voltage)} usable points, need {min_points}")
    if voltage[np.argmax(capacity)] < voltage[np.argmin(capacity)]:
        raise ValueError("the capacity must grow with the voltage (a delithiation step)")
    measured = float(capacity.max() - capacity.min())

    starts = [start] if start is not None else _SILICON_STARTS
    attempts = [_silicon_fit_once(lmfit, voltage, capacity, measured, one, zero_at_start) for one in starts]
    result, at_bound = min(attempts, key=lambda attempt: float(np.sum(attempt[0].residual ** 2)))

    phases = _silicon_phases_from_params(result.params)
    model_capacity = sum(phase["capacity"] for phase in phases)
    for label, phase in zip(_SILICON_PHASES, phases, strict=True):
        for name in _SILICON_PARAMETER_NAMES:
            parameter = result.params[f"{label}_{name}"]
            phase[f"{name}_se"] = _value_or_nan(parameter.stderr) if parameter.vary else float("nan")
        phase["share"] = phase["capacity"] / model_capacity if model_capacity > 0 else float("nan")
    return SiliconFit(
        phases=phases,
        capacity_measured=measured,
        capacity_model=float(model_capacity),
        capacity_model_se=_sum_standard_error(result, [f"{label}_capacity" for label in _SILICON_PHASES]),
        reservoir=float(model_capacity - measured),
        capacity_above_window=float(model_capacity - silicon_delithiation_capacity([voltage.max()], phases)[0]),
        rms_residual=float(np.sqrt(np.mean(result.residual**2))),
        max_residual_fraction=float(np.max(np.abs(result.residual)) / measured),
        at_bound=at_bound,
        voltage_window=(float(voltage.min()), float(voltage.max())),
        result=result,
    )


@dataclass
class SiliconFitResult:
    """What [`fit_silicon_delithiation`][cellpy.ica_fit.fit_silicon_delithiation] returns.

    Attributes:
        phases: One row per cycle and phase, columns `SILICON_PHASE_COLS`.
        report: One row per cycle, columns `SILICON_REPORT_COLS`, with the
            measured and the modelled capacity and the reservoir.
            `reservoir_fraction` is the reservoir divided by the measured
            capacity, `capacity_above_window` the part of the modelled
            capacity above the highest voltage. `message` says why a cycle has no fit.
        curves: The fitted dQ/dV in long format, columns `CURVE_COLS`.
            `component` is `model`, `phase_I`, `phase_II` or one part of a
            phase (`phase_I_skew_gaussian`, `phase_I_lorentzian`, ...).
        fits: The [`SiliconFit`][cellpy.ica_fit.SiliconFit] of every fitted
            cycle, keyed by cycle number.
    """

    phases: pd.DataFrame
    report: pd.DataFrame
    curves: pd.DataFrame
    fits: dict[int, SiliconFit] = field(repr=False)

    def plot(self, source=None, **kwargs):
        """Draw the model and its two phases over the measured dQ/dV of *source*, one panel per cycle.

        See [`plot_fit`][cellpy.ica_fit_plot.plot_fit].
        """
        from cellpy.ica_fit_plot import plot_fit

        return plot_fit(self, source, **kwargs)


def fit_silicon_delithiation(
    source,
    cycles=None,
    *,
    zero_at_start: bool = False,
    min_points: int = 30,
    cycle_mode: str | None = None,
    n_curve_points: int = 400,
) -> SiliconFitResult:
    """Fit the two phases of silicon delithiation to the charge curves of a half-cell.

    The model is the empirical function of Huld et al., "Unravelling the
    (De)lithiation Mechanism of Silicon Anodes with Empirical Fitting",
    Batteries 2023, 9, 251: phase I (Li3.5Si to Li2Si, near 0.3 V) and phase
    II (Li2Si to Si, near 0.48 V), each a skewed pseudo-Voigt, fitted to the
    measured Q(V) of the delithiation step. See
    [`silicon_delithiation_capacity`][cellpy.ica_fit.silicon_delithiation_capacity].
    Every cycle is fitted on its own, from the same sets of start values.

    The reservoir is the modelled capacity minus the measured capacity: the
    part of the two steps that lies outside the voltage window.

    The function runs from zero far below the first voltage, while a measured
    capacity is zero at the first voltage. `zero_at_start=True` takes that
    into account by fitting the function minus its value at the first
    voltage. On curves made from the function itself this gives the phase
    capacities back, where the function as printed is off by several per cent
    of the total. On measured curves it follows the data more closely, but
    the split between the two phases can then become poorly determined: look
    at the standard errors and at how steady the result is from cycle to
    cycle.

    The areas are empirical. A good fit does not prove that the two parts are
    the two phases.

    Args:
        source: A `CellpyCell` of a silicon half-cell, a curve frame from
            `get_cap(categorical_column=True, label_cycle_number=True)`, or a
            `(voltage, capacity)` pair of arrays.
        cycles: Cycle number or list of cycle numbers. `None` fits all.
        zero_at_start: Fit the function minus its value at the first voltage
            (see above). `False` is the function as it stands in the paper.
        min_points: Cycles with fewer points are reported and skipped.
        cycle_mode: Overrides the cell's own `cycle_mode`.
        n_curve_points: Number of voltage points per cycle in `curves`.

    Returns:
        A [`SiliconFitResult`][cellpy.ica_fit.SiliconFitResult].

    Examples:
        >>> fit = fit_silicon_delithiation(c, cycles=range(2, 18))
        >>> fit.report[["cycle", "capacity_measured", "capacity_model", "reservoir_fraction"]]
        >>> fit.phases[["cycle", "phase", "capacity", "share", "center"]]
    """
    half_cycles, _ = ica._resolve_source(source, cycles, ica.CHARGE, cycle_mode, None)
    half_cycles = sorted(half_cycles, key=lambda half_cycle: half_cycle.cycle)

    fits: dict[int, SiliconFit] = {}
    phase_rows, report_rows, curve_frames = [], [], []
    for half_cycle in half_cycles:
        key = {"cycle": half_cycle.cycle}
        n_points = int(np.isfinite(half_cycle.voltage).sum())
        try:
            fit = fit_silicon_half_cycle(
                half_cycle.voltage, half_cycle.capacity, zero_at_start=zero_at_start, min_points=min_points
            )
        except ValueError as error:
            report_rows.append({**key, "n_points": n_points, "message": str(error)})
            continue
        fits[half_cycle.cycle] = fit
        report_rows.append(
            {
                **key,
                "n_points": n_points,
                "capacity_measured": fit.capacity_measured,
                "capacity_model": fit.capacity_model,
                "capacity_model_se": fit.capacity_model_se,
                "reservoir": fit.reservoir,
                "reservoir_fraction": fit.reservoir / fit.capacity_measured,
                "capacity_above_window": fit.capacity_above_window,
                "rms_residual": fit.rms_residual,
                "max_residual_fraction": fit.max_residual_fraction,
                "at_bound": ", ".join(fit.at_bound),
                "message": "",
            }
        )
        for label, phase in zip(_SILICON_PHASES, fit.phases, strict=True):
            phase_rows.append({**key, "phase": label, **phase})
        voltage = np.linspace(*fit.voltage_window, n_curve_points)
        for component, values in fit.model(voltage).items():
            curve_frames.append(
                pd.DataFrame(
                    {**key, "direction": ica.CHARGE, "voltage": voltage, "component": component, "dqdv": values}
                )
            )

    not_fitted = len(half_cycles) - len(fits)
    if not_fitted:
        logger.warning("%d of %d cycles could not be fitted; see the report", not_fitted, len(half_cycles))
    return SiliconFitResult(
        phases=pd.DataFrame(phase_rows, columns=list(SILICON_PHASE_COLS)),
        report=pd.DataFrame(report_rows, columns=list(SILICON_REPORT_COLS)),
        curves=pd.concat(curve_frames, ignore_index=True) if curve_frames else pd.DataFrame(columns=list(CURVE_COLS)),
        fits=fits,
    )
