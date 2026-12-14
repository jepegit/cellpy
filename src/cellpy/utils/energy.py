"""Opt-in per-cycle energy and capacity-weighted mean voltages (#1291).

Adds to the summary, per cycle:

=================================  ==========================================
Column                             Definition
=================================  ==========================================
``charge_energy``                  Energy put in during the cycle, in the
``discharge_energy``               raw energy unit (like ``charge_capacity``).
``potential_charge_mean_cw``       Capacity-weighted mean voltage E / Q
``potential_discharge_mean_cw``    = ∫V dQ / ∫dQ of that direction, in V.
``energy_efficiency``              100 · E_discharge / E_charge, in %.
``voltage_efficiency``             100 · V_discharge,cw / V_charge,cw, in %.
``potential_hysteresis_cw``        V_charge,cw − V_discharge,cw, in V.
=================================  ==========================================

The efficiencies are always discharge over charge, whatever ``cycle_mode``
(``coulombic_efficiency`` flips with it). So
``energy_efficiency = coulombic_efficiency · voltage_efficiency / 100`` only
where ``coulombic_efficiency`` is discharge over charge too.

A missing or zero charge or energy in a direction gives NaN for that
direction's mean and for the efficiencies and the hysteresis (not ``inf``).

**Source.** When the raw frame has both cumulative energy counters
(``cumulative_charge_energy`` / ``cumulative_discharge_energy``) with values,
the energies are read at the cycle's last datapoint, the same row the
summary takes ``charge_capacity`` from, and E / Q uses the summary
capacities. That reproduces the tester's numbers. Otherwise Q and E are both
integrated from the raw rows with the trapezoid rule (ΔQ = Ī·Δt,
ΔE = V̄·|ΔQ|), and the sign of the current gives the direction (positive is
charge). An interval longer than ``max_dt`` seconds that carries current
makes that cycle NaN, with a warning, instead of biasing the mean.

``exclude_step_types`` removes the same steps from the energies as
``make_summary`` removes from the capacities.

``steps.potential_mean`` is a plain mean over the logged rows and is not
E / Q when the current or the logging interval varies.
"""

from __future__ import annotations

import logging
import warnings

import numpy as np
import pandas as pd

_logger = logging.getLogger(__name__)

CHARGE_ENERGY = "charge_energy"
DISCHARGE_ENERGY = "discharge_energy"
POTENTIAL_CHARGE_MEAN_CW = "potential_charge_mean_cw"
POTENTIAL_DISCHARGE_MEAN_CW = "potential_discharge_mean_cw"
ENERGY_EFFICIENCY = "energy_efficiency"
VOLTAGE_EFFICIENCY = "voltage_efficiency"
POTENTIAL_HYSTERESIS_CW = "potential_hysteresis_cw"

SUMMARY_ENERGY_COLUMNS: tuple[str, ...] = (
    CHARGE_ENERGY,
    DISCHARGE_ENERGY,
    POTENTIAL_CHARGE_MEAN_CW,
    POTENTIAL_DISCHARGE_MEAN_CW,
    ENERGY_EFFICIENCY,
    VOLTAGE_EFFICIENCY,
    POTENTIAL_HYSTERESIS_CW,
)

SOURCE_COUNTERS = "counters"
SOURCE_INTEGRAL = "integral"

DEFAULT_MAX_DT = 300.0

# Native names first, then the legacy (1.x) names.
_RAW_NAMES = {
    "datapoint": ("datapoint_num", "data_point"),
    "cycle": ("cycle_num", "cycle_index"),
    "step": ("step_num", "step_index"),
    "test_time": ("test_time",),
    "current": ("current",),
    "potential": ("potential", "voltage"),
    "charge_energy": ("cumulative_charge_energy", "charge_energy"),
    "discharge_energy": ("cumulative_discharge_energy", "discharge_energy"),
    "test_id": ("test_id",),
}
_STEP_NAMES = {
    "cycle": ("cycle_num", "cycle"),
    "step": ("step_num", "step"),
    "step_type": ("step_type", "type"),
    "first": ("datapoint_num_first", "point_first"),
    "last": ("datapoint_num_last", "point_last"),
    "test_id": ("test_id",),
}
_SUMMARY_NAMES = {
    "cycle": ("cycle_num", "cycle_index"),
    "datapoint": ("datapoint_num_last", "data_point"),
    "charge_capacity": ("charge_capacity",),
    "discharge_capacity": ("discharge_capacity",),
    "test_id": ("test_id",),
}


def add_energy_frames(
    raw,
    steps,
    summary,
    *,
    charge_to_ah=1.0,
    energy_to_wh=1.0,
    voltage_to_v=1.0,
    current_to_a=1.0,
    time_to_s=1.0,
    exclude_step_types=None,
    max_dt=DEFAULT_MAX_DT,
):
    """Add the energy columns to a summary.

    Args:
        raw: Raw frame (native or legacy column names).
        steps: Step table. Needed for ``exclude_step_types``; may be ``None``
            otherwise.
        summary: Per-cycle summary (cycle number as a column or as the index).
        charge_to_ah, energy_to_wh, voltage_to_v, current_to_a, time_to_s:
            Factors from the raw units to Ah, Wh, V, A and s.
        exclude_step_types: Step-type prefixes left out, as in ``make_summary``.
        max_dt: Longest interval, in s, that may carry current in the
            integral fallback.

    Returns:
        ``(summary, source)``: a new summary with `SUMMARY_ENERGY_COLUMNS`,
        and ``"counters"`` or ``"integral"``.

    Raises:
        ValueError: The raw frame or the summary lacks a needed column.
    """
    if raw is None or len(raw) == 0:
        raise ValueError("add_energy_columns: raw frame is empty")
    working, index_name = _summary_with_cycle_column(summary)
    rc = _resolve(raw, _RAW_NAMES, ("datapoint", "cycle"), "raw")
    sc = _resolve(working, _SUMMARY_NAMES, ("cycle",), "summary")
    use_test = _use_test_id(raw, working, rc, sc)
    keys = ["test_id", "cycle"] if use_test else ["cycle"]
    excluded = _excluded_steps(steps, exclude_step_types)

    if _has_energy_counters(raw, rc):
        source = SOURCE_COUNTERS
        totals = _totals_from_counters(raw, rc, working, sc, use_test, excluded)
        totals["q_charge_ah"] = totals.pop("q_charge") * charge_to_ah
        totals["q_discharge_ah"] = totals.pop("q_discharge") * charge_to_ah
        totals["e_charge_wh"] = totals[CHARGE_ENERGY] * energy_to_wh
        totals["e_discharge_wh"] = totals[DISCHARGE_ENERGY] * energy_to_wh
    else:
        source = SOURCE_INTEGRAL
        totals = _totals_from_integral(
            raw, rc, use_test, excluded, voltage_to_v, current_to_a, time_to_s, max_dt
        )
        totals[CHARGE_ENERGY] = totals["e_charge_wh"] / energy_to_wh
        totals[DISCHARGE_ENERGY] = totals["e_discharge_wh"] / energy_to_wh
        totals = _map_onto_summary(working, sc, use_test, totals)

    columns = _derived_columns(totals)
    for name in SUMMARY_ENERGY_COLUMNS:
        working[name] = columns[name]
    _logger.debug("energy columns from %s on %d cycles", source, len(working))

    if index_name is not None:
        working = working.set_index(index_name)
    return working, source


# ----------------------------------------------------------------- sources


def _has_energy_counters(raw, rc) -> bool:
    """Both counters present and at least one of them holds a non-zero value."""
    if rc["charge_energy"] is None or rc["discharge_energy"] is None:
        return False
    both = pd.concat(
        [
            pd.to_numeric(raw[rc["charge_energy"]], errors="coerce"),
            pd.to_numeric(raw[rc["discharge_energy"]], errors="coerce"),
        ]
    )
    return bool((both.abs() > 0).any())


def _totals_from_counters(raw, rc, summary, sc, use_test, excluded) -> dict:
    """Energies at the cycle's last datapoint, minus excluded steps."""
    if sc["datapoint"] is None:
        raise ValueError("add_energy_columns: summary has no datapoint_num_last column")
    for name in ("charge_capacity", "discharge_capacity"):
        if sc[name] is None:
            raise ValueError(f"add_energy_columns: summary has no {name} column")

    lookup = _counter_lookup(raw, rc, use_test)
    test_ids = summary["test_id"] if use_test else None
    charge = _read_at(lookup, "e_charge", test_ids, summary[sc["datapoint"]])
    discharge = _read_at(lookup, "e_discharge", test_ids, summary[sc["datapoint"]])

    if excluded is not None and not excluded.empty:
        tid = excluded["test_id"] if use_test else None
        delta_c = _read_at(lookup, "e_charge", tid, excluded["last"]) - _read_at(
            lookup, "e_charge", tid, excluded["first"]
        )
        delta_d = _read_at(lookup, "e_discharge", tid, excluded["last"]) - _read_at(
            lookup, "e_discharge", tid, excluded["first"]
        )
        corr = excluded.assign(dc=delta_c, dd=delta_d)
        group = ["test_id", "cycle"] if use_test else ["cycle"]
        corr = corr.groupby(group)[["dc", "dd"]].sum()
        key = _summary_keys(summary, sc, use_test)
        charge = charge - corr["dc"].reindex(key).fillna(0.0).to_numpy()
        discharge = discharge - corr["dd"].reindex(key).fillna(0.0).to_numpy()

    return {
        CHARGE_ENERGY: charge,
        DISCHARGE_ENERGY: discharge,
        "q_charge": pd.to_numeric(summary[sc["charge_capacity"]], errors="coerce").to_numpy(),
        "q_discharge": pd.to_numeric(summary[sc["discharge_capacity"]], errors="coerce").to_numpy(),
    }


def _counter_lookup(raw, rc, use_test) -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            "datapoint": raw[rc["datapoint"]].to_numpy(),
            "e_charge": pd.to_numeric(raw[rc["charge_energy"]], errors="coerce").to_numpy(),
            "e_discharge": pd.to_numeric(raw[rc["discharge_energy"]], errors="coerce").to_numpy(),
        }
    )
    keys = ["datapoint"]
    if use_test:
        frame.insert(0, "test_id", raw[rc["test_id"]].to_numpy())
        keys = ["test_id", "datapoint"]
    return frame.drop_duplicates(keys, keep="last").set_index(keys)


def _read_at(lookup, column, test_ids, datapoints) -> np.ndarray:
    if test_ids is None:
        index = pd.Index(np.asarray(datapoints))
    else:
        index = pd.MultiIndex.from_arrays([np.asarray(test_ids), np.asarray(datapoints)])
    return lookup[column].reindex(index).to_numpy(dtype=float)


def _totals_from_integral(raw, rc, use_test, excluded, v_to_v, i_to_a, t_to_s, max_dt) -> pd.DataFrame:
    """Trapezoid Q and E per cycle and direction from the raw rows."""
    for name in ("test_time", "current", "potential"):
        if rc[name] is None:
            raise ValueError(f"add_energy_columns: raw has no energy counters and no {name!r} column to integrate")
    frame = pd.DataFrame(
        {
            "test_id": raw[rc["test_id"]].to_numpy() if use_test else 0,
            "cycle": raw[rc["cycle"]].to_numpy(),
            "step": raw[rc["step"]].to_numpy() if rc["step"] is not None else 0,
            "datapoint": raw[rc["datapoint"]].to_numpy(),
            "t": pd.to_numeric(raw[rc["test_time"]], errors="coerce").to_numpy() * t_to_s,
            "i": pd.to_numeric(raw[rc["current"]], errors="coerce").to_numpy() * i_to_a,
            "v": pd.to_numeric(raw[rc["potential"]], errors="coerce").to_numpy() * v_to_v,
        }
    ).sort_values(["test_id", "datapoint"], kind="mergesort")

    same = (frame["test_id"].to_numpy()[1:] == frame["test_id"].to_numpy()[:-1]) & (
        frame["cycle"].to_numpy()[1:] == frame["cycle"].to_numpy()[:-1]
    )
    dt = np.diff(frame["t"].to_numpy())
    i_mid = 0.5 * (frame["i"].to_numpy()[1:] + frame["i"].to_numpy()[:-1])
    v_mid = 0.5 * (frame["v"].to_numpy()[1:] + frame["v"].to_numpy()[:-1])
    dq = i_mid * dt  # A·s, signed
    de = v_mid * np.abs(dq)  # V·A·s

    # Each interval belongs to the row it ends on.
    ends = frame.iloc[1:].reset_index(drop=True)
    intervals = pd.DataFrame(
        {
            "test_id": ends["test_id"],
            "cycle": ends["cycle"],
            "step": ends["step"],
            "dq": dq,
            "de": de,
            "gap": (dt > max_dt) & (np.abs(i_mid) > 0),
        }
    )[same]

    if excluded is not None and not excluded.empty:
        keys = ["test_id", "cycle", "step"] if use_test else ["cycle", "step"]
        drop = excluded[keys].drop_duplicates().assign(_excluded=True)
        intervals = intervals.merge(drop, on=keys, how="left")
        intervals = intervals[intervals["_excluded"].isna()]

    charging = intervals["dq"] > 0
    intervals = intervals.assign(
        qc=np.where(charging, intervals["dq"], 0.0),
        qd=np.where(~charging, -intervals["dq"], 0.0),
        ec=np.where(charging, intervals["de"], 0.0),
        ed=np.where(~charging, intervals["de"], 0.0),
    )
    totals = intervals.groupby(["test_id", "cycle"])[["qc", "qd", "ec", "ed", "gap"]].agg(
        {"qc": "sum", "qd": "sum", "ec": "sum", "ed": "sum", "gap": "any"}
    )
    gaps = totals["gap"]
    if gaps.any():
        warnings.warn(
            f"add_energy_columns: {int(gaps.sum())} of {len(gaps)} cycles have a logging gap "
            f"longer than {max_dt} s under current; their energy columns are NaN.",
            UserWarning,
            stacklevel=4,
        )
    totals.loc[gaps, ["qc", "qd", "ec", "ed"]] = np.nan
    return pd.DataFrame(
        {
            "q_charge_ah": totals["qc"] / 3600.0,
            "q_discharge_ah": totals["qd"] / 3600.0,
            "e_charge_wh": totals["ec"] / 3600.0,
            "e_discharge_wh": totals["ed"] / 3600.0,
        }
    )


def _map_onto_summary(summary, sc, use_test, totals: pd.DataFrame) -> dict:
    if not use_test:
        totals = totals.groupby(level="cycle").sum(min_count=1)
    key = _summary_keys(summary, sc, use_test)
    return {name: totals[name].reindex(key).to_numpy(dtype=float) for name in totals.columns}


# ----------------------------------------------------------------- derived


def _derived_columns(totals) -> dict:
    q_c = np.asarray(totals["q_charge_ah"], dtype=float)
    q_d = np.asarray(totals["q_discharge_ah"], dtype=float)
    e_c = np.asarray(totals["e_charge_wh"], dtype=float)
    e_d = np.asarray(totals["e_discharge_wh"], dtype=float)
    ok_c = (q_c > 0) & (e_c > 0)
    ok_d = (q_d > 0) & (e_d > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        v_c = np.where(ok_c, e_c / q_c, np.nan)
        v_d = np.where(ok_d, e_d / q_d, np.nan)
        return {
            CHARGE_ENERGY: np.asarray(totals[CHARGE_ENERGY], dtype=float),
            DISCHARGE_ENERGY: np.asarray(totals[DISCHARGE_ENERGY], dtype=float),
            POTENTIAL_CHARGE_MEAN_CW: v_c,
            POTENTIAL_DISCHARGE_MEAN_CW: v_d,
            ENERGY_EFFICIENCY: np.where(ok_c & ok_d, 100.0 * e_d / e_c, np.nan),
            VOLTAGE_EFFICIENCY: 100.0 * v_d / v_c,
            POTENTIAL_HYSTERESIS_CW: v_c - v_d,
        }


# ----------------------------------------------------------------- helpers


def _resolve(frame, names: dict, required: tuple, what: str) -> dict:
    found = {}
    for key, options in names.items():
        found[key] = next((name for name in options if name in frame.columns), None)
        if found[key] is None and key in required:
            raise ValueError(f"add_energy_columns: {what} is missing {options[0]!r} (also looked for {list(options[1:])})")
    return found


def _summary_with_cycle_column(summary):
    if summary is None or len(summary) == 0:
        raise ValueError("add_energy_columns: summary is empty; run make_summary() first")
    if "cycle_num" in summary.columns or "cycle_index" in summary.columns:
        return summary.copy(), None
    if summary.index.name in ("cycle_num", "cycle_index"):
        return summary.reset_index(), summary.index.name
    raise ValueError("add_energy_columns: summary has no cycle_num or cycle_index column")


def _use_test_id(raw, summary, rc, sc) -> bool:
    """Join on test_id only when the summary uses the raw frame's ids."""
    if rc["test_id"] is None or sc["test_id"] is None:
        return False
    raw_ids = set(pd.Series(raw[rc["test_id"]]).dropna().unique())
    sum_ids = set(pd.Series(summary[sc["test_id"]]).dropna().unique())
    if len(raw_ids) > 1 and not sum_ids <= raw_ids:
        raise ValueError("add_energy_columns: raw spans several test_id values but the summary test_id does not match")
    return bool(raw_ids) and sum_ids <= raw_ids and len(raw_ids) > 1


def _summary_keys(summary, sc, use_test):
    if use_test:
        return pd.MultiIndex.from_arrays(
            [summary[sc["test_id"]].to_numpy(), summary[sc["cycle"]].to_numpy()], names=["test_id", "cycle"]
        )
    return pd.Index(summary[sc["cycle"]].to_numpy(), name="cycle")


def _excluded_steps(steps, exclude_step_types):
    """Excluded steps as a frame with test_id, cycle, step, first, last."""
    if not exclude_step_types:
        return None
    if steps is None or len(steps) == 0:
        raise ValueError("add_energy_columns: exclude_step_types needs a step table")
    stc = _resolve(steps, _STEP_NAMES, ("cycle", "step", "step_type", "first", "last"), "steps")
    types = steps[stc["step_type"]].astype("string").fillna("")
    mask = np.zeros(len(steps), dtype=bool)
    for prefix in exclude_step_types:
        mask |= types.str.startswith(prefix).to_numpy()
    picked = steps[mask]
    return pd.DataFrame(
        {
            "test_id": picked[stc["test_id"]].to_numpy() if stc["test_id"] else 0,
            "cycle": picked[stc["cycle"]].to_numpy(),
            "step": picked[stc["step"]].to_numpy(),
            "first": picked[stc["first"]].to_numpy(),
            "last": picked[stc["last"]].to_numpy(),
        }
    )
