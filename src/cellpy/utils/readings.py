"""Check-up readings: one named value per quantity for a loaded cell.

A check-up test (a slow capacity cycle, a resistance pulse, an OCV rest) is
usually reduced to a handful of numbers: the discharge capacity, the DC
resistance, the open-circuit voltage at the end. Databases store those
numbers per test and plot them over a cell's life. This module picks them out
of a loaded `CellpyCell` with explicit units, so every consumer does not have
to rediscover which summary column is in which unit::

    import cellpy
    from cellpy.utils.readings import checkup_readings

    c = cellpy.get("Test25205.csv", instrument="pec_csv")
    for r in checkup_readings(c):
        print(r.name, r.value, r.unit)

Rules (each reading is left out when its rule does not apply):

- ``capacity`` / ``charge_capacity``: the discharge / charge capacity of the
  chosen cycle, in Ah. A cycle counts only if its step table has a
  ``discharge`` / ``charge`` step, so the noise of a rest-only test is not
  reported as a capacity.
- ``dc_resistance``: the IR value recorded on discharge (``ir_discharge``) in
  the chosen cycle, in mOhm. Zero or missing means "not measured".
- ``ocv``: the voltage at the last point of the test, in V, if the test
  ends at rest: its last step is a rest or relaxation step in the step table
  (``rest``, ``ocvrlx_up``, ``ocvrlx_down``). Without a step table, the
  current at the last point must be below ``rest_current`` (A).

The chosen cycle is ``cycle`` if given, else depends on ``cycle_policy``:

- ``"complete"`` (default): the last complete cycle (one with both a
  discharge and a charge step), else the last cycle with a discharge step.
- ``"balanced"``: among complete cycles, the last one whose charge and
  discharge capacities are within ``balance_tolerance`` of each other
  (``|Qch/Qdis - 1| <= balance_tolerance``). Falls back to the
  ``"complete"`` choice when no cycle is balanced. Use this to skip pulse /
  HPPC blocks that move far more Ah in one direction than the other.

Opt-in ``rates=`` (e.g. ``("3c4", "c4", "c20")``) picks one cycle per rate
token from the step table (peak ``c_rate`` within ``rate_tolerance``, default
``0.05`` absolute C-rate units) and returns rated names such as
``capacity_c4``. When any rated capacity is produced, anonymous ``capacity`` /
``charge_capacity`` are omitted. Token grammar lives in
``cellpy.utils.rate_token``; matching in ``cellpy.utils.rate_match``.

A test that stops in the middle of a cycle then reports the cycle before it.
Values are read from the base summary columns, which are in the tester's
units (``c.data.raw_units``), and converted with
`CellpyCell.unit_scaler_from_raw` (see docs/reference/summary_columns.md).

Names and units follow the reading vocabulary that BatBase uses for
``ExperimentObservation`` (``capacity`` Ah, ``dc_resistance`` mOhm, ``ocv``
V), but nothing here depends on BatBase.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from cellpy.utils.rate_match import (
    DEFAULT_RATE_TOLERANCE,
    match_rate_cycle,
    normalize_rate_specs,
)

__all__ = [
    "Reading",
    "checkup_readings",
    "CYCLE_POLICY_COMPLETE",
    "CYCLE_POLICY_BALANCED",
    "DEFAULT_BALANCE_TOLERANCE",
    "DEFAULT_RATE_TOLERANCE",
]

# Units of the returned readings, per quantity.
CAPACITY_UNIT = "Ah"
RESISTANCE_UNIT = "mOhm"
VOLTAGE_UNIT = "V"
# pint spells milliohm out; the label above is what consumers see.
_PINT_RESISTANCE_UNIT = "milliohm"

CYCLE_POLICY_COMPLETE = "complete"
CYCLE_POLICY_BALANCED = "balanced"
DEFAULT_BALANCE_TOLERANCE = 0.1


@dataclass(frozen=True)
class Reading:
    """One named value with its unit.

    Attributes:
        name: what was measured, lower_snake_case (``capacity``).
        value: the number, in ``unit``.
        unit: the unit of ``value`` (``Ah``, ``mOhm``, ``V``).
        cycle: the cycle the value comes from; ``None`` for test-level values.
        note: how the value was picked, for provenance.
    """

    name: str
    value: float
    unit: str
    cycle: int | None = None
    note: str = ""

    def as_dict(self) -> dict:
        """Plain dict, e.g. for JSON."""
        return {
            "name": self.name,
            "value": self.value,
            "unit": self.unit,
            "cycle": self.cycle,
            "note": self.note,
        }


def _finite(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _cycles_with_step(steps, step_type: str) -> list[int]:
    if steps is None or getattr(steps, "empty", True) or "step_type" not in steps:
        return []
    rows = steps[steps["step_type"] == step_type]
    return sorted(int(cycle) for cycle in rows["cycle_num"].unique())


REST_STEP_TYPES = frozenset({"rest", "ocvrlx_up", "ocvrlx_down"})


def _ends_at_rest(steps) -> bool | None:
    """True/False from the step table; None when there is no step table."""
    if steps is None or getattr(steps, "empty", True) or "step_type" not in steps:
        return None
    order = "datapoint_num_last" if "datapoint_num_last" in steps else None
    last = steps.sort_values(order).iloc[-1] if order else steps.iloc[-1]
    return str(last["step_type"]) in REST_STEP_TYPES


def _summary_row(summary, cycle: int):
    rows = summary[summary["cycle_num"] == cycle]
    return None if rows.empty else rows.iloc[-1]


def _capacity_ratio_ok(row, tolerance: float) -> bool:
    """True when charge/discharge Ah are within ``tolerance`` of each other."""
    if row is None:
        return False
    charge = _finite(row.get("charge_capacity"))
    discharge = _finite(row.get("discharge_capacity"))
    if charge is None or discharge is None or charge <= 0 or discharge <= 0:
        return False
    return abs(charge / discharge - 1.0) <= tolerance


def _balanced_cycles(complete: list[int], summary, tolerance: float) -> list[int]:
    if summary is None or getattr(summary, "empty", True):
        return []
    return [cycle for cycle in complete if _capacity_ratio_ok(_summary_row(summary, cycle), tolerance)]


def _choose_cycle(
    *,
    cycle: int | None,
    cycle_policy: str,
    complete: list[int],
    discharge_cycles: list[int],
    summary,
    balance_tolerance: float,
) -> int | None:
    if cycle is not None:
        return cycle
    if cycle_policy == CYCLE_POLICY_BALANCED:
        balanced = _balanced_cycles(complete, summary, balance_tolerance)
        if balanced:
            return balanced[-1]
        # Fall back to the complete policy when nothing is balanced.
    elif cycle_policy != CYCLE_POLICY_COMPLETE:
        raise ValueError(
            f"Unknown cycle_policy {cycle_policy!r}; "
            f"expected {CYCLE_POLICY_COMPLETE!r} or {CYCLE_POLICY_BALANCED!r}"
        )
    if complete:
        return complete[-1]
    return discharge_cycles[-1] if discharge_cycles else None


def _append_capacity_pair(
    readings: list[Reading],
    *,
    c,
    summary,
    steps,
    chosen: int,
    name_suffix: str = "",
    note_extra: str = "",
) -> bool:
    """Append capacity / charge_capacity for ``chosen``. Return True if any capacity posted."""
    discharge_cycles = _cycles_with_step(steps, "discharge")
    charge_cycles = _cycles_with_step(steps, "charge")
    row = _summary_row(summary, chosen) if summary is not None and not getattr(summary, "empty", True) else None
    if row is None:
        return False
    to_ah = c.unit_scaler_from_raw(CAPACITY_UNIT, "charge")
    posted = False
    note_tail = f"; {note_extra}" if note_extra else ""
    if chosen in discharge_cycles:
        value = _finite(row.get("discharge_capacity"))
        if value is not None and value > 0:
            readings.append(
                Reading(
                    f"capacity{name_suffix}",
                    value * to_ah,
                    CAPACITY_UNIT,
                    chosen,
                    f"discharge_capacity of the cycle{note_tail}",
                )
            )
            posted = True
    if chosen in charge_cycles:
        value = _finite(row.get("charge_capacity"))
        if value is not None and value > 0:
            readings.append(
                Reading(
                    f"charge_capacity{name_suffix}",
                    value * to_ah,
                    CAPACITY_UNIT,
                    chosen,
                    f"charge_capacity of the cycle{note_tail}",
                )
            )
            posted = True
    return posted


def checkup_readings(
    c,
    *,
    cycle: int | None = None,
    rest_current: float = 1e-3,
    cycle_policy: str = CYCLE_POLICY_COMPLETE,
    balance_tolerance: float = DEFAULT_BALANCE_TOLERANCE,
    rates: Sequence[Any] | None = None,
    rate_tolerance: float = DEFAULT_RATE_TOLERANCE,
    rate_direction: str = "discharge",
) -> list[Reading]:
    """Pick check-up readings out of a loaded cell.

    Args:
        c: a loaded `CellpyCell` with raw data, steps and summary.
        cycle: the cycle to read capacity and resistance from. When set, it
            wins over ``cycle_policy``. Ignored for rated capacity when
            ``rates`` is set (each rate picks its own cycle). Default: chosen
            by ``cycle_policy``.
        rest_current: largest absolute current (A) at the last point for the
            final voltage to count as an OCV. Used only without a step table.
        cycle_policy: how to pick the cycle when ``cycle`` is not given and
            ``rates`` is omitted. ``"complete"`` (default): last cycle with
            both a charge and a discharge step (else last discharge cycle).
            ``"balanced"``: last complete cycle whose charge/discharge
            capacity ratio is within ``balance_tolerance`` of 1; falls back
            to ``"complete"`` when none match. Opt-in: the default keeps the
            previous behaviour.
        balance_tolerance: allowed relative mismatch ``|Qch/Qdis - 1|`` for
            ``cycle_policy="balanced"``. Default ``0.1`` (ratio in
            ``[0.9, 1.1]``).
        rates: opt-in list of rate tokens (``\"c4\"``, ``\"3c4\"``) or dicts
            ``{\"rate\": \"c4\", \"rate_tolerance\": 0.02}``. When set, emit
            rated ``capacity_<token>`` / ``charge_capacity_<token>`` from the
            last single-regime cycle whose peak step C-rate matches each
            token. Default ``None`` keeps anonymous capacity behaviour.
        rate_tolerance: absolute C-rate slack for ``rates`` (default ``0.05``).
            Overridable per token in a rate dict.
        rate_direction: step type whose peak ``c_rate`` is matched (``discharge``
            or ``charge``). Default ``discharge``.

    Returns:
        The readings that apply. Without ``rates``: capacity, charge_capacity,
        dc_resistance, ocv. With ``rates``: rated capacities (when matched),
        then dc_resistance / ocv from the non-rate cycle choice. Empty when
        nothing applies.
    """
    if balance_tolerance < 0:
        raise ValueError(f"balance_tolerance must be >= 0, got {balance_tolerance!r}")
    if rate_tolerance < 0:
        raise ValueError(f"rate_tolerance must be >= 0, got {rate_tolerance!r}")
    if rate_direction not in {"discharge", "charge"}:
        raise ValueError(
            f"rate_direction must be 'discharge' or 'charge', got {rate_direction!r}"
        )

    data = c.data
    summary = getattr(data, "summary", None)
    steps = getattr(data, "steps", None)
    readings: list[Reading] = []

    discharge_cycles = _cycles_with_step(steps, "discharge")
    charge_cycles = _cycles_with_step(steps, "charge")
    complete = sorted(set(discharge_cycles) & set(charge_cycles))
    chosen = _choose_cycle(
        cycle=cycle,
        cycle_policy=cycle_policy,
        complete=complete,
        discharge_cycles=discharge_cycles,
        summary=summary,
        balance_tolerance=balance_tolerance,
    )

    rated_capacity_posted = False
    if rates is not None:
        specs = normalize_rate_specs(rates, rate_tolerance=rate_tolerance)
        for token, target, tol in specs:
            matched = match_rate_cycle(
                steps,
                target,
                rate_tolerance=tol,
                direction=rate_direction,
            )
            if matched is None:
                continue
            if _append_capacity_pair(
                readings,
                c=c,
                summary=summary,
                steps=steps,
                chosen=matched,
                name_suffix=f"_{token}",
                note_extra=f"rate {token} (peak {rate_direction} c_rate)",
            ):
                rated_capacity_posted = True

    row = None
    if chosen is not None and summary is not None and not summary.empty:
        row = _summary_row(summary, chosen)

    if row is not None and not rated_capacity_posted:
        _append_capacity_pair(
            readings,
            c=c,
            summary=summary,
            steps=steps,
            chosen=chosen,  # type: ignore[arg-type]
        )

    if row is not None:
        value = _finite(row.get("ir_discharge"))
        if value is not None and value > 0:
            to_mohm = c.unit_scaler_from_raw(_PINT_RESISTANCE_UNIT, "resistance")
            readings.append(
                Reading("dc_resistance", value * to_mohm, RESISTANCE_UNIT, chosen, "ir_discharge of the cycle")
            )

    raw = getattr(data, "raw", None)
    if raw is not None and not raw.empty and {"potential", "current"} <= set(raw.columns):
        last = raw.iloc[-1]
        to_amp = c.unit_scaler_from_raw("A", "current")
        current = _finite(last["current"])
        voltage = _finite(last["potential"])
        at_rest = _ends_at_rest(steps)
        if at_rest is None:
            at_rest = current is not None and abs(current * to_amp) <= rest_current
        if voltage is not None and at_rest:
            to_volt = c.unit_scaler_from_raw(VOLTAGE_UNIT, "voltage")
            last_cycle = _finite(last.get("cycle_num"))
            readings.append(
                Reading(
                    "ocv",
                    voltage * to_volt,
                    VOLTAGE_UNIT,
                    int(last_cycle) if last_cycle is not None else None,
                    "voltage at the last point, at rest",
                )
            )
    return readings
