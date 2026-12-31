"""Hand measured data to `PyBaMM <https://github.com/pybamm-team/PyBaMM>`_.

PyBaMM (BSD-3-Clause) simulates batteries with physics-based models. It can
take four things that a loaded cell has:

- the measured current, to run a model with the same load
  (`to_pybamm_drive_cycle`),
- the test protocol, as PyBaMM experiment steps
  (`to_pybamm_steps`, `to_pybamm_experiment`),
- the measurement itself, to compare a simulation with or to fit parameters to
  (`to_pybamm_data`),
- a slow half-cell curve, as the open-circuit potential of an electrode
  (`to_pybamm_ocp`).

PyBaMM counts a discharge current as positive, most testers and cellpy count it
as negative. Everything here is in PyBaMM's units and signs::

    import pybamm
    from cellpy.exporters import to_pybamm_data, to_pybamm_drive_cycle

    load = pybamm.step.current(to_pybamm_drive_cycle(c, cycles=2))
    sim = pybamm.Simulation(model, parameter_values=params, experiment=pybamm.Experiment([load]))
    measured = to_pybamm_data(c, cycles=2)
    solution = sim.solve(initial_soc=f"{measured['Voltage [V]'].iloc[0]} V")

PyBaMM is imported only by `to_pybamm_experiment`. The other functions return
numpy arrays, a pandas frame and strings.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal, Optional, Union

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    import pybamm

    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)

Cycles = Optional[Union[int, Iterable[int]]]
Direction = Literal["charge", "discharge"]

# Currents below this share of the largest current count as rest. Testers log
# small currents in steps without load.
_REST_SHARE = 1e-3
# A step holds its current (or voltage) if it stays within these limits.
_CONSTANT_CURRENT_SHARE = 0.02
_CONSTANT_VOLTAGE = 0.005  # V
# A step that lasted a whole number of this many seconds was most likely ended by its timer.
_TIMER_STEP = 10.0
_TIMER_TOLERANCE = 0.5

TIME = "Time [s]"
CURRENT = "Current [A]"
VOLTAGE = "Voltage [V]"
CAPACITY = "Discharge capacity [A.h]"
CYCLE = "Cycle"
STEP = "Step"
_STEP_TIME = "step time"
_INTERVAL = "interval"
# A jump in current at one point in time is spread over this many seconds in a drive cycle.
_JUMP = 1e-6


def to_pybamm_data(cell: "CellpyCell", cycles: Cycles = None, *, zero_below: Optional[float] = None) -> pd.DataFrame:
    """Return the raw data of a cell with PyBaMM's variable names, units and signs.

    Use it to compare a simulation with the measurement, or as the data to fit
    parameters to.

    Args:
        cell: The ``CellpyCell`` to take the raw data from.
        cycles: Cycle number, or several. All cycles if None.
        zero_below: Currents smaller than this (in A) are set to 0. Default is
            0.1 % of the largest current in the selected cycles.

    Returns:
        ``pandas.DataFrame`` with ``Time [s]`` (from 0; where cycles in between
        are left out, the parts are joined without the time between), ``Current [A]``
        (positive in discharge), ``Voltage [V]``, ``Discharge capacity [A.h]``
        (the current integrated over time, from 0, as PyBaMM does it),
        ``Cycle`` and ``Step``.

    Raises:
        ValueError: no data is selected, or the time goes backwards.

    Examples:
        ```python
        measured = to_pybamm_data(c, cycles=2)
        simulated = solution["Voltage [V]"](measured["Time [s]"].to_numpy())
        error = simulated - measured["Voltage [V]"]
        ```
    """
    return _frame(cell, cycles, zero_below).drop(columns=[_STEP_TIME, _INTERVAL])


def _frame(cell: "CellpyCell", cycles: Cycles, zero_below: Optional[float]) -> pd.DataFrame:
    """The frame of `to_pybamm_data`, with the tester's time within each step and the time since the row before."""
    cols = cell.schema.raw
    everything = cell.data.raw
    selected = np.ones(len(everything), dtype=bool)
    if cycles is not None:
        wanted = [cycles] if np.isscalar(cycles) else list(cycles)
        selected = everything[cols.cycle_num].isin(wanted).to_numpy()
    raw = everything[selected]
    if raw.empty:
        raise ValueError(f"no raw data for cycles={cycles}")

    # PyBaMM's current is positive in discharge.
    amps = -raw[cols.current].to_numpy(dtype=float) * cell.unit_scaler_from_raw("A", "current")
    if zero_below is None:
        zero_below = _REST_SHARE * np.nanmax(np.abs(amps))
    amps = np.where(np.abs(amps) < zero_below, 0.0, amps)

    to_seconds = cell.unit_scaler_from_raw("s", "time")
    seconds = raw[cols.test_time].to_numpy(dtype=float) * to_seconds
    if (np.diff(seconds) < 0).any():
        raise ValueError("the time goes backwards in the selected data; select cycles from one test")
    # Where cycles in between are left out, the parts are joined: the time that was not selected does not count.
    positions = np.flatnonzero(selected)
    interval = np.diff(seconds, prepend=seconds[0])
    interval[np.diff(positions, prepend=positions[0]) > 1] = 0.0
    seconds = np.cumsum(interval)

    amp_seconds = np.cumsum(0.5 * (amps + np.roll(amps, 1)) * interval)
    return pd.DataFrame(
        {
            TIME: seconds,
            CURRENT: amps,
            VOLTAGE: raw[cols.potential].to_numpy(dtype=float) * cell.unit_scaler_from_raw("V", "voltage"),
            CAPACITY: amp_seconds / 3600.0,
            CYCLE: raw[cols.cycle_num].to_numpy(),
            STEP: raw[cols.step_num].to_numpy(),
            _STEP_TIME: raw[cols.step_time].to_numpy(dtype=float) * to_seconds if cols.step_time in raw else np.nan,
            _INTERVAL: interval,
        }
    )


def to_pybamm_drive_cycle(
    cell: "CellpyCell", cycles: Cycles = None, *, zero_below: Optional[float] = None
) -> np.ndarray:
    """Return the measured current as a PyBaMM drive cycle.

    A model that is run with it gets the same current as the cell got, point by
    point. This is the safest way to compare a model with a measurement, because
    nothing has to be read out of the test protocol.

    Args:
        cell: The ``CellpyCell`` to take the raw data from.
        cycles: Cycle number, or several. All cycles if None.
        zero_below: Currents smaller than this (in A) are set to 0. Default is
            0.1 % of the largest current in the selected cycles.

    Returns:
        Array with two columns: time in seconds (from 0, strictly increasing)
        and current in A (positive in discharge). A row with the same time as
        the row before is put 1 µs later, which keeps a jump in current.

    Raises:
        ValueError: no data is selected, the time goes backwards, or fewer than
            two points are left.

    Examples:
        ```python
        load = pybamm.step.current(to_pybamm_drive_cycle(c, cycles=2))
        sim = pybamm.Simulation(model, parameter_values=params, experiment=pybamm.Experiment([load]))
        ```
    """
    data = to_pybamm_data(cell, cycles, zero_below=zero_below)
    # Rows with the same time are a jump in current. PyBaMM needs increasing times, so each is put a little later.
    same_time = data[TIME].diff() == 0
    seconds = data[TIME] + _JUMP * same_time.groupby((~same_time).cumsum()).cumsum()
    if len(data) < 2 or not seconds.iloc[-1] > seconds.iloc[0]:
        raise ValueError("a drive cycle needs at least two points in time")
    return np.column_stack([seconds, data[CURRENT]])


def to_pybamm_steps(
    cell: "CellpyCell",
    cycles: Cycles = None,
    *,
    zero_below: Optional[float] = None,
) -> list[tuple[str, ...]]:
    """Return the test protocol as PyBaMM experiment steps, read from the data.

    Each tester step becomes one line of text, such as
    ``"Charge at 0.00018 A until 4.2 V"``. The lines are a starting point: read
    them, and correct them where the protocol was something else.

    How a step is read:

    - no current: ``"Rest for ... seconds"``,
    - constant current: ``"Charge at ... A"`` or ``"Discharge at ... A"``,
    - constant voltage: ``"Hold at ... V"``,
    - neither: the average current, with a warning in the log.

    A step that lasted a whole number of 10 seconds is taken as ended by its
    timer (``"for 7200 seconds"``). Any other step is taken as ended by a limit:
    the last voltage of a current step (``"until 4.2 V"``), the last current of
    a voltage step (``"until 0.0001 A"``). A rest always ends on time. Steps
    with a single point (such as internal resistance readings) are left out.

    Args:
        cell: The ``CellpyCell`` to take the raw data from.
        cycles: Cycle number, or several. All cycles if None.
        zero_below: Currents smaller than this (in A) count as rest. Default is
            0.1 % of the largest current in the selected cycles.

    Returns:
        One tuple of step texts for each cycle, which is how PyBaMM takes
        cycles: ``pybamm.Experiment(steps)``. A cycle without a step of more
        than one point is left out.

    Raises:
        ValueError: no data is selected, the time goes backwards, or no step
            has more than one point.

    Examples:
        ```python
        steps = to_pybamm_steps(c, cycles=[2, 3])
        # [('Charge at 0.00018 A until 4.2 V', 'Rest for 1800 seconds', ...), (...)]
        experiment = pybamm.Experiment(steps, period="30 seconds")
        ```
    """
    data = _frame(cell, cycles, zero_below)
    new_step = (data[CYCLE] != data[CYCLE].shift()) | (data[STEP] != data[STEP].shift())

    by_cycle: dict[int, list[str]] = {}
    for _, step in data.groupby(new_step.cumsum(), sort=False):
        text = _step_text(step)
        if text is not None:
            by_cycle.setdefault(step[CYCLE].iloc[0], []).append(text)
    if not by_cycle:
        raise ValueError("no step with more than one point in the selected data")
    return [tuple(texts) for texts in by_cycle.values()]


def to_pybamm_experiment(
    cell: "CellpyCell",
    cycles: Cycles = None,
    *,
    zero_below: Optional[float] = None,
    **kwargs: Any,
) -> "pybamm.Experiment":
    """Return the test protocol as a ``pybamm.Experiment``, read from the data.

    This is ``pybamm.Experiment(to_pybamm_steps(cell, cycles), **kwargs)``. See
    `to_pybamm_steps` for how the steps are read, and use it instead if you want
    to look at the steps or correct them first.

    Args:
        cell: The ``CellpyCell`` to take the raw data from.
        cycles: Cycle number, or several. All cycles if None.
        zero_below: Currents smaller than this (in A) count as rest.
        **kwargs: Passed on to ``pybamm.Experiment``, for example
            ``period="30 seconds"`` or ``temperature="25 oC"``.

    Raises:
        ImportError: PyBaMM is not installed.
        ValueError: as for `to_pybamm_steps`.
    """
    try:
        import pybamm
    except ImportError as exc:
        raise ImportError("to_pybamm_experiment needs PyBaMM: pip install pybamm") from exc

    return pybamm.Experiment(to_pybamm_steps(cell, cycles, zero_below=zero_below), **kwargs)


def to_pybamm_ocp(
    cell: "CellpyCell",
    cycle: int,
    direction: Direction,
    stoichiometry: tuple[float, float],
    *,
    points: Optional[int] = 200,
    zero_below: Optional[float] = None,
) -> np.ndarray:
    """Return a measured voltage curve as open-circuit potential against stoichiometry.

    PyBaMM takes the open-circuit potential of an electrode as a table. A slow
    charge or discharge of a half-cell is the usual measurement of it. The curve
    still has the overpotential of the measurement in it, so use a low rate.

    Args:
        cell: The ``CellpyCell`` with the half-cell measurement.
        cycle: The cycle to take the curve from.
        direction: ``"charge"`` or ``"discharge"``, the direction of the
            tester's current: the voltage goes up in a charge.
        stoichiometry: The stoichiometry of the electrode at the start and at
            the end of the curve, for example ``(0.01, 0.9)`` for a graphite
            half-cell that is lithiated. cellpy cannot know these, and they
            decide the result. Stoichiometry is taken as linear in the capacity
            between the two.
        points: Give the curve on this many evenly spaced stoichiometries.
            None keeps every measured point with a new stoichiometry.
        zero_below: Currents smaller than this (in A) count as rest and are
            left out. Default is 0.1 % of the largest current in the cycle.

    Returns:
        Array with two columns: stoichiometry (increasing) and voltage in V.

    Raises:
        ValueError: there is no current in ``direction`` in the cycle, or
            ``direction`` is not one of the two.

    Examples:
        ```python
        ocp = to_pybamm_ocp(graphite, cycle=2, direction="discharge", stoichiometry=(0.01, 0.9))

        def graphite_ocp(sto):
            return pybamm.Interpolant(ocp[:, 0], ocp[:, 1], sto, name="graphite_ocp")

        params["Negative electrode OCP [V]"] = graphite_ocp
        ```
    """
    if direction not in ("charge", "discharge"):
        raise ValueError(f"direction must be 'charge' or 'discharge', not {direction!r}")

    data = to_pybamm_data(cell, cycle, zero_below=zero_below)
    # PyBaMM's current is negative in a charge.
    in_direction = (data[CURRENT] < 0 if direction == "charge" else data[CURRENT] > 0).to_numpy()
    curve = data[in_direction]
    if len(curve) < 2:
        raise ValueError(f"no {direction} current in cycle {cycle}")

    # Only the current in the direction counts, so a rest in the curve adds nothing.
    amps = data[CURRENT].abs().where(in_direction, 0.0).to_numpy()
    amp_seconds = np.concatenate([[0.0], np.cumsum(0.5 * (amps[1:] + amps[:-1]) * np.diff(data[TIME]))])
    amp_seconds = amp_seconds[in_direction] - amp_seconds[in_direction][0]
    start, end = stoichiometry
    sto = start + (end - start) * amp_seconds / amp_seconds[-1]
    volts = curve[VOLTAGE].to_numpy()

    order = np.argsort(sto, kind="stable")
    sto, volts = sto[order], volts[order]
    new = np.concatenate([[True], np.diff(sto) > 0])
    sto, volts = sto[new], volts[new]
    if points is not None:
        grid = np.linspace(sto[0], sto[-1], points)
        sto, volts = grid, np.interp(grid, sto, volts)
    return np.column_stack([sto, volts])


def _step_text(step: pd.DataFrame) -> Optional[str]:
    """One tester step as a PyBaMM step text. None for a step with a single point."""
    if len(step) < 2:
        return None
    # The tester's step time counts from the start of the step, which is before the first row.
    duration = step[_STEP_TIME].iloc[-1]
    if not duration > 0:
        duration = step[_INTERVAL].sum()
    if not duration > 0:
        return None

    amps, volts = step[CURRENT], step[VOLTAGE]
    for_time = f"for {_number(duration)} seconds"
    if (amps == 0).all():
        return f"Rest {for_time}"

    on_timer = abs(duration - _TIMER_STEP * round(duration / _TIMER_STEP)) < _TIMER_TOLERANCE
    mean = amps.mean()
    action = "Discharge" if mean > 0 else "Charge"
    constant_current = (amps.max() - amps.min()) < _CONSTANT_CURRENT_SHARE * abs(mean)
    constant_voltage = (volts.max() - volts.min()) < _CONSTANT_VOLTAGE

    if not constant_current and constant_voltage:
        end = for_time if on_timer else f"until {_number(abs(amps.iloc[-1]))} A"
        return f"Hold at {_number(volts.mean())} V {end}"
    if not constant_current:
        logger.warning(
            f"cycle {step[CYCLE].iloc[0]}, step {step[STEP].iloc[0]}: neither the current nor the voltage "
            "is constant; the step is given with its average current"
        )
        on_timer = True
    end = for_time if on_timer else f"until {_number(volts.iloc[-1])} V"
    return f"{action} at {_number(abs(mean))} A {end}"


def _number(value: float) -> str:
    """A number with four significant digits, without an exponent (PyBaMM does not read 1e-4)."""
    return np.format_float_positional(float(f"{value:.4g}"), trim="-")
