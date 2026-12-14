"""Rest-then-pulse DC resistance, one row per pulse (#1292).

``pulse_resistance(c)`` finds constant-current pulses that follow a rest and
reports the resistance at the first loaded record, at fixed times into the
pulse, and at the pulse end, all from the rest-end voltage::

    from cellpy.utils.dcir import pulse_resistance

    table = pulse_resistance(c, times=(10.0, 30.0))

**What is a pulse.** A charge- or discharge-family step (CV and taper labels
included), at most ``max_pulse`` seconds long, whose preceding steps in the
same test are rest-type for at least ``min_rest`` seconds in total.
Rest-type is ``rest``, ``ocvrlx_up``, ``ocvrlx_down``, or ``ir`` with zero
current (the core classifier can label a flat rest ``ir``). Adjacent rest
steps are merged, so two 300 s rests count as 600 s. A step right after
another charge or discharge step is not a pulse. ``max_pulse=None`` accepts
any length, so an ordinary discharge after a long rest also counts.

**One row per pulse:**

==========================  ================================================
Column                      Meaning
==========================  ================================================
``test_id``, ``cycle_num``,  where
``step_num``, ``direction``
``rest_duration``           merged rest length before the pulse (s)
``v_rest_end``              last rest voltage, the reference (V)
``i_pulse``                 median current of the constant-current part
                            (records within ``cv_fraction`` of the peak),
                            A, signed
``pulse_duration``          ``step_time_last - step_time_first`` (s)
``t_first``, ``v_first``,   first record of the step and its resistance
``r_first``
``v_<t>s``, ``r_<t>s``      record nearest to t s into the pulse (within half
                            a logging interval) and its resistance
``censored_<t>s``           True when the pulse ended before t, or the
                            current fell below ``cv_fraction`` of its
                            peak before t (switched to CV). Then
                            ``v_<t>s`` / ``r_<t>s`` are NaN
``v_end``, ``r_end``        last record of the pulse
==========================  ================================================

``R = (V - v_rest_end) / i_pulse`` in ohms, with both signed, so a normal
charge or discharge pulse gives a positive value. Units are converted from
the raw units (V, A, s).

**Difference from** ``add_step_ir``: that one uses the step table's first
and last points only, so it has no value at a fixed time and no pulse end.
Its ``ir_start`` equals ``r_first`` here when the pulse follows a rest.

**Caveat.** Some testers log the first record of a step already under
current, or repeat it (Neware, #1293). ``r_first`` is then the value one
logging interval in, not at t = 0.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

_CHARGE = frozenset({"charge", "cv_charge", "taper_charge", "charge_cv"})
_DISCHARGE = frozenset({"discharge", "cv_discharge", "taper_discharge", "discharge_cv"})
_REST = frozenset({"rest", "ocvrlx_up", "ocvrlx_down"})

# A current below this many amperes counts as zero for an ``ir``-labelled rest.
_ZERO_CURRENT_A = 1e-9

_STEP_NAMES = {
    "test_id": ("test_id",),
    "cycle": ("cycle_num", "cycle"),
    "step": ("step_num", "step"),
    "step_type": ("step_type", "type"),
    "first": ("datapoint_num_first", "point_first"),
    "last": ("datapoint_num_last", "point_last"),
    "step_time_first": ("step_time_first",),
    "step_time_last": ("step_time_last",),
    "potential_last": ("potential_last", "voltage_last"),
    "current_mean": ("current_mean", "current_avr"),
}
_RAW_NAMES = {
    "test_id": ("test_id",),
    "datapoint": ("datapoint_num", "data_point"),
    "step_time": ("step_time",),
    "current": ("current",),
    "potential": ("potential", "voltage"),
}


def pulse_resistance(
    c,
    times=(10.0, 30.0),
    min_rest=60.0,
    max_pulse=60.0,
    cycles=None,
    cv_fraction=0.9,
) -> pd.DataFrame:
    """Per-pulse DC resistance table for a cell.

    Args:
        c: A ``CellpyCell`` with raw data and a step table.
        times: Seconds from the start of the pulse at which to report R.
        min_rest: Least total rest (s) right before the step.
        max_pulse: Longest step (s) that counts as a pulse. ``None`` = any.
        cycles: Optional cycle numbers to keep.
        cv_fraction: A pulse whose current falls below this share of its
            peak before t is censored at t.

    Returns:
        One row per pulse; see the module docstring. Empty when none match.
    """
    return pulse_resistance_frames(
        c.data.raw,
        c.data.steps,
        times=times,
        min_rest=min_rest,
        max_pulse=max_pulse,
        cycles=cycles,
        cv_fraction=cv_fraction,
        voltage_to_v=c.unit_scaler_from_raw("V", "voltage"),
        current_to_a=c.unit_scaler_from_raw("A", "current"),
        time_to_s=c.unit_scaler_from_raw("s", "time"),
    )


def pulse_resistance_frames(
    raw,
    steps,
    *,
    times=(10.0, 30.0),
    min_rest=60.0,
    max_pulse=60.0,
    cycles=None,
    cv_fraction=0.9,
    voltage_to_v=1.0,
    current_to_a=1.0,
    time_to_s=1.0,
) -> pd.DataFrame:
    """Frame-level form of `pulse_resistance`; the raw units are scaled by the factors."""
    if steps is None or len(steps) == 0:
        raise ValueError("pulse_resistance: step table is empty; run make_step_table() first")
    if raw is None or len(raw) == 0:
        raise ValueError("pulse_resistance: raw frame is empty")
    sc = _resolve(steps, _STEP_NAMES, "steps")
    rc = _resolve(raw, _RAW_NAMES, "raw")
    times = tuple(float(t) for t in times)

    rows = []
    for test_id, group in _steps_by_test(steps, sc):
        raw_test = _raw_for_test(raw, rc, test_id)
        for k in range(len(group)):
            step = group.iloc[k]
            direction = _direction(step[sc["step_type"]])
            if direction is None:
                continue
            if cycles is not None and step[sc["cycle"]] not in cycles:
                continue
            rest_duration, rest_last = _rest_before(group, k, sc, current_to_a, time_to_s)
            if rest_last is None or rest_duration < min_rest:
                continue
            duration = (step[sc["step_time_last"]] - step[sc["step_time_first"]]) * time_to_s
            if max_pulse is not None and duration > max_pulse:
                continue
            record = _pulse_row(
                step, sc, raw_test, rc, rest_last, times, cv_fraction, voltage_to_v, current_to_a, time_to_s
            )
            if record is None:
                continue
            record.update(
                test_id=test_id,
                cycle_num=step[sc["cycle"]],
                step_num=step[sc["step"]],
                direction=direction,
                rest_duration=rest_duration,
                pulse_duration=duration,
            )
            rows.append(record)
    return pd.DataFrame(rows, columns=_columns(times))


# ----------------------------------------------------------------- pieces


def _direction(step_type):
    step_type = "" if pd.isna(step_type) else str(step_type)
    if step_type in _CHARGE:
        return "charge"
    if step_type in _DISCHARGE:
        return "discharge"
    return None


def _is_rest(step, sc, current_to_a) -> bool:
    step_type = str(step[sc["step_type"]])
    if step_type in _REST:
        return True
    if step_type == "ir" and sc["current_mean"] is not None:
        return abs(float(step[sc["current_mean"]]) * current_to_a) < _ZERO_CURRENT_A
    return False


def _rest_before(group, k, sc, current_to_a, time_to_s):
    """Merged duration of the rest steps right before step k, and the last of them."""
    total = 0.0
    last = None
    j = k - 1
    while j >= 0 and _is_rest(group.iloc[j], sc, current_to_a):
        rest = group.iloc[j]
        total += (rest[sc["step_time_last"]] - rest[sc["step_time_first"]]) * time_to_s
        if last is None:
            last = rest
        j -= 1
    return total, last


def _pulse_row(step, sc, raw, rc, rest_last, times, cv_fraction, v_to_v, i_to_a, t_to_s):
    datapoints = raw[rc["datapoint"]].to_numpy()
    lo = np.searchsorted(datapoints, step[sc["first"]], side="left")
    hi = np.searchsorted(datapoints, step[sc["last"]], side="right")
    rows = raw.iloc[lo:hi]
    if rows.empty:
        return None
    t = (rows[rc["step_time"]].to_numpy(dtype=float) - float(rows[rc["step_time"]].iloc[0])) * t_to_s
    i = rows[rc["current"]].to_numpy(dtype=float) * i_to_a
    v = rows[rc["potential"]].to_numpy(dtype=float) * v_to_v
    # The constant-current part: records within cv_fraction of the peak
    # current (the first record left out, it may be logged before the current
    # is on). i_pulse is their median, so a CV tail does not move it.
    tail = np.abs(i[1:]) if len(i) > 1 else np.abs(i)
    peak = float(tail.max()) if tail.size else 0.0
    in_cc = np.abs(i) >= cv_fraction * peak
    i_pulse = float(np.median(i[in_cc])) if in_cc.any() else 0.0
    v_rest = float(rest_last[sc["potential_last"]]) * v_to_v

    def ohm(value):
        if i_pulse == 0.0 or not np.isfinite(value):
            return np.nan
        return (value - v_rest) / i_pulse

    record = {
        "v_rest_end": v_rest,
        "i_pulse": i_pulse,
        "t_first": float(t[0]),
        "v_first": float(v[0]),
        "r_first": ohm(v[0]),
        "v_end": float(v[-1]),
        "r_end": ohm(v[-1]),
    }
    half_interval = 0.5 * float(np.median(np.diff(t))) if len(t) > 1 else 0.0
    left_cc = ~in_cc
    left_cc[0] = False
    for target in times:
        name = _time_label(target)
        nearest = int(np.argmin(np.abs(t - target)))
        reached = abs(t[nearest] - target) <= half_interval + 1e-9
        switched = bool(left_cc[t <= target + half_interval].any())
        censored = (not reached) or switched
        record[f"v_{name}"] = np.nan if censored else float(v[nearest])
        record[f"r_{name}"] = np.nan if censored else ohm(v[nearest])
        record[f"censored_{name}"] = censored
    return record


def _columns(times):
    columns = [
        "test_id",
        "cycle_num",
        "step_num",
        "direction",
        "rest_duration",
        "v_rest_end",
        "i_pulse",
        "pulse_duration",
        "t_first",
        "v_first",
        "r_first",
    ]
    for target in times:
        name = _time_label(target)
        columns += [f"v_{name}", f"r_{name}", f"censored_{name}"]
    return columns + ["v_end", "r_end"]


def _time_label(seconds: float) -> str:
    return f"{seconds:g}s"


def _steps_by_test(steps, sc):
    frame = steps.copy()
    if sc["test_id"] is None:
        frame["_test_id"] = 0
        key = "_test_id"
    else:
        key = sc["test_id"]
    for test_id, group in frame.groupby(key, sort=False):
        yield test_id, group.sort_values(sc["first"], kind="mergesort").reset_index(drop=True)


def _raw_for_test(raw, rc, test_id):
    if rc["test_id"] is not None:
        raw = raw[raw[rc["test_id"]] == test_id]
    return raw.sort_values(rc["datapoint"], kind="mergesort")


def _resolve(frame, names, what):
    found = {key: next((n for n in options if n in frame.columns), None) for key, options in names.items()}
    optional = {"test_id", "current_mean"}
    missing = [names[key][0] for key, value in found.items() if value is None and key not in optional]
    if missing:
        raise ValueError(f"pulse_resistance: {what} is missing {missing}")
    return found
