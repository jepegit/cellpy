"""Diffusivity and equilibrium voltage from GITT pulses, one row per pulse.

GITT (galvanostatic intermittent titration technique) applies short pulses of
constant current with a long rest after each. `pulses` finds them in a loaded
cell, in both directions, and evaluates each one::

    from cellpy import gitt

    table = gitt.pulses(c, cycles=5, radius=1.8e-6)
    table.plot(x="capacity", y="v_eq")

**What is a pulse.** Consecutive records with current in one direction, at most
``max_pulse`` seconds long, with a rest of at least ``min_rest`` seconds both
before and after. Pulses are found from the measured current, not from the step
table, because the step table has one row for all the repeats of a looped step.

**Diffusivity.** The method of Weppner and Huggins for spherical particles with
radius R::

    D = 4 / (9 pi) * (R * (dE_s / tau) / (dE / d sqrt(t)))**2

``dE_s`` is the change in rest voltage over the pulse, ``tau`` the length of the
pulse and ``dE / d sqrt(t)`` the slope of a straight line fitted to the voltage
against the square root of time in the first part of the pulse (``tmin`` to
``tmax``). The equation holds while ``t`` is much smaller than ``R**2 / D``; the
column ``t_over_tau`` shows whether it is. On an exact solution for a sphere the
result is 8 % low at ``t_over_tau`` = 0.0014 and 23 % low at 0.012.

References:
    W. Weppner and R. A. Huggins, J. Electrochem. Soc. 124 (1977) 1569,
    https://doi.org/10.1149/1.2133112.
    Z. Geng et al., Electrochim. Acta 404 (2022) 139727,
    https://doi.org/10.1016/j.electacta.2021.139727 (when the method is valid).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Literal, NamedTuple, Optional, Union

import numpy as np
import pandas as pd
from scipy.stats import linregress

from cellpy.filters import filter_cycles

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

PULSE_COLS = (
    "test_id",
    "cycle_num",
    "step_num",
    "direction",
    "time",
    "capacity",
    "current",
    "pulse_duration",
    "rest_before",
    "rest_after",
    "v_eq",
    "v_eq_after",
    "rest_drift",
    "v_fit_start",
    "r_ohmic",
    "slope",
    "slope_se",
    "r_squared",
    "n_fit",
    "d_over_r2",
    "t_over_tau",
    "diffusivity",
)

# Currents below this share of the largest current count as rest, because
# testers log small currents in steps without load.
_REST_SHARE = 1e-3
# A pulse whose current falls below this share of its median is not constant.
_CONSTANT_SHARE = 0.9
# The drift is measured over this last share of the rest.
_DRIFT_SHARE = 0.2
# A straight line through two points has no residuals to judge it by.
_MIN_FIT_POINTS = 3
# Larger than any battery particle, so the radius was not given in metres.
_MAX_RADIUS = 1e-3


class _Records(NamedTuple):
    """The records of one test, in s, A and V."""

    time: np.ndarray
    step_time: np.ndarray
    current: np.ndarray
    voltage: np.ndarray
    step: np.ndarray
    cycle: np.ndarray


class _Run(NamedTuple):
    """Consecutive records (``start`` to ``stop - 1``) with the same current direction."""

    start: int
    stop: int
    sign: int  # 1 charge, -1 discharge, 0 rest
    t_start: float  # when the current was switched, before the first record

    @property
    def rows(self) -> slice:
        return slice(self.start, self.stop)


def pulses(
    cell: "CellpyCell",
    cycles: Optional[Union[int, Iterable[int]]] = None,
    direction: Optional[Literal["charge", "discharge"]] = None,
    *,
    radius: Optional[float] = None,
    tmin: float = 1.0,
    tmax: float = 60.0,
    min_rest: float = 300.0,
    max_pulse: Optional[float] = 3600.0,
    zero_below: Optional[float] = None,
) -> pd.DataFrame:
    """Find the GITT pulses of a cell and evaluate each of them.

    Args:
        cell: The ``CellpyCell`` to take the raw data from.
        cycles: Cycle number, or several. All cycles if None.
        direction: Keep only ``"charge"`` or ``"discharge"`` pulses. It is the
            direction of the tester's current, also for half-cells: the voltage
            goes up in a charge.
        radius: Particle radius of the active material in metres, for example
            half of D50. Without it, ``diffusivity`` is NaN and ``d_over_r2``
            is still given.
        tmin: Start of the fit, in seconds into the pulse. Leaves out the
            ohmic and charge-transfer part of the voltage step.
        tmax: End of the fit, in seconds into the pulse.
        min_rest: Shortest rest (s) before and after a pulse.
        max_pulse: Longest pulse (s). Leaves out ordinary charges and
            discharges between two rests. None accepts any length.
        zero_below: Currents smaller than this (in A) count as rest. Default is
            0.1 % of the largest current in the test.

    Returns:
        One row per pulse in the order they were measured, empty if there are none:

        - ``test_id``, ``cycle_num``, ``step_num``, ``direction``: where.
        - ``time``: test time at the start of the pulse (s).
        - ``capacity``: net charge passed (Ah) from the start of the first pulse
          in the table to the start of this one; goes down in discharge.
        - ``current``: median current (A), negative in discharge.
        - ``pulse_duration``, ``rest_before``, ``rest_after``: lengths (s).
        - ``v_eq``: equilibrium voltage (V), the last voltage of the rest before
          the pulse. It belongs to ``capacity``. ``v_eq_after`` is the same for
          the rest after the pulse.
        - ``rest_drift``: how fast the voltage still changed in the last fifth
          of the rest before the pulse (V/h). Far from 0 means that ``v_eq`` is
          not yet at equilibrium.
        - ``v_fit_start``: the fitted line at t = 0 (V).
        - ``r_ohmic``: ``(v_fit_start - v_eq) / current`` (ohm). Approximate:
          it depends on ``tmin`` and ``tmax``.
        - ``slope``, ``slope_se``, ``r_squared``, ``n_fit``: the fitted slope
          (V/s^0.5), its standard error, R² and the number of records used.
        - ``d_over_r2``: diffusivity divided by the radius squared (1/s).
        - ``t_over_tau``: the last fitted time times ``d_over_r2``. Must be much
          smaller than 1.
        - ``diffusivity``: in m²/s.

        The fit is NaN with fewer than 3 records between ``tmin`` and ``tmax``.
        The diffusivity is also NaN if the current was not constant, or if the
        slope or the change in rest voltage has the opposite sign of the current.

    Raises:
        ValueError: an argument is out of range, or there are no raw data for ``cycles``.

    Examples:
        ```python
        from cellpy import gitt

        table = gitt.pulses(c, cycles=5, direction="charge", radius=1.8e-6)
        table[["capacity", "v_eq", "diffusivity"]]
        ```
    """
    if direction not in (None, "charge", "discharge"):
        raise ValueError(f"direction must be 'charge', 'discharge' or None, not {direction!r}")
    if radius is not None and not 0 < radius < _MAX_RADIUS:
        raise ValueError(f"radius must be in metres (1.8 µm is 1.8e-6), not {radius}")
    if not 0 <= tmin < tmax:
        raise ValueError(f"tmin must be at least 0 and smaller than tmax, not {tmin} and {tmax}")

    cols = cell.schema.raw
    raw = cell.data.raw
    selected = filter_cycles(raw, cycles=cycles, column=cols.cycle_num)
    if selected.empty:
        raise ValueError(f"no raw data for cycles={cycles}")
    selected_cycles = set(selected[cols.cycle_num])

    # Whole tests, so that a pulse keeps its rests when the cycle number changes there.
    tests = raw.groupby(cols.test_id, sort=False) if cols.test_id in raw.columns else [(0, raw)]
    rows = []
    for test_id, frame in tests:
        for row in _test_pulses(_records(cell, frame), min_rest, max_pulse, zero_below, tmin, tmax):
            wanted = row["cycle_num"] in selected_cycles and direction in (None, row["direction"])
            if wanted:
                rows.append({"test_id": test_id, **row})

    table = pd.DataFrame(rows, columns=list(PULSE_COLS))
    if not table.empty:
        table["capacity"] -= table.groupby("test_id")["capacity"].transform("first")
        if radius is not None:
            table["diffusivity"] = table["d_over_r2"] * radius**2
    return table


def _records(cell, frame: pd.DataFrame) -> _Records:
    cols = cell.schema.raw
    to_seconds = cell.unit_scaler_from_raw("s", "time")
    return _Records(
        time=frame[cols.test_time].to_numpy(dtype=float) * to_seconds,
        step_time=frame[cols.step_time].to_numpy(dtype=float) * to_seconds,
        current=frame[cols.current].to_numpy(dtype=float) * cell.unit_scaler_from_raw("A", "current"),
        voltage=frame[cols.potential].to_numpy(dtype=float) * cell.unit_scaler_from_raw("V", "voltage"),
        step=frame[cols.step_num].to_numpy(),
        cycle=frame[cols.cycle_num].to_numpy(),
    )


def _test_pulses(records: _Records, min_rest, max_pulse, zero_below, tmin, tmax):
    """Yield one dict per pulse in one test."""
    runs = _split_by_current(records, zero_below)
    durations = [records.time[run.stop - 1] - run.t_start for run in runs]
    # Charge (Ah) passed before each run.
    passed = np.cumsum([0.0] + [_charge(records, run) for run in runs])

    for k in range(1, len(runs) - 1):
        before, pulse, after = runs[k - 1 : k + 2]
        if pulse.sign == 0 or before.sign != 0 or after.sign != 0:
            continue
        if min(durations[k - 1], durations[k + 1]) < min_rest:
            continue
        if max_pulse is not None and durations[k] > max_pulse:
            continue
        yield {
            "cycle_num": records.cycle[pulse.start],
            "step_num": records.step[pulse.start],
            "direction": "charge" if pulse.sign > 0 else "discharge",
            "time": pulse.t_start,
            "capacity": passed[k],
            "pulse_duration": durations[k],
            "rest_before": durations[k - 1],
            "rest_after": durations[k + 1],
            "rest_drift": _drift(records, before),
            **_evaluate(records, before, pulse, after, tmin, tmax),
        }


def _split_by_current(records: _Records, zero_below: Optional[float]) -> list[_Run]:
    """Split the records where the current starts, stops or changes direction."""
    size = np.abs(records.current)
    if zero_below is None:
        zero_below = _REST_SHARE * np.nanmax(size, initial=0.0)
    signs = np.where(size > zero_below, np.sign(records.current), 0).astype(int)
    starts = np.r_[0, np.flatnonzero(np.diff(signs)) + 1]
    stops = np.r_[starts[1:], len(signs)]
    return [_Run(a, b, signs[a], _switch_time(records, a)) for a, b in zip(starts, stops, strict=True)]


def _switch_time(records: _Records, first: int) -> float:
    """When the current was switched, for a run that begins at record ``first``.

    The first record can be logged some time into the step. The step time tells
    how long, if a new step begins here and it fits in the gap between the records.
    """
    time = records.time[first]
    if first == 0 or records.step[first] == records.step[first - 1]:
        return time
    into_step = records.step_time[first]
    gap = time - records.time[first - 1]
    return time - into_step if 0 <= into_step <= gap else time


def _charge(records: _Records, run: _Run) -> float:
    """Charge passed in a run (Ah), from the current."""
    if run.sign == 0:
        return 0.0
    time, current = records.time[run.rows], records.current[run.rows]
    before_first_record = current[0] * (time[0] - run.t_start)
    return (np.trapezoid(current, time) + before_first_record) / 3600


def _drift(records: _Records, rest: _Run) -> float:
    """Slope of the voltage (V/h) in the last part of a rest."""
    time, voltage = records.time[rest.rows], records.voltage[rest.rows]
    late = time >= time[-1] - _DRIFT_SHARE * (time[-1] - rest.t_start)
    if np.ptp(time[late]) == 0:
        return np.nan
    return linregress(time[late], voltage[late]).slope * 3600


def _evaluate(records: _Records, before: _Run, pulse: _Run, after: _Run, tmin, tmax) -> dict:
    """Voltages, fit and diffusivity of one pulse."""
    time = records.time[pulse.rows] - pulse.t_start
    voltage = records.voltage[pulse.rows]
    current = records.current[pulse.rows]
    median_current = float(np.median(current))
    v_eq = records.voltage[before.stop - 1]
    v_eq_after = records.voltage[after.stop - 1]
    result = {"current": median_current, "v_eq": v_eq, "v_eq_after": v_eq_after}

    in_fit = (time >= tmin) & (time <= tmax) & np.isfinite(voltage)
    result["n_fit"] = int(in_fit.sum())
    if result["n_fit"] < _MIN_FIT_POINTS or np.ptp(time[in_fit]) == 0:
        return result

    line = linregress(np.sqrt(time[in_fit]), voltage[in_fit])
    result.update(
        v_fit_start=line.intercept,
        r_ohmic=(line.intercept - v_eq) / median_current,
        slope=line.slope,
        slope_se=line.stderr,
        r_squared=line.rvalue**2,
    )

    # The first record can be logged before the full current is on.
    constant = np.all(np.abs(current[1:]) >= _CONSTANT_SHARE * abs(median_current))
    rest_change = v_eq_after - v_eq
    if constant and line.slope * pulse.sign > 0 and rest_change * pulse.sign > 0:
        d_over_r2 = 4 / (9 * np.pi) * (rest_change / time[-1] / line.slope) ** 2
        result.update(d_over_r2=d_over_r2, t_over_tau=d_over_r2 * time[in_fit][-1])
    return result
