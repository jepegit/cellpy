"""Impedance spectra (EIS) that sit inside the cycling record of a cell.

```python
from cellpy import eis

points = eis.get_eis(c)            # one row per frequency point
spectra = eis.get_eis_spectra(c)   # one row per sweep, with the state of the cell
```

Some testers write the impedance points of an EIS step into the same file as
the cycling data, as ordinary rows with a frequency. cellpy keeps those rows in
the raw data. The functions here find them, split them into sweeps and say
where each sweep sits in the life of the cell.

- Frequencies are in Hz and impedances in Ohm (as the tester gives them).
- ``z_imag`` is signed: negative for a capacitive response. This is what
  impedance.py and pyimpspec expect; a Nyquist plot shows ``-z_imag``.
- Fitting is left to other libraries; see ``cellpy.exporters.to_eis_arrays``
  and ``cellpy.exporters.to_eis_csv`` for handing the spectra over.

Tried on Bio-Logic Modulo Bat files (``freq``, ``|Z|`` and ``Phase(Z)``). Files
that hold only an EIS technique, and spectra from another instrument, are not
read yet.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

STEP_TYPE = "eis"

# Names in the raw data. They have no place in the cellpy-core schema yet, so
# the loaders pass them through under their old cellpy names.
FREQUENCY = "frequency"
PHASE = "aci_phase_angle"  # degrees
# |Z|, in order of preference. Arbin and Maccor files have "ac_impedance" for
# |Z| and "amplitude" for the excitation; the Bio-Logic loader has only
# "amplitude", and there it holds |Z|.
MODULUS_CANDIDATES = ("ac_impedance", "amplitude")

POINT_COLUMNS = [
    "spectrum",
    "cycle_num",
    "step_num",
    "datapoint_num",
    "test_time",
    "frequency",
    "z_real",
    "z_imag",
    "potential",
    "current",
]


def has_eis(cell: "CellpyCell") -> bool:
    """True if the raw data of the cell has impedance points."""
    return bool(_is_impedance_point(cell.data.raw).any())


def get_eis(cell: "CellpyCell") -> pd.DataFrame:
    """The impedance points of the cell, one row per frequency.

    Args:
        cell: a cell with raw data.

    Returns:
        A frame with the columns ``spectrum`` (the sweep number, from 1, in
        time order), ``cycle_num``, ``step_num``, ``datapoint_num``,
        ``test_time``, ``frequency`` (Hz), ``z_real`` and ``z_imag`` (Ohm,
        ``z_imag`` signed), ``potential`` and ``current`` (as measured during
        the point, in raw units). Empty if the cell has no impedance points.
    """
    raw = cell.data.raw
    hdr = cell.schema.raw
    is_point = _is_impedance_point(raw)
    if not is_point.any():
        return pd.DataFrame(columns=POINT_COLUMNS)

    rows = raw.loc[is_point].sort_values(hdr.datapoint_num)
    modulus = rows[_modulus_column(raw)].to_numpy(dtype=np.float64)
    phase = np.deg2rad(rows[PHASE].to_numpy(dtype=np.float64))
    points = pd.DataFrame(
        {
            "cycle_num": rows[hdr.cycle_num].to_numpy(),
            "step_num": rows[hdr.step_num].to_numpy(),
            "datapoint_num": rows[hdr.datapoint_num].to_numpy(),
            "test_time": rows[hdr.test_time].to_numpy(dtype=np.float64),
            "frequency": rows[FREQUENCY].to_numpy(dtype=np.float64),
            "z_real": modulus * np.cos(phase),
            "z_imag": modulus * np.sin(phase),
            "potential": rows[hdr.potential].to_numpy(dtype=np.float64),
            "current": rows[hdr.current].to_numpy(dtype=np.float64),
        }
    )
    points.insert(0, "spectrum", _sweep_numbers(points))
    return points[POINT_COLUMNS]


def get_eis_spectra(cell: "CellpyCell") -> pd.DataFrame:
    """The impedance sweeps of the cell, one row per sweep.

    Each row says where the sweep sits in the cycling record and gives a few
    numbers that need no model.

    Args:
        cell: a cell with raw data.

    Returns:
        A frame indexed by ``spectrum`` with the columns

        - ``cycle_num``, ``step_num``: the step the sweep was run in.
        - ``test_time_start``, ``duration`` (s), ``n_points``,
          ``frequency_max``, ``frequency_min`` (Hz).
        - ``potential_before``, ``charge_before``, ``discharge_before``: the
          last row before the sweep (raw units, cumulative capacities), empty
          if the sweep opens the file.
        - ``z_real_at_frequency_max``, ``z_real_at_frequency_min`` (Ohm): the
          real part at the two ends of the sweep.
        - ``z_abs_at_1khz`` (Ohm): ``|Z|`` at 1 kHz, interpolated on
          log(frequency); empty if 1 kHz is outside the sweep.
        - ``frequency_at_top`` (Hz): where ``-z_imag`` is largest.
    """
    points = get_eis(cell)
    raw = cell.data.raw.sort_values(cell.schema.raw.datapoint_num)
    rows = [_describe_sweep(cell, raw, sweep) for _, sweep in points.groupby("spectrum")]
    columns = [
        "spectrum",
        "cycle_num",
        "step_num",
        "test_time_start",
        "duration",
        "n_points",
        "frequency_max",
        "frequency_min",
        "potential_before",
        "charge_before",
        "discharge_before",
        "z_real_at_frequency_max",
        "z_real_at_frequency_min",
        "z_abs_at_1khz",
        "frequency_at_top",
    ]
    return pd.DataFrame(rows, columns=columns).set_index("spectrum")


def label_eis_steps(cell: "CellpyCell", keep_step_numbers: Iterable[int] = ()) -> int:
    """Give the steps that hold impedance points the step type ``"eis"``.

    Called by ``make_step_table``. ``keep_step_numbers`` are step numbers whose
    type the caller has set; they are left as they are.

    The step table comes from cellpy-core, which does not know impedance points
    and leaves such a step without a type (or types it by its current). A step
    counts as an EIS step when more than half of its rows are impedance points.

    Returns:
        The number of steps that were labelled.
    """
    steps = cell.data.steps
    if steps is None or len(steps) == 0 or not has_eis(cell):
        return 0

    raw, raw_hdr, steps_hdr = cell.data.raw, cell.schema.raw, cell.schema.steps
    if cell.native_schema:
        first, last = steps_hdr.datapoint_num_first, steps_hdr.datapoint_num_last
    else:  # the old runtime has no schema name for these
        first, last = "point_first", "point_last"

    datapoints = np.sort(raw[raw_hdr.datapoint_num].to_numpy())
    impedance_points = np.sort(raw.loc[_is_impedance_point(raw), raw_hdr.datapoint_num].to_numpy())

    def count_between(values: np.ndarray) -> np.ndarray:
        low = np.searchsorted(values, steps[first].to_numpy(), side="left")
        high = np.searchsorted(values, steps[last].to_numpy(), side="right")
        return high - low

    is_eis_step = 2 * count_between(impedance_points) > count_between(datapoints)
    is_eis_step &= ~steps[steps_hdr.step_num].isin(list(keep_step_numbers)).to_numpy()
    steps.loc[is_eis_step, steps_hdr.step_type] = STEP_TYPE
    return int(is_eis_step.sum())


def _modulus_column(raw: pd.DataFrame) -> str | None:
    """The raw column that holds |Z|: the first candidate with values on rows
    that have a frequency, or None."""
    if FREQUENCY not in raw.columns:
        return None
    has_frequency = raw[FREQUENCY] > 0
    for name in MODULUS_CANDIDATES:
        if name in raw.columns and raw.loc[has_frequency, name].notna().any():
            return name
    return None


def _is_impedance_point(raw: pd.DataFrame) -> pd.Series:
    """Rows that have a frequency, a modulus and a phase."""
    modulus = _modulus_column(raw)
    if modulus is None or PHASE not in raw.columns:
        return pd.Series(False, index=raw.index)
    return (raw[FREQUENCY] > 0) & raw[modulus].notna() & raw[PHASE].notna()


def _sweep_numbers(points: pd.DataFrame) -> np.ndarray:
    """Number the sweeps from 1: a new one starts in a new step, and where the
    frequency turns inside a step."""
    step = points[["cycle_num", "step_num"]]
    is_start = step.ne(step.shift()).any(axis=1).to_numpy().copy()
    frequency = points["frequency"].to_numpy()
    step_starts = np.flatnonzero(is_start)
    for first, end in zip(step_starts, [*step_starts[1:], len(frequency)], strict=True):
        is_start[first + _sweep_starts_in_step(frequency[first:end])] = True
    return np.cumsum(is_start)


def _sweep_starts_in_step(frequency: np.ndarray) -> np.ndarray:
    """Positions where a new sweep starts inside one step (not the first point).

    A sweep runs one way. Two things end it:

    - a jump back to the start frequency: one change against the direction,
      followed by the old direction again. The new sweep starts at the jump.
    - a turn: the frequency goes on in the new direction. The new sweep
      starts after the turning point, or at its second measurement when the
      turning frequency was measured twice.

    A frequency that is measured several times in a row is one place in the
    sweep: it starts no sweep of its own.
    """
    # runs of equal frequency: where each begins, and the direction into it
    run_first = np.flatnonzero(np.r_[True, np.diff(frequency) != 0])
    direction = np.sign(np.diff(frequency[run_first]))  # direction[j - 1]: into run j
    run_length = np.diff(np.r_[run_first, len(frequency)])

    starts = []
    j = 2
    while j < len(run_first):
        if direction[j - 1] == direction[j - 2]:
            j += 1
            continue
        is_jump_back = j + 1 < len(run_first) and direction[j] != direction[j - 1]
        if is_jump_back:
            starts.append(run_first[j])
            j += 2  # the run after the jump goes on in the old direction
        else:
            turning_point_measured_twice = run_length[j - 1] > 1
            starts.append(run_first[j - 1] + 1 if turning_point_measured_twice else run_first[j])
            j += 1
    return np.array(starts, dtype=int)


def _describe_sweep(cell: "CellpyCell", raw: pd.DataFrame, sweep: pd.DataFrame) -> dict:
    """One row of the spectra table."""
    hdr = cell.schema.raw
    before = raw.loc[raw[hdr.datapoint_num] < sweep["datapoint_num"].iloc[0]]
    last = before.iloc[-1] if len(before) else {}

    by_frequency = sweep.sort_values("frequency").drop_duplicates("frequency")
    frequency = by_frequency["frequency"].to_numpy()
    z_abs = np.hypot(by_frequency["z_real"], by_frequency["z_imag"]).to_numpy()
    return {
        "spectrum": sweep["spectrum"].iloc[0],
        "cycle_num": sweep["cycle_num"].iloc[0],
        "step_num": sweep["step_num"].iloc[0],
        "test_time_start": sweep["test_time"].iloc[0],
        "duration": sweep["test_time"].iloc[-1] - sweep["test_time"].iloc[0],
        "n_points": len(sweep),
        "frequency_max": frequency[-1],
        "frequency_min": frequency[0],
        "potential_before": last.get(hdr.potential, np.nan),
        "charge_before": last.get(getattr(hdr, "cumulative_charge_capacity", "charge_capacity"), np.nan),
        "discharge_before": last.get(getattr(hdr, "cumulative_discharge_capacity", "discharge_capacity"), np.nan),
        "z_real_at_frequency_max": by_frequency["z_real"].iloc[-1],
        "z_real_at_frequency_min": by_frequency["z_real"].iloc[0],
        "z_abs_at_1khz": np.interp(3.0, np.log10(frequency), z_abs, left=np.nan, right=np.nan),
        "frequency_at_top": by_frequency["frequency"].iloc[int(np.argmin(by_frequency["z_imag"].to_numpy()))],
    }
