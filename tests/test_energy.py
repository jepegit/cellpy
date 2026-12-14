"""Opt-in per-cycle energy and E/Q mean voltages (#1291)."""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest

from cellpy.utils import energy as en


def _raw_from_segments(segments, dt=1.0, with_counters=False):
    """Raw rows from (cycle, step, current_A, voltage_fn(t_in_step), duration_s) segments.

    Counters (when asked) are the exact integrals, cycle-cumulative.
    """
    rows = []
    t = 0.0
    point = 0
    for cycle, step, current, voltage, duration in segments:
        n = int(round(duration / dt))
        for k in range(n + 1):
            rows.append(
                {
                    "datapoint_num": point,
                    "test_time": t + k * dt,
                    "cycle_num": cycle,
                    "step_num": step,
                    "current": current,
                    "potential": voltage(k * dt),
                }
            )
            point += 1
        t += n * dt + dt
    raw = pd.DataFrame(rows)
    if with_counters:
        for column, sign in (("charge", 1), ("discharge", -1)):
            q = np.zeros(len(raw))
            e = np.zeros(len(raw))
            for i in range(1, len(raw)):
                if raw.cycle_num[i] != raw.cycle_num[i - 1]:
                    continue
                d_t = raw.test_time[i] - raw.test_time[i - 1]
                i_mid = 0.5 * (raw.current[i] + raw.current[i - 1])
                v_mid = 0.5 * (raw.potential[i] + raw.potential[i - 1])
                dq = sign * i_mid * d_t / 3600 if sign * i_mid > 0 else 0.0
                q[i] = q[i - 1] + dq
                e[i] = e[i - 1] + v_mid * dq
            raw[f"cumulative_{column}_capacity"] = q
            raw[f"cumulative_{column}_energy"] = e
    return raw


def _summary(raw):
    last = raw.groupby("cycle_num").tail(1)
    summary = pd.DataFrame(
        {"cycle_num": last.cycle_num.to_numpy(), "datapoint_num_last": last.datapoint_num.to_numpy()}
    )
    if "cumulative_charge_capacity" in raw:
        summary["charge_capacity"] = last.cumulative_charge_capacity.to_numpy()
        summary["discharge_capacity"] = last.cumulative_discharge_capacity.to_numpy()
    else:
        summary["charge_capacity"] = np.nan
        summary["discharge_capacity"] = np.nan
    return summary


def _const(v):
    return lambda t: v


@pytest.mark.essential
@pytest.mark.parametrize("with_counters", [True, False], ids=["counters", "integral"])
def test_constant_voltage_gives_that_voltage(with_counters):
    raw = _raw_from_segments(
        [(1, 1, 1.0, _const(3.3), 3600), (1, 2, -1.0, _const(3.3), 3600)], with_counters=with_counters
    )
    out, source = en.add_energy_frames(raw, None, _summary(raw))
    assert source == (en.SOURCE_COUNTERS if with_counters else en.SOURCE_INTEGRAL)
    assert out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(3.3, abs=1e-12)
    assert out[en.POTENTIAL_DISCHARGE_MEAN_CW].iloc[0] == pytest.approx(3.3, abs=1e-12)
    assert out[en.CHARGE_ENERGY].iloc[0] == pytest.approx(3.3)
    assert out[en.ENERGY_EFFICIENCY].iloc[0] == pytest.approx(100.0)
    assert out[en.POTENTIAL_HYSTERESIS_CW].iloc[0] == pytest.approx(0.0, abs=1e-12)


def test_linear_ramp_gives_the_midpoint_even_with_uneven_logging():
    # 3.0 -> 4.0 V over 1 h at 1 A, logged every 1 s for the first half and every 60 s after.
    ramp = lambda t: 3.0 + t / 3600  # noqa: E731
    dense = _raw_from_segments([(1, 1, 1.0, ramp, 1800)], dt=1.0)
    sparse = _raw_from_segments([(1, 1, 1.0, lambda t: ramp(t + 1800), 1800)], dt=60.0)
    sparse = sparse.iloc[1:].assign(
        test_time=lambda f: f.test_time + 1800.0, datapoint_num=lambda f: f.datapoint_num + len(dense)
    )
    raw = pd.concat([dense, sparse], ignore_index=True)
    out, _ = en.add_energy_frames(raw, None, _summary(raw))
    assert out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(3.5, abs=1e-6)
    # The plain row mean is pulled towards the densely logged half.
    assert raw.potential.mean() < 3.3


def test_cccv_charge_counts_the_cv_part():
    raw = _raw_from_segments(
        [
            (1, 1, 1.0, lambda t: 3.6 + t / 36000, 3600),  # CC to 3.7 V
            (1, 2, 0.5, _const(3.7), 3600),  # CV part (constant current here, for a simple integral)
        ]
    )
    out, _ = en.add_energy_frames(raw, None, _summary(raw))
    e = 1.0 * 3.65 + 0.5 * 3.7  # Wh
    q = 1.5  # Ah
    # rel 1e-3: the builder leaves one logging interval between the steps.
    assert out[en.CHARGE_ENERGY].iloc[0] == pytest.approx(e, rel=1e-3)
    assert out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(e / q, rel=1e-3)


def test_multi_step_cycle_sums_both_charge_steps():
    raw = _raw_from_segments(
        [
            (1, 1, 1.0, _const(3.5), 1800),
            (1, 2, 0.0, _const(3.4), 600),
            (1, 3, 2.0, _const(3.8), 30),
        ],
        with_counters=True,
    )
    out, source = en.add_energy_frames(raw, None, _summary(raw))
    assert source == en.SOURCE_COUNTERS
    q = 0.5 + 2.0 * 30 / 3600
    e = 0.5 * 3.5 + 2.0 * 30 / 3600 * 3.8
    # rel 1e-4: the builder leaves one logging interval between the steps.
    assert out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(e / q, rel=1e-4)
    # The last step alone would give 3.8 V.
    assert out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] < 3.6


def test_a_logging_gap_under_current_gives_nan_and_a_warning():
    raw = _raw_from_segments(
        [(1, 1, 1.0, _const(3.3), 3600), (2, 2, 1.0, _const(3.3), 3600)], dt=10.0
    )
    raw = raw.drop(raw.index[5:50])  # 450 s hole in cycle 1
    with pytest.warns(UserWarning, match="1 of 2 cycles have a logging gap"):
        out, _ = en.add_energy_frames(raw, None, _summary(raw))
    assert np.isnan(out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0])
    assert out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[1] == pytest.approx(3.3)


@pytest.mark.parametrize("with_counters", [True, False], ids=["counters", "integral"])
def test_a_direction_without_charge_is_nan_not_inf(with_counters):
    raw = _raw_from_segments([(1, 1, 1.0, _const(3.3), 600)], with_counters=with_counters)
    out, _ = en.add_energy_frames(raw, None, _summary(raw))
    for column in (en.POTENTIAL_DISCHARGE_MEAN_CW, en.ENERGY_EFFICIENCY, en.VOLTAGE_EFFICIENCY):
        assert np.isnan(out[column].iloc[0]), column
    assert out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(3.3)


def test_full_cell_efficiencies_stay_below_100():
    raw = _raw_from_segments(
        [(1, 1, 1.0, _const(3.8), 3600), (1, 2, -1.0, _const(3.6), 3500)], with_counters=True
    )
    out, _ = en.add_energy_frames(raw, None, _summary(raw))
    assert out[en.ENERGY_EFFICIENCY].iloc[0] < 100
    assert out[en.VOLTAGE_EFFICIENCY].iloc[0] == pytest.approx(100 * 3.6 / 3.8)
    assert out[en.POTENTIAL_HYSTERESIS_CW].iloc[0] == pytest.approx(0.2)


@pytest.mark.parametrize("with_counters", [True, False], ids=["counters", "integral"])
def test_excluded_steps_are_removed_from_the_energy(with_counters):
    raw = _raw_from_segments(
        [(1, 1, 1.0, _const(3.5), 3600), (1, 2, 0.5, _const(3.7), 3600)], with_counters=with_counters
    )
    steps = raw.groupby(["cycle_num", "step_num"]).datapoint_num.agg(["first", "last"]).reset_index()
    steps = steps.rename(columns={"first": "datapoint_num_first", "last": "datapoint_num_last"})
    steps["step_type"] = ["charge", "cv_charge"]
    summary = _summary(raw)
    if with_counters:
        summary["charge_capacity"] = 1.0  # what make_summary gives after its own exclusion
    out, _ = en.add_energy_frames(raw, steps, summary, exclude_step_types=["cv_"])
    assert out[en.CHARGE_ENERGY].iloc[0] == pytest.approx(3.5, rel=1e-3)
    assert out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(3.5, rel=1e-3)


def test_milli_units_give_the_same_volts():
    raw = _raw_from_segments([(1, 1, 1.0, _const(3.3), 3600)], with_counters=True)
    milli = raw.assign(
        cumulative_charge_capacity=raw.cumulative_charge_capacity * 1000,
        cumulative_charge_energy=raw.cumulative_charge_energy * 1000,
    )
    out, _ = en.add_energy_frames(milli, None, _summary(milli), charge_to_ah=0.001, energy_to_wh=0.001)
    assert out[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(3.3)
    assert out[en.CHARGE_ENERGY].iloc[0] == pytest.approx(3300.0)


@pytest.mark.essential
def test_ndax_counter_mean_matches_the_integral_and_the_summary_path(parameters):
    """The .ndax charge: 6144.43 mWh / 1418.76 mAh = 4.331 V (#1291, #1293)."""
    import cellpy

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = cellpy.get(parameters.nw_nda_file_path, instrument="neware_nda")
    before = c.data.summary.copy()
    c.add_energy_columns()
    s = c.data.summary
    assert s[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(6144.428 / 1418.757, abs=1e-4)
    assert s[en.CHARGE_ENERGY].iloc[0] == pytest.approx(6144.428, abs=1e-2)
    pd.testing.assert_frame_equal(before, s[before.columns])

    # An independent trapezoid integral over the raw rows agrees within 0.5 mV.
    raw = c.data.raw.drop(columns=["cumulative_charge_energy", "cumulative_discharge_energy"])
    integral, source = en.add_energy_frames(
        raw, None, c.data.summary, current_to_a=0.001, charge_to_ah=0.001, energy_to_wh=0.001
    )
    assert source == en.SOURCE_INTEGRAL
    assert integral[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(
        s[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0], abs=5e-4
    )

    via_get = cellpy.get(
        parameters.nw_nda_file_path, instrument="neware_nda", summary_kwargs={"calculate_energy": True}
    )
    assert via_get.data.summary[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0] == pytest.approx(
        s[en.POTENTIAL_CHARGE_MEAN_CW].iloc[0]
    )
    c.refresh_after()
    assert en.POTENTIAL_CHARGE_MEAN_CW in c.data.summary.columns


@pytest.mark.essential
def test_default_summary_has_no_energy_columns(parameters):
    import cellpy

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = cellpy.get(parameters.nw_nda_file_path, instrument="neware_nda")
    for column in en.SUMMARY_ENERGY_COLUMNS:
        assert column not in c.data.summary.columns
