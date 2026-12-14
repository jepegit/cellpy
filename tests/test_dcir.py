"""Rest-then-pulse DC resistance (#1292)."""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest

from cellpy.utils.dcir import pulse_resistance, pulse_resistance_frames


def _frames(segments, dt=0.1, test_id=0, start_point=0, i_scale=1.0):
    """Raw and steps from (cycle, step, type, current_A, voltage_fn(t), duration_s, current_fn=None)."""
    raw_rows, step_rows = [], []
    point = start_point
    for seg in segments:
        cycle, step, step_type, current, voltage, duration = seg[:6]
        current_fn = seg[6] if len(seg) > 6 else (lambda t, c=current: c)
        n = int(round(duration / dt))
        first = point
        for k in range(n + 1):
            t = k * dt
            raw_rows.append(
                {
                    "test_id": test_id,
                    "datapoint_num": point,
                    "step_time": t,
                    "cycle_num": cycle,
                    "step_num": step,
                    "current": current_fn(t) * i_scale,
                    "potential": voltage(t),
                }
            )
            point += 1
        step_rows.append(
            {
                "test_id": test_id,
                "cycle_num": cycle,
                "step_num": step,
                "step_type": step_type,
                "datapoint_num_first": first,
                "datapoint_num_last": point - 1,
                "step_time_first": 0.0,
                "step_time_last": n * dt,
                "potential_last": voltage(n * dt),
                "current_mean": current * i_scale,
            }
        )
    return pd.DataFrame(raw_rows), pd.DataFrame(step_rows)


REST = (1, 1, "rest", 0.0, lambda t: 3.300, 600)


def _pulse(duration=30.0, **kwargs):
    return (1, 2, "charge", 1.72, lambda t: 3.340 + 0.001 * t, duration, *kwargs.values())


@pytest.mark.essential
def test_synthetic_pulse_gives_r_at_first_10_and_30_s():
    raw, steps = _frames([REST, _pulse()])
    table = pulse_resistance_frames(raw, steps, times=(10.0, 30.0))
    assert len(table) == 1
    row = table.iloc[0]
    assert row.r_first == pytest.approx((3.340 - 3.300) / 1.72, rel=1e-6)
    assert row["r_10s"] == pytest.approx((3.350 - 3.300) / 1.72, rel=1e-6)
    assert row["r_30s"] == pytest.approx((3.370 - 3.300) / 1.72, rel=1e-6)
    assert not row["censored_30s"]
    assert row.rest_duration == pytest.approx(600.0)
    assert row.direction == "charge"


def test_a_pulse_cut_before_30_s_is_censored():
    raw, steps = _frames([REST, _pulse(17.9)])
    row = pulse_resistance_frames(raw, steps).iloc[0]
    assert row["censored_30s"]
    assert np.isnan(row["r_30s"])
    assert not row["censored_10s"]
    assert row.pulse_duration == pytest.approx(17.9)


def test_a_pulse_that_switches_to_cv_is_censored():
    current = lambda t: 1.72 if t < 15 else 0.8  # noqa: E731
    raw, steps = _frames([REST, (1, 2, "charge", 1.72, lambda t: 3.34 + 0.001 * t, 30.0, current)])
    row = pulse_resistance_frames(raw, steps).iloc[0]
    assert row["censored_30s"]
    assert not row["censored_10s"]
    assert row.i_pulse == pytest.approx(1.72)


def test_what_is_not_a_pulse():
    charge = (1, 2, "charge", 1.0, lambda t: 3.5, 20)
    second_charge = (1, 3, "charge", 1.0, lambda t: 3.6, 20)
    raw, steps = _frames([REST, charge, second_charge], dt=1.0)
    table = pulse_resistance_frames(raw, steps)
    assert table.step_num.tolist() == [2]  # step 3 follows a charge, not a rest

    short_rest = (1, 1, "rest", 0.0, lambda t: 3.3, 30)
    raw, steps = _frames([short_rest, charge], dt=1.0)
    assert pulse_resistance_frames(raw, steps).empty

    long_step = (1, 2, "discharge", -1.0, lambda t: 3.2, 120)
    raw, steps = _frames([REST, long_step], dt=1.0)
    assert pulse_resistance_frames(raw, steps).empty
    assert len(pulse_resistance_frames(raw, steps, max_pulse=None)) == 1


def test_adjacent_rests_are_merged_and_ir_with_zero_current_is_a_rest():
    rests = [
        (1, 1, "rest", 0.0, lambda t: 3.3, 300),
        (1, 2, "ir", 0.0, lambda t: 3.3, 10),
        (1, 3, "ocvrlx_up", 0.0, lambda t: 3.3, 300),
    ]
    pulse = (1, 4, "discharge", -1.0, lambda t: 3.25, 10)
    raw, steps = _frames([*rests, pulse], dt=1.0)
    table = pulse_resistance_frames(raw, steps, min_rest=600)
    assert table.rest_duration.iloc[0] == pytest.approx(610.0)
    assert table.r_first.iloc[0] == pytest.approx(0.05)  # discharge: positive R


def test_milliamps_give_the_same_ohms():
    raw, steps = _frames([REST, _pulse()], i_scale=1000.0)
    table = pulse_resistance_frames(raw, steps, current_to_a=0.001)
    assert table.r_first.iloc[0] == pytest.approx((3.340 - 3.300) / 1.72, rel=1e-6)


def test_tests_with_the_same_cycle_numbers_stay_separate():
    raw_a, steps_a = _frames([REST, _pulse()], test_id=0)
    raw_b, steps_b = _frames(
        [REST, (1, 2, "charge", 1.0, lambda t: 3.4, 30)], test_id=1, start_point=0
    )
    raw = pd.concat([raw_a, raw_b], ignore_index=True)
    steps = pd.concat([steps_a, steps_b], ignore_index=True)
    table = pulse_resistance_frames(raw, steps)
    assert table.test_id.tolist() == [0, 1]
    assert table.r_first.tolist() == pytest.approx([(3.34 - 3.3) / 1.72, 0.1])


@pytest.mark.essential
def test_ndax_has_one_pulse(parameters):
    """Step 2: a 20 s charge at 59.86 mA after a 3600 s ocvrlx_down."""
    import cellpy

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = cellpy.get(parameters.nw_nda_file_path, instrument="neware_nda")
    table = pulse_resistance(c)
    assert table.step_num.tolist() == [2]
    row = table.iloc[0]
    assert row.r_first == pytest.approx((0.391861 - 0.200798) / 0.059856, rel=1e-3)
    assert row["censored_30s"]
    c.add_step_ir()
    ir_start = c.data.steps.set_index("step_num").loc[2, "ir_start"]
    # add_step_ir uses the step table's first current, this the median: close, not equal.
    assert row.r_first == pytest.approx(ir_start, rel=1e-4)
