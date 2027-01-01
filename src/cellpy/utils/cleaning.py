"""Cleaning steps for raw data: remove spikes, interpolate, downsample (#1436).

Each step is a plain function that takes a raw frame and returns a new one. The
result depends only on the frame and the options, so the same steps on the same
raw data always give the same result. ``c.clean`` (see
`cellpy.readers.curation.Cleaner`) is the user entry point.

Every function works inside one step visit at a time (an unbroken run of rows
with the same test, cycle and step number). No value is mixed across a step
change, and the first and last row of each visit are always kept unchanged, so
the values that the step table and summary read there (end capacities, end
voltages, times) stay as the tester wrote them.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from pandas.api import types as pd_types

#: added when a time is divided by ``every``, so that rounding errors
#: (0.3 / 0.1 = 2.999...) do not move a row to the interval before
_ROUNDING = 1e-9


def remove_spikes(raw: pd.DataFrame, schema, *, threshold: float, column: str, window: int) -> pd.DataFrame:
    """Drop the rows where ``column`` is more than ``threshold`` from the median of its neighbours.

    Args:
        raw: The raw frame, in time order.
        schema: Column names (``c.schema.raw``).
        threshold: Largest accepted distance from the median, in the unit of ``column``.
        column: The column to check.
        window: Rows in the median, the checked row included. Odd, at least 3.

    Rows closer than ``window // 2`` to the start or end of a step visit are kept: they
    have too few neighbours to tell a spike from the jump at a step change.
    """
    if not threshold > 0:
        raise ValueError(f"threshold must be larger than 0 (got {threshold!r})")
    if window < 3 or window % 2 == 0:
        raise ValueError(f"window must be an odd number, 3 or larger (got {window!r})")
    _require_columns(raw, [column])

    half = window // 2
    visit = pd.Series(_visit_numbers(raw, schema))
    values = pd.Series(raw[column].to_numpy(dtype=float, na_value=np.nan))
    median = values.rolling(window, center=True, min_periods=window).median()
    inside_one_visit = visit.shift(half) == visit.shift(-half)
    is_spike = inside_one_visit & ((values - median).abs() > threshold)
    return raw[~is_spike.to_numpy()].reset_index(drop=True)


def downsample(raw: pd.DataFrame, schema, *, every: float) -> pd.DataFrame:
    """Keep the first row in each interval of ``every`` seconds, counted from the start of each step visit.

    The last row of each visit is kept too. Rows are picked, never averaged.
    """
    _check_every(every)
    _require_columns(raw, [schema.test_time])
    if raw.empty:
        return raw.copy()
    visit = _visit_numbers(raw, schema)
    first, last = _visit_edges(visit)
    time = raw[schema.test_time].to_numpy(dtype=float, na_value=np.nan)
    interval = np.floor((time - time[first][visit]) / every + _ROUNDING)

    keep = np.ones(len(raw), dtype=bool)
    keep[1:] = interval[1:] != interval[:-1]
    keep[first] = True
    keep[last] = True
    return raw[keep].reset_index(drop=True)


def interpolate(raw: pd.DataFrame, schema, *, every: float) -> pd.DataFrame:
    """Put each step visit on an even time grid with ``every`` seconds between the rows.

    The grid starts at the first row of the visit, and the last row is added at the end.
    Decimal numbers and dates are interpolated linearly in test time; a missing value
    stays missing in the intervals next to it. Other columns (whole numbers, text) take
    the value of the row before. The data points are numbered again, from the first one.
    """
    _check_every(every)
    _require_columns(raw, [schema.test_time, schema.datapoint_num])
    if raw.empty:
        return raw.copy()
    left, weight = _grid(raw, schema, every)

    # Rows on the grid that are also in ``raw`` have weight 0 and are copied as they are.
    out = raw.iloc[left].reset_index(drop=True)
    between = np.flatnonzero(weight > 0)
    rows, w = left[between], weight[between]
    for name in raw.columns:
        column = raw[name]
        if pd_types.is_float_dtype(column.dtype):
            values = column.to_numpy(dtype=float, na_value=np.nan)
            new = values[rows] + (values[rows + 1] - values[rows]) * w
            new = pd.array(new, dtype=column.dtype)  # Bio-Logic columns are float32
        elif pd_types.is_datetime64_any_dtype(column.dtype):
            before = column.iloc[rows].reset_index(drop=True)
            after = column.iloc[rows + 1].reset_index(drop=True)
            new = (before + (after - before) * w).astype(column.dtype)
        elif name == schema.epoch_time_utc:  # a date, stored as a whole number
            values = column.to_numpy()
            new = values[rows] + np.round((values[rows + 1] - values[rows]) * w).astype(values.dtype)
        else:
            continue
        filled = out[name].copy()
        filled.iloc[between] = new
        out[name] = filled
    start = int(raw[schema.datapoint_num].iloc[0])
    out[schema.datapoint_num] = np.arange(start, start + len(out))
    return out


#: the steps a recipe can hold, by name
CLEANING_STEPS = {
    "remove_spikes": remove_spikes,
    "interpolate": interpolate,
    "downsample": downsample,
}


def _grid(raw: pd.DataFrame, schema, every: float) -> tuple[np.ndarray, np.ndarray]:
    """For each new row: the raw row before it, and how far it is towards the next one (0 to 1)."""
    time = raw[schema.test_time].to_numpy(dtype=float, na_value=np.nan)
    lefts, weights = [], []
    first, last = _visit_edges(_visit_numbers(raw, schema))
    for start, end in zip(first, last, strict=True):
        t = time[start : end + 1]
        if not (np.diff(t) >= 0).all():
            raise ValueError(
                f"cannot interpolate: the test time is missing or goes backwards in "
                f"cycle {raw[schema.cycle_num].iloc[start]}, step {raw[schema.step_num].iloc[start]}"
            )
        # Rows before the last one: at least the first row, also if all have the same time.
        n = max(int(np.ceil((t[-1] - t[0]) / every - _ROUNDING)), min(len(t) - 1, 1))
        grid = t[0] + every * np.arange(n)
        left = np.searchsorted(t, grid, side="right") - 1
        gap = t[np.minimum(left + 1, len(t) - 1)] - t[left]
        weight = np.divide(grid - t[left], gap, out=np.zeros(n), where=gap > 0)
        left[:1], weight[:1] = 0, 0.0  # the first row, also if the next ones have the same time
        lefts.append(np.append(left, len(t) - 1) + start)
        weights.append(np.append(weight, 0.0))
    return np.concatenate(lefts), np.concatenate(weights)


def _visit_numbers(raw: pd.DataFrame, schema) -> np.ndarray:
    """Number the step visits 0, 1, 2 ...: one number per row."""
    keys = [name for name in (schema.test_id, schema.cycle_num, schema.step_num) if name in raw.columns]
    values = raw[keys]
    return (values != values.shift()).any(axis=1).to_numpy().cumsum() - 1


def _visit_edges(visit: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The first and the last row of each visit."""
    changes = np.flatnonzero(np.diff(visit))
    return np.append(0, changes + 1), np.append(changes, len(visit) - 1)


def _check_every(every: float) -> None:
    if not every > 0:
        raise ValueError(f"every must be a number of seconds larger than 0 (got {every!r})")


def _require_columns(raw: pd.DataFrame, names) -> None:
    missing = [name for name in names if name not in raw.columns]
    if missing:
        raise ValueError(f"the raw data has no column {', '.join(map(repr, missing))}; it has {list(raw.columns)}")
