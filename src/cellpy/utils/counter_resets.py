"""Restart capacity and energy counters at caller-named steps (#1297).

Some schedules loop many steps inside one cycle and never reset the
cumulative capacity counter. The cycle's last point, which the summary reads
as the cycle's capacity, is then the gross throughput of the whole loop. See
``.issueflows/04-designs-and-guides/counter-reset-inside-cycle.md`` for the
decision this module implements.

The rule, for one counter column and one cut:

* A cut names a step occurrence: ``(test_id, cycle_num, step_num)``, or
  ``(test_id, cycle_num, step_num, visit)`` to pick the n-th visit (counted
  from 1) when the step repeats inside the cycle. Without ``visit`` every
  visit of that step is cut.
* At the first row of a cut visit the counter restarts at 0: the value of the
  row just before it is subtracted from that row to the end of the cycle.
* The cycle total is then the increments after the last cut, which is what
  the missing reset would have given.

Nothing here runs unless the caller asks, and every call that changes values
emits a `CounterResetWarning`. `CellpyCell.reset_counters_at` is the user
entry point; `reset_counters_frame` is the pure function behind it.

Example, one cycle of a discharge counter, cut at step 3::

    step  type          counter    ->  result
    1     pulse         0 .. 2         0 .. 2
    2     rest          2              2
    3     discharge     2 .. 66        0 .. 64
    4     rest          66             64
"""

from __future__ import annotations

import warnings
from dataclasses import asdict, dataclass
from typing import Iterable, Optional, Sequence

import numpy as np
import pandas as pd

DIRECTIONS = ("charge", "discharge")

# Native names first, then the legacy (1.x) names.
_RAW_NAMES = {
    "test_id": ("test_id",),
    "cycle": ("cycle_num", "cycle_index"),
    "step": ("step_num", "step_index"),
    "charge_capacity": ("cumulative_charge_capacity", "charge_capacity"),
    "discharge_capacity": ("cumulative_discharge_capacity", "discharge_capacity"),
    "charge_energy": ("cumulative_charge_energy", "charge_energy"),
    "discharge_energy": ("cumulative_discharge_energy", "discharge_energy"),
}


class CounterResetWarning(UserWarning):
    """Raw counter values were changed by a caller-named counter reset."""


@dataclass(frozen=True)
class CounterCut:
    """One step occurrence where the counters restart at 0.

    Attributes:
        test_id: The raw frame's ``test_id`` (0 for a single, unmerged test).
        cycle: Cycle number.
        step: Step number.
        visit: Which visit of the step inside the cycle, counted from 1.
            None cuts every visit.
        columns: Directions the cut applies to: ``"charge"`` and/or
            ``"discharge"``. Capacity and energy of a direction go together.
    """

    test_id: int
    cycle: int
    step: int
    visit: Optional[int] = None
    columns: tuple[str, ...] = ("discharge",)

    def to_record(self) -> dict:
        """A JSON-friendly dict, as stored in the cell's metadata."""
        record = asdict(self)
        record["columns"] = list(self.columns)
        return record

    @classmethod
    def from_record(cls, record: dict) -> "CounterCut":
        """Inverse of `to_record`."""
        return cls(
            test_id=int(record["test_id"]),
            cycle=int(record["cycle"]),
            step=int(record["step"]),
            visit=None if record.get("visit") is None else int(record["visit"]),
            columns=tuple(record.get("columns") or ("discharge",)),
        )


def make_cuts(cuts: Iterable[Sequence[int]], columns: Iterable[str] = ("discharge",)) -> list[CounterCut]:
    """Turn ``(test_id, cycle, step[, visit])`` tuples into `CounterCut` objects.

    Raises:
        ValueError: On a malformed cut or an unknown direction.
    """
    columns = (columns,) if isinstance(columns, str) else tuple(columns)
    unknown = [c for c in columns if c not in DIRECTIONS]
    if unknown or not columns:
        raise ValueError(f"columns must be one or both of {DIRECTIONS} (got {columns!r})")
    result: list[CounterCut] = []
    for cut in cuts:
        if isinstance(cut, CounterCut):
            result.append(cut)
            continue
        cut = tuple(cut)
        if len(cut) not in (3, 4):
            raise ValueError(f"a cut is (test_id, cycle_num, step_num[, visit]) (got {cut!r})")
        visit = int(cut[3]) if len(cut) == 4 and cut[3] is not None else None
        if visit is not None and visit < 1:
            raise ValueError(f"visit is counted from 1 (got {visit} in {cut!r})")
        result.append(CounterCut(int(cut[0]), int(cut[1]), int(cut[2]), visit, columns))
    return result


def reset_counters_frame(raw: pd.DataFrame, cuts: Sequence[CounterCut]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Restart the named counters at each cut. Returns a new frame.

    The rows must be in time order. A raw frame without a ``test_id`` column
    is treated as test 0.

    Args:
        raw: The raw frame.
        cuts: The cuts, see `CounterCut`.

    Returns:
        ``(new_raw, report)``. ``report`` has one row per cut cycle and
        counter column: ``test_id``, ``cycle``, ``steps`` (the cut steps),
        ``column``, ``total_before``, ``total_after``.

    Raises:
        ValueError: When a cut matches no rows, or a needed column is missing.
    """
    names = _resolve(raw)
    out = raw.copy()
    tests = raw[names["test_id"]].to_numpy() if names["test_id"] else np.zeros(len(raw), dtype=int)
    cycles = raw[names["cycle"]].to_numpy()
    steps = raw[names["step"]].to_numpy()

    # Group the cuts by cycle so each cycle is handled once, in time order.
    by_cycle: dict[tuple[int, int], list[CounterCut]] = {}
    for cut in cuts:
        by_cycle.setdefault((cut.test_id, cut.cycle), []).append(cut)

    report_rows = []
    for (test_id, cycle), cycle_cuts in by_cycle.items():
        rows = np.flatnonzero((tests == test_id) & (cycles == cycle))
        if rows.size == 0:
            raise ValueError(f"counter reset: no raw rows for test_id={test_id}, cycle {cycle}")
        visit_starts = _visit_starts(steps[rows])  # positions inside `rows`

        # Which positions to cut, per counter column.
        cut_positions: dict[str, set[int]] = {}
        for cut in cycle_cuts:
            starts = [p for p in visit_starts if steps[rows[p]] == cut.step]
            if cut.visit is not None:
                starts = starts[cut.visit - 1 : cut.visit]
            if not starts:
                visit = "" if cut.visit is None else f", visit {cut.visit}"
                raise ValueError(f"counter reset: step {cut.step}{visit} not found in test_id={test_id}, cycle {cycle}")
            for column in _counter_columns(cut.columns, names, raw):
                cut_positions.setdefault(column, set()).update(starts)

        cut_steps = sorted({cut.step for cut in cycle_cuts})
        for column, positions in cut_positions.items():
            values = out[column].to_numpy(dtype=float, copy=True)
            cycle_values = values[rows]
            before = _last_finite(cycle_values)
            _restart_at(cycle_values, sorted(positions))
            values[rows] = cycle_values
            out[column] = values
            report_rows.append(
                {
                    "test_id": test_id,
                    "cycle": cycle,
                    "steps": cut_steps,
                    "column": column,
                    "total_before": before,
                    "total_after": _last_finite(cycle_values),
                }
            )

    report = pd.DataFrame(report_rows, columns=["test_id", "cycle", "steps", "column", "total_before", "total_after"])
    return out, report


def warn_about_changes(report: pd.DataFrame, stacklevel: int = 3) -> None:
    """Emit one `CounterResetWarning` naming the cycles, steps and totals changed."""
    changed = report[~np.isclose(report.total_before, report.total_after, equal_nan=True)]
    if changed.empty:
        return
    lines = [
        f"test_id={r.test_id} cycle {r.cycle} steps {r.steps}: {r.column} {r.total_before:.6g} -> {r.total_after:.6g}"
        for r in changed.itertuples()
    ]
    warnings.warn(
        "reset_counters_at rewrote raw counter values (cycle totals before -> after):\n  " + "\n  ".join(lines),
        CounterResetWarning,
        stacklevel=stacklevel,
    )


def _resolve(raw: pd.DataFrame) -> dict:
    names = {}
    for key, candidates in _RAW_NAMES.items():
        names[key] = next((c for c in candidates if c in raw.columns), None)
    for key in ("cycle", "step"):
        if names[key] is None:
            raise ValueError(f"counter reset: raw frame has no {key} column (tried {_RAW_NAMES[key]})")
    return names


def _counter_columns(directions, names, raw) -> list[str]:
    """Raw columns for the directions: capacity (required) and energy (if present)."""
    columns = []
    for direction in directions:
        capacity = names[f"{direction}_capacity"]
        if capacity is None:
            raise ValueError(f"counter reset: raw frame has no {direction} capacity column")
        columns.append(capacity)
        if names[f"{direction}_energy"] is not None:
            columns.append(names[f"{direction}_energy"])
    return columns


def _visit_starts(steps: np.ndarray) -> list[int]:
    """Positions where a new visit (contiguous run of one step number) begins."""
    if steps.size == 0:
        return []
    change = np.flatnonzero(steps[1:] != steps[:-1]) + 1
    return [0, *change.tolist()]


def _restart_at(values: np.ndarray, positions: list[int]) -> None:
    """In place: at each position, subtract the value just before it from there on.

    A cut at the cycle's first row has nothing before it and changes nothing.
    NaN readings before a cut are skipped back to the last finite one.
    """
    for position in positions:
        previous = values[:position]
        finite = previous[np.isfinite(previous)]
        if finite.size == 0:
            continue
        values[position:] -= finite[-1]


def _last_finite(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    return float(finite[-1]) if finite.size else float("nan")
