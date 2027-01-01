"""Write a small Neware csv with a CCCV charge, as one step or as two (#312).

The current and potential are computed, so the row where the constant-voltage
part starts and its share of the charge capacity are known.
"""

from __future__ import annotations

import csv
import datetime as dt
import math
from dataclasses import dataclass, field
from pathlib import Path

from tests.incremental_support import NEWARE_UIO

MINUTE = 1 / 60  # h
CURRENT = 1.0  # A
V_MIN, V_MAX = 3.0, 4.2
CC_ROWS, CV_ROWS, REST_ROWS, DISCHARGE_ROWS = 60, 40, 5, 70
DECAY_ROWS = 12.0  # rows until the CV current has fallen to 1/e

REST_1, CHARGE, REST_2, DISCHARGE, CV_CHARGE = 1, 2, 3, 4, 5  # step numbers
ROWS_PER_CYCLE = 2 * REST_ROWS + CC_ROWS + CV_ROWS + DISCHARGE_ROWS


@dataclass
class CccvFile:
    """The written file and what a correct split of it gives."""

    path: Path
    first_cv_points: list = field(default_factory=list)  # data point, one per cycle
    last_cc_points: list = field(default_factory=list)
    cv_share: float = 0.0  # percent; the same for every cycle


def _cccv_currents() -> list:
    cv = [CURRENT * math.exp(-(i + 1) / DECAY_ROWS) for i in range(CV_ROWS)]
    return [CURRENT] * CC_ROWS + cv


def write_cccv_file(path: Path, n_cycles: int = 3, separate_steps: bool = False) -> CccvFile:
    """Write ``n_cycles`` of rest, CCCV charge, rest and discharge.

    The charge is one step (``CHARGE``), or with ``separate_steps`` two: the
    constant-voltage part is then step ``CV_CHARGE``.
    """
    with open(NEWARE_UIO, encoding="utf-8") as fh:
        header = next(csv.reader(fh))
    result = CccvFile(path=path)
    charge_currents = _cccv_currents()
    # As in the step table: last capacity minus the first one in the CV part.
    cv_capacity = sum(charge_currents[CC_ROWS + 1 :])
    result.cv_share = 100 * cv_capacity / sum(charge_currents)

    start = dt.datetime(2026, 1, 1)
    rows, point = [], 0
    for cycle in range(1, n_cycles + 1):
        steps = [
            (REST_1, "Rest", [0.0] * REST_ROWS, lambda i: V_MIN),
            (CHARGE, "CCCV Chg", charge_currents, lambda i: min(V_MAX, V_MIN + (V_MAX - V_MIN) * (i + 1) / CC_ROWS)),
            (REST_2, "Rest", [0.0] * REST_ROWS, lambda i: V_MAX - 0.02),
            (DISCHARGE, "CC DChg", [-CURRENT] * DISCHARGE_ROWS, lambda i: V_MAX - 1.2 * (i + 1) / DISCHARGE_ROWS),
        ]
        for step, name, currents, potential in steps:
            charge = discharge = 0.0  # Neware counts from zero in each step
            for i, current in enumerate(currents):
                point += 1
                is_cv_step = separate_steps and step == CHARGE and i >= CC_ROWS
                if is_cv_step and i == CC_ROWS:
                    charge = 0.0
                charge += max(current, 0) * MINUTE
                discharge += max(-current, 0) * MINUTE
                if step == CHARGE and i == CC_ROWS:
                    result.first_cv_points.append(point)
                    result.last_cc_points.append(point - 1)
                values = {
                    "DataPoint": point,
                    "Cycle Index": cycle,
                    "Step Index": CV_CHARGE if is_cv_step else step,
                    "Step Type": "CV Chg" if is_cv_step else name,
                    "Time": str(dt.timedelta(minutes=i)).zfill(8),
                    "Cumulative Time": str(dt.timedelta(minutes=point - 1)).zfill(8),
                    "Current(A)": f"{current:.8f}",
                    "Voltage(V)": f"{potential(i):.4f}",
                    "Chg. Cap.(Ah)": f"{charge:.8f}",
                    "DChg. Cap.(Ah)": f"{discharge:.8f}",
                    "Date": (start + dt.timedelta(minutes=point - 1)).strftime("%Y-%m-%d %H:%M:%S"),
                    "Module start-stop switch": "Close",
                }
                rows.append([values.get(column, 0) for column in header])
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)
    return result
