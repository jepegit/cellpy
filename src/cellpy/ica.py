"""Incremental capacity analysis (dQ/dV) and differential voltage analysis (dV/dQ).

Two public verbs over one pure core:

```python
from cellpy import ica

frame = ica.dqdv(c)                       # cycle, direction, voltage, capacity, dqdv
frame = ica.dvdq(c, direction="charge")   # cycle, direction, capacity, voltage, dvdq
fit = ica.fit_peaks(c, cycles=[2, 3])     # peaks in dQ/dV (see cellpy.ica_fit)
```

Both are thin wrappers over stateless transform functions
([`transform_half_cycle`][cellpy.ica.transform_half_cycle]) configured by a
single frozen [`IcaOptions`][cellpy.ica.IcaOptions] object: interpolate V(q),
optionally smooth, invert to q(V), differentiate, optionally smooth again,
optionally normalize. With ``increment_method="hist"`` the measured charge is
summed in voltage bins instead, without interpolation or differentiation.

- The output frame is *specced*: always long format, always the same columns,
  with `direction` spelled `"charge"`/`"discharge"`.
- The incremental-capacity column is named `dqdv`.
- Half-cycles that fail are reported, not silently replaced by empty arrays.
- `ica.Converter` and the other pre-2.1 entry points are removed; use
  `dqdv(cell, cycles=, direction=)` + `to_wide()` (see the migration guide and
  `DEPRECATIONS.md`).

scipy stays on this side of the cellpy/cellpycore boundary: cellpycore is
scipy-free, and the ICA math is interpolation and filtering, not frame algebra.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Literal

import numpy as np
import pandas as pd
from scipy.integrate import simpson
from scipy.interpolate import interp1d

# scipy.ndimage.filters is a deprecated alias that already warns on scipy 1.18.
from scipy.ndimage import gaussian_filter1d
from scipy.signal import savgol_filter

from cellpycore.config import CurveCols

from cellpy.config.profiles import normalize_cycle_mode
from cellpy.exceptions import NullData

logger = logging.getLogger(__name__)

# Process-level: BatchICACollector can hit empty half-cycles many times.
_dqdv_half_cycle_warned = False

__all__ = [
    "BOTH",
    "CHARGE",
    "DISCHARGE",
    "DVA_DEFAULTS",
    "GaussianOptions",
    "HalfCycleResult",
    "ICA_COLS",
    "IcaCols",
    "IcaOptions",
    "dqdv",
    "dvdq",
    "fit_peaks",
    "fit_silicon_delithiation",
    "index_bounds",
    "to_wide",
    "transform_half_cycle",
    "value_bounds",
]

#: Curve frames from ``get_cap`` use native cellpycore names (#540).
_CCOLS = CurveCols()

#: ``get_cap(categorical_column=True)`` labels the *first* half-cycle -1 and the
#: *last* +1. Which physical direction that is depends on ``cycle_mode``: an
#: anode cell is discharged first, everything else is charged first. The old
#: output frame exposed the raw code and left the reader to work this out.
#:
#: The spelled-out labels are **cell-centric** (decision #591, 2026-07-20):
#: "charge" is the *cell* charging, agreeing with ``get_ccap``/``get_dcap``
#: and the summary's charge/discharge columns. The electrode-centric reading
#: (lithiating the anode as "charging the electrode") can be derived by
#: swapping the labels when ``cycle_mode == "anode"``.
_DIRECTION_BY_CYCLE_MODE = {
    "anode": {-1: "discharge", 1: "charge"},
    "cathode": {-1: "charge", 1: "discharge"},
    "full_cell": {-1: "charge", 1: "discharge"},
}
_DEFAULT_CYCLE_MODE = "anode"

CHARGE = "charge"
DISCHARGE = "discharge"
BOTH = "both"


# ---------------------------------------------------------------------------
# options
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GaussianOptions:
    """Parameters passed straight through to ``scipy.ndimage.gaussian_filter1d``."""

    order: int = 0
    mode: str = "reflect"
    cval: float = 0.0
    truncate: float = 4.0


@dataclass(frozen=True)
class IcaOptions:
    """The complete recipe for one dQ/dV or dV/dQ transform.

    All options for a transform live on one frozen object, passed to
    [`transform_half_cycle`][cellpy.ica.transform_half_cycle] or built
    implicitly from the `**overrides` on [`dqdv`][cellpy.ica.dqdv] /
    [`dvdq`][cellpy.ica.dvdq].

    Attributes:
        voltage_resolution: Voltage step for the q(V) interpolation, e.g.
            ``0.005``. ``None`` keeps the point count of the input. With
            ``increment_method="hist"`` this is the bin width, and ``None``
            means 0.005 V.
        capacity_resolution: Capacity step for the V(q) interpolation. Ignored
            when ``max_points`` is set.
        max_points: Cap on the V(q) interpolation grid. Takes precedence over
            ``capacity_resolution``.
        interpolation_method: Any ``kind`` accepted by ``scipy.interpolate.interp1d``.
        pre_smoothing: Savitzky-Golay smoothing of V(q) before inversion.
        diff_smoothing: Savitzky-Golay smoothing of q(V) before differentiating.
        post_smoothing: Gaussian smoothing of the finished derivative.
        savgol_window_divisor: Window length divisor for both Savitzky-Golay
            passes; the window is clamped to at least 3 points and forced odd.
        savgol_order: Polynomial order for both Savitzky-Golay passes.
        voltage_fwhm: Full width at half maximum, in volts, of the gaussian
            post-smoothing — used when differentiating **along voltage**
            (dQ/dV).
        capacity_fwhm: The dV/dQ analogue, in capacity units. ``None`` derives
            it as 1% of the capacity span of the half-cycle, which is the same
            fraction the default ``voltage_fwhm`` of 0.01 V represents on a
            typical ~1 V window.
        gaussian: Remaining ``gaussian_filter1d`` parameters.
        normalize: ``"area"`` scales the curve so its integral equals the
            normalizing factor; ``False`` leaves it in physical units. The
            legacy ``True`` spelling of ``"area"`` is also accepted.
        normalizing_factor: Target for ``normalize="area"``. ``None`` uses the
            half-cycle's own end capacity.
        normalizing_roof: Rescales the normalizing factor by
            ``end_capacity / normalizing_roof`` — the hook for normalizing a
            whole series to one nominal capacity.
        increment_method: How dQ/dV is made. ``"diff"`` differentiates the
            interpolated q(V). ``"hist"`` sums the measured charge in voltage
            bins and divides by the bin width, which handles noise and small
            voltage reversals without losing charge. ``"hist"`` is for dQ/dV
            only and cannot be combined with the interpolation options or the
            Savitzky-Golay smoothing.
    """

    # interpolation
    voltage_resolution: float | None = None
    capacity_resolution: float | None = None
    max_points: int | None = None
    interpolation_method: str = "linear"
    # smoothing
    pre_smoothing: bool = False
    diff_smoothing: bool = False
    post_smoothing: bool = True
    savgol_window_divisor: int = 50
    savgol_order: int = 3
    voltage_fwhm: float = 0.01
    capacity_fwhm: float | None = None
    gaussian: GaussianOptions = field(default_factory=GaussianOptions)
    # normalization
    normalize: Literal["area"] | bool = "area"
    normalizing_factor: float | None = None
    normalizing_roof: float | None = None
    # differentiation
    increment_method: Literal["diff", "hist"] = "diff"

    def __post_init__(self) -> None:
        # 1.x spelled normalize as a bool; True meant "normalize to area".
        if self.normalize is True:
            object.__setattr__(self, "normalize", "area")
        if self.normalize not in ("area", False):
            raise ValueError(f"normalize must be 'area' or False, got {self.normalize!r}")
        if self.increment_method not in ("diff", "hist"):
            raise ValueError(f"increment_method must be 'diff' or 'hist', got {self.increment_method!r}")
        if self.increment_method == "hist":
            self._validate_hist()
        if self.savgol_order < 1:
            raise ValueError(f"savgol_order must be >= 1, got {self.savgol_order}")
        if self.savgol_window_divisor <= 0:
            raise ValueError(f"savgol_window_divisor must be > 0, got {self.savgol_window_divisor}")
        if self.normalizing_roof == 0:
            raise ValueError("normalizing_roof must not be zero")
        if self.max_points is not None and self.max_points < 2:
            raise ValueError(f"max_points must be >= 2, got {self.max_points}")

    def _validate_hist(self) -> None:
        """Refuse options that the histogram method would have to ignore."""
        not_used = {
            "pre_smoothing": self.pre_smoothing,
            "diff_smoothing": self.diff_smoothing,
            "capacity_resolution": self.capacity_resolution is not None,
            "max_points": self.max_points is not None,
            "interpolation_method": self.interpolation_method != "linear",
        }
        conflicts = [name for name, is_set in not_used.items() if is_set]
        if conflicts:
            raise ValueError(
                f"{', '.join(conflicts)} cannot be used with increment_method='hist', "
                "which works on the measured points"
            )
        if self.voltage_resolution is not None and self.voltage_resolution <= 0:
            raise ValueError(f"voltage_resolution must be > 0, got {self.voltage_resolution}")

    def replace(self, **overrides: Any) -> "IcaOptions":
        """Return a copy with *overrides* applied (validated)."""
        unknown = set(overrides) - {f for f in self.__dataclass_fields__}
        if unknown:
            raise TypeError(
                f"unknown IcaOptions field(s): {', '.join(sorted(unknown))}. "
                f"Valid fields: {', '.join(sorted(self.__dataclass_fields__))}"
            )
        return replace(self, **overrides)


#: Bin width in volts for ``increment_method="hist"`` when no
#: ``voltage_resolution`` is given.
_HIST_BIN_WIDTH = 0.005

#: Sensible defaults for differential voltage analysis. DVA is conventionally
#: read off the raw curve — the information is in *where* the peaks sit on the
#: capacity axis, and area-normalizing would rescale the y-axis for nothing.
DVA_DEFAULTS = IcaOptions(normalize=False)


@dataclass(frozen=True)
class IcaCols:
    """Column names of the specced ICA/DVA output frames.

    This is a data contract: users index the returned frame by these names, so
    it is versioned with the package rather than left to each entry point.
    """

    cycle: str = "cycle"
    direction: str = "direction"
    voltage: str = "voltage"
    capacity: str = "capacity"
    dqdv: str = "dqdv"
    dvdq: str = "dvdq"

    def ordered_names(self, derivative: str = "dqdv") -> list[str]:
        """Column order for the given derivative."""
        if derivative == "dqdv":
            return [
                self.cycle,
                self.direction,
                self.voltage,
                self.capacity,
                self.dqdv,
            ]
        return [self.cycle, self.direction, self.capacity, self.voltage, self.dvdq]


ICA_COLS = IcaCols()


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def value_bounds(x) -> tuple[float, float]:
    """Return ``(min, max)`` of *x*."""
    x = np.asarray(x)
    return np.amin(x), np.amax(x)


def index_bounds(x) -> tuple[float, float]:
    """Return ``(first, last)`` item of *x*."""
    if isinstance(x, (pd.DataFrame, pd.Series)):
        return x.iloc[0], x.iloc[-1]
    return x[0], x[-1]


def _savgol_window(n_points: int, divisor: int) -> int:
    """Odd Savitzky-Golay window of at least 3 points."""
    effective_divisor = np.amin((divisor, n_points / 5))
    window = int(n_points / effective_divisor)
    if window % 2 == 0:
        window -= 1
    return int(np.amax([3, window]))


# ---------------------------------------------------------------------------
# the pure core
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HalfCycleResult:
    """Output of one half-cycle transform.

    Attributes:
        x: The abscissa — voltage for ``dqdv``, capacity for ``dvdq``.
        y: The derivative itself.
        partner: The other coordinate at the same points, so ICA and DVA curves
            can be cross-plotted. Capacity for ``dqdv``, voltage for ``dvdq``.
        derivative: ``"dqdv"`` or ``"dvdq"``.
        normalizing_factor: The factor actually used, returned rather than
            mutated onto shared state, so processing one half-cycle can never
            leak its normalization into the next.
        post_smoothing_applied: Whether gaussian post-smoothing survived — it is
            dropped when it raises (see ``notes``).
        notes: Human-readable record of anything the transform had to work
            around.
    """

    x: np.ndarray
    y: np.ndarray
    partner: np.ndarray
    derivative: str
    normalizing_factor: float
    post_smoothing_applied: bool
    notes: tuple[str, ...] = ()


def _resolve_normalizing_factor(capacity, options: IcaOptions) -> float:
    """Derive the normalizing factor from the data, without mutating options."""
    _, end_capacity = index_bounds(capacity)
    factor = end_capacity if options.normalizing_factor is None else options.normalizing_factor
    if options.normalizing_roof is not None:
        factor = factor * end_capacity / options.normalizing_roof
    return factor


def _interpolate_vq(capacity, voltage, options: IcaOptions):
    """Interpolate V(q) onto a uniform capacity grid, optionally pre-smoothed."""
    c1, c2 = index_bounds(capacity)
    n_input = len(capacity)

    if options.max_points is not None:
        n_grid = min(options.max_points, n_input)
    elif options.capacity_resolution is not None:
        n_grid = int(round(abs(c2 - c1) / options.capacity_resolution, 0))
    else:
        n_grid = n_input

    f = interp1d(capacity, voltage, kind=options.interpolation_method)
    capacity_grid = np.linspace(c1, c2, n_grid)
    voltage_grid = f(capacity_grid)

    if options.pre_smoothing:
        voltage_grid = savgol_filter(
            voltage_grid,
            _savgol_window(n_grid, options.savgol_window_divisor),
            options.savgol_order,
        )

    return capacity_grid, voltage_grid


def _invert_qv(capacity_grid, voltage_grid, options: IcaOptions):
    """Invert to q(V) on a uniform voltage grid, optionally smoothed."""
    v1, v2 = value_bounds(voltage_grid)
    if options.voltage_resolution is not None:
        n_grid = int(round(abs(v2 - v1) / options.voltage_resolution, 0))
    else:
        n_grid = int(len(voltage_grid))

    f = interp1d(voltage_grid, capacity_grid, kind=options.interpolation_method)
    voltage_inverted = np.linspace(v1, v2, n_grid)
    step = (v2 - v1) / (n_grid - 1)
    capacity_inverted = f(voltage_inverted)

    if options.diff_smoothing:
        capacity_inverted = savgol_filter(
            capacity_inverted,
            _savgol_window(n_grid, options.savgol_window_divisor),
            options.savgol_order,
        )

    return voltage_inverted, capacity_inverted, step


def _differentiate(ordinate, step):
    """Central-placed finite difference: returns the derivative on midpoints."""
    return np.ediff1d(ordinate) / step


def _midpoints(values, step):
    """The abscissa the finite difference actually belongs to."""
    return values[1:] - 0.5 * step


def _bin_charge(capacity, voltage, options: IcaOptions):
    """Sum the measured charge in equally wide voltage bins.

    The charge between two neighbouring points is shared between the bins in
    proportion to the voltage they cover, so bins narrower than the point
    spacing are not left empty. Charge passed at constant voltage goes to the
    bin that holds that voltage.

    Returns:
        Bin centres, capacity at the bin centres, dQ/dV and the bin width.
        dQ/dV has the same sign as with the ``"diff"`` method.
    """
    voltage = np.asarray(voltage, dtype=float)
    capacity = np.asarray(capacity, dtype=float)
    v_min, v_max = value_bounds(voltage)
    if v_min == v_max:
        raise ValueError("the voltage does not change, so there is nothing to bin")

    bin_width = options.voltage_resolution or _HIST_BIN_WIDTH
    n_bins = max(1, int(round((v_max - v_min) / bin_width)))
    edges = np.linspace(v_min, v_max, n_bins + 1)
    step = (v_max - v_min) / n_bins

    charge = np.diff(capacity)
    low = np.minimum(voltage[:-1], voltage[1:])
    span = np.abs(np.diff(voltage))
    # A constant voltage has no span; any tiny one puts all its charge in one bin.
    span = np.maximum(span, 1e-9 * step)

    # Charge passed below each edge. The outer edges are known exactly.
    charge_below = np.zeros(n_bins + 1)
    charge_below[-1] = charge.sum()
    for i in range(1, n_bins):
        charge_below[i] = np.sum(charge * np.clip((edges[i] - low) / span, 0.0, 1.0))

    centers = edges[:-1] + 0.5 * step
    charge_below_center = 0.5 * (charge_below[1:] + charge_below[:-1])
    dqdv_values = np.diff(charge_below) / step
    if voltage[-1] >= voltage[0]:
        return centers, capacity[0] + charge_below_center, dqdv_values, step
    # Falling voltage: the capacity counts from the high-voltage end, and dV < 0.
    return centers, capacity[-1] - charge_below_center, -dqdv_values, step


def _gaussian_smooth(values, fwhm, step, options: IcaOptions):
    """Gaussian post-smoothing with a width expressed in abscissa units.

    ``abs(step)`` because a dV/dQ half-cycle can run down the capacity axis;
    for dQ/dV the step is derived from ``value_bounds`` and is always positive,
    so this matches 1.x exactly there.
    """
    step = abs(step)
    if step != 0 and not np.isinf(fwhm):
        points_fwhm = int(fwhm / step)
    else:
        points_fwhm = 0
    sigma = np.amax([1, points_fwhm / 2])
    return gaussian_filter1d(
        values,
        sigma=sigma,
        order=options.gaussian.order,
        mode=options.gaussian.mode,
        cval=options.gaussian.cval,
        truncate=options.gaussian.truncate,
    )


def _normalize_to_area(values, abscissa, normalizing_factor, bin_width=None):
    """Scale *values* to the area *normalizing_factor*.

    With *bin_width* the values are a histogram, whose area is a plain sum.
    """
    if len(abscissa) == 0:
        raise NullData("abscissa is empty")
    if len(values) == 0:
        raise NullData("derivative is empty")
    area = simpson(values, x=abscissa) if bin_width is None else np.sum(values) * bin_width
    return values * normalizing_factor / abs(area)


def _post_process(y, x, step, fwhm, options: IcaOptions, normalizing_factor):
    """Gaussian smoothing then area normalization, with the 1.x retry.

    1.x wrapped the whole post-processing step in a ValueError handler that
    retried once with post-smoothing disabled — copy-pasted for the first and
    last half-cycle. The retry is kept (it rescues short half-cycles) but lives
    in one place and records what it did instead of only logging it.
    """

    bin_width = step if options.increment_method == "hist" else None

    def run(with_smoothing: bool):
        out = y
        if with_smoothing:
            out = _gaussian_smooth(out, fwhm, step, options)
        if options.normalize == "area":
            out = _normalize_to_area(out, x, normalizing_factor, bin_width)
        return out

    if not options.post_smoothing:
        return run(False), False, ()

    try:
        return run(True), True, ()
    except ValueError as exc:
        logger.warning("post-processing failed (%s) - retrying without gaussian smoothing", exc)
        return run(False), False, (f"post-smoothing skipped: {exc}",)


def _check_increment_method(derivative: str, options: IcaOptions) -> None:
    if derivative == "dvdq" and options.increment_method == "hist":
        raise ValueError("increment_method='hist' is only available for dQ/dV, not for dV/dQ")


def transform_half_cycle(
    voltage,
    capacity,
    options: IcaOptions | None = None,
    *,
    derivative: str = "dqdv",
) -> HalfCycleResult:
    """Transform one half-cycle into dQ/dV or dV/dQ.

    This is the pure core: same inputs, same outputs, no shared state. It is
    public for the "I already have two arrays" case, where extracting a
    half-cycle from a `CellpyCell` first would be pure overhead.

    Args:
        voltage: Voltage samples.
        capacity: Capacity samples, monotonic and the same length as *voltage*.
        options: The recipe. Defaults to [`IcaOptions`][cellpy.ica.IcaOptions]
            for ``dqdv`` and to ``DVA_DEFAULTS`` (no normalization) for ``dvdq``.
        derivative: ``"dqdv"`` or ``"dvdq"``.

    Returns:
        A [`HalfCycleResult`][cellpy.ica.HalfCycleResult].

    Raises:
        NullData: If either array is missing, or has one point or fewer.
        ValueError: If *derivative* is not a known mode, or if ``"dvdq"`` is
            combined with ``increment_method="hist"``.

    Examples:
        >>> capacity, voltage = c.get_ccap(5, as_frame=False)
        >>> result = transform_half_cycle(voltage, capacity)
        >>> result.x, result.y   # voltage, dQ/dV
    """
    if derivative not in ("dqdv", "dvdq"):
        raise ValueError(f"derivative must be 'dqdv' or 'dvdq', got {derivative!r}")
    if options is None:
        options = IcaOptions() if derivative == "dqdv" else DVA_DEFAULTS

    _check_increment_method(derivative, options)

    if capacity is None or voltage is None:
        raise NullData("capacity and voltage are both required")
    if len(capacity) <= 1 or len(voltage) <= 1:
        raise NullData("need more than one point to differentiate")
    if len(capacity) != len(voltage):
        raise ValueError(f"capacity ({len(capacity)}) and voltage ({len(voltage)}) " "must be the same length")

    notes: list[str] = []
    normalizing_factor = _resolve_normalizing_factor(capacity, options)

    if options.increment_method == "hist":
        x, partner, y, step = _bin_charge(capacity, voltage, options)
        fwhm = options.voltage_fwhm
    elif derivative == "dqdv":
        capacity_grid, voltage_grid = _interpolate_vq(capacity, voltage, options)
        voltage_inverted, capacity_inverted, step = _invert_qv(capacity_grid, voltage_grid, options)
        y = _differentiate(capacity_inverted, step)
        x = _midpoints(voltage_inverted, step)
        partner = 0.5 * (capacity_inverted[1:] + capacity_inverted[:-1])
        fwhm = options.voltage_fwhm
    else:
        # dV/dQ needs no inversion — it is the derivative of the smoothed V(q)
        # representation the pipeline has already built, which makes DVA
        # numerically *simpler* than ICA rather than harder.
        capacity_grid, voltage_grid = _interpolate_vq(capacity, voltage, options)
        step = (capacity_grid[-1] - capacity_grid[0]) / (len(capacity_grid) - 1) if len(capacity_grid) > 1 else 0.0
        y = _differentiate(voltage_grid, step)
        x = _midpoints(capacity_grid, step)
        partner = 0.5 * (voltage_grid[1:] + voltage_grid[:-1])
        fwhm = options.capacity_fwhm  # type: ignore[assignment]
        if fwhm is None:
            # Match the fraction of the axis that the default voltage_fwhm of
            # 0.01 V covers on a typical ~1 V window: one percent of the span.
            span = abs(capacity_grid[-1] - capacity_grid[0])
            fwhm = span / 100.0 if span else 0.0

    y, post_smoothing_applied, post_notes = _post_process(y, x, step, fwhm, options, normalizing_factor)
    notes.extend(post_notes)

    return HalfCycleResult(
        x=np.asarray(x),
        y=np.asarray(y),
        partner=np.asarray(partner),
        derivative=derivative,
        normalizing_factor=float(normalizing_factor),
        post_smoothing_applied=post_smoothing_applied,
        notes=tuple(notes),
    )


# ---------------------------------------------------------------------------
# sources
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _HalfCycle:
    """One half-cycle pulled out of whatever the caller passed in."""

    cycle: int
    direction: str
    voltage: np.ndarray
    capacity: np.ndarray


def _direction_labels(cycle_mode: str | None) -> dict[int, str]:
    mode = normalize_cycle_mode(cycle_mode or _DEFAULT_CYCLE_MODE)
    # Files from before 2.4 can hold "full-cell", which is not a known spelling.
    mode = mode.lower().replace("-", "_")
    if mode not in _DIRECTION_BY_CYCLE_MODE:
        logger.debug(
            "unknown cycle_mode %r - labelling directions as for %r",
            cycle_mode,
            _DEFAULT_CYCLE_MODE,
        )
        mode = _DEFAULT_CYCLE_MODE
    return _DIRECTION_BY_CYCLE_MODE[mode]


def _is_cell(source: Any) -> bool:
    return hasattr(source, "get_cap") and hasattr(source, "get_cycle_numbers")


def _curves_from_cell(source, cycles, number_of_points) -> pd.DataFrame:
    """The single extraction route for capacity/voltage curves from a cell."""
    return source.get_cap(
        cycle=cycles,
        method="forth-and-forth",
        categorical_column=True,
        label_cycle_number=True,
        insert_nan=False,
        number_of_points=number_of_points,
    )


def _empty_cycle_frame_error() -> ValueError:
    return ValueError("cycle frame is empty. The requested cycle may be missing from the source data.")


def _half_cycles_from_frame(frame: pd.DataFrame, cycle_mode: str | None, direction: str) -> Iterable[_HalfCycle]:
    if frame.empty:
        raise _empty_cycle_frame_error()

    labels = _direction_labels(cycle_mode)
    required = {_CCOLS.potential, _CCOLS.capacity, _CCOLS.direction}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(
            f"curve frame is missing column(s): {', '.join(sorted(missing))}. "
            "Pass a frame from get_cap(categorical_column=True, "
            "label_cycle_number=True)."
        )

    if _CCOLS.cycle_num in frame.columns:
        groups: Any = frame.groupby(_CCOLS.cycle_num)
    else:
        groups = [(0, frame)]

    for cycle_number, cycle_frame in groups:
        cycle_frame = cycle_frame.dropna()
        for code, label in sorted(labels.items()):
            if direction not in (BOTH, label):
                continue
            part = cycle_frame.loc[cycle_frame[_CCOLS.direction] == code]
            if part.empty:
                continue
            yield _HalfCycle(
                cycle=int(cycle_number),
                direction=label,
                voltage=part[_CCOLS.potential].to_numpy(),
                capacity=part[_CCOLS.capacity].to_numpy(),
            )


def _half_cycles_from_arrays(voltage, capacity, direction: str) -> list[_HalfCycle]:
    label = direction if direction in (CHARGE, DISCHARGE) else CHARGE
    return [
        _HalfCycle(
            cycle=0,
            direction=label,
            voltage=np.asarray(voltage),
            capacity=np.asarray(capacity),
        )
    ]


def _resolve_source(source, cycles, direction, cycle_mode, number_of_points) -> tuple[list[_HalfCycle], str | None]:
    """Turn any accepted source into a list of half-cycles."""
    if _is_cell(source):
        mode = cycle_mode or getattr(source, "cycle_mode", None)
        frame = _curves_from_cell(source, cycles, number_of_points)
        if frame is None or len(frame) == 0:
            raise _empty_cycle_frame_error()
        return list(_half_cycles_from_frame(frame, mode, direction)), mode

    if isinstance(source, pd.DataFrame):
        return list(_half_cycles_from_frame(source, cycle_mode, direction)), cycle_mode

    if isinstance(source, (tuple, list)) and len(source) == 2:
        voltage, capacity = source
        return _half_cycles_from_arrays(voltage, capacity, direction), cycle_mode

    raise TypeError(
        f"cannot read curves from {type(source)!r}. Pass a CellpyCell, a curve "
        "frame from get_cap, or a (voltage, capacity) pair."
    )


# ---------------------------------------------------------------------------
# the public verbs
# ---------------------------------------------------------------------------


def _empty_frame(derivative: str) -> pd.DataFrame:
    cols = ICA_COLS.ordered_names(derivative)
    return pd.DataFrame({name: pd.Series(dtype="float64") for name in cols})


def _transform_all(
    source,
    derivative: str,
    cycles,
    direction: str,
    options: IcaOptions | None,
    strict: bool,
    cycle_mode: str | None,
    number_of_points: int | None,
    overrides: dict[str, Any],
) -> pd.DataFrame:
    if direction not in (CHARGE, DISCHARGE, BOTH):
        raise ValueError(f"direction must be {CHARGE!r}, {DISCHARGE!r} or {BOTH!r}, " f"got {direction!r}")

    for legacy_only in ("trim_taper_steps", "steps_to_skip"):
        if legacy_only in overrides:
            raise TypeError(
                f"{legacy_only} is not available on the unified curve-extraction "
                "path yet - it lives on the deprecated dqdv(split=True) route "
                "(see cellpy#566)."
            )

    if options is None:
        options = IcaOptions() if derivative == "dqdv" else DVA_DEFAULTS
    if overrides:
        options = options.replace(**overrides)
    _check_increment_method(derivative, options)

    half_cycles, resolved_mode = _resolve_source(source, cycles, direction, cycle_mode, number_of_points)

    x_name, y_name = (ICA_COLS.voltage, ICA_COLS.dqdv) if derivative == "dqdv" else (ICA_COLS.capacity, ICA_COLS.dvdq)
    partner_name = ICA_COLS.capacity if derivative == "dqdv" else ICA_COLS.voltage

    pieces: list[pd.DataFrame] = []
    failures: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []

    for half_cycle in half_cycles:
        try:
            result = transform_half_cycle(
                half_cycle.voltage,
                half_cycle.capacity,
                options,
                derivative=derivative,
            )
        except Exception as exc:  # noqa: BLE001 - collected and reported below
            # 1.x substituted empty arrays here and logged at warning level, so
            # a cycle could lose an entire branch with no sign but a missing
            # line on a plot (design principle 6).
            failures.append(
                {
                    "cycle": half_cycle.cycle,
                    "direction": half_cycle.direction,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue

        if result.notes:
            notes.append(
                {
                    "cycle": half_cycle.cycle,
                    "direction": half_cycle.direction,
                    "notes": list(result.notes),
                }
            )

        pieces.append(
            pd.DataFrame(
                {
                    ICA_COLS.cycle: half_cycle.cycle,
                    ICA_COLS.direction: half_cycle.direction,
                    x_name: result.x,
                    partner_name: result.partner,
                    y_name: result.y,
                }
            )
        )

    if failures:
        summary = ", ".join(f"cycle {item['cycle']} {item['direction']}" for item in failures)
        message = f"{derivative} failed for {len(failures)} half-cycle(s): {summary}"
        if strict:
            raise ValueError(message)
        warnings.warn(message, RuntimeWarning, stacklevel=3)

    if pieces:
        frame = pd.concat(pieces, ignore_index=True)
        frame = frame[ICA_COLS.ordered_names(derivative)]
    else:
        frame = _empty_frame(derivative)

    frame.attrs["derivative"] = derivative
    frame.attrs["options"] = options
    frame.attrs["cycle_mode"] = resolved_mode
    frame.attrs["failures"] = failures
    frame.attrs["notes"] = notes
    frame.attrs["normalized"] = options.normalize
    return frame


def dqdv(
    source,
    cycles=None,
    direction: str = BOTH,
    options: IcaOptions | None = None,
    *,
    strict: bool = False,
    cycle_mode: str | None = None,
    number_of_points: int | None = None,
    **overrides,
) -> pd.DataFrame:
    """Incremental capacity analysis: dQ/dV against voltage.

    Args:
        source: A ``CellpyCell``, a curve frame from
            ``get_cap(categorical_column=True, label_cycle_number=True)``, or a
            ``(voltage, capacity)`` pair of arrays.
        cycles: Cycle number or list of cycle numbers. ``None`` processes all.
        direction: ``"charge"``, ``"discharge"`` or ``"both"``.
        options: An [`IcaOptions`][cellpy.ica.IcaOptions]. Defaults to
            ``IcaOptions()``.
        strict: Raise instead of warning when a half-cycle fails.
        cycle_mode: Overrides the cell's own ``cycle_mode``, which decides
            whether the first half-cycle of each cycle is a charge or a
            discharge.
        number_of_points: Passed to the curve extraction.
        **overrides: Individual [`IcaOptions`][cellpy.ica.IcaOptions] fields,
            for the common case of changing one thing.

    Returns:
        A long frame with columns ``cycle``, ``direction``, ``voltage``,
        ``capacity``, ``dqdv``. ``frame.attrs`` carries the options used, the
        resolved cycle mode, and any per-half-cycle failures.

    Examples:
        >>> frame = dqdv(c, cycles=[1, 2], voltage_resolution=0.005)
        >>> charge = frame[frame.direction == "charge"]
    """
    return _transform_all(
        source,
        "dqdv",
        cycles,
        direction,
        options,
        strict,
        cycle_mode,
        number_of_points,
        overrides,
    )


def dvdq(
    source,
    cycles=None,
    direction: str = BOTH,
    options: IcaOptions | None = None,
    *,
    strict: bool = False,
    cycle_mode: str | None = None,
    number_of_points: int | None = None,
    **overrides,
) -> pd.DataFrame:
    """Differential voltage analysis (DVA): dV/dQ against capacity.

    DVA is the standard technique for electrode balancing and degradation-mode
    analysis.

    It rides the same pipeline as [`dqdv`][cellpy.ica.dqdv] and is in fact the
    simpler of the two: dQ/dV needs the V(q) curve inverted to q(V) before
    differentiating, while dV/dQ differentiates the smoothed V(q) curve the
    pipeline has already built.

    Args and Returns as [`dqdv`][cellpy.ica.dqdv], except that the frame's
    columns are ``cycle``, ``direction``, ``capacity``, ``voltage``, ``dvdq``,
    and that normalization defaults to ``False``: DVA is read from the peak
    *positions* on the capacity axis, so rescaling the ordinate would only
    obscure the comparison between cycles.

    Examples:
        >>> frame = dvdq(c, cycles=1, direction="charge")
        >>> frame.plot(x="capacity", y="dvdq")
    """
    return _transform_all(
        source,
        "dvdq",
        cycles,
        direction,
        options,
        strict,
        cycle_mode,
        number_of_points,
        overrides,
    )


def fit_peaks(source, cycles=None, direction: str = CHARGE, options=None, **kwargs):
    """Fit peaks to the incremental capacity of one or more cycles.

    A shortcut to [`cellpy.ica_fit.fit_peaks`][cellpy.ica_fit.fit_peaks], where
    the arguments and the result are described. Needs `lmfit`
    (`pip install cellpy[fit]`).

    Examples:
        >>> fit = fit_peaks(c, cycles=[2, 3, 4], direction="charge")
        >>> fit.peaks[["cycle", "peak", "center", "area", "fwhm"]]
    """
    from cellpy import ica_fit  # imported late: ica_fit imports this module

    return ica_fit.fit_peaks(source, cycles, direction, options, **kwargs)


def fit_silicon_delithiation(source, cycles=None, **kwargs):
    """Fit the two phases of silicon delithiation to the charge curves of a half-cell.

    A shortcut to
    [`cellpy.ica_fit.fit_silicon_delithiation`][cellpy.ica_fit.fit_silicon_delithiation],
    where the arguments and the result are described. Needs `lmfit`
    (`pip install cellpy[fit]`).

    Examples:
        >>> fit = fit_silicon_delithiation(c, cycles=[2, 3, 4])
        >>> fit.report[["cycle", "capacity_model", "reservoir_fraction"]]
    """
    from cellpy import ica_fit  # imported late: ica_fit imports this module

    return ica_fit.fit_silicon_delithiation(source, cycles, **kwargs)


def to_wide(frame: pd.DataFrame) -> pd.DataFrame:
    """Convert a specced long frame to the wide, cycle-per-column layout.

    Wide format is always an explicit conversion, never an implicit mode of
    [`dqdv`][cellpy.ica.dqdv] / [`dvdq`][cellpy.ica.dvdq].

    Args:
        frame: A frame from [`dqdv`][cellpy.ica.dqdv] or
            [`dvdq`][cellpy.ica.dvdq].

    Returns:
        A frame whose columns are a ``(cycle, value)`` MultiIndex. When the
        input holds both directions the top level is ``"<cycle> <direction>"``,
        so the two do not collide.
    """
    derivative = frame.attrs.get("derivative", "dqdv")
    x_name, y_name = (ICA_COLS.voltage, ICA_COLS.dqdv) if derivative == "dqdv" else (ICA_COLS.capacity, ICA_COLS.dvdq)
    if frame.empty:
        return pd.DataFrame()

    both = frame[ICA_COLS.direction].nunique() > 1

    blocks: dict[Any, pd.DataFrame] = {}
    for (cycle, direction_label), group in frame.groupby([ICA_COLS.cycle, ICA_COLS.direction], sort=True):
        key = f"{cycle} {direction_label}" if both else cycle
        blocks[key] = group[[x_name, y_name]].reset_index(drop=True)

    wide = pd.concat(blocks.values(), axis=1, keys=list(blocks))
    wide.columns.names = ["cycle", "value"]
    return wide
