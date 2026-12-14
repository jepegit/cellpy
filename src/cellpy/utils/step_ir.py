"""Opt-in internal-resistance estimate from the step table (#313).

Ohm's law across the two points where a charge or discharge meets a rest.
Default ``make_summary`` does not add these columns. ``find_ir`` /
``ir_charge`` / ``ir_discharge`` (the tester's own resistance column) are
left alone.

A rest neighbour is the immediately previous or next step in time, within
one ``test_id``, whose type is ``rest``, ``ocvrlx_up``, or ``ocvrlx_down``.
An ``ir`` pulse or another polarization step in between leaves that side
missing. Charge and discharge include the CV and taper labels, so a
constant-current step followed by ``cv_charge`` keeps the start jump on the
constant-current step and the end jump on the step that actually meets the
rest.

``R = (V_after - V_before) / (I_after - I_before)`` with the step table's
potential and current. The step table holds the tester's raw units (for
example mA for Neware and Bio-Logic, mV and mA for Maccor), so the frame
helper takes ``voltage_scale`` and ``current_scale``: the factors that turn
the raw potential into volts and the raw current into amperes.
``CellpyCell.add_step_ir`` and ``make_summary(calculate_ir=True)`` pass them
from ``raw_units``, so ``ir_start`` / ``ir_end`` and the summary
``ir_start_*`` / ``ir_end_*`` columns are always in ohms (#1289). Called
directly with the defaults (``1.0``), the helper expects volts and amperes.
A zero or non-finite current change is missing, not zero.

``relaxation_potential`` and ``open_circuit_potential`` are copied from the
step table and stay in its raw voltage unit, like the other potentials there.

On the summary, per cycle: ``ir_start_*`` is the first finite jump of that
family, and ``ir_end_*`` plus the two potentials come from the last finite
jump. ``test_id`` is part of the key only when the summary uses the same
ids as the step table (a campaign merge). A summary ``test_id`` that is a
lab identifier, not the step table's grouping key, is ignored.
``relaxation_potential`` is the first potential of the following rest;
``open_circuit_potential`` is the last potential of that rest.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

_logger = logging.getLogger(__name__)

STEP_IR_START = "ir_start"
STEP_IR_END = "ir_end"
STEP_RELAXATION = "relaxation_potential"
STEP_OCV = "open_circuit_potential"

STEP_IR_COLUMNS: tuple[str, ...] = (
    STEP_IR_START,
    STEP_IR_END,
    STEP_RELAXATION,
    STEP_OCV,
)

IR_START_CHARGE = "ir_start_charge"
IR_END_CHARGE = "ir_end_charge"
IR_START_DISCHARGE = "ir_start_discharge"
IR_END_DISCHARGE = "ir_end_discharge"
RELAXATION_CHARGE = "relaxation_potential_charge"
RELAXATION_DISCHARGE = "relaxation_potential_discharge"
OCV_CHARGE = "open_circuit_potential_charge"
OCV_DISCHARGE = "open_circuit_potential_discharge"

SUMMARY_IR_COLUMNS: tuple[str, ...] = (
    IR_START_CHARGE,
    IR_END_CHARGE,
    IR_START_DISCHARGE,
    IR_END_DISCHARGE,
    RELAXATION_CHARGE,
    RELAXATION_DISCHARGE,
    OCV_CHARGE,
    OCV_DISCHARGE,
)

_CHARGE = frozenset({"charge", "cv_charge", "taper_charge", "charge_cv"})
_DISCHARGE = frozenset({"discharge", "cv_discharge", "taper_discharge", "discharge_cv"})
_REST = frozenset({"rest", "ocvrlx_up", "ocvrlx_down"})
_POLAR = _CHARGE | _DISCHARGE

_EMPTY_STEPS = "add_step_ir: step table is empty; run make_step_table() first"


def add_step_ir_frames(steps, summary=None, voltage_scale=1.0, current_scale=1.0):
    """Add the step-jump IR columns and, when a summary is present, project them.

    Args:
        steps: Step table (native or legacy column names). Not empty.
        summary: Per-cycle summary, or ``None`` / empty to only fill ``steps``.
        voltage_scale: Factor from the step table's potential unit to volts
            (``0.001`` for mV). Default ``1.0`` means the table is in volts.
        current_scale: Factor from the step table's current unit to amperes
            (``0.001`` for mA). Default ``1.0`` means the table is in amperes.

    Returns:
        ``(steps, summary)`` with the new columns. ``steps`` is a copy when
        the input had rows. An empty ``summary`` is returned unchanged.

    Raises:
        ValueError: The step table is empty or missing a column the estimate
            needs, or several tests are present and the summary has no
            ``test_id``.
    """
    if steps is None or getattr(steps, "empty", True):
        raise ValueError(_EMPTY_STEPS)

    cols = _resolve_step_columns(steps)
    annotated = _annotate_steps(steps, cols, ohm_scale=voltage_scale / current_scale)
    if summary is None or getattr(summary, "empty", True):
        return annotated, summary
    return annotated, _project_summary(summary, annotated, cols)


def _resolve_step_columns(steps: pd.DataFrame) -> dict:
    def pick(options: tuple[str, ...], required: bool = True):
        for name in options:
            if name in steps.columns:
                return name
        if required:
            raise ValueError(
                f"add_step_ir: step table is missing {options[0]!r} " f"(also looked for {list(options[1:])})"
            )
        return None

    return {
        "step_type": pick(("step_type", "type")),
        "potential_first": pick(("potential_first", "voltage_first")),
        "potential_last": pick(("potential_last", "voltage_last")),
        "current_first": pick(("current_first",)),
        "current_last": pick(("current_last",)),
        "cycle": pick(("cycle_num", "cycle")),
        "order": pick(("datapoint_num_first", "point_first"), required=False),
        "test_id": pick(("test_id",), required=False),
    }


def _ohm(v_after, v_before, i_after, i_before) -> float:
    dv = v_after - v_before
    di = i_after - i_before
    if not np.isfinite(dv) or not np.isfinite(di) or di == 0.0:
        return np.nan
    return float(dv / di)


def _annotate_steps(steps: pd.DataFrame, cols: dict, ohm_scale: float = 1.0) -> pd.DataFrame:
    frame = steps.reset_index(drop=True)
    n = len(frame)
    types = frame[cols["step_type"]].astype("string").fillna("").to_numpy()
    v_first = pd.to_numeric(frame[cols["potential_first"]], errors="coerce").to_numpy()
    v_last = pd.to_numeric(frame[cols["potential_last"]], errors="coerce").to_numpy()
    i_first = pd.to_numeric(frame[cols["current_first"]], errors="coerce").to_numpy()
    i_last = pd.to_numeric(frame[cols["current_last"]], errors="coerce").to_numpy()
    if cols["order"] is not None:
        order = pd.to_numeric(frame[cols["order"]], errors="coerce").to_numpy()
    else:
        order = np.arange(n, dtype=float)
    if cols["test_id"] is not None:
        test_ids = frame[cols["test_id"]].to_numpy()
    else:
        test_ids = np.zeros(n, dtype=int)

    ir_start = np.full(n, np.nan)
    ir_end = np.full(n, np.nan)
    relax = np.full(n, np.nan)
    ocv = np.full(n, np.nan)

    work = pd.DataFrame({"tid": test_ids, "ord": order, "pos": np.arange(n)})
    for _, group in work.groupby("tid", sort=False, dropna=False):
        pos = group.sort_values("ord", kind="mergesort")["pos"].to_numpy()
        for k, i in enumerate(pos):
            if types[i] not in _POLAR:
                continue
            if k > 0:
                j = pos[k - 1]
                if types[j] in _REST:
                    ir_start[i] = _ohm(v_first[i], v_last[j], i_first[i], i_last[j])
            if k + 1 < len(pos):
                j = pos[k + 1]
                if types[j] in _REST:
                    ir_end[i] = _ohm(v_first[j], v_last[i], i_first[j], i_last[i])
                    relax[i] = v_first[j]
                    ocv[i] = v_last[j]

    out = steps.copy()
    out[STEP_IR_START] = ir_start * ohm_scale
    out[STEP_IR_END] = ir_end * ohm_scale
    out[STEP_RELAXATION] = relax
    out[STEP_OCV] = ocv
    _logger.debug(
        "step IR: ir_start on %d of %d polarization steps",
        int(np.isfinite(ir_start[np.isin(types, list(_POLAR))]).sum()) if n else 0,
        int(np.isin(types, list(_POLAR)).sum()),
    )
    return out


def _project_summary(summary: pd.DataFrame, steps: pd.DataFrame, cols: dict) -> pd.DataFrame:
    working, reset_name = _summary_with_cycle_column(summary)
    sum_cycle = "cycle_num" if "cycle_num" in working.columns else "cycle_index"
    step_cycle = cols["cycle"]
    use_test = _summary_test_id_matches_steps(steps, working, cols["test_id"])
    if not use_test and cols["test_id"] is not None and steps[cols["test_id"]].nunique(dropna=False) > 1:
        raise ValueError(
            "add_step_ir: steps span several test_id values but the summary " "test_id values do not match them"
        )

    sum_keys = ["test_id", sum_cycle] if use_test else [sum_cycle]
    step_keys = [cols["test_id"], step_cycle] if use_test else [step_cycle]

    reduced = None
    for family, prefix in ((_CHARGE, "charge"), (_DISCHARGE, "discharge")):
        start = _pick_family(steps, cols, family, step_keys, STEP_IR_START, "first")
        end = _pick_family(steps, cols, family, step_keys, STEP_IR_END, "last")
        start = start.rename(columns={STEP_IR_START: f"ir_start_{prefix}", step_cycle: sum_cycle})
        end = end.rename(
            columns={
                STEP_IR_END: f"ir_end_{prefix}",
                STEP_RELAXATION: f"relaxation_potential_{prefix}",
                STEP_OCV: f"open_circuit_potential_{prefix}",
                step_cycle: sum_cycle,
            }
        )
        piece = start.merge(end, on=sum_keys, how="outer")
        reduced = piece if reduced is None else reduced.merge(piece, on=sum_keys, how="outer")

    for column in SUMMARY_IR_COLUMNS:
        working[column] = _map_column(working, reduced, sum_keys, column)

    if reset_name is not None:
        return working.set_index(reset_name)
    return working


def _summary_test_id_matches_steps(steps, summary, step_test_col) -> bool:
    """True when summary ``test_id`` is the step table's grouping key.

    A loaded cell can carry a lab test id on the summary (for example ``1370``)
    while the step table's ``test_id`` is the compact key ``0``. Those must
    not be joined.
    """
    if step_test_col is None or "test_id" not in summary.columns:
        return False
    step_ids = set(pd.Series(steps[step_test_col]).dropna().unique())
    sum_ids = set(pd.Series(summary["test_id"]).dropna().unique())
    if not step_ids or not sum_ids:
        return False
    return step_ids <= sum_ids


def _summary_with_cycle_column(summary: pd.DataFrame):
    if "cycle_num" in summary.columns or "cycle_index" in summary.columns:
        return summary.copy(), None
    if summary.index.name in ("cycle_num", "cycle_index"):
        return summary.reset_index(), summary.index.name
    raise ValueError("add_step_ir: summary has no cycle_num or cycle_index column")


def _pick_family(steps, cols, family, step_keys, source, which) -> pd.DataFrame:
    """First or last finite ``source`` row of ``family`` in each group.

    ``which="last"`` also keeps the relaxation and open-circuit columns from
    that same row. ``which="first"`` keeps only ``source``.
    """
    extra = [STEP_RELAXATION, STEP_OCV] if which == "last" else []
    columns = step_keys + [source, *extra]
    sub = steps[steps[cols["step_type"]].isin(family)]
    sub = sub[pd.to_numeric(sub[source], errors="coerce").notna()]
    if sub.empty:
        return pd.DataFrame(columns=columns)
    sort_by = list(step_keys)
    if cols["order"] is not None:
        sort_by.append(cols["order"])
    sub = sub.sort_values(sort_by, kind="mergesort")
    grouped = sub.groupby(step_keys, sort=False, dropna=False)
    picked = grouped.head(1) if which == "first" else grouped.tail(1)
    return picked.loc[:, columns]


def _map_column(summary, reduced, keys, column) -> pd.Series:
    if reduced.empty or column not in reduced.columns:
        return pd.Series(np.nan, index=summary.index, dtype=float)
    lookup = reduced.drop_duplicates(keys, keep="last").set_index(keys)[column]
    if len(keys) == 1:
        mapped = summary[keys[0]].map(lookup)
    else:
        index = pd.MultiIndex.from_frame(summary.loc[:, keys])
        mapped = pd.Series(lookup.reindex(index).to_numpy(), index=summary.index)
    return pd.to_numeric(mapped, errors="coerce")
