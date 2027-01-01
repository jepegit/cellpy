"""Hand a loaded cell to `ampworks <https://github.com/NatLabRockies/ampworks>`_.

ampworks (NatLabRockies, BSD-3-Clause) has analyses that cellpy does not have:
GITT, ICI, HPPC, and half-cell fitting of dQ/dV with loss of lithium and active
material. `to_ampworks` gives it the data in the columns, units and signs it
expects, so any file that cellpy can load can be used there::

    import ampworks as amp
    from cellpy.exporters import to_ampworks

    data = to_ampworks(c, cycles=5, direction="charge")
    params = amp.gitt.extract_params(data, radius=1.8e-6)

ampworks is imported only when `to_ampworks` is called.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal, Optional, Union

import numpy as np
import pandas as pd

from cellpy.filters import filter_cycles

if TYPE_CHECKING:
    import ampworks

    from cellpy.readers.cellreader import CellpyCell

Direction = Literal["charge", "discharge"]

# Currents below this share of the largest current count as rest. Testers log
# small currents in steps without load, and ampworks needs exactly 0 there.
_REST_SHARE = 1e-3


def to_ampworks(
    cell: "CellpyCell",
    cycles: Optional[Union[int, Iterable[int]]] = None,
    direction: Optional[Direction] = None,
    *,
    rests: bool = True,
    zero_below: Optional[float] = None,
) -> "ampworks.Dataset":
    """Return the raw data of a cell as an ``ampworks.Dataset``.

    Args:
        cell: The ``CellpyCell`` to take the raw data from.
        cycles: Cycle number, or several. All cycles if None.
        direction: ``"charge"`` or ``"discharge"`` gives only that part of the
            selection, with the rests before and after it. Needed for GITT, ICI
            and dQ/dV fitting, which take one direction at a time. Leave it out
            for HPPC, which has pulses in both directions. The direction is that
            of the tester's current, also for half-cells: the voltage goes up
            in a charge.
        rests: Set to False to leave out the rows without current. Use this for
            dQ/dV fitting.
        zero_below: Currents smaller than this (in A) are set to 0, because
            ampworks finds rests by looking for exactly 0. Default is 0.1 % of
            the largest current in the selected cycles.

    Returns:
        ``ampworks.Dataset`` (a ``pandas.DataFrame``) with ``Seconds`` (from 0),
        ``Amps`` (positive in charge), ``Volts``, ``Cycle``, ``Step`` and
        ``State`` (C, D or R). With ``direction`` also ``Ah`` (the tester's
        capacity, from 0) and ``SOC`` (0 to 1 in charge, 1 to 0 in discharge;
        relative to the selected part, not to the capacity of the cell).

    Raises:
        ImportError: ampworks is not installed.
        ValueError: no data is selected, there is no current or capacity in ``direction``,
            the part has current in the other direction in between, or the time
            goes backwards.

    Examples:
        ```python
        import ampworks as amp
        from cellpy.exporters import to_ampworks

        gitt = to_ampworks(c, cycles=5, direction="charge")
        params = amp.gitt.extract_params(gitt, radius=1.8e-6)

        hppc = to_ampworks(c, cycles=3)
        resistance = amp.hppc.extract_impedance(hppc, tmax=31)
        ```
    """
    try:
        import ampworks as amp
    except ImportError as exc:
        raise ImportError("to_ampworks needs ampworks: pip install ampworks") from exc

    return amp.Dataset(_ampworks_frame(cell, cycles, direction, rests=rests, zero_below=zero_below))


def _ampworks_frame(cell, cycles, direction, *, rests=True, zero_below=None) -> pd.DataFrame:
    """The columns that ampworks expects, as a plain pandas frame."""
    if direction not in (None, "charge", "discharge"):
        raise ValueError(f"direction must be 'charge', 'discharge' or None, not {direction!r}")

    cols = cell.schema.raw
    raw = filter_cycles(cell.data.raw, cycles=cycles, column=cols.cycle_num)
    if raw.empty:
        raise ValueError(f"no raw data for cycles={cycles}")

    amps = raw[cols.current].to_numpy(dtype=float) * cell.unit_scaler_from_raw("A", "current")
    if zero_below is None:
        zero_below = _REST_SHARE * np.nanmax(np.abs(amps))
    amps = np.where(np.abs(amps) < zero_below, 0.0, amps)

    frame = pd.DataFrame(
        {
            "Seconds": raw[cols.test_time].to_numpy(dtype=float) * cell.unit_scaler_from_raw("s", "time"),
            "Amps": amps,
            "Volts": raw[cols.potential].to_numpy(dtype=float) * cell.unit_scaler_from_raw("V", "voltage"),
            "Cycle": raw[cols.cycle_num].to_numpy(),
            "Step": raw[cols.step_num].to_numpy(),
            "State": np.select([amps > 0, amps < 0], ["C", "D"], default="R"),
        }
    )
    if direction is not None:
        # Both counters: current runs in one direction only, and some loaders
        # book it on the other counter.
        gained: Any = sum(
            _increments(raw[counter], raw[cols.cycle_num])
            for counter in (cols.cumulative_charge_capacity, cols.cumulative_discharge_capacity)
        )
        frame["Ah"] = gained.cumsum().to_numpy() * cell.unit_scaler_from_raw("Ah", "charge")
        frame = _one_direction(frame, direction)

    if (frame["Seconds"].diff() < 0).any():
        raise ValueError("the time goes backwards in the selected data; select cycles from one test")
    if not rests:
        frame = frame[frame["State"] != "R"]
        if frame.empty:
            raise ValueError("no current in the selected cycles")
    frame = frame.reset_index(drop=True)

    frame["Seconds"] -= frame["Seconds"].iloc[0]
    if direction is not None:
        frame["Ah"] -= frame["Ah"].iloc[0]
        if not frame["Ah"].iloc[-1] > 0:
            raise ValueError(f"no {direction} capacity in the selected data, so there is no SOC")
        share = frame["Ah"] / frame["Ah"].iloc[-1]
        frame["SOC"] = share if direction == "charge" else 1.0 - share
    return frame


def _one_direction(frame: pd.DataFrame, direction: Direction) -> pd.DataFrame:
    """The rows with current in ``direction`` and the rests before, between and after them."""
    wanted, other = ("C", "D") if direction == "charge" else ("D", "C")
    positions = np.flatnonzero(frame["State"] == wanted)
    if len(positions) == 0:
        raise ValueError(f"no {direction} current in the selected cycles")

    first, last = positions[0], positions[-1]
    others = np.flatnonzero(frame["State"] == other)
    if ((others > first) & (others < last)).any():
        raise ValueError(
            f"the {direction} is interrupted by current in the other direction; "
            "select one cycle, or leave out direction (HPPC)"
        )
    start = others[others < first].max(initial=-1) + 1
    stop = others[others > last].min(initial=len(frame))
    return frame.iloc[start:stop].copy()


def _increments(counter: pd.Series, cycle: pd.Series) -> pd.Series:
    """What a capacity counter gained at each row.

    A counter that falls below half its value, or falls at all where a new
    cycle starts, has restarted from 0. Another drop is noise, and counts as no gain until the counter has passed its
    earlier highest value.
    """
    values = counter.astype(float)
    before = values.shift()
    restarted = (values < 0.5 * before) | ((values < before) & (cycle != cycle.shift()))
    highest = values.groupby(restarted.cumsum()).cummax()
    gained = highest.diff().fillna(0.0)
    return gained.where(~restarted, values)
